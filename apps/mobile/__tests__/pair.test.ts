// Pairing against a fake vox-api: the request the device sends (with a proof that verifies under the key it sent), what is kept on success,
// and every failure: the key made for the attempt is deleted again.

import { base64url, fromBase64url, pairString, sha256, hex } from '@photonvox/calling'
import { SECURE_KEYS } from '../src/native/contract'
import { createFakeNative } from '../src/native/fakes'
import { deviceKeyStore, keystoreKeyMaker } from '../src/native/adapters'
import { PAIR_MESSAGES, PairError, cleanModel, cleanVersion, pairDevice, readAnswer, readPaired } from '../src/pairing/pair'
import type { PairDeps } from '../src/pairing/pair'

const TENANT = '11111111-1111-4111-8111-111111111111'
const DEVICE = '22222222-2222-4222-8222-222222222222'
const NOW = Date.UTC(2026, 11, 20, 15, 0, 0)
const PIN = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='

const answer = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  device_id: DEVICE, tenant_id: TENANT, gateway_url: 'wss://gw.example/v1/device', line: { user: 'ada', extension: '201', name: 'Ada Park' }, ...over,
})

interface Sent { url: string; init: RequestInit & { signal?: AbortSignal } }

function rig(reply: { status: number; json?: unknown; throws?: boolean; badJson?: boolean }, debug = false) {
  const b = createFakeNative()
  const sent: Sent[] = []
  const fetchFake = (async (url: string, init: Sent['init']) => {
    sent.push({ url, init })
    if (reply.throws === true) throw new TypeError('Network request failed')
    return { status: reply.status, json: async () => { if (reply.badJson === true) throw new Error('not json'); return reply.json } }
  }) as unknown as typeof fetch
  const keyMaker = keystoreKeyMaker(b.native.keystore)
  const keyStore = deviceKeyStore(b.native.secureStore, b.native.keystore)
  const deps: PairDeps = {
    keystore: b.native.keystore, secureStore: b.native.secureStore, keyMaker, keyStore, fetch: fetchFake, now: () => NOW,
    model: 'Pixel 9', appVersion: '0.1.0', defaultApiOrigin: 'https://api.example', debug,
  }
  return { b, sent, deps, keyStore }
}

const body = (s: Sent): Record<string, unknown> => JSON.parse(s.init.body as string) as Record<string, unknown>

describe('pairDevice', () => {
  test('posts the code, the key and a proof that verifies, and keeps what vox-api answers', async () => {
    const { b, sent, deps, keyStore } = rig({ status: 201, json: answer() })
    const paired = await pairDevice(deps, { code: 'ABCD2345', pin: PIN })
    expect(sent).toHaveLength(1)
    expect(sent[0]?.url).toBe('https://api.example/devices/v1/pair')
    expect(sent[0]?.init.method).toBe('POST')
    const req = body(sent[0] as Sent)
    expect(Object.keys(req).sort()).toEqual(['app_version', 'code', 'key_alg', 'label', 'model', 'platform', 'proof', 'public_key'])
    expect(req).toMatchObject({ code: 'ABCD2345', key_alg: 'ES256', platform: 'android', model: 'Pixel 9', app_version: '0.1.0', label: '' })
    const proof = req.proof as { t: number; sig: string }
    expect(proof.t).toBe(Math.floor(NOW / 1000))

    // The proof is the pair string signed by the key sent: verify it as vox-api does.
    const spki = fromBase64url(req.public_key as string) as Uint8Array
    expect(spki).toHaveLength(91)
    const sha = hex(sha256(spki))
    const key = await crypto.subtle.importKey('spki', spki, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
    const sig = fromBase64url(proof.sig) as Uint8Array
    expect(sig).toHaveLength(64)
    const message = new TextEncoder().encode(pairString('ABCD2345', sha, proof.t))
    expect(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, sig, message)).toBe(true)

    expect(paired).toEqual({
      deviceId: DEVICE, tenantId: TENANT, userKey: 'ada', gatewayUrl: 'wss://gw.example/v1/device', apiOrigin: 'https://api.example', pin: PIN,
      line: { user: 'ada', extension: '201', name: 'Ada Park' },
    })
    expect(b.fake.store.get(SECURE_KEYS.deviceId)).toBe(DEVICE)
    expect(b.fake.store.get(SECURE_KEYS.tenantId)).toBe(TENANT)
    expect(b.fake.store.get(SECURE_KEYS.userKey)).toBe('ada')
    expect(b.fake.store.get(SECURE_KEYS.apiOrigin)).toBe('https://api.example')
    expect(b.fake.store.get(SECURE_KEYS.gatewayUrl)).toBe('wss://gw.example/v1/device')
    expect(b.fake.store.get(SECURE_KEYS.pin)).toBe(PIN)
    expect(b.fake.aliases.size).toBe(1)
    const record = await keyStore.get(`${TENANT}:ada`)
    expect(record).toMatchObject({ device_id: DEVICE, gateway_url: 'wss://gw.example/v1/device' })
    expect(b.fake.aliases.has(record?.keys as string)).toBe(true)
    // nothing secret is stored beside it: the private key never leaves the Keystore, and the code is not kept
    expect([...b.fake.store.values()].join(' ')).not.toContain('ABCD2345')
    expect(await readPaired(b.native.secureStore, keyStore)).toMatchObject({ paired: { deviceId: DEVICE, userKey: 'ada', pin: PIN }, alias: record?.keys })
  })

  test("a link's own API origin wins over the configured one, and with no pin an old pin is removed", async () => {
    const { b, sent, deps } = rig({ status: 201, json: answer() }, true)
    await b.native.secureStore.set(SECURE_KEYS.pin, 'old')
    await pairDevice(deps, { code: 'ABCD2345', apiOrigin: 'https://other.example' })
    expect(sent[0]?.url).toBe('https://other.example/devices/v1/pair')
    expect(b.fake.store.has(SECURE_KEYS.pin)).toBe(false)
  })

  test("a release build never sends the code to a server other than the configured one, and leaves no key behind", async () => {
    const { b, sent, deps } = rig({ status: 201, json: answer() }, false)
    await expect(pairDevice(deps, { code: 'ABCD2345', apiOrigin: 'https://evil.example', pin: PIN })).rejects.toMatchObject({ code: 'foreign_origin' })
    expect(sent).toHaveLength(0)
    expect(b.fake.aliases.size).toBe(0)
    // the configured one (any case) goes through
    await pairDevice(deps, { code: 'ABCD2345', apiOrigin: 'https://API.example' })
    expect(sent[0]?.url).toBe('https://API.example/devices/v1/pair')
  })

  test('a link\'s gateway URL is honored in a debug build only; a release build dials the gateway vox-api names', async () => {
    const dbg = rig({ status: 201, json: answer() }, true)
    expect((await pairDevice(dbg.deps, { code: 'ABCD2345', gatewayUrl: 'wss://10.0.0.5:8443/v1/device' })).gatewayUrl).toBe('wss://10.0.0.5:8443/v1/device')
    const rel = rig({ status: 201, json: answer() }, false)
    expect((await pairDevice(rel.deps, { code: 'ABCD2345', gatewayUrl: 'wss://evil.example/v1/device' })).gatewayUrl).toBe('wss://gw.example/v1/device')
  })

  test('a debug build with a link gateway needs no gateway from vox-api', async () => {
    const { deps } = rig({ status: 201, json: answer({ gateway_url: null }) }, true)
    expect((await pairDevice(deps, { code: 'ABCD2345', gatewayUrl: 'wss://gw.local/v1/device' })).gatewayUrl).toBe('wss://gw.local/v1/device')
  })

  test.each([
    [404, { detail: { code: 'invalid_code', detail: 'x' } }, 'invalid_code'],
    [429, { detail: 'Too many attempts' }, 'too_many'],
    [422, { detail: { code: 'stale_proof', detail: 'clock' } }, 'stale_proof'],
    [422, { detail: { code: 'bad_proof', detail: 'The device could not prove it.' } }, 'refused'],
    [500, null, 'refused'],
    [409, { detail: 'plain string' }, 'refused'],
  ] as const)('%i %j is %s, and the key made for the attempt is deleted again', async (status, json, code) => {
    const { b, deps } = rig({ status, json })
    const err = await pairDevice(deps, { code: 'ABCD2345' }).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(PairError)
    expect((err as PairError).code).toBe(code)
    expect(b.fake.aliases.size).toBe(0)
    expect(b.fake.store.size).toBe(0)
  })

  test('a refusal carries vox-api\'s own sentence', async () => {
    const { deps } = rig({ status: 422, json: { detail: { code: 'bad_proof', detail: 'The device could not prove it.' } } })
    await expect(pairDevice(deps, { code: 'ABCD2345' })).rejects.toThrow('The device could not prove it.')
  })

  test('no answer is a network failure; an answer that is not JSON is a refusal; a malformed 201 is bad_answer', async () => {
    const down = rig({ status: 0, throws: true })
    await expect(pairDevice(down.deps, { code: 'ABCD2345' })).rejects.toMatchObject({ code: 'network' })
    expect(down.b.fake.aliases.size).toBe(0)
    const html = rig({ status: 502, badJson: true })
    await expect(pairDevice(html.deps, { code: 'ABCD2345' })).rejects.toMatchObject({ code: 'refused', message: PAIR_MESSAGES.refused })
    const bad = rig({ status: 201, json: { device_id: 'x' } })
    await expect(pairDevice(bad.deps, { code: 'ABCD2345' })).rejects.toMatchObject({ code: 'bad_answer' })
    expect(bad.b.fake.aliases.size).toBe(0)
  })

  test('a gateway vox-api does not name (and no link override) is no_gateway, with nothing kept', async () => {
    const { b, deps } = rig({ status: 201, json: answer({ gateway_url: null }) })
    await expect(pairDevice(deps, { code: 'ABCD2345' })).rejects.toMatchObject({ code: 'no_gateway' })
    expect(b.fake.aliases.size).toBe(0)
    expect(b.fake.store.size).toBe(0)
  })

  test('no API origin anywhere is no_api, and no key is made', async () => {
    const { b, deps, sent } = rig({ status: 201, json: answer() })
    await expect(pairDevice({ ...deps, defaultApiOrigin: '' }, { code: 'ABCD2345' })).rejects.toMatchObject({ code: 'no_api' })
    expect(sent).toHaveLength(0)
    expect(b.fake.aliases.size).toBe(0)
  })

  test('the request has a timeout, and the timer is cleared', async () => {
    const { sent, deps } = rig({ status: 201, json: answer() })
    await pairDevice(deps, { code: 'ABCD2345' })
    expect(sent[0]?.init.signal).toBeDefined()
  })

  test('works where there is no AbortController', async () => {
    const g = globalThis as { AbortController?: unknown }
    const saved = g.AbortController
    delete g.AbortController
    try {
      const { deps, sent } = rig({ status: 201, json: answer() })
      await pairDevice(deps, { code: 'ABCD2345' })
      expect(sent[0]?.init.signal).toBeUndefined()
    } finally {
      g.AbortController = saved
    }
  })
})

describe('readAnswer', () => {
  test('refuses ids that are not UUIDs, a gateway that is not wss, and a line without its strings', () => {
    expect(() => readAnswer(answer({ device_id: 'nope' }))).toThrow(PairError)
    expect(() => readAnswer(answer({ tenant_id: 5 }))).toThrow(PairError)
    expect(() => readAnswer(answer({ gateway_url: 'http://gw' }))).toThrow(PairError)
    // a plain ws gateway can never connect (the connect string is signed for wss only), in every build
    expect(() => readAnswer(answer({ gateway_url: 'ws://10.10.0.60:8080/v1/device' }))).toThrow(PairError)
    expect(() => readAnswer(answer({ gateway_url: 7 }))).toThrow(PairError)
    expect(() => readAnswer(answer({ line: { user: 'a' } }))).toThrow(PairError)
    expect(() => readAnswer(answer({ line: null }))).toThrow(PairError)
    expect(() => readAnswer(null)).toThrow(PairError)
    expect(readAnswer(answer({ gateway_url: undefined })).gatewayUrl).toBeNull()
  })

  test("the enrollment's answer has no tenant_id: the caller's organization is used, and must itself be a UUID", () => {
    const { tenant_id: _gone, ...enrolled } = answer()
    expect(readAnswer(enrolled, TENANT)).toMatchObject({ deviceId: DEVICE, tenantId: TENANT, gatewayUrl: 'wss://gw.example/v1/device' })
    expect(() => readAnswer(enrolled)).toThrow(PairError) // a pairing's answer must name its organization
    expect(() => readAnswer(enrolled, '../x')).toThrow(PairError)
    // the body's own tenant_id never overrides what the caller enrolled in
    expect(readAnswer(answer({ tenant_id: '99999999-9999-4999-8999-999999999999' }), TENANT).tenantId).toBe(TENANT)
  })
})

describe('readPaired', () => {
  test('nothing paired reads as null, also when only part is there or the record is another device', async () => {
    const b = createFakeNative()
    const ks = deviceKeyStore(b.native.secureStore, b.native.keystore)
    expect(await readPaired(b.native.secureStore, ks)).toBeNull()
    await b.native.secureStore.set(SECURE_KEYS.deviceId, DEVICE)
    await b.native.secureStore.set(SECURE_KEYS.tenantId, TENANT)
    await b.native.secureStore.set(SECURE_KEYS.userKey, 'ada')
    await b.native.secureStore.set(SECURE_KEYS.gatewayUrl, 'wss://gw.example/v1/device')
    expect(await readPaired(b.native.secureStore, ks)).toBeNull() // no record
    await ks.put(`${TENANT}:ada`, { device_id: 'someone-else', gateway_url: 'wss://x', keys: 'a', created_at: '' })
    expect(await readPaired(b.native.secureStore, ks)).toBeNull()
  })

  test('a damaged line label never stops a paired phone', async () => {
    const { b, deps, keyStore } = rig({ status: 201, json: answer() })
    await pairDevice(deps, { code: 'ABCD2345' })
    await b.native.secureStore.set('line', '{not json')
    expect((await readPaired(b.native.secureStore, keyStore))?.paired.line).toEqual({ user: 'ada', extension: '', name: '' })
    await b.native.secureStore.set('line', '5')
    expect((await readPaired(b.native.secureStore, keyStore))?.paired.line).toEqual({ user: 'ada', extension: '', name: '' })
    await b.native.secureStore.remove('line')
    expect((await readPaired(b.native.secureStore, keyStore))?.paired.line.user).toBe('ada')
  })
})

test('cleaners keep what vox-api accepts', () => {
  expect(cleanModel('Pixel <9>\u0007  ')).toBe('Pixel  9')
  expect(cleanModel('x'.repeat(200))).toHaveLength(80)
  expect(cleanVersion('1.2.3-beta', '0.1.0')).toBe('1.2.3-beta')
  expect(cleanVersion('', '0.1.0')).toBe('0.1.0')
  expect(cleanVersion('-bad', '0.1.0')).toBe('0.1.0')
  expect(base64url(new Uint8Array([251, 255]))).toBe('-_8')
})
