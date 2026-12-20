package com.photonind.vox

import com.photonind.vox.socket.PinnedTrustManager
import com.photonind.vox.socket.SpkiPins
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** The pin check on certificate chains, without a network: what a chain must prove, and the forged chains that prove nothing. */
class SpkiPinsTest {
  private val root = HeldCertificate.Builder().certificateAuthority(1).commonName("root").build()
  private val mid = HeldCertificate.Builder().certificateAuthority(0).commonName("mid").signedBy(root).build()
  private val leaf = HeldCertificate.Builder().commonName("gw").addSubjectAlternativeName("gw").signedBy(mid).build()
  private val evil = HeldCertificate.Builder().commonName("gw").addSubjectAlternativeName("gw").build()

  private fun pin(c: HeldCertificate) = SpkiPins.hashOf(c.certificate.publicKey.encoded)
  private fun chain(vararg c: HeldCertificate): List<X509Certificate> = c.map { it.certificate }
  private fun refuses(chain: List<X509Certificate>, pins: Set<String>): Boolean = try {
    PinnedTrustManager(pins).checkServerTrusted(chain.toTypedArray(), "ECDHE_ECDSA"); false
  } catch (e: CertificateException) { true }

  @Test
  fun aPinnedLeafIsEnoughAndSoIsEachCaAboveItInAnUnbrokenRun() {
    assertTrue(SpkiPins.matches(chain(leaf), setOf(pin(leaf))))
    assertTrue(SpkiPins.matches(chain(leaf, mid), setOf(pin(mid))))
    assertTrue(SpkiPins.matches(chain(leaf, mid, root), setOf(pin(mid))))
    assertTrue(SpkiPins.matches(chain(leaf, mid, root), setOf(pin(root))))
    assertTrue(SpkiPins.matches(chain(root), setOf(pin(root)))) // a self-signed server whose own key is pinned
  }

  @Test
  fun aPinnedCertificateMerelyPresentBehindSomeoneElsesLeafProvesNothing() {
    assertFalse(SpkiPins.matches(chain(evil, leaf), setOf(pin(leaf))))
    assertFalse(SpkiPins.matches(chain(evil, mid), setOf(pin(mid))))
    assertFalse(SpkiPins.matches(chain(evil, mid, root), setOf(pin(root))))
    assertTrue(refuses(chain(evil, leaf), setOf(pin(leaf))))
  }

  @Test
  fun aBrokenRunIsRefusedAboveTheBreak() {
    // leaf -> mid is fine, but the root in third place did not sign mid's neighbor: [leaf, evilCa, root]
    val evilCa = HeldCertificate.Builder().certificateAuthority(0).commonName("evil ca").build()
    assertFalse(SpkiPins.matches(chain(leaf, evilCa, root), setOf(pin(root))))
    assertFalse(SpkiPins.matches(chain(leaf, root), setOf(pin(root)))) // mid skipped: root did not sign the leaf
  }

  @Test
  fun aSignerThatIsNotACaIsRefused() {
    // `leaf` is not a CA, so a certificate it "signed" must not lead to a pin above it
    val fake = HeldCertificate.Builder().commonName("gw").signedBy(leaf).build()
    assertFalse(SpkiPins.matches(chain(fake, leaf, mid), setOf(pin(mid))))
  }

  @Test
  fun anExpiredCertificateInTheRunIsRefused() {
    val now = System.currentTimeMillis()
    val old = HeldCertificate.Builder().certificateAuthority(0).commonName("old ca").validityInterval(now - 20_000_000, now - 10_000_000).build()
    val l = HeldCertificate.Builder().commonName("gw").signedBy(old).build()
    assertFalse(SpkiPins.matches(chain(l, old), setOf(pin(old))))
    val expiredLeaf = HeldCertificate.Builder().commonName("gw").validityInterval(now - 20_000_000, now - 10_000_000).build()
    assertFalse(SpkiPins.matches(chain(expiredLeaf), setOf(pin(expiredLeaf))))
  }

  @Test
  fun noChainAndNoPinsAreRefused() {
    assertTrue(refuses(emptyList(), setOf(pin(leaf))))
    assertFalse(SpkiPins.matches(chain(leaf, mid, root), emptySet()))
    try { PinnedTrustManager(emptySet()).checkClientTrusted(null, null); fail() } catch (e: CertificateException) { assertEquals(true, e.message!!.contains("servers only")) }
  }
}
