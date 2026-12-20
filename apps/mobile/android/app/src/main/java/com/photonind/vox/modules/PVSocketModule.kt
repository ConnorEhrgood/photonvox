package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.bridge.ReadableMap

/** M0 stub of PVSocket (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVSocketModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVSocket"
    /** Emitted as "PVSocket.<event>" through PVEvents. */
    val EVENTS = listOf("open", "message", "close", "error")
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun open(url: String, subprotocols: ReadableArray, spkiPinsBase64: ReadableArray, headers: ReadableMap, promise: Promise) {
    promise.notImplemented(NAME, "open")
  }

  @ReactMethod
  fun send(socketId: Double, text: String, promise: Promise) {
    promise.notImplemented(NAME, "send")
  }

  @ReactMethod
  fun close(socketId: Double, code: Double, reason: String, promise: Promise) {
    promise.notImplemented(NAME, "close")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
