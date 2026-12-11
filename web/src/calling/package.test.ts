import { describe, expect, it } from 'vitest'
import { VERSION } from '@photonvox/calling'
import { VERSION as webVersion } from '@photonvox/calling/web'

// The web app reads @photonvox/calling from source through aliases (vite.config.ts, vitest.config.ts, tsconfig.app.json `paths`).
describe('@photonvox/calling', () => {
  it('resolves the core and the browser entry points', () => {
    expect(VERSION).toMatch(/^\d+\.\d+\.\d+$/)
    expect(webVersion).toBe(VERSION)
  })
})
