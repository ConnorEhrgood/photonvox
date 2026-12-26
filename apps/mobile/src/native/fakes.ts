// A pure-JS fake of every native module (PVKeystore signs with WebCrypto where the runtime has it, else with a filler of the right shape), for Jest and for screens that run without the Kotlin side. createFakeNative() returns the same
// NativeBundle as realNative() plus `fake`: hooks that play the native side's part (a server frame, an incoming call, a token) and the
// log of what the app asked. Keep it as dumb as the contract: behavior a lane needs to prove goes in that lane's tests, not here.

import { base64url, fromBase64url } from '@photonvox/calling'
import { NOT_IMPLEMENTED } from './contract'
import type {
  AudioRoute, AudioRoutes, BuildConfigValues, CellularState, Native, PVSocketEvents, RingSetting, RingState, SocketId, TelecomCall, TelecomPermissions,
} from './contract'
import { MemoryEmitter, typedEvents } from './events'
import type { NativeBundle } from './registry'

/** What a rejected native promise looks like to JS: an Error with a `code`. */
export class NativeError extends Error {
  constructor(readonly code: string, message: string) {
    super(message)
    this.name = 'NativeError'
  }
}

export interface FakeOptions {
  buildConfig?: Partial<BuildConfigValues>
  cellular?: Partial<CellularState>
  /** Numbers the fake OS calls emergency numbers, beside 911. */
  emergencyNumbers?: readonly string[]
  model?: string
  osVersion?: string
  appVersion?: string
  /** The FCM token the fake has (null: Firebase is not configured, the default). */
  pushToken?: string | null
  /** The audio routes the fake phone has (default: earpiece and speaker). */
  routes?: AudioRoutes
  /** The seed of the fake's deterministic randomBytes (default 7). */
  randomSeed?: number
}

export interface FakeSocketRecord {
  id: SocketId
  url: string
  subprotocols: string[]
  spkiPinsBase64: string[]
  headers: Record<string, string>
  state: 'connecting' | 'open' | 'closed'
  sent: string[]
}

/** The test's side of the fakes. */
export interface FakeControl {
  /** What the app asked, in order: `Module.method(args…)` as `[name, ...args]`. */
  readonly calls: Array<[string, ...unknown[]]>
  // Sockets
  readonly sockets: Map<SocketId, FakeSocketRecord>
  /** The next open() fails (an `error` and a `close` 1006, as a TLS or pin failure would). */
  failNextOpen(message?: string): void
  /** The next open() succeeds but the fake server chooses this subprotocol ('' = none). Default: the first offered. */
  serverProtocol(protocol: string): void
  serverSend(socketId: SocketId, text: string): void
  serverClose(socketId: SocketId, code: number, reason?: string): void
  // Telecom
  /** A user action in the system UI (answer, reject, hold, ...). */
  telecom<K extends keyof import('./contract').PVTelecomEvents>(event: K, payload: import('./contract').PVTelecomEvents[K]): void
  readonly telecomCalls: Map<string, { call: TelecomCall; state: 'ringing' | 'dialing' | 'active' | 'held' | 'ended'; endReason?: string }>
  readonly telecomPermissions: TelecomPermissions
  /** What getRingState answers; `stayConnected` follows the fake foreground service. */
  readonly ringState: Omit<RingState, 'stayConnected'>
  /** The settings pages the app opened, in order. */
  readonly ringSettings: RingSetting[]
  /** The local ringback tone: whether it plays now, and how many times it was started. */
  readonly ringback: { readonly on: boolean; readonly starts: number }
  /** Ends a call on Telecom's side the way the system does (a later setActive or setHeld then rejects 'no_call'). */
  telecomEnded(callId: string): void
  /** The keyguard is showing, and what the person answers when asked to unlock (default: unlocks). */
  setLocked(locked: boolean, unlocks?: boolean): void
  // Foreground
  readonly foreground: { running: boolean; title: string; text: string }
  // Push
  pushToken(token: string): void
  pushMessage(data: Record<string, string>): void
  // Device
  cellular: CellularState
  /** Every URL the app asked the browser to open, in order. */
  readonly browserUrls: string[]
  /** The next openBrowser() rejects with this code (default 'no_browser'). */
  failNextBrowser(code?: string): void
  /** The next openDialer() rejects with this code (default 'no_dialer': a tablet that has a radio and no phone app). */
  failNextDialer(code?: string): void
  // Keys
  readonly aliases: ReadonlySet<string>
  // Secure store
  readonly store: ReadonlyMap<string, string>
}

export interface FakeBundle extends NativeBundle {
  fake: FakeControl
}

const DEFAULT_CELLULAR: CellularState = { hasTelephony: true, serviceState: 'in_service', airplaneMode: false, simState: 'ready' }

interface SubtleLike {
  generateKey(alg: unknown, extractable: boolean, usages: string[]): Promise<{ publicKey: unknown; privateKey: unknown }>
  exportKey(format: string, key: unknown): Promise<ArrayBuffer>
  sign(alg: unknown, key: unknown, data: Uint8Array): Promise<ArrayBuffer>
}

function subtle(): SubtleLike | undefined {
  return (globalThis as { crypto?: { subtle?: SubtleLike } }).crypto?.subtle
}

/** A P-256 SPKI-shaped filler (the 26-byte header every P-256 SPKI starts with, then 65 bytes): right length, no real key. */
function fillerSpki(seed: number): Uint8Array {
  const header = Uint8Array.from([
    0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07,
    0x03, 0x42, 0x00, 0x04,
  ])
  const out = new Uint8Array(91)
  out.set(header)
  for (let i = header.length; i < 91; i++) out[i] = (seed * 31 + i) & 0xff
  return out
}

export function createFakeNative(options: FakeOptions = {}): FakeBundle {
  const emitter = new MemoryEmitter()
  const emit = (module: string, event: string, payload: unknown): void => emitter.emit(`${module}.${event}`, payload)
  const calls: FakeControl['calls'] = []
  const log = (...entry: [string, ...unknown[]]): void => void calls.push(entry)

  // --- keys
  const keys = new Map<string, { spki: Uint8Array; privateKey?: unknown }>()
  let keySeed = 1
  // --- sockets
  const sockets = new Map<SocketId, FakeSocketRecord>()
  let nextSocket = 1
  let failOpen: string | undefined
  let chosenProtocol: string | undefined
  // --- telecom
  const telecomCalls: FakeControl['telecomCalls'] = new Map()
  const telecomPermissions: TelecomPermissions = { microphone: 'granted', notifications: 'granted', fullScreenIntent: 'granted', phoneState: 'granted' }
  const ringState: FakeControl['ringState'] = { notifications: 'granted', channel: 'ok', fullScreenIntent: 'granted', background: 'ok', pauseIfUnused: 'off' }
  const ringSettings: RingSetting[] = []
  let routes: AudioRoutes = options.routes ?? { current: 'earpiece', available: ['earpiece', 'speaker'] }
  const foreground = { running: false, title: '', text: '' }
  const store = new Map<string, string>()
  const control: { cellular: CellularState; locked: boolean; unlockAnswer: boolean } = {
    cellular: { ...DEFAULT_CELLULAR, ...options.cellular }, locked: false, unlockAnswer: true,
  }
  const ringback = { on: false, starts: 0 }
  let pushToken = options.pushToken ?? null
  const browserUrls: string[] = []
  let failBrowser: string | undefined
  let failDialer: string | undefined
  let randomState = (options.randomSeed ?? 7) >>> 0

  const native: Native = {
    keystore: {
      async ensureKey(alias) {
        log('PVKeystore.ensureKey', alias)
        let k = keys.get(alias)
        if (k === undefined) {
          const s = subtle()
          if (s !== undefined) {
            const pair = await s.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify'])
            k = { spki: new Uint8Array(await s.exportKey('spki', pair.publicKey)), privateKey: pair.privateKey }
          } else k = { spki: fillerSpki(keySeed++) }
          keys.set(alias, k)
        }
        return { publicKeySpki: base64url(k.spki) }
      },
      async sign(alias, dataBase64Url) {
        log('PVKeystore.sign', alias)
        const k = keys.get(alias)
        if (k === undefined) throw new NativeError('no_key', `no key for ${alias}`)
        const data = fromBase64url(dataBase64Url)
        if (data === null) throw new NativeError('bad_data', 'not base64url')
        const s = subtle()
        if (s !== undefined && k.privateKey !== undefined) {
          // WebCrypto already signs in IEEE P1363 (r||s), the form the contract promises.
          return base64url(new Uint8Array(await s.sign({ name: 'ECDSA', hash: 'SHA-256' }, k.privateKey, data)))
        }
        const sig = new Uint8Array(64)
        for (let i = 0; i < 64; i++) sig[i] = (data[i % Math.max(1, data.length)] ?? 0) ^ i
        return base64url(sig)
      },
      async hasKey(alias) {
        log('PVKeystore.hasKey', alias)
        return keys.has(alias)
      },
      async deleteKey(alias) {
        log('PVKeystore.deleteKey', alias)
        keys.delete(alias)
      },
    },
    secureStore: {
      async get(key) {
        log('PVSecureStore.get', key)
        return store.get(key) ?? null
      },
      async set(key, value) {
        log('PVSecureStore.set', key)
        store.set(key, value)
      },
      async remove(key) {
        log('PVSecureStore.remove', key)
        store.delete(key)
      },
      async clear() {
        log('PVSecureStore.clear')
        store.clear()
      },
    },
    socket: {
      async open(url, subprotocols, spkiPinsBase64, headers) {
        log('PVSocket.open', url)
        const id = nextSocket++
        const rec: FakeSocketRecord = { id, url, subprotocols, spkiPinsBase64, headers, state: 'connecting', sent: [] }
        sockets.set(id, rec)
        const failure = failOpen
        const protocol = chosenProtocol ?? subprotocols[0] ?? ''
        failOpen = undefined
        chosenProtocol = undefined
        // The outcome comes after the promise resolves, like the real thing (events may also come before it: adapters.ts copes).
        queueMicrotask(() => {
          if (failure !== undefined) {
            rec.state = 'closed'
            emit('PVSocket', 'error', { socketId: id, message: failure } satisfies PVSocketEvents['error'])
            emit('PVSocket', 'close', { socketId: id, code: 1006, reason: '' } satisfies PVSocketEvents['close'])
          } else {
            rec.state = 'open'
            emit('PVSocket', 'open', { socketId: id, protocol } satisfies PVSocketEvents['open'])
          }
        })
        return id
      },
      async send(socketId, text) {
        log('PVSocket.send', socketId, text)
        const rec = sockets.get(socketId)
        if (rec === undefined || rec.state !== 'open') throw new NativeError('not_open', `socket ${socketId} is not open`)
        rec.sent.push(text)
      },
      async close(socketId, code, reason) {
        log('PVSocket.close', socketId, code, reason)
        const rec = sockets.get(socketId)
        if (rec === undefined || rec.state === 'closed') return
        rec.state = 'closed'
        queueMicrotask(() => emit('PVSocket', 'close', { socketId, code, reason } satisfies PVSocketEvents['close']))
      },
    },
    telecom: {
      async registerPhoneAccount() {
        log('PVTelecom.registerPhoneAccount')
      },
      async reportIncomingCall(call) {
        log('PVTelecom.reportIncomingCall', call.callId)
        telecomCalls.set(call.callId, { call, state: 'ringing' })
      },
      async startOutgoingCall(call) {
        log('PVTelecom.startOutgoingCall', call.callId)
        // Like the Kotlin side (CallAddress.refusesPlaceCall): digits the OS (the stubbed isEmergencyNumber, read now) or the app's own rule
        // call an emergency number are never given to Telecom; only the labels ('emergency', 'extension') are. A path that forgot the label fails here.
        const n = call.number.trim()
        if (n !== 'emergency' && n !== 'extension' && (n === '911' || n === '933' || (await native.device.isEmergencyNumber(n)))) {
          throw new NativeError('emergency_number', 'an emergency number is never placed through Telecom')
        }
        telecomCalls.set(call.callId, { call, state: 'dialing' })
      },
      async setActive(callId) {
        log('PVTelecom.setActive', callId)
        const c = telecomCalls.get(callId)
        // Like the Kotlin side: a call Telecom (or the user) already ended is 'no_call'. A call never reported is let through (tests
        // that drive the hub without Telecom's part).
        if (c?.state === 'ended') throw new NativeError('no_call', 'no such call')
        if (c !== undefined) c.state = 'active'
      },
      async setHeld(callId) {
        log('PVTelecom.setHeld', callId)
        const c = telecomCalls.get(callId)
        if (c?.state === 'ended') throw new NativeError('no_call', 'no such call')
        if (c !== undefined) c.state = 'held'
      },
      async endCall(callId, reason) {
        log('PVTelecom.endCall', callId, reason)
        const c = telecomCalls.get(callId)
        if (c !== undefined) {
          c.state = 'ended'
          c.endReason = reason
        }
      },
      async setMuted(muted) {
        log('PVTelecom.setMuted', muted)
      },
      async setAudioRoute(route: AudioRoute) {
        log('PVTelecom.setAudioRoute', route)
        if (!routes.available.includes(route)) throw new NativeError('route_unavailable', `${route} is not available`)
        routes = { ...routes, current: route }
        emit('PVTelecom', 'audioRoute', routes)
      },
      async getAudioRoutes() {
        log('PVTelecom.getAudioRoutes')
        return routes
      },
      async setRingback(on) {
        log('PVTelecom.setRingback', on)
        ringback.on = on
        if (on) ringback.starts++
      },
      async requestPermissions() {
        log('PVTelecom.requestPermissions')
        return { ...telecomPermissions }
      },
      async getRingState() {
        log('PVTelecom.getRingState')
        return { ...ringState, stayConnected: foreground.running }
      },
      async openRingSettings(what) {
        log('PVTelecom.openRingSettings', what)
        ringSettings.push(what)
      },
      async clearMissedCalls() {
        log('PVTelecom.clearMissedCalls')
      },
    },
    foreground: {
      async start(o) {
        log('PVForeground.start', o.title)
        foreground.running = true
        foreground.title = o.title
        foreground.text = o.text
      },
      async stop() {
        log('PVForeground.stop')
        foreground.running = false
      },
    },
    device: {
      async getCellularState() {
        log('PVDevice.getCellularState')
        return { ...control.cellular }
      },
      async isEmergencyNumber(number) {
        log('PVDevice.isEmergencyNumber', number)
        return number === '911' || (options.emergencyNumbers ?? []).includes(number)
      },
      async openDialer(number) {
        log('PVDevice.openDialer', number)
        if (failDialer !== undefined) {
          const code = failDialer
          failDialer = undefined
          throw new NativeError(code, 'the dialer could not be opened')
        }
      },
      async getModel() {
        return options.model ?? 'Fake Phone'
      },
      async getOsVersion() {
        return options.osVersion ?? 'Android 16 (fake)'
      },
      async getAppVersion() {
        return options.appVersion ?? '0.1.0'
      },
      async requestUnlock() {
        log('PVDevice.requestUnlock')
        return !control.locked || control.unlockAnswer
      },
      async randomBytes(count) {
        log('PVDevice.randomBytes', count)
        if (!Number.isInteger(count) || count < 16 || count > 64) throw new NativeError('invalid_count', 'count must be 16 to 64')
        // xorshift32: deterministic, different on every call, and not random in any way that matters
        const out = new Uint8Array(count)
        for (let i = 0; i < count; i++) {
          randomState ^= randomState << 13
          randomState >>>= 0
          randomState ^= randomState >>> 17
          randomState ^= randomState << 5
          randomState >>>= 0
          out[i] = randomState & 0xff
        }
        return base64url(out)
      },
      async openBrowser(url) {
        log('PVDevice.openBrowser', url)
        if (failBrowser !== undefined) {
          const code = failBrowser
          failBrowser = undefined
          throw new NativeError(code, 'the browser could not be opened')
        }
        browserUrls.push(url)
      },
    },
    push: {
      async getToken() {
        log('PVPush.getToken')
        return pushToken
      },
      async deleteToken() {
        log('PVPush.deleteToken')
        pushToken = null
      },
      async setSignedOutNotice(on) {
        log('PVPush.setSignedOutNotice', on)
      },
    },
  }

  const fake: FakeControl = {
    calls,
    sockets,
    failNextOpen: (message = 'fake_open_failed') => void (failOpen = message),
    serverProtocol: (protocol) => void (chosenProtocol = protocol),
    serverSend: (socketId, text) => emit('PVSocket', 'message', { socketId, text } satisfies PVSocketEvents['message']),
    serverClose: (socketId, code, reason = '') => {
      const rec = sockets.get(socketId)
      if (rec !== undefined) rec.state = 'closed'
      emit('PVSocket', 'close', { socketId, code, reason } satisfies PVSocketEvents['close'])
    },
    telecom: (event, payload) => emit('PVTelecom', event, payload),
    telecomCalls,
    ringback,
    telecomEnded: (callId) => {
      const c = telecomCalls.get(callId)
      if (c !== undefined) c.state = 'ended'
    },
    setLocked: (locked, unlocks = true) => {
      control.locked = locked
      control.unlockAnswer = unlocks
    },
    telecomPermissions,
    ringState,
    ringSettings,
    foreground,
    pushToken: (token) => {
      pushToken = token
      emit('PVPush', 'token', { token })
    },
    pushMessage: (data) => emit('PVPush', 'message', { data }),
    browserUrls,
    failNextBrowser: (code = 'no_browser') => void (failBrowser = code),
    failNextDialer: (code = 'no_dialer') => void (failDialer = code),
    get cellular() {
      return control.cellular
    },
    set cellular(c: CellularState) {
      control.cellular = c
    },
    get aliases() {
      return new Set(keys.keys())
    },
    store,
  }

  return {
    native,
    events: {
      PVSocket: typedEvents('PVSocket', emitter),
      PVTelecom: typedEvents('PVTelecom', emitter),
      PVPush: typedEvents('PVPush', emitter),
    },
    buildConfig: {
      apiOrigin: '',
      gatewayUrl: '',
      gatewaySpkiPins: [],
      firebaseConfigured: false,
      debug: true,
      versionName: '0.1.0',
      versionCode: 1,
      commit: '',
      oidcIssuer: '',
      oidcClientId: '',
      oidcProject: '',
      oidcRedirectHost: '',
      ...options.buildConfig,
    },
    fake,
  }
}

/** A native bundle whose every method rejects 'not_implemented', as the Kotlin stubs do (for tests of the app's behavior over the stubs). */
export function stubNative(): NativeBundle {
  const reject = (what: string) => async (): Promise<never> => {
    throw new NativeError(NOT_IMPLEMENTED, `${what} is not implemented yet`)
  }
  const base = createFakeNative()
  const stub = <T extends object>(module: string, names: readonly string[]): T =>
    Object.fromEntries(names.map((n) => [n, reject(`${module}.${n}`)])) as T
  return {
    ...base,
    native: {
      keystore: stub('PVKeystore', ['ensureKey', 'sign', 'hasKey', 'deleteKey']),
      secureStore: stub('PVSecureStore', ['get', 'set', 'remove', 'clear']),
      socket: stub('PVSocket', ['open', 'send', 'close']),
      telecom: stub('PVTelecom', [
        'registerPhoneAccount', 'reportIncomingCall', 'startOutgoingCall', 'setActive', 'setHeld', 'endCall', 'setMuted', 'setAudioRoute',
        'getAudioRoutes', 'setRingback', 'requestPermissions', 'getRingState', 'openRingSettings', 'clearMissedCalls',
      ]),
      foreground: stub('PVForeground', ['start', 'stop']),
      device: stub('PVDevice', [
        'getCellularState', 'isEmergencyNumber', 'openDialer', 'getModel', 'getOsVersion', 'getAppVersion', 'requestUnlock', 'randomBytes', 'openBrowser',
      ]),
      push: stub('PVPush', ['getToken', 'deleteToken', 'setSignedOutNotice']),
    },
  }
}
