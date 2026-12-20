package com.photonind.vox.telecom

import android.app.Service
import android.content.Intent
import android.os.IBinder

/**
 * The foreground service that keeps the process and the signaling socket alive (docs/A3-ANDROID.md, PVForeground; types microphone and
 * phoneCall in the manifest). M0 skeleton: nothing starts it (PVForeground.start rejects), and if something did it stops at once. The
 * foreground lane replaces onStartCommand with startForeground(...) and a notification.
 */
class PhotonForegroundService : Service() {
  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    stopSelf(startId)
    return START_NOT_STICKY
  }
}
