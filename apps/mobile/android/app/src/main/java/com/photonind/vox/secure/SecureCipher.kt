package com.photonind.vox.secure

import javax.crypto.BadPaddingException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * AES-256-GCM for PVSecureStore. A stored value is `version(1) || iv(12) || ciphertext||tag`, and the entry's name is the associated
 * data: a ciphertext moved to another entry does not decrypt. Pure (the key comes from a [KeyProvider]), so the JVM tests run it with a
 * software key; on a phone the key lives in the Android Keystore.
 */
object SecureCipher {
  private const val VERSION: Byte = 1
  private const val IV_BYTES = 12
  private const val TAG_BITS = 128
  private const val TRANSFORM = "AES/GCM/NoPadding"

  fun encrypt(key: SecretKey, name: String, plain: ByteArray): ByteArray {
    val cipher = Cipher.getInstance(TRANSFORM)
    cipher.init(Cipher.ENCRYPT_MODE, key)
    cipher.updateAAD(name.toByteArray(Charsets.UTF_8))
    val iv = cipher.iv
    check(iv.size == IV_BYTES) { "unexpected IV size" }
    return byteArrayOf(VERSION) + iv + cipher.doFinal(plain)
  }

  /**
   * The plain bytes, or null when the blob is malformed, from another version, for another name, or tampered with (the tag does not
   * verify). A problem with the *key* is not that: [Cipher.init] throws [java.security.InvalidKeyException] and, once it is running, the
   * Android Keystore's cipher throws [javax.crypto.IllegalBlockSizeException] for every error but a bad tag (GCM has no block size to get
   * wrong). Both may pass and both propagate, so the caller does not mistake a busy Keystore for a bad blob and delete a good entry: the
   * pairing is one, and without it the phone stops ringing (Pairing).
   */
  fun decrypt(key: SecretKey, name: String, blob: ByteArray): ByteArray? {
    if (blob.size < 1 + IV_BYTES + TAG_BITS / 8 || blob[0] != VERSION) return null
    val cipher = Cipher.getInstance(TRANSFORM)
    cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, blob, 1, IV_BYTES))
    return try {
      cipher.updateAAD(name.toByteArray(Charsets.UTF_8))
      cipher.doFinal(blob, 1 + IV_BYTES, blob.size - 1 - IV_BYTES)
    } catch (e: BadPaddingException) { // AEADBadTagException: tampered, swapped, or sealed with another key
      null
    }
  }
}
