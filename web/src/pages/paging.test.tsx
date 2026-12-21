import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PagingList, PhoneCard } from '../api/types'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { PhonesPage } from './Phones'
import { BLOCKED_WORDS, CANNOT_READ_WORDS, CLOSE_ASK, EMPTY_ASK, fit, isPagingSpeaker, NOBODY_WORDS, NOT_AUTOMATIC, NOT_IN_SYSTEM, NUMBER_HINT, NUMBER_WORDS, numberProblem, SAVED_WORDS } from './PagingList'

const B = '/tenants/t1'
const online = { status: 'online', account_status: 'normal', firmware: '' }
const card = (o: Partial<PhoneCard> = {}): PhoneCard => ({
  id: 'p1', mac: '00:0B:82:ED:16:CF', serial: '20EYZK0JA0ED16CF', model: 'GRP2602G', site_id: 's1', user: { key: 'u-ada', name: 'Ada Front', extension: '100' },
  state: 'ready', steps: { added: true, online: true, registered: true }, gdms: online,
  error_code: '', error: '', created_at: '2026-12-12T10:00:00Z', warnings: [], enrollment: { state: 'done', steps: [], waiting_for_publish: false, retrying: false }, ...o })
const SPEAKER = card({ id: 'sp', mac: 'EC:74:D7:C1:B7:28', model: 'GSC3516', user: null })
const NO_EXTENSIONS = { [`GET ${B}/phones/ext`]: { published: false, site: null, sites: [] }, [`GET ${B}/phones/removed`]: [] }
const PEOPLE = [{ name: 'Ada Front', extension: '100' }, { name: 'Ben Office', extension: '101' }, { name: 'Cy New', extension: '102' }]
const NOW = () => new Date().toISOString()
const list = (o: Partial<PagingList> = {}): PagingList => ({ supported: true, allow: [], max: 150, can_edit: true, unavailable: null, pushed_at: NOW(), state: 'pushed', detail: '', people: PEOPLE, suggest: [], ...o })
const PATH = `${B}/phones/sp/paging`
const refuse = (status: number, detail: string, extra: object = {}) => new Response(JSON.stringify({ detail: { code: 'x', detail, ...extra } }), { status })
const asked = (answer: boolean) => vi.spyOn(window, 'confirm').mockReturnValue(answer)
const putBody = (calls: { method: string; body?: unknown }[]) => (calls.find((c) => c.method === 'PUT')!.body as { allow: { number: string; name?: string }[] }).allow
afterEach(() => vi.restoreAllMocks())

function setup(phones: PhoneCard[], routes: Record<string, unknown>, me = meWith(OWNER)) {
  return renderApp(<PhonesPage />, { me, routes: { ...NO_EXTENSIONS, [`GET ${B}/phones`]: phones, [`GET ${B}/sites`]: [], ...routes } })
}
const open = async () => {
  await userEvent.click(await screen.findByRole('button', { name: /^Who can page GSC3516/ }))
  return screen.findByRole('dialog', { name: 'Who can page GSC3516' })
}
const rowOf = (dialog: HTMLElement, number: string) => within(dialog).getAllByRole('row').find((r) => within(r).queryByText(number))!


describe('who can page a speaker', () => {
  it('offers the button only on a ready paging speaker, to a person who may change phones, named for the phone', async () => {
    const phones = [card(), card({ id: 'p2', mac: '00:0B:82:00:00:02', model: 'GSC3506', user: null }), card({ id: 'p3', mac: '00:0B:82:00:00:03', model: 'GSC3516', state: 'failed', error: 'No.' }), card({ id: 'p4', mac: '00:0B:82:00:00:04', model: 'HT801' })]
    const { unmount } = setup(phones, {})
    await screen.findAllByText('Ada Front (100)')
    expect(screen.getAllByRole('button', { name: /^Who can page / })).toHaveLength(1)        // the ready GSC3506 only: not the phone, the failed one or the adapter
    expect(screen.getByRole('button', { name: 'Who can page GSC3506 00:0B:82:00:00:02' })).toBeInTheDocument()
    unmount()
    const viewer = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view'] }
    const { unmount: u2 } = setup(phones, {}, meWith(viewer))
    await screen.findAllByText('Ada Front (100)')
    expect(screen.queryByRole('button', { name: /^Who can page / })).toBeNull()
    u2()
    // may add phones, but the API wants vox.phone.control for the list: no button, and no promise of one
    const enroller = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view', 'vox.phone.enroll'] }
    setup(phones, {}, meWith(enroller))
    await screen.findAllByText('Ada Front (100)')
    expect(screen.queryByRole('button', { name: /^Who can page / })).toBeNull()
    expect(isPagingSpeaker({ model: 'gsc3516' })).toBe(true)
    expect(isPagingSpeaker({ model: '' })).toBe(false)
  })

  it('says it is checking when a ready phone has no model yet', async () => {
    setup([card({ id: 'p5', mac: '00:0B:82:00:00:05', model: '' }), card({ id: 'p6', mac: '00:0B:82:00:00:06', model: 'GRP2602G', state: 'failed', error: 'No.' })], {})
    await screen.findAllByText('Ada Front (100)')
    expect(screen.getAllByText('Checking what this phone is…')).toHaveLength(1)
  })

  it('still offers an adopted speaker its list, and says it is the only thing to change', async () => {
    setup([card({ id: 'sp', model: 'GSC3516', adopted: true, locked: 'adopted', user: null })], { [`GET ${PATH}`]: list() })
    expect(await screen.findByRole('button', { name: /^Who can page GSC3516/ })).toBeInTheDocument()
    expect(screen.getByText(/Only who can page it can be changed here/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
  })

  it('says anyone not on the list is blocked, never offers to let anyone in, and shows the list as rows with its size', async () => {
    setup([SPEAKER], { [`GET ${PATH}`]: list({ allow: [{ number: '101', name: 'Ben Office' }, { number: '*98', name: '' }, { number: '+17245550100', name: 'Gate' }] }) })
    const dialog = await open()
    expect(await within(dialog).findByText(BLOCKED_WORDS)).toBeInTheDocument()
    expect(within(dialog).queryByText(/allow anyone|auto.?answer|everyone can/i)).toBeNull()
    expect(within(rowOf(dialog, '101')).getByText('Ben Office')).toBeInTheDocument()
    expect(within(rowOf(dialog, '*98')).getByText('—')).toBeInTheDocument()
    expect(within(dialog).getByText('Sent')).toBeInTheDocument()
    expect(within(dialog).getByText('Last sent just now.')).toBeInTheDocument()
    expect(within(dialog).getByText('3 of 150')).toBeInTheDocument()
    expect(within(dialog).getByText(NOT_AUTOMATIC)).toBeInTheDocument()
    expect(within(dialog).getByText('2 people are not on the list yet.')).toBeInTheDocument()   // Ada and Cy
    expect(within(dialog).getByRole('option', { name: 'Ada Front (100)' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('option', { name: 'Ben Office (101)' })).toBeNull()      // already on the list
    expect(within(within(rowOf(dialog, '101')).getByText('101').parentElement!).queryByText(NOT_IN_SYSTEM)).toBeNull()
    expect(within(rowOf(dialog, '*98')).getByText(NOT_IN_SYSTEM)).toBeInTheDocument()           // not a person of the phone system
    expect(within(rowOf(dialog, '+17245550100')).getByText(NOT_IN_SYSTEM)).toBeInTheDocument()
    expect(within(dialog).queryByText(NOBODY_WORDS)).toBeNull()
    expect(within(dialog).queryByText(CANNOT_READ_WORDS)).toBeNull()
  })

  it('adds a person, then numbers (Enter adds), checks a number the way the server does, and sends the whole list on Save', async () => {
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '100', name: 'Ada Front' }] }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name?: string }[] }).allow.map((a) => ({ name: '', ...a })) }),
    })
    const dialog = await open()
    const save = await within(dialog).findByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()                                                              // nothing changed yet
    const add = within(dialog).getByRole('button', { name: 'Add person' })
    expect(add).toBeDisabled()
    await userEvent.selectOptions(within(dialog).getByLabelText('Person'), '101')
    await userEvent.click(add)
    expect(within(rowOf(dialog, '101')).getByText('Ben Office')).toBeInTheDocument()
    expect(within(dialog).getByText('You have changes that are not saved yet.')).toBeInTheDocument()
    expect(save).toBeEnabled()

    const field = within(dialog).getByLabelText('Or a number')
    expect(within(dialog).getByText(NUMBER_HINT)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add number' }))
    expect(within(dialog).getByText('Enter a number.')).toBeInTheDocument()
    await userEvent.type(field, '12ab')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add number' }))
    expect(within(dialog).getByText(NUMBER_WORDS)).toBeInTheDocument()
    expect(field).toHaveAttribute('aria-invalid', 'true')
    for (const bad of ['1', '+', '*', '**72', '1234567890123456', '+1234567890123456', '*1234567890123456', '10 1']) {
      await userEvent.clear(field); await userEvent.type(field, `${bad}{Enter}`)
      expect(within(dialog).getByText(NUMBER_WORDS), bad).toBeInTheDocument()
    }
    await userEvent.clear(field); await userEvent.type(field, '101{Enter}')
    expect(within(dialog).getByText('That number is already on the list.')).toBeInTheDocument()
    await userEvent.clear(field); await userEvent.type(field, '+17245550100')
    await userEvent.type(within(dialog).getByLabelText('Name (optional)'), 'Front gate{Enter}')      // Enter in the name field adds too
    expect(within(rowOf(dialog, '+17245550100')).getByText('Front gate')).toBeInTheDocument()
    expect(within(dialog).queryByText('That number is already on the list.')).toBeNull()
    expect(field).not.toHaveAttribute('aria-invalid')
    await userEvent.type(field, '*98{Enter}')
    expect(within(dialog).getByText('4 of 150')).toBeInTheDocument()

    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove *98' }))
    expect(within(dialog).queryByText('*98')).toBeNull()
    await userEvent.click(save)
    expect(await within(dialog).findByText(SAVED_WORDS)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({ allow: [{ number: '100', name: 'Ada Front' }, { number: '101', name: 'Ben Office' }, { number: '+17245550100', name: 'Front gate' }] })
    expect(within(dialog).queryByText('You have changes that are not saved yet.')).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('cuts a long name to the 64 letters the list holds, when it comes from a person and when it is typed', async () => {
    const long = 'N'.repeat(100)
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ people: [{ name: long, extension: '100' }, { name: `${long}x`, extension: '103' }], allow: [{ number: '999', name: '' }] }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name: string }[] }).allow }),
    })
    const dialog = await open()
    await userEvent.selectOptions(await within(dialog).findByLabelText('Person'), '100')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add person' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    expect(within(dialog).getByLabelText('Name (optional)')).toHaveAttribute('maxlength', '64')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls).map((a) => a.name?.length)).toEqual([undefined, 64, 64])
    expect(fit('é'.repeat(70))).toBe('é'.repeat(64))
    expect(fit('😀'.repeat(70))).toBe('😀'.repeat(64))
  })

  it('allows everyone in the phone system without removing a number added by hand, and marks people that are not live yet', async () => {
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '+17245550100', name: 'Front gate' }, { number: '101', name: 'Ben Office' }], people: [...PEOPLE, { name: 'Dee Draft', extension: '103', draft_only: true }] }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name: string }[] }).allow }),
    })
    const dialog = await open()
    expect(await within(dialog).findByRole('option', { name: 'Dee Draft (103) (not live yet)' })).toBeInTheDocument()
    expect(within(dialog).getByRole('option', { name: 'Ada Front (100)' })).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    for (const n of ['+17245550100', '100', '101', '102', '103']) expect(within(rowOf(dialog, n)).getByRole('button', { name: `Remove ${n}` })).toBeInTheDocument()
    expect(within(rowOf(dialog, '103')).getByText('Not live yet')).toBeInTheDocument()
    expect(within(dialog).getAllByRole('button', { name: /^Remove / })).toHaveLength(5)       // nobody twice
    expect(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' })).toBeDisabled()
    expect(within(dialog).getByText('Everyone in the phone system is on the list.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls)).toHaveLength(5)
  })

  it('adds only as many as fit under 150, and says how many were left out', async () => {
    const full = Array.from({ length: 148 }, (_, i) => ({ number: `${2000 + i}`, name: '' }))
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: full }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name: string }[] }).allow.map((a) => ({ name: '', ...a })) }),
    })
    const dialog = await open()
    expect(await within(dialog).findByText('148 of 150')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    expect(within(dialog).getByText('150 of 150')).toBeInTheDocument()
    expect(within(dialog).getByText('2 of 3 added: the list holds up to 150 numbers, so 1 was left out.')).toBeInTheDocument()
    // a person, a number and the everyone button all stop at the limit
    await userEvent.selectOptions(within(dialog).getByLabelText('Person'), '102')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add person' }))
    expect(within(dialog).getByText(/None added: the list holds up to 150 numbers, so 1 was left out/)).toBeInTheDocument()
    expect(within(dialog).getAllByRole('button', { name: /^Remove / })).toHaveLength(150)
    await userEvent.type(within(dialog).getByLabelText('Or a number'), '777{Enter}')
    expect(within(dialog).getByText('The list can hold up to 150 numbers.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls)).toHaveLength(150)
  })

  it('keeps Save off for a list over the limit', async () => {
    setup([SPEAKER], { [`GET ${PATH}`]: list({ allow: Array.from({ length: 151 }, (_, i) => ({ number: `${2000 + i}`, name: '' })), state: 'failed', detail: 'x' }) })
    const dialog = await open()
    expect(await within(dialog).findByText('151 of 150')).toBeInTheDocument()
    expect(within(dialog).getByText('The list holds up to 150 numbers. Take some off before you save.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove 2000' }))
    expect(within(dialog).queryByText(/Take some off/)).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('warns when the list is empty, and asks before saving an empty list over one that was not', async () => {
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '101', name: 'Ben Office' }] }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: unknown[] }).allow as { number: string; name: string }[] }),
    })
    const dialog = await open()
    expect(within(dialog).queryByText(NOBODY_WORDS)).toBeNull()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove 101' }))
    const banner = within(dialog).getByText(NOBODY_WORDS)
    expect(banner).toHaveAttribute('role', 'status')
    expect(within(dialog).queryByText('Nobody is on the list yet, so nobody can page this speaker.')).toBeNull()
    const ask = asked(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(ask).toHaveBeenCalledWith(EMPTY_ASK)
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    ask.mockReturnValue(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls)).toEqual([])
    expect(ask).toHaveBeenCalledTimes(2)
  })

  it('does not claim to know a speaker that was never sent to, and asks once before replacing what it holds', async () => {
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ state: '', pushed_at: null }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name: string }[] }).allow }),
    })
    const dialog = await open()
    expect(await within(dialog).findByText(CANNOT_READ_WORDS)).toBeInTheDocument()
    expect(within(dialog).getByText('Not sent to the speaker yet.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/Nobody is on the list yet/)).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    const ask = asked(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(ask).toHaveBeenCalledTimes(1)
    expect(String(ask.mock.calls[0][0])).toContain(CANNOT_READ_WORDS)
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    ask.mockReturnValue(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls)).toHaveLength(3)
    expect(within(dialog).queryByText(CANNOT_READ_WORDS)).toBeNull()         // it has been sent now
  })

  it('asks before closing with changes, by Done, Escape and a click outside, and not when nothing changed', async () => {
    setup([SPEAKER], { [`GET ${PATH}`]: list({ allow: [{ number: '101', name: '' }] }) })
    let dialog = await open()
    const ask = asked(false)
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Done' }))      // nothing changed: closes without asking
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(ask).not.toHaveBeenCalled()
    dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove 101' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    await userEvent.keyboard('{Escape}')
    fireEvent.mouseDown(dialog.parentElement!)
    expect(ask).toHaveBeenCalledTimes(3)
    expect(ask).toHaveBeenCalledWith(CLOSE_ASK)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    ask.mockReturnValue(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('switches editing off and says Saving… while it saves, and keeps what the answer does not decide', async () => {
    let release: (v: PagingList) => void = () => {}
    const pending = new Promise<PagingList>((res) => { release = res })
    setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '101', name: '' }] }),
      [`PUT ${PATH}`]: () => pending,
    })
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove 101' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    asked(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    const saving = await within(dialog).findByRole('button', { name: 'Saving…' })
    expect(saving).toBeDisabled()
    for (const name of [/^Remove /, 'Add person', 'Allow everyone in this phone system', 'Add number']) for (const b of within(dialog).getAllByRole('button', { name })) expect(b).toBeDisabled()
    expect(within(dialog).getByLabelText('Or a number')).toBeDisabled()
    expect(within(dialog).getByLabelText('Name (optional)')).toBeDisabled()
    expect(within(dialog).getByLabelText('Person')).toBeDisabled()
    release(list({ allow: [{ number: '100', name: 'Ada Front' }, { number: '101', name: 'Ben Office' }, { number: '102', name: 'Cy New' }] }))
    expect(await within(dialog).findByText(SAVED_WORDS)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(within(dialog).getByLabelText('Or a number')).toBeEnabled()
  })

  it('follows what the API says about who may and what is unavailable', async () => {
    const { unmount } = setup([SPEAKER], { [`GET ${PATH}`]: list({ allow: [{ number: '101', name: '' }], can_edit: false, unavailable: { code: 'no_gdms', detail: 'PhotonVox is not connected to Grandstream\'s device management yet. Ask Photon.' } }) })
    let dialog = await open()
    expect(await within(dialog).findByText(/not connected to Grandstream/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Remove 101' })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Add number' })).toBeDisabled()
    unmount()
    setup([SPEAKER], { [`GET ${PATH}`]: list({ can_edit: false }) })
    dialog = await open()
    expect(await within(dialog).findByText('Your role can look at this list but not change it.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('offers door stations and paging groups as quick adds, and hides one already on the list', async () => {
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '161', name: 'Annex door' }], suggest: [{ number: '160', name: 'Front door', kind: 'door' }, { number: '161', name: 'Annex door', kind: 'door' }, { number: '290', name: 'Warehouse', kind: 'page' }] }),
      [`PUT ${PATH}`]: (body: unknown) => list({ allow: (body as { allow: { number: string; name: string }[] }).allow }),
    })
    const dialog = await open()
    expect(await within(dialog).findByRole('button', { name: 'Front door (160)' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Annex door (161)' })).toBeNull()
    expect(within(rowOf(dialog, '161')).queryByText(NOT_IN_SYSTEM)).toBeNull()               // a door is in the phone system
    await userEvent.click(within(dialog).getByRole('button', { name: 'Warehouse (290)' }))
    expect(within(rowOf(dialog, '290')).getByText('Warehouse')).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Warehouse (290)' })).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await within(dialog).findByText(SAVED_WORDS)
    expect(putBody(calls).map((a) => a.number)).toEqual(['161', '290'])
  })

  it('says plainly when the list was saved but not sent, and sends it again on Try again', async () => {
    let state: PagingList = list({ allow: [{ number: '101', name: 'Ben Office' }] })
    const { calls } = setup([SPEAKER], {
      [`GET ${PATH}`]: () => state,
      [`PUT ${PATH}`]: () => { state = list({ allow: [{ number: '101', name: 'Ben Office' }, { number: '100', name: 'Ada Front' }], state: 'failed', detail: 'Grandstream did not accept the list. Try again in a minute.' }); return state },
      [`POST ${PATH}/push`]: () => { state = { ...state, state: 'pushed', detail: '', pushed_at: NOW() }; return state },
    })
    const dialog = await open()
    await userEvent.selectOptions(await within(dialog).findByLabelText('Person'), '100')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add person' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText('Grandstream did not accept the list. Try again in a minute.')).toBeInTheDocument()
    expect(within(dialog).queryByText(SAVED_WORDS)).toBeNull()
    expect(within(dialog).getByText('Not sent')).toBeInTheDocument()
    expect(within(rowOf(dialog, '100')).getByText('Ada Front')).toBeInTheDocument()            // the list is kept
    await userEvent.click(within(dialog).getByRole('button', { name: 'Try again' }))
    expect(await within(dialog).findByText(SAVED_WORDS)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path === `${PATH}/push`)).toBe(true)
    expect(within(dialog).queryByRole('button', { name: 'Try again' })).toBeNull()
  })

  it('shows a refusal of the save, and of Try again, as the API’s sentence, and marks the row the API names', async () => {
    let n = 0
    setup([SPEAKER], {
      [`GET ${PATH}`]: list({ allow: [{ number: '101', name: '' }, { number: '102', name: '' }], state: 'failed', detail: 'It was not sent.' }),
      [`PUT ${PATH}`]: () => (++n === 1 ? refuse(422, '102 is on the list twice.', { code: 'duplicate', index: 1 }) : refuse(422, 'The list can hold up to 150 numbers.')),
      [`POST ${PATH}/push`]: () => refuse(409, 'This phone is not a paging speaker.'),
    })
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Try again' }))
    expect(await within(dialog).findByText('This phone is not a paging speaker.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove 101' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove 102' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow everyone in this phone system' }))
    asked(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText('102 is on the list twice.')).toBeInTheDocument()
    expect(within(rowOf(dialog, '101')).getByText('102 is on the list twice.')).toBeInTheDocument()   // the row the API names (the second, from 0) has it
    expect(within(rowOf(dialog, '100')).queryByRole('alert')).toBeNull()
    expect(within(dialog).getAllByRole('alert')).toHaveLength(1)                              // and there is no general line besides
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText('The list can hold up to 150 numbers.')).toBeInTheDocument()
    expect(within(dialog).queryByText('102 is on the list twice.')).toBeNull()
  })

  it('marks a row whose number the speaker could not match', async () => {
    setup([SPEAKER], { [`GET ${PATH}`]: list({ allow: [{ number: '1', name: '' }] }) })
    const dialog = await open()
    expect(await within(rowOf(dialog, '1')).findByText(NUMBER_WORDS)).toBeInTheDocument()
  })

  it('says when the list cannot be read or the phone has none, and closes', async () => {
    const { unmount } = setup([SPEAKER], { [`GET ${PATH}`]: () => refuse(404, 'That phone was not found.') })
    let dialog = await open()
    expect(await within(dialog).findByText('That phone was not found.')).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Save' })).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    unmount()
    setup([SPEAKER], { [`GET ${PATH}`]: list({ supported: false }) })
    dialog = await open()
    expect(await within(dialog).findByText(/no list of who can page it/)).toBeInTheDocument()
    expect(within(dialog).queryByText(BLOCKED_WORDS)).toBeNull()
  })

  it('checks a typed number the way the server does', () => {
    expect(numberProblem(' 101 ', [])).toBe('')
    for (const ok of ['10', '+12', '*7', '*72', '123456789012345', '+123456789012345', '*12345678901234']) expect(numberProblem(ok, []), ok).toBe('')
    for (const bad of ['1', '+', '*', '+1 724', '12ab', '**7', '1234567890123456', '*1234567890123456', '+1234567890123456']) expect(numberProblem(bad, []), bad).toBe(NUMBER_WORDS)
    expect(numberProblem('101', [{ number: '101', name: '' }])).toBe('That number is already on the list.')
    expect(numberProblem('99', Array.from({ length: 150 }, (_, i) => ({ number: `1${i}`, name: '' })))).toBe('The list can hold up to 150 numbers.')
    expect(numberProblem('99', Array.from({ length: 5 }, (_, i) => ({ number: `1${i}`, name: '' })), 5)).toBe('The list can hold up to 5 numbers.')
  })
})
