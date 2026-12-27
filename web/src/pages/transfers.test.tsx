import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { TransferRow } from '../api/transfers'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { ID, refusal, SAMPLES, STAFF, transfer } from '../test/transfers'

const LIST = '/platform/transfers'
const ORGS = [{ id: 'o1', name: 'Example Bakery', status: 'active', plan_key: '', home_region: '', partner_id: null }, { id: 'o2', name: 'Sample Dental', status: 'active', plan_key: '', home_region: '', partner_id: null }]
const open = (route: string, routes: Record<string, unknown> = {}, me = STAFF) =>
  renderApp(<App />, { route, me, bare: true, routes: { [`GET ${LIST}`]: SAMPLES.list, 'GET /platform/organizations': ORGS, 'GET /platform/instances': [], 'GET /platform/monitor': { last_pass_at: null }, ...routes } })
const writes = (calls: { method: string; path: string; body?: unknown }[]) => calls.filter((c) => c.method !== 'GET').map((c) => [c.method, c.path, c.body])
const row = (over: Partial<TransferRow>): TransferRow => ({ ...SAMPLES.list[1], ...over })

afterEach(() => { vi.useRealTimers() })

describe('Platform, Transfers', () => {
  it('lists open ones first, each with its customer, numbers, state, day and reason; the ended ones apart', async () => {
    open(LIST)
    const table = await screen.findByRole('table', { name: 'Open' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent('Example Bakery')
    expect(rows[0]).toHaveTextContent('Needs attention')
    expect(rows[0]).toHaveTextContent('The old provider has another name for this account. Write it exactly as on their bill. Telnyx says: “The person or company name does not match the one the losing service provider has on record.”')
    expect(rows[0]).toHaveTextContent('Only a part so far: Tuesday, January 5, at 10:00 AM (Eastern Time)')                       // the other part was refused
    expect(rows[1]).toHaveTextContent('(724) 555-0144')
    expect(rows[1]).toHaveTextContent('Not sent yet')
    expect(within(rows[0]).getByRole('link', { name: 'Example Bakery' })).toHaveAttribute('href', `${LIST}/${SAMPLES.list[0].id}`)
    const over = within(screen.getByRole('table', { name: 'Moved or canceled' })).getAllByRole('row')[1]
    expect(over).toHaveTextContent('Moved')
    expect(over).toHaveTextContent('Tuesday, December 15, at 10:00 AM (Eastern Time)')
    expect(screen.getByRole('link', { name: 'Transfers' })).toHaveAttribute('href', LIST)
    expect(screen.getByRole('link', { name: 'Move numbers in' })).toHaveAttribute('href', `${LIST}/new`)
  })

  it('a wish, a transfer that left a number behind, and a state only PhotonVox has a sentence for', async () => {
    open(LIST, { [`GET ${LIST}`]: [row({ id: 'a', state: 'waiting', wished: '2027-01-05T15:00:00+00:00' }), row({ id: 'b', state: 'attention', code: null, text: 'Telnyx shows a state PhotonVox doesn’t know.' }), row({ id: 'f', state: 'attention', code: 'TN_BUILD_CONFLICT', text: 'TN build conflict' }),
      row({ id: 'c', state: 'done', count: 3, canceled: 1, day: '2026-12-15T15:00:00+00:00' }), row({ id: 'd', state: 'done', count: 4, canceled: 2 }), row({ id: 'e', state: 'canceled', count: 2, canceled: 2 })] })
    const rows = within(await screen.findByRole('table', { name: 'Open' })).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('Asked for Tuesday, January 5, at 10:00 AM (Eastern Time). Not confirmed yet.')
    expect(rows[0]).not.toHaveTextContent('with the old provider')
    expect(rows[1]).toHaveTextContent('Needs attentionTelnyx shows a state PhotonVox doesn’t know.')                               // not Telnyx's words
    expect(rows[2]).toHaveTextContent('already has one of these numbers. Ask Telnyx’s team. Telnyx says: “TN build conflict”')           // on the transfer's page their team is "below"
    const over = within(screen.getByRole('table', { name: 'Moved or canceled' })).getAllByRole('row').slice(1)
    expect(over[0]).toHaveTextContent('Moved1 stays with the old provider')
    expect(over[1]).toHaveTextContent('Moved2 stay with the old provider')
    expect(over[2]).not.toHaveTextContent('with the old provider')
  })

  it('none yet, one that can’t be read, and a way on', async () => {
    let answer: () => unknown = () => refusal(500, 'x', 'Broken.')
    open(LIST, { [`GET ${LIST}`]: () => answer() })
    expect(await screen.findByRole('alert')).toHaveTextContent('Broken.')
    answer = () => []
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No transfers yet.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('is read again while one is open, keeps what it shows when that fails, and finds one in a long list', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const many = Array.from({ length: 14 }, (_, i) => row({ id: `t${i}`, organization: `Customer ${i}`, first_number: `+17245550${100 + i}` }))
    let down = false
    const { calls } = open(LIST, { [`GET ${LIST}`]: () => (down ? refusal(503, 'x', 'Not now.') : many) })
    await screen.findByRole('table', { name: 'Open' })
    await act(async () => {})                          // the clock starts once the list is drawn
    down = true
    await act(async () => { vi.advanceTimersByTime(60_000) })
    expect(await screen.findByRole('alert')).toHaveTextContent('This list couldn’t be read again: Not now.')
    expect(calls.filter((c) => c.path === LIST)).toHaveLength(2)
    await user.type(screen.getByLabelText('Find a customer or a number'), '555-0107')
    expect(screen.getAllByRole('row')).toHaveLength(2)
    await user.clear(screen.getByLabelText('Find a customer or a number')); await user.type(screen.getByLabelText('Find a customer or a number'), 'nobody')
    expect(screen.getByText('Nothing matches “nobody”.')).toBeInTheDocument()
  })

  it('switched off there is no trace of it: no tab, no page, no question to the API', async () => {
    const plain = { ...STAFF, features: undefined }
    const hub = open('/platform/instances', {}, plain)
    expect(await screen.findByRole('link', { name: 'Number stock' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Transfers' })).toBeNull()
    hub.unmount()
    for (const route of [LIST, `${LIST}/new`]) {
      const { calls, unmount } = open(route, {}, plain)
      expect(await screen.findByRole('heading', { name: 'Not in your role' })).toBeInTheDocument()
      expect(calls.some((c) => c.path.includes('transfers'))).toBe(false)
      expect(document.body.textContent).not.toMatch(/transfer/i)
      unmount()
    }
  })

  it('is Photon’s staff’s: anybody else is sent home', async () => {
    const { calls } = open(LIST, { [`GET /tenants/t1/dashboard`]: refusal(500, 'x', 'x') }, { ...meWith(OWNER), features: SAMPLES.me_features })
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Platform' })).toBeNull())
    expect(calls.some((c) => c.path === LIST)).toBe(false)
  })
})

describe('Move numbers in', () => {
  const CHECK = `POST ${LIST}/check`
  const all = (body: unknown) => (body as { numbers: string[] }).numbers.map((number) => ({ number, portable: true, reason: '' }))
  const paste = async (text: string) => { const f = await screen.findByLabelText('Numbers'); fireEvent.change(f, { target: { value: text } }); return f }
  const start = () => screen.getByRole('button', { name: 'Start the transfer' })
  const customer = async (name: string) => { await screen.findByRole('option', { name }); await userEvent.selectOptions(screen.getByLabelText('Customer'), name) }

  it('checks what was pasted, says for each why it can’t be moved, and starts only what can', async () => {
    const { calls } = open(`${LIST}/new`, { [CHECK]: SAMPLES.check, [`POST ${LIST}`]: { ...transfer('draft'), id: ID }, [`GET ${LIST}/${ID}`]: { ...transfer('draft'), id: ID }, [`GET ${LIST}/${ID}/days`]: [] })
    expect(await screen.findByRole('heading', { level: 1, name: 'Move numbers in' })).toBeInTheDocument()
    expect(start()).toHaveAccessibleDescription('Choose the customer first.')
    await customer('Example Bakery')
    expect(start()).toHaveAccessibleDescription('Paste the numbers first.')
    await paste('(724) 555-0142\n724.555.0199, 1-800-555-0143\n(724) 555-0142\n555-0100')
    expect(screen.getByText('3 numbers read. One was there twice.')).toBeInTheDocument()
    expect(screen.getByText(/^Not read as a number/).parentElement).toHaveTextContent('555-0100')
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    const found = await screen.findByRole('heading', { name: '2 of 3 can’t be moved' })
    expect(found).toHaveFocus()
    const s = within(screen.getByRole('region', { name: '2 of 3 can’t be moved' }))
    expect(s.getByText('(724) 555-0199').closest('li')).toHaveTextContent('Telnyx: No coverage')
    expect(s.getByText('(800) 555-0143').closest('li')).toHaveTextContent('Toll-free numbers can\'t be moved in here yet')
    expect(start()).toHaveAccessibleDescription('Leave out the numbers that can’t be moved.')
    await userEvent.click(s.getByRole('button', { name: 'Leave these 2 out' }))
    expect(screen.getByLabelText('Numbers')).toHaveFocus()                                       // the button that was pressed is gone
    expect(screen.getByLabelText('Numbers')).toHaveValue('(724) 555-0142\n555-0100')           // what wasn't read isn't thrown away with them
    expect(start()).toHaveAccessibleDescription('Correct what couldn’t be read, or take it out.')
    await paste('(724) 555-0142')
    expect(screen.getByRole('heading', { name: 'It can be moved' })).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Note for Photon’s staff (optional)'), ' With the new phones ')
    const go = start()
    fireEvent.click(go); fireEvent.click(go)
    expect(await screen.findByRole('heading', { level: 1, name: '2 numbers for Example Bakery' })).toBeInTheDocument()
    expect(writes(calls)).toEqual([['POST', `${LIST}/check`, { numbers: ['+17245550142', '+17245550199', '+18005550143'] }], ['POST', LIST, { tenant_id: 'o1', numbers: ['+17245550142'], note: 'With the new phones' }]])
  })

  it('a number added after the check is checked before the start', async () => {
    const { calls } = open(`${LIST}/new`, { [CHECK]: all })
    await customer('Sample Dental')
    await paste('724-555-0142 724-555-0143')
    expect(start()).toHaveAccessibleDescription('Check the numbers first.')
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    expect(await screen.findByRole('heading', { name: 'All 2 can be moved' })).toBeInTheDocument()
    expect(start()).toBeEnabled()
    await paste('724-555-0142 724-555-0143 724-555-0144')
    expect(start()).toBeDisabled()
    expect(screen.getByText('One number isn’t checked yet.')).toBeInTheDocument()
    await paste('724-555-0142 724-555-0143 724-555-0144 724-555-0145')
    expect(screen.getByText('2 numbers aren’t checked yet.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    await waitFor(() => expect(start()).toBeEnabled())
    expect(screen.getByRole('button', { name: 'Check again' })).toBeInTheDocument()
    expect(writes(calls)).toHaveLength(2)
  })

  it('200 numbers are checked fifty at a time, and one transfer takes fifty', async () => {
    const many = Array.from({ length: 200 }, (_, i) => `724555${1000 + i}`)
    const { calls } = open(`${LIST}/new`, { [CHECK]: (b: unknown) => all(b).slice(0, 49) })        // one of each fifty without an answer
    await customer('Example Bakery')
    await paste([...many, ...Array.from({ length: 12 }, (_, i) => `555-${1000 + i}`)].join('\n'))
    expect(screen.getByText('And 2 more.')).toBeInTheDocument()
    await paste(many.join('\n'))
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    expect(await screen.findByRole('heading', { name: '4 of 200 can’t be moved' })).toBeInTheDocument()
    expect(writes(calls).map((w) => (w[2] as { numbers: string[] }).numbers.length)).toEqual([50, 50, 50, 50])
    expect(screen.getAllByText('Telnyx gave no answer for this one. Check again.')).toHaveLength(4)
    await userEvent.click(screen.getByRole('button', { name: 'Leave these 4 out' }))
    expect(start()).toBeDisabled()
    expect(start()).toHaveAccessibleDescription('One transfer holds 50 numbers. Start this one with 50 of them, and another for the rest.')
  })

  it('a refused start names the numbers and keeps everything; a lost answer sends the person to the list first', async () => {
    let n = 0
    open(`${LIST}/new`, { [CHECK]: all, [`POST ${LIST}`]: () => { if (n++ === 0) return refusal(409, 'not_portable', SAMPLES.refusals.not_portable.detail, SAMPLES.refusals.not_portable); throw new TypeError('network') } })
    await customer('Example Bakery')
    await paste('724-555-0142 724-555-0199')
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    await waitFor(() => expect(start()).toBeEnabled())
    await userEvent.click(start())
    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing was started: some of these numbers can\'t be moved in.')
    expect(screen.getByRole('heading', { name: '1 of 2 can’t be moved' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Look at the list' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Leave it out' }))
    await userEvent.click(start())
    expect(await screen.findByRole('alert')).toHaveTextContent('Can’t reach the server.')
    expect(screen.getByRole('link', { name: 'Look at the list' })).toHaveAttribute('href', LIST)
    expect(screen.getByLabelText('Numbers')).toHaveValue('(724) 555-0142')
    expect(screen.getByLabelText('Customer')).toHaveValue('o1')
  })

  it('a check that fails, a reason that is missing, and customers that can’t be read', async () => {
    let down = true
    open(`${LIST}/new`, { 'GET /platform/organizations': () => (down ? refusal(500, 'x', 'Broken.') : ORGS), [CHECK]: () => (down ? refusal(502, 'carrier_unreachable', 'Telnyx is not answering right now.') : [{ number: '+17245550142', portable: false, reason: null }]) })
    expect(await screen.findByText('The customers couldn’t be read: Broken.')).toBeInTheDocument()
    await paste('724-555-0142')
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    expect(await screen.findByText('Telnyx is not answering right now.')).toBeInTheDocument()
    down = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await customer('Example Bakery')
    await userEvent.click(screen.getByRole('button', { name: 'Check whether they can be moved' }))
    expect(await screen.findByText('Telnyx gives no reason.')).toBeInTheDocument()
  })
})
