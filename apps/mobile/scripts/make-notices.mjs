#!/usr/bin/env node
// The app's open-source notices (Settings, "Open-source notices"), made from what the app really ships. Nobody types them: this script
// writes src/notices/notices.json, and __tests__/notices.test.ts fails when that file is not what the script would write.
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
//      license id (package.json "license"), and the text of its own LICENSE, LICENCE, COPYING and NOTICE files. A package with a license
//      id but no such file gets the standard text of that license (notices/licenses/<id>.txt) and says so ("from": "standard text").
//   2. Android: notices/android.json, which --android writes (it needs the Android toolchain, scripts/toolchain.sh, and Gradle's cache;
//      it builds nothing): the external modules on the release runtime classpath (Gradle, through the read-only task in
//      scripts/notices-classpath.gradle), each with the licenses its POM (or a parent POM) names, the NOTICE files inside it and the
//      native libraries (.so) it carries; the Gradle projects (the autolinked npm packages' Android code); and the native libraries the
//      app's own build makes, each with the npm package whose CMake project it is. Every .so in the APK (--apk, by default the debug
//      APK) must be accounted for. A license named in a POM gets the standard text once (Apache-2.0, MIT); one this script cannot map
//      is listed by the POM's own name, with the POM's words and address as its text.
//   3. The icons: Material Design Icons, whose paths src/ui/icons.ts and scripts/photon-app-icons.mjs carry (their headers name the
//      version and the license). make-icons.mjs draws every icon picture the APK holds from those two files.
// A component with no license found is never dropped: it is written into the list with the license "NOT FOUND", the script says so
// loudly, and it exits 1 (so --check, and the test, fail).
// Standard texts (notices/licenses/): Apache-2.0 and MPL-2.0 as Debian ships them (/usr/share/common-licenses), MIT as SPDX words it,
// without a copyright line. The output is sorted and holds no dates and no paths of this machine.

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

const LICENSE_FILE = /^(?:licen[cs]e|copying|notice)(?:[-._][\w.-]*)?$/iu
/** LICENSE before NOTICE, then by name. */
const fileOrder = (a, b) => {
  const k = (f) => (/^notice/iu.test(f) ? 1 : 0)
  return k(a) - k(b) || (a < b ? -1 : a > b ? 1 : 0)
}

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
  const id = licenseOf(pkg)
  const files = readdirSync(dir).filter((f) => LICENSE_FILE.test(f) && statSync(join(dir, f)).isFile()).sort(fileOrder)
  const texts = {}
  let from
  if (files.length > 0) {
    const text = files.map((f) => tidy(readFileSync(join(dir, f), 'utf8'))).filter((t) => t !== '').join('\n\n')
    if (text === '') fail(`${pkg.name}: its license files are empty`)
    const key = `npm:${pkg.name}@${pkg.version}:${sha(text)}`
    texts[key] = text
    from = files.join(', ')
  } else if (id !== undefined && std[id] !== undefined) {
    texts[id] = std[id]
    from = 'standard text'
  }
  const c = { name: pkg.name, version: pkg.version, license: id ?? NOT_FOUND, kind: 'npm', from: from ?? NOT_FOUND, texts: Object.keys(texts) }
  return [c, texts]
}

// ---- 2. Android ---------------------------------------------------------------------------------------------------------------------------
/** The licenses a POM names, mapped to the standard texts this script has. */
const POM_LICENSES = [
  [/^(?:the )?apache(?: software)? license,? (?:version )?2\.0$|^apache[- ]2(?:\.0)?$/iu, /apache\.org\/licenses\/LICENSE-2\.0/u, 'Apache-2.0'],
  [/^(?:the )?mit(?: license)?$/iu, /opensource\.org\/licenses\/MIT$/u, 'MIT'],
]
export function pomLicenseId(l) {
  for (const [name, url, id] of POM_LICENSES) if (name.test((l.name ?? '').trim()) || (l.url !== undefined && url.test(l.url.trim()))) return id
  return undefined
}

/** One Maven artifact: [component, its texts]. */
export function mavenComponent(a, std) {
  const texts = {}
  const ids = []
  for (const l of a.pom) {
    const id = pomLicenseId(l)
    if (id !== undefined && std[id] !== undefined) {
      ids.push(id)
      texts[id] = std[id]
    } else {
      // A license this script does not know: its own words from the POM stand as its name and its text.
      const text = [l.name, l.url].filter((x) => x !== undefined && x !== '').join('\n')
      ids.push(l.name ?? l.url ?? NOT_FOUND)
      texts[`pom:${sha(text)}`] = text
    }
  }
  for (const f of a.files) texts[`file:${a.id}@${a.version}:${f.path}:${sha(f.text)}`] = f.text
  const c = { name: a.id, version: a.version, license: ids.length > 0 ? ids.join(', ') : NOT_FOUND, kind: 'maven', from: a.pom.length > 0 ? (a.pomFrom === '' ? 'POM' : `parent POM ${a.pomFrom}`) : NOT_FOUND, texts: Object.keys(texts) }
  if (a.libs.length > 0) c.libs = a.libs
  return [c, texts]
}

// A minimal ZIP reader (AAR, JAR and APK files): the names of the entries, and one entry's bytes. Stored and deflated entries only.
export function zipEntries(buf) {
  let eocd = -1
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 22 - 65535); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocd = i
      break
    }
  }
  if (eocd < 0) fail('not a zip file')
  const count = buf.readUInt16LE(eocd + 10)
  let at = buf.readUInt32LE(eocd + 16)
  const out = []
  for (let n = 0; n < count; n++) {
    if (buf.readUInt32LE(at) !== 0x02014b50) fail('a zip central directory entry is broken')
    const method = buf.readUInt16LE(at + 10)
    const size = buf.readUInt32LE(at + 20)
    const nameLength = buf.readUInt16LE(at + 28)
    const extra = buf.readUInt16LE(at + 30)
    const comment = buf.readUInt16LE(at + 32)
    const local = buf.readUInt32LE(at + 42)
    out.push({ name: buf.toString('utf8', at + 46, at + 46 + nameLength), method, size, local })
    at += 46 + nameLength + extra + comment
  }
  return out
}
export function zipRead(buf, e) {
  const start = e.local + 30 + buf.readUInt16LE(e.local + 26) + buf.readUInt16LE(e.local + 28)
  const data = buf.subarray(start, start + e.size)
  if (e.method === 0) return data
  if (e.method === 8) return inflateRawSync(data)
  return fail(`zip entry ${e.name}: compression ${e.method} is not read here`)
}

const NOTICE_ENTRY = /(?:^|\/)(?:NOTICE|LICEN[CS]E|COPYING)(?:\.txt|\.md)?$/iu
/** NOTICE and license files inside an artifact (also inside an AAR's classes.jar and libs/*.jar) that are not a standard text, and its .so files. */
export function artifactContents(file, abis, std) {
  const files = []
  const libs = []
  const scan = (buf, prefix) => {
    for (const e of zipEntries(buf)) {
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
      const pomLicenses = [...block.matchAll(/<license>([\s\S]*?)<\/license>/gu)].map((m) => ({ name: tag(m[1], 'name'), url: tag(m[1], 'url') }))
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

/** Ask Gradle and read the APK: the content of notices/android.json. */
export function androidInputs(apk) {
  const androidDir = join(ROOT, 'android')
  const tools = spawnSync('bash', [join(ROOT, 'scripts/toolchain.sh')], { encoding: 'utf8' })
  if (tools.status !== 0) fail(`no Android toolchain: ${tools.stderr.trim()}`)
  const env = { ...process.env }
  for (const m of tools.stdout.matchAll(/(JAVA_HOME|ANDROID_HOME)=(\S+)/gu)) env[m[1]] = (m[2] ?? '').replace(/\\(.)/gu, '$1')
  const g = spawnSync('./gradlew', ['--offline', '-q', '--init-script', join(ROOT, 'scripts/notices-classpath.gradle'), ':app:pvNoticesClasspath'], { cwd: androidDir, env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  if (g.status !== 0) fail(`Gradle could not list the release runtime classpath:\n${g.stderr}`)
  const props = readFileSync(join(androidDir, 'gradle.properties'), 'utf8')
  const abis = (/^reactNativeArchitectures=(.+)$/mu.exec(props)?.[1] ?? '').split(',').map((x) => x.trim()).filter((x) => x !== '').sort()
  if (abis.length === 0) fail('gradle.properties names no reactNativeArchitectures')
  const cache = join(process.env.GRADLE_USER_HOME ?? join(homedir(), '.gradle'), 'caches/modules-2/files-2.1')
  const std = standardTexts()
  const modules = new Map()
  const projects = new Map()
  for (const line of g.stdout.split('\n')) {
    const m = /^PVN-MODULE (\S+):(\S+):(\S+) (.+)$/u.exec(line)
    if (m !== null) {
      const id = `${m[1]}:${m[2]}`
      if (!modules.has(id)) modules.set(id, { version: m[3], file: m[4] })
      else if (modules.get(id).version !== m[3]) fail(`${id} is on the classpath at two versions`)
      continue
    }
    const p = /^PVN-PROJECT (\S+) (.+)$/u.exec(line)
    if (p !== null) {
      const npm = npmOf(p[2] ?? '')
      if (npm === undefined) fail(`the Gradle project ${p[1]} is not an npm package's Android code (${rel(p[2] ?? '')})`)
      projects.set(p[1], npm)
    }
  }
  if (modules.size === 0) fail('Gradle listed no modules')
  const artifacts = [...modules].sort(([a], [b]) => (a < b ? -1 : 1)).map(([id, { version, file }]) => ({
    id,
    version,
    ...pomLicenses(`${id}:${version}`, cache),
    ...artifactContents(file, abis, std),
  }))
  if (!existsSync(apk)) fail(`no APK at ${rel(apk)}: build one first (cd android && ./gradlew assembleDebug), or name one with --apk`)
  const apkLibs = [...new Set(zipEntries(readFileSync(apk)).map((e) => /^lib\/([^/]+)\/([^/]+\.so)$/u.exec(e.name)).filter((m) => m !== null && abis.includes(m[1] ?? '')).map((m) => m[2]))].sort()
  const fromArtifacts = new Set(artifacts.flatMap((a) => a.libs))
  const built = apkLibs.filter((l) => !fromArtifacts.has(l)).map((lib) => ({ lib, npm: builtFrom(lib, androidDir) ?? NOT_FOUND }))
  return {
    note: 'GENERATED by scripts/make-notices.mjs --android from Gradle (the release runtime classpath) and the APK. Do not edit.',
    abis,
    firebase: existsSync(join(androidDir, 'app/google-services.json')),
    projects: [...projects].sort(([a], [b]) => (a < b ? -1 : 1)).map(([gradle, npm]) => ({ gradle, npm })),
    built,
    apkLibs,
    artifacts,
  }
}

export function renderAndroid(a) {
  const line = (x) => `    ${JSON.stringify(x)}`
  const list = (xs) => (xs.length === 0 ? '[]' : `[\n${xs.map(line).join(',\n')}\n  ]`)
  return `{\n  "note": ${JSON.stringify(a.note)},\n  "abis": ${JSON.stringify(a.abis)},\n  "firebase": ${JSON.stringify(a.firebase)},\n  "projects": ${list(a.projects)},\n  "built": ${list(a.built)},\n  "apkLibs": ${JSON.stringify(a.apkLibs)},\n  "artifacts": ${list(a.artifacts)}\n}\n`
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

// ---- the list -------------------------------------------------------------------------------------------------------------------------------
/** Everything the app ships, from the bundle's files and android.json: { components, texts, problems }. */
export function build(sources, android) {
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
  for (const a of android.artifacts) add(mavenComponent(a, std))
  add(iconComponent(std))
  // Every native library in the APK belongs to a component.
  const owned = new Set(components.flatMap((c) => c.libs ?? []))
  for (const lib of android.apkLibs) if (!owned.has(lib) && !components.some((c) => c.name === lib)) components.push({ name: lib, version: '', license: NOT_FOUND, kind: 'native', from: NOT_FOUND, texts: [] })
  components.sort(byName)
  const problems = components.filter((c) => c.license === NOT_FOUND || c.from === NOT_FOUND || c.texts.length === 0).map((c) => `${c.name}${c.version === '' ? '' : ` ${c.version}`} (${c.kind})`)
  const used = new Set(components.flatMap((c) => c.texts))
  const kept = Object.fromEntries(Object.keys(texts).filter((k) => used.has(k)).sort().map((k) => [k, texts[k]]))
  return { components, texts: kept, problems }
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
  if (list.problems.length > 0) {
    console.error(`\n!!! NO LICENSE FOUND for ${list.problems.length} shipped component(s). They are in the list as "${NOT_FOUND}"; find their license:`)
    for (const p of list.problems) console.error(`!!!   ${p}`)
  }
  if (stale.length > 0) console.error(`out of step with what the app ships: ${stale.join(', ')}. Run: node scripts/make-notices.mjs${refresh ? ' --android' : ''}`)
  else if (check) console.log('the notices are in step with what the app ships')
  return stale.length > 0 || list.problems.length > 0 ? 1 : 0
}

const VALUED = ['--apk', '--out']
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
  const list = build(bundleSources(), JSON.parse(androidText))
  const text = render(list)
  if (check) {
    if (text !== read(out)) stale.push(rel(out))
  } else if (text !== read(out)) {
    writeFileSync(out, text)
    console.log(`wrote ${rel(out)}`)
  }
  return report(list, stale, { check, refresh })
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
