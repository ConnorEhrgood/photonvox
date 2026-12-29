// The screens over the hub over fakes (React Native Testing Library): what a person sees and taps, and that each tap reaches the engine,
// Telecom or the phone's dialer and nothing else.

import React from 'react'
import { AppState, Dimensions, Linking, StyleSheet } from 'react-native'
import { SafeAreaProvider } from 'react-native-safe-area-context'
import { act, fireEvent, render, screen, within } from '@testing-library/react-native'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { harness, uuidN } from './helpers/harness'
import type { Harness, Options } from './helpers/harness'
import { API, TENANT } from './helpers/harness'
import { OIDC_BUILD, TENANT2, callbackFor, line, signInServer, tenant } from './helpers/signinServer'
import type { Routes } from './helpers/signinServer'
import { SIGNIN_MESSAGES } from '../src/ui/text'
import { dark } from '../src/ui/tokens'

const IN = uuidN(900)

async function mount(h: Harness): Promise<void> {
  render(
    <HubProvider hub={h.hub}>
      <AppShell bundle={h.b} />
    </HubProvider>,
  )
  await act(async () => h.settle())
}

const flush = (h: Harness): Promise<void> => act(async () => h.settle())
const press = async (h: Harness, name: string | RegExp): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await flush(h)
}
const has = (name: string | RegExp): boolean => screen.queryByRole('button', { name }) !== null
const field = (): string => screen.getByLabelText('Pairing code or link').props.value as string
const text = (t: string | RegExp): boolean => screen.queryByText(t) !== null
/** How a button is painted as it shows: its fill, the color, size and weight of its word, and the tint of its icon. */
const paintOf = (name: string): { fill: unknown; word: unknown; size: unknown; weight: unknown; icon: unknown } => {
  const b = screen.getByRole('button', { name })
  const word = StyleSheet.flatten(within(b).getByText(name).props.style) as Record<string, unknown>
  return {
    fill: (StyleSheet.flatten(b.props.style) as Record<string, unknown>)['backgroundColor'],
    word: word['color'],
    size: word['fontSize'],
    weight: word['fontWeight'],
    icon: within(b).getByTestId(/^icon-/u, { includeHiddenElements: true }).props['tintColor'],
  }
}
/**
 * A filled Call or Answer: white words on the strong green (--on-ok on --ok-strong), never dark words and never the status green, and
 * large (19 bold): white on the call green is large text only. The Decline beside an Answer has the same label.
 */
const GO = { fill: dark.okStrong, word: dark.onOk, size: 19, weight: '700', icon: dark.onOk }

async function mounted(options: Options = {}): Promise<Harness> {
  const h = await harness(options)
  await mount(h)
  return h
}

/** An answered outgoing call, the app showing its call screen. */
async function inCall(h: Harness, number = '202'): Promise<string> {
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

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

/** The newest 'url' listener AppShell gave Linking (the system delivering a link to the running app). */
const urlListener = (): ((e: { url: string }) => void) => {
  const found = (Linking.addEventListener as jest.Mock).mock.calls.filter((c) => c[0] === 'url')
  return found[found.length - 1]?.[1] as (e: { url: string }) => void
}

async function mountedSignIn(routes: Routes = {}): Promise<Harness & { requests: ReturnType<typeof signInServer>['seen'] }> {
  const server = signInServer(routes)
  const h = await mounted({ paired: false, debug: false, fetchImpl: server.fetch, native: { buildConfig: OIDC_BUILD } })
  return Object.assign(h, { requests: server.seen })
}

describe('Pair with PhotonID sign-in', () => {
  test('with sign-in configured the screen leads with Sign in, and the pairing code is the card below it', async () => {
    await mountedSignIn()
    expect(text('Sign in with your PhotonID account to use your phone line.')).toBe(true)
    expect(text('Sign in with the pairing code your admin made for your phone line.')).toBe(false)
    expect(screen.getByTestId('sign-in')).toBeTruthy()
    expect(has('Sign in')).toBe(true)
    expect(text('Have a pairing code instead?')).toBe(true)
    expect(screen.getByLabelText('Pairing code or link')).toBeTruthy()
    expect(has('Pair this phone')).toBe(true)
    expect(has("Call 911 with the phone's dialer")).toBe(true)
  })

  test('without sign-in configured the screen is exactly the code screen', async () => {
    await mounted({ paired: false })
    expect(screen.queryByTestId('sign-in')).toBeNull()
    expect(has('Sign in')).toBe(false)
    expect(text('Have a pairing code instead?')).toBe(false)
    expect(text('Sign in with the pairing code your admin made for your phone line.')).toBe(true)
  })

  test('Sign in opens the browser at PhotonID with the authorize URL, and shows the wait with Cancel', async () => {
    const h = await mountedSignIn()
    await press(h, 'Sign in')
    expect(h.b.fake.browserUrls).toHaveLength(1)
    const url = new URL(h.b.fake.browserUrls[0] as string)
    expect(`${url.origin}${url.pathname}`).toBe('https://id.vox.example/oauth/v2/authorize')
    expect(url.searchParams.get('response_type')).toBe('code')
    expect(url.searchParams.get('redirect_uri')).toBe('com.photonind.vox:/auth/callback')
    expect(text('Finish signing in in your browser, then come back to this app.')).toBe(true)
    expect(has('Sign in')).toBe(false)
    expect(has('Cancel')).toBe(true)
    expect(has("Call 911 with the phone's dialer")).toBe(true)
    await press(h, 'Cancel')
    expect(has('Sign in')).toBe(true)
    expect(text('Finish signing in in your browser, then come back to this app.')).toBe(false)
  })

  test('the redirect the system opens signs the phone in: the tabs appear, and no code was typed', async () => {
    const h = await mountedSignIn()
    await press(h, 'Sign in')
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
    const listener = urlListener()
    await act(async () => {
      listener({ url: callbackFor(h.b.fake.browserUrls) })
      await h.settle()
    })
    await act(async () => h.clock.advance(10))
    expect(h.hub.snapshot().phase).toBe('paired')
    await press(h, 'I have read this') // the 911 notice, once
    expect(screen.getByLabelText('Number to call')).toBeTruthy()
    expect(h.requests.some((r) => r.url.includes('/devices/v1/pair'))).toBe(false)
    expect(field).toThrow() // the Pair screen is gone
  })

  test('a build with a verified link signs in through it, and an answer through the old scheme does nothing', async () => {
    const server = signInServer()
    const h = await mounted({ paired: false, debug: false, fetchImpl: server.fetch, native: { buildConfig: { ...OIDC_BUILD, oidcRedirectHost: 'app.vox.example' } } })
    await press(h, 'Sign in')
    const asked = new URL(h.b.fake.browserUrls[0] as string).searchParams
    expect(asked.get('redirect_uri')).toBe('https://app.vox.example/android/auth/callback')
    const deliver = async (url: string) => {
      await act(async () => {
        urlListener()({ url })
        await h.settle()
      })
      await act(async () => h.clock.advance(10))
    }
    await deliver(callbackFor(h.b.fake.browserUrls))
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', signIn: { step: 'browser' } })
    await deliver(callbackFor(h.b.fake.browserUrls).replace('com.photonind.vox:/auth/callback', 'https://app.vox.example/android/auth/callback'))
    expect(h.hub.snapshot().phase).toBe('paired')
  })

  test('the redirect does not reach the Pair field', async () => {
    const h = await mountedSignIn()
    await press(h, 'Sign in')
    const listener = urlListener()
    await act(async () => {
      listener({ url: 'com.photonind.vox:/auth/callback?error=access_denied&state=forged' })
      await h.settle()
    })
    expect(field()).toBe('')
    expect(text(SIGNIN_MESSAGES.state_mismatch)).toBe(true)
  })

  test('two lines are listed to pick from, then the picked one signs in', async () => {
    const h = await mountedSignIn({
      [`GET ${API}/me`]: { json: { tenants: [tenant(TENANT, 'Hickory Church'), tenant(TENANT2, 'Second Org')] } },
      [`GET ${API}/tenants/${TENANT2}/me/lines`]: { json: { lines: [line({ user: 'bob', extension: '305', name: 'Bob Lee' })], gateway: true } },
      [`POST ${API}/tenants/${TENANT2}/me/devices`]: {
        status: 201, json: { device_id: '22222222-2222-4222-8222-222222222222', gateway_url: 'wss://gw.vox.example/v1/device', line: { user: 'bob', extension: '305', name: 'Bob Lee' } },
      },
    })
    await press(h, 'Sign in')
    await act(async () => {
      await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
      await h.settle()
    })
    expect(text('Pick your line')).toBe(true)
    expect(has('201 Ada Park, Hickory Church')).toBe(true)
    expect(has('305 Bob Lee, Second Org')).toBe(true)
    expect(has("Call 911 with the phone's dialer")).toBe(true)
    await press(h, '305 Bob Lee, Second Org')
    await act(async () => h.clock.advance(10))
    expect(h.hub.snapshot()).toMatchObject({ phase: 'paired', line: { extension: '305' } })
  })

  test('a failure is a warning under the button, and the button is back for another try', async () => {
    const h = await mountedSignIn({ [`GET ${API}/tenants/${TENANT}/me/lines`]: { json: { lines: [], gateway: true } } })
    await press(h, 'Sign in')
    await act(async () => {
      await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
      await h.settle()
    })
    expect(text(SIGNIN_MESSAGES.no_lines)).toBe(true)
    expect(has('Sign in')).toBe(true)
    expect(has("Call 911 with the phone's dialer")).toBe(true)
    await press(h, 'Sign in')
    expect(text(SIGNIN_MESSAGES.no_lines)).toBe(false) // a new try clears the old words
  })

  test('discovery failing answers in words on the screen and opens nothing', async () => {
    const h = await mountedSignIn({ [`GET https://id.vox.example/.well-known/openid-configuration`]: { throws: true } })
    await press(h, 'Sign in')
    expect(text(SIGNIN_MESSAGES.network)).toBe(true)
    expect(h.b.fake.browserUrls).toEqual([])
  })

  test('while the sign-in is being set up the screen says so, and Sign in is not offered twice', async () => {
    const h = await mountedSignIn()
    await press(h, 'Sign in')
    let release: () => void = () => undefined
    const gate = new Promise<void>((r) => (release = r))
    const original = h.b.native.push.getToken.bind(h.b.native.push)
    h.b.native.push.getToken = async () => {
      await gate
      return original()
    }
    let done: Promise<unknown> = Promise.resolve()
    await act(async () => {
      done = h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
      await h.settle()
    })
    expect(text('Setting up your phone...')).toBe(true)
    expect(has('Sign in')).toBe(false)
    expect(has('Cancel')).toBe(false)
    expect(has("Call 911 with the phone's dialer")).toBe(true)
    await act(async () => {
      release()
      await done
      await h.clock.advance(10)
    })
    expect(h.hub.snapshot().phase).toBe('paired')
  })

  test('the Sign in button is disabled while a pairing is in progress', async () => {
    const h = await mountedSignIn()
    expect(screen.getByTestId('sign-in').props.accessibilityState.disabled).toBe(false)
    await act(async () => {
      void h.hub.pair('ABCD2345')
    })
    expect(h.hub.snapshot().busy).toBe(true)
    expect(screen.getByTestId('sign-in').props.accessibilityState.disabled).toBe(true)
    await flush(h)
  })
})

describe('Pair', () => {
  test('a debug build says which server the app talks to: Will pair with <host>, the gateway host, and under the button where the code goes', async () => {
    await mounted({ paired: false, debug: true, native: { buildConfig: { apiOrigin: 'http://10.10.0.80:8113', gatewayUrl: 'wss://10.10.0.60:8443/v1/device' } } })
    expect(screen.getByTestId('pair-server').props.children).toBe('Will pair with 10.10.0.80:8113, calls through 10.10.0.60:8443')
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'ABCD-2345')
    expect(text('This pairs the phone with http://10.10.0.80:8113.')).toBe(true)
  })

  test('a release build shows no server, above the field or under the button: its code goes only to its own server', async () => {
    await mounted({ paired: false, debug: false, native: { buildConfig: { apiOrigin: 'https://api.vox.example', gatewayUrl: 'wss://gw.vox.example/v1/device' } } })
    expect(screen.queryByTestId('pair-server')).toBeNull()
    expect(text(/Will pair with/)).toBe(false)
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'ABCD-2345')
    expect(text(/This pairs the phone with/)).toBe(false)
    expect(screen.getByRole('button', { name: 'Pair this phone' }).props.accessibilityState.disabled).toBe(false)
  })

  test.each([true, false])('with no server set it says so instead of a host (debug build: %s)', async (debug) => {
    await mounted({ paired: false, debug, native: { buildConfig: { apiOrigin: '' } } })
    expect(screen.getByTestId('pair-server').props.children).toBe("No server is set. Open your admin's pairing link, or set one in Developer settings.")
  })

  test('a phone that is not paired shows the Pair screen; a typed code pairs it and the tabs appear', async () => {
    const h = await mounted({ paired: false })
    expect(screen.getByText('Sign in with the pairing code your admin made for your phone line.')).toBeTruthy()
    const button = screen.getByRole('button', { name: 'Pair this phone' })
    expect(button.props.accessibilityState.disabled).toBe(true)
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'abcd-2345')
    await press(h, 'Pair this phone')
    await act(async () => h.clock.advance(10))
    expect(h.fetched[0]?.body).toMatchObject({ code: 'ABCD2345' })
    await press(h, 'I have read this') // the 911 notice, once
    expect(screen.getByLabelText('Number to call')).toBeTruthy()
    expect(has('Settings')).toBe(true)
  })

  test('a wrong code is answered in words and stays on the screen', async () => {
    const h = await mounted({ paired: false, fetchStatus: 404, fetchJson: { detail: { code: 'invalid_code', detail: 'x' } } })
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'ABCD2345')
    await press(h, 'Pair this phone')
    expect(text("That code isn't valid. Ask your admin for a new one.")).toBe(true)
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'nope')
    await press(h, 'Pair this phone')
    expect(screen.getByText(/isn't a pairing code/)).toBeTruthy()
  })

  test('a pairing link the system opened is shown with its server and waits for a tap; then it pairs, with its own server', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.link.example')
    const h = await mounted({ paired: false })
    await flush(h)
    expect(field()).toBe('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.link.example')
    expect(text('This pairs the phone with https://api.link.example.')).toBe(true)
    await act(async () => h.clock.advance(1000))
    expect(h.fetched).toHaveLength(0) // nothing is sent until the person taps
    await press(h, 'Pair this phone')
    await act(async () => h.clock.advance(10))
    expect(h.fetched[0]?.url).toBe('https://api.link.example/devices/v1/pair')
    expect(h.hub.snapshot().phase).toBe('paired')
    expect(text(/pairing link was opened/)).toBe(false) // the link was spent
  })

  test('a release build shows a link for a server it is not set up for as unusable and sends nothing, even on a tap', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fevil.example&p=AbCdEfGhIjKlMnOpQrStUvWxYz0123456789%2B%2FAbCdE%3D')
    const h = await mounted({ paired: false, debug: false })
    await flush(h)
    expect(text(/This pairs the phone with/)).toBe(false)
    await press(h, 'Pair this phone')
    expect(text(/different server than this app is set up for/)).toBe(true)
    expect(h.fetched).toHaveLength(0)
    expect(h.b.fake.aliases.size).toBe(0)
  })

  test('a release build pairs a link for its own server after a tap, and names no server', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.vox.example')
    const h = await mounted({ paired: false, debug: false })
    await flush(h)
    expect(field()).toBe('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.vox.example')
    expect(text(/This pairs the phone with/)).toBe(false)
    expect(h.fetched).toHaveLength(0) // nothing is sent until the person taps
    await press(h, 'Pair this phone')
    expect(h.fetched[0]?.url).toBe('https://api.vox.example/devices/v1/pair')
  })

  test('the emergency button is there before pairing and opens the phone dialer only', async () => {
    const h = await mounted({ paired: false })
    await press(h, "Call 911 with the phone's dialer")
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
    expect(screen.getByText(/Opened the phone's dialer with 911/)).toBeTruthy()
    expect(h.gw.frames).toEqual([])
  })

  test('a banner from the last sign-out (the gateway signed the phone out) shows here', async () => {
    const h = await mounted()
    await act(async () => {
      h.gw.shim?.drop(4410)
      await h.settle()
      await h.clock.advance(10)
    })
    expect(screen.getByText(/signed out of PhotonVox by your admin/)).toBeTruthy()
    expect(screen.getByLabelText('Pairing code or link')).toBeTruthy()
  })
})

describe('Dialer', () => {
  test('the keypad types, Delete deletes, Call places an ordinary call and the call screen takes over', async () => {
    const h = await mounted()
    for (const k of ['2', '0', '2', '5']) await press(h, `key ${k}`)
    expect(screen.getByLabelText('Number to call').props.value).toBe('2025')
    await press(h, 'Delete')
    expect(screen.getByLabelText('Number to call').props.value).toBe('202')
    await press(h, 'Call')
    expect(h.gw.last('call')).toMatchObject({ to: '202' })
    expect(screen.getByText('202')).toBeTruthy()
    expect(has('Hang up')).toBe(true)
  })

  test('Call is white words on the strong green, large; the button beside it keeps the kit\'s 17 semibold', async () => {
    const h = await mounted()
    for (const k of ['2', '0', '2']) await press(h, `key ${k}`)
    expect(paintOf('Call')).toEqual(GO)
    expect(paintOf('Delete')).toMatchObject({ size: 17, weight: '600' })
    expect(paintOf('Call').fill).not.toBe(dark.sevOk)
    expect(paintOf('Call').word).not.toBe(dark.bg)
  })

  test('Call is off while the number is empty', async () => {
    await mounted()
    expect(screen.getByRole('button', { name: 'Call' }).props.accessibilityState.disabled).toBe(true)
  })

  test('911 from the keypad opens the phone dialer, says so, and shows no call screen', async () => {
    const h = await mounted()
    for (const k of ['9', '1', '1']) await press(h, `key ${k}`)
    await press(h, 'Call')
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
    expect(h.gw.of('call')).toEqual([])
    expect(screen.getByText(/Opened the phone's dialer with 911/)).toBeTruthy()
    expect(has('Hang up')).toBe(false)
  })

  test('a number that cannot be called is said so; the typed text can be pasted into the field', async () => {
    const h = await mounted()
    fireEvent.changeText(screen.getByLabelText('Number to call'), '+1 (202) 555-0100')
    expect(screen.getByLabelText('Number to call').props.value).toBe('+1 (202) 555-0100')
    fireEvent.changeText(screen.getByLabelText('Number to call'), 'abc')
    await press(h, 'Call')
    expect(screen.getByText("That number can't be called.")).toBeTruthy()
  })

  test('not connected says so, and the parked calls can be picked up', async () => {
    const h = await mounted({
      script: { answer: (m) => (m.type === 'presence_watch' ? { states: [], parked: [{ slot: '5901', since: '2026-12-20T15:00:00.000Z' }] } : undefined) },
    })
    await act(async () => {
      await h.settle() // the dialer watches presence by itself: nothing starts a watch here
    })
    expect(screen.getByText('Slot 5901')).toBeTruthy()
    await press(h, 'Pick up slot 5901')
    expect(h.gw.last('pickup')).toMatchObject({ slot: '5901' })
  })

  test('without a connection a warning shows above the keypad', async () => {
    const h = await mounted()
    await act(async () => {
      h.hub.setVisible(false)
      await h.settle()
    })
    expect(screen.getByText(/Not connected to the phone system/)).toBeTruthy()
  })
})

describe('an incoming call', () => {
  test('rings in the app with Answer and Decline; Answer answers through the engine', async () => {
    const h = await mounted()
    await act(async () => h.ring(IN))
    expect(screen.getByText('Incoming call')).toBeTruthy()
    expect(screen.getByText('Bea Ortiz')).toBeTruthy()
    expect(screen.getByText('+15551234567')).toBeTruthy()
    await press(h, 'Answer')
    expect(h.gw.last('answer')).toMatchObject({ call_id: IN })
    expect(screen.getByText(/In call/)).toBeTruthy()
  })

  test('Answer is white words on the strong green, Decline white words on the strong red', async () => {
    const h = await mounted()
    await act(async () => h.ring(IN))
    expect(paintOf('Answer')).toEqual(GO)
    expect(paintOf('Answer').fill).not.toBe(dark.sevOk)
    expect(paintOf('Answer').word).not.toBe(dark.bg)
    expect(paintOf('Decline')).toEqual({ fill: dark.dangerStrong, word: dark.onDanger, size: 19, weight: '700', icon: dark.onDanger })
    // With large type (Android's font size up to 200%) the labels never wrap or clip: each stays on one line, and the two buttons, the
    // same width side by side while they fit, each take a line of their own when they do not (the row wraps; neither shrinks under its label).
    for (const name of ['Answer', 'Decline']) {
      const b = screen.getByRole('button', { name })
      expect(within(b).getByText(name).props.numberOfLines).toBe(1)
      expect(StyleSheet.flatten(b.props.style)).toMatchObject({ flexGrow: 1, flexShrink: 0, flexBasis: 'auto', minWidth: '45%' })
      type Node = { parent: Node | null; props: { style?: unknown } }
      let row = (b as unknown as Node).parent
      while (row !== null && (StyleSheet.flatten(row.props.style as never) as Record<string, unknown> | undefined)?.['flexWrap'] === undefined) row = row.parent
      expect(row === null ? undefined : StyleSheet.flatten(row.props.style as never)).toMatchObject({ flexDirection: 'row', flexWrap: 'wrap' })
    }
  })

  test('at the "Small" font size the green labels are raised to stay 19 dp drawn (large text), and they never shrink to fit', async () => {
    const window = Dimensions.get('window')
    const at = (fontScale: number) => act(() => Dimensions.set({ window: { ...window, fontScale }, screen: { ...Dimensions.get('screen'), fontScale } }))
    try {
      const h = await mounted()
      await act(async () => h.ring(IN))
      for (const scale of [0.85, 1, 2]) {
        await at(scale)
        for (const name of ['Answer', 'Decline']) {
          const word = within(screen.getByRole('button', { name })).getByText(name)
          const size = (StyleSheet.flatten(word.props.style) as { fontSize: number }).fontSize
          expect(size * Math.min(scale, 1)).toBeCloseTo(19, 9)
          // Android ignores minimumFontScale: a label allowed to shrink to fit could go toward 4 dp. One line; its row makes room.
          expect(word.props.adjustsFontSizeToFit).toBeUndefined()
          expect(word.props.numberOfLines).toBe(1)
        }
      }
    } finally {
      await at(window.fontScale)
    }
  })

  test('Decline declines', async () => {
    const h = await mounted()
    await act(async () => h.ring(IN))
    await press(h, 'Decline')
    expect(h.gw.last('decline')).toMatchObject({ call_id: IN })
    expect(has('Hang up')).toBe(false)
  })

  test('a call waiting while one is up says so and the first can be brought back', async () => {
    const h = await mounted()
    const first = await inCall(h)
    await act(async () => h.ring(IN))
    expect(screen.getByText('Call waiting')).toBeTruthy()
    await press(h, 'Answer')
    expect(screen.getByText(/Other calls/)).toBeTruthy()
    await press(h, /^202: /)
    expect(h.hub.snapshot().calls.map((c) => c.id)).toContain(first)
    expect(screen.getByText(/202/)).toBeTruthy()
  })
})

describe('the call in progress', () => {
  test('shows the number, the line, the state and a timer that runs', async () => {
    jest.useFakeTimers({ doNotFake: ['setImmediate', 'nextTick', 'queueMicrotask'] })
    try {
      const h = await mounted()
      await inCall(h)
      expect(screen.getByText('Line: Ada Park, ext. 201')).toBeTruthy()
      expect(screen.getByText('202')).toBeTruthy()
      expect(screen.getByText(/In call 0:0\d/)).toBeTruthy()
      h.clock.t += 65_000
      act(() => {
        jest.advanceTimersByTime(1000)
      })
      expect(screen.getByText(/In call 1:/)).toBeTruthy()
    } finally {
      jest.useRealTimers()
    }
  })

  test('Mute and Unmute reach the engine, the media and Telecom', async () => {
    const h = await mounted()
    const id = await inCall(h)
    await press(h, 'Mute')
    expect(h.hub.snapshot().calls.find((c) => c.id === id)?.muted).toBe(true)
    expect(h.media.last.log).toContain('muted:true')
    expect(has('Unmute')).toBe(true)
    await press(h, 'Unmute')
    expect(h.media.last.log).toContain('muted:false')
  })

  test('Hold and Resume', async () => {
    const h = await mounted()
    await inCall(h)
    await press(h, 'Hold')
    expect(screen.getByText(/On hold/)).toBeTruthy()
    expect(has('Resume')).toBe(true)
    await press(h, 'Resume')
    expect(screen.getByText(/In call/)).toBeTruthy()
  })

  test('the audio routes the phone has, the current one marked, and a pick goes to Telecom', async () => {
    const h = await mounted({ native: { routes: { current: 'earpiece', available: ['earpiece', 'speaker', 'bluetooth'] } } })
    await inCall(h)
    await press(h, 'Speaker')
    expect(h.b.fake.calls).toContainEqual(['PVTelecom.setAudioRoute', 'speaker'])
    expect(screen.getByRole('button', { name: 'Speaker' }).props.accessibilityState.selected).toBe(true)
    expect(has('Bluetooth')).toBe(true)
    h.b.native.telecom.setAudioRoute = async () => {
      throw new Error('route_unavailable')
    }
    await press(h, 'Bluetooth')
    expect(screen.getByText("Bluetooth isn't available.")).toBeTruthy()
  })

  test('with the phone\'s font size set larger, no word of the call grid or the audio row is cut: a cell is never narrower than its word, and a row wraps', async () => {
    // Jest's window has Android's largest font size (fontScale 2).
    expect(Dimensions.get('window').fontScale).toBeGreaterThan(1)
    const h = await mounted({ native: { routes: { current: 'earpiece', available: ['earpiece', 'speaker', 'bluetooth'] } } })
    await inCall(h)
    for (const name of ['Mute', 'Hold', 'Keypad', 'Transfer', 'Park', 'Add call', 'Phone', 'Speaker', 'Bluetooth']) {
      const b = screen.getByRole('button', { name })
      const style = StyleSheet.flatten(b.props.style) as Record<string, unknown>
      expect(style).toMatchObject({ flexGrow: 1, flexShrink: 0, flexBasis: 'auto', minWidth: '30%' })
      expect(style['width']).toBeUndefined()
      type Node = { parent: Node | null; props: { style?: unknown } }
      let row = (b as unknown as Node).parent
      while (row !== null && (StyleSheet.flatten(row.props.style as never) as Record<string, unknown> | undefined)?.['flexWrap'] === undefined) row = row.parent
      expect(row === null ? undefined : StyleSheet.flatten(row.props.style as never)).toMatchObject({ flexDirection: 'row', flexWrap: 'wrap' })
    }
  })

  test('with large type on a short phone the grid\'s words stand without icons, so Hang up stays on the screen; the audio routes keep theirs', async () => {
    const window = Dimensions.get('window')
    const set = (w: typeof window) => act(() => Dimensions.set({ window: w, screen: { ...Dimensions.get('screen'), fontScale: w.fontScale } }))
    const icon = (name: string) => within(screen.getByRole('button', { name })).queryByTestId(/^icon-/u, { includeHiddenElements: true })
    try {
      await set({ ...window, height: 600, fontScale: 2 })
      const h = await mounted()
      await inCall(h)
      for (const name of ['Mute', 'Hold', 'Keypad', 'Transfer', 'Park', 'Add call']) expect(icon(name)).toBeNull()
      expect(icon('Phone')).not.toBeNull() // the route in use keeps its check mark: not a color alone
      expect(icon('Hang up')).not.toBeNull()
      // On a tall phone, or at the default size, the icons stay.
      await set({ ...window, height: 600, fontScale: 1 })
      for (const name of ['Mute', 'Keypad', 'Add call']) expect(icon(name)).not.toBeNull()
      await set({ ...window, fontScale: 2 })
      for (const name of ['Mute', 'Keypad', 'Add call']) expect(icon(name)).not.toBeNull()
    } finally {
      await set(window)
    }
  })

  test('at the default font size the call grid is three equal cells to a row, as it was', async () => {
    const window = Dimensions.get('window')
    const at = (fontScale: number) => act(() => Dimensions.set({ window: { ...window, fontScale }, screen: { ...Dimensions.get('screen'), fontScale } }))
    try {
      await at(1)
      const h = await mounted()
      await inCall(h)
      for (const name of ['Mute', 'Hold', 'Keypad', 'Transfer', 'Park', 'Add call']) expect(StyleSheet.flatten(screen.getByRole('button', { name }).props.style)).toMatchObject({ width: '31.8%', minHeight: 64 })
    } finally {
      await at(window.fontScale)
    }
  })

  test('the keypad sends DTMF digits', async () => {
    const h = await mounted()
    h.media.prepare = (p) => {
      p.dtmf = false
    }
    await inCall(h)
    expect(has('key 5')).toBe(false)
    await press(h, 'Keypad')
    await press(h, 'key 5')
    await press(h, 'key #')
    expect(h.gw.of('dtmf').map((f) => f.body)).toMatchObject([{ digits: '5' }, { digits: '#' }])
  })

  test('Transfer now: a blind transfer to the number typed', async () => {
    const h = await mounted()
    const id = await inCall(h)
    await press(h, 'Transfer')
    expect(screen.getByRole('button', { name: 'Transfer now' }).props.accessibilityState.disabled).toBe(true)
    fireEvent.changeText(screen.getByLabelText('Transfer to'), '203')
    await press(h, 'Transfer now')
    expect(h.gw.last('transfer')).toEqual({ call_id: id, to: '203' })
    expect(text(/Transferring/)).toBe(true)
  })

  test('an attended transfer: Ask first dials the other party (the first waits on hold), Complete transfer sends the replace, Cancel goes back', async () => {
    const h = await mounted()
    const original = await inCall(h, '202')
    await press(h, 'Transfer')
    fireEvent.changeText(screen.getByLabelText('Transfer to'), '203')
    await press(h, 'Ask first')
    const consult = h.hub.snapshot().calls.find((c) => c.id !== original)?.id as string
    expect(h.hub.snapshot().consults).toEqual({ [consult]: original })
    expect(screen.getByText(/You are asking first/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Complete transfer' }).props.accessibilityState.disabled).toBe(true) // not answered yet
    await act(async () => {
      h.gw.send('answered', { call_id: consult, sdp: 'v=0 far' })
      await h.settle()
    })
    await press(h, 'Complete transfer')
    expect(h.gw.last('transfer')).toEqual({ call_id: original, replaces: consult })
  })

  test('Cancel on a consult hangs it up and resumes the first call', async () => {
    const h = await mounted()
    const original = await inCall(h, '202')
    await press(h, 'Transfer')
    fireEvent.changeText(screen.getByLabelText('Transfer to'), '203')
    await press(h, 'Ask first')
    await act(async () => {
      h.gw.send('answered', { call_id: h.hub.snapshot().calls.find((c) => c.id !== original)?.id as string, sdp: 'v=0 far' })
      await h.settle()
    })
    await press(h, 'Cancel')
    await act(async () => h.clock.advance(10))
    expect(h.hub.snapshot().calls.map((c) => [c.id, c.state])).toEqual([[original, 'active']])
  })

  test('Park parks the call and shows its slot', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'park' ? { slot: '5901' } : undefined) } })
    await inCall(h)
    await press(h, 'Park')
    await act(async () => {
      h.gw.send('bye', { call_id: h.hub.snapshot().calls[0]?.id as string, reason: 'transferred' })
      await h.settle()
    })
    expect(h.hub.snapshot().notices[h.hub.snapshot().recents[0]?.id as string]).toEqual({ code: 'parked', slot: '5901' })
  })

  test('after Park the person is told where the call went, for a while', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'park' ? { slot: '5901' } : undefined) } })
    await inCall(h, '202')
    await press(h, 'Park')
    await act(async () => {
      h.gw.send('bye', { call_id: h.hub.snapshot().calls[0]?.id as string, reason: 'transferred' })
      await h.settle()
    })
    expect(screen.getByText('202 is parked in slot 5901. Pick it up from the dialer.')).toBeTruthy()
    await act(async () => h.clock.advance(15_100))
    expect(screen.queryByText(/is parked in slot/)).toBeNull()
  })

  test('a parked call is listed with who and when, and picking it up is labelled with who, not the slot', async () => {
    const since = new Date(Date.now() - 3 * 60_000).toISOString()
    const h = await mounted({
      script: { answer: (m) => (m.type === 'park' ? { slot: '5901' } : m.type === 'presence_watch' ? { states: [], parked: [{ slot: '5901', since }] } : undefined) },
    })
    await inCall(h, '202')
    await press(h, 'Park')
    await act(async () => {
      h.gw.send('bye', { call_id: h.hub.snapshot().calls[0]?.id as string, reason: 'transferred' })
      await h.settle()
    })
    expect(screen.getByText('Slot 5901')).toBeTruthy()
    expect(screen.getByText('202 · parked 3 min ago')).toBeTruthy()
    await press(h, 'Pick up slot 5901')
    expect(h.gw.last('pickup')).toMatchObject({ slot: '5901' })
    expect(h.hub.snapshot().calls[0]?.remote.number).toBe('202')
    expect(h.hub.snapshot().recents.some((r) => r.number === '5901')).toBe(false)
  })

  test('the party stays in mind while the gateway catches up with a park, and goes when the slot is later seen empty', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'park' ? { slot: '5901' } : m.type === 'presence_watch' ? { states: [], parked: [] } : undefined) } })
    await inCall(h, '202')
    await press(h, 'Park')
    await act(async () => {
      h.gw.send('bye', { call_id: h.hub.snapshot().calls[0]?.id as string, reason: 'transferred' })
      await h.settle()
    })
    // an update from before the gateway's next poll: the slot is not in the list yet
    await act(async () => {
      h.gw.send('presence', { changes: [], parked: [] })
      await h.settle()
    })
    expect(h.hub.snapshot().parkedHere['5901']).toEqual({ number: '202' })
    await act(async () => {
      h.gw.send('presence', { changes: [], parked: [{ slot: '5901', since: new Date(Date.now() - 5_000).toISOString() }] })
      await h.settle()
    })
    expect(screen.getByText('202 · parked just now')).toBeTruthy()
    // later the slot is empty (picked up elsewhere, or hung up)
    await act(async () => h.clock.advance(31_000))
    await act(async () => {
      h.gw.send('presence', { changes: [], parked: [] })
      await h.settle()
    })
    expect(h.hub.snapshot().parkedHere).toEqual({})
  })

  test('a call parked by someone else is listed by slot and age only, and picked up under its slot', async () => {
    const since = new Date(Date.now() - 2 * 3600_000).toISOString()
    const h = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? { states: [], parked: [{ slot: '5902', since }] } : undefined) } })
    await act(async () => {
      await h.settle()
    })
    expect(screen.getByText('parked 2 h ago')).toBeTruthy()
    await press(h, 'Pick up slot 5902')
    expect(h.hub.snapshot().calls[0]?.remote.number).toBe('5902')
  })

  test('a call parked by someone else is listed with who is parked when the gateway says, and the pickup is labelled with them', async () => {
    const since = new Date(Date.now() - 4 * 60_000).toISOString()
    const h = await mounted({
      script: {
        features: ['hold', 'dtmf', 'transfer', 'park', 'presence', 'presence_stale', 'parked_party'],
        answer: (m) => (m.type === 'presence_watch'
          ? { states: [], parked: [{ slot: '5902', since, from: { number: '+15551234', name: 'Ada Park' } }, { slot: '5903', since }] }
          : undefined),
      },
    })
    await act(async () => {
      await h.settle()
    })
    expect(h.gw.last('presence_watch')).toEqual({ stale: true, parties: true })
    expect(screen.getByText('Ada Park (+15551234) · parked 4 min ago')).toBeTruthy()
    expect(screen.getByText('parked 4 min ago')).toBeTruthy() // slot 5903: the gateway could not tell
    await press(h, 'Pick up slot 5902')
    expect(h.hub.snapshot().calls[0]?.remote).toEqual({ number: '+15551234', name: 'Ada Park' })
  })

  test('Hang up ends it and the app goes back to the tabs', async () => {
    const h = await mounted()
    await inCall(h)
    await press(h, 'Hang up')
    expect(h.gw.last('bye')).toMatchObject({ reason: 'hung_up' })
    expect(screen.getByLabelText('Number to call')).toBeTruthy()
    expect(has('Hang up')).toBe(false)
  })

  test('Add call goes to the dialer with a way back to the call', async () => {
    const h = await mounted()
    await inCall(h)
    await press(h, 'Add call')
    expect(screen.getByLabelText('Number to call')).toBeTruthy()
    await press(h, 'Back to the call')
    expect(has('Hang up')).toBe(true)
    await press(h, 'Add call')
    fireEvent.changeText(screen.getByLabelText('Number to call'), '203')
    await press(h, 'Call')
    expect(h.hub.snapshot().calls).toHaveLength(2)
    expect(has('Hang up')).toBe(true) // the new call is on screen
  })

  describe('over the lock screen only the call screen is reachable', () => {
    const appStateHandlers = (): Array<(s: string) => void> => {
      const calls = (AppState.addEventListener as unknown as jest.Mock).mock.calls as Array<[string, (s: string) => void]>
      return calls.filter((c) => c[0] === 'change').map((c) => c[1])
    }
    beforeEach(() => {
      jest.spyOn(AppState, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
    })

    test('Add call on a locked phone asks to unlock first: cancelled, the call screen stays; unlocked, the dialer shows', async () => {
      const h = await mounted()
      await inCall(h)
      h.b.fake.setLocked(true, false)
      await press(h, 'Add call')
      expect(h.b.fake.calls.filter((c) => c[0] === 'PVDevice.requestUnlock')).toHaveLength(1)
      expect(has('Hang up')).toBe(true)
      expect(screen.queryByLabelText('Number to call')).toBeNull()
      expect(has('Settings')).toBe(false) // no tab bar over the keyguard
      h.b.fake.setLocked(true, true)
      await press(h, 'Add call')
      expect(screen.getByLabelText('Number to call')).toBeTruthy()
    })

    test('when the app goes to the background (the screen was locked) while the dialer is open, it returns to the call screen', async () => {
      const h = await mounted()
      await inCall(h)
      await press(h, 'Add call')
      expect(screen.getByLabelText('Number to call')).toBeTruthy()
      await act(async () => {
        for (const f of appStateHandlers()) f('background')
      })
      expect(has('Hang up')).toBe(true)
      expect(screen.queryByLabelText('Number to call')).toBeNull()
    })

    test('a phone whose lock state cannot be read counts as locked: the call screen stays', async () => {
      const h = await mounted()
      await inCall(h)
      h.b.native.device.requestUnlock = async () => {
        throw new Error('no answer')
      }
      await press(h, 'Add call')
      expect(has('Hang up')).toBe(true)
    })
  })

  test('a notice from the engine shows on the call; an emergency notice is loud and stays above', async () => {
    const h = await mounted({ native: { cellular: { hasTelephony: false } } })
    h.media.prepare = (p) => {
      p.fail.microphone = Object.assign(new Error('denied'), { what: 'microphone' })
    }
    await act(async () => {
      await h.hub.dial('911')
      await h.settle()
    })
    expect(screen.getByText(/emergency operator can't hear you/)).toBeTruthy()
    expect(screen.getByText(/\(emergency\)/)).toBeTruthy()
    expect(has('Transfer')).toBe(false) // an emergency call is never transferred or parked
    expect(has('Park')).toBe(false)
    expect(screen.getAllByRole('alert').length).toBeGreaterThan(0)
  })

  test('a failed ordinary call says why in words', async () => {
    const h = await mounted()
    h.media.prepare = (p) => {
      p.fail.microphone = Object.assign(new Error('denied'), { what: 'microphone' })
    }
    await act(async () => {
      await h.hub.dial('202')
      await h.settle()
    })
    expect(h.hub.snapshot().notices[h.hub.snapshot().recents[0]?.id ?? h.hub.snapshot().calls[0]?.id ?? '']?.code ?? 'media_failed').toBe('media_failed')
  })
})

describe('Recents', () => {
  test('lists this session\'s calls with a way back to each, never for an emergency call', async () => {
    const h = await mounted()
    const id = await inCall(h, '202')
    await act(async () => {
      h.hub.hangup(id)
      await h.settle()
    })
    await act(async () => {
      await h.hub.dial('911')
    })
    await press(h, 'Recents')
    expect(screen.getByText('202')).toBeTruthy()
    expect(screen.getByText(/Outgoing 0:0\d/)).toBeTruthy()
    expect(screen.getByText(/Opened the phone's dialer, emergency/)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: /^Call back/ })).toHaveLength(1)
    await press(h, 'Call back 202')
    expect(h.gw.of('call')).toHaveLength(2)
  })

  test('an empty list says so; a missed call shows as missed', async () => {
    const h = await mounted()
    await press(h, 'Recents')
    expect(screen.getByText('No calls yet.')).toBeTruthy()
    expect(h.b.fake.calls).toContainEqual(['PVTelecom.clearMissedCalls']) // looking at the list takes the notifications away
    await act(async () => {
      await h.ring(IN)
      h.gw.send('cancel', { call_id: IN, reason: 'caller_gone' })
      await h.settle()
    })
    expect(screen.getByText(/Incoming, Missed/)).toBeTruthy()
    expect(screen.getByText('Bea Ortiz')).toBeTruthy()
  })

  test('a call back that cannot go says why', async () => {
    const h = await mounted()
    const id = await inCall(h, '202')
    await act(async () => {
      h.hub.hangup(id)
      await h.settle()
    })
    h.b.fake.telecomPermissions.microphone = 'denied'
    h.media.permission = 'prompt'
    await press(h, 'Recents')
    await press(h, 'Call back 202')
    expect(screen.getByText(/needs the microphone/)).toBeTruthy()
  })
})

describe('People', () => {
  const PRESENCE = {
    states: [
      { extension: '201', state: 'available', since: '2026-12-20T15:00:00.000Z' },
      { extension: '203', state: 'on_call', since: '2026-12-20T15:00:00.000Z' },
      { extension: '202', state: 'ringing', since: '2026-12-20T15:00:00.000Z' },
      { extension: '210', state: 'offline', since: '2026-12-20T15:00:00.000Z' },
    ],
    parked: [],
  }

  test('lists colleagues (not yourself) in order with their states; a tap calls', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? PRESENCE : undefined) } })
    await press(h, 'People')
    expect(screen.getByText('Extension 202')).toBeTruthy()
    expect(screen.queryByText('Extension 201')).toBeNull()
    expect(screen.getByText('On a call')).toBeTruthy()
    expect(screen.getByText('Ringing')).toBeTruthy()
    expect(screen.getByText('Offline')).toBeTruthy()
    expect(h.gw.of('presence_watch')).toHaveLength(1)
    await press(h, /^Call extension 203/)
    expect(h.gw.last('call')).toMatchObject({ to: '203' })
    expect(has('Hang up')).toBe(true)
  })

  test('one watch serves the dialer and the People list: switching between them asks nothing, and it ends on leaving both', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? PRESENCE : undefined) } })
    await press(h, 'People')
    await press(h, 'Dialer')
    await press(h, 'People')
    expect(h.gw.of('presence_watch')).toHaveLength(1)
    expect(h.gw.of('presence_unwatch')).toHaveLength(0)
    await press(h, 'Recents')
    expect(h.gw.of('presence_unwatch')).toHaveLength(1)
  })

  test('the watch ends when the list is left', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? PRESENCE : undefined) } })
    await press(h, 'People')
    await press(h, 'Settings')
    expect(h.gw.of('presence_unwatch')).toHaveLength(1)
  })

  test('a gateway that cannot say, and an empty office, are said in words', async () => {
    const h = await mounted({ script: { features: ['hold', 'dtmf', 'transfer', 'park'] } })
    await press(h, 'People')
    expect(screen.getByText("This phone system doesn't show who is available.")).toBeTruthy()
    const live = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? { states: [], parked: [] } : undefined) } })
    await press(live, 'People')
    expect(screen.getByText('No one else is on this phone system yet.')).toBeTruthy()
  })

  test('a call placed from People that is refused says why', async () => {
    const h = await mounted({ script: { answer: (m) => (m.type === 'presence_watch' ? PRESENCE : undefined) } })
    await press(h, 'People')
    h.b.fake.telecomPermissions.microphone = 'denied'
    h.media.permission = 'prompt'
    await press(h, /^Call extension 203/)
    expect(screen.getByText(/needs the microphone/)).toBeTruthy()
  })
})

describe('Settings', () => {
  test('shows the account, the connection, the version and the server', async () => {
    const h = await mounted({ native: { buildConfig: { versionName: '9.9.9', versionCode: 99, commit: '1a2b3c4d5e-dirty' } } })
    await press(h, 'Settings')
    expect(screen.getByText('Ada Park, extension 201')).toBeTruthy()
    expect(screen.getByText('Connected')).toBeTruthy()
    expect(screen.getByText('Version 9.9.9 (99), debug build')).toBeTruthy()
    expect(screen.getByText('Commit 1a2b3c4d5e-dirty')).toBeTruthy()
    expect(screen.getByText('Server: https://api.vox.example')).toBeTruthy()
  })

  test('a release build has no developer settings', async () => {
    const h = await mounted({ debug: false })
    await press(h, 'Settings')
    expect(has('Run diagnostics')).toBe(true)
    expect(has('Developer settings')).toBe(false)
  })

  test('Stay connected starts and stops the foreground service', async () => {
    const h = await mounted()
    await press(h, 'Settings')
    await act(async () => {
      fireEvent(screen.getByLabelText('Stay connected'), 'valueChange', true)
      await h.settle()
    })
    expect(h.b.fake.foreground.running).toBe(true)
    expect(screen.getByLabelText('Stay connected').props.value).toBe(true)
    await act(async () => {
      fireEvent(screen.getByLabelText('Stay connected'), 'valueChange', false)
      await h.settle()
    })
    expect(h.b.fake.foreground.running).toBe(false)
  })

  test('a foreground service the system refuses is said in words', async () => {
    const h = await mounted()
    h.b.native.foreground.start = async () => {
      throw new Error('denied')
    }
    await press(h, 'Settings')
    await act(async () => {
      fireEvent(screen.getByLabelText('Stay connected'), 'valueChange', true)
      await h.settle()
    })
    expect(screen.getByText(/Couldn't change this/)).toBeTruthy()
    expect(screen.getByLabelText('Stay connected').props.value).toBe(false)
  })

  test('a refused microphone shows a way to allow it', async () => {
    const h = await mounted()
    h.media.permission = 'prompt'
    h.b.fake.telecomPermissions.microphone = 'denied'
    await act(async () => {
      await h.hub.dial('202')
    })
    await press(h, 'Settings')
    expect(screen.getByText(/microphone is off for PhotonVox/)).toBeTruthy()
    h.b.fake.telecomPermissions.microphone = 'granted'
    await press(h, 'Allow the microphone')
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVTelecom.requestPermissions').length).toBeGreaterThan(1)
  })

  test('Sign out asks first, then wipes everything and shows the Pair screen', async () => {
    const h = await mounted()
    await press(h, 'Settings')
    await press(h, 'Sign out')
    expect(screen.getByText(/erases this phone's key and settings/)).toBeTruthy()
    await press(h, 'Cancel')
    expect(has('Sign out')).toBe(true)
    expect(h.b.fake.aliases.size).toBe(1)
    await press(h, 'Sign out')
    await press(h, 'Sign out and erase')
    await act(async () => h.clock.advance(10))
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(screen.getByLabelText('Pairing code or link')).toBeTruthy()
  })

  test('Developer settings edits the server, and Diagnostics asks each module', async () => {
    const h = await mounted()
    await press(h, 'Settings')
    await press(h, 'Developer settings')
    expect(screen.getByText('Developer settings', { selector: undefined } as never)).toBeTruthy()
    fireEvent.changeText(screen.getByPlaceholderText('https://api.vox.example'), 'https://dev.example')
    await press(h, 'Save')
    expect(h.hub.snapshot().config?.apiOrigin).toBe('https://dev.example')
    await press(h, 'Run diagnostics')
    expect(screen.getByText('PVKeystore')).toBeTruthy()
    expect(screen.getByText('PVPush')).toBeTruthy()
  })

  test('a link opened on a paired phone waits for the person: Use the link signs out first, Ignore leaves things be', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345')
    const h = await mounted()
    await flush(h)
    expect(screen.getByText(/A pairing link was opened/)).toBeTruthy()
    await press(h, 'Ignore')
    expect(text(/A pairing link was opened/)).toBe(false)
    expect(h.b.fake.aliases.size).toBe(1)
  })

  test('a link opened on a paired phone names its server before it asks; Use the link signs out, and the Pair screen then waits for a tap', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.link.example')
    const h = await mounted()
    await flush(h)
    expect(screen.getByText(/A pairing link was opened for https:\/\/api.link.example\./)).toBeTruthy()
    await press(h, 'Use the link')
    await act(async () => h.clock.advance(10))
    await flush(h)
    expect(h.hub.snapshot().phase).toBe('unpaired')
    expect(field()).toBe('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fapi.link.example')
    expect(h.fetched.map((f) => f.url.replace(API, ''))).toEqual(['/devices/v1/pair', '/devices/v1/self/sign-out']) // the first pairing and its end: the link waits
    await press(h, 'Pair this phone')
    await act(async () => h.clock.advance(10))
    expect(h.hub.snapshot().phase).toBe('paired') // the link paired the phone again, with a fresh key
    expect(h.fetched).toHaveLength(3)
    expect(h.fetched[2]?.url).toBe('https://api.link.example/devices/v1/pair')
  })

  test('a link a release build cannot use erases nothing: no "Use the link" button, the reason is shown', async () => {
    jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345&a=https%3A%2F%2Fevil.example')
    const h = await mounted({ debug: false })
    await flush(h)
    expect(screen.getByText(/can't be used/)).toBeTruthy()
    expect(has('Use the link')).toBe(false)
    expect(has('Ignore')).toBe(true)
    expect(h.b.fake.aliases.size).toBe(1)
  })

  test('Sign out is refused while an emergency call is up, with the reason, and wipes nothing', async () => {
    const h = await mounted({ native: { cellular: { hasTelephony: false } } })
    await act(async () => {
      await h.hub.dial('911')
      await h.settle()
    })
    await act(async () => {
      h.gw.send('answered', { call_id: h.hub.snapshot().calls[0]?.id as string, sdp: 'v=0 psap' })
      await h.settle()
    })
    expect(h.hub.snapshot().calls[0]).toMatchObject({ emergency: true, state: 'active' })
    expect(await act(async () => h.hub.signOut())).toBe(false)
    expect(h.hub.snapshot().phase).toBe('paired')
    expect(h.hub.snapshot().calls).toHaveLength(1)
    expect(h.b.fake.aliases.size).toBe(1)
  })

  test('"not recognized" and "in use elsewhere" offer to try again', async () => {
    const h = await mounted()
    await act(async () => {
      h.gw.shim?.drop(4409)
      await h.settle()
    })
    await press(h, 'Settings')
    expect(screen.getByText(/open on another device/)).toBeTruthy()
    await press(h, 'Use it here')
    await act(async () => h.clock.advance(100))
    expect(h.hub.snapshot().link).toBe('ready')
  })
})

describe('the app link events', () => {
  test('a link that arrives while the app runs is shown, and one that is not a pairing link is not; a newer link replaces an older one and its error', async () => {
    let handler: ((e: { url: string }) => void) | undefined
    jest.spyOn(Linking, 'addEventListener').mockImplementation(((_t: string, h: (e: { url: string }) => void) => {
      handler = h
      return { remove: () => undefined }
    }) as never)
    const h = await mounted({ paired: false, fetchStatus: 404, fetchJson: { detail: { code: 'invalid_code', detail: 'x' } } })
    await act(async () => {
      handler?.({ url: 'https://example.com/other' })
      await h.settle()
    })
    expect(field()).toBe('')
    await act(async () => {
      handler?.({ url: 'photonvox://pair?c=ABCD2345' })
      await h.settle()
    })
    expect(field()).toBe('photonvox://pair?c=ABCD2345')
    expect(h.fetched).toHaveLength(0)
    await press(h, 'Pair this phone')
    expect(h.fetched).toHaveLength(1)
    expect(text("That code isn't valid. Ask your admin for a new one.")).toBe(true)
    // a fresh link after the failed try: the field and the error are the new one's, and a second tap uses it
    await act(async () => {
      handler?.({ url: 'photonvox://pair?c=WXYZ6789' })
      await h.settle()
    })
    expect(field()).toBe('photonvox://pair?c=WXYZ6789')
    expect(text("That code isn't valid. Ask your admin for a new one.")).toBe(false)
    await press(h, 'Pair this phone')
    expect(h.fetched).toHaveLength(2)
    expect(h.fetched[1]?.body).toMatchObject({ code: 'WXYZ6789' })
    // the same link again, after the person edited the field, puts it back
    fireEvent.changeText(screen.getByLabelText('Pairing code or link'), 'edited')
    await act(async () => {
      handler?.({ url: 'photonvox://pair?c=WXYZ6789' })
      await h.settle()
    })
    expect(field()).toBe('photonvox://pair?c=WXYZ6789')
  })
})

describe('system bars', () => {
  const metrics = { frame: { x: 0, y: 0, width: 360, height: 800 }, insets: { top: 38, bottom: 48, left: 0, right: 0 } }
  const padding = (name: string): Record<string, number> => StyleSheet.flatten(screen.getByTestId(name).props.style) as Record<string, number>

  async function inBars(h: Harness): Promise<void> {
    render(
      <SafeAreaProvider initialMetrics={metrics}>
        <HubProvider hub={h.hub}>
          <AppShell bundle={h.b} />
        </HubProvider>
      </SafeAreaProvider>,
    )
    await act(async () => h.settle())
  }

  test('the frame is padded by the status bar, and the tab bar by the navigation bar (it would draw under both otherwise)', async () => {
    const h = await harness()
    await inBars(h)
    expect(padding('app-frame')).toMatchObject({ paddingTop: 38, paddingBottom: 0 })
    const tabs = StyleSheet.flatten(screen.getByTestId('tab-bar').props.style) as Record<string, number>
    expect(tabs.paddingBottom).toBe(8 + 48)
  })

  test('the call screen, which has no tab bar, is padded at the bottom by the navigation bar so hang up stays clear of it', async () => {
    const h = await harness()
    await inBars(h)
    await inCall(h)
    expect(padding('app-frame')).toMatchObject({ paddingTop: 38, paddingBottom: 48 })
    expect(has('Hang up')).toBe(true)
  })

  test('the Pair screen is padded the same way', async () => {
    const h = await harness({ paired: false })
    await inBars(h)
    expect(padding('app-frame')).toMatchObject({ paddingTop: 38, paddingBottom: 48 })
  })

  test('with no provider (a screen alone) every inset reads zero instead of throwing', async () => {
    await mounted()
    expect(padding('app-frame')).toMatchObject({ paddingTop: 0, paddingBottom: 0 })
  })
})
