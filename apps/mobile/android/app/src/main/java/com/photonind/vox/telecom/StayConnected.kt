package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import com.photonind.vox.MainActivity
import com.photonind.vox.R
import com.photonind.vox.secure.Pairing

/**
 * "Stay connected" across the end of the process (December audit, APP-6). The switch is JS's; what native code needs to bring it back without JS (that
 * it is on, and the notification's words) is kept here. After an app update, or when Android ended the process, the service starts again and
 * boots JS, which connects. After a restart of the phone Android 15 no longer lets this kind of service start from the background: then a notification
 * asks the person to open the app, so that nobody believes a phone rings that can't.
 */
object StayConnected {
  private const val TAG = "PVForeground"
  private const val PREFS = "pv_stay"
  private const val ON = "on"
  private const val TITLE = "title"
  private const val TEXT = "text"
  const val CHANNEL = "pv_notices"
  const val NOTIFICATION_ID = 4104

  private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

  fun remember(ctx: Context, title: String, text: String) {
    prefs(ctx).edit().putBoolean(ON, true).putString(TITLE, title).putString(TEXT, text).apply()
    ctx.getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID) // it is connected again
  }

  fun forget(ctx: Context) {
    prefs(ctx).edit().clear().apply()
    ctx.getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)
  }

  /** The person's switch is on and the phone is still paired. */
  fun wanted(ctx: Context): Boolean = prefs(ctx).getBoolean(ON, false) && Pairing.stored(ctx)

  fun words(ctx: Context): Pair<String, String> = (prefs(ctx).getString(TITLE, null) ?: "PhotonVox") to (prefs(ctx).getString(TEXT, null) ?: "Connected for calls")

  /** Whether the service may start after `action`. Android 15 forbids the phoneCall type to a receiver of BOOT_COMPLETED (and only to that one). */
  fun mayStartAfter(action: String, sdk: Int): Boolean = action != Intent.ACTION_BOOT_COMPLETED || sdk < 35

  /** The phone restarted or the app was updated. */
  fun afterRestart(ctx: Context, action: String, sdk: Int = Build.VERSION.SDK_INT) {
    if (!wanted(ctx)) return
    if (!mayStartAfter(action, sdk)) return remind(ctx)
    try {
      ForegroundController.restore(ctx)
    } catch (e: Exception) {
      Log.w(TAG, "could not start again: ${e.javaClass.simpleName}")
      remind(ctx)
    }
  }

  /** Says that this phone is not connected; the tap opens the app, which starts the service again. */
  fun remind(ctx: Context) {
    val nm = ctx.getSystemService(NotificationManager::class.java)
    nm.createNotificationChannel(NotificationChannel(CHANNEL, "PhotonVox notices", NotificationManager.IMPORTANCE_DEFAULT).apply {
      description = "Says when calls can't ring on this phone"
    })
    val open = PendingIntent.getActivity(
      ctx, 1, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    nm.notify(
      NOTIFICATION_ID,
      Notification.Builder(ctx, CHANNEL).setSmallIcon(R.drawable.ic_stat_pv_disconnected).setColor(ctx.getColor(R.color.photon_brand)).setContentTitle("PhotonVox isn't connected")
        .setContentText("Open it so that calls ring on this phone.").setAutoCancel(true).setContentIntent(open).build(),
    )
  }
}

/** The phone has started, or this app was updated (its process ends with that). Not exported: only the system sends these two. */
class RestartReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent?) {
    val action = intent?.action
    if (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED) StayConnected.afterRestart(context.applicationContext, action)
  }
}
