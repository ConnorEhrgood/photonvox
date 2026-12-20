// Presence (docs/A1-PLAN.md §11.5, P11; contract/calling/v1 presence_watch, presence_unwatch, presence): colleagues' states on this device's
// own phone system and the calls parked there, for a People list and the pickup picker. One PresenceWatcher per device, beside its
// CallingEngine, on the same SignalingClient.
//
// - watch() asks the gateway (presence_watch) once a session is up and the gateway announces `presence`, and again on every new session
//   (the gateway forgets a watch with its session). unwatch() stops (presence_unwatch), so the gateway polls the engine only while someone
//   looks: a page watches while it shows the list. A watch on the session that is still ending an earlier one (presence_unwatch not acked
//   yet) asks once that ack is in: the gateway sends nothing of a watch after its unwatch's ack, so a change of the earlier watch is never
//   taken for one that came before the new snapshot. A watch whose ack never came (timeout) is let go the same way before it is asked
//   again.
// - The watch's ack is the snapshot. A `presence` message that comes before it (the gateway may send a change between taking the snapshot
//   and acking) is kept and applied after the snapshot, in order; later ones are applied as they come.
// - A refused watch (the gateway's engine could not say, engine_unavailable) is asked again after its retry_after_ms, else after a backoff
//   from 2 s doubling to 60 s; a gateway that does not offer presence is not asked again until a new session says it does.
// - The states stay while the session is down (status `waiting`), so a page can show them as last known; a new session's snapshot replaces
//   them. An extension the gateway never named is offline: nothing is registered for it.
// - A gateway that announces `presence_stale` (P6c) is asked to say when it cannot read the states (presence_watch {stale: true}): its
//   `presence {stale: true}` makes the status `stale` (the states are the last known, and a page shows them so), and `stale: false`, with
//   the changes since, makes it `live` again. Changes that come meanwhile are applied as they come.
// - A gateway that announces `parked_party` is asked to say who is parked in each slot (presence_watch {parties: true}): each parked call
//   then carries `from` where the engine could tell, and a gateway that does not announce it sends the entries without.

import type { Clock } from '../media/adapter'
import { RequestError } from '../protocol/envelope'
import type { ParkedCall, Presence, PresenceSnapshot, PresenceState } from '../protocol/messages'
import type { SignalingClient } from '../signaling/client'

export const PRESENCE_RETRY_MIN_MS = 2_000
export const PRESENCE_RETRY_MAX_MS = 60_000

export type PresenceStatus =
  | 'off' // not watching
  | 'waiting' // watching: no session yet (or it dropped), or the watch is on its way
  | 'live' // the gateway sends each change as it comes
  | 'stale' // the gateway cannot read the states now (presence_stale): they are the last known, until it says they are current again
  | 'unavailable' // the gateway could not say now; asked again later
  | 'not_supported' // the gateway does not offer presence

export interface PresenceView {
  status: PresenceStatus
  /** Each extension the gateway named, by extension. Kept, as last known, while not live; empty while off. */
  states: Readonly<Record<string, PresenceState>>
  /** The calls parked on the phone system, in slot order (what `pickup(slot)` takes). */
  parked: readonly ParkedCall[]
}

export interface PresenceEvents {
  /** The view changed: a state, the parked calls, or the status. */
  presence(v: PresenceView): void
}

export interface PresenceOptions {
  client: SignalingClient
  clock: Clock
}

type Changes = Presence['body']

export class PresenceWatcher {
  private readonly o: PresenceOptions
  private readonly listeners = new Set<Partial<PresenceEvents>>()
  private readonly unsubscribe: () => void
  private watching = false
  private status: PresenceStatus = 'off'
  private states: Record<string, PresenceState> = {}
  private parked: readonly ParkedCall[] = []
  /** Changes that came while the watch was on its way: applied after its snapshot. Undefined while no watch is on its way. */
  private early: Changes[] | undefined
  /** Which watch an answer belongs to: bumped whenever one is let go, so a late answer does nothing. */
  private gen = 0
  /** The presence_unwatch on its way, settled (acked or failed) or not: the next watch on its session waits for it. */
  private unwatching: Promise<void> | undefined
  private attempts = 0
  private retryTimer: unknown

  constructor(o: PresenceOptions) {
    this.o = o
    this.unsubscribe = o.client.on({
      ready: () => this.renew(),
      down: () => this.lost(),
      presence: (p) => this.changed(p),
    })
  }

  /** Stops listening to the client (a watch the gateway holds ends with the session). */
  dispose(): void {
    this.o.clock.clearTimeout(this.retryTimer)
    this.unsubscribe()
  }

  on(l: Partial<PresenceEvents>): () => void {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }

  view(): PresenceView {
    return { status: this.status, states: { ...this.states }, parked: this.parked }
  }

  /** Watches the phone system's colleagues from now on, across sessions, until unwatch(). Does nothing while already watching. */
  watch(): void {
    if (this.watching) return
    this.watching = true
    this.attempts = 0
    this.set('waiting')
    this.ask()
  }

  /** Stops watching: the gateway is told (presence_unwatch) while a session is up, and the states are let go. */
  unwatch(): void {
    if (!this.watching) return
    this.watching = false
    this.o.clock.clearTimeout(this.retryTimer)
    this.letGo()
    this.states = {}
    this.parked = []
    this.set('off', true)
  }

  // ---- the gateway's side ----

  /** Lets the current watch go: a late answer does nothing, and a gateway that may hold it is told (presence_unwatch), once. */
  private letGo(): void {
    this.gen++
    this.early = undefined
    if (this.o.client.state !== 'ready' || !this.o.client.has('presence')) return
    const sent = this.o.client.request({ type: 'presence_unwatch', body: {} }).then(() => undefined, () => undefined)
    this.unwatching = sent
    void sent.then(() => { if (this.unwatching === sent) this.unwatching = undefined })
  }

  private ask(): void {
    this.o.clock.clearTimeout(this.retryTimer)
    if (this.o.client.state !== 'ready') return this.set('waiting') // a session's ready asks
    if (!this.o.client.has('presence')) return this.set('not_supported')
    const gen = ++this.gen
    const ending = this.unwatching
    if (ending !== undefined) {
      // Every message of the watch being ended comes before its unwatch's ack: asked after it, so none is kept as this watch's.
      void ending.then(() => { if (gen === this.gen) this.ask() })
      return
    }
    this.early = []
    const body = {
      ...(this.o.client.has('presence_stale') ? { stale: true } : {}),
      ...(this.o.client.has('parked_party') ? { parties: true } : {}), // who is parked in each slot, when the gateway can say
    }
    this.o.client.request({ type: 'presence_watch', body }).then(
      (r) => {
        if (gen !== this.gen) return
        // An ack of another shape is the gateway's fault: asked again later, as a refusal is.
        if ('states' in r) this.snapshot(r as PresenceSnapshot)
        else this.refused(new RequestError('internal', 'The gateway answered presence_watch without its states.'))
      },
      (e: unknown) => { if (gen === this.gen) this.refused(e as RequestError) },
    )
  }

  private snapshot(s: PresenceSnapshot): void {
    const early = this.early as Changes[] // set by ask() for this watch: whatever lets the watch go also bumps gen
    this.early = undefined
    this.attempts = 0
    this.states = Object.fromEntries(s.states.map((x) => [x.extension, x]))
    this.parked = s.parked
    this.status = 'live'
    for (const c of early) this.apply(c) // one may say the states went stale
    this.emit()
  }

  /** The watch failed. A session that dropped meanwhile never gets here (lost() bumped gen first); its successor's ready asks again. */
  private refused(e: RequestError): void {
    this.early = undefined
    if (e.code === 'not_supported') return this.set('not_supported')
    if (e.code === 'timeout') this.letGo() // the gateway may hold the watch whose ack never came: it is ended before the next ask
    const backoff = Math.min(PRESENCE_RETRY_MAX_MS, PRESENCE_RETRY_MIN_MS * 2 ** this.attempts)
    this.attempts = Math.min(this.attempts + 1, 16)
    this.retryTimer = this.o.clock.setTimeout(() => this.ask(), Math.min(PRESENCE_RETRY_MAX_MS, e.retryAfterMs ?? backoff))
    this.set('unavailable')
  }

  /** A new session: the gateway holds no watch for it. */
  private renew(): void {
    if (!this.watching) return
    this.attempts = 0
    this.ask()
  }

  private lost(): void {
    if (!this.watching) return
    this.gen++
    this.early = undefined
    this.o.clock.clearTimeout(this.retryTimer)
    this.set('waiting')
  }

  private changed(p: Changes): void {
    if (!this.watching) return
    if (this.early !== undefined) {
      this.early.push(p)
      return
    }
    if (this.status !== 'live' && this.status !== 'stale') return
    this.apply(p)
    this.emit()
  }

  /** One presence message: its changes, its parked calls, and whether the states are current (stale, when the gateway says). */
  private apply(p: Changes): void {
    for (const c of p.changes) this.states[c.extension] = c
    if (p.parked !== undefined) this.parked = p.parked
    if (p.stale !== undefined) this.status = p.stale ? 'stale' : 'live'
  }

  private set(s: PresenceStatus, always = false): void {
    if (s === this.status && !always) return
    this.status = s
    this.emit()
  }

  private emit(): void {
    const v = this.view()
    for (const l of [...this.listeners]) l.presence?.(v)
  }
}
