package com.photonind.vox.push

import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.CancelReason

/**
 * The gateway's FCM data messages (docs/ARCHITECTURE.md decision 22; gateway/internal/push, `Call.Data` and `CancelData`): strings only,
 * as FCM delivers them.
 *
 *   call:    `{t: "call",   c: <short call id>, n: <caller number>, name: <caller name, only when set>}`
 *   cancel:  `{t: "cancel", c: <the same call id>, r: "gone" | "answered"}`   (the caller hung up, or another device answered; a gateway
 *            that does not send `r` leaves it open)
 *   signed out: `{t: "signed_out"}`   (while the app was not connected)
 *
 * The longer spellings (`call`, `call_id`, `callId`, `id`; `number`, `caller_number`, `callerNumber`, `from`; `type`, `kind`) are
 * still read, so a gateway that spells them out keeps working. Anything without a usable call id is not a call push and is only handed
 * to JS.
 */
object PushPayload {
  private val ID_KEYS = listOf("c", "call", "call_id", "callId", "id")
  private val NAME_KEYS = listOf("name", "caller_name", "callerName", "from_name")
  private val NUMBER_KEYS = listOf("n", "number", "caller_number", "callerNumber", "from")
  private val TYPE_KEYS = listOf("t", "type", "kind")
  private val ID = Regex("^[A-Za-z0-9._:-]{1,64}$")
  private const val MAX_NAME = 80
  private const val MAX_NUMBER = 40

  private fun first(data: Map<String, String>, keys: List<String>): String? =
    keys.firstNotNullOfOrNull { k -> data[k]?.takeIf { it.isNotBlank() } }

  /** Control characters out (they would reach the notification and the lock screen), length bounded. */
  fun clean(text: String, max: Int): String = text.filterNot { it.isISOControl() }.trim().take(max)

  private fun type(data: Map<String, String>): String? = first(data, TYPE_KEYS)?.trim()

  private fun id(data: Map<String, String>): String? = first(data, ID_KEYS)?.trim()?.takeIf { ID.matches(it) }

  /** An incoming call; null for any other message (a cancel, an unknown type, no usable id). */
  fun parse(data: Map<String, String>): CallInfo? {
    val type = type(data)
    if (type != null && type != "call" && type != "incoming_call") return null
    val id = id(data) ?: return null
    return CallInfo(id, clean(first(data, NUMBER_KEYS) ?: "", MAX_NUMBER), clean(first(data, NAME_KEYS) ?: "", MAX_NAME))
  }

  /** The call id of a cancel push (the caller gave up, or another device answered), else null. */
  fun parseCancel(data: Map<String, String>): String? =
    if (type(data) == "cancel") id(data) else null

  fun isSignedOut(data: Map<String, String>): Boolean = type(data) == "signed_out"

  fun cancelReason(data: Map<String, String>): CancelReason = when (data["r"]) {
    "gone" -> CancelReason.GONE
    "answered" -> CancelReason.ANSWERED
    else -> CancelReason.UNKNOWN
  }
}
