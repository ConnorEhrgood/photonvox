#!/usr/bin/env node
// The app's open-source notices (Settings, "Open-source notices"), made from what the app really ships. Nobody types them: this script
// writes src/notices/notices.json, and __tests__/notices.test.tsx fails when that file is not what the script would write.
//
//   node scripts/make-notices.mjs                     write src/notices/notices.json
//   node scripts/make-notices.mjs --check             write nothing; exit 1 when the file is not what this script would write
//   node scripts/make-notices.mjs --android [--apk <apk>]
//                                                     first ask Gradle again and read the APK, and write notices/android.json too
//   node scripts/make-notices.mjs --check --android [--apk <apk>]    the same comparison, for both files
//
// What ships, and where each line of the list comes from:
//   1. The JavaScript bundle. Metro bundles the app as the release build does (react-native bundle, android, --dev false) into a
//      temporary folder. Every npm package a module of that bundle comes from is listed: name and version (its package.json), its
//      license id (package.json "license"), and the text of its own LICENSE, LICENCE, COPYING, NOTICE and THIRD-PARTY-NOTICES files (and
//      the file a "SEE LICENSE IN <file>" names). A package with a license id but no license file (none, or a NOTICE only) also gets the
//      standard text of that license (notices/licenses/<id>.txt) and says so ("standard text").
//   2. Android: notices/android.json, which --android writes (it needs the Android toolchain, scripts/toolchain.sh, and Gradle's cache;
//      it builds nothing): the external modules on the release runtime classpath (Gradle, through the read-only task in
//      scripts/notices-classpath.gradle) of both releases the app can be built as: with push (the dependencies build.gradle adds when
//      google-services.json exists, whether or not that file is on this machine) and without it; a module the two carry at different
//      versions is listed at both, and each artifact says which builds carry it. Each module with the
//      licenses its POM (or a parent POM) names, the NOTICE and third_party_licenses files inside it and the native libraries (.so) it
//      carries; the Gradle projects (the autolinked npm packages' Android code); and the native libraries the app's own build makes,
//      each with the npm package whose CMake project it is. Every .so in the APK (--apk, by default the debug APK), in every ABI it
//      has, must be accounted for. A license named in a POM gets the standard text once (Apache-2.0, MIT); one this script cannot map
//      is listed by the POM's own name, with the POM's words and address as its only text, and the script names it as such.
//   3. The icons: Material Design Icons, whose paths src/ui/icons.ts and scripts/photon-app-icons.mjs carry (their headers name the
//      version and the license). make-icons.mjs draws every icon picture the APK holds from those two files.
//   4. The code inside: notices/upstream/manifest.json names, from evidence, the other projects compiled into each native library
//      (WebRTC's BoringSSL, Opus, ...; React Native's folly, boost, ...) and copied into bundled JavaScript files, with their own license
//      texts, fetched once by a person and committed beside it (notices/upstream/FETCHING.md); a project's own LICENSE also stands in for
//      a standard text where the metadata had no copyright line. It is checked for drift: a .so of the APK it does not account for, a
//      library at another version than the one it was made for, a text that is not the file fetched, a bundled file with another
//      author's notice it does not name. An item it marks "open" (no license text could be had) is listed and named loudly, not dropped.
//      notices/android.json records the sha256 of what it was made from (ANDROID_INPUTS) and a digest of itself: --check fails when an
//      input changed or the file was edited. build-release-apk.sh refuses a release unless --check --android passes on its APK.
// A component with no license found is never dropped: it is written into the list with the license "NOT FOUND", the script says so
// loudly, and it exits 1 (so --check, and the test, fail).
// It also names, without failing, every license that is not a plain permissive one (PERMISSIVE below) and every component whose only
// text is its POM's name and address: a person decides about those.
// Standard texts (notices/licenses/): Apache-2.0 as Debian ships it (/usr/share/common-licenses), MIT in its usual words (the body of
// react-native's own LICENSE) without a copyright line. The output is sorted and holds no dates and no paths of this machine.
// What the metadata cannot see (code compiled INTO a prebuilt native library, or copied into a file) comes from part 4, a person's work.

import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { inflateRawSync } from 'node:zlib'

const HERE = dirname(fileURLToPath(import.meta.url))
export const ROOT = resolve(HERE, '..')
export const OUT = join(ROOT, 'src/notices/notices.json')
export const ANDROID_JSON = join(ROOT, 'notices/android.json')
export const LICENSES = join(ROOT, 'notices/licenses')
export const UPSTREAM = join(ROOT, 'notices/upstream')
export const MANIFEST = join(UPSTREAM, 'manifest.json')
const REPO = resolve(ROOT, '../..')
export const NOT_FOUND = 'NOT FOUND'

class NoticeError extends Error {}
const fail = (m) => {
  throw new NoticeError(`make-notices: ${m}`)
}
const rel = (p) => relative(ROOT, p).split(sep).join('/')
const sha = (s) => createHash('sha256').update(s).digest('hex').slice(0, 16)
/** Line ends made \n, no trailing spaces on a line, no blank lines at either end. */
export const tidy = (s) => s.replace(/\r\n?/gu, '\n').replace(/[ \t]+$/gmu, '').replace(/^\n+|\s+$/gu, '')
const words = (s) => s.replace(/\s+/gu, ' ').trim()
const byName = (a, b) => (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : a.name.toLowerCase() > b.name.toLowerCase() ? 1 : a.version < b.version ? -1 : a.version > b.version ? 1 : 0)

// ---- standard texts --------------------------------------------------------------------------------------------------------------------
export function standardTexts() {
  const out = {}
  for (const f of readdirSync(LICENSES).filter((x) => x.endsWith('.txt')).sort()) out[f.slice(0, -4)] = tidy(readFileSync(join(LICENSES, f), 'utf8'))
  return out
}
/** True when a license file inside a package says the same as a standard text (Apache-2.0 also without its appendix). */
function isStandard(text, std) {
  const w = words(text)
  if (w === words(std)) return true
  const end = 'END OF TERMS AND CONDITIONS'
  return std.includes(end) && w === words(std.slice(0, std.indexOf(end) + end.length))
}

// ---- 1. the JavaScript bundle ------------------------------------------------------------------------------------------------------------
/** Every source file of the release bundle, from Metro's source map. */
export function bundleSources() {
  const dir = mkdtempSync(join(tmpdir(), 'pv-notices-'))
  try {
    const env = { ...process.env }
    // As the Gradle build runs Metro, not as a test runner would (NODE_ENV=test can change what Babel adds).
    delete env.NODE_ENV
    delete env.BABEL_ENV
    const bundle = join(dir, 'index.android.bundle')
    const r = spawnSync(
      process.execPath,
      [join(ROOT, 'node_modules/react-native/cli.js'), 'bundle', '--platform', 'android', '--dev', 'false', '--minify', 'false', '--entry-file', 'index.js',
        '--bundle-output', bundle, '--sourcemap-output', `${bundle}.map`, '--max-workers', '2'],
      { cwd: ROOT, env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 },
    )
    if (r.status !== 0) fail(`Metro could not bundle the app:\n${r.stderr || r.stdout}`)
    const map = JSON.parse(readFileSync(`${bundle}.map`, 'utf8'))
    return Array.isArray(map.sections) ? map.sections.flatMap((s) => s.map.sources) : map.sources
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
}

/** The npm package folders the bundle's files come from (a nested node_modules is its own package). The app's and the repo's own code is not listed. */
export function bundledPackages(sources) {
  const dirs = new Set()
  for (const s of sources) {
    if (s === '__prelude__') continue // Metro's own first line of the bundle
    const abs = resolve(ROOT, s)
    const i = abs.lastIndexOf(`${sep}node_modules${sep}`)
    if (i < 0) {
      const inRepo = !relative(REPO, abs).startsWith('..')
      if (!inRepo) fail(`a bundled file is neither the app's, the repo's nor an npm package's: ${s}`)
      continue
    }
    const rest = abs.slice(i + 14).split(sep)
    const name = rest[0].startsWith('@') ? `${rest[0]}/${rest[1]}` : rest[0]
    dirs.add(abs.slice(0, i + 14) + name.split('/').join(sep))
  }
  return [...dirs]
}

const LICENSE_FILE = /^(?:licen[cs]e|copying|notice|third[-_ ]?party[-_ ]?(?:notices?|licen[cs]es?))(?:[-._][\w.-]*)?$/iu
const NOTICE_ONLY = /^(?:notice|third[-_ ]?party)/iu
/** LICENSE before NOTICE and third-party notices, then by name. */
const fileOrder = (a, b) => {
  const k = (f) => (NOTICE_ONLY.test(f) ? 1 : 0)
  return k(a) - k(b) || (a < b ? -1 : a > b ? 1 : 0)
}
/** Licenses that ask only for their notice (no source, no same-license rule). Anything else is named for a person to look at. */
export const PERMISSIVE = new Set(['MIT', 'ISC', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', '0BSD', 'Zlib', 'CC0-1.0', 'Unlicense', 'BlueOak-1.0.0', 'BSL-1.0', 'NCSA', 'IJG'])
/** Exceptions that only widen a permissive license (LLVM's lets compiled code carry no notice). */
const PERMISSIVE_EXCEPTIONS = new Set(['LLVM-exception'])
/** True when every id of an SPDX expression (AND, OR, WITH, parentheses) is permissive. */
export const permissive = (expr) =>
  expr.replace(/[()]/gu, ' ').split(/\s+(?:AND|OR)\s+|,\s*/u).map((x) => x.trim()).filter((x) => x !== '').every((x) => {
    const [id, exception] = x.split(/\s+WITH\s+/u)
    return PERMISSIVE.has(id ?? '') && (exception === undefined || PERMISSIVE_EXCEPTIONS.has(exception))
  })

/** A package.json's license, as an SPDX expression: "license" (a string, or the old { type }), or the old "licenses" array. */
export function licenseOf(pkg) {
  if (typeof pkg.license === 'string' && pkg.license.trim() !== '') return pkg.license.trim()
  if (pkg.license !== null && typeof pkg.license === 'object' && typeof pkg.license.type === 'string') return pkg.license.type
  if (Array.isArray(pkg.licenses) && pkg.licenses.length > 0) return pkg.licenses.map((l) => (typeof l === 'string' ? l : l.type)).join(' OR ')
  return undefined
}

/** One npm package: [component, its texts]. */
export function npmComponent(dir, std) {
  const pkg = JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8'))
  let id = licenseOf(pkg)
  const files = readdirSync(dir).filter((f) => LICENSE_FILE.test(f) && statSync(join(dir, f)).isFile())
  // "SEE LICENSE IN <file>": the license is that file.
  const seeIn = id === undefined ? null : /^SEE LICENSE IN (.+)$/iu.exec(id)
  if (seeIn !== null) {
    const named = (seeIn[1] ?? '').trim()
    if (!existsSync(join(dir, named))) fail(`${pkg.name}: "SEE LICENSE IN ${named}", and there is no such file`)
    if (!files.includes(named)) files.push(named)
    id = `SEE LICENSE IN ${named}`
  }
  files.sort(fileOrder)
  const texts = {}
  const from = []
  // A license id with a standard text and no license file of its own (none, or only a NOTICE): the standard text comes first.
  const ownLicense = files.some((f) => !NOTICE_ONLY.test(f))
  if (!ownLicense && id !== undefined && std[id] !== undefined) {
    texts[id] = std[id]
    from.push('standard text')
  }
  if (files.length > 0) {
    const text = files.map((f) => tidy(readFileSync(join(dir, f), 'utf8'))).filter((t) => t !== '').join('\n\n')
    if (text === '') fail(`${pkg.name}: its license files are empty`)
    texts[`npm:${pkg.name}@${pkg.version}:${sha(text)}`] = text
    from.push(files.join(', '))
  }
  const c = { name: pkg.name, version: pkg.version, license: id ?? NOT_FOUND, kind: 'npm', from: from.length > 0 ? from.join(' + ') : NOT_FOUND, texts: Object.keys(texts) }
  return [c, texts]
}

// ---- 2. Android ---------------------------------------------------------------------------------------------------------------------------
/** The licenses a POM names, mapped to the standard texts this script has. */
const POM_LICENSES = [
  [/^(?:the )?apache(?: software)? license,? (?:version )?2\.0$|^apache[- ]2(?:\.0)?$/iu, /apache\.org\/licenses\/LICENSE-2\.0/u, 'Apache-2.0'],
  [/^(?:the )?mit(?: license)?$/iu, /opensource\.org\/licenses\/MIT$/u, 'MIT'],
]
/** The license's name decides; its address only when the POM gives no name. */
export function pomLicenseId(l) {
  const name = words(l.name ?? '')
  for (const [byName, byUrl, id] of POM_LICENSES) if (name !== '' ? byName.test(name) : l.url !== undefined && byUrl.test(l.url.trim())) return id
  return undefined
}

/** One Maven artifact: [component, its texts]. */
export function mavenComponent(a, std, fileTexts = {}) {
  const texts = {}
  const ids = []
  let unmapped = false
  for (const l of a.pom) {
    const id = pomLicenseId(l)
    if (id !== undefined && std[id] !== undefined) {
      ids.push(id)
      texts[id] = std[id]
    } else {
      // A license this script does not know: its own words from the POM stand as its name and its text.
      const text = [l.name, l.url].filter((x) => x !== undefined && x !== '').join('\n')
      ids.push(l.name ?? l.url ?? NOT_FOUND)
      unmapped = true
      texts[`pom:${sha(text)}`] = text
    }
  }
  // A file inside the artifact; the same words in several artifacts (Google's third_party_licenses.txt) are kept once.
  for (const f of a.files) texts[`file:${sha(fileTexts[f.text] ?? fail(`android.json: no text ${f.text}`))}`] = fileTexts[f.text]
  const c = { name: a.id, version: a.version, license: ids.length > 0 ? ids.join(', ') : NOT_FOUND, kind: 'maven', from: a.pom.length > 0 ? (a.pomFrom === '' ? 'POM' : `parent POM ${a.pomFrom}`) : NOT_FOUND, texts: Object.keys(texts) }
  if (a.libs.length > 0) c.libs = a.libs
  // In one of the two releases only (with push, or without it): the data says which; the page lists both.
  if (a.builds !== undefined && a.builds.length === 1) c.builds = a.builds
  if (unmapped) c.pomOnly = true // a license named by the POM alone: its text is the POM's words, and the script says so
  return [c, texts]
}

// A small, strict ZIP reader (AAR, JAR and APK files): the names of the entries, and one entry's bytes. Stored and deflated entries only.
// Strict on purpose: the end record must end exactly at the end of the file (so a fake one in a comment cannot hide the real entries),
// every entry must lie inside the archive and agree with its local header, the CRC-32 of what is read must match, and nothing inflates
// past MAX_ENTRY. ZIP64 archives are refused with a clear error (no artifact this app ships needs one).
export const MAX_ENTRY = 64 * 1024 * 1024
const crcTable = (() => {
  const t = new Uint32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    t[n] = c >>> 0
  }
  return t
})()
export function crc32(buf) {
  let c = 0xffffffff
  for (let i = 0; i < buf.length; i++) c = crcTable[(c ^ buf[i]) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}
export function zipEntries(buf, what = 'zip file') {
  // The end record is the one whose comment runs exactly to the end of the file. Two such (a forged one inside the real one's comment)
  // are refused: which one is meant cannot be told, and a reader that takes the last one can be shown other entries.
  const ends = []
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 22 - 65535); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50 && i + 22 + buf.readUInt16LE(i + 20) === buf.length) ends.push(i)
  }
  if (ends.length === 0) fail(`${what}: no ZIP end record at the end of the file`)
  if (ends.length > 1) fail(`${what}: ${ends.length} ZIP end records fit the end of the file (one hides in another's comment)`)
  const eocd = ends[0]
  if (eocd >= 20 && buf.readUInt32LE(eocd - 20) === 0x07064b50) fail(`${what}: a ZIP64 archive, which this reader refuses`)
  const disk = buf.readUInt16LE(eocd + 4)
  const count = buf.readUInt16LE(eocd + 10)
  const total = buf.readUInt16LE(eocd + 8)
  const cdSize = buf.readUInt32LE(eocd + 12)
  let at = buf.readUInt32LE(eocd + 16)
  if (count === 0xffff || cdSize === 0xffffffff || at === 0xffffffff) fail(`${what}: a ZIP64 archive, which this reader refuses`)
  if (disk !== 0 || total !== count) fail(`${what}: a multi-part archive, which this reader refuses`)
  if (at + cdSize > eocd) fail(`${what}: the central directory runs past its end record`)
  const cdStart = at
  const out = []
  for (let n = 0; n < count; n++) {
    if (at + 46 > eocd || buf.readUInt32LE(at) !== 0x02014b50) fail(`${what}: central directory entry ${n} is broken`)
    const flags = buf.readUInt16LE(at + 8)
    const method = buf.readUInt16LE(at + 10)
    const crc = buf.readUInt32LE(at + 16)
    const size = buf.readUInt32LE(at + 20)
    const length = buf.readUInt32LE(at + 24)
    const nameLength = buf.readUInt16LE(at + 28)
    const extra = buf.readUInt16LE(at + 30)
    const comment = buf.readUInt16LE(at + 32)
    const local = buf.readUInt32LE(at + 42)
    if (size === 0xffffffff || length === 0xffffffff || local === 0xffffffff) fail(`${what}: a ZIP64 entry, which this reader refuses`)
    if (flags & 1) fail(`${what}: an encrypted entry`)
    const name = buf.toString('utf8', at + 46, at + 46 + nameLength)
    if (local + 30 > cdStart) fail(`${what}: ${name} starts outside the archive's data`)
    if (buf.readUInt32LE(local) !== 0x04034b50) fail(`${what}: ${name} has no local header where the directory says`)
    const start = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28)
    if (start + size > cdStart) fail(`${what}: ${name} says it is ${size} bytes, which runs past the archive's data`)
    out.push({ name, method, size, length, crc, start })
    at += 46 + nameLength + extra + comment
  }
  return out
}
export function zipRead(buf, e) {
  const data = buf.subarray(e.start, e.start + e.size)
  if (e.length > MAX_ENTRY) fail(`zip entry ${e.name}: ${e.length} bytes is more than this reader inflates`)
  let out
  if (e.method === 0) out = data
  else if (e.method === 8) out = inflateRawSync(data, { maxOutputLength: MAX_ENTRY })
  else return fail(`zip entry ${e.name}: compression ${e.method} is not read here`)
  if (out.length !== e.length) fail(`zip entry ${e.name}: ${out.length} bytes, the directory says ${e.length}`)
  if (crc32(out) !== e.crc) fail(`zip entry ${e.name}: its CRC-32 does not match`)
  return out
}

// Google's artifacts carry the licenses of what they bundle in third_party_licenses.txt (the .json beside it is only an index into it).
const NOTICE_ENTRY = /(?:^|\/)(?:NOTICE|LICEN[CS]E|COPYING|third_party_licenses)(?:\.txt|\.md)?$/iu
/** NOTICE and license files inside an artifact (also inside an AAR's classes.jar and libs/*.jar) that are not a standard text, and its .so files. */
export function artifactContents(file, abis, std) {
  const what = file.split(sep).pop()
  const files = []
  const libs = []
  const scan = (buf, prefix) => {
    for (const e of zipEntries(buf, prefix === '' ? what : `${what}!${prefix}`)) {
      if (e.name.endsWith('/')) continue
      const so = /^jni\/([^/]+)\/([^/]+\.so)$/u.exec(e.name)
      if (prefix === '' && so !== null && abis.includes(so[1] ?? '')) libs.push(so[2] ?? '')
      else if (prefix === '' && /^(?:classes\.jar|libs\/[^/]+\.jar)$/u.test(e.name)) scan(zipRead(buf, e), `${e.name}!`)
      else if (NOTICE_ENTRY.test(e.name)) {
        const text = tidy(zipRead(buf, e).toString('utf8'))
        if (text !== '' && !Object.values(std).some((s) => isStandard(text, s))) files.push({ path: prefix + e.name, text })
      }
    }
  }
  scan(readFileSync(file), '')
  return { files: files.sort((a, b) => (a.path < b.path ? -1 : 1)), libs: [...new Set(libs)].sort() }
}

/** The POM of group:module:version in Gradle's cache, and the first one up its parents that names licenses. */
export function pomLicenses(coord, cache) {
  const tag = (x, t) => {
    const m = new RegExp(`<${t}>([\\s\\S]*?)</${t}>`, 'u').exec(x)
    return m === null ? undefined : m[1].trim()
  }
  let at = coord
  for (let depth = 0; depth < 8; depth++) {
    const [g, a, v] = at.split(':')
    const d = join(cache, g, a, v)
    const pom = existsSync(d) ? readdirSync(d).sort().map((h) => join(d, h, `${a}-${v}.pom`)).find((f) => existsSync(f)) : undefined
    if (pom === undefined) fail(`no POM for ${at} in Gradle's cache`)
    const x = readFileSync(pom, 'utf8').replace(/<!--[\s\S]*?-->/gu, '')
    const block = tag(x, 'licenses')
    if (block !== undefined) {
      const one = (x) => (x === undefined ? undefined : words(x))
      const pomLicenses = [...block.matchAll(/<license>([\s\S]*?)<\/license>/gu)].map((m) => ({ name: one(tag(m[1], 'name')), url: one(tag(m[1], 'url')) }))
      return { pom: pomLicenses.map((l) => Object.fromEntries(Object.entries(l).filter(([, v]) => v !== undefined))), pomFrom: at === coord ? '' : at }
    }
    const parent = tag(x, 'parent')
    if (parent === undefined) return { pom: [], pomFrom: '' }
    at = `${tag(parent, 'groupId')}:${tag(parent, 'artifactId')}:${tag(parent, 'version')}`
  }
  return { pom: [], pomFrom: '' }
}

/** The npm package a folder belongs to (the last node_modules/<name> in its path). */
function npmOf(path) {
  const i = path.lastIndexOf(`${sep}node_modules${sep}`)
  if (i < 0) return undefined
  const rest = path.slice(i + 14).split(sep)
  return rest[0].startsWith('@') ? `${rest[0]}/${rest[1]}` : rest[0]
}

/** Which npm package's CMake project makes a native library the app's own build compiles (lib<name>.so). */
function builtFrom(lib, androidDir) {
  const name = lib.replace(/^lib/u, '').replace(/\.so$/u, '')
  // The autolinked libraries: the generated CMake file names each one beside the npm package folder it is built from.
  const auto = join(androidDir, 'app/build/generated/autolinking/src/main/jni/Android-autolinking.cmake')
  if (existsSync(auto)) {
    const text = readFileSync(auto, 'utf8')
    for (const m of text.matchAll(/add_subdirectory\("([^"]+)"[^)]*\)\s*\n\s*list\(APPEND AUTOLINKED_LIBRARIES ([\w-]+)\)/gu)) {
      if (m[2] === name) return npmOf(resolve(m[1] ?? ''))
    }
  }
  // The app's own library (appmodules): React Native's default app CMake project.
  const app = join(ROOT, 'node_modules/react-native/ReactAndroid/cmake-utils/default-app-setup/CMakeLists.txt')
  if (existsSync(app) && new RegExp(`^\\s*project\\(\\s*${name}\\s*\\)`, 'mu').test(readFileSync(app, 'utf8'))) return 'react-native'
  return undefined
}

/**
 * What build.gradle adds to the app when google-services.json exists (push): the release build has it (scripts/build-release-apk.sh
 * stops without that file unless told to leave push out), so the list has it too, on any machine.
 */
export function pushDependencies(gradle) {
  const deps = gradle.slice(gradle.indexOf('\ndependencies {'))
  const at = deps.indexOf('if (firebaseConfigured) {')
  if (at < 0) fail('build.gradle: no "if (firebaseConfigured) {" in its dependencies, so the list cannot know what push adds')
  const block = deps.slice(at, deps.indexOf('\n    }', at))
  const out = [...block.matchAll(/^\s*implementation\s+(platform\()?\(?"([^"]+)"\)?\)?\s*$/gmu)].map((m) => (m[1] === undefined ? m[2] : `${m[2]}@platform`))
  if (out.length === 0) fail('build.gradle: the push block adds no dependency this script can read')
  return out
}

/** Ask Gradle and read the APK: the content of notices/android.json. */
/** The files the Android half of the list is made from: android.json records their sha256, and --check fails when one changed since. */
export const ANDROID_INPUTS = ['package-lock.json', 'android/app/build.gradle', 'android/build.gradle', 'android/gradle.properties', 'android/settings.gradle', 'notices/upstream/manifest.json']
export const inputsNow = () => Object.fromEntries(ANDROID_INPUTS.map((f) => [f, existsSync(join(ROOT, f)) ? createHash('sha256').update(readFileSync(join(ROOT, f))).digest('hex') : 'missing']))

/** Ask Gradle and read the APK: the content of notices/android.json. */
export function androidInputs(apk) {
  const androidDir = join(ROOT, 'android')
  const push = pushDependencies(readFileSync(join(androidDir, 'app/build.gradle'), 'utf8'))
  const tools = spawnSync('bash', [join(ROOT, 'scripts/toolchain.sh')], { encoding: 'utf8' })
  if (tools.status !== 0) fail(`no Android toolchain: ${tools.stderr.trim()}`)
  const env = { ...process.env }
  for (const m of tools.stdout.matchAll(/(JAVA_HOME|ANDROID_HOME)=(\S+)/gu)) env[m[1]] = (m[2] ?? '').replace(/\\(.)/gu, '$1')
  const g = spawnSync('./gradlew', ['--offline', '-q', '--init-script', join(ROOT, 'scripts/notices-classpath.gradle'), `-PpvNoticesPush=${push.join(',')}`, ':app:pvNoticesClasspath'], { cwd: androidDir, env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  if (g.status !== 0) fail(`Gradle could not list the release runtime classpaths:\n${g.stderr}`)
  if (!existsSync(apk)) fail(`no APK at ${rel(apk)}: build one first (cd android && ./gradlew assembleDebug), or name one with --apk`)
  const apkSo = zipEntries(readFileSync(apk), rel(apk)).map((e) => /^lib\/([^/]+)\/([^/]+\.so)$/u.exec(e.name)).filter((m) => m !== null)
  // Every ABI the project builds and every ABI the APK holds (a build may have been asked for more with -P).
  const props = readFileSync(join(androidDir, 'gradle.properties'), 'utf8')
  const abis = [...new Set([...(/^reactNativeArchitectures=(.+)$/mu.exec(props)?.[1] ?? '').split(','), ...apkSo.map((m) => m[1])].map((x) => (x ?? '').trim()).filter((x) => x !== ''))].sort()
  if (abis.length === 0) fail('gradle.properties names no reactNativeArchitectures')
  const cache = join(process.env.GRADLE_USER_HOME ?? join(homedir(), '.gradle'), 'caches/modules-2/files-2.1')
  const std = standardTexts()
  // The two releases the app can be built as: with push (the default) and without it (--without-push). The list is what either carries;
  // a module the two carry at different versions is listed at both.
  const BUILDS = ['nopush', 'push']
  const modules = new Map() // "<id>@<version>" -> { id, version, file, builds }
  const perBuild = new Map(BUILDS.map((b) => [b, new Map()]))
  const projects = new Map()
  for (const line of g.stdout.split('\n')) {
    const m = /^PVN-MODULE (\S+) (\S+):(\S+):(\S+) (.+)$/u.exec(line)
    if (m !== null) {
      const [, build, group, module, version, file] = m
      const id = `${group}:${module}`
      const seen = perBuild.get(build)
      if (seen === undefined) fail(`Gradle named an unknown build ${build}`)
      if (seen.has(id) && seen.get(id) !== version) fail(`${id} is on the ${build} classpath at two versions`)
      seen.set(id, version)
      const key = `${id}@${version}`
      if (!modules.has(key)) modules.set(key, { id, version, file, builds: new Set() })
      modules.get(key).builds.add(build)
      continue
    }
    const p = /^PVN-PROJECT (\S+) (\S+) (.+)$/u.exec(line)
    if (p !== null) {
      const npm = npmOf(p[3] ?? '')
      if (npm === undefined) fail(`the Gradle project ${p[2]} is not an npm package's Android code (${rel(p[3] ?? '')})`)
      projects.set(p[2], npm)
      continue
    }
    const o = /^PVN-OTHER (\S+) (.+)$/u.exec(line)
    if (o !== null) fail(`the ${o[1]} release classpath has a file that is neither a Maven module nor a project (${o[2]}): this script cannot tell its license`)
  }
  for (const b of BUILDS) if (perBuild.get(b).size === 0) fail(`Gradle listed no modules for the ${b} release`)
  const texts = {}
  const artifacts = [...modules.values()].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : a.version < b.version ? -1 : 1)).map(({ id, version, file, builds }) => {
    const { files, libs } = artifactContents(file, abis, std)
    for (const f of files) texts[sha(f.text)] = f.text
    return { id, version, builds: BUILDS.filter((b) => builds.has(b)), ...pomLicenses(`${id}:${version}`, cache), files: files.map((f) => ({ path: f.path, text: sha(f.text) })), libs }
  })
  const apkLibs = [...new Set(apkSo.map((m) => m[2]))].sort()
  const fromArtifacts = new Set(artifacts.flatMap((a) => a.libs))
  const built = apkLibs.filter((l) => !fromArtifacts.has(l)).map((lib) => ({ lib, npm: builtFrom(lib, androidDir) ?? NOT_FOUND }))
  return {
    note: 'GENERATED by scripts/make-notices.mjs --android from Gradle (the release runtime classpaths with and without push) and the APK. Do not edit.',
    inputs: inputsNow(),
    abis,
    push,
    projects: [...projects].sort(([a], [b]) => (a < b ? -1 : 1)).map(([gradle, npm]) => ({ gradle, npm })),
    built,
    apkLibs,
    artifacts,
    texts: Object.fromEntries(Object.keys(texts).sort().map((k) => [k, texts[k]])),
  }
}

/** notices/android.json as text. Its last field is a digest of the rest, so a hand edit is found (androidProblems). */
export function renderAndroid(a) {
  const line = (x) => `    ${JSON.stringify(x)}`
  const list = (xs) => (xs.length === 0 ? '[]' : `[\n${xs.map(line).join(',\n')}\n  ]`)
  const texts = Object.entries(a.texts).map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n')
  const body = `{\n  "note": ${JSON.stringify(a.note)},\n  "inputs": ${JSON.stringify(a.inputs)},\n  "abis": ${JSON.stringify(a.abis)},\n  "push": ${JSON.stringify(a.push)},\n  "projects": ${list(a.projects)},\n  "built": ${list(a.built)},\n  "apkLibs": ${JSON.stringify(a.apkLibs)},\n  "artifacts": ${list(a.artifacts)},\n  "texts": {${texts === '' ? '' : `\n${texts}\n  `}}`
  return `${body},\n  "digest": ${JSON.stringify(sha(body))}\n}\n`
}

/** Why notices/android.json cannot be trusted as it is: edited by hand, or made from inputs that have changed since. */
export function androidProblems(text) {
  let a
  try {
    a = JSON.parse(text)
  } catch {
    return ['notices/android.json is not JSON']
  }
  const out = []
  if (renderAndroid(a) !== text) out.push('notices/android.json was changed by hand (its digest does not match): make it again with --android')
  const now = inputsNow()
  for (const f of ANDROID_INPUTS) if ((a.inputs ?? {})[f] !== now[f]) out.push(`${f} changed after notices/android.json was made: run node scripts/make-notices.mjs --android`)
  return out
}

// ---- 3. the icons -------------------------------------------------------------------------------------------------------------------------
export function iconComponent(std) {
  const found = []
  for (const f of ['src/ui/icons.ts', 'scripts/photon-app-icons.mjs']) {
    const head = readFileSync(join(ROOT, f), 'utf8').split('\n').slice(0, 40).join('\n')
    const license = /Material Design Icons \(Pictogrammers, ([\w.-]+);/u.exec(head)?.[1]
    const version = /@mdi\/js (\d+\.\d+\.\d+)/u.exec(head)?.[1]
    if (license === undefined || version === undefined) fail(`${f}: its header does not say which Material Design Icons it holds and under which license`)
    found.push({ f, license, version })
  }
  if (new Set(found.map((x) => `${x.license} ${x.version}`)).size !== 1) fail(`the icon sources name different versions or licenses: ${JSON.stringify(found)}`)
  const { license, version } = found[0]
  const texts = std[license] === undefined ? {} : { [license]: std[license] }
  return [{ name: '@mdi/js', version, license, kind: 'icons', from: std[license] === undefined ? NOT_FOUND : 'standard text', texts: Object.keys(texts) }, texts]
}

// ---- 4. code from other projects inside what ships (notices/upstream) -------------------------------------------------------------------
// A prebuilt native library, or a file of an npm package, can hold another project's code that no package metadata names: WebRTC's library
// holds BoringSSL, Opus and more; React Native's holds folly and boost. notices/upstream/manifest.json says, from evidence (FETCHING.md),
// which projects are inside which library, with their license texts fetched once by a person and committed beside it (so this script stays
// offline). It also says for which version of each library it was made, and which library of the APK belongs to which component: a library
// it does not account for, or a library whose version moved, is a problem until a person looks again.

/** Header lines that credit someone else than the package itself (a copied file keeps its author's notice). */
const FOREIGN = /Copyright\s*(?:\(c\)|\(C\)|©)\s*\S|Copyright\s+(?:\d{4}|[A-Z][\w-]*[a-z])|@copyright\b|[Ll]icensed\s+under\b|-licensed\b/u
/** The comment block a file starts with (after a shebang or 'use strict'), as text. */
export function headerComment(text) {
  const lines = text.replace(/\r\n?/gu, '\n').split('\n')
  const out = []
  let i = 0
  while (i < lines.length && (/^\s*$/u.test(lines[i]) || /^#!/u.test(lines[i]) || /^\s*['"]use strict['"];?\s*$/u.test(lines[i]))) i++
  if (/^\s*\/\*/u.test(lines[i] ?? '')) {
    for (; i < lines.length; i++) {
      out.push(lines[i])
      if (lines[i].includes('*/')) break
    }
  } else {
    for (; i < lines.length && /^\s*\/\//u.test(lines[i]); i++) out.push(lines[i])
  }
  return tidy(out.map((l) => l.replace(/^\s*\/\*\*?\s?|\s*\*\/\s*$|^\s*\*\s?|^\s*\/\/\s?/gu, '')).join('\n'))
}
/** The comment around line i of a file (a run of line comments, or the block comment that holds it), as text. */
export function commentBlockAt(text, i) {
  const lines = text.replace(/\r\n?/gu, '\n').split('\n')
  const isLine = (l) => /^\s*\/\//u.test(l ?? '')
  let from = i
  let to = i
  if (isLine(lines[i])) {
    while (from > 0 && isLine(lines[from - 1])) from--
    while (to < lines.length - 1 && isLine(lines[to + 1])) to++
  } else {
    while (from > 0 && !lines[from].includes('/*')) from--
    while (to < lines.length - 1 && !lines[to].includes('*/')) to++
  }
  return tidy(lines.slice(from, to + 1).map((l) => l.replace(/^\s*\/\*\*?\s?|\s*\*\/\s*$|^\s*\*\s?|^\s*\/\/\s?/gu, '')).join('\n'))
}
/** The copyright holders a license text names: its "Copyright ..." lines, the "(c)", the years and "present" taken off. */
export function holdersOf(text) {
  return [...text.matchAll(/^\s*Copyright\s*(?:\(c\)|©)?\s*(?:[\d\s,-]+(?:present)?[\s,]*)?(.+?)\s*$/gimu)].map((m) => words(m[1] ?? '')).filter((h) => h.length > 3)
}
/** A package's own copyright holders: those its own license files name, and those of a license file the manifest gives it (extra). */
function ownHolders(dir, extra = []) {
  const files = readdirSync(dir).filter((x) => LICENSE_FILE.test(x)).map((f) => readFileSync(join(dir, f), 'utf8'))
  return [...files, ...extra].flatMap(holdersOf)
}
/**
 * The bundled files whose header credits someone else than their package: [package-relative path, the lines]. extraTexts(name) gives the
 * license texts the manifest adds to a package (a monorepo package with no license file of its own gets its repository's).
 */
export function foreignHeaders(sources, extraTexts = () => []) {
  const out = []
  const holders = new Map()
  for (const s of sources) {
    const abs = resolve(ROOT, s)
    const i = abs.lastIndexOf(`${sep}node_modules${sep}`)
    if (i < 0 || !existsSync(abs)) continue
    const rest = abs.slice(i + 14).split(sep)
    const pkgDir = abs.slice(0, i + 14) + (rest[0].startsWith('@') ? `${rest[0]}${sep}${rest[1]}` : rest[0])
    if (!holders.has(pkgDir)) holders.set(pkgDir, ownHolders(pkgDir, extraTexts(JSON.parse(readFileSync(join(pkgDir, 'package.json'), 'utf8')).name)))
    const own = holders.get(pkgDir)
    const head = readFileSync(abs, 'utf8').split('\n').slice(0, 80)
    // "licensed under the MIT license found in the LICENSE file in the root directory" points at the package's own license: not another author.
    const at = head.map((l, i) => [l, i]).filter(([l]) => FOREIGN.test(l) && !/found in the\b|LICENSE file in the root/iu.test(l) && !own.some((h) => words(l).includes(h)))
    if (at.length > 0) out.push([rest.join('/'), at.map(([l]) => words(l)), at[0][1]])
  }
  return out.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
}

/** The manifest, and its texts checked against the sha256 it records. */
export function readManifest(file = MANIFEST) {
  if (!existsSync(file)) fail(`${rel(file)} is missing`)
  const m = JSON.parse(readFileSync(file, 'utf8'))
  const problems = []
  const texts = {}
  for (const [path, src] of Object.entries(m.sources ?? {})) {
    const f = join(dirname(file), path)
    if (!existsSync(f)) {
      problems.push(`notices/upstream/${path} is missing`)
      continue
    }
    const raw = readFileSync(f)
    const sum = createHash('sha256').update(raw).digest('hex')
    if (sum !== src.sha256) problems.push(`notices/upstream/${path} is not the file fetched from ${src.url} (sha256 ${sum.slice(0, 12)}, the manifest says ${String(src.sha256).slice(0, 12)})`)
    texts[path] = tidy(raw.toString('utf8'))
  }
  return { m, texts, problems }
}

/** Where a host of the manifest is in the list (or, for a build tool whose code the compiler copies in, in node_modules): its version. */
function hostVersion(host, components) {
  const [kind, ...rest] = host.split(':')
  const name = rest.join(':')
  if (kind === 'maven' || kind === 'npm') return components.find((c) => c.kind === kind && c.name === name)?.version
  if (kind === 'npm-build') {
    const pkg = join(ROOT, 'node_modules', ...name.split('/'), 'package.json')
    return existsSync(pkg) ? JSON.parse(readFileSync(pkg, 'utf8')).version : undefined
  }
  return undefined
}

/** The manifest applied to the list: real license files in place of a standard text, the code inside libraries and files, and its checks. */
export function applyManifest(components, texts, android, sources, manifest) {
  const { m, texts: upstream, problems } = manifest
  const std = standardTexts()
  // Keyed by content: the same words fetched for two projects (LLVM's license, Meta's MIT) are kept once.
  const key = (path) => `upstream:${sha(upstream[path] ?? '')}`
  const textOf = (path) => {
    if (path.startsWith('npm:')) {
      // A file of an installed npm package (a build tool's own license): read where it is installed.
      const f = join(ROOT, 'node_modules', path.slice(4))
      if (!existsSync(f)) {
        problems.push(`${path} is not installed`)
        return undefined
      }
      const t = tidy(readFileSync(f, 'utf8'))
      texts[`${path}:${sha(t)}`] = t
      return `${path}:${sha(t)}`
    }
    if (upstream[path] === undefined) {
      problems.push(`notices/upstream/${path} is named but has no sources entry`)
      return undefined
    }
    texts[key(path)] = upstream[path]
    return key(path)
  }
  // The versions the manifest was made for.
  for (const [host, version] of Object.entries(m.hosts ?? {})) {
    const now = hostVersion(host, components)
    if (now === undefined) problems.push(`the manifest was made for ${host} ${version}, which the app no longer ships`)
    else if (now !== version) problems.push(`${host} is now ${now}; notices/upstream/manifest.json was made for ${version}: look at what it holds again (FETCHING.md)`)
  }
  // Every native library of the APK is accounted for, by its component.
  for (const lib of android.apkLibs) {
    const host = (m.libs ?? {})[lib]
    if (host === undefined) problems.push(`the APK has ${lib}, which notices/upstream/manifest.json does not account for: find what is inside it (FETCHING.md)`)
    else if ((m.hosts ?? {})[host] === undefined) problems.push(`${lib}: its component ${host} has no version in the manifest's hosts`)
  }
  for (const lib of Object.keys(m.libs ?? {})) if (!android.apkLibs.includes(lib)) problems.push(`notices/upstream/manifest.json accounts for ${lib}, which the APK no longer has`)
  // The project's own license file where only a standard text, or only a POM's words, stood. "license" corrects an id the metadata has
  // wrong (with "why"); "keepStandard" keeps the standard text after the project's file (a license that refers to it).
  for (const r of m.replace ?? []) {
    const [kind, ...rest] = r.for.split(':')
    const pattern = rest.join(':')
    const hit = components.filter((c) => c.kind === kind && (pattern.endsWith('*') ? c.name.startsWith(pattern.slice(0, -1)) : c.name === pattern) && c.version === r.version)
    if (hit.length === 0) problems.push(`notices/upstream/manifest.json replaces the text of ${r.for} ${r.version}, which the app does not ship`)
    for (const c of hit) {
      const keys = r.files.map(textOf).filter((k) => k !== undefined)
      const replaceable = (k) => Object.prototype.hasOwnProperty.call(std, k) || k.startsWith('pom:')
      if (!c.texts.some(replaceable)) {
        problems.push(`${c.name} ${c.version}: the manifest gives it a license file, but it has its own already`)
        continue
      }
      c.texts = [...keys, ...c.texts.filter((k) => !replaceable(k) || (r.keepStandard === true && Object.prototype.hasOwnProperty.call(std, k)))]
      const fetched = `notices/upstream/${r.files.join(', notices/upstream/')}`
      c.from = c.from.includes('standard text') ? c.from.replace('standard text', fetched) : `${c.from} + ${fetched}`
      if (r.license !== undefined) {
        c.license = r.license
        if (r.why !== undefined) c.note = r.why
      }
      delete c.pomOnly
    }
  }
  // Code from other projects inside a library or a package, each a component of its own, "part of" what holds it.
  for (const e of m.embedded ?? []) {
    if (hostVersion(e.host, components) === undefined) problems.push(`${e.name}: its host ${e.host} is not in the list`)
    const keys = (e.files ?? []).map(textOf).filter((k) => k !== undefined)
    const c = { name: e.name, version: e.version ?? '', license: e.license ?? NOT_FOUND, kind: 'embedded', from: keys.length > 0 ? 'notices/upstream' : NOT_FOUND, partOf: e.partOf, texts: keys }
    if (e.libs !== undefined && e.libs.length > 0) c.libs = [...e.libs].sort()
    // An item a person looked at and could not close: listed (never dropped), named loudly, and not a failure while the manifest says why.
    if (e.open !== undefined) c.open = String(e.open)
    components.push(c)
  }
  // Files of npm packages that carry another author's notice: each one is in the manifest (as a component, or as a comment that does not ship).
  const extraTexts = (name) => (m.replace ?? []).filter((r) => r.for === `npm:${name}` || (r.for.endsWith('*') && `npm:${name}`.startsWith(r.for.slice(0, -1)))).flatMap((r) => r.files.map((f) => upstream[f] ?? ''))
  const flagged = new Map(foreignHeaders(sources, extraTexts).map(([f, lines, at]) => [f, { lines, at }]))
  const listed = new Map((m.js ?? []).map((j) => [j.file, j]))
  for (const [file, f] of flagged) if (!listed.has(file)) problems.push(`the bundled file ${file} credits someone else (${f.lines[0]}), and notices/upstream/manifest.json does not say what it is`)
  for (const [file, j] of listed) {
    if (!flagged.has(file)) {
      problems.push(`notices/upstream/manifest.json names ${file}, which the bundle no longer holds with another author's notice`)
      continue
    }
    // A comment that does not ship, or a second file of a component already named (sameAs).
    if (j.notShipped !== undefined || j.sameAs !== undefined) {
      if (j.sameAs !== undefined && !listed.has(j.sameAs)) problems.push(`notices/upstream/manifest.json: ${file} is the same as ${j.sameAs}, which it does not name`)
      continue
    }
    // The text is the file's own comment that holds the other author's notice, and (addStandard) the standard text it names.
    const abs = join(ROOT, 'node_modules', ...file.split('/'))
    const own = commentBlockAt(readFileSync(abs, 'utf8'), flagged.get(file).at)
    const parts = [own, ...(j.addStandard === undefined ? [] : [std[j.addStandard] ?? ''])].filter((x) => x !== '')
    const t = parts.join('\n\n')
    const k = `js:${file}:${sha(t)}`
    texts[k] = t
    components.push({ name: j.name, version: j.version ?? '', license: j.license ?? NOT_FOUND, kind: 'embedded', from: `${file} (its own comment)${j.addStandard === undefined ? '' : ' + standard text'}`, partOf: j.partOf, texts: [k] })
  }
  return problems
}

// ---- the list -------------------------------------------------------------------------------------------------------------------------------
/** Everything the app ships, from the bundle's files and android.json: { components, texts, problems }. */
export function build(sources, android, manifest = readManifest()) {
  const std = standardTexts()
  const texts = {}
  const components = []
  const add = ([c, t]) => {
    components.push(c)
    Object.assign(texts, t)
  }
  // npm: the bundle's packages, and the (top-level) packages whose Android code or C++ is in the APK.
  const top = (name) => join(ROOT, 'node_modules', ...name.split('/'))
  const dirs = new Set(bundledPackages(sources))
  for (const { npm } of [...android.projects, ...android.built]) if (npm !== NOT_FOUND) dirs.add(top(npm))
  const byDir = new Map()
  const seen = new Map()
  for (const dir of [...dirs].sort()) {
    if (!existsSync(join(dir, 'package.json'))) fail(`no package.json in ${rel(dir)}`)
    const [c, t] = npmComponent(dir, std)
    const key = `${c.name}@${c.version}`
    if (!seen.has(key)) {
      seen.set(key, c)
      add([c, t])
    }
    byDir.set(dir, seen.get(key))
  }
  for (const b of android.built) {
    if (b.npm === NOT_FOUND) {
      components.push({ name: b.lib, version: '', license: NOT_FOUND, kind: 'native', from: NOT_FOUND, texts: [] })
      continue
    }
    const c = byDir.get(top(b.npm))
    c.libs = [...(c.libs ?? []), b.lib].sort()
  }
  for (const a of android.artifacts) add(mavenComponent(a, std, android.texts ?? {}))
  add(iconComponent(std))
  // Every native library in the APK belongs to a component.
  const owned = new Set(components.flatMap((c) => c.libs ?? []))
  for (const lib of android.apkLibs) if (!owned.has(lib) && !components.some((c) => c.name === lib)) components.push({ name: lib, version: '', license: NOT_FOUND, kind: 'native', from: NOT_FOUND, texts: [] })
  const drift = applyManifest(components, texts, android, sources, manifest)
  components.sort(byName)
  const label = (c) => `${c.name}${c.version === '' ? '' : ` ${c.version}`} (${c.partOf === undefined ? c.kind : `part of ${c.partOf}`})`
  const problems = components.filter((c) => c.open === undefined && (c.license === NOT_FOUND || c.from === NOT_FOUND || c.texts.length === 0)).map(label)
  const open = components.filter((c) => c.open !== undefined).map((c) => `${label(c)}: ${c.open}`)
  // Found, but for a person to look at: a license that is not a plain permissive one, or one whose only text is the POM's name and address.
  const look = components.filter((c) => c.license !== NOT_FOUND && (!permissive(c.license) || c.pomOnly === true)).map((c) => `${label(c)}: ${c.license}${c.pomOnly === true ? ' (the POM names it; no text of it is in the artifact)' : ''}`)
  // A notice text that carries other licenses' texts (Google's third_party_licenses.txt lists the code its module bundles, tools included):
  // the copyleft and weak-copyleft ones among them are named too, beside the component that carries them.
  const STRONG = [['GPL', /GNU GENERAL PUBLIC LICENSE|GNU General Public License/u], ['Classpath Exception', /"?CLASSPATH"? EXCEPTION|"?Classpath"? [Ee]xception/u], ['LGPL', /GNU LESSER GENERAL PUBLIC LICENSE|GNU Lesser General Public License/u], ['AGPL', /GNU AFFERO GENERAL PUBLIC LICENSE/u], ['MPL', /Mozilla Public License/u], ['NPL', /Netscape Public License|NETSCAPE PUBLIC LICENSE/u], ['EPL', /Eclipse Public License|ECLIPSE PUBLIC LICENSE/u], ['CDDL', /COMMON DEVELOPMENT AND DISTRIBUTION LICENSE|Common Development and Distribution License/u], ['Creative Commons', /Creative Commons|CREATIVE COMMONS/u], ['a patent grant', /Grant of Patent Rights|IP Rights Grant \(Patents\)|Patent License \d|PATENT LICENSE/u]]
  for (const c of components) {
    if (c.license === NOT_FOUND) continue
    // Not the component's own license text (an MPL-2.0 component's own text names MPL, of course): only what its other texts carry.
    const all = c.texts.filter((k) => !Object.prototype.hasOwnProperty.call(std, k)).map((k) => texts[k] ?? '').filter((t) => !/^\s*Mozilla Public License Version 2\.0/u.test(t)).join('\n')
    const named = STRONG.filter(([n, re]) => re.test(all) && !c.license.includes(n)).map(([n]) => n)
    if (named.length > 0) look.push(`${label(c)}: ${c.license}; its notice texts also carry ${named.join(', ')} text`)
  }
  // The same words under two keys (a package's LICENSE equal to a fetched one) are kept once, under the first key.
  const canonical = new Map()
  for (const k of Object.keys(texts).sort()) if (!canonical.has(texts[k])) canonical.set(texts[k], k)
  for (const c of components) c.texts = [...new Set(c.texts.map((k) => canonical.get(texts[k]) ?? k))]
  const used = new Set(components.flatMap((c) => c.texts))
  const kept = Object.fromEntries(Object.keys(texts).filter((k) => used.has(k)).sort().map((k) => [k, texts[k]]))
  return { components, texts: kept, problems, look, drift, open }
}

export function render(list) {
  const note = 'GENERATED by scripts/make-notices.mjs from what the app ships (the JS bundle, notices/android.json, the icons). Do not edit: run node scripts/make-notices.mjs.'
  const comps = list.components.map((c) => `    ${JSON.stringify(c)}`).join(',\n')
  const texts = Object.entries(list.texts).map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n')
  return `{\n  "note": ${JSON.stringify(note)},\n  "components": [\n${comps}\n  ],\n  "texts": {\n${texts}\n  }\n}\n`
}

const read = (f) => {
  try {
    return readFileSync(f, 'utf8')
  } catch {
    return ''
  }
}

/** What the script says about a list, and its exit code: 1 when a file is out of step or a shipped component has no license found. */
export function report(list, stale, { check, refresh }) {
  const counts = {}
  for (const c of list.components) counts[c.license] = (counts[c.license] ?? 0) + 1
  console.log(`${list.components.length} components: ${Object.entries(counts).sort().map(([k, v]) => `${k} ${v}`).join(', ')}`)
  if ((list.look ?? []).length > 0) {
    console.error(`\n--- ${list.look.length} component(s) for a person to look at (listed, not judged):`)
    for (const l of list.look) console.error(`---   ${l}`)
  }
  if (list.problems.length > 0) {
    console.error(`\n!!! NO LICENSE FOUND for ${list.problems.length} shipped component(s). They are in the list as "${NOT_FOUND}"; find their license:`)
    for (const p of list.problems) console.error(`!!!   ${p}`)
  }
  if ((list.open ?? []).length > 0) {
    console.error(`\n!!! ${list.open.length} shipped component(s) still WITHOUT a license text (open, written down in notices/upstream/manifest.json):`)
    for (const o of list.open) console.error(`!!!   ${o}`)
  }
  if ((list.drift ?? []).length > 0) {
    console.error(`\n!!! ${list.drift.length} thing(s) the code-inside manifest (notices/upstream/manifest.json) does not match:`)
    for (const d of list.drift) console.error(`!!!   ${d}`)
  }
  if (stale.length > 0) console.error(`out of step with what the app ships: ${stale.join(', ')}. Run: node scripts/make-notices.mjs${refresh ? ' --android' : ''}`)
  else if (check) console.log('the notices are in step with what the app ships')
  return stale.length > 0 || list.problems.length > 0 || (list.drift ?? []).length > 0 ? 1 : 0
}

const VALUED = ['--apk', '--out', '--manifest']
export function main(argv) {
  const check = argv.includes('--check')
  const refresh = argv.includes('--android')
  const value = (name, otherwise) => (argv.includes(name) ? resolve(argv[argv.indexOf(name) + 1] ?? '') : otherwise)
  const apk = value('--apk', join(ROOT, 'android/app/build/outputs/apk/debug/app-debug.apk'))
  // --out: another file to write or to compare with (the tests use it); by default src/notices/notices.json.
  const out = value('--out', OUT)
  const unknown = argv.filter((a, i) => a.startsWith('--') && !['--check', '--android', ...VALUED].includes(a) && !VALUED.includes(argv[i - 1] ?? ''))
  if (unknown.length > 0) {
    console.error(`make-notices: unknown option(s) ${unknown.join(' ')}`)
    return 2
  }
  let androidText = read(ANDROID_JSON)
  const stale = []
  if (refresh) {
    const fresh = renderAndroid(androidInputs(apk))
    if (check && fresh !== androidText) stale.push(rel(ANDROID_JSON))
    if (!check && fresh !== androidText) {
      writeFileSync(ANDROID_JSON, fresh)
      console.log(`wrote ${rel(ANDROID_JSON)}`)
    }
    androidText = fresh
  }
  if (androidText === '') fail(`${rel(ANDROID_JSON)} is missing: run node scripts/make-notices.mjs --android`)
  // Without --android the Android half is taken as android.json has it: only if nothing it was made from has changed, and nobody edited it.
  const androidStale = refresh ? [] : androidProblems(androidText)
  // --manifest: another manifest (the tests and scripts/check-notices-refused.sh plant cases with it).
  const list = build(bundleSources(), JSON.parse(androidText), readManifest(value('--manifest', MANIFEST)))
  const text = render(list)
  if (check) {
    if (text !== read(out)) stale.push(rel(out))
  } else if (text !== read(out)) {
    writeFileSync(out, text)
    console.log(`wrote ${rel(out)}`)
  }
  for (const p of androidStale) console.error(`!!! ${p}`)
  return report(list, [...stale, ...(androidStale.length > 0 ? [rel(ANDROID_JSON)] : [])], { check, refresh })
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    process.exitCode = main(process.argv.slice(2))
  } catch (e) {
    if (!(e instanceof NoticeError)) throw e
    console.error(e.message)
    process.exitCode = 1
  }
}
