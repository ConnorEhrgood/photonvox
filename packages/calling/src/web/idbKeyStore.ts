// The browser's KeyStore (docs/A1-PLAN.md §7.1): IndexedDB database `photonvox-calling`, store `devices`, keyed `<tenant_id>:<user_key>`,
// holding `{device_id, gateway_url, keys, created_at}`. The CryptoKeyPair is kept by structured clone, so the non-extractable private key
// stays non-extractable and never exists as bytes. Nothing else about calls is kept in the browser.

import type { DeviceRecord, KeyStore } from '../core/device/keys'

export const DB_NAME = 'photonvox-calling'
export const STORE = 'devices'
export const DB_VERSION = 1

const done = <T>(r: IDBRequest<T>): Promise<T> =>
  new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result)
    r.onerror = () => reject(r.error)
  })

export class IdbKeyStore implements KeyStore<CryptoKeyPair> {
  private readonly factory: IDBFactory
  private opened: Promise<IDBDatabase> | undefined

  /** `factory` is the page's indexedDB unless a test gives another (fake-indexeddb). */
  constructor(factory: IDBFactory = globalThis.indexedDB) {
    this.factory = factory
  }

  async get(slot: string): Promise<DeviceRecord<CryptoKeyPair> | undefined> {
    return (await this.request('readonly', (s) => s.get(slot))) as DeviceRecord<CryptoKeyPair> | undefined
  }

  async put(slot: string, record: DeviceRecord<CryptoKeyPair>): Promise<void> {
    await this.request('readwrite', (s) => s.put(record, slot))
  }

  async remove(slot: string): Promise<void> {
    await this.request('readwrite', (s) => s.delete(slot))
  }

  /** Closes the database (another tab's upgrade, or a test, may need it closed). */
  async close(): Promise<void> {
    const db = this.opened
    this.opened = undefined
    if (db !== undefined) (await db).close()
  }

  private db(): Promise<IDBDatabase> {
    this.opened ??= new Promise<IDBDatabase>((resolve, reject) => {
      const r = this.factory.open(DB_NAME, DB_VERSION)
      r.onupgradeneeded = () => {
        if (!r.result.objectStoreNames.contains(STORE)) r.result.createObjectStore(STORE)
      }
      r.onsuccess = () => {
        const db = r.result
        // Another tab (a newer build) upgrades the database: close so it can. This tab cannot open the newer version (VersionError), so
        // every later request fails until the page reloads; the app should then offer a reload.
        db.onversionchange = () => {
          db.close()
          this.opened = undefined
        }
        resolve(db)
      }
      r.onerror = () => {
        this.opened = undefined
        reject(r.error)
      }
    })
    return this.opened
  }

  /** One request in its own transaction: its result once the transaction has committed (a write is durable then), or the first error. */
  private async request<T>(mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
    const tx = (await this.db()).transaction(STORE, mode)
    const committed = new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error)
    })
    // Both are awaited together, so a failed request and its aborted transaction never leave a rejection unheard.
    const [result] = await Promise.all([done(f(tx.objectStore(STORE))), committed])
    return result
  }
}
