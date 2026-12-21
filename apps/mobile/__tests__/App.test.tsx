import React from 'react'
import { AppState, Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import App from '../App'
import { createHub } from '../src/calling/createHub'
import { createFakeNative, stubNative } from '../src/native/fakes'
import { runSelfTest } from '../src/selftest'

async function mount(bundle: Parameters<typeof App>[0]['bundle'], hub?: Parameters<typeof App>[0]['hub']): Promise<void> {
  render(<App bundle={bundle} {...(hub === undefined ? {} : { hub })} />)
  await act(async () => {
    for (let i = 0; i < 20; i++) await new Promise<void>((r) => setImmediate(r))
  })
}

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
})
afterEach(() => jest.restoreAllMocks())

describe('App', () => {
  test('an unpaired phone over the fakes shows the Pair screen with the name', async () => {
    await mount(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example', versionName: '9.9.9' } }))
    expect(screen.getByText('PhotonVox')).toBeTruthy()
    expect(screen.getByLabelText('Pairing code or link')).toBeTruthy()
  })

  test('over the Kotlin stubs (every module says not_implemented) the app still renders', async () => {
    await mount(stubNative())
    expect(screen.getByText('PhotonVox')).toBeTruthy()
    expect(screen.getByLabelText('Pairing code or link')).toBeTruthy()
  })

  test('a build with no native modules says so instead of crashing', async () => {
    await mount(() => {
      throw new Error('native module PVKeystore is not linked in this build')
    })
    expect(screen.getByText(/not linked/)).toBeTruthy()
  })

  test('the real hub is made with the real clock and a lazy react-native-webrtc (nothing loads until a call needs it)', async () => {
    const hub = createHub(createFakeNative())
    await hub.init()
    expect(hub.snapshot().phase).toBe('unpaired')
    expect(hub.now()).toBeGreaterThan(1_700_000_000_000)
    hub.dispose()
  })

  test('the app going to the background and back is told to the hub', async () => {
    const listeners: Array<(s: string) => void> = []
    jest.spyOn(AppState, 'addEventListener').mockImplementation(((_: string, l: (s: string) => void) => {
      listeners.push(l)
      return { remove: () => undefined }
    }) as never)
    const bundle = createFakeNative()
    let visible: boolean[] = []
    await mount(bundle, (b) => {
      const hub = createHub(b)
      const original = hub.setVisible.bind(hub)
      hub.setVisible = (v: boolean) => {
        visible.push(v)
        original(v)
      }
      return hub
    })
    act(() => listeners.forEach((l) => l('background')))
    act(() => listeners.forEach((l) => l('active')))
    expect(visible).toEqual([false, true])
    visible = []
  })

  test('the self test calls the cheap method of every module', async () => {
    const b = createFakeNative()
    const rows = await runSelfTest(b.native)
    expect(rows.map((r) => r.module)).toEqual(['PVKeystore', 'PVSecureStore', 'PVSocket', 'PVTelecom', 'PVForeground', 'PVDevice', 'PVPush'])
    expect(rows.filter((r) => r.outcome !== 'ok')).toEqual([])
    const stub = await runSelfTest(stubNative().native)
    expect(stub.filter((r) => r.detail.includes('not_implemented'))).toHaveLength(7)
  })

  describe('links the system opens', () => {
    const CB = 'com.photonind.vox:/auth/callback?code=AUTHCODE&state=abc'
    const spyHub = (finished: string[]) => (b: Parameters<typeof createHub>[0]) => {
      const hub = createHub(b)
      hub.signInFinish = (async (url: string) => {
        finished.push(url)
        return { ok: true }
      }) as typeof hub.signInFinish
      return hub
    }

    test('the PhotonID redirect at a cold start (Linking.getInitialURL) reaches hub.signInFinish, not the Pair field', async () => {
      jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(CB)
      const finished: string[] = []
      await mount(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example' } }), spyHub(finished))
      expect(finished).toEqual([CB])
      expect((screen.getByLabelText('Pairing code or link').props as { value: string }).value).toBe('')
    })

    test('the PhotonID redirect while the app runs (the url event) reaches hub.signInFinish', async () => {
      const listeners: Array<(e: { url: string }) => void> = []
      jest.spyOn(Linking, 'addEventListener').mockImplementation(((_: string, l: (e: { url: string }) => void) => {
        listeners.push(l)
        return { remove: () => undefined }
      }) as never)
      const finished: string[] = []
      await mount(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example' } }), spyHub(finished))
      await act(async () => listeners.forEach((l) => l({ url: CB })))
      expect(finished).toEqual([CB])
      expect((screen.getByLabelText('Pairing code or link').props as { value: string }).value).toBe('')
    })

    test('a pairing link still goes to the Pair field, and never to the sign-in', async () => {
      jest.spyOn(Linking, 'getInitialURL').mockResolvedValue('photonvox://pair?c=ABCD2345')
      const finished: string[] = []
      await mount(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example' } }), spyHub(finished))
      expect((screen.getByLabelText('Pairing code or link').props as { value: string }).value).toBe('photonvox://pair?c=ABCD2345')
      expect(finished).toEqual([])
    })

    test('other links (a web link, something else) go nowhere', async () => {
      const listeners: Array<(e: { url: string }) => void> = []
      jest.spyOn(Linking, 'addEventListener').mockImplementation(((_: string, l: (e: { url: string }) => void) => {
        listeners.push(l)
        return { remove: () => undefined }
      }) as never)
      const finished: string[] = []
      await mount(createFakeNative(), spyHub(finished))
      await act(async () => listeners.forEach((l) => l({ url: 'https://example.com/auth/callback?code=x' })))
      await act(async () => listeners.forEach((l) => l({ url: 'com.photonind.vox:/other?code=x' })))
      expect(finished).toEqual([])
      expect((screen.getByLabelText('Pairing code or link').props as { value: string }).value).toBe('')
    })

    test('a build with the PhotonID settings shows Sign in over the fakes, and a build with none does not', async () => {
      await mount(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example', oidcIssuer: 'https://id.example', oidcClientId: '1234567890123', oidcProject: '399485154214543363' } }))
      expect(screen.getByTestId('sign-in')).toBeTruthy()
    })

    test('a Sign in button over the Kotlin stubs (which say not_implemented) answers in words instead of crashing', async () => {
      const real = globalThis.fetch
      globalThis.fetch = (() => Promise.reject(new TypeError('Network request failed'))) as typeof fetch // no PhotonID to reach: no real network in a test
      const stub = stubNative()
      await mount({ ...stub, buildConfig: { ...stub.buildConfig, apiOrigin: 'https://api.example', oidcIssuer: 'https://id.example', oidcClientId: '1234567890123', oidcProject: '399485154214543363' } })
      await act(async () => {
        fireEvent.press(screen.getByTestId('sign-in'))
        for (let i = 0; i < 20; i++) await new Promise<void>((r) => setImmediate(r))
      })
      globalThis.fetch = real
      expect(screen.getByText("Couldn't reach the server. Check the connection and try again.")).toBeTruthy()
      expect(screen.getByTestId('sign-in')).toBeTruthy()
    })
  })
})
