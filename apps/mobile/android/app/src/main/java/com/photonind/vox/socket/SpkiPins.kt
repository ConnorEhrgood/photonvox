package com.photonind.vox.socket

import java.security.GeneralSecurityException
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.net.ssl.X509TrustManager

/**
 * Pinning by SubjectPublicKeyInfo, OkHttp's `sha256/` form: standard base64 (with padding) of the SHA-256 of a certificate's SPKI.
 * With pins, the handshake is accepted only when the key that signed it is pinned or is certified, link by link, by a pinned CA or
 * intermediate: the leaf matches a pin, or each certificate is signed by the next and one of those signers matches a pin. A pinned
 * certificate that is merely present in the list (it is public) proves nothing. System roots and the host name are not consulted (the
 * staging gateway is self-signed, and the connect signature binds the host: A1-PLAN D9).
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

  /**
   * True when the chain's leaf (the certificate whose key signed the handshake) is pinned, or is certified by a pinned certificate
   * through an unbroken run of signatures: chain[i] signed by chain[i+1], each signer a CA, every certificate in the run in its dates.
   * Certificates after the pinned one are not looked at. `pins` are already normalized.
   */
  fun matches(chain: List<X509Certificate>, pins: Set<String>): Boolean {
    for (i in chain.indices) {
      val cert = chain[i]
      try {
        cert.checkValidity()
        if (i > 0) {
          // chain[i] must be a CA that signed chain[i-1]; the link to the leaf is what makes its pin mean anything.
          if (cert.basicConstraints < 0) return false
          chain[i - 1].verify(cert.publicKey)
        }
      } catch (e: GeneralSecurityException) {
        return false
      }
      if (hashOf(cert.publicKey.encoded) in pins) return true
    }
    return false
  }
}

/** Trusts a server only by [SpkiPins]; it checks nothing else. Used only when the caller gave pins. */
class PinnedTrustManager(private val pins: Set<String>) : X509TrustManager {
  override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
    throw CertificateException("this trust manager is for servers only")
  }

  override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
    if (chain.isNullOrEmpty()) throw CertificateException("the server sent no certificate")
    if (!SpkiPins.matches(chain.toList(), pins)) throw CertificateException("the chain is not pinned (no pinned key signed it)")
  }

  override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
