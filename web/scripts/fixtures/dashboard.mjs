// The Dashboard and the monitoring pane's fixtures for scripts/screenshots.mjs (docs/STEP5-PLAN.md §3.12, WP6), kept out of that shared
// script (§3.12: edits to shared files stay to a few lines). Shaped as api/app/monitor/pane.py and api/app/routes/dashboard.py answer: a
// normal day with one phone offline (dashboard), the main office's connection lost (dashboard-site-outage), FreeSWITCH restarted and phones
// reconnecting (dashboard-restart), Photon's engine reporting itself broken (dashboard-engine-down), PhotonVox unable to reach the engine
// (dashboard-blind), and the annex's site home (GET /tenants/t1/dashboard/phones?site=cw-annex). Times are minutes before now. WP7: each
// problem carries the actions the server offers (acknowledge, withdraw, snooze), and dashboard-acknowledged shows an acknowledged outage at a
// snoozed site beside outside calls failing that Photon was told of.

/** `sites`: the screenshot script's sites ({id, slug, name}). */
export function dashboardFixtures(sites) {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const mix = (at = {}) => Array.from({ length: 24 }, (_, h) => ({ inbound: 0, outbound: 0, internal: 0, ...at[h] }))
  const DESK_WORDS = 'Not connected: the phone, its network cable or its power.'
  const OUTAGE = 'Main office lost its connection: all 4 phones went offline together. Usually the site\'s internet or power.'
  const ENGINE_WORDS = "Photon's phone engine isn't working right. Photon is on it."
  const RESTART_WORDS = 'The phone engine restarted; phones are reconnecting.'
  const phoneSite = (o) => ({ id: 's1', name: 'Main office', state: 'ok', outage: false, online: 4, offline: 0, unknown: 0, total: 4, since: null,
    words: '4 of 4 phones online', summary: 'ok', short: '4 of 4 phones online', ...o })
  const ANNEX = phoneSite({ id: 's2', name: 'Annex', online: 2, total: 2, words: '2 of 2 phones online', short: '2 of 2 phones online' })
  const down = (ext, name, o) => ({ id: `e${ext}`, extension: ext, name, kind: 'user', site: 's1', since: ago(40), verdict: 'offline', tone: 'error',
    whose: 'phone', words: DESK_WORDS, folded: false, ...o })
  const phonesCard = (o) => ({ state: 'ok', words: null, since: null, as_of: ago(0.2), stale: false, online: 5, total: 6, unknown: 0,
    offline: [down('102', 'Pat Pastor')], no_phone: 1, app_only: 0, not_monitored: 0, devices: 5, apps: 1, checking: null, unverified: 0, unverified_words: null,
    sites: [phoneSite({ state: 'some_offline', online: 3, offline: 1, words: '3 of 4 phones online', summary: 'attention', short: '3 of 4 phones online' }), ANNEX], ...o })
  const problem = (o) => ({ id: 'p1', kind: 'phone_offline', severity: 'warning', whose: 'phone', words: 'Pat Pastor (102) is offline: the phone, its cable or its power.',
    since: ago(40), site: 's1', site_name: 'Main office', cleared_at: null, meanwhile: 'Meanwhile, calls to this phone go to voicemail.', acknowledged: null,
    actions: ['acknowledge', 'snooze'], snoozed_until: null, ...o })
  const SOURCES = (state = 'ok', since = null) => ({ engine: { state, since, as_of: ago(state === 'ok' ? 0.2 : 8) }, gdms: { state: 'not_connected', as_of: null } })
  const dashboard = (o = {}) => ({
    published: true, as_of: ago(0), timezone: 'America/New_York', site: null, sites: sites.map(({ id, slug, name }) => ({ id, slug, name })), unavailable: [],
    phone_system: { status: 'ready', version: 3 },
    now: { count: 2, lines: 1, calls: [
      { kind: 'inbound', who: [{ extension: '100', name: 'Ada Front' }], other: '…0188', number: '+17245550100', state: 'talking', seconds: 254, site: 's1' },
      { kind: 'internal', who: [{ extension: '200', name: 'Cy Annex' }, { extension: '101', name: 'Ben Office' }], other: 'Ben Office', number: null, state: 'ringing', seconds: 4, site: 's2' }] },
    phones: phonesCard(), problems: [problem()], sources: SOURCES(),
    trunk: { state: 'ok', words: 'Calls in and out are working.', gateways: 1, last_in: ago(6), last_out: ago(22) },
    today: { calls: 38, minutes: 112, answered: 31, missed: 4, to_voicemail: 3, inbound: 21, outbound: 11, internal: 6, peak_lines: 3,
      by_hour: mix({ 8: { inbound: 3, outbound: 1 }, 9: { inbound: 6, outbound: 2, internal: 1 }, 10: { inbound: 5, outbound: 3, internal: 2 }, 11: { inbound: 4, outbound: 3, internal: 1 },
        12: { inbound: 2, outbound: 1 }, 13: { inbound: 1, outbound: 1, internal: 2 } }) },
    typical: { days: 4, weekday: new Date().toLocaleDateString('en-US', { weekday: 'long' }), by_hour: Array.from({ length: 24 }, (_, h) => (h >= 8 && h < 17 ? 4 : 0)),
      calls_so_far: 33, minutes_so_far: 104, missed_so_far: 3 },
    busiest: { grid: Array.from({ length: 7 }, (_, d) => Array.from({ length: 24 }, (_, h) => (d < 5 && h >= 8 && h < 17 ? (h === 10 ? 7 : 3) : d === 6 && h >= 9 && h < 12 ? 5 : 0))),
      top: { weekday: 1, hour: 10, calls: 7 } },
    week: { inbound: 140, outbound: 76, internal: 41 }, emergency: [],
    voicemail: { new: 3, boxes: [{ box: '102', extension: '102', name: 'Pat Pastor', new: 2, oldest_new: ago(180) }, { box: '9901', extension: null, name: 'General mailbox', new: 1, oldest_new: ago(95) }] },
    numbers: [{ number: '+17245550100', site: 'Main office', rings: 'the main menu', closed: 'voicemail (General mailbox)', calls_today: 19, last_call: ago(6) },
      { number: '+17245550110', site: 'Annex', rings: 'the annex group', closed: null, calls_today: 4, last_call: ago(51) },
      { number: '+17245550123', site: 'Main office', rings: 'Pat Pastor (102)', closed: null, calls_today: 2, last_call: ago(130) }],
    ...o,
  })
  const DASHBOARDS = {
    dashboard: dashboard(),
    'dashboard-site-outage': dashboard({
      now: { count: 0, lines: 0, calls: [] },
      phones: phonesCard({ online: 2, offline: ['100', '101', '102', '150'].map((x, i) => down(x, ['Ada Front', 'Ben Office', 'Pat Pastor', 'Front door'][i],
        { since: ago(6), verdict: 'site_offline', words: "The site's internet or power is down.", folded: true, kind: x === '150' ? 'door' : 'user' })),
      sites: [phoneSite({ state: 'outage', outage: true, online: 0, offline: 4, since: ago(6), words: OUTAGE, summary: 'down', short: 'Lost its connection · 0 of 4 phones online' }), ANNEX] }),
      problems: [problem({ id: 'p2', kind: 'site_offline', severity: 'error', whose: 'site', words: OUTAGE, since: ago(6), meanwhile: 'Meanwhile, calls to these phones go to voicemail.' })],
    }),
    'dashboard-restart': dashboard({
      now: { count: 0, lines: 0, calls: [] },
      phones: phonesCard({ online: 3, unknown: 3, offline: [], checking: { reason: 'restarted', words: RESTART_WORDS, since: ago(1.5) },
        sites: [phoneSite({ state: 'unknown', online: 1, unknown: 3, summary: 'unknown', short: 'Checking the phones', words: 'Checking the phones' }), ANNEX] }),
      problems: [],
    }),
    'dashboard-engine-down': dashboard({
      now: { count: 0, lines: 0, calls: [] },
      phones: phonesCard({ state: 'engine_down', words: ENGINE_WORDS, since: ago(12), online: null, unknown: null, offline: [], devices: null,
        sites: [phoneSite({ state: 'unknown', online: null, offline: null, unknown: null, words: ENGINE_WORDS, summary: 'unknown', short: ENGINE_WORDS }), { ...ANNEX, state: 'unknown', summary: 'unknown' }] }),
      problems: [problem({ id: 'p3', kind: 'engine_down', severity: 'error', whose: 'photon', words: ENGINE_WORDS, since: ago(12), site: null, site_name: null, meanwhile: null,
        actions: ['acknowledge'] })],
      sources: SOURCES('engine_down', ago(12)),
    }),
    'dashboard-acknowledged': dashboard({
      now: { count: 0, lines: 0, calls: [] },
      phones: phonesCard({ online: 2, offline: ['100', '101', '102', '150'].map((x, i) => down(x, ['Ada Front', 'Ben Office', 'Pat Pastor', 'Front door'][i],
        { since: ago(26), verdict: 'site_offline', words: "The site's internet or power is down.", folded: true, kind: x === '150' ? 'door' : 'user' })),
      sites: [phoneSite({ state: 'outage', outage: true, online: 0, offline: 4, since: ago(26), words: OUTAGE, summary: 'down', short: 'Lost its connection · 0 of 4 phones online' }), ANNEX] }),
      trunk: { state: 'trouble', words: `Outside calls are not getting through since ${ago(9)}. Photon was told at ${ago(9)}.`, gateways: 1, last_in: ago(30), last_out: ago(11), told: ago(9) },
      problems: [problem({ id: 'p4', kind: 'trunk_trouble', severity: 'error', whose: 'carrier', words: 'Outside calls are not getting through.', since: ago(9), site: null,
        site_name: null, meanwhile: null, actions: ['acknowledge'] }),
      problem({ id: 'p2', kind: 'site_offline', severity: 'error', whose: 'site', words: OUTAGE, since: ago(26), meanwhile: 'Meanwhile, calls to these phones go to voicemail.',
        acknowledged: { at: ago(20), by: 'Tom Tech', note: 'Spectrum ticket 4471: a line cut on Mill Road' }, actions: ['withdraw', 'snooze'],
        snoozed_until: new Date(Date.now() + 4 * 3600e3).toISOString().replace(/\.\d+Z$/, 'Z') })],
    }),
    'dashboard-blind': dashboard({
      unavailable: ['live'], now: null,
      trunk: { state: 'unknown', words: "We can't see the phone lines right now.", gateways: 0, last_in: ago(6), last_out: ago(22) },
      phones: phonesCard({ state: 'blind', words: "We can't see this phone system right now.", since: ago(8), online: null, unknown: null, offline: [], devices: null,
        sites: [phoneSite({ state: 'unknown', online: null, offline: null, unknown: null, summary: 'unknown' }), { ...ANNEX, state: 'unknown', summary: 'unknown' }] }),
      problems: [], sources: SOURCES('blind', ago(8)),
    }),
  }
  const troubles = (d) => ({ problems: d.problems, open: d.problems.filter((p) => !p.cleared_at).length })
  // the site home's card: GET /tenants/t1/dashboard/phones?site=cw-annex, the snapshot alone
  const ANNEX_HOME = { published: true, site: 's2', timezone: 'America/New_York', problems: [], sources: SOURCES(),
    phones: phonesCard({ online: 2, total: 2, offline: [], no_phone: 0, apps: 0, sites: [ANNEX] }) }
  const shown = (name) => {
    const d = DASHBOARDS[name] ?? DASHBOARDS.dashboard
    return { '/tenants/t1/dashboard': [200, d], '/tenants/t1/problems': [200, troubles(d)] }
  }
  return { DASHBOARDS, shown, ANNEX_HOME }
}
