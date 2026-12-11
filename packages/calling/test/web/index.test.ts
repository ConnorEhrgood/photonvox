import { describe, expect, it } from 'vitest'
import { VERSION as coreVersion } from '../../src/core/index'
import { VERSION } from '../../src/web/index'

describe('@photonvox/calling/web', () => {
  it('re-exports the core version', () => {
    expect(VERSION).toBe(coreVersion)
  })
})
