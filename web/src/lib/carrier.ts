import { ApiError } from '../api/client'
import type { E911Status } from '../api/types'

// The words for Telnyx numbers and 911 registration (docs/TELNYX.md). The API writes a plain sentence for most refusals; where this page
// says it better (it knows what the person was doing), the code decides.

export const money = (cents: number): string => `$${(cents / 100).toFixed(2)}`
/** Telnyx's money arrives as text ("12.34"); cents for comparing. */
export const toCents = (s: string | null | undefined): number | null => {
  const n = s ? Number.parseFloat(s) : NaN
  return Number.isFinite(n) ? Math.round(n * 100) : null
}
/** The balance below which the Upstreams page warns (a number order or a month of calls could run it out). */
export const LOW_BALANCE_CENTS = 2000

export const NOT_CONNECTED = 'Telnyx is not connected. An operator sets the key with manage carrier-set telnyx.'
const STREET_PREFIX = 'Telnyx can not use this address for 911: '

type Tone = 'ok' | 'info' | 'warning' | 'error'
export const E911_BADGE: Record<E911Status, { tone: Tone; label: string; detail: (address: string | null, why: string) => string }> = {
  none: { tone: 'info', label: '911 not set up', detail: () => 'Register a 911 address before this number can be a site’s emergency number.' },
  provisioning: { tone: 'warning', label: '911 in progress', detail: () => 'Telnyx is setting this up. Check again in a few minutes.' },
  registered: { tone: 'ok', label: '911 ready', detail: (a) => `Registered at ${a ?? 'the site’s 911 address'}.` },
  stale: { tone: 'warning', label: '911 address changed', detail: () => 'The site’s 911 address changed after this number was registered. Register it again.' },
  failed: { tone: 'error', label: '911 failed', detail: (_a, why) => why },
}

/** "+17245550123" → "+1 724 555 0123". */
export const spaced = (n: string): string => (/^\+1\d{10}$/.test(n) ? `+1 ${n.slice(2, 5)} ${n.slice(5, 8)} ${n.slice(8)}` : n)

const code = (e: unknown): string | null => (e instanceof ApiError && typeof e.data?.code === 'string' ? e.data.code : null)

/** A refused request as one sentence for staff. */
export function carrierError(e: unknown): string {
  const c = code(e)
  const detail = e instanceof Error ? e.message : String(e)
  switch (c) {
    case 'carrier_not_connected': return NOT_CONNECTED
    case 'not_available': return 'That number was just taken. Search again.'
    case 'held_failed': return 'The last order failed: give it back, then order again.'
    case 'already_on_account': return 'Telnyx already has this number on Photon’s account.'
    case 'held_elsewhere': return 'Photon already holds this number with another carrier.'
    case 'carrier_unreachable': return 'Telnyx is not answering right now. Try again in a minute.'
    case 'carrier_refused': return 'Telnyx refused PhotonVox’s key. Photon has been told.'
    case 'demo_never_registered': return 'Demo organizations never register real 911 addresses.'
    case 'e911_registered': return 'Remove its 911 registration first.'
    case 'demo_never_ordered': return 'A demo organization never gets a real number.'
    case 'on_other_connection': return 'That number is in use on another Telnyx connection. Move it in Telnyx first if it should be used here.'
    case 'in_use': return 'Its phone system still uses this number: take it out there first.'
    case 'address_invalid': {
      const s = (e as ApiError).data?.suggested as { street?: string; unit?: string; city?: string; state?: string; zip?: string } | null | undefined
      const why = detail.startsWith(STREET_PREFIX) ? detail.slice(STREET_PREFIX.length) : detail
      const hint = s ? ` Telnyx suggests: ${[s.street, s.unit, s.city, [s.state, s.zip].filter(Boolean).join(' ')].filter(Boolean).join(', ')}.` : ''
      return `${STREET_PREFIX}${why.replace(/\.$/, '')}. Correct the site’s 911 address in PhotonVox, then register again.${hint}`
    }
    default: return detail
  }
}

/** What an order's 409 price_changed carries: the new price. */
export function newPrice(e: unknown): { monthly: number; upfront: number } | null {
  if (code(e) !== 'price_changed') return null
  const d = (e as ApiError).data!
  return typeof d.monthly_cents === 'number' && typeof d.upfront_cents === 'number' ? { monthly: d.monthly_cents, upfront: d.upfront_cents } : null
}

/** An order's 409 already_on_account: the number is on Photon's Telnyx account already, so ordering it would be a mistake; using it costs nothing. */
export const onAccount = (e: unknown): boolean => code(e) === 'already_on_account'

/** What to tell staff about an order that came back neither in service nor processing (`failed`, `releasing`). */
export const ORDER_NOT_DONE = 'The order did not finish. Give the number back from the list, then order again.'
