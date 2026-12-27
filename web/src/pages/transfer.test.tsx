import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { Transfer, TransferState } from '../api/transfers'
import { DONT_CANCEL, STATE } from '../lib/transfers'
import { renderApp } from '../test/helpers'
import { ID, order, PATH, refusal, SAMPLES, STAFF, THEIR_STAFF, transfer } from '../test/transfers'
import { ADMIN_ONLY, bodyOf } from './Transfer'

type Routes = Record<string, unknown>
/** The page of one transfer. `t` is what the server has: a route may change it. */
function open(t: Transfer, routes: Routes = {}, me = STAFF) {
  const server = { t }
  const view = renderApp(<App />, { route: PATH, me, bare: true, routes: { [`GET ${PATH}`]: () => server.t, [`GET ${PATH}/days`]: SAMPLES.days, ...routes } })
  const sent = () => view.calls.filter((c) => c.method !== 'GET')
  const without = (body: unknown) => { if (!body || typeof body !== 'object') return body; const { based_on: _version, ...rest } = body as Record<string, unknown>; return rest }
  return { ...view, server, writes: () => sent().map((c) => [c.method, c.path.replace(PATH, ''), without(c.body)]), basedOn: () => sent().filter((c) => c.method === 'PATCH').map((c) => (c.body as { based_on?: string }).based_on), reads: () => view.calls.filter((c) => c.method === 'GET' && c.path === PATH).length }
}
const ready = () => screen.findByRole('heading', { name: '1. Numbers' })
const section = (name: string | RegExp) => within(screen.getByRole('region', { name }))
const saveIn = (name: string | RegExp) => section(name).getByRole('button', { name: 'Save' })
/** The sentence at the top. */
const stands = () => section('Where it stands').getAllByRole('status')[0]
const RECORD = '2. The old provider’s record'
const lostAnswer = () => { throw new TypeError('network') }
const offline = 'Can’t reach the server. Check your connection and try again.'

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('one transfer: where it stands', () => {
  it('draws the contract’s own sample: what was refused is listed with the way to it, and said beside the field and the paper', async () => {
    open(SAMPLES.attention, {}, THEIR_STAFF)
    await ready()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('2 numbers for Example Bakery')
    const top = section('Where it stands')
    expect(stands()).toHaveTextContent('Something was refused. Correct it below.')
    expect(top.getByText(DONT_CANCEL)).toBeInTheDocument()
    expect(top.getByText('If nothing is corrected by January 10, Telnyx ends the transfer.')).toBeInTheDocument()
    expect(top.getByText('Day confirmed').closest('li')).toHaveTextContent('Day confirmed (412) 555-0143 moves on Tuesday, January 5, at 10:00 AM (Eastern Time)')
    expect(top.getByText(/^For the rest, you asked for Tuesday, January 5/)).toHaveTextContent('That is a wish until the old provider confirms a day.')
    expect(section('4. The day').getByText('Confirmed').closest('p')).toHaveTextContent('Confirmed Tuesday, January 5, at 10:00 AM (Eastern Time), for (412) 555-0143')
    // only the part it is about
    expect(top.getAllByText(/^For \(724\) 555-0142\.$/)).toHaveLength(2)
    const name = screen.getByLabelText('Name on the account')
    expect(name).toHaveAccessibleDescription(/Refused\. The old provider has another name for this account\. Write it exactly as on their bill\. Telnyx says: “The person or company name does not match/)
    expect(name).toBeInvalid()
    await userEvent.click(top.getByRole('button', { name: 'Go to the name on the account' }))
    expect(name).toHaveFocus()
    await userEvent.click(top.getByRole('button', { name: 'Go to the bill' }))
    expect(screen.getByRole('heading', { name: 'Latest bill' })).toHaveFocus()
    expect(within(screen.getByRole('group', { name: 'Latest bill' })).getByText(/The invoice is missing or was not accepted/)).toBeInTheDocument()
    // two parts, each with its day and its number
    expect(section('1. Numbers').getByText(/Telnyx made 2 parts/)).toBeInTheDocument()
    expect(section('1. Numbers').getByText('Part 2').closest('li')).toHaveTextContent('Part 2 Day confirmed Tuesday, January 5, at 10:00 AM (Eastern Time)(412) 555-0143')
    expect(section('Messages with Telnyx').getByText(/give these keys, one for each part: sr_1a2b3c, sr_1a2b3d/)).toBeInTheDocument()
    expect(section('Ready for the day?').getByRole('link', { name: 'Go to their numbers' })).toHaveAttribute('href', '/org/example-bakery/numbers')
  })

  it('a draft says what is missing, with the way to each', async () => {
    const draft = { ...SAMPLES.draft, id: ID, missing: [...SAMPLES.draft.missing, { what: 'orders', text: 'Telnyx hasn’t confirmed yet that it has this transfer.' }] }
    open(draft)
    await ready()
    const top = section('Where it stands')
    expect(top.getByRole('heading', { name: 'Still missing' })).toBeInTheDocument()
    expect(top.getByText('A transfer that isn’t sent by January 26 is deleted.')).toBeInTheDocument()
    expect(top.getAllByRole('button').map((b) => b.textContent)).toEqual(['Go to the name on the account', 'Go to the bill', 'Ask Telnyx now'])      // nowhere to go for the third
    expect(top.getByText('Telnyx has this draft.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toHaveAccessibleDescription('Fill in the name on the old provider\'s account.')
    const check = section('Ready for the day?')
    expect(check.getAllByText('Not yet')).toHaveLength(4)
    expect(check.queryByRole('link')).toBeNull()                         // somebody without access to the organization isn't sent to a closed door
    await userEvent.click(check.getByRole('button', { name: 'Go to the papers' }))
    expect(screen.getByRole('heading', { name: 'Letter to the old provider' })).toHaveFocus()
  })

  it('each state in a sentence, the warning until the end, and no word of the trade in any of them', async () => {
    const all: [TransferState, string][] = [['waiting', 'Waiting for the old provider.'], ['confirmed', 'The numbers move on Tuesday, January 5, at 10:00 AM (Eastern Time).'], ['moving', 'The numbers are moving now.'],
      ['done', 'The numbers moved on Tuesday, January 5.'], ['canceling', 'Being canceled. It counts once the old provider has agreed.'], ['canceled', 'Canceled. The numbers stay with the old provider.']]
    vi.useFakeTimers({ now: new Date('2026-12-28T12:00:00Z'), toFake: ['Date'] })
    for (const [state, sentence] of all) {
      const day = ['confirmed', 'moving', 'done'].includes(state) ? { confirmed: '2027-01-05T15:00:00+00:00', cancel_until: '2027-01-03T15:00:00+00:00', change_until: '2027-01-02T15:00:00+00:00' } : {}
      const { unmount } = open(transfer(state, { day }))
      await ready()
      expect(stands()).toHaveTextContent(sentence)
      expect(section('Where it stands').getByText(STATE[state].label)).toBeInTheDocument()
      expect(!!screen.queryByText(DONT_CANCEL)).toBe(state !== 'done' && state !== 'canceled')
      expect(!!screen.queryByText(/That is a wish/)).toBe(state === 'waiting')
      expect(document.body.textContent).not.toMatch(/\bport(s|ed|ing|ability)?\b|\bFOC\b|\bLOA\b|\bCSR\b|\bBTN\b|RespOrg/i)
      unmount()
    }
  })

  it('one part moved and the other was canceled: neither the sentence nor the warning passes over the number that stays behind', async () => {
    const parts = { orders: [order('done', { count: 1, confirmed: '2027-01-05T15:00:00+00:00' }), order('canceled', { id: 'o2', count: 1 })],
      numbers: [{ number: '+17245550142', state: 'done' as const, order_id: 'o1' }, { number: '+14125550143', state: 'canceled' as const, order_id: 'o2' }] }
    open(transfer('done', { ...parts, day: { confirmed: '2027-01-05T15:00:00+00:00' } }))
    await ready()
    expect(stands()).toHaveTextContent('1 number moved. One was canceled and stays with the old provider.')
    expect(section('Where it stands').getByText('Canceled').closest('li')).toHaveTextContent('Canceled (412) 555-0143 It is lost if the customer cancels the old service.')
  })

  it('the numbers by state once they differ, folded when there are many', async () => {
    const many = Array.from({ length: 200 }, (_, i) => ({ number: `+1724555${1000 + i}`, state: (i < 3 ? 'done' : 'moving') as TransferState, order_id: 'o1' }))
    open(transfer('moving', { numbers: many }))
    await ready()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('200 numbers for Example Bakery')
    const s = section('1. Numbers')
    expect(s.getByText('197 numbers: (724) 555-1003 and 196 more')).toBeInTheDocument()
    expect(s.getByText('Moved')).toBeInTheDocument()
    expect(s.getAllByRole('listitem').length).toBeGreaterThanOrEqual(3)
  })

  it('a reason nobody wrote a plain sentence for is Telnyx’s alone', async () => {
    open(transfer('attention', { orders: [order('attention', { problems: [{ code: 'SOMETHING_NEW', text: 'The LSR was not processed.', fix: null, paper: null }] })] }))
    await ready()
    expect(section('Where it stands').getByRole('heading', { name: 'To correct' }).nextSibling).toHaveTextContent(/^Telnyx says: “The LSR was not processed\.”$/)
  })

  it('a status nobody knows is shown as Telnyx’s word, and an error of theirs in its sentence', async () => {
    open(transfer('attention', { orders: [order('attention', { telnyx_status: 'on-hold' })], error: 'Telnyx may not have canceled all of it: look again in a few minutes.', can: { submit: false } }))
    await ready()
    expect(screen.getByText(/Telnyx says: “on-hold”/)).toBeInTheDocument()
    expect(screen.getByRole('alert').textContent).toBe('Telnyx may not have canceled all of it: look again in a few minutes.')                // the API's sentence alone: it isn't always about a change
    expect(screen.getByRole('button', { name: 'Send it again' })).toHaveAccessibleDescription('It can’t be sent now.')
  })

  it('once moved it says what is left to do by hand; the deleted account number and PIN aren’t called “not set”', async () => {
    open(transfer('done', { holder: { ...SAMPLES.attention.holder, account_number: { set: false }, pin: { set: false } }, papers: { letter: SAMPLES.attention.papers.letter, bill: null }, checklist: SAMPLES.attention.checklist.map((c) => ({ ...c, ok: true })) }))
    await ready()
    expect(screen.getByText(/A number that has moved can be shown on calls now/)).toHaveTextContent('For 911, first register the number under Number stock, then choose it as the site’s 911 number. Then publish. Nothing does that by itself.')
    expect(section(RECORD).queryByText('PIN')).toBeNull()
    expect(section(RECORD).getByText('Example Bakery LLC')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Cancel|Save|Upload|Ask Telnyx|Send/ })).toBeNull()
    expect(section('Note').getByText('Moves with the new phones')).toBeInTheDocument()
    for (const name of ['4. The day', '5. Sent', 'Ready for the day?', 'Calls don’t ring yet']) expect(screen.queryByRole('region', { name })).toBeNull()                 // that is all behind them
    expect(within(screen.getByRole('group', { name: 'Latest bill' })).getByText('None.')).toBeInTheDocument()
  })

  it('moved, and nobody put them into the phone system: that is said first, with the way there', async () => {
    open(transfer('done', { checklist: SAMPLES.attention.checklist.map((c) => ({ ...c, ok: c.key !== 'rings' && c.key !== 'letter' })) }), {}, THEIR_STAFF)
    await ready()
    const calls = section('Calls don’t ring yet')
    expect(calls.getAllByRole('listitem')).toHaveLength(1)                                           // the letter is behind them
    expect(calls.getByRole('listitem')).toHaveTextContent('calls to it would reach nobody.')
    expect(calls.getByRole('link', { name: 'Go to their numbers' })).toHaveAttribute('href', '/org/example-bakery/numbers')
  })

  it('a draft Telnyx never confirmed: nothing is said of a day it can’t have yet', async () => {
    open(transfer('draft', { orders: [], checked_at: null, day: { wished: null }, can: { edit_day: false } }))
    await ready()
    expect(screen.getByText('Nothing heard from Telnyx yet.')).toBeInTheDocument()
    expect(section('4. The day').getByText('Telnyx offers its days once it has this transfer.')).toBeInTheDocument()
    expect(section('4. The day').queryByText(/No day was asked for|can’t be changed/)).toBeNull()
  })

  it('switched off: no such page; a wrong address says so; a failure can be tried again', async () => {
    const off = open(transfer('draft'), {}, { ...STAFF, features: undefined })
    expect(await screen.findByRole('heading', { name: 'Not in your role' })).toBeInTheDocument()
    expect(off.calls.some((c) => c.path.includes('transfers'))).toBe(false)
    off.unmount()
    const gone = open(transfer('draft'), { [`GET ${PATH}`]: () => refusal(404, 'no_transfer', 'There is no such transfer.') })
    expect(await screen.findByRole('heading', { name: 'No such transfer' })).toBeInTheDocument()
    gone.unmount()
    let down = true
    open(transfer('draft'), { [`GET ${PATH}`]: () => (down ? lostAnswer() : transfer('draft')) })
    expect(await screen.findByRole('alert')).toHaveTextContent(offline)
    down = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await ready()
  })

  it('asks Telnyx now, and says when they don’t answer', async () => {
    const { writes, server } = open(transfer('waiting'), { [`POST ${PATH}/refresh`]: () => (server.t = transfer('confirmed', { day: { confirmed: '2099-01-05T15:00:00+00:00' } })) })
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Ask Telnyx now' }))
    expect(await screen.findByText(/^The numbers move on Monday, January 5, 2099/)).toBeInTheDocument()
    expect(writes()).toEqual([['POST', '/refresh', undefined]])
  })
})

describe('one transfer: the record', () => {
  it('saves only what was typed, as it is stored, with the address whole; what was sent is not “unsaved” any more', async () => {
    const t = transfer('draft')
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: () => (server.t = { ...t, holder: { ...t.holder, name: 'Example Bakery, Inc.', billing_number: '+17245550143', address: { ...t.holder.address, street: '1 Example Street' } } }) })
    await ready()
    expect(saveIn(RECORD)).toBeDisabled()
    const name = screen.getByLabelText('Name on the account')
    await userEvent.clear(name); await userEvent.type(name, 'Example Bakery, Inc. ')
    const billing = screen.getByLabelText('Main billing number')
    expect(billing).toHaveValue('(724) 555-0142')
    await userEvent.clear(billing); await userEvent.type(billing, '724.555.0143')
    const street = screen.getByLabelText('Street')
    await userEvent.clear(street); await userEvent.type(street, '1 Example Street')
    expect(section(RECORD).getByText('Not saved yet.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toBeDisabled()                 // it would go out without them
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toHaveAccessibleDescription('Save your changes first, or undo them.')
    expect(screen.getByRole('button', { name: 'Download the letter to sign' })).toBeDisabled()
    await userEvent.type(street, '{Enter}')
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { holder: { name: 'Example Bakery, Inc.', billing_number: '+17245550143', address: { street: '1 Example Street', unit: '', city: 'Washington', state: 'PA', zip: '15301' } } }]])
    expect(saveIn(RECORD)).toBeDisabled()
    expect(billing).toHaveValue('(724) 555-0143')
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toBeEnabled()
    await userEvent.type(street, ' 2')
    expect(section(RECORD).getByText('Not saved yet.')).toBeInTheDocument()
    expect(section(RECORD).queryByText('Saved.')).toBeNull()                                               // that was about what was there before
  })

  it('a failed save loses nothing, and a reading in between fills in only the fields nobody touched', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const t = transfer('draft')
    let refuse = true
    const { server, reads } = open(t, { [`PATCH ${PATH}`]: () => (refuse ? refusal(502, 'carrier_unreachable', 'Telnyx is not answering right now.') : (server.t = { ...server.t, holder: { ...server.t.holder, name: 'Mine' } })) })
    await ready()
    const name = screen.getByLabelText('Name on the account')
    await user.clear(name); await user.type(name, 'Mine')
    await user.click(saveIn(RECORD))
    expect(await screen.findByRole('alert')).toHaveTextContent('Telnyx is not answering right now.')
    expect(name).toHaveValue('Mine')
    server.t = { ...t, holder: { ...t.holder, signer: 'Somebody Else' } }                        // another person's change, in another field
    const before = reads()
    await act(async () => { vi.advanceTimersByTime(60_000) })
    await waitFor(() => expect(reads()).toBe(before + 1))
    await waitFor(() => expect(screen.getByLabelText('Who may sign')).toHaveValue('Somebody Else'))
    expect(name).toHaveValue('Mine')
    expect(screen.queryByText(/Somebody else changed this/)).toBeNull()
    refuse = false
    await user.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(server.t.holder.signer).toBe('Somebody Else')
  })

  it('what was typed is still there after a look at another page, and is never stored', async () => {
    open(transfer('draft'), { 'GET /platform/transfers': [{ ...SAMPLES.list[0], id: ID, organization: 'Example Bakery' }] })
    await ready()
    await userEvent.type(screen.getByLabelText('PIN'), '86421')
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.click(screen.getByRole('link', { name: 'All transfers' }))
    const back = await screen.findByRole('link', { name: 'Example Bakery' })
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).not.toMatch(/86421|Pat Example/)
    await userEvent.click(back)
    await ready()
    expect(screen.getByLabelText('Who may sign')).toHaveValue('Pat Example Jr')
    expect(screen.getByLabelText('PIN')).toHaveValue('86421')
    expect(section(RECORD).getByText('Not saved yet.')).toBeInTheDocument()
    await userEvent.click(section(RECORD).getByRole('button', { name: 'Undo' }))
    await userEvent.click(screen.getByRole('link', { name: 'All transfers' }))
    await userEvent.click(await screen.findByRole('link', { name: 'Example Bakery' }))
    await ready()
    expect(screen.getByLabelText('Who may sign')).toHaveValue('Pat Example')
  })

  it('two people at the same field: the later save stops, shows the other’s words, and asks which to keep', async () => {
    const t = transfer('draft')
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: (body: unknown) => (server.t = { ...server.t, holder: { ...server.t.holder, name: (body as { holder: { name: string } }).holder.name } }) })
    await ready()
    const name = screen.getByLabelText('Name on the account')
    await userEvent.type(name, ' of Washington')
    server.t = { ...t, holder: { ...t.holder, name: 'Example Bakery Incorporated' } }
    await userEvent.click(saveIn(RECORD))
    expect(await screen.findByText('Not saved: somebody else changed the same thing meanwhile. Choose which one to keep, then save again.')).toBeInTheDocument()
    expect(writes()).toEqual([])
    expect(screen.getByText(/^Somebody else changed this while you were typing\./)).toHaveTextContent('It is now: Example Bakery Incorporated.')
    await waitFor(() => expect(name).toHaveFocus())
    expect(name).toHaveValue('Example Bakery LLC of Washington')
    await userEvent.click(screen.getByRole('button', { name: 'Name on the account: keep mine' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { holder: { name: 'Example Bakery LLC of Washington' } }]])
    // and the other way
    await userEvent.type(name, ' County')
    server.t = { ...server.t, holder: { ...server.t.holder, name: 'Theirs' } }
    await userEvent.click(saveIn(RECORD))
    await userEvent.click(await screen.findByRole('button', { name: 'Name on the account: take theirs' }))
    expect(name).toHaveValue('Theirs')
    expect(saveIn(RECORD)).toBeDisabled()
  })

  it('somebody made the same correction meanwhile: nothing is sent, nothing is asked', async () => {
    const t = transfer('draft')
    const { writes, server } = open(t)
    await ready()
    await userEvent.type(screen.getByLabelText('Name on the account'), '.')
    server.t = { ...t, holder: { ...t.holder, name: 'Example Bakery LLC.' } }
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([])
  })

  it('the transfer was sent while somebody typed: what they typed is still there to read', async () => {
    const t = transfer('draft')
    const { server } = open(t, { [`POST ${PATH}/refresh`]: () => (server.t = transfer('waiting')) })
    await ready()
    await userEvent.type(screen.getByLabelText('Name on the account'), ' West')
    await userEvent.type(screen.getByLabelText('PIN'), '86420')
    await userEvent.click(screen.getByRole('radio', { name: 'The old provider ends them' }))
    await userEvent.click(screen.getByRole('button', { name: 'Ask Telnyx now' }))
    const kept = await screen.findByText(/can’t be changed any more, so what you typed isn’t saved/)
    expect(kept.parentElement).toHaveTextContent('Name on the account: Example Bakery LLC West')
    expect(kept.parentElement).toHaveTextContent('The numbers that stay: The old provider ends them')
    expect(document.body.textContent).not.toContain('86420')
    await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.queryByText(/can’t be changed any more/)).toBeNull()
  })

  it('account number and PIN: covered, not kept or filled in by the browser, never read back; what is stored is only described', async () => {
    const store = vi.spyOn(Storage.prototype, 'setItem')
    const t = transfer('draft')
    let refuse = true
    const { writes, calls, server } = open(t, { [`PATCH ${PATH}`]: () => (refuse ? refusal(422, 'bad', 'The account number 99887766 is wrong, and so is 4321.') : (server.t = { ...t, holder: { ...t.holder, account_number: { set: true, ends_in: '7766' } } })) })
    await ready()
    const account = screen.getByLabelText('Account number')
    const pin = screen.getByLabelText('PIN')
    for (const f of [account, pin]) {
      expect(f).toHaveValue('')
      expect(f).toHaveAttribute('autocomplete', 'off')
      expect(f).toHaveAttribute('spellcheck', 'false')
      expect(f).not.toHaveAttribute('name')
      expect(f).toHaveClass('pv-tr-covered')
    }
    expect(account).toHaveAccessibleDescription(/^Set, ends in 1234\. Type here only to replace it\./)
    expect(pin).toHaveAccessibleDescription(/^Set\. Type here only to replace it\./)
    await userEvent.type(account, '99887766'); await userEvent.type(pin, '4321')
    await userEvent.click(screen.getByRole('button', { name: 'Show the account number' }))
    expect(account).not.toHaveClass('pv-tr-covered')
    expect(pin).toHaveClass('pv-tr-covered')
    await userEvent.click(saveIn(RECORD))
    expect(await screen.findByRole('alert')).toHaveTextContent('The account number … is wrong, and so is ….')
    expect(account).toHaveValue('99887766')                             // kept for another try, in the field alone
    refuse = false
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()[1]).toEqual(['PATCH', '', { holder: { account_number: '99887766', pin: '4321' } }])
    expect([account, pin].map((f) => (f as HTMLInputElement).value)).toEqual(['', ''])
    expect(account).toHaveAccessibleDescription(/^Set, ends in 7766\./)
    expect(calls.map((c) => c.path).join()).not.toMatch(/99887766|4321/)
    expect(JSON.stringify(store.mock.calls)).not.toMatch(/99887766|4321/)
  })

  it('a PIN is taken out with a save, and typing nothing isn’t taking it out', async () => {
    const t = transfer('draft')
    const { writes } = open(t, { [`PATCH ${PATH}`]: { ...t, holder: { ...t.holder, pin: { set: false } } } })
    await ready()
    const pin = screen.getByLabelText('PIN')
    await userEvent.type(pin, '4'); await userEvent.clear(pin)
    expect(saveIn(RECORD)).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Take the PIN out' }))
    expect(pin).toHaveAccessibleDescription(/^Is taken out when you save\./)
    await userEvent.click(screen.getByRole('button', { name: 'Keep the PIN' }))
    expect(saveIn(RECORD)).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Take the PIN out' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { holder: { pin: '' } }]])
    expect(pin).toHaveAccessibleDescription(/^Not set\./)
  })

  it('what is written wrong is said beside it, before anything is sent', async () => {
    const { writes } = open(transfer('draft'))
    await ready()
    const zip = screen.getByLabelText('ZIP code')
    await userEvent.clear(zip); await userEvent.type(zip, '153')
    await userEvent.clear(screen.getByLabelText('Main billing number')); await userEvent.type(screen.getByLabelText('Main billing number'), '555-0142')
    await userEvent.type(screen.getByLabelText('City'), ' <b>')
    await userEvent.click(saveIn(RECORD))
    expect(zip).toHaveAccessibleDescription('Five digits.')
    expect(screen.getByLabelText('Main billing number')).toHaveAccessibleDescription(/Write all ten digits/)
    expect(screen.getByLabelText('City')).toHaveAccessibleDescription('Leave out < and >.')
    expect(screen.getByLabelText('City')).toHaveFocus()
    expect(writes()).toEqual([])
    await userEvent.click(section(RECORD).getByRole('button', { name: 'Undo' }))
    expect(zip).toHaveValue('15301')
    expect(saveIn(RECORD)).toBeDisabled()
  })

  it('which numbers move: the rest stay unless somebody says otherwise, and a new main billing number is one that stays', async () => {
    const t = transfer('draft', { scope: { type: null, rest: null, new_billing_number: '' }, record: { ...SAMPLES.draft.record } })
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: (body: unknown) => (server.t = { ...t, scope: (body as { scope: Transfer['scope'] }).scope }) })
    await ready()
    await userEvent.click(screen.getByRole('radio', { name: /^Only the 2 numbers above/ }))
    expect(screen.getByRole('radio', { name: 'They stay with the old provider' })).toBeChecked()
    const next = screen.getByLabelText('New main billing number')
    await userEvent.type(next, '724 555 0143')
    await userEvent.click(saveIn(RECORD))
    expect(next).toHaveAccessibleDescription(/This number moves too\. Choose one that stays\./)
    await userEvent.clear(next); await userEvent.type(next, '555')
    expect(next).toHaveAccessibleDescription(/Write all ten digits/)
    await userEvent.clear(next); await userEvent.type(next, '724 555 0150')
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'The old provider ends them' }))
    expect(screen.getByText(/loses those numbers for good/)).toBeInTheDocument()
    expect(screen.queryByLabelText('New main billing number')).toBeNull()
    await userEvent.click(saveIn(RECORD))
    await waitFor(() => expect(writes()).toHaveLength(2))
    await waitFor(() => expect(saveIn(RECORD)).toBeDisabled())
    await userEvent.click(screen.getByRole('radio', { name: 'All of them' }))
    await userEvent.click(saveIn(RECORD))
    await waitFor(() => expect(writes()).toHaveLength(3))
    expect(writes().map((w) => (w[2] as { scope: unknown }).scope)).toEqual([{ type: 'partial', rest: 'keep', new_billing_number: '+17245550150' }, { type: 'partial', rest: 'disconnect', new_billing_number: '' }, { type: 'full', rest: null, new_billing_number: '' }])
  })

  it('somebody else chose otherwise meanwhile: both choices are told in words', async () => {
    const t = transfer('draft')
    const { server } = open(t)
    await ready()
    await userEvent.click(screen.getByRole('radio', { name: 'The old provider ends them' }))
    server.t = { ...t, scope: { type: 'partial', rest: null, new_billing_number: '' } }
    await userEvent.click(saveIn(RECORD))
    expect(await screen.findByRole('button', { name: 'The numbers that stay: take theirs' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'All of them' }))
    server.t = { ...t, scope: { type: null, rest: null, new_billing_number: '' } }
    await userEvent.click(saveIn(RECORD))
    expect(await screen.findByRole('button', { name: 'Which numbers move: keep mine' })).toBeInTheDocument()
  })

  it('saved here and not taken by Telnyx is said as both', async () => {
    const t = transfer('draft')
    open(t, { [`PATCH ${PATH}`]: { ...t, holder: { ...t.holder, signer: 'Pat Example Jr' }, error: 'Saved here, but not at Telnyx yet: Telnyx is not answering right now.' } })
    await ready()
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.click(saveIn(RECORD))
    expect((await section(RECORD).findByRole('alert')).textContent).toBe('Saved here, but not at Telnyx yet: Telnyx is not answering right now.')
    expect(saveIn(RECORD)).toBeDisabled()
  })

  it('an error that stands isn’t blamed on what was just saved, uploaded or noted', async () => {
    const t = transfer('draft', { error: 'Telnyx didn’t take 1 of 2 orders.' })
    open(t, { [`PATCH ${PATH}`]: (sent: { note?: string }) => ({ ...t, ...(sent.note ? { note: sent.note } : { holder: { ...t.holder, signer: 'Pat Example Jr' } }) }) })
    await ready()
    await userEvent.type(screen.getByLabelText('For Photon’s staff only'), '!')
    await userEvent.click(saveIn('Note'))
    expect(await section('Note').findByText('Saved.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.click(saveIn(RECORD))
    expect((await section(RECORD).findByRole('alert')).textContent).toBe('Saved here. Telnyx didn’t take 1 of 2 orders.')
  })

  it('closing the tab asks first while something isn’t saved, and a file dropped beside its place opens nothing', async () => {
    open(transfer('draft'))
    await ready()
    const leaves = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return !e.defaultPrevented }
    expect(leaves()).toBe(true)
    await userEvent.type(screen.getByLabelText('Name on the account'), 'x')
    expect(leaves()).toBe(false)
    const drop = new Event('drop', { bubbles: true, cancelable: true })
    document.body.dispatchEvent(drop)
    expect(drop.defaultPrevented).toBe(true)
  })

  it('what a save sends when only a part of the scope was typed: the rest as it is stored now', () => {
    const fresh = { 'scope.type': 'partial', 'scope.rest': 'keep', 'scope.new_billing_number': '+17245550150', day: 'x', note: 'n' } as never
    expect(bodyOf({ 'scope.new_billing_number': '724 555 0151' }, fresh)).toEqual({ scope: { type: 'partial', rest: 'keep', new_billing_number: '+17245550151' } })
    expect(bodyOf({ day: '', note: ' new ' }, fresh)).toEqual({ day: null, note: 'new' })
    expect(bodyOf({ 'scope.type': '' }, fresh)).toEqual({ scope: { type: null, rest: null, new_billing_number: '' } })
  })
})

describe('one transfer: each save is based on what the page read', () => {
  const CHANGED = 'Nothing was saved: somebody else changed this transfer meanwhile. Look at it again, then make your change once more.'
  const PIN = 'They may have changed the PIN too: what is stored can’t be shown.'
  /** A server that keeps versions, as the API does. `first` runs before a save is looked at: somebody else is quicker. */
  function keeps(t: Transfer, over: Record<string, unknown> = {}) {
    const other = (o: Partial<Transfer>) => { page.server.t = { ...page.server.t, ...o, version: `${page.server.t.version}+` } }
    const asked: { first?: () => void; lost?: boolean; error?: string } = {}
    const page = open(t, { [`PATCH ${PATH}`]: (body: unknown) => {
      const { first, lost } = asked
      asked.first = asked.lost = undefined
      first?.()
      const { based_on, holder, note } = body as { based_on: string; note?: string; holder?: Partial<Record<string, string>> }
      if (based_on !== page.server.t.version) return refusal(409, 'changed_meanwhile', CHANGED)
      const { pin, account_number: _a, ...rest } = holder ?? {}
      other({ note: note ?? page.server.t.note, error: asked.error ?? '', holder: { ...page.server.t.holder, ...(rest as object), ...(pin ? { pin: { set: true } } : {}) } })
      return lost ? lostAnswer() : page.server.t
    }, ...over })
    return { ...page, other, asked }
  }
  const holder = (o: Partial<Transfer['holder']>) => ({ holder: { ...SAMPLES.attention.holder, ...o } })

  it('somebody saved in that very moment, elsewhere: read again and saved on top of it, without a question', async () => {
    const { asked, other, writes, basedOn, server } = keeps(transfer('draft'))
    await ready()
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    asked.first = () => other(holder({ name: 'Theirs' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toHaveLength(2)
    expect(basedOn()).toEqual([SAMPLES.attention.version, `${SAMPLES.attention.version}+`])
    expect([server.t.holder.name, server.t.holder.signer]).toEqual(['Theirs', 'Pat Example Jr'])
  })

  it('in the same field: the question, with everything still typed', async () => {
    const { asked, other, writes, server } = keeps(transfer('draft'))
    await ready()
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.type(screen.getByLabelText('Street'), ' East')
    asked.first = () => other(holder({ signer: 'Sam Other' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText(/^Not saved: somebody else changed the same thing/)).toBeInTheDocument()
    expect(writes()).toHaveLength(1)
    expect(screen.getByText(/^Somebody else changed this while/)).toHaveTextContent('It is now: Sam Other.')
    expect(screen.getByLabelText('Street')).toHaveValue('1 Example St East')
    await userEvent.click(screen.getByRole('button', { name: 'Who may sign: keep mine' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(server.t.holder.signer).toBe('Pat Example Jr')
  })

  it('two different PINs: both are only “set”, so the second person is asked', async () => {
    const { other, writes } = keeps(transfer('draft'))
    await ready()
    await userEvent.type(screen.getByLabelText('PIN'), '2222')
    other({})                                                                 // the other one's PIN: nothing to see but the version
    await userEvent.click(saveIn(RECORD))
    expect(await screen.findByText(new RegExp(PIN))).toBeInTheDocument()
    expect(writes()).toEqual([])
    expect(screen.getByLabelText('PIN')).toHaveValue('2222')
    await userEvent.click(screen.getByRole('button', { name: 'PIN: keep mine' }))
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { holder: { pin: '2222' } }]])
    await userEvent.type(screen.getByLabelText('PIN'), '3333')
    other({})
    await userEvent.click(saveIn(RECORD))
    await userEvent.click(await screen.findByRole('button', { name: 'PIN: take theirs' }))
    expect(screen.getByLabelText('PIN')).toHaveValue('')
  })

  it('one’s own save of something else is no other person’s', async () => {
    const { writes } = keeps(transfer('draft'))
    await ready()
    await userEvent.type(screen.getByLabelText('PIN'), '2222')
    await userEvent.type(screen.getByLabelText('For Photon’s staff only'), '!')
    await userEvent.click(saveIn('Note'))
    expect(await section('Note').findByText('Saved.')).toBeInTheDocument()
    expect(screen.queryByText(new RegExp(PIN))).toBeNull()
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toHaveLength(2)
  })

  it('only the answer was lost: saved is said; a PIN, which can’t be seen, is saved with the next press and without a question', async () => {
    const { asked, writes } = keeps(transfer('draft'))
    await ready()
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    asked.lost = true
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('PIN'), '2222')
    asked.lost = true
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByRole('alert')).toHaveTextContent(offline)
    expect(screen.queryByText(new RegExp(PIN))).toBeNull()
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toHaveLength(3)
  })

  it('“Use the whole record” is based on it too: refused, the page shows what is there now', async () => {
    const t = transfer('draft', { record: { ...SAMPLES.attention.record, holder: { ...SAMPLES.attention.record.holder, name: 'EXAMPLE BAKERY INC' } } })
    const { other, basedOn } = keeps(t)
    await ready()
    other(holder({ signer: 'Sam Other' }))
    await userEvent.click(screen.getByRole('button', { name: 'Use the whole record' }))
    expect(await section(RECORD).findByText(CHANGED)).toBeInTheDocument()
    expect(screen.getByLabelText('Who may sign')).toHaveValue('Sam Other')
    expect(basedOn()).toEqual([SAMPLES.attention.version])
  })

  it('saved here and not at Telnyx: it can be told again, at the top and under the save', async () => {
    const untold = 'Saved here, but not at Telnyx yet: Telnyx is not answering right now. It is told with the next save, and before the letter is made or anything is sent.'
    const { asked, writes, basedOn, server } = keeps(transfer('draft'))
    await ready()
    expect(screen.queryByRole('button', { name: 'Tell Telnyx again' })).toBeNull()
    asked.error = untold
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText(untold)).toBeInTheDocument()
    await userEvent.click(section(RECORD).getByRole('button', { name: 'Tell Telnyx again' }))
    await waitFor(() => expect(writes()).toHaveLength(2))
    expect(await section(RECORD).findByText(untold)).toBeInTheDocument()                                    // still not
    asked.error = undefined
    await userEvent.click(section('Where it stands').getByRole('button', { name: 'Tell Telnyx again' }))
    expect(await section('Where it stands').findByText('Telnyx has it now.')).toBeInTheDocument()
    expect(writes().slice(1)).toEqual([['PATCH', '', {}], ['PATCH', '', {}]])
    expect(basedOn()[2]).toBe(`${SAMPLES.attention.version}++`)
    expect(server.t.error).toBe('')
    expect(screen.queryByRole('button', { name: 'Tell Telnyx again' })).toBeNull()
  })

  it('a paper for a transfer that was sent meanwhile: refused, and the page shows that it was sent', async () => {
    const page = open(transfer('draft', { papers: { letter: null, bill: null } }), { [`PUT ${PATH}/papers/bill`]: () => { page.server.t = transfer('waiting'); return refusal(409, 'not_now', 'This transfer has been sent. Its papers can be changed only when Telnyx asks for it.') } })
    await ready()
    await userEvent.upload(screen.getByLabelText('Latest bill: the file'), new File(['%PDF-1.7'], 'bill.pdf', { type: 'application/pdf' }))
    await userEvent.click(screen.getByRole('button', { name: 'Upload: Latest bill' }))
    expect(await within(screen.getByRole('group', { name: 'Latest bill' })).findByRole('alert')).toHaveTextContent('This transfer has been sent.')
    expect(stands()).toHaveTextContent('Waiting for the old provider.')
    expect(screen.queryByLabelText('Latest bill: the file')).toBeNull()
  })
})

describe('one transfer: the old provider’s own record', () => {
  const ASK = 'Get the record from the old provider'
  it('is asked for only with the customer’s yes, then waited for', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const t = transfer('draft', { record: { ...SAMPLES.draft.record } })
    const { writes, server, reads } = open(t, { [`POST ${PATH}/record`]: () => (server.t = { ...t, record: { ...t.record, state: 'asked', asked_at: new Date().toISOString() } }) })
    await ready()
    expect(screen.getByRole('heading', { name: ASK })).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Get the record' })
    expect(button).toBeDisabled()
    await user.click(screen.getByRole('checkbox', { name: 'The customer agreed that Photon may ask for it.' }))
    await user.type(screen.getByLabelText('Who may sign'), 'x')
    expect(button).toBeDisabled()
    expect(button).toHaveAccessibleDescription('Save your changes first.')
    await user.click(section(RECORD).getByRole('button', { name: 'Undo' }))
    await user.click(button)
    expect(await screen.findByText(/^Asked just now\. The answer appears here by itself/)).toBeInTheDocument()
    expect(writes()).toEqual([['POST', '/record', { customer_agreed: true }]])
    server.t = { ...t, record: SAMPLES.attention.record }
    const before = reads()
    await act(async () => { vi.advanceTimersByTime(5000) })
    expect(await screen.findByText('EXAMPLE TELEPHONE CO')).toBeInTheDocument()
    expect(reads()).toBe(before + 1)
  })

  it('shows what differs, puts one field in for a look, or takes it whole with its account number', async () => {
    const t = transfer('draft')
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: () => (server.t = { ...t, holder: { ...t.holder, address: { ...t.holder.address, street: '1 EXAMPLE STREET' } } }) })
    await ready()
    expect(screen.getByText(/says something else for one field:/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Use theirs: Street' }))
    expect(screen.getByLabelText('Street')).toHaveValue('1 EXAMPLE STREET')
    expect(section(RECORD).getByText('Not saved yet.')).toBeInTheDocument()
    expect(screen.getByText(/agrees with the old provider’s record/)).toHaveTextContent('Of the account number only the end is known here: compare the rest with the bill.')
    await userEvent.click(section(RECORD).getByRole('button', { name: 'Undo' }))
    await userEvent.click(screen.getByRole('button', { name: 'Use the whole record' }))
    expect(await screen.findByText('Saved, as the old provider has it.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { from_record: true }]])
  })

  it('a billing number of theirs is put in as people read it, and the other numbers of the account are named', async () => {
    const got = SAMPLES.attention.record
    open(transfer('draft', { record: { ...got, holder: { ...got.holder!, billing_number: '+17245550199' } } }))
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Use theirs: Main billing number' }))
    expect(screen.getByLabelText('Main billing number')).toHaveValue('(724) 555-0199')
    expect(screen.getByText('The old provider’s record names this one: (724) 555-0150.')).toBeInTheDocument()
  })

  it('no record, an answer without one, a refusal, and an answer that was lost after it was asked', async () => {
    const t = transfer('draft', { record: { ...SAMPLES.draft.record, state: 'failed', detail: 'This provider doesn’t answer such questions.' } })
    let first = true
    const { server } = open(t, { [`POST ${PATH}/record`]: () => { if (first) { first = false; return refusal(409, 'incomplete', 'The record needs the account number.') } server.t = { ...t, record: { ...t.record, state: 'got', detail: 'An empty one.', holder: null } }; return lostAnswer() } })
    await ready()
    expect(screen.getByText(/^The old provider gave no record\./)).toHaveTextContent('The old provider gave no record. This provider doesn’t answer such questions. Go by the latest bill instead.')
    await userEvent.click(screen.getByRole('checkbox', { name: /The customer agreed/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The record needs the account number.')
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(await screen.findByText('The old provider answered. An empty one.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('one transfer: papers', () => {
  const pdf = (name = 'signed.pdf', size = 2000) => { const f = new File(['%PDF-1.7'], name, { type: 'application/pdf' }); Object.defineProperty(f, 'size', { value: size }); return f }
  const box = (name: string) => within(screen.getByRole('group', { name }))
  const LETTER = 'Letter to the old provider'
  const bare = () => transfer('draft', { papers: { letter: null, bill: null } })

  it('says before the upload what may be sent, takes the letter with its date, and keeps both when it fails', async () => {
    const t = bare()
    let refuse = true
    const { writes, server } = open(t, { [`PUT ${PATH}/papers/letter`]: () => (refuse ? refusal(502, 'carrier_unreachable', 'The file isn’t at Telnyx. Upload it again.') : (server.t = { ...t, papers: { letter: SAMPLES.attention.papers.letter, bill: null } })) })
    await ready()
    expect(box(LETTER).getByText('A PDF, JPEG or PNG, 5 MB at most.')).toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText(`${LETTER}: the file`), pdf('Signed letter & page 2.pdf'))
    expect(box(LETTER).getByText('Signed letter & page 2.pdf')).toBeInTheDocument()
    const upload = screen.getByRole('button', { name: `Upload: ${LETTER}` })
    expect(upload).toBeDisabled()                                         // without its date
    const date = screen.getByLabelText('When was it signed?')
    fireEvent.change(date, { target: { value: '2199-01-01' } })
    expect(date).toHaveAccessibleDescription(/still to come/)
    expect(upload).toBeDisabled()
    fireEvent.change(date, { target: { value: '2026-12-20' } })
    await userEvent.click(upload)
    expect(await box(LETTER).findByRole('alert')).toHaveTextContent('The file isn’t at Telnyx. Upload it again.')
    expect(date).toHaveValue('2026-12-20')
    refuse = false
    await userEvent.click(upload)
    expect(await box(LETTER).findByText('Uploaded.')).toBeInTheDocument()
    expect(writes().map((w) => [w[0], w[1]])).toEqual(Array(2).fill(['PUT', '/papers/letter?name=Signed%20letter%20%26%20page%202.pdf&signed_on=2026-12-20']))
    expect(box(LETTER).getByText('letter.pdf').parentElement).toHaveTextContent(/47 KB, uploaded December 22\. Signed December 20\./)
    expect(screen.queryByLabelText('When was it signed?')).toBeNull()
  })

  it('a dropped file is the same; the wrong kind, too many and too big are said at once and don’t replace the right one', async () => {
    const t = bare()
    const { writes } = open(t, { [`PUT ${PATH}/papers/bill`]: { ...t, papers: { letter: null, bill: SAMPLES.attention.papers.bill }, error: 'One part has no bill yet.' } })
    await ready()
    const zone = screen.getByTestId('drop-bill')
    fireEvent.dragOver(zone); expect(zone).toHaveClass('pv-tr-over')
    fireEvent.dragLeave(zone); expect(zone).not.toHaveClass('pv-tr-over')
    fireEvent.drop(zone, { dataTransfer: { files: [pdf('bill.pdf')] } })
    expect(box('Latest bill').getByText('bill.pdf')).toBeInTheDocument()
    fireEvent.drop(zone, { dataTransfer: { files: [new File(['x'], 'bill.docx')] } })
    expect(box('Latest bill').getByRole('alert')).toHaveTextContent('“bill.docx” isn’t a PDF, JPEG or PNG.')
    fireEvent.drop(zone, { dataTransfer: { files: [pdf('a.pdf'), pdf('b.pdf')] } })
    expect(box('Latest bill').getByRole('alert')).toHaveTextContent('One file at a time. Put the pages into one PDF.')
    fireEvent.drop(zone, { dataTransfer: { files: [pdf('big.pdf', 6 * 1024 * 1024)] } })
    expect(box('Latest bill').getByRole('alert')).toHaveTextContent('5 MB is the most')
    fireEvent.drop(zone, { dataTransfer: { files: [] } })
    expect(box('Latest bill').getByText('bill.pdf')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Upload: Latest bill' }))                    // its date isn't needed
    expect(await box('Latest bill').findByText('Uploaded.')).toBeInTheDocument()
    expect(writes().map((w) => w[1])).toEqual(['/papers/bill?name=bill.pdf'])
  })

  it('an answer that was lost after the file arrived is no failure; one before it is', async () => {
    const t = bare()
    let arrives = false
    const { server } = open(t, { [`PUT ${PATH}/papers/bill`]: () => { if (arrives) server.t = { ...t, papers: { letter: null, bill: SAMPLES.attention.papers.bill } }; return lostAnswer() } })
    await ready()
    await userEvent.upload(screen.getByLabelText('Latest bill: the file'), pdf('bill.pdf'))
    await userEvent.click(screen.getByRole('button', { name: 'Upload: Latest bill' }))
    expect(await box('Latest bill').findByRole('alert')).toHaveTextContent(offline)
    arrives = true
    await userEvent.click(screen.getByRole('button', { name: 'Upload: Latest bill' }))
    expect(await box('Latest bill').findByText('Uploaded.')).toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText('Latest bill: the file'), pdf('newer.pdf'))
    expect(screen.getByRole('button', { name: 'Replace: Latest bill' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Leave it: Latest bill' }))
    expect(screen.queryByRole('button', { name: 'Replace: Latest bill' })).toBeNull()
  })

  it('says how long a paper is good, and that one is too old', async () => {
    vi.useFakeTimers({ now: new Date('2027-01-04T17:00:00Z'), toFake: ['Date'] })
    open(transfer('draft'))
    await ready()
    expect(box(LETTER).getByText('letter.pdf').parentElement).toHaveTextContent('Send it before February 18: then it is too old.')
    expect(box('Latest bill').getByText('bill.pdf').parentElement).toHaveTextContent('It is too old to send now. Upload a newer one. Telnyx has it. PhotonVox keeps no copy.')
  })

  it('the letter to sign, one for each part, and the signed one back', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { names.push(this.download) })
    const names: string[] = []
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }))
    let refuse = false
    const both = { ...SAMPLES.attention, orders: SAMPLES.attention.orders.map((o) => ({ ...o, telnyx_status: 'exception' })) }
    const { calls } = open(both, {
      [`GET ${PATH}/letter?order=${SAMPLES.attention.orders[1].id}`]: () => (refuse ? refusal(409, 'incomplete', 'Save who may sign first.') : new Response('%PDF-')), [`GET ${PATH}/papers/letter`]: new Response('%PDF-'),
    })
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Letter 2 (1 number)' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Download the signed letter' })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: 'Download the signed letter' }))
    await waitFor(() => expect(names).toEqual(['letter-to-sign-2.pdf', 'letter.pdf']))
    expect(calls.filter((c) => c.path.includes('letter')).map((c) => c.path)).toEqual([`${PATH}/letter?order=${SAMPLES.attention.orders[1].id}`, `${PATH}/papers/letter`])
    refuse = true
    await waitFor(() => expect(screen.getByRole('button', { name: 'Letter 2 (1 number)' })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: 'Letter 2 (1 number)' }))
    expect(await box(LETTER).findByRole('alert')).toHaveTextContent('Save who may sign first.')
  })

  it('only a part that still has to be sent has a letter to sign', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }))
    const mine = `${PATH}/letter?order=${SAMPLES.attention.orders[0].id}`
    const { calls } = open(SAMPLES.attention, { [`GET ${mine}`]: new Response('%PDF-') })
    await ready()
    expect(box(LETTER).queryByText(/The customer signs all of them/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Download the letter to sign' }))
    await waitFor(() => expect(calls.some((c) => c.path === mine)).toBe(true))
  })

  it('the file button opens the browser’s own dialog, and the same file can be chosen again', async () => {
    open(bare())
    await ready()
    const input = screen.getByLabelText('Latest bill: the file')
    const click = vi.spyOn(input as HTMLInputElement, 'click')
    await userEvent.click(screen.getByRole('button', { name: 'Choose a file: Latest bill' }))
    expect(click).toHaveBeenCalled()
  })
})

describe('one transfer: the day', () => {
  it('offers only Telnyx’s days, in a zone that is named, and saves the one chosen as a wish', async () => {
    const t = transfer('draft', { day: { wished: null } })
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: () => (server.t = { ...t, day: { ...t.day, wished: SAMPLES.days[1].from } }) }, { ...THEIR_STAFF })
    await ready()
    const day = await screen.findByLabelText('Day to ask for (Eastern Time)')
    expect(within(day).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose…', 'Tuesday, January 5, at 10:00 AM', 'Wednesday, January 6, at 10:00 AM'])
    await userEvent.selectOptions(day, SAMPLES.days[1].from)
    await userEvent.click(saveIn('4. The day'))
    expect(await section('4. The day').findByText('Asked for')).toBeInTheDocument()
    expect(section('4. The day').getByText(/Not confirmed yet\./)).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { day: SAMPLES.days[1].from }]])
  })

  it('uses the customer’s own zone where this person may see their sites', async () => {
    open(transfer('waiting'), { [`GET /tenants/${SAMPLES.attention.tenant_id}/sites`]: [{ id: 's1', slug: 'main', name: 'Main', address: '', timezone: 'America/Chicago' }] }, THEIR_STAFF)
    expect(await screen.findByLabelText('Day to ask for (Central Time)')).toBeInTheDocument()
    expect(section('Where it stands').getByText(/^You asked for Tuesday, January 5, at 9:00 AM \(Central Time\)\./)).toBeInTheDocument()
  })

  it('the old provider confirmed another day: the one that was asked for can be asked for again', async () => {
    const other = { wished: SAMPLES.days[0].from, confirmed: '2099-01-11T15:00:00+00:00', change_until: '2099-01-08T15:00:00+00:00', cancel_until: '2099-01-09T15:00:00+00:00' }
    const t = transfer('confirmed', { orders: [order('confirmed', { confirmed: other.confirmed })], day: other })
    const { writes, basedOn } = open(t, { [`PATCH ${PATH}`]: t })
    await ready()
    await userEvent.click(await screen.findByRole('button', { name: 'Ask for this day again' }))
    expect(await section('4. The day').findByText('Asked for again. It counts once the old provider confirms it.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { day: SAMPLES.days[0].from }]])
    expect(basedOn()).toEqual([t.version])
    await userEvent.selectOptions(screen.getByLabelText(/^Day to ask for/), SAMPLES.days[1].from)
    expect(screen.queryByRole('button', { name: 'Ask for this day again' })).toBeNull()                    // another one is asked for with Save
  })

  it('Telnyx didn’t hear of the day of one that is under way: the way there, and the day once more', async () => {
    const t = transfer('waiting', { error: 'Saved here, but not at Telnyx yet: Telnyx is not answering right now. Choose the day again to ask for it.', day: { wished: SAMPLES.days[0].from } })
    const { writes } = open(t, { [`PATCH ${PATH}`]: { ...t, error: '' } })
    await ready()
    expect(screen.queryByRole('button', { name: 'Tell Telnyx again' })).toBeNull()
    await userEvent.click(section('Where it stands').getByRole('button', { name: 'Go to the day' }))
    expect(await screen.findByLabelText(/^Day to ask for/)).toHaveFocus()
    await userEvent.click(screen.getByRole('button', { name: 'Ask for this day again' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Ask for this day again' })).toBeNull())
    expect(writes()).toEqual([['PATCH', '', { day: SAMPLES.days[0].from }]])
  })

  it('a day that stands as it was asked for isn’t offered once more', async () => {
    const day = SAMPLES.days[0].from
    open(transfer('confirmed', { orders: [order('confirmed', { confirmed: day })], day: { wished: day, confirmed: day } }))
    await ready()
    expect(await screen.findByLabelText(/^Day to ask for/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ask for this day again' })).toBeNull()
  })

  it('a wish that isn’t offered any more stays visible as that', async () => {
    open(transfer('draft', { day: { wished: '2027-01-04T15:00:00+00:00' } }))
    await ready()
    expect(await screen.findByRole('option', { name: 'Not offered any more: Monday, January 4, at 10:00 AM' })).toBeInTheDocument()
  })

  it('a day Telnyx took back since the page was opened: the list is read again, so that it isn’t offered once more', async () => {
    let days = SAMPLES.days
    open(transfer('draft'), { [`GET ${PATH}/days`]: () => days, [`PATCH ${PATH}`]: refusal(409, 'day_not_offered', 'Telnyx doesn’t offer that day. Choose one of the days it offers.') })
    await ready()
    const choice = await screen.findByLabelText(/^Day to ask for/)
    const gone = SAMPLES.days[SAMPLES.days.length - 1]
    await userEvent.selectOptions(choice, gone.from)
    days = SAMPLES.days.slice(0, -1)
    await userEvent.click(saveIn('4. The day'))
    expect(await section('4. The day').findByRole('alert')).toHaveTextContent('Telnyx doesn’t offer that day.')
    expect(await screen.findByRole('option', { name: /^Not offered any more/ })).toHaveProperty('selected', true)
  })

  it('no days, and days that can’t be read, each with a way on', async () => {
    let answer: () => unknown = () => refusal(502, 'carrier_unreachable', 'Telnyx is not answering right now.')
    open(transfer('draft', { day: { wished: null } }), { [`GET ${PATH}/days`]: () => answer() })
    await ready()
    expect(await screen.findByRole('alert')).toHaveTextContent('The days Telnyx offers couldn’t be read: Telnyx is not answering right now.')
    answer = () => []
    await userEvent.click(section('4. The day').getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/Telnyx offers no days yet/)).toBeInTheDocument()
    answer = () => SAMPLES.days
    await userEvent.click(section('4. The day').getByRole('button', { name: 'Look again' }))
    expect(await screen.findByLabelText(/^Day to ask for/)).toBeInTheDocument()
  })

  it('confirmed: until when it can be changed; too late: until when it could', async () => {
    const day = { confirmed: '2099-01-05T15:00:00+00:00', change_until: '2099-01-02T15:00:00+00:00', cancel_until: '2099-01-03T15:00:00+00:00' }
    const one = open(transfer('confirmed', { day }))
    await ready()
    expect(screen.getByText(/^You can ask for another day until Friday, January 2, 2099/)).toBeInTheDocument()
    expect(screen.getByText(/^Possible until Saturday, January 3, 2099/)).toHaveTextContent('After that only Telnyx can stop it, by phone.')
    one.unmount()
    open(transfer('confirmed', { day, can: { edit_day: false, cancel: false, why_not_cancel: SAMPLES.refusals.too_late.detail }, orders: [order('confirmed', { problems: [{ code: 'x', text: 'No such day.', fix: 'day', paper: null }] })] }))
    await ready()
    expect(screen.getByText(/^The day can’t be changed now\. That was possible until Friday, January 2/)).toBeInTheDocument()
    expect(section('4. The day').getByText(/No such day\./)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel the transfer' })).toHaveAccessibleDescription(SAMPLES.refusals.too_late.detail)
    expect(screen.queryByRole('button', { name: /^Send/ })).toHaveTextContent('Send the message')           // nothing to send: it is on its way
  })

  it('somebody else asked for another day meanwhile', async () => {
    const t = transfer('draft', { day: { wished: null } })
    const { server } = open(t)
    await ready()
    await userEvent.selectOptions(await screen.findByLabelText(/^Day to ask for/), SAMPLES.days[1].from)
    server.t = { ...t, day: { ...t.day, wished: SAMPLES.days[0].from } }
    await userEvent.click(saveIn('4. The day'))
    expect(await screen.findByText(/^Somebody else changed this/)).toHaveTextContent('It is now: Tuesday, January 5, at 10:00 AM (Eastern Time).')
  })
})

describe('one transfer: sending and canceling', () => {
  const press = async (name: string) => { await userEvent.click(screen.getByRole('button', { name })); return within(await screen.findByRole('dialog')) }

  it('says in plain words what sending does, sends once with how many numbers, and shows where it stands then', async () => {
    let answer!: (t: Transfer) => void
    const { writes, server } = open(transfer('draft'), { [`POST ${PATH}/submit`]: () => new Promise((r) => { answer = r }) })
    await ready()
    const dialog = await press('Send to the old provider')
    expect(dialog.getByText('Telnyx asks the old provider to hand over 2 numbers of Example Bakery.')).toBeInTheDocument()
    expect(dialog.getByText(/^Nothing moves today/)).toBeInTheDocument()
    expect(dialog.getByText(/That is a wish until they confirm it/)).toBeInTheDocument()
    expect(dialog.getByText(/calls to it would reach nobody/)).toBeInTheDocument()               // not needed for sending, but to be right before the day
    expect(dialog.getByText(DONT_CANCEL)).toBeInTheDocument()
    const go = dialog.getByRole('button', { name: 'Send 2 numbers' })
    fireEvent.click(go); fireEvent.click(go)
    expect(await dialog.findByRole('button', { name: 'Sending…' })).toBeDisabled()
    server.t = transfer('waiting')
    await act(async () => answer(server.t))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toEqual([['POST', '/submit?confirm=2', undefined]])
    expect(screen.getByText('Sent. The old provider has to confirm a day now.')).toBeInTheDocument()
    expect(stands()).toHaveTextContent('Waiting for the old provider.')
    expect(screen.queryByRole('button', { name: /Send (to the old|it again)/ })).toBeNull()
  })

  it('a refusal stays in the dialog with its reason; leaving the dialog sends nothing', async () => {
    const { writes } = open(transfer('attention'), { [`POST ${PATH}/submit`]: refusal(409, 'missing', SAMPLES.refusals.missing.detail) })
    await ready()
    let dialog = await press('Send it again')
    await userEvent.click(dialog.getByRole('button', { name: 'Not yet' }))
    expect(writes()).toEqual([])
    dialog = await press('Send it again')
    await userEvent.click(dialog.getByRole('button', { name: 'Send 2 numbers' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Upload the latest bill from the old provider.')
  })

  it('an answer that was lost: sent is sent, not sent is said, and while nobody knows it can’t be pressed again', async () => {
    let server_ = 'down' as 'down' | 'up'
    const t = transfer('draft')
    const page = open(t, { [`POST ${PATH}/submit`]: () => lostAnswer(), [`GET ${PATH}`]: () => (server_ === 'down' && page.writes().length === 1 ? lostAnswer() : page.server.t) })
    await ready()
    const dialog = await press('Send to the old provider')
    await userEvent.click(dialog.getByRole('button', { name: 'Send 2 numbers' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent(`${offline} So it isn’t clear whether the transfer was sent.`)
    expect(dialog.getByRole('button', { name: 'Send 2 numbers' })).toBeDisabled()
    expect(dialog.getByText(/It isn’t clear yet what came of the last try/)).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Not yet' }))
    expect(screen.getByRole('button', { name: 'Send to the old provider' })).toBeDisabled()
    expect(screen.getByText(/This page couldn’t be read again/)).toBeInTheDocument()
    server_ = 'up'
    page.server.t = { ...t }
    await userEvent.click(section('Where it stands').getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send to the old provider' })).toBeEnabled())
    expect(screen.queryByText(/isn’t clear/)).toBeNull()                                                // it is clear now
    const again = await press('Send to the old provider')
    await userEvent.click(again.getByRole('button', { name: 'Send 2 numbers' }))
    expect(await again.findByRole('alert')).toHaveTextContent('As far as PhotonVox knows, the transfer isn’t sent. Try again in a minute.')
    page.server.t = transfer('waiting')                                  // this time it had arrived
    await userEvent.click(again.getByRole('button', { name: 'Send 2 numbers' }))
    expect(await screen.findByText('Sent. The old provider has to confirm a day now.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('one part moves while another was refused: that one can still be corrected and sent', async () => {
    const t = transfer('moving', { can: { edit: true, submit: false, why_not_submit: 'Upload the latest bill from the old provider.' }, missing: [{ what: 'papers.bill', text: 'Upload the latest bill from the old provider.' }] })
    const { server } = open(t, { [`PATCH ${PATH}`]: () => (server.t = { ...t, holder: { ...t.holder, signer: 'Pat Example Jr' }, can: { ...t.can, submit: true, why_not_submit: '' } }) })
    await ready()
    expect(screen.getByRole('button', { name: 'Send it again' })).toHaveAccessibleDescription('Upload the latest bill from the old provider.')
    await userEvent.type(screen.getByLabelText('Who may sign'), ' Jr')
    await userEvent.click(saveIn(RECORD))
    expect(await section(RECORD).findByText('Saved. Send it again once everything is corrected.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send it again' })).toBeEnabled()
  })

  it('a refusal after which the draft needs attention isn’t called sent', async () => {
    const page = open(transfer('draft'), { [`POST ${PATH}/submit`]: () => { page.server.t = transfer('attention', { submitted_at: null }); return refusal(409, 'missing', 'Upload the signed letter.') } })
    await ready()
    const dialog = await press('Send to the old provider')
    await userEvent.click(dialog.getByRole('button', { name: 'Send 2 numbers' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Upload the signed letter.')
    expect(screen.queryByText(/^Sent\. The old provider/)).toBeNull()
  })

  it('one of two parts is under way and the other is refused again: that isn’t called sent, and only the one is said to be sent', async () => {
    const parts = { orders: [order('waiting', { count: 1 }), order('draft', { id: 'o2', count: 1 })],
      numbers: [{ number: '+17245550142', state: 'waiting' as const, order_id: 'o1' }, { number: '+14125550143', state: 'draft' as const, order_id: 'o2' }] }
    const { writes } = open(transfer('waiting', { ...parts, can: { edit: true, submit: true } }), { [`POST ${PATH}/submit`]: refusal(409, 'not_sent', 'Nothing was sent. Telnyx refused it.') })
    await ready()
    expect(section('Where it stands').getByText('Not sent yet').closest('li')).toHaveTextContent('Not sent yet (412) 555-0143')
    const dialog = await press('Send it again')
    expect(dialog.getByText('Telnyx asks the old provider to hand over 1 number of Example Bakery.')).toBeInTheDocument()
    expect(dialog.getByText(/^The other numbers go on as they are/)).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Send 1 number' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Nothing was sent. Telnyx refused it.')
    expect(writes()).toEqual([['POST', '/submit?confirm=2', undefined]])                           // the API counts them all
  })

  it('an answer that was lost when only one of two parts went out says that', async () => {
    const two = (a: TransferState, b: TransferState) => ({ orders: [order(a, { count: 1 }), order(b, { id: 'o2', count: 1 })],
      numbers: [{ number: '+17245550142', state: a, order_id: 'o1' }, { number: '+14125550143', state: b, order_id: 'o2' }] })
    const page = open(transfer('draft', two('draft', 'draft')), { [`POST ${PATH}/submit`]: () => { page.server.t = transfer('waiting', { ...two('waiting', 'draft'), can: { edit: true, submit: true } }); return lostAnswer() } })
    await ready()
    await userEvent.click((await press('Send to the old provider')).getByRole('button', { name: 'Send 2 numbers' }))
    expect(await section('5. Send it again').findByRole('alert')).toHaveTextContent('Only a part of it was sent.')
  })

  it('canceling the rest of a transfer whose first part has moved: it is over, and the lost answer isn’t called a failure', async () => {
    const two = (b: TransferState) => ({ orders: [order('done', { count: 1 }), order(b, { id: 'o2', count: 1 })], numbers: [{ number: '+17245550142', state: 'done' as const, order_id: 'o1' }, { number: '+14125550143', state: b, order_id: 'o2' }] })
    const page = open(transfer('waiting', two('waiting')), { [`POST ${PATH}/cancel`]: () => { page.server.t = transfer('done', two('canceled')); return lostAnswer() } })
    await ready()
    await userEvent.click((await press('Cancel the transfer')).getByRole('button', { name: 'Yes, cancel it' }))
    await waitFor(() => expect(stands()).toHaveTextContent('1 number moved. One was canceled and stays with the old provider.'))
    expect(screen.queryByText(/isn’t canceled/)).toBeNull()
  })

  it('the API’s own sentence about a silent Telnyx isn’t talked over', async () => {
    open(transfer('draft'), { [`POST ${PATH}/submit`]: refusal(502, 'carrier_unreachable', 'Nothing was sent. Telnyx is not answering right now.') })
    await ready()
    const dialog = await press('Send to the old provider')
    await userEvent.click(dialog.getByRole('button', { name: 'Send 2 numbers' }))
    expect((await dialog.findByRole('alert')).textContent).toBe('Nothing was sent. Telnyx is not answering right now.')
  })

  it('somebody else sent it while the dialog was open: the button goes off, with the reason', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const { server } = open(transfer('draft'))
    await ready()
    await user.click(screen.getByRole('button', { name: 'Send to the old provider' }))
    server.t = transfer('waiting', { can: { why_not_submit: 'It is on its way already.' } })
    await act(async () => { vi.advanceTimersByTime(60_000) })
    expect(await within(screen.getByRole('dialog')).findByText('It is on its way already.')).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).getByRole('button', { name: 'Send 2 numbers' })).toBeDisabled()
  })

  it('canceling says what is lost and what isn’t, and that it counts once Telnyx says so', async () => {
    const { writes, server } = open(transfer('waiting'), { [`POST ${PATH}/cancel`]: () => (server.t = transfer('canceling')) })
    await ready()
    const dialog = await press('Cancel the transfer')
    expect(dialog.getByText('The 2 numbers stay with the old provider and go on working there.')).toBeInTheDocument()
    expect(dialog.getByText(/The old provider was asked already/)).toBeInTheDocument()
    expect(dialog.getByText(/^This can’t be taken back/)).toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Keep the transfer' })).toBeInTheDocument()          // “Cancel” would mean two things here
    await userEvent.click(dialog.getByRole('button', { name: 'Yes, cancel it' }))
    expect(await screen.findByText(/^Canceled, as far as Photon can/)).toBeInTheDocument()
    expect(writes()).toEqual([['POST', '/cancel?confirm=2', undefined]])
    expect(stands()).toHaveTextContent('Being canceled.')
  })

  it('canceling a draft of one number, and one of which a part has moved', async () => {
    const draft = open(transfer('draft', { numbers: [{ number: '+17245550142', state: 'draft', order_id: 'o1' }] }), { [`POST ${PATH}/cancel`]: () => (draft.server.t = transfer('canceled')) })
    await ready()
    const dialog = await press('Cancel the transfer')
    expect(dialog.getByText('The number stays with the old provider and goes on working there.')).toBeInTheDocument()
    expect(dialog.getByText(/so nobody notices/)).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Yes, cancel it' }))
    await waitFor(() => expect(stands()).toHaveTextContent('Canceled. The numbers stay with the old provider.'))
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()                                  // what was pressed is gone, and so is its dialog
    draft.unmount()
    open(transfer('waiting', { numbers: [{ number: '+17245550142', state: 'done', order_id: 'o1' }, { number: '+17245550143', state: 'waiting', order_id: 'o1' }] }))
    await ready()
    expect((await press('Cancel the transfer')).getByText('1 number moved already and stays here. The other one stays with the old provider and goes on working there.')).toBeInTheDocument()
  })

  it('a person who isn’t a platform administrator sees why both are off', async () => {
    open(transfer('draft', { can: { submit: false, cancel: false, why_not_submit: ADMIN_ONLY, why_not_cancel: ADMIN_ONLY } }), {}, { ...STAFF, is_platform_admin: false })
    await ready()
    for (const name of ['Send to the old provider', 'Cancel the transfer']) {
      expect(screen.getByRole('button', { name })).toBeDisabled()
      expect(screen.getByRole('button', { name })).toHaveAccessibleDescription(ADMIN_ONLY)
    }
  })
})

describe('one transfer: messages and the note', () => {
  it('writes to Telnyx, keeps what was typed when it fails, and doesn’t say it twice when only the answer was lost', async () => {
    const t = transfer('waiting')
    const mine = { at: '2026-12-27T12:00:00Z', from: 'photon', text: 'Which bill do they mean?' }
    let step = 0
    const { writes, server } = open(t, { [`POST ${PATH}/comments`]: () => { step++; if (step === 1) return refusal(502, 'carrier_unreachable', 'Telnyx is not answering right now.'); server.t = { ...t, comments: [mine] }; return lostAnswer() } })
    await ready()
    const s = section('Messages with Telnyx')
    expect(s.getByText('None yet.')).toBeInTheDocument()
    const field = s.getByLabelText('Write to Telnyx’s team')
    expect(field).toHaveAccessibleDescription(/Don’t write the account number or the PIN here/)
    await userEvent.type(field, ' Which bill do they mean? ')
    await userEvent.click(s.getByRole('button', { name: 'Send the message' }))
    expect(await s.findByRole('alert')).toHaveTextContent('Telnyx is not answering right now.')
    expect(field).toHaveValue(' Which bill do they mean? ')
    await userEvent.click(s.getByRole('button', { name: 'Send the message' }))
    expect(await s.findByText('Sent to Telnyx.')).toBeInTheDocument()
    expect(field).toHaveValue('')
    expect(s.getAllByRole('listitem')).toHaveLength(1)
    expect(writes().map((w) => w[2])).toEqual(Array(2).fill({ text: 'Which bill do they mean?' }))
    expect(s.getByText(/give this key: sr_1/)).toBeInTheDocument()
  })

  it('keeps a note for staff, on its own save', async () => {
    const t = transfer('waiting')
    const { writes, server } = open(t, { [`PATCH ${PATH}`]: () => (server.t = { ...t, note: 'Call Pat first' }) })
    await ready()
    const note = screen.getByLabelText('For Photon’s staff only')
    await userEvent.clear(note); await userEvent.type(note, 'Call Pat first')
    server.t = { ...t, note: 'Another note' }
    await userEvent.click(saveIn('Note'))
    await userEvent.click(await screen.findByRole('button', { name: 'Note: keep mine' }))
    await userEvent.click(saveIn('Note'))
    expect(await section('Note').findByText('Saved.')).toBeInTheDocument()
    expect(writes()).toEqual([['PATCH', '', { note: 'Call Pat first' }]])
    expect(screen.getByText('Started December 21 by Pat Photon.')).toBeInTheDocument()
  })

  it('a save after which the page can’t be read says both', async () => {
    const t = transfer('waiting')
    let down = false
    open(t, { [`PATCH ${PATH}`]: () => { down = true; return null }, [`GET ${PATH}`]: () => (down ? lostAnswer() : t) })
    await ready()
    await userEvent.type(screen.getByLabelText('For Photon’s staff only'), '!')
    await userEvent.click(saveIn('Note'))
    expect(await section('Note').findByRole('alert')).toHaveTextContent('Saved. The page couldn’t be read again just now: it catches up by itself.')
    expect(screen.getByLabelText('For Photon’s staff only')).toHaveValue('Moves with the new phones!')
  })
})
