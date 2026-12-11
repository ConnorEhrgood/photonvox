// @vitest-environment node
import { resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import config, { devServerAllow } from '../../vite.config'

// The dev server listens on the LAN (host: true). What it may serve under /@fs/ is web/ and @photonvox/calling's source, never the repo
// root above web/, which holds api/, engine/ and env files.
const web = fileURLToPath(new URL('../..', import.meta.url)).replace(/[\\/]$/, '')
const calling = resolve(web, '../packages/calling/src')
const inside = (dir: string, parent: string) => dir === parent || dir.startsWith(parent + sep)

describe('the dev server', () => {
  it('uses the allow list', () => {
    expect(config.server?.fs?.allow).toBe(devServerAllow)
  })

  it('may serve web/ and the package source', () => {
    const dirs = devServerAllow.map((d) => resolve(web, d))
    expect(dirs).toContain(web)
    expect(dirs).toContain(calling)
  })

  it('may serve nothing else', () => {
    for (const d of devServerAllow.map((d) => resolve(web, d))) {
      expect(inside(d, web) || inside(d, calling), `${d} is outside web/ and packages/calling/src`).toBe(true)
    }
  })
})
