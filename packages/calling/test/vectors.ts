// The calling contract's vectors (contract/calling/v1/vectors.json), typed, and a Signer that answers with them: the vectors' signatures
// are RFC 6979 (deterministic), so a signer that returns the vector's signature for exactly the vector's string, and refuses any other
// bytes, proves the string the core signs is byte for byte the contract's. Not a test file; tsconfig.core.json checks it.
import { fromBase64url, utf8 } from '../src/core/device/sign'
import type { Signer } from '../src/core/device/keys'
import { calling } from './contract'

export interface TestKey { label: string; d_hex: string; pkcs8: string; spki: string; key_sha256: string }
export interface SignatureCase { name: string; label: string; fields: Record<string, string | number>; string: string; key: string; sig: string; valid: boolean }
export interface CallingVectors {
  labels: Record<string, string>
  /** The text the report vector signs the SHA-256 of. */
  report: string
  keys: Record<string, TestKey>
  signatures: SignatureCase[]
  base64url: { text: string; hex: string | null }[]
  hosts: { url: string; host: string }[]
  codes: { typed: string; normalized: string | null }[]
}

export const vectors = (): CallingVectors => calling().vectors as CallingVectors

export function bytes(b64u: string): Uint8Array {
  const b = fromBase64url(b64u)
  if (b === null) throw new Error(`not base64url: ${b64u}`)
  return b
}

const same = (a: Uint8Array, b: Uint8Array): boolean => a.length === b.length && a.every((x, i) => x === b[i])

/** Signs as the named TEST-ONLY key would, for the vectors' strings only (any other bytes throw). `sig` overrides what it returns. */
export function vectorSigner(key = 'device', sig?: (c: SignatureCase) => Uint8Array): Signer & { signed: string[] } {
  const v = vectors()
  const signed: string[] = []
  return {
    signed,
    publicKeySpki: () => bytes((v.keys[key] as TestKey).spki),
    sign: async (data: Uint8Array) => {
      const c = v.signatures.find((s) => s.valid && s.key === key && same(utf8(s.string), data))
      if (c === undefined) throw new Error('vectorSigner: not a vector string')
      signed.push(c.name)
      return sig ? sig(c) : bytes(c.sig)
    },
  }
}
