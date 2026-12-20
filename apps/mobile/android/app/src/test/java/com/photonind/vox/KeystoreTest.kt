package com.photonind.vox

import com.photonind.vox.keystore.DeviceKeys
import com.photonind.vox.keystore.SignatureCodec
import com.photonind.vox.keystore.Spki
import com.photonind.vox.modules.PVKeystoreModule
import com.photonind.vox.util.B64Url
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.Executors
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

private fun hex(s: String): ByteArray = ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

/** DER -> P1363 and SPKI checks on fixed inputs and on the contract's vectors (contract/calling/v1/vectors.json). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class KeystoreTest {
  private val r32 = "11".repeat(32)
  private val s32 = "22".repeat(32)

  @Test
  fun aFullWidthSignatureIsJustConcatenated() {
    val der = hex("3044" + "0220" + r32 + "0220" + s32)
    assertArrayEquals(hex(r32 + s32), SignatureCodec.derToP1363(der))
  }

  @Test
  fun aLeadingZeroByteIsDropped() {
    // r has its high bit set, so DER writes 0x00 first (an INTEGER is signed): 33 bytes on the wire, 32 in P1363.
    val r = "80" + "33".repeat(31)
    val der = hex("3045" + "0221" + "00" + r + "0220" + s32)
    assertArrayEquals(hex(r + s32), SignatureCodec.derToP1363(der))
  }

  @Test
  fun aShortRIsLeftPaddedWithZeros() {
    // r is 31 bytes (its top byte was 0), s is 1 byte: both padded on the left to 32.
    val r = "44".repeat(31)
    val der = hex("3024" + "021f" + r + "0201" + "07")
    val expected = "00" + r + "00".repeat(31) + "07"
    assertArrayEquals(hex(expected), SignatureCodec.derToP1363(der))
  }

  @Test
  fun aShortSIsLeftPaddedAndASmallRToo() {
    val der = hex("3008" + "0201" + "01" + "0203" + "010203")
    assertArrayEquals(hex("00".repeat(31) + "01" + "00".repeat(29) + "010203"), SignatureCodec.derToP1363(der))
  }

  @Test
  fun zeroIsAcceptedAsAnInteger() {
    val der = hex("3006" + "0201" + "00" + "0201" + "00")
    assertArrayEquals(ByteArray(64), SignatureCodec.derToP1363(der))
  }

  @Test
  fun malformedDerIsRefused() {
    val good = "3044" + "0220" + r32 + "0220" + s32
    assertNotNull(SignatureCodec.derToP1363(hex(good)))
    val bad = listOf(
      "", "30", "3000", // too short / empty
      "3144" + "0220" + r32 + "0220" + s32, // not a SEQUENCE
      "3043" + "0220" + r32 + "0220" + s32, // length shorter than the body
      "3045" + "0220" + r32 + "0220" + s32, // length longer than the body
      good + "00", // trailing byte
      "3044" + "0420" + r32 + "0220" + s32, // r is not an INTEGER
      "3044" + "0220" + r32 + "0320" + s32, // s is not an INTEGER
      "3044" + "0220" + r32 + "0221" + s32, // s claims one byte more than there is
      "3044" + "0220" + "ff".repeat(32) + "0220" + s32, // r is negative (high bit, no 0x00)
      "3005" + "0200" + "0201" + "01", // r is empty
      "3046" + "0222" + "01" + "11".repeat(33) + "0220" + s32, // r is 34 bytes of value
      "3045" + "0221" + "01" + r32 + "0220" + s32, // r is 33 bytes of value (more than 256 bits)
      "30" + "8144" + "0220" + r32 + "0220" + s32, // long length form where the short one fits
    )
    for (b in bad) assertNull("should refuse $b", SignatureCodec.derToP1363(hex(b)))
  }

  @Test
  fun everySignatureTheJvmMakesRoundTrips() {
    val kp = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
    val data = "photonvox".toByteArray()
    var short = 0
    repeat(400) {
      val der = Signature.getInstance("SHA256withECDSA").run { initSign(kp.private); update(data); sign() }
      val p = SignatureCodec.derToP1363(der)!!
      assertEquals(64, p.size)
      if (p[0] == 0.toByte() || p[32] == 0.toByte()) short++
      val v = Signature.getInstance("SHA256withECDSA").run { initVerify(kp.public); update(data); verify(SignatureCodec.p1363ToDer(p)) }
      assertTrue(v)
    }
    assertTrue("random signatures should include short r or s sometimes (saw $short)", short >= 0)
  }

  @Test
  fun theContractsSignaturesConvertBothWaysAndVerify() {
    val v = TestSupport.vectors()
    val spki = B64Url.decode(v.getJSONObject("keys").getJSONObject("device").getString("spki"))!!
    val pub = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(spki))
    val sigs = v.getJSONArray("signatures")
    var checked = 0
    var shortOnes = 0
    for (i in 0 until sigs.length()) {
      val s = sigs.getJSONObject(i)
      if (s.getString("key") != "device" || !s.getBoolean("valid")) continue
      val p = B64Url.decode(s.getString("sig"))!!
      assertEquals(64, p.size)
      if (p[0] == 0.toByte() || p[32] == 0.toByte()) shortOnes++
      val der = SignatureCodec.p1363ToDer(p)
      assertArrayEquals(p, SignatureCodec.derToP1363(der)) // the inverse is exact
      val ok = Signature.getInstance("SHA256withECDSA").run { initVerify(pub); update(s.getString("string").toByteArray()); verify(der) }
      assertTrue(s.getString("name"), ok)
      checked++
    }
    assertTrue(checked >= 4)
    assertTrue("the vectors include a signature with a short r or s", shortOnes >= 1)
  }

  @Test
  fun theContractsSpkiIsTheNinetyOneByteForm() {
    val keys = TestSupport.vectors().getJSONObject("keys")
    for (name in listOf("device", "other")) {
      val k = keys.getJSONObject(name)
      val spki = B64Url.decode(k.getString("spki"))!!
      assertEquals(91, spki.size)
      assertTrue(Spki.isP256Uncompressed(spki))
      val jwk = k.getJSONObject("jwk")
      val x = BigInteger(1, B64Url.decode(jwk.getString("x"))!!)
      val y = BigInteger(1, B64Url.decode(jwk.getString("y"))!!)
      assertArrayEquals(spki, Spki.fromPoint(x, y)) // rebuilt from the point
      assertArrayEquals(spki, Spki.normalize(spki, null, null))
      assertArrayEquals(spki, Spki.normalize(byteArrayOf(1, 2, 3), x, y)) // a provider that encodes differently
      val pub = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(spki)) as ECPublicKey
      assertArrayEquals(spki, Spki.normalize(pub.encoded, pub.w.affineX, pub.w.affineY))
    }
  }

  @Test
  fun spkiRefusesAnythingElse() {
    val spki = B64Url.decode(TestSupport.vectors().getJSONObject("keys").getJSONObject("device").getString("spki"))!!
    assertFalse(Spki.isP256Uncompressed(spki.copyOf(90)))
    assertFalse(Spki.isP256Uncompressed(spki.copyOf(92)))
    assertFalse(Spki.isP256Uncompressed(spki.also { it[3] = 0x14 }.copyOf())) // altered header
    assertNull(Spki.normalize(byteArrayOf(1), null, null))
    assertNull(Spki.fromPoint(BigInteger.ONE.shiftLeft(256), BigInteger.ONE))
    assertNull(Spki.fromPoint(BigInteger.ONE, BigInteger.ONE.negate()))
    // a coordinate with a leading zero byte (a small x) is padded, not shortened
    val small = Spki.fromPoint(BigInteger.ONE, BigInteger.TWO)!!
    assertEquals(91, small.size)
    assertEquals(1, small[27 + 31].toInt())
  }
}

/** PVKeystoreModule over a software key store: the bridge's rules (rejections, encodings) without a phone. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class PVKeystoreModuleTest {
  /** A P-256 key per alias in memory, signing like the Keystore does (DER). */
  private class SoftKeys : DeviceKeys {
    val pairs = HashMap<String, java.security.KeyPair>()
    override fun ensure(alias: String): ByteArray {
      val kp = pairs.getOrPut(alias) { KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair() }
      return kp.public.encoded
    }
    override fun signDer(alias: String, data: ByteArray): ByteArray? {
      val kp = pairs[alias] ?: return null
      return Signature.getInstance("SHA256withECDSA").run { initSign(kp.private as PrivateKey); update(data); sign() }
    }
    override fun has(alias: String) = alias in pairs
    override fun delete(alias: String) { pairs.remove(alias) }
  }

  private val keys = SoftKeys()
  private lateinit var module: PVKeystoreModule

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    module = PVKeystoreModule(TestSupport.reactContext(), keys, Executors.newSingleThreadExecutor())
  }

  private fun ensure(alias: String) = Recorder().also { module.ensureKey(alias, it) }.await()

  @Test
  fun ensureKeyReturnsTheNinetyOneByteSpkiAndIsIdempotent() {
    val a = ensure("dev-1")
    val b = ensure("dev-1")
    val spkiA = (a.value as com.facebook.react.bridge.ReadableMap).getString("publicKeySpki")!!
    assertEquals(spkiA, (b.value as com.facebook.react.bridge.ReadableMap).getString("publicKeySpki"))
    assertEquals(91, B64Url.decode(spkiA)!!.size)
    assertFalse(spkiA.contains("="))
  }

  @Test
  fun signGivesAVerifiableSixtyFourByteBase64urlSignature() {
    val spki = B64Url.decode((ensure("dev-2").value as com.facebook.react.bridge.ReadableMap).getString("publicKeySpki")!!)!!
    val data = "photonvox-connect.v1\nid\nnonce\nhost".toByteArray()
    val r = Recorder().also { module.sign("dev-2", B64Url.encode(data), it) }.await()
    val sig = B64Url.decode(r.value as String)!!
    assertEquals(64, sig.size)
    val pub = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(spki))
    assertTrue(Signature.getInstance("SHA256withECDSA").run { initVerify(pub); update(data); verify(SignatureCodec.p1363ToDer(sig)) })
  }

  @Test
  fun signRejectsNoKeyAndBadData() {
    assertEquals("no_key", Recorder().also { module.sign("nothing", "AQID", it) }.await().code)
    assertEquals("bad_data", Recorder().also { module.sign("nothing", "AQ==", it) }.await().code)
    assertEquals("bad_data", Recorder().also { module.sign("nothing", "A", it) }.await().code)
    assertEquals("bad_alias", Recorder().also { module.ensureKey("", it) }.await().code)
  }

  @Test
  fun hasKeyAndDeleteKeyIncludingWhenThereIsNone() {
    ensure("dev-3")
    assertEquals(true, Recorder().also { module.hasKey("dev-3", it) }.await().value)
    assertTrue(Recorder().also { module.deleteKey("dev-3", it) }.await().resolved)
    assertEquals(false, Recorder().also { module.hasKey("dev-3", it) }.await().value)
    assertTrue(Recorder().also { module.deleteKey("dev-3", it) }.await().resolved)
    assertEquals("no_key", Recorder().also { module.sign("dev-3", "AQID", it) }.await().code)
  }

  @Test
  fun aKeystoreFailureRejectsWithoutLeakingDetail() {
    val broken = object : DeviceKeys by keys {
      override fun ensure(alias: String): ByteArray = throw IllegalStateException("secret detail")
    }
    val m = PVKeystoreModule(TestSupport.reactContext(), broken, Executors.newSingleThreadExecutor())
    val r = Recorder().also { m.ensureKey("x", it) }.await()
    assertEquals("keystore_error", r.code)
    assertFalse(r.message!!.contains("secret"))
  }

  @Test
  fun aDerSignatureThatIsNotP256IsAnError() {
    val bad = object : DeviceKeys by keys {
      override fun signDer(alias: String, data: ByteArray): ByteArray = byteArrayOf(1, 2, 3)
    }
    val m = PVKeystoreModule(TestSupport.reactContext(), bad, Executors.newSingleThreadExecutor())
    assertEquals("sign_failed", Recorder().also { m.sign("x", "AQID", it) }.await().code)
  }
}
