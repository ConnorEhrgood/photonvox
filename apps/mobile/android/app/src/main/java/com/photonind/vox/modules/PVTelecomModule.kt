package com.photonind.vox.modules

import android.Manifest
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.modules.core.PermissionAwareActivity
import com.facebook.react.modules.core.PermissionListener
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.PermissionPlan
import com.photonind.vox.telecom.RingState
import com.photonind.vox.telecom.TelecomController

/**
 * PVTelecom (docs/A3-ANDROID.md, src/native/contract.ts): self-managed Telecom. The logic is in [TelecomController]; this is the
 * bridge. Events (answer, reject, disconnect, hold, unhold, mute, audioRoute) go through [EventHub], which holds them until JS has
 * subscribed. 911 is never placed through here: the engine's route() hands it to the phone's dialer (PVDevice.openDialer).
 */
class PVTelecomModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVTelecom"
    /** Emitted as "PVTelecom.<event>" through PVEvents. */
    val EVENTS = listOf("answer", "reject", "disconnect", "hold", "unhold", "mute", "audioRoute")
    private const val PERMISSION_REQUEST = 7301
  }

  private val controller by lazy { TelecomController.get(reactApplicationContext) }

  override fun getName(): String = NAME

  override fun initialize() {
    super.initialize()
    EventHub.attach(reactApplicationContext)
  }

  override fun invalidate() {
    EventHub.detach(reactApplicationContext)
    super.invalidate()
  }

  private inline fun guarded(promise: Promise, what: String, body: () -> Unit) {
    try {
      body()
    } catch (e: TelecomController.EmergencyNumberRefused) {
      promise.reject("emergency_number", "$what: an emergency number is never placed through PhotonVox's Telecom account")
    } catch (e: SecurityException) {
      promise.reject("not_permitted", "$what: the system refused (${e.javaClass.simpleName})")
    } catch (e: Exception) {
      promise.reject("telecom_error", "$what failed: ${e.javaClass.simpleName}")
    }
  }

  private fun callOf(call: ReadableMap): CallInfo? {
    val id = if (call.hasKey("callId")) call.getString("callId") else null
    if (id.isNullOrEmpty()) return null
    val number = if (call.hasKey("number")) call.getString("number") else null
    val name = if (call.hasKey("name")) call.getString("name") else null
    return CallInfo(id, number ?: "", name ?: "")
  }

  @ReactMethod
  fun registerPhoneAccount(promise: Promise) {
    guarded(promise, "registerPhoneAccount") {
      controller.registerPhoneAccount()
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun reportIncomingCall(call: ReadableMap, promise: Promise) {
    val info = callOf(call) ?: return promise.reject("bad_call", "callId is required")
    guarded(promise, "reportIncomingCall") {
      controller.reportIncoming(info, fromPush = false)
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun startOutgoingCall(call: ReadableMap, promise: Promise) {
    val info = callOf(call) ?: return promise.reject("bad_call", "callId is required")
    guarded(promise, "startOutgoingCall") {
      controller.startOutgoing(info)
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun setActive(callId: String, promise: Promise) {
    guarded(promise, "setActive") {
      if (controller.setActive(callId)) promise.resolve(null) else promise.reject("no_call", "no such call")
    }
  }

  @ReactMethod
  fun setHeld(callId: String, promise: Promise) {
    guarded(promise, "setHeld") {
      if (controller.setHeld(callId)) promise.resolve(null) else promise.reject("no_call", "no such call")
    }
  }

  @ReactMethod
  fun endCall(callId: String, reason: String, promise: Promise) {
    guarded(promise, "endCall") {
      controller.endCall(callId, reason)
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun setMuted(muted: Boolean, promise: Promise) {
    controller.setMuted(muted)
    promise.resolve(null)
  }

  @ReactMethod
  fun setAudioRoute(route: String, promise: Promise) {
    guarded(promise, "setAudioRoute") {
      val error = controller.setAudioRoute(route)
      if (error == null) promise.resolve(null) else promise.reject(error, "that route is not available")
    }
  }

  @ReactMethod
  fun getAudioRoutes(promise: Promise) {
    guarded(promise, "getAudioRoutes") { promise.resolve(Payloads.fromMap(controller.audioRoutes())) }
  }

  @ReactMethod
  fun setRingback(on: Boolean, promise: Promise) {
    guarded(promise, "setRingback") {
      controller.setRingback(on)
      promise.resolve(null)
    }
  }

  private fun granted(permission: String): Boolean =
    reactApplicationContext.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

  private fun permissionState(): Map<String, Any?> {
    val nm = reactApplicationContext.getSystemService(NotificationManager::class.java)
    return mapOf(
      "microphone" to PermissionPlan.state(granted(Manifest.permission.RECORD_AUDIO)),
      "notifications" to PermissionPlan.state(nm.areNotificationsEnabled()),
      "fullScreenIntent" to PermissionPlan.state(controller.canUseFullScreenIntent()),
      "phoneState" to PermissionPlan.state(granted(Manifest.permission.READ_PHONE_STATE)),
    )
  }

  /** Android 14+: the full-screen-intent special access has no dialog; its settings page is the only way, and it answers nothing. */
  private fun openFullScreenIntentSettings() {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE || controller.canUseFullScreenIntent()) return
    val intent = Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:${reactApplicationContext.packageName}"))
      .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
      (reactApplicationContext.currentActivity ?: reactApplicationContext).startActivity(intent)
    } catch (e: Exception) {
      // no such settings page on this ROM: the state stays 'denied' and the app says so
    }
  }

  @ReactMethod
  fun requestPermissions(promise: Promise) {
    guarded(promise, "requestPermissions") {
      val missing = PermissionPlan.toRequest(
        Build.VERSION.SDK_INT,
        granted(Manifest.permission.RECORD_AUDIO),
        Build.VERSION.SDK_INT < 33 || granted(PermissionPlan.POST_NOTIFICATIONS),
        granted(Manifest.permission.READ_PHONE_STATE),
      )
      fun finish() {
        guarded(promise, "requestPermissions") {
          openFullScreenIntentSettings()
          promise.resolve(Payloads.fromMap(permissionState()))
        }
      }
      if (missing.isEmpty()) return@guarded finish()
      val activity = reactApplicationContext.currentActivity as? PermissionAwareActivity
        ?: return@guarded promise.reject("no_activity", "no screen to ask on")
      activity.requestPermissions(
        missing.toTypedArray(), PERMISSION_REQUEST,
        PermissionListener { _, _, _ ->
          finish()
          true
        },
      )
    }
  }

  /** Whether a call can ring here now ([RingState]). Asks nothing and changes nothing. */
  @ReactMethod
  fun getRingState(promise: Promise) {
    guarded(promise, "getRingState") { promise.resolve(Payloads.fromMap(RingState.read(reactApplicationContext, controller.canUseFullScreenIntent()))) }
  }

  /** Opens the phone's settings page for one of the things [getRingState] names. */
  @ReactMethod
  fun openRingSettings(what: String, promise: Promise) {
    guarded(promise, "openRingSettings") {
      val pages = RingState.settings(reactApplicationContext, what) ?: return@guarded promise.reject("bad_setting", "no such setting")
      if (RingState.open(reactApplicationContext.currentActivity ?: reactApplicationContext, pages)) promise.resolve(null) else promise.reject("no_settings", "this phone has no such settings page")
    }
  }

  /** Takes away the missed-call notifications: the person has seen them (Recents), or signs out. */
  @ReactMethod
  fun clearMissedCalls(promise: Promise) {
    guarded(promise, "clearMissedCalls") {
      controller.missedCalls.clearAll()
      promise.resolve(null)
    }
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {
    EventHub.listenerAdded(eventName)
  }

  @ReactMethod
  fun removeListeners(count: Double) {}
}
