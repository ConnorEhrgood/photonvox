// The headless JS task a pushed call boots when the app is not running (docs/A3-ANDROID.md, PVPush). The native side has already reported
// the call to Telecom (so the incoming-call screen shows within seconds) and starts PhotonHeadlessService, which runs this task with
// `{callId, number, name}`. The task makes the hub (the one the UI will use), connects the line, and waits for the gateway's `ring` for
// that call: the hub then answers it if the user already answered in the system UI, declines it if they declined, drops it if it was
// canceled, and tells Telecom the call is over when the gateway no longer holds it. The native 30 s "answered but not taken over" timeout
// is only the safety net for this task not running.

import type { CallingHub, ClaimResult } from './hub'
import { sharedApp } from './shared'

/** The name PushHandler.HEADLESS_TASK has on the Kotlin side (a test reads both). */
export const INCOMING_CALL_TASK = 'PhotonVoxIncomingCall'

export interface IncomingCallData {
  callId?: unknown
  number?: unknown
  name?: unknown
}

const CALL_ID = /^[A-Za-z0-9._:-]{1,64}$/u

/** The task: connects and claims the call. Resolves when the call is claimed or known to be gone; never rejects (a failed task would only log). */
export function incomingCallTask(getHub: () => CallingHub = () => sharedApp().hub): (data: IncomingCallData) => Promise<ClaimResult | 'ignored'> {
  return async (data) => {
    const id = typeof data?.callId === 'string' ? data.callId : ''
    if (!CALL_ID.test(id)) return 'ignored'
    try {
      const hub = getHub()
      await hub.init()
      return await hub.claimPushed(id, { number: typeof data.number === 'string' ? data.number : '', name: typeof data.name === 'string' ? data.name : '' })
    } catch {
      return 'ignored'
    }
  }
}

/** What index.js does: registers the task with React Native's AppRegistry. */
export function registerIncomingCallTask(
  registry: { registerHeadlessTask(name: string, provider: () => (data: IncomingCallData) => Promise<unknown>): void },
  getHub?: () => CallingHub,
): void {
  registry.registerHeadlessTask(INCOMING_CALL_TASK, () => incomingCallTask(getHub))
}
