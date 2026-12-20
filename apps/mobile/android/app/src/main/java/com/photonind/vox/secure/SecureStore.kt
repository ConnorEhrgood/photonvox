package com.photonind.vox.secure

import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.photonind.vox.util.B64Url
import java.security.KeyStore
import java.security.MessageDigest
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/** Where the AES key comes from: the Android Keystore on a phone, a software key in tests. */
interface KeyProvider {
  fun key(): SecretKey
  /** Forget a key that no longer works (the Keystore lost it) so the next [key] makes a new one. Stored values are then unreadable. */
  fun reset()
}

/** A non-extractable AES-256 key in the Android Keystore (StrongBox when available), made on first use. */
class KeystoreKeyProvider(private val alias: String = "pv_secure_store_v1", private val provider: String = "AndroidKeyStore") : KeyProvider {
  @Volatile private var cached: SecretKey? = null

  override fun key(): SecretKey {
    cached?.let { return it }
    synchronized(this) {
      cached?.let { return it }
      val ks = KeyStore.getInstance(provider).apply { load(null) }
      val existing = ks.getKey(alias, null) as? SecretKey
      val key = existing ?: generate()
      cached = key
      return key
    }
  }

  override fun reset() {
    synchronized(this) {
      cached = null
      runCatching { KeyStore.getInstance(provider).apply { load(null) }.deleteEntry(alias) }
    }
  }

  private fun generate(): SecretKey {
    fun spec(strongBox: Boolean) = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
      .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
      .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
      .setKeySize(256)
      .apply { if (strongBox && android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.P) setIsStrongBoxBacked(true) }
      .build()
    fun make(strongBox: Boolean): SecretKey =
      KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, provider).apply { init(spec(strongBox)) }.generateKey()
    return try {
      make(strongBox = true)
    } catch (e: Exception) {
      runCatching { KeyStore.getInstance(provider).apply { load(null) }.deleteEntry(alias) }
      make(strongBox = false)
    }
  }
}

/**
 * Small strings, encrypted at rest, in app-private SharedPreferences. The preference's own name is a SHA-256 of the entry name (the
 * names carry tenant and user keys), the value is a [SecureCipher] blob in base64url bound to the entry name. Values are never logged.
 * An entry that no longer decrypts (the Keystore key was lost) reads as absent and is deleted; a Keystore *error* (the key is there but
 * the Keystore will not use it now) is thrown and the entry kept.
 */
class SecureStore(private val prefs: SharedPreferences, private val keys: KeyProvider) {
  fun get(name: String): String? = synchronized(this) {
    val stored = prefs.getString(slot(name), null) ?: return null
    val blob = B64Url.decode(stored)
    // A Keystore failure (keys.key() or Cipher.init throws) is an error, not an absent value: the entry stays for when the Keystore
    // recovers. Only a blob that does not decrypt goes, and an entry whose key is permanently gone (a new key is made for the next write).
    val plain = try {
      if (blob == null) null else SecureCipher.decrypt(keys.key(), name, blob)
    } catch (e: android.security.keystore.KeyPermanentlyInvalidatedException) {
      keys.reset()
      null
    } catch (e: java.security.UnrecoverableKeyException) {
      keys.reset()
      null
    }
    if (plain == null) {
      prefs.edit().remove(slot(name)).commit()
      return null
    }
    String(plain, Charsets.UTF_8)
  }

  fun set(name: String, value: String) = synchronized(this) {
    val blob = try {
      SecureCipher.encrypt(keys.key(), name, value.toByteArray(Charsets.UTF_8))
    } catch (e: android.security.keystore.KeyPermanentlyInvalidatedException) {
      // The Keystore key is permanently unusable (a restore, a keystore reset): start a new one (older entries are unreadable anyway).
      // Any other InvalidKeyException may be a passing Keystore error: it propagates, and the key is not thrown away for it.
      keys.reset()
      SecureCipher.encrypt(keys.key(), name, value.toByteArray(Charsets.UTF_8))
    } catch (e: java.security.UnrecoverableKeyException) {
      keys.reset()
      SecureCipher.encrypt(keys.key(), name, value.toByteArray(Charsets.UTF_8))
    }
    check(prefs.edit().putString(slot(name), B64Url.encode(blob)).commit()) { "could not write the store" }
  }

  fun remove(name: String) = synchronized(this) {
    prefs.edit().remove(slot(name)).commit()
    Unit
  }

  fun clear() = synchronized(this) {
    prefs.edit().clear().commit()
    Unit
  }

  companion object {
    fun slot(name: String): String = B64Url.encode(MessageDigest.getInstance("SHA-256").digest(name.toByteArray(Charsets.UTF_8)))
  }
}
