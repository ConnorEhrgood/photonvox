import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { HeldNumber } from '../api/types'
import { carrierError, newPrice, spaced, toCents } from '../lib/carrier'
import { ApiError } from '../api/client'
import {
  HELD_HTC, HELD_TELNYX_FAILED, HELD_TELNYX_NONE, HELD_TELNYX_ORDER_FAILED, HELD_TELNYX_ORDERING, HELD_TELNYX_PROVISIONING, HELD_TELNYX_REGISTERED,
  HELD_TELNYX_STALE, HELD_TELNYX_STOCK, LOCATIONS, SEARCH_RESULTS, TELNYX_CONNECTED, TELNYX_NOT_CONNECTED,
} from '../test/carriers'
import { OWNER, meWith, renderApp } from '../test/helpers'
import { NumberStockPage } from './NumberStock'

const ORGS = [{ id: 't1', name: 'Cedar Works', status: 'active', plan_key: '', home_region: 'us-east', partner_id: null }]
const refusal = (status: number, code: string, detail: string, more: Record<string, unknown> = {}) =>
  new Response(JSON.stringify({ detail: { code, detail, ...more } }), { status })
const writes = (calls: { method: string; path: string; body?: unknown }[]) => calls.filter((c) => c.method !== 'GET').map((c) => [c.method, c.path, c.body])
const SEARCH = 'GET /platform/carriers/telnyx/numbers/search'

const ADMIN = { ...meWith(OWNER), is_staff: true, is_platform_admin: true }
function setup(list: HeldNumber[], routes: Record<string, unknown> = {}, carriers = [TELNYX_CONNECTED], me = ADMIN) {
  return renderApp(<NumberStockPage />, { me, routes: { 'GET /platform/numbers': () => list, 'GET /platform/organizations': ORGS, 'GET /platform/carriers': carriers, ...routes } })
}
const row = (n: string) => screen.getByText(n).closest('tr')!

afterEach(() => { vi.useRealTimers() })

describe('number stock: find and order a Telnyx number', () => {
  it('searches by place with the exact query, lists prices, and orders only after the confirm dialog', async () => {
    let list: HeldNumber[] = []
    const { calls } = setup(list, {
      'GET /platform/numbers': () => list,
      [SEARCH]: SEARCH_RESULTS,
      'POST /platform/numbers/order': () => { list = [{ ...HELD_TELNYX_STOCK, number: '+17245550123', tenant_id: 't1', organization: 'Cedar Works' }]; return { number: '+17245550123', state: 'active', tenant_id: 't1', monthly_cents: 100, upfront_cents: 100, adopted: false } },
    })
    expect(await screen.findByText('No numbers yet.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Area code'), '724')
    await userEvent.type(screen.getByLabelText('City'), ' Washington ')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    const hit = (await screen.findByText('+17245550123')).closest('tr')!
    expect(within(hit).getByText('Washington, PA')).toBeInTheDocument()
    expect(within(hit).getAllByText('$1.00')).toHaveLength(2)
    expect(calls.filter((c) => c.method === 'GET' && c.path.startsWith('/platform/carriers/telnyx')).map((c) => c.path))
      .toEqual(['/platform/carriers/telnyx/numbers/search?state=PA&area_code=724&city=Washington&type=local'])
    expect(writes(calls)).toEqual([])                                   // searching spends nothing

    await userEvent.click(screen.getByRole('button', { name: 'Order +17245550123' }))
    const dialog = await screen.findByRole('dialog', { name: 'Order +1 724 555 0123?' })
    expect(within(dialog).getByText(/This buys the number from Telnyx now\. It costs \$1\.00 once and \$1\.00 a month, charged to Photon’s Telnyx account\. Giving it back later does not refund the one-time cost\./)).toBeInTheDocument()
    expect(writes(calls)).toEqual([])                                   // nothing is bought until the button
    await userEvent.selectOptions(within(dialog).getByLabelText('Assign to'), 't1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Order number' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes(calls)).toEqual([['POST', '/platform/numbers/order', { number: '+17245550123', tenant_id: 't1', expect_monthly_cents: 100, expect_upfront_cents: 100 }]])
    await waitFor(() => expect(within(screen.getAllByText('+17245550123')[1].closest('tr')!).getByText('Cedar Works')).toBeInTheDocument())  // the list was read again
  })

  it('a toll-free search with no filters but the state, and Cancel buys nothing', async () => {
    const { calls } = setup([], { [SEARCH]: SEARCH_RESULTS })
    await screen.findByText('No numbers yet.')
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'toll_free')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('+17245550124')
    expect(calls.find((c) => c.path.includes('/search'))!.path).toContain('state=PA&type=toll_free')
    await userEvent.click(screen.getByRole('button', { name: 'Order +17245550124' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(writes(calls)).toEqual([])
  })

  it('a changed price asks again with the new price, and the new price is what the order promises', async () => {
    const bodies: unknown[] = []
    let attempt = 0
    setup([], { [SEARCH]: SEARCH_RESULTS, 'POST /platform/numbers/order': (b: unknown) => {
      bodies.push(b)
      return attempt++ === 0 ? refusal(409, 'price_changed', 'The price changed.', { monthly_cents: 150, upfront_cents: 100 })
        : { number: '+17245550123', state: 'active', tenant_id: null, monthly_cents: 150, upfront_cents: 100, adopted: false }
    } })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order +17245550123' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order number' }))
    expect(await screen.findByText(/Telnyx changed the price/)).toBeInTheDocument()
    expect(screen.getByText(/It costs \$1\.00 once and \$1\.50 a month/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Order number' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(bodies).toEqual([
      { number: '+17245550123', tenant_id: null, expect_monthly_cents: 100, expect_upfront_cents: 100 },
      { number: '+17245550123', tenant_id: null, expect_monthly_cents: 150, expect_upfront_cents: 100 }])
  })

  it('a refused order says why in plain words and keeps the dialog', async () => {
    setup([], { [SEARCH]: SEARCH_RESULTS, 'POST /platform/numbers/order': refusal(409, 'not_available', 'x') })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order +17245550123' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order number' }))
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('That number was just taken. Search again.')
    expect(screen.getByRole('button', { name: 'Order number' })).toBeEnabled()
  })

  it('a number the account already has asks first, and only an explicit yes uses it (nothing is bought)', async () => {
    const bodies: unknown[] = []
    setup([], { [SEARCH]: SEARCH_RESULTS, 'POST /platform/numbers/order': (b: unknown) => {
      bodies.push(b)
      return bodies.length === 1 ? refusal(409, 'already_on_account', 'x')
        : { number: '+17245550123', state: 'active', tenant_id: null, monthly_cents: 0, upfront_cents: 0, adopted: true }
    } })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order +17245550123' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order number' }))
    expect(await screen.findByText(/Telnyx already has this number on Photon’s account\. Use it, and nothing is bought/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Use this number' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(bodies).toEqual([
      { number: '+17245550123', tenant_id: null, expect_monthly_cents: 100, expect_upfront_cents: 100 },
      { number: '+17245550123', tenant_id: null, expect_monthly_cents: 100, expect_upfront_cents: 100, adopt: true }])
  })

  it('an order that came back failed says what to do, and a failed row is refused with the way out', async () => {
    setup([], { [SEARCH]: SEARCH_RESULTS, 'POST /platform/numbers/order': { number: '+17245550123', state: 'failed', tenant_id: null, monthly_cents: 100, upfront_cents: 100, adopted: false } })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order +17245550123' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Order number' }))
    expect(await screen.findByText('The order did not finish. Give the number back from the list, then order again.', { selector: '[role=status]' })).toBeInTheDocument()
    expect(carrierError(new ApiError(409, 'x', { code: 'held_failed' }))).toBe('The last order failed: give it back, then order again.')
  })

  it('an order Telnyx is still processing says so, and the list is read again every 5 seconds until it is done', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    let list: HeldNumber[] = []
    const { calls } = setup(list, {
      'GET /platform/numbers': () => list, [SEARCH]: SEARCH_RESULTS,
      'POST /platform/numbers/order': () => { list = [HELD_TELNYX_ORDERING]; return { number: '+17245550205', state: 'ordering', tenant_id: null, monthly_cents: 100, upfront_cents: 100, adopted: false } },
    })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }), { advanceTimers: vi.advanceTimersByTime })
    await userEvent.click(await screen.findByRole('button', { name: 'Order +17245550123' }), { advanceTimers: vi.advanceTimersByTime })
    await userEvent.click(await screen.findByRole('button', { name: 'Order number' }), { advanceTimers: vi.advanceTimersByTime })
    expect(await screen.findByText('Telnyx is still processing the order.', { selector: '[role=status]' })).toBeInTheDocument()
    expect(await within(row('+17245550205')).findByText('Ordering')).toBeInTheDocument()
    const reads = () => calls.filter((c) => c.path === '/platform/numbers').length
    const before = reads()
    list = [{ ...HELD_TELNYX_ORDERING, state: 'active' }]
    await act(async () => { vi.advanceTimersByTime(5000) })
    await waitFor(() => expect(reads()).toBe(before + 1))
    await waitFor(() => expect(within(row('+17245550205')).getByText('911 not set up')).toBeInTheDocument())
    await act(async () => { vi.advanceTimersByTime(15000) })
    expect(reads()).toBe(before + 1)                                    // nothing is working any more: it stops asking
  })

  it('a search with nothing found and a search Telnyx refuses', async () => {
    let first = true
    setup([], { [SEARCH]: () => (first ? (first = false, { results: [], searched_at: '' }) : refusal(502, 'carrier_unreachable', 'x')) })
    await screen.findByText('No numbers yet.')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No numbers match. Try another area code or city.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Telnyx is not answering right now. Try again in a minute.')
    expect(screen.queryByText('No numbers match. Try another area code or city.')).toBeNull()
  })

  it('a bad area code stops the search; with no state, area or city there is nothing to search for', async () => {
    setup([], { [SEARCH]: SEARCH_RESULTS })
    await screen.findByText('No numbers yet.')
    await userEvent.type(screen.getByLabelText('Area code'), '12')
    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled()          // not three digits yet
    expect(screen.queryByText(/An area code is three digits/)).toBeNull()
    await userEvent.type(screen.getByLabelText('Area code'), '3')
    expect(screen.getByText(/An area code is three digits/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled()
    await userEvent.clear(screen.getByLabelText('Area code'))
    await userEvent.selectOptions(screen.getByLabelText('State'), '')
    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled()
  })

  it('when Telnyx is not connected the search is off and says what an operator does', async () => {
    setup([HELD_HTC], {}, [TELNYX_NOT_CONNECTED])
    expect(await screen.findByText('Telnyx is not connected. An operator sets the key with manage carrier-set telnyx.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled()
    expect(screen.getByLabelText('City')).toBeDisabled()
  })
})

describe('number stock: 911 state of each number', () => {
  const LIST = [HELD_HTC, HELD_TELNYX_NONE, HELD_TELNYX_PROVISIONING, HELD_TELNYX_REGISTERED, HELD_TELNYX_STALE, HELD_TELNYX_FAILED, HELD_TELNYX_ORDERING, HELD_TELNYX_ORDER_FAILED, HELD_TELNYX_STOCK]
  it('says each state in words, with the carrier named', async () => {
    setup(LIST)
    await screen.findByText('+17243504845')
    const r = (n: string) => within(row(n))
    expect(r('+17245550100').getByText('Handled by Hickory')).toBeInTheDocument()
    expect(r('+17245550100').getByText('HTC')).toBeInTheDocument()
    expect(r('+17243504845').getByText('Telnyx')).toBeInTheDocument()
    expect(r('+17243504845').getByText('911 not set up')).toBeInTheDocument()
    expect(r('+17243504845').getByText('Register a 911 address before this number can be a site’s emergency number.')).toBeInTheDocument()
    expect(r('+17245550201').getByText('911 in progress')).toBeInTheDocument()
    expect(r('+17245550201').getByText('Telnyx is setting this up. Check again in a few minutes.')).toBeInTheDocument()
    expect(r('+17245550202').getByText('911 ready')).toBeInTheDocument()
    expect(r('+17245550202').getByText('Registered at 57 East Chestnut Street, Washington, PA 15301.')).toBeInTheDocument()
    expect(r('+17245550203').getByText('911 address changed')).toBeInTheDocument()
    expect(r('+17245550203').getByText(/Register it again\./)).toBeInTheDocument()
    expect(r('+17245550204').getByText('911 failed')).toBeInTheDocument()
    expect(r('+17245550204').getByText(/validated by hand: ask Telnyx support/)).toBeInTheDocument()
    expect(r('+17245550205').getByText('Ordering')).toBeInTheDocument()
    expect(r('+17245550206').getByText('Order failed')).toBeInTheDocument()
    expect(r('+17245550206').getByText('Telnyx could not complete the order.')).toBeInTheDocument()
  })

  it('offers each state only the actions that make sense', async () => {
    setup(LIST)
    await screen.findByText('+17243504845')
    const names = (n: string) => within(row(n)).queryAllByRole('button').map((b) => b.textContent)
    expect(names('+17245550100')).toEqual(['Back to stock'])                                       // HTC: unchanged
    expect(names('+17243504845')).toEqual(['Register 911 address', 'Back to stock'])
    expect(names('+17245550201')).toEqual(['Check again', 'Back to stock'])
    expect(names('+17245550202')).toEqual(['Remove 911 registration', 'Back to stock'])
    expect(names('+17245550203')).toEqual(['Register 911 address', 'Remove 911 registration', 'Back to stock'])
    expect(names('+17245550204')).toEqual(['Register 911 address', 'Remove 911 registration', 'Check again', 'Back to stock'])
    expect(names('+17245550205')).toEqual(['Check again'])                                         // in flight: it can not be given back
    expect(names('+17245550206')).toEqual(['Give back'])
    expect(names('+17245550207')).toEqual(['Give back'])                                           // in stock: no 911 to register yet
  })

  it('registers a number at one of its organization’s 911 addresses', async () => {
    let list = [HELD_TELNYX_NONE]
    const { calls } = setup(list, {
      'GET /platform/numbers': () => list,
      'GET /platform/numbers/%2B17243504845/e911/locations': LOCATIONS,
      'POST /platform/numbers/%2B17243504845/e911': () => { list = [HELD_TELNYX_REGISTERED].map((h) => ({ ...h, number: '+17243504845' })); return {} },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Register 911 address: +17243504845' }))
    const dialog = await screen.findByRole('dialog', { name: 'Register 911 address for +17243504845' })
    expect(within(dialog).getByRole('button', { name: 'Register' })).toBeDisabled()
    await userEvent.selectOptions(await within(dialog).findByLabelText('911 address'), 'loc1')
    expect(within(dialog).getByText('57 East Chestnut Street, Washington, PA 15301')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Register' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes(calls)).toEqual([['POST', '/platform/numbers/%2B17243504845/e911', { location_id: 'loc1' }]])
    expect(await screen.findByText('911 ready')).toBeInTheDocument()
  })

  it('an address Telnyx can not use writes nothing and shows its suggestion', async () => {
    setup([HELD_TELNYX_NONE], {
      'GET /platform/numbers/%2B17243504845/e911/locations': LOCATIONS,
      'POST /platform/numbers/%2B17243504845/e911': refusal(422, 'address_invalid', 'Telnyx can not use this address for 911: the street number was not found.',
        { suggested: { street: '57 E Chestnut St', unit: '', city: 'Washington', state: 'PA', zip: '15301' } }),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Register 911 address: +17243504845' }))
    await userEvent.selectOptions(await screen.findByLabelText('911 address'), 'loc2')
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Telnyx can not use this address for 911: the street number was not found. Correct the site’s 911 address in PhotonVox, then register again. Telnyx suggests: 57 E Chestnut St, Washington, PA 15301.')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('an organization with no validated 911 address can not be registered yet', async () => {
    setup([HELD_TELNYX_NONE], { 'GET /platform/numbers/%2B17243504845/e911/locations': [] })
    await userEvent.click(await screen.findByRole('button', { name: 'Register 911 address: +17243504845' }))
    expect(await screen.findByText(/no validated 911 address yet/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Register' })).toBeDisabled()
  })

  it('a demo organization is refused in the API’s words for it', async () => {
    setup([HELD_TELNYX_NONE], {
      'GET /platform/numbers/%2B17243504845/e911/locations': LOCATIONS,
      'POST /platform/numbers/%2B17243504845/e911': refusal(409, 'demo_never_registered', 'x'),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Register 911 address: +17243504845' }))
    await userEvent.selectOptions(await screen.findByLabelText('911 address'), 'loc1')
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Demo organizations never register real 911 addresses.')
  })

  it('removing a registration asks first, and a refusal because a phone system uses it is shown', async () => {
    let refuse = true
    const { calls } = setup([HELD_TELNYX_REGISTERED], { 'DELETE /platform/numbers/%2B17245550202/e911?confirm=%2B17245550202': () => (refuse ? refusal(409, 'in_use', 'x') : null) })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove 911 registration: +17245550202' }))
    expect(writes(calls)).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Remove registration' }))
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('Its phone system still uses this number: take it out there first.')
    refuse = false
    await userEvent.click(screen.getByRole('button', { name: 'Remove registration' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes(calls).map((w) => [w[0], w[1]])).toEqual(Array(2).fill(['DELETE', '/platform/numbers/%2B17245550202/e911?confirm=%2B17245550202']))   // the number itself is sent
  })

  it('Check again reads the number from Telnyx', async () => {
    const { calls } = setup([HELD_TELNYX_PROVISIONING], { 'POST /platform/numbers/%2B17245550201/refresh': {} })
    await userEvent.click(await screen.findByRole('button', { name: 'Check again: +17245550201' }))
    await waitFor(() => expect(writes(calls)).toEqual([['POST', '/platform/numbers/%2B17245550201/refresh', undefined]]))
  })

  it('giving a Telnyx number back asks first and says it can not be undone; a failed order is only taken off the list', async () => {
    const { calls } = setup([HELD_TELNYX_STOCK, HELD_TELNYX_ORDER_FAILED], { 'DELETE /platform/numbers/%2B17245550207?confirm=%2B17245550207': null, 'DELETE /platform/numbers/%2B17245550206?confirm=%2B17245550206': null })
    await userEvent.click(await screen.findByRole('button', { name: 'Give +17245550207 back to the carrier' }))
    expect(screen.getByText('This gives the number back to Telnyx. It can not be undone and the one-time cost is not refunded.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(writes(calls)).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Give +17245550206 back to the carrier' }))
    expect(screen.getByText('This takes the failed order off the list.')).toBeInTheDocument()
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Give back' }))
    await waitFor(() => expect(writes(calls)).toEqual([['DELETE', '/platform/numbers/%2B17245550206?confirm=%2B17245550206', undefined]]))
  })

  it('moving a registered number to another organization is refused in words', async () => {
    setup([HELD_TELNYX_STOCK], { 'PUT /platform/numbers/%2B17245550207': refusal(409, 'e911_registered', 'x') })
    await screen.findByText('+17245550207')
    await userEvent.type(screen.getByLabelText('Number'), '17245550207')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Remove its 911 registration first.')
  })

  it('a row from an API that only knows HTC (no carrier fields) still shows', async () => {
    setup([{ number: '+17245550100', tenant_id: null, organization: null, carrier: 'htc', note: '' }], { 'DELETE /platform/numbers/%2B17245550100': null })
    expect(await screen.findByText('Handled by Hickory')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Give +17245550100 back to the carrier' }))   // HTC: no dialog, as before
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('carrier words', () => {
  const api = (code: string, data: Record<string, unknown> = {}) => new ApiError(409, 'plain', { code, ...data })
  it('maps each code to the sentence staff read', () => {
    expect(carrierError(api('carrier_refused'))).toBe('Telnyx refused PhotonVox’s key. Photon has been told.')
    expect(carrierError(api('held_elsewhere'))).toBe('Photon already holds this number with another carrier.')
    expect(carrierError(api('carrier_not_connected'))).toMatch(/^Telnyx is not connected\./)
    expect(carrierError(api('address_invalid'))).toBe('Telnyx can not use this address for 911: plain. Correct the site’s 911 address in PhotonVox, then register again.')
    expect(carrierError(api('no_organization'))).toBe('plain')
    expect(carrierError(api('demo_never_ordered'))).toBe('A demo organization never gets a real number.')
    expect(carrierError(api('on_other_connection'))).toMatch(/^That number is in use on another Telnyx connection\./)
    expect(carrierError(new Error('boom'))).toBe('boom')
    expect(carrierError('text')).toBe('text')
  })
  it('reads a new price only from a price_changed refusal that carries both numbers', () => {
    expect(newPrice(api('price_changed', { monthly_cents: 5, upfront_cents: 7 }))).toEqual({ monthly: 5, upfront: 7 })
    expect(newPrice(api('price_changed'))).toBeNull()
    expect(newPrice(api('not_available'))).toBeNull()
  })
  it('formats money and numbers', () => {
    expect([toCents('12.34'), toCents('0.995'), toCents(null), toCents('x')]).toEqual([1234, 100, null, null])
    expect([spaced('+17245550123'), spaced('555')]).toEqual(['+1 724 555 0123', '555'])
  })
})

describe('number stock: staff who are not platform administrators', () => {
  const HINT = 'Only a platform administrator can order a number, give one back to Telnyx, or remove a 911 registration. Ask one to do it.'
  it('may search, assign and register 911, and read who orders, gives back and removes', async () => {
    const { calls } = setup([HELD_TELNYX_REGISTERED, HELD_TELNYX_STOCK, HELD_TELNYX_NONE], { [SEARCH]: SEARCH_RESULTS }, [TELNYX_CONNECTED], { ...ADMIN, is_platform_admin: false })
    expect(await screen.findByText(HINT)).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Search' }))
    for (const name of ['Order +17245550123', `Remove 911 registration: ${HELD_TELNYX_REGISTERED.number}`, `Give ${HELD_TELNYX_STOCK.number} back to the carrier`]) {
      const b = await screen.findByRole('button', { name })
      expect(b).toBeDisabled()
      expect(b).toHaveAccessibleDescription(HINT)
    }
    expect(screen.getByRole('button', { name: `Register 911 address: ${HELD_TELNYX_NONE.number}` })).toBeEnabled()
    expect(writes(calls)).toEqual([])
  })

  it('an administrator reads no such line', async () => {
    setup([HELD_TELNYX_REGISTERED])
    expect(await screen.findByRole('button', { name: `Remove 911 registration: ${HELD_TELNYX_REGISTERED.number}` })).toBeEnabled()
    expect(screen.queryByText(HINT)).toBeNull()
  })
})
