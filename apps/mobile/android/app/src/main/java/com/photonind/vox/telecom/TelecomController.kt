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
    /** A call that was answered must be taken over by JS (setActive or endCall) within this, else it is ended as an error. */
    const val ANSWERED_CLAIM_MS = 30_000L

    @Volatile private var instance: TelecomController? = null

    fun get(context: Context): TelecomController =
      instance ?: synchronized(this) { instance ?: TelecomController(context.applicationContext).also { instance = it } }

    /** Tests only. */
    fun resetForTest() {
      synchronized(this) { instance = null }
    }
  }

  val registry = CallRegistry<PhotonConnection>()
  private val notifier = IncomingCallNotifier(app).also { it.cancelStale() } // a new process knows no call: nothing may still ring
  val missedCalls = MissedCalls(app)
  private val main = Handler(Looper.getMainLooper())
  private val unclaimed = ConcurrentHashMap.newKeySet<String>()
  private val answeredUnclaimed = ConcurrentHashMap.newKeySet<String>()
  /** Pushed calls left to JS because it was running, newest last: nothing rings before JS has the call, so one it never gets would leave no trace. */
  private val leftToJs = object : LinkedHashMap<String, CallInfo>() {
    override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, CallInfo>?) = size > 32
  }
  /** MainActivity's hook: called (on any thread) when a call is added to or removed from the process. */
  @Volatile var onCallsChanged: (() -> Unit)? = null
  /** Tests only: the tone the ringback plays. */
  @Volatile var toneFactory: () -> ToneSink? = { AndroidToneSink.create() }
  private val ringback = Ringback { toneFactory() }
  @Volatile private var preferredRoute: String? = null
  @Volatile private var muted = false

  private fun telecom(): TelecomManager = app.getSystemService(TelecomManager::class.java)

  fun accountHandle(): PhoneAccountHandle = PhoneAccountHandle(ComponentName(app, PhotonConnectionService::class.java), ACCOUNT_ID)

  fun callCount(): Int = registry.size()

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
    takeLeftToJs(info.callId) // it rings here now
    if (!registry.markPending(info)) return false
    ForegroundController.callStarted(app)
    changed()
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

  fun leaveToJs(info: CallInfo) {
    synchronized(leftToJs) { leftToJs[info.callId] = info }
  }

  private fun takeLeftToJs(callId: String): CallInfo? = synchronized(leftToJs) { leftToJs.remove(callId) }

  /** startOutgoing was given an emergency number: it is never placed (see [CallAddress.refusesPlaceCall]). */
  class EmergencyNumberRefused : IllegalArgumentException("an emergency number is never placed through Telecom")

  /**
   * Registers an outgoing call with Telecom. A call PhotonVox carries over the internet for an emergency (voip911) arrives with the
   * number [CallAddress.EMERGENCY_LABEL]: it is given to Telecom as `sip:emergency@photonvox.invalid` for this self-managed account, so
   * `placeCall` is never made on an emergency number and no cellular call can result. A real emergency number is refused. A call to an
   * ordinary extension whose digits the OS calls an emergency number (112 as a colleague's line) arrives with [CallAddress.EXTENSION_LABEL]
   * and is given to Telecom as `sip:extension@photonvox.invalid`, the same way: the app's route() decided it, Telecom never sees the digits.
   */
  fun startOutgoing(info: CallInfo): Boolean {
    val osEmergency = DeviceReader(app).isEmergencyNumber(info.number)
    if (CallAddress.refusesPlaceCall(info.number, osEmergency)) throw EmergencyNumberRefused()
    if (!registry.markPending(info)) return false
    ForegroundController.callStarted(app)
    changed()
    try {
      registerPhoneAccount()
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
    answeredUnclaimed.remove(callId)
    ringback.set(false) // answered: the far end's own audio takes over
    c.setActive()
    notifier.cancel(callId)
    preferredRoute?.let { r -> AudioRoutes.mask(r)?.let { m -> if (r != AudioRoutes.BLUETOOTH || hasRoute(c, r)) setRoute(c, m) } }
    ForegroundController.refresh(app)
  }

  fun setHeld(callId: String): Boolean = registry.withCall(callId) { it.setOnHold() }

  /** The ringback of an outgoing call that rings with no early media (JS decides when; it is also stopped when no call is left). */
  fun setRingback(on: Boolean) {
    if (on && registry.size() == 0) return // no call: nothing to ring back for (a late `on` after the call ended)
    ringback.set(on)
  }

  fun isRingbackOn(): Boolean = ringback.isOn()

  /** Ends the call with Telecom's cause for `reason`. Idempotent: an unknown call is already over. */
  fun endCall(callId: String, reason: String) {
    unclaimed.remove(callId)
    val taken = answeredUnclaimed.remove(callId)
    val known = registry.withCall(callId) { c ->
      if (reason == "missed" && !taken && rings(c)) missedCalls.show(c.info, certain = true)
      finish(c, EndReasons.cause(reason))
    }
    if (known) return
    // JS was up and never got the call (no connection in time, or the caller gave up first): it did not ring, and this is all the person will see of it.
    val never = takeLeftToJs(callId)
    if (never != null && reason == "missed") missedCalls.show(never, certain = false)
    // The cancel push ended it here first and could not say why it stopped ringing; now it is known.
    if (reason == "answered_elsewhere") missedCalls.clear(callId)
  }

  private fun rings(c: PhotonConnection): Boolean = c.incoming && c.state == Connection.STATE_RINGING

  /**
   * A cancel push: the caller hung up, or another device answered. Ends the call only while it is still ringing here (a call already
   * answered and running is the engine's to end, and a late push must not cut it off). For an unknown call: a trace an answered call left
   * (`why` came later than the call's end) goes, and a call JS was still connecting for ([leaveToJs]) leaves one.
   */
  fun cancelRinging(callId: String, why: CancelReason = CancelReason.UNKNOWN) {
    unclaimed.remove(callId)
    val known = registry.withCall(callId) { c ->
      // An answered call stays RINGING in Telecom's eyes until JS sets it active: answeredUnclaimed says the user already took it.
      if (rings(c) && callId !in answeredUnclaimed) {
        if (why != CancelReason.ANSWERED) missedCalls.show(c.info, certain = why == CancelReason.GONE)
        finish(c, EndReasons.cause(if (why == CancelReason.ANSWERED) "answered_elsewhere" else "remote"))
      }
    }
    if (known) return
    val never = takeLeftToJs(callId)
    if (why == CancelReason.ANSWERED) missedCalls.clear(callId)
    else if (never != null) missedCalls.show(never, certain = why == CancelReason.GONE)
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
    if (registry.markPending(info)) {
      ForegroundController.callStarted(app)
      changed()
    }
    val c = PhotonConnection(info, incoming, this)
    if (address != null) c.setAddress(address, TelecomManager.PRESENTATION_ALLOWED)
    if (incoming) c.setRinging() else c.setDialing()
    registry.attach(info.callId, c)
    return c
  }

  /** Telecom would not make the Connection (another call, a system limit): tell JS the call is gone. */
  fun telecomRefused(callId: String) {
    unclaimed.remove(callId)
    answeredUnclaimed.remove(callId)
    emit("disconnect", mapOf("callId" to callId))
    remove(callId)
  }

  fun showIncoming(c: PhotonConnection) {
    notifier.show(c.info)
  }

  fun connectionAnswered(c: PhotonConnection) {
    val id = c.info.callId
    unclaimed.remove(id)
    notifier.cancel(id)
    // JS now owns the call and must connect it (setActive) or end it. If it never does (the bundle failed to start, no headless task
    // registered), the Connection would ring forever with no notification: end it as an error. Marked before the event, so a quick
    // setActive from JS cannot be followed by the mark.
    answeredUnclaimed.add(id)
    emit("answer", mapOf("callId" to id))
    main.postDelayed({ if (answeredUnclaimed.remove(id) && registry.isKnown(id)) failed(id) }, ANSWERED_CLAIM_MS)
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
    if (!registry.withCall(callId) { connectionAnswered(it) }) notifier.cancel(callId) // a notification left by a call this process lost
  }

  fun userReject(callId: String) {
    if (!registry.withCall(callId) { connectionRejected(it) }) notifier.cancel(callId)
  }

  /**
   * MainActivity's intent: the Answer action of the notification (a full-screen intent alone has no action). Consumed once. MainActivity
   * is exported, so the intent must carry the per-call token only the notification's PendingIntent holds; any other app's intent
   * (a forged "answer" for a ringing call, which would open the microphone) is dropped.
   */
  fun handleIntent(intent: Intent?) {
    if (intent == null) return
    val action = intent.getStringExtra(IncomingCallNotifier.EXTRA_ACTION) ?: return
    val id = intent.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID)
    val token = intent.getStringExtra(IncomingCallNotifier.EXTRA_TOKEN)
    intent.removeExtra(IncomingCallNotifier.EXTRA_ACTION)
    intent.removeExtra(IncomingCallNotifier.EXTRA_TOKEN)
    if (id != null && action == IncomingCallNotifier.ACTION_ANSWER && notifier.tokenMatches(id, token)) userAnswer(id)
  }

  // --- internals ---------------------------------------------------------------------------------------------------------------

  private fun missed(callId: String) {
    emit("disconnect", mapOf("callId" to callId))
    endCall(callId, "missed")
  }

  /** JS never took over an answered call: tell it the call is gone and end it. */
  private fun failed(callId: String) {
    emit("disconnect", mapOf("callId" to callId))
    endCall(callId, "error")
  }

  private fun finish(c: PhotonConnection, cause: Int) {
    c.finish(cause)
    remove(c.info.callId)
  }

  /** Forgets a call and ends its per-call work exactly once. */
  private fun remove(callId: String) {
    answeredUnclaimed.remove(callId)
    if (registry.remove(callId)) {
      if (registry.size() == 0) ringback.set(false)
      notifier.cancel(callId)
      ForegroundController.callEnded(app)
      changed()
    }
  }

  private fun changed() {
    onCallsChanged?.invoke()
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
