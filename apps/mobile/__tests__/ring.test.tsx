// "Can this phone ring?" (December audit, APP-5): what is read, what is said, what each button does, and what vox-api hears.

import React from 'react'
import { AppState, Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { isLater, isSilent, ringProblems } from '../src/calling/ring'
import type { RingState } from '../src/native/contract'
import { APP_KEYS } from '../src/pairing/pair'
import { ringText } from '../src/ui/RingCheck'
import { harness } from './helpers/harness'
import type { Harness, Options } from './helpers/harness'

const TOKEN = 'TESTONLY-token-0123456789'
const PUSH: Options = { native: { pushToken: TOKEN, buildConfig: { firebaseConfigured: true } } }
const OK: RingState = { notifications: 'granted', channel: 'ok', fullScreenIntent: 'granted', background: 'ok', stayConnected: false, pauseIfUnused: 'off' }

async function mounted(options: Options = PUSH): Promise<Harness> {
  const h = await harness(options)
  render(<HubProvider hub={h.hub}><AppShell bundle={h.b} /></HubProvider>)
  await act(async () => h.settle())
  return h
}
const press = async (h: Harness, name: string | RegExp): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await act(async () => h.settle())
}
const text = (t: string | RegExp): boolean => screen.queryByText(t) !== null
const has = (name: string): boolean => screen.queryByRole('button', { name }) !== null
const checks = (h: Harness) => h.reports.flatMap((r) => r.events).filter((e) => e.type === 'ring_check').map((e) => e.problems)
/** What React Native tells the app when it comes back to the front. */
const toFront = async (h: Harness): Promise<void> => {
  for (const [event, cb] of (AppState.addEventListener as jest.Mock).mock.calls) if (event === 'change') act(() => (cb as (s: string) => void)('active'))
  await act(async () => h.settle())
}

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
  jest.spyOn(AppState, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

describe('ringProblems', () => {
  const of = (state: Partial<RingState>, stayWanted = false, pushRegistered = true) => ringProblems({ state: { ...OK, ...state }, stayWanted, pushRegistered })
  test('nothing in the way, and each thing on its own', () => {
    expect(of({})).toEqual([])
    expect(of({ notifications: 'denied' })).toEqual(['notifications'])
    expect(of({ channel: 'off' })).toEqual(['channel'])
    expect(of({ channel: 'silent' })).toEqual(['channel'])
    expect(of({ background: 'restricted' })).toEqual(['background'])
    expect(of({ fullScreenIntent: 'denied' })).toEqual(['full_screen'])
    expect(of({}, true)).toEqual(['stay_connected'])
    expect(of({}, false, false)).toEqual(['push'])
    expect(of({ pauseIfUnused: 'on' })).toEqual(['unused'])
  })
  test('the channel says nothing while notifications are off; "Stay connected" that runs makes up for a missing push address', () => {
    expect(of({ notifications: 'denied', channel: 'off' })).toEqual(['notifications'])
    expect(of({ stayConnected: true }, true, false)).toEqual([])
    expect(of({ stayConnected: false }, true, false)).toEqual(['stay_connected', 'push'])
  })
  test('every problem has a sentence and a button, and only silence is red', () => {
    for (const p of ['notifications', 'channel', 'background', 'full_screen', 'stay_connected', 'push', 'unused'] as const) {
      for (const firebase of [true, false]) {
        expect(ringText(p, firebase).text).toMatch(/\.$/)
        expect(ringText(p, firebase).button).not.toBe('')
      }
    }
    expect((['notifications', 'channel', 'background', 'full_screen', 'stay_connected', 'push'] as const).filter(isSilent)).toEqual(['notifications', 'channel', 'background'])
  })
})

describe('on the phone', () => {
  test('a phone that can ring shows nothing, and vox-api hears so once', async () => {
    const h = await mounted()
    expect(screen.queryByTestId('ring-check')).toBeNull()
    expect(checks(h)).toEqual([[]])
    await toFront(h)
    expect(checks(h)).toEqual([[]])
  })

  test('notifications turned off later: seen on coming back to the app, with the way to turn them on, on the dialer and in Settings', async () => {
    const h = await mounted()
    h.b.fake.ringState.notifications = 'denied'
    await toFront(h)
    expect(text(/Calls make no sound on this phone\. Notifications are off/)).toBe(true)
    expect(checks(h)).toEqual([[], ['notifications']])
    await press(h, 'Turn on notifications')
    expect(h.b.fake.ringSettings).toEqual(['notifications'])
    await press(h, 'Settings')
    expect(text('Can this phone ring?')).toBe(true)
    h.b.fake.ringState.notifications = 'granted' // done in the phone's settings; then back to the app
    await toFront(h)
    expect(text('Can this phone ring?')).toBe(false)
    expect(checks(h)).toEqual([[], ['notifications'], []])
  })

  test('each of the others opens its own page; a phone without the page says where to look', async () => {
    const h = await mounted()
    Object.assign(h.b.fake.ringState, { channel: 'silent', fullScreenIntent: 'denied', background: 'restricted' })
    await toFront(h)
    await press(h, 'Open the call settings')
    await press(h, 'Open the app settings')
    await press(h, 'Allow full-screen calls')
    expect(h.b.fake.ringSettings).toEqual(['channel', 'background', 'full_screen'])
    h.b.native.telecom.openRingSettings = async () => {
      throw Object.assign(new Error('x'), { code: 'no_settings' })
    }
    await press(h, 'Open the app settings')
    expect(text(/That didn't work/)).toBe(true)
  })

  test('Android pauses an app nobody uses for months: said above the keypad until "Not now", in Settings until it is off, and never reported as a fault', async () => {
    const h = await mounted({ native: { ...PUSH.native } })
    h.b.fake.ringState.pauseIfUnused = 'on'
    await toFront(h)
    const line = /Android stops the app and calls no longer ring/
    expect(text(line)).toBe(true)
    await press(h, 'Open the app settings')
    expect(h.b.fake.ringSettings).toEqual(['unused'])
    await press(h, 'Not now')
    expect(text(line)).toBe(false)
    expect(h.b.fake.store.get(APP_KEYS.unusedLater)).toBe('1') // for the next start too
    h.b.fake.ringState.notifications = 'denied' // a real fault is not put off with it
    await toFront(h)
    expect(text(/Notifications are off/)).toBe(true)
    await press(h, 'Settings')
    expect(text(line)).toBe(true)
    expect(has('Not now')).toBe(false)
    h.b.fake.ringState.pauseIfUnused = 'off'
    await toFront(h)
    expect(text(line)).toBe(false)
    expect(checks(h)).toEqual([[], ['notifications']]) // an admin's list does not say "may not ring" for every phone
    expect((['push', 'unused'] as const).map(isLater)).toEqual([false, true])
  })

  test('permissions refused at pairing are said at once, not found out from callers', async () => {
    const h = await harness({ ...PUSH, paired: false })
    h.b.fake.ringState.notifications = 'denied'
    await h.pair()
    await h.settle()
    expect(h.hub.snapshot().ringProblems).toEqual(['notifications'])
  })

  test('a push address vox-api refused is a problem until it is taken; Try again makes a new one', async () => {
    const h = await mounted({ ...PUSH, pushStatus: 500 })
    await h.b.native.secureStore.remove(APP_KEYS.pushSent) // as after an app start whose push registration failed
    await toFront(h)
    expect(text(/can't wake this phone yet/)).toBe(true)
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVPush.deleteToken')).toHaveLength(0)
    await press(h, 'Try again')
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVPush.deleteToken')).toHaveLength(1)
    expect(h.hub.snapshot().ringProblems).toEqual(['push'])
  })

  test('a server that lost the address (Firebase dropped it) gets a new one, once per start', async () => {
    const h = await harness({ ...PUSH, report: () => ({ status: 200, json: { emergency_address: null, wake: 'none' } }) })
    await h.settle()
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVPush.deleteToken')).toHaveLength(1)
    h.b.fake.pushToken('TESTONLY-token-new-0123456789')
    await h.settle()
    await h.hub.dial('911')
    await h.settle()
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVPush.deleteToken')).toHaveLength(1)
    expect(h.fetched.filter((f) => f.url.endsWith('/self/push')).map((f) => (f.body.push as { token: string }).token)).toEqual(['TESTONLY-token-new-0123456789'])
    expect(h.hub.snapshot().ringProblems).toEqual([])
  })

  test('a build without Firebase says it rings only while open, and offers Stay connected', async () => {
    const h = await mounted({})
    expect(text(/can't be woken for a call/)).toBe(true)
    await press(h, 'Turn on Stay connected')
    expect(h.b.fake.foreground.running).toBe(true)
    expect(h.hub.snapshot()).toMatchObject({ stayConnected: true, ringProblems: [] })
  })

  test('the same result is told again after a day, so that vox-api knows it is not an old one', async () => {
    const h = await harness(PUSH)
    const told = async (hoursAgo: number) => h.b.native.secureStore.set(APP_KEYS.ringReported, JSON.stringify({ problems: '', at: h.clock.now() - hoursAgo * 3600_000 }))
    await told(23)
    await h.hub.checkRing()
    expect(checks(h)).toEqual([[]])
    await told(24)
    await h.hub.checkRing()
    await h.settle()
    expect(checks(h)).toEqual([[], []])
  })

  test('a native side that cannot say claims nothing', async () => {
    const h = await harness(PUSH)
    h.b.native.telecom.getRingState = async () => {
      throw new Error('x')
    }
    await h.hub.checkRing()
    expect(h.hub.snapshot().ringProblems).toEqual([])
    expect(checks(h)).toEqual([[]])
  })
})

describe('Stay connected that Android stopped (APP-6)', () => {
  test('coming back to the app starts it again by itself', async () => {
    const h = await mounted()
    await act(async () => h.hub.setStayConnected(true))
    h.b.fake.foreground.running = false // the process was killed, or the phone restarted
    await toFront(h)
    expect(h.b.fake.foreground.running).toBe(true)
    expect(screen.queryByTestId('ring-check')).toBeNull()
  })

  test('when Android refuses it, the person is told instead of the switch saying "on"', async () => {
    const h = await mounted()
    await act(async () => h.hub.setStayConnected(true))
    h.b.fake.foreground.running = false
    const start = h.b.native.foreground.start
    h.b.native.foreground.start = async () => {
      throw Object.assign(new Error('x'), { code: 'not_allowed' })
    }
    await toFront(h)
    expect(text(/Stay connected is on, but Android isn't running it/)).toBe(true)
    h.b.native.foreground.start = start
    await press(h, 'Start it again')
    expect(h.b.fake.foreground.running).toBe(true)
    expect(screen.queryByTestId('ring-check')).toBeNull()
  })
})
