// What a person dialed, read the way route() needs it (docs/A1-PLAN.md §11.4 rules 1–3; ARCHITECTURE §18a part 4, layer 1). Pure and
// synchronous. CRITICAL: 100% lines and branches.
//
// Normalizing is deliberately forgiving, because no form of an emergency number may be refused: a leading `tel:` is dropped, and so is every
// space (any Unicode whitespace), every invisible format character (zero-width space, direction marks and isolates, the soft hyphen), every
// dash (the hyphen, the non-breaking hyphen, en and em dashes, the minus sign) and each of `().` (and their full-width forms). A decimal
// digit in any script (full-width, Arabic-Indic…) counts as its ASCII digit. What is left must be the contract's dialed form,
// `^\+?[0-9*#]{1,32}$`, or the input is invalid.

/** 911 is always an emergency number, whatever the configuration says (rule 4). */
export const EMERGENCY_911 = '911'
/** The address read-back test (ARCHITECTURE decision 23): it follows 911's path, without a Kari's Law notification. */
export const ADDRESS_TEST_933 = '933'
/**
 * The list an app passes as `RouteConfig.emergency` unless it has its own: 911 only (which route() adds anyway). ARCHITECTURE §18a part 4
 * asks for "911 always, 112 and the other common ones", but 112 is left out on purpose (docs/A1-PLAN.md §11.6): 112, 8112 and 9112 are
 * valid extensions today (vox-api's validate.py reserves only the N11 codes, 933 and 988, and those after 8 or 9), a desk phone rings that
 * extension, and route() would make the same digits a 911 call. test/route.test.ts fails the day an extension vox-api accepts would route as
 * an emergency call under this list. A phone that reads the OS's own list still hands 112 to the dialer, except where 112 is the extension of
 * an extension the app knows from the phone system's presence list (`RouteConfig.extensions`, §11.6).
 */
export const COMMON_EMERGENCY: readonly string[] = ['911']
/**
 * The GSM emergency number (US carriers route it to 911). It is not in COMMON_EMERGENCY: an app that put it in `RouteConfig.emergency`
 * would make every extension 112 a 911 call, and `RouteConfig.extensions` does not apply to the configured list (§11.6).
 */
export const GSM_EMERGENCY_112 = '112'

/** The contract's form of a dialed number (contract/calling/v1 `to`). */
export const DIALED_FORM = /^\+?[0-9*#]{1,32}$/u

/** Formatting, dropped: whitespace, format characters (Cf), dashes (Pd) and the minus sign, and `().` with their full-width forms. */
const DROPPED = /^[\s\p{Cf}\p{Pd}\u2212().\uFF08\uFF09\uFF0E]$/u
/** A tel: URI's scheme, as a pasted or linked number carries it. */
const TEL = /^\s*tel:/iu
const DECIMAL = /^\p{Nd}$/u

export interface Dialed {
  /** The number as it would be sent: digits, `*`, `#` and a leading `+`. Empty when nothing was left. */
  readonly text: string
  /** `text` is the contract's dialed form. */
  readonly valid: boolean
  /** `text` without its leading `+`. */
  readonly core: string
  /** A feature code: `core` starts with `*` or `#` (rule 2), so `*911` is not an emergency number. */
  readonly feature: boolean
}

/**
 * The ASCII digit for a decimal digit in any script. Unicode encodes every decimal digit (Nd) in runs of ten, 0 to 9 in order (a stability
 * policy), and adjacent runs are whole, so a digit's value is the number of Nd code points right before it, modulo 10.
 */
export function asciiDigit(ch: string): string {
  if (!DECIMAL.test(ch)) return ch
  const cp = ch.codePointAt(0) as number
  let before = 0
  while (DECIMAL.test(String.fromCodePoint(cp - before - 1))) before++
  return String(before % 10)
}

/** Rule 1: drop the formatting, keep digits, `*`, `#` and a leading `+`. Anything else makes the input invalid, not shorter. */
export function normalize(dialed: string): Dialed {
  let text = ''
  for (const ch of typeof dialed === 'string' ? dialed.replace(TEL, '') : '') {
    if (!DROPPED.test(ch)) text += asciiDigit(ch)
  }
  const core = text.startsWith('+') ? text.slice(1) : text
  return { text, valid: DIALED_FORM.test(text), core, feature: core.startsWith('*') || core.startsWith('#') }
}

/** A configured number or prefix as plain ASCII digits, or undefined when it is not one (ignored, never an error). */
export function digitsOf(configured: string): string | undefined {
  const d = normalize(configured)
  return d.valid && /^[0-9]+$/u.test(d.core) ? d.core : undefined
}
