#!/usr/bin/env node
// The app's open-source notices (Settings, "Open-source notices"), made from what the app really ships. Nobody types them: this script
// writes src/notices/notices.json, and __tests__/notices.test.tsx fails when that file is not what the script would write.
//
//   node scripts/make-notices.mjs                     write src/notices/notices.json
//   node scripts/make-notices.mjs --check             write nothing; exit 1 when the file is not what this script would write
//   node scripts/make-notices.mjs --android [--apk <apk>]
//                                                     first ask Gradle again and read the APK, and write notices/android.json too
//   node scripts/make-notices.mjs --check --android [--apk <apk>]    the same comparison, for both files
//   node scripts/make-notices.mjs --check --android --release --apk <apk>
//                                                     what build-release-apk.sh runs: the APK's own list must be this tree's, and
//                                                     every gap group (what the page's sentence is not yet true for) closed or accepted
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
//      each with the npm package whose CMake project it is. The APK read (--apk, by default the debug APK) must hold exactly one
//      release's set of native libraries (a push-only module brings one of its own), in every ABI it has. A license named in a POM gets the standard text once (Apache-2.0, MIT); one this script cannot map
//      is listed by the POM's own name, with the POM's words and address as its only text, and the script names it as such.
//   3. The icons: Material Design Icons, whose paths src/ui/icons.ts and scripts/photon-app-icons.mjs carry (their headers name the
//      version and the license). make-icons.mjs draws every icon picture the APK holds from those two files.
//   4. The code inside: notices/upstream/manifest.json names, from evidence, the other projects compiled into each native library
//      (WebRTC's BoringSSL, Opus, ...; React Native's folly, boost, ...; JavaScript compiled into Hermes), copied into bundled JavaScript
//      files and into the Android and native sources of what ships, and vendored in a package's folder, with their own license texts,
//      fetched once by a person and committed beside it (notices/upstream/FETCHING.md); a project's own LICENSE also stands in for a
//      standard text where the metadata had no copyright line. It is checked for drift: a .so it does not account for, a library at
//      another version than the one it was made for, a text that is not the file fetched, a file with another author's notice or credit
//      it does not name (every comment of the bundle's files and of the Android sources is read), an APK file no "apkFiles" row accounts
//      for, a key it does not read. An item it marks "open" (no license text could be had) is listed and named loudly, never dropped.
//      What the page's sentence is not yet true for is in gap groups; --release refuses each until it is closed or accepted
//      ("accepted": true with its "covers", FETCHING.md). notices/android.json records the sha256 of what it was made from (ANDROID_INPUTS) and a digest of itself:
//      --check fails when an input changed or the file was edited by accident (the digest is no seal: what keeps the file honest is that
//      build-release-apk.sh runs --check --android --release on its own APK and refuses on any failure). src/notices/notices.json ends
//      with a digest of itself, which --release finds in the APK's bundle, so the list inside the APK is the one this tree makes.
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
export const PERMISSIVE = new Set(['MIT', 'ISC', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', '0BSD', 'Zlib', 'CC0-1.0', 'Unlicense', 'BlueOak-1.0.0', 'BSL-1.0', 'NCSA', 'IJG', 'Unicode-3.0'])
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
// the directory must hold exactly the entries it counts, every entry must lie inside the archive, carry the same name in its local header
// and share no bytes with another, the CRC-32 of what is read must match, and nothing inflates past MAX_ENTRY. ZIP64 archives are
// refused with a clear error (no artifact this app ships needs one).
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
  const cdEnd = cdStart + cdSize
  const out = []
  const names = new Set()
  for (let n = 0; n < count; n++) {
    if (at + 46 > cdEnd || buf.readUInt32LE(at) !== 0x02014b50) fail(`${what}: central directory entry ${n} is broken`)
    const flags = buf.readUInt16LE(at + 8)
    const method = buf.readUInt16LE(at + 10)
    const crc = buf.readUInt32LE(at + 16)
    const size = buf.readUInt32LE(at + 20)
    const length = buf.readUInt32LE(at + 24)
    const nameLength = buf.readUInt16LE(at + 28)
    const extra = buf.readUInt16LE(at + 30)
    const comment = buf.readUInt16LE(at + 32)
    const local = buf.readUInt32LE(at + 42)
    if (at + 46 + nameLength + extra + comment > cdEnd) fail(`${what}: central directory entry ${n} runs past the directory's end`)
    if (size === 0xffffffff || length === 0xffffffff || local === 0xffffffff) fail(`${what}: a ZIP64 entry, which this reader refuses`)
    if (flags & 1) fail(`${what}: an encrypted entry`)
    const name = buf.toString('utf8', at + 46, at + 46 + nameLength)
    if (names.has(name)) fail(`${what}: two entries named ${name}`)
    names.add(name)
    if (local + 30 > cdStart) fail(`${what}: ${name} starts outside the archive's data`)
    if (buf.readUInt32LE(local) !== 0x04034b50) fail(`${what}: ${name} has no local header where the directory says`)
    const localName = buf.readUInt16LE(local + 26)
    const start = local + 30 + localName + buf.readUInt16LE(local + 28)
    if (start > cdStart) fail(`${what}: ${name}'s local header runs past the archive's data`)
    if (buf.toString('utf8', local + 30, local + 30 + localName) !== name) fail(`${what}: ${name} is called ${JSON.stringify(buf.toString('utf8', local + 30, local + 30 + localName))} in its local header`)
    if (start + size > cdStart) fail(`${what}: ${name} says it is ${size} bytes, which runs past the archive's data`)
    out.push({ name, method, size, length, crc, start, local })
    at += 46 + nameLength + extra + comment
  }
  // The count must be all the directory holds (an end record that counts one short hides the last entry from a reader that trusts it),
  // and no two entries may share bytes.
  if (at !== cdEnd) fail(`${what}: the central directory is ${cdSize} bytes, its ${count} entries take ${at - cdStart}`)
  const byPlace = [...out].sort((a, b) => a.local - b.local)
  for (let i = 1; i < byPlace.length; i++) {
    const [a, b] = [byPlace[i - 1], byPlace[i]]
    if (a.start + a.size > b.local) fail(`${what}: ${a.name} and ${b.name} overlap`)
  }
  return out.map(({ local, ...e }) => e)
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
 * stops without that file unless told to leave push out), so the list has it too, on any machine. There must be one such block, and
 * every line of it must be read: a form this does not know (a closure, an exclude, a variable) stops the script, so the list never
 * quietly leaves a dependency out.
 */
export function pushDependencies(gradle) {
  // Comments out first (outside quoted strings), so a brace or an "if (firebaseConfigured) {" inside one cannot move the block.
  let text = ''
  for (let i = 0, q = ''; i < gradle.length; i++) {
    const c = gradle[i]
    if (q !== '') {
      text += c
      if (c === '\\') text += gradle[++i] ?? ''
      else if (c === q) q = ''
    } else if (c === '"' || c === "'") {
      q = c
      text += c
    } else if (gradle.startsWith('//', i)) {
      while (i + 1 < gradle.length && gradle[i + 1] !== '\n') i++
    } else if (gradle.startsWith('/*', i)) {
      const end = gradle.indexOf('*/', i + 2)
      const skipped = gradle.slice(i, end < 0 ? gradle.length : end + 2)
      text += skipped.replace(/[^\n]/gu, '')
      i += skipped.length - 1
    } else text += c
  }
  const deps = text.slice(text.indexOf('\ndependencies {'))
  const ifs = [...deps.matchAll(/\bif\s*\(\s*firebaseConfigured\s*\)\s*\{/gu)]
  if (ifs.length !== 1) fail(`build.gradle: ${ifs.length} "if (firebaseConfigured) {" blocks in its dependencies (one expected), so the list cannot know what push adds`)
  // The block, to its own closing brace (a brace inside a quoted string does not count).
  const open = (ifs[0]?.index ?? 0) + (ifs[0]?.[0].length ?? 0) - 1
  let depth = 0
  let end = -1
  for (let i = open, q = ''; i < deps.length; i++) {
    const c = deps[i]
    if (q !== '') {
      if (c === '\\') i++
      else if (c === q) q = ''
    } else if (c === '"' || c === "'") q = c
    else if (c === '{') depth++
    else if (c === '}' && --depth === 0) {
      end = i
      break
    }
  }
  if (end < 0) fail('build.gradle: the "if (firebaseConfigured)" block in its dependencies does not end')
  const out = []
  for (const raw of deps.slice(open + 1, end).split('\n')) {
    const line = raw.trim()
    if (line === '') continue
    const m = /^(?:implementation|api|runtimeOnly)\s*\(?\s*(platform\s*\(\s*)?(["'])([^"'$]+)\2\s*\)?\s*\)?$/u.exec(line)
    if (m === null) fail(`build.gradle: the push block has a line this script cannot read, so the list cannot know what it adds: ${line}`)
    out.push(m[1] === undefined ? m[3] : `${m[3]}@platform`)
  }
  if (out.length === 0) fail('build.gradle: the push block adds no dependency this script can read')
  return out
}

/**
 * The files the Android half of the list is made from (what decides the dependencies, the autolinked packages, Gradle's version and the
 * classpath task): android.json records their sha256, and --check fails when one changed since. Gradle's cache and the APK are not files
 * of the repository: only --android (which the release build runs) reads them again.
 */
export const ANDROID_INPUTS = ['package.json', 'package-lock.json', 'android/app/build.gradle', 'android/build.gradle', 'android/gradle.properties', 'android/settings.gradle', 'android/gradle/wrapper/gradle-wrapper.properties', 'scripts/notices-classpath.gradle', 'notices/upstream/manifest.json']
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
  // The libraries the app's own build makes: those of the APK that no module brings (the same in both builds).
  const fromArtifacts = new Set(artifacts.flatMap((a) => a.libs))
  const built = apkLibs.filter((l) => !fromArtifacts.has(l)).map((lib) => ({ lib, npm: builtFrom(lib, androidDir) ?? NOT_FOUND }))
  // The native libraries each release carries: its modules' and the app's own. A module of one build only can bring a library of its own
  // (push's androidx.datastore brings libdatastore_shared_counter.so), so the APK read must be one of the two, whichever it is.
  const libs = Object.fromEntries(BUILDS.map((b) => [b, [...new Set([...artifacts.filter((a) => a.builds.includes(b)).flatMap((a) => a.libs), ...built.map((x) => x.lib)])].sort()]))
  if (!BUILDS.some((b) => libs[b].length === apkLibs.length && libs[b].every((l, i) => l === apkLibs[i]))) {
    const missing = BUILDS.map((b) => `${b}: ${libs[b].filter((l) => !apkLibs.includes(l)).join(', ') || 'none'}`).join('; ')
    fail(`${rel(apk)} is neither release's set of native libraries (missing from it, by build: ${missing}): a packaging rule may leave one out, which this script cannot see`)
  }
  return {
    note: 'GENERATED by scripts/make-notices.mjs --android from Gradle (the release runtime classpaths with and without push) and the APK. Do not edit.',
    inputs: inputsNow(),
    abis,
    push,
    projects: [...projects].sort(([a], [b]) => (a < b ? -1 : 1)).map(([gradle, npm]) => ({ gradle, npm })),
    built,
    libs,
    artifacts,
    texts: Object.fromEntries(Object.keys(texts).sort().map((k) => [k, texts[k]])),
  }
}

/**
 * notices/android.json as text. Its last field is a digest of the rest: it finds an accidental edit (a line taken out by hand), not a
 * deliberate one (anyone can run renderAndroid). What keeps the file honest is --android, which the release build runs on its own APK.
 */
export function renderAndroid(a) {
  const line = (x) => `    ${JSON.stringify(x)}`
  const list = (xs) => (xs.length === 0 ? '[]' : `[\n${xs.map(line).join(',\n')}\n  ]`)
  const texts = Object.entries(a.texts).map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n')
  const body = `{\n  "note": ${JSON.stringify(a.note)},\n  "inputs": ${JSON.stringify(a.inputs)},\n  "abis": ${JSON.stringify(a.abis)},\n  "push": ${JSON.stringify(a.push)},\n  "projects": ${list(a.projects)},\n  "built": ${list(a.built)},\n  "libs": ${JSON.stringify(a.libs)},\n  "artifacts": ${list(a.artifacts)},\n  "texts": {${texts === '' ? '' : `\n${texts}\n  `}}`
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

/**
 * Comment lines that hold a notice: a copyright ("Copyright", "(c)" or "©" before a year or a name), a license named ("@license", an
 * SPDX id, "licensed under", "Released under", "| MIT", "BSD-3-Clause License"), as minified and hand-written files carry them.
 */
const NOTICE = /Copyright\s*(?:\(c\)|\(C\)|©)\s*\S|Copyright\s+(?:\d{4}|[A-Z][\w-]*[a-z])|\b[Cc][Oo][Pp][Yy][Rr][Ii][Gg][Hh][Tt]\b\s*:?\s*(?:\(c\)|©)?\s*\d{4}|GNU\s+(?:Lesser\s+|Library\s+|Affero\s+)?General\s+Public\s+License|\b[Pp]ublic\s+[Dd]omain\b|\((?:c|C)\)\s*(?:\d{4}|[A-Z])|©\s*\S|@copyright\b|@license\b|@preserve\b|SPDX-License-Identifier|[Ll]icensed\s+under\b|-licensed\b|[Rr]eleased\s+under\b|\|\s*(?:MIT|ISC|BSD|Apache|MPL)\b|\b(?:MIT|ISC|BSD(?:-[234]-Clause)?|Apache(?:-2\.0)?|MPL(?:-2\.0)?|L?GPL(?:-[23]\.0)?)\s+[Ll]icen[cs]e\b/u
/**
 * Comment lines that credit code taken from elsewhere: borrowed, ported, adapted, copied, a subset of, based on someone's, posted at, and
 * a link to a Stack Overflow answer or a gist (code shared there comes under the site's own license).
 */
const CREDIT = /\b[Bb]orrow(?:s|ed|ing)?\s+(?:\w+\s+)?from\s+(?:https?:|[A-Z@'"`])|\b(?:[Pp]orted|[Aa]dapted|[Cc]opied|[Tt]aken|[Ff]orked|[Ll]ifted)\s+(?:\w+\s+)?from\s+(?:https?:|\S+\s+by\b|[A-Za-z@'"`{\[])|\b[Ee]xtracted\s+(?:\w+\s+)?from\s+(?:https?:|\S+\s+by\b|[A-Z])|\b(?:[Pp]orted|[Aa]dapted|[Cc]opied|[Tt]aken|[Bb]orrowed|[Dd]erived)\s+(?:\w+\s+)?from\s*:?\s*$|\b[Dd]erived\s+from\s+(?:https?:|[A-Z])|\b[Oo]riginal\s+source\s*:|\b[Tt]his\s+(?:code|file|class|function|implementation)\s+(?:is|was)\s+(?:from|taken|copied|borrowed|ported|adapted)\b|\b[Ss]ubset\s+from\b|\b[Bb]ased\s+(?:on|upon)\s+.*\bby\s+[A-Z]|\b[Bb]ased\s+(?:on|upon)\s+(?:https?:|[\w.-]+\.(?:js|c|cc|cpp|h|py)\b)|\bposted\s+(?:at|on|to)\b(?:\s*$|\s+(?:https?:|\S+\.\w))|\bfrom\s+this\s+[\w-]+\s+gist\b|\bcourtesy\s+of\b|\bstackoverflow\.com\/(?:a|q|questions)\/\d|\bgist\.github\.com\/|\bfile\s+is\s+a\s+copy\s+of\b/u
/**
 * The comment lines of a file: [line index, the comment's words on it]. Not read: a comment that starts after code on its line, and a
 * second comment that starts on a line after the first one closed (a parser would read them; on the release bundle these notices were
 * made for, a parser found no notice or credit in such a place).
 */
export function commentLines(text, xml = false) {
  if (xml) return xmlCommentLines(text)
  const out = []
  let inBlock = false
  text.replace(/\r\n?/gu, '\n').split('\n').forEach((l, i) => {
    if (inBlock) {
      const end = l.indexOf('*/')
      out.push([i, end < 0 ? l : l.slice(0, end)])
      if (end >= 0) inBlock = false
      return
    }
    const m = /^\s*(\/\/|\/\*)/u.exec(l)
    if (m === null) return
    if (m[1] === '//') {
      out.push([i, l])
      return
    }
    const end = l.indexOf('*/', m[0].length)
    out.push([i, end < 0 ? l : l.slice(0, end)])
    if (end < 0) inBlock = true
  })
  return out.map(([i, l]) => [i, words(l.replace(/^\s*(?:\/\/+|\/\*+!?|\*+)\s?/u, ''))])
}
/** The lines inside XML comments (<!-- ... -->): [line index, the comment's words on it]. */
function xmlCommentLines(text) {
  const out = []
  let inside = false
  text.replace(/\r\n?/gu, '\n').split('\n').forEach((l, i) => {
    let rest = l
    let words_ = ''
    for (;;) {
      if (inside) {
        const end = rest.indexOf('-->')
        words_ += ` ${end < 0 ? rest : rest.slice(0, end)}`
        if (end < 0) break
        inside = false
        rest = rest.slice(end + 3)
      } else {
        const start = rest.indexOf('<!--')
        if (start < 0) break
        inside = true
        rest = rest.slice(start + 4)
      }
    }
    if (words_.trim() !== '') out.push([i, words(words_)])
  })
  return out
}
/** The copyright statements of a line, each from its mark ("Copyright", "(c)", "©") to the next: "Portions Copyright X" is a second one. */
export function copyrights(line) {
  const w = line.replace(/copyright\s*(?:\(c\)|©)/giu, 'Copyright').replace(/(?:\(c\)|©)\s*copyright/giu, 'Copyright')
  const at = [...w.matchAll(/\b(?:@?copyright)\b|\((?:c|C)\)(?=\s*(?:\d|[A-Z]))|©/giu)].map((m) => m.index)
  return at.map((i, n) => w.slice(i, at[n + 1] ?? w.length))
}
/** The comment around line i of a file (a run of line comments, or the block comment that holds it; an XML comment), as text. */
export function commentBlockAt(text, i, xml = false) {
  const lines = text.replace(/\r\n?/gu, '\n').split('\n')
  if (xml) {
    let from = i
    let to = i
    while (from > 0 && !lines[from].includes('<!--')) from--
    while (to < lines.length - 1 && !lines[to].includes('-->')) to++
    return tidy(lines.slice(from, to + 1).join('\n').replace(/^[\s\S]*?<!--|-->[\s\S]*$/gu, '').split('\n').map((l) => l.replace(/^\s+/u, '')).join('\n'))
  }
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
/**
 * A bundled path as the manifest names it: under the app's node_modules (a nested package keeps its parent's path, as two versions of one
 * package can both ship), or, for a folder elsewhere (the tests' own), what follows its last node_modules.
 */
function underNodeModules(abs) {
  const nm = join(ROOT, 'node_modules') + sep
  const i = abs.lastIndexOf(`${sep}node_modules${sep}`)
  return (abs.startsWith(nm) ? abs.slice(nm.length) : abs.slice(i + 14)).split(sep).join('/')
}
/** The copyright holders a license text names: its "Copyright ..." lines, the "(c)", the years and "present" taken off. */
export function holdersOf(text) {
  // [ \t], not \s: a pattern that may cross line ends takes seconds on a file of blank lines.
  return [...text.matchAll(/^[ \t]*Copyright[ \t]*(?:\(c\)|©)?[ \t]*(?:[\d \t,-]+(?:present)?[ \t,]*)?(.+?)[ \t]*$/gimu)].map((m) => words(m[1] ?? '')).filter((h) => h.length > 3)
}
/** A package's own copyright holders: those its own license files name, and those of a license file the manifest gives it (extra). */
function ownHolders(dir, extra = []) {
  const files = readdirSync(dir).filter((x) => LICENSE_FILE.test(x)).map((f) => readFileSync(join(dir, f), 'utf8'))
  return [...files, ...extra].flatMap(holdersOf)
}
/**
 * The bundled files that credit someone else than their package: [package-relative path, the lines, the first line's index]. A line is
 * flagged when it credits code from elsewhere (CREDIT), when one of its copyright statements names none of the package's own holders, or
 * when it names a license in a comment that names none of them ("@license React" under Meta's copyright is React's own). Every comment of
 * the file is read. extraTexts(name) gives the license texts the manifest adds to a package (a monorepo package with no license file of
 * its own gets its repository's).
 */
export function foreignHeaders(sources, extraTexts = () => []) {
  return scanForeign(sources.map((s) => resolve(ROOT, s)).filter((abs) => abs.lastIndexOf(`${sep}node_modules${sep}`) >= 0), extraTexts, underNodeModules)
}
/**
 * The scan itself, over any files: [name, the flagged lines, the first one's index]. A file in node_modules is judged against its package's
 * own holders; a file of the app (android/app/src) has none, so any copyright in it is flagged.
 */
function scanForeign(files, extraTexts, nameOf) {
  const out = []
  const holders = new Map()
  for (const abs of files) {
    if (!existsSync(abs)) fail(`${nameOf(abs)} is not on disk`)
    const i = abs.lastIndexOf(`${sep}node_modules${sep}`)
    let own = []
    if (i >= 0) {
      const rest = abs.slice(i + 14).split(sep)
      const pkgDir = abs.slice(0, i + 14) + (rest[0].startsWith('@') ? `${rest[0]}${sep}${rest[1]}` : rest[0])
      if (!holders.has(pkgDir)) holders.set(pkgDir, ownHolders(pkgDir, extraTexts(JSON.parse(readFileSync(join(pkgDir, 'package.json'), 'utf8')).name)))
      own = holders.get(pkgDir)
    }
    // A copyright statement is the package's own when it names an own holder right after its mark and years ("Copyright 2010 Other
    // Corp, after work by <own holder>" is not); a license named without a copyright is when its comment names an own holder.
    const ownStatement = (c) => {
      const rest = words(c).replace(/^(?:@?copyright\b\s*:?\s*)?(?:\(c\)|©)?\s*(?:[\d\s,–-]+(?:present)?[\s,]*)?/iu, '')
      return own.some((h) => rest.startsWith(h))
    }
    const inOwnBlock = (x) => own.some((h) => x.includes(h))
    const xml = /\.xml$/iu.test(abs)
    const raw = /(?:^|[/\\])res[/\\]raw[/\\]/u.test(abs)
    const text = readFileSync(abs, 'utf8')
    // A raw resource ships as it is: every line of it is read, not only comments.
    const lines = raw ? text.replace(/\r\n?/gu, '\n').split('\n').map((l, n) => [n, words(l)]).filter(([, l]) => l !== '') : commentLines(text, xml)
    const at = lines.filter(([n, l]) => {
      if (CREDIT.test(l)) return true
      // "licensed under the MIT license found in the LICENSE file in the root directory" points at the package's own license.
      if (!NOTICE.test(l) || /found in the\b|LICENSE file in the root/iu.test(l)) return false
      const marks = copyrights(l)
      if (marks.length > 0) return marks.some((c) => !ownStatement(c))
      return raw || !inOwnBlock(words(commentBlockAt(text, n, xml)))
    })
    if (at.length > 0) out.push([nameOf(abs), at.map(([, l]) => l), at[0][0]])
  }
  return out.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
}

/**
 * Source files that go into the APK's code and resources: Java, Kotlin, AIDL, C, C++, assembly, Objective-C and XML, and every file of a
 * res/raw folder (it ships as it is). Not read: a Gradle project's build outputs (build, .gradle, .cxx beside a build.gradle), nested
 * node_modules, and at a package's root the folders of other platforms, examples and tests.
 */
const SOURCE_FILE = /\.(?:java|kt|kts|aidl|c|cc|cpp|cxx|h|hh|hpp|hxx|ipp|inc|s|m|mm|xml)$/iu
const BUILD_DIRS = new Set(['build', '.gradle', '.cxx', '.externalNativeBuild'])
// Never in an Android APK, at any depth: tests and other platforms' code.
const NOT_SHIPPED_DIRS = new Set(['test', 'tests', '__tests__', 'androidTest', 'ios', 'macos', 'apple', 'windows', 'visionos'])
const PACKAGE_SKIP = new Set(['ios', 'macos', 'windows', 'visionos', 'example', 'examples', '__tests__', '__mocks__', 'docs'])
function sourceFiles(dir, packageRoot = false) {
  const out = []
  if (!existsSync(dir)) return out
  const project = existsSync(join(dir, 'build.gradle')) || existsSync(join(dir, 'build.gradle.kts')) || existsSync(join(dir, 'CMakeLists.txt'))
  const raw = /(?:^|[/\\])res[/\\]raw$/u.test(dir)
  for (const e of readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : 1))) {
    if (e.isDirectory()) {
      if (e.name === 'node_modules' || NOT_SHIPPED_DIRS.has(e.name) || ((project || packageRoot) && BUILD_DIRS.has(e.name)) || (packageRoot && PACKAGE_SKIP.has(e.name))) continue
      out.push(...sourceFiles(join(dir, e.name)))
    } else if (e.isFile() && (SOURCE_FILE.test(e.name) || (raw && !readFileSync(join(dir, e.name)).includes(0)))) out.push(join(dir, e.name))
  }
  return out
}
/**
 * The Android and native sources of what ships, read for other authors' notices like the bundle's files: each autolinked package's
 * android folder (android.json "projects"), the CMake project of each library the app's own build makes ("built": React Native's
 * default app setup for libappmodules), and the app's own android/app/src (its test folder aside). Named by their path under
 * apps/mobile.
 */
export function androidSourceHeaders(android, extraTexts = () => []) {
  // Whole packages: a package's CMake project can compile folders beside android/ (safe-area-context's common/cpp).
  const packages = new Set()
  const dirs = new Set()
  for (const { npm } of android.projects ?? []) packages.add(join(ROOT, 'node_modules', ...npm.split('/')))
  for (const { lib, npm } of android.built ?? []) {
    if (npm === NOT_FOUND) continue
    if (npm === 'react-native' && lib === 'libappmodules.so') dirs.add(join(ROOT, 'node_modules/react-native/ReactAndroid/cmake-utils/default-app-setup'))
    else packages.add(join(ROOT, 'node_modules', ...npm.split('/')))
  }
  // React Native's own sources build the prebuilt react-android module that ships (its libraries and classes): read them too.
  if ((android.artifacts ?? []).some((x) => x.id === 'com.facebook.react:react-android')) {
    for (const d of ['ReactCommon', 'ReactAndroid/src/main']) dirs.add(join(ROOT, 'node_modules/react-native', ...d.split('/')))
  }
  const app = join(ROOT, 'android/app/src')
  const files = [
    ...[...packages].sort().flatMap((d) => sourceFiles(d, true)),
    ...[...dirs].sort().flatMap((d) => sourceFiles(d)),
    ...(existsSync(app) ? readdirSync(app).filter((d) => d !== 'test' && d !== 'androidTest').sort().flatMap((d) => sourceFiles(join(app, d))) : []),
  ]
  return scanForeign(files, extraTexts, (abs) => relative(ROOT, abs).split(sep).join('/'))
}

/**
 * License files in the folders between a bundled file and its package's root: a vendored copy of another project keeps its own LICENSE
 * there (react-native-webrtc's src/vendor/event-target-shim). [folder under node_modules, its license file names], each folder once.
 */
export function nestedLicenses(sources) {
  const found = new Map()
  const code = /\.(?:[cm]?[jt]sx?|json|map|flow)$/iu
  for (const s of sources) {
    const abs = resolve(ROOT, s)
    const i = abs.lastIndexOf(`${sep}node_modules${sep}`)
    if (i < 0 || !existsSync(abs)) continue
    const base = abs.slice(0, i + 14)
    const rest = abs.slice(i + 14).split(sep)
    const pkgDir = base + rest.slice(0, rest[0].startsWith('@') ? 2 : 1).join(sep)
    for (let d = dirname(abs); d.startsWith(pkgDir + sep); d = dirname(d)) {
      const folder = underNodeModules(d)
      if (found.has(folder)) break
      found.set(folder, readdirSync(d).filter((x) => LICENSE_FILE.test(x) && !code.test(x) && statSync(join(d, x)).isFile()).sort())
    }
  }
  return [...found].filter(([, files]) => files.length > 0).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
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

/** Every native library either release carries (notices/android.json "libs", by build). */
export const shippedLibs = (android) => [...new Set(Object.values(android.libs ?? {}).flat())].sort()

/**
 * Where a host of the manifest is in the list (or, for a build tool whose code the compiler copies in, in node_modules): its versions.
 * A module the two releases carry at different versions is in the list twice: each version must be the one the manifest was made for.
 */
function hostVersions(host, components) {
  const [kind, ...rest] = host.split(':')
  const name = rest.join(':')
  if (kind === 'maven' || kind === 'npm') return [...new Set(components.filter((c) => c.kind === kind && c.name === name).map((c) => c.version))].sort()
  if (kind === 'npm-build') {
    const pkg = join(ROOT, 'node_modules', ...name.split('/'), 'package.json')
    return existsSync(pkg) ? [JSON.parse(readFileSync(pkg, 'utf8')).version] : []
  }
  return []
}

/** True when the host the manifest names for a native library is the one that puts it in the APK (its module, or its npm package's build). */
function carries(host, lib, android) {
  const [kind, ...rest] = host.split(':')
  const name = rest.join(':')
  if (kind === 'maven') return android.artifacts.some((a) => a.id === name && a.libs.includes(lib))
  if (kind === 'npm') return android.built.some((b) => b.lib === lib && b.npm === name)
  return false
}

/** What each kind of manifest entry may say. A key the script does not read there is an error: nothing in the manifest is quietly ignored. */
const MANIFEST_KEYS = {
  top: ['note', 'hosts', 'libs', 'embedded', 'replace', 'js', 'vendored', 'androidSources', 'gaps', 'apkFiles', 'notes', 'sources'],
  embedded: ['name', 'version', 'partOf', 'host', 'libs', 'license', 'files', 'evidence', 'refNote', 'confidence', 'open', 'gap'],
  replace: ['for', 'version', 'files', 'license', 'why', 'note', 'keepStandard', 'refNote', 'gap'],
  file: ['file', 'name', 'version', 'partOf', 'license', 'files', 'addStandard', 'open', 'gap', 'notices', 'refNote', 'evidence'],
  fileNotShipped: ['file', 'notShipped', 'notices'],
  fileNotCopied: ['file', 'notCopied', 'notices'],
  fileSameAs: ['file', 'sameAs', 'notices'],
  vendored: ['dir', 'name', 'version', 'partOf', 'license', 'evidence', 'refNote', 'gap'],
  gaps: ['id', 'what', 'why', 'close', 'members', 'accepted', 'covers', 'under'],
  apkFiles: ['files', 'set', 'for'],
  notes: ['about', 'text'],
  sources: ['url', 'ref', 'sha256', 'fetched', 'refNote'],
}
export function manifestKeyProblems(m) {
  const out = []
  const check = (what, e, keys) => {
    if (e === null || typeof e !== 'object' || Array.isArray(e)) {
      out.push(`notices/upstream/manifest.json: ${what} is not an object`)
      return
    }
    for (const k of Object.keys(e)) if (!keys.includes(k)) out.push(`notices/upstream/manifest.json: ${what} has "${k}", which this script does not read there`)
  }
  check('the manifest', m, MANIFEST_KEYS.top)
  for (const e of m.embedded ?? []) check(`embedded "${e?.name}"`, e, MANIFEST_KEYS.embedded)
  for (const e of m.replace ?? []) check(`replace "${e?.for}"`, e, MANIFEST_KEYS.replace)
  for (const section of ['js', 'androidSources']) {
    // androidSources: their code ships compiled, so a comment there is never "not shipped".
    for (const e of m[section] ?? []) check(`${section} "${e?.file}"`, e, e?.notShipped !== undefined && section === 'js' ? MANIFEST_KEYS.fileNotShipped : e?.notCopied !== undefined ? MANIFEST_KEYS.fileNotCopied : e?.sameAs !== undefined ? MANIFEST_KEYS.fileSameAs : MANIFEST_KEYS.file)
  }
  for (const e of m.vendored ?? []) check(`vendored "${e?.dir}"`, e, MANIFEST_KEYS.vendored)
  for (const e of m.gaps ?? []) check(`gap "${e?.id}"`, e, MANIFEST_KEYS.gaps)
  for (const e of m.apkFiles ?? []) check(`apkFiles "${e?.files}"`, e, MANIFEST_KEYS.apkFiles)
  for (const e of m.notes ?? []) check(`note "${e?.about}"`, e, MANIFEST_KEYS.notes)
  for (const [p, e] of Object.entries(m.sources ?? {})) check(`source "${p}"`, e, MANIFEST_KEYS.sources)
  return out
}

/**
 * How a gap group is accepted: "accepted": true, "covers" the group's digest when it was accepted (groupDigest), and "under": "policy"
 * where the listing policy applies (notices/upstream/FETCHING.md). No other field. The script cannot tell who marked a group: the digest,
 * the pin below (PINNED_ACCEPTED, PINNED_OPEN), the same pin in the test and the review of every change to them are what hold it.
 */
export function acceptedProblem(g) {
  const ok = g !== null && typeof g === 'object' && g.accepted === true && typeof g.covers === 'string' && /^[0-9a-f]{16}$/u.test(g.covers) && (g.under === undefined || g.under === POLICY)
  return ok ? undefined : `must be "accepted": true with "covers": <the group's digest>, and "under": "${POLICY}" only where the listing policy applies`
}
/**
 * A component as a member of a group: everything the page shows of it (every field, in order, its texts by their words: a change to a
 * standard text in notices/licenses changes it too), its manifest entry (file, notice lines, and every file named "the same as" it), and
 * the APK files an "apkFiles" row ties to it.
 */
export const memberLabel = (c) => `${c.kind}:${c.name}${c.version === '' ? '' : `@${c.version}`}`
const memberContent = (c, words, apkRows) => ({
  label: memberLabel(c),
  shown: Object.keys(c).sort().map((k) => [k, k === 'texts' ? c.texts.map((t) => sha(words(t))) : c[k]]),
  entry: c[ENTRY] ?? null,
  apk: apkRows.filter((r) => r?.for === `${c.kind}:${c.name}`).map((r) => `${r.set} ${r.files}`).sort(),
})
/** What a gap group holds, as one short digest: its id, what, why and close, its members, and every component in it with what it holds. */
export function groupDigest(g, components, words, apkRows) {
  const inside = components.filter((c) => c.gap === g.id).map((c) => memberContent(c, words, apkRows)).sort((a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0))
  return sha(JSON.stringify({ id: g.id, what: g.what, why: g.why, close: g.close, members: [...(g.members ?? [])].sort(), inside }))
}
const ENTRY = Symbol('manifest entry')
/**
 * The listing policy (notices/upstream/FETCHING.md): a small imperfection in how an item under a permissive license is listed (a text from
 * a nearby version, a missing copyright line, one shared header for several packages' own files) is accepted. A group marked
 * "under": POLICY may hold only components whose license is known and on PERMISSIVE; anything else needs the owner's decision.
 */
export const POLICY = 'policy'

/**
 * THE PIN. Which groups are accepted, and which are open: the manifest must agree with it, or --check and --release refuse. An acceptance
 * in the manifest is only text anyone can type; this pin is a second place, in the script, that a reviewer reads (the test holds a third
 * copy). It changes only when a group is accepted or closed for real (its gap is gone because the text now is right), in a commit whose
 * message says which group changed; or when the digest itself is made stricter, every group's members unchanged, in a commit that says
 * so. Never to make a release pass. Each accepted group: its covers (groupDigest), whether it is under the policy, and its exact members
 * (memberLabel).
 */
export const PINNED_ACCEPTED = {
  'android-copies': {
    covers: 'fd82c20cd2cc853b',
    under: POLICY,
    members: [
      'embedded:AOSP DynamicDrawableSpan\'s getSize (copied)',
      'embedded:AOSP ViewGroup\'s touch transform (taken)',
      'embedded:TalkBack\'s role descriptions (ported)',
      'embedded:androidx Compose\'s canvas utils (copied)',
    ],
  },
  'branch-texts': {
    covers: '810c74d68b97ab72',
    under: POLICY,
    members: [
      'embedded:Dragonbox (Junekey Jeon)',
      'embedded:Rebound (spring animation, copied from its Android implementation)',
      'embedded:TraceKit',
      'embedded:Unicode Character Database 17.0.0 (data tables)@17.0.0',
      'embedded:fast_float (Hermes\' own copy)',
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
    under: POLICY,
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
}
export const PINNED_OPEN = []

/** The manifest applied to the list: real license files in place of a standard text, the code inside libraries and files, and its checks. */
export function applyManifest(components, texts, android, sources, manifest) {
  const { m, texts: upstream, problems } = manifest
  problems.push(...manifestKeyProblems(m))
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
  // An entry's gap group (what the sentence is not yet true for) goes onto its component.
  const mark = (c, e) => {
    if (e.gap !== undefined) c.gap = String(e.gap)
    // What the entry holds goes into its group's digest (not into the list: a symbol key is not written out).
    c[ENTRY] = { file: e.file ?? e.dir ?? null, notices: e.notices ?? null, same: [] }
  }
  // One entry a thing: a second entry for the same file, folder, embedded name or replaced module would hide the first.
  const twice = (what, list, keyOf) => {
    const seen = new Set()
    for (const e of list ?? []) {
      const k = keyOf(e)
      if (seen.has(k)) problems.push(`notices/upstream/manifest.json names ${what} ${k} twice: one entry each`)
      seen.add(k)
    }
  }
  twice('the embedded component', m.embedded, (e) => `${e?.name} (in ${e?.host}${e?.version === undefined ? '' : `, ${e.version}`})`)
  twice('the replaced text of', m.replace, (e) => `${e?.for} ${e?.version}`)
  twice('the vendored folder', m.vendored, (e) => e?.dir)
  twice('the bundled file', m.js, (e) => e?.file)
  twice('the Android source file', m.androidSources, (e) => e?.file)
  // The package of a file the manifest names must have the version it was looked at in hosts, so a new version is looked at again.
  const pkgOf = (file) => {
    const at = file.lastIndexOf('node_modules/')
    const parts = (at < 0 ? file : file.slice(at + 13)).split('/')
    return parts[0].startsWith('@') ? `${parts[0]}/${parts[1]}` : parts[0]
  }
  // The versions the manifest was made for.
  for (const [host, version] of Object.entries(m.hosts ?? {})) {
    const now = hostVersions(host, components)
    if (now.length === 0) problems.push(`the manifest was made for ${host} ${version}, which the app no longer ships`)
    else if (now.some((v) => v !== version)) problems.push(`${host} is now ${now.join(' and ')}; notices/upstream/manifest.json was made for ${version}: look at what it holds again (FETCHING.md)`)
  }
  // Every native library either release carries is accounted for, by the component that puts it there.
  const shipped = shippedLibs(android)
  for (const lib of shipped) {
    const host = (m.libs ?? {})[lib]
    if (host === undefined) problems.push(`the APK has ${lib}, which notices/upstream/manifest.json does not account for: find what is inside it (FETCHING.md)`)
    else if ((m.hosts ?? {})[host] === undefined) problems.push(`${lib}: its component ${host} has no version in the manifest's hosts`)
    else if (!carries(host, lib, android)) problems.push(`notices/upstream/manifest.json gives ${lib} to ${host}, which does not put it in the APK`)
  }
  for (const lib of Object.keys(m.libs ?? {})) if (!shipped.includes(lib)) problems.push(`notices/upstream/manifest.json accounts for ${lib}, which neither release has`)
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
      mark(c, r)
    }
  }
  // Code from other projects inside a library or a package, each a component of its own, "part of" what holds it.
  for (const e of m.embedded ?? []) {
    if (hostVersions(e.host, components).length === 0) problems.push(`${e.name}: its host ${e.host} is not in the list`)
    if ((m.hosts ?? {})[e.host] === undefined) problems.push(`${e.name}: its host ${e.host} has no version in the manifest's hosts`)
    for (const lib of e.libs ?? []) if (!shipped.includes(lib)) problems.push(`${e.name}: the manifest puts it in ${lib}, which neither release has`)
    const keys = (e.files ?? []).map(textOf).filter((k) => k !== undefined)
    const c = { name: e.name, version: e.version ?? '', license: e.license ?? NOT_FOUND, kind: 'embedded', from: keys.length > 0 ? 'notices/upstream' : NOT_FOUND, partOf: e.partOf, texts: keys }
    if (e.libs !== undefined && e.libs.length > 0) c.libs = [...e.libs].sort()
    // An item a person looked at and could not close: listed (never dropped), named loudly, and in a gap group a release refuses.
    if (e.open !== undefined) c.open = String(e.open)
    mark(c, e)
    components.push(c)
  }
  // A vendored copy of another project, with its own license file in its folder: each such folder is in the manifest (vendored).
  const nested = new Map(nestedLicenses(sources))
  const vendored = new Map((m.vendored ?? []).map((v) => [v.dir, v]))
  for (const [dir, files] of nested) if (!vendored.has(dir)) problems.push(`the bundled folder ${dir} carries its own ${files.join(', ')}, and notices/upstream/manifest.json does not say what it is`)
  for (const [dir, v] of vendored) {
    if (!nested.has(dir)) {
      problems.push(`notices/upstream/manifest.json names the vendored folder ${dir}, which the bundle no longer holds with a license file`)
      continue
    }
    if ((m.hosts ?? {})[`npm:${pkgOf(dir)}`] === undefined) problems.push(`${dir}: its package npm:${pkgOf(dir)} has no version in the manifest's hosts`)
    const keys = nested.get(dir).map((f) => textOf(`npm:${dir}/${f}`)).filter((k) => k !== undefined)
    const c = { name: v.name, version: v.version ?? '', license: v.license ?? NOT_FOUND, kind: 'embedded', from: `${dir}/${nested.get(dir).join(', ')}`, partOf: v.partOf, texts: keys }
    mark(c, v)
    components.push(c)
  }
  // Files that carry another author's notice: the bundle's JavaScript (js) and the Android and native sources of what ships
  // (androidSources). Each one is in the manifest: as a component, as a comment that does not ship, or as a second file of one.
  const extraTexts = (name) => (m.replace ?? []).filter((r) => r.for === `npm:${name}` || (r.for.endsWith('*') && `npm:${name}`.startsWith(r.for.slice(0, -1)))).flatMap((r) => r.files.map((f) => upstream[f] ?? ''))
  const named = (section, where, flagged, absOf, hostPkg) => {
    const listed = new Map((m[section] ?? []).map((j) => [j.file, j]))
    const made = new Map()
    const sameAs = []
    for (const [file, f] of flagged) if (!listed.has(file)) problems.push(`the ${where} file ${file} credits someone else (${f.lines[0]}), and notices/upstream/manifest.json does not say what it is`)
    for (const [file, j] of listed) {
      if (!flagged.has(file)) {
        problems.push(`notices/upstream/manifest.json names ${file}, which no longer holds another author's notice there`)
        continue
      }
      // The manifest records the lines it was made for: a notice or credit added to a file it names is looked at too.
      if (JSON.stringify(j.notices ?? []) !== JSON.stringify(flagged.get(file).lines)) problems.push(`the notices in ${file} are not the ones notices/upstream/manifest.json was made for: look at the file again (FETCHING.md)`)
      const pkg = hostPkg(file)
      if (pkg !== undefined && (m.hosts ?? {})[`npm:${pkg}`] === undefined) problems.push(`${file}: its package npm:${pkg} has no version in the manifest's hosts`)
      // A comment that does not ship, or a second file of a component already named (sameAs). A credit says code was taken: that code
      // ships, so a file with one is never "not shipped".
      if (j.notShipped !== undefined && flagged.get(file).lines.some((l) => CREDIT.test(l))) problems.push(`notices/upstream/manifest.json: ${file} credits code taken from elsewhere, which ships: it cannot be "notShipped"`)
      // Nor one whose line names another holder's copyright or a Stack Overflow answer or a gist: the file's code is theirs, and it ships.
      if (j.notShipped !== undefined && flagged.get(file).lines.some((l) => copyrights(l).length > 0 || /stackoverflow\.com|gist\.github\.com/u.test(l))) problems.push(`notices/upstream/manifest.json: ${file} names another holder or a Stack Overflow answer: it cannot be "notShipped"`)
      if (j.notShipped !== undefined && (typeof j.notShipped !== 'string' || (j.notShipped.match(/\p{L}/gu)?.length ?? 0) < 10)) problems.push(`notices/upstream/manifest.json: ${file}: "notShipped" must say why, in words`)
      // "notCopied": a person's reading that a flagged line is no copy of someone else's code (a pointer to the project's own file, or words
      // that only look like a credit). Never for a line that names another holder's copyright or links a Stack Overflow answer or a gist.
      if (j.notCopied !== undefined && flagged.get(file).lines.some((l) => copyrights(l).length > 0 || /stackoverflow\.com|gist\.github\.com|[Ll]icen[cs]e/u.test(l))) problems.push(`notices/upstream/manifest.json: ${file} names another holder, a license or a Stack Overflow answer: it cannot be "notCopied"`)
      if (j.notCopied !== undefined && (typeof j.notCopied !== 'string' || (j.notCopied.match(/\p{L}/gu)?.length ?? 0) < 10)) problems.push(`notices/upstream/manifest.json: ${file}: "notCopied" must say why, in words`)
      if (j.notShipped !== undefined || j.sameAs !== undefined || j.notCopied !== undefined) {
        const same = j.sameAs === undefined ? undefined : listed.get(j.sameAs)
        if (j.sameAs !== undefined && (same === undefined || j.sameAs === file || same.name === undefined)) problems.push(`notices/upstream/manifest.json: ${file} is the same as ${j.sameAs}, which is not a component it names`)
        else if (j.sameAs !== undefined) {
          // "The same as" says no more than that file does: each line is one of its lines, or a copyright line of a holder its lines name.
          const norm = (s) => s.replace(/[-,.+:;()]/gu, ' ').replace(/\s+/gu, ' ').trim()
          const theirs = norm((same.notices ?? []).join(' '))
          const holder = (seg) => norm(seg.replace(/^(?:@?copyright\b|\((?:c|C)\)|©)/iu, '').replace(/\b(?:19|20)\d\d\b/gu, ' '))
          const more = flagged.get(file).lines.filter((l) => !(same.notices ?? []).includes(l) && !(copyrights(l).length > 0 && copyrights(l).every((s) => holder(s) !== '' && theirs.includes(holder(s)))))
          if (more.length > 0) problems.push(`notices/upstream/manifest.json: ${file} is "the same as" ${j.sameAs}, but it says what that file does not (${more[0]}): it needs an entry of its own`)
          sameAs.push([file, j])
        }
        continue
      }
      // The text is the file's own comment that holds the other author's notice, then (files) the license file of the project it credits,
      // fetched, and (addStandard) the standard text it names.
      const own = commentBlockAt(readFileSync(absOf(file), 'utf8'), flagged.get(file).at, /\.xml$/iu.test(file))
      const k = `${section === 'js' ? 'js' : 'src'}:${file}:${sha(own)}`
      texts[k] = own
      const fetched = (j.files ?? []).map(textOf).filter((x) => x !== undefined)
      const added = j.addStandard === undefined ? [] : [j.addStandard]
      for (const id of added) {
        if (std[id] === undefined) problems.push(`notices/upstream/manifest.json: ${file} adds the standard text ${id}, which notices/licenses does not have`)
        else texts[id] = std[id]
      }
      const c = { name: j.name, version: j.version ?? '', license: j.license ?? NOT_FOUND, kind: 'embedded', from: [`${file} (its own comment)`, ...(fetched.length > 0 ? [`notices/upstream/${j.files.join(', notices/upstream/')}`] : []), ...(added.length > 0 ? ['standard text'] : [])].join(' + '), partOf: j.partOf, texts: [k, ...fetched, ...added] }
      if (j.open !== undefined) c.open = String(j.open)
      mark(c, j)
      components.push(c)
      made.set(file, c)
    }
    // Each file named "the same as" a component goes into that component's entry, so into its group's digest.
    for (const [file, j] of sameAs) made.get(j.sameAs)?.[ENTRY].same.push({ file, notices: j.notices ?? null })
    for (const c of made.values()) c[ENTRY].same.sort((a, b) => (a.file < b.file ? -1 : 1))
  }
  named('js', 'bundled', new Map(foreignHeaders(sources, extraTexts).map(([f, lines, at]) => [f, { lines, at }])), (f) => join(ROOT, 'node_modules', ...f.split('/')), pkgOf)
  named('androidSources', 'Android source', new Map(androidSourceHeaders(android, extraTexts).map(([f, lines, at]) => [f, { lines, at }])), (f) => join(ROOT, ...f.split('/')), (f) => (f.includes('node_modules/') ? pkgOf(f) : undefined))
  // Gap groups: what the page's sentence is not yet true for, each closed or accepted (FETCHING.md). An entry joins its group with "gap",
  // a module the manifest has no entry for with the group's "members" ("maven:<id>").
  const gaps = []
  const ids = new Set()
  for (const g of m.gaps ?? []) {
    const missing = ['id', 'what', 'why', 'close'].filter((k) => typeof g[k] !== 'string' || g[k].trim() === '')
    if (missing.length > 0) {
      problems.push(`notices/upstream/manifest.json: gap ${JSON.stringify(g.id)} needs ${missing.join(', ')}`)
      continue
    }
    if (ids.has(g.id)) problems.push(`notices/upstream/manifest.json: two gaps are called ${g.id}`)
    ids.add(g.id)
    for (const member of g.members ?? []) {
      const hit = components.filter((c) => `${c.kind}:${c.name}` === member)
      if (hit.length === 0) problems.push(`gap ${g.id}: its member ${member} is not in the list`)
      for (const c of hit) {
        if (c.gap !== undefined && c.gap !== g.id) problems.push(`${member} is in two gaps (${c.gap}, ${g.id})`)
        c.gap = g.id
      }
    }
    gaps.push({ g, id: g.id, what: g.what, why: g.why, close: g.close, accepted: false })
  }
  // Acceptances, once every component knows its group: each holds only for the content it was accepted for.
  const words = (k) => texts[k] ?? std[k] ?? `missing text ${k}`
  const marked = (g) => g.accepted !== undefined || g.covers !== undefined || g.under !== undefined
  for (const x of gaps) {
    x.digest = groupDigest(x.g, components, words, m.apkFiles ?? [])
    if (!marked(x.g)) continue
    const why = acceptedProblem(x.g)
    // Under the listing policy: only components under a known, permissive license.
    const outside = x.g.under === POLICY ? components.filter((c) => c.gap === x.id && (c.license === NOT_FOUND || !permissive(c.license))) : []
    for (const c of outside) problems.push(`gap ${x.id}: ${c.name} (${c.license}) is not covered by the listing policy (a known, permissive license whose only duty is the notice): it needs the owner's decision`)
    if (outside.length > 0) continue
    if (why !== undefined) problems.push(`notices/upstream/manifest.json: gap ${x.id} ${why}`)
    else if (x.g.covers !== x.digest) problems.push(`gap ${x.id} changed after it was accepted (its digest is ${x.digest} now, its covers ${x.g.covers}): it must be looked at and accepted again`)
    else {
      x.accepted = true
      x.under = x.g.under
    }
  }
  // The pin: the manifest's accepted groups, their covers, policy marks and members, and its open groups must be what PINNED_ACCEPTED and
  // PINNED_OPEN say.
  const pinned = Object.keys(PINNED_ACCEPTED).sort()
  const acceptedHere = gaps.filter((x) => marked(x.g)).map((x) => x.id).sort()
  if (JSON.stringify(acceptedHere) !== JSON.stringify(pinned)) problems.push(`the accepted groups (${acceptedHere.join(', ') || 'none'}) are not the ones pinned in make-notices.mjs (${pinned.join(', ') || 'none'}): the pin changes only in a commit that says which group was accepted`)
  for (const x of gaps.filter((y) => marked(y.g) && Object.hasOwn(PINNED_ACCEPTED, y.id))) {
    const pin = PINNED_ACCEPTED[x.id]
    const members = components.filter((c) => c.gap === x.id).map(memberLabel).sort()
    if (x.g.covers !== pin.covers) problems.push(`gap ${x.id}: its covers is ${x.g.covers}, the pin in make-notices.mjs ${pin.covers}`)
    if ((x.g.under ?? null) !== (pin.under ?? null)) problems.push(`gap ${x.id}: it is under ${x.g.under ?? 'no policy'}, the pin in make-notices.mjs says ${pin.under ?? 'no policy'}`)
    if (JSON.stringify(members) !== JSON.stringify([...pin.members].sort())) problems.push(`gap ${x.id} holds ${members.length} member(s), not the ${pin.members.length} pinned when it was accepted: ${members.filter((l) => !pin.members.includes(l)).concat(pin.members.filter((l) => !members.includes(l)).map((l) => `missing ${l}`)).join('; ')}`)
  }
  const openHere = gaps.filter((x) => !marked(x.g)).map((x) => x.id).sort()
  if (JSON.stringify(openHere) !== JSON.stringify([...PINNED_OPEN].sort())) problems.push(`the open groups (${openHere.join(', ') || 'none'}) are not the ones pinned in make-notices.mjs (${[...PINNED_OPEN].sort().join(', ') || 'none'}): an open group goes only when it is closed for real or accepted, in a commit that says how`)
  for (const x of gaps) delete x.g
  for (const c of components) if (c.gap !== undefined && !ids.has(c.gap)) problems.push(`${c.name}: its gap ${c.gap} is not in the manifest's gaps`)
  for (const g of gaps) if (!components.some((c) => c.gap === g.id)) problems.push(`gap ${g.id} covers nothing in the list`)
  for (const c of components) if (c.open !== undefined && c.gap === undefined) problems.push(`${c.name}: an open item must be in a gap group (what it is, why it is not yet true, what would close it)`)
  return { drift: problems, gaps }
}

// ---- the APK itself --------------------------------------------------------------------------------------------------------------------------
/** The sets an APK file can be in. Fonts, sounds, license files, native libraries and assets need a row of their own set in "apkFiles". */
export const APK_SETS = ['code', 'libraries', 'resources', 'raw', 'assets', 'metadata', 'notices', 'fonts', 'sounds']
const globRegExp = (g) => new RegExp(`^${g.split(/(\*\*|\*)/u).map((p) => (p === '**' ? '.*' : p === '*' ? '[^/]*' : p.replace(/[.+?^${}()|[\]\\]/gu, '\\$&'))).join('')}$`, 'u')
function apkSetOf(name) {
  if (/\.(?:ttf|otf|ttc|otc|woff2?|eot|pfb|pfa|fnt|fon)$/iu.test(name) || /^res\/font[^/]*\//u.test(name)) return 'fonts'
  if (/\.(?:mp3|ogg|oga|opus|wav|aif|aiff|caf|m4a|aac|flac|amr|awb|wma|mid|midi|xmf|mxmf|rtttl|rtx|ota|imy|mka|mkv|mp4|m4v|webm|3gp|3g2)$/iu.test(name)) return 'sounds'
  if (/\.so(?:\.\d+)*$/iu.test(name)) return 'libraries'
  if (/(?:^|\/)[^/]*(?:licen[cs]e|notice|copying|copyright|third[-_ ]?party|authors|patents|open[-_ ]?source|oss[-_]|attribution|acknowledg)[^/]*$/iu.test(name)) return 'notices'
  if (/(?:^|\/)(?:apache[-_ ]?2|mit|bsd|gpl|lgpl|mpl)(?:[-_.][^/]*)?$/iu.test(name)) return 'notices'
  if (name.startsWith('assets/')) return 'assets'
  // A raw resource ships as it is (res/raw, and a resource whose shortened name hides its folder is in its own set too).
  if (/^res\/raw[^/]*\//u.test(name)) return 'raw'
  return undefined
}
/**
 * Every file of the APK must be in a known set (notices/upstream/manifest.json "apkFiles"): code, resources and metadata by pattern, and
 * fonts, sounds, license files, native libraries and assets each by a row of its own set, tied to a component of the list ("maven:<id>",
 * "npm:<name>") or marked as ours ("ours: why").
 */
export function apkFileProblems(names, m, components) {
  const out = []
  const rows = []
  for (const r of m.apkFiles ?? []) {
    if (typeof r.files !== 'string' || !APK_SETS.includes(r.set) || typeof r.for !== 'string' || r.for.trim() === '') {
      out.push(`notices/upstream/manifest.json: the apkFiles row ${JSON.stringify(r.files)} needs files, a set (${APK_SETS.join(', ')}) and what it is for`)
      continue
    }
    const component = /^(?:maven|npm|icons|embedded):/u.exec(r.for)
    if (component !== null && !components.some((c) => `${c.kind}:${c.name}` === r.for)) out.push(`notices/upstream/manifest.json: the apkFiles row ${r.files} is for ${r.for}, which is not in the list`)
    if (component === null && !r.for.startsWith('ours:') && ['libraries', 'raw', 'assets', 'notices', 'fonts', 'sounds'].includes(r.set)) out.push(`notices/upstream/manifest.json: the apkFiles row ${r.files} (${r.set}) must be for a component of the list or "ours: ..."`)
    rows.push({ ...r, re: globRegExp(r.files) })
  }
  for (const name of names) {
    if (name.endsWith('/')) continue
    if (name.startsWith('/') || name.includes('\\') || name.split('/').some((p) => p === '..' || p === '.')) {
      out.push(`the APK holds ${JSON.stringify(name)}, a path that leaves its folder: refused`)
      continue
    }
    const set = apkSetOf(name)
    if (!rows.some((r) => r.re.test(name) && (set === undefined || r.set === set))) out.push(`the APK holds ${name}${set === undefined ? '' : ` (${set})`}, which notices/upstream/manifest.json "apkFiles" does not tie to a component or mark as ours`)
  }
  return out
}
/**
 * The list inside an APK is this tree's: notices.json carries a digest of itself, and the APK's JavaScript bundle (plain or Hermes
 * bytecode, which keeps string literals as they are) must hold the digest of the list this tree makes. It shows the APK was made from a
 * tree whose list had this digest; it is no seal against a list edited by hand with the digest kept. Such an edit is caught where the
 * release is built: --check compares the committed notices.json with what this script writes.
 */
export function apkListProblem(apkBuf, digest, what) {
  const entry = zipEntries(apkBuf, what).find((e) => e.name === 'assets/index.android.bundle')
  if (entry === undefined) return `${what} has no assets/index.android.bundle, so its open-source list cannot be read`
  return zipRead(apkBuf, entry).includes(Buffer.from(digest, 'ascii')) ? undefined : `the open-source list inside ${what} is not the one this tree makes (its bundle does not hold the digest ${digest.slice(0, 16)}...): build the APK from this tree`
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
  for (const lib of shippedLibs(android)) if (!owned.has(lib) && !components.some((c) => c.name === lib)) components.push({ name: lib, version: '', license: NOT_FOUND, kind: 'native', from: NOT_FOUND, texts: [] })
  const { drift, gaps } = applyManifest(components, texts, android, sources, manifest)
  components.sort(byName)
  const label = (c) => `${c.name}${c.version === '' ? '' : ` ${c.version}`} (${c.partOf === undefined ? c.kind : `part of ${c.partOf}`})`
  const problems = components.filter((c) => c.open === undefined && (c.license === NOT_FOUND || c.from === NOT_FOUND || c.texts.length === 0)).map(label)
  const open = components.filter((c) => c.open !== undefined).map((c) => `${label(c)}: ${c.open}`)
  // What the page's sentence is not yet true for, one line per group; a release refuses each group not accepted, and every
  // component whose only text is its POM's name and address unless a group holds it.
  const gapLines = gaps.map((g) => `${g.id}: ${g.what}. ${g.why} Closes with: ${g.close}${g.accepted ? ` Accepted${g.under === POLICY ? ' under the listing policy' : ''}.` : ''}`)
  const refused = [
    ...gaps.filter((g) => !g.accepted).map((g) => `${g.what}. ${g.why} Closes with: ${g.close}`),
    ...components.filter((c) => c.pomOnly === true && c.gap === undefined).map((c) => `${label(c)}: its POM names the license and no text of it ships, and no gap group says so`),
  ]
  // Found, but for a person to look at: a license that is not a plain permissive one, or one whose only text is the POM's name and address.
  const look = components.filter((c) => c.license !== NOT_FOUND && (!permissive(c.license) || c.pomOnly === true)).map((c) => `${label(c)}: ${c.license}${c.pomOnly === true ? ' (the POM names it; no text of it is in the artifact)' : ''}`)
  // A notice text that carries other licenses' texts (Google's third_party_licenses.txt lists the code its module bundles, tools included):
  // the copyleft and weak-copyleft ones among them are named too, beside the component that carries them.
  const STRONG = [['GPL', /GNU GENERAL PUBLIC LICENSE|GNU General Public License/u], ['Classpath Exception', /"?CLASSPATH"? EXCEPTION|"?Classpath"? [Ee]xception/u], ['LGPL', /GNU LESSER GENERAL PUBLIC LICENSE|GNU Lesser General Public License/u], ['AGPL', /GNU AFFERO GENERAL PUBLIC LICENSE/u], ['MPL', /Mozilla Public License/u], ['NPL', /Netscape Public License|NETSCAPE PUBLIC LICENSE/u], ['EPL', /Eclipse Public License|ECLIPSE PUBLIC LICENSE/u], ['CDDL', /COMMON DEVELOPMENT AND DISTRIBUTION LICENSE|Common Development and Distribution License/u], ['Creative Commons', /Creative Commons|CREATIVE COMMONS/u], ['a patent grant', /Grant of Patent Rights|IP Rights Grant \(Patents\)|Patent License \d|PATENT LICENSE/u]]
  for (const c of components) {
    if (c.license === NOT_FOUND) continue
    // Not the component's own license text (an MPL-2.0 component's own text names MPL, of course): only what its other texts carry.
    const all = c.texts.filter((k) => !Object.prototype.hasOwnProperty.call(std, k)).map((k) => texts[k] ?? '').filter((t) => !/^\s*Mozilla Public License Version 2\.0/u.test(t)).join('\n')
    const strong = STRONG.filter(([n, re]) => re.test(all) && !c.license.includes(n)).map(([n]) => n)
    if (strong.length > 0) look.push(`${label(c)}: ${c.license}; its notice texts also carry ${strong.join(', ')} text`)
  }
  // The same words under two keys (a package's LICENSE equal to a fetched one) are kept once, under the first key.
  const canonical = new Map()
  for (const k of Object.keys(texts).sort()) if (!canonical.has(texts[k])) canonical.set(texts[k], k)
  for (const c of components) c.texts = [...new Set(c.texts.map((k) => canonical.get(texts[k]) ?? k))]
  const used = new Set(components.flatMap((c) => c.texts))
  const kept = Object.fromEntries(Object.keys(texts).filter((k) => used.has(k)).sort().map((k) => [k, texts[k]]))
  return { components, texts: kept, problems, look, drift, open, gaps: gapLines, gapState: gaps.map((g) => ({ id: g.id, accepted: g.accepted, digest: g.digest })), refused }
}

/** src/notices/notices.json as text. Its last field is a digest of the rest, which the release check finds in the APK's bundle (apkListProblem). */
export function render(list) {
  const note = 'GENERATED by scripts/make-notices.mjs from what the app ships (the JS bundle, notices/android.json, the icons). Do not edit: run node scripts/make-notices.mjs.'
  const comps = list.components.map((c) => `    ${JSON.stringify(c)}`).join(',\n')
  const texts = Object.entries(list.texts).map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n')
  const body = `{\n  "note": ${JSON.stringify(note)},\n  "components": [\n${comps}\n  ],\n  "texts": {\n${texts}\n  }`
  return `${body},\n  "digest": ${JSON.stringify(createHash('sha256').update(body).digest('hex'))}\n}\n`
}

const read = (f) => {
  try {
    return readFileSync(f, 'utf8')
  } catch {
    return ''
  }
}

/**
 * What the script says about a list, and its exit code: 1 when a file is out of step, a shipped component has no license found or the
 * manifest (or the APK) does not match; with --release (build-release-apk.sh), also while the page's sentence is not yet true for a gap
 * group not accepted, or for a POM-only component no group holds.
 */
export function report(list, stale, { check, refresh, release = false }) {
  const counts = {}
  for (const c of list.components) counts[c.license] = (counts[c.license] ?? 0) + 1
  console.log(`${list.components.length} components: ${Object.entries(counts).sort().map(([k, v]) => `${k} ${v}`).join(', ')}`)
  if ((list.look ?? []).length > 0) {
    console.error(`\n--- ${list.look.length} component(s) for a person to look at (listed, not judged):`)
    for (const l of list.look) console.error(`---   ${l}`)
  }
  if ((list.gaps ?? []).length > 0) {
    console.error(`\n--- ${list.gaps.length} group(s) the page's sentence is not yet true for (a release refuses each until it is closed or accepted):`)
    for (const g of list.gaps) console.error(`gap   ${g}`)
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
  const refused = release ? (list.refused ?? []) : []
  if (refused.length > 0) {
    console.error(`\n!!! A release is refused: the page says "Each component is listed with its license", and that is not yet true for ${refused.length} thing(s). Close each, or accept its group as notices/upstream/FETCHING.md says:`)
    for (const r of refused) console.error(`refused   ${r}`)
  }
  if (stale.length > 0) console.error(`out of step with what the app ships: ${stale.join(', ')}. Run: node scripts/make-notices.mjs${refresh ? ' --android' : ''}`)
  const code = stale.length > 0 || list.problems.length > 0 || (list.drift ?? []).length > 0 || refused.length > 0 ? 1 : 0
  if (check && code === 0) console.log('the notices are in step with what the app ships')
  return code
}

const VALUED = ['--apk', '--out', '--manifest']
export function main(argv) {
  const check = argv.includes('--check')
  const refresh = argv.includes('--android')
  // --release: what build-release-apk.sh runs. The APK's own list must be this tree's, and every gap group must be closed or accepted.
  const release = argv.includes('--release')
  const value = (name, otherwise) => (argv.includes(name) ? resolve(argv[argv.indexOf(name) + 1] ?? '') : otherwise)
  const apk = value('--apk', join(ROOT, 'android/app/build/outputs/apk/debug/app-debug.apk'))
  // --out: another file to write or to compare with (the tests use it); by default src/notices/notices.json.
  const out = value('--out', OUT)
  const unknown = argv.filter((a, i) => a.startsWith('--') && !['--check', '--android', '--release', ...VALUED].includes(a) && !VALUED.includes(argv[i - 1] ?? ''))
  if (unknown.length > 0) {
    console.error(`make-notices: unknown option(s) ${unknown.join(' ')}`)
    return 2
  }
  if (release && !refresh) {
    console.error('make-notices: --release reads the APK: give --android too')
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
  const manifest = readManifest(value('--manifest', MANIFEST))
  const list = build(bundleSources(), JSON.parse(androidText), manifest)
  const text = render(list)
  if (refresh) {
    // The APK read: every file of it in a known set, and (for a release) its own list the one this tree makes.
    const buf = readFileSync(apk)
    list.drift.push(...apkFileProblems(zipEntries(buf, rel(apk)).map((e) => e.name), manifest.m, list.components))
    if (release) {
      const p = apkListProblem(buf, JSON.parse(text).digest, rel(apk))
      if (p !== undefined) list.drift.push(p)
    }
  }
  if (check) {
    if (text !== read(out)) stale.push(rel(out))
  } else if (text !== read(out)) {
    writeFileSync(out, text)
    console.log(`wrote ${rel(out)}`)
  }
  for (const p of androidStale) console.error(`!!! ${p}`)
  return report(list, [...stale, ...(androidStale.length > 0 ? [rel(ANDROID_JSON)] : [])], { check, refresh, release })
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
