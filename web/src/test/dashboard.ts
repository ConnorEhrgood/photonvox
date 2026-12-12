// The Dashboard's answers for the web tests: a busy day (BUSY) and the monitoring pane's pieces (STEP5-PLAN §3.12), shaped as
// api/app/routes/dashboard.py and app/monitor/pane.py give them (api/tests/api/test_monitor_pane_api.py holds the API to them).
import type { PhoneRow, PhonesCard, SiteStatus, Trouble } from '../api/monitor'
import type { Dashboard, HourMix } from '../api/types'

export const hours = (at: Record<number, Partial<HourMix>> = {}): HourMix[] =>
  Array.from({ length: 24 }, (_, h) => ({ inbound: 0, outbound: 0, internal: 0, ...at[h] }))
export const SITES = [{ id: 's1', slug: 'demo-hq', name: 'Headquarters' }, { id: 's2', slug: 'demo-warehouse', name: 'Distribution Center' }]

export const offline = (o: Partial<PhoneRow> = {}): PhoneRow => ({
  id: 'e110', extension: '110', name: 'Conference room', kind: 'user', site: 's1', since: '2026-11-12T18:02:00Z', verdict: 'offline',
  tone: 'error', whose: 'phone', words: 'Not connected: the phone, its network cable or its power.', folded: false, ...o })
export const site = (o: Partial<SiteStatus> = {}): SiteStatus => ({
  id: 's1', name: 'Headquarters', state: 'ok', outage: false, online: 14, offline: 0, unknown: 0, total: 14, since: null,
  words: '14 of 14 phones online', summary: 'ok', short: '14 of 14 phones online', ...o })
export const card = (o: Partial<PhonesCard> = {}): PhonesCard => ({
  state: 'ok', words: null, since: null, as_of: '2026-11-12T20:29:50Z', stale: false, online: 21, total: 22, unknown: 0,
  offline: [offline()], no_phone: 0, app_only: 0, not_monitored: 0, devices: 21, apps: 0, checking: null, unverified: 0, unverified_words: null,
  sites: [site({ state: 'some_offline', online: 13, offline: 1, words: '13 of 14 phones online', summary: 'attention', short: '13 of 14 phones online' }),
    site({ id: 's2', name: 'Distribution Center', online: 8, total: 8, words: '8 of 8 phones online', short: '8 of 8 phones online' })], ...o })
export const trouble = (o: Partial<Trouble> = {}): Trouble => ({
  id: 'p1', kind: 'phone_offline', severity: 'warning', whose: 'phone', words: 'Conference room (110) is offline: the phone, its cable or its power.',
  since: '2026-11-12T18:02:00Z', site: 's1', site_name: 'Headquarters', cleared_at: null, meanwhile: 'Meanwhile, calls to this phone go to voicemail.',
  acknowledged: null, ...o })
export const SOURCES: Dashboard['sources'] = { engine: { state: 'ok', since: null, as_of: '2026-11-12T20:29:50Z' }, gdms: { state: 'not_connected', as_of: null } }

export const BUSY: Dashboard = {
  published: true, as_of: '2026-11-12T20:30:00Z', timezone: 'America/New_York', site: null, sites: SITES, unavailable: [],
  phone_system: { status: 'ready', version: 4 },
  now: { count: 3, lines: 2, calls: [
    { kind: 'inbound', who: [{ extension: '100', name: 'Reception' }], other: '…0188', number: '+14125550100', state: 'talking', seconds: 95, site: 's1' },
    { kind: 'outbound', who: [{ extension: '103', name: 'Jordan Lee' }], other: '…0190', number: null, state: 'talking', seconds: 20, site: 's1' },
    { kind: 'internal', who: [{ extension: '200', name: 'Shipping desk' }, { extension: '101', name: 'Sam Ortiz' }], other: 'Sam Ortiz', number: null, state: 'ringing', seconds: 3, site: 's2' }] },
  phones: card(), problems: [trouble()], sources: SOURCES,
  trunk: { state: 'ok', words: 'Calls in and out are working.', gateways: 1, last_in: '2026-11-12T20:28:00Z', last_out: '2026-11-12T20:29:00Z' },
  today: { calls: 142, minutes: 388, answered: 128, missed: 9, to_voicemail: 5, inbound: 80, outbound: 41, internal: 21, peak_lines: 7,
           by_hour: hours({ 9: { inbound: 12, outbound: 5, internal: 2 }, 10: { inbound: 18, outbound: 7, internal: 3 }, 14: { inbound: 15, outbound: 6 } }) },
  typical: { days: 4, weekday: 'Thursday', by_hour: Array.from({ length: 24 }, (_, h) => (h >= 8 && h < 17 ? 14 : 0)), calls_so_far: 120, minutes_so_far: 380, missed_so_far: 8 },
  busiest: { grid: Array.from({ length: 7 }, (_, d) => Array.from({ length: 24 }, (_, h) => (d < 5 && h >= 8 && h < 17 ? (h === 10 ? 21 : 9) : 0))),
             top: { weekday: 1, hour: 10, calls: 21 } },
  week: { inbound: 520, outbound: 260, internal: 140 },
  emergency: [],
  voicemail: { new: 4, boxes: [{ box: '100', extension: '100', name: 'Reception', new: 3, oldest_new: '2026-11-12T14:00:00Z' }, { box: '9901', extension: null, name: 'Company mailbox', new: 1, oldest_new: null }] },
  numbers: [{ number: '+14125550100', site: 'Headquarters', rings: 'the main menu', closed: 'voicemail (Company mailbox)', calls_today: 61, last_call: '2026-11-12T20:28:00Z' }],
}
