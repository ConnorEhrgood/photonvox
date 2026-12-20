package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap

/** M0 stub of PVForeground (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVForegroundModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVForeground"
    /** Emitted as "PVForeground.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun start(options: ReadableMap, promise: Promise) {
    promise.notImplemented(NAME, "start")
  }

  @ReactMethod
  fun stop(promise: Promise) {
    promise.notImplemented(NAME, "stop")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
