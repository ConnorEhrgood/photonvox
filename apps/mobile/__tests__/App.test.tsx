import React from 'react'
import { AppState, Linking } from 'react-native'
import { act, render, screen } from '@testing-library/react-native'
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
})
