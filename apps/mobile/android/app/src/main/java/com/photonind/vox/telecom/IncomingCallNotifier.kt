package com.photonind.vox.telecom

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.app.Person
import com.photonind.vox.MainActivity
import com.photonind.vox.R
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

/**
 * The incoming-call notification a self-managed ConnectionService must show itself: a high-importance channel, a full-screen intent
 * (MainActivity, which shows over the lock screen), Answer and Decline actions, and the ringtone repeating until the call is answered or
 * ended. Answer opens MainActivity (a notification may not start an activity through a service or receiver on Android 12+); Decline is
 * a broadcast to [CallActionReceiver] that starts nothing.
 *
 * MainActivity is exported (it is the launcher), so any app can send it an intent with our extras. The Answer intent therefore carries a
 * random per-call token that only this notification's PendingIntent holds, and [TelecomController.handleIntent] answers only for it.
 * The notification also times out by itself, so a ringing notification cannot outlive its call (a dead process cancels nothing).
 */
class IncomingCallNotifier(private val context: Context) {
  companion object {
    const val CHANNEL = "pv_incoming_calls"
    const val EXTRA_CALL_ID = "pv.callId"
    const val EXTRA_ACTION = "pv.action"
    const val EXTRA_TOKEN = "pv.token"
    const val ACTION_ANSWER = "answer"
    const val ACTION_DECLINE = "decline"
    private const val ID = 4102
    /** A ringing notification goes away by itself after this, whatever happened to the process that posted it. */
    const val TIMEOUT_MS = 90_000L

    fun answerIntent(context: Context, callId: String, token: String): Intent =
      Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        .putExtra(EXTRA_ACTION, ACTION_ANSWER).putExtra(EXTRA_CALL_ID, callId).putExtra(EXTRA_TOKEN, token)

    /** The channel calls ring on, made when it is not there yet. After that it is the person's: only they can change it, in the phone's settings. */
    fun ensureChannel(nm: NotificationManager): NotificationChannel? {
      nm.getNotificationChannel(CHANNEL)?.let { return it }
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
      return nm.getNotificationChannel(CHANNEL)
    }

    /** Request codes: three per notification, never reused in this process, so no two PendingIntents are the same intent. */
    private val codes = AtomicInteger(1000)
    private val random = SecureRandom()
  }

  private val tokens = ConcurrentHashMap<String, String>()

  private fun newToken(): String = ByteArray(16).also { random.nextBytes(it) }.joinToString("") { "%02x".format(it) }

  /** True only for the token this notification's Answer intent carries. */
  fun tokenMatches(callId: String, token: String?): Boolean {
    val expected = tokens[callId] ?: return false
    return token != null && MessageDigest.isEqual(expected.toByteArray(), token.toByteArray())
  }

  private val nm: NotificationManager get() = context.getSystemService(NotificationManager::class.java)

  fun show(info: CallInfo) {
    ensureChannel(nm)
    val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    val code = codes.getAndAdd(3)
    val token = newToken()
    tokens[info.callId] = token
    val open = PendingIntent.getActivity(
      context, code, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), flags,
    )
    val answer = PendingIntent.getActivity(context, code + 1, answerIntent(context, info.callId, token), flags)
    val decline = PendingIntent.getBroadcast(
      context, code + 2,
      Intent(context, CallActionReceiver::class.java).setAction(ACTION_DECLINE).putExtra(EXTRA_CALL_ID, info.callId).setPackage(context.packageName),
      flags,
    )
    val b = Notification.Builder(context, CHANNEL)
      .setSmallIcon(R.drawable.ic_stat_pv_incoming)
      .setContentTitle(CallDisplay.title(info))
      .setContentText(CallDisplay.text(info))
      .setCategory(Notification.CATEGORY_CALL)
      .setOngoing(true)
      .setAutoCancel(false)
      .setWhen(System.currentTimeMillis())
      .setVisibility(Notification.VISIBILITY_PUBLIC)
      .setColor(context.getColor(R.color.photon_brand))
      .setContentIntent(open)
      .setFullScreenIntent(open, true)
      .setTimeoutAfter(TIMEOUT_MS)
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
    tokens.remove(callId)
    nm.cancel(callId, ID)
  }

  /**
   * Cancels every incoming-call notification this process does not know: the ones a process that died while ringing left behind (the
   * notification is ongoing and insistent, and nothing else would ever cancel it). Called once, when the controller is created.
   */
  fun cancelStale() {
    val active = try { nm.activeNotifications } catch (e: Exception) { return }
    for (n in active) {
      val tag: String? = n.tag
      if (n.id == ID && (tag == null || !tokens.containsKey(tag))) nm.cancel(tag, ID)
    }
  }
}
