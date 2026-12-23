import type { CarrierStatus, E911Location, HeldNumber, NumberSearch } from '../api/types'

// Fixtures for the Telnyx pages; the shapes are the ones api/app/carrier answers (docs/TELNYX.md).

export const TELNYX_CONNECTED: CarrierStatus = {
  provider: 'telnyx', connected: true, gateway_key: 'telnyx', connection_id: '3119451161250235727', connection_name: 'photonvox-live-a',
  profile_id: '3119451117939852620', profile_name: 'photonvox-live-a', engine: { address: '192.234.34.66', port: 5080 },
  balance: { balance: '52.34', available_credit: '52.34', currency: 'USD' }, low_balance_cents: 1500, checked_at: '2026-12-21T15:00:00+00:00', last_error: '',
  numbers: { active: 1, ordering: 0, e911_registered: 0 }, instances: [{ name: 'live-a', gateway_present: true }],
}
export const TELNYX_NOT_CONNECTED: CarrierStatus = {
  provider: 'telnyx', connected: false, gateway_key: 'telnyx', connection_id: null, connection_name: null, profile_id: null, profile_name: null,
  engine: null, balance: null, low_balance_cents: 1500, checked_at: null, last_error: '', numbers: { active: 0, ordering: 0, e911_registered: 0 }, instances: [],
}
export const TELNYX_REFUSED: CarrierStatus = { ...TELNYX_CONNECTED, last_error: 'Telnyx refused PhotonVox’s key. Photon has been told.' }

export const SEARCH_RESULTS: NumberSearch = {
  results: [
    { number: '+17245550123', type: 'local', city: 'Washington', state: 'PA', monthly_cents: 100, upfront_cents: 100, currency: 'USD', e911_capable: null },
    { number: '+17245550124', type: 'local', city: 'Canonsburg', state: 'PA', monthly_cents: 100, upfront_cents: 100, currency: 'USD', e911_capable: true },
  ],
  searched_at: '2026-12-21T15:00:00+00:00',
}

const ADDRESS = '57 East Chestnut Street, Washington, PA 15301'
const base = { tenant_id: 't1', organization: 'Cedar Works', carrier: 'telnyx', note: '', state: 'active' as const, state_detail: '', provider: 'telnyx' as const,
  monthly_cents: 100, upfront_cents: 100, ordered_at: '2026-12-21T14:00:00+00:00' }
const e911 = (status: 'none' | 'provisioning' | 'registered' | 'failed' | 'stale', detail = '') =>
  ({ status, detail, location_id: status === 'none' ? null : 'loc1', address_line: status === 'none' ? null : ADDRESS, at: status === 'registered' ? '2026-12-21T14:30:00+00:00' : null })

export const HELD_HTC: HeldNumber = { number: '+17245550100', tenant_id: 't1', organization: 'Cedar Works', carrier: 'htc', note: '', state: 'active', state_detail: '',
  provider: null, monthly_cents: null, upfront_cents: null, ordered_at: null, e911: null }
export const HELD_TELNYX_NONE: HeldNumber = { ...base, number: '+17243504845', e911: e911('none') }
export const HELD_TELNYX_PROVISIONING: HeldNumber = { ...base, number: '+17245550201', e911: e911('provisioning') }
export const HELD_TELNYX_REGISTERED: HeldNumber = { ...base, number: '+17245550202', e911: e911('registered') }
export const HELD_TELNYX_STALE: HeldNumber = { ...base, number: '+17245550203', e911: e911('stale') }
export const HELD_TELNYX_FAILED: HeldNumber = { ...base, number: '+17245550204', e911: e911('failed', 'Telnyx could not check this address for 911 by itself. It must be validated by hand: ask Telnyx support.') }
export const HELD_TELNYX_ORDERING: HeldNumber = { ...base, number: '+17245550205', tenant_id: null, organization: null, state: 'ordering', e911: e911('none') }
export const HELD_TELNYX_ORDER_FAILED: HeldNumber = { ...base, number: '+17245550206', tenant_id: null, organization: null, state: 'failed', state_detail: 'Telnyx could not complete the order.', e911: e911('none') }
/** In Photon's stock: nobody can register 911 on it yet. */
export const HELD_TELNYX_STOCK: HeldNumber = { ...base, number: '+17245550207', tenant_id: null, organization: null, e911: e911('none') }

export const LOCATIONS: E911Location[] = [
  { id: 'loc1', site_name: 'Photon office', key: 'main', address_line: ADDRESS },
  { id: 'loc2', site_name: 'Warehouse', key: 'dock', address_line: '10 Dock Road, Canonsburg, PA 15317' },
]
