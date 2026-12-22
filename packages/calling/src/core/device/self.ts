// What a device signs to speak for itself to vox-api without a person's token (contract/calling/v1 README "Signing strings" and "What a device
// tells vox-api about itself"): that it signs out, and its reports (the 911 notice was read, 911 was dialed, whether it can ring). Both like the push
// string (push.ts): the device id, what is said, and the time, signed with the key the device enrolled with. Pure: the platform's Signer signs.
// CRITICAL: 100% lines and branches.

import type { Signer } from './keys'
import { sha256 } from './sha256'
import type { Proof } from './sign'
import { SigningError, hex, isP256Spki, signString, utf8 } from './sign'

export const SIGN_OUT_LABEL = 'photonvox-sign-out.v1'
export const REPORT_LABEL = 'photonvox-report.v1'

/** The most characters a report may have. */
export const REPORT_MAX = 8000

export const signOutString = (deviceId: string, t: number): string => [SIGN_OUT_LABEL, deviceId, String(t)].join('\n')

/** `reportSha`: the lowercase hex SHA-256 of the report's UTF-8, so the signature binds every byte of it. */
export const reportString = (deviceId: string, reportSha: string, t: number): string => [REPORT_LABEL, deviceId, reportSha, String(t)].join('\n')

async function proof(signer: Signer, text: string, t: number): Promise<Proof> {
  if (!isP256Spki(signer.publicKeySpki())) throw new SigningError('the device key is not an uncompressed P-256 public key')
  return { t, sig: await signString(signer, text) }
}

/** The body of `POST /devices/v1/self/sign-out`, the proof `t` in Unix seconds. */
export async function signOutProof(signer: Signer, deviceId: string, t: number): Promise<{ device_id: string; proof: Proof }> {
  return { device_id: deviceId, proof: await proof(signer, signOutString(deviceId, t), t) }
}

/** The body of `POST /devices/v1/self/report`. `report` is JSON text and travels as text, so what is signed is exactly what is read. */
export async function reportProof(signer: Signer, deviceId: string, report: string, t: number): Promise<{ device_id: string; report: string; proof: Proof }> {
  if (report === '' || report.length > REPORT_MAX) throw new SigningError(`a report has 1 to ${REPORT_MAX} characters`)
  return { device_id: deviceId, report, proof: await proof(signer, reportString(deviceId, hex(sha256(utf8(report))), t), t) }
}
