// The brand the app shows inside (src/ui/brand.ts, kit.tsx Brand): the same row at the top of every tab, today always Photon's ring and
// "PhotonVox". Prepared, not built: a resale partner's brand (the partner who sold the service) could stand in that row one day. These
// tests hold the door open with a made-up partner, "Example Telephone Co." (no such company): a mark of another shape keeps the row's
// height, is not tinted unless the brand says so, and is capped in width; a long name stays on one line. They also hold what stays Photon
// whatever the brand: the Pair screen's heading, and every sentence that names the app. A customer never gets a brand of their own.

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import React from 'react'
import { Linking, ScrollView, StyleSheet, Text } from 'react-native'
import { SafeAreaProvider } from 'react-native-safe-area-context'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { AppShell, ROOMY_HEIGHT, isCompact } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { BrandContext, PHOTON, useBrand } from '../src/ui/brand'
import type { AppBrand } from '../src/ui/brand'
import { RING, RING_RATIO } from '../src/ui/iconFiles'
import { BRAND_ROW, Brand, Card } from '../src/ui/kit'
import { TOUCH } from '../src/ui/theme'
import { dark } from '../src/ui/tokens'
import { harness } from './helpers/harness'
import type { Harness, Options } from './helpers/harness'

const ROOT = join(__dirname, '..')
const TABS = ['Dialer', 'Recents', 'People', 'Settings'] as const

// A made-up resale partner. Nothing is fetched: the picture is a few bytes written here, and Jest draws no picture at all.
const PICTURE = { uri: 'data:image/png;base64,AAAA' }
const partner = (ratio: number, more: Partial<AppBrand['mark']> = {}, name = 'Example Telephone Co.'): AppBrand => ({ name, mark: { source: PICTURE, ratio, ...more } })
const WIDE = partner(4)
const SQUARE = partner(1)
const LONG_NAME = 'Example Telephone and Internet Cooperative of Western Pennsylvania'

interface Frame {
  height: number
  top: number
  bottom: number
}

async function mounted(options: Options = {}, brand?: AppBrand, frame?: Frame): Promise<Harness> {
  const h = await harness(options)
  const app = <AppShell bundle={h.b} />
  const inside = <HubProvider hub={h.hub}>{brand === undefined ? app : <BrandContext.Provider value={brand}>{app}</BrandContext.Provider>}</HubProvider>
  render(
    frame === undefined ? (
      inside
    ) : (
      <SafeAreaProvider initialMetrics={{ frame: { x: 0, y: 0, width: 360, height: frame.height }, insets: { top: frame.top, bottom: frame.bottom, left: 0, right: 0 } }}>{inside}</SafeAreaProvider>
    ),
  )
  await act(async () => h.settle())
  // What a phone tells the frame once it is laid out (Jest lays nothing out by itself).
  if (frame !== undefined) await laidOut(h, frame.height)
  return h
}

async function laidOut(h: Harness, height: number): Promise<void> {
  fireEvent(screen.getByTestId('app-frame'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 360, height } } })
  await act(async () => h.settle())
}

const press = async (h: Harness, name: string): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await act(async () => h.settle())
}
const style = (id: string): Record<string, unknown> => StyleSheet.flatten(screen.getByTestId(id, { includeHiddenElements: true }).props.style) as Record<string, unknown>
const mark = (): { props: Record<string, unknown> } => screen.getByTestId('brand-mark', { includeHiddenElements: true })
const name = (): { props: Record<string, unknown> } => screen.getByTestId('brand-name')

/** An answered outgoing call, the app showing its call screen. */
async function inCall(h: Harness): Promise<void> {
  const o = await act(async () => {
    const r = await h.hub.dial('202')
    await h.settle()
    return r
  })
  if (o.kind !== 'call') throw new Error('not dialed')
  await act(async () => {
    h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far' })
    await h.settle()
  })
}

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

describe('the brand row', () => {
  test('every tab starts with it: once, the Photon ring and "PhotonVox", in the same place and size', async () => {
    const h = await mounted()
    const seen: string[] = []
    for (const tab of TABS) {
      await press(h, tab)
      expect(screen.getAllByTestId('brand-row')).toHaveLength(1)
      expect(screen.getAllByText('PhotonVox')).toHaveLength(1)
      expect(name().props['children']).toBe('PhotonVox')
      // The ring: 20 dp high, as wide as its shape makes it, in the brand yellow.
      expect(style('brand-mark')).toMatchObject({ height: BRAND_ROW.mark, width: BRAND_ROW.mark * RING_RATIO })
      expect(mark().props['source']).toBe(RING)
      expect(mark().props['tintColor']).toBe(dark.brand)
      seen.push(JSON.stringify([style('brand-bar'), style('brand-row'), style('brand-name'), style('brand-mark')]))
    }
    expect(new Set(seen).size).toBe(1) // nothing jumps when the tab changes
    expect(style('brand-row')).toMatchObject({ minHeight: BRAND_ROW.height, flexDirection: 'row', alignItems: 'center' })
    // After the web's top bar on a phone: the surface, a hairline under it, 16 dp at the sides like the content below.
    expect(style('brand-bar')).toMatchObject({ backgroundColor: dark.surface, borderColor: dark.border, borderBottomWidth: 1, paddingHorizontal: 16 })
  })

  test('the mark says nothing to a screen reader: the name beside it does', async () => {
    await mounted()
    expect(screen.queryByTestId('brand-mark')).toBeNull() // hidden elements are not found unless asked for
    expect(mark().props).toMatchObject({ accessible: false, 'aria-hidden': true, importantForAccessibility: 'no' })
    expect(screen.getByText('PhotonVox')).toBeTruthy()
  })

  test('the status bar above it has its surface, as the tab bar has under the navigation bar', async () => {
    await mounted({}, undefined, { height: 800, top: 38, bottom: 48 })
    expect(style('status-fill')).toMatchObject({ position: 'absolute', top: 0, height: 38, backgroundColor: dark.surface })
    expect(screen.getByTestId('status-fill', { includeHiddenElements: true }).props['pointerEvents']).toBe('none')
  })

  test('not on the call screen: nothing there may push a control down', async () => {
    const h = await mounted()
    await inCall(h)
    expect(screen.getByRole('button', { name: 'Hang up' })).toBeTruthy()
    for (const id of ['brand-row', 'brand-bar', 'brand-heading', 'status-fill']) expect(screen.queryByTestId(id, { includeHiddenElements: true })).toBeNull()
    expect(screen.queryByText('PhotonVox')).toBeNull()
  })

  test('not on the 911 notice: nothing there may push the warning down', async () => {
    await mounted({ confirmed: false })
    expect(screen.getByRole('button', { name: 'I have read this' })).toBeTruthy()
    for (const id of ['brand-row', 'brand-bar', 'brand-heading', 'status-fill']) expect(screen.queryByTestId(id, { includeHiddenElements: true })).toBeNull()
  })

  test('after a 911 call that failed, the warning stays on top: above the brand row, and on the page color up to the status bar', async () => {
    // The call is refused by the in-process scripted gateway (the script below); nothing leaves the test. As in emergency.test.tsx.
    const h = await mounted({ native: { cellular: { hasTelephony: false } }, script: { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) } })
    await act(async () => {
      await h.hub.dial('911')
      await h.settle()
    })
    expect(screen.getByTestId('emergency-failed')).toBeTruthy()
    const drawn = JSON.stringify(screen.toJSON())
    expect(drawn.indexOf('"emergency-failed"')).toBeGreaterThan(0)
    expect(drawn.indexOf('"emergency-failed"')).toBeLessThan(drawn.indexOf('"brand-bar"'))
    expect(screen.queryByTestId('status-fill', { includeHiddenElements: true })).toBeNull()
  })
})

describe('the Pair screen keeps the large Photon heading', () => {
  test('the ring and "PhotonVox" as its heading, and no brand row', async () => {
    await mounted({ paired: false })
    expect(screen.getByTestId('brand-heading')).toBeTruthy()
    expect(screen.queryByTestId('brand-row')).toBeNull()
    expect(screen.queryByTestId('brand-bar')).toBeNull()
    expect(name().props).toMatchObject({ children: 'PhotonVox', accessibilityRole: 'header' })
    expect(mark().props['source']).toBe(RING)
    expect(mark().props['tintColor']).toBe(dark.brand)
    expect(Number(style('brand-mark')['height'])).toBeGreaterThan(BRAND_ROW.mark)
    expect(Number(style('brand-name')['fontSize'])).toBeGreaterThan(Number(StyleSheet.flatten(render(<Brand />).getByTestId('brand-name').props.style).fontSize))
  })

  test('whatever brand the row would show: before pairing the app does not know who sold the service', async () => {
    await mounted({ paired: false }, WIDE)
    expect(name().props['children']).toBe('PhotonVox')
    expect(mark().props['source']).toBe(RING)
    expect(mark().props['tintColor']).toBe(dark.brand)
    expect(screen.queryByText('Example Telephone Co.')).toBeNull()
  })
})

describe("a resale partner's brand in the row (prepared: nothing in the app sets one)", () => {
  test('the app gives the Photon default: no provider is mounted anywhere', () => {
    let got: AppBrand | undefined
    const Probe = (): React.JSX.Element => {
      got = useBrand()
      return <Text>probe</Text>
    }
    render(<Probe />)
    expect(got).toBe(PHOTON)
    expect(PHOTON).toMatchObject({ name: 'PhotonVox', mark: { source: RING, ratio: RING_RATIO, tint: dark.brand } })
    // In the app's own files the context is named in brand.ts alone: nothing provides another brand, and nothing fetches or stores one.
    const users = sources().filter((p) => /\bBrandContext\b/u.test(readFileSync(join(ROOT, p), 'utf8')))
    expect(users).toEqual(['src/ui/brand.ts'])
    const brandFile = readFileSync(join(ROOT, 'src/ui/brand.ts'), 'utf8')
    expect(brandFile).not.toMatch(/\bfetch\b|AsyncStorage|NativeModules|\bhub\b/u)
    expect(brandFile).toMatch(/resale partner/u)
    expect(brandFile).not.toMatch(/customer's (?:own )?(?:brand|logo|color)|organization's (?:brand|logo|color)/iu)
  })

  test.each([
    ['a wide logo, 4:1', WIDE, 80],
    ['a square one', SQUARE, 20],
    ['a very wide one, 10:1: capped', partner(10), BRAND_ROW.markMaxWidth],
    ['a tall one, 1:2', partner(0.5), 10],
  ])('%s keeps the row as high as the ring does', async (_what, brand, width) => {
    const h = await mounted({}, brand)
    const withPhoton = { height: BRAND_ROW.mark, minHeight: BRAND_ROW.height }
    for (const tab of TABS) {
      await press(h, tab)
      expect(style('brand-mark')).toMatchObject({ height: withPhoton.height, width })
      expect(Number(style('brand-mark')['width'])).toBeLessThanOrEqual(BRAND_ROW.markMaxWidth)
      expect(style('brand-row')).toMatchObject({ minHeight: withPhoton.minHeight })
      expect(mark().props['resizeMode']).toBe('contain') // the whole logo shows inside its box, never cut
      expect(name().props['children']).toBe('Example Telephone Co.')
      expect(screen.queryByText('PhotonVox')).toBeNull() // as a name in the row; sentences that name the app are another test
    }
  })

  test('a full-color logo is drawn as it is: no tint, and no Photon yellow left anywhere on the tabs', async () => {
    const h = await mounted({}, WIDE)
    for (const tab of TABS) {
      await press(h, tab)
      expect(mark().props['source']).toBe(PICTURE)
      expect('tintColor' in mark().props).toBe(false)
      expect(JSON.stringify(screen.toJSON())).not.toContain(dark.brand)
    }
  })

  test('a one-color mark is drawn in the color its brand says', async () => {
    await mounted({}, partner(1, { tint: dark.text }))
    expect(mark().props['tintColor']).toBe(dark.text)
  })

  test('a long name stays on one line and ends with an ellipsis; the mark keeps its size', async () => {
    await mounted({}, partner(4, {}, LONG_NAME))
    expect(name().props).toMatchObject({ children: LONG_NAME, numberOfLines: 1, ellipsizeMode: 'tail' })
    expect(style('brand-name')).toMatchObject({ flexShrink: 1 }) // the name gives way, not the mark
    expect(style('brand-mark')).toMatchObject({ height: BRAND_ROW.mark, width: 80 })
    expect(style('brand-mark')['flexShrink']).toBeUndefined()
  })

  test('the bar is the same with a partner in it as with Photon', async () => {
    await mounted()
    const photon = JSON.stringify([style('brand-bar'), style('brand-row'), style('brand-name')])
    screen.unmount()
    await mounted({}, WIDE)
    expect(JSON.stringify([style('brand-bar'), style('brand-row'), style('brand-name')])).toBe(photon)
  })

  test('what stays Photon: the sentences that name the app as the phone\'s settings do, and the 911 notice', async () => {
    const h = await mounted({}, WIDE)
    await press(h, 'Settings')
    expect(screen.getByText(/^Keeps PhotonVox running in the background/u)).toBeTruthy()
    expect(screen.getByText(/911 is called over PhotonVox\./u)).toBeTruthy()
    await press(h, 'Sign out')
    expect(screen.getByText(/To use PhotonVox again, pair it with a new code\./u)).toBeTruthy()
    screen.unmount()
    // The 911 notice and the call screen get no brand row under a partner either.
    const h2 = await mounted({ confirmed: false }, WIDE)
    expect(screen.queryByTestId('brand-row')).toBeNull()
    expect(screen.queryByText('Example Telephone Co.')).toBeNull()
    await act(async () => {
      await h2.hub.confirmEmergency()
      await h2.settle()
    })
    await inCall(h2)
    expect(screen.queryByTestId('brand-row')).toBeNull()
    expect(screen.queryByText('Example Telephone Co.')).toBeNull()
  })
})

// ---- no screen draws the brand itself -----------------------------------------------------------------------------------------------------
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n)
    return statSync(p).isDirectory() ? files(p) : /\.(?:ts|tsx|js|jsx)$/u.test(n) ? [p] : []
  })
}
/** The app's own files: src/, App.tsx and index.js. */
function sources(): string[] {
  return [...files(join(ROOT, 'src')), join(ROOT, 'App.tsx'), join(ROOT, 'index.js')].map((p) => relative(ROOT, p)).sort()
}

/** Where a file draws the brand by itself: "line: what". */
function ownBrand(text: string): string[] {
  const RULES: [string, RegExp][] = [
    ['takes the ring', /\bRING(?:_RATIO)?\b|ring\.png/u],
    ['takes the Photon default (the row asks useBrand)', /\bPHOTON\b/u],
    ['reads the brand yellow', /\.brand\b/u],
    ['asks for the brand to draw it itself (Brand does)', /\buseBrand\b/u],
    ['writes the product name as a heading', /<H[12]\b[^>]*>[^<]*Photon|accessibilityRole=["']header["'][^\n]*Photon|Photon[^\n]*accessibilityRole=["']header["']/u],
    ['writes the product name as a heading', /<H[12]\b[^>]*>\s*\{[^}]*(?:PRODUCT|brand\.name|PHOTON)[^}]*\}/u],
  ]
  return text.split('\n').flatMap((line, i) => RULES.filter(([, re]) => re.test(line)).map(([what]) => `${i + 1}: ${what}: ${line.trim().slice(0, 100)}`))
}

describe('no screen draws the brand itself', () => {
  // The two files that may: brand.ts says what the brand is, kit.tsx (Brand) draws it. iconFiles.ts is the generated list of pictures.
  const MAY = ['src/ui/brand.ts', 'src/ui/kit.tsx', 'src/ui/iconFiles.ts', 'src/ui/tokens.ts']
  const others = sources().filter((p) => !MAY.includes(p))

  test('the scan sees every screen and the frame', () => {
    for (const p of ['src/AppShell.tsx', 'App.tsx', 'src/screens/DialerScreen.tsx', 'src/screens/RecentsScreen.tsx', 'src/screens/PeopleScreen.tsx', 'src/screens/SettingsScreen.tsx', 'src/screens/PairScreen.tsx', 'src/screens/CallScreen.tsx', 'src/screens/EmergencyNoticeScreen.tsx', 'src/ui/Icon.tsx']) {
      expect(others).toContain(p)
    }
  })

  test('no file but brand.ts and the kit takes the ring, the Photon default or the yellow, or writes the product name as a heading', () => {
    const found = others.flatMap((p) => ownBrand(readFileSync(join(ROOT, p), 'utf8')).map((hit) => `${p}:${hit}`))
    expect(found).toEqual([])
  })

  test('the scan finds what it is for', () => {
    expect(ownBrand("import { RING } from '../ui/iconFiles'")).toHaveLength(1)
    expect(ownBrand("import { ICON_FILES } from './iconFiles'")).toEqual([]) // the icons' pictures are not the ring
    expect(ownBrand("<Image source={require('../ui/ring.png')} />")).toHaveLength(1)
    expect(ownBrand('<Image tintColor={tokens.dark.brand} />')).toHaveLength(1)
    expect(ownBrand('<Image source={useBrand().mark.source} />')).toHaveLength(1)
    expect(ownBrand('<H1>PhotonVox</H1>')).toHaveLength(1)
    expect(ownBrand('<H2 icon="phone">About PhotonVox</H2>')).toHaveLength(1)
    expect(ownBrand('<Text accessibilityRole="header">PhotonVox</Text>')).toHaveLength(1)
    expect(ownBrand('<H1>{PHOTON.name}</H1>').length).toBeGreaterThanOrEqual(1)
    // A sentence that names the app is not a heading, and a style named after the row is not the token.
    expect(ownBrand('<Body sub>Keeps PhotonVox running in the background.</Body>')).toEqual([])
    expect(ownBrand('<View style={styles.brandBar}><Brand /></View>')).toEqual([])
    expect(ownBrand("import { Banner, Brand, Button } from './ui/kit'")).toEqual([])
  })

  test('the kit draws what brand.ts says: it holds no ring and no name of its own', () => {
    const kit = readFileSync(join(ROOT, 'src/ui/kit.tsx'), 'utf8')
    expect(kit).not.toMatch(/\bRING\b|ring\.png|iconFiles|'PhotonVox'|"PhotonVox"|\.brand\b/u)
    expect(kit).toMatch(/useBrand\(\)/u)
  })
})

// ---- a short phone ------------------------------------------------------------------------------------------------------------------------
describe('a short phone: the frame goes compact so the Call button needs no scrolling', () => {
  test('compact is decided by the height left between the system bars', () => {
    expect(isCompact(640, { top: 24, bottom: 48 })).toBe(true) // 360x640, three buttons: 568
    expect(isCompact(640, { top: 24, bottom: 24 })).toBe(true) // 360x640, gestures: 592
    expect(isCompact(740, { top: 24, bottom: 48 })).toBe(true) // 668
    expect(isCompact(800, { top: 38, bottom: 48 })).toBe(false) // 714
    expect(isCompact(915, { top: 40, bottom: 24 })).toBe(false) // a Pixel: 851
    expect(isCompact(ROOMY_HEIGHT, { top: 0, bottom: 0 })).toBe(false)
    expect(isCompact(ROOMY_HEIGHT - 1, { top: 0, bottom: 0 })).toBe(true)
  })

  const SMALL: Frame = { height: 640, top: 24, bottom: 48 }

  test('on 360x640 the gaps close up; every touch target stays 56 dp and no type gets smaller', async () => {
    await mounted({}, undefined, { height: 800, top: 38, bottom: 48 })
    const sizes = (): unknown[] => [style('brand-name')['fontSize'], style('brand-mark')['height'], StyleSheet.flatten(screen.getByRole('header', { name: 'Dialer' }).props.style).fontSize]
    const roomySizes = sizes()
    expect(style('tab-bar')['paddingBottom']).toBe(8 + 48)
    expect(style('brand-bar')['paddingVertical']).toBe(8)
    screen.unmount()

    const h = await mounted({}, undefined, SMALL)
    expect(style('tab-bar')['paddingBottom']).toBe(4 + 48)
    expect(style('tab-bar')['paddingTop']).toBe(4)
    expect(style('brand-bar')['paddingVertical']).toBe(4)
    // The brand itself is not smaller: the same mark and the same type.
    expect(sizes()).toEqual(roomySizes)
    expect(style('brand-row')['minHeight']).toBe(BRAND_ROW.height)
    // The dialer: field, keys, Delete and Call at the touch size, 4 dp between the rows.
    expect(style('dial-block')['gap']).toBe(4)
    expect(StyleSheet.flatten(screen.getByLabelText('Number to call').props.style)).toMatchObject({ minHeight: TOUCH, fontSize: 28 })
    for (const button of screen.getAllByRole('button')) {
      const s = StyleSheet.flatten(button.props.style) as Record<string, number>
      expect(s['minHeight']).toBeGreaterThanOrEqual(TOUCH)
    }
    expect(StyleSheet.flatten(screen.getByRole('button', { name: 'key 5' }).props.style)).toMatchObject({ minHeight: TOUCH })
    // The same bar on every tab, compact too.
    const seen: string[] = []
    for (const tab of TABS) {
      await press(h, tab)
      seen.push(JSON.stringify([style('brand-bar'), style('brand-row'), style('tab-bar')]))
    }
    expect(new Set(seen).size).toBe(1)
  })

  test('the frame follows its own height: taller again (a fold, a split screen closed), roomy again', async () => {
    const h = await mounted({}, undefined, SMALL)
    expect(style('brand-bar')['paddingVertical']).toBe(4)
    await laidOut(h, 915)
    expect(style('brand-bar')['paddingVertical']).toBe(8)
    expect(style('tab-bar')['paddingBottom']).toBe(8 + 48)
    expect(style('dial-block')['gap']).toBe(16)
    expect(StyleSheet.flatten(screen.getByRole('button', { name: 'key 5' }).props.style)).toMatchObject({ minHeight: 64 })
  })

  test('the call screen on a short phone: the stacked controls and the keys at 56 dp (never less) and its gaps closed; roomy again at 64', async () => {
    // Hang up then sits no lower on a 360x640 phone than before the controls had icons (measured in the preview: the fix report).
    const h = await mounted({}, undefined, SMALL)
    await inCall(h)
    await press(h, 'Keypad')
    const flat = (name: string): Record<string, unknown> => StyleSheet.flatten(screen.getByRole('button', { name }).props.style) as Record<string, unknown>
    const CONTROLS = ['Mute', 'Hold', 'Keypad', 'Transfer', 'Park', 'Add call', 'Phone', 'Speaker'] as const
    const sizes = (): unknown[] => CONTROLS.map((n) => [n, flat(n)['minHeight'], flat(n)['paddingVertical']])
    expect(sizes()).toEqual(CONTROLS.map((n) => [n, TOUCH, 4]))
    expect(flat('key 5')).toMatchObject({ minHeight: TOUCH })
    for (const button of screen.getAllByRole('button')) expect(Number(StyleSheet.flatten(button.props.style).minHeight)).toBeGreaterThanOrEqual(TOUCH)
    expect(StyleSheet.flatten(screen.UNSAFE_getByType(ScrollView).props.contentContainerStyle)).toMatchObject({ paddingVertical: 8, gap: 8 })
    for (const card of screen.UNSAFE_getAllByType(Card)) expect(StyleSheet.flatten(card.props.style)).toMatchObject({ gap: 8 })
    // The same screen on a taller frame: the usual sizes (the grid's cells hold 64; the audio row is 64 by its 8 dp padding).
    await laidOut(h, 915)
    expect(sizes()).toEqual(CONTROLS.map((n) => [n, n === 'Phone' || n === 'Speaker' ? TOUCH : 64, 8]))
    expect(flat('key 5')).toMatchObject({ minHeight: 64 })
    expect(StyleSheet.flatten(screen.UNSAFE_getByType(ScrollView).props.contentContainerStyle)).toMatchObject({ padding: 16, gap: 16 })
    for (const card of screen.UNSAFE_getAllByType(Card)) expect(card.props.style).toBeUndefined()
  })

  test('the parked notice is denser on a short phone, with the same words', async () => {
    const script: Options['script'] = { features: ['hold', 'dtmf', 'transfer', 'park', 'presence'], answer: (m) => (m.type === 'park' ? { slot: '5901' } : undefined) }
    const h = await mounted({ script }, undefined, SMALL)
    await inCall(h)
    const id = h.hub.snapshot().calls[0]?.id ?? ''
    await act(async () => {
      h.hub.park(id)
      await h.settle()
      h.gw.send('bye', { call_id: id, reason: 'transferred' })
      await h.settle()
    })
    expect(screen.getByText('202 is parked in slot 5901. Pick it up from the dialer.')).toBeTruthy()
    expect(screen.getByTestId('brand-row')).toBeTruthy()
  })
})
