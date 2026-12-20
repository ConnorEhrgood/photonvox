// The app's configuration: demo defaults from the build (Gradle properties -> BuildConfig -> PVDevice's constants), overridden on the
// phone by the developer settings screen (PVSecureStore). Nothing here is a secret: an API origin, a gateway URL and certificate pins.

import { SECURE_KEYS } from './native/contract'
import type { BuildConfigValues, PVSecureStore } from './native/contract'

export interface AppConfig {
  /** vox-api's origin, 'https://api.example' (a dev stack on a LAN address is 'http://192.168.x.y:8113', debug builds only). '' = not set. */
  apiOrigin: string
  /** The calling gateway's WSS URL. '' = not set. */
  gatewayUrl: string
  /** Base64 SHA-256 SPKI pins; empty = normal TLS. */
  gatewaySpkiPins: string[]
  firebaseConfigured: boolean
  debug: boolean
  versionName: string
  versionCode: number
  /** Where each of the three settings came from, for the developer screen. */
  source: { apiOrigin: 'build' | 'device'; gatewayUrl: 'build' | 'device'; gatewaySpkiPins: 'build' | 'device' }
}

export const splitPins = (text: string): string[] =>
  text.split(',').map((p) => p.trim()).filter((p) => p !== '')

/** The build's values, overridden by what the developer settings screen saved on this phone (a non-empty value wins). */
export async function loadConfig(build: BuildConfigValues, store: Pick<PVSecureStore, 'get'>): Promise<AppConfig> {
  const read = async (key: string): Promise<string> => {
    try {
      return ((await store.get(key)) ?? '').trim()
    } catch {
      return '' // an unreadable store never stops the app from starting on the build's values
    }
  }
  const [api, gateway, pins] = await Promise.all([read(SECURE_KEYS.apiOrigin), read(SECURE_KEYS.gatewayUrl), read(SECURE_KEYS.gatewayPins)])
  return {
    apiOrigin: api !== '' ? api : build.apiOrigin,
    gatewayUrl: gateway !== '' ? gateway : build.gatewayUrl,
    gatewaySpkiPins: pins !== '' ? splitPins(pins) : build.gatewaySpkiPins,
    firebaseConfigured: build.firebaseConfigured,
    debug: build.debug,
    versionName: build.versionName,
    versionCode: build.versionCode,
    source: {
      apiOrigin: api !== '' ? 'device' : 'build',
      gatewayUrl: gateway !== '' ? 'device' : 'build',
      gatewaySpkiPins: pins !== '' ? 'device' : 'build',
    },
  }
}

export interface Overrides {
  apiOrigin: string
  gatewayUrl: string
  /** Comma-separated. */
  gatewaySpkiPins: string
}

/** Saves the developer settings; an empty value removes that override (the build's value applies again). */
export async function saveOverrides(store: Pick<PVSecureStore, 'set' | 'remove'>, o: Overrides): Promise<void> {
  const put = async (key: string, value: string): Promise<void> => {
    const v = value.trim()
    if (v === '') await store.remove(key)
    else await store.set(key, v)
  }
  await put(SECURE_KEYS.apiOrigin, o.apiOrigin)
  await put(SECURE_KEYS.gatewayUrl, o.gatewayUrl)
  await put(SECURE_KEYS.gatewayPins, o.gatewaySpkiPins)
}
