import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { CarrierStatus, CustomerNumber, Draft, PhoneSystemSummary } from '../api/types'
import { TELNYX_CONNECTED, TELNYX_NOT_CONNECTED, TELNYX_REFUSED } from '../test/carriers'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { App } from '../App'
import { NumbersPage } from './Numbers'
import { UpstreamsPage } from './Upstreams'

const STAFF = { ...meWith(OWNER), is_staff: true }
const refusal = (status: number, code: string, detail: string) => new Response(JSON.stringify({ detail: { code, detail } }), { status })
const withCarrier = (c: CarrierStatus, more: Record<string, unknown> = {}) => ({ 'GET /platform/carriers': [c], ...more })

describe('Platform > Upstreams (Telnyx)', () => {
  it('shows a connected Telnyx: balance, connection, profile, engine address, numbers, and each engine’s gateway', async () => {
    renderApp(<UpstreamsPage />, { routes: withCarrier(TELNYX_CONNECTED) })
    const card = await screen.findByRole('region', { name: 'Telnyx' })
    expect(within(card).getByText('Connected')).toBeInTheDocument()
    expect(within(card).getByText(/\$52\.34 available/)).toBeInTheDocument()
    expect(within(card).getByText(/checked \d+:\d\d/)).toBeInTheDocument()
    expect(within(card).getByText('3119451161250235727')).toBeInTheDocument()
    expect(within(card).getByText('3119451117939852620')).toBeInTheDocument()
    expect(within(card).getAllByText(/photonvox-live-a/)).toHaveLength(2)
    expect(within(card).getByText('192.234.34.66:5080')).toBeInTheDocument()
    expect(within(card).getByText('1 active, 0 ordering, 0 registered for 911')).toBeInTheDocument()
    expect(within(card).getByText('live-a')).toBeInTheDocument()
    expect(within(card).getByText('Telnyx gateway present')).toBeInTheDocument()
    expect(within(card).queryByText('Low balance')).toBeNull()
    expect(screen.getByRole('link', { name: 'Instances' })).toHaveAttribute('href', '/platform/instances')
  })

  it('not connected says what an operator runs, and offers nothing to press', async () => {
    renderApp(<UpstreamsPage />, { routes: withCarrier(TELNYX_NOT_CONNECTED) })
    expect(await screen.findByText('Not connected')).toBeInTheDocument()
    expect(screen.getByText('Telnyx is not connected. An operator runs: manage carrier-set telnyx (the key goes on standard input).')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull()
  })

  it('a refused key is shown as such with what Telnyx said', async () => {
    renderApp(<UpstreamsPage />, { routes: withCarrier(TELNYX_REFUSED) })
    expect(await screen.findByText('Key refused')).toBeInTheDocument()
    expect(screen.getByText('Telnyx refused PhotonVox’s key. Photon has been told.')).toBeInTheDocument()
  })

  it('a failed check that is not a refusal is a warning, not a refused key', async () => {
    renderApp(<UpstreamsPage />, { routes: withCarrier({ ...TELNYX_CONNECTED, last_error: 'Telnyx is not answering right now. Try again in a minute.' }) })
    expect(await screen.findByText('Last check failed')).toBeInTheDocument()
    expect(screen.queryByText('Key refused')).toBeNull()
  })

  it('warns of a low balance, and not of a balance of exactly the setting', async () => {
    const { unmount } = renderApp(<UpstreamsPage />, { routes: withCarrier({ ...TELNYX_CONNECTED, balance: { balance: '14.99', available_credit: '14.99', currency: 'USD' } }) })
    expect(await screen.findByText('Low balance')).toBeInTheDocument()
    expect(screen.getByText(/Under \$15\.00: Telnyx should have refilled it by itself\./)).toBeInTheDocument()
    unmount()
    renderApp(<UpstreamsPage />, { routes: withCarrier({ ...TELNYX_CONNECTED, balance: { balance: '15.00', available_credit: '15.00', currency: 'USD' } }) })
    await screen.findByText(/\$15\.00 available/)
    expect(screen.queryByText('Low balance')).toBeNull()
  })

  it('says when an engine has no Telnyx gateway, and when no balance was read', async () => {
    renderApp(<UpstreamsPage />, { routes: withCarrier({ ...TELNYX_CONNECTED, balance: null, checked_at: null, engine: null,
      instances: [{ name: 'live-a', gateway_present: false }] }) })
    expect(await screen.findByText('Telnyx gateway missing: an operator runs set-own-gateway')).toBeInTheDocument()
    expect(screen.getByText('Not read yet')).toBeInTheDocument()
    expect(screen.getByText('Not recorded')).toBeInTheDocument()
  })

  it('Check now asks Telnyx once and shows the new numbers (the answer may be one carrier or a list)', async () => {
    const { calls, unmount } = renderApp(<UpstreamsPage />, { routes: withCarrier(TELNYX_CONNECTED, {
      'POST /platform/carriers/telnyx/check': { ...TELNYX_CONNECTED, balance: { balance: '12.00', available_credit: '12.00', currency: 'USD' } } }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    expect(await screen.findByText(/\$12\.00 available/)).toBeInTheDocument()
    expect(screen.getByText('Low balance')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/platform/carriers/telnyx/check'])
    unmount()
    renderApp(<UpstreamsPage />, { routes: withCarrier(TELNYX_CONNECTED, { 'POST /platform/carriers/telnyx/check': [{ ...TELNYX_CONNECTED, numbers: { active: 2, ordering: 0, e911_registered: 1 } }] }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    expect(await screen.findByText('2 active, 0 ordering, 1 registered for 911')).toBeInTheDocument()
  })

  it('a failed check says why and shows what the API kept from it', async () => {
    let reads = 0
    renderApp(<UpstreamsPage />, { routes: { 'GET /platform/carriers': () => [reads++ === 0 ? TELNYX_CONNECTED : TELNYX_REFUSED],
      'POST /platform/carriers/telnyx/check': refusal(502, 'carrier_refused', 'x') } })
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }))
    expect(await screen.findByText('Key refused')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Telnyx refused PhotonVox’s key. Photon has been told.')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Check now' })).toBeEnabled())
  })

  it('never shows anything key-like, even when the API sent extra fields', async () => {
    const { container } = renderApp(<UpstreamsPage />, { routes: withCarrier({ ...TELNYX_CONNECTED, api_key: 'KEY0123456789abcdefghij', api_key_sealed: 'gAAAA-sealed' } as CarrierStatus) })
    await screen.findByRole('region', { name: 'Telnyx' })
    expect(container.textContent).not.toMatch(/KEY0123|gAAAA|api_key/)
  })

  it('is the page behind the Platform > Upstreams tab (not the “not built” stub)', async () => {
    renderApp(<App />, { route: '/platform/upstreams', me: STAFF, routes: withCarrier(TELNYX_CONNECTED, { 'GET /platform/organizations': [] }), bare: true })
    expect(await screen.findByRole('region', { name: 'Telnyx' })).toBeInTheDocument()
    expect(screen.queryByText('Not built yet')).toBeNull()
  })
})

describe('customer pages with the new number fields', () => {
  const B = '/tenants/t1'
  const NUMBERS: CustomerNumber[] = [
    { number: '+17245550100', carrier: 'htc', carrier_label: 'Hickory Telephone', e911: null },
    { number: '+17243504845', carrier: 'telnyx', carrier_label: 'Telnyx', e911: { state: 'registered', text: '911 is set up for this number at 57 East Chestnut Street, Washington, PA 15301.' } },
    { number: '+17245550202', carrier: 'telnyx', carrier_label: 'Telnyx', e911: { state: 'not_set_up', text: '911 is not set up for this number yet. Photon staff do this before the phone system can be published.' } },
  ]
  const draft: Draft = { version: 1, sites: { s1: { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' } } }
  const ps: PhoneSystemSummary = { id: 'ps1', status: 'new', domain: 'd', instance: 'colo-a', published_version: null, adopted: false, apps: false, draft_updated_at: 'x', draft, problems: [],
    drift: { checked_at: null, changed: 0, missing: 0, extra: [] } }

  it('the number picker lists every number and says each one’s 911 state in words (HTC numbers say nothing here)', async () => {
    renderApp(<NumbersPage />, { routes: { [`GET ${B}/phone-system`]: ps, [`GET ${B}/sites`]: [{ id: 's1', slug: 'm', name: 'Main', address: '', timezone: 'America/New_York' }], [`GET ${B}/numbers`]: NUMBERS } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add a number' })
    await waitFor(() => expect(within(within(dialog).getByLabelText('Number')).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose…', '(724) 555-0100', '(724) 350-4845', '(724) 555-0202']))
    await userEvent.selectOptions(within(dialog).getByLabelText('Number'), '+17245550100')
    expect(within(dialog).queryByText(/911 is/)).toBeNull()
    await userEvent.selectOptions(within(dialog).getByLabelText('Number'), '+17243504845')
    expect(within(dialog).getByText('911 is set up for this number at 57 East Chestnut Street, Washington, PA 15301.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByLabelText('Number'), '+17245550202')
    expect(within(dialog).getByText(/911 is not set up for this number yet\./)).toBeInTheDocument()
  })
})
