// The monitoring pane's customer level in the Dashboard (docs/STEP5-PLAN.md §3.12, WP6): one test per state of the Phones card and the
// problems (all working, one offline with since, a site outage in one sentence, the engine down, PhotonVox blind, stale, not read yet,
// GDMS not connected, extensions without a phone, an app device, phones being checked after a restart, phones the engine doesn't ping), a
// viewer without the capability (no buttons), a user (NotForYou), the nav badge and a site home's status card. The answers are shaped as api/app/monitor/pane.py gives them (src/test/dashboard.ts).
import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { Dashboard } from '../api/types'
import { BUSY, card, offline, SITES, site, trouble } from '../test/dashboard'
import { meWith, OWNER, renderApp, USER } from '../test/helpers'
import { DashboardPage } from './Dashboard'

const B = '/tenants/t1/dashboard'
const ENGINE = "Photon's phone engine isn't working right. Photon is on it."
const RESTART = 'The phone engine restarted; phones are reconnecting.'
const restarted = { reason: 'restarted' as const, words: RESTART, since: '2026-11-12T20:28:00Z' }
const VIEWER = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view', 'vox.self.manage'] }

const page = (data: Dashboard, me = meWith(OWNER)) => renderApp(<DashboardPage />, { me, routes: { [`GET ${B}`]: data } })
const phonesCard = async () => {
  const now = await screen.findByRole('region', { name: 'Right now' })
  return within(now).getByText('phones online').closest('.pv-dash-phones') as HTMLElement
}

beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-12T20:30:00Z')) })
afterEach(() => { vi.useRealTimers() })

describe('the Phones card', () => {
  it('every phone working', async () => {
    page({ ...BUSY, problems: [], phones: card({ online: 22, offline: [], sites: [site({ total: 22, online: 22 })] }) })
    const c = await phonesCard()
    expect(within(c).getByText('22 of 22')).toBeInTheDocument()
    expect(within(c).getByRole('meter', { name: '22 of 22 phones online' })).toBeInTheDocument()
    expect(within(c).getByText('Every phone is connected.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /problem/i })).toBeNull()
  })

  it('one phone offline says since when and why, and its problem says whose it is and what callers get', async () => {
    page(BUSY)
    const c = await phonesCard()
    expect(within(c).getByText('21 of 22')).toBeInTheDocument()
    const row = within(c).getByRole('list', { name: 'Phones offline' })
    expect(row).toHaveTextContent('Conference room (110), offline since 1:02 PMNot connected: the phone, its network cable or its power.')
    const problems = screen.getByRole('region', { name: 'A problem' })
    expect(within(problems).getByText('Phone')).toHaveClass('ph-badge-warning')
    expect(problems).toHaveTextContent('Since 1:02 PM · Headquarters · Meanwhile, calls to this phone go to voicemail.')
  })

  it('a site outage is one sentence, not one line per phone', async () => {
    const words = 'Headquarters lost its connection: all 14 phones went offline together. Usually the site’s internet or power.'
    const folded = Array.from({ length: 14 }, (_, i) => offline({ id: `e${i}`, extension: `1${i}`, name: `Desk ${i}`, folded: true, verdict: 'site_offline' }))
    page({ ...BUSY, problems: [trouble({ kind: 'site_offline', severity: 'error', whose: 'site', words, meanwhile: 'Meanwhile, calls to these phones go to voicemail.' })],
      phones: card({ online: 8, offline: [...folded, offline({ id: 'e9', extension: '209', name: 'Old fax', site: 's2', since: '2026-11-10T15:00:00Z' })],
        sites: [site({ state: 'outage', outage: true, online: 0, offline: 14, since: '2026-11-12T18:02:00Z', words, summary: 'down' }),
          site({ id: 's2', name: 'Distribution Center', state: 'some_offline', online: 8, total: 9 })] }) })
    const c = await phonesCard()
    expect(within(c).getByText(words)).toBeInTheDocument()
    expect(c).toHaveTextContent('(since 1:02 PM)')
    expect(within(c).getByRole('meter')).toHaveAttribute('aria-valuenow', '8')
    expect(within(c).queryByText('Desk 3')).toBeNull()                                  // told by the sentence
    expect(within(c).getByRole('list', { name: 'Phones offline' })).toHaveTextContent('Old fax (209), offline since Nov 10, 10:00 AM')
    expect(within(screen.getByRole('region', { name: 'A problem' })).getByText('Site')).toHaveClass('ph-badge-error')
  })

  it('a restart: phones being checked say why in the rules’ words, never offline, never red (STEP5-PLAN §3.1)', async () => {
    page({ ...BUSY, problems: [], phones: card({ online: 2, total: 7, unknown: 5, offline: [], checking: restarted,
      sites: [site({ state: 'unknown', online: 2, unknown: 5, total: 7, summary: 'unknown', short: 'Checking the phones' })] }) })
    const c = await phonesCard()
    expect(within(c).getByText('2 of 7')).toBeInTheDocument()
    expect(c).toHaveTextContent(`${RESTART} (since 3:28 PM)`)
    expect(c).toHaveTextContent('5 phones being checked.')
    expect(c.querySelector('.pv-meter-fill')).toHaveClass('pv-tone-info')
    expect(c.querySelector('.pv-tone-error, .pv-tone-warning')).toBeNull()
    expect(within(c).queryByRole('list', { name: 'Phones offline' })).toBeNull()
  })

  it('every phone being checked: no "0 of N", which reads as an outage', async () => {
    page({ ...BUSY, problems: [], phones: card({ online: 0, total: 23, unknown: 23, offline: [], checking: { reason: 'engine', since: null,
      words: 'The phone engine is reconnecting phones.' } }) })
    const c = await phonesCard()
    expect(within(c).getByText('—')).toBeInTheDocument()
    expect(c).not.toHaveTextContent('0 of 23')
    expect(within(c).queryByRole('meter')).toBeNull()
    expect(c).toHaveTextContent('The phone engine is reconnecting phones.23 phones being checked.')
  })

  it('phones being checked beside one offline: the color is what is known', async () => {
    page({ ...BUSY, phones: card({ online: 9, total: 23, unknown: 13, checking: restarted }) })
    expect((await phonesCard()).querySelector('.pv-meter-fill')).toHaveClass('pv-tone-warning')          // 9 of the 10 known
  })

  it('where the engine doesn’t ping, the card says a pulled cable shows only when the registration expires (decision 4)', async () => {
    const words = 'This engine doesn’t ping phones, so a pulled cable shows only when the registration expires.'
    page({ ...BUSY, phones: card({ online: 22, total: 22, offline: [], unverified: 22, unverified_words: words }) })
    const c = await phonesCard()
    expect(c).toHaveTextContent(`Every phone is registered.More about these phones${words}`)   // the longer notes sit behind one line
    expect(c).not.toHaveTextContent('Every phone is connected.')
  })

  it('the engine down: Photon’s problem in one sentence, no phone blamed', async () => {
    page({ ...BUSY, problems: [], phones: card({ state: 'engine_down', words: ENGINE, since: '2026-11-12T20:01:00Z', online: null, unknown: null, offline: [], devices: null }) })
    const c = await phonesCard()
    expect(within(c).getByText('—')).toBeInTheDocument()
    expect(c).toHaveTextContent(`${ENGINE} (since 3:01 PM)`)
    expect(c).toHaveClass('ph-edge-error')
    expect(within(c).queryByRole('meter')).toBeNull()
  })

  it.each([
    ['blind', "We can't see this phone system right now.", '2026-11-12T20:20:00Z', '(since 3:20 PM)'],
    ['stale', "Live phone status isn't available right now.", '2026-11-12T20:25:00Z', '(since 3:25 PM)'],
    ['none', "Live phone status isn't available yet.", null, ''],
  ] as const)('%s: says so, with no counts', async (state, words, since, shown) => {
    page({ ...BUSY, problems: [], phones: card({ state, words, since, stale: state !== 'blind', online: null, unknown: null, offline: [], devices: null }),
      sources: { engine: { state, since, as_of: since }, gdms: { state: 'not_connected', as_of: null } } })
    const c = await phonesCard()
    expect(c).toHaveTextContent(`${words}${shown ? ` ${shown}` : ''}`)
    expect(c).toHaveClass('ph-edge-info')
    expect(within(c).getByText('—')).toBeInTheDocument()
    expect(c).toHaveTextContent('From the phone system · Grandstream GDMS: not connected yet')     // no "read at" while it can't be shown
  })

  it('blind: the calls in progress are not available right now (not "not switched on")', async () => {
    page({ ...BUSY, unavailable: ['live'], now: null, problems: [],
      phones: card({ state: 'blind', words: "We can't see this phone system right now.", online: null, offline: [] }),
      sources: { engine: { state: 'blind', since: null, as_of: null }, gdms: { state: 'not_connected', as_of: null } } })
    const now = await screen.findByRole('region', { name: 'Right now' })
    expect(within(now).getByText('Not available right now.')).toBeInTheDocument()
  })

  it('GDMS not connected reads in neutral gray, never as a failure', async () => {
    page(BUSY)
    const from = within(await phonesCard()).getByText(/Grandstream GDMS/)
    expect(from).toHaveTextContent('From the phone system, read 3:29 PM · Grandstream GDMS: not connected yet')
    expect(from).toHaveClass('ph-hint')
    expect(from.closest('.ph-error, .ph-badge-error')).toBeNull()
  })

  it('Photon’s GDMS account connected is never "not connected yet"', async () => {
    page({ ...BUSY, sources: { engine: BUSY.sources!.engine, gdms: { state: 'connected', as_of: null } } })
    expect(within(await phonesCard()).getByText(/Grandstream GDMS/)).toHaveTextContent('Grandstream GDMS: connected (each phone’s status is on the Phones page)')
  })

  it('a source Step 4 connects is named as it reads', async () => {
    page({ ...BUSY, sources: { engine: BUSY.sources!.engine, gdms: { state: 'ok', as_of: null } } })
    expect(within(await phonesCard()).getByText(/Grandstream GDMS: ok/)).toBeInTheDocument()
  })

  it('extensions without a phone are counted, never offline', async () => {
    page({ ...BUSY, phones: card({ online: 7, total: 7, offline: [], no_phone: 3, app_only: 1, not_monitored: 1, sites: [] }) })
    const c = await phonesCard()
    expect(within(c).getByText('7 of 7')).toBeInTheDocument()
    expect(c).toHaveTextContent('3 extensions without a phone (1 uses only the PhotonVox app) · 1 extension not monitored')
    expect(within(c).queryByRole('list', { name: 'Phones offline' })).toBeNull()
  })

  it('an app device is counted on its own, not as a phone online', async () => {
    page({ ...BUSY, phones: card({ online: 21, total: 22, apps: 2, no_phone: 2, app_only: 2 }) })
    const c = await phonesCard()
    expect(c).toHaveTextContent('2 extensions without a phone (2 use only the PhotonVox app) · 2 PhotonVox apps connected, not counted as phones')
    expect(within(c).getByText('21 of 22')).toBeInTheDocument()
  })

  it('a door station, phones being checked, a long list, and nothing connected yet', async () => {
    const many = Array.from({ length: 8 }, (_, i) => offline({ id: `e${i}`, extension: `1${i}`, name: `Desk ${i}`, since: null }))
    page({ ...BUSY, phones: card({ online: 3, total: 13, unknown: 2, offline: [offline({ id: 'gate', kind: 'door', name: 'Side gate', extension: '150' }), ...many] }) })
    const c = await phonesCard()
    expect(c).toHaveTextContent('Side gate (150) door station, offline since 1:02 PM')
    expect(c).toHaveTextContent('Desk 0 (10), offline')
    expect(c).toHaveTextContent('and 3 more')
    expect(c).toHaveTextContent('2 phones being checked.')
    expect(within(c).getByRole('meter')).toHaveAttribute('aria-valuenow', '3')
  })

  it('no phone connected yet, and an answer without the card', async () => {
    page({ ...BUSY, phones: card({ online: 0, total: 0, offline: [], sites: [], devices: 0 }) })
    expect(within(await phonesCard()).getByText('No phone has connected yet.')).toBeInTheDocument()
  })

  it('the app alone', async () => {
    page({ ...BUSY, phones: card({ apps: 1 }) })
    expect(await phonesCard()).toHaveTextContent('1 PhotonVox app connected, not counted as phones')
  })

  it('a card that cannot be shown, from an answer without its sources', async () => {
    page({ ...BUSY, sources: undefined, phones: card({ state: 'stale', words: "Live phone status isn't available right now.", online: null, offline: [] }) })
    const c = await phonesCard()
    expect(c).toHaveTextContent("Live phone status isn't available right now.")
    expect(c).not.toHaveTextContent('Grandstream')
  })

  it('an older answer without the Phones card says it is not available', async () => {
    page({ ...BUSY, phones: null, problems: undefined, sources: undefined })
    const c = await phonesCard()
    expect(within(c).getByText('Not available yet.')).toBeInTheDocument()
    expect(within(c).queryByText(/Grandstream/)).toBeNull()
  })
})

describe('the problems', () => {
  it('in the order the API gives (the most urgent first), with whose, since, where, back to normal and an acknowledgement', async () => {
    page({ ...BUSY, problems: [
      trouble({ id: 'a', kind: 'emergency_call', severity: 'error', whose: 'site', words: '911 was called from Sam Ortiz (101) at Headquarters.', meanwhile: null }),
      trouble({ id: 'b', kind: 'trunk_trouble', severity: 'error', whose: 'carrier', words: 'Outside calls are not getting through.', site: null, site_name: null, meanwhile: null,
        acknowledged: { at: '2026-11-12T20:10:00Z', by: 'Ada Owner', note: 'carrier ticket 88' } }),
      trouble({ id: 'c', kind: 'engine_down', whose: 'photon', words: ENGINE, site: null, site_name: null, meanwhile: null, since: null, acknowledged: { at: null, by: null, note: null } }),
      trouble({ id: 'd', cleared_at: '2026-11-12T20:25:00Z' })] })
    const region = await screen.findByRole('region', { name: '4 problems' })
    const items = within(region).getAllByRole('listitem')
    expect(items.map((i) => within(i).getAllByText(/./)[0].textContent)).toEqual(['Site', 'Carrier', 'Photon', 'Back to normal'])
    expect(items[0]).toHaveTextContent('911 was called from Sam Ortiz (101) at Headquarters.Since 1:02 PM · Headquarters')
    expect(items[1]).toHaveTextContent('Acknowledged by Ada Owner: carrier ticket 88')
    expect(items[2]).toHaveTextContent('Acknowledged')
    expect(items[2]).not.toHaveTextContent('Since')
    expect(items[3]).toHaveTextContent('Back since 3:25 PM · Headquarters')
    expect(items[3]).not.toHaveTextContent('Meanwhile')                                   // back to normal: callers reach the phone again
    expect(items[3]).toHaveClass('ph-edge-ok')
  })

  it('one site: the site’s name is not repeated', async () => {
    page({ ...BUSY, sites: [SITES[0]], problems: [trouble()] })
    expect(await screen.findByRole('region', { name: 'A problem' })).toHaveTextContent('Since 1:02 PM · Meanwhile')
  })

  const address = trouble({ kind: 'emergency_address_invalid', whose: 'config', severity: 'error', words: 'The 911 address of Headquarters was rejected.', meanwhile: null })

  it('one who may set 911 addresses may fix a rejected one from here', async () => {
    page({ ...BUSY, problems: [address, trouble({ id: 'p2' })] })
    const mine = await screen.findByRole('region', { name: '2 problems' })
    expect(within(mine).getByRole('link', { name: 'Fix the 911 address' })).toHaveAttribute('href', '/org/t1/sites')
  })

  it('a viewer without the capability gets the words and no buttons', async () => {
    page({ ...BUSY, problems: [address, trouble({ id: 'p2' })] }, meWith(VIEWER))
    const theirs = await screen.findByRole('region', { name: '2 problems' })
    expect(theirs).toHaveTextContent('The 911 address of Headquarters was rejected.')
    expect(within(theirs).queryAllByRole('link')).toEqual([])
    expect(within(theirs).queryAllByRole('button')).toEqual([])
  })

  it('a user is told the dashboard is not theirs, and nothing is asked of the API', async () => {
    const { calls } = renderApp(<DashboardPage />, { me: meWith(USER), routes: {} })
    expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
    expect(calls.filter((c) => c.path.startsWith(B))).toEqual([])
  })
})

describe('the nav badge and a site home', () => {
  const CEDAR = { ...OWNER, slug: 'cedar-works' }
  const SITE_LIST = [{ id: 's1', slug: 'demo-hq', name: 'Headquarters', address: '', timezone: 'America/New_York' }]
  const app = (route: string, routes: Record<string, unknown>, me = meWith(CEDAR)) =>
    renderApp(<App />, { route, me, bare: true, routes: { 'GET /tenants/t1/phone-system': null, 'GET /tenants/t1/sites': SITE_LIST, ...routes } })

  it('the Dashboard item counts the open problems, in words for screen readers', async () => {
    app('/org/cedar-works/sites', { 'GET /tenants/t1/problems': { problems: [trouble(), trouble({ id: 'p2' })], open: 2 } })
    const link = await screen.findByRole('link', { name: 'Dashboard, 2 open problems' })
    expect(within(link).getByText('2')).toHaveAttribute('aria-hidden', 'true')
  })

  it.each([
    ['none open', { problems: [], open: 0 }],
    ['a failed read', new Response('{}', { status: 500 })],
  ])('%s: no badge', async (_name, answer) => {
    const { calls } = app('/org/cedar-works/sites', { 'GET /tenants/t1/problems': answer })
    await waitFor(() => expect(calls.some((c) => c.path === '/tenants/t1/problems')).toBe(true))
    await screen.findByRole('heading', { name: 'Sites' })
    expect(screen.getByRole('link', { name: 'Dashboard' })).toBeInTheDocument()
  })

  it('a user is not asked about problems', async () => {
    const { calls } = app('/org/cedar-works/my-phone', { 'GET /tenants/t1/me/lines': { lines: [] }, 'GET /me/devices': { devices: [] } },
      meWith({ ...USER, slug: 'cedar-works' }))
    await screen.findByRole('heading', { name: 'My phone' })
    expect(calls.filter((c) => c.path.includes('/problems'))).toEqual([])
  })

  it('a site home shows its phones above the site’s setup', async () => {
    const { calls } = app('/org/cedar-works/site/demo-hq', { [`GET ${B}/phones?site=demo-hq`]: { published: true, site: 's1', timezone: 'America/New_York', problems: [trouble()],
      phones: card({ online: 13, total: 14, sites: [site({ state: 'some_offline', online: 13, total: 14, summary: 'attention' })] }) } })
    const status = await screen.findByRole('region', { name: 'Phones' })
    expect(within(status).getByText('Needs a look')).toHaveClass('ph-badge-warning')
    expect(status).toHaveTextContent('13 of 14 phones online')
    expect(status).toHaveTextContent('Conference room (110), offline since 1:02 PM')
    expect(status).toHaveTextContent('1 open problem ·')
    expect(within(status).getByRole('link', { name: 'This site’s dashboard' })).toHaveAttribute('href', '/org/cedar-works/?site=demo-hq')
    expect(await screen.findByRole('heading', { level: 1, name: 'Headquarters' })).toBeInTheDocument()
    expect(calls.filter((c) => c.path.startsWith(`${B}?`) || c.path === B)).toEqual([])          // the snapshot alone, never the engine read
  })

  it.each([
    ['an outage', card({ offline: [], sites: [site({ outage: true, state: 'outage', summary: 'down', since: '2026-11-12T18:02:00Z', words: 'Headquarters lost its connection.' })] }),
      'Down', 'Headquarters lost its connection. since 1:02 PM'],
    ['an outage the rules see first', card({ offline: [], sites: [site({ outage: true, state: 'outage', summary: 'down', words: 'Lost its connection · 0 of 14 phones online' })] }),
      'Down', 'Lost its connection · 0 of 14 phones online'],
    ['no phones yet', card({ offline: [], sites: [] }), null, 'No phone has connected at this site yet.'],
    ['the engine down', card({ state: 'engine_down', words: ENGINE, since: '2026-11-12T20:01:00Z', online: null, offline: [] }), 'Down', `${ENGINE} since 3:01 PM`],
    ['phones being checked', card({ offline: [], checking: restarted, sites: [site({ state: 'unknown', summary: 'unknown', online: 10, unknown: 4 })] }),
      'Checking', `10 of 14 phones online4 phones being checked: ${RESTART}`],
    ['every phone being checked', card({ offline: [], checking: restarted, sites: [site({ state: 'unknown', summary: 'unknown', online: 0, unknown: 14 })] }),
      'Checking', RESTART],
    ['not read yet', card({ state: 'none', words: "Live phone status isn't available yet.", since: null, online: null, offline: [] }), 'Checking', "Live phone status isn't available yet."],
  ])('a site home with %s', async (_name, phones, badge, words) => {
    app('/org/cedar-works/site/demo-hq', { [`GET ${B}/phones?site=demo-hq`]: { published: true, site: 's1', timezone: 'America/New_York', problems: [], phones } })
    const status = await screen.findByRole('region', { name: 'Phones' })
    if (badge) expect(within(status).getByText(badge)).toBeInTheDocument()
    else expect(status.querySelector('.ph-badge')).toBeNull()
    expect(status).toHaveTextContent(words)
    expect(status).not.toHaveTextContent('open problem')
  })

  it('a site home from an answer without problems', async () => {
    app('/org/cedar-works/site/demo-hq', { [`GET ${B}/phones?site=demo-hq`]: { published: true, site: 's1', phones: card({ sites: [site()] }) } })
    expect(await screen.findByRole('region', { name: 'Phones' })).toHaveTextContent('14 of 14 phones online')
  })

  it('a site home before the phone system runs shows only the site', async () => {
    app('/org/cedar-works/site/demo-hq', { [`GET ${B}/phones?site=demo-hq`]: { published: false, site: null } })
    expect(await screen.findByRole('heading', { level: 1, name: 'Headquarters' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Phones' })).toBeNull()
  })
})
