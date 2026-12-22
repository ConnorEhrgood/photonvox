// The generated route() test (docs/A1-PLAN.md §11.4; ARCHITECTURE §18a part 4, layer 1): no input ever refuses or delays an emergency
// number. Two sweeps: the full cross product of every DeviceState enum with about 40 number forms, and 10,000 seeded random strings, each
// on a random device state and on the browser. The oracle below reads each string on its own, from tokens that know what they stand for,
// not with route()'s code: whatever normalizes to an emergency, 933 or test number is handoff or voip911 (with the right kind and number),
// and nothing else is.
import { describe, expect, it } from 'vitest'
import { COMMON_EMERGENCY, GSM_EMERGENCY_112 } from '../src/core/emergency/numbers'
import { BROWSER_DEVICE, route } from '../src/core/emergency/route'
import type { Cellular, DeviceState, Platform, Route, RouteConfig, Sim } from '../src/core/emergency/route'

const PLATFORMS: Platform[] = ['ios', 'android', 'desktop', 'browser']
const CELLULAR: Cellular[] = ['in_service', 'emergency_only', 'out_of_service', 'radio_off']
const SIMS: Sim[] = ['absent', 'locked', 'ready', 'network_locked']
const OS: (boolean | undefined)[] = [undefined, false, true]

const ALL_STATES: DeviceState[] = PLATFORMS.flatMap((platform) => [false, true].flatMap((hasPhoneRadio) => CELLULAR.flatMap((cellular) =>
  [false, true].flatMap((airplaneMode) => SIMS.flatMap((sim) => OS.map((osSaysEmergency) => ({ platform, hasPhoneRadio, cellular, airplaneMode, sim, osSaysEmergency })))))))

const TEST_NUMBER = '15550100199'
// The default list (911), and the list with 112 that an app passes once vox-api reserves 112 as an extension (docs/A1-PLAN.md §11.6).
const WITH_112 = [...COMMON_EMERGENCY, GSM_EMERGENCY_112]
const CONFIGS: RouteConfig[] = [
  { emergency: COMMON_EMERGENCY, outsidePrefixes: [] },
  { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'] },
  { emergency: WITH_112, outsidePrefixes: ['9'] },
  { emergency: WITH_112, outsidePrefixes: ['8', '9'], testNumber: TEST_NUMBER },
  // A directory (§11.6): it may hold anything at all, 911 and 933 and the service codes included; only the OS's own verdict reads it.
  { emergency: COMMON_EMERGENCY, outsidePrefixes: ['8', '9'], extensions: new Set(['112', '9112', '911', '933', '8911', '988', '211', '201', '+112', '*911', '5551234567', '9999', TEST_NUMBER]) },
  { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'], testNumber: TEST_NUMBER, extensions: new Set(['112', '911', '933', '988', '211', TEST_NUMBER]) },
]

type Kind = Route['kind']

/** The oracle's reading: `meaning` is what the dialed string stands for once formatting is gone, or null when something in it is no digit. */
function expected(meaning: string | null, config: RouteConfig): { kind: Kind; number: string } | null {
  if (meaning === null || !/^\+?[0-9*#]{1,32}$/u.test(meaning)) return null
  const core = meaning.replace(/^\+/u, '')
  const whole = (n: string): { kind: Kind; number: string } | null =>
    n === '911' || config.emergency.includes(n) ? { kind: 'emergency', number: n }
      : n === '933' ? { kind: 'test_933', number: n }
        : config.testNumber !== undefined && n === config.testNumber ? { kind: 'test_number', number: n } : null
  return whole(core) ?? config.outsidePrefixes.map((p) => (core.startsWith(p) ? whole(core.slice(p.length)) : null)).find((x) => x !== null) ?? null
}

/** §11.6, written out: the directory holds exactly this number (no plus, no feature code), and it is not 988 or an N11 service code. */
function isDirectoryExtension(meaning: string, config: RouteConfig): boolean {
  return config.extensions?.has(meaning) === true && /^[0-9]+$/u.test(meaning) && meaning !== '988' && !/^[2-9]11$/u.test(meaning)
}

/** The rule a device state decides, written out as the spec says it (§11.4 rule 5). */
function handsOff(d: DeviceState): boolean {
  const phone = (d.platform === 'ios' || d.platform === 'android') && d.hasPhoneRadio
  return phone && (d.cellular === 'in_service' || d.cellular === 'emergency_only' || (d.platform === 'android' && d.airplaneMode))
}

function check(dialed: string, meaning: string | null, device: DeviceState, config: RouteConfig): void {
  const r = route(dialed, device, config)
  expect(r).not.toBeInstanceOf(Promise)
  const want = expected(meaning, config)
  const where = `${JSON.stringify(dialed)} on ${JSON.stringify(device)} with ${JSON.stringify(config)}`
  if (want !== null) {
    expect(r.action, where).toBe(handsOff(device) ? 'handoff' : 'voip911')
    expect(r.kind, where).toBe(want.kind)
    expect(r.number, where).toBe(r.action === 'handoff' || want.kind !== 'emergency' ? want.number : '911')
  } else if (device.osSaysEmergency === true && meaning !== null && /^\+?[0-9*#]{1,32}$/u.test(meaning) && !isDirectoryExtension(meaning, config)) {
    expect([r.action, r.kind], where).toEqual([handsOff(device) ? 'handoff' : 'voip911', 'emergency'])
  } else {
    expect(['voip', 'refuse'], where).toContain(r.action)
    expect(r.kind, where).toBe('ordinary')
    if (device.osSaysEmergency === true && meaning !== null && isDirectoryExtension(meaning, config)) expect([r.action, r.reason], where).toEqual(['voip', 'extension'])
    expect(r.action === 'refuse', where).toBe(meaning === null || !/^\+?[0-9*#]{1,32}$/u.test(meaning))
  }
}

// ---- tokens: each knows what it stands for ----
interface Token { s: string; means: string | null }
const t = (s: string, means: string | null): Token => ({ s, means })
const DIGIT_SCRIPTS = ['0123456789', '０１２３４５６７８９', '٠١٢٣٤٥٦٧٨٩', '۰۱۲۳۴۵۶۷۸۹', '०१२३४५६७८९', '\u{1d7ce}\u{1d7cf}\u{1d7d0}\u{1d7d1}\u{1d7d2}\u{1d7d3}\u{1d7d4}\u{1d7d5}\u{1d7d6}\u{1d7d7}']
const digitToken = (d: string, script: number): Token => t(Array.from(DIGIT_SCRIPTS[script] as string)[Number(d)] as string, d)
// Spaces, dashes of every kind (hyphen, non-breaking hyphen, en and em dash, minus sign, full-width hyphen), invisible format characters
// (zero-width space, direction marks, isolates and embeddings, the soft hyphen, a byte-order mark), and ().  with their full-width forms.
const FORMATTING = [
  ' ', '-', '(', ')', '.', '\t', '\n', '\u00a0', '\u2009', '\u3000', '\u2010', '\u2011', '\u2013', '\u2014', '\u2212', '\uff0d', '\u200b',
  '\u200e', '\u200f', '\u2066', '\u2069', '\u202a', '\u202c', '\u00ad', '\ufeff', '\uff08', '\uff09', '\uff0e',
].map((s) => t(s, ''))
const NOISE = ['a', 'Z', ',', ';', 'p', 'w', '/', '_', '\u00b2', '\u2168', '\ud800', '\u{1f600}', ':', '[', '~'].map((s) => t(s, null))

function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let x = a
    x = Math.imul(x ^ (x >>> 15), x | 1)
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61)
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296
  }
}

function build(tokens: Token[]): [string, string | null] {
  const means = tokens.every((x) => x.means !== null) ? tokens.map((x) => x.means).join('') : null
  return [tokens.map((x) => x.s).join(''), means]
}

describe('the cross product: every device state x about 40 number forms', () => {
  const plain = (n: string): [string, string] => [n, n]
  const FORMS: [string, string | null][] = [
    ...['911', '112', '933', '9911', '9112', '9933', '8911', '8933', '+911', '+112', '+933', '99911', '1911', '91', '9', '911',
      '*911', '#911', '*933', '+*911', '988', '211', '201', '5551234567', '+15551234567', '*5901', TEST_NUMBER, `9${TEST_NUMBER}`, '9111', '0911'].map(plain),
    ['9-1-1', '911'], [' (911) ', '911'], ['9 - 911', '9911'], ['１１２', '112'], ['٩٣٣', '933'], ['9.9.1.1', '9911'],
    ['9\u2011911', '9911'], ['9\u2013911', '9911'], ['9\u2212911', '9911'], ['911\u200b', '911'], ['\u2066911\u2069', '911'], ['911\u00ad', '911'],
    ['tel:911', '911'], ['TEL:+1-555-123-4567', '+15551234567'], [' tel:9-911', '9911'], ['911tel:', null], ['tel:tel:911', null],
    ['', ''], [' -() ', ''], ['911a', null], ['ab', null], ['+', '+'], ['9+911', '9+911'], ['1'.repeat(33), '1'.repeat(33)],
  ]

  it('has every combination', () => {
    expect(ALL_STATES).toHaveLength(4 * 2 * 4 * 2 * 4 * 3)
    expect(FORMS.length).toBeGreaterThanOrEqual(40)
  })

  for (const config of CONFIGS) {
    it(`prefixes ${JSON.stringify(config.outsidePrefixes)}${config.testNumber ? ', a test number' : ''}`, () => {
      for (const device of ALL_STATES) for (const [dialed, meaning] of FORMS) check(dialed, meaning, device, config)
    })
  }
})

describe('10,000 seeded random strings', () => {
  it('route every emergency, 933 and test number to handoff or voip911, and nothing else', () => {
    const rnd = mulberry32(0x911)
    const pick = <T,>(xs: readonly T[]): T => xs[Math.floor(rnd() * xs.length)] as T
    const formatted = (digits: string, noisy: boolean): Token[] => {
      const script = Math.floor(rnd() * DIGIT_SCRIPTS.length)
      const out: Token[] = []
      for (const ch of digits) {
        while (rnd() < 0.3) out.push(pick(FORMATTING))
        if (noisy && rnd() < 0.05) out.push(pick(NOISE))
        out.push(/[0-9]/u.test(ch) ? digitToken(ch, rnd() < 0.8 ? 0 : script) : t(ch, ch))
      }
      while (rnd() < 0.3) out.push(pick(FORMATTING))
      return out
    }
    const templates: (() => Token[])[] = [
      () => formatted(pick(['911', '112', '933', TEST_NUMBER]), false),
      () => formatted(pick(['8', '9', '+', '']) + pick(['911', '112', '933', TEST_NUMBER]), true),
      () => formatted(pick(['*', '#', '1', '0', '99', '7', '+1']) + pick(['911', '112', '933']) + pick(['', '1', '#', '*']), true),
      () => formatted(Array.from({ length: Math.floor(rnd() * 14) }, () => pick(['0', '1', '2', '3', '9', '9', '1', '1', '*', '#', '+'])).join(''), true),
      () => Array.from({ length: Math.floor(rnd() * 8) }, () => pick([...FORMATTING, ...NOISE, t('+', '+')])),
    ]
    let emergencies = 0
    for (let i = 0; i < 10000; i++) {
      const [dialed, meaning] = build(pick(templates)())
      const config = pick(CONFIGS)
      check(dialed, meaning, pick(ALL_STATES), config)
      check(dialed, meaning, BROWSER_DEVICE, config)
      if (expected(meaning, config) !== null) emergencies++
    }
    // The sweep is worth something only if many strings are emergency numbers in some form.
    expect(emergencies).toBeGreaterThan(2000) // 2291 at the seed 0x911
  })
})
