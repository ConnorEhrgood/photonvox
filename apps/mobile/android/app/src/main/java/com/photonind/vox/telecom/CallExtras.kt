package com.photonind.vox.telecom

import android.os.Bundle
import android.telecom.TelecomManager

/** The call's id, number and name ride the Telecom request's extras and come back in the ConnectionService. */
object CallExtras {
  private const val ID = "pv.callId"
  private const val NUMBER = "pv.number"
  private const val NAME = "pv.name"

  fun toBundle(info: CallInfo): Bundle = Bundle().apply {
    putString(ID, info.callId)
    putString(NUMBER, info.number)
    putString(NAME, info.name)
  }

  /** Reads the extras of a connection request; the app's bundle may be the extras themselves or nested under Telecom's own keys. */
  fun read(extras: Bundle?): CallInfo? {
    if (extras == null) return null
    for (b in listOf(extras, extras.getBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS), extras.getBundle(TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS))) {
      val id = b?.getString(ID)
      if (b != null && !id.isNullOrEmpty()) {
        return CallInfo(id, b.getString(NUMBER) ?: "", b.getString(NAME) ?: "")
      }
    }
    return null
  }
}
