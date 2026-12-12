import { describe, expect, it } from 'vitest'
import { VERSION } from '@photonvox/calling'
import { VERSION as WEB_VERSION } from '@photonvox/calling/web'

// The web app reads @photonvox/calling from source through aliases (vite.config.ts, vitest.config.ts, tsconfig.app.json `paths`). The
// softphone (hub.ts, deps.ts) imports both entry points, so tsc and the image build resolve both aliases in the app's own program too.
describe('@photonvox/calling', () => {
  it('resolves the core and the browser entry points', () => {
    expect(VERSION).toMatch(/^\d+\.\d+\.\d+$/)
    expect(WEB_VERSION).toBe(VERSION)
  })
})
