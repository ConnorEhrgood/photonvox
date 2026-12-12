// The call state machine (docs/A1-PLAN.md §11.3): pure. step(call, event) → {call, effects}, and the engine (engine.ts) carries the effects
// out: messages to the gateway, peer operations, tones, timers, notices. CRITICAL: 100% lines and branches; test/machine.test.ts walks
// every (state, event) pair against TRANSITIONS and checks the properties below on each.
//
// Properties:
// - `ended` never transitions again;
// - every effect names this call, and every message it sends carries this call's id;
// - `signed_out` ends every call and requests the wipe, except an emergency call, which ends only on `bye`, the user's hangup or a media
//   failure (D15). Nothing about the session ends one either: not a lost session, the 30 s grace, a new session that no longer holds it
//   (the gateway restarted: its media may still flow, §10.9), one that missed its `answered`, nor a refused microphone.
// - An emergency call the user hangs up still owes the gateway its bye (or cancel) across a lost session: the gateway keeps the call until it
//   hears one (§10.4), so the next session that holds it hears it again.
// - An emergency call is never transferred nor parked: the PSAP is never handed to another phone or the lot.
// - A park's slot reaches the user: FreeSWITCH's bye (`transferred`) comes before the park's ack, and the call waits in `ending` for the
//   ack, its media stopped, then ends as parked with the ack's slot (null when the ack fails or never comes). A hangup while the park is
//   out waits for the park's answer the same way, and sends its bye only if the park did not take the call.
// - A transfer's ack is its result (the gateway acks only once FreeSWITCH reports it, §10.6 as built): a failure takes the call back to
//   where it was; a bye other than `transferred` while the result is awaited means the transfer failed and the call is gone, and the user
//   is told both (`transfer_failed` with `call_gone`).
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
/** How long an emergency call waits for a session before the UI is told to say "call 911 from another phone" (it still goes if one comes). */
export const EMERGENCY_WAIT_MS = 10_000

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
  /** Early media's SDP (a 183's), which is FreeSWITCH's answer too: an emergency call whose `answered` was lost takes it as the answer. */
  readonly early?: string
  /** An emergency call that went on without the microphone: it receives audio only. */
  readonly microphone?: false
  /** An emergency call the gateway no longer holds (it restarted): media may still flow, but nothing can be asked of the gateway for it. */
  readonly orphan?: true
  /** An emergency call whose setup found no session: the gateway never heard it, so a hangup owes it nothing (the next session sends it). */
  readonly unsent?: true
  /** Why it ended, or will end once its bye, cancel or decline is acked (or, waiting in `ending` for its park's ack, once that ack comes). */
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
  // emergency calls only, which these never end:
  | 'no_microphone' // the call goes on without the microphone: the PSAP cannot hear the caller, but has the call-back number and address
  | 'emergency_waiting' // the call waits for a session with the gateway, and is sent when one comes
  | 'emergency_no_line' // still no session after EMERGENCY_WAIT_MS: tell the caller to call 911 from another phone (it still goes if one comes)
  | 'control_lost' // the gateway no longer holds the call (it restarted): the media may still flow, but hold, transfer and park cannot work
export interface Notice { code: NoticeCode; error?: FailureCode; sip_status?: number; slot?: string | null; what?: string }

export type Effect =
  | { kind: 'send'; call: string; op: Op; message: Outgoing }
  | { kind: 'peer_create'; call: string; ice?: IceConfig }
  | { kind: 'peer_offer'; call: string; iceRestart: boolean; microphone?: false }
  | { kind: 'peer_answer'; call: string }
  | { kind: 'peer_remote'; call: string; type: 'offer' | 'pranswer' | 'answer'; sdp: string }
  | { kind: 'peer_direction'; call: string; direction: Direction }
  | { kind: 'peer_mute'; call: string; muted: boolean }
  | { kind: 'peer_dtmf'; call: string; digits: string }
  | { kind: 'peer_close'; call: string }
  /** The gateway's re-offer: set it, answer it, and ack with the answer. */
  | { kind: 'answer_reoffer'; call: string; sdp: string }
  | { kind: 'ringtone'; call: string; tone: 'ring' | 'ringback' | 'off' }
  /** The call waits for a session: the gateway's 30 s grace, or the 10 s an emergency call waits before the UI says to use another phone. */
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
/** Hanging up. An orphaned emergency call ends here at once: its gateway no longer holds it, so there is no one to tell. */
const bye = (c: Call, reason: 'hung_up' | 'failed', ...first: Effect[]): Step =>
  c.orphan ? end(c, reason, ...first) : leave(c, 'bye', { type: 'bye', body: { call_id: c.id, reason } }, reason, ...first)
const cancel = (c: Call, reason: EndReason, ...first: Effect[]): Step => leave(c, 'cancel', { type: 'cancel', body: { call_id: c.id } }, reason, ...first)
const decline = (c: Call, why: 'busy' | 'decline', reason: EndReason, ...first: Effect[]): Step =>
  leave(c, 'decline', { type: 'decline', body: { call_id: c.id, reason: why } }, reason, ...first)

/** What the gateway's bye means here. */
function byeReason(c: Call, e: Of<'bye'>): EndReason {
  if (e.reason === undefined || e.reason === 'hung_up' || e.reason === 'remote_hung_up') return 'remote_hung_up'
  if (e.reason === 'transferred' && c.state === 'parking') return 'parked'
  return e.reason
}

/** The gateway's bye: the call is over. */
const byeFromGateway = (c: Call, e: Of<'bye'>): Step =>
  end(c, byeReason(c, e), ...(e.reason === 'failed' ? [notice(c, { code: 'call_failed', sip_status: e.sip_status })] : []))

/** The call is over as parked, in `slot` (null: the gateway could not tell, or its answer was lost). */
const parked = (c: Call, slot: string | null): Step => end({ ...c, parkedSlot: slot }, 'parked', notice(c, { code: 'parked', slot }))

/**
 * The call waits in `ending` for its park's answer, its media stopped (`pending: park`), because:
 * - `parked`: FreeSWITCH hung up the parked leg as soon as it took the park, before the gateway found the slot, which the ack brings
 *   (the gateway tells that bye at once, §10.6); or
 * - `hung_up`: the user hung up while the park was out. The answer says whether the park took the call (it is parked, slot and all) or
 *   the bye must still go.
 */
const awaitPark = (c: Call, reason: 'parked' | 'hung_up'): Step =>
  to(c, { state: 'ending', reason, before: undefined }, tone(c, 'off'), { kind: 'peer_close', call: c.id }, cancelTimer(c))

/** The device's bye of a call it already left (its media stopped). */
const hangUp = (c: Call): Effect => send(c, 'bye', { type: 'bye', body: { call_id: c.id, reason: 'hung_up' } })

/** The park's ack, while the call waits for it in `ending`: parked in `slot`. A user who hung up meanwhile still sends the bye, in case
 *  FreeSWITCH has not hung up the parked leg yet; the call ends as parked once it is acked. */
const parkAnswered = (c: Call, slot: string | null): Step =>
  c.reason === 'parked' ? parked(c, slot) : to(c, { pending: 'bye', reason: 'parked', parkedSlot: slot }, notice(c, { code: 'parked', slot }), hangUp(c))

/** No park's answer (an error, a timeout, a lost session): parked in a slot it cannot tell, or, hung up, the bye goes now. */
const parkUnanswered = (c: Call): Step => (c.reason === 'parked' ? parked(c, null) : to(c, { pending: 'bye' }, hangUp(c)))

/** An ending call is over: parked, when FreeSWITCH's bye came while it waited for its park's ack (whose slot is then unknown), else for
 *  its reason. */
const over = (c: Call): Step => (c.pending === 'park' && c.reason === 'parked' ? parked(c, null) : end(c, c.reason as EndReason))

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
  bye: byeFromGateway,
}

/**
 * An emergency call the gateway no longer holds while it is answered (it restarted or crashed, §10.9): its media may still flow between
 * the device and FreeSWITCH, so it stays up, without in-call control, until the user hangs up or the media fails. Said once.
 */
const orphaned = (c: Call): Step =>
  c.orphan
    ? stay(c)
    : to(c, { orphan: true, ...(c.before === undefined ? {} : { state: c.before, before: undefined, pending: undefined }) }, cancelTimer(c), notice(c, { code: 'control_lost' }))

/** The gateway holds no such call: an ordinary call ended while the device was away; an emergency call goes on. */
const gone = (c: Call): Step => (c.emergency ? orphaned(c) : end(c, 'lost'))

/** The setup message (call or pickup) sent again with the same offer, to a gateway that never heard it or no longer holds it. */
function sendAgain(c: Call, patch: Partial<Call>, ...first: Effect[]): Step {
  const s = setup(c, c.local as string)
  return to(c, { ...patch, pending: s.op, unsent: undefined }, ...first, send(c, s.op, s.message))
}

/** An emergency call being set up that the gateway no longer holds (it restarted, or the call failed while the device was away): dialed again. */
const redial = (c: Call): Step => (c.emergency ? sendAgain(c, { state: 'dialing', early: undefined }, cancelTimer(c)) : end(c, 'lost'))

/** A new session's ready: the gateway holds no such call (none), or holds it (listed, and the call's resume timer stops). */
const resumedThen = (listed: (c: Call, s: Exclude<ResumedState, 'none'>) => Step, none: (c: Call) => Step = gone) => (c: Call, e: Of<'session_resumed'>): Step => {
  if (e.state === 'none') return none(c)
  const s = listed(c, e.state)
  return { call: s.call, effects: [cancelTimer(c), ...s.effects] }
}

/**
 * A call being set up that the gateway answered while the device was away: the `answered`, and its SDP, went with the session. An ordinary
 * call would stay silent, so it ends clearly. An emergency call is never hung up by the device: early media's SDP is FreeSWITCH's answer
 * (its 183 and 200 carry the same SDP), and without one an ICE restart's re-offer asks the gateway for a fresh answer.
 */
function missedAnswer(c: Call): Step {
  if (!c.emergency) return bye(c, 'failed', notice(c, { code: 'call_failed', error: 'lost' }))
  const answered = { state: 'active', pending: undefined, early: undefined } as const
  if (c.early !== undefined) return to(c, answered, tone(c, 'off'), remote(c, 'answer', c.early))
  return to(c, { ...answered, making: 'ice_restart', restart: false }, tone(c, 'off'), { kind: 'peer_offer', call: c.id, iceRestart: true }, notice(c, { code: 'reconnecting_media' }))
}

/**
 * An emergency call whose setup found no session (`offline`: never sent) or lost it (`lost`: the gateway may hold it): it waits for the next
 * session, and the UI is told at once, then again after EMERGENCY_WAIT_MS (resume_timeout) to say "call 911 from another phone".
 */
const waiting = (c: Call, unsent: boolean): Step =>
  to(c, unsent ? { unsent: true } : {}, notice(c, { code: 'emergency_waiting' }), { kind: 'timer', call: c.id, timer: 'resume', ms: EMERGENCY_WAIT_MS })

const answeredCall = (c: Call, e: Of<'answered'>): Step => to(c, { state: 'active', pending: undefined }, tone(c, 'off'), remote(c, 'answer', e.sdp))

function earlyMedia(c: Call, sdp: string | undefined): Step {
  return sdp === undefined ? to(c, { state: 'early', pending: undefined }, tone(c, 'ringback')) : to(c, { state: 'early', pending: undefined, early: sdp }, tone(c, 'off'), remote(c, 'pranswer', sdp))
}

/** Transfer and park: allowed while active or held, with nothing else in flight. Never an emergency call (D15: the PSAP stays with it). */
const handOff = (c: Call, state: 'transferring' | 'parking', op: 'transfer' | 'park', message: Outgoing): Step =>
  c.emergency || c.making !== undefined || c.pending !== undefined
    ? stay(c)
    : to(c, { state, pending: op, before: c.state as 'active' | 'held', parkedSlot: undefined }, send(c, op, message))

const handOffs: Handlers = {
  transfer: (c, e) => handOff(c, 'transferring', 'transfer', { type: 'transfer', body: { call_id: c.id, to: e.to } }),
  attend: (c, e) => handOff(c, 'transferring', 'transfer', { type: 'transfer', body: { call_id: c.id, replaces: e.replaces } }),
  park: (c) => handOff(c, 'parking', 'park', { type: 'park', body: { call_id: c.id } }),
  reoffer: (c, e) => to(c, {}, { kind: 'answer_reoffer', call: c.id, sdp: e.sdp }),
}

/**
 * The gateway's bye while a transfer's result is awaited: `transferred`, the transfer took the call; any other, the call is gone without
 * the transfer (the gateway holds FreeSWITCH's bye until the result, so this bye is the failure's): it ends for its reason, and the
 * notice says the transfer failed with the call already gone.
 */
const transferBye = (c: Call, e: Of<'bye'>): Step =>
  c.pending !== 'transfer' || e.reason === 'transferred'
    ? byeFromGateway(c, e)
    : end(c, byeReason(c, e), notice(c, { code: 'transfer_failed', error: 'call_gone', sip_status: e.sip_status }))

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
      // `lost`: the gateway may hold the call; the next session says. An emergency call also waits through `offline`, and the UI is told.
      c.emergency && (e.code === 'lost' || e.code === 'offline') ? waiting(c, e.code === 'offline')
        : e.code === 'lost' ? stay(c) : end(c, 'failed', notice(c, { code: 'call_failed', error: e.code, sip_status: e.sip_status }))),
    ack_timeout: forPending((c) => (c.emergency ? stay(c) : cancel(c, 'failed', notice(c, { code: 'call_failed', error: 'timeout' })))),
    resume_timeout: (c) => (c.emergency ? to(c, {}, notice(c, { code: 'emergency_no_line' })) : end(c, 'lost')),
    progress: (c, e) => (e.state === 'early' ? earlyMedia(c, e.sdp) : to(c, { state: 'ringing_out', pending: undefined }, ...(e.state === 'ringing' ? [tone(c, 'ringback')] : []))),
    answered: answeredCall,
    // Nothing sent yet, or an emergency call the gateway never heard: nothing to cancel.
    hangup: (c) => (c.pending === undefined || c.unsent === true ? end(c, 'hung_up') : cancel(c, 'hung_up')),
    // An emergency call goes on without a microphone it cannot have (refused, missing or busy): it is offered again, to receive audio only.
    media_failed: (c, e) =>
      c.emergency && e.what === 'microphone' && c.microphone === undefined
        ? to(c, { microphone: false }, notice(c, { code: 'no_microphone' }), { kind: 'peer_offer', call: c.id, iceRestart: false, microphone: false })
        : end(c, 'failed', notice(c, { code: 'media_failed', what: e.what })),
    session_resumed: (c, e) => {
      if (c.pending === undefined) return to(c, {}, cancelTimer(c)) // nothing sent yet: the offer goes to the new session
      // The gateway never got the call (or it was lost on the way): send it again on this session.
      if (e.state === 'none') return sendAgain(c, {}, cancelTimer(c))
      if (e.state === 'active') {
        const s = missedAnswer(c)
        return { call: s.call, effects: [cancelTimer(c), ...s.effects] }
      }
      return to(c, { state: 'ringing_out', pending: undefined }, cancelTimer(c), ...(e.state === 'ringing' ? [tone(c, 'ringback')] : []))
    },
  },
  ringing_out: {
    ...common,
    progress: (c, e) => (e.state === 'early' ? earlyMedia(c, e.sdp) : e.state === 'ringing' ? to(c, {}, tone(c, 'ringback')) : stay(c)),
    answered: answeredCall,
    hangup: (c) => cancel(c, 'hung_up'),
    session_resumed: resumedThen((c, s) => (s === 'active' ? missedAnswer(c) : stay(c)), redial),
  },
  early: {
    ...common,
    progress: (c, e) => (e.state === 'early' && e.sdp !== undefined ? to(c, { early: e.sdp }, remote(c, 'pranswer', e.sdp)) : stay(c)),
    answered: answeredCall,
    hangup: (c) => cancel(c, 'hung_up'),
    dtmf: (c, e) => to(c, {}, { kind: 'peer_dtmf', call: c.id, digits: e.digits }),
    session_resumed: resumedThen((c, s) => (s === 'active' ? missedAnswer(c) : stay(c)), redial),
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
    bye: transferBye,
    reoffer: handOffs.reoffer,
    hangup: (c) => bye(c, 'hung_up'),
    ack_ok: forPending((c) => to(c, { pending: undefined })),
    ack_error: forPending((c, e) => back(c, 'transfer_failed', { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => back(c, 'transfer_failed', { error: 'timeout' })),
    // A failure's progress: while the ack is awaited it brings the result (and a bye that comes first says the call is gone), so the call
    // waits for it; after an ack (a gateway that acked the REFER's 202), the progress is the result.
    transfer_progress: (c, e) => (e.status === 'failed' && c.pending === undefined ? back(c, 'transfer_failed', { sip_status: e.sip_status }) : stay(c)),
    // Still held there: the transfer did not happen, or its outcome was lost with the session. Back, so the user can try again.
    session_resumed: resumedThen((c) => (c.pending === undefined ? stay(c) : back(c, 'transfer_failed', { error: 'lost' }))),
  },
  parking: {
    ...common,
    // The bye of a park whose ack has not come yet: wait for the ack and its slot (once it came, the call ends as parked at once).
    bye: (c, e) => (e.reason === 'transferred' && c.pending === 'park' ? awaitPark(c, 'parked') : byeFromGateway(c, e)),
    reoffer: handOffs.reoffer,
    hangup: (c) => (c.pending === 'park' ? awaitPark(c, 'hung_up') : bye(c, 'hung_up')),
    ack_ok: forPending((c, e) => {
      const slot = 'slot' in e.result ? e.result.slot : null
      return to(c, { pending: undefined, parkedSlot: slot }, notice(c, { code: 'parked', slot }))
    }),
    ack_error: forPending((c, e) => back(c, 'park_failed', { error: e.code, sip_status: e.sip_status })),
    ack_timeout: forPending((c) => back(c, 'park_failed', { error: 'timeout' })),
    // A park the gateway acked whose bye was lost with the session: the call went to the lot.
    session_resumed: resumedThen(
      (c) => (c.pending === undefined ? stay(c) : back(c, 'park_failed', { error: 'lost' })),
      (c) => (c.pending === undefined && !c.emergency ? end(c, 'parked') : gone(c)),
    ),
  },
  ending: {
    // A park's ack carries the slot the call went to (null: the gateway could not tell).
    ack_ok: forPending((c, e) => (c.pending === 'park' ? parkAnswered(c, 'slot' in e.result ? e.result.slot : null) : end(c, c.reason as EndReason))),
    // An emergency call's bye or cancel that found no session is owed: the next session that holds the call hears it again.
    ack_error: forPending((c, e) =>
      c.pending === 'park' ? parkUnanswered(c) : c.emergency && (e.code === 'lost' || e.code === 'offline') ? stay(c) : end(c, c.reason as EndReason)),
    ack_timeout: forPending((c) => (c.pending === 'park' ? parkUnanswered(c) : end(c, c.reason as EndReason))),
    // FreeSWITCH's bye (transferred) of a call hung up while its park was out: the park took it; its ack brings the slot.
    bye: (c, e) => (c.pending === 'park' && c.reason === 'hung_up' && e.reason === 'transferred' ? to(c, { reason: 'parked' }) : over(c)),
    cancel: over,
    session_lost: (c) => (c.emergency ? stay(c) : over(c)),
    session_resumed: (c, e) => (!c.emergency ? stay(c) : e.state === 'none' ? over(c) : owed(c, e.state)),
    // The device canceled, and the far end answered anyway: hang it up.
    answered: (c) => (c.pending === 'cancel' ? to(c, { pending: 'bye' }, hangUp(c)) : stay(c)),
    signed_out: (c) => (c.emergency ? stay(c) : end(c, c.reason as EndReason, { kind: 'wipe', call: c.id })),
  },
  ended: {},
}

/** The bye or cancel an emergency call still owes, sent again to a session that holds the call (a cancel becomes a bye once it is answered). */
function owed(c: Call, s: Exclude<ResumedState, 'none'>): Step {
  if (c.pending === 'cancel' && s !== 'active') return to(c, {}, send(c, 'cancel', { type: 'cancel', body: { call_id: c.id } }))
  return to(c, { pending: 'bye' }, send(c, 'bye', { type: 'bye', body: { call_id: c.id, reason: c.reason === 'failed' ? 'failed' : 'hung_up' } }))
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

/**
 * A call the gateway knows about, for connect.resume: not over, not being ended (except an emergency call whose bye or cancel is owed), not
 * an outgoing call whose setup was never sent, and not an orphaned emergency call.
 */
export const resumable = (c: Call): boolean =>
  c.state !== 'ended' && (c.state !== 'ending' || c.emergency) && c.orphan !== true && !(c.state === 'dialing' && c.pending === undefined)
