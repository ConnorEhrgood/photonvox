package com.photonind.vox.push

import android.app.Service
import android.content.Intent
import android.os.IBinder

/**
 * Built when app/google-services.json does NOT exist (the default): an empty service nothing starts, because no FCM message can arrive.
 * The same class name in src/firebase/ extends FirebaseMessagingService (app/build.gradle picks one source set).
 */
class PhotonMessagingService : Service() {
  override fun onBind(intent: Intent?): IBinder? = null
}
