#!/usr/bin/env node
// The A1 harness (docs/A1-PLAN.md §12.7): a headless Chromium device for staging's proofs (L1, L2: engine/staging/prove-apps.sh), built
// from the REAL @photonvox/calling (core plus src/web: WebCrypto keys kept non-extractable in IndexedDB, the WebSocket transport, the
// browser's RTCPeerConnection), the page in page/device.ts. Each device is a Chromium profile of its own in
// ~/.config/photonvox/a1-devices/<device>/ (0700; $A1_DEVICES moves it), so its key survives between runs, as a browser's would.
//
//   node engine/staging/a1/device.mjs <device> [options] pair                      the code on standard input: a bare code, or what
//                                                                                   `manage pairing-code` prints (it is never shown)
//   node engine/staging/a1/device.mjs <device> [options] enroll <tenant> <user>    PhotonID's way in (POST /tenants/{t}/me/devices): a
//                                                                                   token for the user's linked person on standard input,
//                                                                                   never shown; the device then belongs to that person,
//                                                                                   so DELETE /me/devices/{id} signs it out (L2 #7)
//   node engine/staging/a1/device.mjs <device> [options] <command> [args] [then <command> [args]]...     one session, in order
//   node engine/staging/a1/device.mjs <device> [options] serve                     commands one a line on standard input, `quit` ends
//   node engine/staging/a1/device.mjs build | selftest [seconds]                   the page's bundle; a call inside the page, measured
// Commands: info | forget | start | status | call <to> | answer-next [delay ms] | decline-next [busy|decline] | no-ring <seconds> (ok only
//   if nothing rang and the session and the line were ready all along) | hold | resume | transfer <to> | attend <to> (a consultation call
//   to <to>, then the attended transfer) | park | pickup <slot> | hangup | dtmf <digits> | measure [seconds] | wait <seconds> | mark (the
//   time a sign-out is measured from: sent right before the API call) | wait-signed-out [seconds] | probe good|replay|other-key|wrong-host |
//   events
// Options: --api <url> (vox-api, default http://10.10.0.80:8113) | --pin <SPKI pin> (default: ~/.config/photonvox/gateway-<host>.pin, which
//   gateway/install.sh writes) | --ca <PEM> (the pin of that certificate) | --media browser|fake | --relay[=udp|tcp|tls] | --keep-key |
//   --timeout <seconds> | --origin <url> (default http://localhost:5183, in the gateway's VOX_GATEWAY_ORIGINS) | --proxy <url> | --again
//   (pair again, forgetting this profile's device) | --events | --chrome <path> | --browser chromium|firefox|webkit (Playwright's own build of
//   that version, taken with PLAYWRIGHT_BROWSERS_PATH; a profile belongs to one browser. Firefox and WebKit take the gateway's test
//   certificate by ignoreHTTPSErrors, which TURN over TLS does not follow: --relay=tls is Chromium's alone. WebKit is Safari's engine with the
//   same WebRTC library, on Linux: near Safari, not Safari)
// Each command prints one JSON line (states, reasons, counts, codec names, candidate types, audio levels; never a code, a key, SDP, an
// address or a TURN credential). The exit code is 0 when every command did what it was asked, 1 otherwise, 2 for a refusal or bad usage.
//
// Never 911, 933, 988, 112 or an N11: `call`, `transfer`, `attend` and `pickup` refuse any 8 digits or fewer that end in one (so with an
// outside-line prefix, a leading 1 or after a feature code: *67411), and anything but digits and * # + - ( ) . and space (full-width or other
// scripts' digits, invisible characters), before a browser starts; `dtmf` refuses digits holding 911, 933 or 988 (docs/A1-PLAN.md §4; the
// emergency rules are proven against in-process fakes only). The page also refuses what @photonvox/calling's route() reads as one.
// Chromium is Playwright's cached build (~/.cache/ms-playwright/chromium-*), driven by web/'s playwright-core (web/package-lock.json pins it);
// its fake microphone plays .build/tone.wav (440 Hz and 660 Hz halves, as spikes/a0-webrtc/make-tone.py), and the gateway's self-signed
// certificate is taken by its SPKI pin alone (--ignore-certificate-errors-spki-list), never by ignoring every certificate. `--media fake` uses
// the package's own FakeMedia: only the test against vox-gateway-testbed, whose fake FreeSWITCH answers with SDP no browser takes, does.
import { createHash, X509Certificate } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const REPO = resolve(HERE, '../../..')
const WEB = join(REPO, 'web')
const BUILD = join(HERE, '.build')
const CONF = join(homedir(), '.config/photonvox')
const DEVICES = process.env.A1_DEVICES || join(CONF, 'a1-devices')

const SESSION = new Set(['status', 'call', 'answer-next', 'decline-next', 'no-ring', 'hold', 'resume', 'transfer', 'attend', 'park', 'pickup',
  'hangup', 'dtmf', 'measure', 'wait', 'wait-signed-out'])
const ARGS = { info: [0, 0], forget: [0, 0], start: [0, 0], status: [0, 0], stop: [0, 0], events: [0, 0], mark: [0, 0], enroll: [2, 2], call: [1, 1], 'answer-next': [0, 1],
  'decline-next': [0, 1], 'no-ring': [1, 1], hold: [0, 0], resume: [0, 0], transfer: [1, 1], attend: [1, 1], park: [0, 0], pickup: [1, 1],
  hangup: [0, 0], dtmf: [1, 1], measure: [0, 1], wait: [1, 1], 'wait-signed-out': [0, 1], probe: [1, 1] }
const PROBES = ['good', 'replay', 'other-key', 'wrong-host']

class Refused extends Error {}
const out = (o) => process.stdout.write(JSON.stringify(o) + '\n')

// ---- what the harness never dials ----

/** Whether a dialed string is, or could become, an emergency, 933, 988, 112 or N11 call: broad on purpose, as a test never needs one.
 *  Anything but ASCII digits and * # + - ( ) . and space is refused outright (full-width or other scripts' digits, invisible characters,
 *  letters); then any 8 digits or fewer that end in an N11, 933, 988 or 112 are, so with an outside-line prefix (9911), a leading 1 (1911)
 *  or after a feature code (*67411: FusionPBX's call privacy code transfers to what follows). prove-apps.sh's `safe` is the same rule. */
export function forbidden(dialed) {
  const s = String(dialed)
  if (/[^0-9*#+\-(). ]/u.test(s)) return true
  const digits = s.replace(/[^0-9]/gu, '')
  return digits.length <= 8 && /(?:[2-9]11|933|988|112)$/u.test(digits)
}

function checkCommand(cmd, args) {
  if (!(cmd in ARGS) && !['pair', 'serve'].includes(cmd)) throw new Refused(`no command ${cmd}`)
  const [lo, hi] = ARGS[cmd] ?? [0, 0]
  if (args.length < lo || args.length > hi) throw new Refused(`${cmd} takes ${lo === hi ? lo : `${lo} to ${hi}`} argument(s)`)
  const n = (s, what) => { if (!/^\d{1,6}$/u.test(s)) throw new Refused(`${cmd}: ${what} must be a whole number`); return Number(s) }
  switch (cmd) {
    case 'call': case 'transfer': case 'attend':
      if (forbidden(args[0])) throw new Refused(`${cmd} ${args[0]}: the harness never dials an emergency, 933, 988, 112 or N11 number`)
      if (!/^\+?[0-9*#]{1,32}$/u.test(args[0])) throw new Refused(`${cmd}: ${args[0]} is not a number to dial`)
      return { to: args[0] }
    case 'pickup':
      if (!/^[0-9]{1,4}$/u.test(args[0]) || forbidden(args[0])) throw new Refused(`pickup: ${args[0]} is not a parking slot the harness takes`)
      return { slot: args[0] }
    case 'answer-next': return { delay_ms: args[0] ? n(args[0], 'the delay') : 0 }
    case 'decline-next':
      if (args[0] && !['busy', 'decline'].includes(args[0])) throw new Refused('decline-next: busy or decline')
      return { reason: args[0] || 'decline' }
    case 'no-ring': case 'wait': return { seconds: n(args[0], 'the time') }
    case 'measure': return { seconds: args[0] ? n(args[0], 'the time') : 5 }
    case 'wait-signed-out': return args[0] ? { timeout_s: n(args[0], 'the time') } : {}
    case 'dtmf':
      if (!/^[0-9*#A-D]{1,32}$/u.test(args[0])) throw new Refused('dtmf: digits, * # and A-D')
      // Digits sent in a call can dial too (a far end that gives a dial tone): never 911, 933 or 988 among them.
      if (/911|933|988/u.test(args[0])) throw new Refused(`dtmf ${args[0]}: the harness never dials an emergency, 933 or 988 number, as digits either`)
      return { digits: args[0] }
    case 'probe':
      if (!PROBES.includes(args[0])) throw new Refused(`probe: one of ${PROBES.join(', ')}`)
      return { kind: args[0] }
    case 'enroll':
      if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u.test(args[0])) throw new Refused('enroll: the organization id first')
      if (!/^[a-z0-9][a-z0-9_-]{0,63}$/u.test(args[1])) throw new Refused('enroll: then a user key, e.g. u-cy')
      return { tenant: args[0], user: args[1] }
    default: return {}
  }
}

// ---- the command line ----

function parse(argv) {
  const o = { api: 'http://10.10.0.80:8113', media: 'browser', browser: 'chromium', origin: 'http://localhost:5183', timeout: 30, keepKey: false, again: false,
              events: false }
  const rest = []
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    const val = () => { if (i + 1 >= argv.length) throw new Refused(`${a} takes a value`); return argv[++i] }
    if (a === '--api') o.api = val()
    else if (a === '--pin') o.pin = val()
    else if (a === '--ca') o.ca = val()
    else if (a === '--media') o.media = val()
    else if (a === '--relay' || a.startsWith('--relay=')) o.relay = a.includes('=') ? a.split('=')[1] : 'any'
    else if (a === '--keep-key') o.keepKey = true
    else if (a === '--timeout') o.timeout = Number(val())
    else if (a === '--origin') o.origin = val()
    else if (a === '--proxy') o.proxy = val()
    else if (a === '--again') o.again = true
    else if (a === '--events') o.events = true
    else if (a === '--chrome') o.chrome = val()
    else if (a === '--browser') o.browser = val()
    else if (a.startsWith('--')) throw new Refused(`unknown option ${a}`)
    else rest.push(a)
  }
  if (!['chromium', 'firefox', 'webkit'].includes(o.browser)) throw new Refused('--browser chromium, firefox or webkit')
  if (!['browser', 'fake'].includes(o.media)) throw new Refused('--media browser or fake')
  if (o.relay !== undefined && !['any', 'udp', 'tcp', 'tls'].includes(o.relay)) throw new Refused('--relay, --relay=udp, tcp or tls')
  if (!(o.timeout >= 1 && o.timeout <= 600)) throw new Refused('--timeout: 1 to 600 seconds')
  if (o.pin !== undefined && !/^[A-Za-z0-9+/]{43}=$/u.test(o.pin)) throw new Refused('--pin: a base64 SHA-256 SPKI pin')
  if (!/^https?:\/\/[a-z0-9.-]+(:\d+)?$/u.test(o.origin)) throw new Refused('--origin: scheme://host[:port]')
  const steps = []
  let cur = []
  for (const a of rest.slice(1)) {
    if (a === 'then') { steps.push(cur); cur = [] } else cur.push(a)
  }
  steps.push(cur)
  return { name: rest[0], o, steps: steps.filter((s) => s.length > 0).map(([cmd, ...args]) => ({ cmd, args, a: checkCommand(cmd, args) })) }
}

// ---- the page: its bundle, the tone, the browser ----

function newest(path) {
  const st = statSync(path)
  if (!st.isDirectory()) return st.mtimeMs
  return Math.max(st.mtimeMs, ...readdirSync(path).map((n) => newest(join(path, n))))
}

async function build(force = false) {
  const bundle = join(BUILD, 'device.js')
  const sources = [join(HERE, 'page'), join(REPO, 'packages/calling/src'), join(REPO, 'packages/calling/test/fakePeer.ts'), fileURLToPath(import.meta.url)]
  if (!force && existsSync(bundle) && statSync(bundle).mtimeMs >= Math.max(...sources.map(newest))) return bundle
  const need = createRequire(join(WEB, 'package.json'))
  let vite
  try {
    vite = await import(pathToFileURL(need.resolve('vite')).href)
  } catch {
    throw new Refused(`web/ has no node_modules (vite): run npm ci in ${WEB}`)
  }
  const tmp = join(BUILD, `tmp-${process.pid}`)
  await vite.build({
    configFile: false, root: HERE, logLevel: 'warn',
    resolve: { alias: [
      { find: /^@photonvox\/calling$/u, replacement: join(REPO, 'packages/calling/src/core/index.ts') },
      { find: /^@photonvox\/calling\/web$/u, replacement: join(REPO, 'packages/calling/src/web/index.ts') },
    ] },
    build: { outDir: tmp, emptyOutDir: true, minify: false, sourcemap: false, target: 'es2022', copyPublicDir: false,
             lib: { entry: join(HERE, 'page/device.ts'), formats: ['iife'], name: 'A1Device', fileName: () => 'device.js' } },
  })
  renameSync(join(tmp, 'device.js'), bundle)          // whole, so devices started at once never read half a bundle
  rmSync(tmp, { recursive: true, force: true })
  return bundle
}

/** spikes/a0-webrtc/make-tone.py's tone: 10 s of 440 Hz / 660 Hz halves, 48 kHz mono 16-bit, -12 dBFS (the fake microphone loops it). */
function tone() {
  const path = join(BUILD, 'tone.wav')
  if (existsSync(path)) return path
  const rate = 48000
  const n = rate * 10
  const b = Buffer.alloc(44 + n * 2)
  b.write('RIFF', 0); b.writeUInt32LE(36 + n * 2, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22)
  b.writeUInt32LE(rate, 24); b.writeUInt32LE(rate * 2, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i++) {
    const f = Math.floor(i / (rate / 2)) % 2 === 0 ? 440 : 660
    b.writeInt16LE(Math.trunc(8191 * Math.sin((2 * Math.PI * f * i) / rate)), 44 + i * 2)
  }
  writeFileSync(path + '.new', b)
  renameSync(path + '.new', path)
  return path
}

function chrome(o) {
  if (o.chrome || process.env.A1_CHROME) return o.chrome || process.env.A1_CHROME
  const cache = join(homedir(), '.cache/ms-playwright')
  const found = existsSync(cache) ? readdirSync(cache).filter((d) => /^chromium-\d+$/u.test(d)).sort((a, b) => Number(b.split('-')[1]) - Number(a.split('-')[1])) : []
  for (const d of found) {
    const p = join(cache, d, 'chrome-linux64/chrome')
    if (existsSync(p)) return p
  }
  throw new Refused(`no Chromium in ${cache} (Playwright's cache): give --chrome or A1_CHROME`)
}

/** The SPKI pin of a PEM certificate, as Chromium's --ignore-certificate-errors-spki-list takes it (base64 SHA-256 of the SPKI DER). */
export function pinOf(pem) {
  const spki = new X509Certificate(pem).publicKey.export({ type: 'spki', format: 'der' })
  return createHash('sha256').update(spki).digest('base64')
}

async function browser(o, profile, pin) {
  const need = createRequire(join(WEB, 'package.json'))
  let kind
  try {
    kind = need('playwright-core')[o.browser]
  } catch {
    throw new Refused(`web/ has no node_modules (playwright-core): run npm ci in ${WEB}`)
  }
  const bundle = await build()
  const args = ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${tone()}`,
                '--autoplay-policy=no-user-gesture-required', '--disable-features=WebRtcHideLocalIpsWithMdns,LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights']
  // The page is fulfilled by Playwright with no real connection behind it, so Chrome treats its origin as public and its Local Network
  // Access check blocks the socket to staging's private 10.10.0.60 ("the socket did not open", L1 2026-12-12; SPIKES §2a). A real
  // gateway has a public address (decision 21), so this is the harness's alone.
  if (pin) args.push(`--ignore-certificate-errors-spki-list=${pin}`)
  if (o.proxy) args.push(`--proxy-server=${o.proxy}`, '--proxy-bypass-list=<-loopback>')
  mkdirSync(profile, { recursive: true, mode: 0o700 })
  const ctx = o.browser === 'chromium'
    ? await kind.launchPersistentContext(join(profile, 'chrome'), { executablePath: chrome(o), headless: true, args })
    // Firefox's fake microphone is a steady tone; its addresses are given as they are, as after a user's yes to the microphone.
    : await kind.launchPersistentContext(join(profile, o.browser), { headless: true, ignoreHTTPSErrors: true, ...(o.browser === 'firefox'
      ? { firefoxUserPrefs: { 'media.navigator.streams.fake': true, 'media.navigator.permission.disabled': true, 'media.autoplay.default': 0,
                              'media.peerconnection.ice.obfuscate_host_addresses': false } } : {}) })
  if (o.browser !== 'firefox') await ctx.grantPermissions(['microphone'], { origin: o.origin })
  // The page is served by Playwright at the origin the gateway allows (a secure context: http://localhost is one), never by a server.
  await ctx.route(`${o.origin}/**`, (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/device.js') return route.fulfill({ contentType: 'text/javascript', body: readFileSync(bundle, 'utf8') })
    return route.fulfill({ contentType: 'text/html', body: '<!doctype html><meta charset="utf-8"><title>A1 device</title><script src="/device.js"></script>' })
  })
  // WebKit gives no way to take a test certificate for a WebSocket, so its signaling goes through this process, which takes the gateway's by its pin alone.
  // What it says (its descriptions) and its sound are WebKit's own.
  if (o.browser === 'webkit') {
    const { ws: NodeSocket } = need(join(WEB, 'node_modules/playwright-core/lib/utilsBundle.js'))
    await ctx.routeWebSocket(/^wss:/u, (side) => {
      const up = new NodeSocket(side.url(), 'photonvox.calling.v1', { origin: o.origin, rejectUnauthorized: false })
      const waiting = []
      up.on('upgrade', (res) => {
        if (!(pin ?? '').split(',').includes(pinOf(res.socket.getPeerCertificate().raw))) up.terminate()
      })
      up.on('open', () => { for (const m of waiting.splice(0)) up.send(m) })
      up.on('message', (m, binary) => side.send(binary ? m : m.toString()))
      up.on('close', (code, why) => { void side.close({ code: code >= 3000 || code === 1000 ? code : 1000, reason: why.toString() }).catch(() => undefined) })
      up.on('error', () => { void side.close({ code: 3000 }).catch(() => undefined) })
      side.onMessage((m) => { if (up.readyState === 1) up.send(m); else waiting.push(m) })
      side.onClose(() => up.close())
    })
  }
  const page = ctx.pages()[0] ?? await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error' && process.env.A1_DEBUG) process.stderr.write(`[page] ${m.text().slice(0, 300)}\n`) })
  await page.goto(`${o.origin}/`)
  await page.waitForFunction(() => window.a1 !== undefined)
  const run = (cmd, a) => page.evaluate(([c, x]) => window.a1.run(c, x), [cmd, a])
  return { ctx, run, version: await page.evaluate(() => window.a1.version) }
}

// ---- a device's own folder ----

function folder(name) {
  if (!/^[a-z0-9][a-z0-9-]{0,30}$/u.test(name ?? '')) throw new Refused('a device name is 1-31 of a-z, 0-9 and -, e.g. cy or ada-2')
  mkdirSync(DEVICES, { recursive: true, mode: 0o700 })
  chmodSync(DEVICES, 0o700)
  return join(DEVICES, name)
}
const metaOf = (dir) => (existsSync(join(dir, 'meta.json')) ? JSON.parse(readFileSync(join(dir, 'meta.json'), 'utf8')) : undefined)

function pinFor(o, meta) {
  if (o.pin) return o.pin
  if (o.ca) return pinOf(readFileSync(o.ca, 'utf8'))
  const host = meta ? new URL(meta.gateway_url.replace(/^wss:/u, 'https:')).hostname : undefined
  // The gateway's pin, and coturn's when there is one (turn-<host>.pin: staging's coturn has a test certificate too, so TURN over TLS
  // needs its pin as well; L2 #11, 2026-12-12). Chromium takes them comma-separated.
  const pins = []
  for (const f of host ? [`gateway-${host}.pin`, `turn-${host}.pin`] : []) {
    if (existsSync(join(CONF, f))) pins.push(readFileSync(join(CONF, f), 'utf8').trim())
  }
  return pins.length ? pins.join(',') : undefined
}

async function readStdin() {
  const chunks = []
  for await (const c of process.stdin) chunks.push(c)
  return Buffer.concat(chunks).toString('utf8')
}

/** The code from what came on standard input: `manage pairing-code`'s JSON, or the code alone. Never printed. */
function codeFrom(text) {
  const t = text.trim()
  let code = t
  if (t.startsWith('{')) {
    try { code = JSON.parse(t).code } catch { return undefined }
  }
  return typeof code === 'string' && /^[A-Za-z0-9 -]{8,12}$/u.test(code) ? code : undefined
}

/** A PhotonID token from what came on standard input (one line); never printed. */
function tokenFrom(text) {
  const t = text.trim()
  return /^[A-Za-z0-9._~+/=-]{16,8192}$/u.test(t) ? t : undefined
}

/** `pair` (a code from `manage pairing-code`, no person) or `enroll` (PhotonID: a token for the line's linked person, who then owns the
 *  device): the key made non-extractable in the page, its proof signed there, posted from here (a page at the harness's origin would need
 *  CORS on vox-api). Neither the code nor the token is ever printed. */
async function pair(o, dir, { run, version }, name, enroll) {
  if (metaOf(dir) && !o.again) throw new Refused(`${name} is paired already (info shows its device); give --again to pair it anew`)
  const input = await readStdin()
  const code = enroll ? undefined : codeFrom(input)
  const token = enroll ? tokenFrom(input) : undefined
  if (!enroll && code === undefined) throw new Refused('no pairing code on standard input (pipe `manage pairing-code <organization> <user key>` into it)')
  if (enroll && token === undefined) throw new Refused('no PhotonID token on standard input (one line: a dev Zitadel token for the user\'s linked person)')
  const k = await run('keygen', {})
  if (!k.ok || k.extractable !== false) return { ok: false, error: 'the key was not made non-extractable' }
  const t = Math.floor(Date.now() / 1000)
  const p = enroll ? await run('enroll-proof', { tenant: enroll.tenant, user: enroll.user, t }) : await run('proof', { code, t })
  if (!p.ok) return { ok: false, error: enroll ? 'the enroll proof was not made' : 'that is not a pairing code' }
  const device = { public_key: k.public_key, key_alg: 'ES256', platform: 'browser', model: `headless ${o.browser === 'chromium' ? 'Chromium' : o.browser} (A1 harness)`, app_version: version,
                   label: `A1 harness ${name}`, proof: { t: p.t, sig: p.sig } }
  const api = o.api.replace(/\/$/u, '')
  let r
  try {
    r = enroll
      ? await fetch(`${api}/tenants/${enroll.tenant}/me/devices`, { method: 'POST',
          headers: { 'content-type': 'application/json', authorization: `Bearer ${token}` },
          body: JSON.stringify({ user_key: enroll.user, ...device }), signal: AbortSignal.timeout(o.timeout * 1000) })
      : await fetch(`${api}/devices/v1/pair`, { method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ code, ...device }), signal: AbortSignal.timeout(o.timeout * 1000) })
  } catch (e) {
    return { ok: false, error: `vox-api did not answer at ${o.api} (${e.name})` }
  }
  const body = await r.json().catch(() => ({}))
  if (r.status !== 201) return { ok: false, status: r.status, refused: body?.detail?.code ?? null, detail: body?.detail?.detail ?? body?.detail ?? null }
  if (metaOf(dir)) await run('forget', { slot: metaOf(dir).slot })
  const tenantId = body.tenant_id ?? enroll?.tenant          // the enroll answer names no organization: the one enrolled in
  const slot = `${tenantId}:${body.line.user}`
  const kept = await run('keep', { slot, device_id: body.device_id, gateway_url: body.gateway_url })
  if (!kept.ok) return kept
  const meta = { device_id: body.device_id, tenant_id: tenantId, line: body.line, gateway_url: body.gateway_url, api: o.api, slot,
                 paired_at: new Date().toISOString(), via: enroll ? 'photonid' : 'pairing' }
  writeFileSync(join(dir, 'meta.json'), JSON.stringify(meta, null, 1) + '\n', { mode: 0o600 })
  return { ok: true, device_id: meta.device_id, line: meta.line, gateway_url: meta.gateway_url }
}

async function main(argv) {
  if (argv[0] === 'build') { out({ cmd: 'build', ok: true, bundle: await build(true) }); return 0 }
  if (argv[0] === 'selftest') {
    const seconds = Number(argv[1] ?? 3)
    const dir = join(BUILD, `selftest-${process.pid}`)
    const o = parse(['selftest', ...argv.slice(2)]).o
    const b = await browser(o, dir)
    try {
      const r = await b.run('selftest', { seconds })
      out({ cmd: 'selftest', ...r })
      return r.ok ? 0 : 1
    } finally {
      await b.ctx.close()
      rmSync(dir, { recursive: true, force: true })
    }
  }
  const { name, o, steps } = parse(argv)
  const dir = folder(name)
  if (steps.length === 0) throw new Refused('no command (pair, info, call <to>, … or serve)')
  if (steps.length > 1 && steps.some((s) => ['pair', 'enroll'].includes(s.cmd))) {
    throw new Refused(`${steps.find((s) => ['pair', 'enroll'].includes(s.cmd)).cmd} runs alone (the next run connects, with the gateway's pin)`)
  }
  const meta = metaOf(dir)
  if (meta === undefined && !['pair', 'enroll'].includes(steps[0].cmd) && steps.some((s) => !['info', 'forget'].includes(s.cmd))) {
    throw new Refused(`${name} is not paired: pipe a code into \`device.mjs ${name} pair\` first`)
  }
  const b = await browser(o, dir, pinFor(o, meta))
  let failed = false
  let started = false
  const exec = async (cmd, a) => {
    if (cmd === 'pair') return pair(o, dir, b, name)
    if (cmd === 'enroll') return pair(o, dir, b, name, a)
    if (cmd === 'info') return { ...(meta ?? {}), ...(await b.run('held', { slot: meta?.slot ?? '' })) }
    if (cmd === 'forget') {
      if (meta) await b.run('forget', { slot: meta.slot })
      rmSync(join(dir, 'meta.json'), { force: true })
      return { ok: true, forgotten: meta?.device_id ?? null, note: 'the device stays active in vox-api until it is signed out there' }
    }
    const m = metaOf(dir)
    if (cmd === 'stop') { started = false; return b.run('stop', {}) }
    if (cmd === 'probe') return b.run('probe', { slot: m.slot, kind: a.kind, timeout_s: o.timeout })
    if ((SESSION.has(cmd) || cmd === 'start') && !started) {
      const s = await b.run('start', { slot: m.slot, media: o.media, relay: o.relay, keepKey: o.keepKey, timeout_s: o.timeout })
      started = true
      if (cmd === 'start') return s
      if (!s.ok) { out({ device: name, cmd: 'start', ...s }); return { ok: false, error: 'no session' } }
    } else if (cmd === 'start') return { ok: true, already: true }
    return b.run(cmd, { ...a, timeout_s: a.timeout_s ?? o.timeout })
  }
  try {
    if (steps.length === 1 && steps[0].cmd === 'serve') {
      for await (const line of createInterface({ input: process.stdin })) {
        const [cmd, ...args] = line.trim().split(/\s+/u)
        if (!cmd) continue
        if (cmd === 'quit') break
        let r
        try {
          if (['pair', 'enroll', 'serve'].includes(cmd)) throw new Refused(`${cmd} is not taken in serve`)
          r = await exec(cmd, checkCommand(cmd, args))
        } catch (e) {
          if (!(e instanceof Refused)) throw e
          r = { ok: false, refused: e.message }
        }
        out({ device: name, cmd, ...r })
      }
    } else {
      for (const { cmd, a } of steps) {
        const r = await exec(cmd, a)
        out({ device: name, cmd, ...r })
        if (!r.ok) { failed = true; break }
      }
    }
    if (o.events) out({ device: name, cmd: 'events', ...(await b.run('events', {})) })
  } finally {
    if (started) await b.run('stop', {}).catch(() => undefined)
    await b.ctx.close()
  }
  if (steps[0]?.cmd === 'forget') rmSync(dir, { recursive: true, force: true })
  return failed ? 1 : 0
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).then((code) => process.exit(code), (e) => {
    if (e instanceof Refused) { process.stderr.write(`device.mjs: ${e.message}\n`); process.exit(2) }
    process.stderr.write(`device.mjs: ${e?.stack ?? e}\n`)
    process.exit(1)
  })
}
