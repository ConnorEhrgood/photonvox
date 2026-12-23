package com.photonind.vox.push

import android.content.Context
import android.content.Intent
import android.util.Log
import com.facebook.react.HeadlessJsTaskService
import com.facebook.react.bridge.Arguments
import com.facebook.react.jstasks.HeadlessJsTaskConfig

/**
 * Boots React Native without an activity for a pushed call, so the JS engine can connect and claim the call (docs/A3-ANDROID.md,
 * PVPush). JS must register the task named [PushHandler.HEADLESS_TASK] (`AppRegistry.registerHeadlessTask`); the data is the call id,
 * number and name. With [ACTION_STAY] it runs [STAY_TASK] instead ("stay connected" after the process ended). Not exported: only this app
 * starts it.
 */
class PhotonHeadlessService : HeadlessJsTaskService() {
  override fun getTaskConfig(intent: Intent?): HeadlessJsTaskConfig? {
    if (intent?.action == ACTION_STAY) return HeadlessJsTaskConfig(STAY_TASK, Arguments.createMap(), STAY_TIMEOUT_MS, true)
    val extras = intent?.extras ?: return null
    return HeadlessJsTaskConfig(PushHandler.HEADLESS_TASK, Arguments.fromBundle(extras), TASK_TIMEOUT_MS, true)
  }

  companion object {
    /** The task may run this long (the gateway gives up after the extension's ring time). */
    private const val TASK_TIMEOUT_MS = 90_000L
    private const val STAY_TIMEOUT_MS = 60_000L
    const val ACTION_STAY = "com.photonind.vox.STAY_CONNECTED"
    /** The task JS registers to connect again after the process ended (src/calling/stayConnected.ts; a test reads both names). */
    const val STAY_TASK = "PhotonVoxStayConnected"

    /** Boots JS so that it connects. Called from the foreground service, whose process may start a service from the background. */
    fun stayConnected(context: Context) {
      try {
        context.startService(Intent(context, PhotonHeadlessService::class.java).setAction(ACTION_STAY))
        HeadlessJsTaskService.acquireWakeLockNow(context)
      } catch (e: Exception) {
        Log.w("PVPush", "could not boot JS to stay connected: ${e.javaClass.simpleName}")
      }
    }
  }
}
