// Settings, "Open-source notices": the list is generated from what the app ships (scripts/make-notices.mjs), never typed; a shipped
// component without a license found is listed loudly, never dropped; the page opens from Settings, lists every component of the data file,
// opens one license, and goes back with its button and with the system back button.

import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import React from 'react'
import { BackHandler, FlatList, Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { NOTICES, noticeText, paragraphs } from '../src/notices'
import { NOTICES_TEXT } from '../src/ui/text'
import { harness } from './helpers/harness'
import type { Harness } from './helpers/harness'

const ROOT = join(__dirname, '..')
const SCRIPT = join(ROOT, 'scripts/make-notices.mjs')
const DATA = JSON.parse(readFileSync(join(ROOT, 'src/notices/notices.json'), 'utf8')) as { components: typeof NOTICES; texts: Record<string, string> }
const ANDROID = JSON.parse(readFileSync(join(ROOT, 'notices/android.json'), 'utf8')) as { apkLibs: string[]; artifacts: { id: string }[]; projects: { npm: string }[] }
const run = (...args: string[]) => spawnSync(process.execPath, [SCRIPT, ...args], { cwd: ROOT, encoding: 'utf8', timeout: 170_000 })
/** Runs a few lines against the script's own functions (it is an ES module; Jest here is not). */
const withScript = (body: string) =>
  spawnSync(process.execPath, ['--input-type=module', '-e', `import * as m from ${JSON.stringify(pathToFileURL(SCRIPT).href)}\n${body}`], { cwd: ROOT, encoding: 'utf8', timeout: 60_000 })

describe('the notices data is what the app ships', () => {
  test('--check: the committed file is what the script writes (Metro bundles the app as the release build does)', () => {
    const r = run('--check')
    expect(r.stderr).not.toMatch(/NO LICENSE FOUND|out of step/u)
    expect(r.stdout).toContain('in step with what the app ships')
    expect(r.status).toBe(0)
  }, 180_000)

  test('--check fails when the file says something the script would not write', () => {
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      const copy = join(dir, 'notices.json')
      const text = readFileSync(join(ROOT, 'src/notices/notices.json'), 'utf8')
      writeFileSync(copy, text.replace('"name":"react","version":"19.3.0","license":"MIT"', '"name":"react","version":"19.3.0","license":"Apache-2.0"'))
      expect(readFileSync(copy, 'utf8')).not.toBe(text)
      const r = run('--check', '--out', copy)
      expect(r.status).toBe(1)
      expect(r.stderr).toContain('out of step')
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  }, 180_000)

  test('nothing in the list is without a license, every text it names is there, and it is sorted, with no dates and no local paths', () => {
    const raw = readFileSync(join(ROOT, 'src/notices/notices.json'), 'utf8') + readFileSync(join(ROOT, 'notices/android.json'), 'utf8')
    expect(raw).not.toMatch(/\/home\/|\/Users\/|\/tmp\/|[A-Z]:\\\\|\b20\d\d-\d\d-\d\dT/u)
    expect(DATA.components.filter((c) => c.license === 'NOT FOUND' || c.from === 'NOT FOUND' || c.texts.length === 0)).toEqual([])
    for (const c of DATA.components) for (const k of c.texts) expect(DATA.texts[k]).toEqual(expect.stringMatching(/\S/u))
    expect(Object.keys(DATA.texts).sort()).toEqual(Object.keys(DATA.texts)) // sorted, and none unused:
    expect(new Set(DATA.components.flatMap((c) => c.texts))).toEqual(new Set(Object.keys(DATA.texts)))
    const names = DATA.components.map((c) => c.name.toLowerCase())
    expect([...names].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))).toEqual(names)
    expect(NOTICES).toEqual(DATA.components) // the page reads this file and nothing else
  })

  test('the app\'s own dependencies, its Android modules and every native library of the APK are in the list', () => {
    const pkg = JSON.parse(readFileSync(join(ROOT, 'package.json'), 'utf8')) as { dependencies: Record<string, string> }
    const listed = new Set(DATA.components.map((c) => c.name))
    for (const name of Object.keys(pkg.dependencies)) expect(listed).toContain(name)
    for (const p of ANDROID.projects) expect(listed).toContain(p.npm)
    for (const a of ANDROID.artifacts) expect(listed).toContain(a.id)
    const libs = new Set(DATA.components.flatMap((c) => c.libs ?? []))
    expect(ANDROID.apkLibs.length).toBeGreaterThan(5)
    for (const lib of ANDROID.apkLibs) expect(libs).toContain(lib)
    // The icons the app draws, and the WebRTC library calls run on.
    expect(DATA.components.find((c) => c.name === '@mdi/js')).toMatchObject({ kind: 'icons', license: 'Apache-2.0' })
    expect(DATA.components.find((c) => c.name === 'org.jitsi:webrtc')?.libs).toContain('libjingle_peerconnection_so.so')
  })

  test('the standard texts are the real ones: the MIT words are what MIT packages ship, Apache-2.0 is the full text', () => {
    const words = (s: string) => s.replace(/\s+/gu, ' ').trim()
    const mit = words(readFileSync(join(ROOT, 'notices/licenses/MIT.txt'), 'utf8')).replace(/^MIT License /u, '')
    for (const p of ['react-native', 'react', 'scheduler']) expect(words(readFileSync(join(ROOT, 'node_modules', p, 'LICENSE'), 'utf8'))).toContain(mit)
    const apache = readFileSync(join(ROOT, 'notices/licenses/Apache-2.0.txt'), 'utf8')
    expect(apache).toMatch(/^\s*Apache License\s+Version 2\.0, January 2004/u)
    expect(apache).toContain('END OF TERMS AND CONDITIONS')
  })

  test('a shipped component without a license found is listed loudly as NOT FOUND, never dropped, and the script exits 1', () => {
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      const pkg = (name: string, json: object, license?: string) => {
        mkdirSync(join(dir, 'node_modules', name), { recursive: true })
        writeFileSync(join(dir, 'node_modules', name, 'package.json'), JSON.stringify({ name, version: '1.0.0', ...json }))
        writeFileSync(join(dir, 'node_modules', name, 'index.js'), '')
        if (license !== undefined) writeFileSync(join(dir, 'node_modules', name, 'LICENSE'), license)
      }
      pkg('no-license', {})
      pkg('id-only', { license: 'MIT' })
      pkg('id-unknown', { license: 'LicenseRef-Custom' })
      pkg('file-only', {}, 'Some words of its own')
      const sources = ['no-license', 'id-only', 'id-unknown', 'file-only'].map((n) => join(dir, 'node_modules', n, 'index.js'))
      const android = { projects: [], built: [], apkLibs: ['libmystery.so'], artifacts: [{ id: 'example.group:no-pom-license', version: '1', pom: [], pomFrom: '', files: [], libs: [] }] }
      const r = withScript(`const list = m.build(${JSON.stringify(sources)}, ${JSON.stringify(android)})
process.stdout.write(JSON.stringify({ list, text: m.render(list) }) + '\\n')
process.exitCode = m.report(list, [], { check: true, refresh: false })`)
      expect(r.status).toBe(1)
      expect(r.stderr).toContain('NO LICENSE FOUND for 5 shipped component(s)')
      const { list, text } = JSON.parse(r.stdout.split('\n')[0] ?? '') as { list: { components: { name: string; license: string; from: string }[]; problems: string[] }; text: string }
      const by = Object.fromEntries(list.components.map((c) => [c.name, c]))
      expect(by['no-license']).toMatchObject({ license: 'NOT FOUND' })
      expect(by['id-only']).toMatchObject({ license: 'MIT', from: 'standard text' }) // found: the standard text, said so
      expect(by['id-unknown']).toMatchObject({ license: 'LicenseRef-Custom', from: 'NOT FOUND' }) // an id, but no text anywhere
      expect(by['file-only']).toMatchObject({ license: 'NOT FOUND', from: 'LICENSE' }) // a text, but no id
      expect(by['example.group:no-pom-license']).toMatchObject({ license: 'NOT FOUND' })
      expect(by['libmystery.so']).toMatchObject({ license: 'NOT FOUND' })
      expect(list.problems).toHaveLength(5)
      expect(text).toContain('"license":"NOT FOUND"') // in the written list, not dropped
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  }, 60_000)

  test('a POM license the script cannot map keeps the POM\'s own name and words', () => {
    const r = withScript(`const [c, texts] = m.mavenComponent({ id: 'g:a', version: '1', pom: [{ name: 'BSD License', url: 'https://example.invalid/LICENSE' }], pomFrom: '', files: [], libs: [] }, m.standardTexts())
process.stdout.write(JSON.stringify({ c, texts }))`)
    expect(r.status).toBe(0)
    const { c, texts } = JSON.parse(r.stdout) as { c: { license: string; texts: string[] }; texts: Record<string, string> }
    expect(c.license).toBe('BSD License')
    expect(Object.values(texts)).toEqual(['BSD License\nhttps://example.invalid/LICENSE'])
  })
})

// ---- the page --------------------------------------------------------------------------------------------------------------------------------
async function onSettings(): Promise<Harness> {
  const h = await harness()
  render(
    <HubProvider hub={h.hub}>
      <AppShell bundle={h.b} />
    </HubProvider>,
  )
  await act(async () => h.settle())
  await press(h, 'Settings')
  return h
}
const press = async (h: Harness, name: string): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await act(async () => h.settle())
}
let backHandlers: Array<() => boolean | null | undefined> = []

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
  backHandlers = []
  jest.spyOn(BackHandler, 'addEventListener').mockImplementation((_name, handler) => {
    const f = handler as () => boolean | null | undefined
    backHandlers.push(f)
    return { remove: () => void (backHandlers = backHandlers.filter((x) => x !== f)) }
  })
})
afterEach(() => jest.restoreAllMocks())

/** What the phone's back button does: the newest listener first, as React Native calls them. */
const systemBack = async (h: Harness): Promise<boolean> => {
  let handled = false
  await act(async () => {
    for (const f of [...backHandlers].reverse()) if (f() === true) {
      handled = true
      break
    }
    await h.settle()
  })
  return handled
}

describe('Settings, "Open-source notices"', () => {
  test('the last thing in Settings opens the page; its words are exactly the fixed ones (NOTICES_TEXT)', async () => {
    const h = await onSettings()
    const buttons = screen.getAllByRole('button').map((b) => b.props.accessibilityLabel as string)
    expect(buttons.filter((b) => !['Dialer', 'Recents', 'People', 'Settings'].includes(b)).at(-1)).toBe('Open-source notices')
    expect(NOTICES_TEXT).toEqual({ heading: 'Open-source notices', intro: 'This app includes open-source software. Each component is listed with its license.', back: 'Back' })
    await press(h, 'Open-source notices')
    expect(screen.getByRole('header', { name: 'Open-source notices' })).toBeTruthy()
    expect(screen.getByText('This app includes open-source software. Each component is listed with its license.')).toBeTruthy()
    expect(screen.queryByText('Stay connected')).toBeNull() // in place of Settings
    expect(screen.getByTestId('brand-bar')).toBeTruthy() // the brand row stays, as on every tab
  })

  test('the page lists the components of the data file, each with its version and license, and a name a screen reader says', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    const list = screen.UNSAFE_getByType(FlatList)
    expect(list.props.data).toBe(NOTICES)
    expect(NOTICES.length).toBeGreaterThan(50)
    // A virtualized list: the first ones are drawn, the rest as the person scrolls.
    for (const n of NOTICES.slice(0, 8)) {
      expect(screen.getByRole('button', { name: `${n.name}, ${n.version}, ${n.license}` })).toBeTruthy()
      expect(screen.getAllByText(n.name).length).toBeGreaterThan(0)
    }
    expect(screen.queryAllByRole('button').length).toBeLessThan(NOTICES.length)
  })

  test('a component opens its license text; Back and the system back button go to the list, then to Settings', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    const apache = NOTICES.find((n) => n.license === 'Apache-2.0' && NOTICES.indexOf(n) < 8)
    if (apache === undefined) throw new Error('no Apache-2.0 component among the first rows')
    await press(h, `${apache.name}, ${apache.version}, ${apache.license}`)
    expect(screen.getByRole('header', { name: apache.name })).toBeTruthy()
    expect(screen.getByText(`${apache.version} · Apache-2.0`)).toBeTruthy()
    const parts = paragraphs(noticeText(apache))
    expect(parts.length).toBeGreaterThan(20)
    expect(screen.getByText(parts[0] ?? '')).toBeTruthy()
    expect(screen.getByTestId('notice-text').props.data).toEqual(parts) // a long text is a virtualized list of paragraphs
    expect(screen.queryByText(NOTICES_TEXT.intro)).toBeNull()
    // The button
    await press(h, 'Back')
    expect(screen.getByText(NOTICES_TEXT.intro)).toBeTruthy()
    // The system back button: from a license to the list, then to Settings, then it is no longer the page's.
    await press(h, `${apache.name}, ${apache.version}, ${apache.license}`)
    expect(await systemBack(h)).toBe(true)
    expect(screen.getByText(NOTICES_TEXT.intro)).toBeTruthy()
    expect(await systemBack(h)).toBe(true)
    expect(screen.getByText('Stay connected')).toBeTruthy()
    expect(backHandlers).toEqual([])
  })

  test('the list\'s own Back goes to Settings', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    await press(h, 'Back')
    expect(screen.getByText('Stay connected')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Open-source notices' })).toBeTruthy()
  })

  test('a call coming in takes over from the page, as from any tab', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    await act(async () => h.ring('11111111-2222-4333-8444-555555555555'))
    expect(screen.getByRole('button', { name: 'Answer' })).toBeTruthy()
    expect(screen.queryByText(NOTICES_TEXT.intro)).toBeNull()
    expect(backHandlers).toEqual([])
  })
})
