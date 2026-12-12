// The all-customers level and Platform's answers for the web tests (STEP5-PLAN §3.12, WP9), shaped as api/app/monitor/customers.py and
// api/app/routes/platform.py give them (api/tests/api/test_monitor_customers_api.py holds the API to them).
import type { CustomerLine, CustomerLines, CustomerProblem, InstanceGateway, PlatformInstance, PlatformMonitor, StaffProblem } from '../api/monitor'

export const custProblem = (o: Partial<CustomerProblem> = {}): CustomerProblem => ({
  id: 'p1', kind: 'site_offline', severity: 'error', whose: 'site', since: '2026-11-12T20:20:00Z', site_name: 'Main office', cleared_at: null,
  words: "Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power.", ...o })

export const customer = (o: Partial<CustomerLine> = {}): CustomerLine => ({
  id: 't1', name: 'Cedar Works', slug: 'cedar-works', status: 'active', demo: false,
  access: { role: 'admin', source: 'partner', scope: { all: true } }, state: 'ok', summary: '5 of 5 phones online', view: 'ok',
  phone_system: { status: 'ready', version: 3 }, phones: { online: 5, offline: 0, unknown: 0, total: 5, no_phone: 0 }, calling: 'ok',
  problems: [], open: 0, sites: [{ id: 's1', name: 'Main office', state: 'ok', summary: '3 of 3 phones online' }],
  last_change: { at: '2026-11-12T20:00:00Z', words: 'Main office: All phones online' }, ...o })

export const lines = (customers: CustomerLine[], o: Partial<CustomerLines['totals']> = {}): CustomerLines => ({
  as_of: '2026-11-12T20:30:00Z', customers,
  totals: { organizations: customers.filter((c) => !c.demo).length, phone_systems: customers.length, down: 0, attention: 0, problems: 0,
            online: 5, total: 5, demo: customers.filter((c) => c.demo).length, state: 'ok', summary: '5 of 5 phones online across 1 organization', ...o } })

/** Birch Co with its main office down (one problem and another), Cedar Works working, the partner's demo organization. */
export const OUTAGE = customer({
  id: 't2', name: 'Birch Co', state: 'down', summary: '2 of 5 phones online · Main office lost its connection',
  phones: { online: 2, offline: 3, unknown: 0, total: 5, no_phone: 1 },
  problems: [custProblem(), custProblem({ id: 'p2', kind: 'phone_offline', severity: 'warning', words: 'Cy Annex (200) is offline.' })], open: 2,
  last_change: { at: '2026-11-12T20:20:00Z', words: 'Main office: Lost its connection' } })
export const DEMO = customer({ id: 't3', name: 'Demo Church', slug: 'demo-church', demo: true })
export const TECH_LINES = lines([OUTAGE, customer(), DEMO], { organizations: 2, demo: 1, down: 1, problems: 2, online: 7, total: 10, state: 'down',
  summary: '1 of 2 phone systems need attention · 7 of 10 phones online across 2 organizations' })

export const gateway = (o: Partial<InstanceGateway> = {}): InstanceGateway => ({
  key: 'htc', gateway: '0b5e8c1a-0000-4000-8000-0000000000a1', profile: 'external', state: 'NOREG', status: 'UP', down: false,
  since: '2026-11-01T12:00:00Z', stock: 12, ...o })

export const staffProblem = (o: Partial<StaffProblem> = {}): StaffProblem => ({
  id: 'sp1', kind: 'upstream_down', severity: 'error', whose: 'carrier', words: 'The carrier gateway htc is down.', since: '2026-11-12T20:10:00Z',
  cleared_at: null, told_at: '2026-11-12T20:10:30Z', ...o })

export const instance = (o: Partial<PlatformInstance> = {}): PlatformInstance => ({
  id: 'i1', name: 'live-a', region: 'us-east', role: 'active', hostname: 'fusionpbx', agent_kind: 'http', simulated: false,
  versions: { agent: '0.3.0', freeswitch: '1.10.12' }, maintenance_until: null,
  health: { state: 'ok', since: '2026-11-10T08:00:00Z', collected_at: '2026-11-12T20:29:45Z', lag_s: 15, agent_ok: true, error: null,
            agent_version: '0.3.0', operations: ['status', 'live', 'check'], freeswitch: 'FreeSWITCH Version 1.10.12-release', uptime_s: 1_040_000,
            registrations: 42, calls: 3, profiles: [{ name: 'internal', state: 'RUNNING' }, { name: 'htc', state: 'RUNNING' }] },
  monitor: { pinging_profiles: ['internal'], trunk_profiles: { htc: 'htc' }, app_profiles: ['apps'], required_profiles: ['internal'], live_every_s: 15,
             own_login: true },
  gateways: [gateway()], phone_systems: { total: 2, published: 2 }, problems: [], ...o })

export const MONITOR: PlatformMonitor = {
  monitor: { state: 'running', last_cycle_at: '2026-11-12T20:29:50Z', last_usage_at: '2026-11-12T20:27:00Z', host: 'monitor-7f3c', lag_s: 10,
             stale_after_s: 300 },
  alerts: { mode: 'staff', ops_email: true },
  failed_mails: [],
  stock: { total: 13, by_carrier: { htc: 12, other: 1 } },
  fraud_breaker: { state: 'not_built', words: 'Planned for Step 2: a daily spend limit per organization that stops outside calls (never 911).' },
}
