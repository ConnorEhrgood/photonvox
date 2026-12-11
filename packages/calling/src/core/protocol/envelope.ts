// The envelope's bookkeeping (docs/A1-PLAN.md §6.1, §11.1): message ids, the `ts` field, and the acks a sender waits for, each with its
// 10 s timeout.

import type { Clock } from '../media/adapter'
import type { Ack, AckBody, AckResult, Envelope, ErrorCode, ToGateway } from './messages'

/** Every message but ack, hello, signed_out and going_away is acked within 10 s. */
export const ACK_TIMEOUT_MS = 10_000

/** RFC 3339 in UTC with milliseconds: the contract's `ts` (`2026-12-15T14:03:11.402Z`). */
export const isoMs = (ms: number): string => new Date(ms).toISOString()

/** A message without its id and ts. */
export type Bare<M> = M extends Envelope<infer T, infer B> ? { type: T; body: B } : never
/** What a device sends and waits for an ack on: every device message but the ack itself. */
export type Outgoing = Bare<Exclude<ToGateway, Ack>>

/**
 * Failures the device itself names, beside the gateway's error codes: `lost` (the session dropped while the request was out), `offline`
 * (there was no session to send it on), `timeout` (no ack within 10 s), and `bad_request` also when the device refused to send a message
 * the gateway would refuse.
 */
export type LocalCode = 'lost' | 'offline' | 'timeout'
export type FailureCode = ErrorCode | LocalCode

export class RequestError extends Error {
  override readonly name = 'RequestError'
  readonly code: FailureCode
  readonly sipStatus: number | undefined
  readonly retryAfterMs: number | undefined
  constructor(code: FailureCode, detail: string, sipStatus?: number, retryAfterMs?: number) {
    super(detail)
    this.code = code
    this.sipStatus = sipStatus
    this.retryAfterMs = retryAfterMs
  }
}

/** Ids unique for the life of one client: `<prefix><n in base 36>`, within the contract's `^[A-Za-z0-9_-]{1,64}$`. */
export function idMaker(prefix: string): () => string {
  let n = 0
  return () => `${prefix}${(n++).toString(36)}`
}

interface Waiting {
  resolve(r: AckResult): void
  reject(e: RequestError): void
  timer: unknown
}

/** The acks a sender waits for. */
export class Acks {
  private readonly waiting = new Map<string, Waiting>()
  private readonly clock: Clock

  constructor(clock: Clock) {
    this.clock = clock
  }

  get size(): number {
    return this.waiting.size
  }

  /** Waits for the ack of message `id`: its result, or a RequestError (the gateway's error, or `timeout` after `ms`). */
  wait(id: string, ms = ACK_TIMEOUT_MS): Promise<AckResult> {
    return new Promise<AckResult>((resolve, reject) => {
      const timer = this.clock.setTimeout(() => {
        this.waiting.delete(id)
        reject(new RequestError('timeout', 'No answer came within 10 seconds.'))
      }, ms)
      this.waiting.set(id, { resolve, reject, timer })
    })
  }

  /** Settles the request an ack names. False when nothing waits for that id (a late or unknown ack). */
  settle(body: AckBody): boolean {
    const w = this.waiting.get(body.ack)
    if (w === undefined) return false
    this.waiting.delete(body.ack)
    this.clock.clearTimeout(w.timer)
    if (body.ok) w.resolve(body.result)
    else w.reject(new RequestError(body.error.code, body.error.detail, body.error.sip_status, body.error.retry_after_ms))
    return true
  }

  /** Fails everything still waiting, as when the session drops. */
  failAll(code: LocalCode, detail: string): void {
    const all = [...this.waiting.values()]
    this.waiting.clear()
    for (const w of all) {
      this.clock.clearTimeout(w.timer)
      w.reject(new RequestError(code, detail))
    }
  }
}
