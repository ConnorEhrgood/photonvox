// src/web/idbKeyStore.ts on fake-indexeddb: the KeyStore contract with real CryptoKeyPairs, kept by structured clone so the private key stays
// non-extractable and still signs after a reload; the database and store names of docs/A1-PLAN.md §7.1; and failures to open.
import { IDBFactory } from 'fake-indexeddb'
import { describe, expect, it } from 'vitest'
import { slotOf } from '../../src/core/device/keys'
import { DB_NAME, DB_VERSION, IdbKeyStore, STORE } from '../../src/web/idbKeyStore'
import { webCryptoKeys } from '../../src/web/webcrypto'
import { keyStoreContract } from '../memoryKeyStore'

const subtle = globalThis.crypto.subtle
const SLOT = slotOf('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-ada')

async function sameKeys(a: CryptoKeyPair, b: CryptoKeyPair): Promise<boolean> {
  const [x, y] = await Promise.all([subtle.exportKey('spki', a.publicKey), subtle.exportKey('spki', b.publicKey)])
  const [p, q] = [new Uint8Array(x), new Uint8Array(y)]
  return p.length === q.length && p.every((v, i) => v === q[i])
}

describe('IdbKeyStore', () => {
  keyStoreContract(async () => new IdbKeyStore(new IDBFactory()), () => webCryptoKeys().generate(), sameKeys)

  it('keeps the key pair across a reload: still non-extractable, still signing for the same public key', async () => {
    const factory = new IDBFactory()
    const keys = await webCryptoKeys().generate()
    const first = new IdbKeyStore(factory)
    await first.put(SLOT, { device_id: '6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36', gateway_url: 'wss://10.10.0.60:8443/v1/device', keys, created_at: '2026-12-15T14:03:11.402Z' })
    await first.close()
    await first.close()
    const again = await new IdbKeyStore(factory).get(SLOT)
    const kept = again?.keys as CryptoKeyPair
    expect(kept.privateKey).toBeInstanceOf(CryptoKey)
    expect(kept.privateKey.extractable).toBe(false)
    expect(await sameKeys(kept, keys)).toBe(true)
    const signer = await webCryptoKeys().signer(kept)
    expect(await signer.sign(new Uint8Array([1, 2, 3]))).toHaveLength(64)
  })

  it(`uses database ${DB_NAME}, store ${STORE}`, async () => {
    const factory = new IDBFactory()
    await new IdbKeyStore(factory).put(SLOT, { device_id: 'd', gateway_url: 'u', keys: await webCryptoKeys().generate(), created_at: 't' })
    const db = await new Promise<IDBDatabase>((resolve) => {
      const r = factory.open(DB_NAME, DB_VERSION)
      r.onsuccess = () => resolve(r.result)
    })
    expect([...db.objectStoreNames]).toEqual([STORE])
    db.close()
  })

  it("closes for another tab's upgrade, and then fails every request: this tab needs a reload (it cannot open a newer version)", async () => {
    const factory = new IDBFactory()
    const store = new IdbKeyStore(factory)
    await store.put(SLOT, { device_id: 'd', gateway_url: 'u', keys: await webCryptoKeys().generate(), created_at: 't' })
    await new Promise<void>((resolve, reject) => {
      const r = factory.open(DB_NAME, DB_VERSION + 1)
      r.onsuccess = () => { r.result.close(); resolve() }
      r.onerror = () => reject(r.error)
    })
    const e = await store.get(SLOT).catch((x: unknown) => x)
    expect([e instanceof Error, (e as Error).name]).toEqual([true, 'VersionError'])
  })

  it('a database that will not open fails the request, and the next request tries again', async () => {
    let fail = true
    const real = new IDBFactory()
    const flaky = {
      open: (name: string, version?: number) => {
        if (!fail) return real.open(name, version)
        const r = { error: new DOMException('blocked', 'UnknownError') } as unknown as IDBOpenDBRequest
        void Promise.resolve().then(() => r.onerror?.(new Event('error')))
        return r
      },
    } as unknown as IDBFactory
    const store = new IdbKeyStore(flaky)
    await expect(store.get(SLOT)).rejects.toThrow('blocked')
    fail = false
    expect(await store.get(SLOT)).toBeUndefined()
  })

  it('a request that fails, or a transaction that aborts, rejects with its error', async () => {
    // A minimal IndexedDB whose requests fail the way a full disk does (fake-indexeddb has no quota).
    const failing = (how: 'error' | 'abort'): IDBFactory => ({
      open: () => {
        const r = {} as { result: unknown; onsuccess?: () => void }
        void Promise.resolve().then(() => {
          r.result = {
            objectStoreNames: { contains: () => true },
            transaction: () => {
              const tx = { error: new DOMException('full', 'QuotaExceededError') } as { error: DOMException; onerror?: () => void; onabort?: () => void }
              const request = () => {
                const q = { error: tx.error } as { error: DOMException; onerror?: () => void }
                void Promise.resolve().then(() => {
                  if (how === 'error') { q.onerror?.(); tx.onerror?.() } else tx.onabort?.()
                })
                return q
              }
              return Object.assign(tx, { objectStore: () => ({ get: request, put: request, delete: request }) })
            },
          }
          r.onsuccess?.()
        })
        return r
      },
    }) as unknown as IDBFactory
    await expect(new IdbKeyStore(failing('error')).remove(SLOT)).rejects.toThrow('full')
    await expect(new IdbKeyStore(failing('abort')).get(SLOT)).rejects.toThrow('full')
  })

  it('a write that fails rejects', async () => {
    const store = new IdbKeyStore(new IDBFactory())
    // A function cannot be cloned into IndexedDB.
    await expect(store.put(SLOT, { device_id: 'd', gateway_url: 'u', keys: (() => 1) as unknown as CryptoKeyPair, created_at: 't' })).rejects.toThrow()
  })
})
