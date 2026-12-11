// The KeyStore contract on the in-memory store (test/web/idbKeyStore.test.ts runs it on IndexedDB).
import { describe } from 'vitest'
import { MemoryKeyStore, keyStoreContract } from './memoryKeyStore'

describe('MemoryKeyStore', () => {
  let n = 0
  keyStoreContract(async () => new MemoryKeyStore<{ alias: string }>(), async () => ({ alias: `key-${++n}` }), async (a, b) => a.alias === b.alias)
})
