package com.photonind.vox.keystore

/**
 * The Android Keystore signs ECDSA as an ASN.1 DER SEQUENCE { INTEGER r, INTEGER s }; the gateway wants IEEE P1363, r || s with each
 * left-padded to 32 bytes (contract/calling/v1, "Signing strings"). Pure: tested on fixed DER inputs.
 */
object SignatureCodec {
  const val COORDINATE_BYTES = 32
  const val SIGNATURE_BYTES = 64

  /** DER -> P1363, or null when `der` is not exactly a well-formed signature of a P-256 key (every length checked, nothing trailing). */
  fun derToP1363(der: ByteArray): ByteArray? {
    var pos = 0
    if (der.size < 8 || der[pos++] != 0x30.toByte()) return null
    val (seqLen, afterSeq) = readLength(der, pos) ?: return null
    pos = afterSeq
    if (pos + seqLen != der.size) return null
    val r = readInteger(der, pos) ?: return null
    pos = r.second
    val s = readInteger(der, pos) ?: return null
    if (s.second != der.size) return null
    val out = ByteArray(SIGNATURE_BYTES)
    if (!place(r.first, out, 0) || !place(s.first, out, COORDINATE_BYTES)) return null
    return out
  }

  /** P1363 -> DER (the inverse; the tests use it to hand a signature from the contract's vectors to java.security for verification). */
  fun p1363ToDer(sig: ByteArray): ByteArray {
    require(sig.size == SIGNATURE_BYTES) { "a P-256 signature is 64 bytes" }
    val r = derInteger(sig.copyOfRange(0, COORDINATE_BYTES))
    val s = derInteger(sig.copyOfRange(COORDINATE_BYTES, SIGNATURE_BYTES))
    val body = r + s
    return byteArrayOf(0x30) + derLength(body.size) + body
  }

  private fun derLength(n: Int): ByteArray = if (n < 0x80) byteArrayOf(n.toByte()) else byteArrayOf(0x81.toByte(), n.toByte())

  private fun derInteger(unsigned: ByteArray): ByteArray {
    var start = 0
    while (start < unsigned.size - 1 && unsigned[start] == 0.toByte()) start++
    var v = unsigned.copyOfRange(start, unsigned.size)
    if (v[0].toInt() and 0x80 != 0) v = byteArrayOf(0) + v
    return byteArrayOf(0x02) + derLength(v.size) + v
  }

  /** (length, position after the length bytes); short form and the one-byte long form (0x81) are all a P-256 signature needs. */
  private fun readLength(b: ByteArray, at: Int): Pair<Int, Int>? {
    if (at >= b.size) return null
    val first = b[at].toInt() and 0xff
    if (first < 0x80) return first to at + 1
    if (first != 0x81 || at + 1 >= b.size) return null
    val n = b[at + 1].toInt() and 0xff
    if (n < 0x80) return null // DER: the short form must be used when it fits
    return n to at + 2
  }

  /** (the integer's bytes without leading zeros, position after it). Rejects a negative or empty INTEGER. */
  private fun readInteger(b: ByteArray, at: Int): Pair<ByteArray, Int>? {
    if (at >= b.size || b[at] != 0x02.toByte()) return null
    val (len, start) = readLength(b, at + 1) ?: return null
    if (len == 0 || start + len > b.size) return null
    if (b[start].toInt() and 0x80 != 0) return null
    var from = start
    val end = start + len
    while (from < end - 1 && b[from] == 0.toByte()) from++
    return b.copyOfRange(from, end) to end
  }

  private fun place(value: ByteArray, out: ByteArray, offset: Int): Boolean {
    if (value.size > COORDINATE_BYTES) return false
    System.arraycopy(value, 0, out, offset + COORDINATE_BYTES - value.size, value.size)
    return true
  }
}
