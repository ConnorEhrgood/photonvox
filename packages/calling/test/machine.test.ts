// The call state machine (docs/A1-PLAN.md §11.3), the full state x event table: every (state, event) pair TRANSITIONS lists has rows below
// giving the next state and the effects, every pair it does not list leaves the call as it is with no effects (for every sample event and
// every variant of the call), and the machine's properties hold on every pair.
import { describe, expect, it } from 'vitest'
import { EMERGENCY_WAIT_MS, EVENTS, RESUME_GRACE_MS, STATES, TRANSITIONS, dial, pickup, resumable, ring, step } from '../src/core/call/machine'
import type { Call, Effect, Event, EventType, Op, StateName, Step } from '../src/core/call/machine'
import type { FailureCode } from '../src/core/protocol/envelope'

const ID = '6a9e2f14-3b7c-4d18-a5e0-000000000001'
const OTHER = '6a9e2f14-3b7c-4d18-a5e0-000000000002'
const SDP = 'v=0 local'
const SDP2 = 'v=0 remote'

const BASE: Record<StateName, Partial<Call>> = {
  dialing: { direction: 'out', target: { to: '201' }, making: 'call' },
  ringing_out: { direction: 'out', target: { to: '201' }, local: SDP },
  early: { direction: 'out', target: { to: '201' }, local: SDP },
  ringing_in: { direction: 'in' },
  answering: { direction: 'in', making: 'answer' },
  active: { local: SDP },
  holding: { making: 'hold' },
  held: {},
  resuming: { making: 'resume' },
  transferring: { pending: 'transfer', before: 'active' },
  parking: { pending: 'park', before: 'held' },
  ending: { pending: 'bye', reason: 'hung_up' },
  ended: { reason: 'hung_up' },
}

function at(state: StateName, patch: Partial<Call> = {}): Call {
  return { id: ID, direction: 'out', state, remote: { number: '201' }, emergency: false, muted: false, restart: false, ...BASE[state], ...patch }
}

/** A step, in one line: the call's state (reason, making, pending) | each effect. */
function brief(s: Step): string {
  const c = s.call
  const head = `${c.state}${c.reason && c.state !== 'ended' && c.state !== 'ending' ? '' : c.reason ? `(${c.reason})` : ''}` +
    `${c.making ? ` making=${c.making}` : ''}${c.pending ? ` pending=${c.pending}` : ''}`
  return `${head} | ${s.effects.map(effect).join(' ')}`.trimEnd()
}

function effect(e: Effect): string {
  switch (e.kind) {
    case 'send': {
      const b = e.message.body as Record<string, unknown>
      const detail = e.message.type === 'reoffer' ? `.${String(b['purpose'])}`
        : e.message.type === 'decline' || e.message.type === 'bye' ? `.${String(b['reason'])}`
          : e.message.type === 'transfer' ? ('replaces' in b ? '.replaces' : '.to') : ''
      return `send:${e.message.type}${detail}`
    }
    case 'peer_offer': return e.iceRestart ? 'peer_offer:restart' : e.microphone === false ? 'peer_offer:no_microphone' : 'peer_offer'
    case 'peer_remote': return `peer_remote:${e.type}`
    case 'peer_direction': return `peer_direction:${e.direction}`
    case 'peer_mute': return `peer_mute:${String(e.muted)}`
    case 'ringtone': return `tone:${e.tone}`
    case 'notice': return `notice:${e.notice.code}`
    case 'ended': return `ended:${e.reason}`
    default: return e.kind
  }
}

const OFF = 'tone:off peer_close timer_cancel'
const ENDED = (reason: string, first = ''): string => `ended(${reason}) | ${first ? `${first} ` : ''}${OFF} ended:${reason}`
const LEAVING = (reason: string, send: string, first = '', head = ''): string => `ending(${reason})${head} | ${first ? `${first} ` : ''}${send} ${OFF}`

type Row = [StateName, Partial<Call>, Event, string]

const ok = (op: Op, result: object = {}): Event => ({ type: 'ack_ok', op, result: result as never })
const err = (op: Op, code: FailureCode, sip_status?: number): Event => ({ type: 'ack_error', op, code, sip_status })
const late = (op: Op): Event => ({ type: 'ack_timeout', op })
const resumed = (state: 'setup' | 'ringing' | 'active' | 'none'): Event => ({ type: 'session_resumed', state })

/** The common handlers, on one state: mute, signed_out, session_lost, resume_timeout, bye. */
function commonRows(s: StateName, live: string): Row[] {
  return [
    [s, {}, { type: 'mute', muted: true }, `${live} | peer_mute:true`],
    [s, {}, { type: 'mute', muted: false }, `${live} |`],
    [s, { muted: true }, { type: 'mute', muted: false }, `${live} | peer_mute:false`],
    [s, {}, { type: 'signed_out' }, ENDED('signed_out', 'wipe')],
    [s, { emergency: true }, { type: 'signed_out' }, `${live} |`],
    [s, {}, { type: 'session_lost' }, `${live} | timer`],
    [s, { emergency: true }, { type: 'session_lost' }, `${live} |`],
    [s, {}, { type: 'resume_timeout' }, ENDED('lost')],
    [s, { emergency: true }, { type: 'resume_timeout' }, `${live} |`],
    [s, {}, { type: 'bye' }, ENDED('remote_hung_up')],
    [s, {}, { type: 'bye', reason: 'hung_up' }, ENDED('remote_hung_up')],
    [s, { emergency: true }, { type: 'bye', reason: 'remote_hung_up' }, ENDED('remote_hung_up')],
    [s, {}, { type: 'bye', reason: 'failed', sip_status: 503 }, ENDED('failed', 'notice:call_failed')],
    [s, {}, { type: 'bye', reason: 'shutdown' }, ENDED('shutdown')],
  ]
}

/** A call FreeSWITCH's bye ended as parked before the park's ack came: it waits for that ack. */
const AWAITING_SLOT: Partial<Call> = { pending: 'park', reason: 'parked' }
/** A call the user hung up while its park was out: it waits for the park's answer before it sends its bye. */
const HUNG_UP_PARKING: Partial<Call> = { pending: 'park', reason: 'hung_up' }

/** An emergency call that has lost its gateway (it restarted): it stays, and says so once. */
const ORPHANED = (live: string): string => `${live} | timer_cancel notice:control_lost`
const RESTART_FOR_ANSWER = 'active making=ice_restart | timer_cancel tone:off peer_offer:restart notice:reconnecting_media'

const ROWS: Row[] = [
  // ---- dialing: making the offer (making=call), then waiting for the call's ack (pending=call) ----
  // An emergency call's resume timer is its wait for a session (below), not the grace.
  ...commonRows('dialing', 'dialing making=call').filter(([, p, e]) => !(e.type === 'resume_timeout' && p.emergency === true)),
  ['dialing', { emergency: true }, { type: 'resume_timeout' }, 'dialing making=call | notice:emergency_no_line'],
  ['dialing', {}, { type: 'offer_ready', sdp: SDP }, 'dialing pending=call | send:call'],
  ['dialing', { target: { slot: '5901' }, making: 'pickup' }, { type: 'offer_ready', sdp: SDP }, 'dialing pending=pickup | send:pickup'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'offer_ready', sdp: SDP }, 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, ok('call'), 'ringing_out |'],
  ['dialing', { making: undefined, pending: 'call' }, ok('answer'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'not_allowed', 403), ENDED('failed', 'notice:call_failed')],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'lost'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'offline'), ENDED('failed', 'notice:call_failed')],
  ['dialing', { making: undefined, pending: 'call', emergency: true }, err('call', 'offline'), 'dialing pending=call | notice:emergency_waiting timer'],
  ['dialing', { making: undefined, pending: 'call', emergency: true, unsent: true }, { type: 'hangup' }, ENDED('hung_up')],
  ['dialing', { making: undefined, pending: 'call', emergency: true }, err('call', 'lost'), 'dialing pending=call | notice:emergency_waiting timer'],
  ['dialing', { making: undefined, pending: 'call', emergency: true }, err('call', 'engine_unavailable'), ENDED('failed', 'notice:call_failed')],
  ['dialing', { making: undefined, pending: 'call' }, late('call'), LEAVING('failed', 'send:cancel', 'notice:call_failed', ' pending=cancel')],
  ['dialing', { making: undefined, pending: 'call', emergency: true }, late('call'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, late('bye'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'progress', state: 'trying' }, 'ringing_out |'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'progress', state: 'ringing' }, 'ringing_out | tone:ringback'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'progress', state: 'early' }, 'early | tone:ringback'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'progress', state: 'early', sdp: SDP2 }, 'early | tone:off peer_remote:pranswer'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'answered', sdp: SDP2 }, 'active | tone:off peer_remote:answer'],
  ['dialing', {}, { type: 'hangup' }, ENDED('hung_up')],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'hangup' }, LEAVING('hung_up', 'send:cancel', '', ' pending=cancel')],
  ['dialing', {}, { type: 'media_failed', what: 'microphone' }, ENDED('failed', 'notice:media_failed')],
  // An emergency call goes on without the microphone (offered again, receiving only); once only, and never without a peer.
  ['dialing', { emergency: true }, { type: 'media_failed', what: 'microphone' }, 'dialing making=call | notice:no_microphone peer_offer:no_microphone'],
  ['dialing', { emergency: true, microphone: false }, { type: 'media_failed', what: 'microphone' }, ENDED('failed', 'notice:media_failed')],
  ['dialing', { emergency: true }, { type: 'media_failed', what: 'webrtc' }, ENDED('failed', 'notice:media_failed')],
  ['dialing', {}, resumed('none'), 'dialing making=call | timer_cancel'],
  ['dialing', { making: undefined, pending: 'call', local: SDP }, resumed('none'), 'dialing pending=call | timer_cancel send:call'],
  ['dialing', { making: undefined, pending: 'pickup', local: SDP, target: { slot: '5901' } }, resumed('none'), 'dialing pending=pickup | timer_cancel send:pickup'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('setup'), 'ringing_out | timer_cancel'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('ringing'), 'ringing_out | timer_cancel tone:ringback'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('active'), LEAVING('failed', 'send:bye.failed', 'timer_cancel notice:call_failed', ' pending=bye')],
  // An emergency call answered while the device was away is never hung up: an ICE restart's re-offer gets a fresh answer.
  ['dialing', { making: undefined, pending: 'call', emergency: true }, resumed('active'), RESTART_FOR_ANSWER],

  // ---- ringing_out: the far end is being reached ----
  ...commonRows('ringing_out', 'ringing_out'),
  ['ringing_out', {}, { type: 'progress', state: 'trying' }, 'ringing_out |'],
  ['ringing_out', {}, { type: 'progress', state: 'ringing' }, 'ringing_out | tone:ringback'],
  ['ringing_out', {}, { type: 'progress', state: 'early', sdp: SDP2 }, 'early | tone:off peer_remote:pranswer'],
  ['ringing_out', {}, { type: 'answered', sdp: SDP2 }, 'active | tone:off peer_remote:answer'],
  ['ringing_out', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:cancel', '', ' pending=cancel')],
  ['ringing_out', {}, resumed('none'), ENDED('lost')],
  ['ringing_out', { emergency: true }, resumed('none'), 'dialing pending=call | timer_cancel send:call'],
  ['ringing_out', {}, resumed('ringing'), 'ringing_out | timer_cancel'],
  ['ringing_out', {}, resumed('active'), LEAVING('failed', 'send:bye.failed', 'timer_cancel notice:call_failed', ' pending=bye')],
  ['ringing_out', { emergency: true }, resumed('active'), RESTART_FOR_ANSWER],

  // ---- early: early media ----
  ...commonRows('early', 'early'),
  ['early', {}, { type: 'progress', state: 'early', sdp: SDP2 }, 'early | peer_remote:pranswer'],
  ['early', {}, { type: 'progress', state: 'early' }, 'early |'],
  ['early', {}, { type: 'progress', state: 'ringing' }, 'early |'],
  ['early', {}, { type: 'answered', sdp: SDP2 }, 'active | tone:off peer_remote:answer'],
  ['early', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:cancel', '', ' pending=cancel')],
  ['early', {}, { type: 'dtmf', digits: '1' }, 'early | peer_dtmf'],
  ['early', {}, resumed('none'), ENDED('lost')],
  ['early', { emergency: true, early: SDP2 }, resumed('none'), 'dialing pending=call | timer_cancel send:call'],
  ['early', {}, resumed('setup'), 'early | timer_cancel'],
  ['early', {}, resumed('active'), LEAVING('failed', 'send:bye.failed', 'timer_cancel notice:call_failed', ' pending=bye')],
  // The 183's SDP is FreeSWITCH's answer too.
  ['early', { emergency: true, early: SDP2 }, resumed('active'), 'active | timer_cancel tone:off peer_remote:answer'],
  ['early', { emergency: true }, resumed('active'), RESTART_FOR_ANSWER],

  // ---- ringing_in: an incoming call rings here ----
  ...commonRows('ringing_in', 'ringing_in'),
  ['ringing_in', {}, { type: 'answer' }, 'answering making=answer | tone:off peer_answer'],
  ['ringing_in', {}, { type: 'decline', reason: 'busy' }, LEAVING('declined', 'send:decline.busy', '', ' pending=decline')],
  ['ringing_in', {}, { type: 'decline', reason: 'decline' }, LEAVING('declined', 'send:decline.decline', '', ' pending=decline')],
  ['ringing_in', {}, { type: 'hangup' }, LEAVING('declined', 'send:decline.decline', '', ' pending=decline')],
  ['ringing_in', {}, { type: 'cancel', reason: 'answered_elsewhere' }, ENDED('answered_elsewhere')],
  ['ringing_in', {}, { type: 'cancel', reason: 'caller_gone' }, ENDED('caller_gone')],
  ['ringing_in', {}, { type: 'media_failed', what: 'offer' }, LEAVING('failed', 'send:decline.busy', 'notice:media_failed', ' pending=decline')],
  ['ringing_in', {}, resumed('none'), ENDED('lost')],
  ['ringing_in', {}, resumed('ringing'), 'ringing_in | timer_cancel'],

  // ---- answering: making the answer, then waiting for its ack ----
  ...commonRows('answering', 'answering making=answer'),
  ['answering', {}, { type: 'answer_ready', sdp: SDP }, 'answering pending=answer | send:answer'],
  ['answering', { making: undefined, pending: 'answer' }, { type: 'answer_ready', sdp: SDP }, 'answering pending=answer |'],
  ['answering', { making: undefined, pending: 'answer' }, ok('answer'), 'active |'],
  ['answering', { making: undefined, pending: 'answer' }, err('answer', 'lost'), 'answering pending=answer |'],
  ['answering', { making: undefined, pending: 'answer' }, err('answer', 'call_gone'), ENDED('caller_gone')],
  ['answering', { making: undefined, pending: 'answer' }, err('answer', 'internal'), ENDED('failed', 'notice:call_failed')],
  ['answering', { making: undefined, pending: 'answer' }, late('answer'), LEAVING('failed', 'send:bye.failed', 'notice:call_failed', ' pending=bye')],
  ['answering', {}, { type: 'cancel', reason: 'timeout' }, ENDED('timeout')],
  ['answering', {}, { type: 'hangup' }, LEAVING('declined', 'send:decline.decline', '', ' pending=decline')],
  ['answering', { making: undefined, pending: 'answer' }, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['answering', {}, { type: 'media_failed', what: 'microphone' }, LEAVING('failed', 'send:decline.busy', 'notice:media_failed', ' pending=decline')],
  ['answering', {}, resumed('none'), ENDED('lost')],
  ['answering', { making: undefined, pending: 'answer', local: SDP }, resumed('active'), 'active | timer_cancel'],
  ['answering', { making: undefined, pending: 'answer', local: SDP }, resumed('ringing'), 'answering pending=answer | timer_cancel send:answer'],
  ['answering', {}, resumed('ringing'), 'answering making=answer | timer_cancel'],

  // ---- active ----
  ...commonRows('active', 'active'),
  ['active', {}, { type: 'transfer', to: '202' }, 'transferring pending=transfer | send:transfer.to'],
  ['active', {}, { type: 'attend', replaces: OTHER }, 'transferring pending=transfer | send:transfer.replaces'],
  ['active', {}, { type: 'park' }, 'parking pending=park | send:park'],
  ['active', { making: 'ice_restart' }, { type: 'transfer', to: '202' }, 'active making=ice_restart |'],
  ['active', { pending: 'ice_restart' }, { type: 'park' }, 'active pending=ice_restart |'],
  // An emergency call is never parked nor transferred (review, 2026-12-12): engine.park() and transfer() answer not_allowed.
  ['active', { emergency: true }, { type: 'park' }, 'active |'],
  ['active', { emergency: true }, { type: 'transfer', to: '202' }, 'active |'],
  ['active', {}, { type: 'reoffer', sdp: SDP2 }, 'active | answer_reoffer'],
  ['active', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['active', {}, { type: 'hold' }, 'holding making=hold | peer_direction:sendonly peer_offer'],
  ['active', { restart: true }, { type: 'hold' }, 'holding making=hold | peer_direction:sendonly peer_offer:restart'],
  ['active', { pending: 'ice_restart' }, { type: 'hold' }, 'active pending=ice_restart |'],
  ['active', {}, { type: 'dtmf', digits: '#' }, 'active | peer_dtmf'],
  ['active', {}, { type: 'ice_failed' }, 'active making=ice_restart | peer_offer:restart notice:reconnecting_media'],
  ['active', { making: 'ice_restart' }, { type: 'ice_failed' }, LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', { pending: 'ice_restart' }, { type: 'ice_failed' }, LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', { restart: true }, { type: 'ice_connected' }, 'active |'],
  ['active', {}, { type: 'ice_connected' }, 'active |'],
  ['active', { making: 'ice_restart' }, { type: 'offer_ready', sdp: SDP }, 'active pending=ice_restart | send:reoffer.ice_restart'],
  ['active', {}, { type: 'offer_ready', sdp: SDP }, 'active |'],
  ['active', { pending: 'ice_restart' }, ok('ice_restart', { sdp: SDP2 }), 'active | peer_remote:answer'],
  ['active', { pending: 'ice_restart' }, ok('ice_restart'), LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', { pending: 'ice_restart' }, err('ice_restart', 'offline'), 'active |'],
  ['active', { pending: 'ice_restart' }, err('ice_restart', 'lost'), 'active |'],
  ['active', { pending: 'ice_restart' }, err('ice_restart', 'engine_unavailable'), LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', { pending: 'ice_restart' }, late('ice_restart'), LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', { making: 'ice_restart' }, { type: 'media_failed', what: 'offer' }, LEAVING('failed', 'send:bye.failed', 'notice:media_failed', ' pending=bye')],
  ['active', {}, resumed('none'), ENDED('lost')],
  ['active', { emergency: true }, resumed('none'), ORPHANED('active')],
  ['active', { emergency: true, orphan: true }, resumed('none'), 'active |'],
  ['active', { emergency: true, orphan: true }, { type: 'hangup' }, ENDED('hung_up')],
  ['active', { emergency: true, orphan: true, pending: 'ice_restart' }, { type: 'ice_failed' }, ENDED('failed', 'notice:media_failed')],
  ['active', {}, resumed('active'), 'active | timer_cancel'],
  ['active', { restart: true }, resumed('active'), 'active making=ice_restart | timer_cancel peer_offer:restart notice:reconnecting_media'],
  ['active', { restart: true, making: 'ice_restart' }, resumed('active'), 'active making=ice_restart | timer_cancel'],
  ['active', { restart: true, pending: 'ice_restart' }, resumed('active'), 'active pending=ice_restart | timer_cancel'],

  // ---- holding: the hold offer is being made, then sent ----
  ...commonRows('holding', 'holding making=hold'),
  ['holding', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['holding', {}, { type: 'offer_ready', sdp: SDP }, 'holding pending=hold | send:reoffer.hold'],
  ['holding', { making: undefined, pending: 'hold' }, { type: 'offer_ready', sdp: SDP }, 'holding pending=hold |'],
  ['holding', { making: undefined, pending: 'hold' }, ok('hold', { sdp: SDP2 }), 'held | peer_remote:answer'],
  ['holding', { making: undefined, pending: 'hold' }, ok('hold'), 'active | peer_direction:sendrecv notice:hold_failed'],
  ['holding', { making: undefined, pending: 'hold' }, err('hold', 'busy'), 'active | peer_direction:sendrecv notice:hold_failed'],
  ['holding', { making: undefined, pending: 'hold' }, late('hold'), 'active | peer_direction:sendrecv notice:hold_failed'],
  ['holding', {}, { type: 'media_failed', what: 'offer' }, 'active | peer_direction:sendrecv notice:hold_failed'],
  ['holding', {}, { type: 'ice_failed' }, 'holding making=hold |'],
  ['holding', {}, resumed('none'), ENDED('lost')],
  ['holding', { emergency: true }, resumed('none'), ORPHANED('holding making=hold')],
  ['holding', {}, resumed('active'), 'holding making=hold | timer_cancel'],

  // ---- held ----
  ...commonRows('held', 'held'),
  ['held', {}, { type: 'transfer', to: '202' }, 'transferring pending=transfer | send:transfer.to'],
  ['held', {}, { type: 'attend', replaces: OTHER }, 'transferring pending=transfer | send:transfer.replaces'],
  ['held', {}, { type: 'park' }, 'parking pending=park | send:park'],
  ['held', { emergency: true }, { type: 'attend', replaces: OTHER }, 'held |'],
  ['held', { emergency: true }, { type: 'park' }, 'held |'],
  ['held', {}, { type: 'reoffer', sdp: SDP2 }, 'held | answer_reoffer'],
  ['held', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['held', {}, { type: 'resume' }, 'resuming making=resume | peer_direction:sendrecv peer_offer'],
  ['held', { restart: true }, { type: 'resume' }, 'resuming making=resume | peer_direction:sendrecv peer_offer:restart'],
  ['held', {}, { type: 'ice_failed' }, 'held |'],
  ['held', {}, resumed('none'), ENDED('lost')],
  ['held', { emergency: true }, resumed('none'), ORPHANED('held')],
  ['held', {}, resumed('active'), 'held | timer_cancel'],

  // ---- resuming ----
  ...commonRows('resuming', 'resuming making=resume'),
  ['resuming', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['resuming', {}, { type: 'offer_ready', sdp: SDP }, 'resuming pending=resume | send:reoffer.resume'],
  ['resuming', { making: undefined, pending: 'resume' }, { type: 'offer_ready', sdp: SDP }, 'resuming pending=resume |'],
  ['resuming', { making: undefined, pending: 'resume' }, ok('resume', { sdp: SDP2 }), 'active | peer_remote:answer'],
  ['resuming', { making: undefined, pending: 'resume' }, ok('resume'), 'held | peer_direction:sendonly notice:resume_failed'],
  ['resuming', { making: undefined, pending: 'resume' }, err('resume', 'busy'), 'held | peer_direction:sendonly notice:resume_failed'],
  ['resuming', { making: undefined, pending: 'resume' }, late('resume'), 'held | peer_direction:sendonly notice:resume_failed'],
  ['resuming', {}, { type: 'media_failed', what: 'offer' }, 'held | peer_direction:sendonly notice:resume_failed'],
  ['resuming', {}, { type: 'ice_failed' }, 'resuming making=resume |'],
  ['resuming', {}, resumed('none'), ENDED('lost')],
  ['resuming', { emergency: true }, resumed('none'), ORPHANED('resuming making=resume')],
  ['resuming', {}, resumed('active'), 'resuming making=resume | timer_cancel'],

  // ---- transferring (from active) ----
  // The gateway holds FreeSWITCH's bye until the transfer's result (§10.6 as built): while the ack is awaited, a bye other than
  // transferred is the failure's, and the call ends saying the transfer failed with the call gone (P6b, 2026-12-12).
  ...commonRows('transferring', 'transferring pending=transfer').filter(([, , e]) => e.type !== 'bye'),
  ['transferring', {}, { type: 'bye' }, ENDED('remote_hung_up', 'notice:transfer_failed')],
  ['transferring', {}, { type: 'bye', reason: 'hung_up' }, ENDED('remote_hung_up', 'notice:transfer_failed')],
  ['transferring', {}, { type: 'bye', reason: 'remote_hung_up', sip_status: 403 }, ENDED('remote_hung_up', 'notice:transfer_failed')],
  ['transferring', {}, { type: 'bye', reason: 'failed', sip_status: 503 }, ENDED('failed', 'notice:transfer_failed')],
  ['transferring', {}, { type: 'bye', reason: 'shutdown' }, ENDED('shutdown', 'notice:transfer_failed')],
  ['transferring', {}, { type: 'bye', reason: 'transferred' }, ENDED('transferred')],
  // Acked: the transfer went through, so a later bye is only the call's end.
  ['transferring', { pending: undefined }, { type: 'bye', reason: 'transferred' }, ENDED('transferred')],
  ['transferring', { pending: undefined }, { type: 'bye' }, ENDED('remote_hung_up')],
  ['transferring', { pending: undefined }, { type: 'bye', reason: 'failed', sip_status: 503 }, ENDED('failed', 'notice:call_failed')],
  ['transferring', {}, { type: 'reoffer', sdp: SDP2 }, 'transferring pending=transfer | answer_reoffer'],
  ['transferring', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['transferring', {}, ok('transfer'), 'transferring |'],
  ['transferring', {}, err('transfer', 'not_allowed', 403), 'active | notice:transfer_failed'],
  ['transferring', { before: 'held' }, late('transfer'), 'held | notice:transfer_failed'],
  ['transferring', { pending: undefined }, { type: 'transfer_progress', status: 'failed', sip_status: 486 }, 'active | notice:transfer_failed'],
  // While the ack is awaited it is the result: a failure's progress waits for it (or for a bye that says the call is gone).
  ['transferring', {}, { type: 'transfer_progress', status: 'failed', sip_status: 486 }, 'transferring pending=transfer |'],
  ['transferring', { pending: undefined }, { type: 'transfer_progress', status: 'done' }, 'transferring |'],
  ['transferring', {}, resumed('none'), ENDED('lost')],
  ['transferring', { emergency: true }, resumed('none'), ORPHANED('active')],
  ['transferring', {}, resumed('active'), 'active | timer_cancel notice:transfer_failed'],
  ['transferring', { pending: undefined }, resumed('active'), 'transferring | timer_cancel'],

  // ---- parking (from held) ----
  ...commonRows('parking', 'parking pending=park'),
  // FreeSWITCH's bye of the parked leg before the park's ack: the call waits for the ack (and its slot), its media stopped.
  ['parking', {}, { type: 'bye', reason: 'transferred' }, 'ending(parked) pending=park | tone:off peer_close timer_cancel'],
  // After the ack (the slot is known): over at once.
  ['parking', { pending: undefined, parkedSlot: '5901' }, { type: 'bye', reason: 'transferred' }, ENDED('parked')],
  ['parking', {}, { type: 'reoffer', sdp: SDP2 }, 'parking pending=park | answer_reoffer'],
  // Hung up while the park is out: the bye waits for the park's answer (review, 2026-12-12: hung up before FreeSWITCH's bye, the call
  // ended as hung_up and the ack with the slot was dropped, though the caller was in the lot).
  ['parking', {}, { type: 'hangup' }, 'ending(hung_up) pending=park | tone:off peer_close timer_cancel'],
  ['parking', { pending: undefined, parkedSlot: '5901' }, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['parking', {}, ok('park', { slot: '5901' }), 'parking | notice:parked'],
  ['parking', {}, ok('park', { slot: null }), 'parking | notice:parked'],
  ['parking', {}, ok('park'), 'parking | notice:parked'],
  ['parking', {}, err('park', 'not_supported'), 'held | notice:park_failed'],
  ['parking', { before: 'active' }, late('park'), 'active | notice:park_failed'],
  ['parking', {}, resumed('none'), ENDED('lost')],
  ['parking', { emergency: true }, resumed('none'), ORPHANED('held')],
  // The park was acked (its slot told) and its bye went with the session: the call went to the lot.
  ['parking', { pending: undefined, parkedSlot: '5901' }, resumed('none'), ENDED('parked')],
  ['parking', { pending: undefined, emergency: true }, resumed('none'), ORPHANED('held')],
  ['parking', {}, resumed('active'), 'held | timer_cancel notice:park_failed'],
  ['parking', { pending: undefined }, resumed('active'), 'parking | timer_cancel'],

  // ---- ending: the device's bye, cancel or decline is out ----
  ['ending', {}, ok('bye'), ENDED('hung_up')],
  ['ending', {}, ok('cancel'), 'ending(hung_up) pending=bye |'],
  ['ending', { pending: 'decline', reason: 'declined' }, err('decline', 'call_gone'), ENDED('declined')],
  ['ending', {}, late('bye'), ENDED('hung_up')],
  ['ending', {}, { type: 'bye' }, ENDED('hung_up')],
  ['ending', { pending: 'decline', reason: 'declined' }, { type: 'cancel', reason: 'caller_gone' }, ENDED('declined')],
  ['ending', {}, { type: 'session_lost' }, ENDED('hung_up')],
  // An emergency call's bye or cancel is owed across a lost session, and heard again by the next session that holds the call (§10.4).
  ['ending', { emergency: true }, { type: 'session_lost' }, 'ending(hung_up) pending=bye |'],
  ['ending', { emergency: true }, err('bye', 'lost'), 'ending(hung_up) pending=bye |'],
  ['ending', { emergency: true }, err('bye', 'offline'), 'ending(hung_up) pending=bye |'],
  ['ending', { emergency: true }, err('bye', 'line_unavailable'), ENDED('hung_up')],
  ['ending', {}, resumed('active'), 'ending(hung_up) pending=bye |'],
  ['ending', { emergency: true }, resumed('none'), ENDED('hung_up')],
  ['ending', { emergency: true }, resumed('active'), 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', { emergency: true, reason: 'failed' }, resumed('active'), 'ending(failed) pending=bye | send:bye.failed'],
  ['ending', { emergency: true, pending: 'cancel' }, resumed('ringing'), 'ending(hung_up) pending=cancel | send:cancel'],
  ['ending', { emergency: true, pending: 'cancel' }, resumed('active'), 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', { pending: 'cancel' }, { type: 'answered', sdp: SDP2 }, 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', {}, { type: 'answered', sdp: SDP2 }, 'ending(hung_up) pending=bye |'],
  ['ending', {}, { type: 'signed_out' }, ENDED('hung_up', 'wipe')],
  ['ending', { emergency: true }, { type: 'signed_out' }, 'ending(hung_up) pending=bye |'],
  // Parked before the park's ack came: the ack's slot ends it, and anything else ends it as parked in a slot it cannot tell (never owed).
  ['ending', AWAITING_SLOT, ok('park', { slot: '5901' }), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, ok('park', { slot: null }), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, ok('park'), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, ok('bye'), 'ending(parked) pending=park |'],
  ['ending', AWAITING_SLOT, err('park', 'internal'), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, err('park', 'lost'), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, late('park'), ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, { type: 'bye', reason: 'transferred' }, ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, { type: 'cancel', reason: 'caller_gone' }, ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, { type: 'session_lost' }, ENDED('parked', 'notice:parked')],
  ['ending', AWAITING_SLOT, resumed('active'), 'ending(parked) pending=park |'],
  // Hung up while the park was out: a park that took the call brings its slot; one that did not lets the bye go.
  ['ending', HUNG_UP_PARKING, ok('park', { slot: '5901' }), 'ending(parked) pending=bye | notice:parked send:bye.hung_up'],
  ['ending', HUNG_UP_PARKING, ok('park', { slot: null }), 'ending(parked) pending=bye | notice:parked send:bye.hung_up'],
  ['ending', HUNG_UP_PARKING, err('park', 'call_gone', 481), 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', HUNG_UP_PARKING, err('park', 'lost'), 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', HUNG_UP_PARKING, late('park'), 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', HUNG_UP_PARKING, { type: 'bye', reason: 'transferred' }, 'ending(parked) pending=park |'],
  ['ending', HUNG_UP_PARKING, { type: 'bye', reason: 'remote_hung_up' }, ENDED('hung_up')],
  ['ending', HUNG_UP_PARKING, { type: 'session_lost' }, ENDED('hung_up')],
  ['ending', { pending: 'bye', reason: 'parked', parkedSlot: '5901' }, ok('bye'), ENDED('parked')],
  ['ending', { pending: 'bye', reason: 'parked', parkedSlot: '5901' }, err('bye', 'call_gone'), ENDED('parked')],
]

// ---- sample events and call variants for the sweeps ----

const OPS: Op[] = ['call', 'pickup', 'answer', 'decline', 'cancel', 'bye', 'hold', 'resume', 'ice_restart', 'transfer', 'park']
const CODES: FailureCode[] = ['lost', 'offline', 'call_gone', 'busy', 'not_allowed']
const SAMPLES: Event[] = [
  { type: 'dial' }, { type: 'answer' }, { type: 'decline', reason: 'busy' }, { type: 'decline', reason: 'decline' }, { type: 'hangup' },
  { type: 'hold' }, { type: 'resume' }, { type: 'mute', muted: true }, { type: 'mute', muted: false }, { type: 'dtmf', digits: '5' },
  { type: 'transfer', to: '202' }, { type: 'attend', replaces: OTHER }, { type: 'park' },
  ...OPS.flatMap((op): Event[] => [ok(op), ok(op, { sdp: SDP2 }), ok(op, { slot: '5901' }), ...CODES.map((c) => err(op, c)), late(op)]),
  { type: 'progress', state: 'trying' }, { type: 'progress', state: 'ringing' }, { type: 'progress', state: 'early' },
  { type: 'progress', state: 'early', sdp: SDP2 }, { type: 'answered', sdp: SDP2 }, { type: 'ring' },
  { type: 'cancel', reason: 'answered_elsewhere' }, { type: 'cancel', reason: 'caller_gone' }, { type: 'cancel', reason: 'timeout' },
  { type: 'bye' }, { type: 'bye', reason: 'transferred' }, { type: 'bye', reason: 'failed', sip_status: 480 }, { type: 'reoffer', sdp: SDP2 },
  { type: 'transfer_progress', status: 'trying' }, { type: 'transfer_progress', status: 'done' }, { type: 'transfer_progress', status: 'failed' },
  { type: 'session_lost' }, resumed('setup'), resumed('ringing'), resumed('active'), resumed('none'), { type: 'signed_out' },
  { type: 'offer_ready', sdp: SDP }, { type: 'answer_ready', sdp: SDP }, { type: 'ice_connected' }, { type: 'ice_failed' },
  { type: 'media_failed', what: 'x' }, { type: 'media_failed', what: 'microphone' }, { type: 'resume_timeout' },
]

function variants(s: StateName): Call[] {
  const base = at(s)
  const pendingOf: Partial<Record<StateName, Op>> = { dialing: 'call', answering: 'answer', holding: 'hold', resuming: 'resume', active: 'ice_restart', ending: 'cancel' }
  return [
    base, { ...base, emergency: true }, { ...base, muted: true }, { ...base, restart: true },
    { ...base, making: undefined, pending: pendingOf[s] ?? base.pending, local: SDP },
    { ...base, making: undefined, pending: undefined },
    { ...base, making: s === 'active' ? 'ice_restart' : base.making },
    { ...base, target: { slot: '5901' } },
    { ...base, early: SDP2 }, { ...base, microphone: false }, { ...base, emergency: true, orphan: true },
  ]
}

describe('the state x event table', () => {
  it('lists every state and every event', () => {
    expect(Object.keys(TRANSITIONS)).toEqual([...STATES])
    expect(new Set(SAMPLES.map((e) => e.type))).toEqual(new Set(EVENTS))
    expect(EVENTS).toHaveLength(30)
  })

  it.each(ROWS.map((r, i) => [`${i}: ${r[0]} ${JSON.stringify(r[1])} + ${JSON.stringify(r[2])}`, ...r] as const))('%s', (_, s, patch, e, want) => {
    expect(brief(step(at(s, patch), e))).toBe(want)
  })

  it('has rows for every pair TRANSITIONS lists, and only those', () => {
    const listed = STATES.flatMap((s) => Object.keys(TRANSITIONS[s]).map((e) => `${s}+${e}`)).sort()
    const rowed = [...new Set(ROWS.map(([s, , e]) => `${s}+${e.type}`))].sort()
    expect(rowed).toEqual(listed)
  })

  it('every pair it lists does something for some event and call, and every other pair leaves the call as it is with no effects', () => {
    for (const s of STATES) {
      for (const type of EVENTS) {
        const listed = TRANSITIONS[s][type] !== undefined
        let acted = false
        for (const c of variants(s)) {
          for (const e of SAMPLES.filter((x) => x.type === type)) {
            const r = step(c, e)
            if (r.call !== c || r.effects.length > 0) acted = true
          }
        }
        expect(acted, `${s} + ${type}`).toBe(listed)
      }
    }
  })
})

describe('properties, on every state, call variant and event', () => {
  const all = (f: (c: Call, e: Event, r: Step) => void): void => {
    for (const s of STATES) for (const c of variants(s)) for (const e of SAMPLES) f(c, e, step(c, e))
  }

  it('ended never transitions again', () => {
    all((c, e, r) => {
      if (c.state === 'ended') expect([r.call, r.effects], `${e.type}`).toEqual([c, []])
    })
  })

  it('every effect names this call, and every message it sends carries this call id', () => {
    all((c, _e, r) => {
      for (const x of r.effects) {
        expect(x.call).toBe(c.id)
        if (x.kind === 'send') expect((x.message.body as { call_id: string }).call_id).toBe(c.id)
      }
      expect(r.call.id).toBe(c.id)
    })
  })

  it('signed_out ends every call that is not an emergency call and requests the wipe; an emergency call goes on', () => {
    for (const s of STATES.filter((x) => x !== 'ended')) {
      for (const c of variants(s)) {
        const r = step(c, { type: 'signed_out' })
        if (c.emergency) {
          expect([r.call, r.effects]).toEqual([c, []])
        } else {
          expect(r.call.state).toBe('ended')
          expect(r.effects.map((x) => x.kind)).toEqual(['wipe', 'ringtone', 'peer_close', 'timer_cancel', 'ended'])
        }
      }
    }
  })

  it('an emergency call ends only on bye, a hangup, or a failure, never on anything the session does, nor a refused microphone', () => {
    // A sign-out, a lost session and its grace, a send with no session, a new session that holds the call in any state or no longer holds
    // it (the gateway restarted), and an answer that went with a lost session.
    const gentle: Event[] = [
      { type: 'signed_out' }, { type: 'session_lost' }, { type: 'resume_timeout' }, err('call', 'offline'), err('call', 'lost'), late('call'),
      resumed('none'), resumed('setup'), resumed('ringing'), resumed('active'),
    ]
    for (const s of STATES.filter((x) => x !== 'ended' && x !== 'ending')) {
      for (const c of variants(s).map((v) => ({ ...v, emergency: true }))) {
        for (const e of gentle) expect(step(c, e).call.state, `${s} ${JSON.stringify(c)} + ${JSON.stringify(e)}`).not.toMatch(/^end/u)
      }
    }
    for (const c of variants('dialing').filter((v) => v.microphone === undefined).map((v) => ({ ...v, emergency: true }))) {
      expect(step(c, { type: 'media_failed', what: 'microphone' }).call.state, JSON.stringify(c)).toBe('dialing')
    }
  })

  it("an emergency call's bye or cancel outlives a lost session, and only the gateway's word that it no longer holds the call drops it", () => {
    for (const c of variants('ending').map((v) => ({ ...v, emergency: true }))) {
      for (const e of [{ type: 'session_lost' }, { type: 'signed_out' }, err(c.pending as Op, 'lost'), err(c.pending as Op, 'offline')] as Event[]) {
        expect(step(c, e).call.state, `${JSON.stringify(c)} + ${JSON.stringify(e)}`).toBe('ending')
      }
      expect(step(c, resumed('none')).call.state).toBe('ended')
    }
  })

  it('a step never changes the call it was given (each is frozen; a write would throw in a module)', () => {
    for (const s of STATES) {
      for (const c of variants(s).map((v) => Object.freeze({ ...v, remote: Object.freeze({ ...v.remote }) }))) {
        for (const e of SAMPLES) expect(() => step(c, e)).not.toThrow()
      }
    }
  })
})

describe('making calls', () => {
  it('dial: an outgoing call making its offer with the given ICE', () => {
    const ice = { servers: [], ttl_s: 3600 }
    const s = dial({ id: ID, to: '911', emergency: true, ice })
    expect(s.call).toEqual({ id: ID, direction: 'out', state: 'dialing', remote: { number: '911' }, emergency: true, muted: false, target: { to: '911' }, making: 'call', restart: false })
    expect(s.effects).toEqual([{ kind: 'peer_create', call: ID, ice }, { kind: 'peer_offer', call: ID, iceRestart: false }])
    const sent = step(s.call, { type: 'offer_ready', sdp: SDP }).effects[0]
    expect(sent).toEqual({ kind: 'send', call: ID, op: 'call', message: { type: 'call', body: { call_id: ID, to: '911', sdp: SDP } } })
  })

  it('pickup: an outgoing call to a parking slot', () => {
    const s = pickup({ id: ID, slot: '5901' })
    expect([s.call.state, s.call.making, s.call.remote, s.call.emergency]).toEqual(['dialing', 'pickup', { number: '5901' }, false])
    expect(step(s.call, { type: 'offer_ready', sdp: SDP }).effects[0]).toEqual(
      { kind: 'send', call: ID, op: 'pickup', message: { type: 'pickup', body: { call_id: ID, slot: '5901', sdp: SDP } } })
  })

  it('ring: an incoming call, its offer set and the ringtone on', () => {
    const ice = { servers: [{ urls: ['stun:x'] }], ttl_s: 60 }
    const s = ring({ call_id: ID, from: { number: '201', name: 'Ada Park' }, sdp: SDP2, ice })
    expect(s.call).toEqual({ id: ID, direction: 'in', state: 'ringing_in', remote: { number: '201', name: 'Ada Park' }, emergency: false, muted: false, restart: false })
    expect(s.effects.map(effect)).toEqual(['peer_create', 'peer_remote:offer', 'tone:ring'])
  })

  it('the messages carry exactly the contract fields', () => {
    const tr = step(at('held'), { type: 'attend', replaces: OTHER }).effects[0]
    expect(tr).toEqual({ kind: 'send', call: ID, op: 'transfer', message: { type: 'transfer', body: { call_id: ID, replaces: OTHER } } })
    const ans = step(at('answering'), { type: 'answer_ready', sdp: SDP }).effects[0]
    expect(ans).toEqual({ kind: 'send', call: ID, op: 'answer', message: { type: 'answer', body: { call_id: ID, sdp: SDP } } })
    const ro = step(at('holding'), { type: 'offer_ready', sdp: SDP }).effects[0]
    expect(ro).toEqual({ kind: 'send', call: ID, op: 'hold', message: { type: 'reoffer', body: { call_id: ID, sdp: SDP, purpose: 'hold' } } })
    expect(step(at('active'), { type: 'session_lost' }).effects).toEqual([{ kind: 'timer', call: ID, timer: 'resume', ms: RESUME_GRACE_MS }])
  })

  it('parking keeps the slot the gateway saw, or null', () => {
    expect(step(at('parking'), ok('park', { slot: '5902' })).call.parkedSlot).toBe('5902')
    expect(step(at('parking'), ok('park')).call.parkedSlot).toBeNull()
  })

  it("a park's slot reaches the user when FreeSWITCH's bye came before the park's ack (A1 harness finding, 2026-12-12)", () => {
    const waiting = step(at('parking'), { type: 'bye', reason: 'transferred' }).call
    expect([waiting.state, waiting.pending, waiting.reason, waiting.before, resumable(waiting)]).toEqual(['ending', 'park', 'parked', undefined, false])
    const done = step(waiting, ok('park', { slot: '5902' }))
    expect([done.call.state, done.call.reason, done.call.parkedSlot]).toEqual(['ended', 'parked', '5902'])
    expect(done.effects).toContainEqual({ kind: 'notice', call: ID, notice: { code: 'parked', slot: '5902' } })
    expect(done.effects.at(-1)).toEqual({ kind: 'ended', call: ID, reason: 'parked' })
    // No ack (an error, a timeout, a lost session): parked all the same, in a slot the device cannot tell.
    for (const e of [err('park', 'timeout'), late('park'), { type: 'session_lost' } as Event]) {
      const r = step(waiting, e)
      expect([r.call.state, r.call.reason, r.call.parkedSlot], e.type).toEqual(['ended', 'parked', null])
      expect(r.effects).toContainEqual({ kind: 'notice', call: ID, notice: { code: 'parked', slot: null } })
    }
  })

  it('a hangup while the park is out waits for its answer: parked with the slot, or the bye goes (review, 2026-12-12)', () => {
    const hung = step(at('active'), { type: 'park' }).call
    const waiting = step(hung, { type: 'hangup' })
    expect([waiting.call.state, waiting.call.pending, waiting.call.reason, resumable(waiting.call)]).toEqual(['ending', 'park', 'hung_up', false])
    expect(waiting.effects.map(effect)).toEqual(['tone:off', 'peer_close', 'timer_cancel']) // no bye while the park may take the call
    // The gateway's order: FreeSWITCH's bye at once, then the ack with the slot. Parked in 5901, nothing more sent.
    const byeFirst = step(waiting.call, { type: 'bye', reason: 'transferred' })
    const done = step(byeFirst.call, ok('park', { slot: '5901' }))
    expect([done.call.state, done.call.reason, done.call.parkedSlot]).toEqual(['ended', 'parked', '5901'])
    expect(done.effects.filter((x) => x.kind === 'send')).toEqual([])
    // The ack first (the slot unknown, FreeSWITCH not yet done): parked, and the bye makes sure the call ends; its ack ends it as parked.
    const ackFirst = step(waiting.call, ok('park', { slot: null }))
    const acked = step(ackFirst.call, ok('bye'))
    expect([acked.call.state, acked.call.reason, acked.call.parkedSlot]).toEqual(['ended', 'parked', null])
    // The park failed (the far end hung up as it began): the bye goes, and the call ends as hung up.
    const failed = step(waiting.call, err('park', 'call_gone', 481))
    expect(failed.effects.map(effect)).toEqual(['send:bye.hung_up'])
    expect(step(failed.call, err('bye', 'call_gone')).call.reason).toBe('hung_up')
  })

  it("a transfer's ack is its result; one that failed with the call gone says both, in either of the gateway's orders (P6b, 2026-12-12)", () => {
    const out = step(at('active'), { type: 'transfer', to: '9005550100' }).call
    // FreeSWITCH reports the failure and the call stays: back to active, the error and its status in the notice.
    const refused = step(step(out, { type: 'transfer_progress', status: 'failed', sip_status: 403 }).call, err('transfer', 'not_allowed', 403))
    expect([refused.call.state, refused.call.pending]).toEqual(['active', undefined])
    expect(refused.effects).toEqual([{ kind: 'notice', call: ID, notice: { code: 'transfer_failed', error: 'not_allowed', sip_status: 403 } }])
    // FreeSWITCH had hung up the call: the gateway tells the bye before the ack, the progress before or after it.
    for (const first of [[], [{ type: 'transfer_progress', status: 'failed', sip_status: 403 } as Event]]) {
      let c = out
      for (const e of first) c = step(c, e).call
      const gone = step(c, { type: 'bye', reason: 'remote_hung_up', sip_status: 403 })
      expect([gone.call.state, gone.call.reason]).toEqual(['ended', 'remote_hung_up'])
      expect(gone.effects).toContainEqual({ kind: 'notice', call: ID, notice: { code: 'transfer_failed', error: 'call_gone', sip_status: 403 } })
      expect(step(gone.call, err('transfer', 'call_gone', 403)).effects).toEqual([])
    }
    // Done: transferred, the ack before or after the bye.
    expect(step(step(out, ok('transfer')).call, { type: 'bye', reason: 'transferred' }).call.reason).toBe('transferred')
    const byeFirst = step(out, { type: 'bye', reason: 'transferred' })
    expect([byeFirst.call.reason, byeFirst.effects.some((x) => x.kind === 'notice')]).toEqual(['transferred', false])
  })

  it('resumable: the calls a new session should take over', () => {
    expect(STATES.map((s) => resumable(at(s)))).toEqual(STATES.map((s) => !['dialing', 'ending', 'ended'].includes(s)))
    expect(resumable(at('dialing', { making: undefined, pending: 'call' }))).toBe(true)
    expect(resumable(at('ending', { emergency: true }))).toBe(true) // its bye is owed
    expect(resumable(at('ended', { emergency: true }))).toBe(false)
    expect(resumable(at('active', { emergency: true, orphan: true }))).toBe(false) // the gateway no longer holds it
  })

  it('early media keeps its SDP, the latest one', () => {
    const early = step(at('ringing_out'), { type: 'progress', state: 'early', sdp: SDP2 }).call
    expect([early.state, early.early]).toEqual(['early', SDP2])
    expect(step(early, { type: 'progress', state: 'early', sdp: 'v=0 later' }).call.early).toBe('v=0 later')
    expect(step(at('dialing', { making: undefined, pending: 'call' }), { type: 'progress', state: 'early' }).call.early).toBeUndefined()
  })

  it('an emergency call waits EMERGENCY_WAIT_MS for a session before the UI is told to use another phone', () => {
    const r = step(at('dialing', { making: undefined, pending: 'call', emergency: true }), err('call', 'offline'))
    expect(r.effects).toContainEqual({ kind: 'timer', call: ID, timer: 'resume', ms: EMERGENCY_WAIT_MS })
    expect(EMERGENCY_WAIT_MS).toBe(10_000)
    // Never sent (offline): a hangup owes the gateway nothing, until the next session sends it. Lost on the way: the gateway may hold it.
    expect(r.call.unsent).toBe(true)
    expect(step(r.call, resumed('none')).call.unsent).toBeUndefined()
    expect(step(at('dialing', { making: undefined, pending: 'call', emergency: true }), err('call', 'lost')).call.unsent).toBeUndefined()
  })

  it('an orphaned call in transfer or park goes back to where it was', () => {
    const c = step(at('parking', { emergency: true, pending: undefined, before: 'held' }), resumed('none')).call
    expect([c.state, c.before, c.pending, c.orphan]).toEqual(['held', undefined, undefined, true])
  })
})

/** Every EventType, typed: a compile-time check that SAMPLES and the table speak of the same events. */
const _types: readonly EventType[] = EVENTS
void _types
