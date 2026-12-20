package com.photonind.vox.push

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * Built when app/google-services.json exists. FCM wakes the app for a high-priority data message (an incoming call): [PushHandler]
 * keeps the process, reports the call to Telecom when JS is not running, and boots JS. Neither the token nor the data is logged.
 */
class PhotonMessagingService : FirebaseMessagingService() {
  override fun onNewToken(token: String) {
    PushHandler.onToken(token)
  }

  override fun onMessageReceived(message: RemoteMessage) {
    PushHandler.onMessage(applicationContext, message.data)
  }
}
