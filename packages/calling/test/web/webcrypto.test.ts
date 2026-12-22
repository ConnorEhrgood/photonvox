// src/web/webcrypto.ts with Node's real WebCrypto (the API the browser softphone signs with): non-extractable P-256 keys whose P1363
// signatures over the core's signing strings verify, the contract's TEST-ONLY key imported non-extractable signing the vector strings, a
// connect a gateway verifies, and the refusals. The core's SHA-256 is held to crypto.subtle here too.
import { describe, expect, it } from 'vitest'
import { connectString, enrollProof, enrollString, fromBase64url, keySha256, pairProof, pairString, signConnect, utf8 } from '../../src/core/device/sign'
import { sha256 } from '../../src/core/device/sha256'
import { pushProof } from '../../src/core/device/push'
import { reportProof, signOutProof } from '../../src/core/device/self'
import { SignalingClient } from '../../src/core/signaling/client'
import { webCryptoKeys, webSigner } from '../../src/web/webcrypto'
import { FakeClock, settle } from '../fakeClock'
import { FakeGateway, VECTOR } from '../fakeGateway'
import { FakeTransport } from '../fakeTransport'
import { vectors } from '../vectors'

const subtle = globalThis.crypto.subtle
const KEY = { name: 'ECDSA', namedCurve: 'P-256' } as const
const b = (s: string): Uint8Array<ArrayBuffer> => Uint8Array.from(fromBase64url(s) as Uint8Array)

async function verify(spki: Uint8Array, text: string, sig: string): Promise<boolean> {
  const key = await subtle.importKey('spki', Uint8Array.from(spki), KEY, false, ['verify'])
  return subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, b(sig), Uint8Array.from(utf8(text)))
}

// The token the contract's push vector hashes (contract/make_vectors.py PUSH_TOKEN): its SHA-256 is in the vector.
const PUSH_VECTOR_TOKEN = 'TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001'

describe('webCryptoKeys', () => {
  it('makes a P-256 key whose private half cannot be exported', async () => {
    const keys = await webCryptoKeys().generate()
    expect(keys.privateKey.extractable).toBe(false)
    expect(keys.privateKey.usages).toEqual(['sign'])
    await expect(subtle.exportKey('pkcs8', keys.privateKey)).rejects.toThrow()
    const signer = await webCryptoKeys().signer(keys)
    expect(signer.publicKeySpki()).toHaveLength(91)
  })

  it('signs the connect, enroll and pair strings so that they verify (P1363, 64 bytes)', async () => {
    const signer = await webCryptoKeys().signer(await webCryptoKeys().generate())
    const spki = signer.publicKeySpki()
    const sig = await signConnect(signer, VECTOR.deviceId, VECTOR.nonce, VECTOR.url)
    expect(b(sig)).toHaveLength(64)
    expect(await verify(spki, connectString(VECTOR.deviceId, VECTOR.nonce, '10.10.0.60:8443'), sig)).toBe(true)
    expect(await verify(spki, connectString(VECTOR.deviceId, VECTOR.nonce, 'gw1.vox.example'), sig)).toBe(false)
    const e = await enrollProof(signer, '0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-ada', 1765900000)
    expect(await verify(spki, enrollString('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-ada', keySha256(spki), 1765900000), e.sig)).toBe(true)
    const p = await pairProof(signer, 'k7mp-q2xr', 1765900000)
    expect(await verify(spki, pairString('K7MPQ2XR', keySha256(spki), 1765900000), p.sig)).toBe(true)
  })

  it("the contract's TEST-ONLY key, imported non-extractable, signs every valid vector string so that it verifies", async () => {
    const v = vectors()
    for (const c of v.signatures.filter((s) => s.valid)) {
      const k = v.keys[c.key] as { pkcs8: string; spki: string }
      const priv = await subtle.importKey('pkcs8', b(k.pkcs8), KEY, false, ['sign'])
      const pub = await subtle.importKey('spki', b(k.spki), KEY, true, ['verify'])
      const signer = await webSigner({ privateKey: priv, publicKey: pub })
      const sig = c.label === 'connect'
        ? await signConnect(signer, c.fields['device_id'] as string, c.fields['nonce'] as string, `wss://${String(c.fields['host'])}/v1/device`)
        : c.label === 'enroll'
          ? (await enrollProof(signer, c.fields['tenant_id'] as string, c.fields['user_key'] as string, c.fields['t'] as number)).sig
          : c.label === 'push'
            ? (await pushProof(signer, c.fields['device_id'] as string, { kind: 'fcm', token: PUSH_VECTOR_TOKEN }, c.fields['t'] as number)).proof.sig
            : c.label === 'sign_out'
              ? (await signOutProof(signer, c.fields['device_id'] as string, c.fields['t'] as number)).proof.sig
              : c.label === 'report'
                ? (await reportProof(signer, c.fields['device_id'] as string, v.report, c.fields['t'] as number)).proof.sig
                : (await pairProof(signer, c.fields['code'] as string, c.fields['t'] as number)).sig
      expect(await verify(signer.publicKeySpki(), c.string, sig), c.name).toBe(true)
    }
  })

  it('refuses a key that could be exported, or is not a P-256 signing key', async () => {
    const loose = (await subtle.generateKey(KEY, true, ['sign', 'verify'])) as CryptoKeyPair
    await expect(webSigner(loose)).rejects.toThrow('can be exported')
    const p384 = (await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-384' }, false, ['sign'])) as CryptoKeyPair
    await expect(webSigner(p384)).rejects.toThrow('not a P-256 signing key')
    const ecdh = (await subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, false, ['deriveBits'])) as CryptoKeyPair
    await expect(webSigner(ecdh)).rejects.toThrow('not a P-256 signing key')
    const p = await webCryptoKeys().generate()
    const derive = (await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign'])) as CryptoKeyPair
    const fakeSpki = { exportKey: async () => new Uint8Array(65).buffer } as unknown as SubtleCrypto
    await expect(webSigner({ privateKey: p.privateKey, publicKey: derive.publicKey }, fakeSpki)).rejects.toThrow('not an uncompressed P-256')
  })

  it('a gateway verifies the connect a WebCrypto key signs', async () => {
    const clock = new FakeClock()
    const transport = new FakeTransport()
    const gw = new FakeGateway(transport, clock)
    const signer = await webCryptoKeys().signer(await webCryptoKeys().generate())
    const client = new SignalingClient({ transport, url: VECTOR.url, deviceId: VECTOR.deviceId, signer, platform: 'browser', appVersion: '0.1.0', clock })
    client.start()
    // WebCrypto signs off the main thread: wait in real time, not only for microtasks.
    for (let i = 0; i < 200 && client.state !== 'ready'; i++) await new Promise((r) => setTimeout(r, 5)).then(() => settle())
    expect(client.state).toBe('ready')
    const sig = gw.of('connect')[0]?.body.sig as string
    expect(await verify(signer.publicKeySpki(), connectString(VECTOR.deviceId, VECTOR.nonce, '10.10.0.60:8443'), sig)).toBe(true)
  })
})

describe("the core's SHA-256", () => {
  it('matches crypto.subtle at every length around the block edges, and for the TEST-ONLY keys', async () => {
    for (let n = 0; n < 200; n++) {
      const data = Uint8Array.from({ length: n }, (_, i) => (i * 131 + n * 7) & 0xff)
      expect(sha256(data)).toEqual(new Uint8Array(await subtle.digest('SHA-256', data)))
    }
    for (const k of Object.values(vectors().keys)) expect(keySha256(b(k.spki))).toBe(k.key_sha256)
  })
})
