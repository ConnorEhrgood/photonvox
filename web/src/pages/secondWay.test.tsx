import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { Dashboard, EmergencyLineRow, EmergencyWays } from '../api/types'
import { phone } from '../lib/format'
import { followers, inOrder } from '../lib/ways911'
import { BUSY } from '../test/dashboard'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { DashboardPage } from './Dashboard'
import { Emergency911Page } from './Emergency911'
import { NumbersPage } from './Numbers'
import { SitesPage } from './Sites'

const MAIN = '+17245550100', SECOND = '+17245550190', ANNEX = '+17245550111'
const second = { carrier: 'telnyx', carrier_label: 'Telnyx', number: SECOND, leads: false }
const line = (o: Partial<EmergencyLineRow> = {}): EmergencyLineRow => ({
  path: 'sites.s1', site: 'Main office', name: '', number: MAIN, address: '100 Main St, Pittsburgh, PA 15222', second: null, live: null, waiting: false, problems: [],
  choices: [{ number: SECOND, carrier: 'telnyx', carrier_label: 'Telnyx', problem: null }, { number: '+17245550191', carrier: 'telnyx', carrier_label: 'Telnyx', problem: 'It is not registered for 911.' }], ...o })
const ways = (...lines: EmergencyLineRow[]): EmergencyWays => ({
  carriers: [{ key: 'htc', label: 'Hickory Telephone', test: null, why_not: 'Hickory Telephone may only reach the 911 center of its own area.' }, { key: 'telnyx', label: 'Telnyx', test: '933', why_not: null }],
  organizations: [{ tenant_id: 't1', organization: 'Cedar Works', published: true, held: false, first: { carrier: 'htc', carrier_label: 'Hickory Telephone' }, after_s: 6, lines }] })
const STAFF = { ...meWith(OWNER), is_staff: true }
const staffPage = (get: () => EmergencyWays, more: Record<string, unknown> = {}) => renderApp(<Emergency911Page />, { me: STAFF, routes: {
  'GET /platform/emergency-locations': [], 'GET /platform/carrier-requests': [], 'GET /platform/911-ways': get, ...more } })
const writes = (calls: { method: string; path: string; body?: unknown }[]) => calls.filter((c) => c.method !== 'GET').map((c) => [c.method, c.path, c.body])

describe('Platform > 911: the second way out', () => {
  it('shows each line’s ways, and sets one up from a number that is ready', async () => {
    let now = ways(line(), line({ path: 'users.u-lift', name: 'Elevator (701)', number: '+17245550180', choices: [], address: null }))
    const { calls } = staffPage(() => now, { 'PUT /platform/911-ways/t1': () => { now = ways(line({ second, waiting: true })); return now.organizations[0] } })
    expect(await screen.findByText('Cedar Works')).toBeInTheDocument()
    expect(screen.getAllByText('One way out')).toHaveLength(2)
    expect(screen.getByText(/Hickory Telephone, showing \+17245550100\. There is no second way out\. Address: 100 Main St/)).toBeInTheDocument()
    expect(screen.getByText(/\+17245550180\. There is no second way out\. No 911 address yet\./)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Second way out for Main office, Cedar Works' }))
    const box = await screen.findByRole('dialog', { name: '911 from Main office' })
    expect(within(box).getByRole('button', { name: 'Save' })).toBeDisabled()
    await userEvent.selectOptions(within(box).getByLabelText('Number for the second way out'), '+17245550191')
    expect(within(box).getByText('It is not registered for 911.')).toBeInTheDocument()
    expect(within(box).getByRole('button', { name: 'Save' })).toBeDisabled()
    await userEvent.selectOptions(within(box).getByLabelText('Number for the second way out'), SECOND)
    expect(within(box).getByText('The 911 center may call this number back, so from then on it rings what +17245550100 rings.')).toBeInTheDocument()
    expect(within(box).getByText(/says nothing for 6 seconds, or breaks the call off before anybody answered\. Never while it rings/)).toBeInTheDocument()
    expect(within(box).queryByRole('button', { name: /away/ })).toBeNull()
    await userEvent.click(within(box).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Waits for a publish')).toBeInTheDocument()
    expect(writes(calls)).toEqual([['PUT', '/platform/911-ways/t1', { line: 'sites.s1', number: SECOND, leads: false }]])
    expect(screen.getByText(/First Hickory Telephone, showing \+17245550100\. If it does not take the call: Telnyx, showing \+17245550190\./)).toBeInTheDocument()
    expect(screen.getByText(/On the phones now: Hickory Telephone, showing \+17245550100\. There is no second way out\./)).toBeInTheDocument()
  })

  it('turns the order around, takes it out, and says why a publish would refuse it', async () => {
    const refusal = () => new Response(JSON.stringify({ detail: { code: 'backup_not_registered', detail: 'The second way out for 911 isn’t ready.' } }), { status: 409 })
    const { calls } = staffPage(() => ways(line({ second, live: second }), line({ path: 'sites.s2', site: 'Annex', second: { ...second, leads: true }, live: { ...second, leads: true }, problems: ['It is another carrier’s.'] })),
      { 'PUT /platform/911-ways/t1': refusal })
    expect(await screen.findByText('Two ways out')).toBeInTheDocument()
    expect(screen.getByText('Can’t be published')).toBeInTheDocument()
    expect(screen.getByText('It is another carrier’s.')).toBeInTheDocument()
    expect(screen.getByText(/First Telnyx, showing \+17245550190\. If it does not take the call: Hickory Telephone, showing \+17245550100\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Second way out for Main office, Cedar Works' }))
    const box = await screen.findByRole('dialog', { name: '911 from Main office' })
    await userEvent.click(within(box).getByLabelText('Telnyx first, then Hickory Telephone'))
    await userEvent.click(within(box).getByRole('button', { name: 'Save' }))
    expect(await within(box).findByText('The second way out for 911 isn’t ready.')).toBeInTheDocument()           // the dialog stays, with the reason
    await userEvent.click(within(box).getByRole('button', { name: 'Take the second way out away' }))
    expect(writes(calls).map((c) => c[2])).toEqual([{ line: 'sites.s1', number: SECOND, leads: true }, { line: 'sites.s1', number: null, leads: false }])
  })

  it('says what is missing when the organization has no number for it, or no phone system has a line', async () => {
    const first = staffPage(() => ways(line({ choices: [] })))
    await userEvent.click(await screen.findByRole('button', { name: /Second way out for Main office/ }))
    expect(screen.getByText(/This organization has no number of another carrier that is free for this\./)).toBeInTheDocument()
    first.unmount()
    staffPage(() => ways())
    expect(await screen.findByText('No phone system has a site with a 911 number yet.')).toBeInTheDocument()
  })
})

const DRAFT = { version: 1, sites: { s1: { emergency_location: 'main', emergency_number: MAIN, caller_id: MAIN, emergency_backup: { carrier: 'telnyx', number: SECOND, leads: false } } },
  numbers: { [MAIN]: { site: 's1', open: { user: 'u-ada' } }, [SECOND]: { site: 's1', open: { user: 'u-ada' } }, [ANNEX]: { site: 's1', open: { user: 'u-ada' } } },
  users: { 'u-ada': { name: 'Ada', site: 's1', extension: '100' }, 'u-lift': { name: 'Elevator', site: 's1', extension: '701', caller_id: ANNEX, emergency_backup: { carrier: 'telnyx', number: '+17245550191', leads: false } } } }
const PS = { id: 'ps', status: 'ready', published_version: 1, draft: DRAFT, draft_updated_at: 'x', problems: [], notes: [], held: null, adopted: false, apps: true, unpublished: { changed: false, users: [], added: [], removed: [], other: [] } }
const SITE = [{ id: 's1', slug: 'cw-main', name: 'Main office', address: '1 Mill Road', timezone: 'America/New_York' }]
const customer = (page: React.ReactElement, emergency = {}) => renderApp(page, { me: meWith(OWNER), routes: {
  'GET /tenants/t1/phone-system': PS, 'GET /tenants/t1/sites': SITE, 'GET /tenants/t1/numbers': [], 'GET /tenants/t1/emergency': { locations: [], numbers: [], requests: [], ...emergency } } })

describe('what the organization reads', () => {
  it('the site shows both ways, and its setup never offers the second way’s number', async () => {
    customer(<SitesPage />, { ways: [{ site_id: 's1', name: '', ways: [{ carrier: 'Hickory Telephone', number: MAIN }, { carrier: 'Telnyx', number: SECOND }], after_s: 6 },
      { site_id: 's1', name: 'Elevator (701)', ways: [{ carrier: 'Hickory Telephone', number: ANNEX }], after_s: 6 }] })
    expect(await screen.findByText(`911 from here has two ways out. First Hickory Telephone, showing ${MAIN}. If it does not take the call: Telnyx, showing ${SECOND}.`)).toBeInTheDocument()
    expect(screen.getByText(`911 from Elevator (701) has one way out. Hickory Telephone, showing ${ANNEX}. There is no second way out.`)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Set up Main office for phones' }))
    expect(within(screen.getByLabelText('A 911 call from here shows')).getAllByRole('option').map((o) => o.textContent)).toEqual([MAIN, ANNEX])
  })

  it('a site with one way says nothing new', async () => {
    customer(<SitesPage />)
    expect(await screen.findByText('Main office')).toBeInTheDocument()
    expect(screen.queryByText(/way out/)).toBeNull()
  })

  it('the number a 911 call back may use says what it follows and is not changed there', async () => {
    customer(<NumbersPage />)
    const row = (await screen.findByText(phone(SECOND))).closest('tr')!
    expect(within(row).getByText(`911’s second way out: rings what ${phone(MAIN)} rings`)).toBeInTheDocument()
    expect(within(row).queryByRole('button')).toBeNull()
    expect(screen.getByRole('button', { name: `Change ${phone(MAIN)}` })).toBeInTheDocument()
    expect(followers(DRAFT)).toEqual({ [SECOND]: MAIN, '+17245550191': ANNEX })
    expect(inOrder([])).toBe('')
  })

  it('the Dashboard says how a 911 call went, and nothing it can not know', async () => {
    const call = { at: '2026-11-12T19:00:00Z', dialed: '911', extension: '100', who: 'Ada', site: 'Main office', address: '100 Main St, Pittsburgh', answered: false, seconds: 0 }
    const e: Dashboard['emergency'] = [{ ...call, way: 'second', answered: true, seconds: 65, hung_up: false }, { ...call, at: '2026-11-12T19:01:00Z', way: 'second', hung_up: false },
      { ...call, at: '2026-11-12T19:02:00Z', way: 'second', hung_up: true }, { ...call, at: '2026-11-12T19:03:00Z', way: 'first' }, { ...call, at: '2026-11-12T19:04:00Z', way: 'first', answered: true, seconds: 65 }]
    renderApp(<DashboardPage />, { me: meWith(OWNER), routes: { 'GET /tenants/t1/dashboard': { ...BUSY, emergency: e } } })
    const items = within(await screen.findByRole('alert', { name: 'Emergency calls today' })).getAllByRole('listitem').map((x) => x.textContent)
    expect(items[0]).toContain('The first carrier did not take the call; it went out the second way and was connected for 1:05.')
    expect(items[1]).toContain('Neither the first carrier nor the second took the call: nobody answered it.')
    expect(items[2]).toContain('The first carrier did not take the call. The caller hung up before anybody answered the second way.')
    expect(items[3]).toContain('It did not connect.')
    expect(items[4]).toContain('Connected for 1:05.')
    // the site's address only beside a call that somebody took, whichever way it went out
    expect(items.map((x) => /This site’s 911 address in PhotonVox: 100 Main St, Pittsburgh$/.test(x!))).toEqual([true, false, false, false, true])
    expect(items.filter((x) => x!.includes('100 Main St'))).toHaveLength(2)
  })
})
