// "Can this phone ring?" (December audit, APP-5 and APP-6): what stands in the way of an incoming call being heard, from what the phone says about
// itself (PVTelecom.getRingState), whether vox-api has this phone's push address, and "Stay connected". Pure.

import type { RingState } from '../native/contract'

/** In the order the person should fix them: the first three mean silence. The words are the report's too (contract/calling/v1 README). */
export type RingProblem = 'notifications' | 'channel' | 'background' | 'full_screen' | 'stay_connected' | 'push' | 'unused'

export interface RingInput {
  state: RingState
  /** The person turned "Stay connected" on. */
  stayWanted: boolean
  /** vox-api took this phone's push address, so the gateway can wake it. */
  pushRegistered: boolean
}

export function ringProblems({ state, stayWanted, pushRegistered }: RingInput): RingProblem[] {
  const out: RingProblem[] = []
  if (state.notifications === 'denied') out.push('notifications')
  else if (state.channel !== 'ok') out.push('channel') // a channel says nothing while all notifications are off
  if (state.background === 'restricted') out.push('background')
  if (state.fullScreenIntent === 'denied') out.push('full_screen')
  if (stayWanted && !state.stayConnected) out.push('stay_connected')
  // Without a push address only an open connection can ring this phone: the app in front, or "Stay connected".
  if (!pushRegistered && !(stayWanted && state.stayConnected)) out.push('push')
  if (state.pauseIfUnused === 'on') out.push('unused')
  return out
}

/** Not a fault today, but one that comes after months in which nobody called or opened the app: said to the person, never reported as "can't ring". */
export const isLater = (p: RingProblem): boolean => p === 'unused'

/** A call makes no sound at all (red), as against one that is easy to miss or rings only while the app is open. */
export const isSilent = (p: RingProblem): boolean => p === 'notifications' || p === 'channel' || p === 'background'
