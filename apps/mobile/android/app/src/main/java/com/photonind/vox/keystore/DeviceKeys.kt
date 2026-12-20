package com.photonind.vox.keystore

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec

/** What PVKeystoreModule needs from a key store; AndroidDeviceKeys is the real one, the tests use a software one. */
interface DeviceKeys {
  /** Makes the key if there is none and returns its 91-byte SPKI. */
  fun ensure(alias: String): ByteArray
  /** DER ECDSA/SHA-256 signature, or null when there is no key. */
  fun signDer(alias: String, data: ByteArray): ByteArray?
  fun has(alias: String): Boolean
  fun delete(alias: String)
}

class KeystoreException(message: String, cause: Throwable? = null) : Exception(message, cause)

/**
 * P-256 keys in the Android Keystore: StrongBox when the phone has it, else the TEE (or whatever the device's Keystore is); never
 * extractable, no user-authentication requirement (a call must not wait for a fingerprint). Aliases are namespaced so they cannot collide
 * with PVSecureStore's wrapping key.
 */
class AndroidDeviceKeys(private val provider: String = "AndroidKeyStore") : DeviceKeys {
  companion object {
    const val PREFIX = "pvdev:"
    fun nameOf(alias: String): String = PREFIX + alias
  }

  private val lock = Any()

  private fun keyStore(): KeyStore = KeyStore.getInstance(provider).apply { load(null) }

  override fun ensure(alias: String): ByteArray = synchronized(lock) {
    val ks = keyStore()
    val name = nameOf(alias)
    if (!ks.containsAlias(name)) generate(name)
    val pub = keyStore().getCertificate(name)?.publicKey as? ECPublicKey ?: throw KeystoreException("no public key for the new key")
    Spki.normalize(pub.encoded, pub.w.affineX, pub.w.affineY) ?: throw KeystoreException("public key is not a P-256 point")
  }

  private fun generate(name: String) {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
      try {
        generate(name, strongBox = true)
        return
      } catch (e: Exception) {
        // StrongBoxUnavailableException, or a provider error on a phone that claims it: the TEE is the next best (and the common case).
        runCatching { keyStore().deleteEntry(name) }
      }
    }
    generate(name, strongBox = false)
  }

  private fun generate(name: String, strongBox: Boolean) {
    val spec = KeyGenParameterSpec.Builder(name, KeyProperties.PURPOSE_SIGN)
      .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
      .setDigests(KeyProperties.DIGEST_SHA256)
      .setUserAuthenticationRequired(false)
      .apply { if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) setIsStrongBoxBacked(true) }
      .build()
    KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, provider).apply { initialize(spec) }.generateKeyPair()
  }

  override fun signDer(alias: String, data: ByteArray): ByteArray? {
    val key = keyStore().getKey(nameOf(alias), null) as? PrivateKey ?: return null
    return Signature.getInstance("SHA256withECDSA").run {
      initSign(key)
      update(data)
      sign()
    }
  }

  override fun has(alias: String): Boolean = keyStore().containsAlias(nameOf(alias))

  override fun delete(alias: String) {
    synchronized(lock) {
      val ks = keyStore()
      val name = nameOf(alias)
      if (ks.containsAlias(name)) ks.deleteEntry(name)
    }
  }
}
