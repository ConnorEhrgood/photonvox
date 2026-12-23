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
import com.photonind.vox.device.BrowserUrl
import com.photonind.vox.device.DeviceReader
import com.photonind.vox.device.DialerNumber
import com.photonind.vox.util.B64Url
import java.security.SecureRandom

/**
 * PVDevice (docs/A3-ANDROID.md, src/native/contract.ts): what the phone is and the cellular state `route()` needs. 911 is never placed
 * here: [openDialer] uses ACTION_DIAL only (the user taps Call in the system dialer), never ACTION_CALL, never VoIP.
 */
class PVDeviceModule(
  context: ReactApplicationContext,
  /** The PhotonID issuer openBrowser may open pages of (the build's; a test passes its own). */
  private val oidcIssuer: String = BuildConfig.PV_OIDC_ISSUER,
  /** Whether a plain-http sign-in page is allowed (debug builds only). */
  private val allowHttp: Boolean = BuildConfig.DEBUG,
) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVDevice"
    /** Emitted as "PVDevice.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
    private val random = SecureRandom()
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
      "commit" to BuildConfig.PV_COMMIT,
      "oidcIssuer" to BuildConfig.PV_OIDC_ISSUER,
      "oidcClientId" to BuildConfig.PV_OIDC_CLIENT_ID,
      "oidcProject" to BuildConfig.PV_OIDC_PROJECT,
      "oidcRedirectHost" to BuildConfig.PV_OIDC_REDIRECT_HOST,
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
    } catch (e: RuntimeException) {
      // Whatever a ROM throws, JS must hear of it: it then places the 911 call over PhotonVox (hub.ts handOff).
      promise.reject("dialer_failed", "the dialer could not be opened: ${e.javaClass.simpleName}")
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
    promise.resolve(DeviceNames.appVersion(BuildConfig.VERSION_NAME, BuildConfig.PV_COMMIT))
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

  /** 16 to 64 random bytes from SecureRandom, base64url: the PhotonID sign-in's PKCE verifier and state (Hermes has no secure random). */
  @ReactMethod
  fun randomBytes(count: Int, promise: Promise) {
    if (count < 16 || count > 64) return promise.reject("invalid_count", "count must be 16 to 64")
    val bytes = ByteArray(count)
    random.nextBytes(bytes)
    promise.resolve(B64Url.encode(bytes))
  }

  /** Opens PhotonID's sign-in page in the phone's browser (BrowserUrl says which pages), for the person to sign in there. */
  @ReactMethod
  fun openBrowser(url: String, promise: Promise) {
    val checked = BrowserUrl.check(url, oidcIssuer, allowHttp) ?: return promise.reject("invalid_url", "not the PhotonID sign-in page")
    val intent = Intent(Intent.ACTION_VIEW, Uri.parse(checked)).addCategory(Intent.CATEGORY_BROWSABLE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
      (reactApplicationContext.currentActivity ?: reactApplicationContext).startActivity(intent)
      promise.resolve(null)
    } catch (e: ActivityNotFoundException) {
      promise.reject("no_browser", "this phone has no browser")
    } catch (e: SecurityException) {
      promise.reject("browser_blocked", "the system refused to open the browser")
    }
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
