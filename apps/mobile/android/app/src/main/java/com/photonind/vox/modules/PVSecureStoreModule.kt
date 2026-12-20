package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/** M0 stub of PVSecureStore (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVSecureStoreModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVSecureStore"
    /** Emitted as "PVSecureStore.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun get(key: String, promise: Promise) {
    promise.notImplemented(NAME, "get")
  }

  @ReactMethod
  fun set(key: String, value: String, promise: Promise) {
    promise.notImplemented(NAME, "set")
  }

  @ReactMethod
  fun remove(key: String, promise: Promise) {
    promise.notImplemented(NAME, "remove")
  }

  @ReactMethod
  fun clear(promise: Promise) {
    promise.notImplemented(NAME, "clear")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
