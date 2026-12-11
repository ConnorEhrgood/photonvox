import { describe, expect, it } from 'vitest'
import { VERSION } from '@photonvox/calling'
import { CALLING_VERSION, CALLING_WEB_VERSION } from './package'

// The web app reads @photonvox/calling from source through aliases (vite.config.ts, vitest.config.ts, tsconfig.app.json `paths`).
// ./package.ts goes through both aliases, as the app's code will.
describe('@photonvox/calling', () => {
  it('resolves the core and the browser entry points', () => {
    expect(VERSION).toMatch(/^\d+\.\d+\.\d+$/)
    expect(CALLING_VERSION).toBe(VERSION)
    expect(CALLING_WEB_VERSION).toBe(VERSION)
  })
})
