import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { FileReview } from '../lib/moveover'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { MoveOverPage } from './MoveOver'
import { OverviewPage } from './Overview'

const OFFERED = { sources: [{ key: 'template', title: 'PhotonVox’s spreadsheet' }], tables: [
  { key: 'people', title: 'People', about: 'Everyone with an extension.', columns: [{ title: 'name', help: 'Their name', needed: true }, { title: 'email', help: '', needed: false }], example: [['Ada Front', '']] }] }
const REVIEW: FileReview = {
  files: [{ name: 'people.csv', table: 'people', rows: 2 }], right: true, new: 3, counts: { people: { new: 2, there: 1 }, sites: { new: 1 }, groups: { kept: 1 } }, findings: [],
  added: [{ table: 'sites', names: ['Main office'] }, { table: 'people', names: ['Ada Front (101)', 'Ben Office (102)'] }],
  found: { error: 0, gap: 0, note: 0 }, waiting: [{ file: 'people.csv', line: 2, number: '+17245550101', rings: 'extension 101', person: 'Ada Front' }],
  phones: [{ file: 'phones.csv', line: 2, mac: 'EC74D7000001', serial: '', model: 'GRP2602G', extension: '101', name: 'Ada Front', site: 'Main office', keep: true }],
  addresses: [{ site: 'Main office', address: '100 Main St, Pittsburgh, PA 15222' }],
  before_publishing: [{ path: 'sites.Main office.emergency_location', code: 'x', message: 'This site’s emergency address has not been validated.' }],
  worth_knowing: [{ path: 'numbers.x.open', code: 'voicemail_off', message: 'Ada’s voicemail is switched off.' }], draft_updated_at: 'then',
}
const WRONG: FileReview = { ...REVIEW, right: false, before_publishing: [], worth_knowing: [], found: { error: 501, gap: 1, note: 0 }, findings: [
  { file: 'people.csv', line: 4, column: 'extension', level: 'error', message: 'Extension 101 is taken.' }, { file: '', line: 0, column: '', level: 'error', message: 'The draft can’t hold this.' },
  { file: 'groups.csv', line: 2, column: 'kind', level: 'gap', message: 'PhotonVox has no waiting line yet.' }] }
const refused = (status: number, detail: unknown) => () => new Response(JSON.stringify({ detail }), { status })

function page(routes: Record<string, unknown> = {}) {
  return renderApp(<Routes><Route path="/move-over" element={<MoveOverPage />} /></Routes>, { route: '/move-over', routes: { 'GET /tenants/t1/move-over': OFFERED, 'POST /tenants/t1/move-over/check': REVIEW, ...routes } })
}
const file = (text = 'name,extension\nAda Front,101\n', name = 'people.csv') => new File([text], name, { type: 'text/csv' })
const choose = async (...files: File[]) => userEvent.upload(await screen.findByLabelText(/^Files/), files)

describe('reading from a spreadsheet', () => {
  it('sends the files as text and shows what would go in, without saving', async () => {
    const { calls } = page()
    await choose(file(), file('mac,extension,model\n', 'phones.csv'))
    const heading = await screen.findByRole('heading', { name: '3. Look it through' })
    expect(heading).toHaveFocus()
    expect(calls.filter((c) => c.method === 'POST')).toEqual([{ method: 'POST', path: '/tenants/t1/move-over/check', body: { source: 'template', files: [
      { name: 'people.csv', text: 'name,extension\nAda Front,101\n' }, { name: 'phones.csv', text: 'mac,extension,model\n' }] } }])
    const list = screen.getByRole('heading', { name: 'Goes into the draft' }).parentElement!
    expect(within(list).getAllByRole('listitem').map((x) => x.textContent)).toEqual(expect.arrayContaining(['1 site: Main office', '2 people: Ada Front (101), Ben Office (102)']))
    expect(screen.getByText('In the draft already: 1 person.')).toBeInTheDocument()
    expect(screen.getByText(/^Look at the names\./)).toBeInTheDocument()                  // somebody who left the company would come back
    expect(screen.getByText('Different in the draft, and left as they are there: 1 group.')).toBeInTheDocument()
    expect(screen.getByText('Main office: 100 Main St, Pittsburgh, PA 15222')).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '(724) 555-0101' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'GRP2602G (stays)' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Still to do before it can be published' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'About this draft' })).toBeInTheDocument()
  })
  it('folds a long list of names, and says nothing of surprises the first time', async () => {
    const names = Array.from({ length: 13 }, (_, i) => `P${i} (${100 + i})`)
    page({ 'POST /tenants/t1/move-over/check': { ...REVIEW, new: 13, counts: { people: { new: 13 } }, added: [{ table: 'people', names }] } })
    await choose(file())
    expect((await screen.findByText('13 people')).closest('details')).not.toHaveAttribute('open')
    expect(screen.queryByText(/^Look at the names\./)).toBeNull()
  })
  it('puts it into the draft that was checked when somebody says so, and never publishes', async () => {
    const { calls } = page({ 'POST /tenants/t1/move-over/draft': { ...REVIEW, phone_system: {} } })
    await choose(file())
    await userEvent.click(await screen.findByRole('button', { name: 'Put it into the draft' }))
    expect(await screen.findByRole('heading', { name: 'In the draft' })).toHaveFocus()
    expect(screen.getByText(/Added: 1 site, 2 people/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Call flows' })).toHaveAttribute('href', expect.stringMatching(/\/call-flows$/))
    const posts = calls.filter((c) => c.method === 'POST')
    expect(posts.map((c) => c.path)).toEqual(['/tenants/t1/move-over/check', '/tenants/t1/move-over/draft'])
    expect(posts[1].body).toMatchObject({ based_on: 'then', source: 'template' })
  })
  it('lists every problem with its file and line, and offers no way past them', async () => {
    page({ 'POST /tenants/t1/move-over/check': WRONG })
    await choose(file())
    expect(await screen.findByRole('heading', { name: '3. 501 things to fix' })).toBeInTheDocument()
    const errors = screen.getByRole('region', { name: 'To fix' })
    expect(within(errors).getAllByRole('row').slice(1).map((r) => r.textContent)).toEqual(['people.csv4Extension 101 is taken.', 'All filesThe draft can’t hold this.'])
    expect(within(errors).getByText('And 499 more. Fix these first, then check again.')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'What PhotonVox can’t do' })).getByText('PhotonVox has no waiting line yet.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Good to know' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Put it into the draft' })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Goes into the draft' })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Numbers that wait' })).toBeNull()
  })
  it('says when there is nothing new, and when it was one thing', async () => {
    page({ 'POST /tenants/t1/move-over/check': { ...REVIEW, new: 0 } })
    await choose(file())
    expect(await screen.findByText('Everything in these files that can go into the draft is there already.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Put it into the draft' })).toBeNull()
  })
  it('checks again when somebody changed the draft meanwhile, and says so', async () => {
    let n = 0
    page({ 'POST /tenants/t1/move-over/check': () => ({ ...REVIEW, draft_updated_at: `v${++n}` }),
      'POST /tenants/t1/move-over/draft': refused(409, { code: 'draft_changed', detail: 'The phone system was changed since these files were checked.' }) })
    await choose(file())
    await userEvent.click(await screen.findByRole('button', { name: 'Put it into the draft' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The phone system was changed since these files were checked.')
    expect(n).toBe(2)
    expect(screen.getByRole('button', { name: 'Put it into the draft' })).toBeEnabled()
  })
  it('shows the API’s own words when the files are not read, and keeps nothing of an older check', async () => {
    page({ 'POST /tenants/t1/move-over/check': refused(422, { code: 'files', detail: 'The files are too big.' }) })
    await choose(file())
    expect(await screen.findByRole('alert')).toHaveTextContent('The files are too big.')
    expect(screen.queryByRole('heading', { name: /^3\./ })).toBeNull()
  })
  it('offers each file of the template for download', async () => {
    page()
    const made: Blob[] = []
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (b: Blob) => { made.push(b); return 'blob:x' }, revokeObjectURL: () => {} }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await userEvent.click(await screen.findByRole('button', { name: 'Download people.csv' }))
    expect(click).toHaveBeenCalledOnce()
    await waitFor(async () => expect(await made[0].text()).toContain('name,email\r\nAda Front,'))
    click.mockRestore()
  })
  it('says so where it is not switched on', async () => {
    page({ 'GET /tenants/t1/move-over': refused(404, { code: 'off', detail: 'Reading a spreadsheet is not switched on here.' }) })
    expect(await screen.findByRole('alert')).toHaveTextContent('Reading a spreadsheet is not switched on here.')
    expect(screen.queryByLabelText(/^Files/)).toBeNull()
  })
})

it('the phone system’s page offers it only where the API does', async () => {
  const ps = { id: 'x', status: 'new', domain: 'x', instance: 'x', published_version: null, adopted: false, apps: false, draft: { version: 1 }, draft_updated_at: 'then', problems: [],
    drift: { checked_at: null, changed: 0, missing: 0, extra: [] } }
  const routes = (more: object) => ({ 'GET /tenants/t1/phone-system': { ...ps, ...more }, 'GET /tenants/t1/phone-system/versions': [], 'GET /tenants/t1/emergency': { locations: [], numbers: [], not_checked: [], requests: [] } })
  const { unmount } = renderApp(<OverviewPage />, { routes: routes({}) })
  expect(await screen.findByRole('button', { name: 'Set up from a template' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Read from a spreadsheet' })).toBeNull()
  unmount()
  const limited = renderApp(<OverviewPage />, { routes: routes({ move_over: true }), me: meWith({ ...OWNER, role: 'admin', scope: { sites: ['s1'] } }) })          // the API refuses them: a list is the whole organization's
  expect(await screen.findByText('Users')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Read from a spreadsheet' })).toBeNull()
  limited.unmount()
  renderApp(<OverviewPage />, { routes: routes({ move_over: true }) })
  expect(await screen.findByRole('link', { name: 'Read from a spreadsheet' })).toHaveAttribute('href', expect.stringMatching(/\/move-over$/))
})
