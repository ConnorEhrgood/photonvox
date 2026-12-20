package com.photonind.vox.modules

import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.modules.core.DeviceEventManagerModule

/**
 * (EventHub decides when an event may be delivered; this is the bridge call.) Events go to JS through RCTDeviceEventEmitter, named "<Module>.<event>" (src/native/events.ts listens to exactly those). The payload
 * is a map; a module with no listener yet drops the event (JS registers its listeners before it calls anything that can emit).
 */
object PVEvents {
  fun emit(context: ReactApplicationContext, module: String, event: String, payload: ReadableMap?) {
    if (!context.hasActiveReactInstance()) return
    context.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java).emit("$module.$event", payload)
  }
}
