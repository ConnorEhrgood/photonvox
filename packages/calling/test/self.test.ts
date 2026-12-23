// src/core/device/self.ts against the contract's sign_out and report vectors (contract/calling/v1/vectors.json): the strings byte for byte
// (vectorSigner answers only the exact vector string), the bodies vox-api takes, and every refusal.
import { describe, expect, it } from 'vitest'
import type { Signer } from '../src/core/device/keys'
import { REPORT_LABEL, REPORT_MAX, SIGN_OUT_LABEL, reportProof, reportString, signOutProof, signOutString } from '../src/core/device/self'
import { SigningError } from '../src/core/device/sign'
import { bytes, vectorSigner, vectors } from './vectors'
import type { SignatureCase } from './vectors'

const V = vectors()
const byName = (name: string): SignatureCase => V.signatures.find((s) => s.name === name) as SignatureCase
const leaving = byName('sign_out')
const report = byName('report')
const T = leaving.fields['t'] as number
const DEVICE = leaving.fields['device_id'] as string

describe('the sign-out', () => {
  it('signs the contract string and makes the body vox-api takes', async () => {
    expect(SIGN_OUT_LABEL).toBe(V.labels['sign_out'])
    expect(signOutString(DEVICE, T)).toBe(leaving.string)
    const signer = vectorSigner('device')
    expect(await signOutProof(signer, DEVICE, T)).toEqual({ device_id: DEVICE, proof: { t: T, sig: leaving.sig } })
    expect(signer.signed).toEqual(['sign_out'])
  })
})

describe('a report', () => {
  it('signs the SHA-256 of its exact text and carries the text as it is', async () => {
    expect(REPORT_LABEL).toBe(V.labels['report'])
    expect(reportString(DEVICE, report.fields['report_sha256'] as string, T)).toBe(report.string)
    const signer = vectorSigner('device')
    expect(await reportProof(signer, DEVICE, V.report, T)).toEqual({ device_id: DEVICE, report: V.report, proof: { t: T, sig: report.sig } })
    expect(signer.signed).toEqual(['report'])
    await expect(reportProof(signer, DEVICE, `${V.report} `, T)).rejects.toThrow('not a vector string') // one more byte is another string
  })

  it('refuses an empty or oversized one and signs nothing', async () => {
    const signer = vectorSigner('device')
    for (const text of ['', 'x'.repeat(REPORT_MAX + 1)]) await expect(reportProof(signer, DEVICE, text, T)).rejects.toBeInstanceOf(SigningError)
    expect(signer.signed).toEqual([])
  })
})

it('both refuse a key that is not an uncompressed P-256 public key', async () => {
  const odd: Signer = { publicKeySpki: () => new Uint8Array(91), sign: async () => bytes(leaving.sig) }
  await expect(signOutProof(odd, DEVICE, T)).rejects.toThrow('P-256')
  await expect(reportProof(odd, DEVICE, V.report, T)).rejects.toThrow('P-256')
})
