package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap

/** M0 stub of PVTelecom (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVTelecomModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVTelecom"
    /** Emitted as "PVTelecom.<event>" through PVEvents. */
    val EVENTS = listOf("answer", "reject", "disconnect", "hold", "unhold", "mute", "audioRoute")
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun registerPhoneAccount(promise: Promise) {
    promise.notImplemented(NAME, "registerPhoneAccount")
  }

  @ReactMethod
  fun reportIncomingCall(call: ReadableMap, promise: Promise) {
    promise.notImplemented(NAME, "reportIncomingCall")
  }

  @ReactMethod
  fun startOutgoingCall(call: ReadableMap, promise: Promise) {
    promise.notImplemented(NAME, "startOutgoingCall")
  }

  @ReactMethod
  fun setActive(callId: String, promise: Promise) {
    promise.notImplemented(NAME, "setActive")
  }

  @ReactMethod
  fun setHeld(callId: String, promise: Promise) {
    promise.notImplemented(NAME, "setHeld")
  }

  @ReactMethod
  fun endCall(callId: String, reason: String, promise: Promise) {
    promise.notImplemented(NAME, "endCall")
  }

  @ReactMethod
  fun setMuted(muted: Boolean, promise: Promise) {
    promise.notImplemented(NAME, "setMuted")
  }

  @ReactMethod
  fun setAudioRoute(route: String, promise: Promise) {
    promise.notImplemented(NAME, "setAudioRoute")
  }

  @ReactMethod
  fun getAudioRoutes(promise: Promise) {
    promise.notImplemented(NAME, "getAudioRoutes")
  }

  @ReactMethod
  fun requestPermissions(promise: Promise) {
    promise.notImplemented(NAME, "requestPermissions")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
