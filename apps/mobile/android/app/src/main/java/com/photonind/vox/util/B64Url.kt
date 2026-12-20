package com.photonind.vox.util

import java.util.Base64

/** base64url without padding, the encoding every binary value uses across the bridge (docs/A3-ANDROID.md, section 3). */
object B64Url {
  fun encode(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

  /** Strict: the 64 URL-safe characters only (no padding, no whitespace, no `+` or `/`). Null for anything else. */
  fun decode(text: String): ByteArray? {
    if (!text.all { it in 'A'..'Z' || it in 'a'..'z' || it in '0'..'9' || it == '-' || it == '_' }) return null
    if (text.length % 4 == 1) return null
    return try {
      Base64.getUrlDecoder().decode(text)
    } catch (e: IllegalArgumentException) {
      null
    }
  }
}
