package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/** M0 stub of PVPush (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVPushModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVPush"
    /** Emitted as "PVPush.<event>" through PVEvents. */
    val EVENTS = listOf("token", "message")
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun getToken(promise: Promise) {
    promise.notImplemented(NAME, "getToken")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
