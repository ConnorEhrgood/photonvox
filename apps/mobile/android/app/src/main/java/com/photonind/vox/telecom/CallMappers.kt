package com.photonind.vox.telecom

import android.telecom.CallAudioState
import android.telecom.DisconnectCause

/** What a call is: the calling engine's id and what the incoming-call screen shows. Never logged beyond the id. */
data class CallInfo(val callId: String, val number: String, val name: String)

/** The contract's `EndReason` -> Telecom's DisconnectCause code. An unknown reason ends the call as a local hangup. */
object EndReasons {
  fun cause(reason: String): Int = when (reason) {
    "local" -> DisconnectCause.LOCAL
    "remote" -> DisconnectCause.REMOTE
    "rejected" -> DisconnectCause.REJECTED
    "missed" -> DisconnectCause.MISSED
    "answered_elsewhere" -> DisconnectCause.ANSWERED_ELSEWHERE
    "error" -> DisconnectCause.ERROR
    else -> DisconnectCause.LOCAL
  }
}

/** Telecom's audio-route bit masks <-> the contract's `AudioRoute` names. A wired headset reads as the earpiece. */
object AudioRoutes {
  const val EARPIECE = "earpiece"
  const val SPEAKER = "speaker"
  const val BLUETOOTH = "bluetooth"

  fun name(route: Int): String = when (route) {
    CallAudioState.ROUTE_SPEAKER -> SPEAKER
    CallAudioState.ROUTE_BLUETOOTH -> BLUETOOTH
    else -> EARPIECE // ROUTE_EARPIECE, ROUTE_WIRED_HEADSET and ROUTE_WIRED_OR_EARPIECE
  }

  fun mask(name: String): Int? = when (name) {
    EARPIECE -> CallAudioState.ROUTE_WIRED_OR_EARPIECE
    SPEAKER -> CallAudioState.ROUTE_SPEAKER
    BLUETOOTH -> CallAudioState.ROUTE_BLUETOOTH
    else -> null
  }

  /** The routes a supported-route mask offers, in the contract's order. */
  fun available(supportedMask: Int): List<String> = buildList {
    if (supportedMask and CallAudioState.ROUTE_WIRED_OR_EARPIECE != 0) add(EARPIECE)
    if (supportedMask and CallAudioState.ROUTE_SPEAKER != 0) add(SPEAKER)
    if (supportedMask and CallAudioState.ROUTE_BLUETOOTH != 0) add(BLUETOOTH)
  }

  fun isAvailable(name: String, supportedMask: Int): Boolean = name in available(supportedMask)

  fun payload(currentRoute: Int, supportedMask: Int): Map<String, Any?> =
    mapOf("current" to name(currentRoute), "available" to available(supportedMask))
}

/** The address Telecom is given for a call, as (scheme, scheme-specific part). */
object CallAddress {
  /**
   * The emergency numbers this app refuses to place whatever the OS says: 911 (the PSAP) and 933 (the test line). Nothing else is refused by
   * digits alone: 110, 118, 119, 112 and the like are also valid extensions (^[1-8][0-9]{1,4}$) that route() sends to the gateway as ordinary
   * calls; where the OS calls one of them an emergency number (TelephonyManager.isEmergencyNumber), that decides.
   */
  private val REFUSED = setOf("911", "933")
  /** Numbers that are never given to Telecom as `tel:` (it would hand them to the phone's emergency path): the refused two and the world's common ones. */
  private val NEVER_TEL = REFUSED + setOf("112", "999", "000", "110", "118", "119", "08")
  private val DIALABLE = Regex("^[+*#0-9]+$")
  private val SIP_SAFE = Regex("[^A-Za-z0-9.+_-]")

  private fun bare(number: String): String = number.trim().removePrefix("+")

  /** 911 or 933, with or without a leading plus: refused whatever the OS says. */
  fun looksEmergency(number: String): Boolean = bare(number) in REFUSED

  /**
   * What the app tells Telecom for an emergency call it carries itself over PhotonVox (the engine's voip911: a phone with no cellular
   * service), in place of the dialed number (src/calling/hub.ts EMERGENCY_LABEL). Not a number, so Telecom never takes it for one.
   */
  const val EMERGENCY_LABEL = "emergency"

  /**
   * What the app tells Telecom for a call it places to an ordinary extension whose digits the OS also calls an emergency number (112 where
   * it is a colleague's line; src/calling/hub.ts EXTENSION_LABEL, docs/A1-PLAN.md section 11.6). The app's own route() decided that (the
   * extension is in the user's phone system directory); the digits never reach Telecom: the address is `sip:extension@photonvox.invalid`,
   * which has no digit for Telecom to read as an emergency number. Not a number, so nothing here second-guesses the app.
   */
  const val EXTENSION_LABEL = "extension"

  /**
   * True for a real emergency number (911 or 933, or what the OS says; never an extension that merely looks like one): PVTelecom.startOutgoingCall refuses it and never gives it to
   * Telecom, whose placeCall would send it to the cellular network. On a phone with service the app hands it to the dialer
   * (PVDevice.openDialer); with none it arrives as [EMERGENCY_LABEL]. The two labels are allowed. A call to 112 as a directory extension
   * arrives as [EXTENSION_LABEL], never as digits: the digits "112" still read as an emergency number here wherever the OS says so, so the
   * app's decision (route()) is the only road by which such a call is placed, and a build that sent the digits would be refused.
   */
  fun refusesPlaceCall(number: String, osSaysEmergency: Boolean): Boolean {
    val n = number.trim()
    return n != EMERGENCY_LABEL && n != EXTENSION_LABEL && (osSaysEmergency || looksEmergency(number))
  }

  /**
   * `tel:` for a plain number; `sip:<user>@photonvox.invalid` for anything else, and for an emergency number: Telecom treats a `tel:`
   * emergency number specially (it sends it to the phone's own network), which must never happen to a call PhotonVox carries itself.
   */
  fun of(number: String, osSaysEmergency: Boolean = false): Pair<String, String> {
    val n = number.trim().take(64)
    if (n == EXTENSION_LABEL) return "sip" to "$EXTENSION_LABEL@photonvox.invalid"
    if (n.isNotEmpty() && DIALABLE.matches(n) && !osSaysEmergency && bare(n) !in NEVER_TEL) return "tel" to n
    val user = SIP_SAFE.replace(n, "_").ifEmpty { "anonymous" }
    return "sip" to "$user@photonvox.invalid"
  }
}

/** What the incoming-call screen and notification say. */
object CallDisplay {
  fun title(info: CallInfo): String = info.name.trim().ifEmpty { info.number.trim().ifEmpty { "Unknown caller" } }
  fun text(info: CallInfo): String {
    val number = info.number.trim()
    return if (info.name.trim().isEmpty() || number.isEmpty()) "Incoming PhotonVox call" else "$number, incoming PhotonVox call"
  }
}

/** Why a call stopped ringing here, as a cancel push says it: the caller hung up, another phone of the line answered, or (an older gateway) not said. */
enum class CancelReason { GONE, ANSWERED, UNKNOWN }

/** Foreground-service types for the demo's service (docs/A3-ANDROID.md, PVForeground). Plain ints so the logic runs on the JVM. */
object ForegroundTypes {
  const val PHONE_CALL = 4 // ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL (API 29)
  const val MICROPHONE = 128 // ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE (API 30)

  /**
   * Types to try, best first. Android 14 refuses a `microphone` service started while the app is in the background and refuses it without
   * the RECORD_AUDIO grant; `phoneCall` is allowed with MANAGE_OWN_CALLS, so it is the fallback (a call started by push keeps the
   * process; the microphone type is added when the app comes to the front, because the service is started again then). 0 means the
   * two-argument startForeground (below API 29, which has no types).
   */
  fun attempts(sdk: Int, micGranted: Boolean): List<Int> = when {
    sdk < 29 -> listOf(0)
    sdk >= 30 && micGranted -> listOf(PHONE_CALL or MICROPHONE, PHONE_CALL)
    else -> listOf(PHONE_CALL)
  }
}

/** How many calls and whether "stay connected" want the foreground service. Pure; ForegroundController does what it says. */
class ForegroundPolicy {
  enum class Step { START, STOP, NONE }

  private var calls = 0
  private var stay = false

  @Synchronized fun stayConnected(on: Boolean): Step {
    stay = on
    return if (on) Step.START else if (calls == 0) Step.STOP else Step.NONE
  }

  @Synchronized fun callStarted(): Step {
    calls++
    return Step.START
  }

  @Synchronized fun callEnded(): Step {
    if (calls > 0) calls--
    return if (calls == 0 && !stay) Step.STOP else Step.NONE
  }

  @Synchronized fun wanted(): Boolean = calls > 0 || stay

  @Synchronized fun staying(): Boolean = stay
}

/** Which runtime permissions PVTelecom.requestPermissions still has to ask for. */
object PermissionPlan {
  const val RECORD_AUDIO = "android.permission.RECORD_AUDIO"
  const val POST_NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"
  const val READ_PHONE_STATE = "android.permission.READ_PHONE_STATE"

  fun toRequest(sdk: Int, micGranted: Boolean, notificationsPermissionGranted: Boolean, phoneGranted: Boolean): List<String> = buildList {
    if (!micGranted) add(RECORD_AUDIO)
    if (sdk >= 33 && !notificationsPermissionGranted) add(POST_NOTIFICATIONS)
    if (!phoneGranted) add(READ_PHONE_STATE)
  }

  fun state(granted: Boolean): String = if (granted) "granted" else "denied"
}
