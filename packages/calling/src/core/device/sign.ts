// What a device signs (docs/A1-PLAN.md §6.3, D9; contract/calling/v1 README "Signing strings"): the connect, enroll and pair strings, strict
// base64url, the connect host, pairing-code normalization, and the checks on keys and signatures. Pure: the platform's Signer holds the key
// and signs (src/web/webcrypto.ts; A3's Secure Enclave and Keystore). CRITICAL: 100% lines and branches (test/sign.test.ts reproduces every
// contract vector byte for byte; test/web/webcrypto.test.ts signs with WebCrypto and verifies).

import type { Signer } from './keys'
import { sha256 } from './sha256'

export const LABELS = { connect: 'photonvox-connect.v1', enroll: 'photonvox-enroll.v1', pair: 'photonvox-pair.v1' } as const

/** IEEE P1363: r‖s, each left-padded to 32 bytes. */
export const SIGNATURE_BYTES = 64
/** SPKI DER of an uncompressed P-256 public key: the only public key the registry holds (contract/gateway/v1). */
export const SPKI_BYTES = 91
// SEQUENCE { SEQUENCE { id-ecPublicKey, prime256v1 }, BIT STRING { 0x04 ‖ x ‖ y } }
const SPKI_P256_PREFIX = Uint8Array.of(
  0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07,
  0x03, 0x42, 0x00, 0x04,
)

export class SigningError extends Error {
  override readonly name = 'SigningError'
}

// ---- encodings ----

const B64URL = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'

/** base64url without padding. */
export function base64url(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const n = ((bytes[i] as number) << 16) | ((bytes[i + 1] ?? 0) << 8) | (bytes[i + 2] ?? 0)
    const chars = Math.min(4, Math.ceil(((bytes.length - i) * 8) / 6))
    for (let j = 0; j < chars; j++) out += B64URL[(n >>> (18 - 6 * j)) & 63]
  }
  return out
}

/** Strict base64url: the 64 characters only (no padding, no whitespace), and canonical (no stray bits at the end). Null otherwise. */
export function fromBase64url(text: string): Uint8Array | null {
  if (!/^[A-Za-z0-9_-]*$/u.test(text) || text.length % 4 === 1) return null
  const out = new Uint8Array(Math.floor((text.length * 3) / 4))
  let acc = 0
  let bits = 0
  let o = 0
  for (const ch of text) {
    acc = (acc << 6) | B64URL.indexOf(ch)
    bits += 6
    if (bits >= 8) {
      bits -= 8
      out[o++] = acc >>> bits
      acc &= (1 << bits) - 1
    }
  }
  return acc === 0 ? out : null
}

export function hex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** UTF-8, as TextEncoder writes it (the core has no DOM): a lone surrogate becomes U+FFFD. */
export function utf8(s: string): Uint8Array {
  const out: number[] = []
  for (const ch of s) {
    const raw = ch.codePointAt(0) as number
    const c = raw >= 0xd800 && raw <= 0xdfff ? 0xfffd : raw
    if (c < 0x80) out.push(c)
    else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63))
    else if (c < 0x10000) out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63))
    else out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63))
  }
  return Uint8Array.from(out)
}

// ---- keys and signatures ----

/** The lowercase hex SHA-256 of a public key's SPKI DER: `key_sha256` in the enroll and pair strings. */
export const keySha256 = (spki: Uint8Array): string => hex(sha256(spki))

/** An uncompressed P-256 public key in SPKI DER (91 bytes); anything else (another curve, a compressed point, PKCS#8) is not. */
export function isP256Spki(spki: Uint8Array): boolean {
  return spki.length === SPKI_BYTES && SPKI_P256_PREFIX.every((b, i) => spki[i] === b)
}

/**
 * A DER ECDSA signature as P1363 (r‖s, each left-padded to 32 bytes), for platforms whose key store signs in DER (A3: the Secure Enclave
 * and the Android Keystore). Strict DER only; null otherwise. One signature in 128 has an r or s shorter than 32 bytes, so a conversion that
 * does not pad passes most tests and fails that one (the contract's short-r vector).
 */
export function p1363FromDer(der: Uint8Array): Uint8Array | null {
  if (der.length < 8 || der[0] !== 0x30 || der[1] !== der.length - 2) return null
  const out = new Uint8Array(SIGNATURE_BYTES)
  let at = 2
  for (const half of [0, 32]) {
    const len = der[at + 1] ?? 0
    const whole = der.subarray(at + 2, at + 2 + len)
    if (der[at] !== 0x02 || len === 0 || whole.length !== len) return null
    const first = whole[0] as number
    // Minimal and positive: a leading zero only before a byte with its high bit set, and no high bit on the first byte.
    if ((first === 0 && len > 1 && ((whole[1] as number) & 0x80) === 0) || (first & 0x80) !== 0) return null
    const int = first === 0 ? whole.subarray(1) : whole
    if (int.length > 32) return null
    out.set(int, half + 32 - int.length)
    at += 2 + len
  }
  return at === der.length ? out : null
}

/** Signs `text` (UTF-8) and checks what the platform gave: 64 bytes, r and s not zero. The signature in base64url. */
export async function signString(signer: Signer, text: string): Promise<string> {
  const sig = await signer.sign(utf8(text))
  if (sig.length !== SIGNATURE_BYTES) throw new SigningError(`the key store gave ${sig.length} bytes; a P1363 signature is 64`)
  if (sig.subarray(0, 32).every((b) => b === 0) || sig.subarray(32).every((b) => b === 0)) throw new SigningError('the key store gave r or s as zero')
  return base64url(sig)
}

// ---- the signing strings ----

const URL_FORM = /^wss:\/\/(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?(?:[/?#][!-~]*)?$/iu

/**
 * The `<host>` of the connect string: the host of the URL the device stored at enrollment, in lower case, with `:port` unless the port is
 * 443, an IPv6 address in brackets. Only `wss:` URLs (D21: TLS always). Null for anything it cannot read the same way the gateway does.
 */
export function connectHost(url: string): string | null {
  const m = URL_FORM.exec(url)
  if (m === null) return null
  const host = (m[1] as string).toLowerCase()
  const port = m[2] === undefined ? 443 : Number(m[2])
  if (port < 1 || port > 65535) return null
  return port === 443 ? host : `${host}:${port}`
}

export const connectString = (deviceId: string, nonce: string, host: string): string => [LABELS.connect, deviceId, nonce, host].join('\n')

export const enrollString = (tenantId: string, userKey: string, keySha: string, t: number): string =>
  [LABELS.enroll, tenantId, userKey, keySha, String(t)].join('\n')

export const pairString = (code: string, keySha: string, t: number): string => [LABELS.pair, code, keySha, String(t)].join('\n')

const CODE = /^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{8}$/u

/**
 * A pairing code as typed, normalized: `-` and spaces removed, then exactly 8 ASCII letters and digits, upper-cased, in the code alphabet.
 * Non-ASCII is refused before upper-casing (JavaScript upper-cases `ß` to `SS`). Null when it is not a code.
 */
export function normalizePairingCode(typed: string): string | null {
  const bare = typed.replaceAll('-', '').replaceAll(' ', '')
  if (!/^[A-Za-z0-9]{8}$/u.test(bare)) return null
  const code = bare.toUpperCase()
  return CODE.test(code) ? code : null
}

/** The connect signature for a gateway's hello: over the host of the URL the device stored (D9), never a host the gateway names. */
export async function signConnect(signer: Signer, deviceId: string, nonce: string, gatewayUrl: string): Promise<string> {
  const host = connectHost(gatewayUrl)
  if (host === null) throw new SigningError('the stored gateway URL is not a wss: URL the gateway can match')
  return signString(signer, connectString(deviceId, nonce, host))
}

export interface Proof { t: number; sig: string }

function ownKeySha(signer: Signer): string {
  const spki = signer.publicKeySpki()
  if (!isP256Spki(spki)) throw new SigningError('the device key is not an uncompressed P-256 public key')
  return keySha256(spki)
}

/** The proof for `POST /tenants/{tid}/me/devices` (§7.3): the device holds the key it enrolls. `t` is Unix seconds. */
export async function enrollProof(signer: Signer, tenantId: string, userKey: string, t: number): Promise<Proof> {
  return { t, sig: await signString(signer, enrollString(tenantId, userKey, ownKeySha(signer), t)) }
}

/** The proof for `POST /devices/v1/pair` (§7.3), over the normalized code. Throws when `typed` is not a code. */
export async function pairProof(signer: Signer, typed: string, t: number): Promise<Proof & { code: string }> {
  const code = normalizePairingCode(typed)
  if (code === null) throw new SigningError('that is not a pairing code')
  return { code, t, sig: await signString(signer, pairString(code, ownKeySha(signer), t)) }
}
