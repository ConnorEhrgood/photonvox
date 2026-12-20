package com.photonind.vox.modules

import android.app.KeyguardManager
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.BuildConfig
import com.photonind.vox.device.DeviceNames
import com.photonind.vox.device.DeviceReader
import com.photonind.vox.device.DialerNumber

/**
 * PVDevice (docs/A3-ANDROID.md, src/native/contract.ts): what the phone is and the cellular state `route()` needs. 911 is never placed
 * here: [openDialer] uses ACTION_DIAL only (the user taps Call in the system dialer), never ACTION_CALL, never VoIP.
 */
class PVDeviceModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVDevice"
    /** Emitted as "PVDevice.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
  }

  private val reader by lazy { DeviceReader(reactApplicationContext) }

  override fun getName(): String = NAME

  /** Build-time demo defaults (apps/mobile/src/config.ts reads them as NativeModules.PVDevice.buildConfig). */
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
    try {
      val c = reader.cellular()
      promise.resolve(
        Payloads.map(
          "hasTelephony" to c.hasTelephony, "serviceState" to c.serviceState, "airplaneMode" to c.airplaneMode, "simState" to c.simState,
        ),
      )
    } catch (e: Exception) {
      promise.reject("device_error", "getCellularState failed: ${e.javaClass.simpleName}")
    }
  }

  @ReactMethod
  fun isEmergencyNumber(number: String, promise: Promise) {
    promise.resolve(reader.isEmergencyNumber(number))
  }

  @ReactMethod
  fun openDialer(number: String, promise: Promise) {
    val digits = DialerNumber.sanitize(number) ?: return promise.reject("invalid_number", "not a dialable number")
    val intent = Intent(Intent.ACTION_DIAL, Uri.fromParts("tel", digits, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
      (reactApplicationContext.currentActivity ?: reactApplicationContext).startActivity(intent)
      promise.resolve(null)
    } catch (e: ActivityNotFoundException) {
      promise.reject("no_dialer", "this phone has no dialer")
    } catch (e: SecurityException) {
      promise.reject("dialer_blocked", "the system refused to open the dialer")
    }
  }

  @ReactMethod
  fun getModel(promise: Promise) {
    promise.resolve(DeviceNames.model(Build.MANUFACTURER, Build.MODEL))
  }

  @ReactMethod
  fun getOsVersion(promise: Promise) {
    promise.resolve(DeviceNames.osVersion(Build.VERSION.RELEASE, Build.VERSION.SDK_INT))
  }

  @ReactMethod
  fun getAppVersion(promise: Promise) {
    promise.resolve(BuildConfig.VERSION_NAME)
  }

  /**
   * While a call keeps the app over the lock screen (LockScreenPolicy), only the call screen may be reachable there. Anything else
   * (the dialer for an added call) asks first: resolves true when the keyguard is not showing or the person unlocks, false when they
   * cancel, there is no screen, or the system refuses. Never throws.
   */
  @ReactMethod
  fun requestUnlock(promise: Promise) {
    val km = reactApplicationContext.getSystemService(KeyguardManager::class.java)
    if (km == null || !km.isKeyguardLocked) return promise.resolve(true)
    val activity = reactApplicationContext.currentActivity ?: return promise.resolve(false)
    activity.runOnUiThread {
      try {
        km.requestDismissKeyguard(
          activity,
          object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() = promise.resolve(true)
            override fun onDismissCancelled() = promise.resolve(false)
            override fun onDismissError() = promise.resolve(false)
          },
        )
      } catch (e: Exception) {
        promise.resolve(false)
      }
    }
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
