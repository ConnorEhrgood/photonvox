// CallingEngine: one per device (docs/A1-PLAN.md §11.1, §11.3 "Engine rules"). It owns the device's calls (up to the gateway's
// `limits.calls`, 3 in A1; emergency calls bypass it), answers the signaling client's call messages, and carries out the state machine's
// effects: messages, peer operations, tones, timers, notices and the wipe.
//
// Rules:
// - every dialed number goes through route() first (§11.4): refuse, hand off to the phone's dialer, or call (voip911 marks an emergency
//   call, which bypasses the call limit and is never ended by a sign-out or a lost session, D15);
// - an emergency call that needs a session the client gave up on (replaced by another tab, not recognized, or never started) starts it
//   again: dialing 911, or hanging up a 911 call whose bye is owed, takes the line back;
// - answering a call, dialing or resuming one holds the call that is active (call waiting), never an emergency call;
// - an attended transfer needs two calls on this device; an emergency call is never transferred nor parked (park() and transfer() answer
//   not_allowed);
// - mute is local;
// - when ICE fails during an active call the machine re-offers with an ICE restart (where the gateway announced `hold`, which re-offers
//   need), and the call ends clearly if that fails or cannot be tried;
// - on a sign-out the key is wiped only once no emergency call is left.

import { route } from '../emergency/route'
import type { DeviceState, Kind, RouteConfig } from '../emergency/route'
import { normalize } from '../emergency/numbers'
import type { Clock, MediaAdapter, Peer, PeerState, Permission } from '../media/adapter'
import { RequestError } from '../protocol/envelope'
import { FORMS } from '../protocol/guard'
import { MAX_CALLS } from '../protocol/messages'
import type { AckResult, CANCEL_REASONS, Feature } from '../protocol/messages'
import type { CallMessage, SignalingClient } from '../signaling/client'
import { dial, pickup, resumable, ring, step } from './machine'
import type { Call, Effect, EndReason, Event, Notice, StateName, Step } from './machine'

/** Bounded ICE gathering before an offer or answer is read (non-trickle; Guard's gathered()). */
export const GATHER_MS = 2500
/** How many ended calls the engine keeps for this session's history (D20: no server history in A1). */
export const HISTORY = 50

export interface EngineOptions {
  client: SignalingClient
  media: MediaAdapter
  clock: Clock
  /** A new call id (a lower-case UUID): crypto.randomUUID() in the browser. */
  uuid: () => string
  /** What route() needs to know about this device: BROWSER_DEVICE in A1. */
  device: DeviceState
  route: RouteConfig
  gatherMs?: number
}

/** What the UI shows of a call. */
export interface CallView {
  id: string
  direction: 'out' | 'in'
  state: StateName
  remote: { number: string; name?: string }
  emergency: boolean
  muted: boolean
  reason?: EndReason
  parkedSlot?: string | null
  /** An emergency call that went on without the microphone: the PSAP cannot hear the caller (notice `no_microphone`). */
  noMicrophone?: true
  /** An emergency call the gateway no longer holds (notice `control_lost`): hold, transfer and park cannot work; hanging up ends it here. */
  controlLost?: true
}

export type Tone = 'ring' | 'waiting' | 'ringback' | 'off'

export interface EngineEvents {
  /** The live calls changed (state, mute, a new or ended call). */
  calls(calls: readonly CallView[]): void
  /** What to play: a ring, a call-waiting beep (a call rings while another is up), ringback, or nothing. */
  tone(t: Tone): void
  notice(call: string, n: Notice): void
  /** The device was signed out and no emergency call is left: remove its key from the key store now. */
  wipe(): void
}

export type Refusal = 'invalid' | 'too_many' | 'offline' | 'not_supported' | 'unknown_call' | 'not_allowed'
export type DialResult =
  | { ok: true; call: string; kind: Kind }
  /** route() said hand off: the app opens the phone's own dialer with `number` (A3; never in a browser). */
  | { ok: true; handoff: string; kind: Kind }
  | { ok: false; reason: Refusal }
export type ActionResult = { ok: true } | { ok: false; reason: Refusal }

interface Media {
  peer: Peer | undefined
  chain: Promise<void>
  closed: boolean
}

const ANSWERED: ReadonlySet<StateName> = new Set(['active', 'holding', 'held', 'resuming', 'transferring', 'parking'])
/** Client states an emergency call starts the client from: it stopped, but a start() can take the line back. */
const RESTARTABLE: ReadonlySet<string> = new Set(['idle', 'replaced', 'not_recognized'])
const OK: ActionResult = { ok: true }
const no = (reason: Refusal): { ok: false; reason: Refusal } => ({ ok: false, reason })

export class CallingEngine {
  private readonly o: EngineOptions
  private readonly calls = new Map<string, Call>()
  private readonly media = new Map<string, Media>()
  private readonly timers = new Map<string, unknown>()
  private readonly tones = new Map<string, 'ring' | 'ringback'>()
  private readonly ended: CallView[] = []
  private readonly listeners = new Set<Partial<EngineEvents>>()
  private readonly unsubscribe: () => void
  private tone: Tone = 'off'
  private wipeWanted = false
  private wiped = false

  constructor(o: EngineOptions) {
    this.o = o
    o.client.serve({
      resume: () => [...this.calls.values()].filter(resumable).map((c) => c.id),
      message: (m) => this.message(m),
    })
    this.unsubscribe = o.client.on({
      ready: (r) => this.resumed(r.calls),
      down: () => this.each({ type: 'session_lost' }),
      signedOut: () => this.signedOut(),
      state: () => this.halted(),
    })
  }

  /** Stops serving the client and listening to it. Calls are left as they are. */
  dispose(): void {
    this.o.client.serve(undefined)
    this.unsubscribe()
  }

  on(l: Partial<EngineEvents>): () => void {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }

  /** The live calls, oldest first. */
  list(): CallView[] {
    return [...this.calls.values()].map(view)
  }

  /** This session's ended calls, newest first (at most 50). */
  history(): readonly CallView[] {
    return this.ended
  }

  microphone(): Promise<Permission> {
    return this.o.media.microphone()
  }

  // ---- what the user does ----

  /** Dials what the user typed, as route() decides. */
  dial(dialed: string): DialResult {
    const r = route(dialed, this.o.device, this.o.route)
    if (r.action === 'refuse') return no('invalid')
    if (r.action === 'handoff') return { ok: true, handoff: r.number, kind: r.kind }
    const emergency = r.action === 'voip911'
    // 911 takes the line back from another tab, or tries again where the gateway did not recognize the device; signed out or stopped, no
    // call can be placed, and the UI must say to call 911 from another phone.
    if (emergency && RESTARTABLE.has(this.o.client.state)) this.o.client.start()
    else if (this.o.client.halted) return no('offline')
    if (!emergency && this.calls.size >= this.limit()) return no('too_many')
    this.holdActive()
    const id = this.o.uuid()
    this.add(dial({ id, to: r.number, emergency }))
    return { ok: true, call: id, kind: r.kind }
  }

  /** Picks up the call parked in `slot` (the pickup picker's list comes with presence, P11). */
  pickup(slot: string): DialResult {
    if (!this.o.client.has('park')) return no('not_supported')
    if (!FORMS.slot.re.test(slot)) return no('invalid')
    if (this.o.client.halted) return no('offline')
    if (this.calls.size >= this.limit()) return no('too_many')
    this.holdActive()
    const id = this.o.uuid()
    this.add(pickup({ id, slot }))
    return { ok: true, call: id, kind: 'ordinary' }
  }

  answer(id: string): ActionResult {
    return this.act(id, () => {
      if (this.calls.get(id)?.state === 'ringing_in') this.holdActive(id)
      return { type: 'answer' }
    })
  }

  decline(id: string, reason: 'busy' | 'decline' = 'decline'): ActionResult {
    return this.act(id, () => ({ type: 'decline', reason }))
  }

  hangup(id: string): ActionResult {
    return this.act(id, () => ({ type: 'hangup' }))
  }

  /**
   * A cancel that reached the device by another road than the signaling socket (the app's push message `{t: 'cancel', c}`: the caller
   * hung up or another device answered, and the socket was not up to hear the gateway's own `cancel`). Ends a call that is still
   * ringing (or being answered) here, as the gateway's cancel would, with no message to the gateway; any other call is the engine's to end.
   */
  remoteCancel(id: string, reason: (typeof CANCEL_REASONS)[number] = 'caller_gone'): ActionResult {
    const state = this.calls.get(id)?.state
    if (state === undefined) return no('unknown_call')
    if (state !== 'ringing_in' && state !== 'answering') return no('not_allowed')
    this.dispatch(id, { type: 'cancel', reason })
    return OK
  }

  mute(id: string, muted: boolean): ActionResult {
    return this.act(id, () => ({ type: 'mute', muted }))
  }

  /** In-band RFC 4733 where the platform can; the `dtmf` message otherwise (when the gateway offers it). */
  dtmf(id: string, digits: string): ActionResult {
    if (!FORMS.digits.re.test(digits)) return no('invalid')
    return this.act(id, () => ({ type: 'dtmf', digits }))
  }

  hold(id: string): ActionResult {
    return this.act(id, () => ({ type: 'hold' }), 'hold')
  }

  /** Resumes a held call, holding the one that is active. */
  resume(id: string): ActionResult {
    return this.act(id, () => {
      if (this.calls.get(id)?.state === 'held') this.holdActive(id)
      return { type: 'resume' }
    }, 'hold')
  }

  /** A blind transfer to a number (validated as a dialed number; FreeSWITCH applies the call class). */
  transfer(id: string, to: string): ActionResult {
    const n = normalize(to)
    if (!n.valid) return no('invalid')
    return this.act(id, () => ({ type: 'transfer', to: n.text }), 'transfer')
  }

  /** An attended transfer: `id` is sent to the far end of `other`, both calls on this device. Never an emergency call, either way: the
   *  PSAP would be handed to another phone (and the gateway refuses it too). */
  attend(id: string, other: string): ActionResult {
    const b = this.calls.get(other)
    if (other === id || b === undefined || !ANSWERED.has(b.state) || b.emergency) return no('not_allowed')
    return this.act(id, () => ({ type: 'attend', replaces: other }), 'transfer')
  }

  park(id: string): ActionResult {
    return this.act(id, () => ({ type: 'park' }), 'park')
  }

  private act(id: string, event: () => Event, feature?: Feature): ActionResult {
    const c = this.calls.get(id)
    if (c === undefined) return no('unknown_call')
    if (feature !== undefined && !this.o.client.has(feature)) return no('not_supported')
    const s = this.dispatch(id, event())
    return s !== undefined && (s.call !== c || s.effects.length > 0) ? OK : no('not_allowed')
  }

  private limit(): number {
    return this.o.client.current?.limits.calls ?? MAX_CALLS
  }

  /** Call waiting: the call that is active goes on hold (where the gateway offers hold), unless it is an emergency call: a PSAP is never
   *  put on hold music by a second call. */
  private holdActive(except?: string): void {
    if (!this.o.client.has('hold')) return
    for (const c of [...this.calls.values()]) if (c.state === 'active' && c.id !== except && !c.emergency) this.dispatch(c.id, { type: 'hold' })
  }

  // ---- the gateway ----

  private async message(m: CallMessage): Promise<AckResult> {
    if (m.type === 'ring') {
      if (!this.calls.has(m.body.call_id)) this.add(ring(m.body))
      return {}
    }
    const id = m.body.call_id
    if (!this.calls.has(id)) throw new RequestError('unknown_call', 'This device has no such call.')
    const s = this.dispatch(id, gatewayEvent(m)) as Step
    if (m.type !== 'reoffer') return {}
    if (!s.effects.some((e) => e.kind === 'answer_reoffer')) throw new RequestError('busy', 'The call cannot take a new offer now.')
    return { sdp: await this.answerReoffer(id, m.body.sdp) }
  }

  private resumed(held: readonly { call_id: string; state: 'setup' | 'ringing' | 'active' }[]): void {
    for (const id of [...this.calls.keys()]) this.dispatch(id, { type: 'session_resumed', state: held.find((h) => h.call_id === id)?.state ?? 'none' })
  }

  private signedOut(): void {
    this.wipeWanted = true
    this.each({ type: 'signed_out' })
    this.maybeWipe()
  }

  /**
   * The client stopped. A call still waiting to be sent fails (the UI says to use another phone), except an emergency call while the client
   * is only replaced or not recognized: the next start() can still send it, and its own 10 s wait tells the UI meanwhile. A bye or cancel
   * an emergency call still owes is given up (it ends here): the start() that hanging it up made has not found a session either.
   */
  private halted(): void {
    if (!this.o.client.halted) return
    const restartable = RESTARTABLE.has(this.o.client.state)
    for (const c of [...this.calls.values()]) {
      if (c.pending === undefined || !(c.state === 'ending' || (c.state === 'dialing' && !(c.emergency && restartable)))) continue
      this.dispatch(c.id, { type: 'ack_error', op: c.pending, code: 'line_unavailable' })
    }
  }

  private each(e: Event): void {
    for (const id of [...this.calls.keys()]) this.dispatch(id, e)
  }

  // ---- the machine ----

  private add(s: Step): void {
    this.calls.set(s.call.id, s.call)
    this.media.set(s.call.id, { peer: undefined, chain: Promise.resolve(), closed: false })
    this.changed()
    this.run(s.effects)
  }

  private dispatch(id: string, e: Event): Step | undefined {
    const c = this.calls.get(id)
    if (c === undefined) return undefined
    const s = step(c, e)
    if (s.call !== c) {
      this.calls.set(id, s.call)
      this.changed()
    }
    this.run(s.effects)
    return s
  }

  private run(effects: readonly Effect[]): void {
    for (const e of effects) this.effect(e)
  }

  private effect(e: Effect): void {
    switch (e.kind) {
      case 'send':
        this.o.client.request(e.message).then(
          (result) => void this.dispatch(e.call, { type: 'ack_ok', op: e.op, result }),
          (err: unknown) => {
            const r = err instanceof RequestError ? err : new RequestError('internal', 'The request failed.')
            let code = r.code
            if (code === 'offline' && this.o.client.halted) {
              // An emergency call takes the line back (another tab, or a device not recognized for 60 s) and waits for the session. Otherwise
              // no session will come (signed out, stopped), so there is nothing to wait for.
              if (this.calls.get(e.call)?.emergency === true && RESTARTABLE.has(this.o.client.state)) this.o.client.start()
              else code = 'line_unavailable'
            }
            this.dispatch(e.call, r.code === 'timeout' ? { type: 'ack_timeout', op: e.op } : { type: 'ack_error', op: e.op, code, sip_status: r.sipStatus })
          },
        )
        return
      case 'peer_create':
        return this.peer(e.call, 'peer', async (m) => {
          const ice = e.ice ?? (await this.o.client.iceConfig())
          const peer = this.o.media.peers.create(ice?.servers ?? [])
          peer.onState((s) => this.peerState(e.call, s))
          m.peer = peer
          if (m.closed) peer.close() // hung up while it was being made
        })
      case 'peer_offer':
        return this.peer(e.call, 'offer', async (_m, p) => {
          await p.createOffer({ iceRestart: e.iceRestart, ...(e.microphone === false ? { microphone: false } : {}) })
          this.dispatch(e.call, { type: 'offer_ready', sdp: await p.gathered(this.o.gatherMs ?? GATHER_MS) })
        })
      case 'peer_answer':
        return this.peer(e.call, 'answer', async (_m, p) => {
          await p.createAnswer()
          this.dispatch(e.call, { type: 'answer_ready', sdp: await p.gathered(this.o.gatherMs ?? GATHER_MS) })
        })
      case 'peer_remote':
        return this.peer(e.call, e.type, (_m, p) => p.setRemote(e.type, e.sdp))
      case 'peer_direction':
        return this.peer(e.call, 'direction', async (_m, p) => p.setDirection(e.direction))
      case 'peer_mute':
        return this.peer(e.call, 'mute', async (_m, p) => p.setMuted(e.muted))
      case 'peer_dtmf':
        return this.peer(e.call, 'dtmf', async (_m, p) => {
          if (p.insertDTMF(e.digits) || !this.o.client.has('dtmf')) return
          await this.o.client.request({ type: 'dtmf', body: { call_id: e.call, digits: e.digits, duration_ms: 100 } }).catch(() => undefined)
        })
      case 'peer_close': {
        const m = this.media.get(e.call) as Media
        m.closed = true
        m.peer?.close()
        return
      }
      case 'answer_reoffer':
        return // message() answers it, since the answer is the ack
      case 'ringtone':
        if (e.tone === 'off') this.tones.delete(e.call)
        else this.tones.set(e.call, e.tone)
        return this.toneChanged()
      case 'timer':
        this.o.clock.clearTimeout(this.timers.get(e.call))
        this.timers.set(e.call, this.o.clock.setTimeout(() => void this.dispatch(e.call, { type: 'resume_timeout' }), e.ms))
        return
      case 'timer_cancel':
        this.o.clock.clearTimeout(this.timers.get(e.call))
        this.timers.delete(e.call)
        return
      case 'notice':
        return this.emit('notice', e.call, e.notice)
      case 'wipe':
        this.wipeWanted = true
        return
      case 'ended':
        return this.finish(e.call)
    }
  }

  /**
   * Runs one peer operation after the ones before it for the same call (a remote offer is set before the answer is made). A failure is the
   * machine's media_failed; an operation on a call already hung up does nothing.
   */
  private peer(id: string, what: string, op: (m: Media, p: Peer) => Promise<void>): void {
    const m = this.media.get(id) as Media
    m.chain = m.chain.then(async () => {
      // An operation on a call already hung up does nothing; one whose peer was never made throws, and so fails as media.
      if (!m.closed) await op(m, m.peer as Peer)
    }).catch((err: unknown) => {
      const named = (err as { what?: unknown } | null)?.what
      this.dispatch(id, { type: 'media_failed', what: typeof named === 'string' ? named : what })
    })
  }

  /** The gateway's re-offer, answered on the call's peer: the answer SDP is the ack's result. */
  private answerReoffer(id: string, sdp: string): Promise<string> {
    const m = this.media.get(id) as Media
    const answer = m.chain.then(async () => {
      if (m.closed || m.peer === undefined) throw new RequestError('call_gone', 'The call ended before the request.')
      await m.peer.setRemote('offer', sdp)
      await m.peer.createAnswer()
      return m.peer.gathered(this.o.gatherMs ?? GATHER_MS)
    })
    m.chain = answer.then(() => undefined, () => undefined)
    return answer.catch((err: unknown) => {
      throw err instanceof RequestError ? err : new RequestError('internal', 'The device could not answer the offer.')
    })
  }

  private peerState(id: string, s: PeerState): void {
    if (s === 'connected') this.dispatch(id, { type: 'ice_connected' })
    // An ICE restart is a re-offer, which a device sends only to a gateway that announced `hold` (§6.1): without it the media is gone.
    else if (s === 'failed') this.dispatch(id, this.o.client.has('hold') ? { type: 'ice_failed' } : { type: 'media_failed', what: 'ice' })
  }

  private finish(id: string): void {
    const c = this.calls.get(id) as Call
    this.calls.delete(id)
    this.media.delete(id)
    this.timers.delete(id)
    this.tones.delete(id)
    this.ended.unshift(view(c))
    if (this.ended.length > HISTORY) this.ended.pop()
    this.changed()
    this.toneChanged()
    this.maybeWipe()
  }

  private maybeWipe(): void {
    if (!this.wipeWanted || this.wiped || [...this.calls.values()].some((c) => c.emergency)) return
    this.wiped = true
    this.emit('wipe')
  }

  private toneChanged(): void {
    const all = [...this.tones.values()]
    const answered = [...this.calls.values()].some((c) => ANSWERED.has(c.state))
    const t: Tone = all.includes('ring') ? (answered ? 'waiting' : 'ring') : all.includes('ringback') ? 'ringback' : 'off'
    if (t === this.tone) return
    this.tone = t
    this.emit('tone', t)
  }

  private changed(): void {
    this.emit('calls', this.list())
  }

  private emit<K extends keyof EngineEvents>(k: K, ...a: Parameters<EngineEvents[K]>): void {
    for (const l of [...this.listeners]) (l[k] as ((...x: Parameters<EngineEvents[K]>) => void) | undefined)?.(...a)
  }
}

function view(c: Call): CallView {
  return {
    id: c.id, direction: c.direction, state: c.state, remote: { ...c.remote }, emergency: c.emergency, muted: c.muted,
    ...(c.reason !== undefined && c.state === 'ended' ? { reason: c.reason } : {}),
    ...(c.parkedSlot !== undefined ? { parkedSlot: c.parkedSlot } : {}),
    ...(c.microphone === false ? { noMicrophone: true } : {}),
    ...(c.orphan === true ? { controlLost: true } : {}),
  }
}

/** A gateway call message (not ring) as the machine's event. */
function gatewayEvent(m: Exclude<CallMessage, { type: 'ring' }>): Event {
  switch (m.type) {
    case 'progress': return { type: 'progress', state: m.body.state, ...(m.body.sdp === undefined ? {} : { sdp: m.body.sdp }) }
    case 'answered': return { type: 'answered', sdp: m.body.sdp }
    case 'cancel': return { type: 'cancel', reason: m.body.reason }
    case 'bye': return { type: 'bye', reason: m.body.reason, sip_status: m.body.sip_status }
    case 'reoffer': return { type: 'reoffer', sdp: m.body.sdp }
    case 'transfer_progress': return { type: 'transfer_progress', status: m.body.status, sip_status: m.body.sip_status }
  }
}
