// The PhotonID sign-in, in steps the hub drives (docs/A3-SIGNIN.md): start (browser), finish (the callback becomes an access token), find the
// person's line(s) with that token, and enroll this phone on one. The device key authenticates everything after, as with a pairing code.
//
// The access token is used and forgotten: it is returned to the hub, which holds it in memory until the phone is enrolled, and it is never put in
// PVSecureStore, a snapshot, a log or a message. It goes only to the configured API origin (never to PhotonID, never to a URL a reply named).

import { base64url, enrollProof, fromBase64url, tokenSha256 } from '@photonvox/calling'
import type { KeyMaker, KeyStore } from '@photonvox/calling'
import type { SignInConfig } from '../config'
import type { PVDevice, PVKeystore, PVSecureStore } from '../native/contract'
import { APP_KEYS, cleanModel, keepPairing, pushable, readAnswer, refusal } from '../pairing/pair'
import type { Paired } from '../pairing/pair'
import { challengeOf, RANDOM_BYTES, verifierAndState } from './pkce'
import { SignInError, authorizeUrl, describeToken, discover, exchange, exchangeCode, originOf, parseCallback } from './oidc'
import type { SignInFailure } from './oidc'

export { isCallback } from './oidc'

export interface SignInDeps {
  device: Pick<PVDevice, 'randomBytes' | 'openBrowser'>
  keystore: PVKeystore
  secureStore: PVSecureStore
  keyMaker: KeyMaker<string>
  keyStore: KeyStore<string>
  fetch: typeof fetch
  /** Unix milliseconds. */
  now: () => number
  model: string
  appVersion: string
  config: SignInConfig
  /** vox-api's origin: the only place the access token is sent. */
  apiOrigin: string
  debug: boolean
  /** The FCM token PVPush has now (null: none). */
  pushToken?: string | null
  timeoutMs?: number
}

/** A line the person can use, found with their token. */
export interface Choice {
  tenantId: string
  userKey: string
  /** '201 Ada Park' */
  label: string
  /** The organization's name. */
  org: string
}

/** What waits in PVSecureStore while the browser is in front. */
interface Pending {
  state: string
  verifier: string
  issuer: string
  tokenEndpoint: string
  startedAt: number
}

/** A sign-in that was not finished this long after it began is dead (the person left the browser). */
export const PENDING_MS = 10 * 60 * 1000

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u
const isString = (v: unknown): v is string => typeof v === 'string'
const isObject = (v: unknown): v is Record<string, unknown> => v !== null && typeof v === 'object' && !Array.isArray(v)

// ---- start ----------------------------------------------------------------------------------------------------------------------------

/** Opens PhotonID in the browser. The pending sign-in is stored BEFORE the browser opens (Android may kill this app while it is in front). */
export async function startSignIn(d: SignInDeps): Promise<void> {
  const endpoints = await discover(d.fetch, d.config.issuer, d.debug, d.timeoutMs === undefined ? undefined : Math.min(d.timeoutMs, 10_000))
  let random: Uint8Array | null
  try {
    random = fromBase64url(await d.device.randomBytes(RANDOM_BYTES))
  } catch {
    throw new SignInError('browser')
  }
  if (random === null || random.length < RANDOM_BYTES) throw new SignInError('browser')
  const { verifier, state } = verifierAndState(random)
  const pending: Pending = { state, verifier, issuer: d.config.issuer, tokenEndpoint: endpoints.token, startedAt: d.now() }
  await d.secureStore.set(APP_KEYS.signInPending, JSON.stringify(pending)).catch(() => {
    throw new SignInError('storage')
  })
  try {
    await d.device.openBrowser(authorizeUrl(d.config, endpoints, state, challengeOf(verifier)))
  } catch {
    await d.secureStore.remove(APP_KEYS.signInPending).catch(() => undefined)
    throw new SignInError('browser')
  }
}

/** Forgets a sign-in that waits for the browser (Cancel, sign-out). */
export const dropPending = (d: Pick<SignInDeps, 'secureStore'>): Promise<void> => d.secureStore.remove(APP_KEYS.signInPending).catch(() => undefined)

async function readPending(d: SignInDeps): Promise<Pending | null> {
  let raw: string | null
  try {
    raw = await d.secureStore.get(APP_KEYS.signInPending)
  } catch {
    return null
  }
  if (raw === null) return null
  try {
    const p = JSON.parse(raw) as Record<string, unknown>
    if (isString(p.state) && isString(p.verifier) && isString(p.issuer) && isString(p.tokenEndpoint) && typeof p.startedAt === 'number') return p as unknown as Pending
  } catch {
    // falls through: a pending that cannot be read is no pending
  }
  return null
}

// ---- finish ---------------------------------------------------------------------------------------------------------------------------

/**
 * The callback URL becomes an access token. Returns null (and does nothing) when no sign-in was waiting, so a callback delivered twice, or one
 * replayed at the next cold start, is silent. The pending is deleted before anything else: one use. `begun` runs once a sign-in is known to be
 * waiting (the hub shows "Setting up your phone" from then on).
 */
export async function finishSignIn(d: SignInDeps, url: string, begun?: () => void): Promise<string | null> {
  const pending = await readPending(d)
  if (pending === null) return null
  await dropPending(d)
  begun?.()
  if (d.now() - pending.startedAt > PENDING_MS || d.now() < pending.startedAt - 60_000) throw new SignInError('expired')
  // Where the code goes is checked again against the build: a stored value is not trusted on its own.
  if (pending.issuer !== d.config.issuer || originOf(pending.tokenEndpoint) !== originOf(d.config.issuer)) throw new SignInError('expired')
  const { code } = parseCallback(url, pending.state, d.config.redirect)
  return exchangeCode(d.fetch, pending.tokenEndpoint, d.config, code, pending.verifier, d.timeoutMs === undefined ? undefined : Math.min(d.timeoutMs, 15_000))
}

// ---- find the line ----------------------------------------------------------------------------------------------------------------------

async function api(d: SignInDeps, method: string, path: string, token: string, body?: unknown): Promise<{ status: number; json: unknown }> {
  // `path` is always one this file built from a checked id, appended to the configured origin: the token goes nowhere else.
  return exchange(
    d.fetch, `${d.apiOrigin}${path}`,
    {
      method,
      headers: { authorization: `Bearer ${token}`, accept: 'application/json', ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    },
    d.timeoutMs ?? 10_000,
  )
}

/** The words for a refusal of the person's token (any of the routes): 401, 403, 503. Null for other statuses. */
function tokenRefusal(d: SignInDeps, token: string, status: number): SignInError | null {
  if (status === 401) return new SignInError('not_accepted', undefined, d.debug ? describeToken(token) : undefined)
  if (status === 403) return new SignInError('no_access')
  if (status === 503) return new SignInError('access_pending')
  return null
}

const LINE_STATES = ['not_published', 'adopted', 'no_credential', 'no_gateway'] as const
const lineFailure = (state: string): SignInFailure => ((LINE_STATES as readonly string[]).includes(state) ? (state as SignInFailure) : 'no_gateway')

/**
 * The lines this person can use from the phone: for each organization where they hold a direct, active membership with the self-service
 * capability, the `ready` lines that name a gateway. One organization failing does not fail the others. Throws SignInError, in plain words,
 * when there is none.
 */
export async function findLines(d: SignInDeps, token: string): Promise<Choice[]> {
  const me = await api(d, 'GET', '/me', token)
  const refused = tokenRefusal(d, token, me.status)
  if (refused !== null) throw refused
  const tenants = isObject(me.json) && Array.isArray(me.json.tenants) ? me.json.tenants : null
  if (me.status !== 200 || tenants === null) throw new SignInError('refused')
  const mine = tenants.filter(
    (t): t is Record<string, unknown> =>
      isObject(t) && isString(t.id) && UUID.test(t.id) && t.source === 'direct' && t.status === 'active' &&
      Array.isArray(t.capabilities) && t.capabilities.includes('vox.self.manage'),
  )
  const choices: Choice[] = []
  let failed: SignInFailure | undefined // the most telling reason when nothing is usable
  let answered = 0
  let offered = false // some organization's phone system serves the app
  for (const t of mine) {
    const tid = t.id as string
    let r: { status: number; json: unknown }
    try {
      r = await api(d, 'GET', `/tenants/${tid}/me/lines`, token)
    } catch {
      continue // this organization did not answer; the others may
    }
    const lost = tokenRefusal(d, token, r.status)
    if (lost !== null && r.status !== 403) throw lost
    const j = r.json
    if (r.status !== 200 || !isObject(j) || !Array.isArray(j.lines)) continue
    answered += 1
    if (j.gateway !== false) offered = true
    for (const l of j.lines) {
      if (!isObject(l) || !isString(l.user) || l.user === '') continue
      if (l.state === 'ready' && isString(l.device_url) && l.device_url !== '') {
        const ext = isString(l.extension) ? l.extension : ''
        const name = isString(l.name) ? l.name : ''
        choices.push({ tenantId: tid, userKey: l.user, label: `${ext} ${name}`.trim() || l.user, org: isString(t.name) ? t.name : '' })
      } else if (failed === undefined) {
        failed = lineFailure(isString(l.state) ? l.state : 'no_gateway')
      }
    }
  }
  if (choices.length > 0) return choices
  if (mine.length === 0) throw new SignInError('no_lines')
  if (answered === 0) throw new SignInError('network')
  if (failed !== undefined) throw new SignInError(failed)
  throw new SignInError(offered ? 'no_lines' : 'no_gateway')
}

// ---- enroll -----------------------------------------------------------------------------------------------------------------------------

/** vox-api's refusals of an enrollment, by `detail.code` (devices.py REFUSALS), as the person's words. */
const ENROLL_REFUSALS: Record<string, SignInFailure> = {
  too_many_devices: 'too_many_devices', not_linked: 'no_lines', organization_suspended: 'suspended', site_not_reached: 'site_not_reached',
  stale_proof: 'stale_proof', not_published: 'not_published', adopted: 'adopted', no_credential: 'no_credential', no_gateway: 'no_gateway',
}

/** Signs the device vox-api just made out again (best effort), so a phone that could not keep it does not use up one of the line's ten places. */
export const undoEnrollment = (d: SignInDeps, token: string, deviceId: string): Promise<void> =>
  api(d, 'DELETE', `/me/devices/${deviceId}`, token).then(() => undefined, () => undefined)

/**
 * Enrolls this phone on `choice` with the person's token: a new key made in the Keystore, its proof, and POST /tenants/{id}/me/devices; the
 * answer is kept exactly as a pairing's. On any failure the key is deleted again, and a device vox-api made that the phone could not keep is
 * signed out again (best effort), so the line does not lose one of its ten places.
 */
export async function enrollWithToken(d: SignInDeps, token: string, choice: Choice): Promise<Paired> {
  if (!UUID.test(choice.tenantId)) throw new SignInError('bad_answer')
  const alias = await d.keyMaker.generate()
  let enrolledId: string | undefined
  try {
    const signer = await d.keyMaker.signer(alias)
    const proof = await enrollProof(signer, choice.tenantId, choice.userKey, Math.floor(d.now() / 1000))
    const { status, json } = await api(d, 'POST', `/tenants/${choice.tenantId}/me/devices`, token, {
      user_key: choice.userKey,
      public_key: base64url(signer.publicKeySpki()),
      key_alg: 'ES256',
      platform: 'android',
      model: cleanModel(d.model),
      app_version: d.appVersion,
      label: '',
      proof: { t: proof.t, sig: proof.sig },
      ...(pushable(d.pushToken) ? { push: { kind: 'fcm', token: d.pushToken } } : {}),
    })
    if (status === 429) throw new SignInError('too_many')
    const lost = tokenRefusal(d, token, status)
    if (lost !== null && status !== 403) throw lost
    if (status !== 201) {
      const code = refusal(json).code
      throw new SignInError(ENROLL_REFUSALS[code] ?? (status === 403 ? 'no_access' : 'refused'))
    }
    const id = isObject(json) && isString(json.device_id) && UUID.test(json.device_id) ? json.device_id : undefined
    enrolledId = id
    let answer: ReturnType<typeof readAnswer>
    try {
      answer = readAnswer(json, choice.tenantId)
    } catch {
      throw new SignInError('bad_answer')
    }
    if (answer.gatewayUrl === null) throw new SignInError('no_gateway')
    const paired: Paired = {
      deviceId: answer.deviceId, tenantId: choice.tenantId, userKey: answer.line.user, gatewayUrl: answer.gatewayUrl, apiOrigin: d.apiOrigin, line: answer.line,
    }
    try {
      await keepPairing(d, paired, alias)
    } catch {
      throw new SignInError('storage')
    }
    if (pushable(d.pushToken)) await d.secureStore.set(APP_KEYS.pushSent, tokenSha256(d.pushToken)).catch(() => undefined)
    return paired
  } catch (e) {
    await d.keystore.deleteKey(alias).catch(() => undefined)
    if (enrolledId !== undefined) await undoEnrollment(d, token, enrolledId)
    throw e instanceof SignInError ? e : new SignInError('refused')
  }
}
