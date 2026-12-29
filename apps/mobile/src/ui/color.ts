// Color arithmetic for the kit. React Native has no CSS color-mix, so the tints the Photon kit writes as a color-mix (a badge's fill and
// edge, a warning banner's fill) are worked out here as fixed colors, with the same srgb arithmetic. No color literal lives in this file:
// every input is a token (tokens.ts), and __tests__/tokens.test.ts scans this file like every other.

/** Red, green, blue (0 to 255) and alpha (0 to 1) of a token: six hex digits, or eight with the alpha byte last. */
export function channels(color: string): [number, number, number, number] {
  const m = /^#([0-9a-f]{6})([0-9a-f]{2})?$/iu.exec(color)
  if (m === null) throw new Error(`not a token color: ${color}`)
  const n = parseInt(m[1] ?? '', 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, m[2] === undefined ? 1 : parseInt(m[2], 16) / 255]
}

const byte = (n: number): string => Math.round(Math.min(255, Math.max(0, n))).toString(16).padStart(2, '0')
const write = (r: number, g: number, b: number, a?: number): string => ['#', byte(r), byte(g), byte(b), a === undefined ? '' : byte(a * 255)].join('')

/** The CSS color-mix of a color with transparent, in srgb, at pct percent: the color, with pct percent of its alpha. */
export function alpha(color: string, pct: number): string {
  const [r, g, b, a] = channels(color)
  return write(r, g, b, (a * pct) / 100)
}

/** The CSS color-mix of two solid colors, in srgb, at pct percent of the first: one solid color. */
export function mix(color: string, pct: number, base: string): string {
  const c = channels(color)
  const d = channels(base)
  const p = pct / 100
  return write(c[0] * p + d[0] * (1 - p), c[1] * p + d[1] * (1 - p), c[2] * p + d[2] * (1 - p))
}

/** What the eye gets when `top` (which may be see-through) is painted over the solid `base`. The contrast test measures against this. */
export function over(top: string, base: string): string {
  const c = channels(top)
  const d = channels(base)
  return write(c[0] * c[3] + d[0] * (1 - c[3]), c[1] * c[3] + d[1] * (1 - c[3]), c[2] * c[3] + d[2] * (1 - c[3]))
}
