package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import com.photonind.vox.MainActivity

/**
 * "This phone was signed out": by an admin, or by "Sign out everywhere" at PhotonID. Such a phone neither rings nor calls, 911 included, and its owner has to
 * hear that also when the app is not open: it used to go quiet without a word. Shown for the gateway's push (PushHandler: the app was not connected) and for
 * JS (it was, out of sight). It names nobody: somebody else may hold the phone. The words are a draft for the attorney, as those of src/emergency/notice.ts.
 */
class SignedOutNotice(private val context: Context) {
  companion object {
    const val CHANNEL = "pv_signed_out"
    const val ID = 4104
    const val TITLE = "Signed out of PhotonVox"
    const val TEXT = "This phone doesn't ring and can't call over PhotonVox, 911 included. Open PhotonVox to sign in again. In an emergency, use the phone's own dialer or another phone."
  }

  private val nm: NotificationManager get() = context.getSystemService(NotificationManager::class.java)

  fun show() {
    try {
      nm.createNotificationChannel(NotificationChannel(CHANNEL, "Signed out", NotificationManager.IMPORTANCE_HIGH).apply {
        description = "This phone was signed out and can't ring or call 911 over PhotonVox"
        lockscreenVisibility = Notification.VISIBILITY_PUBLIC
      })
      val open = PendingIntent.getActivity(
        context, 3, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
      )
      nm.notify(
        ID,
        Notification.Builder(context, CHANNEL)
          .setSmallIcon(android.R.drawable.stat_notify_error)
          .setContentTitle(TITLE)
          .setContentText(TEXT)
          .setStyle(Notification.BigTextStyle().bigText(TEXT))
          .setCategory(Notification.CATEGORY_ERROR)
          .setWhen(System.currentTimeMillis()).setShowWhen(true)
          .setVisibility(Notification.VISIBILITY_PUBLIC)
          .setAutoCancel(true)
          .setContentIntent(open)
          .build(),
      )
    } catch (e: Exception) {
      // a notice that can't be shown never stands in the way of the sign-out
    }
  }

  /** The phone is paired again. */
  fun clear() = nm.cancel(ID)
}
