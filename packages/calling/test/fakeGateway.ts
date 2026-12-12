// A scripted vox-gateway on a FakeTransport (docs/A1-PLAN.md §11.1 test fakes): it says hello with the contract vector's nonce, checks every
// device frame with the contract's guard (a refused frame is recorded, and fails the tests that look), answers connect with a ready (or a
// close), acks requests as the test scripts, and sends the gateway's own messages.
import { idMaker, isoMs } from '../src/core/protocol/envelope'
import type { Outgoing } from '../src/core/protocol/envelope'
import { decodeFrame } from '../src/core/protocol/guard'
import type { AckBody, AckResult, Connect, ErrorCode, LineState, Ready, ToDevice, ToGateway } from '../src/core/protocol/messages'
import type { FakeClock } from './fakeClock'
import type { FakeSocket, FakeTransport } from './fakeTransport'
import { vectors } from './vectors'

/** The contract vector's connect: this device, this nonce, signed over this URL's host, gives the vector's signature. */
export const VECTOR = (() => {
  const c = vectors().signatures[0] as unknown as { fields: { device_id: string; nonce: string; host: string }; sig: string }
  return { deviceId: c.fields.device_id, nonce: c.fields.nonce, url: `wss://${c.fields.host}/v1/device`, sig: c.sig }
})()

export const LINE: LineState = { user: 'u-ada', extension: '201', name: 'Ada Park', ring: 'everywhere', state: 'ready' }
export const ICE = { servers: [{ urls: ['stun:10.10.0.60:3478'] }, { urls: ['turn:10.10.0.60:3478?transport=udp'], username: '1765900000:0a1b2c3d', credential: 'Y3JlZGVudGlhbA==' }], ttl_s: 14400 }

type Answer = AckResult | { error: ErrorCode; sip_status?: number; retry_after_ms?: number } | 'none'

export interface GatewayScript {
  features?: string[]
  /** What a connect gets: a ready (the default), a close code, or nothing. */
  onConnect?: (c: Connect['body'], n: number) => 'ready' | number | 'silent'
  /** ready.calls for a connect. */
  calls?: (c: Connect['body']) => Ready['calls']
  /** Whether to say hello (default yes). */
  hello?: boolean
  /** ready.ice (default ICE). */
  ice?: Ready['ice']
  /** The ack for a device request; the default acks {} (ice: ICE; reoffer: an answer SDP). 'none': no ack. */
  answer?: (m: ToGateway) => Answer | undefined
}

export class FakeGateway {
  /** Every device frame the guard accepted, in order. */
  readonly frames: ToGateway[] = []
  /** Every device frame the guard refused: a device bug. */
  readonly refused: { text: string; field: string; reason: string }[] = []
  /** Acks the device sent for the gateway's messages, by the message's id. */
  readonly acks = new Map<string, AckBody>()
  connects = 0
  socket: FakeSocket | undefined
  script: GatewayScript
  private readonly nextId = idMaker('g')
  private readonly clock: FakeClock

  constructor(transport: FakeTransport, clock: FakeClock, script: GatewayScript = {}) {
    this.clock = clock
    this.script = script
    transport.onOpen = (s) => this.attach(s)
  }

  private attach(s: FakeSocket): void {
    this.socket = s
    // A real link answers later, never inside send(): the gateway reads each frame on a later turn.
    s.onSend = (text) => void Promise.resolve().then(() => this.receive(s, text))
    if (this.script.hello !== false) this.send('hello', { protocol: 1, nonce: VECTOR.nonce, server_time: isoMs(this.clock.now()), expires_in_s: 30, features: this.features })
  }

  get features(): string[] {
    return this.script.features ?? ['hold', 'dtmf', 'transfer', 'park']
  }

  private receive(s: FakeSocket, text: string): void {
    const g = decodeFrame(text, 'to_gateway')
    if (!g.ok) {
      this.refused.push({ text, field: g.field, reason: g.reason })
      return
    }
    const m = g.message
    this.frames.push(m)
    if (m.type === 'ack') {
      this.acks.set(m.body.ack, m.body)
      return
    }
    if (m.type === 'connect') {
      const n = this.connects++
      const what = this.script.onConnect?.(m.body, n) ?? 'ready'
      if (what === 'silent') return
      if (typeof what === 'number') return s.drop(what)
      const ready: Ready = { session: `session-${n}`, line: LINE, features: this.features, limits: { calls: 3, message_bytes: 65536 }, ice: this.script.ice ?? ICE, calls: this.script.calls?.(m.body) ?? [] }
      return this.reply(m.id, ready)
    }
    const a = this.script.answer?.(m) ?? (m.type === 'ice' ? ICE : m.type === 'reoffer' ? { sdp: 'v=0 gateway answer' } : {})
    if (a === 'none') return
    this.reply(m.id, a)
  }

  private reply(id: string, a: Exclude<Answer, 'none'>): void {
    if (!('error' in a)) return void this.send('ack', { ack: id, ok: true, result: a })
    const extra = { ...(a.sip_status ? { sip_status: a.sip_status } : {}), ...(a.retry_after_ms ? { retry_after_ms: a.retry_after_ms } : {}) }
    this.send('ack', { ack: id, ok: false, error: { code: a.error, detail: 'Refused by the fake gateway.', ...extra } })
  }

  /** Sends one gateway message; its id. */
  send<T extends ToDevice['type']>(type: T, body: Extract<ToDevice, { type: T }>['body']): string {
    const id = this.nextId()
    this.socket?.deliver({ id, type, ts: isoMs(this.clock.now()), body })
    return id
  }

  /** The device frames of one type. */
  of<T extends ToGateway['type']>(type: T): Extract<ToGateway, { type: T }>[] {
    return this.frames.filter((f) => f.type === type) as Extract<ToGateway, { type: T }>[]
  }

  /** The last device request of a type, without envelope: what the call machine sent. */
  last(type: Outgoing['type']): Record<string, unknown> | undefined {
    return (this.of(type).at(-1)?.body ?? undefined) as Record<string, unknown> | undefined
  }
}
