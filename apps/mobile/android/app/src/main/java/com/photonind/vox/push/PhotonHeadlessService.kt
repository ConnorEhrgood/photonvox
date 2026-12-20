package com.photonind.vox.push

import android.content.Intent
import com.facebook.react.HeadlessJsTaskService
import com.facebook.react.bridge.Arguments
import com.facebook.react.jstasks.HeadlessJsTaskConfig

/**
 * Boots React Native without an activity for a pushed call, so the JS engine can connect and claim the call (docs/A3-ANDROID.md,
 * PVPush). JS must register the task named [PushHandler.HEADLESS_TASK] (`AppRegistry.registerHeadlessTask`); the data is the call id,
 * number and name. Not exported: only this app starts it.
 */
class PhotonHeadlessService : HeadlessJsTaskService() {
  override fun getTaskConfig(intent: Intent?): HeadlessJsTaskConfig? {
    val extras = intent?.extras ?: return null
    return HeadlessJsTaskConfig(PushHandler.HEADLESS_TASK, Arguments.fromBundle(extras), TASK_TIMEOUT_MS, true)
  }

  private companion object {
    /** The task may run this long (the gateway gives up after the extension's ring time). */
    const val TASK_TIMEOUT_MS = 90_000L
  }
}
