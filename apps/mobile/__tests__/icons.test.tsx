// The app's icons (src/ui/icons.ts, drawn into pictures by scripts/make-icons.mjs) and the Android side of the look: the launcher icon, the
// launch screen, the notification icons, the dark theme. All of it is read from the files: Jest draws no picture and nothing here runs on a
// phone, so these tests say what the app ships, not how a phone shows it.
//   - The pictures are in step with what they were drawn from: the paths, the picture size and the icon family's copy.
//   - Every picture is there, in its size, and white on transparent where it gets tinted.
//   - Every path is used and has its Material Design Icons name beside it.
//   - An icon says nothing to a screen reader and always has words beside it; every button has a name.
//   - The Android project uses the app's own drawables and the brand color, and is dark from the first frame.

import { createHash } from 'node:crypto'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { inflateSync } from 'node:zlib'
import React from 'react'
import { Linking, Pressable, Text, View } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import ts from 'typescript'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { Icon } from '../src/ui/Icon'
import { ICON_FILES, ICON_HASH, ICON_PX, RING_RATIO } from '../src/ui/iconFiles'
import { PATHS } from '../src/ui/icons'
import { dark } from '../src/ui/tokens'
import { harness, uuidN } from './helpers/harness'
import type { Harness, Options } from './helpers/harness'

const ROOT = join(__dirname, '..')
const UI = join(ROOT, 'src/ui')
const RES = join(ROOT, 'android/app/src/main/res')
const KOTLIN = join(ROOT, 'android/app/src/main/java/com/photonind/vox')
const NAMES = Object.keys(PATHS)
const text = (path: string): string => readFileSync(join(ROOT, path), 'utf8')

/** Android's screen densities: pixels for one dp. */
const DENSITIES = { mdpi: 1, hdpi: 1.5, xhdpi: 2, xxhdpi: 3, xxxhdpi: 4 } as const
/** The notifications about calls, and the icon of the app's set each one shows: a call shape. */
const CALL_SHAPES = { incoming: 'incoming', missed: 'missed', disconnected: 'disconnected' } as const
/** All four notification icons. `connected` (stay connected, PhotonForegroundService) is the app's own sign: the phone of its launcher icon. */
const STATUS = [...Object.keys(CALL_SHAPES), 'connected'] as const

// ---- reading a picture ------------------------------------------------------------------------------------------------------------------
interface Picture {
  width: number
  height: number
  /** Four bytes for each pixel: red, green, blue, and how solid it is. */
  rgba: Buffer
}

/** A PNG as make-icons.mjs writes them: 8 bits, RGBA, not interlaced. */
function picture(file: string): Picture {
  const b = readFileSync(file)
  if (b.toString('latin1', 0, 8) !== '\x89PNG\r\n\x1a\n') throw new Error(`${file} is not a PNG`)
  let width = 0
  let height = 0
  const packed: Buffer[] = []
  for (let at = 8; at < b.length; ) {
    const length = b.readUInt32BE(at)
    const type = b.toString('latin1', at + 4, at + 8)
    const body = b.subarray(at + 8, at + 8 + length)
    if (type === 'IHDR') {
      width = body.readUInt32BE(0)
      height = body.readUInt32BE(4)
      if (body[8] !== 8 || body[9] !== 6 || body[12] !== 0) throw new Error(`${file} is not an 8-bit RGBA picture without interlace`)
    } else if (type === 'IDAT') packed.push(body)
    at += 12 + length
  }
  const raw = inflateSync(Buffer.concat(packed))
  const stride = width * 4
  const rgba = Buffer.alloc(stride * height)
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)] ?? 0
    for (let i = 0; i < stride; i++) {
      const left = i >= 4 ? (rgba[y * stride + i - 4] ?? 0) : 0
      const up = y > 0 ? (rgba[(y - 1) * stride + i] ?? 0) : 0
      const corner = i >= 4 && y > 0 ? (rgba[(y - 1) * stride + i - 4] ?? 0) : 0
      let guess = 0
      if (filter === 1) guess = left
      else if (filter === 2) guess = up
      else if (filter === 3) guess = (left + up) >> 1
      else if (filter === 4) {
        const q = left + up - corner
        const [dl, du, dc] = [Math.abs(q - left), Math.abs(q - up), Math.abs(q - corner)]
        guess = dl <= du && dl <= dc ? left : du <= dc ? up : corner
      } else if (filter !== 0) throw new Error(`${file}: row filter ${filter}`)
      rgba[y * stride + i] = ((raw[y * (stride + 1) + 1 + i] ?? 0) + guess) & 255
    }
  }
  return { width, height, rgba }
}

/** A picture's size from its header alone (for the large ones). */
function sizeOf(file: string): { width: number; height: number } {
  const b = readFileSync(file)
  return { width: b.readUInt32BE(16), height: b.readUInt32BE(20) }
}

/** What a picture is made of: pixels that are not white, pixels that are drawn, pixels that are clear. */
function ink(p: Picture): { colored: number; drawn: number; clear: number } {
  let colored = 0
  let drawn = 0
  let clear = 0
  for (let i = 0; i < p.rgba.length; i += 4) {
    if (p.rgba[i] !== 255 || p.rgba[i + 1] !== 255 || p.rgba[i + 2] !== 255) colored++
    const solid = p.rgba[i + 3] ?? 0
    if (solid > 127) drawn++
    else if (solid === 0) clear++
  }
  return { colored, drawn, clear }
}

/** White on transparent: tinting gives it one color (Image tintColor in the app, the system for a notification or a themed icon). */
function expectWhiteOnTransparent(file: string, side: { width: number; height: number }): void {
  const p = picture(file)
  const made = ink(p)
  expect({ file: relative(ROOT, file), width: p.width, height: p.height, colored: made.colored }).toEqual({ file: relative(ROOT, file), ...side, colored: 0 })
  expect(made.drawn).toBeGreaterThan(0) // it draws something
  expect(made.clear).toBeGreaterThan(made.drawn / 4) // and it is a shape, not a filled square
}

// ---- which icons the sources name -----------------------------------------------------------------------------------------------------
/** The app's own source files. */
function sources(dir = join(ROOT, 'src')): string[] {
  const out: string[] = []
  for (const f of readdirSync(dir)) {
    const p = join(dir, f)
    if (statSync(p).isDirectory()) out.push(...sources(p))
    else if (/\.tsx?$/u.test(f)) out.push(p)
  }
  return dir === join(ROOT, 'src') ? [...out, join(ROOT, 'App.tsx')] : out
}

/**
 * The icon names a source file writes down. It reads the syntax only (no types), in the places a name can stand:
 *   icon="phone", icon={muted ? 'micOff' : 'mic'}        an `icon` attribute (and `name` on <Icon>)
 *   { tone: 'ok', icon: 'ok' }                           an `icon` property
 *   const X: Record<..., IconName> = { a: 'handset' }    a table typed as icon names
 *   const f = (s): IconName => s === 'x' ? 'held' : ...  a function that gives an icon name
 * A string that is compared with (`s === 'held'`) is not a name: only what the expression can come to counts.
 */
function iconNames(file: string, source: string): string[] {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const out: string[] = []
  const comesTo = (n: ts.Node | undefined): void => {
    if (n === undefined) return
    if (ts.isStringLiteralLike(n)) out.push(n.text)
    else if (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isSatisfiesExpression(n) || ts.isJsxExpression(n)) comesTo(n.expression)
    else if (ts.isConditionalExpression(n)) {
      comesTo(n.whenTrue)
      comesTo(n.whenFalse)
    } else if (ts.isBinaryExpression(n) && (n.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken || n.operatorToken.kind === ts.SyntaxKind.BarBarToken)) {
      comesTo(n.left)
      comesTo(n.right)
    } else if (ts.isObjectLiteralExpression(n)) for (const p of n.properties) if (ts.isPropertyAssignment(p)) comesTo(p.initializer)
  }
  const returns = (n: ts.Node): void => {
    if (ts.isReturnStatement(n)) comesTo(n.expression)
    else if (!ts.isFunctionLike(n)) ts.forEachChild(n, returns)
  }
  const givesIconName = (type: ts.TypeNode | undefined): boolean => type !== undefined && /^(?:IconName|Record<.*,\s*IconName>)$/su.test(type.getText(tree))
  const visit = (n: ts.Node): void => {
    if (ts.isJsxAttribute(n) && ts.isIdentifier(n.name)) {
      const tag = n.parent.parent.tagName.getText(tree)
      if (n.name.text === 'icon' || (n.name.text === 'name' && tag === 'Icon')) comesTo(n.initializer)
    } else if (ts.isPropertyAssignment(n) && (ts.isIdentifier(n.name) || ts.isStringLiteralLike(n.name)) && n.name.text === 'icon') comesTo(n.initializer)
    else if (ts.isVariableDeclaration(n) && givesIconName(n.type)) comesTo(n.initializer)
    else if ((ts.isArrowFunction(n) || ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n)) && givesIconName(n.type) && n.body !== undefined) {
      if (ts.isBlock(n.body)) ts.forEachChild(n.body, returns)
      else comesTo(n.body)
    }
    ts.forEachChild(n, visit)
  }
  visit(tree)
  return out
}

// ---- the app on the screen ----------------------------------------------------------------------------------------------------------------
type Node = ReturnType<typeof screen.getByTestId>

async function mounted(options: Options = {}): Promise<Harness> {
  const h = await harness(options)
  render(
    <HubProvider hub={h.hub}>
      <AppShell bundle={h.b} />
    </HubProvider>,
  )
  await act(async () => h.settle())
  return h
}

const press = async (h: Harness, name: string): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await act(async () => h.settle())
}

/** An outgoing call that was answered; the app shows its call screen. */
async function callUp(h: Harness, number = '202'): Promise<string> {
  const o = await act(async () => {
    const r = await h.hub.dial(number)
    await h.settle()
    return r
  })
  if (o.kind !== 'call') throw new Error('not dialed')
  await act(async () => {
    h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far' })
    await h.settle()
  })
  return o.id
}

const ring = (h: Harness, n: number, from: { number: string; name?: string }): Promise<void> => act(async () => h.ring(uuidN(n), from))

/** The words a part of the screen shows. */
function words(n: Node): string {
  const out: string[] = []
  const walk = (x: Node | string): void => {
    if (typeof x === 'string') out.push(x)
    else for (const c of x.children) walk(c as Node | string)
  }
  walk(n)
  return out.join(' ').trim()
}

/** The view a node sits in. */
function box(n: Node): Node {
  let p = n.parent
  while (p !== null && (p.type as unknown) !== 'View') p = p.parent
  if (p === null) throw new Error('an icon outside any view')
  return p
}

const drawn = new Set<string>()

/**
 * What must hold for whatever is on the screen: every button has a name, every icon is hidden from the screen reader and has words beside
 * it (in its own view, or in the view around it when the icon has a small view to itself, as in a banner).
 */
function expectLabeled(where: string): void {
  const buttons = screen.queryAllByRole('button')
  const unnamed = buttons.filter((b) => (((b.props as { accessibilityLabel?: string }).accessibilityLabel ?? '') + words(b)).trim() === '')
  expect({ where, unnamed: unnamed.length }).toEqual({ where, unnamed: 0 })
  expect({ where, named: screen.queryAllByRole('button', { name: /\S/u }).length }).toEqual({ where, named: buttons.length })

  const icons = screen.queryAllByTestId(/^icon-/u, { includeHiddenElements: true })
  for (const icon of icons) {
    const id = String((icon.props as { testID: string }).testID)
    drawn.add(id.replace(/^icon-/u, ''))
    expect({ where, id, ...(icon.props as Record<string, unknown>) }).toMatchObject({ where, id, accessible: false, 'aria-hidden': true, importantForAccessibility: 'no' })
    // In a button, the words are the button's own: a name given only to the screen reader, or a word in the next button, is not enough.
    let button = icon.parent
    while (button !== null && (button.props as { accessibilityRole?: string }).accessibilityRole !== 'button') button = button.parent
    const beside = button !== null ? words(button) : words(box(icon)) || words(box(box(icon)))
    expect({ where, id, wordless: beside === '' }).toEqual({ where, id, wordless: false })
  }
  // A screen reader meets no icon at all: the words say it.
  expect({ where, heard: screen.queryAllByTestId(/^icon-/u).length }).toEqual({ where, heard: 0 })
}

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

// ---- the pictures -------------------------------------------------------------------------------------------------------------------------
describe('the pictures are in step with what they were drawn from', () => {
  test('the paths, the picture size and the icon family copy give the hash make-icons.mjs wrote down', () => {
    // A changed path, a new icon or a changed family without `node scripts/make-icons.mjs` fails here.
    const family = text('scripts/photon-app-icons.mjs')
    const hash = createHash('sha256').update(Object.entries(PATHS).map(([n, d]) => `${n}=${d}\n`).join('') + `px=${ICON_PX}\n` + family).digest('hex')
    expect(hash).toBe(ICON_HASH)
  })

  test('the launcher drawing is the generated copy of the Photon apps\' icon family, and nothing else draws it', () => {
    const family = text('scripts/photon-app-icons.mjs')
    expect(family.split('\n')[0]).toMatch(/^\/\/ GENERATED from @photon\/ui by scripts\/app-icons\.mjs\. Do not edit here: change photon-ui, then re-run it\. photon-ui [0-9a-f]{12}$/u)
    // The family's colors are the tokens' (the copy is text here: the tests need no photon-ui checkout).
    expect(family).toContain(`export const TILE = "${dark.bg}";`)
    expect(family).toContain(`export const RING_COLOR = "${dark.brand}";`)
    expect(family).toContain(`export const SIGN_COLOR = "${dark.text}";`)
    expect(family).toContain('vox: { name: "PhotonVox", sign: "phone" }')
    const script = text('scripts/make-icons.mjs')
    expect(script).toContain("from './photon-app-icons.mjs'")
    expect(existsSync(join(ROOT, 'scripts/launcher-art.mjs'))).toBe(false)
    for (const f of ['scripts/make-icons.mjs', 'NOTICE', '../../docs/A3-ANDROID.md']) expect(text(f)).not.toMatch(/placeholder composition/iu)
  })

  test('every icon has its picture and its Material Design Icons name; no picture is left over', () => {
    expect(readdirSync(join(UI, 'icons')).sort()).toEqual(NAMES.map((n) => `${n}.png`).sort())
    expect(Object.keys(ICON_FILES).sort()).toEqual([...NAMES].sort())
    const lines = text('src/ui/icons.ts').split('\n').filter((l) => /^ {2}\w+: '/u.test(l))
    expect(lines).toHaveLength(NAMES.length)
    for (const l of lines) expect(l).toMatch(/^ {2}\w+: '[^']+', \/\/ mdi[A-Z]\w+(?: \(.+\))?$/u)
    // The license line names both places the paths are used.
    const notice = text('NOTICE')
    for (const said of ['Material Design Icons', 'Apache License 2.0', '@mdi/js 7.4.47', 'src/ui/icons.ts', 'scripts/photon-app-icons.mjs', 'mdiPhone']) expect(notice).toContain(said)
  })

  test('the app\'s icons and the ring are white on transparent, so the text\'s color can tint them', () => {
    for (const n of NAMES) expectWhiteOnTransparent(join(UI, `icons/${n}.png`), { width: ICON_PX, height: ICON_PX })
    const ring = sizeOf(join(UI, 'ring.png'))
    expect(ring.width / ring.height).toBe(RING_RATIO)
    expectWhiteOnTransparent(join(UI, 'ring.png'), { width: 320, height: 200 })
  })
})

describe('the Android pictures', () => {
  test('the notification icons: the app\'s own shapes, white on transparent, 24 dp in every density', () => {
    for (const [dpi, k] of Object.entries(DENSITIES)) {
      expect(readdirSync(join(RES, `drawable-${dpi}`)).sort()).toEqual([...STATUS.map((w) => `ic_stat_pv_${w}.png`), 'splash_icon.png'].sort())
      for (const what of STATUS) expectWhiteOnTransparent(join(RES, `drawable-${dpi}/ic_stat_pv_${what}.png`), { width: 24 * k, height: 24 * k })
    }
  })

  test('a notification about a call keeps a call shape: each is an icon of the app\'s set, and the four differ (the state is in the shape, not the color)', () => {
    const seen = new Set<string>()
    for (const [what, name] of Object.entries(CALL_SHAPES)) {
      const file = readFileSync(join(RES, `drawable-xxxhdpi/ic_stat_pv_${what}.png`))
      expect({ what, same: file.equals(readFileSync(join(UI, `icons/${name}.png`))) }).toEqual({ what, same: true })
      seen.add(file.toString('base64'))
    }
    seen.add(readFileSync(join(RES, 'drawable-xxxhdpi/ic_stat_pv_connected.png')).toString('base64'))
    expect(seen.size).toBe(4)
  })

  test('"connected" is the app\'s plain sign, the filled phone of its launcher icon: no call in progress, no talking handset', () => {
    // Shown all the time Stay connected is on (and, the same notification, during a call): it says only that the app is there, so it is
    // the app's sign (photon-ui DESIGN.md, "App icons"), drawn from the icon family's copy like the launcher icon.
    const script = text('scripts/make-icons.mjs')
    expect(script).toContain('const SIGN = SIGNS[APPS[APP].sign].d')
    expect(script).toMatch(/const STATUS = \{[^}]*\bconnected: SIGN\b[^}]*\}/u)
    expect(text('scripts/photon-app-icons.mjs')).toMatch(/\n {2}phone: \{ mdi: "mdiPhone", d: "/u)
    // The pixels, against the app's own pictures at the same size (96 px): the outline phone lies inside it, it is filled (the outline's
    // two holes, about a tenth more, are drawn), and the talking handset's waves are not in it (about 30% of that picture).
    const solid = (p: Picture): boolean[] => Array.from({ length: p.width * p.height }, (_, i) => (p.rgba[i * 4 + 3] ?? 0) > 127)
    const sign = solid(picture(join(RES, 'drawable-xxxhdpi/ic_stat_pv_connected.png')))
    const outline = solid(picture(join(UI, 'icons/phone.png')))
    const talking = solid(picture(join(UI, 'icons/calls.png')))
    expect(sign).toHaveLength(ICON_PX * ICON_PX)
    const count = (a: boolean[]): number => a.filter(Boolean).length
    const both = (a: boolean[], b: boolean[]): number => a.filter((x, i) => x && b[i] === true).length
    expect(both(outline, sign) / count(outline)).toBeGreaterThan(0.95)
    expect(count(sign) / count(outline)).toBeGreaterThan(1.05)
    expect(1 - both(talking, sign) / count(talking)).toBeGreaterThan(0.1)
    // and the stay-connected notification shows it: only the picture changed (its channel, text and type are PhotonForegroundService's own)
    const service = text('android/app/src/main/java/com/photonind/vox/telecom/PhotonForegroundService.kt')
    expect(service.match(/\.setSmallIcon\(R\.drawable\.(\w+)\)/gu)).toEqual(['.setSmallIcon(R.drawable.ic_stat_pv_connected)'])
  })

  test('the launcher icon: the adaptive layers, the one-color layer for themed icons, the older icons, and the launch picture', () => {
    for (const [dpi, k] of Object.entries(DENSITIES)) {
      expect(readdirSync(join(RES, `mipmap-${dpi}`)).sort()).toEqual(['ic_launcher.png', 'ic_launcher_foreground.png', 'ic_launcher_monochrome.png', 'ic_launcher_round.png'])
      expect(sizeOf(join(RES, `mipmap-${dpi}/ic_launcher_foreground.png`))).toEqual({ width: 108 * k, height: 108 * k })
      expect(sizeOf(join(RES, `mipmap-${dpi}/ic_launcher.png`))).toEqual({ width: 48 * k, height: 48 * k })
      expect(sizeOf(join(RES, `mipmap-${dpi}/ic_launcher_round.png`))).toEqual({ width: 48 * k, height: 48 * k })
      expect(sizeOf(join(RES, `drawable-${dpi}/splash_icon.png`))).toEqual({ width: 288 * k, height: 288 * k })
      expectWhiteOnTransparent(join(RES, `mipmap-${dpi}/ic_launcher_monochrome.png`), { width: 108 * k, height: 108 * k })
    }
    for (const f of ['ic_launcher.xml', 'ic_launcher_round.xml']) {
      const xml = readFileSync(join(RES, 'mipmap-anydpi-v26', f), 'utf8')
      expect(xml).toContain('<background android:drawable="@color/ic_launcher_background"/>')
      expect(xml).toContain('<foreground android:drawable="@mipmap/ic_launcher_foreground"/>')
      expect(xml).toContain('<monochrome android:drawable="@mipmap/ic_launcher_monochrome"/>')
    }
    const manifest = text('android/app/src/main/AndroidManifest.xml')
    for (const said of ['android:icon="@mipmap/ic_launcher"', 'android:roundIcon="@mipmap/ic_launcher_round"', 'android:theme="@style/AppTheme"']) expect(manifest).toContain(said)
  })

  test('the launcher\'s colored layer has the ring\'s yellow and is clear at its edges (the tile is the background layer)', () => {
    const p = picture(join(RES, 'mipmap-mdpi/ic_launcher_foreground.png'))
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(dark.brand.slice(i, i + 2), 16))
    let yellow = 0
    for (let i = 0; i < p.rgba.length; i += 4) if (p.rgba[i] === r && p.rgba[i + 1] === g && p.rgba[i + 2] === b && p.rgba[i + 3] === 255) yellow++
    expect(yellow).toBeGreaterThan(100)
    for (const corner of [0, p.width - 1, p.width * (p.height - 1), p.width * p.height - 1]) expect(p.rgba[corner * 4 + 3]).toBe(0)
  })
})

// ---- the icons in the sources -------------------------------------------------------------------------------------------------------------
describe('every path is used', () => {
  test('the scan reads a name where one can stand, and nothing else', () => {
    const of = (source: string): string[] => iconNames('x.tsx', source)
    expect(of('const a = <Button icon="phone" label="Call" />')).toEqual(['phone'])
    expect(of("const a = <Button icon={muted ? 'micOff' : 'mic'} />")).toEqual(['micOff', 'mic'])
    expect(of("const a = <Icon name='check' color={c} />")).toEqual(['check'])
    expect(of("const a = <Other name='check' />")).toEqual([]) // only <Icon> takes a name
    expect(of("const T = [{ id: 'dialer', label: 'Dialer', icon: 'numbers' }]")).toEqual(['numbers'])
    expect(of("const R: Record<Route, IconName> = { earpiece: 'handset', speaker: 'speaker' }")).toEqual(['handset', 'speaker'])
    // A string that is compared with is not a name.
    expect(of("const f = (s: S): IconName => s === 'held' || s === 'holding' ? 'held' : s === 'active' ? 'calls' : 'phone'")).toEqual(['held', 'calls', 'phone'])
    expect(of("function f(l: string): { tone: Tone; icon: IconName } { if (l === 'ready') return { tone: 'ok', icon: 'ok' }; return { tone: 'warn', icon: 'disconnected' } }")).toEqual(['ok', 'disconnected'])
    expect(of("function g(s: S): IconName { if (s === 'a') return 'hold'; return pick ?? 'resume' }")).toEqual(['hold', 'resume'])
    expect(of("const paint = { fill: 'transparent', label: t.text, icon: t.accent }")).toEqual([]) // a color, not a name
    expect(of("const s = 'phone'; const k = { kind: 'call' }")).toEqual([])
  })

  test('every icon of icons.ts is named somewhere in the app, and every name is an icon', () => {
    const used = new Map<string, string[]>()
    for (const f of sources()) for (const n of iconNames(f, readFileSync(f, 'utf8'))) used.set(n, [...(used.get(n) ?? []), relative(ROOT, f)])
    expect([...used.keys()].sort()).toEqual([...NAMES].sort())
  })
})

// ---- the icons on the screens ---------------------------------------------------------------------------------------------------------------
describe('an icon stands beside its words: every button has a name, and no icon speaks to a screen reader', () => {
  const BEA = { number: '+17245550142', name: 'Bea Ortiz' }
  const CAL = { number: '+17245550167', name: 'Cal Reyes' }

  test('the four tabs', async () => {
    const h = await mounted()
    for (const tab of ['Dialer', 'Recents', 'People', 'Settings']) {
      await press(h, tab)
      expectLabeled(tab)
    }
    // Each tab is its icon above its word, and the one you are on says so in words too (selected), not by color alone.
    for (const [tab, icon] of [['Dialer', 'numbers'], ['Recents', 'history'], ['People', 'people'], ['Settings', 'settings']] as const) {
      const b = screen.getByRole('button', { name: tab })
      expect(b.findAll((n) => (n.props as { testID?: string }).testID === `icon-${icon}`).length).toBeGreaterThan(0)
      expect((b.props as { accessibilityState: { selected: boolean } }).accessibilityState.selected).toBe(tab === 'Settings')
    }
  })

  test('the dialer with a parked call, its notice and the parking lot', async () => {
    const h = await mounted({
      script: {
        features: ['hold', 'dtmf', 'transfer', 'park', 'presence', 'presence_stale', 'parked_party'],
        answer: (m) => (m.type === 'park' ? { slot: '5901' } : m.type === 'presence_watch' ? { states: [], parked: [{ slot: '5901', since: '2026-12-20T15:00:00.000Z' }, { slot: '5902', since: '2026-12-20T14:00:00.000Z', from: CAL }] } : undefined),
      },
    })
    const id = await callUp(h)
    expectLabeled('a call that is up')
    await act(async () => {
      h.hub.park(id)
      await h.settle()
      h.gw.send('bye', { call_id: id, reason: 'transferred' })
      await h.settle()
    })
    expect(screen.getByText('202 is parked in slot 5901. Pick it up from the dialer.')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Pick up slot 5902' })).toBeTruthy()
    expectLabeled('the dialer with parked calls')
  })

  test('the dialer when the app is not connected', async () => {
    const h = await mounted()
    await act(async () => {
      h.hub.setVisible(false)
      await h.settle()
    })
    expectLabeled('the dialer, not connected')
    await press(h, 'Settings')
    expect(screen.getByTestId('link-state')).toBeTruthy()
    expectLabeled('Settings, not connected')
  })

  test('Recents with a missed, an answered and an outgoing call; People with every presence state', async () => {
    const h = await mounted({
      script: {
        answer: (m) =>
          m.type === 'presence_watch'
            ? { states: ['available', 'on_call', 'ringing', 'offline'].map((state, i) => ({ extension: String(202 + i), state, since: '2026-12-20T15:00:00.000Z' })), parked: [] }
            : undefined,
      },
    })
    const out = await callUp(h, '203')
    await act(async () => {
      h.hub.hangup(out)
      await h.settle()
    })
    await ring(h, 901, CAL)
    await act(async () => {
      h.hub.answer(uuidN(901))
      await h.settle()
      h.gw.send('bye', { call_id: uuidN(901), reason: 'remote_hung_up' })
      await h.settle()
    })
    await ring(h, 902, BEA)
    await act(async () => {
      h.gw.send('cancel', { call_id: uuidN(902), reason: 'caller_gone' })
      await h.settle()
    })
    await press(h, 'Recents')
    expect(screen.getAllByTestId('icon-missed', { includeHiddenElements: true }).length).toBeGreaterThan(0)
    expectLabeled('Recents')
    await press(h, 'People')
    expect(screen.getByText('Extension 203')).toBeTruthy()
    expectLabeled('People')
  })

  test('the call screens: incoming, up, on hold, two calls', async () => {
    const h = await mounted()
    await ring(h, 903, BEA)
    expect(screen.getByRole('button', { name: 'Answer' })).toBeTruthy()
    expectLabeled('an incoming call')
    await act(async () => {
      h.hub.answer(uuidN(903))
      await h.settle()
    })
    expectLabeled('a call that is up')
    await act(async () => {
      h.hub.hold(uuidN(903))
      await h.settle()
    })
    expectLabeled('a call on hold')
    await ring(h, 904, CAL)
    expectLabeled('a second call rings')
    await act(async () => {
      h.hub.answer(uuidN(904))
      await h.settle()
    })
    expectLabeled('two calls')
  })

  test('Pair (empty and with a link), the 911 notice, and Settings with a link waiting', async () => {
    await mounted({ paired: false })
    expect(screen.getByTestId('brand-heading')).toBeTruthy()
    expectLabeled('Pair')
    screen.unmount()

    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345')
    await mounted({ paired: false })
    expectLabeled('Pair with a link')
    screen.unmount()

    await mounted()
    expect(screen.getByTestId('link-state')).toBeTruthy() // the link took the app to Settings, where it waits for a yes
    expectLabeled('Settings with a link waiting')
    screen.unmount()

    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
    await mounted({ confirmed: false })
    expect(screen.getByRole('button', { name: 'I have read this' })).toBeTruthy()
    expectLabeled('the 911 notice')
  })

  test('the banner after a 911 call that failed, and the developer settings', async () => {
    // The call is refused by the in-process scripted gateway (the script below); nothing leaves the test. As in emergency.test.tsx.
    const h = await mounted({ native: { cellular: { hasTelephony: false } }, script: { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) } })
    await act(async () => {
      await h.hub.dial('911')
      await h.settle()
    })
    expect(screen.getByTestId('emergency-failed')).toBeTruthy()
    expectLabeled('the 911-failed banner')
    await press(h, 'Settings')
    await press(h, 'Developer settings')
    expectLabeled('the developer settings')
  })

  test('a muted call, every audio route, and a link that is still connecting', async () => {
    const h = await mounted({ native: { routes: { current: 'earpiece', available: ['earpiece', 'speaker', 'bluetooth'] } } })
    await callUp(h)
    await press(h, 'Mute')
    expect(screen.getByRole('button', { name: 'Unmute' })).toBeTruthy()
    expectLabeled('a muted call')
    // The route in use shows a check in place of its icon; on the speaker, the phone's own earpiece is a choice again.
    await press(h, 'Speaker')
    expect(screen.getByRole('button', { name: 'Phone' })).toBeTruthy()
    expectLabeled('a call on the speaker')
    screen.unmount()

    const waiting = await mounted({ script: { onConnect: () => 1011 } })
    await press(waiting, 'Settings')
    expect(screen.getAllByText('Connecting...').length).toBeGreaterThan(0)
    expectLabeled('Settings, connecting')
  })

  test('between them, the screens above drew every icon of the set', () => {
    // Runs after the tests above (Jest keeps a file's order): so each icon was seen with words beside it, on a real screen of the app.
    expect(NAMES.filter((n) => !drawn.has(n))).toEqual([])
  })

  test('the check itself catches an icon with no words beside it, and a button without a name', () => {
    render(
      <View>
        <View>
          <Icon name="phone" color={dark.text} />
        </View>
      </View>,
    )
    expect(() => expectLabeled('a bare icon')).toThrow()
    screen.unmount()
    render(
      <Pressable accessibilityRole="button">
        <Icon name="phone" color={dark.text} />
      </Pressable>,
    )
    expect(() => expectLabeled('a button that is an icon alone')).toThrow()
    screen.unmount()
    render(
      <View>
        <Pressable accessibilityRole="button" accessibilityLabel="Delete">
          <Icon name="backspace" color={dark.text} />
        </Pressable>
        <Text>Call</Text>
      </View>,
    )
    expect(() => expectLabeled('an icon button named only for the screen reader, beside another word')).toThrow()
    screen.unmount()
    render(
      <View>
        <Icon name="phone" color={dark.text} />
        <Text>Call</Text>
      </View>,
    )
    expect(() => expectLabeled('an icon beside its word')).not.toThrow()
  })
})

// ---- the Android project ------------------------------------------------------------------------------------------------------------------
describe('the Android side of the look', () => {
  const kotlin = (dir = KOTLIN): Array<{ file: string; source: string }> =>
    readdirSync(dir).flatMap((f) => (statSync(join(dir, f)).isDirectory() ? kotlin(join(dir, f)) : /\.(?:kt|java)$/u.test(f) ? [{ file: relative(KOTLIN, join(dir, f)), source: readFileSync(join(dir, f), 'utf8') }] : []))

  test('every notification has one of the app\'s own icons and the brand color; none takes an Android system drawable', () => {
    const builders: string[] = []
    for (const { file, source } of kotlin()) {
      expect({ file, system: /android\.R\.drawable/u.test(source) }).toEqual({ file, system: false })
      const n = (source.match(/Notification(?:Compat)?\.Builder\(/gu) ?? []).length
      if (n === 0) continue
      builders.push(file)
      expect({ file, icons: (source.match(/\.setSmallIcon\(R\.drawable\.ic_stat_pv_\w+\)/gu) ?? []).length }).toEqual({ file, icons: n })
      expect({ file, colors: (source.match(/\.setColor\((?:\w+\.)?getColor\(R\.color\.photon_brand\)\)/gu) ?? []).length }).toEqual({ file, colors: n })
      expect(source).toContain('import com.photonind.vox.R')
    }
    expect(builders.sort()).toEqual(['telecom/IncomingCallNotifier.kt', 'telecom/MissedCalls.kt', 'telecom/PhotonForegroundService.kt', 'telecom/StayConnected.kt'])
    const all = kotlin().map((k) => k.source).join('\n')
    for (const what of STATUS) expect(all).toContain(`.setSmallIcon(R.drawable.ic_stat_pv_${what})`)
  })

  test('the colors Android needs before the app draws are the tokens', () => {
    const xml = readFileSync(join(RES, 'values/photon_colors.xml'), 'utf8')
    const color = (name: string): string | undefined => new RegExp(`<color name="${name}">(#[0-9A-F]{6})</color>`, 'u').exec(xml)?.[1]?.toLowerCase()
    expect({ photon_background: color('photon_background'), photon_brand: color('photon_brand'), photon_accent: color('photon_accent'), ic_launcher_background: color('ic_launcher_background') }).toEqual({
      photon_background: dark.bg,
      photon_brand: dark.brand,
      photon_accent: dark.accent,
      ic_launcher_background: dark.bg,
    })
    expect((xml.match(/<color /gu) ?? []).length).toBe(4)
  })

  test('dark from the first frame: the theme, the launch screen, the bars, and night mode kept on', () => {
    const styles = readFileSync(join(RES, 'values/styles.xml'), 'utf8')
    // The dark AppCompat theme is the parent: not DayNight, which would follow the phone, and not a light one.
    expect(styles.match(/<style [^>]+>/gu)).toEqual(['<style name="AppTheme.Base" parent="Theme.AppCompat.NoActionBar">', '<style name="AppTheme" parent="AppTheme.Base">'])
    for (const item of [
      '<item name="android:editTextBackground">@drawable/rn_edit_text_material</item>', // React Native's own: the text fields need it
      '<item name="android:colorBackground">@color/photon_background</item>',
      '<item name="android:statusBarColor">@color/photon_background</item>',
      '<item name="android:navigationBarColor">@color/photon_background</item>',
      '<item name="android:windowLightStatusBar">false</item>',
      '<item name="android:windowLightNavigationBar" tools:targetApi="o_mr1">false</item>',
      '<item name="android:enforceNavigationBarContrast" tools:targetApi="q">false</item>',
      '<item name="colorPrimary">@color/photon_accent</item>',
      '<item name="colorAccent">@color/photon_accent</item>',
      '<item name="android:windowBackground">@drawable/launch_screen</item>',
    ]) expect(styles).toContain(item)
    // Before Android 12 the window itself is the launch screen: the launch picture, at its own size, on the page color.
    const launch = readFileSync(join(RES, 'drawable/launch_screen.xml'), 'utf8')
    expect(launch).toContain('<item android:drawable="@color/photon_background" />')
    expect(launch).toContain('<bitmap android:gravity="center" android:src="@drawable/splash_icon" />')
    // From Android 12 the system draws it.
    const v31 = readFileSync(join(RES, 'values-v31/styles.xml'), 'utf8')
    expect(v31).toContain('<style name="AppTheme" parent="AppTheme.Base">')
    for (const item of [
      '<item name="android:windowBackground">@color/photon_background</item>',
      '<item name="android:windowSplashScreenBackground">@color/photon_background</item>',
      '<item name="android:windowSplashScreenAnimatedIcon">@drawable/splash_icon</item>',
    ]) expect(v31).toContain(item)
    // No color is typed into a style: each comes from photon_colors.xml.
    for (const xml of [styles, v31, launch]) expect(xml).not.toMatch(/#[0-9a-fA-F]{3,8}\b/u)
    // The app is dark whatever the phone's setting (React Native picks the bar icons from night mode).
    expect(readFileSync(join(KOTLIN, 'MainApplication.kt'), 'utf8')).toContain('AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_YES)')
  })
})
