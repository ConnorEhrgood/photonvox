// The PhotonID (Zitadel) side of the in-app sign-in, by hand: discovery, the authorize URL, the callback and the code exchange (Authorization
// Code with PKCE, RFC 7636, the system browser and a custom-scheme redirect, RFC 8252). Nothing here stores anything or calls vox-api, and no
// message carries a token, a code or a server's own words.

import type { SignInConfig } from '../config'
import { SIGNIN_MESSAGES } from '../ui/text'
import type { SignInFailure } from '../ui/text'

export type { SignInFailure } from '../ui/text'
export { SIGNIN_MESSAGES } from '../ui/text'

/**
 * Where PhotonID hands the browser back to the app when the build names no verified link (registered on the PhotonVox Android client; one slash, no
 * host). Any app on the phone can claim this scheme too: PKCE makes a stolen answer useless, but not a sign-in another app starts as PhotonVox. A
 * build with `photonvox.oidcRedirectHost` uses an https link instead, which Android gives to this app alone (December audit, APP-16).
 */
export const REDIRECT_URI = 'com.photonind.vox:/auth/callback'
const redirectOf = (cfg: SignInConfig): string => cfg.redirect ?? REDIRECT_URI

export class SignInError extends Error {
  override readonly name = 'SignInError'
  constructor(readonly code: SignInFailure, message: string = SIGNIN_MESSAGES[code], /** Extra for a debug build's screen (an audience list, never a token). */ readonly detail?: string) {
    super(message)
  }
}

export interface Endpoints {
  authorization: string
  token: string
}

/** `scheme://host[:port]` of an http(s) URL, lowercased; null for anything else (user info, a bad host, another scheme). */
export function originOf(url: string): string | null {
  const m = /^(https?):\/\/([^/?#@\s]+)(?:[/?#]|$)/iu.exec(url)
  return m === null ? null : `${(m[1] as string).toLowerCase()}://${(m[2] as string).toLowerCase()}`
}

const trimSlash = (s: string): string => s.replace(/\/+$/u, '')

interface Reply {
  status: number
  json: unknown
}

/** One request with a timeout. A failure to get an answer is `network`; the body is read as JSON when it is (else null). */
export async function exchange(fetchFn: typeof fetch, url: string, init: RequestInit, timeoutMs: number): Promise<Reply> {
  const controller = typeof AbortController === 'function' ? new AbortController() : undefined
  const timer = controller === undefined ? undefined : setTimeout(() => controller.abort(), timeoutMs)
  try {
    const res = await fetchFn(url, { ...init, ...(controller === undefined ? {} : { signal: controller.signal }) })
    let json: unknown = null
    try {
      json = await res.json()
    } catch {
      json = null
    }
    return { status: res.status, json }
  } catch {
    throw new SignInError('network')
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}

const isString = (v: unknown): v is string => typeof v === 'string'

/**
 * PhotonID's own settings: `GET {issuer}/.well-known/openid-configuration`. Both endpoints must be https (http in a debug build) and on the
 * issuer's origin, and the document must name the same issuer: a page that says otherwise is never followed.
 */
export async function discover(fetchFn: typeof fetch, issuer: string, debug: boolean, timeoutMs = 10_000): Promise<Endpoints> {
  const { status, json } = await exchange(fetchFn, `${trimSlash(issuer)}/.well-known/openid-configuration`, { method: 'GET', headers: { accept: 'application/json' } }, timeoutMs)
  const doc = json as Record<string, unknown> | null
  if (status !== 200 || doc === null || typeof doc !== 'object') throw new SignInError('bad_discovery')
  const origin = originOf(issuer)
  const good = (u: unknown): u is string => isString(u) && originOf(u) === origin && (debug ? /^https?:\/\//iu.test(u) : /^https:\/\//iu.test(u))
  if (!isString(doc.issuer) || trimSlash(doc.issuer) !== trimSlash(issuer) || !good(doc.authorization_endpoint) || !good(doc.token_endpoint)) {
    throw new SignInError('bad_discovery')
  }
  return { authorization: doc.authorization_endpoint, token: doc.token_endpoint }
}

const enc = encodeURIComponent

/** The address the browser opens. `prompt=login`: a shared phone's browser may hold someone else's PhotonID session, which must never enroll silently. */
export function authorizeUrl(cfg: SignInConfig, endpoints: Endpoints, state: string, challenge: string): string {
  const q: Array<[string, string]> = [
    ['response_type', 'code'],
    ['client_id', cfg.clientId],
    ['redirect_uri', redirectOf(cfg)],
    ['scope', `openid urn:zitadel:iam:org:project:id:${cfg.project}:aud`],
    ['state', state],
    ['code_challenge', challenge],
    ['code_challenge_method', 'S256'],
    ['prompt', 'login'],
  ]
  const sep = endpoints.authorization.includes('?') ? '&' : '?'
  return `${endpoints.authorization}${sep}${q.map(([k, v]) => `${enc(k)}=${enc(v)}`).join('&')}`
}

/**
 * Whether `url` is the sign-in's redirect, whatever its query says. A build with a verified link takes that link only: an answer through the scheme any
 * app can use is then nobody's.
 */
export function isCallback(url: string, redirect: string = REDIRECT_URI): boolean {
  if (redirect === REDIRECT_URI) return /^com\.photonind\.vox:(?:\/|\/\/\/)auth\/callback(?:\?|#|$)/iu.test(url)
  const m = /^(https:\/\/[^/?#]+)(\/[^?#]*)?(?:\?|#|$)/iu.exec(url)
  return m !== null && `${(m[1] as string).toLowerCase()}${m[2] ?? ''}` === redirect
}

function decode(v: string): string | null {
  try {
    return decodeURIComponent(v.replace(/\+/gu, ' '))
  } catch {
    return null
  }
}

/** The query of the callback as a map; null when a name repeats or an escape is bad. Hermes' URL class is incomplete, so this is by hand. */
function queryOf(url: string, redirect: string): Map<string, string> | null {
  const m = isCallback(url, redirect) ? /^[^?#]*\?([^#]*)(?:#.*)?$/u.exec(url) : null
  if (m === null) return null
  const out = new Map<string, string>()
  for (const part of (m[1] as string).split('&')) {
    if (part === '') continue
    const i = part.indexOf('=')
    const k = decode(i < 0 ? part : part.slice(0, i))
    const v = decode(i < 0 ? '' : part.slice(i + 1))
    if (k === null || v === null || out.has(k)) return null
    out.set(k, v)
  }
  return out
}

/**
 * The authorization code in the callback, after the checks: the state is the one this sign-in made (compared first, before anything in the
 * answer is believed), and an `error` is told apart as cancelled or denied. Throws SignInError for everything else.
 */
export function parseCallback(url: string, expectedState: string, redirect: string = REDIRECT_URI): { code: string } {
  const q = queryOf(url, redirect)
  if (q === null) throw new SignInError('bad_callback')
  if (q.get('state') !== expectedState) throw new SignInError('state_mismatch')
  const error = q.get('error')
  if (error !== undefined) {
    if (error === 'access_denied') throw new SignInError('cancelled')
    if (error === 'invalid_client' || error === 'unauthorized_client') throw new SignInError('not_set_up')
    throw new SignInError('denied')
  }
  const code = q.get('code')
  if (code === undefined || code === '' || code.length > 2000) throw new SignInError('bad_callback')
  return { code }
}

/** The form body of the token request. */
export function tokenBody(cfg: SignInConfig, code: string, verifier: string): string {
  return [
    ['grant_type', 'authorization_code'], ['code', code], ['redirect_uri', redirectOf(cfg)], ['client_id', cfg.clientId], ['code_verifier', verifier],
  ].map(([k, v]) => `${enc(k as string)}=${enc(v as string)}`).join('&')
}

/** Trades the code for an access token (no client secret: PKCE). Only the access token is read; an id token is ignored. */
export async function exchangeCode(fetchFn: typeof fetch, tokenEndpoint: string, cfg: SignInConfig, code: string, verifier: string, timeoutMs = 15_000): Promise<string> {
  const { status, json } = await exchange(
    fetchFn, tokenEndpoint,
    { method: 'POST', headers: { 'content-type': 'application/x-www-form-urlencoded', accept: 'application/json' }, body: tokenBody(cfg, code, verifier) },
    timeoutMs,
  )
  const o = (json ?? {}) as Record<string, unknown>
  if (status === 200 && isString(o.access_token) && o.access_token !== '') return o.access_token
  if (status === 400 || status === 401) {
    if (o.error === 'invalid_grant') throw new SignInError('expired')
    if (o.error === 'invalid_client' || o.error === 'unauthorized_client') throw new SignInError('not_set_up')
  }
  throw new SignInError('token_failed')
}

/**
 * For a debug build's screen only: the `aud` list and client id a token carries, read from its payload (never the token). It is how a missing
 * audience scope or an unregistered client is seen at a glance.
 */
export function describeToken(token: string): string {
  try {
    const part = token.split('.')[1]
    if (part === undefined) return 'the token is not a JWT (PhotonID may be handing out opaque tokens)'
    const b64 = part.replace(/-/gu, '+').replace(/_/gu, '/')
    const bin = typeof atob === 'function' ? atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4)) : ''
    const text = decodeURIComponent(bin.split('').map((c) => `%${c.charCodeAt(0).toString(16).padStart(2, '0')}`).join(''))
    const claims = JSON.parse(text) as { aud?: unknown; client_id?: unknown; azp?: unknown }
    const aud = Array.isArray(claims.aud) ? claims.aud.map(String).join(',') : String(claims.aud ?? '')
    return `aud ${aud === '' ? '(none)' : aud}; client ${String(claims.client_id ?? claims.azp ?? '(none)')}`
  } catch {
    return 'the token could not be read'
  }
}
