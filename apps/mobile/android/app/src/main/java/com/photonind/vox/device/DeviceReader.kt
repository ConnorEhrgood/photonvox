package com.photonind.vox.device

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import android.telephony.TelephonyManager

/** Reads the phone's state for PVDevice. Every OS call is guarded: a missing permission or service reads as "unknown", never an error. */
class DeviceReader(private val context: Context) {
  private fun telephony(): TelephonyManager? = context.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager

  /**
   * Whether there is a phone in this device. A tablet with a SIM card for data only has the radio (FEATURE_TELEPHONY) and may even have an app that takes a
   * dial intent (a video-call app), but nothing on it can call 911: for route() it is a device without a phone, so PhotonVox places the call itself.
   * When the OS can't say, there is one: its dialer is tried first, and PhotonVox is the way out when that fails.
   */
  @Suppress("DEPRECATION") // isDeviceVoiceCapable, the same answer, is new in API 35
  private fun hasPhone(): Boolean = context.packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY) && try {
    telephony()?.isVoiceCapable ?: true
  } catch (e: Exception) {
    true
  }

  fun cellular(): Cellular {
    val hasTelephony = hasPhone()
    val airplane = try {
      Settings.Global.getInt(context.contentResolver, Settings.Global.AIRPLANE_MODE_ON, 0) != 0
    } catch (e: Exception) {
      false
    }
    val tm = if (hasTelephony) telephony() else null
    val sim = try {
      tm?.simState ?: TelephonyManager.SIM_STATE_UNKNOWN
    } catch (e: SecurityException) {
      TelephonyManager.SIM_STATE_UNKNOWN
    }
    val service: Int? = try {
      if (tm != null && context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED) {
        tm.serviceState?.state
      } else null
    } catch (e: SecurityException) {
      null
    }
    return CellularMapper.build(hasTelephony, airplane, sim, service)
  }

  fun isEmergencyNumber(number: String): Boolean {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return false
    val digits = DialerNumber.sanitize(number) ?: return false
    return try {
      telephony()?.isEmergencyNumber(digits) ?: false
    } catch (e: Exception) {
      false
    }
  }
}
