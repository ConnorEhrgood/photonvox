// What the browser softphone needs from the browser (docs/A1-PLAN.md §13.2), as one injected object: tests and the development-only fake
// (fakeEngine.ts) replace all of it, and browserDeps() fills it with @photonvox/calling/web's adapters. Nothing here holds calls: that is
// hub.ts.

import type { Clock, KeyMaker, KeyStore, MediaAdapter, Permission, Transport } from '@photonvox/calling'
import { IdbKeyStore, browserMedia, randomUuid, systemClock, webCryptoKeys, wsTransport } from '@photonvox/calling/web'
import { config } from '../config'
import { webLocks, type TabLock } from './lock'
import { webRinger, type Ringer } from './ringtone'

/** What asking for the microphone found: allowed, refused, or no microphone that could be used (missing, or busy in another app). */
export type Asked = 'granted' | 'denied' | 'missing'

export interface Microphone {
  /** The permission as the browser reports it, without asking. A browser that cannot tell says `prompt`. */
  state(): Promise<Permission>
  /** Asks (the browser's prompt), then lets the microphone go at once: only the permission is wanted here. */
  ask(): Promise<Asked>
  /** Calls back when the permission changes (the person allowed it in the browser's settings). */
  watch(cb: (p: Permission) => void): () => void
}

/** Whether this browser can make calls: a secure context (getUserMedia needs one) with WebRTC, WebSockets, IndexedDB and WebCrypto. */
export type Support = 'ok' | 'insecure' | 'unsupported'

/** The browser and system, for a device's label ("Chrome on macOS") and for the microphone instructions. */
export interface BrowserInfo {
  browser: 'chrome' | 'edge' | 'firefox' | 'safari' | 'other'
  label: string
}

export interface CallingDeps {
  keys: KeyMaker<unknown>
  store: KeyStore<unknown>
  transport: Transport
  media: MediaAdapter
  clock: Clock
  uuid: () => string
  locks: TabLock
  ringer: Ringer
  microphone: Microphone
  support: () => Support
  browser: BrowserInfo
  /** The gateway origins this build's Content-Security-Policy allows (config.gatewayOrigins). */
  origins: readonly string[]
}

export function browserMicrophone(nav: Navigator = globalThis.navigator): Microphone {
  // async: a browser without the Permissions API throws here, and that must be a rejection, not an exception.
  const query = async (): Promise<PermissionStatus> => nav.permissions.query({ name: 'microphone' as PermissionName })
  return {
    state: async () => {
      try { return (await query()).state } catch { return 'prompt' }
    },
    ask: async () => {
      try {
        const stream = await nav.mediaDevices.getUserMedia({ audio: true, video: false })
        for (const t of stream.getTracks()) t.stop()
        return 'granted'
      } catch (e) {
        const name = (e as { name?: unknown } | null)?.name
        return name === 'NotAllowedError' || name === 'SecurityError' ? 'denied' : 'missing'
      }
    },
    watch: (cb) => {
      let status: PermissionStatus | undefined
      let stopped = false
      const changed = (): void => cb((status as PermissionStatus).state)
      query().then((s) => {
        if (stopped) return
        status = s
        s.addEventListener('change', changed)
      }, () => undefined)
      return () => {
        stopped = true
        status?.removeEventListener('change', changed)
      }
    },
  }
}

export function browserSupport(w: Window = globalThis.window): Support {
  if (!w.isSecureContext) return 'insecure'
  const g = w as unknown as Record<string, unknown>
  const has = typeof g.RTCPeerConnection === 'function' && typeof g.WebSocket === 'function' && w.indexedDB !== undefined
    && w.crypto?.subtle !== undefined && w.navigator.mediaDevices !== undefined
  return has ? 'ok' : 'unsupported'
}

/** The browser and system from the user agent: only for a label people read and for which settings to describe, never for a decision. */
export function browserInfo(ua: string): BrowserInfo {
  const browser: BrowserInfo['browser'] = /Edg\//.test(ua) ? 'edge' : /Firefox\//.test(ua) ? 'firefox' : /Chrome\/|CriOS\//.test(ua) ? 'chrome'
    : /Safari\//.test(ua) ? 'safari' : 'other'
  const system = /iPhone|iPad/.test(ua) ? 'iOS' : /Android/.test(ua) ? 'Android' : /CrOS/.test(ua) ? 'ChromeOS' : /Mac OS X|Macintosh/.test(ua) ? 'macOS'
    : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : ''
  const name = { chrome: 'Chrome', edge: 'Edge', firefox: 'Firefox', safari: 'Safari', other: 'A browser' }[browser]
  return { browser, label: system ? `${name} on ${system}` : name }
}

/** The real thing: the package's browser adapters, Web Locks, WebAudio and the page's microphone permission. */
export function browserDeps(): CallingDeps {
  return {
    keys: webCryptoKeys() as KeyMaker<unknown>,
    store: new IdbKeyStore() as KeyStore<unknown>,
    transport: wsTransport(),
    media: browserMedia(),
    clock: systemClock,
    uuid: randomUuid,
    locks: webLocks(),
    ringer: webRinger(),
    microphone: browserMicrophone(),
    support: () => browserSupport(),
    browser: browserInfo(globalThis.navigator.userAgent),
    origins: config.gatewayOrigins,
  }
}
