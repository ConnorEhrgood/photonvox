import { defineConfig } from 'vitest/config'

// Node, not jsdom: the core never touches the DOM, and the browser adapters get explicit fakes (fake-indexeddb, Node's WebCrypto).
export default defineConfig({
  test: {
    environment: 'node',
    include: ['test/**/*.test.ts'],
    // Coverage is a ratchet: raise these, never lower them to pass a change. P7 adds 100% per-file thresholds for the CRITICAL modules.
    coverage: {
      provider: 'v8',
      include: ['src/**'],
      thresholds: { lines: 95, functions: 95, branches: 95, statements: 95 },
    },
  },
})
