// The headless JS task that brings "Stay connected" back when the app has no screen (December audit, APP-6): Android ended the process, or the app was
// updated. The native side has started the foreground service again (StayConnected.kt) and boots this; it makes the hub the UI will use, which connects
// because the setting is on, and waits until the line is up so that the phone does not sleep halfway.

import type { CallingHub } from './hub'
import { sharedApp } from './shared'

/** The name PhotonHeadlessService.STAY_TASK has on the Kotlin side (a test reads both). */
export const STAY_CONNECTED_TASK = 'PhotonVoxStayConnected'
/** Under the native side's own limit for the task (60 s). */
const READY_MS = 30_000

/** Resolves when the line is up, or this phone is not paired, or after 30 seconds. Never rejects. */
export function stayConnectedTask(getHub: () => CallingHub = () => sharedApp().hub): () => Promise<boolean> {
  return async () => {
    try {
      const hub = getHub()
      await hub.init()
      return await hub.whenReady(READY_MS)
    } catch {
      return false
    }
  }
}

export function registerStayConnectedTask(
  registry: { registerHeadlessTask(name: string, provider: () => () => Promise<unknown>): void },
  getHub?: () => CallingHub,
): void {
  registry.registerHeadlessTask(STAY_CONNECTED_TASK, () => stayConnectedTask(getHub))
}
