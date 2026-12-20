package com.photonind.vox.telecom

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.telecom.CallAudioState
import android.telecom.Connection
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import com.photonind.vox.device.DeviceReader
import com.photonind.vox.modules.EventHub
import java.util.concurrent.ConcurrentHashMap

/**
 * The process-wide owner of calls: PVTelecom's commands, Telecom's callbacks (through [PhotonConnection]) and the push path all meet
 * here, so a call reported by a push before JS is running and the same call reported later by JS are one call. Events to JS go through
 * [EventHub], which holds them until JS subscribes (a call answered from the lock screen before the bundle has loaded).
 */
class TelecomController private constructor(private val app: Context) {
  companion object {
    const val ACCOUNT_ID = "photonvox"
    /** A call a push reported that JS has not claimed (the engine never connected) is ended as missed after this. */
    const val UNCLAIMED_MS = 60_000L

    @Volatile private var instance: TelecomController? = null

    fun get(context: Context): TelecomController =
      instance ?: synchronized(this) { instance ?: TelecomController(context.applicationContext).also { instance = it } }

    /** Tests only. */
    fun resetForTest() {
      synchronized(this) { instance = null }
    }
  }

  val registry = CallRegistry<PhotonConnection>()
  private val notifier = IncomingCallNotifier(app)
  private val main = Handler(Looper.getMainLooper())
  private val unclaimed = ConcurrentHashMap.newKeySet<String>()
  @Volatile private var preferredRoute: String? = null
  @Volatile private var muted = false

  private fun telecom(): TelecomManager = app.getSystemService(TelecomManager::class.java)

  fun accountHandle(): PhoneAccountHandle = PhoneAccountHandle(ComponentName(app, PhotonConnectionService::class.java), ACCOUNT_ID)

  fun emit(event: String, payload: Map<String, Any?>) = EventHub.emit("PVTelecom.$event", payload)

  // --- the app's commands ------------------------------------------------------------------------------------------------------

  /** Idempotent. Self-managed: Telecom draws no UI and the account takes calls to tel: and sip: addresses. */
  fun registerPhoneAccount() {
    val account = PhoneAccount.builder(accountHandle(), "PhotonVox")
      .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED)
      .addSupportedUriScheme(PhoneAccount.SCHEME_TEL)
      .addSupportedUriScheme(PhoneAccount.SCHEME_SIP)
      .build()
    telecom().registerPhoneAccount(account)
  }

  /**
   * Hands an incoming call to Telecom, which asks [PhotonConnectionService] for the Connection and then to show the incoming-call UI.
   * `fromPush`: the call comes from a push, before JS exists; it is ended as missed if JS never claims it. False when the id is already
   * known (JS reporting a call the push already reported claims it).
   */
  fun reportIncoming(info: CallInfo, fromPush: Boolean): Boolean {
    if (!fromPush) unclaimed.remove(info.callId)
    if (!registry.markPending(info)) return false
    ForegroundController.callStarted(app)
    try {
      registerPhoneAccount()
      val (scheme, part) = CallAddress.of(info.number)
      val extras = android.os.Bundle().apply {
        putParcelable(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS, Uri.fromParts(scheme, part, null))
        putBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS, CallExtras.toBundle(info))
      }
      telecom().addNewIncomingCall(accountHandle(), extras)
    } catch (e: Exception) {
      remove(info.callId)
      throw e
    }
    if (fromPush) {
      unclaimed.add(info.callId)
      main.postDelayed({ if (unclaimed.remove(info.callId) && registry.isKnown(info.callId)) missed(info.callId) }, UNCLAIMED_MS)
    }
    return true
  }

  fun startOutgoing(info: CallInfo): Boolean {
    if (!registry.markPending(info)) return false
    ForegroundController.callStarted(app)
    try {
      registerPhoneAccount()
      val osEmergency = DeviceReader(app).isEmergencyNumber(info.number)
      val (scheme, part) = CallAddress.of(info.number, osEmergency)
      val extras = android.os.Bundle().apply {
        putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, accountHandle())
        putBundle(TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS, CallExtras.toBundle(info))
      }
      telecom().placeCall(Uri.fromParts(scheme, part, null), extras)
    } catch (e: Exception) {
      remove(info.callId)
      throw e
    }
    return true
  }

  /** The call is connected (the user answered, or the far end did). Also takes a held call off hold. False for an unknown call. */
  fun setActive(callId: String): Boolean = registry.withCall(callId) { c ->
    c.setActive()
    notifier.cancel(callId)
    preferredRoute?.let { r -> AudioRoutes.mask(r)?.let { m -> if (r != AudioRoutes.BLUETOOTH || hasRoute(c, r)) setRoute(c, m) } }
    ForegroundController.refresh(app)
  }

  fun setHeld(callId: String): Boolean = registry.withCall(callId) { it.setOnHold() }

  /** Ends the call with Telecom's cause for `reason`. Idempotent: an unknown call is already over. */
  fun endCall(callId: String, reason: String) {
    unclaimed.remove(callId)
    registry.withCall(callId) { c -> finish(c, EndReasons.cause(reason)) }
  }

  /** What the app says about the microphone. The engine mutes the track; Telecom only needs to know for the system UI's sake. */
  fun setMuted(value: Boolean) {
    muted = value
    registry.primary()?.muted = value
  }

  fun isMuted(): Boolean = muted

  /** Null when done, else the error code to reject with. */
  fun setAudioRoute(route: String): String? {
    val mask = AudioRoutes.mask(route) ?: return "route_unavailable"
    val c = registry.primary()
    if (c == null) {
      if (route == AudioRoutes.BLUETOOTH) return "route_unavailable"
      preferredRoute = route
      return null
    }
    if (!hasRoute(c, route)) return "route_unavailable"
    preferredRoute = route
    setRoute(c, mask)
    return null
  }

  fun audioRoutes(): Map<String, Any?> {
    val st = registry.primary()?.let { audioState(it) }
    if (st != null) return AudioRoutes.payload(st.route, st.supportedRouteMask)
    val cur = if (preferredRoute == AudioRoutes.SPEAKER) AudioRoutes.SPEAKER else AudioRoutes.EARPIECE
    val available = buildList {
      add(AudioRoutes.EARPIECE)
      add(AudioRoutes.SPEAKER)
      if (bluetoothConnected()) add(AudioRoutes.BLUETOOTH)
    }
    return mapOf("current" to cur, "available" to available)
  }

  // --- Telecom's side ----------------------------------------------------------------------------------------------------------

  /** Telecom asked for a Connection. The id comes from the request's extras; operations that waited for it run now. */
  fun createConnection(info: CallInfo, incoming: Boolean, address: Uri?): Connection {
    if (registry.markPending(info)) ForegroundController.callStarted(app)
    val c = PhotonConnection(info, incoming, this)
    if (address != null) c.setAddress(address, TelecomManager.PRESENTATION_ALLOWED)
    if (incoming) c.setRinging() else c.setDialing()
    registry.attach(info.callId, c)
    return c
  }

  /** Telecom would not make the Connection (another call, a system limit): tell JS the call is gone. */
  fun telecomRefused(callId: String) {
    unclaimed.remove(callId)
    emit("disconnect", mapOf("callId" to callId))
    remove(callId)
  }

  fun showIncoming(c: PhotonConnection) {
    notifier.show(c.info)
  }

  fun connectionAnswered(c: PhotonConnection) {
    unclaimed.remove(c.info.callId)
    notifier.cancel(c.info.callId)
    emit("answer", mapOf("callId" to c.info.callId))
  }

  fun connectionRejected(c: PhotonConnection) {
    emit("reject", mapOf("callId" to c.info.callId))
    finish(c, DisconnectCause.REJECTED)
  }

  fun connectionDisconnected(c: PhotonConnection) {
    emit("disconnect", mapOf("callId" to c.info.callId))
    finish(c, DisconnectCause.LOCAL)
  }

  // --- the incoming-call notification's actions --------------------------------------------------------------------------------

  fun userAnswer(callId: String) {
    registry.withCall(callId) { connectionAnswered(it) }
  }

  fun userReject(callId: String) {
    registry.withCall(callId) { connectionRejected(it) }
  }

  /** MainActivity's intent: the Answer action of the notification (a full-screen intent alone has no action). Consumed once. */
  fun handleIntent(intent: Intent?) {
    if (intent == null) return
    val action = intent.getStringExtra(IncomingCallNotifier.EXTRA_ACTION) ?: return
    val id = intent.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID)
    intent.removeExtra(IncomingCallNotifier.EXTRA_ACTION)
    if (id != null && action == IncomingCallNotifier.ACTION_ANSWER) userAnswer(id)
  }

  // --- internals ---------------------------------------------------------------------------------------------------------------

  private fun missed(callId: String) {
    emit("disconnect", mapOf("callId" to callId))
    endCall(callId, "missed")
  }

  private fun finish(c: PhotonConnection, cause: Int) {
    c.finish(cause)
    remove(c.info.callId)
  }

  /** Forgets a call and ends its per-call work exactly once. */
  private fun remove(callId: String) {
    if (registry.remove(callId)) {
      notifier.cancel(callId)
      ForegroundController.callEnded(app)
    }
  }

  @Suppress("DEPRECATION")
  private fun audioState(c: PhotonConnection): CallAudioState? = c.lastAudio ?: c.callAudioState

  private fun hasRoute(c: PhotonConnection, route: String): Boolean {
    val st = audioState(c)
    val supported = st?.supportedRouteMask ?: (CallAudioState.ROUTE_WIRED_OR_EARPIECE or CallAudioState.ROUTE_SPEAKER)
    return AudioRoutes.isAvailable(route, supported)
  }

  @Suppress("DEPRECATION")
  private fun setRoute(c: PhotonConnection, mask: Int) {
    c.setAudioRoute(mask)
  }

  private fun bluetoothConnected(): Boolean = try {
    val am = app.getSystemService(android.media.AudioManager::class.java)
    am.getDevices(android.media.AudioManager.GET_DEVICES_OUTPUTS).any {
      it.type == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO || it.type == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
    }
  } catch (e: Exception) {
    false
  }

  /** The system's full-screen-intent special access (Android 14+); earlier releases always have it. */
  fun canUseFullScreenIntent(): Boolean =
    Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE ||
      app.getSystemService(android.app.NotificationManager::class.java).canUseFullScreenIntent()
}
