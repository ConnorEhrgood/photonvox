package com.photonind.vox.push

import com.photonind.vox.modules.EventHub

/**
 * Where PhotonMessagingService hands a new FCM token or a data message to JS (docs/A3-ANDROID.md, PVPush). Both go through [EventHub],
 * which holds them until JS subscribes (a push can arrive while the app is not running). Without google-services.json nothing ever
 * calls it.
 */
object PushEvents {
  fun token(token: String) {
    EventHub.emit("PVPush.token", mapOf("token" to token))
  }

  fun message(data: Map<String, String>) {
    EventHub.emit("PVPush.message", mapOf("data" to data))
  }

  /** True while a React instance is up to take the message. */
  fun jsRunning(): Boolean = EventHub.hasJs()
}
