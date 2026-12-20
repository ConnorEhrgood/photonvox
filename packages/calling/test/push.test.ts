// src/core/device/push.ts against the contract's push vectors (contract/calling/v1/vectors.json; A3, D14): the push string byte for byte
// (vectorSigner answers only the exact vector string), the token hash, the body POST /devices/v1/self/push takes, and every refusal.
import { describe, expect, it } from 'vitest'
import { FORMS } from '../src/core/protocol/guard'
import type { Signer } from '../src/core/device/keys'
import { PUSH_LABEL, PUSH_TOKEN, pushProof, pushString, tokenSha256 } from '../src/core/device/push'
import { SigningError } from '../src/core/device/sign'
import { bytes, vectorSigner, vectors } from './vectors'
import type { SignatureCase } from './vectors'

const V = vectors()
const push = V.signatures.find((s) => s.name === 'push') as SignatureCase
const TOKEN = 'TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001'
const f = push.fields as { device_id: string; kind: 'fcm'; token_sha256: string; t: number }

describe('the push string', () => {
  it('is the contract vector byte for byte, under the contract label', () => {
    expect(PUSH_LABEL).toBe(V.labels['push'])
    expect(pushString(f.device_id, f.kind, f.token_sha256, f.t)).toBe(push.string)
    expect(push.string.split('\n')).toHaveLength(5)
  })

  it('carries the token as its SHA-256, never the token', () => {
    expect(tokenSha256(TOKEN)).toBe(f.token_sha256)
    expect(push.string).not.toContain('APA91b')
    expect(tokenSha256('')).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
  })

  it('has a negative vector for another token, another device, another time and the enroll label', () => {
    const bad = V.signatures.filter((s) => s.label === 'push' && !s.valid)
    expect(bad.map((s) => s.name.replace('push: signed ', ''))).toEqual(['for another token', 'for another device', 'at another time', 'under the enroll label'])
    for (const c of bad) expect(c.sig).not.toBe(push.sig)
  })
})

describe('pushProof', () => {
  it('reproduces the vector signature and makes the body vox-api takes', async () => {
    const signer = vectorSigner('device')
    const body = await pushProof(signer, f.device_id, { kind: 'fcm', token: TOKEN }, f.t)
    expect(body).toEqual({ device_id: f.device_id, push: { kind: 'fcm', token: TOKEN }, proof: { t: f.t, sig: push.sig } })
    expect(FORMS.signature.re.test(body.proof.sig)).toBe(true)
    expect(signer.signed).toEqual(['push'])
  })

  it('refuses a token outside the contract form and signs nothing', async () => {
    const signer = vectorSigner('device')
    for (const token of ['', 'short', `${TOKEN} `, `${TOKEN}\n`, 'a'.repeat(1001), 'é'.repeat(30)]) {
      await expect(pushProof(signer, f.device_id, { kind: 'fcm', token }, f.t)).rejects.toBeInstanceOf(SigningError)
    }
    await expect(pushProof(signer, f.device_id, { kind: 'apns' as 'fcm', token: TOKEN }, f.t)).rejects.toBeInstanceOf(SigningError)
    expect(signer.signed).toEqual([])
    expect(PUSH_TOKEN.test('a'.repeat(20))).toBe(true)
    expect(PUSH_TOKEN.test('a'.repeat(1000))).toBe(true)
  })

  it('refuses a key that is not an uncompressed P-256 public key', async () => {
    const odd: Signer = { publicKeySpki: () => new Uint8Array(91), sign: async () => bytes(push.sig) }
    await expect(pushProof(odd, f.device_id, { kind: 'fcm', token: TOKEN }, f.t)).rejects.toThrow('P-256')
  })

  it('refuses what the key store gives wrongly, as every proof does', async () => {
    const bad: Signer = { publicKeySpki: () => bytes(V.keys['device']?.spki as string), sign: async () => new Uint8Array(63) }
    await expect(pushProof(bad, f.device_id, { kind: 'fcm', token: TOKEN }, f.t)).rejects.toBeInstanceOf(SigningError)
  })
})
