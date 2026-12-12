// The signaling client: one device's session with its gateway (docs/A1-PLAN.md §6.1–6.3, §11.1). Transport-agnostic and DOM-free.
//
//   open (subprotocol photonvox.calling.v1) → hello → sign the connect string over the host of the STORED URL (D9) → connect → ready
//
// - Every frame in is checked by the contract's guard; every frame out is checked the same way before it is sent, so the device never sends
//   what the gateway would refuse (and close 4400 on).
// - Acks: each request waits 10 s for its ack. Incoming messages are acked with what the engine answers; a repeated id gets the same ack.
// - Keepalive: the gateway pings every 25 s; 60 s without any frame is a dead link (browsers cannot see WebSocket pings).
// - Reconnect: 1 s doubling to 30 s with jitter, reset after 30 s healthy; after going_away, its retry_after_ms. `resume` names the calls
//   the engine still holds.
// - Close codes: 4410 (or a signed_out message) → signed out: onSignedOut, the device wipes its key. 4401 → retried with backoff for 60 s,
//   then "not recognized": NEVER a wipe, because 4401 is the same for every failure and proves nothing (photonboard revocation.ts).
//   4409 → replaced by a newer session of this device (another tab): stop and leave it be.

import { signConnect } from '../device/sign'
import type { Signer } from '../device/keys'
import type { Clock } from '../media/adapter'
import { ACK_TIMEOUT_MS, Acks, RequestError, idMaker, isoMs } from './../protocol/envelope'
import type { Outgoing } from './../protocol/envelope'
import { FORMS, decodeFrame } from '../protocol/guard'
import { CLOSE, MAX_LISTED_CALLS, SUBPROTOCOL } from '../protocol/messages'
import type {
  AckBody, AckResult, Answered, Bye, CancelNotice, ErrorCode, Feature, Hello, IceConfig, LineState, Platform, Presence, Progress, Ready,
  Reoffer, Ring, SignedOut, ToDevice, TransferProgress,
} from '../protocol/messages'
import type { Socket, Transport } from './transport'

/** Opening the link and the gateway's hello, together. */
export const OPEN_TIMEOUT_MS = 10_000
/** No frame at all for this long: the link is dead. */
export const DEAD_LINK_MS = 60_000
export const BACKOFF_MIN_MS = 1_000
export const BACKOFF_MAX_MS = 30_000
/** A session up this long resets the backoff. */
export const HEALTHY_MS = 30_000
/** 4401 for this long: the gateway does not recognize this device. */
export const UNRECOGNIZED_AFTER_MS = 60_000
/** Incoming ids remembered per session, so a repeated message gets the same ack. */
export const REMEMBERED_IDS = 64

export type ClientState =
  | 'idle' // not started
  | 'connecting' // opening, or between hello and ready
  | 'ready' // a session is up
  | 'waiting' // between attempts
  | 'not_recognized' // 4401 for 60 s; start() tries again. Never a wipe
  | 'replaced' // 4409: a newer session of this device took over; start() takes it back
  | 'signed_out' // 4410 or signed_out: the device must wipe its key
  | 'stopped' // stop()

const TERMINAL: ReadonlySet<ClientState> = new Set(['not_recognized', 'replaced', 'signed_out', 'stopped'])

/** The gateway's messages about calls, which the engine answers. */
export type CallMessage = Progress | Answered | Ring | CancelNotice | Bye | Reoffer | TransferProgress

/** What the engine gives the client: the calls to resume, and the answers to call messages. */
export interface Served {
  /** The calls this device still holds, for connect.resume (the first 16). */
  resume(): string[]
  /** The ack's result for a call message, or a RequestError whose code goes in the ack. */
  message(m: CallMessage): Promise<AckResult>
}

export interface ClientEvents {
  state(s: ClientState): void
  /** A session is up (the first, or after a reconnect): ready.calls lists every call the gateway holds for this device. */
  ready(r: Ready): void
  /** The session dropped. Calls stay up on their media; the gateway keeps them 30 s for a resume. */
  down(): void
  line(l: LineState): void
  presence(p: Presence['body']): void
  /** The gateway signed this device out: wipe its key (after any emergency call ends; the engine sees to that). */
  signedOut(reason: SignedOut['body']['reason']): void
  /** A frame from the gateway that the contract's guard refused; it was dropped (and acked bad_request where it named an id). */
  protocolError(field: string, reason: string): void
}

export interface ClientOptions {
  transport: Transport
  /** The gateway URL stored at enrollment: what the device dials and whose host it signs. */
  url: string
  deviceId: string
  signer: Signer
  platform: Platform
  appVersion: string
  clock: Clock
}

/** The plain sentence an error ack carries for each code (the contract allows one sentence; it never quotes the message). */
const DETAILS: Record<ErrorCode, string> = {
  bad_request: 'The message is not in the contract\'s form.',
  unknown_call: 'This device has no such call.',
  call_gone: 'The call ended before the request.',
  not_allowed: 'The device does not allow that.',
  busy: 'The call cannot take that now.',
  too_many: 'The device has too many calls.',
  line_unavailable: 'The line is not available.',
  engine_unavailable: 'The engine is not available.',
  timeout: 'The device did not finish in time.',
  not_supported: 'The device does not support that.',
  draining: 'The device is closing.',
  internal: 'The device could not handle the message.',
}
const NOT_ACKED: ReadonlySet<string> = new Set(['ack', 'hello', 'signed_out', 'going_away'])
/** The device's messages that belong to a feature: sent only when the gateway announced it (§6.1 "Versioning"). */
const NEEDS: Partial<Record<Outgoing['type'], Feature>> = {
  reoffer: 'hold', dtmf: 'dtmf', transfer: 'transfer', park: 'park', pickup: 'park', presence_watch: 'presence', presence_unwatch: 'presence',
}

export class SignalingClient {
  private readonly o: ClientOptions
  private readonly acks: Acks
  private readonly nextId = idMaker('d')
  private readonly listeners = new Set<Partial<ClientEvents>>()
  private st: ClientState = 'idle'
  private served: Served | undefined
  /** Which attempt a socket's callbacks belong to; bumped whenever a socket is let go, so its late callbacks do nothing. */
  private gen = 0
  private socket: Socket | undefined
  private awaitingHello = false
  private session: Ready | undefined
  private features = new Set<string>()
  private ice: { config: IceConfig; at: number } | undefined
  private attempts = 0
  private unauthorizedSince: number | undefined
  private retryAfter: number | undefined
  private seen = new Map<string, Promise<AckBody>>()
  private openTimer: unknown
  private deadTimer: unknown
  private healthyTimer: unknown
  private retryTimer: unknown

  constructor(o: ClientOptions) {
    this.o = o
    this.acks = new Acks(o.clock)
  }

  get state(): ClientState {
    return this.st
  }

  /** The current session's ready (with the line as the gateway last sent it), while one is up. */
  get current(): Ready | undefined {
    return this.session
  }

  /** Whether the gateway announced a feature; a device uses a feature's messages only then. */
  has(f: Feature): boolean {
    return this.features.has(f)
  }

  /** The engine's side: one per client (undefined: none, so every call message is an unknown call). */
  serve(s: Served | undefined): void {
    this.served = s
  }

  on(l: Partial<ClientEvents>): () => void {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }

  /** Connects, and keeps connecting. Also takes the device back after `replaced` or `not_recognized`. Does nothing while already going. */
  start(): void {
    if (this.st === 'connecting' || this.st === 'ready' || this.st === 'waiting') return
    this.attempts = 0
    this.unauthorizedSince = undefined
    this.attempt()
  }

  stop(): void {
    this.halt('stopped')
  }

  /**
   * Sends a request and resolves to its ack's result. Rejects with a RequestError: the gateway's error, `timeout`, `lost` (the session
   * dropped meanwhile), `offline` (no session; nothing is queued: the call machine re-sends what a new session must hear), and without
   * sending: `not_supported` for a message of a feature the gateway did not announce, or `bad_request` when the gateway would refuse it.
   */
  request(msg: Outgoing): Promise<AckResult> {
    if (this.st !== 'ready') return Promise.reject(new RequestError('offline', 'There is no connection to the gateway.'))
    const feature = NEEDS[msg.type]
    if (feature !== undefined && !this.features.has(feature)) return Promise.reject(new RequestError('not_supported', 'The gateway did not announce that feature.'))
    return this.send(msg)
  }

  /** Whether the client has stopped for good (until start()): signed out, replaced, not recognized or stopped. */
  get halted(): boolean {
    return TERMINAL.has(this.st)
  }

  /** The ICE servers to use now: the session's while fresh, else asked for; a stale set (or none) rather than waiting when offline. */
  async iceConfig(): Promise<IceConfig | undefined> {
    const now = this.o.clock.now()
    if (this.ice !== undefined && now - this.ice.at < this.ice.config.ttl_s * 900) return this.ice.config
    if (this.st === 'ready') {
      const r = await this.send({ type: 'ice', body: {} }).catch(() => undefined)
      if (r !== undefined && 'servers' in r) this.ice = { config: r as IceConfig, at: this.o.clock.now() }
    }
    return this.ice?.config
  }

  // ---- connecting ----

  private attempt(): void {
    const gen = ++this.gen
    this.setState('connecting')
    this.openTimer = this.o.clock.setTimeout(() => this.abandon(), OPEN_TIMEOUT_MS)
    this.o.transport.open(this.o.url, SUBPROTOCOL).then(
      (socket) => {
        if (gen !== this.gen) return socket.close(1000) // stopped or timed out meanwhile
        this.socket = socket
        this.awaitingHello = true
        socket.onMessage((text) => { if (gen === this.gen) this.receive(text) })
        socket.onClose((code) => { if (gen === this.gen) this.closed(code) })
      },
      () => { if (gen === this.gen) this.abandon() },
    )
  }

  private hello(m: Hello): void {
    if (!this.awaitingHello) return // a second hello on one socket is ignored
    this.awaitingHello = false
    this.features = new Set(m.body.features)
    const gen = this.gen
    signConnect(this.o.signer, this.o.deviceId, m.body.nonce, this.o.url).then(
      (sig) => { if (gen === this.gen) this.connect(gen, sig) },
      // The key or the stored URL cannot sign: retrying cannot help, and it is no proof of revocation either.
      () => { if (gen === this.gen) this.halt('not_recognized') },
    )
  }

  private connect(gen: number, sig: string): void {
    const resume = [...new Set(this.served?.resume() ?? [])].filter((c) => FORMS.uuid.re.test(c)).slice(0, MAX_LISTED_CALLS)
    const f = this.encode('connect', { device_id: this.o.deviceId, sig, platform: this.o.platform, app_version: this.o.appVersion, resume })
    // A device id or app version out of the contract's form: the gateway could never accept this device, so retrying cannot help.
    if (f === undefined) return this.halt('not_recognized')
    // A failed connect is a close (4401, 4410…), never an ack; the close settles everything.
    const ack = this.acks.wait(f.id)
    this.write(f.text)
    ack.then((r) => { if (gen === this.gen) this.connected(r) }, () => { if (gen === this.gen) this.abandon() })
  }

  private connected(result: AckResult): void {
    if (!('session' in result)) return this.abandon()
    const r = result as Ready
    this.o.clock.clearTimeout(this.openTimer)
    this.session = r
    this.features = new Set(r.features)
    this.ice = { config: r.ice, at: this.o.clock.now() }
    this.unauthorizedSince = undefined
    this.healthyTimer = this.o.clock.setTimeout(() => { this.attempts = 0 }, HEALTHY_MS)
    this.setState('ready')
    this.emit('ready', r)
  }

  // ---- frames ----

  private receive(text: string): void {
    this.o.clock.clearTimeout(this.deadTimer)
    this.deadTimer = this.o.clock.setTimeout(() => this.abandon(), DEAD_LINK_MS)
    const g = decodeFrame(text, 'to_device')
    if (!g.ok) return this.refused(text, g.field, g.reason)
    const m: ToDevice = g.message
    switch (m.type) {
      case 'hello': return this.hello(m)
      case 'ack': return void this.acks.settle(m.body)
      case 'signed_out': return this.signOut(m.body.reason)
      case 'going_away': return void (this.retryAfter = m.body.retry_after_ms)
      case 'ping': return this.reply(m.id, () => Promise.resolve({}))
      case 'line':
        if (this.session !== undefined) this.session = { ...this.session, line: m.body }
        this.emit('line', m.body)
        return this.reply(m.id, () => Promise.resolve({}))
      case 'presence':
        this.emit('presence', m.body)
        return this.reply(m.id, () => Promise.resolve({}))
      default: {
        const served = this.served
        return this.reply(m.id, () => (served ? served.message(m) : Promise.reject(new RequestError('unknown_call', DETAILS.unknown_call))))
      }
    }
  }

  /** A frame the guard refused: dropped, reported, and acked bad_request if it named a message that is acked. */
  private refused(text: string, field: string, reason: string): void {
    this.emit('protocolError', field, reason)
    let v: unknown
    try {
      v = JSON.parse(text)
    } catch {
      return
    }
    const { id, type } = (typeof v === 'object' && v !== null ? v : {}) as { id?: unknown; type?: unknown }
    if (typeof id === 'string' && FORMS.id.re.test(id) && typeof type === 'string' && !NOT_ACKED.has(type)) {
      this.frame('ack', { ack: id, ok: false, error: { code: 'bad_request', detail: DETAILS.bad_request } })
    }
  }

  /** Acks message `id` with what `answer` gives; a repeated id gets the same ack again, without asking twice. */
  private reply(id: string, answer: () => Promise<AckResult>): void {
    let body = this.seen.get(id)
    if (body === undefined) {
      body = answer().then(
        (result): AckBody => ({ ack: id, ok: true, result }),
        (e: unknown): AckBody => {
          const code: ErrorCode = e instanceof RequestError && e.code in DETAILS ? (e.code as ErrorCode) : 'internal'
          return { ack: id, ok: false, error: { code, detail: DETAILS[code] } }
        },
      )
      this.seen.set(id, body)
      if (this.seen.size > REMEMBERED_IDS) this.seen.delete(this.seen.keys().next().value as string)
    }
    const gen = this.gen
    void body.then((b) => {
      if (gen !== this.gen) return
      // An answer the contract would refuse (an SDP too long, say) is sent as an error instead.
      if (this.frame('ack', b) === undefined) this.frame('ack', { ack: id, ok: false, error: { code: 'internal', detail: DETAILS.internal } })
    })
  }

  /** Sends a request; its ack is waited for before the frame goes out, so even a transport that answers at once is heard. */
  private send(msg: Outgoing): Promise<AckResult> {
    const f = this.encode(msg.type, msg.body)
    if (f === undefined) return Promise.reject(new RequestError('bad_request', 'The device would have sent a message the gateway refuses.'))
    const ack = this.acks.wait(f.id, ACK_TIMEOUT_MS)
    this.write(f.text)
    return ack
  }

  /** Sends one frame that needs no ack; its id, or undefined when the gateway would refuse it (then nothing is sent). */
  private frame(type: string, body: unknown): string | undefined {
    const f = this.encode(type, body)
    if (f !== undefined) this.write(f.text)
    return f?.id
  }

  /** One frame, checked by the guard as the gateway will check it; undefined when it would be refused. */
  private encode(type: string, body: unknown): { id: string; text: string } | undefined {
    const id = this.nextId()
    const text = JSON.stringify({ id, type, ts: isoMs(this.o.clock.now()), body })
    return decodeFrame(text, 'to_gateway').ok ? { id, text } : undefined
  }

  private write(text: string): void {
    this.socket?.send(text)
  }

  // ---- losing the session ----

  private closed(code: number): void {
    this.letGo()
    if (code === CLOSE.signedOut) return this.signOut('signed_out')
    if (code === CLOSE.replaced) return this.halt('replaced')
    if (code === CLOSE.unauthorized) {
      const now = this.o.clock.now()
      this.unauthorizedSince ??= now
      if (now - this.unauthorizedSince >= UNRECOGNIZED_AFTER_MS) return this.halt('not_recognized')
    }
    this.wentDown()
    this.retry()
  }

  /** Gives up on the current socket (a timeout, a dead link, a connect that went wrong) and tries again. */
  private abandon(): void {
    const s = this.socket
    this.letGo()
    s?.close(1000)
    this.wentDown()
    this.retry()
  }

  private signOut(reason: SignedOut['body']['reason']): void {
    this.halt('signed_out')
    this.emit('signedOut', reason)
  }

  /** Stops for good (until start()): no retry, and requests fail. */
  private halt(state: ClientState): void {
    this.o.clock.clearTimeout(this.retryTimer)
    const s = this.socket
    this.letGo()
    s?.close(1000)
    this.wentDown()
    this.setState(state)
  }

  /** Lets the socket go: its later callbacks do nothing, and its timers stop. */
  private letGo(): void {
    this.gen++
    this.socket = undefined
    this.awaitingHello = false
    this.seen = new Map()
    for (const t of [this.openTimer, this.deadTimer, this.healthyTimer]) this.o.clock.clearTimeout(t)
  }

  private wentDown(): void {
    this.acks.failAll('lost', 'The connection to the gateway dropped.')
    if (this.session === undefined) return
    this.session = undefined
    this.emit('down')
  }

  private retry(): void {
    const base = Math.min(BACKOFF_MAX_MS, BACKOFF_MIN_MS * 2 ** this.attempts)
    const delay = this.retryAfter ?? base / 2 + (this.o.clock.random() * base) / 2
    this.attempts = Math.min(this.attempts + 1, 16)
    this.retryAfter = undefined
    this.setState('waiting')
    this.retryTimer = this.o.clock.setTimeout(() => this.attempt(), delay)
  }

  private setState(s: ClientState): void {
    if (s === this.st) return
    this.st = s
    this.emit('state', s)
  }

  private emit<K extends keyof ClientEvents>(k: K, ...a: Parameters<ClientEvents[K]>): void {
    for (const l of [...this.listeners]) (l[k] as ((...x: Parameters<ClientEvents[K]>) => void) | undefined)?.(...a)
  }
}
