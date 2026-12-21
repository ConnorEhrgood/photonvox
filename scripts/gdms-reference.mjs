#!/usr/bin/env node
// Pulls Grandstream's current GDMS API reference (https://doc.grandstream.dev/GDMS-API/EN/, a page that only renders in a browser) to a text file,
// one section per interface group, with the page's own styling noise taken out. Nothing is sent to GDMS and no key is used.
//
//   node scripts/gdms-reference.mjs [--out FILE] [--playwright PATH-TO-playwright-core] [--chromium PATH]
//   defaults: --out ~/.config/photonvox/gdms-api-reference.txt, --chromium /usr/bin/chromium; playwright-core is found from the working directory's
//   node_modules, or pass its folder (any project that has it, for example ../photonguard/web/node_modules/playwright-core).
// The text is Grandstream's: it is kept outside the repository. docs/GDMS.md says which calls PhotonVox uses and where each came from.
import { createRequire } from 'node:module'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, resolve } from 'node:path'

const arg = (name, fallback) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : fallback }
const out = resolve(arg('--out', `${homedir()}/.config/photonvox/gdms-api-reference.txt`))
const chromiumPath = arg('--chromium', '/usr/bin/chromium')
const require = createRequire(resolve(process.cwd(), 'x.js'))
const { chromium } = require(arg('--playwright', 'playwright-core'))

const clean = (s) => s
  .replace(/@font-face\{[^}]*\}/g, '').replace(/@list [^{]*\{[^}]*\}/g, '').replace(/@page[^{]*\{[^}]*\}/g, '')
  .replace(/[a-z]+\.[A-Za-z0-9]+\{[^}]*\}/g, '').replace(/span\.[A-Za-z]+\{[^}]*\}/g, '').replace(/div\.[A-Za-z0-9]+\{[^}]*\}/g, '')
  .replace(/\s+/g, ' ').trim()

const browser = await chromium.launch({ executablePath: chromiumPath, args: ['--no-sandbox'] })
const page = await browser.newPage({ viewport: { width: 1600, height: 2400 } })
await page.goto('https://doc.grandstream.dev/GDMS-API/EN/', { waitUntil: 'networkidle', timeout: 60000 })
await page.waitForTimeout(3000)
const hrefs = await page.$$eval('a', (as) => [...new Set(as.map((a) => a.getAttribute('href')).filter((h) => h && h.startsWith('#api-')))])
let text = `GDMS API reference, pulled from https://doc.grandstream.dev/GDMS-API/EN/ (${hrefs.length} sections)\n`
for (const h of hrefs) {
  const el = await page.$(`a[href="${h}"]`)
  if (!el) continue
  try { await el.click({ timeout: 3000 }) } catch { try { await el.evaluate((n) => n.click()) } catch { continue } }
  await page.waitForTimeout(700)
  const body = await page.evaluate(() => (document.querySelector('#sections') || document.body).textContent)
  text += `\n\n######## ${h}\n${clean(body)}`
}
mkdirSync(dirname(out), { recursive: true })
writeFileSync(out, text)
console.log(`wrote ${out} (${text.length} characters)`)
await browser.close()
