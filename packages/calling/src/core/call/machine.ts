// The call state machine (docs/A1-PLAN.md §11.3): pure. step(call, event) → {call, effects}, and the engine (engine.ts) carries the effects
// out: messages to the gateway, peer operations, tones, timers, notices. CRITICAL: 100% lines and branches; test/machine.test.ts walks
// every (state, event) pair against TRANSITIONS and checks the properties below on each.
//
// Properties:
// - `ended` never transitions again;
// - every effect names this call, and every message it sends carries this call's id;
// - `signed_out` ends every call and requests the wipe, except an emergency call, which ends only on `bye` or the user's hangup (D15); a
//   lost session never ends one either, because its media may still be flowing.
//
// A call's requests: `making` is the request whose SDP the peer is still making; `pending` is the request sent and waiting for its ack.
// When a session drops, the gateway keeps the device's calls 30 s for a resume (§10.4); the new session's ready lists the calls it holds,
// and the engine steps `session_resumed` with each call's state there (`none` when it holds no such call).

import type { FailureCode, Outgoing } from '../protocol/envelope'
import type { AckResult, CANCEL_REASONS, IceConfig, PROGRESS_STATES, Ring, TRANSFER_STATES, BYE_REASONS } from '../protocol/messages'
import type { Direction } from '../media/adapter'

export const STATES = [
  'dialing', 'ringing_out', 'early', 'ringing_in', 'answering', 'active', 'holding', 'held', 'resuming', 'transferring', 'parking', 'ending', 'ended',
] as const
export type StateName = (typeof STATES)[number]

export const END_REASONS = [
  'hung_up', 'remote_hung_up', 'declined', 'answered_elsewhere', 'caller_gone', 'timeout', 'failed', 'transferred', 'parked', 'signed_out',
  'shutdown', 'lost',
] as const
export type EndReason = (typeof END_REASONS)[number]

/** The requests a call sends and waits for an ack on. */
export type Op = 'call' | 'pickup' | 'answer' | 'decline' | 'cancel' | 'bye' | 'hold' | 'resume' | 'ice_restart' | 'transfer' | 'park'
type Making = 'call' | 'pickup' | 'answer' | 'hold' | 'resume' | 'ice_restart'

/** How long a call waits for a new session before it ends as lost: the gateway's grace (§10.4). */
export const RESUME_GRACE_MS = 30_000

export interface Call {
  readonly id: string
  readonly direction: 'out' | 'in'
  readonly state: StateName
  readonly remote: { readonly number: string; readonly name?: string }
  /** route() said emergency, 933 or the test number: never ended by a sign-out or a lost session (D15). */
  readonly emergency: boolean
  readonly muted: boolean
  /** An outgoing call's destination: a number, or the parking slot it picks up. */
  readonly target?: { readonly to: string } | { readonly slot: string }
  readonly making?: Making
  readonly pending?: Op
  /** The SDP sent with call, pickup or answer, sent again when a new session has not heard it. */
  readonly local?: string
  /** Where transferring and parking go back to when they fail. */
  readonly before?: 'active' | 'held'
  /** ICE failed when it could not be restarted at once (no session, or on hold); the next resume or session restarts it. */
  readonly restart: boolean
  /** Parking: the slot the gateway saw the call go to (null: it could not tell). */
  readonly parkedSlot?: string | null
  /** Why it ended, or will end once its bye, cancel or decline is acked. */
  readonly reason?: EndReason
}

export type ResumedState = 'setup' | 'ringing' | 'active' | 'none'

export type Event =
  // the user
  | { type: 'dial' } // dial() and pickup() make a call; on a call that exists, nothing
  | { type: 'answer' }
  | { type: 'decline'; reason: 'busy' | 'decline' }
  | { type: 'hangup' }
  | { type: 'hold' }
  | { type: 'resume' }
  | { type: 'mute'; muted: boolean }
  | { type: 'dtmf'; digits: string }
  | { type: 'transfer'; to: string }
  | { type: 'attend'; replaces: string }
  | { type: 'park' }
  // the gateway
  | { type: 'ack_ok'; op: Op; result: AckResult }
  | { type: 'ack_error'; op: Op; code: FailureCode; sip_status?: number }
  | { type: 'progress'; state: (typeof PROGRESS_STATES)[number]; sdp?: string }
  | { type: 'answered'; sdp: string }
  | { type: 'ring' } // ring() makes a call; a repeated ring for one that exists does nothing
  | { type: 'cancel'; reason: (typeof CANCEL_REASONS)[number] }
  | { type: 'bye'; reason?: (typeof BYE_REASONS)[number]; sip_status?: number }
  | { type: 'reoffer'; sdp: string }
  | { type: 'transfer_progress'; status: (typeof TRANSFER_STATES)[number]; sip_status?: number }
  | { type: 'session_lost' }
  | { type: 'session_resumed'; state: ResumedState }
  | { type: 'signed_out' }
  // the media
  | { type: 'offer_ready'; sdp: string }
  | { type: 'answer_ready'; sdp: string }
  | { type: 'ice_connected' }
  | { type: 'ice_failed' }
  | { type: 'media_failed'; what: string } // a peer operation failed (no microphone, an SDP it could not take)
  // timers (an ack's timeout comes from the client)
  | { type: 'ack_timeout'; op: Op }
  | { type: 'resume_timeout' }

export type EventType = Event['type']
const EVENT_TYPES: Record<EventType, true> = {
  dial: true, answer: true, decline: true, hangup: true, hold: true, resume: true, mute: true, dtmf: true, transfer: true, attend: true, park: true,
  ack_ok: true, ack_error: true, progress: true, answered: true, ring: true, cancel: true, bye: true, reoffer: true, transfer_progress: true,
  session_lost: true, session_resumed: true, signed_out: true, offer_ready: true, answer_ready: true, ice_connected: true, ice_failed: true,
  media_failed: true, ack_timeout: true, resume_timeout: true,
}
export const EVENTS = Object.keys(EVENT_TYPES) as readonly EventType[]

export type NoticeCode =
  | 'call_failed' | 'media_failed' | 'reconnecting_media' | 'hold_failed' | 'resume_failed' | 'transfer_failed' | 'park_failed' | 'parked'
export interface Notice { code: NoticeCode; error?: FailureCode; sip_status?: number; slot?: string | null; what?: string }

export type Effect =
  | { kind: 'send'; call: string; op: Op; message: Outgoing }
  | { kind: 'peer_create'; call: string; ice?: IceConfig }
  | { kind: 'peer_offer'; call: string; iceRestart: boolean }
  | { kind: 'peer_answer'; call: string }
  | { kind: 'peer_remote'; call: string; type: 'offer' | 'pranswer' | 'answer'; sdp: string }
  | { kind: 'peer_direction'; call: string; direction: Direction }
  | { kind: 'peer_mute'; call: string; muted: boolean }
  | { kind: 'peer_dtmf'; call: string; digits: string }
  | { kind: 'peer_close'; call: string }
  /** The gateway's re-offer: set it, answer it, and ack with the answer. */
  | { kind: 'answer_reoffer'; call: string; sdp: string }
  | { kind: 'ringtone'; call: string; tone: 'ring' | 'ringback' | 'off' }
  | { kind: 'timer'; call: string; timer: 'resume'; ms: number }
  | { kind: 'timer_cancel'; call: string; timer: 'resume' }
  | { kind: 'notice'; call: string; notice: Notice }
  /** The device was signed out: its key must be wiped (the engine waits for any emergency call to end first). */
  | { kind: 'wipe'; call: string }
  | { kind: 'ended'; call: string; reason: EndReason }

export interface Step { readonly call: Call; readonly effects: readonly Effect[] }

// ---- making calls ----

/** An outgoing call to `to` (already routed: route() said voip or voip911). */
export function dial(o: { id: string; to: string; emergency: boolean; ice?: IceConfig }): Step {
  const call: Call = { id: o.id, direction: 'out', state: 'dialing', remote: { number: o.to }, emergency: o.emergency, muted: false, target: { to: o.to }, making: 'call', restart: false }
  return { call, effects: [{ kind: 'peer_create', call: o.id, ice: o.ice }, { kind: 'peer_offer', call: o.id, iceRestart: false }] }
}

/** Picking up the call parked in `slot`. */
export function pickup(o: { id: string; slot: string; ice?: IceConfig }): Step {
  const call: Call = { id: o.id, direction: 'out', state: 'dialing', remote: { number: o.slot }, emergency: false, muted: false, target: { slot: o.slot }, making: 'pickup', restart: false }
  return { call, effects: [{ kind: 'peer_create', call: o.id, ice: o.ice }, { kind: 'peer_offer', call: o.id, iceRestart: false }] }
}

/** An incoming call: the gateway's `ring`. */
export function ring(body: Ring['body']): Step {
  const call: Call = { id: body.call_id, direction: 'in', state: 'ringing_in', remote: { ...body.from }, emergency: false, muted: false, restart: false }
  return {
    call,
    effects: [
      { kind: 'peer_create', call: call.id, ice: body.ice },
      { kind: 'peer_remote', call: call.id, type: 'offer', sdp: body.sdp },
      { kind: 'ringtone', call: call.id, tone: 'ring' },
    ],
  }
}

// ---- helpers ----

type Of<K extends EventType> = Extract<Event, { type: K }>
type Handlers = { readonly [K in EventType]?: (c: Call, e: Of<K>) => Step }

const stay = (c: Call): Step => ({ call: c, effects: [] })
const to = (c: Call, patch: Partial<Call>, ...effects: Effect[]): Step => ({ call: { ...c, ...patch }, effects })
const notice = (c: Call, n: Notice): Effect => ({ kind: 'notice', call: c.id, notice: n })
const send = (c: Call, op: Op, message: Outgoing): Effect => ({ kind: 'send', call: c.id, op, message })
const tone = (c: Call, t: 'ring' | 'ringback' | 'off'): Effect => ({ kind: 'ringtone', call: c.id, tone: t })
const direction = (c: Call, d: Direction): Effect => ({ kind: 'peer_direction', call: c.id, direction: d })
const remote = (c: Call, type: 'offer' | 'pranswer' | 'answer', sdp: string): Effect => ({ kind: 'peer_remote', call: c.id, type, sdp })
const cancelTimer = (c: Call): Effect => ({ kind: 'timer_cancel', call: c.id, timer: 'resume' })
const sdpOf = (r: AckResult): string | undefined => ('sdp' in r ? r.sdp : undefined)

/** The call is over: everything stops. */
function end(c: Call, reason: EndReason, ...first: Effect[]): Step {
  return {
    call: { ...c, state: 'ended', reason, making: undefined, pending: undefined },
    effects: [...first, tone(c, 'off'), { kind: 'peer_close', call: c.id }, cancelTimer(c), { kind: 'ended', call: c.id, reason }],
  }
}

/** The device ends the call: media stops now, and the call is ended once the gateway acks (or cannot). */
function leave(c: Call, op: 'bye' | 'cancel' | 'decline', message: Outgoing, reason: EndReason, ...first: Effect[]): Step {
  return {
    call: { ...c, state: 'ending', pending: op, making: undefined, reason },
    effects: [...first, send(c, op, message), tone(c, 'off'), { kind: 'peer_close', call: c.id }, cancelTimer(c)],
  }
}
const bye = (c: Call, reason: 'hung_up' | 'failed', ...first: Effect[]): Step =>
  leave(c, 'bye', { type: 'bye', body: { call_id: c.id, reason } }, reason, ...first)
const cancel = (c: Call, reason: EndReason, ...first: Effect[]): Step => leave(c, 'cancel', { type: 'cancel', body: { call_id: c.id } }, reason, ...first)
const decline = (c: Call, why: 'busy' | 'decline', reason: EndReason, ...first: Effect[]): Step =>
  leave(c, 'decline', { type: 'decline', body: { call_id: c.id, reason: why } }, reason, ...first)

/** What the gateway's bye means here. */
function byeReason(c: Call, e: Of<'bye'>): EndReason {
  if (e.reason === undefined || e.reason === 'hung_up' || e.reason === 'remote_hung_up') return 'remote_hung_up'
  if (e.reason === 'transferred' && c.state === 'parking') return 'parked'
  return e.reason
}

/** The outgoing call's own message (call or pickup) with its SDP. */
function setup(c: Call, sdp: string): { op: 'call' | 'pickup'; message: Outgoing } {
  const t = c.target as { to: string } | { slot: string }
  return 'slot' in t ? { op: 'pickup', message: { type: 'pickup', body: { call_id: c.id, slot: t.slot, sdp } } } : { op: 'call', message: { type: 'call', body: { call_id: c.id, to: t.to, sdp } } }
}

const restartIce = (c: Call): Step =>
  to(c, { making: 'ice_restart', restart: false }, { kind: 'peer_offer', call: c.id, iceRestart: true }, notice(c, { code: 'reconnecting_media' }))

const reoffer = (c: Call, purpose: 'hold' | 'resume' | 'ice_restart', sdp: string): Step =>
  to(c, { making: undefined, pending: purpose }, send(c, purpose, { type: 'reoffer', body: { call_id: c.id, sdp, purpose } }))

/** Handlers every live state shares. */
const common: Handlers = {
  mute: (c, e) => (e.muted === c.muted ? stay(c) : to(c, { muted: e.muted }, { kind: 'peer_mute', call: c.id, muted: e.muted })),
  signed_out: (c) => (c.emergency ? stay(c) : end(c, 'signed_out', { kind: 'wipe', call: c.id })),
  session_lost: (c) => (c.emergency ? stay(c) : to(c, {}, { kind: 'timer', call: c.id, timer: 'resume', ms: RESUME_GRACE_MS })),
  resume_timeout: (c) => (c.emergency ? stay(c) : end(c, 'lost')),
  bye: (c, e) => end(c, byeReason(c, e), ...(e.reason === 'failed' ? [notice(c, { code: 'call_failed', sip_status: e.sip_status })] : [])),
}

/** A new session's ready: the gateway holds no such call (none: it ended), or holds it (listed). */
const resumedThen = (listed: (c: Call, s: Exclude<ResumedState, 'none'>) => Step) => (c: Call, e: Of<'session_resumed'>): Step => {
  if (e.state === 'none') return end(c, 'lost')
  const s = listed(c, e.state)
  return { call: s.call, effects: [cancelTimer(c), ...s.effects] }
}

/** A call being set up whose answer a lost session may have carried: without its SDP there is no audio, so it ends clearly. */
const missedAnswer = (c: Call): Step => bye(c, 'failed', notice(c, { code: 'call_failed', error: 'lost' }))

const answeredCall = (c: Call, e: Of<'answered'>): Step => to(c, { state: 'active', pending: undefined }, tone(c, 'off'), remote(c, 'answer', e.sdp))

function earlyMedia(c: Call, sdp: string | undefined): Step {
  return sdp === undefined ? to(c, { state: 'early', pending: undefined }, tone(c, 'ringback')) : to(c, { state: 'early', pending: undefined }, tone(c, 'off'), remote(c, 'pranswer', sdp))
}

/** Transfer and park: allowed while active or held, with nothing else in flight. */
const handOff = (c: Call, state: 'transferring' | 'parking', op: 'transfer' | 'park', message: Outgoing): Step =>
  c.making !== undefined || c.pending !== undefined
    ? stay(c)
    : to(c, { state, pending: op, before: c.state as 'active' | 'held', parkedSlot: undefined }, send(c, op, message))

const handOffs: Handlers = {
  transfer: (c, e) => handOff(c, 'transferring', 'transfer', { type: 'transfer', body: { call_id: c.id, to: e.to } }),
  attend: (c, e) => handOff(c, 'transferring', 'transfer', { type: 'transfer', body: { call_id: c.id, replaces: e.replaces } }),
  park: (c) => handOff(c, 'parking', 'park', { type: 'park', body: { call_id: c.id } }),
  reoffer: (c, e) => to(c, {}, { kind: 'answer_reoffer', call: c.id, sdp: e.sdp }),
}

/** A handed-off call's request failed: back where it was. */
const back = (c: Call, code: 'transfer_failed' | 'park_failed', extra: Omit<Notice, 'code'> = {}): Step =>
  to(c, { state: c.before as 'active' | 'held', pending: undefined, before: undefined }, notice(c, { code, ...extra }))

/** Settles an ack for the call's pending request; an ack for anything else (late, or already settled) changes nothing. */
const forPending = <E extends Of<'ack_ok'> | Of<'ack_error'> | Of<'ack_timeout'>>(f: (c: Call, e: E) => Step) => (c: Call, e: E): Step =>
  e.op === c.pending ? f(c, e) : stay(c)

// ---- the table ----

export const TRANSITIONS: { readonly [S in StateName]: Handlers } = {
  dialing: {
    ...common,
    offer_ready: (c, e) => {
      if (c.making === undefined) return stay(c)
      const s = setup(c, e.sdp)
      return to(c, { making: undefined, pending: s.op, local: e.sdp }, send(c, s.op, s.message))
    },
    ack_ok: forPending((c) => to(c, { state: 'ringing_out', pending: undefined })),
    ack_error: forPending((c, e) =>
      // `lost`: the gateway may hold the call; the next session says. An emergency call also waits through `offline`.
      e.code === 'lost' || (e.code === 'offline' && c.emergency) ? stay(c) : end(c, 'failed', notice(c, { code: 'call_failed', error: e.code, sip_status: e.sip_status }))),
    ack_timeout: forPending((c) => (c.emergency ? stay(c) : cancel(c, 'failed', notice(c, { code: 'call_failed', error: 'timeout' })))),
    progress: (c, e) => (e.state === 'early' ? earlyMedia(c, e.sdp) : to(c, { state: 'ringing_out', pending: undefined }, ...(e.state === 'ringing' ? [tone(c, 'ringback')] : []))),
    answered: answeredCall,
    hangup: (c) => (c.pending === undefined ? end(c, 'hung_up') : cancel(c, 'hung_up')),
    media_failed: (c, e) => end(c, 'failed', notice(c, { code: 'media_failed', what: e.what })),
    session_resumed: (c, e) => {
      if (c.pending === undefined) return to(c, {}, cancelTimer(c)) // nothing sent yet: the offer goes to the new session
      if (e.state === 'none') {
        // The gateway never got the call (or it was lost on the way): send it again on this session.
        const s = setup(c, c.local as string)
        return to(c, { pending: s.op }, cancelTimer(c), send(c, s.op, s.message))
      }
      if (e.state === 'active') return missedAnswer(c)
      return to(c, { state: 'ringing_out', pending: undefined }, cancelTimer(c), ...(e.state === 'ringing' ? [tone(c, 'ringback')] : []))
    },
  },
  ringing_out: {
    ...common,
    progress: (c, e) => (e.state === 'early' ? earlyMedia(c, e.sdp) : e.state === 'ringing' ? to(c, {}, tone(c, 'ringback')) : stay(c)),
    answered: answeredCall,
    hangup: (c) => cancel(c, 'hung_up'),
    session_resumed: resumedThen((c, s) => (s === 'active' ? missedAnswer(c) : stay(c))),
  },
  early: {
    ...common,
    progress: (c, e) => (e.state === 'early' && e.sdp !== undefined ? to(c, {}, remote(c, 'pranswer', e.sdp)) : stay(c)),
    answered: answeredCall,
    hangup: (c) => cancel(c, 'hung_up'),
    dtmf: (c, e) => to(c, {}, { kind: 'peer_dtmf', call: c.id, digits: e.digits }),
    session_resumed: resumedThen((c, s) => (s === 'active' ? missedAnswer(c) : stay(c))),
  },
  ringing_in: {
    ...common,
    answer: (c) => to(c, { state: 'answering', making: 'answer' }, tone(c, 'off'), { kind: 'peer_answer', call: c.id }),
    decline: (c, e) => decline(c, e.reason, 'declined'),
    hangup: (c) => decline(c, 'decline', 'declined'),
    cancel: (c, e) => end(c, e.reason),
    media_failed: (c, e) => decline(c, 'busy', 'failed', notice(c, { code: 'media_failed', what: e.what })),
    session_resumed: resumedThen(stay),
  },
  answering: {
    ...common,
    answer_ready: (c, e) =>
      c.making === undefined ? stay(c) : to(c, { making: undefined, pending: 'answer', local: e.sdp }, send(c, 'answer', { type: 'answer', body: { call_id: c.id, sdp: e.sdp } })),
    ack_ok: forPending((c) => to(c, { state: 'active', pending: undefined })),
    ack_error: forPending((c, e) =>
      e.code === 'lost' ? stay(c) : e.code === 'call_gone' ? end(c, 'caller_gone') : end(c, 'failed', notice(c, { code: 'call_failed', error: e.code, sip_status: e.sip_status }))),
    ack_timeout: forPending((c) => bye(c, 'failed', notice(c, { code: 'call_failed', error: 'timeout' }))),
    cancel: (c, e) => end(c, e.reason),
    hangup: (c) => (c.pending === undefined ? decline(c, 'decline', 'declined') : bye(c, 'hung_up')),
    media_failed: (c, e) => decline(c, 'busy', 'failed', notice(c, { code: 'media_failed', what: e.what })),
    session_resumed: resumedThen((c, s) => {
      if (s === 'active') return to(c, { state: 'active', pending: undefined })
      // Still ringing there: the answer did not arrive. Send it again (or, while it is still being made, it goes to this session).
      return c.pending === undefined ? stay(c) : to(c, {}, send(c, 'answer', { type: 'answer', body: { call_id: c.id, sdp: c.local as string } }))
    }),
  },
  active: {
    ...common,
    ...handOffs,
    hangup: (c) => bye(c, 'hung_up'),
    hold: (c) =>
      c.making !== undefined || c.pending !== undefined
        ? stay(c)
        : to(c, { state: 'holding', making: 'hold', restart: false }, direction(c, 'sendonly'), { kind: 'peer_offer', call: c.id, iceRestart: c.restart }),
    dtmf: (c, e) => to(c, {}, { kind: 'peer_dtmf', call: c.id, digits: e.digits }),
    ice_failed: (c) => (c.making === 'ice_restart' || c.pending === 'ice_restart' ? bye(c, 'failed', notice(c, { code: 'media_failed', what: 'ice' })) : restartIce(c)),
    ice_connected: (c) => (c.restart ? to(c, { restart: false }) : stay(c)),
    offer_ready: (c, e) => (c.making === 'ice_restart' ? reoffer(c, 'ice_restart', e.sdp) : stay(c)),
    ack_ok: forPending((c, e) => {
      const sdp = sdpOf(e.result)
      return sdp === undefined ? bye(c, 'failed', notice(c, { code: 'media_failed', what: 'ice' })) : to(c, { pending: undefined }, remote(c, 'answer', sdp))
    }),
    ack_error: forPending((c, e) =>
      // No session to restart on: the next one restarts it. Refused: the call cannot recover, so it ends clearly.
      e.code === 'lost' || e.code === 'offline' ? to(c, { pending: undefined, restart: true }) : bye(c, 'failed', notice(c, { code: 'media_failed', what: 'ice', error: e.code }))),
    ack_timeout: forPending((c) => bye(c, 'failed', notice(c, { code: 'media_failed', what: 'ice', error: 'timeout' }))),
    media_failed: (c, e) => bye(c, 'failed', notice(c, { code: 'media_failed', what: e.what })),
    session_resumed: resumedThen((c) => (c.restart && c.making === undefined && c.pending === undefined ? restartIce(c) : stay(c))),
  },
  holding: {
    ...common,
    hangup: (c) => bye(c, 'hung_up'),
    offer_ready: (c, e) => (c.making === 'hold' ? reoffer(c, 'hold', e.sdp) : stay(c)),
    ack_ok: forPending((c, e) => {
      const sdp = sdpOf(e.result)
      return sdp === undefined ? holdFailed(c, {}) : to(c, { state: 'held', pending: undefined }, remote(c, 'answer', sdp))
    }),
    ack_error: forPending((c, e) => holdFailed(c, { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => holdFailed(c, { error: 'timeout' })),
    media_failed: (c, e) => holdFailed(c, { what: e.what }),
    ice_failed: (c) => to(c, { restart: true }),
    session_resumed: resumedThen(stay),
  },
  held: {
    ...common,
    ...handOffs,
    hangup: (c) => bye(c, 'hung_up'),
    resume: (c) => to(c, { state: 'resuming', making: 'resume', restart: false }, direction(c, 'sendrecv'), { kind: 'peer_offer', call: c.id, iceRestart: c.restart }),
    ice_failed: (c) => to(c, { restart: true }),
    session_resumed: resumedThen(stay),
  },
  resuming: {
    ...common,
    hangup: (c) => bye(c, 'hung_up'),
    offer_ready: (c, e) => (c.making === 'resume' ? reoffer(c, 'resume', e.sdp) : stay(c)),
    ack_ok: forPending((c, e) => {
      const sdp = sdpOf(e.result)
      return sdp === undefined ? resumeFailed(c, {}) : to(c, { state: 'active', pending: undefined }, remote(c, 'answer', sdp))
    }),
    ack_error: forPending((c, e) => resumeFailed(c, { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => resumeFailed(c, { error: 'timeout' })),
    media_failed: (c, e) => resumeFailed(c, { what: e.what }),
    ice_failed: (c) => to(c, { restart: true }),
    session_resumed: resumedThen(stay),
  },
  transferring: {
    ...common,
    reoffer: handOffs.reoffer,
    hangup: (c) => bye(c, 'hung_up'),
    ack_ok: forPending((c) => to(c, { pending: undefined })),
    ack_error: forPending((c, e) => back(c, 'transfer_failed', { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => back(c, 'transfer_failed', { error: 'timeout' })),
    transfer_progress: (c, e) => (e.status === 'failed' ? back(c, 'transfer_failed', { sip_status: e.sip_status }) : stay(c)),
    // Still held there: the transfer did not happen, or its outcome was lost with the session. Back, so the user can try again.
    session_resumed: resumedThen((c) => (c.pending === undefined ? stay(c) : back(c, 'transfer_failed', { error: 'lost' }))),
  },
  parking: {
    ...common,
    reoffer: handOffs.reoffer,
    hangup: (c) => bye(c, 'hung_up'),
    ack_ok: forPending((c, e) => {
      const slot = 'slot' in e.result ? e.result.slot : null
      return to(c, { pending: undefined, parkedSlot: slot }, notice(c, { code: 'parked', slot }))
    }),
    ack_error: forPending((c, e) => back(c, 'park_failed', { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => back(c, 'park_failed', { error: 'timeout' })),
    session_resumed: resumedThen((c) => (c.pending === undefined ? stay(c) : back(c, 'park_failed', { error: 'lost' }))),
  },
  ending: {
    ack_ok: forPending((c) => end(c, c.reason as EndReason)),
    ack_error: forPending((c) => end(c, c.reason as EndReason)),
    ack_timeout: forPending((c) => end(c, c.reason as EndReason)),
    bye: (c) => end(c, c.reason as EndReason),
    cancel: (c) => end(c, c.reason as EndReason),
    session_lost: (c) => end(c, c.reason as EndReason),
    // The device canceled, and the far end answered anyway: hang it up.
    answered: (c) => (c.pending === 'cancel' ? to(c, { pending: 'bye' }, send(c, 'bye', { type: 'bye', body: { call_id: c.id, reason: 'hung_up' } })) : stay(c)),
    signed_out: (c) => (c.emergency ? stay(c) : end(c, c.reason as EndReason, { kind: 'wipe', call: c.id })),
  },
  ended: {},
}

function holdFailed(c: Call, n: Omit<Notice, 'code'>): Step {
  return to(c, { state: 'active', making: undefined, pending: undefined }, direction(c, 'sendrecv'), notice(c, { code: 'hold_failed', ...n }))
}

function resumeFailed(c: Call, n: Omit<Notice, 'code'>): Step {
  return to(c, { state: 'held', making: undefined, pending: undefined }, direction(c, 'sendonly'), notice(c, { code: 'resume_failed', ...n }))
}

/** One event: the call's next state and what to do. A pair the table does not list leaves the call as it is, with no effects. */
export function step(c: Call, e: Event): Step {
  const h = TRANSITIONS[c.state][e.type] as ((c: Call, e: Event) => Step) | undefined
  return h === undefined ? stay(c) : h(c, e)
}

/** A call the gateway knows about, for connect.resume: not over, not being ended, and not an outgoing call whose setup was never sent. */
export const resumable = (c: Call): boolean => c.state !== 'ended' && c.state !== 'ending' && !(c.state === 'dialing' && c.pending === undefined)
