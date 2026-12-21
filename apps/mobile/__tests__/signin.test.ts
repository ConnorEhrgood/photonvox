// The PhotonID sign-in's steps (src/auth/signin.ts) against a scripted PhotonID and vox-api, over the fake native modules: the browser start, the
// callback, the lines, and the enrollment, with every failure leaving no key behind and the token appearing nowhere it must not.

import { enrollString, fromBase64url, hex, sha256 } from '@photonvox/calling'
import { SignInError } from '../src/auth/oidc'
import { challengeOf } from '../src/auth/pkce'
import { PENDING_MS, enrollWithToken, findLines, finishSignIn, startSignIn } from '../src/auth/signin'
import type { Choice, SignInDeps } from '../src/auth/signin'
import { deviceKeyStore, keystoreKeyMaker } from '../src/native/adapters'
import { SECURE_KEYS } from '../src/native/contract'
import { createFakeNative } from '../src/native/fakes'
import { APP_KEYS, readPaired } from '../src/pairing/pair'
import { SIGNIN_MESSAGES } from '../src/ui/text'

const ISSUER = 'https://id.example'
const CLIENT = '1234567890123'
const PROJECT = '399485154214543363'
const API = 'https://api.vox.example'
const T1 = '11111111-1111-4111-8111-111111111111'
const T2 = '33333333-3333-4333-8333-333333333333'
const DEVICE = '22222222-2222-4222-8222-222222222222'
const NOW = Date.UTC(2026, 11, 21, 15, 0, 0)
const GATEWAY = 'wss://gw.vox.example/v1/device'
const PUSH = 'fcm-token-0123456789-abcdefghij'

const b64 = (o: unknown): string => Buffer.from(JSON.stringify(o)).toString('base64url')
/** A JWT-shaped token whose payload and signature parts are unmistakable in a search. */
const TOKEN = `${b64({ alg: 'RS256' })}.${b64({ aud: [PROJECT], client_id: CLIENT, sub: 'sub-1' })}.SIGNATURE-PART-9f8e7d`

const DOC = { issuer: ISSUER, authorization_endpoint: `${ISSUER}/oauth/v2/authorize`, token_endpoint: `${ISSUER}/oauth/v2/token` }
const tenant = (id: string, over: Record<string, unknown> = {}): Record<string, unknown> => ({
  id, name: id === T1 ? 'Hickory Church' : 'Second Org', status: 'active', source: 'direct', capabilities: ['vox.self.manage', 'vox.self.read'], ...over,
})
const line = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  phone_system_id: 'ps', user: 'ada', extension: '201', name: 'Ada Park', site_id: 's', ring: 'everywhere', state: 'ready', device_url: GATEWAY, ...over,
})
const enrolled = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  device_id: DEVICE, gateway_url: GATEWAY, line: { user: 'ada', extension: '201', name: 'Ada Park' }, ...over,
})

interface Seen { method: string; url: string; headers: Record<string, string>; body?: string }
type Reply = { status?: number; json?: unknown; throws?: boolean; hang?: boolean }
type Routes = Record<string, Reply | (() => Reply)>

function rig(over: { routes?: Routes; pushToken?: string | null; debug?: boolean; now?: () => number } = {}) {
  const b = createFakeNative()
  const seen: Seen[] = []
  const routes: Routes = {
    [`GET ${ISSUER}/.well-known/openid-configuration`]: { json: DOC },
    [`POST ${ISSUER}/oauth/v2/token`]: { json: { access_token: TOKEN, id_token: 'ID-TOKEN-VALUE', token_type: 'Bearer' } },
    [`GET ${API}/me`]: { json: { tenants: [tenant(T1)] } },
    [`GET ${API}/tenants/${T1}/me/lines`]: { json: { lines: [line()], gateway: true } },
    [`POST ${API}/tenants/${T1}/me/devices`]: { status: 201, json: enrolled() },
    [`DELETE ${API}/me/devices/${DEVICE}`]: { json: {} },
    ...over.routes,
  }
  const fetchFake = (async (url: string, init: { method?: string; headers?: Record<string, string>; body?: string; signal?: AbortSignal }) => {
    const method = init.method ?? 'GET'
    seen.push({ method, url, headers: init.headers ?? {}, ...(init.body === undefined ? {} : { body: init.body }) })
    const r0 = routes[`${method} ${url}`]
    if (r0 === undefined) return { status: 404, json: async () => ({}) }
    const r = typeof r0 === 'function' ? r0() : r0
    if (r.throws === true) throw new TypeError('Network request failed')
    return { status: r.status ?? 200, json: async () => r.json }
  }) as unknown as typeof fetch
  const keyMaker = keystoreKeyMaker(b.native.keystore)
  const keyStore = deviceKeyStore(b.native.secureStore, b.native.keystore)
  const deps: SignInDeps = {
    device: b.native.device, keystore: b.native.keystore, secureStore: b.native.secureStore, keyMaker, keyStore, fetch: fetchFake, now: over.now ?? (() => NOW),
    model: 'Pixel 9', appVersion: '0.1.0', config: { issuer: ISSUER, clientId: CLIENT, project: PROJECT }, apiOrigin: API, debug: over.debug ?? false,
    ...(over.pushToken === undefined ? {} : { pushToken: over.pushToken }),
  }
  return { b, deps, seen, routes, keyStore }
}
type Rig = ReturnType<typeof rig>

/** Starts a sign-in and answers it the way PhotonID would: the callback URL for the state in the browser's address. */
async function started(r: Rig, query = (state: string): string => `code=AUTHCODE&state=${state}`): Promise<string> {
  await startSignIn(r.deps)
  const url = r.b.fake.browserUrls[r.b.fake.browserUrls.length - 1] as string
  const state = new URL(url).searchParams.get('state') as string
  return `com.photonind.vox:/auth/callback?${query(state)}`
}
const failure = async (p: Promise<unknown>): Promise<SignInError> => {
  try {
    await p
  } catch (e) {
    return e as SignInError
  }
  throw new Error('did not fail')
}
const choice = (over: Partial<Choice> = {}): Choice => ({ tenantId: T1, userKey: 'ada', label: '201 Ada Park', org: 'Hickory Church', ...over })

describe('startSignIn', () => {
  test('stores the pending sign-in BEFORE opening the browser, and opens PhotonID with a PKCE challenge of the stored verifier', async () => {
    const r = rig()
    let storedFirst = false
    const open = r.b.native.device.openBrowser.bind(r.b.native.device)
    r.deps.device = { ...r.b.native.device, randomBytes: r.b.native.device.randomBytes.bind(r.b.native.device), openBrowser: async (u) => {
      storedFirst = r.b.fake.store.has(APP_KEYS.signInPending)
      return open(u)
    } }
    await startSignIn(r.deps)
    expect(storedFirst).toBe(true)
    expect(r.b.fake.browserUrls).toHaveLength(1)
    const url = new URL(r.b.fake.browserUrls[0] as string)
    expect(`${url.origin}${url.pathname}`).toBe(DOC.authorization_endpoint)
    const pending = JSON.parse(r.b.fake.store.get(APP_KEYS.signInPending) as string) as Record<string, unknown>
    expect(Object.keys(pending).sort()).toEqual(['issuer', 'startedAt', 'state', 'tokenEndpoint', 'verifier'])
    expect(pending).toMatchObject({ issuer: ISSUER, tokenEndpoint: DOC.token_endpoint, startedAt: NOW })
    expect(url.searchParams.get('state')).toBe(pending.state)
    expect(url.searchParams.get('code_challenge')).toBe(challengeOf(pending.verifier as string))
    expect(url.searchParams.get('client_id')).toBe(CLIENT)
    expect(url.searchParams.get('prompt')).toBe('login')
    expect(r.b.fake.calls.filter((c) => c[0] === 'PVDevice.randomBytes')).toEqual([['PVDevice.randomBytes', 48]])
    // the verifier is in the store only, never in the URL
    expect(String(r.b.fake.browserUrls[0])).not.toContain(pending.verifier as string)
  })

  test('two sign-ins use different verifiers and states', async () => {
    const r = rig()
    await startSignIn(r.deps)
    const first = r.b.fake.store.get(APP_KEYS.signInPending)
    await startSignIn(r.deps)
    expect(r.b.fake.store.get(APP_KEYS.signInPending)).not.toBe(first)
  })

  test('discovery trouble stops it before anything is stored or opened: network, and a page that is not PhotonID\'s', async () => {
    const down = rig({ routes: { [`GET ${ISSUER}/.well-known/openid-configuration`]: { throws: true } } })
    expect((await failure(startSignIn(down.deps))).code).toBe('network')
    const odd = rig({ routes: { [`GET ${ISSUER}/.well-known/openid-configuration`]: { json: { ...DOC, token_endpoint: 'https://evil.example/token' } } } })
    expect((await failure(startSignIn(odd.deps))).code).toBe('bad_discovery')
    for (const x of [down, odd]) {
      expect(x.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
      expect(x.b.fake.browserUrls).toEqual([])
    }
  })

  test('no browser: the pending is removed again and the failure says so', async () => {
    const r = rig()
    r.b.fake.failNextBrowser('no_browser')
    const e = await failure(startSignIn(r.deps))
    expect(e.code).toBe('browser')
    expect(e.message).toBe(SIGNIN_MESSAGES.browser)
    expect(r.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
  })

  test('random bytes that cannot be had (or come short) are a failure, not a weak verifier', async () => {
    const r = rig()
    r.deps.device = { ...r.deps.device, randomBytes: async () => { throw new Error('boom') } }
    expect((await failure(startSignIn(r.deps))).code).toBe('browser')
    r.deps.device = { ...r.deps.device, randomBytes: async () => 'AAAA' }
    expect((await failure(startSignIn(r.deps))).code).toBe('browser')
    expect(r.b.fake.browserUrls).toEqual([])
  })

  test('a store that cannot be written stops it before the browser opens', async () => {
    const r = rig()
    r.deps.secureStore = { ...r.b.native.secureStore, set: async () => { throw new Error('full') } }
    expect((await failure(startSignIn(r.deps))).code).toBe('storage')
    expect(r.b.fake.browserUrls).toEqual([])
  })
})

describe('finishSignIn', () => {
  test('trades the code (with the stored verifier) for the access token and deletes the pending first', async () => {
    const r = rig()
    const cb = await started(r)
    const pending = JSON.parse(r.b.fake.store.get(APP_KEYS.signInPending) as string) as { verifier: string }
    let begun = 0
    const token = await finishSignIn(r.deps, cb, () => begun++)
    expect(token).toBe(TOKEN)
    expect(begun).toBe(1)
    expect(r.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
    const post = r.seen.find((s) => s.method === 'POST') as Seen
    expect(post.url).toBe(DOC.token_endpoint)
    expect(post.body).toContain('code=AUTHCODE')
    expect(post.body).toContain(`code_verifier=${pending.verifier}`)
    expect(post.headers.authorization).toBeUndefined()
  })

  test('a second delivery of the same callback is a silent no-op (null, nothing sent)', async () => {
    const r = rig()
    const cb = await started(r)
    await finishSignIn(r.deps, cb)
    const before = r.seen.length
    expect(await finishSignIn(r.deps, cb)).toBeNull()
    expect(r.seen).toHaveLength(before)
  })

  test('a callback with nothing waiting (never started, or a store that cannot be read) is ignored', async () => {
    const r = rig()
    expect(await finishSignIn(r.deps, 'com.photonind.vox:/auth/callback?code=a&state=b')).toBeNull()
    r.deps.secureStore = { ...r.b.native.secureStore, get: async () => { throw new Error('unreadable') } }
    expect(await finishSignIn(r.deps, 'com.photonind.vox:/auth/callback?code=a&state=b')).toBeNull()
    await r.b.native.secureStore.set(APP_KEYS.signInPending, 'not json')
    r.deps.secureStore = r.b.native.secureStore
    expect(await finishSignIn(r.deps, 'com.photonind.vox:/auth/callback?code=a&state=b')).toBeNull()
    await r.b.native.secureStore.set(APP_KEYS.signInPending, JSON.stringify({ state: 1 }))
    expect(await finishSignIn(r.deps, 'com.photonind.vox:/auth/callback?code=a&state=b')).toBeNull()
  })

  test('a pending older than ten minutes is expired, and is removed', async () => {
    let now = NOW
    const r = rig({ now: () => now })
    const cb = await started(r)
    now += PENDING_MS + 1
    const e = await failure(finishSignIn(r.deps, cb))
    expect(e.code).toBe('expired')
    expect(r.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
    expect(r.seen.some((s) => s.url === DOC.token_endpoint)).toBe(false)
  })

  test('a clock set far back since the start is expired too (no sign-in waits from the future)', async () => {
    let now = NOW
    const r = rig({ now: () => now })
    const cb = await started(r)
    now -= 3_600_000
    expect((await failure(finishSignIn(r.deps, cb))).code).toBe('expired')
  })

  test('a wrong state clears the pending and sends nothing anywhere', async () => {
    const r = rig()
    const cb = await started(r, () => 'code=AUTHCODE&state=forged')
    const before = r.seen.length
    expect((await failure(finishSignIn(r.deps, cb))).code).toBe('state_mismatch')
    expect(r.seen).toHaveLength(before)
    expect(r.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
  })

  test('a stored token endpoint on another origin (a tampered store) is never posted to', async () => {
    const r = rig()
    const cb = await started(r)
    const pending = JSON.parse(r.b.fake.store.get(APP_KEYS.signInPending) as string) as Record<string, unknown>
    await r.b.native.secureStore.set(APP_KEYS.signInPending, JSON.stringify({ ...pending, tokenEndpoint: 'https://evil.example/token' }))
    expect((await failure(finishSignIn(r.deps, cb))).code).toBe('expired')
    expect(r.seen.some((s) => s.url.startsWith('https://evil.example'))).toBe(false)
    await started(r)
    const other = JSON.parse(r.b.fake.store.get(APP_KEYS.signInPending) as string) as Record<string, unknown>
    await r.b.native.secureStore.set(APP_KEYS.signInPending, JSON.stringify({ ...other, issuer: 'https://other.example' }))
    expect((await failure(finishSignIn(r.deps, cb))).code).toBe('expired')
  })

  test('the person cancelling in the browser is "cancelled"; PhotonID refusing is "denied"', async () => {
    const r = rig()
    expect((await failure(finishSignIn(r.deps, await started(r, (s) => `error=access_denied&state=${s}`)))).message).toBe(SIGNIN_MESSAGES.cancelled)
    expect((await failure(finishSignIn(r.deps, await started(r, (s) => `error=server_error&state=${s}`)))).message).toBe(SIGNIN_MESSAGES.denied)
  })

  test('token endpoint errors: invalid_grant is expired, an unknown client is not_set_up, no answer is network', async () => {
    const answer = async (reply: Reply): Promise<string> => {
      const r = rig({ routes: { [`POST ${ISSUER}/oauth/v2/token`]: reply } })
      return (await failure(finishSignIn(r.deps, await started(r)))).code
    }
    expect(await answer({ status: 400, json: { error: 'invalid_grant' } })).toBe('expired')
    expect(await answer({ status: 400, json: { error: 'invalid_client' } })).toBe('not_set_up')
    expect(await answer({ status: 500 })).toBe('token_failed')
    expect(await answer({ throws: true })).toBe('network')
  })
})

describe('findLines', () => {
  test('one ready line: one choice, asked of the API with the token, and the token goes to the API origin only', async () => {
    const r = rig()
    const lines = await findLines(r.deps, TOKEN)
    expect(lines).toEqual([choice()])
    expect(r.seen.map((s) => `${s.method} ${s.url}`)).toEqual([`GET ${API}/me`, `GET ${API}/tenants/${T1}/me/lines`])
    for (const s of r.seen) expect(s.headers.authorization).toBe(`Bearer ${TOKEN}`)
  })

  test('two lines in two organizations are two choices, in order', async () => {
    const r = rig({
      routes: {
        [`GET ${API}/me`]: { json: { tenants: [tenant(T1), tenant(T2)] } },
        [`GET ${API}/tenants/${T2}/me/lines`]: { json: { lines: [line({ user: 'bob', extension: '305', name: null })], gateway: true } },
      },
    })
    expect(await findLines(r.deps, TOKEN)).toEqual([choice(), choice({ tenantId: T2, userKey: 'bob', label: '305', org: 'Second Org' })])
  })

  test('partner-source, inactive, no-capability and malformed tenants are skipped without being asked', async () => {
    const r = rig({
      routes: {
        [`GET ${API}/me`]: {
          json: { tenants: [tenant(T2, { source: 'partner' }), tenant(T2, { status: 'suspended' }), tenant(T2, { capabilities: ['vox.self.read'] }), tenant('../../x'), 'junk', tenant(T1)] },
        },
      },
    })
    expect(await findLines(r.deps, TOKEN)).toEqual([choice()])
    expect(r.seen.map((s) => s.url)).toEqual([`${API}/me`, `${API}/tenants/${T1}/me/lines`])
  })

  test('one organization failing (network, 403, 500, junk) does not fail the other', async () => {
    for (const bad of [{ throws: true }, { status: 403, json: { detail: 'x' } }, { status: 500 }, { json: { lines: 'no' } }] as Reply[]) {
      const r = rig({
        routes: {
          [`GET ${API}/me`]: { json: { tenants: [tenant(T2), tenant(T1)] } },
          [`GET ${API}/tenants/${T2}/me/lines`]: bad,
        },
      })
      expect(await findLines(r.deps, TOKEN)).toEqual([choice()])
    }
  })

  test('a line that is not ready, or names no gateway, is not offered', async () => {
    const r = rig({
      routes: { [`GET ${API}/tenants/${T1}/me/lines`]: { json: { lines: [line({ state: 'no_credential', device_url: undefined }), line({ user: 'x', device_url: '' }), line({ user: 'ok', extension: '9' })], gateway: true } } },
    })
    expect(await findLines(r.deps, TOKEN)).toEqual([choice({ userKey: 'ok', label: '9 Ada Park' })])
  })

  test.each([
    ['no organization at all', { tenants: [] }, undefined, 'no_lines'],
    ['an organization with no line for this person', { tenants: [tenant(T1)] }, { lines: [], gateway: true }, 'no_lines'],
    ['an organization whose phone system serves no app', { tenants: [tenant(T1)] }, { lines: [], gateway: false }, 'no_gateway'],
    ['a line taken off the phone system', { tenants: [tenant(T1)] }, { lines: [line({ state: 'not_published', device_url: undefined })], gateway: true }, 'not_published'],
    ['a line on a taken-over phone system', { tenants: [tenant(T1)] }, { lines: [line({ state: 'adopted', device_url: undefined })], gateway: true }, 'adopted'],
    ['a line with no credential yet', { tenants: [tenant(T1)] }, { lines: [line({ state: 'no_credential', device_url: undefined })], gateway: true }, 'no_credential'],
    ['a line with no gateway', { tenants: [tenant(T1)] }, { lines: [line({ state: 'no_gateway', device_url: undefined })], gateway: true }, 'no_gateway'],
    ['a line in a state this app does not know', { tenants: [tenant(T1)] }, { lines: [line({ state: 'new_state', device_url: undefined })], gateway: true }, 'no_gateway'],
  ])('%s -> %s sentence', async (_n, me, lines, want) => {
    const r = rig({ routes: { [`GET ${API}/me`]: { json: me }, ...(lines === undefined ? {} : { [`GET ${API}/tenants/${T1}/me/lines`]: { json: lines } }) } })
    const e = await failure(findLines(r.deps, TOKEN))
    expect(e.code).toBe(want)
    expect(e.message).toBe(SIGNIN_MESSAGES[want as keyof typeof SIGNIN_MESSAGES])
  })

  test('when no organization answers it is "network", not "not set up"', async () => {
    const r = rig({ routes: { [`GET ${API}/tenants/${T1}/me/lines`]: { throws: true } } })
    expect((await failure(findLines(r.deps, TOKEN))).code).toBe('network')
  })

  test('/me: 401 is not_accepted (and the debug build alone says what the token carried), 403 no_access, 503 access_pending, other is refused', async () => {
    const answer = async (status: number, debug: boolean): Promise<SignInError> => {
      const r = rig({ debug, routes: { [`GET ${API}/me`]: { status, json: { detail: 'x' } } } })
      return failure(findLines(r.deps, TOKEN))
    }
    const release = await answer(401, false)
    expect(release.code).toBe('not_accepted')
    expect(release.detail).toBeUndefined()
    const debug = await answer(401, true)
    expect(debug.detail).toBe(`aud ${PROJECT}; client ${CLIENT}`)
    expect(debug.message).toBe(SIGNIN_MESSAGES.not_accepted)
    expect(`${debug.message} ${debug.detail}`).not.toContain(TOKEN)
    expect((await answer(403, false)).code).toBe('no_access')
    expect((await answer(503, false)).code).toBe('access_pending')
    expect((await answer(500, false)).code).toBe('refused')
  })

  test('/me with a body that is not the contract is refused; a 401 or 503 on a lines call stops the sign-in', async () => {
    expect((await failure(findLines(rig({ routes: { [`GET ${API}/me`]: { json: { tenants: 'no' } } } }).deps, TOKEN))).code).toBe('refused')
    expect((await failure(findLines(rig({ routes: { [`GET ${API}/tenants/${T1}/me/lines`]: { status: 401 } } }).deps, TOKEN))).code).toBe('not_accepted')
    expect((await failure(findLines(rig({ routes: { [`GET ${API}/tenants/${T1}/me/lines`]: { status: 503 } } }).deps, TOKEN))).code).toBe('access_pending')
  })
})

describe('enrollWithToken', () => {
  test('posts the key, a proof that verifies and no push token without one; keeps the answer as a pairing; the token goes only to the API', async () => {
    const r = rig()
    const paired = await enrollWithToken(r.deps, TOKEN, choice())
    const post = r.seen.find((s) => s.method === 'POST') as Seen
    expect(post.url).toBe(`${API}/tenants/${T1}/me/devices`)
    expect(post.headers.authorization).toBe(`Bearer ${TOKEN}`)
    expect(post.headers['content-type']).toBe('application/json')
    const body = JSON.parse(post.body as string) as Record<string, unknown>
    expect(Object.keys(body).sort()).toEqual(['app_version', 'key_alg', 'label', 'model', 'platform', 'proof', 'public_key', 'user_key'])
    expect(body).toMatchObject({ user_key: 'ada', key_alg: 'ES256', platform: 'android', model: 'Pixel 9', app_version: '0.1.0', label: '' })
    // vox-api verifies the proof over the enroll string with the key sent
    const proof = body.proof as { t: number; sig: string }
    expect(proof.t).toBe(Math.floor(NOW / 1000))
    const spki = fromBase64url(body.public_key as string) as Uint8Array
    const key = await crypto.subtle.importKey('spki', spki, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
    const message = new TextEncoder().encode(enrollString(T1, 'ada', hex(sha256(spki)), proof.t))
    expect(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, fromBase64url(proof.sig) as Uint8Array, message)).toBe(true)

    expect(paired).toEqual({ deviceId: DEVICE, tenantId: T1, userKey: 'ada', gatewayUrl: GATEWAY, apiOrigin: API, line: { user: 'ada', extension: '201', name: 'Ada Park' } })
    expect(r.b.fake.store.get(SECURE_KEYS.deviceId)).toBe(DEVICE)
    expect(r.b.fake.store.get(SECURE_KEYS.tenantId)).toBe(T1)
    expect(r.b.fake.store.get(SECURE_KEYS.apiOrigin)).toBe(API)
    expect(r.b.fake.aliases.size).toBe(1)
    // the same read the hub makes finds the device
    expect(await readPaired(r.b.native.secureStore, r.keyStore)).toMatchObject({ paired: { deviceId: DEVICE, tenantId: T1, gatewayUrl: GATEWAY } })
    expect(r.seen.every((s) => s.url.startsWith(API))).toBe(true)
  })

  test('a push token is sent only when it is one the contract takes, and its hash is remembered', async () => {
    const withPush = rig({ pushToken: PUSH })
    await enrollWithToken(withPush.deps, TOKEN, choice())
    const body = JSON.parse((withPush.seen.find((s) => s.method === 'POST') as Seen).body as string) as Record<string, unknown>
    expect(body.push).toEqual({ kind: 'fcm', token: PUSH })
    expect(withPush.b.fake.store.get(APP_KEYS.pushSent)).toMatch(/^[0-9a-f]{64}$/u)
    const bad = rig({ pushToken: 'short' })
    await enrollWithToken(bad.deps, TOKEN, choice())
    expect(JSON.parse((bad.seen.find((s) => s.method === 'POST') as Seen).body as string)).not.toHaveProperty('push')
    expect(bad.b.fake.store.has(APP_KEYS.pushSent)).toBe(false)
  })

  test.each([
    [409, { detail: { code: 'too_many_devices', detail: 'x' } }, 'too_many_devices'],
    [403, { detail: { code: 'not_linked', detail: 'x' } }, 'no_lines'],
    [403, { detail: { code: 'organization_suspended', detail: 'x' } }, 'suspended'],
    [403, { detail: { code: 'site_not_reached', detail: 'x' } }, 'site_not_reached'],
    [403, { detail: 'plain' }, 'no_access'],
    [422, { detail: { code: 'stale_proof', detail: 'x' } }, 'stale_proof'],
    [422, { detail: { code: 'bad_proof', detail: 'x' } }, 'refused'],
    [409, { detail: { code: 'no_gateway', detail: 'x' } }, 'no_gateway'],
    [409, { detail: { code: 'key_in_use', detail: 'x' } }, 'refused'],
    [429, { detail: 'Too many attempts' }, 'too_many'],
    [401, { detail: 'Invalid token' }, 'not_accepted'],
    [503, { detail: { code: 'access_pending', detail: 'x' } }, 'access_pending'],
    [500, null, 'refused'],
  ])('a %i answer %j is "%s", the key is deleted, and nothing is kept', async (status, json, want) => {
    const r = rig({ routes: { [`POST ${API}/tenants/${T1}/me/devices`]: { status, json } } })
    const e = await failure(enrollWithToken(r.deps, TOKEN, choice()))
    expect(e.code).toBe(want)
    expect(e.message).toBe(SIGNIN_MESSAGES[want as keyof typeof SIGNIN_MESSAGES])
    expect(r.b.fake.aliases.size).toBe(0)
    expect(r.b.fake.store.has(SECURE_KEYS.deviceId)).toBe(false)
    expect(r.seen.some((s) => s.method === 'DELETE')).toBe(false) // no device was made, so none is signed out
  })

  test('no answer is network, and the key is deleted', async () => {
    const r = rig({ routes: { [`POST ${API}/tenants/${T1}/me/devices`]: { throws: true } } })
    expect((await failure(enrollWithToken(r.deps, TOKEN, choice()))).code).toBe('network')
    expect(r.b.fake.aliases.size).toBe(0)
  })

  test('enrolled but not kept (the store fails): the key is deleted and the device is signed out again with the token', async () => {
    const r = rig()
    r.deps.secureStore = { ...r.b.native.secureStore, set: async () => { throw new Error('full') } }
    expect((await failure(enrollWithToken(r.deps, TOKEN, choice()))).code).toBe('storage')
    expect(r.b.fake.aliases.size).toBe(0)
    const del = r.seen.find((s) => s.method === 'DELETE') as Seen
    expect(del.url).toBe(`${API}/me/devices/${DEVICE}`)
    expect(del.headers.authorization).toBe(`Bearer ${TOKEN}`)
  })

  test('enrolled but the answer has no gateway, or is not the contract: the same clean-up', async () => {
    const noGateway = rig({ routes: { [`POST ${API}/tenants/${T1}/me/devices`]: { status: 201, json: enrolled({ gateway_url: null }) } } })
    expect((await failure(enrollWithToken(noGateway.deps, TOKEN, choice()))).code).toBe('no_gateway')
    expect(noGateway.b.fake.aliases.size).toBe(0)
    expect(noGateway.seen.some((s) => s.method === 'DELETE')).toBe(true)
    const odd = rig({ routes: { [`POST ${API}/tenants/${T1}/me/devices`]: { status: 201, json: enrolled({ line: 'x' }) } } })
    expect((await failure(enrollWithToken(odd.deps, TOKEN, choice()))).code).toBe('bad_answer')
    expect(odd.b.fake.aliases.size).toBe(0)
    expect(odd.seen.some((s) => s.method === 'DELETE')).toBe(true)
    const ws = rig({ routes: { [`POST ${API}/tenants/${T1}/me/devices`]: { status: 201, json: enrolled({ gateway_url: 'http://gw.example' }) } } })
    expect((await failure(enrollWithToken(ws.deps, TOKEN, choice()))).code).toBe('bad_answer')
  })

  test('a failing sign-out of the unkept device does not hide the real reason', async () => {
    const r = rig({ routes: { [`DELETE ${API}/me/devices/${DEVICE}`]: { throws: true } } })
    r.deps.secureStore = { ...r.b.native.secureStore, set: async () => { throw new Error('full') } }
    expect((await failure(enrollWithToken(r.deps, TOKEN, choice()))).code).toBe('storage')
  })

  test('a tenant id that is not a UUID is never put in a URL', async () => {
    const r = rig()
    expect((await failure(enrollWithToken(r.deps, TOKEN, choice({ tenantId: '../../etc' })))).code).toBe('bad_answer')
    expect(r.seen).toEqual([])
    expect(r.b.fake.aliases.size).toBe(0)
  })

  test('a key that cannot be made is a failure with nothing sent', async () => {
    const r = rig()
    r.deps.keyMaker = { generate: async () => { throw new Error('no keystore') }, signer: r.deps.keyMaker.signer } as typeof r.deps.keyMaker
    await expect(enrollWithToken(r.deps, TOKEN, choice())).rejects.toThrow('no keystore')
    expect(r.seen).toEqual([])
  })
})

describe('the access token is used and forgotten', () => {
  test('a whole sign-in leaves the token in no stored value, no browser URL and no message; the id token neither', async () => {
    const r = rig({ pushToken: PUSH })
    const cb = await started(r)
    const token = (await finishSignIn(r.deps, cb)) as string
    const lines = await findLines(r.deps, token)
    await enrollWithToken(r.deps, token, lines[0] as Choice)
    const stored = [...r.b.fake.store.entries()].map(([k, v]) => `${k}=${v}`).join('\n')
    for (const secret of [TOKEN, 'SIGNATURE-PART-9f8e7d', 'ID-TOKEN-VALUE', 'AUTHCODE']) {
      expect(stored).not.toContain(secret)
      expect(r.b.fake.browserUrls.join(' ')).not.toContain(secret)
      expect(JSON.stringify(r.b.fake.calls)).not.toContain(secret)
    }
    // and the Authorization header only ever went to the API origin
    for (const s of r.seen.filter((x) => x.headers.authorization !== undefined)) expect(s.url.startsWith(API)).toBe(true)
    for (const s of r.seen.filter((x) => x.url.startsWith(ISSUER))) expect(s.headers.authorization).toBeUndefined()
    expect(r.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
  })

  test('failure messages never contain the token', async () => {
    for (const status of [401, 403, 503, 500]) {
      const r = rig({ debug: true, routes: { [`GET ${API}/me`]: { status, json: { detail: TOKEN } } } })
      const e = await failure(findLines(r.deps, TOKEN))
      expect(`${e.message} ${e.detail ?? ''} ${e.name}`).not.toContain('SIGNATURE-PART')
    }
  })
})
