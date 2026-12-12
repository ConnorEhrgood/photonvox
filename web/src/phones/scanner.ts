/**
 * The camera scanner (ARCHITECTURE §13): the browser's own BarcodeDetector where it exists (Chrome on Android, macOS), and ZXing
 * (@zxing/library, plain JavaScript: no WebAssembly, so the app's Content-Security-Policy needs no change) elsewhere, Safari on iOS among them.
 * Every barcode text read is handed to `onTexts`; label.ts makes the MAC and serial of them. ZXing reads one barcode per image, so each frame
 * is also read in overlapping horizontal bands: a label's barcodes sit one above the other, and each band holds one.
 */

export type Frame = { data: Uint8ClampedArray; width: number; height: number }
export interface Detector { kind: 'native' | 'zxing'; detect(video: HTMLVideoElement): Promise<string[]> }

interface NativeDetector { detect(source: unknown): Promise<{ rawValue: string }[]> }
interface NativeDetectorClass { new (opts: { formats: string[] }): NativeDetector; getSupportedFormats(): Promise<string[]> }
const WANTED = ['code_128', 'code_39', 'qr_code', 'data_matrix', 'ean_13', 'upc_a']

/** The browser's BarcodeDetector, when it has one that reads Code 128 (what Grandstream's MAC and serial barcodes are assumed to be). */
export async function nativeDetector(w: { BarcodeDetector?: unknown } = window as unknown as { BarcodeDetector?: unknown }): Promise<Detector | null> {
  const Cls = w.BarcodeDetector as NativeDetectorClass | undefined
  if (!Cls) return null
  let formats: string[]
  try { formats = await Cls.getSupportedFormats() } catch { return null }
  const use = WANTED.filter((f) => formats.includes(f))
  if (!use.includes('code_128')) return null
  const d = new Cls({ formats: use })
  return { kind: 'native', detect: async (video) => (await d.detect(video)).map((b) => b.rawValue) }
}

/** Grey levels (ITU-R BT.601) of an RGBA frame, what ZXing reads. */
export function luminance(f: Frame): Uint8ClampedArray {
  const out = new Uint8ClampedArray(f.width * f.height)
  for (let i = 0, j = 0; j < out.length; i += 4, j++) out[j] = (f.data[i] * 299 + f.data[i + 1] * 587 + f.data[i + 2] * 114) / 1000
  return out
}

/** The whole frame, then bands a quarter of its height that overlap by half: [top, height]. */
export function bands(height: number): [number, number][] {
  const h = Math.max(1, Math.floor(height / 4))
  const out: [number, number][] = [[0, height]]
  for (let top = 0; top + h <= height; top += Math.max(1, Math.floor(h / 2))) out.push([top, h])
  return out
}

/** A frame of the video, scaled to at most `maxWidth` pixels wide, from a canvas. */
export function grabber(doc: Document = document, maxWidth = 1280) {
  const canvas = doc.createElement('canvas')
  return (video: HTMLVideoElement): Frame | null => {
    const vw = video.videoWidth, vh = video.videoHeight
    if (!vw || !vh) return null
    const scale = Math.min(1, maxWidth / vw)
    canvas.width = Math.round(vw * scale)
    canvas.height = Math.round(vh * scale)
    const ctx = canvas.getContext('2d', { willReadFrequently: true }) as CanvasRenderingContext2D | null
    if (!ctx) return null
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height)
    return { data: img.data, width: img.width, height: img.height }
  }
}

type ZXing = typeof import('@zxing/library')

/** ZXing over the frame and its bands. `load` and `grab` are swapped in tests. */
export async function zxingDetector(load: () => Promise<ZXing> = () => import('@zxing/library'),
  grab: (v: HTMLVideoElement) => Frame | null = grabber()): Promise<Detector> {
  const Z = await load()
  const hints = new Map()
  hints.set(Z.DecodeHintType.POSSIBLE_FORMATS, [Z.BarcodeFormat.CODE_128, Z.BarcodeFormat.CODE_39, Z.BarcodeFormat.QR_CODE,
    Z.BarcodeFormat.DATA_MATRIX, Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.UPC_A])
  hints.set(Z.DecodeHintType.TRY_HARDER, true)
  const reader = new Z.MultiFormatReader()
  reader.setHints(hints)
  return {
    kind: 'zxing',
    detect: async (video) => {
      const f = grab(video)
      if (!f) return []
      const lum = luminance(f)
      const found = new Set<string>()
      for (const [top, h] of bands(f.height)) {
        const band = lum.subarray(top * f.width, (top + h) * f.width)
        try {
          const bitmap = new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.RGBLuminanceSource(band, f.width, h)))
          found.add(reader.decodeWithState(bitmap).getText())
        } catch { /* nothing readable in this band */ }
        reader.reset()
      }
      return [...found]
    },
  }
}

/** The best detector this browser has. */
export async function pickDetector(native = nativeDetector, zxing = zxingDetector): Promise<Detector> {
  return (await native()) ?? (await zxing())
}

export interface Camera { stream: MediaStream; stop(): void }

/** The back camera, asked for once the person taps "Start camera" (the browser asks permission; it needs HTTPS). */
export async function openCamera(media: Pick<MediaDevices, 'getUserMedia'> | undefined = navigator.mediaDevices): Promise<Camera> {
  if (!media?.getUserMedia) throw new Error('This browser can’t use a camera here. Type or paste the MAC and serial instead.')
  let stream: MediaStream
  try {
    stream = await media.getUserMedia({ video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false })
  } catch (e) {
    const name = (e as { name?: string }).name
    throw new Error(name === 'NotAllowedError' ? 'The camera was not allowed. Allow it in the browser’s settings, or type the MAC and serial instead.'
      : 'No camera could be opened. Type or paste the MAC and serial instead.')
  }
  return { stream, stop: () => stream.getTracks().forEach((t) => t.stop()) }
}

/** Reads the video every `everyMs` until stopped, handing each read's texts to `onTexts`. One read at a time. */
export function scanLoop(video: HTMLVideoElement, detector: Detector, onTexts: (texts: string[]) => void, everyMs = 200,
  timer: { set: (fn: () => void, ms: number) => number; clear: (id: number) => void } = { set: (f, ms) => window.setInterval(f, ms), clear: (id) => window.clearInterval(id) }) {
  let busy = false
  const id = timer.set(() => {
    if (busy) return
    busy = true
    detector.detect(video).then((texts) => { if (texts.length) onTexts(texts) }, () => {}).finally(() => { busy = false })
  }, everyMs)
  return () => timer.clear(id)
}

/** A short beep when a phone's MAC and serial are both read (where the browser allows sound). */
export function beep(Ctx: (new () => AudioContext) | undefined = (window as unknown as { AudioContext?: new () => AudioContext }).AudioContext) {
  if (!Ctx) return
  try {
    const ctx = new Ctx()
    const osc = ctx.createOscillator()
    osc.frequency.value = 1200
    osc.connect(ctx.destination)
    osc.start()
    osc.stop(ctx.currentTime + 0.12)
  } catch { /* no sound: the card is enough */ }
}
