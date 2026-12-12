// @photonvox/calling/web: the browser adapters (docs/A1-PLAN.md §11.1): WebCrypto keys, IndexedDB, RTCPeerConnection, WebSocket, and the
// browser's clock. Electron (A2) reuses them. The core (@photonvox/calling) never touches the DOM; these fill its interfaces.

import type { Clock } from '../core/media/adapter'

export { VERSION } from '../core/index'
export { webCryptoKeys, webSigner } from './webcrypto'
export { DB_NAME, DB_VERSION, IdbKeyStore, STORE } from './idbKeyStore'
export { wsTransport } from './wsTransport'
export { AUDIO, MediaFailure, browserMedia } from './browserMedia'
export type { BrowserMediaOptions } from './browserMedia'

/** The browser's clock: its timers, its time and Math.random (jitter only; nothing secret is drawn from it). */
export const systemClock: Clock = {
  now: () => Date.now(),
  setTimeout: (f, ms) => globalThis.setTimeout(f, ms),
  clearTimeout: (h) => globalThis.clearTimeout(h as ReturnType<typeof globalThis.setTimeout>),
  random: () => Math.random(),
}

/** A new call id: a lower-case UUID from the browser's CSPRNG. */
export const randomUuid = (): string => globalThis.crypto.randomUUID()
