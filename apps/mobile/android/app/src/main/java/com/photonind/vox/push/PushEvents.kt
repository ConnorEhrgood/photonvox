package com.photonind.vox.push

/**
 * Where PhotonMessagingService hands a new FCM token or a data message to PVPush (docs/A3-ANDROID.md). The push lane sets [sink] from
 * PVPushModule and replaces the stub below. Without google-services.json nothing ever calls it.
 */
object PushEvents {
  interface Sink {
    fun onToken(token: String)
    fun onMessage(data: Map<String, String>)
  }

  @Volatile var sink: Sink? = null
}
