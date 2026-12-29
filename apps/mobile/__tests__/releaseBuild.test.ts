// The release APK script (scripts/build-release-apk.sh, docs/ANDROID-RELEASE.md) and the release half of app/build.gradle: a release is signed with
// Photon's own key from committed code, or not made at all. The script runs in a throwaway git repo with stand-ins for the JDK, the SDK's tools and
// Gradle; no key is made and nothing is signed. The Gradle half's refusals are run for real by scripts/check-release-refused.sh (make test-mobile).

import { spawnSync } from 'node:child_process'
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'

const PIN = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
const SPARE = 'ZyXwVuTsRqPoNmLkJiHgFeDcBa0123456789+/AbCdE='
const CERT = 'ab'.repeat(32)
const root = mkdtempSync(join(tmpdir(), 'pv-release-'))
const repo = join(root, 'repo')
const mobile = join(repo, 'apps/mobile')
const SCRIPT = join(mobile, 'scripts/build-release-apk.sh')
const keystore = join(root, 'keys/release.keystore')
const passwordFile = join(root, 'keys/release.pass')
const PASSWORD = 'not-a-real-password'

function put(path: string, text: string, mode?: number): void {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, text)
  if (mode !== undefined) chmodSync(path, mode)
}
const notice = (version: string) => `// words\nexport const EMERGENCY_NOTICE_VERSION = '${version}'\n`
const git = (...args: string[]) =>
  spawnSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', ...args], { encoding: 'utf8' })

beforeAll(() => {
  for (const s of ['build-release-apk.sh', 'toolchain.sh']) {
    mkdirSync(join(mobile, 'scripts'), { recursive: true })
    copyFileSync(join(__dirname, '../scripts', s), join(mobile, 'scripts', s))
    chmodSync(join(mobile, 'scripts', s), 0o755)
  }
  put(join(repo, '.gitignore'), 'google-services.json\nbuild/\ndist/\n')
  put(join(mobile, 'android/app/google-services.json'), '{}')
  // Gradle's stand-in: notes its arguments and leaves an APK where the real one does.
  // FAKE_GRADLE_FAIL: the APK is made, then the build fails (a task after packaging).
  put(join(mobile, 'android/gradlew'), `#!/bin/sh\nfor a in "$@"; do echo "$a"; done > "${root}/gradle-args"\nmkdir -p app/build/outputs/apk/release\necho apk > app/build/outputs/apk/release/app-release.apk\n[ -z "$FAKE_GRADLE_FAIL" ] || exit 1\n`, 0o755)
  put(join(mobile, 'src/emergency/notice.ts'), notice('2027-01-15'))
  // make-notices' stand-in: notes its arguments; FAKE_NOTICES is its exit code (1: the notices are out of step with the APK).
  put(join(mobile, 'scripts/make-notices.mjs'), `import { writeFileSync } from 'node:fs'\nwriteFileSync(${JSON.stringify(join(root, 'notices-args'))}, process.argv.slice(2).join('\\n'))\nif (process.env.FAKE_NOTICES === '1') console.error('the notices are out of step')\nprocess.exitCode = Number(process.env.FAKE_NOTICES ?? '0')\n`)
  put(join(root, 'bin/npm'), '#!/bin/sh\nexit 0\n', 0o755)
  put(join(root, 'jdk/bin/java'), '#!/bin/sh\necho \'openjdk version "21.0.1"\' >&2\n', 0o755)
  mkdirSync(join(root, 'sdk/platforms/android-37'), { recursive: true })
  put(join(root, 'sdk/build-tools/37.0.0/apksigner'), '#!/bin/sh\n[ -n "$FAKE_SIGNER" ] || exit 1\nprintf "%b" "$FAKE_SIGNER"\n', 0o755)
  put(join(root, 'sdk/build-tools/37.0.0/aapt2'), '#!/bin/sh\nprintf "%b" "$FAKE_BADGING"\n', 0o755)
  put(keystore, 'not a key')
  put(passwordFile, `${PASSWORD}\n`)
  git('init', '-q')
  git('add', '-A')
  expect(git('commit', '-q', '-m', 'x').status).toBe(0)
})
afterAll(() => rmSync(root, { recursive: true, force: true }))

const versionCode = () => spawnSync('git', ['-C', repo, 'log', '-1', '--date=format-local:%y%j%H%M', '--format=%cd'], { encoding: 'utf8', env: { ...process.env, TZ: 'UTC' } }).stdout.trim()
const signer = (dn = 'CN=Photon Industries', cert = CERT) => `V2 Signer: certificate DN: ${dn}\\nV2 Signer: certificate SHA-256 digest: ${cert}\\n`
const badging = (code: string, extra = '') => `package: name='com.photonind.vox' versionCode='${code}' versionName='0.1.0' platformBuildVersionName='17'\\n${extra}`
function run(args: string[], env: Record<string, string> = {}) {
  const r = spawnSync('bash', [SCRIPT, ...args], {
    encoding: 'utf8',
    env: {
      ...process.env, HOME: root, PATH: `${join(root, 'bin')}:${process.env['PATH']}`, JAVA_HOME: join(root, 'jdk'), ANDROID_HOME: join(root, 'sdk'),
      FAKE_SIGNER: signer(), FAKE_BADGING: badging(versionCode()), ...env,
    },
  })
  expect(r.stdout + r.stderr).not.toContain(PASSWORD)
  expect(r.stdout + r.stderr).not.toContain(PIN)
  return r
}
const GOOD = ['--api-origin', 'https://api.example', '--gateway-url', 'wss://gw.example/v1/device', '--pins', `${PIN},${SPARE}`, '--keystore', keystore, '--password-file', passwordFile]
const without = (option: string) => {
  const i = GOOD.indexOf(option)
  return [...GOOD.slice(0, i), ...GOOD.slice(i + 2)]
}

describe('build-release-apk.sh', () => {
  test('builds assembleRelease with the key and both pins, checks the APK and says what it is', () => {
    const r = run(GOOD)
    expect(r.stderr).not.toContain('build-release-apk:')
    expect(r.status).toBe(0)
    const args = readFileSync(join(root, 'gradle-args'), 'utf8').split('\n')
    expect(args).toEqual(expect.arrayContaining([
      'assembleRelease', '-Pphotonvox.apiOrigin=https://api.example', `-Pphotonvox.gatewayPins=${PIN},${SPARE}`, `-Pphotonvox.releaseKeystore=${keystore}`,
      `-Pphotonvox.releasePasswordFile=${passwordFile}`, '-Pphotonvox.releaseKeyAlias=photonvox',
    ]))
    const out = join(mobile, `dist/photonvox-${versionCode()}.apk`)
    expect(existsSync(out)).toBe(true)
    expect(r.stdout).toContain(out)
    expect(r.stdout).toContain(`version: 0.1.0 (${versionCode()}), commit ${git('rev-parse', '--short=10', 'HEAD').stdout.trim()}`)
    expect(r.stdout).toContain(`signing certificate SHA-256: ${CERT}`)
  })

  test.each([
    ['--keystore', 'nothing else will do'],
    ['--password-file', 'nothing else will do'],
    ['--api-origin', '--api-origin must be https://'],
    ['--gateway-url', 'wss://'],
    ['--pins', 'or --no-pins'],
  ])('without %s nothing is built', (option, message) => {
    const r = run([...without(option), '--dry-run'])
    expect(r.status).toBe(1)
    expect(r.stderr).toContain(message)
  })

  test('one pin is refused: a release carries a spare key too; --no-pins is the other way', () => {
    for (const pins of [PIN, `${PIN},${PIN}`]) {
      const r = run([...without('--pins'), '--pins', pins, '--dry-run'])
      expect(r.status).toBe(1)
      expect(r.stderr).toContain('needs a second pin')
    }
    const none = run([...without('--pins'), '--no-pins', '--dry-run'])
    expect(none.status).toBe(0)
    expect(none.stderr).toContain('no pins (the ordinary certificate check)')
    expect(run([...GOOD, '--no-pins', '--dry-run']).status).toBe(1)
    expect(run([...without('--pins'), '--no-pins']).status).toBe(0)
    expect(readFileSync(join(root, 'gradle-args'), 'utf8').split('\n')).toContain('-Pphotonvox.gatewayPins=none')
  })

  test('plain http is refused, a key inside the repo is refused, a missing Firebase file needs --without-push', () => {
    expect(run([...without('--api-origin'), '--api-origin', 'http://10.10.0.80:8113', '--dry-run']).status).toBe(1)
    const inside = join(repo, 'dist/release.keystore')
    put(inside, 'not a key')
    const r = run([...without('--keystore'), '--keystore', inside, '--dry-run'])
    expect(r.status).toBe(1)
    expect(r.stderr).toContain('inside the repo')
    const firebase = join(mobile, 'android/app/google-services.json')
    rmSync(firebase)
    const push = run([...GOOD, '--dry-run'])
    expect(push.status).toBe(1)
    expect(push.stderr).toContain('would never ring while it is closed')
    expect(run([...GOOD, '--without-push', '--dry-run']).status).toBe(0)
    put(firebase, '{}')
  })

  test('a 911 notice that is still a draft is refused, unless the build says it stays on our own phones', () => {
    const file = join(mobile, 'src/emergency/notice.ts')
    const commit = (text: string) => {
      put(file, text)
      expect(git('commit', '-q', '-am', 'notice').status).toBe(0)
    }
    commit(notice('draft-2026-12-22'))
    const r = run([...GOOD, '--dry-run'])
    expect(r.status).toBe(1)
    expect(r.stderr).toContain('still a draft (draft-2026-12-22)')
    expect(run([...GOOD, '--draft-911-text', '--dry-run']).status).toBe(0)
    commit('// no version')
    expect(run([...GOOD, '--draft-911-text', '--dry-run']).status).toBe(1)
    commit(notice('2027-01-15'))
    expect(run([...GOOD, '--dry-run']).status).toBe(0)
  })

  test("the script reads the app's own notice file", () => {
    expect(readFileSync(join(__dirname, '../src/emergency/notice.ts'), 'utf8')).toMatch(/^export const EMERGENCY_NOTICE_VERSION = '[^']+'$/mu)
  })

  test('changes that are not committed are refused, also a new file', () => {
    const stray = join(repo, 'stray.txt')
    writeFileSync(stray, 'x')
    const r = run([...GOOD, '--dry-run'])
    rmSync(stray)
    expect(r.status).toBe(1)
    expect(r.stderr).toContain('not committed')
    expect(run([...GOOD, '--dry-run']).status).toBe(0)
  })

  test.each([
    ['the debug key', { FAKE_SIGNER: signer('CN=Android Debug, O=Android, C=US') }, "Android's public debug key"],
    ['no valid signature', { FAKE_SIGNER: '' }, 'signature is not valid'],
    ['two signers', { FAKE_SIGNER: signer() + signer('CN=Other', 'cd'.repeat(32)) }, 'exactly one signer'],
    ['a debuggable build', { FAKE_BADGING: badging('263562221', 'application-debuggable\\n') }, 'debuggable'],
    ['the old constant version code', { FAKE_BADGING: badging('1') }, 'no real version code'],
    ["another commit's version code", { FAKE_BADGING: badging('250010000') }, 'not 2'],
  ])('a finished APK with %s is not handed out, and is not left behind either', (_name, env, message) => {
    rmSync(join(mobile, 'dist'), { recursive: true, force: true })
    const r = run(GOOD, env)
    expect(r.status).toBe(1)
    expect(r.stderr).toContain(message)
    expect(existsSync(join(mobile, 'dist'))).toBe(false)
    // Review 3, M1: a refused release leaves no signed APK where Gradle made it, for --check-apk to pass later.
    expect(existsSync(join(mobile, 'android/app/build/outputs/apk/release/app-release.apk'))).toBe(false)
  })

  test('the open-source notices must be the list of what the finished APK ships, or nothing is handed out (fails closed)', () => {
    rmSync(join(mobile, 'dist'), { recursive: true, force: true })
    const ok = run(GOOD)
    expect(ok.status).toBe(0)
    expect(readFileSync(join(root, 'notices-args'), 'utf8').split('\n')).toEqual(['--check', '--android', '--release', '--apk', join(mobile, 'android/app/build/outputs/apk/release/app-release.apk')])
    rmSync(join(mobile, 'dist'), { recursive: true, force: true })
    for (const code of ['1', '2']) { // out of step, or the check itself could not run (exit 2): both refuse
      const r = run(GOOD, { FAKE_NOTICES: code })
      expect(r.status).toBe(1)
      expect(r.stderr).toContain("open-source notices are out of step with what this APK ships")
      expect(existsSync(join(mobile, 'dist'))).toBe(false)
      expect(existsSync(join(mobile, 'android/app/build/outputs/apk/release/app-release.apk'))).toBe(false)
    }
    // And --check-apk checks the notices against the APK it is given.
    const apk = join(root, 'some.apk')
    writeFileSync(apk, 'apk')
    expect(run(['--check-apk', apk], { FAKE_NOTICES: '1' }).status).toBe(1)
    expect(readFileSync(join(root, 'notices-args'), 'utf8').split('\n')).toEqual(['--check', '--android', '--release', '--apk', apk])
  })

  test('a Gradle run that fails after packaging leaves no signed APK behind (review 3, adversary 7)', () => {
    const r = run(GOOD, { FAKE_GRADLE_FAIL: '1' })
    expect(r.status).toBe(1)
    expect(r.stderr).toContain('the Gradle build failed')
    expect(existsSync(join(mobile, 'android/app/build/outputs/apk/release/app-release.apk'))).toBe(false)
    // A release that is handed out keeps its checked APK.
    expect(run(GOOD).status).toBe(0)
    expect(existsSync(join(mobile, 'android/app/build/outputs/apk/release/app-release.apk'))).toBe(true)
  })

  test('--check-apk does the same checks on a finished APK, against this commit', () => {
    const apk = join(root, 'some.apk')
    writeFileSync(apk, 'apk')
    const ok = run(['--check-apk', apk])
    expect(ok.status).toBe(0)
    expect(ok.stdout).toContain(CERT)
    expect(run(['--check-apk', apk], { FAKE_SIGNER: signer('CN=Android Debug, O=Android, C=US') }).status).toBe(1)
    // Review 3, M1: an APK of another commit (its version code) is refused, and so is a working copy with changes.
    const other = run(['--check-apk', apk], { FAKE_BADGING: badging('250010000') })
    expect(other.status).toBe(1)
    expect(other.stderr).toContain('not 2')
    const stray = join(repo, 'stray.txt')
    writeFileSync(stray, 'x')
    const dirty = run(['--check-apk', apk])
    rmSync(stray)
    expect(dirty.status).toBe(1)
    expect(dirty.stderr).toContain('not committed')
    expect(existsSync(apk)).toBe(true) // the APK it was given stays
  })
})

describe('app/build.gradle', () => {
  const gradle = readFileSync(join(__dirname, '../android/app/build.gradle'), 'utf8')
  const buildTypes = gradle.slice(gradle.indexOf('    buildTypes {'), gradle.indexOf('dependencies {'))

  test('a release is never signed with the debug key, and packaging one is refused without its own', () => {
    const release = buildTypes.slice(buildTypes.indexOf('        release {'))
    expect(release).toContain('signingConfig signingConfigs.release')
    expect(release).not.toContain('signingConfigs.debug')
    expect(gradle).toContain('gradle.taskGraph.whenReady')
    expect(gradle).toMatch(/if \(problem\) throw new GradleException\(/u)
    for (const p of ['releaseKeystore', 'releasePasswordFile', 'releaseKeyAlias']) expect(gradle).toContain(`pvProp("photonvox.${p}")`)
  })

  test('the version code and commit come from git, not from a constant', () => {
    expect(gradle).toContain('versionCode pvVersionCode')
    expect(gradle).toContain('buildConfigField "String", "PV_COMMIT", pvQuote(pvCommit)')
    expect(gradle).not.toMatch(/versionCode \d/u)
  })

  test("React Native's developer support is on only in a debug build made with -PpvDevServer", () => {
    expect(gradle).toContain('buildConfigField "boolean", "PV_DEV_SERVER", "false"')
    expect(gradle.match(/"PV_DEV_SERVER"/gu)).toHaveLength(2)
    expect(buildTypes.slice(0, buildTypes.indexOf('        release {'))).toContain('"PV_DEV_SERVER", project.hasProperty("pvDevServer").toString()')
    const app = readFileSync(join(__dirname, '../android/app/src/main/java/com/photonind/vox/MainApplication.kt'), 'utf8')
    expect(app).toContain('useDevSupport = BuildConfig.PV_DEV_SERVER')
  })

  test('the Gradle download is checked against its published SHA-256', () => {
    const wrapper = readFileSync(join(__dirname, '../android/gradle/wrapper/gradle-wrapper.properties'), 'utf8')
    expect(wrapper).toMatch(/^distributionSha256Sum=[0-9a-f]{64}$/mu)
  })
})
