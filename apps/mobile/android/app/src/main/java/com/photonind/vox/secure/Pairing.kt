package com.photonind.vox.secure

import android.content.Context

/** What native code may know of the pairing without JS and without decrypting anything: whether there is one. */
object Pairing {
  /** The SharedPreferences file PVSecureStore keeps its entries in. */
  const val PREFS = "pv_secure"
  /** The entry every pairing writes (contract.ts SECURE_KEYS.deviceId) and every sign-out clears. */
  private const val DEVICE_ID = "device_id"

  /** Whether this phone is paired to a line. When the store can't be read it says yes: a call must rather ring than be lost. */
  fun stored(context: Context): Boolean = try {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).contains(SecureStore.slot(DEVICE_ID))
  } catch (e: Exception) {
    true
  }
}
