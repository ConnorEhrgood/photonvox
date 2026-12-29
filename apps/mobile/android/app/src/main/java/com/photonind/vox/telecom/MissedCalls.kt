package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import com.photonind.vox.MainActivity
import com.photonind.vox.R

/**
 * The trace a call leaves when nobody took it here (December audit, APP-12): a quiet notification, one per call, that opens the app. It says "Missed
 * call" only when that is known. A call that stopped ringing by a cancel push may have been answered on the desk phone (the push does not say, unless
 * the gateway adds a reason), so it then says only that the call came.
 */
class MissedCalls(private val context: Context) {
  companion object {
    const val CHANNEL = "pv_missed_calls"
    const val ID = 4103
  }

  private val nm: NotificationManager get() = context.getSystemService(NotificationManager::class.java)

  fun show(info: CallInfo, certain: Boolean) {
    try {
      nm.createNotificationChannel(NotificationChannel(CHANNEL, "Missed calls", NotificationManager.IMPORTANCE_DEFAULT).apply {
        description = "Calls that rang on this phone and were not answered here"
        setSound(null, null) // it has just rung
        lockscreenVisibility = Notification.VISIBILITY_PRIVATE
      })
      val open = PendingIntent.getActivity(
        context, 2, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
      )
      val who = CallDisplay.title(info)
      val number = info.number.trim()
      nm.notify(
        info.callId, ID,
        Notification.Builder(context, CHANNEL)
          .setSmallIcon(R.drawable.ic_stat_pv_missed)
          .setColor(context.getColor(R.color.photon_brand))
          .setContentTitle(if (certain) "Missed call from $who" else "Call from $who")
          .setContentText(if (certain) (if (number == who || number.isEmpty()) "PhotonVox" else number) else "It is no longer ringing.")
          .setCategory(Notification.CATEGORY_MISSED_CALL)
          .setWhen(System.currentTimeMillis()).setShowWhen(true)
          .setVisibility(Notification.VISIBILITY_PRIVATE)
          .setAutoCancel(true)
          .setContentIntent(open)
          .build(),
      )
    } catch (e: Exception) {
      // a trace that can't be left never stands in the way of ending the call
    }
  }

  fun clear(callId: String) = nm.cancel(callId, ID)

  /** The person looked at Recents, or signed out. */
  fun clearAll() {
    val active = try { nm.activeNotifications } catch (e: Exception) { return }
    for (n in active) if (n.id == ID) nm.cancel(n.tag, ID)
  }
}
