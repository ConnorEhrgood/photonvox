// Settings, "Open-source notices": the list is generated from what the app ships (scripts/make-notices.mjs), never typed; a shipped
// component without a license found is listed loudly, never dropped; the page opens from Settings, lists every component of the data file,
// opens one license, and goes back with its button and with the system back button.

import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { crc32 as zlibCrc32 } from 'node:zlib'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import React from 'react'
import { BackHandler, FlatList, Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { noticeText, noticeTitle, notices, paragraphs } from '../src/notices'
import type { Notice } from '../src/notices'
import { NOTICES_TEXT } from '../src/ui/text'
import { harness } from './helpers/harness'
import type { Harness } from './helpers/harness'

const ROOT = join(__dirname, '..')
const SCRIPT = join(ROOT, 'scripts/make-notices.mjs')
const DATA = JSON.parse(readFileSync(join(ROOT, 'src/notices/notices.json'), 'utf8')) as { components: Notice[]; texts: Record<string, string> }
const ANDROID = JSON.parse(readFileSync(join(ROOT, 'notices/android.json'), 'utf8')) as { apkLibs: string[]; artifacts: { id: string }[]; projects: { npm: string }[]; push: string[] }
const run = (...args: string[]) => spawnSync(process.execPath, [SCRIPT, ...args], { cwd: ROOT, encoding: 'utf8', timeout: 170_000 })
/** Runs a few lines against the script's own functions (it is an ES module; Jest here is not). */
const withScript = (body: string) =>
  spawnSync(process.execPath, ['--input-type=module', '-e', `import * as m from ${JSON.stringify(pathToFileURL(SCRIPT).href)}\n${body}`], { cwd: ROOT, encoding: 'utf8', timeout: 60_000 })

/** What the list names for a person to look at (the review's report names each one), and what is still open. A new one fails a test. */
const LOOK = [
  'com.google.android.gms:play-services-base 18.9.0 (maven)',
  'com.google.android.gms:play-services-basement 18.9.0 (maven)',
  'com.google.android.gms:play-services-cloud-messaging 17.4.0 (maven)',
  'com.google.android.gms:play-services-stats 17.0.2 (maven)',
  'com.google.android.gms:play-services-tasks 18.4.0 (maven)',
  'com.google.firebase:firebase-iid-interop 17.1.0 (maven)',
  'com.google.firebase:firebase-measurement-connector 19.0.0 (maven)',
  'fft (Mark Olesen, mixed-radix FFT) (part of WebRTC)',
  'G.711 A-law/u-law (SpanDSP) (part of WebRTC)',
  'G.722 (SpanDSP, CMU) (part of WebRTC)',
  'Ooura FFT (fft4g, fft_size_128/256) (part of WebRTC)',
  'PFFFT (part of WebRTC)',
  'Public Suffix List (part of OkHttp)',
  'spl_sqrt_floor (Wilco Dijkstra) (part of WebRTC)',
  'com.google.android.gms:play-services-base 18.9.0 (maven)',
  'com.google.android.gms:play-services-basement 18.9.0 (maven)',
  'com.google.android.gms:play-services-cloud-messaging 17.4.0 (maven)',
  'com.google.android.gms:play-services-tasks 18.4.0 (maven)',
  'com.parse.bolts:bolts-tasks 1.4.0 (maven)',
  'com.squareup.okhttp3:okhttp 4.9.2 (maven)',
  'dav1d (AV1 decoder) (part of WebRTC)',
  'libaom (AV1 encoder) 3.15.0-23-gb7926e61f1 (part of WebRTC)',
  'libvpx (VP8/VP9) v1.17.0-57-gd2413e2ca (part of WebRTC)',
  'libyuv (part of WebRTC)',
  'WebRTC M155 (jitsi/webrtc v155.0.1) (part of org.jitsi:webrtc)'
]
const OPEN = ['dtoa (David M. Gay, netlib) as vendored in hermes-v260318099.0.5 (part of Hermes)']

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
    // Nothing without a license, but the open items the manifest names (each one with why; OPEN below pins them).
    const without = DATA.components.filter((c) => c.license === 'NOT FOUND' || c.from === 'NOT FOUND' || c.texts.length === 0)
    expect(without.map((c) => c.name)).toEqual(OPEN.map((o) => o.split(' (part of')[0]?.split(' as vendored')[0]))
    for (const c of without) expect((c as Notice & { open?: string }).open).toEqual(expect.stringMatching(/\S/u))
    for (const c of DATA.components) for (const k of c.texts) expect(DATA.texts[k]).toEqual(expect.stringMatching(/\S/u))
    expect(Object.keys(DATA.texts).sort()).toEqual(Object.keys(DATA.texts)) // sorted, and none unused:
    expect(new Set(DATA.components.flatMap((c) => c.texts))).toEqual(new Set(Object.keys(DATA.texts)))
    const names = DATA.components.map((c) => c.name.toLowerCase())
    expect([...names].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))).toEqual(names)
    expect(notices()).toEqual(DATA.components) // the page reads this file and nothing else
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
      const r = withScript(`const list = m.build(${JSON.stringify(sources)}, ${JSON.stringify(android)}, { m: {}, texts: {}, problems: [] })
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
    const { c, texts } = JSON.parse(r.stdout) as { c: { license: string; texts: string[]; pomOnly?: boolean }; texts: Record<string, string> }
    expect(c.license).toBe('BSD License')
    expect(c.pomOnly).toBe(true)
    expect(Object.values(texts)).toEqual(['BSD License\nhttps://example.invalid/LICENSE'])
    // The name decides, not the address: an Eclipse license with an apache.org address is not Apache-2.0.
    const r2 = withScript(`process.stdout.write(JSON.stringify([m.pomLicenseId({ name: 'Eclipse Public License', url: 'https://www.apache.org/licenses/LICENSE-2.0' }), m.pomLicenseId({ url: 'https://www.apache.org/licenses/LICENSE-2.0.txt' }), m.pomLicenseId({ name: 'The Apache Software\\n   License, Version 2.0' })]))`)
    expect(JSON.parse(r2.stdout)).toEqual([null, 'Apache-2.0', 'Apache-2.0'])
  })

  test('npm packages: third-party notices and "SEE LICENSE IN" files are read; a NOTICE alone keeps the standard text; other licenses are named', () => {
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      const pkg = (name: string, json: object, files: Record<string, string>) => {
        mkdirSync(join(dir, 'node_modules', name), { recursive: true })
        writeFileSync(join(dir, 'node_modules', name, 'package.json'), JSON.stringify({ name, version: '1.0.0', ...json }))
        writeFileSync(join(dir, 'node_modules', name, 'index.js'), '')
        for (const [f, t] of Object.entries(files)) writeFileSync(join(dir, 'node_modules', name, f), t)
      }
      pkg('with-third-party', { license: 'MIT' }, { LICENSE: 'Own words', 'THIRD-PARTY-NOTICES.txt': 'Their words' })
      pkg('see-license', { license: 'SEE LICENSE IN TERMS.md' }, { 'TERMS.md': 'The terms' })
      pkg('notice-only', { license: 'MIT' }, { NOTICE: 'A notice' })
      pkg('unlicensed', { license: 'UNLICENSED' }, { LICENSE: 'All rights reserved' })
      pkg('gpl', { license: 'GPL-3.0-only' }, { LICENSE: 'GNU words' })
      const sources = ['with-third-party', 'see-license', 'notice-only', 'unlicensed', 'gpl'].map((n) => join(dir, 'node_modules', n, 'index.js'))
      const r = withScript(`const list = m.build(${JSON.stringify(sources)}, { projects: [], built: [], apkLibs: [], artifacts: [] }, { m: {}, texts: {}, problems: [] })
process.stdout.write(JSON.stringify(list))`)
      expect(r.status).toBe(0)
      const list = JSON.parse(r.stdout) as { components: { name: string; license: string; from: string; texts: string[] }[]; texts: Record<string, string>; look: string[]; problems: string[] }
      const by = Object.fromEntries(list.components.map((c) => [c.name, c]))
      const text = (n: string) => (by[n]?.texts ?? []).map((k) => list.texts[k]).join('\n\n')
      expect(text('with-third-party')).toBe('Own words\n\nTheir words')
      expect(by['see-license']).toMatchObject({ license: 'SEE LICENSE IN TERMS.md', from: 'TERMS.md' })
      expect(text('see-license')).toBe('The terms')
      expect(by['notice-only']?.from).toBe('standard text + NOTICE')
      expect(text('notice-only')).toMatch(/^MIT License\n\nPermission is hereby granted[\s\S]*\n\nA notice$/u)
      expect(list.problems).toEqual([])
      expect(list.look.map((l) => l.split(' ')[0]).sort()).toEqual(['gpl', 'see-license', 'unlicensed'])
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  }, 60_000)

  test('an independent read of the release bundle finds no npm package the list leaves out', () => {
    // Not the script's own code: Metro run here, its source map read here.
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      const env = { ...process.env }
      delete env.NODE_ENV
      delete env.BABEL_ENV
      const b = join(dir, 'b.js')
      const r = spawnSync(process.execPath, [join(ROOT, 'node_modules/react-native/cli.js'), 'bundle', '--platform', 'android', '--dev', 'false', '--entry-file', 'index.js', '--bundle-output', b, '--sourcemap-output', `${b}.map`, '--max-workers', '2'], { cwd: ROOT, env, encoding: 'utf8', timeout: 170_000 })
      expect(r.status).toBe(0)
      const map = JSON.parse(readFileSync(`${b}.map`, 'utf8')) as { sections?: { map: { sources: string[] } }[]; sources?: string[] }
      const sources = map.sections !== undefined ? map.sections.flatMap((x) => x.map.sources) : (map.sources ?? [])
      const shipped = new Set<string>()
      for (const src of sources) {
        const parts = src.split(/[\\/]/u)
        const at = parts.lastIndexOf('node_modules')
        if (at < 0) continue
        const name = (parts[at + 1] ?? '').startsWith('@') ? `${parts[at + 1]}/${parts[at + 2]}` : (parts[at + 1] ?? '')
        const pkgJson = JSON.parse(readFileSync([...parts.slice(0, at + 1), ...name.split('/'), 'package.json'].join('/'), 'utf8')) as { name: string; version: string }
        shipped.add(`${pkgJson.name}@${pkgJson.version}`)
      }
      expect(shipped.size).toBeGreaterThan(15)
      const listed = new Set(DATA.components.filter((c) => c.kind === 'npm').map((c) => `${c.name}@${c.version}`))
      expect([...shipped].filter((x) => !listed.has(x))).toEqual([])
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  }, 180_000)

  test('the Android list is the release build\'s, with push: what build.gradle adds with google-services.json is in it', () => {
    const gradle = readFileSync(join(ROOT, 'android/app/build.gradle'), 'utf8')
    const block = gradle.slice(gradle.indexOf('if (firebaseConfigured) {', gradle.indexOf('\ndependencies {')))
    const added = [...block.slice(0, block.indexOf('\n    }')).matchAll(/implementation\s+(platform\()?"([^"]+)"/gu)].map((m) => (m[1] === undefined ? m[2] : `${m[2]}@platform`))
    expect(added.length).toBeGreaterThan(0)
    expect(ANDROID.push).toEqual(added)
    expect(readFileSync(join(ROOT, 'scripts/build-release-apk.sh'), 'utf8')).toContain('google-services.json') // the release build has push
    for (const id of ['com.google.firebase:firebase-messaging', 'com.google.android.gms:play-services-basement']) expect(ANDROID.artifacts.map((a) => a.id)).toContain(id)
  })

  test('what the list names for a person to look at, and what is still open, is exactly what was reported (a new one fails here)', () => {
    const r = run('--check')
    const lines = r.stderr.split('\n')
    const look = lines.filter((l) => l.startsWith('---   ')).map((l) => l.slice(6).slice(0, l.slice(6).indexOf(': ')))
    expect(look).toEqual(LOOK)
    const open = lines.filter((l) => l.startsWith('!!!   ') && lines.slice(0, lines.indexOf(l)).some((x) => x.includes('WITHOUT a license text'))).map((l) => l.slice(6).slice(0, l.slice(6).indexOf(': ')))
    expect(open).toEqual(OPEN)
  }, 180_000)
})

// ---- the code inside what ships (notices/upstream/manifest.json) -------------------------------------------------------------------------
describe('the code-inside manifest', () => {
  const MANIFEST = JSON.parse(readFileSync(join(ROOT, 'notices/upstream/manifest.json'), 'utf8')) as {
    hosts: Record<string, string>
    libs: Record<string, string>
    embedded: { name: string; partOf: string; host: string; files: string[]; open?: string }[]
    sources: Record<string, { url: string; ref: string; sha256: string; fetched: string }>
  }
  test('every native library of the APK is accounted for, each text is the file fetched (its sha256), and each source says where from', () => {
    expect(Object.keys(MANIFEST.libs).sort()).toEqual([...ANDROID.apkLibs].sort())
    for (const host of Object.values(MANIFEST.libs)) expect(MANIFEST.hosts[host]).toEqual(expect.any(String))
    for (const [path, src] of Object.entries(MANIFEST.sources)) {
      expect(createHash('sha256').update(readFileSync(join(ROOT, 'notices/upstream', path))).digest('hex')).toBe(src.sha256)
      expect(src.url).toMatch(/^(?:https:\/\/|local: )/u)
      expect(src.ref).not.toBe('')
      expect(src.fetched).toMatch(/^\d{4}-\d\d-\d\d$/u)
    }
    for (const e of MANIFEST.embedded) for (const f of e.files) expect(f.startsWith('npm:') || MANIFEST.sources[f] !== undefined).toBe(true)
    // The parts are on the list, named with what holds them.
    const names = new Set(DATA.components.filter((c) => c.partOf !== undefined).map((c) => `${c.name}|${c.partOf}`))
    for (const e of MANIFEST.embedded) expect(names).toContain(`${e.name}|${e.partOf}`)
    expect([...names]).toEqual(expect.arrayContaining(['Opus|WebRTC', 'BoringSSL (incl. fiat-crypto)|WebRTC', 'folly|React Native', 'libjpeg-turbo|Fresco']))
  })

  /** The script's build() over the real bundle sources and android.json, with a manifest changed by \`change\`. */
  const drift = (change: string) =>
    withScript(`const manifest = m.readManifest()
${change}
const list = m.build(m.bundleSources(), JSON.parse((await import('node:fs')).readFileSync(m.ANDROID_JSON, 'utf8')), manifest)
process.stdout.write(JSON.stringify({ drift: list.drift, problems: list.problems }))`)

  test('drift is a problem: a library nobody looked into, a moved version, a text that is not the one fetched, an unnamed copied file', () => {
    const cases: [string, string][] = [
      ['delete manifest.m.libs["libjsi.so"]', 'the APK has libjsi.so, which notices/upstream/manifest.json does not account for'],
      ['manifest.m.hosts["maven:org.jitsi:webrtc"] = "154.0.0"', 'maven:org.jitsi:webrtc is now 155.0.1; notices/upstream/manifest.json was made for 154.0.0'],
      ['manifest.m.libs["libgone.so"] = "npm:react-native"', 'accounts for libgone.so, which the APK no longer has'],
      ['manifest.m.js = manifest.m.js.filter((j) => !j.file.endsWith("bezier.js"))', 'react-native/Libraries/Animated/bezier.js credits someone else'],
      ['manifest.m.replace.push({ for: "maven:com.example:gone", version: "1", files: [] })', 'replaces the text of maven:com.example:gone 1, which the app does not ship'],
    ]
    for (const [change, message] of cases) {
      const r = drift(change)
      expect(r.status).toBe(0)
      const out = JSON.parse(r.stdout) as { drift: string[] }
      expect(out.drift.join('\n')).toContain(message)
    }
    const clean = JSON.parse(drift('').stdout) as { drift: string[]; problems: string[] }
    expect(clean).toEqual({ drift: [], problems: [] })
  }, 120_000)

  test('a committed text that is not the file fetched is found by its sha256', () => {
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      cpSync(join(ROOT, 'notices/upstream'), dir, { recursive: true })
      const one = Object.keys(MANIFEST.sources)[0] ?? ''
      writeFileSync(join(dir, one), `${readFileSync(join(dir, one), 'utf8')}\nchanged`)
      const r = withScript(`process.stdout.write(JSON.stringify(m.readManifest(${JSON.stringify(join(dir, 'manifest.json'))}).problems))`)
      expect(JSON.parse(r.stdout)).toEqual([expect.stringContaining(`notices/upstream/${one} is not the file fetched from`)])
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
})

// ---- notices/android.json can be trusted only while what it was made from is unchanged (review M1) --------------------------------------
describe('notices/android.json', () => {
  test('records its inputs and a digest; --check refuses it after a hand edit (the review\'s plant: okio taken out) or a changed input', () => {
    const text = readFileSync(join(ROOT, 'notices/android.json'), 'utf8')
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      // The file is larger than one command-line argument may be: the copies go through files.
      const problems = (t: string) => {
        writeFileSync(join(dir, 'android.json'), t)
        return JSON.parse(withScript(`process.stdout.write(JSON.stringify(m.androidProblems((await import('node:fs')).readFileSync(${JSON.stringify(join(dir, 'android.json'))}, 'utf8'))))`).stdout) as string[]
      }
      expect(problems(text)).toEqual([])
      const plant = text.split('\n').filter((l) => !l.includes('"id":"com.squareup.okio:okio-jvm"')).join('\n')
      expect(plant).not.toBe(text)
      expect(problems(plant)).toEqual([expect.stringContaining('was changed by hand')])
      // A changed input (here: another lockfile hash), with the digest made right: the input is named.
      writeFileSync(join(dir, 'in.json'), text)
      const moved = withScript(`const fs = await import('node:fs'); const a = JSON.parse(fs.readFileSync(${JSON.stringify(join(dir, 'in.json'))}, 'utf8')); a.inputs['package-lock.json'] = '0'.repeat(64)
process.stdout.write(JSON.stringify(m.androidProblems(m.renderAndroid(a))))`)
      expect(JSON.parse(moved.stdout)).toEqual([expect.stringContaining('package-lock.json changed after notices/android.json was made')])
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
    expect(Object.keys((JSON.parse(text) as { inputs: Record<string, string> }).inputs)).toEqual(['package-lock.json', 'android/app/build.gradle', 'android/build.gradle', 'android/gradle.properties', 'android/settings.gradle', 'notices/upstream/manifest.json'])
  })

  test('the list is what either release carries: with push and without it; a module the two carry at different versions is listed at both', () => {
    const a = JSON.parse(readFileSync(join(ROOT, 'notices/android.json'), 'utf8')) as { artifacts: { id: string; version: string; builds: string[] }[] }
    expect(a.artifacts.some((x) => x.builds.join() === 'nopush,push')).toBe(true)
    expect(a.artifacts.filter((x) => x.builds.join() === 'push').map((x) => x.id)).toContain('com.google.firebase:firebase-messaging')
    const twice = [...new Set(a.artifacts.map((x) => x.id).filter((id, i, all) => all.indexOf(id) !== i))]
    for (const id of twice) {
      const versions = a.artifacts.filter((x) => x.id === id)
      expect(versions.flatMap((x) => x.builds).sort()).toEqual(['nopush', 'push'])
      for (const v of versions) expect(DATA.components).toContainEqual(expect.objectContaining({ name: id, version: v.version }))
    }
    expect(twice).toContain('org.jetbrains.kotlinx:kotlinx-coroutines-core-jvm')
  })
})

// ---- the ZIP reader is strict and loud (review L5) ----------------------------------------------------------------------------------------
describe('the ZIP reader', () => {
  /** A stored (uncompressed) ZIP of these entries; change() may spoil the parts before they are joined. */
  function zip(entries: [string, string][], change: (p: { locals: Buffer[]; central: Buffer[]; end: Buffer }) => void = () => undefined): Buffer {
    const locals: Buffer[] = []
    const central: Buffer[] = []
    let offset = 0
    for (const [name, text] of entries) {
      const data = Buffer.from(text)
      const n = Buffer.from(name)
      const crc = zlibCrc32(data)
      const local = Buffer.alloc(30)
      local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt32LE(crc, 14); local.writeUInt32LE(data.length, 18); local.writeUInt32LE(data.length, 22); local.writeUInt16LE(n.length, 26)
      const c = Buffer.alloc(46)
      c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE(20, 4); c.writeUInt16LE(20, 6); c.writeUInt32LE(crc, 16); c.writeUInt32LE(data.length, 20); c.writeUInt32LE(data.length, 24); c.writeUInt16LE(n.length, 28); c.writeUInt32LE(offset, 42)
      locals.push(Buffer.concat([local, n, data]))
      central.push(Buffer.concat([c, n]))
      offset += 30 + n.length + data.length
    }
    const size = central.reduce((a, b) => a + b.length, 0)
    const end = Buffer.alloc(22)
    end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(entries.length, 8); end.writeUInt16LE(entries.length, 10); end.writeUInt32LE(size, 12); end.writeUInt32LE(offset, 16)
    const parts = { locals, central, end }
    change(parts)
    return Buffer.concat([...parts.locals, ...parts.central, parts.end])
  }
  const read = (buf: Buffer) => {
    const r = withScript(`const buf = Buffer.from(${JSON.stringify(buf.toString('base64'))}, 'base64')
try { process.stdout.write(JSON.stringify({ ok: m.zipEntries(buf, 'test.zip').map((e) => [e.name, m.zipRead(buf, e).toString()]) })) } catch (e) { process.stdout.write(JSON.stringify({ error: e.message })) }`)
    return JSON.parse(r.stdout) as { ok?: [string, string][]; error?: string }
  }
  test('reads a plain archive, and refuses each crafted one with a clear error', () => {
    expect(read(zip([['NOTICE', 'hello'], ['a/LICENSE', 'world']]))).toEqual({ ok: [['NOTICE', 'hello'], ['a/LICENSE', 'world']] })
    // A forged end record inside the real one's comment (it would hide the real entries).
    const forged = zip([['NOTICE', 'real']], (p) => {
      const fake = Buffer.alloc(22)
      fake.writeUInt32LE(0x06054b50, 0)
      p.end.writeUInt16LE(22, 20)
      p.end = Buffer.concat([p.end, fake])
    })
    expect(read(forged).error).toContain('2 ZIP end records fit the end of the file')
    // ZIP64: the locator before the end record, or the 0xffffffff markers.
    expect(read(zip([['a', 'b']], (p) => { const loc = Buffer.alloc(20); loc.writeUInt32LE(0x07064b50, 0); p.central.push(loc); p.end.writeUInt32LE(p.end.readUInt32LE(12) + 20, 12) })).error).toContain('ZIP64')
    expect(read(zip([['a', 'b']], (p) => { p.central[0]?.writeUInt32LE(0xffffffff, 20) })).error).toContain('ZIP64')
    // A size larger than the entry (it would hand back the next bytes too).
    expect(read(zip([['a', 'bc'], ['d', 'ef']], (p) => { p.central[0]?.writeUInt32LE(40, 20) })).error).toContain('runs past the archive')
    // A CRC that does not match what is read.
    expect(read(zip([['a', 'bc']], (p) => { p.central[0]?.writeUInt32LE(12345, 16) })).error).toContain('CRC-32 does not match')
    // More than the reader inflates.
    expect(read(zip([['a', 'bc']], (p) => { p.central[0]?.writeUInt32LE(200 * 1024 * 1024, 24) })).error).toContain('more than this reader inflates')
    // An end record that does not end the file.
    expect(read(Buffer.concat([zip([['a', 'b']]), Buffer.from('tail')])).error).toContain('no ZIP end record at the end of the file')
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
/** The app's listener for links the system opens (a pairing link): the tests call it as Android would. */
let openLink: ((e: { url: string }) => void) | undefined

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  openLink = undefined
  jest.spyOn(Linking, 'addEventListener').mockImplementation((_type, handler) => {
    openLink = handler as (e: { url: string }) => void
    return { remove: () => undefined } as never
  })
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
    const NOTICES = notices()
    expect(list.props.data).toBe(NOTICES)
    expect(NOTICES.length).toBeGreaterThan(50)
    // A virtualized list: the first ones are drawn, the rest as the person scrolls.
    for (const n of NOTICES.slice(0, 8)) {
      expect(screen.getByRole('button', { name: [noticeTitle(n), n.version, n.license].filter((x) => x !== '').join(', ') })).toBeTruthy()
      expect(screen.getAllByText(noticeTitle(n)).length).toBeGreaterThan(0)
    }
    expect(screen.queryAllByRole('button').length).toBeLessThan(NOTICES.length)
  })

  test('a component opens its license text; Back and the system back button go to the list, then to Settings', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    const NOTICES = notices()
    const apache = NOTICES.find((n) => n.license === 'Apache-2.0' && n.partOf === undefined && NOTICES.indexOf(n) < 8)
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

  test('a pairing link that arrives closes the page, so its question shows, and leaves no back listener', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    expect(backHandlers).toHaveLength(1)
    await act(async () => {
      openLink?.({ url: 'photonvox://pair?c=ABCD2345' })
      await h.settle()
    })
    expect(screen.getByRole('button', { name: 'Use the link' })).toBeTruthy()
    expect(screen.queryByText(NOTICES_TEXT.intro)).toBeNull()
    expect(backHandlers).toEqual([])
  })

  test('changing tab takes the page and its back listener away; Settings opens at its top again', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    expect(backHandlers).toHaveLength(1)
    await press(h, 'Dialer')
    expect(backHandlers).toEqual([])
    expect(screen.getByRole('button', { name: 'Call' })).toBeTruthy()
    await press(h, 'Settings')
    expect(screen.getByText('Stay connected')).toBeTruthy()
    expect(backHandlers).toEqual([])
  })

  test('a call ringing while a license is open takes over; after Decline, Settings is back without the page', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    const first = notices()[0]
    if (first === undefined) throw new Error('no components')
    await press(h, [noticeTitle(first), first.version, first.license].filter((x) => x !== '').join(', '))
    expect(screen.getByTestId('notice-text')).toBeTruthy()
    await act(async () => h.ring('11111111-2222-4333-8444-555555555555'))
    expect(screen.getByRole('button', { name: 'Answer' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Decline' })).toBeTruthy()
    expect(backHandlers).toEqual([])
    await press(h, 'Decline')
    expect(screen.getByText('Stay connected')).toBeTruthy()
    expect(screen.queryByTestId('notice-text')).toBeNull()
  })

  test('code of one project inside another\'s library is named with what holds it', async () => {
    const h = await onSettings()
    await press(h, 'Open-source notices')
    const parts = notices().filter((n) => n.partOf !== undefined)
    expect(parts.length).toBeGreaterThan(0)
    const n = parts[0]
    if (n === undefined) throw new Error('no part')
    expect(noticeTitle(n)).toBe(`${n.name}, part of ${n.partOf}`)
    const list = screen.getByTestId('notices-list')
    const row = list.props.renderItem({ item: n, index: 0 }) as React.ReactElement
    render(row)
    expect(screen.getByRole('button', { name: [noticeTitle(n), n.version, n.license].filter((x) => x !== '').join(', ') })).toBeTruthy()
    expect(screen.getByText(noticeTitle(n))).toBeTruthy()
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
