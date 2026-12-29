// The browser preview's one page: ?scene=<name> builds the app over the Jest tests' fakes (a fake native bundle, a scripted gateway, fake
// media, a clock moved by hand), plays the scene's script and draws the real AppShell with react-native-web. shots.mjs then presses and
// types what the scene's `steps` say and takes the picture. Nothing here reaches a network, a phone or a gateway.
//
// Names and numbers are made up (555-01xx). The one scene that needs an emergency call (the banner after a failed one) places it on the
// in-page scripted gateway, which refuses it: the same script as __tests__/emergency.test.tsx.
//
// A scene may name another phone (PHONES: a small 360 by 640 one, to see what fits) and another brand for the row at the top of the tabs
// (a made-up resale partner; the app itself has no way to set one, src/ui/brand.ts).

import React from 'react'
import { AppRegistry, BackHandler, Linking } from 'react-native'
import { SafeAreaProvider } from 'react-native-safe-area-context'
import { AppShell } from '../../src/AppShell'
import { HubProvider } from '../../src/calling/HubProvider'
import { noticeTitle, notices } from '../../src/notices'
import type { Notice } from '../../src/notices'
import { BrandContext } from '../../src/ui/brand'
import type { AppBrand } from '../../src/ui/brand'
import { dark } from '../../src/ui/tokens'
import { setPreviewInsets } from './safe-area'
import { harness, uuidN } from '../../__tests__/helpers/harness'
import type { Harness, Options } from '../../__tests__/helpers/harness'

type Step = ['press', string] | ['fill', string, string] | ['scroll', string]

/** The phone a scene is drawn on: its size in dp, the height of its status bar and of its navigation bar, and what the preview draws for them. */
interface Phone {
  width: number
  height: number
  top: number
  bottom: number
  nav: 'gesture' | 'buttons'
  hole: boolean
  what: string
}

const PHONES = {
  pixel: { width: 412, height: 915, top: 40, bottom: 24, nav: 'gesture', hole: true, what: 'a Pixel, gesture navigation' },
  // The smallest screen the app should serve: an older 16:9 phone. Three-button navigation takes the most room; gestures leave more.
  'small-buttons': { width: 360, height: 640, top: 24, bottom: 48, nav: 'buttons', hole: false, what: 'a small phone, three-button navigation' },
  'small-gesture': { width: 360, height: 640, top: 24, bottom: 24, nav: 'gesture', hole: false, what: 'a small phone, gesture navigation' },
  // A common narrow, taller phone with three buttons: the shortest frame that still gets the roomy layout (AppShell, ROOMY_HEIGHT).
  'narrow-buttons': { width: 360, height: 800, top: 38, bottom: 48, nav: 'buttons', hole: true, what: 'a narrow phone, three-button navigation' },
} satisfies Record<string, Phone>
type PhoneName = keyof typeof PHONES

// A made-up resale partner, so nobody takes it for a real one: "Example Telephone Co.". Its logo is drawn here, wide (4:1) and in a color
// of its own, to show that the row holds a mark that is not Photon's ring: same height, no tint, a capped width.
const EXAMPLE_LOGO = [
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 40">',
  '<rect width="160" height="40" rx="8" fill="#0e8f80"/>',
  '<circle cx="24" cy="20" r="9" fill="none" stroke="#fff" stroke-width="4"/><circle cx="24" cy="20" r="2.5" fill="#fff"/>',
  '<text x="96" y="28" text-anchor="middle" font-family="Roboto, Arial, sans-serif" font-weight="700" font-size="22" letter-spacing="3" fill="#fff">ETC</text>',
  '</svg>',
].join('')
const EXAMPLE_PARTNER: AppBrand = { name: 'Example Telephone Co.', mark: { source: { uri: `data:image/svg+xml,${encodeURIComponent(EXAMPLE_LOGO)}` }, ratio: 4 } }

interface Scene {
  /** One line for the pictures' index, where the name does not say it all. */
  note?: string
  /** The phone (default: the Pixel). shots.mjs --phone=<name> draws any scene on another. */
  phone?: PhoneName
  /** The brand in the row at the top of the tabs (default: Photon, as the app has it). */
  brand?: AppBrand
  /** shots.mjs writes where the dialer's parts ended up (dp) into the index. */
  measure?: boolean
  options?: Options
  /** A link the system hands the app at its start (a pairing link). */
  link?: string
  run?: (h: Harness) => Promise<void>
  /** What shots.mjs does on the page before the picture: press a button by its accessible name, fill a field by its label, scroll to a text. */
  steps?: Step[]
}

const BEA = { number: '+17245550123', name: 'Bea Ortiz' }
const CAL = { number: '+14125550177', name: 'Cal Reyes' }
const IN = uuidN(900)
const IN2 = uuidN(901)
const minutesAgo = (n: number): string => new Date(Date.now() - n * 60_000).toISOString()

const PRESENCE = {
  states: [
    { extension: '201', state: 'available', since: '2026-12-20T15:00:00.000Z' },
    { extension: '202', state: 'available', since: '2026-12-20T15:00:00.000Z' },
    { extension: '203', state: 'on_call', since: '2026-12-20T15:00:00.000Z' },
    { extension: '204', state: 'ringing', since: '2026-12-20T15:00:00.000Z' },
    { extension: '210', state: 'offline', since: '2026-12-20T15:00:00.000Z' },
  ],
  parked: [],
}

/**
 * Time passes on the hub's clock without its timers running: a scene's call can be minutes long, and the scripted gateway (which keeps no
 * calls across the reconnect a real minute of silence brings) never drops it.
 */
function later(h: Harness, ms: number): void {
  h.clock.t += ms
}

/** An answered outgoing call. */
async function callUp(h: Harness, number = '202'): Promise<string> {
  const o = await h.hub.dial(number)
  await h.settle()
  if (o.kind !== 'call') throw new Error(`the scene's call to ${number} was not placed`)
  h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far' })
  await h.settle()
  return o.id
}

/** A call was just parked from this phone (the notice under the brand row), and three calls wait in the parking lot. */
const PARKED: Scene = {
  options: {
    script: {
      features: ['hold', 'dtmf', 'transfer', 'park', 'presence', 'presence_stale', 'parked_party'],
      answer: (m) =>
        m.type === 'park'
          ? { slot: '5901' }
          : m.type === 'presence_watch'
            ? { states: [], parked: [{ slot: '5901', since: minutesAgo(0.1) }, { slot: '5902', since: minutesAgo(4), from: CAL }, { slot: '5903', since: minutesAgo(125) }] }
            : undefined,
    },
  },
  run: async (h) => {
    const id = await callUp(h)
    h.hub.park(id)
    await h.settle()
    h.gw.send('bye', { call_id: id, reason: 'transferred' })
    await h.settle()
  },
}

/** A notices row's accessible name (NoticesScreen), for a scene to press. */
const rowName = (n: Notice): string => [noticeTitle(n), n.version, n.license].filter((x) => x !== '').join(', ')
const firstWith = (license: string): Notice => {
  const n = notices().find((x) => x.license === license)
  if (n === undefined) throw new Error(`no component under ${license}`)
  return n
}

const SCENES: Record<string, Scene> = {
  // The Pair screen as a release build shows it (the preview's default): no server named, the code goes only to the build's own.
  'pair-empty': { options: { paired: false }, note: 'a release build: no server line above the field' },
  'pair-typed': { options: { paired: false }, steps: [['fill', 'Pairing code or link', 'ABCD-2345']], note: 'a release build with a code typed: no server line under the button' },
  'pair-link': { options: { paired: false }, link: 'photonvox://pair?c=ABCD2345' },
  // A release build with a PhotonID client: Sign in above the code card (the look build has none, by design). Made-up client values.
  'pair-signin': {
    options: { paired: false, native: { pushToken: 'PREVIEW-token-0123456789', buildConfig: { firebaseConfigured: true, oidcIssuer: 'https://id.vox.example', oidcClientId: '1234567890123', oidcProject: '399485154214543363' } } },
    note: 'a release build with PhotonID sign-in (made-up client values); the look build has no sign-in by design',
  },
  // A debug build (demo, look, dev stacks): a link can name a server there, so both lines show it before the tap.
  'pair-debug-typed': {
    options: { paired: false, debug: true, native: { pushToken: 'PREVIEW-token-0123456789', buildConfig: { firebaseConfigured: true, apiOrigin: 'http://10.10.0.80:8113', gatewayUrl: 'wss://10.10.0.60:8443/v1/device' } } },
    steps: [['fill', 'Pairing code or link', 'ABCD-2345']],
    note: 'a debug build with a code typed: the server above the field and under the button',
  },
  'notice-911': { options: { confirmed: false } },
  'dialer-empty': {},
  'dialer-typed': { steps: [['fill', 'Number to call', '7245550142']] },
  // The Call button scrolled into view (with large type it can sit below the fold).
  'dialer-typed-call': { steps: [['fill', 'Number to call', '7245550142'], ['scroll', 'Call']] },
  'dialer-parked': { ...PARKED, measure: true },
  // The small-phone check: the brand row and the parked notice both present, and the Call button still above the tab bar.
  'dialer-small-buttons': { ...PARKED, phone: 'small-buttons', measure: true, note: 'the 360x640 check: brand row, parked notice, Call button, no scrolling' },
  'dialer-small-gesture': { ...PARKED, phone: 'small-gesture', measure: true, note: 'the 360x640 check with gesture navigation' },
  'dialer-narrow-buttons': { ...PARKED, phone: 'narrow-buttons', measure: true, note: 'the shortest frame that keeps the roomy layout' },
  'dialer-ring-check': { options: { native: { pushToken: null, buildConfig: { firebaseConfigured: false } } } },
  'dialer-not-connected': {
    run: async (h) => {
      h.hub.setVisible(false)
      await h.settle()
    },
  },
  'brand-example-partner': {
    brand: EXAMPLE_PARTNER,
    note: '"Example Telephone Co." stands for a made-up resale partner (no such company); the app has no way to set a brand: it shows what the row could hold',
  },
  'recents-empty': { steps: [['press', 'Recents']] },
  'recents-calls': {
    run: async (h) => {
      const out = await callUp(h, '203')
      later(h, 205_000)
      h.hub.hangup(out)
      await h.settle()
      later(h, 47 * 60_000)
      await h.ring(IN2, CAL)
      h.hub.answer(IN2)
      await h.settle()
      later(h, 72_000)
      h.gw.send('bye', { call_id: IN2, reason: 'remote_hung_up' })
      await h.settle()
      later(h, 12 * 60_000)
      await h.ring(IN, BEA)
      h.gw.send('cancel', { call_id: IN, reason: 'caller_gone' })
      await h.settle()
      later(h, 3 * 60_000)
      const o = await h.hub.dial('7245550142')
      await h.settle()
      if (o.kind === 'call') h.hub.hangup(o.id)
      await h.settle()
      later(h, 20_000)
    },
    steps: [['press', 'Recents']],
  },
  people: { options: { script: { answer: (m) => (m.type === 'presence_watch' ? PRESENCE : undefined) } }, steps: [['press', 'People']] },
  'settings-connected': { steps: [['press', 'Settings']] },
  'settings-not-connected': {
    run: async (h) => {
      h.hub.setVisible(false)
      await h.settle()
    },
    steps: [['press', 'Settings']],
  },
  'settings-pending-link': { link: 'photonvox://pair?c=WXYZ6789' },
  'settings-about': { steps: [['press', 'Settings'], ['scroll', 'Sign out']] },
  'settings-developer': { options: { debug: true }, steps: [['press', 'Settings'], ['scroll', 'Developer settings'], ['press', 'Developer settings']] },
  'settings-notices-row': { steps: [['press', 'Settings'], ['scroll', 'Open-source notices']] },
  notices: { steps: [['press', 'Settings'], ['scroll', 'Open-source notices'], ['press', 'Open-source notices']] },
  // One license opened from the list: a long one (Apache-2.0, the first in the list) and a short one (MIT).
  'notices-license-long': { steps: [['press', 'Settings'], ['scroll', 'Open-source notices'], ['press', 'Open-source notices'], ['press', rowName(firstWith('Apache-2.0'))]] },
  'notices-license-short': { steps: [['press', 'Settings'], ['scroll', 'Open-source notices'], ['press', 'Open-source notices'], ['press', rowName(firstWith('MIT'))]] },
  'call-incoming': { run: (h) => h.ring(IN, BEA) },
  'call-up': {
    run: async (h) => {
      await callUp(h)
      later(h, 42_000)
    },
  },
  'call-hold': {
    run: async (h) => {
      const id = await callUp(h)
      later(h, 42_000)
      h.hub.hold(id)
      await h.settle()
    },
  },
  'call-two': {
    run: async (h) => {
      await callUp(h)
      later(h, 95_000)
      await h.ring(IN, BEA)
      h.hub.answer(IN)
      await h.settle()
      later(h, 8_000)
    },
  },
  'call-waiting': {
    run: async (h) => {
      await callUp(h)
      later(h, 31_000)
      await h.ring(IN, BEA)
    },
  },
  'call-keypad': {
    run: async (h) => {
      await callUp(h)
      later(h, 17_000)
    },
    steps: [['press', 'Keypad']],
  },
  'call-transfer': {
    run: async (h) => {
      await callUp(h)
      later(h, 17_000)
    },
    steps: [['press', 'Transfer']],
  },
  'emergency-failed': {
    options: { native: { cellular: { hasTelephony: false } }, script: { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) } },
    run: async (h) => {
      await h.hub.dial('911') // refused by the in-page gateway script above; no network exists on this page
      await h.settle()
    },
  },
  // The same on a phone with no cellular service: it has a dialer of its own, so the banner offers that first.
  'emergency-failed-phone': {
    options: { native: { cellular: { hasTelephony: true, serviceState: 'out_of_service' } }, script: { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) } },
    run: async (h) => {
      await h.hub.dial('911') // refused by the in-page gateway script above; no network exists on this page
      await h.settle()
    },
  },
}

interface Info {
  phone: Phone
  note: string
  measure: boolean
}

declare global {
  interface Window {
    __scenes: string[]
    /** Per scene, what shots.mjs needs before it opens it: the phone's size, the index note. */
    __info: Record<string, Info>
    __steps: Step[]
    __ready: boolean
    __error: string | undefined
    __h: Harness | undefined
  }
}

async function start(): Promise<void> {
  const query = new URLSearchParams(window.location.search)
  const asked = query.get('phone')
  if (asked !== null && !(asked in PHONES)) throw new Error(`no phone "${asked}": ${Object.keys(PHONES).join(', ')}`)
  const phoneOf = (s: Scene): Phone => PHONES[(asked as PhoneName | null) ?? s.phone ?? 'pixel']
  window.__scenes = Object.keys(SCENES)
  window.__info = Object.fromEntries(Object.entries(SCENES).map(([n, s]) => [n, { phone: phoneOf(s), note: s.note ?? '', measure: s.measure === true }]))
  window.__steps = []
  const name = query.get('scene') ?? 'dialer-empty'
  const scene = SCENES[name]
  if (scene === undefined) throw new Error(`no scene "${name}"`)
  // The phone's own bars, drawn by the preview, with the phone's bar heights. Their marks are light whatever the system's theme, as the app
  // asks of Android (res/values/styles.xml, MainApplication): only a phone shows whether Android does it.
  const phone = phoneOf(scene)
  const chrome = document.getElementById('chrome')!
  chrome.style.color = dark.text
  chrome.style.setProperty('--top', `${phone.top}px`)
  chrome.classList.toggle('buttons', phone.nav === 'buttons')
  chrome.classList.toggle('nohole', !phone.hole)
  setPreviewInsets(phone.top, phone.bottom)
  // react-native-web's Linking would hand the page's own address to the app; the scene's link (or none) stands in for the system's.
  Linking.getInitialURL = async () => scene.link ?? null
  // A browser has no back button (react-native-web says so on every listener): the preview's is one nobody presses. Jest tests the real one.
  BackHandler.addEventListener = (() => ({ remove: () => undefined })) as typeof BackHandler.addEventListener
  const o = scene.options ?? {}
  // A release build that a push can wake, unless the scene says otherwise (then the ring check speaks up).
  const h = await harness({ debug: false, ...o, native: { pushToken: 'PREVIEW-token-0123456789', buildConfig: { firebaseConfigured: true }, ...o.native } })
  window.__h = h
  if (scene.run !== undefined) await scene.run(h)
  await h.settle()
  const app = <AppShell bundle={h.b} />
  const Root = (): React.JSX.Element => (
    <SafeAreaProvider>
      <HubProvider hub={h.hub}>{scene.brand === undefined ? app : <BrandContext.Provider value={scene.brand}>{app}</BrandContext.Provider>}</HubProvider>
    </SafeAreaProvider>
  )
  AppRegistry.registerComponent('preview', () => Root)
  AppRegistry.runApplication('preview', { rootTag: document.getElementById('root') })
  await h.settle()
  window.__steps = scene.steps ?? []
}

start().then(
  () => (window.__ready = true),
  (e: unknown) => {
    window.__error = e instanceof Error ? `${e.message}\n${e.stack ?? ''}` : String(e)
    window.__ready = true
  },
)
