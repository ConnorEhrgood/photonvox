// The all-customers level and Platform (docs/STEP5-PLAN.md §3.12, WP9): an integrator's Customers list with each customer's line, the
// ones with problems first and the demo labeled and out of the totals; Platform's Organizations tab with the same columns and the
// staff-only engine and carrier facts; and the Instances tab: the monitor's own health, the alert emails that failed, each engine's health,
// gateways, stock, staff's problems and its maintenance window. The answers are shaped as the API gives them (src/test/customers.ts).
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes, useParams } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import { phonesText } from '../components/CustomerLine'
import { custProblem, customer, DEMO, gateway, instance, lines, MONITOR, OUTAGE, staffProblem, TECH_LINES } from '../test/customers'
import { meWith, OWNER, renderApp, TECH_A, TECH_B, USER } from '../test/helpers'
import { CustomersPage } from './Customers'
import { InstancesPage, uptime } from './Instances'
import { PlatformOrganizationsPage } from './Platform'

const TECH_DEMO = { ...TECH_A, id: 't3', name: 'Demo Church' }
const PLAIN = { ...USER, id: 't4', name: 'Oak Hall', source: 'direct' as const }
const ORGS = [
  { id: 't1', name: 'Cedar Works', status: 'active', plan_key: 'standard', home_region: 'us-east', partner_id: 'pa', products: ['console', 'vox'] },
  { id: 't2', name: 'Birch Co', status: 'suspended', plan_key: '', home_region: 'us-east', partner_id: 'pa' },
  { id: 't3', name: 'Demo Church', status: 'active', plan_key: 'standard', home_region: 'us-east', partner_id: 'pa', products: ['vox'] },
  { id: 't9', name: 'Removed Co', status: 'active', plan_key: 'standard', home_region: 'us-east', partner_id: null },
]
const DIRECTORY = { cursor: 4, last_pull_at: null, last_ok_at: new Date().toISOString(), last_error: null }

function OrgSeen() {
  const { orgSlug } = useParams()
  return <p>org {orgSlug}</p>
}

const rowOf = (name: string) => screen.getByText(name, { selector: 'strong' }).closest('tr') as HTMLElement

beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-12T20:30:00Z')) })
afterEach(() => { vi.useRealTimers() })

describe('the Customers list', () => {
  it('lists each customer’s line, the ones with problems first, and opens one', async () => {
    renderApp(<Routes><Route path="/customers" element={<CustomersPage />} /><Route path="/org/:orgSlug/" element={<OrgSeen />} /></Routes>,
      { route: '/customers', me: meWith(TECH_A, TECH_B, TECH_DEMO), routes: { 'GET /monitor/customers': TECH_LINES } })
    expect(await screen.findByText('2 of 5 phones online · Main office lost its connection')).toBeInTheDocument()
    const names = screen.getAllByRole('row').slice(1).map((r) => within(r).getByText(/./, { selector: 'strong' }).textContent)
    expect(names).toEqual(['Birch Co', 'Cedar Works', 'Demo Church'])               // the server's order: problems first, the demo last
    const birch = rowOf('Birch Co')
    expect(within(birch).getByText('Down')).toBeInTheDocument()
    expect(within(birch).getByText('2 of 5 online')).toBeInTheDocument()
    expect(within(birch).getByText('3 offline')).toHaveClass('pv-problem-error')
    expect(within(birch).getByText(OUTAGE.problems[0].words)).toHaveClass('pv-problem-error')
    expect(within(birch).getByText('and 1 more problem')).toBeInTheDocument()
    expect(within(birch).getByText(/Main office: Lost its connection/)).toBeInTheDocument()
    expect(within(birch).getByText('· 10 minutes ago')).toBeInTheDocument()
    expect(within(rowOf('Cedar Works')).getByText('Working', { selector: '.ph-badge' })).toBeInTheDocument()
    expect(within(rowOf('Cedar Works')).getByText('None')).toBeInTheDocument()
    expect(within(rowOf('Demo Church')).getByText('Demo')).toBeInTheDocument()
    expect(screen.getByText(/1 of 2 phone systems need attention · 7 of 10 phones online across 2 organizations\./)).toBeInTheDocument()
    expect(screen.getByText('The demo organization is not counted.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Open Birch Co' }))
    expect(await screen.findByText('org t2')).toBeInTheDocument()
  })
  it('a customer where the person may not view the phone system has no line, only their access', async () => {
    renderApp(<CustomersPage />, { me: meWith(TECH_A, PLAIN), routes: { 'GET /monitor/customers': lines([customer()]) } })
    expect(await screen.findByText('Your role there doesn’t include its status')).toBeInTheDocument()
    expect(within(rowOf('Oak Hall')).getByText('User')).toBeInTheDocument()
    expect(screen.getAllByText('Admin (partner)')).toHaveLength(1)
  })
  it('says when the status can’t be loaded, and still lists the customers', async () => {
    renderApp(<CustomersPage />, { me: meWith(TECH_A), routes: { 'GET /monitor/customers': new Response('{}', { status: 500 }) } })
    expect(await screen.findByRole('alert')).toHaveTextContent('The customers’ status could not be loaded')
    expect(within(rowOf('Cedar Works')).getByText('—')).toBeInTheDocument()
  })
  it('several demo organizations, and none to count', async () => {
    renderApp(<CustomersPage />, { me: meWith(TECH_DEMO, { ...TECH_DEMO, id: 't5', name: 'Demo Two' }),
      routes: { 'GET /monitor/customers': lines([DEMO, { ...DEMO, id: 't5', name: 'Demo Two' }], { state: 'unknown', online: null, total: null,
        summary: 'No organizations in PhotonVox' }) } })
    expect(await screen.findByText('2 demo organizations are not counted.')).toBeInTheDocument()
    expect(screen.getByText(/No organizations in PhotonVox\./).querySelector('.ph-badge')).toBeNull()
  })
})

describe('a customer’s line, cell by cell', () => {
  const one = async (line: Parameters<typeof customer>[0]) => {
    renderApp(<CustomersPage />, { me: meWith(TECH_A), routes: { 'GET /monitor/customers': lines([customer(line)]) } })
    await screen.findByRole('button', { name: 'Open Cedar Works' })
    await waitFor(() => expect(screen.queryByText('Loading…')).toBeNull())
    return rowOf('Cedar Works')
  }
  it('before its phone system is published: the line alone, no badge', async () => {
    const row = await one({ state: 'unknown', summary: 'Being set up', view: null, phone_system: { status: 'new', version: null }, phones: null,
      calling: null, last_change: null })
    expect(within(row).getByText('Being set up')).toHaveClass('ph-hint')
    expect(row.querySelector('.ph-badge')).toBeNull()
    expect(within(row).getAllByText('—')).toHaveLength(3)                   // phones, outside calls, last change
  })
  it('phones that can’t be seen now, being checked, none yet, and outside calls not getting through', async () => {
    const row = await one({ state: 'unknown', summary: 'Phone system up to date (version 3) · phone status isn’t available right now', view: 'stale',
      phones: { online: null, offline: null, unknown: null, total: 5, no_phone: 0 }, calling: 'unknown' })
    expect(within(row).getByText('Not known')).toBeInTheDocument()
    expect(within(row).getAllByText('Not known now')).toHaveLength(2)              // the phones, and outside calls
    expect(phonesText(customer({ phones: { online: 2, offline: 0, unknown: 3, total: 5, no_phone: 0 } }))).toBe('2 of 5 online · 3 being checked')
    expect(phonesText(customer({ phones: { online: 0, offline: 0, unknown: 0, total: 0, no_phone: 3 } }))).toBe('No phone yet (3 extensions)')
    expect(phonesText(customer({ phones: { online: 0, offline: 0, unknown: 0, total: 0, no_phone: 0 } }))).toBe('No phones yet')
    expect(phonesText(customer({ phones: { online: null, offline: null, unknown: null, total: 0, no_phone: 0 } }))).toBe('—')
  })
  it('outside calls down, a problem back to normal, and a warning', async () => {
    const row = await one({ state: 'attention', calling: 'down', open: 0,
      problems: [custProblem({ kind: 'trunk_trouble', cleared_at: '2026-11-12T20:29:00Z' })] })
    expect(within(row).getByText('Not getting through')).toBeInTheDocument()
    expect(within(row).getByText('Needs a look')).toBeInTheDocument()
    expect(within(row).getByText('Back to normal (1 problem closing)')).toBeInTheDocument()
  })
  it('a warning is not red', async () => {
    const row = await one({ state: 'attention', open: 1, problems: [custProblem({ severity: 'warning', words: 'Pat Pastor (101) is offline.' })] })
    expect(within(row).getByText('Pat Pastor (101) is offline.')).not.toHaveClass('pv-problem-error')
  })
})

describe('Platform’s Organizations', () => {
  const STAFF_LINES = lines([
    { ...OUTAGE, access: null, instance: { id: 'i1', name: 'live-a', state: 'ok', lag_s: 7200 }, carrier: { state: 'some_down', since: '2026-11-12T20:00:00Z' } },
    customer({ access: null, instance: { id: 'i1', name: 'live-a', state: 'engine_down', lag_s: 299 }, carrier: { state: 'up', since: null } }),
    { ...DEMO, access: null, instance: { id: 'i2', name: 'demo-sim', state: 'blind', lag_s: null }, carrier: null },
  ], { organizations: 2, demo: 1, state: 'down', summary: '1 of 2 phone systems need attention · 7 of 10 phones online across 2 organizations' })
  const routes = { 'GET /platform/organizations': ORGS, 'GET /platform/directory': DIRECTORY, 'GET /monitor/customers?all=true': STAFF_LINES }

  it('has the integrator’s columns for every organization, with the engine and its carrier gateways for staff', async () => {
    const { calls } = renderApp(<PlatformOrganizationsPage />, { routes })
    expect(await screen.findByText('2 of 5 phones online · Main office lost its connection')).toBeInTheDocument()
    const names = screen.getAllByRole('row').slice(1).map((r) => within(r).getByText(/./, { selector: 'strong' }).textContent)
    expect(names).toEqual(['Birch Co', 'Cedar Works', 'Demo Church', 'Removed Co'])        // problems first; one with no line last
    const birch = rowOf('Birch Co')
    expect(within(birch).getByText('Restricted')).toBeInTheDocument()
    expect(within(birch).getByText('(a carrier gateway is down; calls fail over)')).toBeInTheDocument()
    expect(within(birch).getByText('live-a')).toBeInTheDocument()
    expect(within(rowOf('Cedar Works')).getByText('Broken')).toBeInTheDocument()
    // the state the monitor last judged, and how long it has gone unread once that is past the watchdog's 5 minutes (a stopped monitor)
    expect(within(birch).getByText('Working', { selector: '.ph-badge' })).toBeInTheDocument()
    expect(within(birch).getByText('Not read for 120 minutes', { exact: false })).toBeInTheDocument()
    expect(within(rowOf('Cedar Works')).queryByText(/Not read for/)).toBeNull()
    expect(within(rowOf('Demo Church')).queryByText(/Not read for/)).toBeNull()
    expect(within(rowOf('Cedar Works')).getByText('standard · us-east · also console')).toBeInTheDocument()
    expect(within(rowOf('Birch Co')).getByText('us-east')).toBeInTheDocument()                  // no plan, no other product
    expect(within(rowOf('Demo Church')).getByText('Can’t see it')).toBeInTheDocument()
    expect(within(rowOf('Demo Church')).getByText('Demo')).toBeInTheDocument()
    expect(within(rowOf('Removed Co')).getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText('The demo organization is not counted.')).toBeInTheDocument()
    expect(calls.filter((c) => c.path === '/monitor/customers?all=true')).toHaveLength(1)     // read once: each read is a recorded staff view
  })
  it('lists the organizations when their status can’t be loaded', async () => {
    renderApp(<PlatformOrganizationsPage />, { routes: { ...routes, 'GET /monitor/customers?all=true': new Response('{}', { status: 500 }) } })
    expect(await screen.findByText('The organizations’ status could not be loaded: Something went wrong on our side (error 500). Try again in a minute; if it keeps happening, contact Photon.', { exact: false })).toBeInTheDocument()
    expect(rowOf('Cedar Works')).toBeInTheDocument()
  })
})

describe('Platform’s Instances', () => {
  const routes = (o: Record<string, unknown> = {}) => ({ 'GET /platform/instances': [instance()], 'GET /platform/monitor': MONITOR, ...o })

  it('shows the monitor’s own health, the alert mode, the stock and the fraud breaker not built', async () => {
    renderApp(<InstancesPage />, { routes: routes() })
    const card = await screen.findByRole('region', { name: 'The monitor' })
    expect(within(card).getByText('Running')).toBeInTheDocument()
    expect(within(card).getByText(/Photon staff only \(the shadow week\)/)).toBeInTheDocument()
    expect(within(card).getByText('13 numbers assigned to no organization')).toBeInTheDocument()
    expect(within(card).getByText('(htc 12 · other 1)')).toBeInTheDocument()
    expect(within(card).getByText('Planned for Step 2: a daily spend limit per organization that stops outside calls (never 911).')).toBeInTheDocument()
    expect(within(card).getByText('monitor-7f3c')).toBeInTheDocument()
    expect(within(card).getByText('Read 3 minutes ago')).toBeInTheDocument()
    expect(screen.getByText('None.')).toBeInTheDocument()                          // no alert email failed
  })
  it('says the monitor stopped, never ran, and staff’s address is missing', async () => {
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/monitor': { ...MONITOR, alerts: { mode: 'off', ops_email: false },
      monitor: { ...MONITOR.monitor, state: 'stopped', last_cycle_at: '2026-11-12T20:20:00Z', host: '', last_usage_at: null }, stock: { total: 0, by_carrier: {} } } }) })
    const card = await screen.findByRole('region', { name: 'The monitor' })
    expect(within(card).getByText('Stopped')).toBeInTheDocument()
    expect(within(card).getByText(/not being watched/)).toBeInTheDocument()
    expect(within(card).getByText(/OPS_ALERT_EMAIL is not set/)).toBeInTheDocument()
    expect(within(card).getByText(/Off: each alert is recorded/)).toBeInTheDocument()
    expect(within(card).getByText('Not read yet')).toBeInTheDocument()
    expect(within(card).getByText('0 numbers assigned to no organization')).toBeInTheDocument()
  })
  it('a monitor that never ran, and alerts on', async () => {
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/monitor': { ...MONITOR, alerts: { mode: 'on', ops_email: true },
      monitor: { ...MONITOR.monitor, state: 'never', last_cycle_at: null, lag_s: null } } }) })
    const card = await screen.findByRole('region', { name: 'The monitor' })
    expect(within(card).getByText('No pass yet')).toBeInTheDocument()
    expect(within(card).getByText('None yet: the monitor has not completed a pass.')).toBeInTheDocument()
    expect(within(card).getByText(/On: partners and Photon staff are emailed/)).toBeInTheDocument()
  })
  it('lists the alert emails that failed in the last day, with why', async () => {
    const failed = [
      { id: 'f1', created_at: '2026-11-12T19:00:00Z', audience: 'partner', event: 'start', organization: 'Cedar Works', to: 'tech@example.com',
        subject: 'PhotonVox: Cedar Works: a site’s phones are offline', reason: 'Failed 5 times: ConnectError', tries: 5, exempt: false },
      { id: 'f2', created_at: '2026-11-12T19:30:00Z', audience: 'staff', event: 'start', organization: null, to: 'ops@photon.test',
        subject: 'PhotonVox (staff): 911 was called', reason: null, tries: 1, exempt: true },
      { id: 'f3', created_at: '2026-11-12T19:40:00Z', audience: 'partner', event: 'recovery', organization: null, to: '',
        subject: 'PhotonVox: 2 organizations: back to normal', reason: 'Failed 5 times', tries: 5, exempt: false },
    ]
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/monitor': { ...MONITOR, failed_mails: failed } }) })
    expect(await screen.findByText('Failed 5 times: ConnectError')).toBeInTheDocument()
    expect(screen.getAllByText('(5 tries)')).toHaveLength(2)
    expect(screen.getByText('(1 try)')).toBeInTheDocument()
    expect(screen.getByText('911')).toBeInTheDocument()
    expect(screen.getByText('Several organizations')).toBeInTheDocument()
    expect(screen.getByText('nobody')).toBeInTheDocument()
    expect(screen.getAllByText('Photon staff').length).toBeGreaterThan(0)
  })
  it('shows each engine as the monitor last read it, its gateways with the stock, and staff’s problems on it', async () => {
    const i = instance({ problems: [staffProblem(), staffProblem({ id: 'sp2', kind: 'engine_restarted', severity: 'warning', words: 'FreeSWITCH restarted.', told_at: null }),
      staffProblem({ id: 'sp3', cleared_at: '2026-11-12T20:29:00Z', words: 'An upstream is back.' })],
      gateways: [gateway({ down: true, state: 'FAIL_WAIT', status: 'DOWN' }), gateway({ key: null, gateway: 'other-gw', stock: null, since: null, status: null }),
        gateway({ key: 'sip2', gateway: 'g3', state: null, down: null, stock: 0 })] })
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/instances': [i] }) })
    const card = await screen.findByRole('region', { name: /live-a/ })
    expect(within(card).getByText('Working')).toBeInTheDocument()
    expect(within(card).getByText('FreeSWITCH Version 1.10.12-release')).toBeInTheDocument()
    expect(within(card).getByText('· up 12 days 0 hours')).toBeInTheDocument()
    expect(within(card).getByText('· status, live, check')).toBeInTheDocument()
    expect(within(card).getByText('42 registrations · 3 calls')).toBeInTheDocument()
    expect(within(card).getByText('internal RUNNING · htc RUNNING')).toBeInTheDocument()
    expect(within(card).getByText(/trunks htc → htc/)).toBeInTheDocument()
    expect(within(card).getByText(/its own login/)).toBeInTheDocument()
    expect(within(card).getByText('Down')).toBeInTheDocument()
    expect(within(card).getByText('FAIL_WAIT · DOWN')).toBeInTheDocument()
    expect(within(card).getByText('not PhotonVox’s')).toBeInTheDocument()
    expect(within(card).getByText('Not read yet')).toBeInTheDocument()
    expect(within(card).getByText('12')).toBeInTheDocument()
    expect(within(card).getByText('The carrier gateway htc is down.')).toBeInTheDocument()
    expect(within(card).getByText('Warning')).toBeInTheDocument()
    expect(within(card).getByText('Back to normal')).toBeInTheDocument()
    expect(within(card).getAllByText(/staff told/)).toHaveLength(2)
    expect(within(card).getByText('(2 published)')).toBeInTheDocument()
  })
  it('an engine not read yet, one not answering, one late, a simulated one, and none', async () => {
    const quiet = instance({ id: 'i2', name: 'colo-b', role: 'standby', simulated: true, health: null, gateways: [], problems: [],
      monitor: { ...instance().monitor, pinging_profiles: [], trunk_profiles: {}, own_login: false } })
    const silent = instance({ id: 'i3', name: 'colo-c', health: { ...instance().health!, state: 'blind', agent_ok: false, error: 'ConnectTimeout',
      operations: null, lag_s: 600, collected_at: '2026-11-12T20:20:00Z', uptime_s: 7_500, freeswitch: null, registrations: null, calls: null, profiles: [], since: null } })
    const fresh = instance({ id: 'i4', name: 'colo-d', health: { ...instance().health!, uptime_s: 420, agent_ok: false, error: null, agent_version: null } })
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/instances': [quiet, silent, fresh] }) })
    const b = await screen.findByRole('region', { name: /colo-b/ })
    expect(within(b).getByText('Not read yet')).toBeInTheDocument()
    expect(within(b).getByText('The monitor has not read this engine yet.')).toBeInTheDocument()
    expect(within(b).getByText(/Standby · us-east · simulated/)).toBeInTheDocument()
    expect(within(b).getByText(/No profile checked yet/)).toBeInTheDocument()
    expect(within(b).getByText(/the instance’s normal login/)).toBeInTheDocument()
    expect(within(b).getByText('No open problems.')).toBeInTheDocument()
    expect(within(b).getAllByText('None.')).toHaveLength(1)
    const c = screen.getByRole('region', { name: /colo-c/ })
    expect(within(c).getByText('Can’t see it')).toBeInTheDocument()
    expect(within(c).getByText('Not answering: ConnectTimeout.')).toBeInTheDocument()
    expect(within(c).getByText('· operations not reported (vox-agent 0.1.0)')).toBeInTheDocument()
    expect(within(c).getByText(/Not read for 10 minutes/)).toBeInTheDocument()
    expect(within(c).getByText('· up 2 hours 5 minutes')).toBeInTheDocument()
    expect(within(c).getByText('— registrations · — calls')).toBeInTheDocument()
    const d = screen.getByRole('region', { name: /colo-d/ })
    expect(within(d).getByText('Not answering.')).toBeInTheDocument()
    expect(within(d).getByText('· up 7 minutes')).toBeInTheDocument()
  })
  it('no engine registered yet', async () => {
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/instances': [] }) })
    expect(await screen.findByText(/No engine is registered yet/)).toBeInTheDocument()
  })
  it('starts a maintenance window and ends one', async () => {
    let body: unknown = null
    const now = Date.parse('2026-11-12T20:30:00Z')
    const { calls } = renderApp(<InstancesPage />, { routes: routes({
      'PUT /platform/instances/i1/maintenance': (b: unknown) => { body = b; return instance() } }) })
    await userEvent.selectOptions(await screen.findByLabelText('Maintenance window'), '4')
    await userEvent.click(screen.getByRole('button', { name: 'Start the maintenance window' }))
    await waitFor(() => expect(body).not.toBeNull())
    expect(Date.parse((body as { until: string }).until) - now).toBe(4 * 3600e3)
    expect(calls.filter((c) => c.path === '/platform/instances').length).toBeGreaterThan(1)   // read again after
  })
  it('an engine in a maintenance window says so, and ends it', async () => {
    let body: unknown = null
    renderApp(<InstancesPage />, { routes: routes({ 'GET /platform/instances': [instance({ maintenance_until: '2026-11-12T22:00:00Z' })],
      'PUT /platform/instances/i1/maintenance': (b: unknown) => { body = b; return instance() } }) })
    expect(await screen.findByText(/partners’ email about this engine is held/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'End the maintenance window' }))
    await waitFor(() => expect(body).toEqual({ until: null }))
  })
  it('says when a maintenance window is refused', async () => {
    renderApp(<InstancesPage />, { routes: routes({ 'PUT /platform/instances/i1/maintenance': new Response(JSON.stringify({ detail: { code: 'bad_time',
      detail: 'A maintenance window ends in the future, at most two days from now, with its offset.' } }), { status: 422 }) }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Start the maintenance window' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('at most two days from now')
  })
  it('the Platform hub opens it', async () => {
    renderApp(<App />, { route: '/platform/instances', me: { ...meWith(OWNER), is_staff: true }, routes: routes(), bare: true })
    expect(await screen.findByRole('region', { name: 'The monitor' })).toBeInTheDocument()
  })
  it('asks again every 30 seconds while the page is visible', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
    vi.setSystemTime(new Date('2026-11-12T20:30:00Z'))
    const { calls } = renderApp(<InstancesPage />, { routes: routes() })
    await screen.findByRole('region', { name: 'The monitor' })
    const count = (path: string) => calls.filter((c) => c.path === path).length
    expect([count('/platform/instances'), count('/platform/monitor')]).toEqual([1, 1])
    vi.advanceTimersByTime(30_000)
    await waitFor(() => expect([count('/platform/instances'), count('/platform/monitor')]).toEqual([2, 2]))
  })
  it('uptime in words', () => {
    expect([uptime(59), uptime(3_660), uptime(90_000)]).toEqual(['0 minutes', '1 hour 1 minute', '1 day 1 hour'])
  })
})
