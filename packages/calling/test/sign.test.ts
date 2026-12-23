// src/core/device/sign.ts and sha256.ts against the contract's vectors (contract/calling/v1/vectors.json; docs/A1-PLAN.md §6.3, P1): the
// connect, enroll and pair strings byte for byte (vectorSigner answers only the exact vector string), strict base64url, the connect host,
// pairing codes, DER to P1363 (the short-r vector), and every refusal.
import { describe, expect, it } from 'vitest'
import { FORMS } from '../src/core/protocol/guard'
import {
  LABELS, SigningError, base64url, connectHost, connectString, enrollProof, enrollString, fromBase64url, hex, isP256Spki, keySha256,
  normalizePairingCode, p1363FromDer, pairProof, pairString, signConnect, signString, utf8,
} from '../src/core/device/sign'
import { sha256 } from '../src/core/device/sha256'
import type { Signer } from '../src/core/device/keys'
import { slotOf } from '../src/core/device/keys'
import { bytes, vectorSigner, vectors } from './vectors'
import type { SignatureCase } from './vectors'

const V = vectors()
const valid = (name: string): SignatureCase => V.signatures.find((s) => s.name === name) as SignatureCase
const urlFor = (host: string): string => `wss://${host}/v1/device`
const fixed = (sig: Uint8Array, spki = bytes(V.keys['device']?.spki as string)): Signer => ({ publicKeySpki: () => spki, sign: async () => sig })

describe('the signing strings reproduce every valid vector byte for byte', () => {
  it('labels', () => {
    expect(LABELS).toEqual({ connect: 'photonvox-connect.v1', enroll: 'photonvox-enroll.v1', pair: 'photonvox-pair.v1' })
  })

  for (const c of V.signatures.filter((s) => s.valid && ['connect', 'enroll', 'pair'].includes(s.label))) { // the others are test/push.test.ts's and test/self.test.ts's
    it(c.name, async () => {
      const f = c.fields
      const signer = vectorSigner(c.key)
      let sig: string
      if (c.label === 'connect') {
        expect(connectString(f['device_id'] as string, f['nonce'] as string, f['host'] as string)).toBe(c.string)
        sig = await signConnect(signer, f['device_id'] as string, f['nonce'] as string, urlFor(f['host'] as string))
      } else if (c.label === 'enroll') {
        expect(enrollString(f['tenant_id'] as string, f['user_key'] as string, f['key_sha256'] as string, f['t'] as number)).toBe(c.string)
        const proof = await enrollProof(signer, f['tenant_id'] as string, f['user_key'] as string, f['t'] as number)
        expect(proof.t).toBe(f['t'])
        sig = proof.sig
      } else {
        expect(pairString(f['code'] as string, f['key_sha256'] as string, f['t'] as number)).toBe(c.string)
        const proof = await pairProof(signer, `${(f['code'] as string).slice(0, 4).toLowerCase()}-${(f['code'] as string).slice(4)}`, f['t'] as number)
        expect([proof.code, proof.t]).toEqual([f['code'], f['t']])
        sig = proof.sig
      }
      expect(sig).toBe(c.sig)
      expect(FORMS.signature.re.test(sig)).toBe(true)
      expect(signer.signed).toEqual([c.name])
    })
  }

  it('the connect host on port 443 is the bare host, from any form of the URL', async () => {
    const c = valid('connect to a gateway on port 443 (no port in the host)')
    const f = c.fields
    for (const url of ['wss://gw1.vox.example/v1/device', 'wss://GW1.Vox.Example:443/v1/device', 'WSS://gw1.vox.example']) {
      expect(await signConnect(vectorSigner(), f['device_id'] as string, f['nonce'] as string, url)).toBe(c.sig)
    }
  })
})

describe('what the key store gives is checked', () => {
  const connect = valid('connect')
  const f = connect.fields
  const sign = (s: Signer): Promise<string> => signConnect(s, f['device_id'] as string, f['nonce'] as string, urlFor(f['host'] as string))

  it.each([
    ['connect: 63 bytes', 'gave 63 bytes'],
    ['connect: the short r or s left unpadded (63 bytes)', 'gave 63 bytes'],
    ['connect: r and s zero', 'r or s as zero'],
    ['connect: the same signature DER-encoded', 'bytes; a P1363 signature is 64'],
  ])('%s is refused', async (name, message) => {
    await expect(sign(fixed(bytes(valid(name).sig)))).rejects.toThrow(message)
  })

  it('a zero s alone is refused, and a valid signature with a zero byte at the end of r is not', async () => {
    const sig = bytes(connect.sig)
    const zeroS = sig.slice()
    zeroS.fill(0, 32)
    await expect(signString(fixed(zeroS), 'x')).rejects.toBeInstanceOf(SigningError)
    const lastR = sig.slice()
    lastR[31] = 0
    expect(await signString(fixed(lastR), 'x')).toBe(base64url(lastR))
  })

  it('a URL the gateway could not match is refused before anything is signed', async () => {
    const signer = vectorSigner()
    await expect(signConnect(signer, 'd', 'n', 'https://gw1.vox.example/v1/device')).rejects.toThrow('not a wss: URL')
    expect(signer.signed).toEqual([])
  })

  it('enroll and pair refuse a key that is not an uncompressed P-256 SPKI, and pair a code that is not one', async () => {
    const spki = bytes(V.keys['device']?.spki as string)
    await expect(enrollProof(fixed(bytes(connect.sig), spki.slice(0, 90)), 't', 'u', 1)).rejects.toThrow('not an uncompressed P-256')
    await expect(pairProof(vectorSigner(), 'K7MP-Q2X0', 1)).rejects.toThrow('not a pairing code')
  })
})

describe('keys', () => {
  it('key_sha256 is the SHA-256 of the SPKI', () => {
    for (const k of Object.values(V.keys)) expect(keySha256(bytes(k.spki))).toBe(k.key_sha256)
  })

  it('only an uncompressed P-256 SPKI is one', () => {
    const spki = bytes(V.keys['device']?.spki as string)
    expect(isP256Spki(spki)).toBe(true)
    const compressed = spki.slice()
    compressed[26] = 0x02
    const otherCurve = spki.slice()
    otherCurve[22] = 0x22 // secp384r1's last OID byte
    expect([spki.slice(0, 90), compressed, otherCurve, bytes(V.keys['device']?.pkcs8 as string)].map(isP256Spki)).toEqual([false, false, false, false])
  })

  it('a device is kept under <tenant_id>:<user_key>', () => {
    expect(slotOf('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-ada')).toBe('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40:u-ada')
  })
})

describe('DER to P1363', () => {
  /** DER from P1363, as a key store writes it: each half minimal, with a zero byte before a high bit. */
  function der(p1363: Uint8Array): Uint8Array {
    const int = (half: Uint8Array): number[] => {
      let i = 0
      while (i < half.length - 1 && half[i] === 0) i++
      const rest = Array.from(half.subarray(i))
      return (rest[0] as number) & 0x80 ? [0, ...rest] : rest
    }
    const r = int(p1363.subarray(0, 32))
    const s = int(p1363.subarray(32))
    return Uint8Array.from([0x30, r.length + s.length + 4, 0x02, r.length, ...r, 0x02, s.length, ...s])
  }

  it("turns the vector's DER-encoded signature back into the valid one", () => {
    expect(base64url(p1363FromDer(bytes(valid('connect: the same signature DER-encoded').sig)) as Uint8Array)).toBe(valid('connect').sig)
  })

  it('left-pads a short r or s (the vector a conversion that does not pad fails)', () => {
    const short = valid('connect whose r or s is shorter than 32 bytes (left-padded with zero bytes)')
    const d = der(bytes(short.sig))
    expect(d.length).toBeLessThan(70)
    expect(base64url(p1363FromDer(d) as Uint8Array)).toBe(short.sig)
  })

  it('reads every valid vector the same way', () => {
    for (const c of V.signatures.filter((s) => s.valid)) expect(base64url(p1363FromDer(der(bytes(c.sig))) as Uint8Array)).toBe(c.sig)
  })

  it('refuses anything that is not strict DER', () => {
    const good = der(bytes(valid('connect').sig))
    const edit = (f: (b: number[]) => void): Uint8Array => { const b = Array.from(good); f(b); return Uint8Array.from(b) }
    const rLen = good[3] as number
    const cases: [string, Uint8Array][] = [
      ['too short', Uint8Array.of(0x30, 0x06, 0x02, 0x01, 0x01, 0x02, 0x01)],
      ['not a SEQUENCE', edit((b) => { b[0] = 0x31 })],
      ['a wrong SEQUENCE length', edit((b) => { b[1] = (b[1] as number) + 1 })],
      ['r not an INTEGER', edit((b) => { b[2] = 0x03 })],
      ['r of length zero', Uint8Array.of(0x30, 0x06, 0x02, 0x00, 0x02, 0x02, 0x01, 0x01)],
      ['r longer than what is left', Uint8Array.of(0x30, 0x06, 0x02, 0x09, 0x01, 0x02, 0x01, 0x01)],
      ['r negative', Uint8Array.of(0x30, 0x06, 0x02, 0x01, 0x80, 0x02, 0x01, 0x01)],
      ['r with a needless leading zero', Uint8Array.of(0x30, 0x07, 0x02, 0x02, 0x00, 0x7f, 0x02, 0x01, 0x01)],
      ['r of 33 bytes past its sign byte', Uint8Array.from([0x30, 0x27, 0x02, 0x22, 0x00, ...new Array<number>(33).fill(0x80), 0x02, 0x01, 0x01])],
      ['no s', Uint8Array.from([0x30, rLen + 2, ...good.subarray(2, 4 + rLen)])],
      ['bytes after s', Uint8Array.from([0x30, (good[1] as number) + 1, ...good.subarray(2), 0x00])],
    ]
    for (const [why, d] of cases) expect(p1363FromDer(d), why).toBeNull()
    expect(p1363FromDer(Uint8Array.of(0x30, 0x06, 0x02, 0x01, 0x00, 0x02, 0x01, 0x01))).toEqual(Uint8Array.from([...new Array<number>(63).fill(0), 1]))
  })
})

describe('encodings', () => {
  it.each(V.base64url)('base64url $text', ({ text, hex: want }) => {
    const got = fromBase64url(text)
    expect(got === null ? null : hex(got)).toBe(want)
    if (got !== null) expect(base64url(got)).toBe(text)
  })

  it('base64url round-trips every length and refuses stray bits', () => {
    for (let n = 0; n < 70; n++) {
      const b = Uint8Array.from({ length: n }, (_, i) => (i * 37 + n) & 0xff)
      expect(fromBase64url(base64url(b))).toEqual(b)
    }
    expect(fromBase64url('AR')).toBeNull()
    expect(fromBase64url('AQJ')).toBeNull()
  })

  it.each(V.hosts)('host of $url', ({ url, host }) => {
    expect(connectHost(url)).toBe(host)
  })

  it.each([
    ['wss://[FD00::60]/v1/device', '[fd00::60]'],
    ['wss://gw1.vox.example:8443', 'gw1.vox.example:8443'],
    ['wss://gw1.vox.example:00443/x?y#z', 'gw1.vox.example'],
    ['wss://gw1.vox.example?x', 'gw1.vox.example'],
    ['ws://gw1.vox.example/v1/device', null],
    ['https://gw1.vox.example/v1/device', null],
    ['wss://user@gw1.vox.example/v1/device', null],
    ['wss://gw1.vox.example:0/v1/device', null],
    ['wss://gw1.vox.example:65536/v1/device', null],
    ['wss://gw1.vox.example:/v1/device', null],
    ['wss://gw1.vöx.example/v1/device', null],
    ['wss:///v1/device', null],
    ['wss://gw1.vox.example/a b', null],
  ])('host of %s is %s', (url, host) => {
    expect(connectHost(url)).toBe(host)
  })

  it.each(V.codes)('pairing code $typed', ({ typed, normalized }) => {
    expect(normalizePairingCode(typed)).toBe(normalized)
  })

  it('writes UTF-8 as TextEncoder does', () => {
    expect(hex(utf8('aé€\u{1f4de}\ud800'))).toBe('61' + 'c3a9' + 'e282ac' + 'f09f939e' + 'efbfbd')
  })
})

describe('SHA-256', () => {
  const H = (s: string | Uint8Array): string => hex(sha256(typeof s === 'string' ? utf8(s) : s))
  it('matches the FIPS 180-4 examples', () => {
    expect(H('')).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
    expect(H('abc')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    expect(H('abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq')).toBe('248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1')
    expect(H(new Uint8Array(1000000).fill(0x61))).toBe('cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0')
  })
})
