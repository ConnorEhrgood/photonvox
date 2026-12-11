// The call state machine (docs/A1-PLAN.md §11.3), the full state x event table: every (state, event) pair TRANSITIONS lists has rows below
// giving the next state and the effects, every pair it does not list leaves the call as it is with no effects (for every sample event and
// every variant of the call), and the machine's properties hold on every pair.
import { describe, expect, it } from 'vitest'
import { EVENTS, RESUME_GRACE_MS, STATES, TRANSITIONS, dial, pickup, resumable, ring, step } from '../src/core/call/machine'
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
    case 'peer_offer': return e.iceRestart ? 'peer_offer:restart' : 'peer_offer'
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

const ROWS: Row[] = [
  // ---- dialing: making the offer (making=call), then waiting for the call's ack (pending=call) ----
  ...commonRows('dialing', 'dialing making=call'),
  ['dialing', {}, { type: 'offer_ready', sdp: SDP }, 'dialing pending=call | send:call'],
  ['dialing', { target: { slot: '5901' }, making: 'pickup' }, { type: 'offer_ready', sdp: SDP }, 'dialing pending=pickup | send:pickup'],
  ['dialing', { making: undefined, pending: 'call' }, { type: 'offer_ready', sdp: SDP }, 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, ok('call'), 'ringing_out |'],
  ['dialing', { making: undefined, pending: 'call' }, ok('answer'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'not_allowed', 403), ENDED('failed', 'notice:call_failed')],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'lost'), 'dialing pending=call |'],
  ['dialing', { making: undefined, pending: 'call' }, err('call', 'offline'), ENDED('failed', 'notice:call_failed')],
  ['dialing', { making: undefined, pending: 'call', emergency: true }, err('call', 'offline'), 'dialing pending=call |'],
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
  ['dialing', {}, resumed('none'), 'dialing making=call | timer_cancel'],
  ['dialing', { making: undefined, pending: 'call', local: SDP }, resumed('none'), 'dialing pending=call | timer_cancel send:call'],
  ['dialing', { making: undefined, pending: 'pickup', local: SDP, target: { slot: '5901' } }, resumed('none'), 'dialing pending=pickup | timer_cancel send:pickup'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('setup'), 'ringing_out | timer_cancel'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('ringing'), 'ringing_out | timer_cancel tone:ringback'],
  ['dialing', { making: undefined, pending: 'call' }, resumed('active'), LEAVING('failed', 'send:bye.failed', 'notice:call_failed', ' pending=bye')],

  // ---- ringing_out: the far end is being reached ----
  ...commonRows('ringing_out', 'ringing_out'),
  ['ringing_out', {}, { type: 'progress', state: 'trying' }, 'ringing_out |'],
  ['ringing_out', {}, { type: 'progress', state: 'ringing' }, 'ringing_out | tone:ringback'],
  ['ringing_out', {}, { type: 'progress', state: 'early', sdp: SDP2 }, 'early | tone:off peer_remote:pranswer'],
  ['ringing_out', {}, { type: 'answered', sdp: SDP2 }, 'active | tone:off peer_remote:answer'],
  ['ringing_out', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:cancel', '', ' pending=cancel')],
  ['ringing_out', {}, resumed('none'), ENDED('lost')],
  ['ringing_out', {}, resumed('ringing'), 'ringing_out | timer_cancel'],
  ['ringing_out', {}, resumed('active'), LEAVING('failed', 'send:bye.failed', 'timer_cancel notice:call_failed', ' pending=bye')],

  // ---- early: early media ----
  ...commonRows('early', 'early'),
  ['early', {}, { type: 'progress', state: 'early', sdp: SDP2 }, 'early | peer_remote:pranswer'],
  ['early', {}, { type: 'progress', state: 'early' }, 'early |'],
  ['early', {}, { type: 'progress', state: 'ringing' }, 'early |'],
  ['early', {}, { type: 'answered', sdp: SDP2 }, 'active | tone:off peer_remote:answer'],
  ['early', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:cancel', '', ' pending=cancel')],
  ['early', {}, { type: 'dtmf', digits: '1' }, 'early | peer_dtmf'],
  ['early', {}, resumed('none'), ENDED('lost')],
  ['early', {}, resumed('setup'), 'early | timer_cancel'],
  ['early', {}, resumed('active'), LEAVING('failed', 'send:bye.failed', 'timer_cancel notice:call_failed', ' pending=bye')],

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
  ['holding', {}, resumed('active'), 'holding making=hold | timer_cancel'],

  // ---- held ----
  ...commonRows('held', 'held'),
  ['held', {}, { type: 'transfer', to: '202' }, 'transferring pending=transfer | send:transfer.to'],
  ['held', {}, { type: 'attend', replaces: OTHER }, 'transferring pending=transfer | send:transfer.replaces'],
  ['held', {}, { type: 'park' }, 'parking pending=park | send:park'],
  ['held', {}, { type: 'reoffer', sdp: SDP2 }, 'held | answer_reoffer'],
  ['held', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['held', {}, { type: 'resume' }, 'resuming making=resume | peer_direction:sendrecv peer_offer'],
  ['held', { restart: true }, { type: 'resume' }, 'resuming making=resume | peer_direction:sendrecv peer_offer:restart'],
  ['held', {}, { type: 'ice_failed' }, 'held |'],
  ['held', {}, resumed('none'), ENDED('lost')],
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
  ['resuming', {}, resumed('active'), 'resuming making=resume | timer_cancel'],

  // ---- transferring (from active) ----
  ...commonRows('transferring', 'transferring pending=transfer'),
  ['transferring', {}, { type: 'bye', reason: 'transferred' }, ENDED('transferred')],
  ['transferring', {}, { type: 'reoffer', sdp: SDP2 }, 'transferring pending=transfer | answer_reoffer'],
  ['transferring', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['transferring', {}, ok('transfer'), 'transferring |'],
  ['transferring', {}, err('transfer', 'not_allowed', 403), 'active | notice:transfer_failed'],
  ['transferring', { before: 'held' }, late('transfer'), 'held | notice:transfer_failed'],
  ['transferring', { pending: undefined }, { type: 'transfer_progress', status: 'failed', sip_status: 486 }, 'active | notice:transfer_failed'],
  ['transferring', { pending: undefined }, { type: 'transfer_progress', status: 'done' }, 'transferring |'],
  ['transferring', {}, resumed('none'), ENDED('lost')],
  ['transferring', {}, resumed('active'), 'active | timer_cancel notice:transfer_failed'],
  ['transferring', { pending: undefined }, resumed('active'), 'transferring | timer_cancel'],

  // ---- parking (from held) ----
  ...commonRows('parking', 'parking pending=park'),
  ['parking', {}, { type: 'bye', reason: 'transferred' }, ENDED('parked')],
  ['parking', {}, { type: 'reoffer', sdp: SDP2 }, 'parking pending=park | answer_reoffer'],
  ['parking', {}, { type: 'hangup' }, LEAVING('hung_up', 'send:bye.hung_up', '', ' pending=bye')],
  ['parking', {}, ok('park', { slot: '5901' }), 'parking | notice:parked'],
  ['parking', {}, ok('park', { slot: null }), 'parking | notice:parked'],
  ['parking', {}, ok('park'), 'parking | notice:parked'],
  ['parking', {}, err('park', 'not_supported'), 'held | notice:park_failed'],
  ['parking', { before: 'active' }, late('park'), 'active | notice:park_failed'],
  ['parking', {}, resumed('none'), ENDED('lost')],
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
  ['ending', { pending: 'cancel' }, { type: 'answered', sdp: SDP2 }, 'ending(hung_up) pending=bye | send:bye.hung_up'],
  ['ending', {}, { type: 'answered', sdp: SDP2 }, 'ending(hung_up) pending=bye |'],
  ['ending', {}, { type: 'signed_out' }, ENDED('hung_up', 'wipe')],
  ['ending', { emergency: true }, { type: 'signed_out' }, 'ending(hung_up) pending=bye |'],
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
  { type: 'media_failed', what: 'x' }, { type: 'resume_timeout' },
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

  it('an emergency call ends only on bye, a hangup, or a failure the gateway reports, never on a lost session or a sign-out', () => {
    const gentle: Event[] = [{ type: 'signed_out' }, { type: 'session_lost' }, { type: 'resume_timeout' }, err('call', 'offline'), err('call', 'lost'), late('call')]
    for (const s of STATES.filter((x) => x !== 'ended' && x !== 'ending')) {
      for (const c of variants(s).map((v) => ({ ...v, emergency: true }))) {
        for (const e of gentle) expect(step(c, e).call.state, `${s} ${JSON.stringify(c)} + ${JSON.stringify(e)}`).not.toMatch(/^end/u)
      }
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

  it('resumable: the calls a new session should take over', () => {
    expect(STATES.map((s) => resumable(at(s)))).toEqual(STATES.map((s) => !['dialing', 'ending', 'ended'].includes(s)))
    expect(resumable(at('dialing', { making: undefined, pending: 'call' }))).toBe(true)
  })
})

/** Every EventType, typed: a compile-time check that SAMPLES and the table speak of the same events. */
const _types: readonly EventType[] = EVENTS
void _types
