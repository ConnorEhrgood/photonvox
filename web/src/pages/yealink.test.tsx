import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PhoneCard, PhonesSetup } from '../api/types'
import type { YealinkChecked, YealinkMove } from '../api/yealink'
import { readYealinkList } from '../phones/yealinkList'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { AddPhonesPage, nextHint, PhonesPage, removeSentence } from './Phones'

// Yealink phones on the Phones pages (docs/YEALINK.md): the list that is pasted, what is checked and confirmed, how a phone is told its address, and a site's move.

const B = '/tenants/t1'
const MAC = '00:15:65:AB:CD:EF'
const ADDRESS = '1 Mill Road, Asheville, NC 28801'
const card = (o: Partial<PhoneCard> = {}): PhoneCard => ({
  id: 'y1', mac: MAC, serial: '1106312113402006', model: 'T46S', site_id: 's1', user: { key: 'u-ada', name: 'Ada Front', extension: '100' }, state: 'ready', vendor: 'yealink',
  steps: { added: true, online: false, registered: false }, gdms: { status: 'unknown', account_status: 'unknown', firmware: '' },
  yealink: { last_at: null, firmware: '', redirect: 'no_account', redirect_words: 'Photon has no account at Yealink’s redirect service yet.', note: '' },
  error_code: '', error: '', created_at: '2026-12-23T10:00:00Z', warnings: [], enrollment: { state: 'done', steps: [], waiting_for_publish: false, retrying: false }, ...o })
const SETUP = (o: Partial<PhonesSetup> = {}): PhonesSetup => ({
  sites: [{ id: 's1', slug: 'main', name: 'Main office', ready: true, code: '', reason: '' }], site: 's1', address: ADDRESS, taken_over: false, next_extension: '102',
  users: [{ key: 'u-ada', name: 'Ada Front', extension: '100', has_phone: false }, { key: 'u-ben', name: 'Ben Office', extension: '101', has_phone: true }], ...o })
const BOTH = SETUP({ vendors: ['grandstream', 'yealink'] })
const NO_MOVE: YealinkMove = { open: false, until: null, networks: [], phones: [] }
const NO_EXTENSIONS = { [`GET ${B}/phones/ext`]: { published: false, site: null, sites: [] }, [`GET ${B}/phones/removed`]: [] }
const row = (o: Partial<YealinkChecked> = {}): YealinkChecked => ({ mac: MAC, serial: '', model: '', name: '', extension: '', ok: true, code: '', detail: '', warnings: [], ...o })
type Sent = { phones: { mac: string; serial: string; model: string; extension: string }[]; check?: boolean; location_confirmed?: boolean; redirect_confirmed?: boolean; follow_confirmed?: boolean }

afterEach(() => { localStorage.clear(); vi.restoreAllMocks() })

describe('a pasted list', () => {
  it('reads a phone per line, its columns in any order, and leaves out what names no phone', () => {
    expect(readYealinkList(['MAC,Serial,Model,Extension', `${MAC},1106312113402006,SIP-T46S,100`, 'T48S\t805ec0a1b2c3\t803050E072200145', '00-15-65-00-00-01', '00 15 65 00 00 02 101', 'Total 4 phones'].join('\n')))
      .toEqual({ skipped: 2, rows: [
        { mac: MAC, serial: '1106312113402006', model: 'T46S', extension: '100' }, { mac: '80:5E:C0:A1:B2:C3', serial: '803050E072200145', model: 'T48S', extension: '' },
        { mac: '00:15:65:00:00:01', serial: '', model: '', extension: '' }, { mac: '00:15:65:00:00:02', serial: '', model: '', extension: '101' }] })
    expect(readYealinkList('  \n')).toEqual({ rows: [], skipped: 0 })
  })
  it('skips prices, quantities and words of an order', () => {
    expect(readYealinkList(`PO-7781 "Yealink SIP-T46S" $129.00 ${MAC} 1106312113402006 Black`).rows).toEqual([{ mac: MAC, serial: '1106312113402006', model: 'T46S', extension: '' }])
  })
})

/** The add page with Yealink chosen. `check` answers what is wrong with each row that was sent. */
async function open(check: (sent: Sent) => unknown, more: Record<string, unknown> = {}) {
  const r = renderApp(<AddPhonesPage pollMs={20} />, { me: meWith(OWNER), routes: {
    [`GET ${B}/phones/setup`]: BOTH, [`GET ${B}/yealink/move`]: NO_MOVE, [`POST ${B}/yealink/phones`]: (b: unknown) => check(b as Sent), [`GET ${B}/phones/y1`]: card(), ...more } })
  await userEvent.click(await screen.findByRole('tab', { name: 'Yealink' }))
  await screen.findByRole('textbox', { name: 'Phones, one per line' })
  return r
}
const paste = async (text: string) => { await userEvent.click(screen.getByRole('textbox', { name: 'Phones, one per line' })); await userEvent.paste(text) }

describe('adding Yealink phones', () => {
  it('is not offered where the API offers no choice', async () => {
    const { calls } = renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP() } })
    expect(await screen.findByRole('tab', { name: 'Scan' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Yealink' })).toBeNull()
    expect(calls.every((c) => !c.path.includes('vendor') && !c.path.includes('yealink'))).toBe(true)
  })

  it('checks a list as it is pasted, lets a person be chosen, and adds it once the 911 address is confirmed', async () => {
    const sent: Sent[] = []
    await open((b) => {
      sent.push(b)
      const rows = b.phones.map((p) => row({ ...p, name: p.extension === '100' ? 'Ada Front' : p.extension === '101' ? 'Ben Office' : '' }))
      return b.check ? { ok: true, rows, address: ADDRESS } : { ok: true, rows, address: ADDRESS, phones: [card(), card({ id: 'y2', mac: '80:5E:C0:A1:B2:C3', model: 'T48S', user: { key: 'u-ben', name: 'Ben Office', extension: '101' } })] }
    }, { [`GET ${B}/phones/y2`]: card({ id: 'y2' }) })
    expect(screen.getByRole('note')).toHaveTextContent(ADDRESS)                                 // the 911 words of every phone stand above it
    await paste(`${MAC} 1106312113402006 T46S 100\n805EC0A1B2C3 T48S\nnothing here`)
    expect(screen.getByText('1 line without a MAC address was left out.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByText('Can be added')).toHaveLength(2))
    const add = screen.getByRole('button', { name: 'Add 2 phones' })
    expect(add).toBeDisabled()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Who 80:5E:C0:A1:B2:C3 is for' }), '101')
    await waitFor(() => expect(sent[sent.length - 1].phones[1].extension).toBe('101'))
    await waitFor(() => expect(screen.getAllByText('Can be added')).toHaveLength(2))
    await userEvent.click(screen.getByRole('checkbox', { name: `I confirm these 2 phones will be at ${ADDRESS}` }))
    await userEvent.click(add)
    const last = sent[sent.length - 1]
    expect(last).toMatchObject({ location_confirmed: true, redirect_confirmed: false, follow_confirmed: false })     // the redirect service only when that is ticked too
    expect(last.check).toBeUndefined()
    expect(await screen.findByText('Yealink T48S')).toBeInTheDocument()
    expect(screen.getAllByTestId('phone-card')).toHaveLength(2)
    expect(screen.getByRole('textbox', { name: 'Phones, one per line' })).toHaveValue('')
  })

  it('a phone that was here before comes over by itself only when somebody says so', async () => {
    const sent: Sent[] = []
    await open((b) => { sent.push(b); return { ok: true, rows: b.phones.map((p) => row({ ...p, was_here: p.mac === MAC })), address: ADDRESS, phones: b.check ? [] : [card()] } })
    await paste('805EC0A1B2C3')
    await screen.findByText('Can be added')
    expect(screen.queryByRole('checkbox', { name: /was here before/ })).toBeNull()
    await userEvent.clear(screen.getByRole('textbox', { name: 'Phones, one per line' }))
    await paste(MAC)
    const box = await screen.findByRole('checkbox', { name: 'One phone was here before: let it come over by itself.' })
    expect(box).not.toBeChecked()
    expect(screen.getByText(/Leave this open if the phone was lost/)).toBeInTheDocument()
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('checkbox', { name: /I confirm this phone/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Add 1 phone' }))
    await waitFor(() => expect(sent[sent.length - 1]).toMatchObject({ follow_confirmed: true, location_confirmed: true }))
  })

  it('a tick belongs to what was shown: another person, and it is gone', async () => {
    await open((b) => ({ ok: true, rows: b.phones.map((p) => row(p)), address: ADDRESS }))
    await paste(MAC)
    await screen.findByText('Can be added')
    const here = () => screen.getByRole('checkbox', { name: `I confirm this phone will be at ${ADDRESS}` })
    await userEvent.click(here())
    expect(here()).toBeChecked()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: `Who ${MAC} is for` }), '100')
    expect(here()).not.toBeChecked()
  })

  it('asks for the address a 911 call really sends help to, when it is not the site’s', async () => {
    await open((b) => ({ ok: true, rows: b.phones.map((p) => row({ ...p, address: '9 Other Road' })), address: ADDRESS }))
    await paste(`${MAC} 100`)
    expect(await screen.findByRole('checkbox', { name: 'I confirm this phone will be at 9 Other Road' })).not.toBeChecked()
    expect(screen.getByText(/registered there and not at this site’s address/)).toBeInTheDocument()
  })

  it('says what is wrong with a row, and adds nothing until it is right', async () => {
    await open((b) => ({ ok: false, address: ADDRESS, rows: b.phones.map((p) => (p.extension === '199' ? row({ ...p, ok: false, code: 'no_user', detail: 'Nobody in the published phone system has extension 199.' })
      : row({ ...p, warnings: ['This MAC is not one of Yealink\'s. Check it against the label.'] }))) }))
    await paste(`${MAC} 199\n000B82000001`)
    expect(await screen.findByText('Nobody in the published phone system has extension 199.')).toBeInTheDocument()
    expect(screen.getByText(/not one of Yealink's/)).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: `Who ${MAC} is for` })).toHaveDisplayValue('199 (not at this site)')
    await userEvent.click(screen.getByRole('checkbox', { name: /I confirm these 2 phones/ }))
    expect(screen.getByRole('button', { name: 'Add 2 phones' })).toBeDisabled()
    expect(screen.getByText(/1 phone can’t be added as written/)).toBeInTheDocument()
  })

  it('shows the rows an add was refused with, and a list without a MAC address says so', async () => {
    await open((b) => (b.check ? { ok: true, rows: b.phones.map((p) => row(p)), address: ADDRESS }
      : new Response(JSON.stringify({ detail: { code: 'rows', detail: 'Nothing was added: some rows have to be put right first.', rows: [row({ ok: false, code: 'mac_taken', detail: 'This phone is already added.' })] } }), { status: 422 })))
    await paste('hello')
    expect(screen.getByText(/No MAC address found/)).toBeInTheDocument()
    await userEvent.clear(screen.getByRole('textbox', { name: 'Phones, one per line' }))
    await paste(MAC)
    await screen.findByText('Can be added')
    await userEvent.click(screen.getByRole('checkbox', { name: /I confirm this phone/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Add 1 phone' }))
    expect(await screen.findByText('This phone is already added.')).toBeInTheDocument()
    expect(screen.getByText('Nothing was added: some rows have to be put right first.')).toBeInTheDocument()
  })

  it('says why a site can take no phone, for Yealink’s as for any', async () => {
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: { ...BOTH, sites: [{ ...BOTH.sites[0], ready: false, code: 'no_emergency_address', reason: 'This site has no validated emergency (911) address yet.' }] } } })
    await userEvent.click(await screen.findByRole('tab', { name: 'Yealink' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('no validated emergency (911) address')
    expect(screen.queryByRole('textbox', { name: 'Phones, one per line' })).toBeNull()
  })
})

describe('a site’s phones, moved by the provider they come from', () => {
  const phones: YealinkMove['phones'] = [{ id: 'y1', mac: MAC, model: 'T46S', name: 'Ada Front', extension: '100', state: 'working' }, { id: 'y2', mac: '80:5E:C0:A1:B2:C3', model: '', name: '', extension: '', state: 'waiting' }]

  it('opens an address, shows it once with what the other provider sets, and says how far each phone is', async () => {
    let state: YealinkMove = { open: false, until: null, networks: [], phones }
    const { calls } = await open(() => ({}), { [`GET ${B}/yealink/move`]: () => state, [`DELETE ${B}/yealink/move`]: () => { state = { ...state, open: false }; return null },
      [`POST ${B}/yealink/move`]: () => { state = { open: true, until: '2026-12-30T10:00:00Z', networks: ['203.0.113.7'], phones }; return { ...state, url: 'https://phones.example/provision/yealink/v1/TOKEN/', username: 'moveuser', password: 'movepass' } } })
    expect(await screen.findByText('1 of 2 phones moved. No address is open.')).toBeInTheDocument()
    expect(screen.getByText('Working')).toBeInTheDocument()
    expect(screen.getByText('Not here yet')).toBeInTheDocument()
    expect(screen.getByText(/without a user stays with the other provider/)).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: /internet address/ }), ' 203.0.113.7 ')
    await userEvent.click(screen.getByRole('button', { name: 'Open an address for 7 days' }))
    expect(await screen.findByText('https://phones.example/provision/yealink/v1/TOKEN/')).toBeInTheDocument()
    for (const x of ['static.auto_provision.server.url', 'static.auto_provision.server.username', 'moveuser', 'movepass']) expect(screen.getByText(x)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ site_id: 's1', days: 7, networks: '203.0.113.7' })
    expect(screen.getByText(/It answers phones at 203.0.113.7 only/)).toBeInTheDocument()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await userEvent.click(screen.getByRole('button', { name: 'Open a new address' }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Close it' }))
    expect(await screen.findByText('1 of 2 phones moved. No address is open.')).toBeInTheDocument()
    expect(screen.queryByText('movepass')).toBeNull()
  })

  it('needs phones that were added first', async () => {
    await open(() => ({}))
    expect(await screen.findByText('No Yealink phone was added at Main office yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Open an address/ })).toBeNull()
  })
})

describe('a Yealink phone on the list', () => {
  const list = (phones: PhoneCard[], more: Record<string, unknown> = {}) => renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER), routes: {
    ...NO_EXTENSIONS, [`GET ${B}/phones`]: phones, [`GET ${B}/sites`]: [], [`GET ${B}/phones/setup`]: BOTH, ...more } })

  it('has its own name, its steps, and how it gets its settings; the address is shown when asked for', async () => {
    const { calls } = list([card(), card({ id: 'g1', vendor: undefined, yealink: undefined, mac: '00:0B:82:ED:16:CF', model: '' })],
      { [`POST ${B}/yealink/phones/y1/address`]: { url: 'https://phones.example/provision/yealink/v1/TOKEN/', username: 'phoneuser', password: 'phonepass', admin_password: 'adminpass' } })
    expect(await screen.findByText('Yealink T46S')).toBeInTheDocument()
    expect(screen.getByText('○ Has its settings')).toBeInTheDocument()                          // "Online" is GDMS's word, for a Grandstream
    expect(screen.getAllByText('○ Online')).toHaveLength(1)
    expect(screen.getByRole('heading', { name: 'Added phones' })).toBeInTheDocument()
    expect(screen.getAllByText('Checking what this phone is…')).toHaveLength(1)                 // the Grandstream whose model GDMS has not told yet
    await userEvent.click(screen.getByRole('button', { name: `How Yealink T46S ${MAC} gets its settings` }))
    const dialog = screen.getByRole('dialog', { name: `Yealink T46S ${MAC}` })
    expect(dialog).toHaveTextContent('It has not fetched its settings yet.')
    expect(within(dialog).queryByText('phonepass')).toBeNull()
    expect(calls.some((c) => c.path.endsWith('/address'))).toBe(false)                          // looked at only when somebody asks: each look is in the audit log
    await userEvent.click(within(dialog).getByRole('button', { name: 'Show the address' }))
    expect(await within(dialog).findByText('phonepass')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Copy server url' })).toBeInTheDocument()
  })

  it('is entered at the redirect service only once somebody confirms that it may be, with its serial number', async () => {
    let now = card({ serial: '', yealink: { last_at: '2026-12-23T10:00:00Z', firmware: '66.82.0.20', redirect: 'not_confirmed', redirect_words: 'It is not entered there.', note: 'Its firmware (66.82.0.20) is too old for Yealink\'s redirect service.' } })
    const { calls } = list([now], { [`POST ${B}/yealink/phones/y1/redirect`]: () => { now = card({ yealink: { ...now.yealink!, redirect: 'registered', redirect_words: 'Yealink sends it here.' } }); return card() }, [`GET ${B}/phones/y1`]: () => now })
    await userEvent.click(await screen.findByRole('button', { name: /gets its settings/ }))
    expect(screen.getByRole('dialog')).toHaveTextContent('too old for Yealink')
    const enter = screen.getByRole('button', { name: 'Enter it at the redirect service' })
    expect(enter).toBeDisabled()
    await userEvent.type(screen.getByRole('textbox', { name: /Serial number/ }), '1106312113402006')
    expect(enter).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: /agree to the move/ }))
    await userEvent.click(enter)
    expect(await screen.findByText('Yealink sends it here.')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/redirect'))?.body).toEqual({ confirmed: true, serial: '1106312113402006' })
  })

  it('that was entered for nobody gets its person, with the 911 address confirmed', async () => {
    const { calls } = list([card({ user: null })], { [`PUT ${B}/yealink/phones/y1/user`]: card() })
    await userEvent.click(await screen.findByRole('button', { name: /gets its settings/ }))
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'User' }), 'u-ada')
    const give = screen.getByRole('button', { name: 'Give it to Ada Front' })
    expect(give).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: `I confirm this phone will be at ${ADDRESS}` }))
    await userEvent.click(give)
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ user: 'u-ada', location_confirmed: true }))
    await waitFor(() => expect(screen.queryByRole('combobox', { name: 'User' })).toBeNull())
  })

  it('shows a failure in the dialog and closes with Escape', async () => {
    list([card()], { [`POST ${B}/yealink/phones/y1/address`]: () => new Response(JSON.stringify({ detail: { code: 'no_address', detail: 'This phone has no address to show.' } }), { status: 409 }) })
    await userEvent.click(await screen.findByRole('button', { name: /gets its settings/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Show the address' }))
    expect(await screen.findByText('This phone has no address to show.')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('what is said of a Yealink phone', () => {
  it('what to do next', () => {
    const y = card().yealink!
    expect(nextHint(card())).toContain('has to be told its address')
    expect(nextHint(card({ yealink: { ...y, redirect: 'registered' } }))).toContain('Plug the phone in')
    const online = { added: true, online: true, registered: false }
    expect(nextHint(card({ steps: online }))).toContain('Waiting for it to sign in')
    expect(nextHint(card({ steps: online, user: null }))).toContain('no line until a user is chosen')
    expect(nextHint(card({ steps: { ...online, registered: true } }))).toBe('Ready: it can make and take calls.')
    expect(nextHint(card({ state: 'enrolling' }))).toBe('')
  })
  it('what Remove does, never in Grandstream’s words', () => {
    const fx = (password: string, others = 0) => removeSentence(card({ removal: { reset: true, password: password as 'rotate', others } }), false)
    expect(fx('rotate')).toContain('Its password stops working at once.')
    expect(fx('shared', 2)).toContain('shared with 2 other phones, so its password is not changed')
    expect(fx('original')).toContain('was there before PhotonVox')
    expect(fx('none')).toContain('It has no user')
    expect(fx('not_enrolled')).toContain('Its password is not changed.')
    expect(removeSentence(card({ created_user: true }), true)).toContain('voicemail box are removed')
    for (const p of ['rotate', 'shared', 'original', 'none', 'not_enrolled']) expect(fx(p, 1)).not.toMatch(/Grandstream|GDMS|factory reset/)
  })
})
