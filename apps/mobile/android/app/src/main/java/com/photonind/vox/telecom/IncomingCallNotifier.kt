package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.app.Person
import com.photonind.vox.MainActivity

/**
 * The incoming-call notification a self-managed ConnectionService must show itself: a high-importance channel, a full-screen intent
 * (MainActivity, which shows over the lock screen), Answer and Decline actions, and the ringtone repeating until the call is answered or
 * ended. Answer opens MainActivity (a notification may not start an activity through a service or receiver on Android 12+); Decline is
 * a broadcast to [CallActionReceiver] that starts nothing.
 */
class IncomingCallNotifier(private val context: Context) {
  companion object {
    const val CHANNEL = "pv_incoming_calls"
    const val EXTRA_CALL_ID = "pv.callId"
    const val EXTRA_ACTION = "pv.action"
    const val ACTION_ANSWER = "answer"
    const val ACTION_DECLINE = "decline"
    private const val ID = 4102

    fun answerIntent(context: Context, callId: String): Intent =
      Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        .putExtra(EXTRA_ACTION, ACTION_ANSWER).putExtra(EXTRA_CALL_ID, callId)
  }

  private val nm: NotificationManager get() = context.getSystemService(NotificationManager::class.java)

  private fun ensureChannel() {
    if (nm.getNotificationChannel(CHANNEL) != null) return
    val ch = NotificationChannel(CHANNEL, "Incoming calls", NotificationManager.IMPORTANCE_HIGH).apply {
      description = "Rings when someone calls you on PhotonVox"
      lockscreenVisibility = Notification.VISIBILITY_PUBLIC
      setShowBadge(false)
      enableVibration(true)
      vibrationPattern = longArrayOf(0, 700, 500, 700, 500)
      setSound(
        RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
        AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
      )
    }
    nm.createNotificationChannel(ch)
  }

  fun show(info: CallInfo) {
    ensureChannel()
    val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    val code = info.callId.hashCode()
    val open = PendingIntent.getActivity(
      context, code, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), flags,
    )
    val answer = PendingIntent.getActivity(context, code + 1, answerIntent(context, info.callId), flags)
    val decline = PendingIntent.getBroadcast(
      context, code + 2,
      Intent(context, CallActionReceiver::class.java).setAction(ACTION_DECLINE).putExtra(EXTRA_CALL_ID, info.callId).setPackage(context.packageName),
      flags,
    )
    val b = Notification.Builder(context, CHANNEL)
      .setSmallIcon(android.R.drawable.sym_call_incoming)
      .setContentTitle(CallDisplay.title(info))
      .setContentText(CallDisplay.text(info))
      .setCategory(Notification.CATEGORY_CALL)
      .setOngoing(true)
      .setAutoCancel(false)
      .setWhen(System.currentTimeMillis())
      .setVisibility(Notification.VISIBILITY_PUBLIC)
      .setColor(Color.rgb(0x1b, 0x6e, 0xf3))
      .setContentIntent(open)
      .setFullScreenIntent(open, true)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
      val who = Person.Builder().setName(CallDisplay.title(info)).setImportant(true).build()
      b.setStyle(Notification.CallStyle.forIncomingCall(who, decline, answer))
    } else {
      b.addAction(Notification.Action.Builder(null, "Decline", decline).build())
      b.addAction(Notification.Action.Builder(null, "Answer", answer).build())
    }
    val n = b.build()
    n.flags = n.flags or Notification.FLAG_INSISTENT // repeat the ringtone until the notification goes away
    nm.notify(info.callId, ID, n)
  }

  fun cancel(callId: String) {
    nm.cancel(callId, ID)
  }
}
