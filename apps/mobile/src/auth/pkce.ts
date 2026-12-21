// PKCE (RFC 7636) and the sign-in's state, from random bytes the phone's SecureRandom made (PVDevice.randomBytes): Hermes has no secure random.

import { base64url, sha256 } from '@photonvox/calling'

/** Bytes of randomness a sign-in needs: 32 for the verifier (43 characters), 16 for the state (22 characters). */
export const RANDOM_BYTES = 48

/** The code verifier (first 32 bytes) and the state (last 16), base64url. Throws when fewer than 48 bytes are given. */
export function verifierAndState(random: Uint8Array): { verifier: string; state: string } {
  if (random.length < RANDOM_BYTES) throw new Error('not enough random bytes')
  return { verifier: base64url(random.subarray(0, 32)), state: base64url(random.subarray(32, 48)) }
}

/** The S256 challenge: base64url(SHA-256(ASCII(verifier))). */
export function challengeOf(verifier: string): string {
  const bytes = new Uint8Array(verifier.length)
  for (let i = 0; i < verifier.length; i++) bytes[i] = verifier.charCodeAt(i) & 0x7f
  return base64url(sha256(bytes))
}
