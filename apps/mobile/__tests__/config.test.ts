import { loadConfig, saveOverrides, signInConfig, splitPins } from '../src/config'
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
  commit: '1a2b3c4d5e',
  oidcIssuer: '',
  oidcClientId: '',
  oidcProject: '',
  oidcRedirectHost: '',
}

describe('config', () => {
  test('the build values apply when the phone has no override', async () => {
    const b = createFakeNative()
    const c = await loadConfig(build, b.native.secureStore)
    expect(c).toMatchObject({ apiOrigin: build.apiOrigin, gatewayUrl: build.gatewayUrl, gatewaySpkiPins: ['pinA='], commit: '1a2b3c4d5e' })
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

  test('a release build takes no server, gateway or pin from the phone (December audit, APP-13)', async () => {
    const b = createFakeNative()
    await saveOverrides(b.native.secureStore, { apiOrigin: 'https://evil.example', gatewayUrl: 'wss://evil.example/v1/device', gatewaySpkiPins: 'evil=' })
    const c = await loadConfig({ ...build, debug: false }, b.native.secureStore)
    expect(c).toMatchObject({ apiOrigin: build.apiOrigin, gatewayUrl: build.gatewayUrl, gatewaySpkiPins: build.gatewaySpkiPins, source: { apiOrigin: 'build', gatewayUrl: 'build', gatewaySpkiPins: 'build' } })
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

describe('signIn (PhotonID)', () => {
  const full = { oidcIssuer: 'https://id.photonind.com', oidcClientId: '123456789012345678', oidcProject: '399485154214543363' }

  test('a redirect host makes the verified link; a bad one turns sign-in off instead of falling back to the scheme any app can claim', () => {
    expect(signInConfig({ ...build, ...full })).not.toHaveProperty('redirect')
    expect(signInConfig({ ...build, ...full, oidcRedirectHost: ' App.Vox.Example ' })?.redirect).toBe('https://app.vox.example/android/auth/callback')
    for (const bad of ['localhost', 'https://app.vox.example', 'app.vox.example/x', 'app.vox.example:8443', 'a b.example', '*.example']) {
      expect(signInConfig({ ...build, ...full, oidcRedirectHost: bad })).toBeUndefined()
    }
  })

  test('is there only when all three are set, and the issuer is a bare https origin', async () => {
    const b = createFakeNative()
    expect((await loadConfig({ ...build, ...full }, b.native.secureStore)).signIn).toEqual({ issuer: 'https://id.photonind.com', clientId: '123456789012345678', project: '399485154214543363' })
    expect(await loadConfig(build, b.native.secureStore)).not.toHaveProperty('signIn')
    for (const missing of ['oidcIssuer', 'oidcClientId', 'oidcProject'] as const) {
      expect(signInConfig({ ...build, ...full, [missing]: '' })).toBeUndefined()
      expect(signInConfig({ ...build, ...full, [missing]: '  ' })).toBeUndefined()
    }
  })

  test.each([
    ['a path', 'https://id.photonind.com/ui'],
    ['a query', 'https://id.photonind.com?x=1'],
    ['user info', 'https://me@id.photonind.com'],
    ['another scheme', 'ftp://id.photonind.com'],
    ['no scheme', 'id.photonind.com'],
    ['a space', 'https://id photonind.com'],
  ])('an issuer with %s is not a sign-in (the button stays hidden)', (_n, issuer) => {
    expect(signInConfig({ ...build, ...full, oidcIssuer: issuer })).toBeUndefined()
  })

  test('ids must be digits; a client id that is not is not a sign-in', () => {
    expect(signInConfig({ ...build, ...full, oidcClientId: 'my-client' })).toBeUndefined()
    expect(signInConfig({ ...build, ...full, oidcProject: '12' })).toBeUndefined()
  })

  test('an http issuer (a dev stack) is taken in a debug build only', () => {
    const dev = { ...full, oidcIssuer: 'http://10.10.0.80:8085' }
    expect(signInConfig({ ...build, ...dev, debug: true })?.issuer).toBe('http://10.10.0.80:8085')
    expect(signInConfig({ ...build, ...dev, debug: false })).toBeUndefined()
  })

  test('a build from an older native binary (the constants missing) simply has no sign-in', () => {
    const old = { ...build } as Partial<typeof build>
    delete old.oidcIssuer
    delete old.oidcClientId
    delete old.oidcProject
    expect(signInConfig(old as typeof build)).toBeUndefined()
  })
})
