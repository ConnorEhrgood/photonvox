package com.photonind.vox.push

import com.photonind.vox.telecom.CallInfo

/**
 * The gateway's FCM data message for an incoming call (docs/ARCHITECTURE.md decision 22): a short call id, and the caller's name and
 * number for the incoming-call screen, nothing else. Values are strings, as FCM delivers them. The gateway lane's final key names were
 * not fixed when this was written, so the parser takes the likely spellings of each (`call`, `call_id`, `callId`, `id`; `name`,
 * `caller_name`, `callerName`; `number`, `caller_number`, `callerNumber`, `from`) and the lead aligns the gateway to one of them.
 * Anything without a usable call id is not a call push and is only handed to JS.
 */
object PushPayload {
  private val ID_KEYS = listOf("call", "call_id", "callId", "id")
  private val NAME_KEYS = listOf("name", "caller_name", "callerName", "from_name")
  private val NUMBER_KEYS = listOf("number", "caller_number", "callerNumber", "from")
  private val ID = Regex("^[A-Za-z0-9._:-]{1,64}$")
  private const val MAX_NAME = 80
  private const val MAX_NUMBER = 40

  private fun first(data: Map<String, String>, keys: List<String>): String? =
    keys.firstNotNullOfOrNull { k -> data[k]?.takeIf { it.isNotBlank() } }

  /** Control characters out (they would reach the notification and the lock screen), length bounded. */
  fun clean(text: String, max: Int): String = text.filterNot { it.isISOControl() }.trim().take(max)

  fun parse(data: Map<String, String>): CallInfo? {
    val type = data["type"] ?: data["kind"]
    if (type != null && type != "call" && type != "incoming_call") return null
    val id = first(data, ID_KEYS)?.trim() ?: return null
    if (!ID.matches(id)) return null
    return CallInfo(id, clean(first(data, NUMBER_KEYS) ?: "", MAX_NUMBER), clean(first(data, NAME_KEYS) ?: "", MAX_NAME))
  }
}
