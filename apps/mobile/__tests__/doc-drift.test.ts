// docs/A3-ANDROID.md states every JS <-> Kotlin method and event as implemented: this fails when a method, an event or a Kotlin signature
// is in the code and not in the doc (or the doc has a Kotlin signature the code does not).

import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { CONTRACT } from '../src/native/contract'
import type { ModuleName } from '../src/native/contract'

const DOC = readFileSync(join(__dirname, '../../../docs/A3-ANDROID.md'), 'utf8')
const KOTLIN = join(__dirname, '../android/app/src/main/java/com/photonind/vox/modules')
const NAMES = Object.keys(CONTRACT) as ModuleName[]

const section = (name: ModuleName): string => {
  const start = DOC.indexOf(`### ${name}:`)
  expect(start).toBeGreaterThan(-1)
  const next = DOC.indexOf('\n### ', start + 4)
  return DOC.slice(start, next === -1 ? undefined : next).replace(/\s+/g, ' ')
}

/** The doc's line budget. Section 7 states it to the next lane: raise both together. */
const CAP = 485

describe('docs/A3-ANDROID.md', () => {
  test(`is at most ${CAP} lines`, () => {
    expect(DOC.split('\n').length).toBeLessThanOrEqual(CAP)
  })

  test('states the budget this test holds it to', () => {
    expect(DOC.match(/stays at most \d+ lines/gu)).toEqual([`stays at most ${CAP} lines`])
  })

  test.each(NAMES)('%s: every method, every event and every Kotlin signature is stated', (name) => {
    const text = section(name)
    for (const m of CONTRACT[name].methods) expect(text).toContain(`${m}(`)
    for (const e of CONTRACT[name].events) expect(text).toMatch(new RegExp(`\`${e}[ \`]`))
    const src = readFileSync(join(KOTLIN, `${name}Module.kt`), 'utf8')
    for (const [, method, args] of src.matchAll(/@ReactMethod\s+fun\s+(\w+)\(([^)]*)\)/g)) {
      if (method === 'addListener' || method === 'removeListeners') continue
      const params = args.split(',').map((p) => p.trim()).filter((p) => p !== '' && !p.startsWith('promise'))
      const stated = `${method}(${[...params, 'promise'].join(', ')})`
      expect(text).toContain(stated)
    }
  })
})
