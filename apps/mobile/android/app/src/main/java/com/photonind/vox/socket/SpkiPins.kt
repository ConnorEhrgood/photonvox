package com.photonind.vox.socket

import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.net.ssl.X509TrustManager

/**
 * Pinning by SubjectPublicKeyInfo, OkHttp's `sha256/` form: standard base64 (with padding) of the SHA-256 of a certificate's SPKI.
 * With pins, the handshake is accepted only when some certificate in the server's chain matches one; system roots and the host name
 * are not consulted (the staging gateway is self-signed, and the connect signature binds the host: A1-PLAN D9).
 */
object SpkiPins {
  fun hashOf(spki: ByteArray): String = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(spki))

  /** A pin as typed, tolerant of an OkHttp-style `sha256/` prefix and whitespace; null when it is not the base64 of 32 bytes. */
  fun normalize(pin: String): String? {
    val text = pin.trim().removePrefix("sha256/").trim()
    val bytes = try {
      Base64.getDecoder().decode(text)
    } catch (e: IllegalArgumentException) {
      return null
    }
    return if (bytes.size == 32) Base64.getEncoder().encodeToString(bytes) else null
  }

  /** True when some certificate in `chain` has an SPKI hash in `pins` (already normalized). */
  fun matches(chain: List<X509Certificate>, pins: Set<String>): Boolean =
    chain.any { hashOf(it.publicKey.encoded) in pins }
}

/** Trusts a server only by [SpkiPins]; it checks nothing else. Used only when the caller gave pins. */
class PinnedTrustManager(private val pins: Set<String>) : X509TrustManager {
  override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
    throw CertificateException("this trust manager is for servers only")
  }

  override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
    if (chain.isNullOrEmpty()) throw CertificateException("the server sent no certificate")
    if (!SpkiPins.matches(chain.toList(), pins)) throw CertificateException("no certificate in the chain matches a pin")
  }

  override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
