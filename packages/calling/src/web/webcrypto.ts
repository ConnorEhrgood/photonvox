// Device keys with WebCrypto (docs/A1-PLAN.md §7.1, D9): ECDSA P-256 made with `extractable: false`, so the private key can never be read
// out of the browser, only used to sign. WebCrypto signs in IEEE P1363 (r‖s, 64 bytes) already; sign.ts checks the length anyway. Only the
// public key is exported, as SPKI. Electron (A2) uses the same.

import type { KeyMaker, Signer } from '../core/device/keys'
import { SigningError, isP256Spki } from '../core/device/sign'

const KEY = { name: 'ECDSA', namedCurve: 'P-256' } as const
const SIGN = { name: 'ECDSA', hash: 'SHA-256' } as const

/** Makes non-extractable P-256 key pairs and their signers. */
export function webCryptoKeys(subtle: SubtleCrypto = globalThis.crypto.subtle): KeyMaker<CryptoKeyPair> {
  return {
    generate: async () => (await subtle.generateKey(KEY, false, ['sign'])) as CryptoKeyPair,
    signer: (keys) => webSigner(keys, subtle),
  }
}

/** A Signer for a stored key pair. Refuses a private key that could be exported, or one that is not P-256 ECDSA. */
export async function webSigner(keys: CryptoKeyPair, subtle: SubtleCrypto = globalThis.crypto.subtle): Promise<Signer> {
  const priv = keys.privateKey
  if (priv.extractable) throw new SigningError('the device key can be exported; a device key must never be')
  const alg = priv.algorithm as EcKeyAlgorithm
  if (alg.name !== 'ECDSA' || alg.namedCurve !== 'P-256' || !priv.usages.includes('sign')) throw new SigningError('the device key is not a P-256 signing key')
  const spki = new Uint8Array(await subtle.exportKey('spki', keys.publicKey))
  if (!isP256Spki(spki)) throw new SigningError('the device key is not an uncompressed P-256 public key')
  return {
    publicKeySpki: () => spki.slice(),
    sign: async (bytes) => new Uint8Array(await subtle.sign(SIGN, priv, Uint8Array.from(bytes))),
  }
}
