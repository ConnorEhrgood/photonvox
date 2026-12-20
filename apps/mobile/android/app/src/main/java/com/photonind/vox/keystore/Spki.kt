package com.photonind.vox.keystore

import java.math.BigInteger

/** The one public-key form the registry holds: the 91-byte SubjectPublicKeyInfo of an uncompressed P-256 point (contract/gateway/v1). */
object Spki {
  const val BYTES = 91

  // SEQUENCE { SEQUENCE { id-ecPublicKey, prime256v1 }, BIT STRING { 0x04 || x || y } }
  private val PREFIX = intArrayOf(
    0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01,
    0x07, 0x03, 0x42, 0x00, 0x04,
  ).map { it.toByte() }.toByteArray()

  /** True for exactly the 91-byte uncompressed P-256 SPKI. */
  fun isP256Uncompressed(spki: ByteArray): Boolean =
    spki.size == BYTES && PREFIX.indices.all { spki[it] == PREFIX[it] }

  /** The SPKI for the point (x, y); null when a coordinate does not fit 32 bytes or is negative. */
  fun fromPoint(x: BigInteger, y: BigInteger): ByteArray? {
    val xb = fixed(x) ?: return null
    val yb = fixed(y) ?: return null
    return PREFIX + xb + yb
  }

  /**
   * What the Keystore's public key encodes as, if it is the SPKI the registry wants; else rebuilt from the point (some providers add
   * parameters or use another form). Null when neither works.
   */
  fun normalize(encoded: ByteArray?, x: BigInteger?, y: BigInteger?): ByteArray? {
    if (encoded != null && isP256Uncompressed(encoded)) return encoded
    if (x == null || y == null) return null
    return fromPoint(x, y)
  }

  private fun fixed(v: BigInteger): ByteArray? {
    if (v.signum() < 0) return null
    val raw = v.toByteArray()
    val start = if (raw.size > 1 && raw[0] == 0.toByte()) 1 else 0
    val n = raw.size - start
    if (n > 32) return null
    return ByteArray(32).also { System.arraycopy(raw, start, it, 32 - n, n) }
  }
}
