package com.photonind.vox.push

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * Built when app/google-services.json exists. M0 skeleton: hands the token and the data payload to PushEvents.sink (set by PVPush's
 * lane) and does nothing else. The push lane adds the "wake and report the call to Telecom" path in onMessageReceived.
 */
class PhotonMessagingService : FirebaseMessagingService() {
  override fun onNewToken(token: String) {
    PushEvents.sink?.onToken(token)
  }

  override fun onMessageReceived(message: RemoteMessage) {
    PushEvents.sink?.onMessage(message.data)
  }
}
