// The demo APK script (scripts/build-demo-apk.sh): what it checks before it builds, what it prints, and that the Gradle properties it passes are
// the ones the build reads. The build itself is `make test-mobile`'s (and the script's real run); here only --dry-run, which builds nothing.

import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const SCRIPT = join(__dirname, '../scripts/build-demo-apk.sh')
const PIN = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
const dir = mkdtempSync(join(tmpdir(), 'pv-demo-'))
const pinFile = join(dir, 'gateway.pin')
writeFileSync(pinFile, `${PIN}\n`)

const run = (...args: string[]) => spawnSync('bash', [SCRIPT, ...args], { encoding: 'utf8', env: { ...process.env, HOME: dir } })

describe('build-demo-apk.sh', () => {
  test('--dry-run says what it would build, from the defaults, and never prints the pin', () => {
    const r = run('--dry-run', '--pin-file', pinFile)
    expect(r.status).toBe(0)
    expect(r.stdout).toContain('-Pphotonvox.apiOrigin=http://10.10.0.80:8113')
    expect(r.stdout).toContain('-Pphotonvox.gatewayUrl=wss://10.10.0.60:8443/v1/device')
    expect(r.stdout).toContain('-Pphotonvox.gatewayPins=<1 pin(s)>')
    expect(r.stdout).toContain('-PpvTargetSdk=36') // not 37: Android 17 would then ask for the local-network permission the app never requests
    expect(r.stdout).toContain('dist/photonvox-demo.apk')
    expect(r.stdout + r.stderr).not.toContain(PIN)
  })

  test('the default pin file is ~/.config/photonvox/gateway-10.10.0.60.pin', () => {
    expect(readFileSync(SCRIPT, 'utf8')).toContain('${HOME}/.config/photonvox/gateway-10.10.0.60.pin')
    const r = run('--dry-run') // HOME is the empty temp dir: no such file
    expect(r.status).toBe(1)
    expect(r.stderr).toContain('no pin')
  })

  test('options replace the defaults; several pins and an OkHttp-style prefix are taken', () => {
    const r = run('--dry-run', '--api-origin', 'https://api.example', '--gateway-url', 'wss://gw.example/v1/device', '--pins', `sha256/${PIN},${PIN}`)
    expect(r.status).toBe(0)
    expect(r.stdout).toContain('-Pphotonvox.apiOrigin=https://api.example')
    expect(r.stdout).toContain('<2 pin(s)>')
    expect(run('--dry-run', '--pins', PIN, '--target-sdk', '37').stdout).toContain('-PpvTargetSdk=37')
  })

  test('a pin file may hold the spare key too, one pin per line; a single pin is said to be a risk', () => {
    const two = join(dir, 'two.pin')
    writeFileSync(two, `${PIN}\n${PIN.replace('AbCd', 'ZyXw')}\n`)
    const r = run('--dry-run', '--pin-file', two)
    expect(r.status).toBe(0)
    expect(r.stdout).toContain('<2 pin(s)>')
    expect(r.stderr).not.toContain('only one pin')
    expect(run('--dry-run', '--pin-file', pinFile).stderr).toContain('only one pin')
  })

  test.each([
    [['--pins', 'not-a-pin'], 'a pin is not the base64'],
    [['--pins', PIN, '--gateway-url', 'ws://10.10.0.60:8443/v1/device'], 'wss://'],
    [['--pins', PIN, '--api-origin', 'ftp://x'], 'http(s)://host'],
    [['--pins', PIN, '--api-origin', 'http://10.10.0.80:8113/path'], 'no path'],
    [['--pins', PIN, '--target-sdk', '35'], 'must be 36 or 37'],
    [['--bogus'], 'unknown option'],
  ])('%j is refused before anything is built', (args, message) => {
    const r = run('--dry-run', ...args)
    expect(r.status).toBe(1)
    expect(r.stderr).toContain(message)
  })

  test('the PhotonID sign-in options: all three go to Gradle as properties; none (the default) leaves them out', () => {
    const none = run('--dry-run', '--pins', PIN)
    expect(none.status).toBe(0)
    expect(none.stdout).not.toContain('oidc')
    expect(none.stderr).toContain('no PhotonID sign-in')
    const r = run('--dry-run', '--pins', PIN, '--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', '123456789012345678', '--oidc-project', '399485154214543363')
    expect(r.status).toBe(0)
    expect(r.stdout).toContain('-Pphotonvox.oidcIssuer=https://id.photonind.com -Pphotonvox.oidcClientId=123456789012345678 -Pphotonvox.oidcProject=399485154214543363')
    expect(r.stderr).toContain('PhotonID sign-in via id.photonind.com')
    expect(r.stdout).not.toContain('oidcRedirectHost')
    const link = run('--dry-run', '--pins', PIN, '--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', '123456789012345678', '--oidc-project', '399485154214543363', '--oidc-redirect-host', 'app.vox.example')
    expect(link.stdout).toContain('-Pphotonvox.oidcRedirectHost=app.vox.example')
    expect(run('--dry-run', '--pins', PIN, '--oidc-redirect-host', 'app.vox.example').status).toBe(1) // not without the sign-in
    expect(r.stdout + r.stderr).not.toContain(PIN)
  })

  test.each([
    [['--oidc-issuer', 'https://id.photonind.com'], 'go together'],
    [['--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', '123456789012'], 'go together'],
    [['--oidc-client-id', '123456789012', '--oidc-project', '399485154214543363'], 'go together'],
    [['--oidc-issuer', 'https://id.photonind.com/path', '--oidc-client-id', '123456789012', '--oidc-project', '399485154214543363'], 'no path'],
    [['--oidc-issuer', 'ftp://id.photonind.com', '--oidc-client-id', '123456789012', '--oidc-project', '399485154214543363'], 'http(s)://host'],
    [['--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', 'abc', '--oidc-project', '399485154214543363'], '--oidc-client-id must be the digits'],
    [['--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', '123456789012', '--oidc-project', 'x1'], '--oidc-project must be'],
  ])('%j is refused before anything is built', (args, message) => {
    const r = run('--dry-run', '--pins', PIN, ...args)
    expect(r.status).toBe(1)
    expect(r.stderr).toContain(message)
  })

  test('--look: the look build (its own id, beside the installed app), only on request; never with a sign-in', () => {
    const r = run('--dry-run', '--look', '--pins', PIN)
    expect(r.status).toBe(0)
    expect(r.stdout).toContain('assembleLook -PpvLook (com.photonind.vox.look, beside the installed app)')
    expect(r.stdout).toContain('dist/photonvox-look.apk')
    const normal = run('--dry-run', '--pins', PIN)
    expect(normal.stdout).not.toMatch(/look/iu)
    expect(normal.stdout).toContain('dist/photonvox-demo.apk')
    const signin = run('--dry-run', '--look', '--pins', PIN, '--oidc-issuer', 'https://id.photonind.com', '--oidc-client-id', '123456789012345678', '--oidc-project', '399485154214543363')
    expect(signin.status).toBe(1)
    expect(signin.stderr).toContain('--look has no sign-in')
    const script = readFileSync(SCRIPT, 'utf8')
    expect(script).toContain('task=assembleLook')
    expect(script).toContain('[ "$look" = 0 ] || args+=(-PpvLook)')
    expect(script).toContain('apk="$mobile/android/app/build/outputs/apk/$variant/app-$variant.apk"')
  })

  test('the look build type exists only with -PpvLook: debug-signed, its own id; it answers neither the pairing link nor the sign-in redirect', () => {
    const app = join(__dirname, '../android/app')
    const gradle = readFileSync(join(app, 'build.gradle'), 'utf8')
    const at = gradle.indexOf('        if (project.hasProperty("pvLook")) {\n            look {')
    expect(at).toBeGreaterThan(0)
    const block = gradle.slice(at, gradle.indexOf('\n        }\n', at))
    expect(block).toContain('initWith debug')
    expect(block).toContain('applicationIdSuffix ".look"')
    expect(block).toContain('signingConfig signingConfigs.debug')
    const types = gradle.indexOf('    buildTypes {')
    expect(at).toBeGreaterThan(types)
    expect(at).toBeLessThan(gradle.indexOf('        release {', types)) // not inside the release block, which the release tests read
    expect(gradle.match(/project\.hasProperty\("pvLook"\)/gu)).toHaveLength(2) // the build type and its resources, nothing else
    expect(gradle).toContain('if (project.hasProperty("pvLook")) look.res.srcDir("src/debug/res")')
    // The look manifest takes away exactly the main manifest's two VIEW filters (the pairing link and the sign-in redirect), and adds nothing else.
    const filters = (xml: string) => [...xml.matchAll(/<intent-filter[^>]*>([\s\S]*?)<\/intent-filter>/gu)].map((m) => ({ open: m[0].slice(0, m[0].indexOf('>') + 1), body: (m[1] ?? '').replace(/\s+/gu, ' ').trim() }))
    const main = filters(readFileSync(join(app, 'src/main/AndroidManifest.xml'), 'utf8')).filter((f) => f.body.includes('android.intent.action.VIEW'))
    const look = readFileSync(join(app, 'src/look/AndroidManifest.xml'), 'utf8')
    expect(main.map((f) => f.body)).toEqual(filters(look).map((f) => f.body))
    expect(filters(look).every((f) => f.open.includes('tools:node="remove"'))).toBe(true)
    expect(main).toHaveLength(2)
    expect(look).not.toMatch(/<(?:uses-permission|service|receiver|provider)\b/u)
    const name = (f: string) => /<string name="app_name">([^<]+)<\/string>/u.exec(readFileSync(join(app, f), 'utf8'))?.[1]
    expect(name('src/main/res/values/strings.xml')).toBe('PhotonVox')
    expect(name('src/look/res/values/strings.xml')).toBe('Vox look')
  })

  test('the Gradle build reads the property names the script passes', () => {
    const gradle = readFileSync(join(__dirname, '../android/app/build.gradle'), 'utf8')
    for (const p of ['photonvox.apiOrigin', 'photonvox.gatewayUrl', 'photonvox.gatewayPins', 'photonvox.gatewaySpkiPins', 'photonvox.oidcIssuer', 'photonvox.oidcClientId', 'photonvox.oidcProject']) {
      expect(gradle).toContain(`"${p}"`)
    }
    const script = readFileSync(SCRIPT, 'utf8')
    for (const p of ['photonvox.apiOrigin', 'photonvox.gatewayUrl', 'photonvox.gatewayPins', 'photonvox.oidcIssuer', 'photonvox.oidcClientId', 'photonvox.oidcProject']) {
      expect(script).toContain(`-P${p}=`)
    }
    expect(script).toContain('"-PpvTargetSdk=$target"')
    expect(readFileSync(join(__dirname, '../android/build.gradle'), 'utf8')).toContain('"pvTargetSdk"')
  })
})
