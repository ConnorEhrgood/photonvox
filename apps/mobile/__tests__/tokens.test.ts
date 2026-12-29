// The Photon tokens in the app: in step with the repo's copy of them, the only colors the app has, and readable wherever the kit puts
// them. The contrast part follows photon-ui's test/tokens.test.js (the same arithmetic and the same pairs) and goes on to every pair the
// app's own kit can produce (src/ui/kit.tsx): text is 4.5:1 or better, the edge of a control or of a status 3:1 or better.

import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { alpha, channels, mix, over } from '../src/ui/color'
import { PHOTON } from '../src/ui/brand'
import { LARGE_LABEL, badgePaint, bannerPaint, buttonPaint, isLargeText, labelStyle, largeLabelAt, toneColor } from '../src/ui/kit'
import type { ButtonKind, Paint, Tone } from '../src/ui/kit'
import { SCHEME, themeFor } from '../src/ui/theme'
import type { Scheme, Theme } from '../src/ui/theme'
import * as tokens from '../src/ui/tokens'

const ROOT = join(__dirname, '..')
const CSS = readFileSync(join(ROOT, '../../web/src/tokens.css'), 'utf8')

// ---- in step ------------------------------------------------------------------------------------------------------------------------------
/** The declarations of one block of tokens.css, read here a second way (line by line, not with the script's own code). */
function declarations(selector: string): Map<string, string> {
  const lines = CSS.split('\n')
  const from = lines.indexOf(`${selector} {`)
  if (from < 0) throw new Error(`no "${selector} {" in tokens.css`)
  const out = new Map<string, string>()
  for (const line of lines.slice(from + 1)) {
    if (line === '}') return out
    const m = /^\s*(--[a-z0-9-]+):\s*(.+);\s*$/u.exec(line)
    if (m !== null) out.set(m[1] ?? '', (m[2] ?? '').trim())
  }
  throw new Error(`the "${selector}" block has no end`)
}

const camel = (name: string): string => name.slice(2).replace(/-([a-z0-9])/gu, (_, c: string) => c.toUpperCase())
const sixDigits = (hex: string): string => (hex.length === 4 ? `#${[...hex.slice(1)].map((c) => c + c).join('')}` : hex).toLowerCase()
const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/iu

describe('the tokens are in step with web/src/tokens.css', () => {
  const root = declarations(':root')
  const lightBlock = declarations(':root[data-theme="light"]')

  test('the script would write the file that is there', () => {
    const said = execFileSync('node', [join(ROOT, 'scripts/make-tokens.mjs'), '--check'], { encoding: 'utf8' })
    expect(said).toContain('in step')
  })

  test('every dark color token, with its value', () => {
    const hexes = [...root].filter(([, v]) => HEX.test(v))
    expect(hexes.length).toBeGreaterThanOrEqual(20)
    const want: Record<string, string> = Object.fromEntries(hexes.map(([n, v]) => [camel(n), sixDigits(v)]))
    want['accentSoft'] = alpha(want['accent'] ?? '', 16)
    expect(tokens.dark).toEqual(want)
  })

  test('every light color token: the light block over the dark one', () => {
    const merged = new Map([...root, ...lightBlock])
    const want: Record<string, string> = Object.fromEntries([...merged].filter(([, v]) => HEX.test(v)).map(([n, v]) => [camel(n), sixDigits(v)]))
    want['accentSoft'] = alpha(want['accent'] ?? '', 16)
    expect(tokens.light).toEqual(want)
    expect(Object.keys(tokens.light).sort()).toEqual(Object.keys(tokens.dark).sort())
  })

  test('the soft accent is the color-mix the CSS writes, worked out: the accent at 16% alpha', () => {
    expect(root.get('--accent-soft')).toBe('color-mix(in srgb, var(--accent) 16%, transparent)')
    expect(tokens.dark.accentSoft).toBe(`${tokens.dark.accent}29`) // round(0.16 * 255) = 41 = 0x29
    expect(channels(tokens.dark.accentSoft)[3]).toBeCloseTo(0.16, 2)
    // No other token is a color-mix: a new one needs a person to look (the script stops on a form it does not know).
    expect([...root, ...lightBlock].filter(([, v]) => v.startsWith('color-mix(')).map(([n]) => n)).toEqual(['--accent-soft'])
  })

  test('radius and space', () => {
    const px = (name: string): number => Number((root.get(name) ?? '').replace(/px$/u, ''))
    expect(tokens.radius).toEqual({ md: px('--radius'), sm: px('--radius-sm'), lg: px('--radius-lg'), pill: px('--radius-pill') })
    expect(tokens.radius).toEqual({ md: 8, sm: 6, lg: 12, pill: 999 })
    const rem = [...root].filter(([n]) => n.startsWith('--space-')).map(([n, v]) => [n.slice('--space-'.length), Number(v.replace(/rem$/u, '')) * 16])
    expect(tokens.space).toEqual(Object.fromEntries(rem))
    expect(tokens.space).toEqual({ 1: 4, 2: 8, 3: 12, 4: 16, 5: 24, 6: 32 })
  })

  test('the app is dark, and the Android window says the same colors', () => {
    expect(SCHEME).toBe('dark')
    const colors = readFileSync(join(ROOT, 'android/app/src/main/res/values/photon_colors.xml'), 'utf8')
    const android = (name: string): string | undefined => new RegExp(`<color name="${name}">(#[0-9a-fA-F]{6})</color>`, 'u').exec(colors)?.[1]?.toLowerCase()
    expect(android('photon_background')).toBe(tokens.dark.bg)
    expect(android('ic_launcher_background')).toBe(tokens.dark.bg)
    expect(android('photon_brand')).toBe(tokens.dark.brand)
    expect(android('photon_accent')).toBe(tokens.dark.accent)
  })
})

// ---- no color is typed anywhere else ------------------------------------------------------------------------------------------------------
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name)
    return statSync(p).isDirectory() ? files(p) : /\.(?:ts|tsx|js|jsx)$/u.test(name) ? [p] : []
  })
}

// The CSS color names a person is likely to type. 'transparent' is not a color: it is the absence of one, and the kit uses it.
const NAMED = ['white', 'black', 'red', 'green', 'blue', 'gray', 'grey', 'yellow', 'orange', 'purple', 'pink', 'brown', 'cyan', 'magenta', 'silver', 'gold', 'navy', 'teal', 'lime', 'maroon', 'olive', 'aqua', 'fuchsia', 'crimson', 'tomato', 'salmon', 'indigo', 'violet', 'dodgerblue', 'royalblue', 'steelblue', 'skyblue', 'lightgray', 'lightgrey', 'darkgray', 'darkgrey', 'dimgray', 'gainsboro', 'whitesmoke', 'limegreen', 'forestgreen', 'seagreen', 'firebrick', 'darkred', 'orangered', 'goldenrod', 'slategray']
const LITERALS: [string, RegExp][] = [
  ['a hex color', /#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b/iu],
  ['rgb() or hsl()', /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color-mix|color)\(/iu],
  ['a platform color', /\b(?:PlatformColor|DynamicColorIOS|processColor)\b/u],
  ['a named color', new RegExp(`['"\`](?:${NAMED.join('|')})['"\`]`, 'iu')],
]

/** Every place in `text` where a color is typed, as "line: what". */
function typedColors(text: string): string[] {
  return text.split('\n').flatMap((line, i) => LITERALS.filter(([, re]) => re.test(line)).map(([what]) => `${i + 1}: ${what}: ${line.trim().slice(0, 90)}`))
}

describe('no color is typed outside the generated tokens', () => {
  const GENERATED = 'src/ui/tokens.ts'
  const scanned = [...files(join(ROOT, 'src')), join(ROOT, 'App.tsx'), join(ROOT, 'index.js')].map((p) => relative(ROOT, p)).filter((p) => p !== GENERATED)

  test('the scan sees the screens, the kit and the app', () => {
    for (const p of ['src/ui/kit.tsx', 'src/ui/theme.ts', 'src/ui/color.ts', 'src/ui/Icon.tsx', 'src/AppShell.tsx', 'src/screens/CallScreen.tsx', 'src/screens/DevSettings.tsx', 'App.tsx']) expect(scanned).toContain(p)
    expect(scanned.length).toBeGreaterThan(40)
  })

  test('not in src/, not in App.tsx: comments included', () => {
    const found = scanned.flatMap((p) => typedColors(readFileSync(join(ROOT, p), 'utf8')).map((hit) => `${p}:${hit}`))
    expect(found).toEqual([])
  })

  test('the scan finds what it is for', () => {
    expect(typedColors("const a = { color: '#4ade80' }")).toHaveLength(1)
    expect(typedColors("const a = { color: '#fff' }")).toHaveLength(1)
    expect(typedColors("const a = { color: '#4f8cff29' }")).toHaveLength(1)
    expect(typedColors('const a = { backgroundColor: "rgba(0, 0, 0, 0.5)" }')).toHaveLength(1)
    expect(typedColors('.setColor(Color.rgb(27, 110, 243))')).toHaveLength(1)
    expect(typedColors("const a = { color: 'white' }")).toHaveLength(1)
    expect(typedColors("const a = { color: PlatformColor('?attr/colorAccent') }")).toHaveLength(1)
    expect(typedColors("const a = { backgroundColor: 'transparent', color: t.text }")).toEqual([])
    // and the generated file is full of them, so the exception is a real one
    expect(typedColors(readFileSync(join(ROOT, GENERATED), 'utf8')).length).toBeGreaterThan(40)
  })

  // Kotlin and Java: a Color call, or a color as an int with any alpha (0x800F1115 as much as 0xFF0F1115).
  const NATIVE = /\bColor\.(?:rgb|argb|parseColor|valueOf|[A-Z]{3,})\b|\b0x[0-9a-fA-F]{8}\b/u
  test('the Kotlin side takes its colors from the resources made of the tokens', () => {
    const kotlin = files2(join(ROOT, 'android/app/src'), /\.(?:kt|java)$/u).filter((p) => !p.includes('/test/'))
    expect(kotlin.length).toBeGreaterThan(10)
    const found = kotlin.flatMap((p) =>
      readFileSync(p, 'utf8')
        .split('\n')
        .flatMap((line, i) => (NATIVE.test(line) ? [`${relative(ROOT, p)}:${i + 1}: ${line.trim()}`] : [])),
    )
    expect(found).toEqual([])
    expect(['val c = 0x800F1115.toInt()', 'b.setColor(0xFF0F1115.toInt())', 'Color.parseColor("#0F1115")'].filter((l) => !NATIVE.test(l))).toEqual([])
  })

  test('the Android resources type a color in values/photon_colors.xml alone (the generated one)', () => {
    const xml = files2(join(ROOT, 'android/app/src/main/res'), /\.xml$/u).filter((p) => !p.endsWith('/values/photon_colors.xml'))
    expect(xml.length).toBeGreaterThan(5)
    const found = xml.flatMap((p) => typedColors(readFileSync(p, 'utf8')).map((hit) => `${relative(ROOT, p)}:${hit}`))
    expect(found).toEqual([])
    expect(typedColors('<color name="probe">#FF0000</color>')).toHaveLength(1)
  })
})

function files2(dir: string, re: RegExp): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name)
    return statSync(p).isDirectory() ? files2(p, re) : re.test(name) ? [p] : []
  })
}

// ---- contrast -----------------------------------------------------------------------------------------------------------------------------
// WCAG 2 relative luminance and contrast ratio, as photon-ui's test/tokens.test.js has them.
const lin = (c: number): number => {
  const v = c / 255
  return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
}
function lum(color: string): number {
  const [r, g, b, a] = channels(color)
  if (a !== 1) throw new Error(`${color} is see-through: put it over its ground first`)
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}
function ratio(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x) as [number, number]
  return (hi + 0.05) / (lo + 0.05)
}
/** A paint on its ground: nothing ('transparent') shows the ground, a see-through tint mixes with it. */
const on = (paint: string, ground: string): string => (paint === 'transparent' ? ground : over(paint, ground))

const TEXT = 4.5
/** WCAG's large text (19 dp bold or 24 dp and up) needs 3:1. Only a label that is large (kit.tsx labelStyle) gets it. */
const LARGE = 3
/** What a kind's words on its fill must reach: 4.5:1, or 3:1 where the kit draws them as large text. */
const wordMin = (kind: ButtonKind): number => (isLargeText(labelStyle(kind)) ? LARGE : TEXT)
const EDGE = 3
const SCHEMES: Scheme[] = ['dark', 'light']
const KINDS: ButtonKind[] = ['primary', 'secondary', 'ghost', 'danger', 'call']
const TONES: Tone[] = ['neutral', 'info', 'ok', 'warn', 'error']

/** What the kit is drawn on: the page, a card, and a pressed row. */
const grounds = (t: Theme): [string, string][] => [
  ['the page', t.bg],
  ['a card', t.surface],
]

interface Pair {
  what: string
  fg: string
  bg: string
  min: number
}

/** A paint's pairs on one ground: the word and the icon on the fill, and (when asked) the edge against what is around it. */
function paintPairs(what: string, p: Paint, ground: string, opts: { edge: boolean; iconIsText?: boolean; wordMin?: number }): Pair[] {
  const fill = on(p.fill, ground)
  const word = opts.wordMin ?? TEXT
  const out: Pair[] = [
    { what: `${what}: word on fill`, fg: p.label, bg: fill, min: word },
    // An icon is a shape, not text: 3:1 (WCAG 1.4.11). Where it has the word's color it passes with the word.
    { what: `${what}: icon on fill`, fg: p.icon, bg: fill, min: opts.iconIsText === true ? word : EDGE },
  ]
  if (opts.edge) out.push({ what: `${what}: edge on ground`, fg: on(p.edge, ground), bg: ground, min: EDGE })
  return out
}

function kitPairs(t: Theme): Pair[] {
  const out: Pair[] = []
  for (const [where, ground] of grounds(t)) {
    // Buttons, in every state a person can see. (A disabled button is dimmed and exempt, as everywhere.)
    for (const kind of KINDS) {
      for (const pressed of [false, true]) {
        const state = pressed ? 'pressed' : 'at rest'
        const p = buttonPaint(t, kind, { pressed })
        const filled = kind === 'primary' || kind === 'danger' || kind === 'call'
        // A filled button is its fill: at rest the fill itself must stand off the ground. (Under a finger its word still passes 4.5:1;
        // the web's hover red on a card is a little under 3:1, see the test below. The green stands off the ground pressed too.) A secondary
        // button has an edge that must. A ghost button has neither (it is a word with an icon; the tab bar and its pill say where it is).
        out.push(...paintPairs(`${kind} button, ${state}, on ${where}`, p, ground, { edge: (filled && (!pressed || kind === 'call')) || kind === 'secondary', iconIsText: true, wordMin: wordMin(kind) }))
        if (kind === 'secondary' || kind === 'ghost') {
          const s = buttonPaint(t, kind, { selected: true, pressed })
          out.push(...paintPairs(`selected ${kind} button (the soft accent pill), ${state}, on ${where}`, s, ground, { edge: kind === 'secondary' }))
        }
      }
    }
    // Badges: the word in the text color on the tint, the icon in the status color.
    for (const tone of TONES) {
      out.push(...paintPairs(`${tone} badge on ${where}`, badgePaint(t, tone), ground, { edge: false, iconIsText: tone === 'neutral' }))
    }
    out.push(...paintPairs(`dashed badge on ${where}`, badgePaint(t, 'ok', true), ground, { edge: true, iconIsText: true }))
    // Banners: the status color is the edge (3 dp on the left) and the icon.
    for (const tone of ['info', 'warn', 'urgent'] as const) {
      const p = bannerPaint(t, tone)
      out.push(...paintPairs(`${tone} banner on ${where}`, p, ground, { edge: true }))
      out.push({ what: `${tone} banner on ${where}: edge on its own fill`, fg: p.edge, bg: on(p.fill, ground), min: EDGE })
    }
    // A card's status edge (3 dp): against the page it lies on and against the card itself.
    for (const tone of TONES.filter((x) => x !== 'neutral')) {
      out.push({ what: `${tone} status edge on ${where}`, fg: toneColor(t, tone), bg: ground, min: EDGE })
    }
    // Text and status-colored icons a screen puts down itself (grep the screens for `t.`): all of these are used as text somewhere.
    for (const [name, c] of [['text', t.text], ['textDim', t.textDim], ['accent', t.accent], ['danger', t.danger], ['sevInfo', t.sevInfo], ['sevWarning', t.sevWarning], ['sevError', t.sevError], ['sevOk', t.sevOk]] as const) {
      out.push({ what: `${name} on ${where}`, fg: c, bg: ground, min: TEXT })
    }
    // A text field: what is typed, the hint, and the edge at rest and with the focus, against the field and against the ground.
    out.push({ what: `input text, on ${where}`, fg: t.text, bg: t.surfaceRaised, min: TEXT })
    out.push({ what: `input hint, on ${where}`, fg: t.textDim, bg: t.surfaceRaised, min: TEXT })
    for (const [state, edge] of [['at rest', t.borderStrong], ['focused', t.accent]] as const) {
      out.push({ what: `input edge ${state}, against the field`, fg: edge, bg: t.surfaceRaised, min: EDGE })
      out.push({ what: `input edge ${state}, on ${where}`, fg: edge, bg: ground, min: EDGE })
    }
    // The switch in Settings: the track against the ground, the thumb against the track.
    for (const [state, track] of [['off', t.borderStrong], ['on', t.accentStrong]] as const) {
      out.push({ what: `switch ${state}: track on ${where}`, fg: track, bg: ground, min: EDGE })
      out.push({ what: `switch ${state}: thumb on track`, fg: t.text, bg: track, min: EDGE })
    }
  }
  // A row under the finger (People): its text on the hover surface.
  out.push({ what: 'text on a pressed row', fg: t.text, bg: t.surfaceHover, min: TEXT })
  // An empty list (kit Empty, after .ph-empty): dim words inside a dashed edge, on the page.
  out.push({ what: 'empty list: words on the page', fg: t.textDim, bg: t.bg, min: TEXT })
  out.push({ what: 'empty list: dashed edge on the page', fg: t.borderStrong, bg: t.bg, min: EDGE })
  // The brand row at the top of every tab: the name on the bar's surface. (The mark is the brand's own picture: see the brand test below.)
  out.push({ what: 'brand row: name on the bar', fg: t.text, bg: t.surface, min: TEXT })
  return out
}

describe('contrast', () => {
  test('the arithmetic is the standard one', () => {
    expect(ratio('#000000', '#ffffff')).toBeCloseTo(21, 5)
    expect(ratio('#ffffff', '#ffffff')).toBe(1)
    expect(ratio('#777777', '#ffffff')).toBeCloseTo(4.48, 2) // the well-known "just under" gray
    expect(over(alpha('#ffffff', 50), '#000000')).toBe('#808080')
    expect(mix('#ffffff', 50, '#000000')).toBe('#808080')
  })

  // photon-ui's own pairs, on the app's copy of the tokens.
  type Name = Exclude<keyof tokens.Tokens, 'brand'>
  const PAIRS: [Name, Name, number][] = [
    ['text', 'bg', TEXT],
    ['text', 'surface', TEXT],
    ['textDim', 'surface', TEXT],
    ['textDim', 'surfaceRaised', TEXT],
    ['textDim', 'bg', TEXT],
    ['accent', 'surface', TEXT],
    ['danger', 'surface', TEXT],
    ['onAccent', 'accentStrong', TEXT],
    ['onAccent', 'accentStrongHover', TEXT],
    ['onDanger', 'dangerStrong', TEXT],
    ['onDanger', 'dangerStrongHover', TEXT],
    // Large text only (photon-ui DESIGN.md: white on --ok-strong is for 19 px bold and up): the kit draws these words large, see below.
    ['onOk', 'okStrong', LARGE],
    ['onOk', 'okStrongHover', LARGE],
    ['okStrong', 'bg', EDGE],
    ['okStrong', 'surface', EDGE],
    ['okStrongHover', 'bg', EDGE],
    ['okStrongHover', 'surface', EDGE],
    ['sevInfo', 'surface', TEXT],
    ['sevWarning', 'surface', TEXT],
    ['sevError', 'surface', TEXT],
    ['sevOk', 'surface', TEXT],
    ['borderStrong', 'surfaceRaised', EDGE],
    ['borderStrong', 'surface', EDGE],
    ['sevWarning', 'surface', EDGE],
    ['sevOk', 'surface', EDGE],
  ]
  for (const scheme of SCHEMES) {
    test(`${scheme}: the Photon pairs`, () => {
      const t = themeFor(scheme)
      const bad = PAIRS.filter(([fg, bg, min]) => ratio(t[fg], t[bg]) < min).map(([fg, bg, min]) => `${fg} on ${bg}: ${ratio(t[fg], t[bg]).toFixed(2)} < ${min}`)
      expect(bad).toEqual([])
    })

    test(`${scheme}: every pair the kit can produce`, () => {
      const pairs = kitPairs(themeFor(scheme))
      expect(pairs.length).toBeGreaterThan(150)
      const bad = pairs.filter((p) => ratio(p.fg, p.bg) < p.min).map((p) => `${p.what}: ${ratio(p.fg, p.bg).toFixed(2)} < ${p.min}`)
      expect(bad).toEqual([])
    })
  }

  test('a filled "Answer" or "Call": white words on the strong green, at rest and pressed, in both themes', () => {
    for (const scheme of SCHEMES) {
      const t = themeFor(scheme)
      // White, from the tokens (--on-ok), never the page's dark: no dark lettering on a filled green.
      expect(t.onOk).toBe(tokens[scheme].onOk)
      expect(t.onOk).toBe('#ffffff')
      for (const pressed of [false, true]) {
        const p = buttonPaint(t, 'call', { pressed })
        expect(p).toEqual({ fill: pressed ? t.okStrongHover : t.okStrong, edge: p.fill, label: t.onOk, icon: t.onOk })
        expect(ratio(p.label, p.fill)).toBeGreaterThanOrEqual(wordMin('call'))
        for (const ground of [t.bg, t.surface]) expect(ratio(p.fill, ground)).toBeGreaterThanOrEqual(EDGE)
      }
    }
    // Why not the status green: white on it is about 2:1 in the product's (dark) theme.
    expect(ratio(tokens.dark.onOk, tokens.dark.sevOk)).toBeLessThan(2.1)
  })

  test('white on the call green (--ok-strong) is large text only: Call, Answer and the Decline beside it are 19 bold', () => {
    // The call green (--ok-strong): white on it is under 4.5:1 (4.05 and 4.64 pressed), so a small label on it would fail; large text needs 3:1.
    expect([ratio(tokens.dark.onOk, tokens.dark.okStrong), ratio(tokens.dark.onOk, tokens.dark.okStrongHover)].map((r) => r.toFixed(2))).toEqual(['4.05', '4.64'])
    expect(LARGE_LABEL).toEqual({ fontSize: 19, fontWeight: '700' })
    expect(isLargeText(LARGE_LABEL)).toBe(true)
    expect(labelStyle('call')).toBe(LARGE_LABEL)
    expect(labelStyle('danger', { pair: true })).toBe(LARGE_LABEL) // Decline beside Answer: the same label, so the two look alike
    for (const kind of ['primary', 'secondary', 'ghost', 'danger'] as const) expect(labelStyle(kind)).toEqual({ fontSize: 17, fontWeight: '600' })
    // The rule bites: a label under large text on the green is under its minimum.
    for (const small of [{ fontSize: 17, fontWeight: '700' }, { fontSize: 19, fontWeight: '600' }, { fontSize: 18, fontWeight: '700' }] as const) expect(isLargeText(small)).toBe(false)
    expect(ratio(tokens.dark.onOk, tokens.dark.okStrong)).toBeLessThan(TEXT)
    expect(isLargeText({ fontSize: 24, fontWeight: '500' })).toBe(true)
  })

  test('a large label stays large at every font size setting: never under 19 dp drawn', () => {
    // Android's font size settings (0.85 "Small" to 2.0, the largest): drawn size = fontSize x scale (Android 14 scales large sizes less
    // above 1, never under the size itself).
    for (const scale of [0.85, 0.9, 1, 1.15, 1.3, 1.5, 1.8, 2]) {
      const { fontSize } = largeLabelAt(scale)
      expect(fontSize * Math.min(scale, 1)).toBeCloseTo(19, 9)
      expect(isLargeText({ fontSize: fontSize * Math.min(scale, 1), fontWeight: LARGE_LABEL.fontWeight })).toBe(true)
    }
    expect(largeLabelAt(1)).toEqual({ fontSize: 19 }) // the default: as designed
    expect(largeLabelAt(0)).toEqual({ fontSize: 19 }) // a scale the phone did not give: the design size
  })

  test('no paint puts words on the status green, and no green fill carries dark words', () => {
    for (const scheme of SCHEMES) {
      const t = themeFor(scheme)
      const greens = new Set([t.sevOk, t.okStrong, t.okStrongHover])
      const paints: [string, Paint][] = [
        ...KINDS.flatMap((k) => [false, true].flatMap((pressed) => [false, true].map((selected) => [`${k} pressed=${pressed} selected=${selected}`, buttonPaint(t, k, { pressed, selected })] as [string, Paint]))),
        ...TONES.flatMap((tone) => [[`${tone} badge`, badgePaint(t, tone)], [`${tone} dashed badge`, badgePaint(t, tone, true)]] as [string, Paint][]),
        ...(['info', 'warn', 'urgent'] as const).map((tone) => [`${tone} banner`, bannerPaint(t, tone)] as [string, Paint]),
      ]
      const bad = paints.filter(([, p]) => p.fill === t.sevOk || (greens.has(p.fill) && (p.label !== t.onOk || p.icon !== t.onOk))).map(([what]) => what)
      expect(bad).toEqual([])
      // The scan below sees screens; this sees that the call kind is the one kind with a green fill.
      expect(paints.filter(([, p]) => greens.has(p.fill)).map(([what]) => what.split(' ')[0])).toEqual(['call', 'call', 'call', 'call'])
    }
  })

  test('no screen fills anything with the status green (sevOk is for words, icons, edges and dots)', () => {
    const FILL = /\b(?:backgroundColor|fill|trackColor|thumbColor)\b[^\n]{0,80}?\bsevOk\b/u
    expect(FILL.test("backgroundColor: t.sevOk")).toBe(true) // the scan finds what it is for
    expect(FILL.test("iconColor={t.sevOk}")).toBe(false)
    const files = [join(ROOT, 'App.tsx'), ...files2(join(ROOT, 'src'), /\.tsx?$/u)]
    const hits = files.flatMap((f) => readFileSync(f, 'utf8').split('\n').map((line, i) => [`${relative(ROOT, f)}:${i + 1}`, line] as const)).filter(([, line]) => FILL.test(line))
    expect(hits.map(([where]) => where)).toEqual([])
  })

  // Where the greens may be named at all (review L2): a scan for fills alone misses a fill through a variable, and a screen's own green
  // fill with other words. The strong green and its words belong to the kit and the theme; the status green to the few places that
  // draw a status with it (the kit's tones, Settings' diagnostics line).
  const GREEN_PLACES: Record<string, readonly string[]> = {
    okStrong: ['src/ui/kit.tsx', 'src/ui/theme.ts'],
    okStrongHover: ['src/ui/kit.tsx', 'src/ui/theme.ts'],
    onOk: ['src/ui/kit.tsx', 'src/ui/theme.ts'],
    sevOk: ['src/ui/kit.tsx', 'src/ui/theme.ts', 'src/screens/SettingsScreen.tsx'],
  }
  /** Each place a file names a green token where it may not. tokens.ts (generated) holds them all and is not scanned. */
  function greenOutOfPlace(files: [string, string][]): string[] {
    const out: string[] = []
    for (const [path, text] of files) {
      if (path === 'src/ui/tokens.ts') continue
      text.split('\n').forEach((line, i) => {
        for (const [name, places] of Object.entries(GREEN_PLACES)) if (new RegExp(`\\b${name}\\b`, 'u').test(line) && !places.includes(path)) out.push(`${path}:${i + 1} ${name}`)
      })
    }
    return out
  }

  test('the green tokens are named only where they belong (the kit, the theme, the status lines)', () => {
    // The scan finds what it is for: the reviewer's two plants, a status-green fill through a variable and a screen's own strong-green fill.
    expect(greenOutOfPlace([['src/screens/DialerScreen.tsx', 'const go = useTheme().sevOk\n<View style={[styles.row, { backgroundColor: go }]}>']])).toEqual(['src/screens/DialerScreen.tsx:1 sevOk'])
    expect(greenOutOfPlace([['src/screens/DialerScreen.tsx', '<View style={{ backgroundColor: useTheme().okStrong }}><Text style={{ color: useTheme().bg }}>Go</Text></View>']])).toEqual(['src/screens/DialerScreen.tsx:1 okStrong'])
    expect(greenOutOfPlace([['src/ui/kit.tsx', 'const fill = pressed ? t.okStrongHover : t.okStrong']])).toEqual([])
    const files = [join(ROOT, 'App.tsx'), ...files2(join(ROOT, 'src'), /\.tsx?$/u)].map((f) => [relative(ROOT, f).split('\\').join('/'), readFileSync(f, 'utf8')] as [string, string])
    expect(files.length).toBeGreaterThan(30)
    expect(greenOutOfPlace(files)).toEqual([])
  })

  test('why the selected tab keeps its word in the text color: accent on the soft accent is under 4.5:1', () => {
    const t = themeFor('dark')
    expect(ratio(t.accent, over(t.accentSoft, t.surface))).toBeLessThan(TEXT)
    expect(ratio(t.accent, over(t.accentSoft, t.surface))).toBeGreaterThanOrEqual(EDGE)
    expect(buttonPaint(t, 'ghost', { selected: true })).toEqual({ fill: t.accentSoft, edge: 'transparent', label: t.text, icon: t.accent })
  })

  test('filled buttons use the strong tokens, never --accent or a status color with white text', () => {
    for (const scheme of SCHEMES) {
      const t = themeFor(scheme)
      expect(buttonPaint(t, 'primary')).toMatchObject({ fill: t.accentStrong, label: t.onAccent })
      expect(buttonPaint(t, 'danger')).toMatchObject({ fill: t.dangerStrong, label: t.onDanger })
      expect(buttonPaint(t, 'call')).toMatchObject({ fill: t.okStrong, label: t.onOk })
    }
  })

  test('a pressed filled button: its word passes on its fill; the hover red against a card is a note for photon-ui', () => {
    const t = themeFor('dark')
    for (const kind of ['primary', 'danger', 'call'] as const) {
      const p = buttonPaint(t, kind, { pressed: true })
      expect(ratio(p.label, p.fill)).toBeGreaterThanOrEqual(wordMin(kind))
      expect(ratio(p.label, p.fill)).toBeGreaterThanOrEqual(ratio(buttonPaint(t, kind).label, buttonPaint(t, kind).fill) - 0.001) // never worse than at rest
    }
    // --danger-strong-hover on --surface: 2.91:1. At rest (--danger-strong) it is over 3:1. photon-ui's own test has no fill-on-ground pair.
    expect(ratio(t.dangerStrongHover, t.surface)).toBeLessThan(EDGE)
    expect(ratio(t.dangerStrongHover, t.surface)).toBeGreaterThan(2.9)
    expect(ratio(t.dangerStrong, t.surface)).toBeGreaterThanOrEqual(EDGE)
  })

  test('the brand yellow is identity only: the theme does not carry it, and nothing is painted with it', () => {
    const yellow = tokens.dark.brand
    expect(tokens.light.brand).toBe(yellow) // one yellow, whatever the scheme
    for (const scheme of SCHEMES) {
      const t = themeFor(scheme)
      // Not in the theme at all: a screen that asks for it does not pass the typecheck, and at run time it is not there either.
      expect(Object.keys(t)).not.toContain('brand')
      expect(Object.values(t)).not.toContain(yellow)
      const paints: Paint[] = [
        ...KINDS.flatMap((k) => [buttonPaint(t, k), buttonPaint(t, k, { pressed: true }), buttonPaint(t, k, { selected: true }), buttonPaint(t, k, { selected: true, pressed: true })]),
        ...TONES.flatMap((tone) => [badgePaint(t, tone), badgePaint(t, tone, true)]),
        ...(['info', 'warn', 'urgent'] as const).map((tone) => bannerPaint(t, tone)),
      ]
      const used = new Set(paints.flatMap((p) => [p.fill, p.edge, p.label, p.icon]).map((c) => c.slice(0, 7)))
      expect(used.has(yellow)).toBe(false)
      expect(TONES.map((tone) => toneColor(t, tone))).not.toContain(yellow)
    }
    // In src/ the token is read in one file: the Photon default of the brand the app shows inside. Another brand leaves no yellow behind.
    const readers = [...files(join(ROOT, 'src')), join(ROOT, 'App.tsx')]
      .map((p) => relative(ROOT, p))
      .filter((p) => p !== 'src/ui/tokens.ts' && /\.brand\b/u.test(readFileSync(join(ROOT, p), 'utf8')))
    expect(readers).toEqual(['src/ui/brand.ts'])
    expect(PHOTON.mark.tint).toBe(yellow)
    // The ring on the brand bar and on the page (dark): a shape, 3:1 and far more.
    expect(ratio(yellow, tokens.dark.surface)).toBeGreaterThan(10)
    expect(ratio(yellow, tokens.dark.bg)).toBeGreaterThan(10)
  })
})
