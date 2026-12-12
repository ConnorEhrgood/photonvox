import { waitFor } from '@testing-library/react'
import type { Socket } from '@photonvox/calling'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Api } from '../api/client'
import { config } from '../config'
import { OWNER } from '../test/helpers'
import { browserDeps, browserInfo, browserMicrophone, browserSupport } from './deps'
import { FAKE_ORIGIN, FAKE_URL, FakeGateway, fakeUuid } from './fakeEngine'
import { Hub } from './hub'
import { everyTab, lockName, webLocks } from './lock'
import { CADENCE, webRinger, type Timers } from './ringtone'

// The browser glue of the softphone, on stand-ins for what jsdom lacks (Web Locks, WebAudio, permissions, getUserMedia).

/** Web Locks as the browser keeps them: one holder per name; `ifAvailable` gets null when held; `steal` aborts the holder's request. */
function fakeLockManager() {
  const holders = new Map<string, { reject: (e: Error) => void; done: Promise<void> }>()
  const request = vi.fn((name: string, options: LockOptions, cb: (lock: Lock | null) => Promise<void> | void): Promise<void> => {
    const held = holders.get(name)
    if (held && options.ifAvailable) return Promise.resolve(cb(null) as void)
    return new Promise<void>((resolve, reject) => {
      if (held && options.steal) { held.reject(Object.assign(new Error('stolen'), { name: 'AbortError' })); holders.delete(name) }
      const done = Promise.resolve(cb({ name, mode: 'exclusive' } as Lock)).then(() => { holders.delete(name); resolve() })
      holders.set(name, { reject, done })
    })
  })
  return { manager: { request } as unknown as LockManager, holders }
}

describe('the tab lock', () => {
  it('one tab holds a device; another gets null; "Use here" steals it and the first tab hears it lost it', async () => {
    const { manager, holders } = fakeLockManager()
    const tab1 = webLocks(manager)
    const tab2 = webLocks(manager)
    const name = lockName('d1')
    expect(name).toBe('photonvox-calling:d1')
    const a = await tab1.acquire(name)
    expect(a).not.toBeNull()
    expect(await tab2.acquire(name)).toBeNull()
    const lost = vi.fn()
    void a!.lost.then(lost)
    const b = await tab2.acquire(name, true)
    expect(b).not.toBeNull()
    await vi.waitFor(() => expect(lost).toHaveBeenCalled())
    b!.release()
    await vi.waitFor(() => expect(holders.size).toBe(0))
  })

  it('without Web Locks every tab may run the session (the gateway’s 4409 decides)', async () => {
    expect(webLocks(undefined)).toBe(everyTab)
    const h = await everyTab.acquire('x')
    expect(h).not.toBeNull()
    h!.release()
  })
})

class FakeAudioContext {
  static made: FakeAudioContext[] = []
  state: AudioContextState = 'suspended'
  currentTime = 10
  destination = {}
  onstatechange: (() => void) | null = null
  oscillators: { frequency: { value: number }; connect: ReturnType<typeof vi.fn>; start: ReturnType<typeof vi.fn>; stop: ReturnType<typeof vi.fn> }[] = []
  gains: { gain: { value: number; setValueAtTime: ReturnType<typeof vi.fn> }; connect: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> }[] = []
  failResume = false
  constructor() { FakeAudioContext.made.push(this) }
  createGain() {
    const g = { gain: { value: 1, setValueAtTime: vi.fn() }, connect: vi.fn(), disconnect: vi.fn() }
    this.gains.push(g)
    return g
  }
  createOscillator() {
    const o = { frequency: { value: 0 }, connect: vi.fn(), start: vi.fn(), stop: vi.fn() }
    this.oscillators.push(o)
    return o
  }
  async resume() {
    if (this.failResume) throw new Error('not allowed')
    this.state = 'running'
    this.onstatechange?.()
  }
  async close() { throw new Error('closing twice') }
}

describe('the ringer', () => {
  afterEach(() => { FakeAudioContext.made = [] })
  const timers = () => {
    const every = vi.fn((_f: () => void, _ms: number) => 7 as unknown)
    const cancel = vi.fn()
    return { every, cancel, t: { every, cancel } as Timers }
  }

  it('rings 440 + 480 Hz in the North American cadence, then a call-waiting beep, then nothing', () => {
    const { every, cancel, t } = timers()
    const r = webRinger(FakeAudioContext as unknown as typeof AudioContext, t)
    r.play('ring')
    const ctx = FakeAudioContext.made[0]
    expect(ctx.oscillators.map((o) => o.frequency.value)).toEqual([440, 480])
    expect(ctx.gains[0].gain.setValueAtTime.mock.calls).toEqual([[CADENCE.ring.gain, 10], [0, 12]])
    expect(every).toHaveBeenCalledWith(expect.any(Function), 6000)
    every.mock.calls[0][0]()
    expect(ctx.gains[0].gain.setValueAtTime).toHaveBeenCalledTimes(4)
    r.play('ring')
    expect(ctx.oscillators).toHaveLength(2) // the same tone again changes nothing
    r.play('waiting')
    expect(cancel).toHaveBeenCalledWith(7)
    expect(ctx.oscillators[0].stop).toHaveBeenCalled()
    expect(ctx.oscillators[2].frequency.value).toBe(440)
    expect(every).toHaveBeenLastCalledWith(expect.any(Function), 10000)
    r.play('off')
    expect(ctx.gains[1].disconnect).toHaveBeenCalled()
    r.play('ringback')
    expect(ctx.gains[2].gain.setValueAtTime.mock.calls[0][0]).toBe(CADENCE.ringback.gain)
    r.close()
    expect(ctx.oscillators.at(-1)!.stop).toHaveBeenCalled()
  })

  it('is locked until a click resumes the audio, and says when that changes', async () => {
    const r = webRinger(FakeAudioContext as unknown as typeof AudioContext, timers().t)
    const changed = vi.fn()
    const off = r.onChange(changed)
    expect(r.locked()).toBe(true)
    r.unlock()
    await vi.waitFor(() => expect(changed).toHaveBeenCalled())
    expect(r.locked()).toBe(false)
    off()
    FakeAudioContext.made[0].failResume = true
    expect(() => r.unlock()).not.toThrow()
  })

  it('without WebAudio it plays nothing and is never locked', () => {
    const r = webRinger(undefined, timers().t)
    r.play('ring')
    r.unlock()
    expect(r.locked()).toBe(false)
    r.close()
  })

  it('uses the page’s own timers by default', () => {
    vi.useFakeTimers()
    try {
      const r = webRinger(FakeAudioContext as unknown as typeof AudioContext)
      r.play('ring')
      vi.advanceTimersByTime(6000)
      expect(FakeAudioContext.made[0].gains[0].gain.setValueAtTime).toHaveBeenCalledTimes(4)
      r.play('off')
    } finally { vi.useRealTimers() }
  })
})

function fakeNavigator(o: { state?: PermissionState; query?: 'throw' | 'reject'; gum?: 'ok' | string } = {}) {
  const listeners = new Set<() => void>()
  const status = { state: o.state ?? 'prompt', addEventListener: vi.fn((_: string, l: () => void) => listeners.add(l)), removeEventListener: vi.fn((_: string, l: () => void) => listeners.delete(l)) }
  const stop = vi.fn()
  const nav = {
    permissions: { query: vi.fn(async () => { if (o.query === 'reject') throw new Error('no'); return status }) },
    mediaDevices: { getUserMedia: vi.fn(async () => { if (o.gum && o.gum !== 'ok') throw Object.assign(new Error(o.gum), { name: o.gum }); return { getTracks: () => [{ stop }] } }) },
  }
  if (o.query === 'throw') (nav as { permissions?: unknown }).permissions = undefined
  return { nav: nav as unknown as Navigator, status, listeners, stop }
}

describe('the microphone', () => {
  it('reads the permission without asking, and says prompt when the browser cannot tell', async () => {
    expect(await browserMicrophone(fakeNavigator({ state: 'denied' }).nav).state()).toBe('denied')
    expect(await browserMicrophone(fakeNavigator({ query: 'throw' }).nav).state()).toBe('prompt')
  })

  it('asks, then lets the microphone go at once', async () => {
    const n = fakeNavigator({ gum: 'ok' })
    expect(await browserMicrophone(n.nav).ask()).toBe('granted')
    expect(n.stop).toHaveBeenCalled()
    expect(await browserMicrophone(fakeNavigator({ gum: 'NotAllowedError' }).nav).ask()).toBe('denied')
    expect(await browserMicrophone(fakeNavigator({ gum: 'SecurityError' }).nav).ask()).toBe('denied')
    expect(await browserMicrophone(fakeNavigator({ gum: 'NotFoundError' }).nav).ask()).toBe('missing')
    expect(await browserMicrophone(fakeNavigator({ gum: 'NotReadableError' }).nav).ask()).toBe('missing')
  })

  it('watches the permission change, and stops watching', async () => {
    const n = fakeNavigator({ state: 'denied' })
    const cb = vi.fn()
    const stop = browserMicrophone(n.nav).watch(cb)
    await vi.waitFor(() => expect(n.listeners.size).toBe(1))
    n.status.state = 'granted'
    for (const l of n.listeners) l()
    expect(cb).toHaveBeenCalledWith('granted')
    stop()
    expect(n.listeners.size).toBe(0)
    // stopped before the browser answered: nothing is left listening
    const m = fakeNavigator()
    browserMicrophone(m.nav).watch(cb)()
    await new Promise((r) => setTimeout(r, 0))
    expect(m.listeners.size).toBe(0)
    // a browser without the Permissions API: nothing to watch
    expect(() => browserMicrophone(fakeNavigator({ query: 'reject' }).nav).watch(cb)()).not.toThrow()
  })
})

describe('the browser', () => {
  it('can call only in a secure context with WebRTC, WebSockets, IndexedDB, WebCrypto and getUserMedia', () => {
    const full = { isSecureContext: true, RTCPeerConnection: function RTC() {}, WebSocket: function WS() {}, indexedDB: {}, crypto: { subtle: {} }, navigator: { mediaDevices: {} } }
    expect(browserSupport(full as unknown as Window)).toBe('ok')
    expect(browserSupport({ ...full, isSecureContext: false } as unknown as Window)).toBe('insecure')
    expect(browserSupport({ ...full, RTCPeerConnection: undefined } as unknown as Window)).toBe('unsupported')
    expect(browserSupport(window)).toBe('insecure') // jsdom
  })

  it('names itself for a device label and for the microphone’s help', () => {
    const cases: [string, string, string][] = [
      ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', 'chrome', 'Chrome on macOS'],
      ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0', 'edge', 'Edge on Windows'],
      ['Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0', 'firefox', 'Firefox on Linux'],
      ['Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1', 'safari', 'Safari on iOS'],
      ['Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36', 'chrome', 'Chrome on Android'],
      ['Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', 'chrome', 'Chrome on ChromeOS'],
      ['curl/8.0', 'other', 'A browser'],
    ]
    for (const [ua, browser, label] of cases) expect(browserInfo(ua)).toEqual({ browser, label })
  })

  it('the real thing is put together from the package’s browser adapters and the build’s gateways', () => {
    const d = browserDeps()
    expect(d.origins).toBe(config.gatewayOrigins)
    expect(d.support()).toBe('insecure')
    expect(d.uuid()).toMatch(/^[0-9a-f-]{36}$/)
    expect(d.ringer.locked()).toBe(false)
  })
})

// ---- the real wiring (A1-PLAN §13.7: the pages' tests inject CallingDeps; this one drives a Hub through browserDeps()) ----

/** Just enough IndexedDB for IdbKeyStore: open, its one store, get, put and delete, each in a transaction. Values are kept as given. */
function fakeIndexedDb(): IDBFactory {
  const data = new Map<unknown, unknown>()
  type Req = { result?: unknown; onsuccess?: () => void; onerror?: () => void; onupgradeneeded?: () => void }
  const answer = (r: Req, result: () => unknown): Req => {
    setTimeout(() => { r.result = result(); r.onsuccess?.() }, 0)
    return r
  }
  const db = {
    objectStoreNames: { contains: () => true },
    close: () => undefined,
    transaction: () => {
      const tx: { oncomplete?: () => void; objectStore?: unknown } = {}
      const op = (f: () => unknown): Req => {
        const r = answer({}, f)
        setTimeout(() => tx.oncomplete?.(), 0)
        return r
      }
      tx.objectStore = () => ({
        get: (k: unknown) => op(() => data.get(k)),
        put: (v: unknown, k: unknown) => op(() => { data.set(k, v); return k }),
        delete: (k: unknown) => op(() => { data.delete(k) }),
      })
      return tx
    },
  }
  return { open: () => answer({}, () => db) } as unknown as IDBFactory
}

/** The browser's WebSocket over the scripted gateway: what wsTransport opens, speaking the subprotocol it asks for. */
function bridgeWebSocket(gateway: FakeGateway) {
  return class {
    protocol: string
    onopen: (() => void) | undefined
    onmessage: ((e: { data: string }) => void) | undefined
    onclose: ((e: { code: number; reason: string }) => void) | undefined
    private socket: Socket | undefined
    constructor(url: string, protocol: string) {
      this.protocol = protocol
      void gateway.open(url).then((s) => {
        this.socket = s
        s.onMessage((data) => this.onmessage?.({ data }))
        s.onClose((code, reason) => this.onclose?.({ code, reason }))
        this.onopen?.()
      })
    }
    send(text: string): void { this.socket?.send(text) }
    close(): void { this.socket?.close(1000) }
  }
}

describe('browserDeps() runs the softphone', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    for (const k of ['isSecureContext', 'RTCPeerConnection']) delete (window as unknown as Record<string, unknown>)[k]
    for (const k of ['locks', 'mediaDevices']) delete (navigator as unknown as Record<string, unknown>)[k]
  })

  it('a device kept in IndexedDB signs with WebCrypto and connects over a WebSocket, holding its Web Lock', async () => {
    const gateway = new FakeGateway()
    const { manager, holders } = fakeLockManager()
    vi.stubGlobal('indexedDB', fakeIndexedDb())
    vi.stubGlobal('WebSocket', bridgeWebSocket(gateway))
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
    Object.defineProperty(window, 'RTCPeerConnection', { value: function RTCPeerConnection() {}, configurable: true })
    Object.defineProperty(navigator, 'locks', { value: manager, configurable: true })
    Object.defineProperty(navigator, 'mediaDevices', { value: {}, configurable: true })
    // The build's gateway list is empty under test: only that is replaced.
    const deps = { ...browserDeps(), origins: [FAKE_ORIGIN] }
    expect(deps.support()).toBe('ok')
    const id = fakeUuid(0xbee)
    await deps.store.put('t1:u-ada', { device_id: id, gateway_url: FAKE_URL, keys: await deps.keys.generate(), created_at: '2026-12-12T09:00:00.000Z' })
    const hub = new Hub(deps)
    const api = { get: async () => ({ lines: [{ phone_system_id: 'ps1', user: 'u-ada', extension: '201', name: 'Ada Park', site_id: 's1', ring: 'everywhere', state: 'ready', device_url: FAKE_URL }] }) } as unknown as Api
    hub.setTenants(api, [OWNER])
    const release = hub.retain()
    await waitFor(() => expect(hub.getSnapshot().sessions[0]?.phase).toBe('available'))
    const connect = gateway.received.find((m) => m.type === 'connect')?.body as { device_id: string; sig: string; platform: string }
    expect(connect).toMatchObject({ device_id: id, platform: 'browser' })
    expect(connect.sig).toMatch(/^[A-Za-z0-9_-]{86}$/) // a P1363 signature from the stored, non-extractable key
    expect(holders.has(lockName(id))).toBe(true)
    expect(gateway.refused).toEqual([])
    release()
    await waitFor(() => expect(gateway.connected).toBe(false))
    await waitFor(() => expect(holders.has(lockName(id))).toBe(false))
  })
})
