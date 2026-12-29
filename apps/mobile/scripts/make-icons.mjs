#!/usr/bin/env node
// Draws every picture the app ships: the icons the screens use, the launcher icon, the notification icons and the launch screen. And one
// sheet for a reviewer, preview/icons-preview.png. The pattern is the Photon app's (photon-app/scripts/make-icons.mjs).
//
//   (cd preview && npm ci)            once: the script draws with the preview's Chromium (playwright-core), or PLAYWRIGHT_MODULE=/path
//   node scripts/make-icons.mjs       from any directory; commit whatever changes
//
// Where things come from (nothing is typed here):
//   colors      web/src/tokens.css, read by scripts/make-tokens.mjs (the dark theme)
//   icon paths  src/ui/icons.ts (Material Design Icons; see NOTICE)
//   the ring    PhotonMark in web/src/shell/icons.tsx (the wide form, for the app's header): the repo's copy of photon-ui's brand mark
//   the launcher icon   scripts/photon-app-icons.mjs, and only there: a copy of the Photon apps' icon family (photon-ui DESIGN.md,
//               "App icons"; this app is `vox`). Never edit the copy. To pick up a change in photon-ui, from a photon-ui checkout:
//                 node scripts/app-icons.mjs --copy-to <this repo>/apps/mobile/scripts
//               then run this script and commit what changed.
//
// Writes:
//   src/ui/icons/<name>.png          each icon, 96 px, white on transparent. React Native has no SVG of its own; <Icon> (src/ui/Icon.tsx)
//                                     draws the picture with the core Image and tints it with the text's color. No native code is added.
//   src/ui/ring.png                  the Photon ring (wide form), white on transparent; <Brand> tints it with --brand
//   src/ui/iconFiles.ts              the require() of each picture, and a hash of what the pictures were drawn from
//   android/app/src/main/res/
//     mipmap-anydpi-v26/ic_launcher.xml, ic_launcher_round.xml   adaptive icon: the tile color, the foreground, the one-color layer
//     mipmap-<dpi>/ic_launcher_foreground.png, ic_launcher_monochrome.png   108 dp layers, transparent
//     mipmap-<dpi>/ic_launcher.png, ic_launcher_round.png         48 dp legacy icons (only tools show them: minSdk is 26)
//     drawable-<dpi>/ic_stat_pv_{incoming,connected,missed,disconnected}.png   24 dp notification icons, white on transparent
//     drawable-<dpi>/splash_icon.png                               288 dp launch picture: the launcher's foreground (the art in the middle
//                                                                  192 dp, as Android 12 asks)
//     drawable/launch_screen.xml                                   the launch window before Android 12: the picture centered on --bg
//     values/photon_colors.xml                                     --bg, --brand (the notification color), --accent, the tile color
//   preview/icons-preview.png        the sheet: the launcher icon under launcher masks, legacy sizes, notification icons, launch screen
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { crc32, deflateSync } from 'node:zlib'
import { CSS, read as readTokens } from './make-tokens.mjs'
import { APPS, RING_COLOR, SAFE_RADIUS, SIGNS, SIGN_COLOR, TILE, layer, reach, tile } from './photon-app-icons.mjs'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const REPO = join(ROOT, '../..')
const RES = join(ROOT, 'android/app/src/main/res')
const UI = join(ROOT, 'src/ui')
const DENSITIES = { mdpi: 1, hdpi: 1.5, xhdpi: 2, xxhdpi: 3, xxxhdpi: 4 }
/** Side of an in-app icon's picture: a 24 dp icon at four pixels per dp (the densest screens), and sharp at 28 dp on a Pixel. */
const ICON_PX = 96
const WHITE = '#ffffff'
/** This app in the icon family. */
const APP = 'vox'
const FAMILY_FILE = join(ROOT, 'scripts/photon-app-icons.mjs')

// ---- what is drawn from -----------------------------------------------------------------------------------------------------------------
const T = readTokens(readFileSync(CSS, 'utf8')).dark

const iconsTs = readFileSync(join(UI, 'icons.ts'), 'utf8')
const PATHS = Object.fromEntries([...iconsTs.matchAll(/^ {2}(\w+): '([^']+)', \/\/ mdi\w+/gmu)].map((m) => [m[1], m[2]]))
if (Object.keys(PATHS).length === 0 || Object.keys(PATHS).length !== (iconsTs.match(/^ {2}\w+: '/gmu) ?? []).length) {
  throw new Error('src/ui/icons.ts: every line must be `  name: \'<path>\', // mdiExportName`')
}
const icon = (name) => PATHS[name] ?? (() => { throw new Error(`no icon "${name}" in src/ui/icons.ts`) })()

const attrs = (text, tag) => Object.fromEntries([...(text.match(new RegExp(`<${tag}\\b[^>]*>`, 'u'))?.[0] ?? '').matchAll(/([\w-]+)="([^"]*)"/gu)].map((m) => [m[1], m[2]]))
const TRANSFORM = /translate\(\s*([-\d.]+)[\s,]+([-\d.]+)\s*\)\s*rotate\(\s*([-\d.]+)\s*\)/u
function ringOf(text, what, strokeAttr) {
  const s = attrs(text, 'svg'), e = attrs(text, 'ellipse')
  const tr = (e.transform ?? '').match(TRANSFORM)
  const vb = (s.viewBox ?? '').split(/[\s,]+/u).map(Number)
  if (!tr || vb.length !== 4 || !e.rx || !e.ry || !e[strokeAttr]) throw new Error(`${what} no longer has the expected <ellipse>: update scripts/make-icons.mjs`)
  if (Math.abs(+tr[1] - vb[2] / 2) > 0.01 || Math.abs(+tr[2] - vb[3] / 2) > 0.01) throw new Error(`the ring in ${what} is no longer centered`)
  return { w: vb[2], h: vb[3], rx: +e.rx, ry: +e.ry, rot: +tr[3], sw: +e[strokeAttr] }
}
// The wide form: the mark at the head of every Photon product, here at the head of the Pair screen and of Settings.
const shell = readFileSync(join(REPO, 'web/src/shell/icons.tsx'), 'utf8')
const MARK = ringOf(shell.slice(shell.indexOf('export function PhotonMark')), 'PhotonMark in web/src/shell/icons.tsx', 'strokeWidth')

const ellipse = (r, cx, cy, u, color) =>
  `<ellipse rx="${r.rx * u}" ry="${r.ry * u}" transform="translate(${cx} ${cy}) rotate(${r.rot})" fill="none" stroke="${color}" stroke-width="${r.sw * u}"/>`
const svg = (w, h, body, box = `0 0 ${w} ${h}`) => `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="${box}">${body}</svg>`

// The launcher icon comes from the icon family's copy and nowhere else. The copy carries its own colors (it has no imports); they are the
// tokens', and this script refuses to draw when the two have drifted apart.
const family = readFileSync(FAMILY_FILE, 'utf8')
const FAMILY_FROM = family.match(/^\/\/ GENERATED from @photon\/ui by scripts\/app-icons\.mjs\. Do not edit here[^\n]* (photon-ui [0-9a-f]+)\n/u)?.[1]
if (!FAMILY_FROM) throw new Error('scripts/photon-app-icons.mjs is not the generated copy of the icon family: make it again with photon-ui\'s scripts/app-icons.mjs --copy-to')
if (!(APP in APPS)) throw new Error(`the icon family has no app "${APP}"`)
for (const [what, mine, token] of [['TILE', TILE, T.bg], ['RING_COLOR', RING_COLOR, T.brand], ['SIGN_COLOR', SIGN_COLOR, T.text]]) {
  if (mine.toLowerCase() !== token.toLowerCase()) throw new Error(`the icon family's ${what} (${mine}) is not the token in web/src/tokens.css (${token}): bring the two in step`)
}
/** Legacy icons keep the tile on 44 dp of the 48 dp grid. */
const LEGACY_INSET = 2 / 48

// Each picture as a whole SVG for a given size in pixels.
const art = {
  path: (px, d) => svg(px, px, `<path d="${d}" fill="${WHITE}"/>`, '0 0 24 24'),
  icon: (px, name) => art.path(px, icon(name)),
  // The adaptive layers: the family's 108 dp canvas, and the same in one color.
  foreground: (px) => layer(APP, { size: px }),
  monochrome: (px) => layer(APP, { size: px, color: WHITE }),
  // Legacy icons: the icon on its tile, a square with the favicon's corners, or a circle for _round.
  legacy: (px) => tile(APP, { size: px, inset: LEGACY_INSET }),
  legacyRound: (px) => tile(APP, { size: px, inset: LEGACY_INSET, corner: 0.5 }),
  // Launch picture: the same foreground. Android 12's splash icon is 288 dp with the art inside the middle 192 dp circle: the same
  // proportion as the 72 dp a launcher shows of the 108 dp canvas.
  splashIcon: (px) => layer(APP, { size: px }),
}

// ---- PNG encoding (the Photon app's encoder: stable bytes for a given Chromium) ------------------------------------------------------------
function png(w, h, rgba, { white = false } = {}) {
  const ch = 4, stride = w * ch
  const out = Buffer.alloc((stride + 1) * h)
  let prev = Buffer.alloc(stride)
  const line = Buffer.alloc(stride), cand = [0, 1, 2, 3, 4].map(() => Buffer.alloc(stride))
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const s = (y * w + x) * 4, d = x * ch
      line[d] = white ? 255 : rgba[s]; line[d + 1] = white ? 255 : rgba[s + 1]; line[d + 2] = white ? 255 : rgba[s + 2]; line[d + 3] = rgba[s + 3]
    }
    // the usual heuristic: per row, the filter with the smallest sum of absolute (signed) bytes
    let best = 0, bestSum = Infinity
    for (let f = 0; f < 5; f++) {
      const c = cand[f]; let sum = 0
      for (let i = 0; i < stride; i++) {
        const a = i >= ch ? line[i - ch] : 0, b = prev[i], cc = i >= ch ? prev[i - ch] : 0
        let p
        if (f === 0) p = 0
        else if (f === 1) p = a
        else if (f === 2) p = b
        else if (f === 3) p = (a + b) >> 1
        else { const q = a + b - cc, pa = Math.abs(q - a), pb = Math.abs(q - b), pc = Math.abs(q - cc); p = pa <= pb && pa <= pc ? a : pb <= pc ? b : cc }
        const v = (line[i] - p) & 255; c[i] = v; sum += v < 128 ? v : 256 - v
      }
      if (sum < bestSum) { bestSum = sum; best = f }
    }
    out[y * (stride + 1)] = best
    cand[best].copy(out, y * (stride + 1) + 1)
    prev = Buffer.from(line)
  }
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length)
    const td = Buffer.concat([Buffer.from(type, 'latin1'), data]), crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td))
    return Buffer.concat([len, td, crc])
  }
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr), chunk('IDAT', deflateSync(out, { level: 9 })), chunk('IEND', Buffer.alloc(0))])
}

// ---- Chromium ---------------------------------------------------------------------------------------------------------------------------
function chromiumModule() {
  const names = [process.env.PLAYWRIGHT_MODULE, 'playwright-core', 'playwright'].filter(Boolean)
  for (const base of [join(ROOT, 'preview/package.json'), import.meta.url]) {
    const req = createRequire(base)
    for (const name of names) { try { return req(name).chromium } catch { /* next */ } }
  }
  throw new Error('Playwright not found: run `npm ci` in apps/mobile/preview, or set PLAYWRIGHT_MODULE=/path/to/playwright-core (its Chromium must be installed)')
}
const browser = await chromiumModule().launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {})
const page = await browser.newPage()
await page.setContent('<!doctype html><title>raster</title>')

async function raster(w, h, src) { // -> RGBA pixels of the SVG drawn at w x h
  const b64 = await page.evaluate(async ({ w, h, src }) => {
    const img = new Image(); img.src = 'data:image/svg+xml;base64,' + btoa(src); await img.decode()
    const c = document.createElement('canvas'); c.width = w; c.height = h
    const ctx = c.getContext('2d', { willReadFrequently: true }); ctx.drawImage(img, 0, 0, w, h)
    const d = ctx.getImageData(0, 0, w, h).data
    let s = ''; for (let i = 0; i < d.length; i += 0x8000) s += String.fromCharCode.apply(null, d.subarray(i, i + 0x8000))
    return btoa(s)
  }, { w, h, src })
  return Buffer.from(b64, 'base64')
}

const written = []
function write(path, data) {
  mkdirSync(dirname(path), { recursive: true })
  if (!existsSync(path) || !readFileSync(path).equals(Buffer.from(data))) writeFileSync(path, data)
  written.push(relative(ROOT, path))
}
async function writePng(path, px, src, opts) { write(path, png(px, px, await raster(px, px, src), opts)) }
const GEN = 'Generated by scripts/make-icons.mjs; edit the sources it names and rerun, not this file.'

// The icon must stay inside the adaptive icon's safe zone: no drawn pixel farther than 33 dp from the center. The family says how far its
// shapes reach; this measures the pixels that were really drawn.
{
  const px = 432, d = await raster(px, px, art.foreground(px))
  let far = 0
  for (let y = 0; y < px; y++) for (let x = 0; x < px; x++) if (d[(y * px + x) * 4 + 3] > 8) far = Math.max(far, Math.hypot(x + 0.5 - px / 2, y + 0.5 - px / 2))
  const drawn = far / (px / 108)
  if (drawn === 0) throw new Error('the icon family draws nothing for this app')
  if (drawn > SAFE_RADIUS) throw new Error(`the launcher icon reaches ${drawn.toFixed(1)} dp from the center, outside the ${2 * SAFE_RADIUS} dp safe zone`)
  console.log(`launcher icon (${FAMILY_FROM}) reaches ${drawn.toFixed(1)} dp from the center (the family says at most ${reach(APP).toFixed(1)}; safe zone: ${SAFE_RADIUS} dp)`)
}

// ---- the app's own icons ----------------------------------------------------------------------------------------------------------------
for (const name of Object.keys(PATHS)) await writePng(join(UI, `icons/${name}.png`), ICON_PX, art.icon(ICON_PX, name), { white: true })
for (const f of readdirSync(join(UI, 'icons'))) if (!(f.replace(/\.png$/u, '') in PATHS)) rmSync(join(UI, 'icons', f)) // an icon that left icons.ts
{
  const k = 5 // the mark's 64 x 40 units at five pixels each: sharp up to 64 dp wide on the densest screens
  write(join(UI, 'ring.png'), png(MARK.w * k, MARK.h * k, await raster(MARK.w * k, MARK.h * k, svg(MARK.w * k, MARK.h * k, ellipse(MARK, (MARK.w * k) / 2, (MARK.h * k) / 2, k, WHITE))), { white: true }))
}
const hash = createHash('sha256').update(Object.entries(PATHS).map(([n, d]) => `${n}=${d}\n`).join('') + `px=${ICON_PX}\n` + family).digest('hex')
write(join(UI, 'iconFiles.ts'), `// GENERATED by scripts/make-icons.mjs from src/ui/icons.ts. Do not edit: change icons.ts and run the script.
// Metro packs each picture into the app (a static require is how it finds them); Jest gets a stand-in for each.
import type { ImageSourcePropType } from 'react-native'
import type { IconName } from './icons'

/** Side of each picture in pixels: a 24 dp icon on the densest screens. */
export const ICON_PX = ${ICON_PX}

/**
 * What the pictures were drawn from: the names and paths of icons.ts, the picture size, and the icon family's copy
 * (scripts/photon-app-icons.mjs, the launcher icon). __tests__/icons.test.tsx works it out again and compares: a change in either
 * without running the script fails there.
 */
export const ICON_HASH = '${hash}'

/* eslint-disable @typescript-eslint/no-require-imports */
export const ICON_FILES: Record<IconName, ImageSourcePropType> = {
${Object.keys(PATHS).map((n) => `  ${n}: require('./icons/${n}.png'),`).join('\n')}
}

/** The Photon ring, ${MARK.w} by ${MARK.h}: white on transparent, tinted with the brand color where it is drawn (kit.tsx, Brand). */
export const RING: ImageSourcePropType = require('./ring.png')
export const RING_RATIO = ${MARK.w} / ${MARK.h}
`)

// ---- Android ----------------------------------------------------------------------------------------------------------------------------
// The notification icons' paths. A call notification keeps a call shape of the app's set: which state it is, the shape says (the color is
// the brand's, on all four). The one that says only that the app is connected (PhotonForegroundService; the same notification stays up
// during a call) is the app's own sign, the filled phone of its launcher icon (photon-ui DESIGN.md, "App icons"), not a call shape.
const SIGN = SIGNS[APPS[APP].sign].d
const STATUS = { incoming: icon('incoming'), connected: SIGN, missed: icon('missed'), disconnected: icon('disconnected') }
for (const [dpi, k] of Object.entries(DENSITIES)) {
  await writePng(join(RES, `mipmap-${dpi}/ic_launcher_foreground.png`), 108 * k, art.foreground(108 * k))
  await writePng(join(RES, `mipmap-${dpi}/ic_launcher_monochrome.png`), 108 * k, art.monochrome(108 * k), { white: true })
  await writePng(join(RES, `mipmap-${dpi}/ic_launcher.png`), 48 * k, art.legacy(48 * k))
  await writePng(join(RES, `mipmap-${dpi}/ic_launcher_round.png`), 48 * k, art.legacyRound(48 * k))
  for (const [what, d] of Object.entries(STATUS)) await writePng(join(RES, `drawable-${dpi}/ic_stat_pv_${what}.png`), 24 * k, art.path(24 * k, d), { white: true })
  for (const f of readdirSync(join(RES, `drawable-${dpi}`))) if (/^ic_stat_pv_\w+\.png$/u.test(f) && !(f.slice(11, -4) in STATUS)) rmSync(join(RES, `drawable-${dpi}`, f)) // a notification icon no longer drawn
  await writePng(join(RES, `drawable-${dpi}/splash_icon.png`), 288 * k, art.splashIcon(288 * k))
}
const adaptive = `<?xml version="1.0" encoding="utf-8"?>
<!-- ${GEN} The drawing: scripts/photon-app-icons.mjs, the Photon apps' icon family. -->
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/ic_launcher_background"/>
    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>
    <monochrome android:drawable="@mipmap/ic_launcher_monochrome"/>
</adaptive-icon>
`
write(join(RES, 'mipmap-anydpi-v26/ic_launcher.xml'), adaptive)
write(join(RES, 'mipmap-anydpi-v26/ic_launcher_round.xml'), adaptive)
write(join(RES, 'values/photon_colors.xml'), `<?xml version="1.0" encoding="utf-8"?>
<!-- ${GEN} The values are the Photon tokens (web/src/tokens.css, the dark theme). -->
<resources>
    <!-- bg: the page, the window before the first frame, the launch screen, the bars -->
    <color name="photon_background">${T.bg.toUpperCase()}</color>
    <!-- brand: the ring's yellow. Identity only: here the color of the app's notifications -->
    <color name="photon_brand">${T.brand.toUpperCase()}</color>
    <!-- accent: the cursor and the selection handles of a text field -->
    <color name="photon_accent">${T.accent.toUpperCase()}</color>
    <!-- the launcher icon's tile (the icon family: scripts/photon-app-icons.mjs) -->
    <color name="ic_launcher_background">${TILE.toUpperCase()}</color>
</resources>
`)
write(join(RES, 'drawable/launch_screen.xml'), `<?xml version="1.0" encoding="utf-8"?>
<!-- ${GEN} The launch window before Android 12 (values/styles.xml): the launch picture centered at its own size on the page color,
     never stretched. From Android 12 the system draws the same picture itself (values-v31/styles.xml). -->
<layer-list xmlns:android="http://schemas.android.com/apk/res/android">
    <item android:drawable="@color/photon_background" />
    <item>
        <bitmap android:gravity="center" android:src="@drawable/splash_icon" />
    </item>
</layer-list>
`)

// ---- preview/icons-preview.png: the sheet, built from the files just written --------------------------------------------------------------
const uri = (path) => 'data:image/png;base64,' + readFileSync(path).toString('base64')
const A = (rel) => uri(join(RES, rel))
const fg = A('mipmap-xxxhdpi/ic_launcher_foreground.png'), mono = A('mipmap-xxxhdpi/ic_launcher_monochrome.png'), splashIcon = A('drawable-xxhdpi/splash_icon.png')
const stat = (what, dpi = 'xxxhdpi') => A(`drawable-${dpi}/ic_stat_pv_${what}.png`)
const masks = [['circle', '50%'], ['squircle', '32%'], ['rounded square', '18%'], ['teardrop', '50% 50% 50% 14%']]
const adaptiveTile = (radius, label) => `<figure><div class="adaptive" style="border-radius:${radius}"><img src="${fg}"></div><figcaption>${label}</figcaption></figure>`
const NOTES = {
  incoming: ['Incoming call', 'Bea Ortiz'],
  connected: ['Connected', 'Calls to your line ring on this phone.'],
  missed: ['Missed call', 'Cal Reyes'],
  disconnected: ['Not connected', 'Calls cannot ring this phone right now.'],
}
const sheet = `<!doctype html><meta charset="utf-8"><style>
  body { margin: 0; background: #e8eaee; font: 13px 'DejaVu Sans', sans-serif; color: #1b1e24; }
  main { padding: 24px 28px; width: 1180px; }
  h1 { font-size: 20px; margin: 0 0 4px; } p.sub { margin: 0 0 18px; color: #555; }
  section { background: #fff; border-radius: 10px; padding: 14px 18px 16px; margin-bottom: 14px; }
  h2 { font-size: 14px; margin: 0 0 12px; }
  .row { display: flex; gap: 22px; align-items: flex-end; flex-wrap: wrap; }
  figure { margin: 0; display: flex; flex-direction: column; align-items: center; gap: 6px; }
  figcaption { font-size: 11px; color: #555; text-align: center; max-width: 190px; }
  .wall { background: linear-gradient(135deg, #4a6fa5, #8aa7c9); padding: 16px 18px; border-radius: 10px; display: flex; gap: 16px; }
  .wall figcaption { color: #fff; max-width: 96px; }
  .guide figcaption { max-width: 150px; }
  .two { display: grid; grid-template-columns: repeat(2, max-content); gap: 14px 22px; }
  .four { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px 14px; align-items: start; }
  .adaptive { width: 96px; height: 96px; overflow: hidden; background: ${TILE}; position: relative; }
  .adaptive img { position: absolute; width: 144px; height: 144px; left: -24px; top: -24px; }
  .small { width: 48px; height: 48px; overflow: hidden; background: ${TILE}; position: relative; border-radius: 50%; }
  .small img { position: absolute; width: 72px; height: 72px; left: -12px; top: -12px; }
  .themed { width: 96px; height: 96px; border-radius: 50%; background: #d7e8cd; overflow: hidden; position: relative; }
  .themed div { position: absolute; width: 144px; height: 144px; left: -24px; top: -24px; background: #1e4a12; -webkit-mask: url(${mono}) center / contain no-repeat; }
  .themed.night { background: #2f3b2a; } .themed.night div { background: #cfe6c2; }
  .layers { width: 144px; height: 144px; position: relative; background: repeating-conic-gradient(#ddd 0 25%, #fff 0 50%) 0 0 / 12px 12px; }
  .layers.ink { background: #3a3f4a; }
  .layers img { width: 144px; height: 144px; position: absolute; inset: 0; }
  .layers i { position: absolute; border-radius: 50%; border: 1px dashed; }
  .glyphs { display: flex; gap: 10px; align-items: flex-end; background: #3a3f4a; padding: 10px 12px; border-radius: 8px; }
  .bar { display: flex; align-items: center; gap: 10px; padding: 6px 12px; border-radius: 6px; font-size: 12px; }
  .bar img { width: 24px; height: 24px; }
  .notif { background: #f3f0f6; border-radius: 16px; padding: 12px 14px; display: flex; gap: 12px; align-items: flex-start; }
  .notif .dot { width: 36px; height: 36px; border-radius: 50%; background: #8c7f0e; display: grid; place-items: center; flex: none; }
  .notif.dark { background: #2b2930; color: #e6e1e5; } .notif.dark .dot { background: ${T.brand}; }
  .notif .dot img { width: 22px; height: 22px; } .notif b { display: block; font-size: 12px; margin-bottom: 2px; } .notif span { font-size: 12px; opacity: .8; }
  .phone { border: 6px solid #22252b; border-radius: 22px; overflow: hidden; position: relative; background: ${T.bg}; }
  .phone img { position: absolute; }
</style><main>
<h1>PhotonVox app: icons and launch screen</h1>
<p class="sub">Generated by scripts/make-icons.mjs. The launcher icon is the Photon apps' icon family (scripts/photon-app-icons.mjs, a copy from ${FAMILY_FROM}):
tile ${TILE}, the ring ${RING_COLOR}, and this app's sign in front of it, the filled phone (${SIGNS[APPS[APP].sign].mdi}) in ${SIGN_COLOR}. Each image below is one of the shipped files,
except the one marked "the family's own picture".</p>
<section><h2>Launcher (adaptive icon, Android 8+): the same two layers under launcher masks</h2><div class="row">
  <div class="wall">${masks.map(([l, r]) => adaptiveTile(r, l)).join('')}
    <figure><div class="small"><img src="${fg}"></div><figcaption>at 48 dp</figcaption></figure>
    <figure><div class="themed"><div></div></div><figcaption>themed, light (Android 13+)</figcaption></figure>
    <figure><div class="themed night"><div></div></div><figcaption>themed, dark</figcaption></figure></div>
  <figure class="guide"><div class="layers"><img src="${fg}"><i style="inset:24px;border-color:#c00"></i><i style="inset:28px;border-color:#080"></i></div>
    <figcaption>foreground 108 dp; red: 72 dp visible, green: 66 dp safe zone</figcaption></figure>
  <figure class="guide"><div class="layers ink"><img src="${mono}"></div><figcaption>the one-color layer (ic_launcher_monochrome)</figcaption></figure>
  <figure class="guide">${tile(APP, { size: 144 })}<figcaption>the family's own picture: tile('${APP}') as SVG, to compare</figcaption></figure>
</div></section>
<section><h2>Legacy PNGs (mipmap-mdpi to xxxhdpi, actual pixels)</h2><div class="row">
  ${Object.keys(DENSITIES).map((d) => `<figure><img src="${A(`mipmap-${d}/ic_launcher.png`)}"><figcaption>${d}</figcaption></figure>`).join('')}
</div><div class="row" style="margin-top:14px">
  ${Object.keys(DENSITIES).map((d) => `<figure><img src="${A(`mipmap-${d}/ic_launcher_round.png`)}"><figcaption>${d} round</figcaption></figure>`).join('')}
</div></section>
<section><h2>Notification icons (drawable-*/ic_stat_pv_*.png, white on transparent; the notification color is --brand ${T.brand})</h2><div class="two">
  ${Object.keys(STATUS).map((w) => `<figure><div class="glyphs">${Object.keys(DENSITIES).map((d) => `<img src="${stat(w, d)}">`).join('')}</div><figcaption>${w}: mdpi to xxxhdpi, actual pixels</figcaption></figure>`).join('')}
</div><div class="row" style="margin-top:14px">
  <figure><div class="bar" style="background:#111;color:#fff">${Object.keys(STATUS).map((w) => `<img src="${stat(w)}">`).join('')}12:30</div><figcaption>status bar, dark: incoming, connected, missed, not connected</figcaption></figure>
  <figure><div class="bar" style="background:#fafafa;color:#111">${Object.keys(STATUS).map((w) => `<img src="${stat(w)}" style="filter:brightness(0)">`).join('')}12:30</div><figcaption>status bar, light</figcaption></figure>
</div><div class="four" style="margin-top:14px">
  ${Object.entries(NOTES).map(([w, [title, text]]) => `<div class="notif dark"><div class="dot"><img src="${stat(w)}" style="filter:brightness(0)"></div><div><b>PhotonVox · ${title}</b><span>${text}</span></div></div>`).join('')}
</div><div class="four" style="margin-top:10px">
  ${Object.entries(NOTES).map(([w, [title, text]]) => `<div class="notif"><div class="dot"><img src="${stat(w)}"></div><div><b>PhotonVox · ${title}</b><span>${text}</span></div></div>`).join('')}
</div><p style="font-size:11px;color:#555;margin:8px 0 0">Shade mock-ups, not Android's own drawing: Android darkens the color on a light shade for contrast and draws the glyph in the shade's own color.
The sample texts are made up; the app's own notification texts are unchanged.</p></section>
<section><h2>Launch screen</h2><div class="row">
  <figure><div class="phone" style="width:216px;height:468px"><img src="${splashIcon}" style="width:173px;height:173px;left:21.5px;top:147.5px"></div>
    <figcaption>360x780 dp at 60%: splash_icon (288 dp) centered on --bg. Before Android 12 it is the window's background; from 12 it is the system's launch screen</figcaption></figure>
  <figure><div class="layers" style="background:${T.bg}"><img src="${splashIcon}"><i style="inset:24px;border-color:#c00"></i></div>
    <figcaption>splash_icon, 288 dp at 50%; red: the middle 192 dp circle Android 12 keeps</figcaption></figure>
</div></section>
</main>`
await page.setViewportSize({ width: 1236, height: 800 })
await page.setContent(sheet)
await page.evaluate(() => Promise.all([...document.images].map((i) => i.decode())))
await page.screenshot({ path: join(ROOT, 'preview/icons-preview.png'), fullPage: true })
written.push('preview/icons-preview.png')
await browser.close()

console.log(`wrote ${written.length} files (${Object.keys(PATHS).length} icons)`)
