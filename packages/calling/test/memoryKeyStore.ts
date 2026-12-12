// A KeyStore in memory (docs/A1-PLAN.md §11.1 test fakes), and the contract every KeyStore keeps, run against this one
// (test/keyStore.test.ts) and against IndexedDB (test/web/idbKeyStore.test.ts).
import { expect, it } from 'vitest'
import type { DeviceRecord, KeyStore } from '../src/core/device/keys'
import { slotOf } from '../src/core/device/keys'

export class MemoryKeyStore<K> implements KeyStore<K> {
  private readonly records = new Map<string, DeviceRecord<K>>()

  async get(slot: string): Promise<DeviceRecord<K> | undefined> {
    return this.records.get(slot)
  }

  async put(slot: string, record: DeviceRecord<K>): Promise<void> {
    this.records.set(slot, record)
  }

  async remove(slot: string): Promise<void> {
    this.records.delete(slot)
  }
}

/** The KeyStore contract: a device per slot, kept until removed, and removed for good (the wipe). */
export function keyStoreContract<K>(make: () => Promise<KeyStore<K>>, keys: () => Promise<K>, same: (a: K, b: K) => Promise<boolean>): void {
  const record = async (n: number): Promise<DeviceRecord<K>> => ({
    device_id: `6a9e2f14-3b7c-4d18-a5e0-00000000000${n}`, gateway_url: 'wss://10.10.0.60:8443/v1/device', keys: await keys(), created_at: '2026-12-15T14:03:11.402Z',
  })
  const ada = slotOf('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-ada')
  const bea = slotOf('0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40', 'u-bea')

  it('keeps one device per slot until it is removed', async () => {
    const store = await make()
    expect(await store.get(ada)).toBeUndefined()
    const a = await record(1)
    const b = await record(2)
    await store.put(ada, a)
    await store.put(bea, b)
    const got = await store.get(ada)
    expect({ ...got, keys: undefined }).toEqual({ ...a, keys: undefined })
    expect(await same((got as DeviceRecord<K>).keys, a.keys)).toBe(true)
    await store.remove(ada)
    expect(await store.get(ada)).toBeUndefined()
    expect((await store.get(bea))?.device_id).toBe(b.device_id)
    await store.remove(ada)
  })

  it('replaces a slot on a new enrollment', async () => {
    const store = await make()
    await store.put(ada, await record(1))
    await store.put(ada, await record(2))
    expect((await store.get(ada))?.device_id).toBe('6a9e2f14-3b7c-4d18-a5e0-000000000002')
  })
}
