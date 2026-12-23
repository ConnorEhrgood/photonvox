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
