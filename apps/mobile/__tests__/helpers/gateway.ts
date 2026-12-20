// A scripted vox-gateway for the app's tests: the same job as packages/calling/test/fakeGateway.ts (which needs vitest and the contract's
// vectors, so it is not imported here). It says hello, checks every device frame with the contract's guard (a refused frame is recorded),
// answers connect with a ready, acks requests, and sends the gateway's own messages.

import { decodeFrame, isoMs } from '@photonvox/calling'
import type { AckBody, Ready, ToDevice, ToGateway } from '@photonvox/calling'
import type { Clock } from '@photonvox/calling'
import { idMaker } from '../../../../packages/calling/src/core/protocol/envelope'

export const LINE = { user: 'ada', extension: '201', name: 'Ada Park', ring: 'everywhere', state: 'ready' } as const
export const ICE = {
  servers: [{ urls: ['stun:10.10.0.60:3478'] }, { urls: ['turn:10.10.0.60:3478?transport=udp'], username: '1765900000:0a1b2c3d', credential: 'Y3JlZGVudGlhbA==' }],
  ttl_s: 14400,
}

export interface Shim {
  onSend?: (text: string) => void
  deliver(frame: unknown): void
  drop(code: number): void
}

export interface GatewayScript {
  features?: string[]
  /** 'ready' (default), a close code, or 'silent'. */
  onConnect?: (n: number) => 'ready' | number | 'silent'
  /** ready.calls for a connect. */
  calls?: () => Ready['calls']
  /** The ack for a device request; default acks {} (ice: ICE; reoffer: an answer). */
  answer?: (m: ToGateway) => Record<string, unknown> | { error: string } | 'none' | undefined
}

export class Gateway {
  readonly frames: ToGateway[] = []
  readonly refused: Array<{ text: string; field: string; reason: string }> = []
  readonly acks = new Map<string, AckBody>()
  connects = 0
  shim: Shim | undefined
  private readonly nextId = idMaker('g')

  constructor(private readonly clock: Clock, public script: GatewayScript = {}) {}

  get features(): string[] {
    return this.script.features ?? ['hold', 'dtmf', 'transfer', 'park', 'presence']
  }

  attach(s: Shim): void {
    this.shim = s
    s.onSend = (text) => void Promise.resolve().then(() => this.receive(s, text))
    this.send('hello', { protocol: 1, nonce: 'AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8', server_time: isoMs(this.clock.now()), expires_in_s: 30, features: this.features })
  }

  private receive(s: Shim, text: string): void {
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
      const what = this.script.onConnect?.(n) ?? 'ready'
      if (what === 'silent') return
      if (typeof what === 'number') return s.drop(what)
      const ready = { session: `session-${n}`, line: LINE, features: this.features, limits: { calls: 3, message_bytes: 65536 }, ice: ICE, calls: this.script.calls?.() ?? [] }
      return this.reply(m.id, ready)
    }
    const a = this.script.answer?.(m) ?? (m.type === 'ice' ? ICE : m.type === 'reoffer' ? { sdp: 'v=0 gateway answer' } : m.type === 'presence_watch' ? { states: [], parked: [] } : {})
    if (a === 'none') return
    this.reply(m.id, a)
  }

  private reply(id: string, a: Record<string, unknown>): void {
    if ('error' in a) return void this.send('ack', { ack: id, ok: false, error: { code: a.error, detail: 'Refused by the fake gateway.' } } as never)
    this.send('ack', { ack: id, ok: true, result: a } as never)
  }

  send<T extends ToDevice['type']>(type: T, body: Extract<ToDevice, { type: T }>['body']): string {
    const id = this.nextId()
    this.shim?.deliver({ id, type, ts: isoMs(this.clock.now()), body })
    return id
  }

  of<T extends ToGateway['type']>(type: T): Array<Extract<ToGateway, { type: T }>> {
    return this.frames.filter((f) => f.type === type) as Array<Extract<ToGateway, { type: T }>>
  }

  last(type: ToGateway['type']): Record<string, unknown> | undefined {
    return this.frames.filter((f) => f.type === type).at(-1)?.body as Record<string, unknown> | undefined
  }
}
