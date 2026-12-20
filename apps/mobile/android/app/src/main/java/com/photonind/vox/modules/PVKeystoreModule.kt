package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/** M0 stub of PVKeystore (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVKeystoreModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVKeystore"
    /** Emitted as "PVKeystore.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun ensureKey(alias: String, promise: Promise) {
    promise.notImplemented(NAME, "ensureKey")
  }

  @ReactMethod
  fun sign(alias: String, dataBase64Url: String, promise: Promise) {
    promise.notImplemented(NAME, "sign")
  }

  @ReactMethod
  fun hasKey(alias: String, promise: Promise) {
    promise.notImplemented(NAME, "hasKey")
  }

  @ReactMethod
  fun deleteKey(alias: String, promise: Promise) {
    promise.notImplemented(NAME, "deleteKey")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
