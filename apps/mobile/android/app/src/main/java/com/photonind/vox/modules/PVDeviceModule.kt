package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.BuildConfig

/** M0 stub of PVDevice (docs/A3-ANDROID.md, src/native/contract.ts). Every method rejects "not_implemented". */
class PVDeviceModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVDevice"
    /** Emitted as "PVDevice.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  override fun getName(): String = NAME

  /** Build-time demo defaults (apps/mobile/src/config.ts reads them as NativeModules.PVDevice.buildConfig). The one thing here that works. */
  override fun getConstants(): Map<String, Any> = mapOf(
    "buildConfig" to mapOf(
      "apiOrigin" to BuildConfig.PV_API_ORIGIN,
      "gatewayUrl" to BuildConfig.PV_GATEWAY_URL,
      "gatewaySpkiPins" to BuildConfig.PV_GATEWAY_SPKI_PINS.split(",").map { it.trim() }.filter { it.isNotEmpty() },
      "firebaseConfigured" to BuildConfig.FIREBASE_CONFIGURED,
      "debug" to BuildConfig.DEBUG,
      "versionName" to BuildConfig.VERSION_NAME,
      "versionCode" to BuildConfig.VERSION_CODE,
    ),
  )

  @ReactMethod
  fun getCellularState(promise: Promise) {
    promise.notImplemented(NAME, "getCellularState")
  }

  @ReactMethod
  fun isEmergencyNumber(number: String, promise: Promise) {
    promise.notImplemented(NAME, "isEmergencyNumber")
  }

  @ReactMethod
  fun openDialer(number: String, promise: Promise) {
    promise.notImplemented(NAME, "openDialer")
  }

  @ReactMethod
  fun getModel(promise: Promise) {
    promise.notImplemented(NAME, "getModel")
  }

  @ReactMethod
  fun getOsVersion(promise: Promise) {
    promise.notImplemented(NAME, "getOsVersion")
  }

  @ReactMethod
  fun getAppVersion(promise: Promise) {
    promise.notImplemented(NAME, "getAppVersion")
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
