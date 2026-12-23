package com.photonind.vox

import android.content.Context
import com.photonind.vox.modules.PVSecureStoreModule
import com.photonind.vox.secure.KeyProvider
import com.photonind.vox.secure.SecureCipher
import com.photonind.vox.secure.SecureStore
import com.photonind.vox.util.B64Url
import java.util.concurrent.Executors
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

internal class SoftKeys : KeyProvider {
  var key: SecretKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
  var resets = 0
  override fun key(): SecretKey = key
  override fun reset() {
    resets++
    key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
  }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class SecureStoreTest {
  private lateinit var keys: SoftKeys
  private lateinit var store: SecureStore
  private val prefs get() = RuntimeEnvironment.getApplication().getSharedPreferences("pv_secure", Context.MODE_PRIVATE)

  @Before
  fun setUp() {
    keys = SoftKeys()
    prefs.edit().clear().commit()
    store = SecureStore(prefs, keys)
  }

  @Test
  fun setGetRemoveClear() {
    assertNull(store.get("device_id"))
    store.set("device_id", "6a9e2f14-3b7c")
    store.set("pin", "ünïcode ✓ 1234")
    assertEquals("6a9e2f14-3b7c", store.get("device_id"))
    assertEquals("ünïcode ✓ 1234", store.get("pin"))
    store.set("device_id", "second")
    assertEquals("second", store.get("device_id"))
    store.remove("device_id")
    store.remove("device_id") // also when not set
    assertNull(store.get("device_id"))
    assertEquals("ünïcode ✓ 1234", store.get("pin"))
    store.clear()
    assertNull(store.get("pin"))
    assertEquals(0, prefs.all.size)
  }

  @Test
  fun theEmptyStringAndALongValueSurvive() {
    store.set("a", "")
    store.set("b", "x".repeat(50_000))
    assertEquals("", store.get("a"))
    assertEquals(50_000, store.get("b")!!.length)
  }

  @Test
  fun nothingIsStoredInTheClear() {
    store.set("user_key", "alice-secret-value")
    val all = prefs.all
    assertEquals(1, all.size)
    for ((k, v) in all) {
      assertFalse(k.contains("user_key"))
      assertFalse(v.toString().contains("alice"))
      assertEquals(SecureStore.slot("user_key"), k)
    }
    val file = java.io.File(RuntimeEnvironment.getApplication().applicationInfo.dataDir, "shared_prefs/pv_secure.xml")
    if (file.exists()) assertFalse(file.readText().contains("alice-secret-value"))
  }

  @Test
  fun aTamperedOrSwappedEntryReadsAsAbsentAndIsDropped() {
    store.set("a", "value-a")
    store.set("b", "value-b")
    val slotA = SecureStore.slot("a")
    val slotB = SecureStore.slot("b")
    // swap: b's ciphertext under a's name must not decrypt (the name is the associated data)
    prefs.edit().putString(slotA, prefs.getString(slotB, null)).commit()
    assertNull(store.get("a"))
    assertNull(prefs.getString(slotA, null))
    // flip a byte of b
    val blob = B64Url.decode(prefs.getString(slotB, null)!!)!!
    blob[blob.size - 1] = (blob[blob.size - 1].toInt() xor 1).toByte()
    prefs.edit().putString(slotB, B64Url.encode(blob)).commit()
    assertNull(store.get("b"))
    // garbage
    prefs.edit().putString(slotB, "!!not base64!!").commit()
    assertNull(store.get("b"))
  }

  @Test
  fun aLostKeyMakesOldEntriesUnreadableButNewOnesWork() {
    store.set("a", "old")
    keys.key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    assertNull(store.get("a"))
    store.set("a", "new")
    assertEquals("new", store.get("a"))
  }

  @Test
  fun aKeystoreErrorOnReadIsAnErrorNotAnAbsentValue() {
    store.set("a", "kept")
    val flaky = SecureStore(prefs, object : KeyProvider {
      override fun key(): SecretKey = throw java.security.ProviderException("keystore busy")
      override fun reset() {}
    })
    try {
      flaky.get("a")
      throw AssertionError("expected an exception")
    } catch (e: java.security.ProviderException) {
      // the entry stays for when the Keystore recovers
    }
    assertEquals("kept", store.get("a"))
  }

  @Test
  fun aKeyTheCipherRefusesForNowKeepsTheEntryAndTheKey() {
    // Cipher.init throws InvalidKeyException (what a Keystore error looks like from the Cipher): an error, not "the blob is bad".
    store.set("tok", "secret")
    var broken = true
    val good = keys.key
    val flaky = object : KeyProvider {
      override fun key(): SecretKey = if (broken) javax.crypto.spec.SecretKeySpec(ByteArray(5), "AES") else good
      override fun reset() { throw AssertionError("a passing error must not throw the key away") }
    }
    val s = SecureStore(prefs, flaky)
    try { s.get("tok"); throw AssertionError("expected an exception") } catch (e: java.security.InvalidKeyException) {}
    try { s.set("tok", "other"); throw AssertionError("expected an exception") } catch (e: java.security.InvalidKeyException) {}
    broken = false
    assertEquals("the entry survived the Keystore error", "secret", s.get("tok"))
    val m = PVSecureStoreModule(TestSupport.reactContext(), SecureStore(prefs, object : KeyProvider {
      override fun key(): SecretKey = javax.crypto.spec.SecretKeySpec(ByteArray(5), "AES")
      override fun reset() {}
    }), Executors.newSingleThreadExecutor())
    assertEquals("store_error", Recorder().also { m.get("tok", it) }.await().code)
  }

  /** A key of the test's own cipher below, which fails the way the Android Keystore's does when the Keystore is busy in the middle of the work. */
  class BusyKey : SecretKey {
    override fun getAlgorithm() = "AES"
    override fun getFormat(): String? = null
    override fun getEncoded(): ByteArray? = null
  }

  class BusyCipher : javax.crypto.CipherSpi() {
    override fun engineSetMode(mode: String?) {}
    override fun engineSetPadding(padding: String?) {}
    override fun engineGetBlockSize() = 16
    override fun engineGetOutputSize(inputLen: Int) = inputLen + 16
    override fun engineGetIV() = ByteArray(12)
    override fun engineGetParameters(): java.security.AlgorithmParameters? = null
    private fun take(key: java.security.Key?) { if (key !is BusyKey) throw java.security.InvalidKeyException() }
    override fun engineInit(m: Int, key: java.security.Key?, r: java.security.SecureRandom?) = take(key)
    override fun engineInit(m: Int, key: java.security.Key?, p: java.security.spec.AlgorithmParameterSpec?, r: java.security.SecureRandom?) = take(key)
    override fun engineInit(m: Int, key: java.security.Key?, p: java.security.AlgorithmParameters?, r: java.security.SecureRandom?) = take(key)
    override fun engineUpdateAAD(src: ByteArray?, offset: Int, len: Int) {}
    override fun engineUpdate(input: ByteArray?, offset: Int, len: Int): ByteArray? = null
    override fun engineUpdate(input: ByteArray?, offset: Int, len: Int, output: ByteArray?, outputOffset: Int) = 0
    override fun engineDoFinal(input: ByteArray?, offset: Int, len: Int): ByteArray = throw javax.crypto.IllegalBlockSizeException("keystore operation failed")
    override fun engineDoFinal(input: ByteArray?, offset: Int, len: Int, output: ByteArray?, outputOffset: Int): Int = throw javax.crypto.IllegalBlockSizeException()
  }

  class BusyProvider : java.security.Provider("BusyKeystore", 1.0, "a test's") {
    init { put("Cipher.AES/GCM/NoPadding", BusyCipher::class.java.name) }
  }

  @Test
  fun aKeystoreThatFailsHalfwayKeepsThePairing() {
    store.set("device_id", "6a9e2f14-3b7c")
    val provider = BusyProvider()
    java.security.Security.addProvider(provider)
    try {
      val busy = SecureStore(prefs, object : KeyProvider {
        override fun key(): SecretKey = BusyKey()
        override fun reset() = throw AssertionError("a passing error must not throw the key away")
      })
      try { busy.get("device_id"); throw AssertionError("expected an exception") } catch (e: javax.crypto.IllegalBlockSizeException) {}
    } finally {
      java.security.Security.removeProvider(provider.name)
    }
    assertTrue(com.photonind.vox.secure.Pairing.stored(RuntimeEnvironment.getApplication())) // calls still ring
    assertEquals("6a9e2f14-3b7c", store.get("device_id"))
  }

  @Test
  fun aPermanentlyInvalidatedKeyDropsTheEntryAndMakesANewKey() {
    store.set("tok", "secret")
    val before = keys.resets
    val dead = object : KeyProvider {
      var gone = true
      override fun key(): SecretKey = if (gone) throw android.security.keystore.KeyPermanentlyInvalidatedException() else keys.key
      override fun reset() { gone = false; keys.resets++ }
    }
    val s = SecureStore(prefs, dead)
    assertNull(s.get("tok"))
    assertEquals(before + 1, keys.resets)
    assertNull(prefs.getString(SecureStore.slot("tok"), null))
  }

  @Test
  fun aPermanentlyInvalidKeyIsReplacedOnWrite() {
    var failures = 1
    val provider = object : KeyProvider {
      var current = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
      override fun key(): SecretKey {
        if (failures > 0) {
          failures--
          throw java.security.UnrecoverableKeyException()
        }
        return current
      }
      override fun reset() {
        current = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
      }
    }
    val s = SecureStore(prefs, provider)
    s.set("a", "v") // the first key() throws UnrecoverableKeyException, the store resets and retries
    assertEquals("v", s.get("a"))
  }

  @Test
  fun cipherBindsVersionIvAndName() {
    val key = keys.key()
    val a = SecureCipher.encrypt(key, "n", "hello".toByteArray())
    val b = SecureCipher.encrypt(key, "n", "hello".toByteArray())
    assertNotEquals("each encryption has its own IV", B64Url.encode(a), B64Url.encode(b))
    assertEquals(1 + 12 + 5 + 16, a.size)
    assertEquals("hello", String(SecureCipher.decrypt(key, "n", a)!!))
    assertNull(SecureCipher.decrypt(key, "m", a))
    assertNull(SecureCipher.decrypt(key, "n", a.copyOf(10)))
    assertNull(SecureCipher.decrypt(key, "n", a.also { it[0] = 2 }.copyOf()))
  }

  @Test
  fun theModuleResolvesRejectsAndNeverEchoesAValue() {
    val m = PVSecureStoreModule(TestSupport.reactContext(), store, Executors.newSingleThreadExecutor())
    assertEquals(null, Recorder().also { m.get("pin", it) }.await().value)
    assertTrue(Recorder().also { m.set("pin", "1234", it) }.await().resolved)
    assertEquals("1234", Recorder().also { m.get("pin", it) }.await().value)
    assertTrue(Recorder().also { m.remove("pin", it) }.await().resolved)
    assertTrue(Recorder().also { m.remove("pin", it) }.await().resolved)
    assertTrue(Recorder().also { m.clear(it) }.await().resolved)
    val broken = PVSecureStoreModule(
      TestSupport.reactContext(),
      SecureStore(prefs, object : KeyProvider {
        override fun key(): SecretKey = throw IllegalStateException("super secret detail")
        override fun reset() {}
      }),
      Executors.newSingleThreadExecutor(),
    )
    val r = Recorder().also { broken.set("a", "v", it) }.await()
    assertEquals("store_error", r.code)
    assertFalse(r.message!!.contains("secret"))
  }
}
