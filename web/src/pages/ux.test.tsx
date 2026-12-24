import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { matches, SiteTabs } from '../components/Find'
import { Modal, RemoveButton } from '../components/ui'
import { renderApp } from '../test/helpers'
import { CallFlowsPage } from './CallFlows'
import { NotForYou } from './Hubs'
import { NumbersPage } from './Numbers'
import { UsersPage } from './Users'
import { readSpans, saySpan } from '../lib/hours'

const B = '/tenants/t1'
const NONE = () => new Response(JSON.stringify({ detail: { code: 'no_phone_system', detail: 'This organization has no phone system yet.' } }), { status: 404 })
const system = (draft: object) => ({ id: 'ps1', status: 'ready', domain: 'x', instance: 'a', published_version: 1, adopted: false, draft: { version: 1, ...draft }, problems: [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] } })

describe('no phone system yet', () => {
  for (const [name, page] of [['numbers', <NumbersPage />], ['call flows', <CallFlowsPage />]] as const) {
    it(`${name}: names the page that sets it up, and links to it`, async () => {
      renderApp(page, { route: '/org/t1/x', routes: { [`GET ${B}/phone-system`]: NONE, [`GET ${B}/sites`]: [], [`GET ${B}/phone-system/call-rules`]: NONE } })
      const link = await screen.findByRole('link', { name: 'Phone system' })
      expect(link.getAttribute('href')).toMatch(/\/phone-system$/)
      expect(screen.queryByText(/Overview/)).not.toBeInTheDocument()
    })
  }
})

describe('the phone system could not be read', () => {
  for (const [name, page] of [['numbers', <NumbersPage />], ['call flows', <CallFlowsPage />], ['users', <UsersPage />]] as const) {
    it(`${name}: says so and offers to try again, never that there is none yet`, async () => {
      let down = true
      renderApp(page, { route: '/org/t1/x', routes: { [`GET ${B}/phone-system`]: () => (down ? new Response('oops', { status: 500 }) : NONE()), [`GET ${B}/sites`]: [], [`GET ${B}/phone-system/call-rules`]: NONE, [`GET ${B}/phone-system/versions`]: [],
        [`GET ${B}/phone-system/links`]: NONE, [`GET ${B}/devices`]: { devices: [] } } })
      const again = await screen.findByRole('button', { name: 'Try again' })
      expect(screen.getByText(/Something went wrong on our side \(error 500\)/)).toBeInTheDocument()
      expect(screen.queryByText(/has no phone system yet/)).not.toBeInTheDocument()
      down = false
      await userEvent.click(again)
      expect(await screen.findByText(/has no phone system yet/)).toBeInTheDocument()
    })
  }
})

describe('office hours', () => {
  it.each([
    ['8am-5pm', ['08:00-17:00']], ['8:00 AM - 5:00 PM', ['08:00-17:00']], ['08:00-17:00', ['08:00-17:00']], ['8:30 a.m. to noon, 1pm – 5:15pm', ['08:30-12:00', '13:00-17:15']],
    ['12am-6am', ['00:00-06:00']], ['12pm-12am', ['12:00-24:00']], ['midnight - midnight', ['00:00-24:00']], ['22:00-24:00', ['22:00-24:00']], ['', []],
    ['08:00-noon, 13:00-17:00', ['08:00-12:00', '13:00-17:00']], ['noon to 5 PM', ['12:00-17:00']],
  ])('reads %j', (text, spans) => { expect(readSpans(text)).toEqual({ spans, bad: false }) })
  it.each(['8-5', '8am', 'closed', '18:00-02:00', '5pm-8am', '13pm-2pm', '25:00-26:00', '8am-5pm-6pm', '8:75am-9am', '24:00-24:00', '9am-9am',
    '1:00-5:00', '8:00-12:00', '1:00 - 5:00 PM', '08:00-5pm', '8:00 AM - 17:00'])('does not guess at %j', (text) => { expect(readSpans(text).bad).toBe(true) })
  it('says a kept span in words it can read back', () => {
    for (const span of ['08:00-17:00', '00:00-24:00', '12:00-12:30', '09:05-23:59', '00:30-01:00']) expect(readSpans(saySpan(span))).toEqual({ spans: [span], bad: false })
    expect(saySpan('08:00-17:00')).toBe('8:00 AM - 5:00 PM')
  })
})

describe('numbers', () => {
  it('are written as people write them', async () => {
    renderApp(<NumbersPage />, { routes: { [`GET ${B}/phone-system`]: system({ users: {}, sites: { s1: {} }, numbers: { '+17245550123': { site: 's1', open: { hangup: true } } } }), [`GET ${B}/sites`]: [] } })
    expect(await screen.findByText('(724) 555-0123')).toBeInTheDocument()
    expect(screen.queryByText('+17245550123')).not.toBeInTheDocument()
  })
  it('none yet, and no site to put one at: says what comes first', async () => {
    renderApp(<NumbersPage />, { routes: { [`GET ${B}/phone-system`]: system({ users: {}, sites: {}, numbers: {} }), [`GET ${B}/sites`]: [] } })
    expect(await screen.findByText(/A number belongs to a site/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sites' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add a number' })).not.toBeInTheDocument()
  })
})

it('removing from a dialog asks once more, and can be taken back', async () => {
  const onRemove = vi.fn()
  renderApp(<RemoveButton what="main" onRemove={onRemove} />, { bare: true, routes: {} })
  expect(screen.getByRole('button', { name: 'Remove main' })).not.toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Remove main' }))
  expect(onRemove).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Keep it' })).toHaveFocus()        // a second Enter must not remove it
  await userEvent.click(screen.getByRole('button', { name: 'Keep it' }))
  expect(screen.getByRole('button', { name: 'Remove main' })).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Remove main' }))
  await userEvent.click(screen.getByRole('button', { name: 'Yes, remove' }))
  expect(onRemove).toHaveBeenCalledTimes(1)
})

describe('long lists', () => {
  it('Find reads names, extensions and numbers however they are written', () => {
    expect(matches('pat', 'Pat Pastor', '102')).toBe(true)
    expect(matches('102', 'Pat Pastor', '102')).toBe(true)
    expect(matches('(724) 555-01', '+17245550123')).toBe(true)
    expect(matches('ben', 'Pat Pastor', '102', null)).toBe(false)
    expect(matches('5', '+17240000000')).toBe(false)
  })
  it('users: a Find box from a dozen on, over all of them', async () => {
    const users = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`u-${i}`, { name: `Person ${i}`, site: 's1', extension: String(100 + i) }]))
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: system({ users, sites: { s1: {} } }), [`GET ${B}/sites`]: [], [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/phone-system/links`]: NONE, [`GET ${B}/devices`]: { devices: [] } } })
    await userEvent.type(await screen.findByLabelText('Find a user'), '139')
    expect(screen.getAllByRole('row')).toHaveLength(2)
    expect(screen.getByText('Person 39')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Find a user'), 'zz')
    expect(screen.getByText('Nobody matches “139zz”.')).toBeInTheDocument()
  })
  it('sites: tabs for a few, a picker for many', async () => {
    const site = (i: number) => ({ id: `s${i}`, slug: `site-${i}`, name: `Site ${i}` })
    const pick = vi.fn()
    const few = renderApp(<SiteTabs sites={[site(1), site(2)]} value="" onPick={pick} />, { bare: true, routes: {} })
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['All sites', 'Site 1', 'Site 2'])
    few.unmount()
    renderApp(<SiteTabs sites={Array.from({ length: 60 }, (_, i) => site(i))} value="" onPick={pick} />, { bare: true, routes: {} })
    await userEvent.selectOptions(screen.getByLabelText('Site'), 'Site 44')
    expect(pick).toHaveBeenCalledWith('site-44')
  })
})

it('a page outside the role has a heading, and says whom to ask', () => {
  renderApp(<NotForYou />, { bare: true, routes: {} })
  expect(screen.getByRole('heading', { level: 1, name: 'Not in your role' })).toBeInTheDocument()
  expect(screen.getByText(/ask an owner or admin of your organization/)).toBeInTheDocument()
})

describe('a dialog', () => {
  it('a click beside it closes it, but not once something was typed', async () => {
    const onClose = vi.fn()
    renderApp(<Modal title="Test" onClose={onClose}><input aria-label="Name" /></Modal>, { bare: true, routes: {} })
    const beside = document.querySelector('.ph-modal-backdrop')!
    await userEvent.type(within(screen.getByRole('dialog')).getByLabelText('Name'), 'x')
    fireEvent.mouseDown(beside)
    expect(onClose).not.toHaveBeenCalled()
  })
  it('untouched, a click beside it closes it', () => {
    const onClose = vi.fn()
    renderApp(<Modal title="Test" onClose={onClose}><input aria-label="Name" /></Modal>, { bare: true, routes: {} })
    fireEvent.mouseDown(document.querySelector('.ph-modal-backdrop')!)
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
