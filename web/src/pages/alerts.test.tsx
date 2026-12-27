// Alerts (docs/STEP5-PLAN.md §3.7, WP7): Acknowledge and Snooze in the Dashboard's problems (only what the server offers), Settings →
// Alerts (the fixed set, who is told, each site's settings, the extra addresses, "email me", the last week with what was emailed), and the
// trunk card's "Photon was told at". The answers are shaped as api/app/routes/alerts.py gives them.
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AlertSettings, AlertSite, RecentAlerts, RecentProblem } from '../api/monitor'
import type { Dashboard } from '../api/types'
import { BUSY, trouble } from '../test/dashboard'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { AlertsPage, FIXED, goes, told, whoIsTold } from './Alerts'
import { DashboardPage } from './Dashboard'

const T = '/tenants/t1'
const VIEWER = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view', 'vox.self.manage'] }

beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-12T20:30:00Z')) })
afterEach(() => { vi.useRealTimers() })

// ---- the Dashboard's problems ----

describe('acknowledging and snoozing a problem', () => {
  const site = trouble({ id: 'p1', kind: 'site_offline', severity: 'error', whose: 'site', words: 'Headquarters lost its connection.', actions: ['acknowledge', 'snooze'] })

  it('acknowledges with a note, then reads the dashboard again', async () => {
    const user = userEvent.setup()
    let n = 0
    const { calls } = renderApp(<DashboardPage />, { routes: {
      [`GET ${T}/dashboard`]: () => ({ ...BUSY, problems: [n++ ? { ...site, actions: ['withdraw', 'snooze'], acknowledged: { at: 'x', by: 'Ada Owner', note: 'ISP ticket 123' } } : site] }),
      [`POST ${T}/problems/p1/acknowledge`]: { id: 'p1' },
    } })
    const list = await screen.findByRole('region', { name: 'A problem' })
    await user.click(within(list).getByRole('button', { name: 'Acknowledge' }))
    expect(within(list).getByText(/contacts are not emailed about it/)).toBeInTheDocument()
    await user.type(within(list).getByLabelText(/Note/), '  ISP ticket 123 ')
    await user.click(within(list).getByRole('button', { name: 'Acknowledge' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ note: 'ISP ticket 123' }))
    expect(await within(list).findByText('Acknowledged by Ada Owner: ISP ticket 123')).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: 'Withdraw acknowledgement' })).toBeInTheDocument()
  })

  it('cancels an acknowledgement and a snooze without asking anything', async () => {
    const user = userEvent.setup()
    const { calls } = renderApp(<DashboardPage />, { routes: { [`GET ${T}/dashboard`]: { ...BUSY, problems: [site] } } })
    const list = await screen.findByRole('region', { name: 'A problem' })
    await user.click(within(list).getByRole('button', { name: 'Acknowledge' }))
    await user.click(within(list).getByRole('button', { name: 'Cancel' }))
    await user.click(within(list).getByRole('button', { name: 'Snooze this site’s alerts' }))
    expect(within(list).getByRole('group', { name: 'Snooze this site’s alerts' })).toBeInTheDocument()
    await user.click(within(list).getByRole('button', { name: 'Cancel' }))
    expect(calls.filter((c) => c.method !== 'GET')).toEqual([])
  })

  it('withdraws an acknowledgement, snoozes a site for a time, and ends a snooze', async () => {
    const user = userEvent.setup()
    const acked = { ...site, actions: ['withdraw' as const, 'snooze' as const], acknowledged: { at: 'x', by: 'Ada Owner', note: null } }
    const snoozed = trouble({ id: 'p2', site: 's2', kind: 'phone_offline', actions: ['acknowledge', 'snooze'], snoozed_until: '2026-11-12T22:00:00Z' })
    const { calls } = renderApp(<DashboardPage />, { routes: {
      [`GET ${T}/dashboard`]: { ...BUSY, problems: [acked, snoozed] },
      [`DELETE ${T}/problems/p1/acknowledge`]: { id: 'p1' }, [`POST ${T}/sites/s1/snooze`]: { site: 's1' }, [`POST ${T}/sites/s2/snooze`]: { site: 's2' },
    } })
    const list = await screen.findByRole('region', { name: '2 problems' })
    expect(within(list).getByText('This site’s alerts are snoozed until 5:00 PM.')).toBeInTheDocument()
    await user.click(within(list).getByRole('button', { name: 'Withdraw acknowledgement' }))
    await user.click(within(list).getByRole('button', { name: 'Snooze this site’s alerts' }))
    await user.click(within(list).getByRole('button', { name: 'For 4 hours' }))
    await user.click(within(list).getByRole('button', { name: 'End the snooze' }))
    await waitFor(() => expect(calls.filter((c) => c.method !== 'GET').map((c) => [c.method, c.path, c.body])).toEqual([
      ['DELETE', `${T}/problems/p1/acknowledge`, undefined],
      ['POST', `${T}/sites/s1/snooze`, { until: '2026-11-13T00:30:00.000Z' }],
      ['POST', `${T}/sites/s2/snooze`, { until: null }],
    ]))
  })

  it('says why an action failed', async () => {
    const user = userEvent.setup()
    renderApp(<DashboardPage />, { routes: {
      [`GET ${T}/dashboard`]: { ...BUSY, problems: [site] },
      [`POST ${T}/problems/p1/acknowledge`]: () => new Response(JSON.stringify({ detail: { code: 'no_problem', detail: 'There is no such open problem.' } }), { status: 404 }),
    } })
    const list = await screen.findByRole('region', { name: 'A problem' })
    await user.click(within(list).getByRole('button', { name: 'Acknowledge' }))
    await user.click(within(list).getByRole('button', { name: 'Acknowledge' }))
    expect(await within(list).findByRole('alert')).toHaveTextContent('There is no such open problem.')
  })

  it('offers nothing on a problem back to normal, and nothing the server did not offer', async () => {
    renderApp(<DashboardPage />, { routes: { [`GET ${T}/dashboard`]: { ...BUSY, problems: [
      { ...site, cleared_at: '2026-11-12T20:20:00Z' }, trouble({ id: 'p3', actions: [] }), trouble({ id: 'p4' })] } } })
    const list = await screen.findByRole('region', { name: '3 problems' })
    expect(within(list).queryAllByRole('button')).toEqual([])
  })
})

describe('the trunk card', () => {
  it('says when Photon was told, in the site’s time', async () => {
    const data: Dashboard = { ...BUSY, trunk: { state: 'trouble', words: 'Outside calls are not getting through since 2026-11-12T20:10:00Z. Photon was told at 2026-11-12T20:12:00Z.',
      gateways: 1, last_in: null, last_out: null, told: '2026-11-12T20:12:00Z' } }
    renderApp(<DashboardPage />, { routes: { [`GET ${T}/dashboard`]: data } })
    expect(await screen.findByText('Outside calls are not getting through since 3:10 PM. Photon was told at 3:12 PM.')).toBeInTheDocument()
  })
})

// ---- Settings → Alerts ----

const siteRow = (o: Partial<AlertSite> = {}): AlertSite => ({ id: 's1', name: 'Headquarters', timezone: 'America/New_York', has_hours: true, can_change: true,
  confirm_min: 5, phone_offline_min: null, open_hours_only: false, snoozed_until: null, ...o })
const SETTINGS: AlertSettings = {
  mode: 'on', sites: [siteRow(), siteRow({ id: 's2', name: 'Distribution Center', has_hours: false, phone_offline_min: 60, open_hours_only: false,
    snoozed_until: '2026-11-12T23:00:00Z' })],
  staff_address_set: true, extra_emails: ['frontdesk@example.com'], can_change_extra: true, mail_me: true,
  who: { source: 'partner', people: 2, extra: 1 },
  ranges: { confirm_min: [1, 15], phone_offline_min: [5, 1440], extra_emails: 5, snooze_days: 7 },
}
const problem = (o: Partial<RecentProblem> = {}): RecentProblem => ({ id: 'r1', kind: 'site_offline', words: 'Headquarters lost its connection.', site: 's1',
  site_name: 'Headquarters', since: '2026-11-12T18:02:00Z', cleared_at: null, closed_at: null, close_reason: null, acknowledged: false,
  start: { status: 'sent', reason: null, to: 2, at: '2026-11-12T18:07:00Z' }, recovery: null, ...o })
const RECENT: RecentAlerts = { mode: 'on', problems: [problem(), problem({ id: 'r2', kind: 'phone_offline', site_name: null, acknowledged: true, start: null,
  cleared_at: '2026-11-12T18:03:00Z', recovery: { status: 'sent', reason: null, to: 1, at: '2026-11-12T18:20:00Z' } })],
  mails: [{ id: 'm1', event: 'start', subject: 'PhotonVox: Cedar Works: a site’s phones are offline', status: 'sent', reason: null, to: 'Partner support',
    created_at: '2026-11-12T18:07:00Z', sent_at: '2026-11-12T18:07:02Z' },
  { id: 'm2', event: 'start', subject: '', status: 'skipped', reason: 'Nobody to tell.', to: null, created_at: '2026-11-12T18:07:00Z', sent_at: null }] }

const alertsPage = (settings: AlertSettings = SETTINGS, recent: RecentAlerts | (() => unknown) = RECENT, me = meWith(OWNER), extra = {}) =>
  renderApp(<AlertsPage />, { me, routes: { [`GET ${T}/alert-settings`]: settings, [`GET ${T}/alerts`]: recent, ...extra } })

describe('what is emailed, by the server’s mode', () => {
  const [offline, , , , , called] = FIXED
  it.each([
    ['on', 1, 'After the site’s confirm time · Your contacts', 'At once · Your contacts and Photon'],
    ['staff', 1, 'After the site’s confirm time · Photon only, for now', 'At once · Photon and your extra addresses, for now'],
    ['staff', 0, 'After the site’s confirm time · Photon only, for now', 'At once · Photon only, for now'],
    ['off', 1, 'Not emailed: alert email is off', 'Not emailed: alert email is off'],
  ] as const)('%s, with %i extra address(es)', (mode, extra, ordinary, about911) => {
    const d = { ...SETTINGS, mode, who: { ...SETTINGS.who, extra } }
    expect([goes(offline, d), goes(called, d)]).toEqual([ordinary, about911])
  })
  it('promises nothing about 911 email while it is off', async () => {
    alertsPage({ ...SETTINGS, mode: 'off' })
    expect(await screen.findByText('Who will be told once alert email is on:')).toBeInTheDocument()
    expect(screen.queryByText(/Alerts about 911 are sent at once/)).toBeNull()
  })
})

it('acknowledging a problem about 911 says that its emails go on', async () => {
  renderApp(<DashboardPage />, { routes: { [`GET ${T}/dashboard`]: { ...BUSY, problems: [trouble({ id: 'p1', kind: 'emergency_route_down', actions: ['acknowledge'] })] } } })
  await userEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }))
  expect(screen.getByText(/stops none of its emails/)).toBeInTheDocument()
})

describe('Settings → Alerts', () => {
  it('lists what is emailed, who is told, and each site’s settings', async () => {
    alertsPage()
    expect(await screen.findByRole('heading', { name: 'Each site' })).toBeInTheDocument()
    expect(screen.queryByRole('status')).toBeNull()                                    // alerts on: no banner
    for (const f of FIXED) expect(screen.getByText(f.what)).toBeInTheDocument()
    expect(screen.getByText(/Your partner’s contacts \(2 people\) and 1 extra address\./)).toBeInTheDocument()
    const hq = screen.getByRole('heading', { name: 'Headquarters' }).closest('li') as HTMLElement
    expect(within(hq).getByLabelText('Email a site outage after (minutes)')).toHaveValue(5)
    expect(within(hq).getByLabelText('Email when one phone is offline')).not.toBeChecked()
    const dc = screen.getByRole('heading', { name: 'Distribution Center' }).closest('li') as HTMLElement
    expect(dc).toHaveTextContent('Its alerts are held until 6:00 PM.')
    expect(within(dc).getByLabelText('After (minutes)')).toHaveValue(60)
    expect(within(dc).getByLabelText(/Only during the site’s open hours/)).toBeDisabled()     // no open hours set
    expect(screen.getByLabelText(/Extra addresses/)).toHaveValue('frontdesk@example.com')
    expect(screen.getByLabelText(/Email me these alerts/)).toBeChecked()
  })

  it('saves each site, the extra addresses and “email me”', async () => {
    const user = userEvent.setup()
    const { calls } = alertsPage(SETTINGS, RECENT, meWith(OWNER), { [`PUT ${T}/alert-settings`]: SETTINGS })
    const hq = (await screen.findByRole('heading', { name: 'Headquarters' })).closest('li') as HTMLElement
    const confirm = within(hq).getByLabelText('Email a site outage after (minutes)')
    await user.clear(confirm)
    await user.type(confirm, '2')
    await user.click(within(hq).getByLabelText('Email when one phone is offline'))
    const after = within(hq).getByLabelText('After (minutes)')
    await user.clear(after)
    await user.type(after, '45')
    await user.click(within(hq).getByLabelText(/Only during the site’s open hours/))
    const dc = screen.getByRole('heading', { name: 'Distribution Center' }).closest('li') as HTMLElement
    await user.click(within(dc).getByLabelText('Email when one phone is offline'))              // switched off
    await user.type(screen.getByLabelText(/Extra addresses/), '\nops@example.com, ')
    await user.click(screen.getByLabelText(/Email me these alerts/))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
      sites: { s1: { confirm_min: 2, phone_offline_min: 45, open_hours_only: true }, s2: { confirm_min: 5, phone_offline_min: null, open_hours_only: false } },
      mail_me: false, extra_emails: ['frontdesk@example.com', 'ops@example.com'] })
  })

  it('ends a site’s snooze, and says why a save failed', async () => {
    const user = userEvent.setup()
    const { calls } = alertsPage(SETTINGS, RECENT, meWith(OWNER), {
      [`POST ${T}/sites/s2/snooze`]: { site: 's2', snoozed_until: null },
      [`PUT ${T}/alert-settings`]: () => new Response(JSON.stringify({ detail: 'Not allowed' }), { status: 403 }),
    })
    await user.click(await screen.findByRole('button', { name: 'End the snooze' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ until: null }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Not allowed')
  })

  it('a person limited to some sites changes only theirs, never the extra addresses; the mode says when email is off or on trial', async () => {
    alertsPage({ ...SETTINGS, mode: 'staff', extra_emails: null, can_change_extra: false, sites: [siteRow(), siteRow({ id: 's9', name: 'Annex', can_change: false })] })
    expect(await screen.findByRole('status')).toHaveTextContent('every email goes to Photon staff only')
    expect(screen.getByRole('status')).toHaveTextContent('911 email also goes to the extra addresses this organization has set')
    expect(screen.queryByLabelText(/Extra addresses/)).toBeNull()
    const annex = screen.getByRole('heading', { name: 'Annex' }).closest('li') as HTMLElement
    expect(within(annex).getByLabelText('Email a site outage after (minutes)')).toBeDisabled()
  })

  it('a viewer who may not change alerts reads them, with no Save; alerts off say so', async () => {
    alertsPage({ ...SETTINGS, mode: 'off' }, RECENT, meWith(VIEWER))
    expect(await screen.findByRole('status')).toHaveTextContent('Alert email is off on this server')
    expect(screen.getByRole('status')).toHaveTextContent('sends nothing, not even for a 911 call')
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'End the snooze' })).toBeNull()
    expect(screen.getByLabelText(/Email me these alerts/)).toBeDisabled()
  })

  it('lists the last week’s problems with what was emailed, and the recent email', async () => {
    alertsPage()
    const week = await screen.findByRole('heading', { name: 'The last week' })
    const list = week.nextElementSibling as HTMLElement
    expect(list).toHaveTextContent('Emailed 1:07 PM to 2 addresses.')
    expect(list).toHaveTextContent('Not emailed: back to normal before its confirm time. Its end was emailed 1:20 PM.')
    expect(list).toHaveTextContent('acknowledged')
    const mails = screen.getByRole('heading', { name: 'Recent alert email' }).nextElementSibling as HTMLElement
    expect(mails).toHaveTextContent('SentPhotonVox: Cedar Works: a site’s phones are offlinePartner support · 1:07 PM')
    expect(mails).toHaveTextContent('Not sent(no email)nobody · 1:07 PM · Nobody to tell.')
  })

  it('says when nothing happened this week, and when the settings or the list cannot be read', async () => {
    alertsPage(SETTINGS, { mode: 'on', problems: [], mails: [] })
    expect(await screen.findByText('No problems in the last week.')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Recent alert email' })).toBeNull()
  })

  it('says the settings could not be read', async () => {
    renderApp(<AlertsPage />, { routes: { [`GET ${T}/alert-settings`]: () => new Response(JSON.stringify({ detail: 'Not allowed' }), { status: 403 }),
      [`GET ${T}/alerts`]: RECENT } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Not allowed')
  })
})

describe('the words', () => {
  it('who is told', () => {
    expect(whoIsTold({ source: 'partner', people: 1, extra: 0 })).toBe('Your partner’s contacts (1 person).')
    expect(whoIsTold({ source: 'organization', people: 3, extra: 2 })).toBe('This organization’s owners and admins (3 people) and 2 extra addresses.')
    expect(whoIsTold({ source: 'extra', people: 0, extra: 2 })).toBe('Only the extra addresses (2).')
    expect(whoIsTold({ source: 'none', people: 0, extra: 0 })).toMatch(/^Nobody/)
  })

  it('what was emailed of a problem', () => {
    const tz = 'America/New_York'
    expect(told(problem({ start: null }), tz)).toBe('Not emailed yet.')
    expect(told(problem({ start: null, closed_at: '2026-11-12T18:09:00Z' }), tz)).toBe('Not emailed: back to normal before its confirm time.')
    expect(told(problem({ start: { status: 'queued', reason: null, to: 1, at: null } }), tz)).toBe('Being sent to 1 address.')
    expect(told(problem({ start: { status: 'failed', reason: 'Failed 5 times: ConnectError', to: 0, at: null } }), tz)).toBe('Could not be sent: Failed 5 times: ConnectError')
    expect(told(problem({ start: { status: 'failed', reason: null, to: 0, at: null } }), tz)).toBe('Could not be sent.')
    expect(told(problem({ start: { status: 'skipped', reason: 'Alerts are off.', to: 0, at: null } }), tz)).toBe('Not emailed: Alerts are off.')
    expect(told(problem({ start: { status: 'skipped', reason: null, to: 0, at: null } }), tz)).toBe('Not emailed.')
  })
})
