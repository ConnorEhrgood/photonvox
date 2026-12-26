package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.push.PushBackend
import com.photonind.vox.telecom.SignedOutNotice

/**
 * PVPush (docs/A3-ANDROID.md, src/native/contract.ts): the FCM token and the wake-up data messages. Inert without google-services.json:
 * getToken answers null and no event is ever emitted ([PushBackend] is an empty shell in the `nofirebase` source set).
 */
class PVPushModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVPush"
    /** Emitted as "PVPush.<event>" through PVEvents. */
    val EVENTS = listOf("token", "message")
  }

  override fun getName(): String = NAME

  override fun initialize() {
    super.initialize()
    EventHub.attach(reactApplicationContext)
  }

  override fun invalidate() {
    EventHub.detach(reactApplicationContext)
    super.invalidate()
  }

  @ReactMethod
  fun getToken(promise: Promise) {
    try {
      PushBackend.getToken(reactApplicationContext) { token -> promise.resolve(token) }
    } catch (e: Exception) {
      // Firebase failed to start (a bad google-services.json): the token is simply not there, which the contract allows.
      promise.resolve(null)
    }
  }

  /** Signing out: this phone's push address stops working, so nobody can wake it for the person who left. Resolves whatever happened (no network, no Firebase). */
  @ReactMethod
  fun deleteToken(promise: Promise) {
    try {
      PushBackend.deleteToken(reactApplicationContext) { promise.resolve(null) }
    } catch (e: Exception) {
      promise.resolve(null)
    }
  }

  /** Shows or takes away the notification that this phone was signed out ([SignedOutNotice]). */
  @ReactMethod
  fun setSignedOutNotice(on: Boolean, promise: Promise) {
    SignedOutNotice(reactApplicationContext).run { if (on) show() else clear() }
    promise.resolve(null)
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {
    EventHub.listenerAdded(eventName)
  }

  @ReactMethod
  fun removeListeners(count: Double) {}
}
