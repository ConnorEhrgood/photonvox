// The one native bundle and hub of this JS runtime. The Activity's UI (App.tsx) and the headless task a pushed call boots with the app
// killed (index.js, src/calling/incomingCall.ts) share them, so a call answered from the lock screen before the UI exists is the same
// call the UI then shows.

import type { NativeBundle } from '../native/registry'
import { realNative } from '../native/registry'
import { createHub } from './createHub'
import type { CallingHub } from './hub'

let made: { bundle: NativeBundle; hub: CallingHub } | undefined

/** Made on first use (the modules must be linked, else this throws MissingNativeModule, which App.tsx shows). */
export function sharedApp(): { bundle: NativeBundle; hub: CallingHub } {
  if (made === undefined) {
    const bundle = realNative()
    made = { bundle, hub: createHub(bundle) }
  }
  return made
}

/** Tests only. */
export function resetSharedApp(): void {
  made = undefined
}
