import { describe, expect, it } from 'vitest'
import pkg from '../../package.json' with { type: 'json' }
import { VERSION } from '../../src/core/index'

describe('VERSION', () => {
  it('is package.json version', () => {
    expect(VERSION).toBe(pkg.version)
  })

  it('is a plain semantic version', () => {
    expect(VERSION).toMatch(/^\d+\.\d+\.\d+$/)
  })
})
