// A device's key and where it is kept (docs/A1-PLAN.md §7.1, D9), as interfaces each platform fills: the browser with WebCrypto and
// IndexedDB (src/web/webcrypto.ts, src/web/idbKeyStore.ts), A3 with the Secure Enclave and the Android Keystore. The private key never
// leaves the platform's key store: the core sees only its public half (SPKI DER) and signatures (P1363, 64 bytes).

/** Signs for one device key, ECDSA P-256 over SHA-256. */
export interface Signer {
  /** The public key as SPKI DER: 91 bytes, the uncompressed P-256 point (isP256Spki in sign.ts). */
  publicKeySpki(): Uint8Array
  /** An IEEE P1363 signature (r‖s, 64 bytes) over `bytes`. sign.ts refuses any other length. */
  sign(bytes: Uint8Array): Promise<Uint8Array>
}

/** Makes keys of the platform's kind `K` (a CryptoKeyPair in the browser; a key alias in A3) and signers for them. */
export interface KeyMaker<K> {
  /** A new P-256 key pair whose private half cannot be exported. */
  generate(): Promise<K>
  signer(keys: K): Promise<Signer>
}

/** One enrolled device, as kept on the device (§7.1: `{device_id, gateway_url, keys, created_at}`). Nothing else about calls is kept. */
export interface DeviceRecord<K> {
  device_id: string
  /** The gateway URL vox-api gave at enrollment; the connect signature binds its host (D9), never the host a hello names. */
  gateway_url: string
  keys: K
  /** RFC 3339, UTC. */
  created_at: string
}

/** Where a platform keeps its devices, one per (organization, phone user). */
export interface KeyStore<K> {
  get(slot: string): Promise<DeviceRecord<K> | undefined>
  put(slot: string, record: DeviceRecord<K>): Promise<void>
  /** The wipe: after it, nothing on this device can connect as the device again. */
  remove(slot: string): Promise<void>
}

/** The slot a device is kept under: `<tenant_id>:<user_key>` (§7.1). */
export const slotOf = (tenantId: string, userKey: string): string => `${tenantId}:${userKey}`
