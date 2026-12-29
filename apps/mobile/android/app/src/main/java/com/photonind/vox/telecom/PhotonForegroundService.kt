package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.IBinder
import android.util.Log
import com.photonind.vox.MainActivity
import com.photonind.vox.R
import com.photonind.vox.push.PhotonHeadlessService

/**
 * The foreground service that keeps the process and the signaling socket alive (docs/A3-ANDROID.md, PVForeground; types microphone and
 * phoneCall in the manifest). Started for a call and for the demo's "stay connected" mode, by [ForegroundController]. Starting it again
 * updates the notification and retries the microphone type, which Android 14 allows only while the app is in front.
 */
open class PhotonForegroundService : Service() {
  companion object {
    const val ACTION_START = "com.photonind.vox.FOREGROUND_START"
    const val EXTRA_TITLE = "title"
    const val EXTRA_TEXT = "text"
    /** Start JS too: the service came back without the app (StayConnected). */
    const val EXTRA_BOOT_JS = "bootJs"
    const val CHANNEL = "pv_foreground"
    const val NOTIFICATION_ID = 4101
    private const val TAG = "PVForeground"
  }

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    // No intent: Android ended the process and starts the service again (START_STICKY below). Only "stay connected" is worth that.
    val again = intent == null && !ForegroundController.isStaying()
    if (again && !StayConnected.wanted(this)) {
      stopSelf(startId)
      return START_NOT_STICKY
    }
    val words = if (again) ForegroundController.restarted(this) else null
    // Always call startForeground: a service started with startForegroundService must, within seconds, whatever the intent says.
    val title = words?.first ?: intent?.getStringExtra(EXTRA_TITLE)?.takeIf { it.isNotBlank() } ?: "PhotonVox"
    val text = words?.second ?: intent?.getStringExtra(EXTRA_TEXT)?.takeIf { it.isNotBlank() } ?: "Connected for calls"
    if (!promote(notification(title, text))) {
      // The system refused every type, so the process is not pinned and "stay connected" is not true: take it back (it must not keep
      // asking the system for a service it will not run), then stop.
      Log.w(TAG, "no foreground type accepted; stopping")
      ForegroundController.serviceRefused()
      if (StayConnected.wanted(this)) StayConnected.remind(this)
      stopSelf(startId)
      return START_NOT_STICKY
    }
    if (again || intent?.getBooleanExtra(EXTRA_BOOT_JS, false) == true) PhotonHeadlessService.stayConnected(this)
    return if (ForegroundController.isStaying()) START_STICKY else START_NOT_STICKY
  }

  /** The one call to the system, so a test can play a system that refuses. */
  protected open fun enterForeground(types: Int, n: Notification) {
    if (types == 0) startForeground(NOTIFICATION_ID, n) else startForeground(NOTIFICATION_ID, n, types)
  }

  private fun promote(n: Notification): Boolean {
    val mic = checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    // Last resort: the manifest's own types (0 = the two-argument call), in case a narrower list was what the system disliked.
    val attempts = ForegroundTypes.attempts(Build.VERSION.SDK_INT, mic).let { if (0 in it) it else it + 0 }
    for (types in attempts) {
      try {
        enterForeground(types, n)
        return true
      } catch (e: Exception) {
        // A microphone service the system will not start now (the app is in the background), or a missing grant: try the next type.
        Log.w(TAG, "startForeground types=$types refused: ${e.javaClass.simpleName}")
      }
    }
    return false
  }

  private fun notification(title: String, text: String): Notification {
    val nm = getSystemService(NotificationManager::class.java)
    if (nm.getNotificationChannel(CHANNEL) == null) {
      nm.createNotificationChannel(NotificationChannel(CHANNEL, "PhotonVox connection", NotificationManager.IMPORTANCE_LOW).apply {
        description = "Shown while PhotonVox stays connected or a call is in progress"
        setShowBadge(false)
      })
    }
    val open = PendingIntent.getActivity(
      this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    return Notification.Builder(this, CHANNEL)
      .setSmallIcon(R.drawable.ic_stat_pv_connected)
      .setColor(getColor(R.color.photon_brand))
      .setContentTitle(title)
      .setContentText(text)
      .setOngoing(true)
      .setCategory(Notification.CATEGORY_CALL)
      .setContentIntent(open)
      .setVisibility(Notification.VISIBILITY_PRIVATE)
      .build()
  }
}
