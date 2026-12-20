// What a device signs to register a new push token (A3, D14; contract/calling/v1 README "Signing strings" and "Push registration"): the push
// string, `photonvox-push.v1\n<device_id>\n<kind>\n<token_sha256>\n<unix t>`, signed with the key the device enrolled with and sent to
// `POST /devices/v1/self/push` with the token. The token's SHA-256 stands in the string for the token itself, so the signature binds it and the
// string never carries it. Pure: the platform's Signer holds the key and signs (A3: the Android Keystore). CRITICAL: 100% lines and branches
// (test/push.test.ts reproduces the contract's push vectors byte for byte).

import type { Signer } from './keys'
import { sha256 } from './sha256'
import type { Proof } from './sign'
import { SigningError, hex, isP256Spki, signString, utf8 } from './sign'

export const PUSH_LABEL = 'photonvox-push.v1'

/** The push services a token can be for (contract/gateway/v1 registry.schema.json `$defs/push`); APNs VoIP is a later kind. */
export type PushKind = 'fcm'

/** A push registration as vox-api takes it: in the enrollment and pairing bodies (`push`), and in the device's own `POST /devices/v1/self/push`. */
export interface PushRegistration { kind: PushKind; token: string }

/** An FCM registration token's form, as the contract has it (`^[A-Za-z0-9_:-]{20,1000}$`). */
export const PUSH_TOKEN = /^[A-Za-z0-9_:-]{20,1000}$/u

/** The lowercase hex SHA-256 of a token's UTF-8: `token_sha256` in the push string. */
export const tokenSha256 = (token: string): string => hex(sha256(utf8(token)))

export const pushString = (deviceId: string, kind: PushKind, tokenSha: string, t: number): string =>
  [PUSH_LABEL, deviceId, kind, tokenSha, String(t)].join('\n')

/** The body of `POST /devices/v1/self/push`, the proof `t` in Unix seconds. Throws SigningError for a token outside the contract's form. */
export async function pushProof(signer: Signer, deviceId: string, push: PushRegistration, t: number):
  Promise<{ device_id: string; push: PushRegistration; proof: Proof }> {
  if (push.kind !== 'fcm' || !PUSH_TOKEN.test(push.token)) throw new SigningError('that is not a push token the contract takes')
  if (!isP256Spki(signer.publicKeySpki())) throw new SigningError('the device key is not an uncompressed P-256 public key')
  const sig = await signString(signer, pushString(deviceId, push.kind, tokenSha256(push.token), t))
  return { device_id: deviceId, push: { kind: push.kind, token: push.token }, proof: { t, sig } }
}

