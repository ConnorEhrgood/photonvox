// Pairing sign-in (docs/A1-PLAN.md §7.3, api/app/routes/devices.py `POST /devices/v1/pair`): the code, a new device key made in the Android
// Keystore (never leaves it) and its proof of possession (the pair string, signed). vox-api answers `{device_id, tenant_id, gateway_url,
// line: {user, extension, name}}`, and the app keeps those. Every failure of the code itself is the same 404, so nothing says why.

import { PUSH_TOKEN, base64url, pairProof, slotOf, tokenSha256 } from '@photonvox/calling'
import type { KeyMaker, KeyStore } from '@photonvox/calling'
import { SECURE_KEYS } from '../native/contract'
import type { PVKeystore, PVSecureStore } from '../native/contract'
import { cleanGatewayUrl, sameOrigin } from './link'
import type { PairInput } from './link'

/** The extra keys the app keeps in PVSecureStore (SECURE_KEYS has the contract's). All of them go with `clear()`. */
export const APP_KEYS = {
  /** `{user, extension, name}`: the line the device is paired to, for the screens. */
  line: 'line',
  /** '1' while "Stay connected" is on. */
  stayConnected: 'stay_connected',
  /** The SHA-256 (hex) of the FCM token vox-api last accepted for this device: the token itself is kept nowhere but Firebase and the server. */
  pushSent: 'push_sent',
  /** `{state, verifier, issuer, tokenEndpoint, startedAt}` while a PhotonID sign-in waits in the browser (src/auth/signin.ts); gone once used. */
  signInPending: 'signin_pending',
  /** `{version, at}`: which 911 notice the person confirmed on this phone, and when (src/emergency/notice.ts). */
  emergencyNotice: 'emergency_notice',
  /** The address a 911 call from this line sends, as vox-api last said it. */
  emergencyAddress: 'emergency_address',
  /** `{problems, at}`: the "can this phone ring" result vox-api was last told (src/calling/ring.ts). */
  ringReported: 'ring_reported',
  /** '1' once the person said "Not now" to switching off Android's pause of unused apps (Settings goes on saying it). */
  unusedLater: 'unused_later',
  /** The calls Recents lists (the newest 100), so that a missed call is still there after a restart. */
  recents: 'recents',
  /** What waits to be told to vox-api (src/calling/reports.ts). */
  reports: 'reports',
} as const

export interface Line {
  user: string
  extension: string
  name: string
}

/** What a paired device is: the answer of vox-api and the pin the link carried. */
export interface Paired {
  deviceId: string
  tenantId: string
  userKey: string
  gatewayUrl: string
  apiOrigin: string
  pin?: string
  line: Line
}

export type PairFailure =
  | 'no_api' // no API origin is configured and the link named none
  | 'foreign_origin' // a release build was given a server other than the configured one (the hub's parse refuses it first; this is the backstop)
  | 'invalid_code' // 404: wrong, used, expired or canceled; the same answer for all
  | 'too_many' // 429
  | 'stale_proof' // 422: the phone's clock is more than five minutes off
  | 'refused' // another refusal vox-api made (422 bad_proof, 409 ...): `detail` says it
  | 'no_gateway' // vox-api paired the device but named no gateway for it
  | 'network' // no answer
  | 'bad_answer' // an answer that is not in the contract's form

export class PairError extends Error {
  override readonly name = 'PairError'
  constructor(readonly code: PairFailure, message: string) {
    super(message)
  }
}

export const PAIR_MESSAGES: Record<PairFailure, string> = {
  no_api: 'No server is set. Open the pairing link your admin gave you, or set the server in Developer settings.',
  foreign_origin: "That link names a different server than this app is set up for, so it can't be used.",
  invalid_code: "That code isn't valid. Ask your admin for a new one.",
  too_many: 'Too many tries. Wait a minute and try again.',
  stale_proof: "This phone's clock is more than five minutes off. Check its date and time, then try again.",
  refused: "The server wouldn't pair this phone.",
  no_gateway: "Pairing worked, but this phone system can't take calls from the app yet. Ask your admin.",
  network: "Couldn't reach the server. Check the connection and try again.",
  bad_answer: "The server's answer wasn't what this app expects.",
}

export interface PairDeps {
  keystore: PVKeystore
  secureStore: PVSecureStore
  keyMaker: KeyMaker<string>
  keyStore: KeyStore<string>
  fetch: typeof fetch
  /** Unix milliseconds. */
  now: () => number
  /** The phone's model and the app's version, as vox-api's form takes them. */
  model: string
  appVersion: string
  /** The configured API origin when the link names none. */
  defaultApiOrigin: string
  debug: boolean
  timeoutMs?: number
  /** The FCM token PVPush has now, sent with the pairing as `push` (null: Firebase is not configured, or no token yet). */
  pushToken?: string | null
}

const SAFE_MODEL = /[\u0000-\u001f\u007f<>]/gu

/** vox-api's `model` form: no control characters or angle brackets, 80 characters. */
export const cleanModel = (m: string): string => m.replace(SAFE_MODEL, ' ').trim().slice(0, 80)

/** vox-api's `app_version` form: `^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$`. */
export function cleanVersion(v: string, fallback: string): string {
  const t = v.trim()
  return /^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$/u.test(t) ? t : fallback
}

/** A token the contract takes (`^[A-Za-z0-9_:-]{20,1000}$`): anything else is not sent. */
export const pushable = (t: string | null | undefined): t is string => typeof t === 'string' && PUSH_TOKEN.test(t)

const isString = (v: unknown): v is string => typeof v === 'string'
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u

/**
 * The 201 body, checked: ids in UUID form, a wss gateway, the line's three strings. The enrollment's answer (PhotonID sign-in) has no
 * `tenant_id`: the caller passes the organization it enrolled in as `tenantId`, and it is used (a `tenant_id` in the body is then ignored).
 */
export function readAnswer(body: unknown, tenantId?: string): { deviceId: string; tenantId: string; gatewayUrl: string | null; line: Line } {
  const b = body as Record<string, unknown> | null
  const line = (b?.line ?? null) as Record<string, unknown> | null
  if (
    b === null || typeof b !== 'object' || !isString(b.device_id) || !UUID.test(b.device_id) ||
    (tenantId === undefined ? !isString(b.tenant_id) || !UUID.test(b.tenant_id) : !UUID.test(tenantId)) ||
    line === null || typeof line !== 'object' || !isString(line.user) || !isString(line.extension) || !isString(line.name)
  ) {
    throw new PairError('bad_answer', PAIR_MESSAGES.bad_answer)
  }
  let gatewayUrl: string | null = null
  if (b.gateway_url !== null && b.gateway_url !== undefined) {
    gatewayUrl = isString(b.gateway_url) ? cleanGatewayUrl(b.gateway_url) : null
    if (gatewayUrl === null) throw new PairError('bad_answer', PAIR_MESSAGES.bad_answer)
  }
  return { deviceId: b.device_id, tenantId: tenantId ?? (b.tenant_id as string), gatewayUrl, line: { user: line.user, extension: line.extension, name: line.name } }
}

async function post(d: PairDeps, url: string, body: unknown): Promise<{ status: number; json: unknown }> {
  const controller = typeof AbortController === 'function' ? new AbortController() : undefined
  const timer = controller === undefined ? undefined : setTimeout(() => controller.abort(), d.timeoutMs ?? 15_000)
  try {
    const res = await d.fetch(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json', accept: 'application/json' },
      body: JSON.stringify(body),
      ...(controller === undefined ? {} : { signal: controller.signal }),
    })
    let json: unknown = null
    try {
      json = await res.json()
    } catch {
      json = null
    }
    return { status: res.status, json }
  } catch {
    throw new PairError('network', PAIR_MESSAGES.network)
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}

/** The refusal vox-api's body carries: `{detail: {code, detail}}`. */
export function refusal(json: unknown): { code: string; detail: string } {
  const d = (json as { detail?: unknown } | null)?.detail
  if (d !== null && typeof d === 'object') {
    const o = d as { code?: unknown; detail?: unknown }
    return { code: isString(o.code) ? o.code : '', detail: isString(o.detail) ? o.detail : '' }
  }
  return { code: '', detail: '' }
}

/**
 * Pairs this phone. A new key is made, proved and sent; on any failure the key is deleted again (no orphan stays in the Keystore). On
 * success the device record, the ids, the origin, the gateway URL and the pin are kept, and the result says what was kept.
 */
export async function pairDevice(d: PairDeps, input: PairInput): Promise<Paired> {
  const apiOrigin = input.apiOrigin ?? d.defaultApiOrigin
  if (apiOrigin === '') throw new PairError('no_api', PAIR_MESSAGES.no_api)
  // The pairing code goes to this server, so in a release build it can only be the configured one, whoever built `input`.
  if (!d.debug && input.apiOrigin !== undefined && !sameOrigin(input.apiOrigin, d.defaultApiOrigin)) {
    throw new PairError('foreign_origin', PAIR_MESSAGES.foreign_origin)
  }
  const alias = await d.keyMaker.generate()
  try {
    const signer = await d.keyMaker.signer(alias)
    const proof = await pairProof(signer, input.code, Math.floor(d.now() / 1000))
    const { status, json } = await post(d, `${apiOrigin}/devices/v1/pair`, {
      code: proof.code,
      public_key: base64url(signer.publicKeySpki()),
      key_alg: 'ES256',
      platform: 'android',
      model: cleanModel(d.model),
      app_version: d.appVersion,
      label: '',
      proof: { t: proof.t, sig: proof.sig },
      ...(pushable(d.pushToken) ? { push: { kind: 'fcm', token: d.pushToken } } : {}),
    })
    if (status === 429) throw new PairError('too_many', PAIR_MESSAGES.too_many)
    if (status === 404) throw new PairError('invalid_code', PAIR_MESSAGES.invalid_code)
    if (status === 422 && refusal(json).code === 'stale_proof') throw new PairError('stale_proof', PAIR_MESSAGES.stale_proof)
    if (status !== 201) {
      const r = refusal(json)
      throw new PairError('refused', r.detail !== '' ? r.detail : PAIR_MESSAGES.refused)
    }
    const answer = readAnswer(json)
    // A link's gateway URL is for demos and dev stacks (debug builds); a release build dials the one vox-api names (D9).
    const gatewayUrl = (d.debug ? input.gatewayUrl : undefined) ?? answer.gatewayUrl
    if (gatewayUrl === null || gatewayUrl === undefined) throw new PairError('no_gateway', PAIR_MESSAGES.no_gateway)
    const paired: Paired = {
      deviceId: answer.deviceId,
      tenantId: answer.tenantId,
      userKey: answer.line.user,
      gatewayUrl,
      apiOrigin,
      ...(input.pin === undefined ? {} : { pin: input.pin }),
      line: answer.line,
    }
    await keepPairing(d, paired, alias)
    // vox-api took the token with the pairing: remember which one, so a later app start sends only a different one.
    if (pushable(d.pushToken)) await d.secureStore.set(APP_KEYS.pushSent, tokenSha256(d.pushToken)).catch(() => undefined)
    return paired
  } catch (e) {
    await d.keystore.deleteKey(alias).catch(() => undefined)
    throw e
  }
}

/** Writes what a pairing (or a PhotonID enrollment) gave, in one place (the hub reads exactly these). */
export async function keepPairing(d: Pick<PairDeps, 'secureStore' | 'keyStore' | 'now'>, p: Paired, alias: string): Promise<void> {
  const s = d.secureStore
  await d.keyStore.put(slotOf(p.tenantId, p.userKey), { device_id: p.deviceId, gateway_url: p.gatewayUrl, keys: alias, created_at: new Date(d.now()).toISOString() })
  await s.set(SECURE_KEYS.deviceId, p.deviceId)
  await s.set(SECURE_KEYS.tenantId, p.tenantId)
  await s.set(SECURE_KEYS.userKey, p.userKey)
  await s.set(SECURE_KEYS.apiOrigin, p.apiOrigin)
  await s.set(SECURE_KEYS.gatewayUrl, p.gatewayUrl)
  if (p.pin === undefined) await s.remove(SECURE_KEYS.pin)
  else await s.set(SECURE_KEYS.pin, p.pin)
  await s.set(APP_KEYS.line, JSON.stringify(p.line))
}

/** The paired device as the secure store holds it, or null when there is none (or it is half there: then it is not a pairing). */
export async function readPaired(secureStore: PVSecureStore, keyStore: KeyStore<string>): Promise<{ paired: Paired; alias: string } | null> {
  const [deviceId, tenantId, userKey, apiOrigin, gatewayUrl, pin, line] = await Promise.all([
    secureStore.get(SECURE_KEYS.deviceId), secureStore.get(SECURE_KEYS.tenantId), secureStore.get(SECURE_KEYS.userKey),
    secureStore.get(SECURE_KEYS.apiOrigin), secureStore.get(SECURE_KEYS.gatewayUrl), secureStore.get(SECURE_KEYS.pin), secureStore.get(APP_KEYS.line),
  ])
  if (deviceId === null || tenantId === null || userKey === null || gatewayUrl === null) return null
  const record = await keyStore.get(slotOf(tenantId, userKey))
  if (record === undefined || record.device_id !== deviceId) return null
  let parsed: Line = { user: userKey, extension: '', name: '' }
  try {
    const l = JSON.parse(line ?? 'null') as Partial<Line> | null
    if (l !== null && typeof l === 'object') parsed = { user: l.user ?? userKey, extension: l.extension ?? '', name: l.name ?? '' }
  } catch {
    // the label is cosmetic
  }
  return {
    paired: { deviceId, tenantId, userKey, gatewayUrl: record.gateway_url, apiOrigin: apiOrigin ?? '', ...(pin === null ? {} : { pin }), line: parsed },
    alias: record.keys,
  }
}
