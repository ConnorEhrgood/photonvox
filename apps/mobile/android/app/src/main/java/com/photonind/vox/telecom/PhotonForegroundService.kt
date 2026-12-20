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

/**
 * The foreground service that keeps the process and the signaling socket alive (docs/A3-ANDROID.md, PVForeground; types microphone and
 * phoneCall in the manifest). Started for a call and for the demo's "stay connected" mode, by [ForegroundController]. Starting it again
 * updates the notification and retries the microphone type, which Android 14 allows only while the app is in front.
 */
class PhotonForegroundService : Service() {
  companion object {
    const val ACTION_START = "com.photonind.vox.FOREGROUND_START"
    const val EXTRA_TITLE = "title"
    const val EXTRA_TEXT = "text"
    const val CHANNEL = "pv_foreground"
    const val NOTIFICATION_ID = 4101
    private const val TAG = "PVForeground"
  }

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    // Always call startForeground: a service started with startForegroundService must, within seconds, whatever the intent says.
    val title = intent?.getStringExtra(EXTRA_TITLE)?.takeIf { it.isNotBlank() } ?: "PhotonVox"
    val text = intent?.getStringExtra(EXTRA_TEXT)?.takeIf { it.isNotBlank() } ?: "Connected for calls"
    if (!promote(notification(title, text))) stopSelf(startId)
    return START_NOT_STICKY
  }

  private fun promote(n: Notification): Boolean {
    val mic = checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    for (types in ForegroundTypes.attempts(Build.VERSION.SDK_INT, mic)) {
      try {
        if (types == 0) startForeground(NOTIFICATION_ID, n) else startForeground(NOTIFICATION_ID, n, types)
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
      .setSmallIcon(android.R.drawable.stat_sys_phone_call)
      .setContentTitle(title)
      .setContentText(text)
      .setOngoing(true)
      .setCategory(Notification.CATEGORY_CALL)
      .setContentIntent(open)
      .setVisibility(Notification.VISIBILITY_PRIVATE)
      .build()
  }
}
