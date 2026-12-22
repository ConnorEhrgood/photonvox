// route(): what a dialed number does (docs/A1-PLAN.md §11.4; ARCHITECTURE §18a part 4, layer 1, and decision 23). Pure and synchronous:
// plain data in, plain data out, no OS call, no Promise, no clock, so nothing can delay it. CRITICAL: 100% lines and branches, a hand table
// (test/route.test.ts) and a generated test (test/route.generated.test.ts) that no input refuses or delays an emergency number.
//
//   handoff  an emergency number on a phone with cellular service: the app opens the phone's own dialer, and the cellular network locates it
//   voip911  an emergency number anywhere else (desktops, browsers, phones without service): over PhotonVox to the locked emergency route
//   voip     an ordinary call, or a feature code
//   refuse   only empty or invalid input that is not an emergency number

import { ADDRESS_TEST_933, EMERGENCY_911, digitsOf, normalize } from './numbers'
import type { Dialed } from './numbers'

export type Platform = 'ios' | 'android' | 'desktop' | 'browser'
export type Cellular = 'in_service' | 'emergency_only' | 'out_of_service' | 'radio_off'
export type Sim = 'absent' | 'locked' | 'ready' | 'network_locked'

/** What the app reads from the OS. A browser or desktop sends what it knows; the SIM is never read by route() (it never blocks a handoff). */
export interface DeviceState {
  platform: Platform
  hasPhoneRadio: boolean
  cellular: Cellular
  airplaneMode: boolean
  sim: Sim
  /** Android's own verdict (TelephonyManager.isEmergencyNumber) on the number as normalized. It adds a number, and it removes one only where the number is exactly an extension in `RouteConfig.extensions` (docs/A1-PLAN.md §11.6); never 911, 933, 988 or an N11 code. */
  osSaysEmergency?: boolean
}

export interface RouteConfig {
  /** Emergency numbers (COMMON_EMERGENCY unless the app has its own list); 911 is always added. */
  emergency: readonly string[]
  /** The site's outside-line prefixes (the compiler's `outside_prefixes`, "8" or "9"): 9911 and 9-911 are 911 where 9 is one. */
  outsidePrefixes: readonly string[]
  /** Test builds only (layer 2): a number Photon owns that route() treats exactly like 911. */
  testNumber?: string
  /**
   * The extensions the app knows from the user's own phone system (the gateway's presence list: extensions seen registered or on a call; not every user), as plain digits (no prefix, no `+`). Only an app that
   * reads the OS's own emergency list (Android's `osSaysEmergency`) has a use for it: where the OS calls a number an emergency number, that
   * number is an ordinary extension, and dialed as one, when it is exactly one of these (docs/A1-PLAN.md §11.6). 911, 933, the test number,
   * the configured `emergency` list, 988 and the N11 service codes are never read from it. Absent or empty: the OS's verdict stands.
   */
  extensions?: ReadonlySet<string>
}

export type Action = 'handoff' | 'voip911' | 'voip' | 'refuse'
export type Kind = 'emergency' | 'test_933' | 'test_number' | 'ordinary'
export type Reason =
  | 'cellular' // handoff: the phone has cellular service, or emergency-only service
  | 'android_airplane' // handoff: Android's dialer turns the radio on for an emergency call
  | 'no_cellular' // voip911: a phone with a radio but no service
  | 'no_phone_radio' // voip911: a phone or tablet without a cellular radio
  | 'not_a_phone' // voip911: desktop or browser
  | 'number' // voip: an ordinary number
  | 'feature_code' // voip: starts with * or # (so *911 is not an emergency number)
  | 'extension' // voip: the OS calls it an emergency number (112, 110...) but it is an extension the app knows (RouteConfig.extensions, §11.6)
  | 'empty' // refuse: nothing was dialed
  | 'invalid' // refuse: not a number the contract can carry

export interface Route {
  action: Action
  kind: Kind
  /**
   * What to dial. handoff: the emergency number as dialed, without an outside-line prefix (the phone's dialer and network know 112 as well as
   * 911). voip911: 911 for every emergency number, because FreeSWITCH's locked emergency route answers 911 and 933 only; 933 for the address
   * test; the test number for the test number. voip: the normalized number. refuse: the normalized input.
   */
  number: string
  reason: Reason
}

/** The device state a browser reports: no radio, so every emergency kind is voip911 (A1). */
export const BROWSER_DEVICE: Readonly<DeviceState> = {
  platform: 'browser',
  hasPhoneRadio: false,
  cellular: 'out_of_service',
  airplaneMode: false,
  sim: 'absent',
}

type Emergency = { readonly kind: Exclude<Kind, 'ordinary'>; readonly number: string }

/** Rule 4 for one number that has no prefix: 911 first, then 933, the test number and the configured list. */
function exact(n: string, config: RouteConfig): Emergency | undefined {
  if (n === EMERGENCY_911) return { kind: 'emergency', number: n }
  if (n === ADDRESS_TEST_933) return { kind: 'test_933', number: n }
  const test = config.testNumber === undefined ? undefined : digitsOf(config.testNumber)
  if (n === test) return { kind: 'test_number', number: n }
  if (config.emergency.some((e) => digitsOf(e) === n)) return { kind: 'emergency', number: n }
  return undefined
}

/** An extension is plain digits: no `+`, no `*` or `#`. */
const PLAIN_DIGITS = /^[0-9]+$/u
/** 988 and the N11 service codes (211 to 911): the OS's verdict on them is never set aside, whatever a directory holds (they cannot be extensions). */
const SERVICE_CODE = /^(?:988|[2-9]11)$/u

/**
 * §11.6: the OS says `d` is an emergency number; it is an ordinary extension only when it is exactly the extension of a person in the
 * user's directory. Exact: the number as normalized, no `+`, no outside-line prefix stripped, no feature code (plain digits only). Never 911 or 933 (those are
 * decided before the OS is asked), and never 988 or an N11 code.
 */
function isDirectoryExtension(d: Dialed, config: RouteConfig): boolean {
  return config.extensions !== undefined && PLAIN_DIGITS.test(d.text) && !SERVICE_CODE.test(d.text) && config.extensions.has(d.text)
}

/**
 * Rules 2–4: which emergency kind the dialed number is, if any. A feature code never is (`*911`). The number is first read whole, so 911 is
 * never shortened; then one outside-line prefix is stripped when the rest is an emergency number. A leading `+` does not hide one (`+911`).
 * Android's verdict adds the number as dialed, unless the number is an extension in the user's directory (`isDirectoryExtension`).
 */
function emergencyOf(d: Dialed, device: DeviceState, config: RouteConfig): Emergency | undefined {
  if (!d.valid) return undefined
  if (!d.feature) {
    const whole = exact(d.core, config)
    if (whole) return whole
    for (const p of config.outsidePrefixes) {
      const prefix = digitsOf(p)
      const rest = prefix !== undefined && d.core.startsWith(prefix) ? exact(d.core.slice(prefix.length), config) : undefined
      if (rest) return rest
    }
  }
  return device.osSaysEmergency === true && !isDirectoryExtension(d, config) ? { kind: 'emergency', number: d.text } : undefined
}

/** Rule 5: a phone with a cellular radio and service (or Android in airplane mode, whose dialer turns the radio on) hands off. */
function emergencyAction(device: DeviceState): { action: 'handoff' | 'voip911'; reason: Reason } {
  if (device.platform !== 'ios' && device.platform !== 'android') return { action: 'voip911', reason: 'not_a_phone' }
  if (!device.hasPhoneRadio) return { action: 'voip911', reason: 'no_phone_radio' }
  if (device.cellular === 'in_service' || device.cellular === 'emergency_only') return { action: 'handoff', reason: 'cellular' }
  if (device.platform === 'android' && device.airplaneMode) return { action: 'handoff', reason: 'android_airplane' }
  return { action: 'voip911', reason: 'no_cellular' }
}

/** What dialing `dialed` does on `device` (docs/A1-PLAN.md §11.4). Never `refuse` and never `voip` for an emergency, 933 or test number. */
export function route(dialed: string, device: DeviceState, config: RouteConfig): Route {
  const d = normalize(dialed)
  const em = emergencyOf(d, device, config)
  if (em) {
    const { action, reason } = emergencyAction(device)
    const number = action === 'handoff' || em.kind !== 'emergency' ? em.number : EMERGENCY_911
    return { action, kind: em.kind, number, reason }
  }
  if (d.text === '') return { action: 'refuse', kind: 'ordinary', number: '', reason: 'empty' }
  if (!d.valid) return { action: 'refuse', kind: 'ordinary', number: d.text, reason: 'invalid' }
  const reason = d.feature ? 'feature_code' : device.osSaysEmergency === true && isDirectoryExtension(d, config) ? 'extension' : 'number'
  return { action: 'voip', kind: 'ordinary', number: d.text, reason }
}
