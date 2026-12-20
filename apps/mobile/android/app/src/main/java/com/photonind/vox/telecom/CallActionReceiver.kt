package com.photonind.vox.telecom

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** The Decline action of the incoming-call notification. Not exported: only the notification's own PendingIntent reaches it. */
class CallActionReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    if (intent.action != IncomingCallNotifier.ACTION_DECLINE) return
    val id = intent.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID) ?: return
    TelecomController.get(context).userReject(id)
  }
}
