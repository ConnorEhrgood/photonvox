// The extension and phone level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP8): the Phones page's extensions (two sources, worst
// first, site tabs) and one extension's page (its verdict, devices with the PhotonVox app beside the desk phone and a kind this page does not
// know, Step 4's phones, the expectation, where calls go, GDMS's actions disabled with their reason, Check now and its throttle, the
// history), and a user told the pages aren't theirs. The answers are shaped as api/app/routes/extensions.py gives them.
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router-dom'
import type { CheckResult, Expect, ExtensionDetail, ExtensionList, ExtensionRow, ExtensionSummary, PhoneAction, Tone, Verdict } from '../api/monitor'
import { classLabel, devicesLine, FromLine, summaryLine, ToneBadge, verdictLabel } from '../components/Extensions'
import { meWith, OWNER, renderApp, USER } from '../test/helpers'
import { PhonePage, renews } from './Phone'
import { PhonesPage } from './Phones'

const B = '/tenants/t1'
const SITES = [{ id: 's2', slug: 'cw-annex', name: 'Annex' }, { id: 's1', slug: 'cw-main', name: 'Main office' }]
const VIEWER = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view', 'vox.self.manage'] }
const NEUTRAL = { state: 'not_connected' as const, tone: 'neutral' as const, words: 'Not connected yet', since: null, phones: 0 }
const SOURCES = { engine: { state: 'ok' as const, since: null, as_of: '2026-11-12T20:00:00Z' }, gdms: { state: 'not_connected' as const, as_of: null } }

const verdict = (o: Partial<Verdict> = {}): Verdict => ({ code: 'working', tone: 'good', whose: null, words: 'Working.', since: '2026-11-12T18:00:00Z', action: null, ...o })
const row = (o: Partial<ExtensionRow> = {}): ExtensionRow => ({
  id: 'e101', extension: '101', name: 'Pat Pastor', kind: 'user', site: 's1', site_name: 'Main office', state: 'working', monitored: true, expect: 'auto',
  listed: true, verdict: verdict(), engine: { registered: true, words: 'Registered', devices: [{ class: 'desk', name: 'Grandstream GXP2170' }] }, gdms: NEUTRAL, ...o })
const summary = (o: Partial<ExtensionSummary> = {}): ExtensionSummary => ({
  state: 'ok', words: null, since: null, as_of: '2026-11-12T20:00:00Z', online: 4, offline: 1, total: 5, unknown: 0, no_phone: 1, app_only: 1,
  not_monitored: 0, apps: 1, checking: null, unverified_words: null, ...o })
const ROWS = [
  row({ id: 'e102', extension: '102', name: 'Olive Office', state: 'offline', verdict: verdict({ code: 'offline', tone: 'error', whose: 'phone',
    words: 'Not connected: the phone, its network cable or its power.', since: '2026-11-12T19:58:00Z' }),
    engine: { registered: false, words: 'Not answering pings', devices: [{ class: 'desk', name: 'Grandstream GXP2170' }] } }),
  row({ engine: { registered: true, words: 'Registered', devices: [{ class: 'desk', name: 'Grandstream GXP2170' }, { class: 'app', name: 'PhotonVox app' }] } }),
  row({ id: 'e200', extension: '200', name: 'Cy Annex', site: 's2', site_name: 'Annex', verdict: verdict({ tone: 'info', words: 'Registered. This engine doesn’t ping phones.' }),
    engine: { registered: true, words: 'Registered', devices: [{ class: 'gizmo', name: 'Gizmo 3000' }] } }),
  row({ id: 'e103', extension: '103', name: 'Yan Youth', state: 'never_seen', verdict: verdict({ code: 'app_only', tone: 'info', words: 'Only the PhotonVox app is connected.', since: null }),
    engine: { registered: false, words: 'No phone registered', devices: [{ class: 'app', name: 'PhotonVox app' }] } }),
  row({ id: 'e150', extension: '150', name: 'Side gate', kind: 'door', site: 's2', site_name: 'Annex', monitored: false, state: 'working', verdict: verdict({ since: null }),
    gdms: { state: 'stale', tone: 'neutral', words: 'Not checked recently', since: '2026-11-12T19:00:00Z', phones: 1 } }),
]
const LIST = (o: Partial<ExtensionList> = {}): ExtensionList => ({ published: true, site: null, sites: SITES, timezone: 'America/New_York', summary: summary(),
  sources: SOURCES, rows: ROWS, ...o })
const listRoutes = (list: unknown, extra: Record<string, unknown> = {}) => ({
  [`GET ${B}/phones/ext`]: list, [`GET ${B}/phones`]: [], [`GET ${B}/sites`]: SITES.map((s) => ({ ...s, address: '', timezone: 'America/New_York' })), ...extra })

const action = (key: string, label: string, available = true, why: string | null = null): PhoneAction => ({ key, label, available, why })
const GDMS_WHY = 'Not available yet: PhotonVox can\'t reboot, re-provision or reset a phone through Grandstream GDMS.'
const MOVE_WHY = 'Not available yet: moving a phone to another user isn\'t built.'
const ACTIONS = [action('check', 'Check now'), action('expect', 'Monitor this extension'), action('acknowledge', 'Acknowledge the problem'),
  action('unreachable', 'Where calls go while this phone is offline'), action('reboot', 'Reboot', false, GDMS_WHY), action('reprovision', 'Re-provision', false, GDMS_WHY),
  action('factory_reset', 'Factory reset', false, GDMS_WHY), action('move', 'Move to another user', false, MOVE_WHY)]
const device = (o: Record<string, unknown> = {}) => ({ class: 'desk', name: 'Grandstream GXP2170', vendor: 'Grandstream', model: 'GXP2170', firmware: '1.0.11.23',
  profile: 'internal', ping: 'Not answering pings', expires_s: 300, ...o })
const DETAIL = (o: Partial<ExtensionDetail> = {}): ExtensionDetail => {
  const { site: _s, expect: _e, ...base } = ROWS[0]
  return {
    ...base, published: true, site: { id: 's1', slug: 'cw-main', name: 'Main office', timezone: 'America/New_York' },
    expect: { value: 'auto', set_by: null, set_at: null, monitored: true, words: 'Monitored, since a phone has connected to it.', choices: ['auto', 'yes', 'no'] },
    reason: 'unreachable', state_since: '2026-11-12T19:58:00Z', first_seen_at: '2026-11-01T12:00:00Z', last_seen_at: '2026-11-12T19:58:00Z',
    devices: [device(), device({ class: 'unknown', name: 'PhotonVox-demo-sim', vendor: null, model: null, firmware: null, ping: null, expires_s: 45, ua: 'PhotonVox-demo-sim' }),
      device({ class: 'gizmo', name: 'Gizmo 3000', vendor: null, model: null, firmware: null, profile: null, ping: null, expires_s: null, ua: 'Gizmo 3000 build 7' })],
    app_devices: [device({ class: 'app', name: 'PhotonVox app', vendor: 'PhotonVox', model: 'app', firmware: '0.4.0', profile: 'apps', ping: 'Registered (this engine doesn’t ping it)' })],
    phones: [], actions: ACTIONS,
    problems: [{ id: 'p1', kind: 'phone_offline', severity: 'error', whose: 'phone', words: 'Olive Office (102) is offline: the phone, its cable or its power.',
      since: '2026-11-12T19:58:00Z', site: 's1', site_name: 'Main office', cleared_at: null, meanwhile: 'Meanwhile, calls to this phone go to voicemail.',
      acknowledged: null, actions: ['acknowledge', 'snooze'], snoozed_until: null }],
    events: [{ at: '2026-11-12T19:58:00Z', from: 'working', to: 'offline', words: 'Offline: not answering pings' },
      { at: '2026-11-01T12:00:00Z', from: 'never_seen', to: 'working', words: 'Working' }],
    offline_calls: { setting: 'voicemail', voicemail: true, words: 'While this phone is offline, calls to it go to voicemail.' },
    sources: SOURCES, as_of: '2026-11-12T20:00:00Z', ...o,
  }
}
const D = `${B}/phones/ext/102`
const one = (detail: unknown, extra: Record<string, unknown> = {}, me = meWith(OWNER)) => renderApp(
  <Routes><Route path="/phones/ext/:extension" element={<PhonePage />} /></Routes>, { me, route: '/phones/ext/102', routes: { [`GET ${D}`]: detail, ...extra } })

beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-12T20:30:00Z')) })
afterEach(() => { vi.useRealTimers() })

describe('the Phones page’s extensions', () => {
  it('lists every extension worst first with its two sources, the PhotonVox app beside the desk phone, linking to its page', async () => {
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST()) })
    const ext = await screen.findByRole('region', { name: 'Extensions' })
    const rows = within(ext).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getAllByRole('cell')[0].textContent)).toEqual([
      'Olive Office 102Main office', 'Pat Pastor 101Main office', 'Cy Annex 200Annex', 'Yan Youth 103Main office', 'Side gate 150Door station · Annex'])
    expect(within(rows[0]).getByText('Offline')).toHaveClass('ph-badge-error')
    expect(rows[0]).toHaveTextContent('Not connected: the phone, its network cable or its power. (since 2:58 PM)')
    expect(within(rows[0]).getByRole('link', { name: 'Olive Office' })).toHaveAttribute('href', '/org/t1/phones/ext/102')
    expect(rows[1]).toHaveTextContent('RegisteredGrandstream GXP2170 · PhotonVox app')
    expect(within(rows[1]).getAllByRole('cell')[1].textContent).toBe('WorkingSince 1:00 PM')        // never "Working. Working."
    expect(within(rows[4]).getAllByRole('cell')[1].textContent).toBe('Working Not monitored')
    expect(rows[2]).toHaveTextContent('Gizmo 3000 (Device)')                                    // a kind this page does not know yet: a generic row
    expect(within(rows[2]).getAllByText('Registered')[0]).toHaveClass('ph-badge-info')          // working where the engine doesn't ping
    expect(within(rows[3]).getByText('App only')).toBeInTheDocument()
    expect(within(rows[4]).getByText('Not monitored')).toBeInTheDocument()
    expect(rows[4]).toHaveTextContent('Last read 2:00 PM')
    const gray = within(rows[0]).getByText('Not connected yet')
    expect(gray.className).toBe('ph-badge')                                                      // neutral gray, never a failure
    expect(ext).toHaveTextContent('4 of 5 phones online · 1 offline · 1 extension without a phone · 1 PhotonVox app connected, not counted as phones')
    expect(ext).toHaveTextContent('From the phone system, read 3:00 PM · Grandstream GDMS: not connected yet')
  })

  it('shows one site at a time from its tab, and Step 4’s phones of that site only', async () => {
    const annex = LIST({ site: 's2', rows: [ROWS[2]] })
    const phone = (id: string, site: string, name: string) => ({ id, mac: id, serial: 'x', model: 'GRP2602G', site_id: site, user: { key: id, name, extension: '1' },
      state: 'ready', steps: { added: true, online: true, registered: true }, gdms: { status: 'online', account_status: 'normal', firmware: '' },
      error_code: '', error: '', created_at: null, warnings: [] })
    const { calls } = renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST(), {
      [`GET ${B}/phones/ext?site=cw-annex`]: annex, [`GET ${B}/phones`]: [phone('m1', 's1', 'Main desk'), phone('m2', 's2', 'Annex desk')] }) })
    expect(await screen.findByText('Main desk (1)')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Annex' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${B}/phones/ext?site=cw-annex`)).toBe(true))
    const ext = await screen.findByRole('region', { name: 'Extensions' })
    await waitFor(() => expect(within(ext).getAllByRole('row')).toHaveLength(2))
    expect(within(ext).getByRole('button', { name: 'Annex' })).toHaveAttribute('aria-current', 'page')
    expect(within(ext).getAllByRole('cell')[0]).toHaveTextContent('Cy Annex 200')             // one site: its name is not repeated
    expect(screen.queryByText('Main desk (1)')).toBeNull()
    expect(screen.getByText('Annex desk (1)')).toBeInTheDocument()
    await userEvent.click(within(ext).getByRole('button', { name: 'All sites' }))
    await waitFor(() => expect(screen.getByText('Main desk (1)')).toBeInTheDocument())
  })

  it.each([
    ['engine_down', 'Photon’s phone engine isn’t working right. Photon is on it.', '2026-11-12T20:01:00Z', 'ph-banner-error', '(since 3:01 PM)'],
    ['none', 'Live phone status isn’t available yet.', null, 'ph-banner-info', ''],
  ] as const)('%s: the status is said once, and no counts', async (state, words, since, banner, shown) => {
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST({ summary: summary({ state, words, since, online: null, offline: null, unknown: null,
      no_phone: 0, apps: 0 }), rows: [row({ verdict: verdict({ code: 'unknown', tone: 'neutral', words, since }), engine: { registered: null, words: null, devices: [] } })] })) })
    const status = await waitFor(() => {                                                                  // (the removed phones' own live region is on the page too)
      const found = screen.getAllByRole('status').find((el) => !el.classList.contains('pv-removals'))
      if (!found) throw new Error('no status yet')
      return found
    })
    expect(status).toHaveClass(banner)
    expect(status).toHaveTextContent(`${words}${shown ? ` ${shown}` : ''}`)
    expect(screen.queryByText(/phones online/)).toBeNull()
    expect(within(screen.getAllByRole('row')[1]).getByText('—')).toBeInTheDocument()
  })

  it('says why phones are being checked, and that a pulled cable shows late where the engine doesn’t ping', async () => {
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST({ sites: [SITES[1]], summary: summary({ offline: 0, unknown: 2, no_phone: 0, apps: 0, not_monitored: 3,
      checking: { reason: 'restarted', words: 'The phone engine restarted; phones are reconnecting.', since: '2026-11-12T20:28:00Z' },
      unverified_words: 'This engine doesn’t ping phones, so a pulled cable shows only when the registration expires.' }) })) })
    const ext = await screen.findByRole('region', { name: 'Extensions' })
    expect(ext).toHaveTextContent('The phone engine restarted; phones are reconnecting. (since 3:28 PM)')
    expect(ext).toHaveTextContent('4 of 5 phones online · 2 being checked · 3 extensions not monitored')
    expect(ext).toHaveTextContent('a pulled cable shows only when the registration expires')
    expect(within(ext).queryByRole('navigation')).toBeNull()                                    // one site: no tabs
  })

  it('before the phone system runs, with no extensions, and when the list can’t be read', async () => {
    const { unmount } = renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes({ published: false, site: null, sites: SITES }) })
    expect(await screen.findByText('Each extension’s status shows here once the phone system is running.')).toBeInTheDocument()
    unmount()
    const none = renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(new Response(JSON.stringify({ detail: { code: 'no_phone_system', detail: 'x' } }), { status: 404 })) })
    expect(await screen.findByText(/once the phone system is running/)).toBeInTheDocument()
    none.unmount()
    const empty = renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST({ rows: [], site: 's2' })) })
    expect(await screen.findByText('No extensions at this site yet.')).toBeInTheDocument()
    empty.unmount()
    const nothing = renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST({ rows: undefined })) })
    expect(await screen.findByText('No extensions yet.')).toBeInTheDocument()
    nothing.unmount()
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(new Response(JSON.stringify({ detail: 'Not allowed' }), { status: 403 })) })
    expect(await screen.findByText('Not allowed')).toBeInTheDocument()
  })

  it('is not for a user, and asks the API nothing', async () => {
    const { calls } = renderApp(<PhonesPage />, { me: meWith(USER), routes: {} })
    expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual(['/me'])
  })
})

describe('an extension’s page', () => {
  it('shows its verdict and both sources, every device with the PhotonVox app beside the desk phone, and its history', async () => {
    one(DETAIL())
    expect(await screen.findByRole('heading', { name: 'Olive Office (102)' })).toBeInTheDocument()
    expect(screen.getByText('Extension at Main office')).toBeInTheDocument()
    const card = screen.getByText('Not connected: the phone, its network cable or its power.').closest('.pv-ext-verdict')!
    expect(card).toHaveClass('ph-edge-error')
    expect(card).toHaveTextContent('Offline')
    expect(card).toHaveTextContent('Phone systemNot answering pingsGrandstreamNot connected yet')
    const table = within(screen.getByRole('region', { name: 'Devices' })).getByRole('table')
    const rows = within(table).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell').map((c) => c.textContent))
    expect(rows).toEqual([
      ['Grandstream GXP2170', 'Desk phone', '1.0.11.23', 'Not answering pingsprofile internal', 'within 5 min'],
      ['PhotonVox-demo-sim', 'Unrecognized device', '—', '—profile internal', 'within 45 s'],
      ['Gizmo 3000Gizmo 3000 build 7', 'Device', '—', '—', '—'],                                // a kind this page does not know: generic
      ['PhotonVox app', 'PhotonVox app', '0.4.0', 'Registered (this engine doesn’t ping it)profile apps', 'within 5 min'],
    ])
    expect(screen.getByText(/It never counts as a desk phone online/)).toBeInTheDocument()
    expect(screen.getByText('A phone was last seen on it 2:58 PM.')).toBeInTheDocument()
    const history = within(screen.getByRole('region', { name: 'History' })).getAllByRole('listitem')
    expect(history.map((li) => li.textContent)).toEqual(['2:58 PM Offline: not answering pings', 'Nov 1, 7:00 AM Working'])
    expect(within(screen.getByRole('region', { name: 'Grandstream' })).getByText(/Not connected yet\. Each phone’s own status/)).toBeInTheDocument()
  })

  it('says when Grandstream last read a phone whose reading came before the change, and the verdict is the phone system’s', async () => {
    const earlier = { state: 'earlier' as const, tone: 'neutral' as const, words: 'Not checked since the change', since: '2026-11-12T19:56:00Z', phones: 1 }
    one(DETAIL({ gdms: earlier, sources: { ...SOURCES, gdms: { state: 'connected', as_of: null } }, phones: [{ id: 'p1', mac: '00:0B:82:ED:16:CF', model: 'GRP2602G',
      state: 'ready', status: 'online', firmware: '1.0.5.15', checked_at: '2026-11-12T19:56:00Z', adopted: false, error: null, words: 'Not checked since the change', tone: 'neutral' }] }))
    const card = (await screen.findByText('Not connected: the phone, its network cable or its power.')).closest('.pv-ext-verdict')!
    expect(card).toHaveTextContent('GrandstreamNot checked since the change Last read 2:56 PM')
    expect(within(card as HTMLElement).getByText('Not checked since the change').className).toBe('ph-badge')
    const gs = screen.getByRole('region', { name: 'Grandstream' })
    expect(gs).toHaveTextContent('GRP2602G MAC 00:0B:82:ED:16:CF Not checked since the change')
    expect(gs).toHaveTextContent('Firmware 1.0.5.15 · read 2:56 PM')
  })

  it('an extension not monitored reads gray, never red, beside its badge', async () => {
    const off = row({ id: 'e104', extension: '104', name: 'Conference room', state: 'offline', monitored: false, expect: 'no',
      verdict: verdict({ code: 'offline', tone: 'neutral', whose: 'phone', words: 'Not connected: the phone, its network cable or its power.' }) })
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: listRoutes(LIST({ rows: [ROWS[1], off] })) })
    const ext = await screen.findByRole('region', { name: 'Extensions' })
    const last = within(ext).getAllByRole('row').slice(-1)[0]
    expect(within(last).getAllByRole('cell')[1].textContent).toMatch(/^Offline Not monitored/)
    expect(within(last).getByText('Offline').className).toBe('ph-badge')
  })

  it('lists what needs Grandstream GDMS disabled with its reason, and where calls go while the phone is offline', async () => {
    one(DETAIL())
    const can = await screen.findByRole('region', { name: 'What you can do' })
    for (const name of ['Reboot', 'Re-provision', 'Factory reset']) {
      expect(within(can).getByRole('button', { name })).toBeDisabled()
      expect(within(can).getByRole('button', { name })).toHaveAccessibleDescription(GDMS_WHY)
    }
    expect(within(can).getByRole('button', { name: 'Move to another user' })).toHaveAccessibleDescription(MOVE_WHY)
    expect(within(can).getAllByText(GDMS_WHY)).toHaveLength(1)                                 // said once under the three buttons it explains
    expect(can).not.toHaveTextContent('Step 4')                                              // what is missing, not a step
    expect(can).toHaveTextContent('While this phone is offline, calls to it go to voicemail.')
    expect(within(can).getByRole('link', { name: 'Where calls go at Main office' })).toHaveAttribute('href', '/org/t1/site/cw-main')
    const problem = screen.getByRole('region', { name: 'A problem' })
    expect(within(problem).getByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
    expect(problem).toHaveTextContent('Meanwhile, calls to this phone go to voicemail.')
  })

  it('Check now asks the phone system once and says what it says; nothing changes', async () => {
    const answer: CheckResult = { at: '2026-11-12T20:30:00Z', ok: true, registered: true, state: 'up', words: 'Connected now: registered and answering pings.', error: null,
      devices: [device({ ping: 'Answers pings' }), device({ class: 'app', name: 'PhotonVox app' })] }
    const { calls } = one(DETAIL(), { [`POST ${D}/check`]: answer })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    const status = await screen.findByRole('status')
    expect(status).toHaveClass('ph-banner-ok')
    expect(status).toHaveTextContent('Checked at 3:30 PM. Connected now: registered and answering pings.')
    expect(status).toHaveTextContent('Grandstream GXP2170 · PhotonVox app')
    expect(status).toHaveTextContent('Nothing was changed.')
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
  })

  it('a check that failed says so', async () => {
    one(DETAIL(), { [`POST ${D}/check`]: { at: '2026-11-12T20:30:00Z', ok: false, registered: null, state: null, devices: [], error: 'AgentTimeout',
      words: 'The phone system did not answer. Try again in a minute.' } })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    expect(await screen.findByRole('status')).toHaveClass('ph-banner-warning')
    expect(screen.getByRole('status')).toHaveTextContent('The phone system did not answer.')
  })

  it('Check now throttled: the reason is said, and no answer is shown', async () => {
    const detail = 'Phones here were checked 6 times in the last minute. Try again in a minute; the page also updates by itself.'
    one(DETAIL(), { [`POST ${D}/check`]: () => new Response(JSON.stringify({ detail: { code: 'too_many_checks', detail } }), { status: 429 }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.getByRole('button', { name: 'Check now' })).toBeEnabled()
  })

  it('sets whether the extension is monitored, and says a refusal plainly', async () => {
    let value = 'auto'
    const { calls } = one(() => DETAIL({ expect: { value: value as 'auto', set_by: value === 'auto' ? null : 'Ada Owner', set_at: '2026-11-12T20:29:00Z', monitored: true,
      words: value === 'yes' ? 'Expected: monitored even before a phone connects to it.' : 'Monitored, since a phone has connected to it.', choices: ['auto', 'yes', 'no'] } }), {
      [`PUT ${D}/expect`]: (body: unknown) => {
        const v = (body as { expect: string }).expect
        if (v === 'no') return new Response(JSON.stringify({ detail: { code: 'not_listed_yet', detail: 'PhotonVox has not read this extension yet. Try again in a minute.' } }), { status: 409 })
        value = v
        return { expect: {} }
      } })
    const select = await screen.findByRole('combobox', { name: 'Monitor this extension' })
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Automatically', 'Expected: a phone belongs here', 'Not monitored'])
    await userEvent.selectOptions(select, 'yes')
    expect(await screen.findByText('Expected: monitored even before a phone connects to it. Set by Ada Owner, 3:29 PM.')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'PUT')[0].body).toEqual({ expect: 'yes' })
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Monitor this extension' }), 'no')
    expect(await screen.findByRole('alert')).toHaveTextContent('PhotonVox has not read this extension yet.')
  })

  it('a viewer without the right to change it sees the words, and only Check now', async () => {
    const view = [action('check', 'Check now')]
    one(DETAIL({ actions: view, offline_calls: null, problems: [], expect: { value: 'yes', set_by: 'Ada Owner', set_at: null, monitored: true, words: 'Expected.', choices: ['auto', 'yes', 'no'] } }),
      {}, meWith(VIEWER))
    expect(await screen.findByText('Expected. Set by Ada Owner.')).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByRole('region', { name: 'What you can do' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Check now' })).toBeInTheDocument()
  })

  it('lists Step 4’s phones on the extension with GDMS’s status, or offers to add one', async () => {
    const gdms = { state: 'online' as const, tone: 'good' as const, words: 'Online', since: null, phones: 1 }
    const { unmount } = one(DETAIL({ gdms, phones: [{ id: 'p1', mac: '00:0B:82:ED:16:CF', model: 'GRP2602G', state: 'ready', status: 'online', firmware: '1.0.5.15',
      checked_at: '2026-11-12T20:25:00Z', adopted: true, error: 'GDMS said no once.', words: 'Online', tone: 'good' },
      { id: 'p2', mac: '00:0B:82:00:00:02', model: '', state: 'failed', status: 'unknown', firmware: null, checked_at: null, adopted: false, error: null, words: 'Not added', tone: 'error' }] }))
    const g = await screen.findByRole('region', { name: 'Grandstream' })
    const items = within(g).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('GRP2602G MAC 00:0B:82:ED:16:CF Online Not taken over yetFirmware 1.0.5.15 · read 3:25 PMGDMS said no once.')
    expect(within(items[0]).getByText('Online')).toHaveClass('ph-badge-ok')
    expect(items[1]).toHaveTextContent('Grandstream phone MAC 00:0B:82:00:00:02 Not added')
    unmount()
    one(DETAIL({ gdms: { ...gdms, state: 'no_phone', tone: 'neutral', words: 'No phone added', phones: 0 } }))
    const empty = await screen.findByRole('region', { name: 'Grandstream' })
    expect(empty).toHaveTextContent('No phone was added on this extension through Grandstream GDMS.')
    expect(within(empty).getByRole('link', { name: 'Add phones' })).toHaveAttribute('href', '/org/t1/phones/add')
  })

  it('a door station: no voicemail, nothing to move; and devices not known while the status can’t be shown', async () => {
    one(DETAIL({ kind: 'door', name: 'Side gate', offline_calls: null, devices: [], app_devices: [], events: [], last_seen_at: null, listed: false, problems: [],
      actions: ACTIONS.filter((a) => !['unreachable', 'move'].includes(a.key)) }))
    expect(await screen.findByText('Door station at Main office')).toBeInTheDocument()
    expect(screen.getByText('Not known right now.')).toBeInTheDocument()
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
    const can = screen.getByRole('region', { name: 'What you can do' })
    expect(within(can).queryByRole('link')).toBeNull()
    expect(within(can).queryByRole('button', { name: 'Move to another user' })).toBeNull()
  })

  it('says when no device is registered now, and when an action needs what is not built without a reason given', async () => {
    one(DETAIL({ devices: [], app_devices: [], actions: [action('reboot', 'Reboot', true), action('expect', 'Monitor this extension')],
      engine: { registered: null, words: null, devices: [] },
      expect: { value: 'auto', set_by: null, set_at: null, monitored: false, words: 'Monitored once a phone connects to it.', choices: ['auto', 'later' as Expect] } }))
    expect(await screen.findByText('No device is registered on this extension now.')).toBeInTheDocument()
    expect(screen.getByText('Phone system').nextElementSibling).toHaveTextContent('—')
    expect(screen.getByRole('option', { name: 'later' })).toBeInTheDocument()            // a choice this page does not know yet, as it is
    expect(screen.getByRole('button', { name: 'Reboot' })).toHaveAccessibleDescription('Not on this page yet.')
    expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull()
  })

  it('an extension that is not the person’s is not found', async () => {
    one(new Response(JSON.stringify({ detail: { code: 'no_extension', detail: 'There is no extension 102 at your sites.' } }), { status: 404 }))
    expect(await screen.findByText('There is no extension 102 at your sites.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Extension 102' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'All phones' })).toHaveAttribute('href', '/org/t1/phones')
  })

  it('is not for a user, and asks the API nothing', async () => {
    const { calls } = one(DETAIL(), {}, meWith(USER))
    expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual(['/me'])
  })
})

describe('the words', () => {
  it('names a verdict, a class and a device list, and when a device registers again', () => {
    expect(verdictLabel(verdict({ tone: 'info' }))).toBe('Registered')
    expect(verdictLabel(verdict({ code: 'config_problem', tone: 'warning' }))).toBe('Setup problem')
    expect(verdictLabel(verdict({ code: 'later' as Verdict['code'] }))).toBe('later')
    expect(classLabel('door')).toBe('Door station')
    expect(classLabel('sidecar')).toBe('Device')
    expect(devicesLine([{ class: 'soft', name: 'Zoiper' }, { class: 'sidecar', name: 'Thing' }])).toBe('Zoiper · Thing (Device)')
    expect([renews(null), renews(30), renews(89), renews(90), renews(3600)]).toEqual(['—', 'within 30 s', 'within 89 s', 'within 2 min', 'within 60 min'])
    expect(summaryLine(summary({ online: null, offline: null, unknown: null, no_phone: 0, apps: 0 }))).toBe('')
  })

  it('says where the status comes from only when it knows, and a tone it does not know is plain gray', () => {
    const { container, rerender } = render(<FromLine />)
    expect(container).toBeEmptyDOMElement()
    rerender(<FromLine sources={{ engine: { state: 'stale', since: null, as_of: '2026-11-12T20:00:00Z' }, gdms: { state: 'connected', as_of: null } }} />)
    expect(container).toHaveTextContent('From the phone system · Grandstream GDMS: connected')
    rerender(<ToneBadge tone={'odd' as Tone}>x</ToneBadge>)
    expect(container.firstChild).toHaveClass('ph-badge')
    expect((container.firstChild as HTMLElement).className).toBe('ph-badge')
  })
})
