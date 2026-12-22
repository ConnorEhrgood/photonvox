import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

// The contracts (contract/calling/v1, contract/gateway/v1) reach the tests through `provide` (test/contract.ts injects them): the tests are
// type-checked without Node's types (tsconfig.core.json, tsconfig.web.json), so they cannot list a folder themselves. This file runs in Node.
const CONTRACT = fileURLToPath(new URL('../../contract/', import.meta.url))
// vox-api's document model and validation, as text: test/route.test.ts reads which extensions vox-api accepts from them, so that route()
// never turns one into an emergency call (docs/A1-PLAN.md §11.6).
const API_DOCUMENT = fileURLToPath(new URL('../../api/app/document/', import.meta.url))

function folder(rel: string) {
  const dir = join(CONTRACT, rel)
  const read = (p: string): unknown => JSON.parse(readFileSync(join(dir, p), 'utf8'))
  const json = (sub: string) => readdirSync(join(dir, sub)).filter((f) => f.endsWith('.json')).sort()
  return {
    schemas: Object.fromEntries(json('.').filter((f) => f.endsWith('.schema.json')).map((f) => [f, read(f)])),
    samples: json('samples').map((f) => ({ name: f.slice(0, -'.json'.length), data: read(join('samples', f)) })),
    invalid: json('invalid').map((f) => ({ name: f.slice(0, -'.json'.length), data: read(join('invalid', f)) })),
    semantic: existsSync(join(dir, 'semantic'))
      ? json('semantic').map((f) => ({ name: f.slice(0, -'.json'.length), data: read(join('semantic', f)) }))
      : [],
    vectors: read('vectors.json'),
  }
}

// Node, not jsdom: the core never touches the DOM, and the browser adapters get explicit fakes (fake-indexeddb, Node's WebCrypto).
export default defineConfig({
  test: {
    environment: 'node',
    include: ['test/**/*.test.ts'],
    // Starts vox-gateway-testbed for test/web/e2e.gateway.test.ts when it is built (P6); the test is skipped, saying why, otherwise.
    globalSetup: ['./vitest.testbed.ts'],
    provide: {
      contract: { calling: folder('calling/v1'), gateway: folder('gateway/v1') },
      api: { model: readFileSync(join(API_DOCUMENT, 'model.py'), 'utf8'), validate: readFileSync(join(API_DOCUMENT, 'validate.py'), 'utf8') },
    },
    // Coverage is a ratchet: raise these, never lower them to pass a change. The CRITICAL modules (docs/A1-PLAN.md P7) are held to 100%
    // each: the emergency route, the call machine, the protocol guard and device signing. Presence (P11) is held there too.
    coverage: {
      provider: 'v8',
      include: ['src/**'],
      thresholds: {
        lines: 95, functions: 95, branches: 95, statements: 95,
        'src/core/emergency/**': { lines: 100, functions: 100, branches: 100, statements: 100, perFile: true },
        'src/core/call/machine.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
        'src/core/protocol/guard.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
        'src/core/device/sign.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
        'src/core/device/push.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
        'src/core/device/self.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
        'src/core/presence/watch.ts': { lines: 100, functions: 100, branches: 100, statements: 100 },
      },
    },
  },
})
