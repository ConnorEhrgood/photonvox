import { describe, expect, it, vi } from 'vitest'
import { bands, beep, grabber, luminance, nativeDetector, openCamera, pickDetector, scanLoop, zxingDetector } from './scanner'

const video = (w = 4, h = 8) => ({ videoWidth: w, videoHeight: h }) as unknown as HTMLVideoElement

describe('the scanner', () => {
  it('uses the browser’s BarcodeDetector only when it reads Code 128', async () => {
    expect(await nativeDetector({})).toBeNull()
    const make = (formats: string[] | Error) => {
      const detect = vi.fn(async () => [{ rawValue: '000B82ED16CF' }, { rawValue: '20EYZK0JA0ED16CF' }])
      class BD { constructor(public opts: { formats: string[] }) {} detect = detect
        static getSupportedFormats = async () => { if (formats instanceof Error) throw formats; return formats } }
      return BD
    }
    expect(await nativeDetector({ BarcodeDetector: make(new Error('x')) })).toBeNull()
    expect(await nativeDetector({ BarcodeDetector: make(['qr_code']) })).toBeNull()
    const d = await nativeDetector({ BarcodeDetector: make(['code_128', 'qr_code', 'aztec']) })
    expect(d!.kind).toBe('native')
    expect(await d!.detect(video())).toEqual(['000B82ED16CF', '20EYZK0JA0ED16CF'])
  })

  it('turns a frame to grey levels and reads it whole and in overlapping bands', () => {
    expect(Array.from(luminance({ data: new Uint8ClampedArray([255, 255, 255, 255, 0, 0, 0, 255]), width: 2, height: 1 }))).toEqual([255, 0])
    expect(bands(8)).toEqual([[0, 8], [0, 2], [1, 2], [2, 2], [3, 2], [4, 2], [5, 2], [6, 2]])
    expect(bands(2)[0]).toEqual([0, 2])
  })

  it('grabs frames from a canvas, scaled down, and nothing before the video has a size', () => {
    const ctx = { drawImage: vi.fn(), getImageData: vi.fn((_x, _y, w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h })) }
    const canvas = { width: 0, height: 0, getContext: vi.fn(() => ctx) }
    const doc = { createElement: () => canvas } as unknown as Document
    const grab = grabber(doc, 2)
    expect(grab(video(0, 0))).toBeNull()
    const f = grab(video(4, 8))!
    expect([f.width, f.height, canvas.width, canvas.height]).toEqual([2, 4, 2, 4])
    canvas.getContext = vi.fn(() => null as never)
    expect(grab(video())).toBeNull()
  })

  it('reads with ZXing where the browser has no reader of its own', async () => {
    const texts = ['000B82ED16CF', '20EYZK0JA0ED16CF']
    let n = 0
    const Z = {
      DecodeHintType: { POSSIBLE_FORMATS: 1, TRY_HARDER: 2 },
      BarcodeFormat: { CODE_128: 'a', CODE_39: 'b', QR_CODE: 'c', DATA_MATRIX: 'd', EAN_13: 'e', UPC_A: 'f' },
      MultiFormatReader: class { setHints = vi.fn(); reset = vi.fn(); decodeWithState() { if (n++ % 3 === 2) throw new Error('nothing'); return { getText: () => texts[n % 2] } } },
      BinaryBitmap: class { constructor(public b: unknown) {} },
      HybridBinarizer: class { constructor(public s: unknown) {} },
      RGBLuminanceSource: class { constructor(public l: Uint8ClampedArray, public w: number, public h: number) {} },
    }
    const frame = { data: new Uint8ClampedArray(4 * 8 * 4), width: 4, height: 8 }
    const d = await zxingDetector(async () => Z as never, (v) => (v.videoWidth ? frame : null))
    expect(d.kind).toBe('zxing')
    expect((await d.detect(video())).sort()).toEqual([...texts].sort())
    expect(await d.detect(video(0, 0))).toEqual([])
  })

  it('picks the browser’s reader first, else ZXing', async () => {
    const native = { kind: 'native' as const, detect: async () => [] }
    const z = { kind: 'zxing' as const, detect: async () => [] }
    expect(await pickDetector(async () => native, async () => z)).toBe(native)
    expect(await pickDetector(async () => null, async () => z)).toBe(z)
  })

  it('opens the back camera, and says plainly when it cannot', async () => {
    await expect(openCamera(undefined)).rejects.toThrow(/can’t use a camera/)
    await expect(openCamera({ getUserMedia: async () => { throw Object.assign(new Error('x'), { name: 'NotAllowedError' }) } })).rejects.toThrow(/not allowed/)
    await expect(openCamera({ getUserMedia: async () => { throw new Error('x') } })).rejects.toThrow(/No camera/)
    const stop = vi.fn()
    const gum = vi.fn(async () => ({ getTracks: () => [{ stop }] }) as unknown as MediaStream)
    const cam = await openCamera({ getUserMedia: gum })
    expect(gum.mock.calls[0][0]).toMatchObject({ video: { facingMode: { ideal: 'environment' } }, audio: false })
    cam.stop()
    expect(stop).toHaveBeenCalled()
  })

  it('reads one frame at a time, hands on what it found, and stops', async () => {
    let tick: () => void = () => {}
    const timer = { set: vi.fn((fn: () => void) => { tick = fn; return 7 }), clear: vi.fn() }
    let release: (t: string[]) => void = () => {}
    const detect = vi.fn(() => new Promise<string[]>((r) => { release = r }))
    const got: string[][] = []
    const stop = scanLoop(video(), { kind: 'zxing', detect }, (t) => got.push(t), 100, timer)
    tick(); tick()                               // the second tick finds the first read still busy
    expect(detect).toHaveBeenCalledTimes(1)
    release(['000B82ED16CF'])
    await new Promise((r) => setTimeout(r, 0))
    tick()
    release([])                                  // nothing read: nothing handed on
    await new Promise((r) => setTimeout(r, 0))
    detect.mockImplementationOnce(() => Promise.reject(new Error('x')))
    tick()
    await new Promise((r) => setTimeout(r, 0))
    expect(got).toEqual([['000B82ED16CF']])
    stop()
    expect(timer.clear).toHaveBeenCalledWith(7)
  })

  it('reads with the window’s timer by default', () => {
    vi.useFakeTimers()
    const detect = vi.fn(async () => [])
    const stop = scanLoop(video(), { kind: 'zxing', detect }, () => {}, 50)
    vi.advanceTimersByTime(60)
    expect(detect).toHaveBeenCalled()
    stop()
    vi.useRealTimers()
  })

  it('beeps where it can, and stays quiet where it cannot', () => {
    beep(undefined)
    const osc = { frequency: { value: 0 }, connect: vi.fn(), start: vi.fn(), stop: vi.fn() }
    class Ctx { currentTime = 1; destination = {}; createOscillator = () => osc }
    beep(Ctx as never)
    expect(osc.start).toHaveBeenCalled()
    class Broken { constructor() { throw new Error('no audio') } }
    expect(() => beep(Broken as never)).not.toThrow()
  })
})
