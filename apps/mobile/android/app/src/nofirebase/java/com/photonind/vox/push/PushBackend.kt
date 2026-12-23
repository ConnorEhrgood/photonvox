package com.photonind.vox.push

import android.content.Context

/** Built when app/google-services.json does NOT exist: there is no token, and no error for that. */
object PushBackend {
  fun getToken(context: Context, done: (String?) -> Unit) {
    done(null)
  }

  fun deleteToken(context: Context, done: () -> Unit) = done()
}
