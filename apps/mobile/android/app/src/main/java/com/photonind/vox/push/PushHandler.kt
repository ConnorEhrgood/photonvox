package com.photonind.vox.push

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.util.Log
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.TelecomController

/**
 * What the app does with an FCM data message (docs/A3-ANDROID.md, PVPush), called from PhotonMessagingService on FCM's high-priority
 * wake. Every message goes to JS. A call push also keeps the process alive (the foreground service) and, when JS is not running,
 * reports the call to Telecom itself (the incoming-call screen must show within seconds) and boots JS through a headless task so the
 * engine can connect and claim the call. When JS is running it decides, and reports the call itself.
 */
object PushHandler {
  private const val TAG = "PVPush"

  /** The headless task JS registers (AppRegistry.registerHeadlessTask) to boot the engine for a push. */
  const val HEADLESS_TASK = "PhotonVoxIncomingCall"

  fun onToken(token: String) = PushEvents.token(token)

  /** How long a call push pins the process when JS is already running and will take the call itself. */
  const val PIN_MS = 30_000L

  fun onMessage(context: Context, data: Map<String, String>) {
    val jsWasRunning = PushEvents.jsRunning()
    PushEvents.message(data)
    val call = PushPayload.parse(data) ?: return
    if (jsWasRunning) {
      // JS decides (call waiting, do not disturb, the engine's own rules) and reports the call itself; until it has, keep the process.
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
