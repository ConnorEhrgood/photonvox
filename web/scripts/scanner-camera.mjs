#!/usr/bin/env node
// The barcode scanner in a real browser with a fake camera (docs/DEV.md, "Testing rules"): synthetic Grandstream-style labels are drawn with bwip-js,
// written as a Y4M video, and fed to headless Chromium as its camera (--use-file-for-fake-video-capture). The Add phones page runs against
// API fixtures (no PhotonVox API or GDMS is reached), the camera is started, and the script waits for the MAC and serial to be read, then
// adds the phone and watches its card go to Registered. Headless Chromium on Linux has no BarcodeDetector, so this exercises the bundled ZXing
// reader: the path Safari on iOS takes. Screenshots at 1440x900, 820x1180 and 390x844 go to web/screenshots/ (git-ignored): look at them.
//   node scripts/scanner-camera.mjs            every label
//   node scripts/scanner-camera.mjs qr         only labels whose name contains "qr"
// The first three labels are guesses from before the real one was seen (Code 128 for MAC and serial, and a QR variant). "real-grp2602g" draws the
// real GRP2602G box label (photo of 2026-12-17: Code 128 for S/N 34C04Y06FC and MAC EC74D76CE70E, each with its text under it, "P/N" as text
// only, and an EAN-13 retail barcode, 6947273704133, that must be ignored); "real-grp2602g-two" is the same label with only the two Code 128 in view.
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const PORT = 5183
const API = 'http://api.test'
const SIZES = { desktop: { width: 1440, height: 900 }, tablet: { width: 820, height: 1180 }, phone: { width: 390, height: 844 } }
const only = process.argv[2]
// The videos (27 MB each) go in a folder of their own that is removed when the script ends, however it ends.
const scratch = mkdtempSync(join(tmpdir(), 'vox-label-'))
process.on('exit', () => rmSync(scratch, { recursive: true, force: true }))
const cache = join(homedir(), '.cache/ms-playwright')
const shellDir = readdirSync(cache).find((d) => d.startsWith('chromium_headless_shell'))
const executablePath = join(cache, shellDir, 'chrome-headless-shell-linux64/chrome-headless-shell')
if (!existsSync(executablePath)) throw new Error(`no Chromium at ${executablePath}`)

// The labels: [name, barcodes [symbology, text, caption], expected MAC, expected serial, layout ('real': the box label's own layout)]
const LABELS = [
  ['code128-box', [['code128', '000B82ED16CF', 'MAC'], ['code128', '20EYZK0JA0ED16CF', 'S/N'], ['ean13', '6947273701231', '']], '00:0B:82:ED:16:CF', '20EYZK0JA0ED16CF'],
  ['code128-prefixed', [['code128', 'S/N:20EYZK0JA0A1B2C3', ''], ['code128', 'MAC:000B82A1B2C3', '']], '00:0B:82:A1:B2:C3', '20EYZK0JA0A1B2C3'],
  ['real-grp2602g', [['code128', '34C04Y06FC', 'S/N 34C04Y06FC'], ['code128', 'EC74D76CE70E', 'MAC EC74D76CE70E'], ['ean13', '6947273704133', '']], 'EC:74:D7:6C:E7:0E', '34C04Y06FC', 'real'],
  ['real-grp2602g-two', [['code128', 'EC74D76CE70E', 'MAC EC74D76CE70E'], ['code128', '34C04Y06FC', 'S/N 34C04Y06FC']], 'EC:74:D7:6C:E7:0E', '34C04Y06FC', 'real'],
  ['qr-fields', [['qrcode', 'MAC:EC74D7112233;SN:20EYZK0JA0112233;MODEL:GRP2602G', '']], 'EC:74:D7:11:22:33', '20EYZK0JA0112233'],
].filter(([name]) => !only || name.includes(only))

const ALL = ['vox.phone_system.view', 'vox.phone_system.build', 'vox.phone.enroll', 'vox.phone.control', 'vox.site.emergency', 'vox.number.manage', 'vox.members.view', 'vox.self.manage']
const ME = { id: 'p1', name: 'Tom Tech', email: 'tom@example.com', is_staff: false, is_platform_admin: false,
  tenants: [{ id: 't1', name: 'Photon', slug: 'photon', former_slugs: [], status: 'active', partner_id: 'pa', role: 'admin', scope: { all: true }, source: 'partner', expires_at: null, capabilities: ALL }] }
const SETUP = { sites: [{ id: 's1', slug: 'hq', name: 'Photon HQ', ready: true, code: '', reason: '' },
  { id: 's2', slug: 'lab', name: 'Lab', ready: false, code: 'no_emergency_address', reason: 'This site has no validated emergency (911) address yet. Phones can be added once Photon has validated it.' }],
  site: 's1', users: [{ key: 'u-connor', name: 'Connor Ehrgood', extension: '100', has_phone: false }, { key: 'u-front', name: 'Front desk', extension: '101', has_phone: true }], next_extension: '102' }

/** One label drawn on a canvas, as YUV 4:2:0 frames (the same label, nudged a few pixels, so the camera image is not perfectly still). */
async function makeVideo(browser, label) {
  const page = await browser.newPage()
  await page.setContent('<canvas id="c" width="1280" height="720"></canvas>')
  await page.addScriptTag({ path: 'node_modules/bwip-js/dist/bwip-js.js' })
  const frames = await page.evaluate(async ([codes, layout]) => {
    const W = 1280, H = 720
    const out = []
    for (const dx of [0, 3, -2, 1]) {
      const c = document.getElementById('c')
      const g = c.getContext('2d')
      g.fillStyle = '#d9d4c7'; g.fillRect(0, 0, W, H)                          // the box's cardboard
      g.fillStyle = '#fff'; g.fillRect(190 + dx, 40, 900, 640)                   // the white label
      g.fillStyle = '#111'
      if (layout === 'real') {
        // The box label: the maker and model in print, each barcode with its own text under it, "P/N" as print, the retail EAN-13 last.
        g.font = 'bold 34px sans-serif'; g.fillText('GRANDSTREAM', 240 + dx, 90)
        g.font = '26px sans-serif'; g.fillText('GRP2602G', 640 + dx, 90)
        let y = 110
        for (const [i, [bcid, text, caption]] of codes.entries()) {
          const tmp = document.createElement('canvas')
          // eslint-disable-next-line no-undef
          bwipjs.toCanvas(tmp, { bcid, text, scale: bcid === 'ean13' ? 3 : 2, height: bcid === 'ean13' ? 16 : 9, includetext: false })
          g.drawImage(tmp, 240 + dx, y)
          g.font = '24px sans-serif'; g.fillText(caption || text, 240 + dx, y + tmp.height + 26)
          y += tmp.height + 40
          if (codes[i + 1]?.[0] === 'ean13') { g.font = '22px sans-serif'; g.fillText('P/N 962-00146-12A', 240 + dx, y + 14); y += 40 }
        }
      } else {
      g.font = 'bold 34px sans-serif'; g.fillText('Grandstream  GRP2602G', 240 + dx, 100)
      g.font = '22px sans-serif'; g.fillText('Essential IP Phone · Made in China', 240 + dx, 135)
      let y = 165
      for (const [bcid, text, caption] of codes) {
        const tmp = document.createElement('canvas')
        // eslint-disable-next-line no-undef
        bwipjs.toCanvas(tmp, bcid === 'qrcode' ? { bcid, text, scale: 6 } : { bcid, text, scale: 3, height: 14, includetext: false })
        if (caption) { g.font = '24px sans-serif'; g.fillText(caption, 240 + dx, y + 30) }
        g.drawImage(tmp, 330 + dx, y)
        if (bcid !== 'qrcode') { g.font = '22px monospace'; g.fillText(text, 330 + dx, y + tmp.height + 24) }
        y += tmp.height + 50
      }
      }
      const d = g.getImageData(0, 0, W, H).data
      const Y = new Uint8Array(W * H), U = new Uint8Array(W * H / 4), V = new Uint8Array(W * H / 4)
      for (let j = 0; j < H; j++) for (let i = 0; i < W; i++) {
        const k = (j * W + i) * 4, r = d[k], gg = d[k + 1], b = d[k + 2]
        Y[j * W + i] = 0.299 * r + 0.587 * gg + 0.114 * b
        if (j % 2 === 0 && i % 2 === 0) {
          const q = (j / 2) * (W / 2) + i / 2
          U[q] = 128 - 0.168736 * r - 0.331264 * gg + 0.5 * b
          V[q] = 128 + 0.5 * r - 0.418688 * gg - 0.081312 * b
        }
      }
      const all = new Uint8Array(W * H * 1.5); all.set(Y); all.set(U, W * H); all.set(V, W * H * 1.25)
      let s = ''; for (let i = 0; i < all.length; i += 0x8000) s += String.fromCharCode(...all.subarray(i, i + 0x8000))
      out.push(btoa(s))
    }
    return out
  }, [label[1], label[4]])
  await page.screenshot({ path: `screenshots/label-${label[0]}.png` })
  await page.close()
  const parts = [Buffer.from('YUV4MPEG2 W1280 H720 F10:1 Ip A1:1 C420jpeg\n')]
  for (let n = 0; n < 20; n++) { parts.push(Buffer.from('FRAME\n')); parts.push(Buffer.from(frames[n % frames.length], 'base64')) }
  const file = join(scratch, `${label[0]}.y4m`)
  writeFileSync(file, Buffer.concat(parts))
  return file
}

async function fixtures(ctx, state) {
  await ctx.addInitScript(() => sessionStorage.setItem('pv-dev-token', 'scanner'))
  await ctx.route(`${API}/**`, async (r) => {
    const req = r.request()
    const url = new URL(req.url())
    const json = (status, body) => r.fulfill({ status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) })
    if (req.method() === 'OPTIONS') return r.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' } })
    if (url.pathname === '/me') return json(200, ME)
    if (url.pathname === '/tenants/t1/sites') return json(200, [{ id: 's1', slug: 'hq', name: 'Photon HQ', address: '', timezone: 'America/New_York' }])
    if (url.pathname === '/tenants/t1/phones/setup') return json(200, url.searchParams.get('site_id') === 's2' ? { ...SETUP, site: 's2', users: [] } : SETUP)
    if (url.pathname === '/tenants/t1/phones' && req.method() === 'POST') {
      const body = req.postDataJSON()
      state.added = body
      state.polls = 0
      return json(202, card(body, 'enrolling', 0))
    }
    if (url.pathname === '/tenants/t1/phones' && req.method() === 'GET') return json(200, state.added ? [card(state.added, 'ready', 3)] : [])
    if (url.pathname.startsWith('/tenants/t1/phones/')) { state.polls += 1; return json(200, card(state.added, 'ready', state.polls)) }
    return json(404, { detail: 'no fixture' })
  })
}

function card(body, st, polls) {
  const mac = body.mac.match(/.{2}/g).join(':')
  return { id: 'p1', mac, serial: body.serial, model: polls > 1 ? 'GRP2602G' : '', site_id: body.site_id, user: body.assign.kind === 'user' ? { key: body.assign.user, name: 'Connor Ehrgood', extension: '100' } : null,
    state: st, steps: { added: st === 'ready', online: polls >= 2, registered: polls >= 3 }, gdms: { status: polls >= 2 ? 'online' : 'offline', account_status: 'normal', firmware: '' },
    error_code: '', error: '', created_at: new Date().toISOString(), warnings: [], enrollment: { state: st === 'ready' ? 'done' : 'queued', steps: [], waiting_for_publish: false, retrying: false } }
}

mkdirSync('screenshots', { recursive: true })
const env = { ...process.env, VITE_DIRECTORY_API_URL: 'http://dir.test', VITE_API_URL: API, VITE_OIDC_ISSUER: 'http://idp.test', VITE_OIDC_CLIENT_ID: 'x', VITE_OIDC_AUDIENCE_PROJECT: '1', VITE_DEV_TOKEN_LOGIN: '1' }
const vite = spawn('npx', ['vite', '--port', String(PORT), '--strictPort'], { env, stdio: 'ignore', detached: true })
const stop = () => { try { process.kill(-vite.pid) } catch { /* already gone */ } }
process.on('exit', stop)
for (let i = 0; i < 100; i++) { try { if ((await fetch(`http://localhost:${PORT}/`)).ok) break } catch { /* not up yet */ } await new Promise((r) => setTimeout(r, 200)) }

const results = []
const maker = await chromium.launch({ executablePath })
const videos = {}
for (const label of LABELS) videos[label[0]] = await makeVideo(maker, label)
await maker.close()
let failed = 0
try {
  for (const [name, , mac, serial, layout] of LABELS) {
    const browser = await chromium.launch({ executablePath, args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
      `--use-file-for-fake-video-capture=${videos[name]}`] })
    try {
      for (const [size, viewport] of Object.entries(SIZES)) {
        const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, permissions: ['camera'] })
        const state = {}
        await fixtures(ctx, state)
        const page = await ctx.newPage()
        await page.goto(`http://localhost:${PORT}/org/photon/phones/add`)
        await page.getByRole('button', { name: 'Start camera' }).click()
        const t0 = Date.now()
        const want = `MAC ${mac} · SN ${serial}`
        let ok = true
        try { await page.getByText(want).waitFor({ timeout: 20000 }) } catch { ok = false }
        const ms = Date.now() - t0
        const reader = await page.evaluate(() => document.querySelector('[role=status]')?.textContent ?? 'camera stopped (both read)')
        await page.screenshot({ path: `screenshots/phones-add-${name}-read-${size}.png`, fullPage: true })
        if (ok) {
          await page.getByRole('combobox', { name: 'User' }).selectOption('u-connor')
          await page.getByRole('checkbox', { name: /I confirm this phone will be at/ }).check()
          const warned = await page.locator('.pv-warning').count()
          if (warned) { console.log(`UNEXPECTED WARNING ${name} ${size}: ${await page.locator('.pv-warning').allTextContents()}`); ok = false }
          await page.getByRole('button', { name: 'Add' }).click()
          try { await page.getByText('✓ Registered').waitFor({ timeout: 15000 }) } catch { ok = false }
          await page.screenshot({ path: `screenshots/phones-add-${name}-registered-${size}.png`, fullPage: true })
          ok = ok && state.added?.mac === mac.replaceAll(':', '') && state.added?.serial === serial
        }
        if (layout === 'real') {
          // What the decoder itself sees, apart from the page: the same ZXing pipeline and the same label rules, over several frames, until it stops finding more.
          // Every barcode drawn must be decoded (the EAN-13 included, when it is in view) and the label rules must still give the MAC and the serial.
          const probe = await ctx.newPage()
          await probe.goto(`http://localhost:${PORT}/org/photon/phones/add`)
          const seen = await probe.evaluate(async () => {
            const { zxingDetector } = await import('/src/phones/scanner.ts')
            const { readLabel } = await import('/src/phones/label.ts')
            const stream = await navigator.mediaDevices.getUserMedia({ video: true })
            const v = document.createElement('video')
            v.muted = true; v.srcObject = stream; await v.play()
            while (!v.videoWidth) await new Promise((r) => setTimeout(r, 50))
            const det = await zxingDetector()
            const texts = new Set()
            for (let i = 0; i < 6; i++) { for (const t of await det.detect(v)) texts.add(t); await new Promise((r) => setTimeout(r, 100)) }
            stream.getTracks().forEach((t) => t.stop())
            return { texts: [...texts], label: readLabel([...texts]) }
          })
          await probe.close()
          const drawn = LABELS.find((l) => l[0] === name)[1].map((c) => c[1])
          const missing = drawn.filter((t) => !seen.texts.includes(t))
          const extra = seen.texts.filter((t) => !drawn.includes(t))
          const good = !missing.length && !extra.length && seen.label.mac === mac.replaceAll(':', '') && seen.label.serial === serial && !seen.label.warnings.length
          console.log(`${name} ${size}: decoded ${JSON.stringify(seen.texts)} -> MAC ${seen.label.mac} SN ${seen.label.serial} warnings ${seen.label.warnings.length}${good ? '' : `  MISSING ${missing} EXTRA ${extra}`}`)
          if (!good) ok = false
        }
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        if (overflow > 0) console.log(`HORIZONTAL SCROLL ${name} ${size}: ${overflow}px`)
        results.push({ label: name, size, read: ok, ms, reader: reader.slice(0, 80) })
        if (!ok) failed++
        await ctx.close()
      }
    } finally {
      await browser.close()
    }
  }
  // The pages without a camera: the 911 rule at a site that is not ready, typing a phone in, and the list.
  const browser = await chromium.launch({ executablePath })
  for (const [size, viewport] of Object.entries(SIZES)) {
    const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1 })
    const state = { added: { mac: 'EC74D76CE70E', serial: '34C04Y06FC', site_id: 's1', assign: { kind: 'user', user: 'u-connor' } } }
    await fixtures(ctx, state)
    const page = await ctx.newPage()
    await page.goto(`http://localhost:${PORT}/org/photon/phones/add`)
    await page.getByRole('tab', { name: 'Type or paste' }).click()
    await page.getByRole('textbox', { name: /MAC and serial/ }).fill('34C04Y06FC EC:74:D7:6C:E7:0E')
    await page.getByRole('radio', { name: 'A new user' }).check()
    await page.screenshot({ path: `screenshots/phones-add-typed-${size}.png`, fullPage: true })
    await page.getByRole('combobox').first().selectOption('s2')
    await page.getByRole('alert').waitFor()
    await page.screenshot({ path: `screenshots/phones-add-not-ready-${size}.png`, fullPage: true })
    await page.goto(`http://localhost:${PORT}/org/photon/phones`)
    await page.getByText('Connor Ehrgood (100)').waitFor()
    await page.screenshot({ path: `screenshots/phones-list-${size}.png`, fullPage: true })
    await ctx.close()
  }
  await browser.close()
} finally {
  stop()
}
console.log(JSON.stringify(results, null, 1))
if (failed) { console.log(`${failed} run(s) did not read the label`); process.exit(1) }
console.log('scanner: every label read')
