import { loadConfig, saveOverrides, splitPins } from '../src/config'
import { SECURE_KEYS } from '../src/native/contract'
import type { BuildConfigValues } from '../src/native/contract'
import { createFakeNative } from '../src/native/fakes'

const build: BuildConfigValues = {
  apiOrigin: 'https://api.build.example',
  gatewayUrl: 'wss://gw.build.example/v1/device',
  gatewaySpkiPins: ['pinA='],
  firebaseConfigured: false,
  debug: true,
  versionName: '0.1.0',
  versionCode: 1,
}

describe('config', () => {
  test('the build values apply when the phone has no override', async () => {
    const b = createFakeNative()
    const c = await loadConfig(build, b.native.secureStore)
    expect(c).toMatchObject({ apiOrigin: build.apiOrigin, gatewayUrl: build.gatewayUrl, gatewaySpkiPins: ['pinA='] })
    expect(c.source).toEqual({ apiOrigin: 'build', gatewayUrl: 'build', gatewaySpkiPins: 'build' })
  })

  test('an override saved on the phone wins, and an empty one removes it again', async () => {
    const b = createFakeNative()
    await saveOverrides(b.native.secureStore, { apiOrigin: ' http://192.168.1.20:8113 ', gatewayUrl: '', gatewaySpkiPins: 'p1=, p2=' })
    const c = await loadConfig(build, b.native.secureStore)
    expect(c.apiOrigin).toBe('http://192.168.1.20:8113')
    expect(c.gatewayUrl).toBe(build.gatewayUrl)
    expect(c.gatewaySpkiPins).toEqual(['p1=', 'p2='])
    expect(c.source).toEqual({ apiOrigin: 'device', gatewayUrl: 'build', gatewaySpkiPins: 'device' })
    await saveOverrides(b.native.secureStore, { apiOrigin: '', gatewayUrl: '', gatewaySpkiPins: '' })
    expect(b.fake.store.has(SECURE_KEYS.apiOrigin)).toBe(false)
    expect((await loadConfig(build, b.native.secureStore)).apiOrigin).toBe(build.apiOrigin)
  })

  test('a store that cannot be read (a Kotlin stub) leaves the build values', async () => {
    const c = await loadConfig(build, { get: () => Promise.reject(Object.assign(new Error('x'), { code: 'not_implemented' })) })
    expect(c.apiOrigin).toBe(build.apiOrigin)
  })

  test('splitPins', () => {
    expect(splitPins(' a=, ,b= ,')).toEqual(['a=', 'b='])
    expect(splitPins('')).toEqual([])
  })
})
