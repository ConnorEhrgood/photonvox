#!/usr/bin/env node
// The screenshot recipe (photon-suite/ARCHITECTURE.md §6): run the dev server, intercept the API with fixtures, screenshot every page at the three
// sizes every page is reviewed at (1440x900, 820x1180, 390x844), then LOOK at them. Output goes to web/screenshots/ (git-ignored).
// The browser softphone's rows (docs/A1-PLAN.md §13.6) run the dev server with VITE_FAKE_CALLING: the real calling engine against the scripted
// gateway of src/calling/fakeEngine.ts, set up per row through sessionStorage `pv-fake-calling` (devFake's scenario).
//   node scripts/screenshots.mjs                 all pages, all sizes
//   node scripts/screenshots.mjs team            only pages whose name contains "team"
//   SHOT_PORT=5193 node scripts/screenshots.mjs  the dev server on another port (two sessions shooting at once; DEV.md)
// A fixture is looked up by path and query first ("/tenants/t1/dashboard?site=cw-annex"), then by path alone.
// Chromium comes from Playwright's cache (~/.cache/ms-playwright); no Playwright test runner is needed.
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const PORT = Number(process.env.SHOT_PORT || 5183)
const API = 'http://api.test'
const SIZES = { desktop: { width: 1440, height: 900 }, tablet: { width: 820, height: 1180 }, phone: { width: 390, height: 844 } }
const only = process.argv[2]

const cache = join(homedir(), '.cache/ms-playwright')
const shellDir = readdirSync(cache).find((d) => d.startsWith('chromium_headless_shell'))
const executablePath = join(cache, shellDir, 'chrome-headless-shell-linux64/chrome-headless-shell')
if (!existsSync(executablePath)) throw new Error(`no Chromium at ${executablePath}`)

// Level with api/app/roles.py (and src/test/helpers.tsx).
const ALL = ['vox.phone_system.view', 'vox.phone_system.build', 'vox.phone.enroll', 'vox.phone.control', 'vox.site.emergency', 'vox.number.manage',
  'vox.number.port', 'vox.number.release', 'vox.calling.policy', 'vox.forwarding.external', 'vox.console.manage', 'vox.entry.manage', 'vox.members.view', 'vox.audit.view', 'vox.self.manage']
const ADMIN = ALL.filter((c) => !['vox.number.port', 'vox.number.release', 'vox.calling.policy', 'vox.audit.view'].includes(c))
const tenant = (over = {}) => ({ id: 't1', name: 'Cedar Works', slug: 'cedar-works', former_slugs: [], status: 'active', partner_id: null, role: 'owner', scope: { all: true }, source: 'direct', expires_at: null, capabilities: ALL, ...over })
const tech = (over = {}) => tenant({ role: 'admin', source: 'partner', partner_id: 'pa', capabilities: ADMIN, ...over })
const me = (tenants, extra = {}) => ({ id: 'p1', name: 'Ada Owner', email: 'ada@example.com', is_platform_admin: false, tenants, ...extra })
const SITES = [
  { id: 's1', slug: 'cw-main', name: 'Main office', address: '1 Mill Road, Asheville NC', timezone: 'America/New_York' },
  { id: 's2', slug: 'cw-annex', name: 'Annex', address: '', timezone: 'America/New_York' },
]
const member = (o) => ({ person_id: 'm', name: 'Bo User', email: 'bo@example.com', role: 'user', scope: { all: true }, source: 'direct', pending: false, ...o })
const MEMBERS = [
  member({ person_id: 'm1', name: 'Ada Owner', email: 'ada@example.com', role: 'owner' }),
  member({ person_id: 'm2', name: 'Cy Admin', email: 'cy@example.com', role: 'admin', scope: { sites: ['s1'] } }),
  member({ person_id: 'm5', name: 'Partner support', email: '', role: 'admin', source: 'partner' }),
  member({ person_id: 'm4', name: 'Bo User', scope: { sites: ['s2'] } }),
  member({ person_id: 'm6', name: '', email: 'new.hire@example.com', pending: true }),
]
const ORGS = [
  { id: 'o1', name: 'Cedar Works', status: 'active', plan_key: 'standard', home_region: 'us-east', partner_id: null, products: ['console', 'vox'] },
  { id: 'o2', name: 'Birch Co', status: 'suspended', plan_key: 'standard', home_region: 'us-east', partner_id: null, products: ['vox'] },
]
const ADDR = { street: '1 Mill Road', unit: 'Suite 200', city: 'Asheville', state: 'NC', zip: '28801' }
const user = (name, ext, site = 's1', o = {}) => ({ name, site, extension: ext, ...o })
const PHONE_SYSTEM = {
  id: 'ps1', status: 'ready', domain: 'k3x9q2.sip.photoninfra.xyz', instance: 'colo-a', published_version: 3, adopted: false, apps: true, draft_updated_at: '2026-11-13T12:00:00Z',
  draft: { version: 1, users: { 'u-ada': user('Ada Front', '100', 's1', { email: 'ada@example.com' }), 'u-ben': user('Ben Office', '101', 's1', { ring: 'app' }),
    'u-pat': user('Pat Pastor', '102', 's1', { direct_number: '+17245550123', show: 'direct' }), 'u-cy': user('Cy Annex', '200', 's2', { ring: 'desk' }) },
  sites: { s1: { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100', hours: 'office' },
    s2: { emergency_location: 'annex', emergency_number: '+17245550110', caller_id: '+17245550110', hours: 'office' } },
  hours: { office: { week: { mon: ['08:00-17:00'], tue: ['08:00-17:00'], wed: ['08:00-17:00'], thu: ['08:00-17:00'], fri: ['08:00-12:00', '13:00-17:00'] }, holidays: 'us-federal' } },
  numbers: { '+17245550100': { site: 's1', open: { menu: 'main' }, closed: { voicemail: 'general' } }, '+17245550110': { site: 's2', open: { group: 'annex' } },
    '+17245550123': { site: 's1', open: { user: 'u-pat' } } },
  menus: { main: { greeting: 'Thank you for calling Cedar Works. For the office, press 1. For the pastor, press 2.', options: { 1: { group: 'everyone' }, 2: { user: 'u-pat' } },
    timeout: { group: 'everyone' } } },
  groups: { everyone: { members: ['u-ada', 'u-ben'], strategy: 'simultaneous', ring_seconds: 25, then: { voicemail: 'general' } },
    annex: { members: ['u-cy'], strategy: 'sequence', ring_seconds: 20, then: { voicemail: 'u-cy' } } },
  boxes: { general: { name: 'General mailbox', email: 'office@example.com' } } },
  problems: [], drift: { checked_at: new Date().toISOString(), changed: 0, missing: 0, extra: [] },
}
const ver = (number, state, o = {}) => ({ number, state, note: '', error: '', created_by: 'Tom Tech', created_at: '2026-11-13T12:00:00Z',
  published_at: '2026-11-13T12:01:00Z', checks: { passed: 6, total: 6, failed: [] }, ...o })
const VERSIONS = [ver(3, 'ready', { note: 'restored from version 1' }),
  ver(2, 'failed', { error: '1 of 6 checks failed; the first: inbound +17245550110; version 1 restored',
    checks: { passed: 5, total: 6, failed: [{ kind: 'inbound', number: '+17245550110', expected: ['reached group-annex'], got: null }] } }), ver(1, 'superseded')]
const E911 = { locations: [], requests: [], numbers: [{ number: '+17245550100', status: 'confirmed', location_id: 'l1', confirmed_at: null },
  { number: '+17245550110', status: 'requested', location_id: 'l2', confirmed_at: null }, { number: '+17245550123', status: 'unconfirmed', location_id: 'l1', confirmed_at: null }] }
const TEMPLATES = [{ key: 'ring-everyone', name: 'Small office', description: 'The main number rings everyone in office hours, then the mailbox.' },
  { key: 'front-desk-menu', name: 'Front desk menu', description: 'A short menu in office hours: front desk or a message.' }]
const answers = (who) => ({
  '/me': who === 'pending' ? [503, { detail: { code: 'access_pending', detail: 'x' } }] : who === 'noaccess' ? [403, { detail: { code: 'no_access', detail: 'x' } }]
    : [200, who === 'user' ? me([tenant({ role: 'user', capabilities: ['vox.self.manage'] })], { name: 'Ben Office', email: 'ben@example.com' })
      : who === 'staff' ? me([tenant()], { name: 'Sam Staff', is_platform_admin: true })
      : who === 'tech' ? me([tech(), tech({ id: 't2', name: 'Birch Co', status: 'suspended' }), tech({ id: 't3', name: 'Elm Street Dental' })], { name: 'Tom Tech' })
      : me([tenant()])],
  '/tenants/t1/sites': [200, SITES], '/tenants/t1/members': [200, MEMBERS],
  '/platform/organizations': [200, ORGS],
  '/tenants/t1/phone-system': [200, PHONE_SYSTEM], '/tenants/t1/phone-system/versions': [200, VERSIONS],
  '/tenants/t1/emergency': [200, E911], '/tenants/t1/phone-system/templates': [200, TEMPLATES],
  '/platform/emergency-locations': [200, [{ id: 'l1', organization: 'Elm Street Dental', site_id: 's9', key: 'main', address: ADDR }]],
  '/platform/carrier-requests': [200, [{ id: 'r1', organization: 'Cedar Works', carrier: 'htc', method: 'email', status: 'sent', reference: 'pm-3f2a', created_at: '2026-11-13T12:00:00Z',
    sent_at: new Date(Date.now() - 3 * 3600e3).toISOString(), items: [{ number: '+17245550100', action: 'add', address: ADDR }, { number: '+17245550111', action: 'remove', address: null }],
    email: { subject: '911 address update 1a2b3c4d: Cedar Works (2 numbers)', body: 'Hello,\n\nPlease update the 911 address records for these numbers (Cedar Works):\n\n  Add     +17245550100  at  100 Main St, Asheville, NC 28801\n  Remove  +17245550111  (no longer in service with us)\n' } }]],
  '/platform/directory': [200, { cursor: 12, last_pull_at: null, last_ok_at: new Date().toISOString(), last_error: null }],
  // the browser softphone (vox-api's routes as they answer: src/api/fixtures.ts, held to api/app/routes/devices.py by src/api/devices.test.ts)
  '/tenants/t1/me/lines': [200, { lines: [who === 'user' ? BEN_LINE : ADA_LINE] }],
  '/tenants/t1/me/directory': [200, DIRECTORY], '/me/devices': [200, { devices: [] }],
  '/tenants/t1/phone-system/links': [200, LINKS], '/tenants/t1/devices': [200, { devices: [teamDevice({ id: 'd-ben', user: 'u-ben', person_name: 'Ben Office' })] }],
  '/tenants/t1/phone-system/pairing-codes': [200, { codes: [] }],
  ...shown('dashboard'), '/tenants/t1/dashboard?site=cw-annex': [200, ANNEX_HOME],
  '/tenants/t1/phone-system/users/u-ben/pairing-codes': [201, { id: 'c1', code: 'K7QD-3MWX', payload: 'https://vox.photonind.com/pair#K7QD3MWX', expires_at: new Date(Date.now() + 900_000).toISOString() }],
})

// The Dashboard and the monitoring pane (docs/STEP5-PLAN.md §3.12, WP6), shaped as api/app/monitor/pane.py answers: a normal day with one
// phone offline (dashboard), the main office's connection lost (dashboard-site-outage), Photon's engine reporting itself broken
// (dashboard-engine-down), PhotonVox unable to reach the engine (dashboard-blind). Times are minutes before now, in the sites' zone.
const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
const mix = (at = {}) => Array.from({ length: 24 }, (_, h) => ({ inbound: 0, outbound: 0, internal: 0, ...at[h] }))
const DESK_WORDS = 'Not connected: the phone, its network cable or its power.'
const OUTAGE = 'Main office lost its connection: all 4 phones went offline together. Usually the site\'s internet or power.'
const ENGINE_WORDS = "Photon's phone engine isn't working right. Photon is on it."
const phoneSite = (o) => ({ id: 's1', name: 'Main office', state: 'ok', outage: false, online: 4, offline: 0, unknown: 0, total: 4, since: null,
  words: '4 of 4 phones online', summary: 'ok', short: '4 of 4 phones online', ...o })
const ANNEX = phoneSite({ id: 's2', name: 'Annex', online: 2, total: 2, words: '2 of 2 phones online', short: '2 of 2 phones online' })
const down = (ext, name, o) => ({ id: `e${ext}`, extension: ext, name, kind: 'user', site: 's1', since: ago(40), verdict: 'offline', tone: 'error',
  whose: 'phone', words: DESK_WORDS, folded: false, ...o })
const phonesCard = (o) => ({ state: 'ok', words: null, since: null, as_of: ago(0.2), stale: false, online: 5, total: 6, unknown: 0,
  offline: [down('102', 'Pat Pastor')], no_phone: 1, app_only: 0, not_monitored: 0, devices: 5, apps: 1,
  sites: [phoneSite({ state: 'some_offline', online: 3, offline: 1, words: '3 of 4 phones online', summary: 'attention', short: '3 of 4 phones online' }), ANNEX], ...o })
const problem = (o) => ({ id: 'p1', kind: 'phone_offline', severity: 'warning', whose: 'phone', words: 'Pat Pastor (102) is offline: the phone, its cable or its power.',
  since: ago(40), site: 's1', site_name: 'Main office', cleared_at: null, meanwhile: 'Meanwhile, calls to this phone go to voicemail.', acknowledged: null, ...o })
const SOURCES = (state = 'ok', since = null) => ({ engine: { state, since, as_of: ago(state === 'ok' ? 0.2 : 8) }, gdms: { state: 'not_connected', as_of: null } })
const dashboard = (o = {}) => ({
  published: true, as_of: ago(0), timezone: 'America/New_York', site: null, sites: SITES.map(({ id, slug, name }) => ({ id, slug, name })), unavailable: [],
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
  'dashboard-engine-down': dashboard({
    now: { count: 0, lines: 0, calls: [] },
    phones: phonesCard({ state: 'engine_down', words: ENGINE_WORDS, since: ago(12), online: null, unknown: null, offline: [], devices: null,
      sites: [phoneSite({ state: 'unknown', online: null, offline: null, unknown: null, words: ENGINE_WORDS, summary: 'unknown', short: ENGINE_WORDS }), { ...ANNEX, state: 'unknown', summary: 'unknown' }] }),
    problems: [problem({ id: 'p3', kind: 'engine_down', severity: 'error', whose: 'photon', words: ENGINE_WORDS, since: ago(12), site: null, site_name: null, meanwhile: null })],
    sources: SOURCES('engine_down', ago(12)),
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
const ANNEX_HOME = dashboard({ site: 's2', problems: [], phones: phonesCard({ online: 2, total: 2, offline: [], no_phone: 0, apps: 0, sites: [ANNEX] }) })
const shown = (name) => {
  const d = DASHBOARDS[name] ?? DASHBOARDS.dashboard
  return { '/tenants/t1/dashboard': [200, d], '/tenants/t1/problems': [200, troubles(d)] }
}

// The softphone's fixtures.
const GATEWAY = 'wss://gateway.fake.test:8443' // src/calling/fakeEngine.ts FAKE_ORIGIN; the dev server's VITE_GATEWAY_ORIGINS
const line = (user, extension, name) => ({ phone_system_id: 'ps1', user, extension, name, site_id: 's1', ring: 'everywhere', state: 'ready', device_url: `${GATEWAY}/v1/device` })
const BEN_LINE = line('u-ben', '101', 'Ben Office')
const ADA_LINE = line('u-ada', '100', 'Ada Front')
const THIS_BROWSER = '6a9e2f14-3b7c-4d18-a5e0-0000000000b0'
// A device as GET /me/devices shows it (only devices enrolled with PhotonID are someone's), and as GET /tenants/{tid}/devices does.
const DEVICE = { id: THIS_BROWSER, user: 'u-ben', site_id: 's1', person_id: 'p1', enrolled_via: 'photonid', platform: 'browser', model: 'Chrome on macOS',
  app_version: '0.1.0', label: 'Chrome on macOS', key_hint: '0a1b2c3d', created_at: '2026-12-10T15:20:00Z', last_seen_at: new Date().toISOString(), state: 'active',
  revoked_at: null, revoked_reason: '' }
const device = (o) => ({ ...DEVICE, tenant_id: 't1', organization: 'Cedar Works', ...o })
const teamDevice = (o) => ({ ...DEVICE, person_name: null, ...o })
const DIRECTORY = { people: [{ user: 'u-ada', name: 'Ada Front', extension: '100', site_name: 'Main office' }, { user: 'u-ben', name: 'Ben Office', extension: '101', site_name: 'Main office' },
  { user: 'u-pat', name: 'Pat Pastor', extension: '102', site_name: 'Main office' }, { user: 'u-cy', name: 'Cy Annex', extension: '200', site_name: 'Annex' }] }
const person = (person_id, name, email) => ({ person_id, name, email })
const LINKS = {
  users: [
    { user: 'u-ada', name: 'Ada Front', extension: '100', site_id: 's1', email: 'ada@example.com', link: null, suggested: [person('m1', 'Ada Owner', 'ada@example.com')] },
    { user: 'u-ben', name: 'Ben Office', extension: '101', site_id: 's1', email: null, link: { ...person('m3', 'Ben Office', 'ben@example.com'), linked_by: 'Ada Owner', linked_at: '2026-12-10T15:00:00Z' }, suggested: [] },
    { user: 'u-pat', name: 'Pat Pastor', extension: '102', site_id: 's1', email: null, link: null, suggested: [] },
    { user: 'u-cy', name: 'Cy Annex', extension: '200', site_id: 's2', email: null, link: { ...person('m4', 'Bo User', 'bo@example.com'), linked_by: 'Ada Owner', linked_at: '2026-12-11T09:00:00Z' }, suggested: [] },
  ],
  people: [person('m1', 'Ada Owner', 'ada@example.com'), person('m2', 'Cy Admin', 'cy@example.com'), person('m3', 'Ben Office', 'ben@example.com'), person('m4', 'Bo User', 'bo@example.com')],
}
const ENROLLED = { enrolled: [['t1', 'u-ben', THIS_BROWSER]] }
const DANA = { number: '+17245550199', name: 'Dana Whitfield' }

// [file name, route, who]
const PAGES = [
  ['login', '/login', 'signedout'], ['pending', '/', 'pending'], ['noaccess', '/', 'noaccess'],
  ['customers-tech', '/', 'tech'], ['overview-owner', '/overview', 'owner'], ['phones-owner', '/phones', 'owner'], ['sites', '/sites', 'owner'],
  ['team', '/settings/team', 'owner'], ['myphone-user', '/', 'user'], ['platform-orgs', '/platform', 'staff'], ['platform-gdms', '/platform/gdms', 'staff'],
  ['org-home', '/org/cedar-works/', 'owner'], ['site-home', '/org/cedar-works/site/cw-annex/', 'owner'],
  // The monitoring pane's customer level (STEP5-PLAN WP6): the Dashboard in each of its states, as an integrator sees it.
  ...Object.keys(DASHBOARDS).map((name) => [name, '/org/cedar-works/', 'owner', [], {}, shown(name)]),
  ['switcher-open', '/org/cedar-works/site/cw-annex/', 'owner', 'Switch app'],
  ['users', '/users', 'owner'], ['numbers', '/numbers', 'owner'], ['call-flows', '/call-flows', 'owner'], ['menu-form', '/call-flows', 'owner', 'Change main'], ['setup-wizard', '/overview', 'owner', 'Start again from a template'], ['platform-911', '/platform/911', 'staff'],
  // The browser softphone (docs/A1-PLAN.md §13.6): [name, route, who, clicks, scenario, fixtures]. A click is a button's name, or
  // ['fill', label, text], or ['wait', ms].
  ['calls-setup', '/org/cedar-works/calls', 'user', [], {}],
  ['calls-ready', '/org/cedar-works/calls', 'user', [['fill', 'Number to call', '102'], 'Call', ['wait', 600], 'Hang up', ['wait', 300]],
    { ...ENROLLED, ring: { number: '+17245550142', name: 'Riverside Clinic', missed: true } }],
  ['calls-incoming', '/org/cedar-works/calls', 'user', [], { ...ENROLLED, ring: DANA }],
  ['calls-active', '/org/cedar-works/calls', 'user', ['Answer', ['wait', 1300]], { ...ENROLLED, ring: DANA }],
  ['calls-transfer', '/org/cedar-works/calls', 'user', ['Answer', ['wait', 300], 'Transfer', ['wait', 300]], { ...ENROLLED, ring: DANA }],
  ['calls-mic-blocked', '/org/cedar-works/calls', 'user', [], { ...ENROLLED, microphone: 'denied' }],
  ['calls-banner', '/org/cedar-works/my-phone', 'user', [], { ...ENROLLED, ring: DANA }],
  ['my-phone', '/org/cedar-works/my-phone', 'user', [], ENROLLED,
    { '/me/devices': [200, { devices: [device({}), device({ id: 'd-ios', platform: 'ios', label: 'Ben’s iPhone', model: 'iPhone 15', created_at: '2026-12-11T10:00:00Z', last_seen_at: '2026-12-11T18:00:00Z' })] }] }],
  ['my-phone-not-linked', '/org/cedar-works/my-phone', 'user', [], {}, { '/tenants/t1/me/lines': [200, { lines: [] }] }],
  ['users-apps', '/org/cedar-works/users', 'owner', ['Manage the PhotonVox app for Ben Office'], {}],
  ['pairing-code', '/org/cedar-works/users', 'owner', ['Manage the PhotonVox app for Ben Office', ['wait', 300], 'Pair a phone'], {}],
  ['users-ring', '/org/cedar-works/users', 'owner', [], {}],
].filter(([name]) => !only || name.includes(only))

mkdirSync('screenshots', { recursive: true })
const DIRECTORY_API = 'http://dir.test'
const APPS = { home: 'https://account.photonind.com/', organization: { id: 't1', slug: 'cedar-works', name: 'Cedar Works' },
  site: { id: 's2', slug: 'cw-annex', name: 'Annex' },
  apps: [{ key: 'home', name: 'Home', state: 'open', url: 'https://account.photonind.com/' },
         { key: 'vox', name: 'PhotonVox', state: 'open', url: 'https://vox.photonind.com/org/cedar-works/site/cw-annex/' },
         { key: 'console', name: 'PhotonConsole', state: 'open', url: 'https://console.photonind.com/org/cedar-works/site/cw-annex/' },
         { key: 'guard', name: 'PhotonGuard', state: 'not_enabled' }, { key: 'board', name: 'PhotonBoard', state: 'no_access' },
         { key: 'entry', name: 'PhotonEntry', state: 'coming' }] }
const env = { ...process.env, VITE_DIRECTORY_API_URL: DIRECTORY_API, VITE_API_URL: API, VITE_OIDC_ISSUER: 'http://idp.test', VITE_OIDC_CLIENT_ID: 'x', VITE_OIDC_AUDIENCE_PROJECT: '1', VITE_DEV_TOKEN_LOGIN: '1',
  VITE_FAKE_CALLING: '1', VITE_GATEWAY_ORIGINS: GATEWAY }
const vite = spawn('npx', ['vite', '--port', String(PORT), '--strictPort'], { env, stdio: 'ignore', detached: true })
const stop = () => { try { process.kill(-vite.pid) } catch { /* already gone */ } }
process.on('exit', stop)

for (let i = 0; i < 100; i++) { try { if ((await fetch(`http://localhost:${PORT}/`)).ok) break } catch { /* not up yet */ } await new Promise((r) => setTimeout(r, 200)) }
// The fake microphone (the softphone's rows never reach real media: the fake engine's peers stand in), as A1-PLAN §13.6 says.
const browser = await chromium.launch({ executablePath, args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] })
try {
  for (const [name, route, who, click, scenario, fixtures] of PAGES) {
    for (const [size, viewport] of Object.entries(SIZES)) {
      const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1 })
      if (who !== 'signedout') await ctx.addInitScript(() => sessionStorage.setItem('pv-dev-token', 'screenshot'))
      await ctx.addInitScript((sc) => sessionStorage.setItem('pv-fake-calling', JSON.stringify(sc)), scenario ?? {})
      const table = { ...answers(who), ...fixtures }
      await ctx.route(`${API}/**`, async (r) => {
        const url = new URL(r.request().url())
        const hit = table[url.pathname + url.search] ?? table[url.pathname]
        if (r.request().method() === 'OPTIONS') return r.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' } })
        const [status, body] = hit ?? [404, { detail: 'no fixture' }]
        return r.fulfill({ status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) })
      })
      await ctx.route(`${DIRECTORY_API}/**`, async (r) => r.request().method() === 'OPTIONS'
        ? r.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' } })
        : r.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(APPS) }))
      const page = await ctx.newPage()
      await page.goto(`http://localhost:${PORT}${route}`)
      await page.waitForTimeout(700)
      for (const step of Array.isArray(click) ? click : click ? [click] : []) {     // a dialog opened from the page, a call answered…
        if (Array.isArray(step) && step[0] === 'wait') await page.waitForTimeout(step[1])
        else if (Array.isArray(step)) await page.getByLabel(step[1]).fill(step[2])
        else { await page.getByRole('button', { name: step, exact: true }).first().click(); await page.waitForTimeout(400) }
      }
      await page.screenshot({ path: `screenshots/${name}-${size}.png`, fullPage: true })
      // A page must not scroll sideways at any size (the layout rule); report it rather than hide it.
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
      if (overflow > 0) console.log(`HORIZONTAL SCROLL ${name} ${size}: ${overflow}px`)
      await ctx.close()
    }
    console.log('shot', name)
  }
} finally {
  await browser.close()
  stop()
}
