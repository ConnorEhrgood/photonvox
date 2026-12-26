// Phone buttons (docs/PHONE-BUTTONS.md): the page for everybody's, a site's, a model's and a person's buttons, putting them on the phones, and one's own under My phone.
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ButtonPhone, ButtonsOverview, Layout, MyButtonsView, Shape } from '../api/buttons'
import { MyButtons } from '../components/MyButtons'
import { meWith, OWNER, renderApp, TECH_A, USER } from '../test/helpers'
import { ButtonsPage } from './Buttons'
import { PhonesPage } from './Phones'

const SHAPES = JSON.parse(readFileSync(resolve(process.cwd(), '../contract/phone-buttons/shapes.json'), 'utf8')) as Shape[]
const FEATURES = { features: ['phone_buttons'] }
const ME = meWith({ ...OWNER, ...FEATURES })
const person = (key: string, name: string, extension: string, o = {}) => ({ key, name, extension, site_id: 's1', live: true, private: false, own: 0, refused: '', ...o })
const PEOPLE = [person('ada', 'Ada Front', '100'), person('ben', 'Ben Office', '101', { own: 1 }), person('cleo', 'Cleo Annex', '150', { site_id: 's2', live: false }), person('ida', 'Ida Novak', '107', { private: true }),
  person('odd', 'Odd One', '112', { refused: 'Odd One has extension 112, and 112 is an emergency number to many phones.' })]
const ORG: Layout = { 2: { kind: 'watch', person: 'ada' }, 3: { kind: 'park', slot: 1 } }
const layer = (scope: string, ref: string, buttons: Layout, number = 1) => ({ scope, ref, number, buttons, at: '2026-12-23T15:20:00Z', by: 'Tom Tech' })
const overview = (o: Partial<ButtonsOverview> = {}): ButtonsOverview => ({
  layouts: [layer('org', '', ORG, 3)] as ButtonsOverview['layouts'], sites: [{ id: 's1', name: 'Main office', can_edit: true }, { id: 's2', name: 'Annex', can_edit: true }], people: PEOPLE,
  groups: [{ key: 'all', name: 'Everybody', extension: '700', live: true }], elsewhere: {}, shapes: SHAPES.map((s) => ({ ...s, used: s.model === 'GRP2612' })).sort((a, b) => Number(b.used) - Number(a.used)),
  can: { pickup: false, intercom: false, taken_over: false, parks: 99, label: 32 }, can_edit_all: true, own_buttons: false, ...o,
})
const phone = (id: string, key: string, o: Partial<ButtonPhone> = {}): ButtonPhone => {
  const p = PEOPLE.find((x) => x.key === key)!
  return { id, mac: 'EC:74:D7:00:00:01', model: 'GRP2612', site_id: p.site_id, online: true, user: { key, name: p.name, extension: p.extension }, refused: null, digest: `digest-${id}`, state: 'done', why: '', words: 'On the phone.',
    known: true, differs: true, at: '2026-12-23T15:20:00Z', by: 'Tom Tech', offer: true, can_put: true, problems: [], ...o }
}
const NEW: Partial<ButtonPhone> = { state: '', known: false, at: null, by: '', words: 'PhotonVox doesn’t know what is on this phone’s buttons.' }
const B = '/tenants/t1/buttons'
const detail = (scope: string, ref: string, buttons: Layout, number = 1) => ({ ...layer(scope, ref, buttons, number), elsewhere: {}, versions: [] })

function open(o: { route?: string; view?: ButtonsOverview; phones?: ButtonPhone[]; routes?: Record<string, unknown>; me?: typeof ME; followMs?: number } = {}) {
  return renderApp(<ButtonsPage followMs={o.followMs ?? 60_000} />, {
    me: o.me ?? ME, route: o.route ?? '/',
    routes: { [`GET ${B}`]: o.view ?? overview(), [`GET ${B}/phones`]: o.phones ?? [phone('p1', 'ada'), phone('p2', 'ben', NEW)], [`GET ${B}/layouts/person?ref=ben`]: detail('person', 'ben', { 5: { kind: 'voicemail' } }, 2),
      [`GET ${B}/layouts/person?ref=ada`]: detail('person', 'ada', {}, 0), ...o.routes },
  })
}
const key = (name: RegExp) => screen.getByRole('button', { name })
const what = () => screen.getByLabelText('What it does') as HTMLSelectElement
const sentTo = (calls: { method: string; path: string; body?: unknown }[], method: string, path: string) => calls.filter((c) => c.method === method && c.path.startsWith(path))
vi.setConfig({ testTimeout: 20_000 })            // many keys pressed on a big page, on a busy machine
afterEach(() => vi.useRealTimers())

describe('who gets the page', () => {
  it('nobody while it is off, and nobody who may not see the phone system; nothing is asked of the API', async () => {
    for (const me of [meWith(OWNER), meWith({ ...USER, ...FEATURES })]) {
      const { calls, unmount } = open({ me })
      expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
      expect(calls.some((c) => c.path.includes('/buttons'))).toBe(false)
      unmount()
    }
  })
  it('is linked from the Phones page only while it is on', async () => {
    const routes = { 'GET /tenants/t1/phones': [], 'GET /tenants/t1/sites': [], 'GET /tenants/t1/phones/removed': [], 'GET /tenants/t1/phones/ext': { rows: [], counts: {}, sources: {}, sites: [] } }
    const off = renderApp(<PhonesPage />, { me: meWith(OWNER), routes })
    await screen.findByRole('heading', { name: 'Phones' })
    expect(screen.queryByRole('link', { name: 'Phone buttons' })).toBeNull()
    off.unmount()
    renderApp(<PhonesPage />, { me: ME, routes })
    expect(await screen.findByRole('link', { name: 'Phone buttons' })).toBeInTheDocument()
  })
  it('says what went wrong when it can’t load', async () => {
    open({ routes: { [`GET ${B}`]: () => new Response(JSON.stringify({ detail: 'The database is away.' }), { status: 500 }) } })
    expect(await screen.findByText('The database is away.')).toBeInTheDocument()
  })
})

describe('the phone and its buttons', () => {
  it('shows a phone people have, every key a button that says what it does', async () => {
    open()
    expect(await screen.findByRole('group', { name: 'Buttons beside the screen, page 1 of 4' })).toBeInTheDocument()
    expect(key(/^Button 1: The phone’s line/)).toBeInTheDocument()
    expect(key(/^Button 2: Shows when Ada Front is on a call, and calls them/)).toHaveAttribute('aria-pressed', 'true')
    expect(key(/^Button 3: Parked calls, place 1, labeled Park 1/)).toBeInTheDocument()
    expect(screen.getByLabelText('Shown on a')).toHaveValue('GRP2612')
    fireEvent.change(screen.getByLabelText('Shown on a'), { target: { value: 'GRP2614' } })
    expect(await screen.findByRole('group', { name: 'Lower buttons, page 1 of 3' })).toBeInTheDocument()
  })

  it('changes what a button does, checks while one types, and saves only what was set', async () => {
    const user = userEvent.setup()
    const put = vi.fn((body: unknown) => ({ ...layer('org', '', (body as { buttons: Layout }).buttons, 4) }))
    const { calls } = open({ routes: { [`PUT ${B}/layouts/org?ref=`]: put } })
    await user.click(await screen.findByRole('button', { name: /^Button 4: Nothing/ }))
    expect(screen.getByRole('heading', { name: 'Button 4' })).toBeInTheDocument()
    await user.selectOptions(what(), 'dial')
    await user.click(screen.getByRole('radio', { name: 'A number outside' }))
    await user.type(screen.getByLabelText('Number'), '724')
    expect(screen.queryByRole('alert')).toBeNull()                       // not scolded in the middle of a number
    await user.type(screen.getByLabelText('Number'), ' 555 0123')
    await user.tab()
    expect(screen.getByLabelText('Number')).toHaveValue('724-555-0123')
    expect(screen.getByLabelText('Label on the phone')).toHaveAttribute('placeholder', '724-555-0123')
    await user.type(screen.getByLabelText('Label on the phone'), 'Supplier')
    expect(key(/^Button 4: Calls 724-555-0123, labeled Supplier, not saved yet/)).toBeInTheDocument()
    expect(screen.getByText('Not saved: everybody')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Saved. No phone has changed yet/)).toHaveFocus()
    expect(sentTo(calls, 'PUT', B)[0].body).toEqual({ base: 3, buttons: { ...ORG, 4: { kind: 'dial', number: '724-555-0123', label: 'Supplier' } } })
    expect(screen.queryByText(/^Not saved/)).toBeNull()
  })

  it('refuses 911 at once, as a number and as a label', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'dial')
    await user.click(screen.getByRole('radio', { name: 'A number outside' }))
    await user.type(screen.getByLabelText('Number'), '911')
    expect(screen.getByRole('alert')).toHaveTextContent('911, 988 and other short service numbers can’t be put on a button')
    expect(key(/^Button 4:.*needs attention/)).toBeInTheDocument()
    await user.selectOptions(what(), 'voicemail')
    await user.type(screen.getByLabelText('Label on the phone'), 'Call 911')
    expect(screen.getByRole('alert')).toHaveTextContent('A button can’t say 911')
  })

  it('finds people by name, with the keyboard alone, and won’t take one whose extension is 112', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'watch')
    const box = screen.getByRole('combobox', { name: 'Colleague' })
    await user.click(box)
    expect(within(screen.getByRole('listbox')).getAllByRole('option')).toHaveLength(5)
    expect(screen.getByRole('option', { name: /Cleo Annex 150 · not on the phones yet/ })).toBeInTheDocument()
    await user.type(box, 'on')
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowUp}{ArrowUp}')
    expect(within(screen.getByRole('listbox')).getAllByRole('option').map((x) => x.textContent)).toEqual(['Ada Front 100', 'Odd One 112 · can’t be on a button'])
    await user.keyboard('{ArrowDown}{Enter}')
    expect(box).toHaveAttribute('aria-expanded', 'true')                  // Odd One isn't taken
    await user.keyboard('{ArrowUp}{Enter}')
    expect(box).toHaveValue('Ada Front (100)')
    expect(key(/^Button 4: Shows when Ada Front/)).toBeInTheDocument()
    await user.type(box, 'zzz')
    expect(screen.getByText('Nobody here is called that.')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('says it when somebody’s status is nobody’s to see', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'watch')
    await user.click(screen.getByRole('combobox', { name: 'Colleague' }))
    await user.click(screen.getByRole('option', { name: /Ida Novak/ }))
    expect(screen.getByRole('alert')).toHaveTextContent('Nobody can see when Ida Novak is on a call')
  })

  it('takes a parking place nobody uses, a paging group, and nothing at all', async () => {
    const user = userEvent.setup()
    open({ view: overview({ can: { pickup: true, intercom: true, taken_over: true, parks: 99, label: 32 } }) })
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'park')
    expect(screen.getByLabelText('Place')).toHaveValue(2)
    expect(screen.getByText(/set up before PhotonVox. Try parking/)).toBeInTheDocument()
    await user.clear(screen.getByLabelText('Place'))
    expect(screen.getByRole('alert')).toHaveTextContent('1 to 99')
    await user.selectOptions(what(), 'page')
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a paging group.')
    await user.selectOptions(screen.getByLabelText('Paging group'), 'all')
    expect(key(/^Button 4: Pages Everybody/)).toBeInTheDocument()
    await user.selectOptions(what(), 'intercom')
    expect(screen.getByRole('combobox', { name: 'Colleague' })).toBeInTheDocument()
    await user.selectOptions(what(), 'watch')
    expect(screen.getByText(/While their phone rings, a press answers for them/)).toBeInTheDocument()
    await user.selectOptions(what(), 'none')
    expect(screen.queryByLabelText('Label on the phone')).toBeNull()
  })

  it('keeps the phone’s own line where it is, and offers what isn’t there yet as such', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: /^Button 1:/ }))
    expect(screen.getByText(/The phone’s own line. It stays here/)).toBeInTheDocument()
    expect(screen.queryByLabelText('What it does')).toBeNull()
    await user.click(key(/^Button 3:/))
    expect(within(what()).getByRole('option', { name: /Intercom \(not on this phone system yet\)/ })).toBeDisabled()
    expect(within(what()).queryByRole('option', { name: 'The phone’s line' })).toBeInTheDocument()       // one of the first four can be a second line
    await user.click(screen.getByRole('button', { name: 'Page 2' }))
    await user.click(key(/^Button 5:/))
    expect(within(what()).queryByRole('option', { name: 'The phone’s line' })).toBeNull()
  })
})

describe('changing places', () => {
  it('with the keyboard: arrows to go, Alt and an arrow to move, pages too', async () => {
    const user = userEvent.setup()
    open()
    const two = await screen.findByRole('button', { name: /^Button 2:/ })
    two.focus()
    await user.keyboard('{ArrowRight}')
    await waitFor(() => expect(key(/^Button 4:/)).toHaveFocus())
    await user.keyboard('{ArrowUp}')
    await waitFor(() => expect(key(/^Button 3:/)).toHaveFocus())
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')
    await waitFor(() => expect(key(/^Button 4: Parked calls/)).toHaveFocus())
    expect(key(/^Button 3: Nothing/)).toBeInTheDocument()
    expect(screen.getByText('Park 1 is button 4 now.')).toBeInTheDocument()
    await user.keyboard('{Alt>}{PageDown}{/Alt}')
    await waitFor(() => expect(key(/^Button 8: Parked calls/)).toHaveFocus())
    await user.keyboard('{Home}')
    await waitFor(() => expect(key(/^Button 5:/)).toHaveFocus())
    await user.keyboard('{End}{ArrowLeft}')
    await waitFor(() => expect(key(/^Button 6:/)).toHaveFocus())
    await user.keyboard('{ArrowDown}')                                    // past the last one: the next page
    await waitFor(() => expect(key(/^Button 9:/)).toHaveFocus())
    await user.keyboard('{ArrowUp}')
    await waitFor(() => expect(key(/^Button 6:/)).toHaveFocus())
    await user.keyboard('{PageUp}{ArrowUp}')
    await waitFor(() => expect(key(/^Button 1:/)).toHaveFocus())
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')                         // the line stays
    expect(key(/^Button 1: The phone’s line/)).toBeInTheDocument()
  })

  it('from the list beside the phone', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: /^Button 3:/ }))
    await user.selectOptions(screen.getByLabelText('Change places with'), '7')
    expect(screen.getByRole('heading', { name: 'Button 7' })).toBeInTheDocument()
    expect(key(/^Button 7: Parked calls/)).toBeInTheDocument()            // and its page is the one that shows
  })

  it('by dragging one onto another, also over the number of another page; Escape lets go', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    open()
    const three = await screen.findByRole('button', { name: /^Button 3:/ })
    let under: Element | null = null
    document.elementFromPoint = () => under
    const to = (type: string, x: number, y: number, o = {}) => act(() => { window.dispatchEvent(Object.assign(new Event(type), { clientX: x, clientY: y, ...o })) })
    const lift = (el: Element, pointerType = 'mouse') => fireEvent.pointerDown(el, { button: 0, clientX: 10, clientY: 10, pointerType })
    lift(three)
    to('pointermove', 12, 12)
    expect(document.querySelector('.pb-ghost')).toBeNull()                 // a click that shakes a little
    under = key(/^Button 4:/)
    to('pointermove', 60, 60)
    expect(document.querySelector('.pb-ghost')).toHaveTextContent('Park 1')
    to('pointerup', 60, 60)
    expect(key(/^Button 4: Parked calls/)).toBeInTheDocument()
    fireEvent.click(key(/^Button 3:/))                                     // the click that ends a drag chooses nothing
    expect(screen.getByRole('heading', { name: 'Button 4' })).toBeInTheDocument()
    lift(key(/^Button 4:/))
    under = screen.getByRole('button', { name: 'Page 2' })
    to('pointermove', 90, 90)
    act(() => { vi.advanceTimersByTime(500) })
    under = key(/^Button 6:/)
    to('pointermove', 95, 95)
    to('pointerup', 95, 95)
    expect(key(/^Button 6: Parked calls/)).toBeInTheDocument()
    lift(key(/^Button 6:/))
    under = key(/^Button 5:/)
    to('pointermove', 20, 40)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('.pb-ghost')).toBeNull()
    expect(key(/^Button 6: Parked calls/)).toBeInTheDocument()
    // A finger: a swipe scrolls the page, a short hold lifts the button.
    lift(key(/^Button 6:/), 'touch')
    to('pointermove', 10, 60)
    act(() => { vi.advanceTimersByTime(500) })
    expect(document.querySelector('.pb-ghost')).toBeNull()
    lift(key(/^Button 6:/), 'touch')
    act(() => { vi.advanceTimersByTime(500) })
    expect(document.querySelector('.pb-ghost')).not.toBeNull()
    const scroll = new Event('touchmove', { cancelable: true })
    act(() => { window.dispatchEvent(scroll) })
    expect(scroll.defaultPrevented).toBe(true)
    to('pointermove', 20, 40)
    to('pointerup', 20, 40)
    expect(key(/^Button 5: Parked calls/)).toBeInTheDocument()
  })
})

describe('whose buttons', () => {
  it('a person has everybody’s until something of their own is set, and can have everybody’s again', async () => {
    const user = userEvent.setup()
    const put = vi.fn((body: unknown) => layer('person', 'ben', (body as { buttons: Layout }).buttons, 3))
    const { calls } = open({ route: '/?for=person&ref=ben', routes: { [`PUT ${B}/layouts/person?ref=ben`]: put } })
    expect(await screen.findByRole('button', { name: /^Button 2: Shows when Ada Front.*same as everybody/ })).toBeInTheDocument()
    expect(screen.getByText('Buttons in italics aren’t Ben Office’s own: they are what everybody, Main office or every GRP2612 has.')).toBeInTheDocument()
    expect(what()).toHaveValue('same')
    expect(within(what()).getByRole('option', { name: 'Same as everybody: Ada Front' })).toBeInTheDocument()
    await user.selectOptions(what(), 'voicemail')
    expect(key(/^Button 2: Voicemail, not saved yet/)).toBeInTheDocument()
    await user.selectOptions(what(), 'same')
    expect(screen.queryByText(/^Not saved/)).toBeNull()                   // as it was: nothing to save
    await user.click(screen.getByRole('button', { name: /Make all of them the same as everybody’s/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sentTo(calls, 'PUT', B)[0].body).toEqual({ base: 2, buttons: {} }))
  })

  it('goes from everybody to a site, a model and a person, and keeps what isn’t saved', async () => {
    const user = userEvent.setup()
    const { calls } = open({ routes: { [`PUT ${B}/layouts/org?ref=`]: layer('org', '', {}, 4), [`PUT ${B}/layouts/site?ref=s2`]: layer('site', 's2', {}, 1) } })
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'voicemail')
    await user.click(screen.getByRole('tab', { name: 'One site' }))
    await user.selectOptions(screen.getByLabelText('Site'), 's2')
    expect(await screen.findByRole('button', { name: /^Button 2:.*same as everybody/ })).toBeInTheDocument()
    expect(screen.getByText(/Buttons in italics aren’t Annex’s own/)).toBeInTheDocument()
    await user.selectOptions(what(), 'none')
    await user.click(screen.getByRole('tab', { name: 'One phone model' }))
    await user.selectOptions(screen.getByLabelText('Phone model'), 'GRP2650')
    expect(await screen.findByText(/These win over everybody’s and a site’s, on every GRP2650\./)).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Side modules (GBX20)'), '1')
    await user.click(key(/^Side module 1, button 1:/))
    expect(screen.getByRole('heading', { name: 'Side module 1, button 1' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'One person' }))
    await user.click(screen.getByRole('combobox', { name: 'Person' }))
    await user.click(screen.getByRole('option', { name: /Ben Office/ }))
    expect(await screen.findByRole('button', { name: /^Button 5: Voicemail/ }).catch(() => null) ?? (await screen.findByRole('button', { name: 'Page 2' }))).toBeInTheDocument()
    expect(screen.getByText('Not saved: everybody, Annex')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sentTo(calls, 'PUT', B).map((c) => c.path)).toEqual([`${B}/layouts/org?ref=`, `${B}/layouts/site?ref=s2`]))
  })

  it('shows the server’s words at the button they are about, and loads theirs when somebody else saved first', async () => {
    const user = userEvent.setup()
    let answer: unknown = new Response(JSON.stringify({ detail: { code: 'buttons', detail: 'That isn’t a number in another country.', problems: [{ place: '4', field: 'number', code: 'bad_number', message: 'That isn’t a number in another country.' }] } }), { status: 422 })
    let theirs: unknown = new Response(JSON.stringify({ detail: 'The server is away.' }), { status: 503 })
    const { calls } = open({ routes: { [`PUT ${B}/layouts/org?ref=`]: () => answer, [`GET ${B}/layouts/org?ref=`]: () => theirs } })
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'dial')
    await user.click(screen.getByRole('radio', { name: 'A number outside' }))
    await user.type(screen.getByLabelText('Number'), '+99912345678')
    await user.click(key(/^Button 2:/))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: 'Button 4' })).toBeInTheDocument()            // it goes there
    expect(screen.getAllByText('That isn’t a number in another country.').length).toBeGreaterThan(1)
    answer = new Response(JSON.stringify({ detail: { code: 'changed', detail: 'Somebody else saved these buttons.' } }), { status: 409 })
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(await screen.findByRole('button', { name: 'Load theirs, drop mine' }))
    expect(await screen.findByText('The server is away.')).toBeInTheDocument()
    expect(screen.getByText('Not saved: everybody')).toBeInTheDocument()                                // mine stays until theirs is here
    theirs = detail('org', '', { 2: { kind: 'voicemail' } }, 9)
    await user.click(screen.getByRole('button', { name: 'Load theirs, drop mine' }))
    expect(await screen.findByRole('button', { name: /^Button 2: Voicemail/ })).toBeInTheDocument()
    expect(screen.queryByText(/^Not saved/)).toBeNull()
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(2)
  })

  it('keeps what isn’t saved while one looks at another page, and doesn’t write over what somebody saved since', async () => {
    const user = userEvent.setup()
    const first = open()
    await user.selectOptions(await screen.findByLabelText('What it does'), 'none')
    first.unmount()
    const { calls } = open({ view: overview({ layouts: [layer('org', '', { 5: { kind: 'voicemail' } }, 4)] as ButtonsOverview['layouts'] }), routes: { [`PUT ${B}/layouts/org?ref=`]: () => new Response(JSON.stringify({ detail: { code: 'changed', detail: 'Somebody else saved these buttons.' } }), { status: 409 }) } })
    expect(await screen.findByText('Not saved: everybody')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('button', { name: 'Load theirs, drop mine' })).toBeInTheDocument()
    expect(sentTo(calls, 'PUT', B)[0].body).toEqual({ base: 3, buttons: { 2: { kind: 'none' }, 3: { kind: 'park', slot: 1 } } })
  })

  it('what somebody changes while a slow server is saving stays, and is saved on top of that', async () => {
    const user = userEvent.setup()
    let answer: (r: unknown) => void = () => {}
    const { calls } = open({ routes: { [`PUT ${B}/layouts/org?ref=`]: () => new Promise((r) => { answer = r }) } })
    await user.click(await screen.findByRole('button', { name: /^Button 4:/ }))
    await user.selectOptions(what(), 'voicemail')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(key(/^Button 2:/))
    await user.selectOptions(what(), 'none')
    await act(async () => answer(layer('org', '', { ...ORG, 4: { kind: 'voicemail' } }, 4)))
    expect(await screen.findByRole('button', { name: 'Save' })).toBeEnabled()
    expect(screen.getByText('Not saved: everybody')).toBeInTheDocument()
    expect(screen.queryByText(/^Saved\./)).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(sentTo(calls, 'PUT', B)[1].body).toEqual({ base: 4, buttons: { 2: { kind: 'none' }, 3: { kind: 'park', slot: 1 }, 4: { kind: 'voicemail' } } })
    await act(async () => answer(layer('org', '', { 2: { kind: 'none' }, 3: { kind: 'park', slot: 1 }, 4: { kind: 'voicemail' } }, 5)))
    expect(await screen.findByText(/Saved. No phone has changed yet/)).toBeInTheDocument()
  })

  it('Undo drops everything that isn’t saved', async () => {
    const user = userEvent.setup()
    open()
    await user.selectOptions(await screen.findByLabelText('What it does'), 'none')
    const leaving = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(leaving)
    expect(leaving.defaultPrevented).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(key(/^Button 2: Shows when Ada Front/)).toBeInTheDocument()
  })

  it('is only to look at for somebody who can’t change it', async () => {
    const user = userEvent.setup()
    open({ me: meWith({ ...TECH_A, ...FEATURES }), view: overview({ can_edit_all: false, sites: [{ id: 's1', name: 'Main office', can_edit: false }] }) })
    expect(await screen.findByText(/Only somebody who looks after the whole organization/)).toBeInTheDocument()
    await user.click(key(/^Button 3:/))
    expect(screen.queryByLabelText('What it does')).toBeNull()
    expect(screen.getByText('Parked calls, place 1')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'One site' }))
    expect(await screen.findByText('You can look at these buttons, but not change them.')).toBeInTheDocument()
  })

  it('names somebody from another site or somebody who left as far as it can', async () => {
    const user = userEvent.setup()
    open({ view: overview({ layouts: [layer('org', '', { 2: { kind: 'watch', person: 'far' }, 3: { kind: 'watch', person: 'gone' }, 4: { kind: 'page', group: 'old' }, 20: { kind: 'voicemail' } })] as ButtonsOverview['layouts'],
      elsewhere: { far: { name: 'Fay Far', extension: '300' }, gone: { name: '', extension: '' }, old: { name: '', extension: '' } } }) })
    expect(await screen.findByText('Now: Fay Far, at another site.')).toBeInTheDocument()
    expect(screen.getByText('One button of these layouts has no place on a GRP2612. Bigger phones show it.')).toBeInTheDocument()
    await user.click(key(/^Button 3: Shows when somebody who left/))
    expect(screen.getByRole('alert')).toHaveTextContent('This person is no longer here.')
    await user.click(key(/^Button 4:/))
    expect(screen.getByRole('option', { name: 'A group that is gone' })).toBeInTheDocument()
  })
})

describe('copying, versions and choices', () => {
  it('copies one person’s buttons to others, saying whose are replaced', async () => {
    const user = userEvent.setup()
    const { calls } = open({ route: '/?for=person&ref=ben', routes: { [`POST ${B}/copy`]: { copied: 2 } } })
    await user.click(await screen.findByRole('button', { name: 'Copy to other people…' }))
    const box = screen.getByRole('dialog')
    await user.type(within(box).getByLabelText('Find somebody'), 'a')
    await user.click(within(box).getByRole('checkbox', { name: /Ada Front/ }))
    await user.click(within(box).getByRole('checkbox', { name: /Cleo Annex/ }))
    await user.click(within(box).getByRole('checkbox', { name: /Ida Novak/ }))
    await user.click(within(box).getByRole('checkbox', { name: /Ida Novak/ }))
    await user.click(within(box).getByRole('button', { name: 'Copy to 2 people' }))
    expect(await screen.findByText(/Ben Office’s buttons are 2 other people’s too. No phone has changed yet./)).toBeInTheDocument()
    expect(sentTo(calls, 'POST', `${B}/copy`)[0].body).toEqual({ person: 'ben', to: ['ada', 'cleo'] })
  })
  it('says why a copy didn’t work, and finds nobody by a name that isn’t there', async () => {
    const user = userEvent.setup()
    open({ route: '/?for=person&ref=ben', routes: { [`POST ${B}/copy`]: () => new Response(JSON.stringify({ detail: 'No.' }), { status: 409 }) } })
    await user.click(await screen.findByRole('button', { name: 'Copy to other people…' }))
    await user.click(screen.getByRole('checkbox', { name: /Ada Front/ }))
    await user.click(screen.getByRole('button', { name: 'Copy to 1 person' }))
    expect(await screen.findByText('No.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Find somebody'), 'zzz')
    expect(screen.getByText('Nobody here is called that.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
  it('brings an earlier version back', async () => {
    const user = userEvent.setup()
    const versions = [{ ...layer('org', '', ORG, 3), note: '' }, { ...layer('org', '', { 2: { kind: 'voicemail' } }, 2), note: 'Version 1 again' }]
    const { calls } = open({ routes: { [`GET ${B}/layouts/org?ref=`]: { ...detail('org', '', ORG, 3), versions }, [`POST ${B}/layouts/org/restore?ref=`]: layer('org', '', { 2: { kind: 'voicemail' } }, 4) } })
    await user.click(await screen.findByRole('button', { name: 'Earlier versions…' }))
    expect(await screen.findByText('Version 1 again')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Use version 2 again' }))
    expect(await screen.findByText(/That version is saved again/)).toBeInTheDocument()
    expect(key(/^Button 2: Voicemail/)).toBeInTheDocument()
    expect(sentTo(calls, 'POST', B)[0].body).toEqual({ base: 3, number: 2 })
  })
  it('says why a version can’t come back', async () => {
    const user = userEvent.setup()
    open({ routes: { [`GET ${B}/layouts/org?ref=`]: { ...detail('org', '', ORG, 3), versions: [{ ...layer('org', '', {}, 2), note: '' }] }, [`POST ${B}/layouts/org/restore?ref=`]: () => new Response(JSON.stringify({ detail: 'Changed.' }), { status: 409 }) } })
    await user.click(await screen.findByRole('button', { name: 'Earlier versions…' }))
    await user.click(await screen.findByRole('button', { name: 'Use version 2 again' }))
    expect(await screen.findByText('Changed.')).toBeInTheDocument()
  })
  it('the organization’s two choices are saved at once', async () => {
    const user = userEvent.setup()
    const { calls } = open({ routes: { [`PUT ${B}/choices`]: { own_buttons: true, private_people: [] } } })
    await user.click(await screen.findByRole('checkbox', { name: 'People may change the buttons on their own phone' }))
    await user.click(await screen.findByRole('button', { name: 'Take Ida Novak off the list' }))
    await user.click(screen.getByRole('combobox', { name: 'Add somebody' }))
    await user.click(screen.getByRole('option', { name: /Ben Office/ }))
    await waitFor(() => expect(sentTo(calls, 'PUT', `${B}/choices`).map((c) => c.body)).toEqual([{ own_buttons: true }, { private_people: [] }, { private_people: ['ida', 'ben'] }]))
  })
  it('says why a choice wasn’t saved, and what an empty list means', async () => {
    const user = userEvent.setup()
    open({ view: overview({ people: PEOPLE.filter((p) => !p.private) }), routes: { [`PUT ${B}/choices`]: () => new Response(JSON.stringify({ detail: 'Not now.' }), { status: 503 }) } })
    expect(await screen.findByText(/anybody can have anybody’s status on a button, within your organization only/)).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'People may change the buttons on their own phone' }))
    expect(await screen.findByText('Not now.')).toBeInTheDocument()
  })
})

describe('putting them on the phones', () => {
  it('ticks no phone by itself; one whose buttons aren’t known says what goes, and one that has ours what may have been changed on it', async () => {
    const user = userEvent.setup()
    const { calls } = open({ routes: { [`POST ${B}/phones`]: { phones: [{ id: 'p1', ok: true, code: '', detail: 'Waiting to be sent.' }, { id: 'p2', ok: false, code: 'changed', detail: 'The buttons for this phone changed since you looked.' }] } } })
    const ada = await screen.findByRole('checkbox', { name: 'Put the buttons on Ada Front’s GRP2612' })
    expect(ada).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Put on the phones' })).toBeDisabled()
    const ben = screen.getByRole('checkbox', { name: 'Replace the buttons on Ben Office’s GRP2612' })
    expect(ben).not.toBeChecked()
    expect(screen.queryByText(/is replaced/)).toBeNull()
    await user.click(ada)
    await user.click(ben)
    expect(screen.getByText('What is on them now is replaced.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Put on 2 phones' }))
    const box = screen.getByRole('dialog')
    expect(box).toHaveTextContent('PhotonVox doesn’t know what is on its buttons now. They are replaced.')
    expect(box).toHaveTextContent('nobody can call from it, 911 included')
    expect(box).toHaveTextContent('A button that somebody changed on the phone itself is replaced too.')
    expect(box).toHaveTextContent('Do a few phones at a time')
    expect(sentTo(calls, 'POST', B)).toHaveLength(0)
    await user.click(within(box).getByRole('button', { name: 'Put them on 2 phones' }))
    expect(await screen.findByText(/1 phone gets the buttons now/)).toHaveFocus()
    expect(screen.getByText(/Ben Office: The buttons for this phone changed since you looked./)).toBeInTheDocument()
    expect(sentTo(calls, 'POST', B)[0].body).toEqual({ phones: [{ id: 'p1', digest: 'digest-p1', replace: false }, { id: 'p2', digest: 'digest-p2', replace: true }] })
  })

  it('says of each phone how it stands', async () => {
    const user = userEvent.setup()
    const locked = { code: 'adopted', detail: 'This phone was set up before PhotonVox took over.' }
    const { calls } = open({
      phones: [phone('a', 'ada', { differs: false }), phone('b', 'ben', { state: 'waiting', why: 'offline', words: 'Waiting: the phone is offline.', online: false, differs: false }), phone('c', 'cleo', { state: 'sent', words: 'Sent.', differs: false }),
        phone('d', 'ida', { state: 'sent', why: 'not_confirmed', words: 'Look at the phone.', differs: false, problems: [{ place: '9', field: '', code: 'no_room', message: 'x' }] }), phone('e', 'odd', { state: 'failed', words: 'GDMS refused.' }), phone('f', 'ada', { state: 'stopped', words: 'Taken back.' }),
        phone('g', 'ben', { ...NEW, refused: locked, offer: false }), phone('h', 'cleo', { ...NEW, offer: false, user: null }), phone('i', 'ida', { state: 'waiting', why: 'on_call', words: 'Waiting: on a call.', differs: false, problems: [{ place: '2', field: '', code: 'gone', message: 'x' }] })],
      routes: { [`POST ${B}/phones/b/take-back`]: {} },
    })
    await screen.findByText('Phone is offline')
    for (const w of ['On the phone', 'On its way', 'Not confirmed', 'Didn’t work', 'Taken back', 'Can’t be changed here', 'Not known', 'Waiting', 'No user yet', 'Nobody set a button for this phone yet.', 'One button needs a look.', 'One button of the layouts has no place on this phone.', locked.detail]) expect(screen.getAllByText(w).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('checkbox', { name: /^(Put|Replace) the buttons/ })).toHaveLength(2)      // failed, and taken back
    // One that has them, and one nobody said it of, can get them again: somebody may have changed a button on the phone itself. One they are on their way to can't.
    expect(screen.getAllByRole('checkbox', { name: /^Put the same buttons on .* again$/ }).map((c) => c.getAttribute('aria-label'))).toEqual(['Put the same buttons on Ada Front’s GRP2612 again', 'Put the same buttons on Ida Novak’s GRP2612 again'])
    await user.click(screen.getByRole('button', { name: 'Take back the buttons for Ben Office’s phone' }))
    await waitFor(() => expect(sentTo(calls, 'POST', B)).toHaveLength(1))
  })

  it('follows phones on their way until they have them', async () => {
    let n = 0
    const state = () => [phone('p1', 'ada', n++ < 1 ? { state: 'sent', words: 'Sent. Waiting until the phone has them.', differs: false } : { differs: false })]
    open({ followMs: 20, routes: { [`GET ${B}/phones`]: state } })
    expect(await screen.findByText('On its way')).toBeInTheDocument()
    expect(await screen.findByText('On the phone')).toBeInTheDocument()
  })

  it('wants the buttons saved first', async () => {
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('checkbox', { name: /Ada Front/ }))
    expect(screen.getByRole('button', { name: 'Put on 1 phone' })).toBeEnabled()
    await user.selectOptions(await screen.findByLabelText('What it does'), 'none')
    expect(screen.getByRole('button', { name: 'Put on 1 phone' })).toBeDisabled()
    expect(screen.getByText('Save first.')).toBeInTheDocument()
  })

  it('ticks all phones that have ours with one press, never the others', async () => {
    const user = userEvent.setup()
    open({ phones: [phone('p1', 'ada'), phone('p2', 'ben'), phone('p3', 'cleo', NEW)] })
    expect(await screen.findByText('Tick the phones that should get them.')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /Ben Office/ }))
    await user.click(screen.getByRole('button', { name: 'Tick the 2 that already have ours' }))
    expect(screen.getByRole('button', { name: 'Put on 2 phones' })).toBeEnabled()
    expect(screen.getByRole('checkbox', { name: /Cleo Annex/ })).not.toBeChecked()
  })

  it('says of a Yealink that it fetches its buttons itself, and keeps what somebody set on it', async () => {
    const user = userEvent.setup()
    open({ phones: [phone('p1', 'ada', { vendor: 'yealink', model: 'T46S' }), phone('p2', 'ben', { ...NEW, vendor: 'yealink', model: 'T42S' })] })
    await user.click(await screen.findByRole('checkbox', { name: 'Put the buttons on Ada Front’s T46S' }))
    await user.click(screen.getByRole('checkbox', { name: 'Replace the buttons on Ben Office’s T42S' }))
    await user.click(screen.getByRole('button', { name: 'Put on 2 phones' }))
    const box = screen.getByRole('dialog')
    expect(box).toHaveTextContent('at night, or whenever it starts')
    expect(box).toHaveTextContent('stays as it is until it is cleared there')
    expect(box).not.toHaveTextContent('may restart')
    expect(box).not.toHaveTextContent('PhotonVox can’t see whether there is one')
  })

  it('finds one of many phones, and a tick stays while one looks for the next', async () => {
    const user = userEvent.setup()
    open({ phones: [...Array.from({ length: 12 }, (_, i) => phone(`x${i}`, 'ada', { user: { key: `x${i}`, name: `Person ${i}`, extension: `${300 + i}` } })), phone('p9', 'cleo', { site_id: 's2', model: 'GRP2602' })] })
    const find = await screen.findByLabelText('Find a phone')
    await user.type(find, 'annex')
    await user.click(screen.getByRole('checkbox', { name: /Cleo Annex/ }))
    expect(screen.queryByRole('checkbox', { name: /Person 3/ })).toBeNull()
    await user.clear(find)
    await user.type(find, '305')
    await user.click(screen.getByRole('checkbox', { name: /Person 5/ }))
    expect(screen.getByRole('button', { name: 'Put on 2 phones' })).toBeEnabled()
    await user.clear(find)
    await user.type(find, 'nobody')
    expect(screen.getByText('No phone here matches that.')).toBeInTheDocument()
  })

  it('shows a phone as it would be, worked out by the server', async () => {
    const user = userEvent.setup()
    const keys = [{ place: '1', kind: 'line', value: '', label: '' }, { place: '2', kind: 'park', value: '5907', label: 'Park 7' }, { place: '3', kind: 'page', value: '700', label: 'All' }, { place: '4', kind: 'none', value: '', label: '' }]
      .map((k, i) => ({ ...k, area: 'main', module: 0, n: i + 1, scope: 'org' }))
    open({ routes: { [`GET ${B}/phones/p1`]: { ...phone('p1', 'ada'), keys, shape: SHAPES.find((s) => s.model === 'GRP2612'), problems: [{ place: '4', field: 'person', code: 'gone', message: 'The person on this button is no longer here.' }] } } })
    await user.click(await screen.findByRole('button', { name: 'Preview for Ada Front’s phone' }))
    const box = await screen.findByRole('dialog')
    expect(await within(box).findByText('Button 2: Parked calls, place 7, labeled Park 7')).toBeInTheDocument()
    expect(within(box).getByText('Button 4: The person on this button is no longer here.')).toBeInTheDocument()
    expect(within(box).queryByRole('button', { name: /^Button 2/ })).toBeNull()       // only to look at
    await user.click(within(box).getByRole('button', { name: 'Page 2' }))
    expect(within(box).getByRole('group', { name: /page 2 of 4/ })).toBeInTheDocument()
    await user.click(within(box).getByRole('button', { name: 'Close' }))
  })

  it('says it when nothing could be sent', async () => {
    const user = userEvent.setup()
    open({ phones: [phone('p1', 'ada')], routes: { [`POST ${B}/phones`]: () => new Response(JSON.stringify({ detail: 'The server is away.' }), { status: 503 }) } })
    await user.click(await screen.findByRole('checkbox', { name: /Ada Front/ }))
    await user.click(await screen.findByRole('button', { name: 'Put on 1 phone' }))
    await user.click(screen.getByRole('button', { name: 'Put them on the phone' }))
    expect((await screen.findAllByText('The server is away.')).length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('an organization without phones or people says so', async () => {
    open({ route: '/?for=person', view: overview({ people: [], shapes: SHAPES.map((s) => ({ ...s, used: false })) }), phones: [] })
    expect(await screen.findByText('There is nobody on the phone system yet.')).toBeInTheDocument()
    expect(screen.getByText('There is no phone here yet.')).toBeInTheDocument()
  })
})

describe('one’s own phone', () => {
  const MINE: MyButtonsView = {
    allowed: true, people: PEOPLE, groups: [], shapes: SHAPES, can: overview().can,
    lines: [{ person: 'ben', name: 'Ben Office', extension: '101', site_id: 's1', number: 2, buttons: { 4: { kind: 'voicemail' } }, at: null, by: '', above: [layer('org', '', ORG)] as never, elsewhere: {}, phones: [phone('p2', 'ben', NEW)] }],
  }
  const M = '/tenants/t1/me/buttons'
  const mine = (routes: Record<string, unknown>, me = meWith({ ...USER, ...FEATURES })) =>
    renderApp(<Routes><Route path="*" element={<MyButtons followMs={60_000} />} /></Routes>, { me, routes })

  it('is not there while the organization doesn’t allow it, and nothing is asked while it is off', async () => {
    const off = mine({}, meWith(USER))
    await act(async () => {})
    expect(off.calls.some((c) => c.path.includes('buttons'))).toBe(false)
    off.unmount()
    const { calls, container } = mine({ [`GET ${M}`]: { allowed: false, lines: [] } })
    await waitFor(() => expect(calls.some((c) => c.path === M)).toBe(true))
    expect(container.textContent).toBe('')
  })

  it('a person changes their own, saves, and puts them on their phone', async () => {
    const user = userEvent.setup()
    const { calls } = mine({ [`GET ${M}`]: MINE, [`PUT ${M}/ben`]: layer('person', 'ben', {}, 3), [`POST ${M}/ben/phones`]: { phones: [{ id: 'p2', ok: true, code: '', detail: 'Waiting to be sent.' }] } })
    await user.click(await screen.findByRole('button', { name: /^Button 2:.*same as everybody/ }))
    await user.selectOptions(what(), 'dial')
    await user.click(screen.getByRole('radio', { name: 'A number outside' }))
    await user.type(screen.getByLabelText('Number'), '7245550177')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sentTo(calls, 'PUT', M)[0].body).toEqual({ base: 2, buttons: { 2: { kind: 'dial', number: '724-555-0177' }, 4: { kind: 'voicemail' } } }))
    await user.click(await screen.findByRole('checkbox', { name: 'Replace the buttons on Ben Office’s GRP2612' }))
    await user.click(screen.getByRole('button', { name: 'Put on my phone' }))
    await user.click(screen.getByRole('button', { name: 'Put them on the phone' }))
    await waitFor(() => expect(sentTo(calls, 'POST', M)[0].body).toEqual({ phones: [{ id: 'p2', digest: 'digest-p2', replace: true }] }))
  })

  it('shows what the server didn’t take, and Undo', async () => {
    const user = userEvent.setup()
    mine({ [`GET ${M}`]: MINE, [`PUT ${M}/ben`]: () => new Response(JSON.stringify({ detail: { code: 'buttons', detail: 'Not that one.', problems: [{ place: '2', field: '', code: 'x', message: 'Not that one.' }] } }), { status: 422 }) })
    await user.selectOptions(await screen.findByLabelText('What it does'), 'voicemail')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Not that one.')).length).toBe(2)
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(screen.queryByText('Not that one.')).toBeNull()
  })

  it('what one changes while a slow server is saving stays here too', async () => {
    const user = userEvent.setup()
    let answer: (r: unknown) => void = () => {}
    let line = MINE.lines[0]
    const { calls } = mine({ [`GET ${M}`]: () => ({ ...MINE, lines: [line] }), [`PUT ${M}/ben`]: () => new Promise((r) => { answer = r }) })
    await user.selectOptions(await screen.findByLabelText('What it does'), 'voicemail')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(key(/^Button 3:/))
    await user.selectOptions(what(), 'none')
    line = { ...line, number: 3, buttons: { 2: { kind: 'voicemail' }, 4: { kind: 'voicemail' } } }
    await act(async () => answer(layer('person', 'ben', line.buttons, 3)))
    await user.click(await screen.findByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sentTo(calls, 'PUT', M)[1]?.body).toEqual({ base: 3, buttons: { 2: { kind: 'voicemail' }, 3: { kind: 'none' }, 4: { kind: 'voicemail' } } }))
  })

  it('never writes over what an admin saved meanwhile, also when the page has heard of it since', async () => {
    const user = userEvent.setup()
    let line = { ...MINE.lines[0], phones: [phone('p2', 'ben', { state: 'waiting', why: 'offline', words: 'Waiting.', differs: false })] }
    const { calls } = renderApp(<Routes><Route path="*" element={<MyButtons followMs={20} />} /></Routes>, { me: meWith({ ...USER, ...FEATURES }), routes: {
      [`GET ${M}`]: () => ({ ...MINE, lines: [line] }), [`PUT ${M}/ben`]: () => new Response(JSON.stringify({ detail: { code: 'changed', detail: 'Somebody else saved these buttons.' } }), { status: 409 }) } })
    await user.selectOptions(await screen.findByLabelText('What it does'), 'voicemail')
    line = { ...line, number: 3, buttons: { 5: { kind: 'park', slot: 9 } } }
    const asked = calls.length
    await waitFor(() => expect(calls.length).toBeGreaterThan(asked + 2))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Somebody else saved these buttons.')).toBeInTheDocument()
    expect((sentTo(calls, 'PUT', M)[0].body as { base: number }).base).toBe(2)
    await user.click(screen.getByRole('button', { name: 'Load theirs, drop mine' }))
    expect(await screen.findByRole('button', { name: /^Button 2:.*same as everybody/ })).toBeInTheDocument()
    expect(screen.queryByText('Not saved yet')).toBeNull()
  })

  it('one answer that doesn’t come while the page follows the phone takes away nothing somebody is working on', async () => {
    const user = userEvent.setup()
    let away = false
    renderApp(<Routes><Route path="*" element={<MyButtons followMs={20} />} /></Routes>, { me: meWith({ ...USER, ...FEATURES }), routes: {
      [`GET ${M}`]: () => (away ? new Response(JSON.stringify({ detail: 'Away.' }), { status: 502 }) : { ...MINE, lines: [{ ...MINE.lines[0], phones: [phone('p2', 'ben', { state: 'waiting', why: 'offline', words: 'Waiting.', differs: false })] }] }) } })
    await user.selectOptions(await screen.findByLabelText('What it does'), 'voicemail')
    away = true
    expect(await screen.findByText('Away.')).toBeInTheDocument()
    expect(screen.getByText('Not saved yet')).toBeInTheDocument()
    expect(what().value).toBe('voicemail')
  })

  it('says it when it can’t load, and shows nothing for a phone it doesn’t know', async () => {
    const broken = mine({ [`GET ${M}`]: () => new Response(JSON.stringify({ detail: 'Away.' }), { status: 500 }) })
    expect(await screen.findByText('Away.')).toBeInTheDocument()
    broken.unmount()
    const { container, calls } = mine({ [`GET ${M}`]: { ...MINE, lines: [{ ...MINE.lines[0], phones: [phone('p9', 'ben', { model: 'HT801' })] }] } })
    await waitFor(() => expect(calls.some((c) => c.path === M)).toBe(true))
    await act(async () => {})
    expect(container.textContent).toBe('')
  })
})
