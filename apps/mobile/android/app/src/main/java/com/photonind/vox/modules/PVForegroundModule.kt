package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.photonind.vox.telecom.ForegroundController

/**
 * PVForeground (docs/A3-ANDROID.md, src/native/contract.ts): the demo's "stay connected" mode. Android 14 lets a microphone service
 * start only from a visible app, so JS calls this from the toggle on screen, never from the background. Calls start the same service
 * themselves ([ForegroundController]).
 */
class PVForegroundModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVForeground"
    /** Emitted as "PVForeground.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  override fun getName(): String = NAME

  @ReactMethod
  fun start(options: ReadableMap, promise: Promise) {
    val title = if (options.hasKey("title")) options.getString("title") ?: "" else ""
    val text = if (options.hasKey("text")) options.getString("text") ?: "" else ""
    try {
      ForegroundController.stayConnected(reactApplicationContext, title, text)
      promise.resolve(null)
    } catch (e: SecurityException) {
      promise.reject("not_permitted", "the system refused the foreground service: ${e.javaClass.simpleName}")
    } catch (e: IllegalStateException) {
      // ForegroundServiceStartNotAllowedException (API 31+) is an IllegalStateException: the app is not in front.
      promise.reject("not_allowed", "the system does not allow a foreground service to start now")
    }
  }

  @ReactMethod
  fun stop(promise: Promise) {
    ForegroundController.stopStaying(reactApplicationContext)
    promise.resolve(null)
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
