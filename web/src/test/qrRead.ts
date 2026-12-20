// Reading a QR code back in tests: the path the page draws is rasterized and read with ZXing (@zxing/library, the reader the phone scanners descend from).
import { BinaryBitmap, DecodeHintType, HybridBinarizer, QRCodeReader, RGBLuminanceSource } from '@zxing/library'

/** Rasterize an SVG path of unit rectangles (`M x y h w v1 h-w z`, what qrPath writes) into grey levels, `scale` pixels a module. */
export function rasterize(d: string, size: number, scale = 4): { lum: Uint8ClampedArray; side: number } {
  const side = size * scale
  const lum = new Uint8ClampedArray(side * side).fill(255)
  const runs = [...d.matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/gu)]
  for (const [, x, y, w] of runs) {
    for (let py = Number(y) * scale; py < (Number(y) + 1) * scale; py++) {
      for (let px = Number(x) * scale; px < (Number(x) + Number(w)) * scale; px++) lum[py * side + px] = 0
    }
  }
  return { lum, side }
}

/** Read grey levels with ZXing's QR reader; null when it finds no code. `pure`: the image is only the code (as a rasterized path is), so ZXing skips
 *  locating it and decodes its modules: that proves the data. Without it ZXing first has to find the code, as a camera's reader does; its finder is
 *  not flawless on perfectly clean synthetic images (it misses some sizes of codes that bwip-js made too), so the data is proven in pure mode for every
 *  length and the finder only for the links the page really draws. */
export function readQr(lum: Uint8ClampedArray, side: number, pure = false): string | null {
  const hints = new Map<DecodeHintType, unknown>([[pure ? DecodeHintType.PURE_BARCODE : DecodeHintType.TRY_HARDER, true]])
  try {
    return new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(new RGBLuminanceSource(lum, side, side))), hints).getText()
  } catch {
    return null
  }
}
