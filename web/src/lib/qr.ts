// QR codes for the pairing panel (A3 lane Q). The encoder is `qrcode-generator` (Kazuhiko Arase, MIT, no dependencies, pinned exactly in
// package.json); it runs here, in the browser, and makes no request. The picture is vector: one SVG path, black on white with the quiet zone
// the standard asks for, so it scans from a screen in either theme and prints sharp.

import qrcode from 'qrcode-generator'

/** The standard's quiet zone, in modules. */
export const QUIET = 4

/** Dark modules by row, then column, for `text` (bytes: the pairing link is ASCII). Error correction M, the smallest version that holds the text.
 *  Throws when the text is longer than the biggest code holds (version 40 at M: 2331 bytes). */
export function qrMatrix(text: string): boolean[][] {
  const qr = qrcode(0, 'M')
  qr.addData(text, 'Byte')
  qr.make()
  const n = qr.getModuleCount()
  return Array.from({ length: n }, (_, r) => Array.from({ length: n }, (_, c) => qr.isDark(r, c)))
}

/** An SVG path of the dark modules, run by run (`M x y h<length> v1 h-<length> z`), in module units with the quiet zone as an offset, and the
 *  side of the picture in modules (for the viewBox). */
export function qrPath(matrix: boolean[][], quiet: number = QUIET): { d: string; size: number } {
  const parts: string[] = []
  matrix.forEach((row, r) => {
    for (let c = 0; c < row.length; c++) {
      if (!row[c]) continue
      let end = c
      while (end + 1 < row.length && row[end + 1]) end++
      parts.push(`M${c + quiet} ${r + quiet}h${end - c + 1}v1h-${end - c + 1}z`)
      c = end
    }
  })
  return { d: parts.join(''), size: matrix.length + 2 * quiet }
}
