// The contracts' vectors with WebCrypto (docs/A1-PLAN.md P1, §6.3–6.4), the API the browser softphone signs with: the TEST-ONLY keys, the
// connect, enroll and pair strings and their P1363 signatures (WebCrypto signs at random, so it checks the RFC 6979 vectors and its own
// signatures instead of reproducing them), strict base64url, the connect host, pairing codes, the registry seal, the X-PhotonVox-Signature
// header and the TURN credential. These are reference reproductions: P7's src/core/device/sign.ts runs its own code against the same files.
import { describe, expect, it } from 'vitest'
import { FORMS } from '../../src/core/protocol/guard'
import { calling, gateway } from '../contract'

interface TestKey { label: string; d_hex: string; pkcs8: string; spki: string; key_sha256: string; jwk: { kty: string; crv: string; x: string; y: string } }
interface SignatureCase { name: string; label: string; fields: Record<string, string | number>; string: string; key: string; sig: string; valid: boolean }
interface CallingVectors {
  keys: Record<string, TestKey>
  labels: Record<string, string>
  fields: Record<string, string[]>
  signatures: SignatureCase[]
  base64url: { text: string; hex: string | null }[]
  hosts: { url: string; host: string }[]
  codes: { typed: string; normalized: string | null }[]
}
interface SealCase { name: string; secret: string; aad: string; sealed: string; plaintext?: string }
interface GatewayVectors {
  secrets: Record<string, string>
  hkdf: { salt: string; info: string; length: number; keys: Record<string, string> }
  seal: { secret: string; instance_id: string; domain: string; revision: number; aad: string; nonce_hex: string; plaintext: string; sealed: string }
  opens: SealCase[]
  refused: SealCase[]
  signatures: { secret: string; method: string; path: string; body: string; t: number; n: string; header: string }[]
  turn: { secret: string; now: number; ttl_s: number; random_hex: string; username: string; credential: string }
}

const C = calling().vectors as CallingVectors
const G = gateway().vectors as GatewayVectors
const subtle = globalThis.crypto.subtle
const utf8 = (s: string): Uint8Array<ArrayBuffer> => new TextEncoder().encode(s)
const hex = (b: ArrayBuffer | Uint8Array): string => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('')
const fromHex = (h: string): Uint8Array<ArrayBuffer> => Uint8Array.from(h.match(/../gu) ?? [], (x) => parseInt(x, 16))

function b64u(b: ArrayBuffer | Uint8Array): string {
  return btoa(String.fromCharCode(...new Uint8Array(b))).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/u, '')
}

/** The only base64url either contract accepts: no padding, nothing but the 64 characters, no stray bits. */
function b64uStrict(s: string): Uint8Array<ArrayBuffer> | null {
  if (!/^[A-Za-z0-9_-]*$/u.test(s) || s.length % 4 === 1) return null
  const bytes = Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/') + '='.repeat((4 - (s.length % 4)) % 4)), (c) => c.charCodeAt(0))
  return b64u(bytes) === s ? bytes : null
}

function must(s: string): Uint8Array<ArrayBuffer> {
  const b = b64uStrict(s)
  if (b === null) throw new Error(`not base64url: ${s}`)
  return b
}

const ECDSA = { name: 'ECDSA', namedCurve: 'P-256' } as const
const SHA256 = { name: 'ECDSA', hash: 'SHA-256' } as const

async function verify(spki: string, message: string, sig: string): Promise<boolean> {
  const raw = b64uStrict(sig)
  if (raw === null || raw.length !== 64) return false // P1363 only; WebCrypto would also say false, but never let it guess
  const key = await subtle.importKey('spki', must(spki), ECDSA, false, ['verify'])
  return subtle.verify(SHA256, key, raw, utf8(message))
}

function signingString(label: string, fields: Record<string, string | number>): string {
  return [C.labels[label], ...(C.fields[label] ?? []).map((f) => String(fields[f]))].join('\n')
}

describe('the TEST-ONLY keys', () => {
  for (const [name, k] of Object.entries(C.keys)) {
    it(`${name}: the PKCS#8 holds the SPKI's key, and key_sha256 is the SPKI's`, async () => {
      expect(k.label).toContain('TEST-ONLY')
      const priv = await subtle.importKey('pkcs8', must(k.pkcs8), ECDSA, true, ['sign'])
      const jwk = await subtle.exportKey('jwk', priv)
      expect(jwk.d && hex(must(jwk.d))).toBe(k.d_hex)
      expect({ kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y }).toEqual(k.jwk)
      const pub = await subtle.importKey('jwk', { kty: 'EC', crv: 'P-256', x: k.jwk.x, y: k.jwk.y }, ECDSA, true, ['verify'])
      const spki = await subtle.exportKey('spki', pub)
      expect(b64u(spki)).toBe(k.spki)
      expect(spki.byteLength).toBe(91)
      expect(hex(await subtle.digest('SHA-256', spki))).toBe(k.key_sha256)
      // WebCrypto signs at random: what it signs verifies.
      const sig = new Uint8Array(await subtle.sign(SHA256, priv, utf8('photonvox-connect.v1\nx\ny\nz')))
      expect(sig.length).toBe(64)
      expect(await verify(k.spki, 'photonvox-connect.v1\nx\ny\nz', b64u(sig))).toBe(true)
    })
  }
})

describe('signing strings and signatures', () => {
  it('use the spec labels and field orders', () => {
    expect(C.labels).toEqual({ connect: 'photonvox-connect.v1', enroll: 'photonvox-enroll.v1', pair: 'photonvox-pair.v1', push: 'photonvox-push.v1', sign_out: 'photonvox-sign-out.v1', report: 'photonvox-report.v1' })
    expect(C.fields).toEqual({
      connect: ['device_id', 'nonce', 'host'],
      enroll: ['tenant_id', 'user_key', 'key_sha256', 't'],
      pair: ['code', 'key_sha256', 't'],
      push: ['device_id', 'kind', 'token_sha256', 't'],
      sign_out: ['device_id', 't'],
      report: ['device_id', 'report_sha256', 't'],
    })
  })

  it('include a valid signature whose r or s is shorter than 32 bytes (a P1363 encoder must left-pad it)', () => {
    const short = C.signatures.filter((c) => c.valid && ((raw) => raw[0] === 0 || raw[32] === 0)(must(c.sig)))
    expect(short).toHaveLength(1)
  })

  for (const c of C.signatures) {
    it(c.name, async () => {
      expect(signingString(c.label, c.fields)).toBe(c.string)
      const k = C.keys[c.key] as TestKey
      expect(await verify(k.spki, c.string, c.sig)).toBe(c.valid)
      if (c.valid) expect(FORMS.signature.re.test(c.sig)).toBe(true)
    })
  }
})

describe('encodings', () => {
  it.each(C.base64url)('base64url $text', ({ text, hex: want }) => {
    const got = b64uStrict(text)
    expect(got === null ? null : hex(got)).toBe(want)
  })

  // The connect host: the URL the device stored, in lower case, with :port unless it is 443 (WHATWG URL drops a default port itself).
  it.each(C.hosts)('host of $url', ({ url, host }) => {
    const u = new URL(url)
    expect(u.port === '' ? u.hostname : `${u.hostname}:${u.port}`).toBe(host)
  })

  // Only ASCII letters and digits count: JavaScript upper-cases "ß" to "SS", so anything else is refused before upper-casing.
  it.each(C.codes)('pairing code $typed', ({ typed, normalized }) => {
    const bare = typed.replaceAll('-', '').replaceAll(' ', '')
    const up = /^[A-Za-z0-9]{8}$/u.test(bare) ? bare.toUpperCase() : ''
    expect(/^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{8}$/u.test(up) ? up : null).toBe(normalized)
  })
})

describe('the registry seal', () => {
  const key = async (secret: string): Promise<CryptoKey> => {
    const ikm = await subtle.importKey('raw', utf8(G.secrets[secret] as string), 'HKDF', false, ['deriveBits'])
    const bits = await subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: utf8(G.hkdf.salt), info: utf8(G.hkdf.info) }, ikm, 8 * G.hkdf.length)
    return subtle.importKey('raw', bits, 'AES-GCM', true, ['encrypt', 'decrypt'])
  }
  const open = async (c: SealCase): Promise<string | null> => {
    const raw = b64uStrict(c.sealed)
    if (raw === null || raw.length < 28) return null
    try {
      const pt = await subtle.decrypt({ name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: utf8(c.aad) }, await key(c.secret), raw.slice(12))
      return new TextDecoder().decode(pt)
    } catch {
      return null
    }
  }

  it('derives the key with HKDF', async () => {
    expect([G.hkdf.salt, G.hkdf.info, G.hkdf.length]).toEqual(['photonvox-gateway', 'registry.v1', 32])
    for (const [name, want] of Object.entries(G.hkdf.keys)) expect(hex(await subtle.exportKey('raw', await key(name)))).toBe(want)
  })

  it('seals byte for byte with the fixed nonce, and opens', async () => {
    const s = G.seal
    expect(s.aad).toBe(`photonvox-registry.v1\n${s.instance_id}\n${s.domain}\n${s.revision}`)
    const nonce = fromHex(s.nonce_hex)
    const ct = new Uint8Array(await subtle.encrypt({ name: 'AES-GCM', iv: nonce, additionalData: utf8(s.aad) }, await key(s.secret), utf8(s.plaintext)))
    const sealed = new Uint8Array(nonce.length + ct.length)
    sealed.set(nonce)
    sealed.set(ct, nonce.length)
    expect(b64u(sealed)).toBe(s.sealed)
    expect(await open({ name: 'seal', secret: s.secret, aad: s.aad, sealed: s.sealed })).toBe(s.plaintext)
  })

  it.each(G.opens)('$name opens', async (c) => {
    expect(await open(c)).toBe(c.plaintext)
  })

  it.each(G.refused)('$name does not open', async (c) => {
    expect(await open(c)).toBeNull()
  })
})

describe('the admin signature and TURN', () => {
  const hmac = async (hash: 'SHA-256' | 'SHA-1', secret: string, data: string): Promise<ArrayBuffer> => {
    const k = await subtle.importKey('raw', utf8(secret), { name: 'HMAC', hash }, false, ['sign'])
    return subtle.sign('HMAC', k, utf8(data))
  }

  it.each(G.signatures)('X-PhotonVox-Signature for $method $path', async (c) => {
    const mac = await hmac('SHA-256', G.secrets[c.secret] as string, `${c.t}.${c.n}.${c.method}.${c.path}.${c.body}`)
    expect(`t=${c.t},n=${c.n},v1=${hex(mac)}`).toBe(c.header)
  })

  it('the TURN REST credential', async () => {
    const t = G.turn
    expect(t.username).toBe(`${t.now + t.ttl_s}:${t.random_hex}`)
    expect(btoa(String.fromCharCode(...new Uint8Array(await hmac('SHA-1', t.secret, t.username))))).toBe(t.credential)
  })
})
