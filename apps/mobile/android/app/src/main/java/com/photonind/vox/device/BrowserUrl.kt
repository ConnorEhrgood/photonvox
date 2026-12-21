package com.photonind.vox.device

import java.net.URI
import java.net.URISyntaxException

/**
 * The one kind of page PVDevice.openBrowser opens: PhotonID's own sign-in page. https (http only when `allowHttp`, a debug build), no user info,
 * no control characters or spaces, and the host of the build's PhotonID issuer: the module cannot be used to open any other page.
 */
object BrowserUrl {
  private const val MAX = 4096

  /** The URL to open (as written), or null when it is not acceptable. */
  fun check(raw: String, issuer: String, allowHttp: Boolean): String? {
    if (raw.isEmpty() || raw.length > MAX || raw.any { it.code < 0x21 || it.code == 0x7f }) return null
    val url = parse(raw) ?: return null
    val scheme = url.scheme?.lowercase() ?: return null
    if (scheme != "https" && !(allowHttp && scheme == "http")) return null
    if (url.rawUserInfo != null) return null
    val host = url.host?.lowercase()
    if (host.isNullOrEmpty()) return null
    val issuerHost = parse(issuer)?.host?.lowercase()
    if (issuerHost.isNullOrEmpty() || host != issuerHost) return null
    return raw
  }

  private fun parse(text: String): URI? = try {
    URI(text)
  } catch (e: URISyntaxException) {
    null
  }
}
