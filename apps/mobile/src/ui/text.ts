// The words the screens use for the hub's outcomes and the engine's states.

import type { StateName } from '@photonvox/calling'
import type { PairInputError } from '../pairing/link'
import type { DialOutcome, Refusal } from '../calling/hub'

export const REFUSAL_TEXT: Record<Refusal, string> = {
  invalid: "That number can't be called.",
  too_many: 'Too many calls at once. End one first.',
  offline: "You're not connected to the phone system. Check the connection, or call from another phone.",
  not_supported: "The phone system doesn't offer that.",
  microphone: 'PhotonVox needs the microphone to place a call. Allow it in Settings.',
  emergency: 'An emergency call is never called back from here. Use the phone dialer.',
  not_paired: "This phone isn't connected to the phone system. If this is an emergency, call 911 from another phone.",
  dialer_failed: "The phone's dialer couldn't be opened. Call 911 from the phone app now.",
}

export function outcomeText(o: DialOutcome): string {
  if (o.kind === 'phone') return `Opened the phone's dialer with ${o.number}. Tap its call button.`
  if (o.kind === 'refused') return REFUSAL_TEXT[o.reason]
  return ''
}

export const STATE_TEXT: Record<StateName, string> = {
  dialing: 'Calling...',
  ringing_out: 'Ringing...',
  early: 'Ringing...',
  ringing_in: 'Incoming call',
  answering: 'Connecting...',
  active: 'In call',
  holding: 'Putting on hold...',
  held: 'On hold',
  resuming: 'Resuming...',
  transferring: 'Transferring...',
  parking: 'Parking...',
  ending: 'Ending...',
  ended: 'Ended',
}

export const PRESENCE_TEXT = { available: 'Available', ringing: 'Ringing', on_call: 'On a call', offline: 'Offline' } as const

/** m:ss, or h:mm:ss. */
export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

export type { PairInputError }
