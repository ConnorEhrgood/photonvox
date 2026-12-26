package com.photonind.vox.push

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.util.Log
import com.photonind.vox.secure.Pairing
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.CancelReason
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.SignedOutNotice
import com.photonind.vox.telecom.TelecomController

/**
 * What the app does with an FCM data message (docs/A3-ANDROID.md, PVPush), called from PhotonMessagingService on FCM's high-priority
 * wake. Every message goes to JS. A call push also keeps the process alive (the foreground service) and, when JS is not running,
 * reports the call to Telecom itself (the incoming-call screen must show within seconds) and boots JS through a headless task so the
 * engine can connect and claim the call. When JS is running it decides, and reports the call itself. A cancel push (the caller hung up,
 * or another device answered) ends a call that is still ringing here without waiting for JS, which may not be connected. A push that says the
 * phone was signed out shows that, 911 included ([SignedOutNotice]). On a phone that
 * is not paired every message is ignored.
 */
object PushHandler {
  private const val TAG = "PVPush"

  /** The headless task JS registers (AppRegistry.registerHeadlessTask) to boot the engine for a push. */
  const val HEADLESS_TASK = "PhotonVoxIncomingCall"

  fun onToken(token: String) = PushEvents.token(token)

  /** How long a call push pins the process when JS is already running and will take the call itself. */
  const val PIN_MS = 30_000L

  /** Cancelled call ids, newest last: FCM does not keep order, so a cancel can beat its own call push, which must then not ring. */
  private const val CANCELLED_TTL_MS = 120_000L
  private val cancelled = object : LinkedHashMap<String, Pair<Long, CancelReason>>() {
    override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Long, CancelReason>>?) = size > 32
  }

  private fun rememberCancelled(id: String, now: Long, why: CancelReason) = synchronized(cancelled) { cancelled[id] = now to why }

  private fun wasCancelled(id: String, now: Long): CancelReason? = synchronized(cancelled) {
    val (at, why) = cancelled[id] ?: return null
    if (now - at < CANCELLED_TTL_MS) why else null
  }

  /** Tests only. */
  fun resetForTest() = synchronized(cancelled) { cancelled.clear() }

  fun onMessage(context: Context, data: Map<String, String>, now: Long = System.currentTimeMillis()) {
    // Signed out: a push still on its way, or from a server that was never told, is for a person who is no longer on this phone. Nothing rings and
    // nobody's name or number is shown.
    if (!Pairing.stored(context)) {
      Log.i(TAG, "a push was ignored: this phone is not paired")
      return
    }
    val jsWasRunning = PushEvents.jsRunning()
    PushEvents.message(data)
    if (PushPayload.isSignedOut(data)) return SignedOutNotice(context).show() // (JS, when it runs, connects, hears it from the gateway and wipes the pairing)
    val cancelId = PushPayload.parseCancel(data)
    if (cancelId != null) {
      val why = PushPayload.cancelReason(data)
      rememberCancelled(cancelId, now, why)
      try {
        TelecomController.get(context).cancelRinging(cancelId, why)
      } catch (e: Exception) {
        Log.w(TAG, "could not end the cancelled call: ${e.javaClass.simpleName}")
      }
      return
    }
    val call = PushPayload.parse(data) ?: return
    wasCancelled(call.callId, now)?.let { why -> // its cancel came first: nothing to ring, only the trace of a call nobody took
      if (why != CancelReason.ANSWERED) TelecomController.get(context).missedCalls.show(call, certain = why == CancelReason.GONE)
      return
    }
    if (jsWasRunning) {
      // JS decides (call waiting, do not disturb, the engine's own rules) and reports the call itself; until it has, keep the process.
      TelecomController.get(context).leaveToJs(call)
      ForegroundController.pin(context, PIN_MS)
      return
    }
    try {
      TelecomController.get(context).reportIncoming(call, fromPush = true) // starts the foreground service for the call
    } catch (e: Exception) {
      Log.w(TAG, "could not report the pushed call to Telecom: ${e.javaClass.simpleName}")
    }
    bootJs(context, call)
  }

  private fun bootJs(context: Context, call: CallInfo) {
    try {
      val i = Intent(context, PhotonHeadlessService::class.java)
        .putExtras(Bundle().apply { putString("callId", call.callId); putString("number", call.number); putString("name", call.name) })
      context.startService(i)
      com.facebook.react.HeadlessJsTaskService.acquireWakeLockNow(context)
    } catch (e: Exception) {
      Log.w(TAG, "could not start the headless task: ${e.javaClass.simpleName}")
    }
  }
}
