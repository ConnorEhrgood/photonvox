// The all-customers level and Platform's fixtures for scripts/screenshots.mjs (docs/STEP5-PLAN.md §3.12, WP9), shaped as
// api/app/monitor/customers.py and api/app/routes/platform.py answer: GET /monitor/customers (a partner's technician with four customers,
// one site down, one whose outside calls fail, one whose phones can't be seen right now, and the partner's demo organization; the default
// technician's three of them), the same with ?all=true for Photon staff
// (the engine and its carrier gateways' own state), GET /platform/instances (two engines: the live one with an upstream down, and the
// simulated one for the demo) and GET /platform/monitor (the monitor running, the shadow week, one alert email that failed). Times are
// minutes before now.
export function customerFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const problem = (o) => ({ id: 'p1', kind: 'site_offline', severity: 'error', whose: 'site', since: ago(12), site_name: 'Main office', cleared_at: null,
    words: 'Main office lost its connection: all 4 phones went offline together. Usually the site\'s internet or power.', ...o })
  const tech = { role: 'admin', source: 'partner', scope: { all: true } }
  const line = (o) => ({ id: 't1', name: 'Cedar Works', slug: 'cedar-works', status: 'active', demo: false, access: tech, state: 'ok',
    summary: '7 of 7 phones online', view: 'ok', phone_system: { status: 'ready', version: 4 }, phones: { online: 7, offline: 0, unknown: 0, total: 7, no_phone: 0 },
    calling: 'ok', problems: [], open: 0, sites: [], last_change: { at: ago(180), words: 'Annex: All phones online' }, ...o })
  const CUSTOMERS = [
    line({ id: 't2', name: 'Birch Co', slug: 'birch-co', status: 'suspended', state: 'down', summary: '3 of 7 phones online · Main office lost its connection',
      phones: { online: 3, offline: 4, unknown: 0, total: 7, no_phone: 2 }, calling: 'ok', open: 2,
      problems: [problem(), problem({ id: 'p2', kind: 'phone_offline', severity: 'warning', site_name: 'Annex', since: ago(95),
        words: 'Front desk (210) is offline: the phone, its cable or its power.' })],
      last_change: { at: ago(12), words: 'Main office: Lost its connection' } }),
    line({ id: 't3', name: 'Elm Street Dental', slug: 'elm-street-dental', state: 'down', calling: 'down', open: 1,     // trunk_trouble: down (pane.DOWN_KINDS)
      summary: '5 of 5 phones online · outside calls are not getting through',
      phones: { online: 5, offline: 0, unknown: 0, total: 5, no_phone: 0 },
      problems: [problem({ id: 'p3', kind: 'trunk_trouble', whose: 'carrier', site_name: null, since: ago(6),
        words: 'Outside calls are not getting through: the last 3 outside calls failed at the carrier.' })],
      last_change: { at: ago(40), words: 'Pat Hygienist (104): Working' } }),
    line({ id: 't4', name: 'Fir Street Church', slug: 'fir-street-church', state: 'unknown', view: 'blind', calling: 'unknown',
      summary: 'Phone system up to date (version 2) · we can\'t see the phones right now',
      phones: { online: null, offline: null, unknown: null, total: 9, no_phone: 1 }, last_change: { at: ago(4), words: 'Sanctuary: Being checked' } }),
    line({ sites: [] }),
    line({ id: 't5', name: 'Demo Church', slug: 'demo-church', demo: true, summary: '22 of 22 phones online', phones: { online: 22, offline: 0, unknown: 0, total: 22, no_phone: 0 },
      last_change: { at: ago(600), words: 'Headquarters: All phones online' } }),
  ]
  // The totals as customers.answer and pane.across make them from these lines (the demo left out), so a shot's totals agree with its list:
  // down 2, attention 0, "2 of 4 phone systems need attention · 15 of 19 phones online across 4 organizations". Only the fixtures' cases.
  const RANK = { down: 0, attention: 1, ok: 2, unknown: 3 }
  const totalsOf = (lines) => {
    const counted = lines.filter((c) => !c.demo)
    const systems = counted.filter((c) => c.phone_system)
    const known = counted.filter((c) => c.phones && c.phones.online !== null)
    const sum = (rows, f) => rows.reduce((n, c) => n + f(c), 0)
    const [down, attention] = ['down', 'attention'].map((st) => counted.filter((c) => c.state === st).length)
    const [online, total] = ['online', 'total'].map((k) => sum(known, (c) => c.phones[k]))
    return { organizations: counted.length, phone_systems: systems.length, down, attention, problems: sum(counted, (c) => c.open), online, total,
      demo: lines.length - counted.length, state: systems.reduce((w, c) => (RANK[c.state] < RANK[w] ? c.state : w), 'unknown'),
      summary: [down + attention ? `${down + attention} of ${systems.length} phone systems need attention` : null,
        `${online} of ${total} phones online across ${counted.length} organization${counted.length === 1 ? '' : 's'}`].filter(Boolean).join(' · ') }
  }
  const linesOf = (customers) => ({ as_of: ago(0), customers, totals: totalsOf(customers) })
  const LINES = linesOf(CUSTOMERS)
  // the default technician of scripts/screenshots.mjs (customers-tech) has three of them: Cedar Works, Birch Co and Elm Street Dental
  const TECH_LINES = linesOf(CUSTOMERS.filter((c) => ['t1', 't2', 't3'].includes(c.id)))
  const engine = (name, state, lag_s = 12) => ({ id: name === 'demo-sim' ? 'i2' : 'i1', name, state, lag_s })
  const STAFF = { ...LINES, customers: CUSTOMERS.map((c) => ({ ...c, access: null,
    instance: c.demo ? engine('demo-sim', 'ok') : engine('live-a', 'ok'),
    carrier: c.id === 't3' ? { state: 'down', since: ago(6) } : c.id === 't1' ? { state: 'some_down', since: ago(30) } : { state: 'up', since: null } })) }

  const health = (o) => ({ state: 'ok', since: ago(60 * 24 * 9), collected_at: ago(0.2), lag_s: 12, agent_ok: true, error: null, agent_version: '0.4.0',
    operations: ['status', 'live', 'check', 'cache/delete'], freeswitch: 'FreeSWITCH Version 1.10.12-release', uptime_s: 812_000, registrations: 41,
    calls: 3, profiles: [{ name: 'internal', state: 'RUNNING' }, { name: 'external', state: 'RUNNING' }, { name: 'htc', state: 'RUNNING' }], ...o })
  const monitor = (o) => ({ pinging_profiles: ['internal'], trunk_profiles: { htc: 'htc' }, app_profiles: ['apps'], required_profiles: ['internal'],
    live_every_s: 15, own_login: true, ...o })
  const INSTANCES = [
    { id: 'i2', name: 'demo-sim', region: 'us-east', role: 'active', hostname: 'vox-stage', agent_kind: 'http', simulated: true, versions: {},
      maintenance_until: null, health: health({ registrations: 22, calls: 0, uptime_s: 86_400 * 2 + 3600 * 5, profiles: [{ name: 'internal', state: 'RUNNING' }] }),
      monitor: monitor({ pinging_profiles: [], trunk_profiles: {}, own_login: false }),
      gateways: [{ key: 'htc', gateway: '7d3c1e52-5a0b-5f0e-9a61-2f2d8e9b4c10', profile: 'external', state: 'NOREG', status: 'UP', down: false, since: ago(3000), stock: 14 }],
      phone_systems: { total: 1, published: 1 }, problems: [] },
    { id: 'i1', name: 'live-a', region: 'us-east', role: 'active', hostname: 'fusionpbx', agent_kind: 'http', simulated: false, versions: {},
      maintenance_until: ago(-90), health: health(), monitor: monitor(),
      gateways: [{ key: 'htc', gateway: '0b5e8c1a-1f4e-4d8b-9b0e-5c2a7d1e3f90', profile: 'htc', state: 'FAIL_WAIT', status: 'DOWN', down: true, since: ago(6), stock: 14 },
        { key: 'htc2', gateway: '4a9f2c71-0d3e-4b6a-8c5f-1e7b9d2a6c34', profile: 'external', state: 'REGED', status: 'UP', down: false, since: ago(4000), stock: 0 }],
      phone_systems: { total: 4, published: 4 },
      problems: [{ id: 'sp1', kind: 'upstream_down', severity: 'error', whose: 'carrier', since: ago(6), cleared_at: null, told_at: ago(6),
        words: 'The carrier gateway htc is down (FAIL_WAIT). Calls fail over to htc2.' }] },
  ]
  const MONITOR = {
    monitor: { state: 'running', last_cycle_at: ago(0.2), last_usage_at: ago(3), host: 'monitor-7f3c', lag_s: 12, stale_after_s: 300 },
    alerts: { mode: 'staff', ops_email: true },
    failed_mails: [{ id: 'f1', created_at: ago(140), audience: 'partner', event: 'start', organization: 'Birch Co', to: 'it@birchco.example',
      subject: 'PhotonVox: Birch Co: a site\'s phones are offline', reason: 'Failed 5 times: ConnectError', tries: 5, exempt: false }],
    stock: { total: 14, by_carrier: { htc: 14 } },
    fraud_breaker: { state: 'not_built', words: 'Planned for Step 2: a daily spend limit per organization that stops outside calls (never 911).' },
  }
  return {
    customers: { '/monitor/customers': [200, LINES] },
    tech: { '/monitor/customers': [200, TECH_LINES] },
    staff: { '/monitor/customers?all=true': [200, STAFF], '/platform/instances': [200, INSTANCES], '/platform/monitor': [200, MONITOR],
             '/platform/organizations': [200, CUSTOMERS.map((c) => ({ id: c.id, name: c.name, status: c.status, plan_key: 'standard', home_region: 'us-east',
               partner_id: 'pa', products: c.id === 't1' ? ['console', 'vox'] : ['vox'] }))] },
    // /me's order (Cedar Works first, so the shell opens on an active customer); the list follows the lines' order
    tenants: [...CUSTOMERS].sort((a, b) => a.id.localeCompare(b.id)).map((c) => ({ id: c.id, name: c.name, slug: c.slug, status: c.status })),
  }
}
