import bwipjs from 'bwip-js'
import { describe, expect, it } from 'vitest'
import { NEW_CODE } from '../api/fixtures'
import { rasterize, readQr } from '../test/qrRead'
import { QUIET, qrMatrix, qrPath } from './qr'

// The pairing QR code must read back as the link it was made from. The decoder is ZXing (a different implementation from the encoder, and the
// one the phones' scanners descend from), reading a bitmap of the very path the page draws; bwip-js (an independent encoder, a devDependency) makes
// foreign codes so that the harness is shown to read codes it did not make, and a damaged code is shown not to read.

const roundTrip = (text: string, scale = 4, pure = false): string | null => {
  const { d, size } = qrPath(qrMatrix(text))
  const { lum, side } = rasterize(d, size, scale)
  return readQr(lum, side, pure)
}

const PIN_1 = 'n4bQgYhMfWWaL+qgxVrQFaO/TxsrC4Is0V1sFbDwCgg='
const PIN_2 = '47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU='
/** Links as vox-api's `app_link` writes them (api/tests/unit/test_app_link.py): bare code, percent-encoded values, `p` only for a listed gateway. */
const LINKS = {
  'the fixture the API tests copy': NEW_CODE.app_link!,
  'no pin': 'photonvox://pair?c=K7MPQ2XR&a=https%3A%2F%2Fapi.vox.photonind.com&g=wss%3A%2F%2Fgw.vox.photonind.com%2Fv1%2Fdevice',
  'one pin, with + and / encoded': `photonvox://pair?c=K7MPQ2XR&a=http%3A%2F%2F192.168.1.20%3A8113&g=wss%3A%2F%2F10.10.0.60%3A8443%2Fv1%2Fdevice&p=${encodeURIComponent(PIN_1)}`,
  'two pins': `photonvox://pair?c=K7MPQ2XR&a=https%3A%2F%2Fapi.vox.photonind.com&g=wss%3A%2F%2Fgw.vox.photonind.com%2Fv1%2Fdevice&p=${encodeURIComponent(`${PIN_1},${PIN_2}`)}`,
}

describe('the QR encoder', () => {
  it('makes a square matrix with the three finder patterns', () => {
    const m = qrMatrix('hello')
    expect(m).toHaveLength(21)                                   // version 1
    expect(m.every((row) => row.length === 21)).toBe(true)
    const finder = (r: number, c: number) => [0, 6].every((i) => m[r]![c + i] && m[r + 6]![c + i] && m[r + i]![c] && m[r + i]![c + 6])
    expect([finder(0, 0), finder(0, 14), finder(14, 0)]).toEqual([true, true, true])
    expect(m[14 + 6]![14]).toBe(false)                            // no fourth one
  })

  it.each(Object.entries(LINKS))('reads back what it was given, finding the code in the picture as a scanner does: %s', (_name, link) => {
    for (const scale of [3, 4, 6]) expect(roundTrip(link, scale), `${scale} pixels a module`).toBe(link)
  })

  it('reads back the data module by module at the edge of every version it will use, and in the biggest code', () => {
    // Where the capacity of versions 1 to 15 at level M ends (14, 26, 42, 62, 84, 106, 122, 152, 180, 213, 251, 287, 331, 362, 412 bytes), and one over.
    const edges = [1, 14, 15, 26, 27, 42, 43, 62, 63, 84, 85, 106, 107, 122, 123, 152, 153, 180, 181, 213, 214, 251, 252, 287, 288, 331, 332, 362, 363, 412, 413]
    for (const n of edges) {
      const text = Array.from({ length: n }, (_, i) => 'photonvox?c=K7MPQ2XR&%2B/='[(i * 7) % 26]).join('')
      expect(roundTrip(text, 2, true), `${n} characters`).toBe(text)
    }
    const biggest = 'a-Z_0~9'.repeat(330)                      // 2310 bytes: version 40 at M holds 2331
    expect(qrMatrix(biggest)).toHaveLength(177)
    expect(roundTrip(biggest, 1, true)).toBe(biggest)
  }, 30_000)

  it('is as small as the text allows (error correction M): an app link without a pin fits in version 8 or smaller, with two pins in 12 or smaller', () => {
    const version = (text: string) => (qrMatrix(text).length - 17) / 4
    expect(version(LINKS['no pin'])).toBeLessThanOrEqual(8)
    expect(version(LINKS['two pins'])).toBeLessThanOrEqual(12)
  })

  it('refuses text longer than the largest code holds', () => {
    expect(() => qrMatrix('x'.repeat(2400))).toThrow()
  })

  it('the harness reads codes it did not make (bwip-js, an independent encoder) and not a damaged one', () => {
    const text = LINKS['one pin, with + and / encoded']
    const raw = bwipjs.raw('qrcode', text, { eclevel: 'M' })[0]!
    const side = raw.pixx
    const matrix = Array.from({ length: side }, (_, r) => Array.from({ length: side }, (_, c) => raw.pixs[r * side + c] === 1))
    const { d, size } = qrPath(matrix)
    const { lum, side: px } = rasterize(d, size)
    expect(readQr(lum, px, true)).toBe(text)
    // Wipe the three finder patterns of our own code: nothing is left to find, and the reader says so rather than guessing.
    const ours = qrMatrix(text)
    for (const [r0, c0] of [[0, 0], [0, ours.length - 7], [ours.length - 7, 0]] as const) {
      for (let r = r0; r < r0 + 7; r++) for (let c = c0; c < c0 + 7; c++) ours[r]![c] = false
    }
    const broken = qrPath(ours)
    const damaged = rasterize(broken.d, broken.size)
    expect(readQr(damaged.lum, damaged.side)).toBeNull()
    expect(readQr(damaged.lum, damaged.side, true)).toBeNull()
  })
})

describe('the QR path', () => {
  it('joins the dark modules of a row into runs and leaves the quiet zone around them', () => {
    const { d, size } = qrPath([[true, true, false, true], [false, false, false, false], [true, false, false, true], [false, true, true, false]])
    expect(size).toBe(4 + 2 * QUIET)
    expect(d).toBe('M4 4h2v1h-2zM7 4h1v1h-1zM4 6h1v1h-1zM7 6h1v1h-1zM5 7h2v1h-2z')
    expect(qrPath([[true]], 0)).toEqual({ d: 'M0 0h1v1h-1z', size: 1 })
    expect(qrPath([[false]])).toEqual({ d: '', size: 1 + 2 * QUIET })
  })

  it('the quiet zone is 4 modules, the standard’s', () => {
    expect(QUIET).toBe(4)
    const { d } = qrPath(qrMatrix('x'))
    const xs = [...d.matchAll(/M(\d+) (\d+)/gu)].flatMap((m) => [Number(m[1]), Number(m[2])])
    expect(Math.min(...xs)).toBe(QUIET)
  })
})
