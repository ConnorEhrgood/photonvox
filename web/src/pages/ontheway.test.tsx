import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { OnTheWay } from '../api/transfers'
import type { Draft, HeldNumber } from '../api/types'
import { check, newRow } from '../lib/people'
import { HELD_TELNYX_NONE, TELNYX_CONNECTED } from '../test/carriers'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { refusal, SAMPLES, STAFF } from '../test/transfers'
import { NumbersPage } from './Numbers'
import { NumberStockPage } from './NumberStock'
import { OverviewPage } from './Overview'
import { SitesPage } from './Sites'
import { UsersPage } from './Users'

const HERE = '+17245550100'
const AWAY = '+17245550142'
const NEW = '+14125550143'
const MINE = meWith({ ...OWNER, features: SAMPLES.me_features })
const REASON = '(724) 555-0142 is still with the old provider. It can be used for calls out and for 911 once it has moved.'
const DRAFT: Draft = {
  version: 1, sites: { s1: { emergency_location: 'main', emergency_number: HERE, caller_id: HERE } }, users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100' } },
  numbers: { [HERE]: { site: 's1', open: { user: 'u-ada' } }, [AWAY]: { site: 's1', open: { user: 'u-ada' } } },
}
const system = (draft: Draft = DRAFT) => ({ id: 'ps1', status: 'ready', domain: 'x', instance: 'a', published_version: 1, adopted: false, apps: false, draft, draft_updated_at: 'd1', problems: [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] } })
const SITES = [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'America/Chicago' }]
const routes = (o: Record<string, unknown> = {}, draft?: Draft) => ({
  'GET /tenants/t1/phone-system': system(draft), 'GET /tenants/t1/sites': SITES, 'GET /tenants/t1/transfers': SAMPLES.customer, 'GET /tenants/t1/emergency': { locations: [{ id: 'l1', site_id: 's1', key: 'main', address: {}, status: 'validated', note: '' }], numbers: [], requests: [] },
  'GET /tenants/t1/numbers': [HERE, AWAY, NEW].map((number) => ({ number, carrier: 'telnyx', carrier_label: 'Telnyx', e911: { state: 'not_set_up', text: '911 is not set up for this number.' } })), ...o,
})
const asked = (calls: { path: string }[]) => calls.some((c) => c.path.includes('transfers'))
afterEach(() => { vi.restoreAllMocks() })

describe('a customer’s Numbers page: what is on its way', () => {
  it('shows each group with its state and, once confirmed, its day; and nothing else', async () => {
    const done: OnTheWay = { numbers: ['+17245550160'], state: 'done', day: '2026-12-15T15:00:00+00:00' }
    renderApp(<NumbersPage />, { me: MINE, routes: routes({ 'GET /tenants/t1/transfers': [done, ...SAMPLES.customer, { numbers: ['+17245550161'], state: 'canceled', day: null }] }) })          // (a canceled one says where the number is: the old service may still not end)
    const card = await screen.findByRole('region', { name: 'Numbers from your old provider' })
    await within(card).findAllByText(/Central Time/)
    const groups = within(card).getAllByRole('listitem').filter((li) => li.classList.contains('pv-way-group')).map((li) => li.textContent)
    expect(groups).toEqual(['Photon is working on it (724) 555-0142', 'Day confirmed Tuesday, January 5, at 9:00 AM (Central Time)(412) 555-0143',
      'Moved on Tuesday, December 15, at 9:00 AM (Central Time)(724) 555-0160', 'Canceled (724) 555-0161It stays with your old provider.'])
    expect(within(card).getByText('Don’t cancel your old service before the numbers have moved, or you could lose them.')).toBeInTheDocument()
    expect(screen.getAllByText('Still with the old provider. It rings here from the day it moves.')).toHaveLength(1)
  })

  it('lets one that is on its way ring something already', async () => {
    renderApp(<NumbersPage />, { me: MINE, routes: routes() })
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    const picker = await screen.findByLabelText('Number')
    await waitFor(() => expect(within(picker).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose…', '(412) 555-0143 (on its way)']))
    await userEvent.selectOptions(picker, NEW)
    expect(screen.getByText('It is still with the old provider. Choose what it rings now: calls come here from the day it moves.')).toBeInTheDocument()
    expect(screen.queryByText('911 is not set up for this number.')).toBeNull()
  })

  it('is there before the phone system is', async () => {
    renderApp(<NumbersPage />, { me: MINE, routes: routes({ 'GET /tenants/t1/phone-system': refusal(404, 'no_phone_system', 'x') }) })
    expect(await screen.findByRole('region', { name: 'Numbers from your old provider' })).toBeInTheDocument()
  })

  it('a reading that fails names no feature and can be tried again', async () => {
    let down = true
    renderApp(<NumbersPage />, { me: MINE, routes: routes({ 'GET /tenants/t1/transfers': () => (down ? refusal(500, 'x', 'Broken.') : SAMPLES.customer) }) })
    expect(await screen.findByText(/A part of this page couldn’t be read\./)).toBeInTheDocument()
    down = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('region', { name: 'Numbers from your old provider' })).toBeInTheDocument()
  })

  it('switched off, or with nothing on its way, there is no trace of it', async () => {
    const off = renderApp(<NumbersPage />, { me: meWith(OWNER), routes: routes() })
    expect(await screen.findByText('(724) 555-0142')).toBeInTheDocument()
    expect(asked(off.calls)).toBe(false)
    expect(document.body.textContent).not.toMatch(/old provider|transfer|on its way/i)
    off.unmount()
    renderApp(<NumbersPage />, { me: MINE, routes: routes({ 'GET /tenants/t1/transfers': [] }) })
    expect(await screen.findByText('(724) 555-0142')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/old provider|on its way/i)
  })
})

describe('where a number is shown on calls out or for 911', () => {
  const option = (field: HTMLElement, name: RegExp) => within(field).getByRole('option', { name }) as HTMLOptionElement

  it('a site’s 911 number and caller ID: off, with the reason, and never the one that stands there first', async () => {
    const fresh: Draft = { ...DRAFT, sites: { ...DRAFT.sites }, numbers: { [AWAY]: DRAFT.numbers![AWAY], '+17245550199': DRAFT.numbers![HERE] } }
    delete fresh.sites!.s1
    let saved: unknown
    renderApp(<SitesPage />, { me: MINE, routes: routes({ 'PUT /tenants/t1/phone-system/draft': (b: unknown) => { saved = b; return system(fresh) } }, fresh) })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up Main office for phones' }))
    const shows = await screen.findByLabelText('A 911 call from here shows')
    await waitFor(() => expect(option(shows, /still with the old provider/)).toBeDisabled())
    expect(shows).toHaveValue('+17245550199')
    expect(screen.getByLabelText('Other calls show')).toHaveValue('+17245550199')
    expect(option(screen.getByLabelText('Other calls show'), /still with the old provider/)).toBeDisabled()
    expect(screen.getByText(REASON)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect((saved as { document: Draft }).document.sites!.s1).toMatchObject({ emergency_number: '+17245550199', caller_id: '+17245550199' }))
  })

  it('a site with no number that is here yet: it says what is needed', async () => {
    const none: Draft = { ...DRAFT, sites: {}, numbers: { [AWAY]: DRAFT.numbers![AWAY] } }
    renderApp(<SitesPage />, { me: MINE, routes: routes({}, none) })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up Main office for phones' }))
    expect(await screen.findByText(/^All of the numbers are still with the old provider\./)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('a new phone system while every number is still away: the wizard says what it needs', async () => {
    const none = (away: string[]) => routes({ 'GET /tenants/t1/phone-system': system({ version: 1 }), 'GET /tenants/t1/phone-system/versions': [], 'GET /tenants/t1/phone-system/templates': [{ key: 'ring-everyone', name: 'Small office', description: 'x' }],
      'GET /tenants/t1/transfers': [{ numbers: away, state: 'draft', day: null }], 'GET /tenants/t1/numbers': [AWAY, NEW].map((number) => ({ number, carrier: 'telnyx', carrier_label: 'Telnyx', e911: null })) })
    const main = async () => {
      await userEvent.click(await screen.findByRole('button', { name: /Set up|template/ }))
      const d = within(await screen.findByRole('dialog'))
      for (const [label, value] of [['Street', '1 Test St'], ['City', 'Erie'], ['State', 'PA'], ['ZIP code', '16501']]) await userEvent.type(d.getByLabelText(label), value)
      await userEvent.click(d.getByRole('button', { name: 'Next' }))
      await d.findByRole('option', { name: /4125550143/ })
      return d
    }
    const all = renderApp(<OverviewPage />, { me: MINE, routes: none([AWAY, NEW]) })
    const d = await main()
    expect(await d.findByText('The phone system needs a number that is here already to start with: ask Photon for one.')).toBeInTheDocument()
    expect(d.getByRole('button', { name: 'Next' })).toBeDisabled()
    all.unmount(); sessionStorage.clear()
    renderApp(<OverviewPage />, { me: MINE, routes: none([AWAY]) })
    const one = await main()
    expect(await one.findByText(REASON)).toBeInTheDocument()
    expect(one.queryByText(/ask Photon for one\./)).toBeNull()
  })

  it('a person’s direct number: off with the reason; one an import gave them stays as it is, unshown, when something else is saved', async () => {
    const draft: Draft = { ...DRAFT, users: { 'u-ada': { ...DRAFT.users!['u-ada'], direct_number: AWAY, show: 'site' } }, numbers: { ...DRAFT.numbers, [NEW]: DRAFT.numbers![HERE] } }
    let saved: unknown
    renderApp(<UsersPage />, { me: MINE, routes: routes({ 'PUT /tenants/t1/phone-system/draft': (b: unknown) => { saved = b; return system(draft) }, 'POST /tenants/t1/phone-system/publish': refusal(409, 'x', 'Not now.') }, draft) })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const direct = await screen.findByLabelText('Direct number (optional)')
    await waitFor(() => expect(option(direct, /\(412\) 555-0143 \(still with the old provider\)/)).toBeDisabled())
    expect(direct).toHaveValue(AWAY)
    expect(direct).toHaveAccessibleDescription(/2 numbers are still with the old provider\. They can be used for calls out and for 911 once they have moved\./)
    await userEvent.type(screen.getByLabelText('Name'), 's')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect((saved as { document: Draft }).document.users!['u-ada']).toMatchObject({ name: 'Ada Fronts', direct_number: AWAY, show: 'site' }))
  })

  it('many people at once: a pasted one is refused with the real reason', () => {
    const r = newRow({ name: 'Bo', extension: '101', auto: false, direct: AWAY })
    const found = check([r], { draft: DRAFT, site: 's1', sites: SITES, numbers: [HERE], away: new Set([AWAY]) })
    expect(found.get(r.id)?.direct?.text).toBe('(724) 555-0142 is still with the old provider. It can be a direct number once it has moved.')
  })
})

describe('Number stock: a number on its way', () => {
  const porting: HeldNumber = { ...HELD_TELNYX_NONE, number: AWAY, state: 'porting' }
  const stock = (me = STAFF) => renderApp(<NumberStockPage />, { me, routes: { 'GET /platform/numbers': [porting], 'GET /platform/organizations': [], 'GET /platform/carriers': [TELNYX_CONNECTED] } })
  it('can’t be given away or registered for 911, and leads to the transfers', async () => {
    const on = stock()
    const row = (await screen.findByText(AWAY)).closest('tr')!
    expect(row).toHaveTextContent('Still with the old provider. 911 can be registered once it has moved.')
    expect(within(row).queryAllByRole('button')).toHaveLength(0)
    expect(within(row).getByRole('link', { name: `See the transfers: ${AWAY}` })).toHaveAttribute('href', '/platform/transfers')
    on.unmount()
    stock({ ...STAFF, features: undefined })
    expect(within((await screen.findByText(AWAY)).closest('tr')!).queryByRole('link')).toBeNull()
  })
})
