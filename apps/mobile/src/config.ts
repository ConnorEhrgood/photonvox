// The app's configuration: demo defaults from the build (Gradle properties -> BuildConfig -> PVDevice's constants), overridden on the
// phone by the developer settings screen (PVSecureStore). Nothing here is a secret: an API origin, a gateway URL and certificate pins.

import { SECURE_KEYS } from './native/contract'
import type { BuildConfigValues, PVSecureStore } from './native/contract'

export interface AppConfig {
  /** vox-api's origin, 'https://api.example' (a dev stack on a LAN address is 'http://192.168.x.y:8113', debug builds only). '' = not set. */
  apiOrigin: string
  /** The calling gateway's WSS URL. '' = not set. */
  gatewayUrl: string
  /** Base64 SHA-256 SPKI pins; empty = normal TLS unless the pairing brought a pin; [NO_PINS] = normal TLS whatever the pairing brought. */
  gatewaySpkiPins: string[]
  firebaseConfigured: boolean
  debug: boolean
  versionName: string
  versionCode: number
  /** The git commit of the build, '' when unknown. */
  commit: string
  /** PhotonID sign-in (docs/A3-SIGNIN.md). Undefined when the build has no PhotonID client: the Pair screen then offers the code only. */
  signIn?: SignInConfig
  /** Where each of the three settings came from, for the developer screen. */
  source: { apiOrigin: 'build' | 'device'; gatewayUrl: 'build' | 'device'; gatewaySpkiPins: 'build' | 'device' }
}

/** What the in-app PhotonID sign-in needs; all three are public build values. */
export interface SignInConfig {
  /** 'https://id.photonind.com' (http only in a debug build): origin only, no path. */
  issuer: string
  /** This app's PhotonID client id (digits). */
  clientId: string
  /** The PhotonVox project id (what the API checks as the audience). */
  project: string
  /** Where PhotonID hands the browser back: a verified https link that only this app can open. Undefined: the app's own scheme (oidc.ts REDIRECT_URI). */
  redirect?: string
}

/** The path of the verified link (app/src/applink/AndroidManifest.xml and the host's assetlinks.json name the same one). */
export const REDIRECT_PATH = '/android/auth/callback'

/** The sign-in settings of a build, or undefined unless all three are set and the issuer is a bare https origin (http when `debug`). */
export function signInConfig(build: Pick<BuildConfigValues, 'oidcIssuer' | 'oidcClientId' | 'oidcProject' | 'debug'> & Partial<Pick<BuildConfigValues, 'oidcRedirectHost'>>): SignInConfig | undefined {
  const issuer = (build.oidcIssuer ?? '').trim()
  const clientId = (build.oidcClientId ?? '').trim()
  const project = (build.oidcProject ?? '').trim()
  if (issuer === '' || clientId === '' || project === '') return undefined
  const scheme = build.debug ? /^https?:\/\//u : /^https:\/\//u
  if (!scheme.test(issuer) || !/^[A-Za-z0-9.:[\]-]+$/u.test(issuer.replace(/^https?:\/\//u, ''))) return undefined // origin only
  if (!/^[0-9]{10,24}$/u.test(clientId) || !/^[0-9]{10,24}$/u.test(project)) return undefined
  const host = (build.oidcRedirectHost ?? '').trim().toLowerCase()
  if (host === '') return { issuer, clientId, project }
  if (!/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/u.test(host)) return undefined // a build that asks for the verified link never falls back to the scheme anyone can claim
  return { issuer, clientId, project, redirect: `https://${host}${REDIRECT_PATH}` }
}

/** In place of a pin: this build uses the ordinary certificate check, also on a phone whose pairing kept a pin (build-release-apk.sh --no-pins). */
export const NO_PINS = 'none'

export const splitPins = (text: string): string[] =>
  text.split(',').map((p) => p.trim()).filter((p) => p !== '')

/**
 * The build's values, overridden by what the developer settings screen saved on this phone (a non-empty value wins). In a release build only the build's
 * own values count: nobody can be talked into pointing the app at another server, gateway or pin (December audit, APP-13).
 */
export async function loadConfig(build: BuildConfigValues, store: Pick<PVSecureStore, 'get'>): Promise<AppConfig> {
  const read = async (key: string): Promise<string> => {
    if (!build.debug) return ''
    try {
      return ((await store.get(key)) ?? '').trim()
    } catch {
      return '' // an unreadable store never stops the app from starting on the build's values
    }
  }
  const [api, gateway, pins] = await Promise.all([read(SECURE_KEYS.apiOrigin), read(SECURE_KEYS.gatewayUrl), read(SECURE_KEYS.gatewayPins)])
  const signIn = signInConfig(build)
  return {
    apiOrigin: api !== '' ? api : build.apiOrigin,
    gatewayUrl: gateway !== '' ? gateway : build.gatewayUrl,
    gatewaySpkiPins: pins !== '' ? splitPins(pins) : build.gatewaySpkiPins,
    firebaseConfigured: build.firebaseConfigured,
    debug: build.debug,
    versionName: build.versionName,
    versionCode: build.versionCode,
    commit: build.commit,
    ...(signIn === undefined ? {} : { signIn }),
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
