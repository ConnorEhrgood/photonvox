// route() by hand (docs/A1-PLAN.md §11.4): every number form, device state and platform that decides something, with the action, kind,
// number and reason each must give. test/route.generated.test.ts sweeps the whole cross product and random input.
import { describe, expect, inject, it } from 'vitest'
import { COMMON_EMERGENCY, GSM_EMERGENCY_112, asciiDigit, digitsOf, normalize } from '../src/core/emergency/numbers'
import { BROWSER_DEVICE, route } from '../src/core/emergency/route'
import type { DeviceState, Route, RouteConfig } from '../src/core/emergency/route'

const CONFIG: RouteConfig = { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'] }
/** The list with 112, which an app passes only once vox-api reserves 112, 8112 and 9112 as extensions (docs/A1-PLAN.md §11.6). */
const WITH_112: RouteConfig = { emergency: [...COMMON_EMERGENCY, GSM_EMERGENCY_112], outsidePrefixes: ['9'] }
const phone = (over: Partial<DeviceState> = {}): DeviceState => ({
  platform: 'ios', hasPhoneRadio: true, cellular: 'in_service', airplaneMode: false, sim: 'ready', ...over,
})
const brief = (r: Route): string => `${r.action} ${r.kind} ${r.number} ${r.reason}`

describe('number forms (an iPhone in service, and a browser)', () => {
  // [as dialed, the phone's route, the browser's route]
  const forms: [string, string, string][] = [
    ['911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    [' 9 1 1 ', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9-1-1', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['(911)', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9.1.1', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['911\t\n', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    [' 911 ', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['９１１', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['٩١١', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['+911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['９‑１‑１', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9\u2011911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a non-breaking hyphen
    ['9\u2013911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // an en dash
    ['9\u2212911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // the minus sign
    ['9\u2010911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a hyphen
    ['911\u200b', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a zero-width space
    ['\u2066911\u2069', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a bidi isolate
    ['\u202a911\u202c', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // an embedding
    ['911\u00ad', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a soft hyphen
    ['911\u200e', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a direction mark
    ['\ufeff911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // a byte-order mark
    ['（９１１）', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'], // full-width parentheses
    ['tel:911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    [' TEL:9-911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['911tel:', 'refuse ordinary 911tel: invalid', 'refuse ordinary 911tel: invalid'], // only a leading scheme is dropped
    // 112 is not in the default list: 112 is a valid extension today (docs/A1-PLAN.md §11.6; "112, opted in" below).
    ['112', 'voip ordinary 112 number', 'voip ordinary 112 number'],
    ['1-1-2', 'voip ordinary 112 number', 'voip ordinary 112 number'],
    ['9911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9-911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9 911', 'handoff emergency 911 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9112', 'voip ordinary 9112 number', 'voip ordinary 9112 number'],
    ['933', 'handoff test_933 933 cellular', 'voip911 test_933 933 not_a_phone'],
    ['9-933', 'handoff test_933 933 cellular', 'voip911 test_933 933 not_a_phone'],
    ['*911', 'voip ordinary *911 feature_code', 'voip ordinary *911 feature_code'],
    ['#911', 'voip ordinary #911 feature_code', 'voip ordinary #911 feature_code'],
    ['+*911', 'voip ordinary +*911 feature_code', 'voip ordinary +*911 feature_code'],
    ['99911', 'voip ordinary 99911 number', 'voip ordinary 99911 number'], // one prefix only
    ['8911', 'voip ordinary 8911 number', 'voip ordinary 8911 number'], // 8 is not this site's prefix: 8911 may be an extension
    ['1911', 'voip ordinary 1911 number', 'voip ordinary 1911 number'],
    ['91', 'voip ordinary 91 number', 'voip ordinary 91 number'],
    ['9', 'voip ordinary 9 number', 'voip ordinary 9 number'],
    ['988', 'voip ordinary 988 number', 'voip ordinary 988 number'],
    ['201', 'voip ordinary 201 number', 'voip ordinary 201 number'],
    ['(555) 123-4567', 'voip ordinary 5551234567 number', 'voip ordinary 5551234567 number'],
    ['+1 555 123 4567', 'voip ordinary +15551234567 number', 'voip ordinary +15551234567 number'],
    ['*5901', 'voip ordinary *5901 feature_code', 'voip ordinary *5901 feature_code'],
    ['', 'refuse ordinary  empty', 'refuse ordinary  empty'],
    ['  -().  ', 'refuse ordinary  empty', 'refuse ordinary  empty'],
    ['abc', 'refuse ordinary abc invalid', 'refuse ordinary abc invalid'],
    ['911abc', 'refuse ordinary 911abc invalid', 'refuse ordinary 911abc invalid'],
    ['9+911', 'refuse ordinary 9+911 invalid', 'refuse ordinary 9+911 invalid'],
    ['+', 'refuse ordinary + invalid', 'refuse ordinary + invalid'],
    ['1'.repeat(33), `refuse ordinary ${'1'.repeat(33)} invalid`, `refuse ordinary ${'1'.repeat(33)} invalid`],
  ]
  it.each(forms)('%j', (dialed, onPhone, onBrowser) => {
    expect(brief(route(dialed, phone(), CONFIG))).toBe(onPhone)
    expect(brief(route(dialed, BROWSER_DEVICE, CONFIG))).toBe(onBrowser)
  })
})

describe('112, opted in (once vox-api reserves 112, 8112 and 9112)', () => {
  const forms: [string, string, string][] = [
    ['112', 'handoff emergency 112 cellular', 'voip911 emergency 911 not_a_phone'],
    ['1-1-2', 'handoff emergency 112 cellular', 'voip911 emergency 911 not_a_phone'],
    ['9112', 'handoff emergency 112 cellular', 'voip911 emergency 911 not_a_phone'],
  ]
  it.each(forms)('%j', (dialed, onPhone, onBrowser) => {
    expect(brief(route(dialed, phone(), WITH_112))).toBe(onPhone)
    expect(brief(route(dialed, BROWSER_DEVICE, WITH_112))).toBe(onBrowser)
  })
})

describe('device states and platforms (911)', () => {
  const states: [string, Partial<DeviceState>, string][] = [
    ['iPhone in service', {}, 'handoff cellular'],
    ['iPhone, emergency calls only', { cellular: 'emergency_only' }, 'handoff cellular'],
    ['iPhone out of service', { cellular: 'out_of_service' }, 'voip911 no_cellular'],
    ['iPhone in airplane mode', { cellular: 'radio_off', airplaneMode: true }, 'voip911 no_cellular'],
    ['iPhone, no SIM, in service', { sim: 'absent' }, 'handoff cellular'],
    ['iPhone, SIM locked, emergency only', { sim: 'locked', cellular: 'emergency_only' }, 'handoff cellular'],
    ['iPad without a radio, in service', { hasPhoneRadio: false }, 'voip911 no_phone_radio'],
    ['Android in service', { platform: 'android' }, 'handoff cellular'],
    ['Android, network-locked SIM, emergency only', { platform: 'android', sim: 'network_locked', cellular: 'emergency_only' }, 'handoff cellular'],
    ['Android in airplane mode', { platform: 'android', cellular: 'radio_off', airplaneMode: true }, 'handoff android_airplane'],
    ['Android, no SIM, airplane mode', { platform: 'android', sim: 'absent', cellular: 'radio_off', airplaneMode: true }, 'handoff android_airplane'],
    ['Android tablet without a radio, airplane mode', { platform: 'android', hasPhoneRadio: false, airplaneMode: true }, 'voip911 no_phone_radio'],
    ['Android, radio off, not airplane', { platform: 'android', cellular: 'radio_off' }, 'voip911 no_cellular'],
    ['desktop with a radio, in service', { platform: 'desktop' }, 'voip911 not_a_phone'],
    ['browser', { platform: 'browser', hasPhoneRadio: false }, 'voip911 not_a_phone'],
  ]
  it.each(states)('%s', (_, over, want) => {
    const r = route('911', phone(over), CONFIG)
    expect(`${r.action} ${r.reason}`).toBe(want)
    expect(r.kind).toBe('emergency')
    expect(r.number).toBe('911')
  })
})

describe("Android's own verdict", () => {
  const android = (osSaysEmergency?: boolean): DeviceState => phone({ platform: 'android', osSaysEmergency })

  it('adds a number', () => {
    expect(brief(route('999', android(true), CONFIG))).toBe('handoff emergency 999 cellular')
    expect(brief(route('+999', android(true), CONFIG))).toBe('handoff emergency +999 cellular')
    expect(brief(route('999', android(false), CONFIG))).toBe('voip ordinary 999 number')
    expect(brief(route('999', android(), CONFIG))).toBe('voip ordinary 999 number')
  })

  it('adds even a feature code, but never makes invalid input a number', () => {
    expect(brief(route('*911', android(true), CONFIG))).toBe('handoff emergency *911 cellular')
    expect(brief(route('abc', android(true), CONFIG))).toBe('refuse ordinary abc invalid')
  })

  it('never removes one', () => {
    for (const n of ['911', '112', '9911', '933']) expect(['handoff', 'voip911']).toContain(route(n, android(false), WITH_112).action)
  })

  it('over PhotonVox, it is a 911 call', () => {
    expect(brief(route('999', { ...android(true), cellular: 'out_of_service' }, CONFIG))).toBe('voip911 emergency 911 no_cellular')
  })
})

describe('configuration', () => {
  it('always adds 911, whatever the list says', () => {
    expect(brief(route('911', BROWSER_DEVICE, { emergency: [], outsidePrefixes: [] }))).toBe('voip911 emergency 911 not_a_phone')
    expect(brief(route('112', BROWSER_DEVICE, { emergency: [], outsidePrefixes: [] }))).toBe('voip ordinary 112 number')
  })

  it('reads its own numbers and prefixes leniently and ignores what is not digits', () => {
    const config: RouteConfig = { emergency: ['', '*1', 'x', '+ 0-0-0', '999#'], outsidePrefixes: ['', 'x', '*', '8 '] }
    expect(brief(route('000', phone(), config))).toBe('handoff emergency 000 cellular')
    expect(brief(route('8000', phone(), config))).toBe('handoff emergency 000 cellular')
    expect(brief(route('8911', phone(), config))).toBe('handoff emergency 911 cellular')
    expect(brief(route('999', phone(), config))).toBe('voip ordinary 999 number')
    expect(brief(route('x911', phone(), config))).toBe('refuse ordinary x911 invalid')
    expect(brief(route('911', phone(), config))).toBe('handoff emergency 911 cellular')
  })

  it('never shortens 911 itself, even where 9 is a prefix', () => {
    expect(route('911', phone(), { emergency: ['11'], outsidePrefixes: ['9'] }).number).toBe('911')
  })

  it('treats the test number exactly like 911, in any form, with or without a prefix', () => {
    const config: RouteConfig = { ...CONFIG, testNumber: '+1 (555) 010-0199' }
    expect(brief(route('15550100199', phone(), config))).toBe('handoff test_number 15550100199 cellular')
    expect(brief(route('+1 555 010 0199', BROWSER_DEVICE, config))).toBe('voip911 test_number 15550100199 not_a_phone')
    expect(brief(route('9-15550100199', phone({ cellular: 'out_of_service' }), config))).toBe('voip911 test_number 15550100199 no_cellular')
    expect(brief(route('15550100199', phone(), CONFIG))).toBe('voip ordinary 15550100199 number')
    expect(brief(route('15550100199', phone(), { ...CONFIG, testNumber: 'not a number' }))).toBe('voip ordinary 15550100199 number')
  })

  it('reads 911 and 933 before the test number and the list', () => {
    expect(route('911', phone(), { ...CONFIG, testNumber: '911' }).kind).toBe('emergency')
    expect(route('933', phone(), { emergency: ['933'], outsidePrefixes: [] }).kind).toBe('test_933')
  })
})

// The extensions vox-api accepts, read from its own source (vitest.config.ts provides api/app/document/model.py and validate.py): a softphone
// that turned one of them into a 911 call would place a real emergency call where a desk phone rings a colleague.
describe('extensions vox-api accepts', () => {
  const { model, validate } = inject('api')
  const patterns = new Set([...model.matchAll(/extension: str = Field\(pattern=r"([^"]+)"\)/gu)].map((m) => m[1] as string))
  const codes = [.../SERVICE_CODES = frozenset\(\{([^}]*)\}\)/u.exec(validate)?.[1]?.matchAll(/"([0-9]+)"/gu) ?? []].map((m) => m[1] as string)
  const after = [.../RESERVED = SERVICE_CODES \| frozenset\(p \+ c for p in \(([^)]*)\)/u.exec(validate)?.[1]?.matchAll(/"([0-9]+)"/gu) ?? []].map((m) => m[1] as string)
  const sitePrefixes = [.../outside_prefix: Optional\[Literal\[([^\]]*)\]\]/u.exec(model)?.[1]?.matchAll(/"([0-9]+)"/gu) ?? []].map((m) => m[1] as string)
  const reserved = new Set([...codes, ...after.flatMap((p) => codes.map((c) => p + c))])
  const pattern = new RegExp([...patterns][0] as string, 'u')
  const accepted = (n: string): boolean => pattern.test(n) && !reserved.has(n)

  it('reads the extension pattern, the reserved codes and the outside-line prefixes from vox-api', () => {
    expect(patterns.size, 'every extension field in model.py has one pattern').toBe(1)
    expect(codes).toContain('911')
    expect(codes).toContain('933')
    expect(after.length).toBeGreaterThan(0)
    expect(sitePrefixes.length).toBeGreaterThan(0)
    expect(pattern.test('100000'), 'extensions have at most 5 digits; widen the sweep below if that changes').toBe(false)
  })

  it('none routes as an emergency call under the default list, with any outside-line prefix', () => {
    const configs: RouteConfig[] = [[], ...sitePrefixes.map((p) => [p]), sitePrefixes].map((outsidePrefixes) => ({ emergency: COMMON_EMERGENCY, outsidePrefixes }))
    let checked = 0
    for (let len = 1; len <= 5; len++) {
      for (let i = 0; i < 10 ** len; i++) {
        const n = String(i).padStart(len, '0')
        if (!accepted(n)) continue
        checked++
        for (const config of configs) {
          const r = route(n, BROWSER_DEVICE, config)
          if (r.kind !== 'ordinary' || r.action !== 'voip') expect.fail(`extension ${n} with prefixes ${JSON.stringify(config.outsidePrefixes)}: ${brief(r)}`)
        }
      }
    }
    expect(checked).toBeGreaterThan(80_000)
  })

  it('112 is still one, which is why the default list leaves it out', () => {
    // When this fails, vox-api reserves 112: the default list may take GSM_EMERGENCY_112 (and §11.6's open question is settled).
    expect(['112', '8112'].map(accepted)).toEqual([true, true])
    expect(route('112', BROWSER_DEVICE, WITH_112).action).toBe('voip911')
  })
})

describe('its form', () => {
  it('is a plain synchronous function: no Promise, nothing to wait for', () => {
    expect(route.constructor.name).toBe('Function')
    const r: unknown = route('911', BROWSER_DEVICE, CONFIG)
    expect(r).not.toBeInstanceOf(Promise)
    expect(typeof r === 'object' && r !== null && 'then' in r).toBe(false)
    expect(Object.keys(r as object).sort()).toEqual(['action', 'kind', 'number', 'reason'])
  })

  it('takes whatever a JavaScript caller passes without throwing', () => {
    expect(brief(route(undefined as unknown as string, BROWSER_DEVICE, CONFIG))).toBe('refuse ordinary  empty')
    expect(brief(route('911', { platform: 'watch' } as unknown as DeviceState, CONFIG))).toBe('voip911 emergency 911 not_a_phone')
    expect(brief(route('911', phone({ cellular: 'unknown' as never }), CONFIG))).toBe('voip911 emergency 911 no_cellular')
  })
})

describe('numbers', () => {
  it('reads a decimal digit in any script as its ASCII digit', () => {
    expect(['0', '٣', '۷', '९', '９', '\u{1d7d8}', '\u{1d7e1}', '\u{1d7ff}'].map(asciiDigit)).toEqual(['0', '3', '7', '9', '9', '0', '9', '9'])
    expect(['a', '*', '²', 'Ⅳ'].map(asciiDigit)).toEqual(['a', '*', '²', 'Ⅳ'])
  })

  it('normalizes', () => {
    expect(normalize('+1 (555) 123-4567')).toEqual({ text: '+15551234567', valid: true, core: '15551234567', feature: false })
    expect(normalize('#31#')).toEqual({ text: '#31#', valid: true, core: '#31#', feature: true })
    expect(normalize('')).toEqual({ text: '', valid: false, core: '', feature: false })
  })

  it('takes configured numbers as plain digits only', () => {
    expect(['911', '+1 555', '*1', '#', '', 'x', '1'.repeat(33)].map(digitsOf)).toEqual(['911', '1555', undefined, undefined, undefined, undefined, undefined])
  })
})
