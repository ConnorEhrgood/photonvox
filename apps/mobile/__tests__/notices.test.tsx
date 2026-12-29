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
const ANDROID = JSON.parse(readFileSync(join(ROOT, 'notices/android.json'), 'utf8')) as { libs: Record<string, string[]>; artifacts: { id: string; libs: string[] }[]; projects: { npm: string }[]; push: string[] }
/** Every native library either release carries. */
const SHIPPED_LIBS = [...new Set(Object.values(ANDROID.libs).flat())].sort()
const run = (...args: string[]) => spawnSync(process.execPath, [SCRIPT, ...args], { cwd: ROOT, encoding: 'utf8', timeout: 170_000 })
/** Runs a few lines against the script's own functions (it is an ES module; Jest here is not). */
const withScript = (body: string) =>
  spawnSync(process.execPath, ['--input-type=module', '-e', `import * as m from ${JSON.stringify(pathToFileURL(SCRIPT).href)}\n${body}`], { cwd: ROOT, encoding: 'utf8', timeout: 60_000 })

/**
 * What the list names for a person to look at, each with why, what is still open, and the code inside each library. A new one, or one
 * changed, fails a test.
 */
const LOOK = [
  'com.google.android.gms:play-services-base 18.9.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.android.gms:play-services-basement 18.9.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.android.gms:play-services-cloud-messaging 17.4.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.android.gms:play-services-stats 17.0.2 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.android.gms:play-services-tasks 18.4.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.firebase:firebase-iid-interop 17.1.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'com.google.firebase:firebase-measurement-connector 19.0.0 (maven): Android Software Development Kit License (the POM names it; no text of it is in the artifact)',
  'dtoa (David M. Gay, netlib) as vendored in hermes-v260318099.0.5 (part of Hermes): dtoa',
  'fft (Mark Olesen, mixed-radix FFT) (part of WebRTC): dtoa',
  'G.711 A-law/u-law (SpanDSP) (part of WebRTC): LicenseRef-Public-Domain-SpanDSP',
  'G.722 (SpanDSP, CMU) (part of WebRTC): LicenseRef-Public-Domain-SpanDSP',
  "Math.sumPrecise polyfill (Kevin Gibbons; portions from Python's math.fsum) (part of Hermes): BSD-3-Clause AND PSF-2.0",
  'Ooura FFT (fft4g, fft_size_128/256) (part of WebRTC): LicenseRef-takuya-ooura',
  'PFFFT (part of WebRTC): LicenseRef-pffft',
  'Public Suffix List (part of OkHttp): MPL-2.0',
  'spl_sqrt_floor (Wilco Dijkstra) (part of WebRTC): SPL-SQRT-FLOOR',
  'SpookyHashV2 (Bob Jenkins) as in folly v2024.11.18.00 (part of folly): Apache-2.0 AND LicenseRef-Public-Domain',
  'com.google.android.gms:play-services-base 18.9.0 (maven): Android Software Development Kit License; its notice texts also carry GPL, Classpath Exception, LGPL, MPL, NPL, EPL, Creative Commons text',
  'com.google.android.gms:play-services-basement 18.9.0 (maven): Android Software Development Kit License; its notice texts also carry GPL, Classpath Exception, LGPL, MPL, NPL, EPL, Creative Commons text',
  'com.google.android.gms:play-services-cloud-messaging 17.4.0 (maven): Android Software Development Kit License; its notice texts also carry GPL, Classpath Exception, EPL text',
  'com.google.android.gms:play-services-tasks 18.4.0 (maven): Android Software Development Kit License; its notice texts also carry GPL, Classpath Exception, LGPL, MPL, NPL, EPL, Creative Commons text',
  'com.parse.bolts:bolts-tasks 1.4.0 (maven): BSD-3-Clause; its notice texts also carry a patent grant text',
  'com.squareup.okhttp3:okhttp 4.9.2 (maven): Apache-2.0; its notice texts also carry MPL text',
  'dav1d (AV1 decoder) (part of WebRTC): BSD-2-Clause; its notice texts also carry a patent grant text',
  'libaom (AV1 encoder) 3.15.0-23-gb7926e61f1 (part of WebRTC): BSD-2-Clause; its notice texts also carry a patent grant text',
  'libvpx (VP8/VP9) v1.17.0-57-gd2413e2ca (part of WebRTC): BSD-3-Clause; its notice texts also carry a patent grant text',
  'libyuv (part of WebRTC): BSD-3-Clause; its notice texts also carry a patent grant text',
  "Math.sumPrecise polyfill (Kevin Gibbons; portions from Python's math.fsum) (part of Hermes): BSD-3-Clause AND PSF-2.0; its notice texts also carry GPL text",
  'WebRTC M155 (jitsi/webrtc v155.0.1) (part of org.jitsi:webrtc): BSD-3-Clause; its notice texts also carry a patent grant text',
]
const OPEN = [
  'A C++ template inspired by a Stack Overflow answer (a/76255307) (part of React Native)',
  'A UUID function from a Stack Overflow answer (questions/105034) (part of React Native)',
  "androidx Compose's canvas utils (copied) (part of React Native)",
  "AOSP DynamicDrawableSpan's getSize (copied) (part of React Native)",
  "AOSP ViewGroup's touch transform (taken) (part of React Native)",
  'es-shims packages the iterator helpers use (es-abstract, math-intrinsics, call-bind-apply-helpers, get-proto, es-object-atoms, call-bound, define-data-property, define-properties, dunder-proto, function-bind, functions-have-names, get-intrinsic, has-property-descriptors, hasown, internal-slot, is-callable, is-string, isarray, set-function-name, side-channel, side-channel-list, side-channel-map, side-channel-weakmap) (part of Hermes)',
  'Reflection code based on two short links (tinyurl.com/3vff8lyu, tinyurl.com/vehggzs9) (part of React Native)',
  "TalkBack's role descriptions (ported) (part of React Native)",
  'Two browser checks after Stack Overflow answers (a/16459606, a/398120) (part of debug)',
]
const EMBEDDED: Record<string, string[]> = {
  'maven:androidx.datastore:datastore-core-android': ['LLVM compiler-rt builtins'],
  'maven:androidx.emoji2:emoji2': ['FlatBuffers 1.12.0 (Java runtime, repackaged)'],
  'maven:com.facebook.fresco:nativeimagetranscoder': ['libjpeg-turbo'],
  'maven:com.facebook.hermes:hermes-android': ["Babel's async generator helpers (wrapAsyncGenerator, awaitAsyncGenerator, asyncGeneratorDelegate)", "Boost.Context assembly (renamed 'hoost')", 'Dragonbox (Junekey Jeon)', 'Iterator helpers (es-shims/iterator-helpers)', "Math.sumPrecise polyfill (Kevin Gibbons; portions from Python's math.fsum)", "Regex engine code derived from LLVM libc++'s <regex>", 'Unicode Character Database 17.0.0 (data tables)', 'dtoa (David M. Gay, netlib)', 'es-shims packages the iterator helpers use (es-abstract, math-intrinsics, call-bind-apply-helpers, get-proto, es-object-atoms, call-bound, define-data-property, define-properties, dunder-proto, function-bind, functions-have-names, get-intrinsic, has-property-descriptors, hasown, internal-slot, is-callable, is-string, isarray, set-function-name, side-channel, side-channel-list, side-channel-map, side-channel-weakmap)', "fast_float (Hermes' own copy)", "llvh (Hermes' fork of LLVM Support)", 'lodash 4.17.15 (a property-path pattern, adapted)', 'spawn (from the TC39 async-await proposal)', 'then/promise'],
  'maven:com.facebook.react:react-android': ['Boost (header-only: intrusive, iterator, range, algorithm/string)', 'LLVM compiler-rt builtins', 'LLVM libc++', 'LLVM libc++abi', 'LLVM libunwind', "Ryu (Ulf Adams; Microsoft's to_chars)", 'SpookyHashV2 (Bob Jenkins)', 'double-conversion', 'fast_float', 'folly', 'glog', 'stacktrace-parser (its patterns, ported to C++)'],
  'maven:com.squareup.okhttp3:okhttp': ['Public Suffix List'],
  'maven:org.jitsi:webrtc': ['Abseil (abseil-cpp)', 'BoringSSL (incl. fiat-crypto)', 'G.711 A-law/u-law (SpanDSP)', 'G.722 (SpanDSP, CMU)', 'JNI Zero (jni_zero)', 'LLVM libc++ (Chromium build, std::__Cr)', 'LLVM libc++abi', 'LLVM libunwind', 'Ooura FFT (fft4g, fft_size_128/256)', 'Opus', 'PFFFT', 'RNNoise (RNN VAD weights and tansig table)', 'WebRTC', 'dav1d (AV1 decoder)', 'fft (Mark Olesen, mixed-radix FFT)', 'libaom (AV1 encoder)', 'libaom third_party/fastfeat (FAST corner detector)', 'libaom third_party/vector', 'libsrtp', 'libvpx (VP8/VP9)', 'libyuv', 'spl_sqrt_floor (Wilco Dijkstra)'],
  'npm-build:@babel/helpers': ["Babel's helper functions"],
}
const GAPS = ['google-sdk-terms', 'jitsi-copyright', 'branch-texts', 'stack-overflow', 'hermes-js', 'android-copies', 'web-snippets']
/** The accepted groups: four on their own, and those under the listing policy. */
const ACCEPTED = ['google-sdk-terms', 'jitsi-copyright', 'branch-texts', 'stack-overflow', 'hermes-js', 'android-copies', 'web-snippets']
/**
 * The third copy of the pin (make-notices.mjs PINNED_ACCEPTED and PINNED_OPEN): each accepted group's covers, whether it is under the
 * listing policy, its exact members, and the open groups. It changes only when a group is accepted or closed for real, or the digest is made
 * stricter with the members unchanged, in a commit that says so.
 */
const PIN: { accepted: Record<string, { covers: string; under?: string; members: string[] }>; open: string[] } = {
  accepted: {
    'android-copies': {
      covers: 'fd82c20cd2cc853b',
      under: 'policy',
      members: [
        "embedded:AOSP DynamicDrawableSpan's getSize (copied)",
        "embedded:AOSP ViewGroup's touch transform (taken)",
        "embedded:TalkBack's role descriptions (ported)",
        "embedded:androidx Compose's canvas utils (copied)",
      ],
    },
    'branch-texts': {
      covers: '810c74d68b97ab72',
      under: 'policy',
      members: [
        'embedded:Dragonbox (Junekey Jeon)',
        'embedded:Rebound (spring animation, copied from its Android implementation)',
        'embedded:TraceKit',
        'embedded:Unicode Character Database 17.0.0 (data tables)@17.0.0',
        "embedded:fast_float (Hermes' own copy)",
        'embedded:react-native-windows (animated drivers and nodes, adapted)',
        'embedded:spawn (from the TC39 async-await proposal)',
        'embedded:stacktrace-parser (its patterns, ported to C++)',
        'embedded:whatwg-url',
        'maven:com.google.code.findbugs:jsr305@3.0.2',
      ],
    },
    'google-sdk-terms': {
      covers: '6abde7636f207760',
      members: [
        'maven:com.google.android.gms:play-services-base@18.9.0',
        'maven:com.google.android.gms:play-services-basement@18.9.0',
        'maven:com.google.android.gms:play-services-cloud-messaging@17.4.0',
        'maven:com.google.android.gms:play-services-stats@17.0.2',
        'maven:com.google.android.gms:play-services-tasks@18.4.0',
        'maven:com.google.firebase:firebase-iid-interop@17.1.0',
        'maven:com.google.firebase:firebase-measurement-connector@19.0.0',
      ],
    },
    'hermes-js': {
      covers: '03b0291e090e1a9f',
      under: 'policy',
      members: [
        'embedded:es-shims packages the iterator helpers use (es-abstract, math-intrinsics, call-bind-apply-helpers, get-proto, es-object-atoms, call-bound, define-data-property, define-properties, dunder-proto, function-bind, functions-have-names, get-intrinsic, has-property-descriptors, hasown, internal-slot, is-callable, is-string, isarray, set-function-name, side-channel, side-channel-list, side-channel-map, side-channel-weakmap)',
      ],
    },
    'jitsi-copyright': {
      covers: '200ba4f1361859ae',
      members: [
        'maven:org.jitsi:webrtc@155.0.1',
      ],
    },
    'stack-overflow': {
      covers: 'ab5ce16ef3727df6',
      members: [
        'embedded:A UUID function from a Stack Overflow answer (questions/105034)',
        'embedded:Two browser checks after Stack Overflow answers (a/16459606, a/398120)',
      ],
    },
    'web-snippets': {
      covers: '8bb95e2e2e3984aa',
      members: [
        'embedded:A C++ template inspired by a Stack Overflow answer (a/76255307)',
        'embedded:Reflection code based on two short links (tinyurl.com/3vff8lyu, tinyurl.com/vehggzs9)',
      ],
    },
  },
  open: [],
}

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
    expect(without.length).toBeGreaterThan(0)
    for (const c of without) expect((c as Notice & { open?: string }).open).toEqual(expect.stringMatching(/\S/u)) // each one open, with why
    const open = DATA.components.filter((c) => (c as Notice & { open?: string }).open !== undefined)
    expect(open.length).toBe(OPEN.length)
    for (const c of open) expect((c as Notice & { gap?: string }).gap).toEqual(expect.stringMatching(/\S/u)) // and each in a gap group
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
    expect(SHIPPED_LIBS.length).toBeGreaterThan(5)
    for (const lib of SHIPPED_LIBS) expect(libs).toContain(lib)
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
      const android = { projects: [], built: [], libs: { nopush: ['libmystery.so'], push: ['libmystery.so'] }, artifacts: [{ id: 'example.group:no-pom-license', version: '1', pom: [], pomFrom: '', files: [], libs: [] }] }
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
      const r = withScript(`const list = m.build(${JSON.stringify(sources)}, { projects: [], built: [], libs: {}, artifacts: [] }, { m: {}, texts: {}, problems: [] })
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
    // Every line of the block, read here on its own: each one a dependency in the one form build.gradle uses now.
    const lines = block.slice(block.indexOf('{') + 1, block.indexOf('\n    }')).split('\n').map((l) => l.trim()).filter((l) => l !== '')
    const added = lines.map((l) => /^implementation (platform\()?"([^"]+)"\)?$/u.exec(l)).map((m) => (m === null ? 'UNREAD' : m[1] === undefined ? m[2] : `${m[2]}@platform`))
    expect(added.length).toBeGreaterThan(0)
    expect(ANDROID.push).toEqual(added)
    expect(readFileSync(join(ROOT, 'scripts/build-release-apk.sh'), 'utf8')).toContain('google-services.json') // the release build has push
    for (const id of ['com.google.firebase:firebase-messaging', 'com.google.android.gms:play-services-basement']) expect(ANDROID.artifacts.map((a) => a.id)).toContain(id)
  })

  test('the push block is read line by line: the forms Gradle allows are read, and a line it cannot read stops the script (the review\'s plants)', () => {
    const r = withScript(`const g = (b) => 'x\\ndependencies {\\n    if (firebaseConfigured) {\\n' + b + '\\n    }\\n}\\n'
const t = (b) => { try { return m.pushDependencies(g(b)) } catch (e) { return 'FAIL ' + e.message } }
process.stdout.write(JSON.stringify([
  t('        implementation("a:b:1")\\n        api \\'c:d:2\\'\\n        runtimeOnly("e:f:3") // why\\n        implementation(platform("g:h:4"))'),
  t('        implementation("a:b:1") { exclude group: "x" }'),
  t('        implementation "a:b:$v"'),
  t('        def v = "1"'),
  t('        implementation "a:b:1"\\n        // a } in a comment\\n        implementation "c:d:2" /* } */'),
  t('        implementation "a:b:1"\\n    }\\n    if (firebaseConfigured) {\\n        implementation "c:d:2"'),
  t('        implementation "a:b:1"\\n    }\\n    // if (firebaseConfigured) { implementation "com.example:doc-only:1" }\\n    {'),
]))`)
    const [read, closure, variable, other, braces, two, commented] = JSON.parse(r.stdout) as [string[], string, string, string, string[], string, string[]]
    expect(read).toEqual(['a:b:1', 'c:d:2', 'e:f:3', 'g:h:4@platform'])
    for (const x of [closure, variable, other]) expect(x).toContain('the push block has a line this script cannot read')
    // The third pass: a brace in a comment does not end the block, a second block stops the script, a block in a comment is not one.
    expect(braces).toEqual(['a:b:1', 'c:d:2'])
    expect(two).toContain('2 "if (firebaseConfigured) {" blocks in its dependencies')
    expect(commented).toEqual(['a:b:1'])
  })

  test('each release\'s native libraries: push brings one of its own (androidx.datastore), and the list holds both sets', () => {
    expect(ANDROID.libs.push).toEqual([...ANDROID.libs.nopush, 'libdatastore_shared_counter.so'].sort())
    const datastore = DATA.components.find((c) => c.name === 'androidx.datastore:datastore-core-android')
    expect(datastore?.libs).toEqual(['libdatastore_shared_counter.so'])
    expect(ANDROID.artifacts.find((a) => a.id === 'androidx.datastore:datastore-core-android')?.libs).toEqual(['libdatastore_shared_counter.so'])
  })

  test('what the list names for a person to look at, and what is still open, is exactly what was reported (a new one fails here)', () => {
    const r = run('--check')
    const lines = r.stderr.split('\n')
    const look = lines.filter((l) => l.startsWith('---   ')).map((l) => l.slice(6))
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
    gaps: { id: string; accepted?: boolean; covers?: string; under?: string }[]
    sources: Record<string, { url: string; ref: string; sha256: string; fetched: string }>
  }
  test('every native library of the APK is accounted for, each text is the file fetched (its sha256), and each source says where from', () => {
    expect(Object.keys(MANIFEST.libs).sort()).toEqual(SHIPPED_LIBS)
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

  /**
   * The script's build() over the real bundle sources (Metro runs once) and android.json, once per change: each change is code that may
   * alter \`manifest\` (its .m) and \`android\`, on fresh copies. The answer: each one's drift, problems and refused items.
   */
  const drifts = (changes: string[]) => {
    const r = withScript(`const fs = await import('node:fs')
const sources = m.bundleSources()
const android0 = fs.readFileSync(m.ANDROID_JSON, 'utf8')
const out = []
const pins = JSON.stringify([m.PINNED_ACCEPTED, m.PINNED_OPEN])
for (const change of ${JSON.stringify(changes)}) {
  let manifest = m.readManifest()
  const android = JSON.parse(android0)
  let list
  if (change.startsWith('RECOMPUTE:')) {
    // The change, then every accepted group's covers made to match it again with the script's own function (review 4's plant B).
    new Function('manifest', 'android', 'm', change.slice(10))(manifest, android, m)
    const state = m.build(sources, android, JSON.parse(JSON.stringify(manifest))).gapState
    for (const g of manifest.m.gaps) if (g.accepted !== undefined) g.covers = state.find((x) => x.id === g.id).digest
  } else new Function('manifest', 'android', 'm', change)(manifest, android, m)
  list = m.build(sources, android, manifest)
  // A change to the pin itself (m.PINNED_*) lasts for its own case only.
  const [p0, p1] = JSON.parse(pins)
  for (const k of Object.keys(m.PINNED_ACCEPTED)) delete m.PINNED_ACCEPTED[k]
  Object.assign(m.PINNED_ACCEPTED, p0)
  m.PINNED_OPEN.splice(0, m.PINNED_OPEN.length, ...p1)
  out.push({ drift: list.drift, problems: list.problems, refused: list.refused, accepted: list.gapState.filter((g) => g.accepted).map((g) => g.id) })
}
process.stdout.write(JSON.stringify(out))`)
    if (r.status !== 0) throw new Error(r.stderr)
    return JSON.parse(r.stdout) as { drift: string[]; problems: string[]; refused: string[]; accepted: string[] }[]
  }

  test('drift is a problem: a library nobody looked into, a moved version, a text that is not the one fetched, an unnamed copied file', () => {
    const cases: [string, string][] = [
      ['delete manifest.m.libs["libjsi.so"]', 'the APK has libjsi.so, which notices/upstream/manifest.json does not account for'],
      // Push's own library (androidx.datastore, push only) must be accounted for too.
      ['delete manifest.m.libs["libdatastore_shared_counter.so"]', 'the APK has libdatastore_shared_counter.so, which notices/upstream/manifest.json does not account for'],
      ['manifest.m.hosts["maven:org.jitsi:webrtc"] = "154.0.0"', 'maven:org.jitsi:webrtc is now 155.0.1; notices/upstream/manifest.json was made for 154.0.0'],
      // A module the two releases carry at two versions: each version must be the one the manifest was made for (the review's plant).
      ['const ok = android.artifacts.find((a) => a.id === "com.squareup.okhttp3:okhttp"); android.artifacts.push({ ...ok, version: "4.12.0", builds: ["push"] })', 'maven:com.squareup.okhttp3:okhttp is now 4.12.0 and 4.9.2; notices/upstream/manifest.json was made for 4.9.2'],
      ['manifest.m.libs["libgone.so"] = "npm:react-native"', 'accounts for libgone.so, which neither release has'],
      // A library given to a component that does not put it in the APK.
      ['manifest.m.libs["libjsi.so"] = "maven:com.facebook.fbjni:fbjni"', 'gives libjsi.so to maven:com.facebook.fbjni:fbjni, which does not put it in the APK'],
      // Code inside: a host the manifest has no version for, and a library neither release has.
      ['manifest.m.embedded.push({ name: "Planted", partOf: "X", host: "maven:com.squareup.okio:okio-jvm", libs: [], license: "MIT", files: [] })', 'Planted: its host maven:com.squareup.okio:okio-jvm has no version in the manifest\'s hosts'],
      ['manifest.m.embedded.find((e) => e.name === "Opus").libs = ["libnowhere.so"]', 'Opus: the manifest puts it in libnowhere.so, which neither release has'],
      ['manifest.m.js = manifest.m.js.filter((j) => !j.file.endsWith("bezier.js"))', 'react-native/Libraries/Animated/bezier.js credits someone else'],
      // A credit in words ("This borrows heavily from TraceKit") counts as another author's notice.
      ['manifest.m.js = manifest.m.js.filter((j) => !j.file.startsWith("stacktrace-parser/"))', 'stacktrace-parser/dist/stack-trace-parser.cjs.js credits someone else'],
      ['manifest.m.js.find((j) => j.sameAs !== undefined).sameAs = "react-native/src/private/webapis/dom/abort-api/AbortSignal.js"', 'AbortSignal.js is the same as react-native/src/private/webapis/dom/abort-api/AbortSignal.js, which is not a component it names'],
      ['manifest.m.replace.push({ for: "maven:com.example:gone", version: "1", files: [] })', 'replaces the text of maven:com.example:gone 1, which the app does not ship'],
      // The third pass: a vendored copy with its own license file in its folder must be named.
      ['manifest.m.vendored = []', 'the bundled folder react-native-webrtc/src/vendor/event-target-shim carries its own LICENSE, and notices/upstream/manifest.json does not say what it is'],
      // A second notice in a file the manifest names (its recorded lines no longer match), and a named file's package without a version.
      ['manifest.m.js.find((j) => j.file.endsWith("bezier.js")).notices.push("Portions Copyright (c) 2019 Planted Other Corp")', 'the notices in react-native/Libraries/Animated/bezier.js are not the ones notices/upstream/manifest.json was made for'],
      ['delete manifest.m.hosts["npm:stacktrace-parser"]', 'stacktrace-parser/dist/stack-trace-parser.cjs.js: its package npm:stacktrace-parser has no version in the manifest\'s hosts'],
      // Review 3, H1: an Android source file with another author's notice must be named.
      ['manifest.m.androidSources = manifest.m.androidSources.filter((j) => !j.file.endsWith("Camera1Helper.java"))', 'the Android source file node_modules/react-native-webrtc/android/src/main/java/org/webrtc/Camera1Helper.java credits someone else'],
      // Review 3, L2: a key the script does not read is an error: "open" on each kind of entry that cannot be open, the old "allowed",
      // anything unknown.
      ['manifest.m.vendored[0].open = "x"', 'vendored "react-native-webrtc/src/vendor/event-target-shim" has "open", which this script does not read there'],
      ['manifest.m.replace[0].open = "x"', 'replace "maven:com.facebook.fresco:*" has "open", which this script does not read there'],
      ['manifest.m.js.find((j) => j.sameAs !== undefined).open = "x"', 'js "react-native/src/private/webapis/dom/abort-api/AbortSignal.js" has "open", which this script does not read there'],
      ['manifest.m.js.find((j) => j.notShipped !== undefined).open = "x"', 'js "react-native/src/private/webapis/geometry/DOMRect.js" has "open", which this script does not read there'],
      ['manifest.m.androidSources.find((j) => j.sameAs !== undefined).open = "x"', 'androidSources "node_modules/react-native-webrtc/android/src/main/java/org/webrtc/Camera2Helper.java" has "open", which this script does not read there'],
      ['manifest.m.js.find((j) => j.open !== undefined).allowed = "a test"', 'has "allowed", which this script does not read there'],
      ['manifest.m.extra = 1', 'the manifest has "extra", which this script does not read there'],
      // An open item outside a gap group, and a gap member that is not in the list.
      ['const e = manifest.m.embedded.find((x) => x.name === "Opus"); e.open = "x"; delete e.gap', 'Opus: an open item must be in a gap group'],
      ['manifest.m.gaps[0].members = [...(manifest.m.gaps[0].members ?? []), "maven:com.example:none"]', 'its member maven:com.example:none is not in the list'],
      // Review 3: an acceptance holds only for what its group held when it was accepted (the adversary's MOVE and COPY plants, a member
      // added, an entry newly marked, the words edited): each voids it.
      ['for (const e of [...manifest.m.embedded, ...manifest.m.js, ...manifest.m.replace]) if (e.gap !== undefined && !["google-sdk-terms", "jitsi-copyright", "stack-overflow"].includes(e.gap)) { if (e.open !== undefined) e.gap = "stack-overflow"; else delete e.gap }; manifest.m.gaps = manifest.m.gaps.filter((g) => g.accepted !== undefined)', 'gap stack-overflow changed after it was accepted'],
      ['manifest.m.gaps.find((g) => g.id === "web-snippets").covers = manifest.m.gaps.find((g) => g.id === "jitsi-copyright").covers', 'gap web-snippets changed after it was accepted'],
      ['manifest.m.gaps.find((g) => g.id === "google-sdk-terms").members.push("maven:com.google.firebase:firebase-messaging")', 'gap google-sdk-terms changed after it was accepted'],
      ['manifest.m.embedded.find((e) => e.name === "Opus").gap = "jitsi-copyright"', 'gap jitsi-copyright changed after it was accepted'],
      ['manifest.m.gaps.find((g) => g.id === "stack-overflow").why += " (edited)"', 'gap stack-overflow changed after it was accepted'],
      // "notShipped" cannot hide code: not in androidSources (it ships compiled), and not on a file that credits code taken from elsewhere.
      ['manifest.m.androidSources.find((j) => j.file.endsWith("Camera1Helper.java")).notShipped = "x"', 'Camera1Helper.java" has "notShipped", which this script does not read there'],
      ['const j = manifest.m.js.find((x) => x.open !== undefined); for (const k of ["name", "partOf", "license", "open", "gap", "files", "addStandard", "refNote", "evidence", "version"]) delete j[k]; j.notShipped = "x"', 'credits code taken from elsewhere, which ships: it cannot be "notShipped"'],
      // Review 4: plant A (open entries unmarked and the open groups deleted), plant B (an open item moved under an accepted group and the
      // covers recomputed with the script's own function), plant C (a third answer's line under the accepted group, with and without the
      // covers recomputed): each fails in make-notices itself.
      ['for (const e of [...manifest.m.embedded, ...manifest.m.js, ...manifest.m.androidSources, ...manifest.m.replace]) if (e.gap !== undefined && !["google-sdk-terms", "jitsi-copyright", "stack-overflow"].includes(e.gap)) { delete e.gap; delete e.open }; manifest.m.gaps = manifest.m.gaps.filter((g) => g.accepted !== undefined)', 'gap web-snippets holds 0 member(s), not the 2 pinned when it was accepted'],
      ['RECOMPUTE:manifest.m.embedded.find((e) => e.name.startsWith("es-shims packages")).gap = "stack-overflow"', 'gap stack-overflow holds 3 member(s), not the 2 pinned when it was accepted'],
      ['manifest.m.js.find((j) => j.file.endsWith("debug/src/browser.js")).notices.push("Is opera? http://stackoverflow.com/a/9851769")', 'gap stack-overflow changed after it was accepted'],
      ['RECOMPUTE:manifest.m.js.find((j) => j.file.endsWith("debug/src/browser.js")).notices.push("Is opera? http://stackoverflow.com/a/9851769")', 'gap stack-overflow: its covers is'],
      // The pin differs from the manifest: an accepted group's member added, its covers changed, an open group deleted (a new acceptance: the
      // last case below).
      ['m.PINNED_ACCEPTED["google-sdk-terms"].members.push("maven:com.example:extra@1")', 'gap google-sdk-terms holds 7 member(s), not the 8 pinned when it was accepted'],
      ['m.PINNED_ACCEPTED["jitsi-copyright"].covers = "0000000000000000"', 'gap jitsi-copyright: its covers is'],
      ['m.PINNED_OPEN.push("web-snippets")', 'the open groups (none) are not the ones pinned in make-notices.mjs (web-snippets)'],
      // The mark taken off web-snippets: the group is open again, which the pin does not allow.
      ['const g = manifest.m.gaps.find((x) => x.id === "web-snippets"); delete g.accepted; delete g.covers', 'the open groups (web-snippets) are not the ones pinned in make-notices.mjs (none)'],
      // The listing policy holds only items under a known, permissive license: not one with no license (web-snippets), not a license made
      // non-permissive, not a policy of another name; and the policy mark taken off a group the pin holds under it.
      ['Object.assign(manifest.m.gaps.find((g) => g.id === "web-snippets"), { accepted: true, covers: "0123456789abcdef", under: "policy" })', 'is not covered by the listing policy'],
      ['manifest.m.js.find((j) => j.name === "TraceKit").license = "GPL-3.0-only"', 'TraceKit (GPL-3.0-only) is not covered by the listing policy'],
      ['manifest.m.gaps.find((g) => g.id === "hermes-js").under = "any-policy"', 'must be "accepted": true with "covers"'],
      ['delete manifest.m.gaps.find((g) => g.id === "hermes-js").under', 'gap hermes-js: it is under no policy, the pin in make-notices.mjs says policy'],
      // Review 4, H1: a file of React Native's own sources with a credit the manifest does not name (react-native-windows), and a judgment
      // of "no copy" taken away; "notCopied" cannot be put on a line that names another holder.
      ['const first = manifest.m.androidSources.find((j) => j.file.endsWith("drivers/AnimationDriver.cpp")).file; manifest.m.androidSources = manifest.m.androidSources.filter((j) => j.file !== first && j.sameAs !== first)', 'the Android source file node_modules/react-native/ReactCommon/react/renderer/animated/drivers/AnimationDriver.cpp credits someone else'],
      ['manifest.m.androidSources = manifest.m.androidSources.filter((j) => !j.file.endsWith("react/debug/flags.h"))', 'the Android source file node_modules/react-native/ReactCommon/react/debug/flags.h credits someone else'],
      ['const j = manifest.m.androidSources.find((x) => x.file.endsWith("jni-hack/real/jni.h")); for (const k of ["name", "partOf", "license", "addStandard", "evidence"]) delete j[k]; j.notCopied = "a pointer to the project\'s own file"', 'cannot be "notCopied"'],
      // The adversary of review 4's fix: an open item made "the same as" an accepted member (a second entry for its file, or in place, in the
      // Android sources and in the bundle); one entry a thing; a field the page shows (part of, a replace's why, the builds, an APK file
      // tied to a member) changed under an accepted group; "notShipped" on a file whose line is another holder's
      // copyright; a gap called "constructor" (refused by the pin, not by a crash).
      ['const j = manifest.m.androidSources.find((x) => x.file.endsWith("css/CSSCompoundDataType.h")); manifest.m.androidSources.push({ file: j.file, sameAs: manifest.m.androidSources.find((x) => x.file.endsWith("drivers/AnimationDriver.cpp")).file, notices: j.notices })', 'names the Android source file node_modules/react-native/ReactCommon/react/renderer/css/CSSCompoundDataType.h twice'],
      ['const i = manifest.m.androidSources.findIndex((x) => x.file.endsWith("css/CSSCompoundDataType.h")); const j = manifest.m.androidSources[i]; manifest.m.androidSources[i] = { file: j.file, sameAs: manifest.m.androidSources.find((x) => x.file.endsWith("drivers/AnimationDriver.cpp")).file, notices: j.notices }', 'but it says what that file does not (inspired by https://stackoverflow.com/a/76255307)'],
      ['const i = manifest.m.androidSources.findIndex((x) => x.file.endsWith("css/CSSCompoundDataType.h")); const j = manifest.m.androidSources[i]; manifest.m.androidSources[i] = { file: j.file, sameAs: manifest.m.androidSources.find((x) => x.file.endsWith("drivers/AnimationDriver.cpp")).file, notices: j.notices }', 'gap branch-texts changed after it was accepted'],
      ['const i = manifest.m.js.findIndex((x) => x.file.endsWith("Blob/URL.js")); const j = manifest.m.js[i]; manifest.m.js[i] = { file: j.file, sameAs: manifest.m.js.find((x) => x.file.endsWith("BlobManager.js")).file, notices: j.notices }', 'is "the same as" react-native/Libraries/Blob/BlobManager.js, but it says what that file does not'],
      ['manifest.m.embedded.push({ ...manifest.m.embedded.find((e) => e.name === "Opus") })', 'names the embedded component Opus (in maven:org.jitsi:webrtc'],
      ['manifest.m.js.find((j) => j.file.endsWith("BlobManager.js")).partOf = "React Native, elsewhere"', 'gap stack-overflow changed after it was accepted'],
      ['manifest.m.replace.find((r) => r.for === "maven:com.google.code.findbugs:jsr305").why += " (edited)"', 'gap branch-texts changed after it was accepted'],
      ['android.artifacts.find((a) => a.id === "com.google.android.gms:play-services-base").builds = ["nopush", "push"]', 'gap google-sdk-terms changed after it was accepted'],
      ['manifest.m.apkFiles.push({ files: "assets/planted.bin", set: "assets", for: "maven:org.jitsi:webrtc" })', 'gap jitsi-copyright changed after it was accepted'],
      ['const j = manifest.m.js.find((x) => x.file.endsWith("bezier.js")); for (const k of ["name", "version", "partOf", "license", "files", "addStandard", "refNote", "evidence"]) delete j[k]; j.notShipped = "a comment the bundle does not keep"', 'names another holder or a Stack Overflow answer: it cannot be "notShipped"'],
      ['const j = manifest.m.js.find((x) => x.notShipped !== undefined); j.notShipped = "x"', '"notShipped" must say why, in words'],
      ['manifest.m.gaps.push({ id: "constructor", what: "a planted group", why: "a planted group", close: "never", accepted: true, covers: "0123456789abcdef" })', 'the accepted groups (android-copies, branch-texts, constructor,'],
      // An acceptance is "accepted": true with "covers", and "under": "policy" only where it applies: a bare string, true as a string, no
      // covers, a covers that is no digest, another field (a name, a date, a reason) are refused.
      ...['accepted: "yes", covers: "0123456789abcdef"', 'accepted: "true", covers: "0123456789abcdef"', 'accepted: true, covers: undefined', 'accepted: true, covers: "not a digest"',
        'accepted: true, covers: "0123456789abcdef", by: "y"', 'accepted: true, covers: "0123456789abcdef", when: "2026-01-01"', 'accepted: true, covers: "0123456789abcdef", who: "someone"',
        'accepted: false, covers: "0123456789abcdef"', 'covers: "0123456789abcdef", under: "policy"',
      ].map((v): [string, string] => [`Object.assign(manifest.m.gaps.find((g) => g.id === "web-snippets"), { ${v} })`, 'gap web-snippets']),
    ]
    const out = drifts(['', ...cases.map(([change]) => change),
      // A module whose only text is its POM's license name and address, in no gap group: refused by --release on its own.
      'const g = manifest.m.gaps.find((x) => x.id === "google-sdk-terms"); g.members = g.members.filter((x) => x !== "maven:com.google.android.gms:play-services-stats")',
      // An acceptance in the right form takes its group off the refused list, but it holds only with the pin.
      'delete m.PINNED_ACCEPTED["web-snippets"]; m.PINNED_OPEN.push("web-snippets")'])
    expect(out[0]).toMatchObject({ drift: [], problems: [] })
    expect(out[0]?.accepted).toEqual(ACCEPTED)
    expect(out[0]?.refused.length).toBe(GAPS.length - ACCEPTED.length)
    cases.forEach(([, message], i) => expect(out[i + 1]?.drift.join('\n')).toContain(message))
    for (const o of out.slice(-11, -2)) expect(o.refused).toContainEqual(expect.stringContaining('Code in React Native based on web pages')) // a wrong mark lifts nothing
    expect(out.at(-2)?.refused).toContainEqual(expect.stringContaining('com.google.android.gms:play-services-stats 17.0.2 (maven): its POM names the license and no text of it ships, and no gap group says so'))
    expect(out.at(-1)).toMatchObject({ problems: [], refused: [] })
    expect(out.at(-1)?.accepted).toEqual(GAPS)
    expect(out.at(-1)?.drift.join('\n')).toContain('are not the ones pinned in make-notices.mjs (android-copies, branch-texts, google-sdk-terms, hermes-js, jitsi-copyright, stack-overflow)')
  }, 240_000)

  test('the pin in make-notices.mjs is this one (the accepted groups, their covers, policy marks and members, and the open groups)', () => {
    const r = withScript(`process.stdout.write(JSON.stringify({ accepted: m.PINNED_ACCEPTED, open: m.PINNED_OPEN }))`)
    expect(JSON.parse(r.stdout)).toEqual(PIN)
    // The manifest marks each accepted group with "accepted": true, its covers, and "under": "policy" where the listing policy applies;
    // nothing else.
    const marks = Object.fromEntries(MANIFEST.gaps.filter((g) => g.accepted !== undefined).map(({ id, accepted, covers, under }) => [id, { accepted, covers, under }]))
    expect(marks).toEqual(Object.fromEntries(Object.entries(PIN.accepted).map(([id, p]) => [id, { accepted: true, covers: p.covers, under: p.under }])))
    for (const g of MANIFEST.gaps) expect(Object.keys(g).filter((k) => !['id', 'what', 'why', 'close', 'members', 'accepted', 'covers', 'under'].includes(k))).toEqual([])
  })

  test('the code inside each library is what was reported (a part dropped from the manifest fails here)', () => {
    const byHost: Record<string, string[]> = {}
    for (const e of MANIFEST.embedded) (byHost[e.host] ??= []).push(e.name)
    for (const k of Object.keys(byHost)) byHost[k]?.sort()
    expect(byHost).toEqual(EMBEDDED)
  })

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
    expect(Object.keys((JSON.parse(text) as { inputs: Record<string, string> }).inputs)).toEqual(['package.json', 'package-lock.json', 'android/app/build.gradle', 'android/build.gradle', 'android/gradle.properties', 'android/settings.gradle', 'android/gradle/wrapper/gradle-wrapper.properties', 'scripts/notices-classpath.gradle', 'notices/upstream/manifest.json'])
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

  test('refuses the second review\'s crafted archives: a count one short, another name in the local header, shared bytes, a short directory', () => {
    // The end record counts one entry fewer than the directory holds (a reader that trusts the count never sees the last entry).
    expect(read(zip([['a', 'b'], ['jni/arm64-v8a/libhidden.so', 'x']], (p) => { p.end.writeUInt16LE(1, 8); p.end.writeUInt16LE(1, 10) })).error).toContain('its 1 entries take')
    // The directory's name is not the local header's.
    expect(read(zip([['a', 'b']], (p) => { p.central[0]?.write('X', 46) })).error).toContain('is called "a" in its local header')
    // An entry whose bytes run into the next entry's local header.
    expect(read(zip([['a', 'bc'], ['d', 'ef']], (p) => { p.central[0]?.writeUInt32LE(5, 20) })).error).toContain('a and d overlap')
    // Two entries at one local header (here with one name: refused as two entries of that name).
    expect(read(zip([['a', 'b'], ['a', 'c']])).error).toContain('two entries named a')
    // A directory size too small for its entries, and an extra field that runs into the end record.
    expect(read(zip([['a', 'b']], (p) => { p.end.writeUInt32LE(p.end.readUInt32LE(12) - 1, 12) })).error).toContain("runs past the directory's end")
    expect(read(zip([['a', 'b']], (p) => { p.central[0]?.writeUInt16LE(10, 30) })).error).toContain("runs past the directory's end")
  })
})

// ---- copied code in the bundle: every comment is read (second review, finding 6) ------------------------------------------------------------
describe('the copied-code scan', () => {
  test('flags the review\'s planted notices and credits, and not a file whose notices are its own package\'s', () => {
    const dir = mkdtempSync(join(tmpdir(), 'pv-notices-test-'))
    try {
      const pkg = join(dir, 'node_modules', 'pkg')
      mkdirSync(pkg, { recursive: true })
      writeFileSync(join(pkg, 'package.json'), JSON.stringify({ name: 'pkg', version: '1.0.0', license: 'MIT' }))
      writeFileSync(join(pkg, 'LICENSE'), 'MIT License\n\nCopyright (c) 2020 Own Person\n\nPermission is hereby granted')
      const files: Record<string, string> = {
        'p1.js': '/*! @license x | (c) 2020 Jane Roe | Released under the MIT License */\nvar a=1;\n',
        'p2.js': '/*! ieee754. BSD-3-Clause License. Feross Aboukhadijeh <https://feross.org/opensource> */\nvar a=1;\n',
        'p3.js': '// SPDX-License-Identifier: Apache-2.0\nvar a=1;\n',
        'p4.js': '/**\n * lodash (c) JS Foundation, MIT\n */\nvar a=1;\n',
        'p5.js': '/*\n * Copyright (c) 2020 Own Person. Portions Copyright 2010 Other Corp.\n */\nvar a=1;\n',
        'p6.js': 'var x = 1\n'.repeat(120) + 'function f() {\n  // This borrows heavily from TraceKit (https://example.invalid)\n  return 1\n}\n',
        'own.js': '/*\n * Copyright (c) 2020 Own Person\n * SPDX-License-Identifier: MIT\n * @license pkg\n */\nvar deepClone = (c) => c; // (c) here is code\nfunction f(c) { return g(c) }\n',
        // Review 3's adversary: other spellings, a foreign holder before an own one, a public-domain statement.
        'p7.js': '// COPYRIGHT: 2010 Someone Else\nvar a=1;\n',
        'p8.js': '/* Copyright 2010 Evil Corp, after work by Own Person */\nvar a=1;\n',
        'p9.js': '/*\n * Placed in the public domain by Someone Else.\n */\nvar a=1;\n',
      }
      for (const [f, t] of Object.entries(files)) writeFileSync(join(pkg, f), t)
      const r = withScript(`process.stdout.write(JSON.stringify(m.foreignHeaders(${JSON.stringify(Object.keys(files).map((f) => join(pkg, f)))})))`)
      const flagged = JSON.parse(r.stdout) as [string, string[], number][]
      expect(flagged.map(([f]) => f)).toEqual(['pkg/p1.js', 'pkg/p2.js', 'pkg/p3.js', 'pkg/p4.js', 'pkg/p5.js', 'pkg/p6.js', 'pkg/p7.js', 'pkg/p8.js', 'pkg/p9.js'])
      expect(flagged.find(([f]) => f === 'pkg/p6.js')?.[2]).toBe(121) // past the first 80 lines too
      // A vendored copy keeps its own license file in its folder (the third pass: event-target-shim in react-native-webrtc); a code file
      // named like one (notice.js) is not a license file.
      mkdirSync(join(pkg, 'src', 'vendor', 'shim'), { recursive: true })
      writeFileSync(join(pkg, 'src', 'vendor', 'shim', 'index.js'), 'module.exports = 1\n')
      writeFileSync(join(pkg, 'src', 'vendor', 'shim', 'LICENSE'), 'MIT License\n\nCopyright (c) 2015 Someone Else')
      writeFileSync(join(pkg, 'src', 'notice.js'), 'module.exports = 2\n')
      const n = withScript(`process.stdout.write(JSON.stringify(m.nestedLicenses(${JSON.stringify([join(pkg, 'src', 'vendor', 'shim', 'index.js'), join(pkg, 'src', 'notice.js'), join(pkg, 'own.js')])})))`)
      expect(JSON.parse(n.stdout)).toEqual([['pkg/src/vendor/shim', ['LICENSE']]])
      // A license file of blank lines after "Copyright" is read at once (the third pass: it took 42 s with 800 of them).
      const h = withScript(`const t = Date.now(); const r = m.holdersOf('Copyright' + '\\n'.repeat(5000) + 'Copyright (c) 2020 Jane Roe'); process.stdout.write(JSON.stringify({ r, ms: Date.now() - t }))`)
      const held = JSON.parse(h.stdout) as { r: string[]; ms: number }
      expect(held.r).toEqual(['Jane Roe'])
      expect(held.ms).toBeLessThan(1000)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
})

// ---- the page's text: lists keep their lines (second review, finding 10) -------------------------------------------------------------------
describe('paragraphs', () => {
  test('running text flows; a list (names, "Key: value" fields) keeps its lines, in pieces a virtualized list can draw', () => {
    expect(paragraphs('Permission is hereby granted, free of charge,\nto any person obtaining a copy\n\nTHE SOFTWARE IS PROVIDED')).toEqual(['Permission is hereby granted, free of charge, to any person obtaining a copy', 'THE SOFTWARE IS PROVIDED'])
    // Apache-2.0's 4(a): two short lines, the second in capitals, are still a sentence (the third review's case).
    expect(paragraphs('(a) You must give any other recipients of the Work or\n    Derivative Works a copy of this License; and')).toEqual(['(a) You must give any other recipients of the Work or Derivative Works a copy of this License; and'])
    expect(paragraphs('Name: fft\nURL: https://example.invalid\nSecurity Critical: yes\nLicense: BSD-3-Clause')).toEqual(['Name: fft\nURL: https://example.invalid\nSecurity Critical: yes\nLicense: BSD-3-Clause'])
    const names = Array.from({ length: 50 }, (_, i) => `Person ${i} <p${i}@example.invalid>`)
    const parts = paragraphs(`# Names should be added to this file\n\n${names.join('\n')}`)
    expect(parts).toEqual(['# Names should be added to this file', names.slice(0, 24).join('\n'), names.slice(24, 48).join('\n'), names.slice(48).join('\n')])
  })
})

// ---- a release refuses an open item until a person allows it (second review, finding 2) -----------------------------------------------------
describe('--release', () => {
  test('a gap group not accepted fails the release check, and only that check; "in step" is printed only when all passes', () => {
    const list = { components: [], problems: [], look: [], drift: [], open: [], gaps: ['g: a thing. Not true yet. Closes with: x'], refused: ['a thing. Not true yet. Closes with: x'] }
    const r = withScript(`const list = ${JSON.stringify(list)}
process.stdout.write(JSON.stringify([m.report(list, [], { check: true, refresh: false, release: true }), m.report(list, [], { check: true, refresh: false }), m.report({ ...list, refused: [] }, [], { check: true, refresh: false, release: true })]))`)
    expect(JSON.parse(r.stdout.split('\n').at(-1) ?? '')).toEqual([1, 0, 0])
    expect(r.stderr).toContain('A release is refused: the page says "Each component is listed with its license", and that is not yet true for 1 thing(s)')
    expect(r.stderr).toContain('refused   a thing. Not true yet. Closes with: x')
    // Review 3, L4: a failing run does not say "in step" (two of the three runs pass).
    expect(r.stdout.split('\n').filter((l) => l.includes('in step'))).toHaveLength(2)
    // What build-release-apk.sh runs.
    expect(readFileSync(join(ROOT, 'scripts/build-release-apk.sh'), 'utf8')).toContain('make-notices.mjs" --check --android --release --apk "$1"')
  })

  test('an acceptance is "accepted": true with a digest as "covers", and "under": "policy" only where the listing policy applies', () => {
    const ok = { accepted: true, covers: '0123456789abcdef' }
    const r = withScript(`const ok = ${JSON.stringify(ok)}
process.stdout.write(JSON.stringify([
  m.acceptedProblem(ok),
  m.acceptedProblem({ ...ok, under: 'policy' }),
  m.acceptedProblem({ ...ok, accepted: 'true' }),
  m.acceptedProblem({ ...ok, accepted: false }),
  m.acceptedProblem({ ...ok, covers: 'ABCDEF0123456789' }),
  m.acceptedProblem({ ...ok, covers: undefined }),
  m.acceptedProblem({ ...ok, under: 'any-policy' }),
  m.acceptedProblem(null),
]))`)
    const [good, policy, ...bad] = JSON.parse(r.stdout) as (string | null)[]
    expect(good).toBeNull()
    expect(policy).toBeNull()
    for (const b of bad) expect(b).toContain('must be "accepted": true with "covers"')
  })
})

// ---- the APK itself (review 3, L1 and M1) ------------------------------------------------------------------------------------------------------
describe('the APK', () => {
  test('every file of it is in a known set: a font, a sound, a license file, a stray library or asset is refused; the shipped ones pass', () => {
    const r = withScript(`const fs = await import('node:fs')
const m0 = m.readManifest().m
const list = JSON.parse(fs.readFileSync(m.OUT, 'utf8'))
const shipped = m.zipEntries(fs.readFileSync(${JSON.stringify(join(ROOT, 'android/app/build/outputs/apk/debug/app-debug.apk'))})).map((e) => e.name)
const planted = ['assets/fonts/Planted.ttf', 'res/font/planted.otf', 'res/raw/ring.ogg', 'LICENSE', 'META-INF/NOTICE.txt', 'res/raw/third_party_licenses.txt', 'assets/data.json', 'lib/libtop.so', 'native/libx.so', 'stray.bin', 'res/raw/plant.txt', 'res/raw/oss_licenses.html', 'res/drawable/x.otc', 'res/raw/clip.webm', 'res/../assets/fonts/x.dat']
process.stdout.write(JSON.stringify({ shipped: m.apkFileProblems(shipped, m0, list.components), planted: m.apkFileProblems(planted, m0, list.components) }))`)
    const out = JSON.parse(r.stdout) as { shipped: string[]; planted: string[] }
    expect(out.shipped).toEqual([])
    expect(out.planted).toEqual([
      'the APK holds assets/fonts/Planted.ttf (fonts), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/font/planted.otf (fonts), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/raw/ring.ogg (sounds), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds LICENSE (notices), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds META-INF/NOTICE.txt (notices), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/raw/third_party_licenses.txt (notices), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds assets/data.json (assets), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds lib/libtop.so (libraries), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds native/libx.so (libraries), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds stray.bin, which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/raw/plant.txt (raw), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/raw/oss_licenses.html (notices), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/drawable/x.otc (fonts), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds res/raw/clip.webm (sounds), which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours',
      'the APK holds "res/../assets/fonts/x.dat", a path that leaves its folder: refused',
    ])
  })

  test('the list inside an APK must be the one this tree makes: notices.json\'s digest must be in the APK\'s bundle', () => {
    const DIGEST = (JSON.parse(readFileSync(join(ROOT, 'src/notices/notices.json'), 'utf8')) as { digest: string }).digest
    expect(DIGEST).toMatch(/^[0-9a-f]{64}$/u)
    const apk = (bundle: string) => {
      // A stored ZIP of one entry, as the ZIP reader's tests make them.
      const data = Buffer.from(bundle)
      const n = Buffer.from('assets/index.android.bundle')
      const crc = zlibCrc32(data)
      const local = Buffer.alloc(30)
      local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt32LE(crc, 14); local.writeUInt32LE(data.length, 18); local.writeUInt32LE(data.length, 22); local.writeUInt16LE(n.length, 26)
      const c = Buffer.alloc(46)
      c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE(20, 4); c.writeUInt16LE(20, 6); c.writeUInt32LE(crc, 16); c.writeUInt32LE(data.length, 20); c.writeUInt32LE(data.length, 24); c.writeUInt16LE(n.length, 28)
      const end = Buffer.alloc(22)
      end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(1, 8); end.writeUInt16LE(1, 10); end.writeUInt32LE(46 + n.length, 12); end.writeUInt32LE(30 + n.length + data.length, 16)
      return Buffer.concat([local, n, data, c, n, end]).toString('base64')
    }
    const r = withScript(`process.stdout.write(JSON.stringify([
  m.apkListProblem(Buffer.from(${JSON.stringify(apk(`x"digest":"${DIGEST}"y`))}, 'base64'), ${JSON.stringify(DIGEST)}, 'new.apk') ?? null,
  m.apkListProblem(Buffer.from(${JSON.stringify(apk(`x"digest":"${'0'.repeat(64)}"y`))}, 'base64'), ${JSON.stringify(DIGEST)}, 'old.apk') ?? null,
]))`)
    expect(JSON.parse(r.stdout)).toEqual([null, expect.stringContaining('the open-source list inside old.apk is not the one this tree makes')])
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
