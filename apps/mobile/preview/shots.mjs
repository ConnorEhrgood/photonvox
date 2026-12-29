#!/usr/bin/env node
// Pictures of every screen of the app from the browser preview (build.mjs), at a Pixel's size: 412x915, device scale 2. A few scenes are
// drawn on another phone (src/main.tsx, PHONES): a small 360x640 one, to see that the dialer's Call button needs no scrolling.
// A look for a reviewer. It is NOT a proof of how Android draws: react-native-web lays out and paints with Chromium, the status bar and the
// gesture bar are drawn by the preview, and the native parts (launch screen, notifications, the launcher icon) are not in it at all.
//
//   node shots.mjs --out=<dir>            every scene into <dir>/<scene>.png (and <scene>.full.png where the page scrolls: the whole page)
//   node shots.mjs --out=<dir> --only=call,people     scenes whose name contains one of these
//   node shots.mjs --out=<dir> --system=light         the system's color scheme (default dark). The app is dark only: the pictures must be the same
//   node shots.mjs --out=<dir> --phone=small-buttons  every scene on that phone (pixel, small-buttons, small-gesture, narrow-buttons)
//   node shots.mjs --out=<dir> --font-scale=2         Android's font size setting (2 is its largest; the preview scales each Text)
//   node shots.mjs --no-build             reuse dist/ from the last run
//   node shots.mjs --list                 the scene names
//
// Chromium is Playwright's own download (~/.cache/ms-playwright), or CHROMIUM=/path/to/chrome.
import { createReadStream, existsSync, mkdirSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { dirname, extname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { buildPreview } from './build.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const arg = (name) => {
  const a = process.argv.find((x) => x === `--${name}` || x.startsWith(`--${name}=`))
  return a === undefined ? undefined : a.includes('=') ? a.slice(a.indexOf('=') + 1) : true
}
const PIXEL = { width: 412, height: 915 }
const SCALE = 2
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.woff2': 'font/woff2' }

if (!arg('no-build')) await buildPreview()
const DIST = join(HERE, 'dist')
if (!existsSync(join(DIST, 'preview.js'))) throw new Error('dist/preview.js is missing: run without --no-build')

// The page is served from this machine only (crypto.subtle, which the fake keystore signs with, needs http://127.0.0.1 or https).
const server = createServer((req, res) => {
  const path = new URL(req.url ?? '/', 'http://x').pathname
  const file = join(DIST, path === '/' ? 'index.html' : path.replace(/^\/+/u, '').replace(/\.\./gu, ''))
  if (!existsSync(file)) return void res.writeHead(404).end()
  res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream', 'cache-control': 'no-store' })
  createReadStream(file).pipe(res)
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const origin = `http://127.0.0.1:${server.address().port}`

const system = arg('system') === 'light' ? 'light' : 'dark'
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {})
const context = await browser.newContext({ viewport: PIXEL, deviceScaleFactor: SCALE, colorScheme: system, isMobile: true, hasTouch: true })
// Nothing but this machine's own preview files: a scene can never reach a network.
await context.route('**/*', (route) => (route.request().url().startsWith(origin) ? route.continue() : route.abort()))

const phoneArg = (typeof arg('phone') === 'string' ? `&phone=${encodeURIComponent(arg('phone'))}` : '') + (typeof arg('font-scale') === 'string' ? `&fontScale=${encodeURIComponent(arg('font-scale'))}` : '')
const open = async (scene, size = PIXEL) => {
  const page = await context.newPage()
  await page.setViewportSize(size)
  const problems = []
  page.on('pageerror', (e) => problems.push(String(e)))
  page.on('console', (m) => m.type() === 'error' && problems.push(m.text()))
  await page.goto(`${origin}/?scene=${encodeURIComponent(scene)}${phoneArg}`)
  await page.waitForFunction(() => window.__ready === true, undefined, { timeout: 30_000 })
  const error = await page.evaluate(() => window.__error)
  if (error !== undefined) throw new Error(`${scene}: ${error}`)
  return { page, problems }
}

const first = await open('dialer-empty')
const all = await first.page.evaluate(() => window.__scenes)
const info = await first.page.evaluate(() => window.__info)
await first.page.close()

// Where the dialer's parts are (dp from the top of the screen), read from the page as it is drawn. "Call ends" above "tab bar starts"
// with nothing hidden means the Call button needs no scrolling.
const measure = (page, phone) =>
  page.evaluate(({ height, top, bottom }) => {
    const box = (e) => (e === null || e === undefined ? undefined : e.getBoundingClientRect())
    const r = (n) => Math.round(n * 10) / 10
    const byId = (id) => box(document.querySelector(`[data-testid="${id}"]`))
    const buttons = [...document.querySelectorAll('[role="button"], [role="tab"], button')]
    const named = (name) => box(buttons.find((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').trim() === name))
    const brand = byId('brand-bar')
    const tabs = byId('tab-bar')
    const field = box(document.querySelector('input'))
    const call = named('Call')
    const key = named('key 1')
    const scroller = [...document.querySelectorAll('*')].filter((e) => /auto|scroll/u.test(getComputedStyle(e).overflowY)).sort((a, b) => b.scrollHeight - a.scrollHeight)[0]
    const smallest = Math.min(...buttons.map((b) => b.getBoundingClientRect().height).filter((h) => h > 0))
    const parts = [
      `screen ${height}, status bar ${top}, navigation bar ${bottom}, left for the app ${height - top - bottom}`,
      brand === undefined ? '' : `brand row ${r(brand.top)} to ${r(brand.bottom)}`,
      field === undefined ? '' : `number field ${r(field.top)} to ${r(field.bottom)} (${r(field.height)} high)`,
      key === undefined ? '' : `a key ${r(key.width)} by ${r(key.height)}`,
      call === undefined ? '' : `Call ${r(call.top)} to ${r(call.bottom)} (${r(call.height)} high)`,
      tabs === undefined ? '' : `tab bar starts ${r(tabs.top)}`,
      call === undefined || tabs === undefined ? '' : `room between Call and the tab bar ${r(tabs.top - call.bottom)}`,
      scroller === undefined ? '' : `the page scrolls on for ${r(scroller.scrollHeight - scroller.clientHeight)} below`,
      `smallest button ${r(smallest)} high`,
    ]
    return parts.filter((x) => x !== '').join('; ')
  }, phone)
if (arg('list')) {
  console.log(all.join('\n'))
} else {
  const out = resolve(typeof arg('out') === 'string' ? arg('out') : join(HERE, 'shots'))
  mkdirSync(out, { recursive: true })
  const only = typeof arg('only') === 'string' ? arg('only').split(',') : undefined
  const lines = []
  for (const scene of all.filter((s) => only === undefined || only.some((o) => s.includes(o)))) {
    const { phone, note, measure: measured } = info[scene]
    const { width: WIDTH, height: HEIGHT } = phone
    const other = WIDTH !== PIXEL.width || HEIGHT !== PIXEL.height
    const { page, problems } = await open(scene, { width: WIDTH, height: HEIGHT })
    for (const [what, a, b] of await page.evaluate(() => window.__steps)) {
      if (what === 'press') await page.getByRole('button', { name: a, exact: true }).first().click()
      else if (what === 'fill') await page.getByLabel(a, { exact: true }).first().fill(b)
      else if (what === 'scroll') await page.getByText(a, { exact: true }).first().scrollIntoViewIfNeeded()
      await page.evaluate(() => window.__h?.settle())
    }
    await page.evaluate(() => document.fonts.ready.then(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))))
    await page.screenshot({ path: join(out, `${scene}.png`) })
    const numbers = measured ? await measure(page, phone) : ''
    // The whole page where it scrolls: the window grows by what the tallest scroller hides. Not on another phone: a taller window would
    // change the very layout the picture is for.
    const hidden = other ? 0 : await page.evaluate(() => Math.max(0, ...[...document.querySelectorAll('*')].filter((e) => /auto|scroll/u.test(getComputedStyle(e).overflowY)).map((e) => e.scrollHeight - e.clientHeight)))
    if (hidden > 8) {
      await page.setViewportSize({ width: WIDTH, height: HEIGHT + hidden })
      await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
      await page.screenshot({ path: join(out, `${scene}.full.png`) })
    }
    lines.push(
      [
        `${scene}${hidden > 8 ? ` (+ ${scene}.full.png, ${HEIGHT + hidden} px tall)` : ''}`,
        other ? `  ${WIDTH}x${HEIGHT}, ${phone.what}` : '',
        note === '' ? '' : `  ${note}`,
        numbers === '' ? '' : `  measured in the browser (dp): ${numbers}`,
        problems.length > 0 ? `  PAGE ERRORS: ${problems.join(' | ')}` : '',
      ]
        .filter((x) => x !== '')
        .join('\n'),
    )
    console.log(lines.at(-1))
    await page.close()
  }
  writeFileSync(
    join(out, 'INDEX.txt'),
    `PhotonVox app, browser preview, ${PIXEL.width}x${PIXEL.height} at device scale ${SCALE} unless a line says another size, system ${system}. A look, not a proof of Android rendering.\n${lines.join('\n')}\n`,
  )
}
await browser.close()
server.close()
