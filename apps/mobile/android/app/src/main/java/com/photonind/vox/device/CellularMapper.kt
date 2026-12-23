package com.photonind.vox.device

/** What PVDevice.getCellularState answers (contract.ts CellularState), built from the OS's integers. Pure. */
data class Cellular(val hasTelephony: Boolean, val serviceState: String, val airplaneMode: Boolean, val simState: String)

object CellularMapper {
  // android.telephony.ServiceState.STATE_*
  private const val IN_SERVICE = 0
  private const val OUT_OF_SERVICE = 1
  private const val EMERGENCY_ONLY = 2
  private const val POWER_OFF = 3
  // android.telephony.TelephonyManager.SIM_STATE_*
  private const val SIM_ABSENT = 1
  private const val SIM_PIN_REQUIRED = 2
  private const val SIM_PUK_REQUIRED = 3
  private const val SIM_NETWORK_LOCKED = 4
  private const val SIM_READY = 5

  fun simState(state: Int): String = when (state) {
    SIM_ABSENT -> "absent"
    SIM_PIN_REQUIRED, SIM_PUK_REQUIRED -> "locked"
    SIM_NETWORK_LOCKED -> "network_locked"
    SIM_READY -> "ready"
    else -> "unknown"
  }

  fun serviceState(state: Int): String? = when (state) {
    IN_SERVICE -> "in_service"
    OUT_OF_SERVICE -> "out_of_service"
    EMERGENCY_ONLY -> "emergency_only"
    POWER_OFF -> "power_off"
    else -> null
  }

  /**
   * `serviceState` is null when the OS would not say (READ_PHONE_STATE not granted, or no telephony service). Then the answer leans the
   * way an emergency call needs: the phone's own dialer can place a 911 call on any network the phone can reach, so a phone with a
   * radio that is not in airplane mode is `in_service` (`emergency_only` with no SIM), and airplane mode is `power_off`. route() hands
   * such a phone's 911 to the dialer rather than sending it over PhotonVox.
   */
  fun build(hasTelephony: Boolean, airplane: Boolean, simStateInt: Int, serviceStateInt: Int?): Cellular {
    val sim = simState(simStateInt)
    val known = serviceStateInt?.let { serviceState(it) }
    val service = when {
      !hasTelephony -> "out_of_service"
      known != null -> known
      airplane -> "power_off"
      sim == "absent" -> "emergency_only"
      else -> "in_service"
    }
    return Cellular(hasTelephony, service, airplane, if (hasTelephony) sim else "absent")
  }
}

/** The number the dialer is opened with: digits and + * # only, so a crafted string cannot become another kind of URI. */
object DialerNumber {
  private val ALLOWED = Regex("^[+*#0-9]{1,32}$")

  fun sanitize(raw: String): String? {
    val compact = raw.filterNot { it == ' ' || it == '-' || it == '(' || it == ')' || it == '.' }
    return if (ALLOWED.matches(compact)) compact else null
  }
}

object DeviceNames {
  /** "Google Pixel 8": the manufacturer once (many models repeat it), at most 80 characters (app_device.model). */
  fun model(manufacturer: String?, model: String?): String {
    val m = (model ?: "").trim()
    val maker = (manufacturer ?: "").trim()
    val text = if (maker.isEmpty() || m.startsWith(maker, ignoreCase = true)) m else "$maker $m"
    return text.ifEmpty { "Android" }.take(80)
  }

  fun osVersion(release: String?, sdk: Int): String = "Android ${(release ?: "").ifEmpty { "?" }} (API $sdk)"

  /** "0.1.0+1a2b3c4d5e": the version and the commit it was built from ("" when unknown), in the form the servers take as app_version. */
  fun appVersion(version: String, commit: String): String = if (commit.isEmpty()) version else "$version+$commit"
}
