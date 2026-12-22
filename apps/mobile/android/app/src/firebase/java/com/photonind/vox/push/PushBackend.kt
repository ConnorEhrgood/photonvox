package com.photonind.vox.push

import android.content.Context
import com.google.firebase.messaging.FirebaseMessaging

/** The Firebase side of PVPush.getToken. The `nofirebase` source set has the same object with no Firebase in it. */
object PushBackend {
  /** The registration token, or null when Firebase cannot give one. `done` is called once, on any thread. */
  fun getToken(context: Context, done: (String?) -> Unit) {
    FirebaseMessaging.getInstance().token.addOnCompleteListener { task -> done(if (task.isSuccessful) task.result else null) }
  }

  /** The address is dead from now on (FCM answers "unregistered" for it); the next getToken makes a new one. `done` is called once, also without a network. */
  fun deleteToken(context: Context, done: () -> Unit) {
    FirebaseMessaging.getInstance().deleteToken().addOnCompleteListener { done() }
  }
}
