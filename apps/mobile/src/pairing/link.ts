// What a person gives the Pair screen: a code typed or pasted, the web app's link (`https://<web origin>/pair#<CODE>`), or the app's own
// link, which an Android app-link intent delivers and a QR code carries:
//
//   photonvox://pair?c=CODE&a=API_ORIGIN&g=GATEWAY_URL&p=SPKI_PIN        (each value percent-encoded; only `c` is required)
//
// c = the pairing code (any form normalizePairingCode takes), a = vox-api's origin, g = the gateway's wss URL (debug builds only: a release
// build dials the gateway vox-api names, D9), p = the gateway certificate's SPKI pin(s) (base64 SHA-256, as OkHttp's sha256/ pins; comma separated for a key rotation).
// Nothing here is a secret except the code, which is never logged.
//
// A link is input from outside the app (any app or page can fire the intent), so it never decides where the code goes in a release build:
// there `a` must be the origin the build (or the developer settings) already names, and so `p` can only pin that server's gateway. A debug
// build honors `a`, `g` and `p` freely (a demo or dev stack), so there the Pair screen shows the server a link names before the tap; a release
// build shows no server (the code goes only to its own). Whatever the build, a link only fills the field: nothing is sent until a tap (PairScreen).

import { normalizePairingCode } from '@photonvox/calling'

export interface PairInput {
  /** The code, normalized (8 characters of the code alphabet). */
  code: string
  apiOrigin?: string
  gatewayUrl?: string
  /** Standard base64 with padding, 32 bytes; several (key rotation) comma-joined (cleanPins, splitPins). */
  pin?: string
}

export type PairInputError = 'not_a_code' | 'bad_origin' | 'foreign_origin' | 'bad_gateway' | 'bad_pin'

export type ParsedPair = { ok: true; input: PairInput } | { ok: false; error: PairInputError }

export interface ParseOptions {
  /** A debug build: an http:// origin is allowed (the debug manifest allows cleartext), and a link's gateway URL is honored. */
  debug: boolean
  /** The API origin this build is configured for. A release build accepts a link's `a` only when it is this one. */
  apiOrigin?: string
}

const SCHEME = /^photonvox:\/\/pair\/?\?(.*)$/isu
const WEB = /^https:\/\/[^/?#\s]+\/pair\/?#(.+)$/isu

/** An origin as vox-api's is configured: scheme://host[:port], no path, no credentials. null when it is anything else. */
export function cleanOrigin(text: string, debug: boolean): string | null {
  const m = /^(https?):\/\/([A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(:[0-9]{1,5})?\/?$/u.exec(text.trim())
  if (m === null) return null
  if (m[1] === 'http' && !debug) return null
  return `${m[1]}://${m[2]}${m[3] ?? ''}`
}

/**
 * A gateway URL: wss://host[:port][/path], in every build. No credentials, query or fragment. A ws:// URL is refused here, before any code is
 * sent: the calling core signs the connect string for wss only (device/sign.ts connectHost), so a plain ws gateway can never connect.
 */
export function cleanGatewayUrl(text: string): string | null {
  const t = text.trim()
  return /^wss:\/\/([A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(:[0-9]{1,5})?(\/[A-Za-z0-9._~/-]*)?$/u.test(t) ? t : null
}

/** A pin as base64 or base64url, with or without padding, as the standard padded form; null when it is not 32 bytes. */
export function cleanPin(text: string): string | null {
  const t = text.trim().replaceAll('-', '+').replaceAll('_', '/').replace(/=+$/u, '')
  if (!/^[A-Za-z0-9+/]{43}$/u.test(t)) return null
  return `${t}=`
}

/** The most pins a link or the stored value may hold (a rotation needs two; a few more is already odd). */
export const MAX_PINS = 4

/** The pins of a link's `p` (vox-api emits `p=<pin>[,<pin>]`, key rotation) as one comma-joined string of standard padded base64; null when any is not a pin. */
export function cleanPins(text: string): string | null {
  const parts = text.split(',')
  if (parts.length > MAX_PINS) return null
  const out: string[] = []
  for (const part of parts) {
    const pin = cleanPin(part)
    if (pin === null) return null
    if (!out.includes(pin)) out.push(pin)
  }
  return out.join(',')
}

/** The pins in a stored or link value, as a list ('' and anything that is not a pin dropped). */
export function splitPins(value: string | undefined | null): string[] {
  return (value ?? '').split(',').map((p) => p.trim()).filter((p) => p !== '')
}

/** Two origins as the same server (scheme and host are not case-sensitive). `configured` empty or absent: nothing matches. */
export function sameOrigin(origin: string, configured: string | undefined): boolean {
  if (configured === undefined || configured === '') return false
  const other = cleanOrigin(configured, true)
  return other !== null && other.toLowerCase() === origin.toLowerCase()
}

function decode(v: string): string | null {
  try {
    return decodeURIComponent(v)
  } catch {
    return null
  }
}

/** The query of a link, split by hand: a '+' stays a '+' (a pin has them), unlike URLSearchParams. */
function params(query: string): Map<string, string> | null {
  const out = new Map<string, string>()
  for (const part of query.split('&')) {
    if (part === '') continue
    const eq = part.indexOf('=')
    const key = decode(eq === -1 ? part : part.slice(0, eq))
    const value = decode(eq === -1 ? '' : part.slice(eq + 1))
    if (key === null || value === null) return null
    if (!out.has(key)) out.set(key, value)
  }
  return out
}

export function parsePairInput(text: string, options: ParseOptions): ParsedPair {
  const t = text.trim()
  const fail = (error: PairInputError): ParsedPair => ({ ok: false, error })
  const link = SCHEME.exec(t)
  if (link !== null) {
    const q = params(link[1] as string)
    const code = q === null ? null : normalizePairingCode(q.get('c') ?? '')
    if (q === null || code === null) return fail('not_a_code')
    const input: PairInput = { code }
    const a = q.get('a')
    if (a !== undefined && a !== '') {
      const origin = cleanOrigin(a, options.debug)
      if (origin === null) return fail('bad_origin')
      if (!options.debug && !sameOrigin(origin, options.apiOrigin)) return fail('foreign_origin')
      input.apiOrigin = origin
    }
    const g = q.get('g')
    if (g !== undefined && g !== '') {
      const url = cleanGatewayUrl(g)
      if (url === null) return fail('bad_gateway')
      input.gatewayUrl = url
    }
    const p = q.get('p')
    if (p !== undefined && p !== '') {
      const pin = cleanPins(p)
      if (pin === null) return fail('bad_pin')
      input.pin = pin
    }
    return { ok: true, input }
  }
  const web = WEB.exec(t)
  const code = normalizePairingCode(web !== null ? (decode(web[1] as string) ?? '') : t)
  return code === null ? fail('not_a_code') : { ok: true, input: { code } }
}

/** What to tell the person for each way input can be wrong. */
export const INPUT_MESSAGES: Record<PairInputError, string> = {
  not_a_code: "That isn't a pairing code. It has 8 letters and numbers, like ABCD-2345.",
  bad_origin: "That link's server address isn't one this app accepts.",
  foreign_origin: "That link names a different server than this app is set up for, so it can't be used. Ask your admin for a link made for this app.",
  bad_gateway: "That link's gateway address isn't one this app accepts.",
  bad_pin: "That link's certificate pin isn't valid.",
}

/** The `host[:port]` of a URL, for showing what the app will talk to (React Native's URL has no `host`, so a plain parse); '' when there is none. */
export function hostOf(url: string): string {
  const m = /^[A-Za-z][A-Za-z0-9+.-]*:\/\/(?:[^/?#@]*@)?([^/?#]+)/u.exec(url.trim())
  return m?.[1] ?? ''
}
