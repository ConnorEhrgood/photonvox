// A scripted gateway, with fake peers, keys, key store, tab locks, ringer and microphone, for the browser softphone's tests and screenshots
// (docs/A1-PLAN.md §13.2), never for a real call. The pages run the REAL SignalingClient and CallingEngine of @photonvox/calling against
// it: only the network, WebRTC, WebCrypto, IndexedDB, Web Locks and WebAudio are fake. Development builds load it only with
// VITE_FAKE_CALLING (CallingProvider, the DevTokenSource precedent); a production build leaves it out entirely, and scripts/smoke-stack.sh
// greps the built image for FAKE_MARK to prove it.

import { decodeFrame, isoMs } from '@photonvox/calling'
import type {
  AckResult, DeviceRecord, IceConfig, KeyMaker, KeyStore, LineState, MediaAdapter, OfferOptions, ParkedCall, Peer, PeerFactory, PeerState, Permission,
  PresenceSnapshot, PresenceState, Signer, Socket, Tone, ToGateway, Transport,
} from '@photonvox/calling'
import { systemClock } from '@photonvox/calling/web'
import { config } from '../config'
import type { Asked, CallingDeps, Microphone, Support } from './deps'
import type { Held, TabLock } from './lock'
import type { Ringer } from './ringtone'

/** In every fake session and key, so a bundle that carries this module can be found (scripts/smoke-stack.sh). */
export const FAKE_MARK = 'photonvox-fake-calling'
export const FAKE_ORIGIN = 'wss://gateway.fake.test:8443'
export const FAKE_URL = `${FAKE_ORIGIN}/v1/device`
export const FAKE_SDP = 'v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=rtpmap:111 opus/48000/2\r\n'
const ICE: IceConfig = { servers: [], ttl_s: 14400 }
const NONCE = 'A'.repeat(43)
const later = (f: () => void): void => void globalThis.setTimeout(f, 0)

/** A lower-case UUID from a counter: tests can name the calls the fake makes. */
export const fakeUuid = (n: number): string => `00000000-0000-4000-8000-${n.toString(16).padStart(12, '0')}`

class FakeSocket implements Socket {
  open = true
  private readonly gateway: FakeGateway
  private message: ((text: string) => void) | undefined
  private closed: ((code: number, reason: string) => void) | undefined
  private readonly early: string[] = []
  private readonly pinger: ReturnType<typeof setInterval>

  constructor(gateway: FakeGateway) {
    this.gateway = gateway
    // As the real gateway does, so a page left open in development never sees a dead link (60 s without a frame).
    this.pinger = globalThis.setInterval(() => gateway.ping(), 25_000)
  }

  send(text: string): void {
    if (this.open) this.gateway.handle(this, text)
  }

  /** The device closes: its client has already let the socket go, so nothing is said back. */
  close(): void {
    this.shut()
  }

  onMessage(cb: (text: string) => void): void {
    this.message = cb
    for (const t of this.early.splice(0)) cb(t)
  }

  onClose(cb: (code: number, reason: string) => void): void {
    this.closed = cb
  }

  deliver(text: string): void {
    if (!this.open) return
    if (this.message === undefined) this.early.push(text)
    else this.message(text)
  }

  /** The gateway closes with `code`. */
  end(code: number): void {
    if (!this.open) return
    this.shut()
    this.closed?.(code, '')
  }

  private shut(): void {
    this.open = false
    globalThis.clearInterval(this.pinger)
  }
}

export interface FakeGatewayOptions {
  line?: Partial<LineState>
  features?: string[]
  /** Outgoing calls are answered at once (the default); otherwise they ring until answer(). */
  answers?: boolean
  /** What presence_watch answers (P11): colleagues' states and the parked calls. Default: none of either. */
  presence?: PresenceSnapshot
}

/**
 * The gateway's side of contract/calling/v1, scripted: hello, a ready for every connect (or the close code in `refuse`), an ack for every
 * request, and the follow-ups a real gateway sends (an outgoing call rings and is answered, a transfer or park ends the call). Tests drive
 * the rest: ring(), cancel(), bye(), signOut(), replace(), drop(), sendLine().
 */
export class FakeGateway implements Transport {
  features: string[]
  line: LineState
  answers: boolean
  /** The close code a connect gets instead of ready: 4401 (not recognized) or 4410 (signed out). */
  refuse: number | undefined
  /** The slot a park answers with. */
  slot = '5901'
  /**
   * What a transfer comes to. The gateway acks a transfer with its result, after its progress and any bye (P6b): `done`, the call ends as
   * transferred; `refused`, FreeSWITCH refused it (403) and the call stays; `gone`, it failed and FreeSWITCH had hung up the call (the bye
   * comes first, then `call_gone`).
   */
  transferResult: 'done' | 'refused' | 'gone' = 'done'
  /** What presence_watch answers (P11); presenceChange() changes it and tells a device that watches. */
  presence: PresenceSnapshot
  /** presence_watch is refused engine_unavailable (the gateway's engine could not say). */
  presenceDown = false
  /** A device watches presence now (presence_watch acked, no presence_unwatch since). */
  watching = false
  /** That watch asked to be told when the states go stale (presence_watch {stale: true}, feature presence_stale, P6c). */
  watchingStale = false
  /** Runs after each ready, as a screenshot's scenario needs. */
  onReady: (() => void) | undefined
  /** Every frame the device sent, decoded; and any it sent that the contract refuses (a test asserts there are none). */
  readonly received: ToGateway[] = []
  readonly refused: string[] = []
  readonly urls: string[] = []
  private socket: FakeSocket | undefined
  private n = 0
  private calls = 0

  constructor(o: FakeGatewayOptions = {}) {
    this.features = o.features ?? ['hold', 'dtmf', 'transfer', 'park', 'presence', 'presence_stale', 'parked_party']
    this.line = { user: 'u-ada', extension: '201', name: 'Ada Park', ring: 'everywhere', state: 'ready', ...o.line } as LineState
    this.answers = o.answers ?? true
    this.presence = o.presence ?? { states: [], parked: [] }
  }

  /** A device's session is up on the open socket. */
  get connected(): boolean {
    return this.socket?.open === true && this.received.some((m) => m.type === 'connect')
  }

  open(url: string): Promise<Socket> {
    this.urls.push(url)
    this.watching = false // a watch ends with its session
    const s = new FakeSocket(this)
    this.socket = s
    this.to('hello', { protocol: 1, nonce: NONCE, server_time: isoMs(Date.now()), expires_in_s: 30, features: this.features })
    return Promise.resolve(s)
  }

  // ---- what the device sends ----

  handle(s: FakeSocket, text: string): void {
    const g = decodeFrame(text, 'to_gateway')
    if (!g.ok) {
      this.refused.push(`${g.field}: ${g.reason}`)
      return
    }
    const m = g.message
    this.received.push(m)
    if (m.type === 'ack') return
    const ack = (result: AckResult): void => this.to('ack', { ack: m.id, ok: true, result }, s)
    switch (m.type) {
      case 'connect': {
        const code = this.refuse
        if (code !== undefined) return later(() => s.end(code))
        ack({ session: FAKE_MARK, line: this.line, features: this.features, limits: { calls: 3, message_bytes: 65536 }, ice: ICE, calls: [] })
        return later(() => this.onReady?.())
      }
      case 'ice': return ack(ICE)
      case 'call': case 'pickup':
        ack({})
        this.to('progress', { call_id: m.body.call_id, state: 'ringing' }, s)
        if (this.answers) this.to('answered', { call_id: m.body.call_id, sdp: FAKE_SDP }, s)
        return
      case 'reoffer': return ack({ sdp: FAKE_SDP })
      case 'transfer': {
        const id = m.body.call_id
        if (this.transferResult !== 'done') {
          const gone = this.transferResult === 'gone'
          this.to('transfer_progress', { call_id: id, status: 'failed', sip_status: 403 }, s)
          if (gone) this.to('bye', { call_id: id, reason: 'remote_hung_up', sip_status: 403 }, s)
          const error = gone ? { code: 'call_gone', detail: 'The transfer failed, and the call has ended.' } : { code: 'not_allowed', detail: 'FreeSWITCH refused the transfer.' }
          return this.to('ack', { ack: m.id, ok: false, error: { ...error, sip_status: 403 } }, s)
        }
        this.to('transfer_progress', { call_id: id, status: 'done' }, s)
        this.to('bye', { call_id: id, reason: 'transferred' }, s)
        if ('replaces' in m.body) this.to('bye', { call_id: m.body.replaces, reason: 'transferred' }, s)
        return ack({})
      }
      case 'park':
        ack({ slot: this.slot })
        return this.to('bye', { call_id: m.body.call_id, reason: 'transferred' }, s)
      case 'presence_watch':
        if (this.presenceDown) return this.to('ack', { ack: m.id, ok: false, error: { code: 'engine_unavailable', detail: 'Colleagues\' status is not available right now.', retry_after_ms: 2000 } }, s)
        this.watching = true
        this.watchingStale = m.body.stale === true
        return ack(this.presence)
      case 'presence_unwatch':
        this.watching = false
        return ack({})
      default: return ack({}) // answer, decline, cancel, bye, dtmf
    }
  }

  // ---- what a test makes the gateway do ----

  /** An incoming call; its id. */
  ring(from: { number: string; name?: string } = { number: '+17245550199', name: 'Dana Whitfield' }): string {
    const id = fakeUuid(0xca11 + this.calls++)
    this.to('ring', { call_id: id, from, sdp: FAKE_SDP, ice: ICE })
    return id
  }

  /** The far end answers an outgoing call (with `answers: false`). */
  answer(callId: string): void {
    this.to('answered', { call_id: callId, sdp: FAKE_SDP })
  }

  cancel(callId: string, reason: 'answered_elsewhere' | 'caller_gone' | 'timeout' = 'caller_gone'): void {
    this.to('cancel', { call_id: callId, reason })
  }

  bye(callId: string, reason?: 'remote_hung_up' | 'failed' | 'shutdown'): void {
    this.to('bye', reason === undefined ? { call_id: callId } : { call_id: callId, reason })
  }

  /** Colleagues' states change (and the parked calls, when given): kept for the next watch, and sent to a device that watches now. */
  presenceChange(changes: PresenceState[], parked?: ParkedCall[]): void {
    const states = new Map(this.presence.states.map((x) => [x.extension, x]))
    for (const c of changes) states.set(c.extension, c)
    this.presence = { states: [...states.values()], parked: parked ?? this.presence.parked }
    if (this.watching) this.to('presence', parked === undefined ? { changes } : { changes, parked })
  }

  /**
   * The gateway can no longer read the states (stale: true; vox-agent's live has failed for 30 s), or can again (false, with the changes
   * since): told only to a watch that asked, as the gateway does (P6c).
   */
  presenceStale(stale: boolean, changes: PresenceState[] = []): void {
    const states = new Map(this.presence.states.map((x) => [x.extension, x]))
    for (const c of changes) states.set(c.extension, c)
    this.presence = { states: [...states.values()], parked: this.presence.parked }
    if (this.watching && this.watchingStale) this.to('presence', { changes, stale })
    else if (this.watching && changes.length > 0) this.to('presence', { changes })
  }

  sendLine(line: LineState): void {
    this.line = line
    this.to('line', line)
  }

  ping(): void {
    this.to('ping', {})
  }

  /** Signed out by an admin or the person elsewhere: `signed_out`, then close 4410. */
  signOut(): void {
    const s = this.socket
    this.to('signed_out', { reason: 'signed_out' })
    later(() => s?.end(4410))
  }

  /** Another tab's session of this device replaced this one (4409). */
  replace(): void {
    const s = this.socket
    later(() => s?.end(4409))
  }

  /** The network dropped. */
  drop(): void {
    const s = this.socket
    later(() => s?.end(1006))
  }

  /** Sends a frame after what is already on its way, as a network would. */
  private to(type: string, body: unknown, s: FakeSocket | undefined = this.socket): void {
    const text = JSON.stringify({ id: `g${(this.n++).toString(36)}`, type, ts: isoMs(Date.now()), body })
    later(() => s?.deliver(text))
  }
}

// ---- media ----

class FakePeer implements Peer {
  muted = false
  direction = 'sendrecv'
  readonly digits: string[] = []
  closed = false
  private receiveOnly = false
  private state: ((s: PeerState) => void) | undefined
  private readonly microphone: FakeMicrophone

  constructor(microphone: FakeMicrophone) {
    this.microphone = microphone
  }

  async createOffer(o?: OfferOptions): Promise<string> {
    if (o?.microphone === false) this.receiveOnly = true
    this.needMicrophone()
    return FAKE_SDP
  }

  async createAnswer(): Promise<string> {
    this.needMicrophone()
    this.connect()
    return FAKE_SDP
  }

  async setRemote(type: 'offer' | 'pranswer' | 'answer'): Promise<void> {
    if (type === 'answer') this.connect()
  }

  async gathered(): Promise<string> {
    return FAKE_SDP
  }

  setDirection(d: string): void {
    this.direction = d
  }

  setMuted(m: boolean): void {
    this.muted = m
  }

  insertDTMF(digits: string): boolean {
    this.digits.push(digits)
    return true
  }

  onState(cb: (s: PeerState) => void): void {
    this.state = cb
  }

  async candidateTypes(): Promise<string> {
    return 'host=1 srflx=0 relay=0'
  }

  close(): void {
    this.closed = true
  }

  /** Fails as browserMedia does when the microphone is refused (the engine reads `what`). */
  private needMicrophone(): void {
    if (!this.receiveOnly && this.microphone.permission === 'denied') throw Object.assign(new Error('NotAllowedError'), { what: 'microphone' })
  }

  private connect(): void {
    later(() => { if (!this.closed) this.state?.('connected') })
  }
}

export class FakeMedia implements MediaAdapter {
  readonly made: FakePeer[] = []
  readonly peers: PeerFactory
  private readonly mic: FakeMicrophone

  constructor(mic: FakeMicrophone) {
    this.mic = mic
    this.peers = { create: () => { const p = new FakePeer(this.mic); this.made.push(p); return p } }
  }

  microphone = async (): Promise<Permission> => this.mic.permission
}

export class FakeMicrophone implements Microphone {
  permission: Permission = 'granted'
  /** What asking finds. */
  answer: Asked = 'granted'
  private readonly listeners = new Set<(p: Permission) => void>()

  async state(): Promise<Permission> {
    return this.permission
  }

  async ask(): Promise<Asked> {
    if (this.answer !== 'missing') this.set(this.answer)
    return this.answer
  }

  watch(cb: (p: Permission) => void): () => void {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  /** The person changed the permission in the browser's settings. */
  set(p: Permission): void {
    this.permission = p
    for (const l of [...this.listeners]) l(p)
  }
}

// ---- keys, the key store, tabs and sound ----

const SPKI_PREFIX = [0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07, 0x03, 0x42, 0x00, 0x04]

/** Keys that are strings: a P-256-shaped public key and a signature of ones. Nothing verifies them but the fake gateway, which does not. */
export function fakeKeys(): KeyMaker<unknown> {
  let n = 0
  return {
    generate: async () => `${FAKE_MARK}-key-${n++}`,
    signer: async (keys): Promise<Signer> => {
      if (typeof keys !== 'string' || !keys.startsWith(FAKE_MARK)) throw new Error('not a fake key')
      const spki = new Uint8Array(91)
      spki.set(SPKI_PREFIX)
      spki.fill(keys.length, SPKI_PREFIX.length)
      return { publicKeySpki: () => spki, sign: async () => new Uint8Array(64).fill(1) }
    },
  }
}

export class FakeStore implements KeyStore<unknown> {
  readonly records = new Map<string, DeviceRecord<unknown>>()
  /** Every request fails with this (a VersionError after another tab's upgrade). */
  fail: Error | undefined

  async get(slot: string): Promise<DeviceRecord<unknown> | undefined> {
    this.check()
    return this.records.get(slot)
  }

  async put(slot: string, record: DeviceRecord<unknown>): Promise<void> {
    this.check()
    this.records.set(slot, record)
  }

  async remove(slot: string): Promise<void> {
    this.check()
    this.records.delete(slot)
  }

  private check(): void {
    if (this.fail !== undefined) throw this.fail
  }
}

/**
 * Web Locks as the browser's tabs see them: `elsewhere` holds a name for a tab that is not under test, steal() takes one from the tab
 * holding it. Hubs that share one FakeLocks are tabs of one browser: a lock one holds is not available to another, as with `ifAvailable`.
 */
export class FakeLocks implements TabLock {
  readonly elsewhere = new Set<string>()
  private readonly held = new Map<string, () => void>()

  async acquire(name: string, steal = false): Promise<Held | null> {
    if ((this.elsewhere.has(name) || this.held.has(name)) && !steal) return null
    this.elsewhere.delete(name)
    this.held.get(name)?.() // a tab holding it now loses it
    let lose!: () => void
    const lost = new Promise<void>((r) => { lose = r })
    this.held.set(name, lose)
    return { release: () => { if (this.held.get(name) === lose) this.held.delete(name) }, lost }
  }

  holds(name: string): boolean {
    return this.held.has(name)
  }

  /** Another tab takes the lock ("Use here" there). */
  steal(name: string): void {
    this.elsewhere.add(name)
    this.held.get(name)?.()
    this.held.delete(name)
  }
}

export class FakeRinger implements Ringer {
  tone: Tone = 'off'
  isLocked = false
  unlocks = 0
  private readonly listeners = new Set<() => void>()

  play(t: Tone): void {
    this.tone = t
  }

  unlock(): void {
    this.unlocks++
    this.setLocked(false)
  }

  locked(): boolean {
    return this.isLocked
  }

  onChange(cb: () => void): () => void {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  close(): void {
    this.tone = 'off'
  }

  setLocked(v: boolean): void {
    if (v === this.isLocked) return
    this.isLocked = v
    for (const l of [...this.listeners]) l()
  }
}

export interface FakeCalling {
  deps: CallingDeps
  gateway: FakeGateway
  store: FakeStore
  locks: FakeLocks
  ringer: FakeRinger
  microphone: FakeMicrophone
  media: FakeMedia
  /** Puts an enrolled device for a line in the store, as an earlier setup in this browser would have. */
  enrolled(tenantId: string, user: string, deviceId?: string, url?: string): DeviceRecord<unknown>
}

export interface FakeOptions {
  gateway?: FakeGatewayOptions
  origins?: string[]
  support?: Support
}

export function fakeCalling(o: FakeOptions = {}): FakeCalling {
  const gateway = new FakeGateway(o.gateway)
  const store = new FakeStore()
  const locks = new FakeLocks()
  const ringer = new FakeRinger()
  const microphone = new FakeMicrophone()
  const media = new FakeMedia(microphone)
  let ids = 0
  const deps: CallingDeps = {
    keys: fakeKeys(), store, transport: gateway, media, clock: systemClock, uuid: () => fakeUuid(++ids), locks, ringer, microphone,
    support: () => o.support ?? 'ok', browser: { browser: 'chrome', label: 'Chrome on macOS' }, origins: o.origins ?? [FAKE_ORIGIN],
  }
  return {
    deps, gateway, store, locks, ringer, microphone, media,
    enrolled: (tenantId, user, deviceId = fakeUuid(0xd0d0), url = FAKE_URL) => {
      const record = { device_id: deviceId, gateway_url: url, keys: `${FAKE_MARK}-key-stored`, created_at: '2026-12-12T09:00:00.000Z' }
      store.records.set(`${tenantId}:${user}`, record)
      return record
    },
  }
}

/** A screenshot's or a developer's scenario, read from sessionStorage `pv-fake-calling` (web/scripts/screenshots.mjs writes it). */
export interface Scenario {
  /** [organization id, user key, device id] of devices already set up in this browser. */
  enrolled?: [string, string, string][]
  microphone?: Permission
  /** A call rings in once the session is up; `missed`: the caller gives up again. */
  ring?: { number: string; name?: string; missed?: boolean }
  soundLocked?: boolean
  /** What presence_watch answers (P11): [extension, state, minutes since] and [slot, minutes since]; `stale`: once watched, the gateway
   * says the states are the last known (P6c). */
  presence?: { states: [string, PresenceState['state'], number][]; parked?: [string, number][]; stale?: boolean }
}

/** VITE_FAKE_CALLING in development: the fake, set up as the scenario says, against the build's own gateway list. */
export function devFake(raw: string | null = globalThis.sessionStorage?.getItem('pv-fake-calling') ?? null): CallingDeps {
  let sc: Scenario = {}
  try { sc = raw ? (JSON.parse(raw) as Scenario) : {} } catch { /* no scenario */ }
  const f = fakeCalling({ origins: config.gatewayOrigins })
  for (const [tenant, user, device] of sc.enrolled ?? []) f.enrolled(tenant, user, device)
  const ago = (min: number): string => isoMs(Date.now() - min * 60_000)
  if (sc.presence) {
    f.gateway.presence = {
      states: sc.presence.states.map(([extension, state, min]) => ({ extension, state, since: ago(min) })),
      parked: (sc.presence.parked ?? []).map(([slot, min]) => ({ slot, since: ago(min) })),
    }
  }
  if (sc.presence?.stale) { // once a page watches: told the states went stale
    const gw = f.gateway
    const check = (): void => { if (gw.watching) gw.presenceStale(true); else globalThis.setTimeout(check, 200) }
    check()
  }
  if (sc.microphone) f.microphone.permission = sc.microphone
  f.ringer.isLocked = sc.soundLocked === true
  const ring = sc.ring
  if (ring) {
    f.gateway.onReady = () => {
      f.gateway.onReady = undefined // once, not again after a reconnect
      const id = f.gateway.ring({ number: ring.number, ...(ring.name ? { name: ring.name } : {}) })
      if (ring.missed) later(() => f.gateway.cancel(id, 'caller_gone'))
    }
  }
  return f.deps
}
