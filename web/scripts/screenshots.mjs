#!/usr/bin/env node
// The screenshot recipe (photon-suite/ARCHITECTURE.md §6): run the dev server, intercept the API with fixtures, screenshot every page at the sizes every page is
// reviewed at (1440x900, 1280x800, 1024x768, 820x1180, 390x844), then LOOK at them. Output goes to web/screenshots/ (git-ignored).
// The browser softphone's rows (docs/A1-PLAN.md §13.6) run the dev server with VITE_FAKE_CALLING: the real calling engine against the scripted
// gateway of src/calling/fakeEngine.ts, set up per row through sessionStorage `pv-fake-calling` (devFake's scenario).
//   node scripts/screenshots.mjs                 all pages, all sizes
//   node scripts/screenshots.mjs team            only pages whose name contains "team"
//   SHOT_PORT=5193 node scripts/screenshots.mjs  the dev server on another port (two sessions shooting at once; DEV.md)
//   SHOT_SIZES=laptop,small node scripts/screenshots.mjs users   only those sizes (desktop, laptop 1280, small 1024, tablet, phone)
//   SHOT_SCALE=2 SHOT_THEME=light SHOT_OUT=/tmp/shots node scripts/screenshots.mjs people-   twice the pixels, the light theme, another folder
// A fixture's body may be a function (called on each request), for one that changes as the page acts.
// A fixture is looked up by method and path first ("POST /tenants/t1/integrations/console-tokens"), then by path and query
// ("/tenants/t1/dashboard/phones?site=cw-annex"), then by path alone.
// Chromium comes from Playwright's cache (~/.cache/ms-playwright); no Playwright test runner is needed.
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { dashboardFixtures } from './fixtures/dashboard.mjs'
import { alertFixtures } from './fixtures/alerts.mjs'
import { phoneFixtures } from './fixtures/phones.mjs'
import { phonesAddFixtures, phonesConvertedFixtures, phonesRemoveFixtures, phonesRemovingFixtures } from './fixtures/phones-add.mjs'
import { yealinkFixtures } from './fixtures/yealink.mjs'
import { customerFixtures } from './fixtures/customers.mjs'
import { consoleFixtures } from './fixtures/console.mjs'
import { usersFlowFixtures } from './fixtures/users-flow.mjs'
import { usersAutoFixtures } from './fixtures/users-autopublish.mjs'
import { callRulesFixtures } from './fixtures/callrules.mjs'
import * as MOVE from './fixtures/moveover.mjs'
import { peopleFixtures } from './fixtures/people.mjs'
import { twoWays, ways911Fixtures } from './fixtures/ways911.mjs'
import { buttonsFixtures } from './fixtures/buttons.mjs'
import { transfersFixtures } from './fixtures/transfers.mjs'

const PORT = Number(process.env.SHOT_PORT || 5183)
/** What a request sent, as JSON, for a fixture that answers by it (undefined when it sent nothing or something that is not JSON: an SDP offer). */
const sent = (req) => { try { return req.postDataJSON() ?? undefined } catch { return undefined } }
const API = 'http://api.test'
// The three sizes every page is reviewed at, and the two where a wide table first runs out of room (a small laptop and a half-screen window).
const ALL_SIZES = { desktop: { width: 1440, height: 900 }, laptop: { width: 1280, height: 800 }, small: { width: 1024, height: 768 }, tablet: { width: 820, height: 1180 }, phone: { width: 390, height: 844 } }
const EXTRA = Object.fromEntries((process.env.SHOT_WIDTHS ?? '').split(',').filter(Boolean).map((w) => w.split('x').map(Number)).map(([w, h]) => [`w${w}`, { width: w, height: h || 800 }]))     // SHOT_WIDTHS=1100,1440x2400: any other widths (and heights)
const SIZES = { ...EXTRA, ...Object.fromEntries(Object.entries(ALL_SIZES).filter(([k]) => !process.env.SHOT_SIZES || process.env.SHOT_SIZES.split(',').includes(k))) }     // SHOT_SIZES=laptop,small: only those
const only = process.argv[2]
const OUT = process.env.SHOT_OUT || 'screenshots'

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
const { DASHBOARDS, shown, ANNEX_HOME } = dashboardFixtures(SITES)    // the Dashboard in each of its states (STEP5-PLAN WP6)
const ADD = phonesAddFixtures()                                       // the add-phone flow on a taken-over phone system (hickory/full-management)
const CUST = customerFixtures()                                       // every customer's line and Platform's engines (STEP5-PLAN WP9)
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
const CR = callRulesFixtures(PHONE_SYSTEM)                           // "When someone calls" and "When nobody answers" (BUILD-LOG 2026-12-17)
const UA = usersAutoFixtures(PHONE_SYSTEM)                            // a user's change putting itself on the phones (BUILD-LOG 2026-12-14)
const UF = usersFlowFixtures(PHONE_SYSTEM)                            // adding, editing and removing one user (BUILD-LOG 2026-12-13)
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
      : who === 'staff' ? me([tenant()], { name: 'Sam Staff', is_platform_admin: true, is_staff: true })
      : who === 'tech' ? me([tech(), tech({ id: 't2', name: 'Birch Co', status: 'suspended' }), tech({ id: 't3', name: 'Elm Street Dental' })], { name: 'Tom Tech' })
      : me([tenant()])],
  '/tenants/t1/sites': [200, SITES], '/tenants/t1/members': [200, MEMBERS],
  '/platform/organizations': [200, ORGS],
  '/platform/retention': [200, { kinds: [['911-calls', '911 calls', '5 years', 'the call', 14, 0], ['911-confirmations', 'Confirmations of the 911 notice', '5 years', 'the person no longer having the line', 6, 0],
    ['911-mail', 'Alert email about 911', '5 years', 'the email', 31, 0], ['alert-mail', 'Other alert email', '90 days', 'the email', 212, 2]].map(([key, title, period, counts_from, stored, due]) => ({ key, title,
    period, counts_from, stored, due, deletes: false, before: '2026-09-24T12:00:00Z', oldest: due ? [{ since: '2026-09-02T14:00:00Z', organization: 'Cedar Works', what: 'Main office is offline' },
      { since: '2026-09-02T15:10:00Z', organization: null, what: 'PhotonVox: the daily summary' }] : [] })) }],
  '/tenants/t1/phone-system': [200, PHONE_SYSTEM], '/tenants/t1/phone-system/versions': [200, VERSIONS],
  '/tenants/t1/emergency': [200, E911], '/tenants/t1/phone-system/templates': [200, TEMPLATES],
  '/platform/911-ways': [200, { carriers: [], organizations: [] }],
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
  ...shown('dashboard'), '/tenants/t1/dashboard/phones?site=cw-annex': [200, ANNEX_HOME], ...phoneFixtures(), ...CUST.tech,
  '/tenants/t1/phone-system/users/u-ben/pairing-codes': [201, { id: 'c1', code: 'K7QD-3MWX', payload: 'https://vox.photonind.com/pair#K7QD3MWX',
    app_link: 'photonvox://pair?c=K7QD3MWX&a=https%3A%2F%2Fapi.vox.photonind.com&g=wss%3A%2F%2Fgw.vox.photonind.com%2Fv1%2Fdevice&p=n4bQgYhMfWWaL%2BqgxVrQFaO%2FTxsrC4Is0V1sFbDwCgg%3D', expires_at: new Date(Date.now() + 900_000).toISOString(), expires_in: 900 }],
})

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
// Colleagues' states for the People list (P11): [extension, state, minutes since], and parked calls [slot, minutes since]. Every row with a
// device in this browser shows the list (QUIET: no parked call); calls-people shows a parked call and each state.
const QUIET = { states: [['100', 'available', 40], ['101', 'available', 40], ['102', 'available', 25], ['200', 'on_call', 5]] }
const PRESENCE = { states: [['100', 'on_call', 6], ['101', 'available', 40], ['200', 'ringing', 0]], parked: [['5901', 3]] }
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
const ENROLLED = { enrolled: [['t1', 'u-ben', THIS_BROWSER]], presence: QUIET }
const DANA = { number: '+17245550199', name: 'Dana Whitfield' }

const ADDU = ['Add user', ['fill', 'Name', 'Dee Newhire'], ['select', 'Site', 's1'], ['clicklast', 'button', 'Add user']]     // Add user, filled in and pressed
// [file name, route, who]
const PAGES = [
  ['login', '/login', 'signedout'], ['pending', '/', 'pending'], ['noaccess', '/', 'noaccess'],
  ['customers-tech', '/', 'tech'], ['overview-owner', '/overview', 'owner'], ['phones-owner', '/phones', 'owner'], ['sites', '/sites', 'owner'],
  ['team', '/settings/team', 'owner'], ['myphone-user', '/', 'user'], ['platform-orgs', '/platform', 'staff', [], {}, CUST.staff], ['platform-gdms', '/platform/gdms', 'staff'], ['platform-records', '/platform/records', 'staff'],
  // Reading a customer's phone system from a spreadsheet (docs/MOVE-OVER.md): the template, files with nothing wrong, and files with mistakes.
  ['move-over', '/org/cedar-works/move-over', 'owner', [['text', 'People']], {}, { '/tenants/t1/move-over': [200, MOVE.OFFERED] }],
  ...[['right', MOVE.RIGHT], ['wrong', MOVE.WRONG]].map(([name, answer]) => [`move-over-${name}`, '/org/cedar-works/move-over', 'owner', [['files', '#pv-mo-choose', answer.files.map((f) => f.name)]], {},
    { '/tenants/t1/move-over': [200, MOVE.OFFERED], 'POST /tenants/t1/move-over/check': [200, answer] }]),
  ['org-home', '/org/cedar-works/', 'owner'], ['site-home', '/org/cedar-works/site/cw-annex/', 'owner'],
  // The monitoring pane's customer level (STEP5-PLAN WP6): the Dashboard in each of its states, as an integrator sees it.
  ...Object.keys(DASHBOARDS).map((name) => [name, '/org/cedar-works/', 'owner', [], {}, shown(name)]),
  ['switcher-open', '/org/cedar-works/site/cw-annex/', 'owner', 'Switch app'],
  // Alerts (STEP5-PLAN WP7): Acknowledge and Snooze opened on the outage, and Settings → Alerts.
  ['dashboard-acknowledge', '/org/cedar-works/', 'owner', ['Acknowledge'], {}, shown('dashboard-site-outage')],
  ['dashboard-snooze', '/org/cedar-works/', 'owner', ['Snooze this site’s alerts'], {}, shown('dashboard-site-outage')],
  ['settings-alerts', '/org/cedar-works/settings/alerts', 'owner', [], {}, alertFixtures()],
  // Settings → PhotonConsole connection (STEP5-PLAN WP10): the live token, and a token just made (shown once).
  ['settings-console', '/org/cedar-works/settings/console', 'owner', [], {}, consoleFixtures()],
  ['settings-console-made', '/org/cedar-works/settings/console', 'owner', ['Make another token'], {}, consoleFixtures()],
  // The all-customers level and Platform (STEP5-PLAN WP9): a technician's customers, and Platform's Organizations and Instances.
  ['customers-monitor', '/customers', 'tech', [], {}, { ...CUST.customers, '/me': [200, me(CUST.tenants.map((t) => tech(t)), { name: 'Tom Tech' })] }],
  ['platform-instances', '/platform/instances', 'staff', [], {}, CUST.staff],
  // The extension and phone level (STEP5-PLAN WP8): the Phones page's extensions, one site's, and an extension's page (Check now asked).
  ['phones', '/org/cedar-works/phones', 'owner'], ['phones-annex', '/org/cedar-works/phones?site=cw-annex', 'owner'],
  ['phone-detail', '/org/cedar-works/phones/ext/102', 'owner'], ['phone-detail-checked', '/org/cedar-works/phones/ext/102', 'owner', 'Check now'],
  // Adding a phone where the phone system was taken over in place (Hickory): the warning that the phone must sit at the site's 911 address, the
  // confirmation, a brand-new user's phone just added (Remove can take the user with it), and the list of Hickory's adopted phones beside it.
  ['phones-add', '/org/cedar-works/phones/add', 'owner', [], {}, { ...ADD, '/tenants/t1/phones': [200, ADD.LIST[1]] }],
  ['phones-add-new-user', '/org/cedar-works/phones/add', 'owner', [['click', 'tab', 'Type or paste'], ['fill', 'MAC and serial, one phone per line', '00:0B:82:ED:16:CF 20EYZK0JA0ED16CF'],
    ['click', 'radio', 'A new user'], ['fill', 'New user’s name', 'Visiting Speaker'], ['click', 'checkbox', /I confirm this phone will be at/]], {}, { ...ADD, '/tenants/t1/phones': [200, ADD.LIST[1]] }],
  ['phones-add-added', '/org/cedar-works/phones/add', 'owner', [['click', 'tab', 'Type or paste'], ['fill', 'MAC and serial, one phone per line', '00:0B:82:ED:16:CF 20EYZK0JA0ED16CF'],
    ['click', 'radio', 'A new user'], ['fill', 'New user’s name', 'Visiting Speaker'], ['click', 'checkbox', /I confirm this phone will be at/], 'Add', ['wait', 500]], {},
  { ...ADD, '/tenants/t1/phones': [200, ADD.LIST[1]] }],
  ['phones-taken-over', '/org/cedar-works/phones', 'owner', [], {}, { ...ADD, '/tenants/t1/phones': [200, ADD.LIST[1]] }],
  // Hickory after one phone is converted (hickory/normal-tenant): the page with an adopted phone (why, and what to do), a converted phone (a normal phone), and the elevator's safety line; and Remove on the converted one.
  ['phones-removing', '/org/cedar-works/phones', 'owner', [], {}, phonesRemovingFixtures()],       // the wait for the reset (2026-12-20): "Removing: resetting the phone, up to 5 minutes", the time so far, the password already changed
  ['phones-normal-tenant', '/org/cedar-works/phones', 'owner', [], {}, phonesConvertedFixtures()],
  ['phones-normal-tenant-remove', '/org/cedar-works/phones', 'owner', [['clicklast', 'button', 'Remove']], {}, phonesConvertedFixtures()],
  // The same removal from the Add page's card (its buttons are as tall as the page's others on a phone), and the result there.
  ['phones-add-remove', '/org/cedar-works/phones/add', 'owner', [['click', 'tab', 'Type or paste'], ['fill', 'MAC and serial, one phone per line', '00:0B:82:ED:16:CF 20EYZK0JA0ED16CF'],
    ['click', 'radio', 'A new user'], ['fill', 'New user’s name', 'Visiting Speaker'], ['click', 'checkbox', /I confirm this phone will be at/], 'Add', ['wait', 500],
    ['clicklast', 'button', 'Remove phone and user'], ['wait', 4500]], {}, () => phonesRemoveFixtures('reset')],
  // Removing a phone (BUILD-LOG 2026-12-17): the Remove dialog's words are a browser dialog (its text is written beside the shot, `<name>-<size>.dialog.txt`); the page then says what the removal came to.
  ['phones-remove-reset', '/org/cedar-works/phones', 'owner', [['clicklast', 'button', 'Remove phone and user'], ['wait', 4500]], {}, () => phonesRemoveFixtures('reset')],
  ['phones-remove-offline', '/org/cedar-works/phones', 'owner', [['clicklast', 'button', 'Remove'], ['wait', 4500]], {}, () => phonesRemoveFixtures('offline')],
  ['phones-remove-stopped', '/org/cedar-works/phones', 'owner', [['clicklast', 'button', 'Remove'], ['wait', 4500]], {}, () => phonesRemoveFixtures('stopped')],
  // Yealink phones (docs/YEALINK.md): beside a Grandstream on the list, how one gets its settings, a pasted list with a wrong row, and a site's move.
  ['phones-yealink', '/org/cedar-works/phones', 'owner', [], {}, yealinkFixtures()],
  ['phones-yealink-settings', '/org/cedar-works/phones', 'owner', [['click', 'button', 'How Yealink T48S 80:5E:C0:A1:B2:C3 gets its settings'], ['click', 'button', 'Show the address'], ['wait', 300]], {}, yealinkFixtures()],
  ['phones-yealink-add', '/org/cedar-works/phones/add', 'owner', [['click', 'tab', 'Yealink'], ['wait', 300],
    ['fill', 'Phones, one per line', '00:15:65:AB:CD:EF 1106312113402006 T46S 101\n80:5E:C0:A1:B2:C3 803050E072200145 T48S 199\n80:5E:C0:A1:B2:C4 803050E072200146 CP960'], ['wait', 900]], {}, yealinkFixtures()],
  ['phones-yealink-move', '/org/cedar-works/phones/add', 'owner', [['click', 'tab', 'Yealink'], ['wait', 300], ['click', 'button', 'Open a new address'], ['wait', 300]], {}, yealinkFixtures()],
  // A user's change puts itself on the phones (BUILD-LOG 2026-12-14): Add user in each state (form, adding, on the phone system, did not go through, other changes
  // waiting: asked, sent, saved only; cannot be published yet; the phone tick going on to Add phones; the dialog closed meanwhile), then Edit and Remove.
  ['uauto-page', '/org/cedar-works/users', 'owner', [], {}, UA.done],
  ['uauto-add-form', '/org/cedar-works/users', 'owner', ['Add user', ['fill', 'Name', 'Dee Newhire'], ['select', 'Site', 's1']], {}, UA.adding],
  ['uauto-add-adding', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 500]], {}, UA.adding],
  ['uauto-add-done', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 500]], {}, UA.done],
  ['uauto-add-failed', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 500]], {}, UA.failed],
  ['uauto-add-others', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 300]], {}, UA.others],
  ['uauto-add-others-sent', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 300], ['clicklast', 'button', 'Publish everything'], ['wait', 500]], {}, UA.others],
  ['uauto-add-others-saved', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 300], ['clicklast', 'button', 'Save only (publish later)'], ['wait', 500]], {}, UA.others],
  ['uauto-add-blocked', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 500]], {}, UA.blocked],
  ['uauto-add-phone-tick', '/org/cedar-works/users', 'owner', ['Add user', ['fill', 'Name', 'Dee Newhire'], ['select', 'Site', 's1'], ['click', 'checkbox', 'Also set up a phone for them']], {}, UA.phone],
  ['uauto-add-phone', '/org/cedar-works/users', 'owner', ['Add user', ['fill', 'Name', 'Dee Newhire'], ['select', 'Site', 's1'], ['click', 'checkbox', 'Also set up a phone for them'],
    ['clicklast', 'button', 'Add user'], ['wait', 1500], ['click', 'tab', 'Type or paste'], ['fill', 'MAC and serial, one phone per line', '00:0B:82:ED:16:CF 20EYZK0JA0ED16CF']], {}, UA.phone],
  ['uauto-add-hand', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 300]], {}, UA.hand],
  ['uauto-add-hand-sent', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 300], ['clicklast', 'button', 'Publish anyway'], ['wait', 500]], {}, UA.hand],
  ['uauto-add-interrupted', '/org/cedar-works/users', 'owner', [...ADDU, ['wait', 500]], {}, UA.interrupted],
  ['uauto-add-closed-failed', '/org/cedar-works/users', 'owner', [...ADDU, ['key', 'Escape'], ['wait', 4500]], {}, UA.failedLate],
  ['uauto-add-closed-done-phone', '/org/cedar-works/users', 'owner', ['Add user', ['fill', 'Name', 'Dee Newhire'], ['select', 'Site', 's1'], ['click', 'checkbox', 'Also set up a phone for them'],
    ['clicklast', 'button', 'Add user'], ['key', 'Escape'], ['wait', 4500]], {}, UA.phoneSlow],
  ['uauto-add-closed', '/org/cedar-works/users', 'owner', [...ADDU, ['key', 'Escape'], ['wait', 400]], {}, UA.adding],
  ['uauto-edit-form', '/org/cedar-works/users', 'owner', ['Edit Ada Front'], {}, UA.edit],
  ['uauto-edit-done', '/org/cedar-works/users', 'owner', ['Edit Ada Front', ['fill', 'Name', 'Ada Lovelace'], ['clicklast', 'button', 'Save'], ['wait', 500]], {}, UA.edit],
  ['uauto-edit-failed', '/org/cedar-works/users', 'owner', ['Edit Ada Front', ['fill', 'Name', 'Ada Lovelace'], ['clicklast', 'button', 'Save'], ['wait', 500]], {}, UA.editFailed],
  ['uauto-remove-confirm', '/org/cedar-works/users', 'owner', ['Remove Ben Office', ['wait', 300]], {}, UA.remove],
  ['uauto-remove-done', '/org/cedar-works/users', 'owner', ['Remove Ben Office', ['wait', 300], ['clicklast', 'button', 'Remove Ben Office'], ['wait', 500]], {}, UA.remove],
  ['uauto-remove-others', '/org/cedar-works/users', 'owner', ['Remove Ben Office', ['wait', 300], ['clicklast', 'button', 'Remove Ben Office'], ['wait', 300]], {}, UA.removeOthers],
  ['uauto-remove-phone', '/org/cedar-works/users', 'owner', ['Remove Pat Pastor', ['wait', 300]], {}, UA.removePhone],
  // The Users page's own flow (BUILD-LOG 2026-12-13), before a change put itself on the phones: the list with what is not on the phones yet; Add user empty and with its errors;
  // Edit; Remove (allowed, for one never published, and refused four ways); the add-phone page arrived at from the dialog. Adding, editing and removing in their one-step
  // form are the uauto rows above.
  ['users-flow-page', '/org/cedar-works/users', 'owner', [], {}, UF.page],
  ['users-flow-add-empty', '/org/cedar-works/users', 'owner', ['Add user'], {}, UF.add],
  ['users-flow-add-error', '/org/cedar-works/users', 'owner', ['Add user', ['fill', 'Extension', '911'], ['clicklast', 'button', 'Add user']], {}, UF.add],
  ['users-flow-edit', '/org/cedar-works/users', 'owner', ['Edit Ada Front'], {}, UF.edit],
  ['users-flow-remove', '/org/cedar-works/users', 'owner', ['Remove Ben Office', ['wait', 300]], {}, UF.removeOk],
  ['users-flow-remove-new', '/org/cedar-works/users', 'owner', ['Remove Dee Newhire', ['wait', 300]], {}, UF.removeNew],
  ['users-flow-remove-used', '/org/cedar-works/users', 'owner', ['Remove Ada Front', ['wait', 300]], {}, UF.removeUsed],
  ['users-flow-remove-phone', '/org/cedar-works/users', 'owner', ['Remove Pat Pastor', ['wait', 300]], {}, UF.removePhone],
  ['users-flow-remove-original', '/org/cedar-works/users', 'owner', ['Remove Ada Front', ['wait', 300]], {}, UF.removeOriginal],
  ['users-flow-add-phone', '/org/cedar-works/phones/add?site=s1&user=u-102', 'owner', [['click', 'tab', 'Type or paste'], ['fill', 'MAC and serial, one phone per line', '00:0B:82:ED:16:CF 20EYZK0JA0ED16CF']], {},
    { ...ADD, '/tenants/t1/phones': [200, ADD.LIST[1]] }],
  // Call handling (BUILD-LOG 2026-12-17): "When someone calls" in Edit user (the organization's setting followed, Pat's own, a choice the phones would refuse, the Elevator, and the change put on
  // the phones), "When nobody answers" on Call flows (alone, with people who have their own, going out, and asked about other waiting changes), and a site's own.
  ['calls-edit-inherit', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 600], ['scroll']], {}, CR.editInherit],
  ['calls-edit-own', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 600], ['scroll']], {}, CR.editOwn],
  ['calls-edit-choosing', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '20'],
    ['select', 'If they don’t answer', 'box'], ['select', 'Which box', 'office'], ['wait', 800], ['scroll']], {}, CR.editInherit],
  ['calls-edit-problem', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 400], ['select', 'If they don’t answer', 'own-voicemail'], ['wait', 400],
    ['click', 'checkbox', 'Their voicemail box answers'], ['wait', 800], ['scroll']], {}, CR.editInherit],
  ['calls-edit-incomplete', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 400], ['select', 'If they don’t answer', 'user'], ['wait', 800], ['scroll']], {}, CR.editInherit],
  ['calls-edit-elevator', '/org/cedar-works/users', 'owner', ['Edit Elevator', ['wait', 600], ['scroll']], {}, CR.editLift],
  ['calls-edit-done', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '20'],
    ['select', 'If they don’t answer', 'box'], ['select', 'Which box', 'office'], ['wait', 800], ['scroll'], ['clicklast', 'button', 'Save'], ['wait', 600]], {}, CR.editDone],
  ['calls-edit-failed', '/org/cedar-works/users', 'owner', ['Edit Pat Pastor', ['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '20'], ['wait', 800],
    ['clicklast', 'button', 'Save'], ['wait', 600]], {}, CR.editFailed],
  ['calls-org', '/org/cedar-works/call-flows', 'owner', [['wait', 600]], {}, CR.org],
  ['calls-org-none', '/org/cedar-works/call-flows', 'owner', [['wait', 600]], {}, CR.orgNone],
  ['calls-org-choosing', '/org/cedar-works/call-flows', 'owner', [['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '25'],
    ['select', 'If they don’t answer', 'box'], ['select', 'Which box', 'general'], ['wait', 800]], {}, CR.orgNone],
  ['calls-org-done', '/org/cedar-works/call-flows', 'owner', [['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '25'],
    ['select', 'If they don’t answer', 'box'], ['select', 'Which box', 'general'], ['wait', 800], ['clicklast', 'button', 'Save and put on the phones'], ['wait', 600]], {}, CR.orgDone],
  ['calls-org-others', '/org/cedar-works/call-flows', 'owner', [['wait', 400], ['select', 'Ring for', 'custom'], ['fill', 'Seconds to ring', '25'], ['wait', 800],
    ['clicklast', 'button', 'Save and put on the phones'], ['wait', 600]], {}, CR.orgOthers],
  ['calls-sites', '/org/cedar-works/sites', 'owner', [['wait', 600]], {}, CR.sites],
  ['calls-site-dialog', '/org/cedar-works/sites', 'owner', ['Edit when nobody answers at Main office', ['wait', 600]], {}, CR.sites],
  ['users', '/users', 'owner'], ['numbers', '/numbers', 'owner'], ['call-flows', '/call-flows', 'owner'], ['menu-form', '/call-flows', 'owner', 'Change main'], ['setup-wizard', '/overview', 'owner', 'Start again from a template'], ['platform-911', '/platform/911', 'staff'],
  // Many people at once (BUILD-LOG 2026-12-23): the wizard's last step empty, with three people, with errors, after a paste, with two sites; and Import users.
  ...peopleFixtures(PHONE_SYSTEM),
  // the second way out for 911 (docs/911-SECOND-WAY-OUT.md, part 2)
  ['ways911-platform', '/platform/911', 'staff', [], {}, ways911Fixtures()], ['ways911-change', '/platform/911', 'staff', ['Second way out for Elevator, Main office, Cedar Works'], {}, ways911Fixtures()],
  ['ways911-setup', '/platform/911', 'staff', ['Second way out for Annex, Cedar Works', ['select', 'Number for the second way out', '+18285550153']], {}, ways911Fixtures()],
  ['ways911-none', '/platform/911', 'staff', ['Second way out for Elm Street, Elm Street Dental'], {}, ways911Fixtures()],
  ['ways911-sites', '/org/cedar-works/sites', 'owner', [['wait', 600]], {}, twoWays(E911)],
  // The buttons on desk phones (docs/PHONE-BUTTONS.md).
  ...buttonsFixtures(),
  // Moving numbers in from another provider (docs/PORTING.md): staff's list and pages, then the customer's own.
  ...transfersFixtures(PHONE_SYSTEM, tenant()),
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
  // P11: the People list with each colleague's state and a parked call; then a call up, a colleague's Transfer opening the picker.
  ['calls-people', '/org/cedar-works/calls', 'user', [['wait', 300]], { ...ENROLLED, presence: PRESENCE }],
  ['calls-people-transfer', '/org/cedar-works/calls', 'user', ['Answer', ['wait', 300], 'Transfer to Ada Front', ['wait', 300]],
    { ...ENROLLED, ring: DANA, presence: PRESENCE }],
  // P6c: the gateway says its states are stale (vox-agent's live keeps failing): the list shows them as last known, and no parked call.
  ['calls-people-stale', '/org/cedar-works/calls', 'user', [['wait', 800]], { ...ENROLLED, presence: { ...PRESENCE, stale: true } }],
  ['my-phone', '/org/cedar-works/my-phone', 'user', [], ENROLLED,
    { '/me/devices': [200, { devices: [device({}), device({ id: 'd-ios', platform: 'ios', label: 'Ben’s iPhone', model: 'iPhone 15', created_at: '2026-12-11T10:00:00Z', last_seen_at: '2026-12-11T18:00:00Z' })] }] }],
  ['my-phone-not-linked', '/org/cedar-works/my-phone', 'user', [], {}, { '/tenants/t1/me/lines': [200, { lines: [] }] }],
  ['users-apps', '/org/cedar-works/users', 'owner', ['Manage the PhotonVox app for Ben Office'], {}],
  ['pairing-code', '/org/cedar-works/users', 'owner', ['Manage the PhotonVox app for Ben Office', ['wait', 300], 'Pair a phone'], {}],
  ['pairing-code-links', '/org/cedar-works/users', 'owner', ['Manage the PhotonVox app for Ben Office', ['wait', 300], 'Pair a phone', ['text', 'Links']], {}],
  ['users-ring', '/org/cedar-works/users', 'owner', [], {}],
].filter(([name]) => !only || name.includes(only))

mkdirSync(OUT, { recursive: true })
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
      const ctx = await browser.newContext({ viewport, deviceScaleFactor: Number(process.env.SHOT_SCALE || 1), permissions: ['clipboard-read', 'clipboard-write'] })
      if (process.env.SHOT_THEME) await ctx.addInitScript((t) => document.addEventListener('DOMContentLoaded', () => { document.documentElement.dataset.theme = t }), process.env.SHOT_THEME)
      if (who !== 'signedout') await ctx.addInitScript(() => sessionStorage.setItem('pv-dev-token', 'screenshot'))
      await ctx.addInitScript((sc) => sessionStorage.setItem('pv-fake-calling', JSON.stringify(sc)), scenario ?? {})
      const table = { ...answers(who), ...(typeof fixtures === 'function' ? fixtures() : fixtures) }      // a function: a table of its own for each size (state kept by its fixtures starts again)
      await ctx.route(`${API}/**`, async (r) => {
        const url = new URL(r.request().url())
        const hit = table[`${r.request().method()} ${url.pathname}`] ?? table[url.pathname + url.search] ?? table[url.pathname]
        if (r.request().method() === 'OPTIONS') return r.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' } })
        const [status, answer] = hit ?? [404, { detail: 'no fixture' }]
        const body = typeof answer === 'function' ? answer(sent(r.request())) : answer          // a fixture that changes with what was asked before (a publish started), and with what was sent
        return r.fulfill({ status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) })
      })
      await ctx.route(`${DIRECTORY_API}/**`, async (r) => r.request().method() === 'OPTIONS'
        ? r.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' } })
        : r.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(APPS) }))
      const page = await ctx.newPage()
      const said = []
      page.on('dialog', (d) => { said.push(d.message()); void d.accept() })                // a confirm (Remove): accepted, and its words kept
      await page.goto(`http://localhost:${PORT}${route}`)
      await page.waitForTimeout(700)
      for (const step of Array.isArray(click) ? click : click ? [click] : []) {     // a dialog opened from the page, a call answered…
        if (Array.isArray(step) && step[0] === 'wait') await page.waitForTimeout(step[1])
        else if (Array.isArray(step) && step[0] === 'scroll') {          // a long dialog: its end (the part that was written last)
          await page.evaluate(() => { for (const e of document.querySelectorAll('.ph-modal-backdrop')) e.scrollTop = e.scrollHeight })
          await page.waitForTimeout(150)
        } else if (Array.isArray(step) && step[0] === 'key') { await page.keyboard.press(step[1]); await page.waitForTimeout(200) }
        else if (Array.isArray(step) && step[0] === 'clicklast') { await page.getByRole(step[1], { name: step[2], exact: true }).last().click(); await page.waitForTimeout(300) }
        else if (Array.isArray(step) && step[0] === 'click') { await page.getByRole(step[1], { name: step[2] }).first().click(); await page.waitForTimeout(200) }
        else if (Array.isArray(step) && step[0] === 'text') { await page.getByText(step[1], { exact: true }).first().click(); await page.waitForTimeout(200) }      // a <summary>, which has no role to ask for
        else if (Array.isArray(step) && step[0] === 'files') { await page.locator(step[1]).setInputFiles(step[2].map((name) => ({ name, mimeType: 'text/csv', buffer: Buffer.from('x') }))); await page.waitForTimeout(400) }
        else if (Array.isArray(step) && step[0] === 'select') { await page.getByLabel(step[1], { exact: true }).selectOption(step[2]); await page.waitForTimeout(150) }
        else if (Array.isArray(step) && step[0] === 'type') {            // by keyboard, where the focus is: words are typed, a key is given as {Enter}
          for (const k of step.slice(1)) await (/^\{\w+\}$/.test(k) ? page.keyboard.press(k.slice(1, -1)) : page.keyboard.type(k))
          await page.waitForTimeout(100)
        } else if (Array.isArray(step) && step[0] === 'paste') {           // a real paste, as from a spreadsheet
          await page.getByLabel(step[1]).focus()
          await page.evaluate((t) => navigator.clipboard.writeText(t), step[2])
          await page.keyboard.press('Control+V')
          await page.waitForTimeout(200)
        } else if (Array.isArray(step)) await page.getByLabel(step[1]).fill(step[2])
        else { await page.getByRole('button', { name: step, exact: true }).first().click(); await page.waitForTimeout(400) }
      }
      await page.screenshot({ path: `${OUT}/${name}-${size}.png`, fullPage: true })
      if (said.length) writeFileSync(`${OUT}/${name}-${size}.dialog.txt`, said.join('\n') + '\n')
      // A page must not scroll sideways at any size (the layout rule); report it rather than hide it.
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
      if (overflow > 0) console.log(`HORIZONTAL SCROLL ${name} ${size}: ${overflow}px`)
      // Nor may a table be wider than the room it is given, which hides its last columns (the row actions) behind a scroll nobody sees.
      const clipped = await page.evaluate(() => [...document.querySelectorAll('.ph-table-wrap')].map((w) => w.scrollWidth - w.clientWidth).filter((n) => n > 0))
      if (clipped.length) console.log(`CLIPPED TABLE ${name} ${size}: ${clipped.join(', ')}px`)
      await ctx.close()
    }
    console.log('shot', name)
  }
} finally {
  await browser.close()
  stop()
}
