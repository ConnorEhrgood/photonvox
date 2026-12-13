import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Draft, PhoneSystemSummary, UserRemoval, Version } from '../api/types'
import { PUBLISH_POLL, PublishStatus, whyNotPublishable } from '../components/publish'
import { Modal } from '../components/ui'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { AddPhonesPage } from './Phones'
import { UsersPage } from './Users'

const B = '/tenants/t1'
const SITE = { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' }
const SITES = [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'UTC' }, { id: 's2', slug: 'annex', name: 'Annex', address: '', timezone: 'UTC' }]
const V = (n: number, state: Version['state'], over: Partial<Version> = {}): Version => ({
  number: n, state, note: '', error: '', created_by: 'Tech', created_at: '2026-12-13T12:00:00Z', published_at: null, checks: { passed: 4, total: 4, failed: [] }, ...over })
const doc = (over: Partial<Draft> = {}): Draft => ({
  version: 1, sites: { s1: SITE }, numbers: { '+17245550100': { site: 's1', open: { group: 'everyone' } }, '+17245550123': { site: 's1', open: { user: 'u-ada' } } },
  groups: { everyone: { members: ['u-ada'] } },
  users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com' }, 'u-ben': { name: 'Ben Office', site: 's1', extension: '101', voicemail: true } }, ...over })

/** The API as far as these pages see it: a draft, the version on the phones, versions, and what Remove is told. A publish is queued, then runs on the next look. */
function backend(o: { draft?: Draft; published?: Draft | null; problems?: PhoneSystemSummary['problems']; removal?: Record<string, UserRemoval>; versions?: Version[]; ends?: Version['state'] } = {}) {
  const s = { draft: o.draft ?? doc(), published: o.published === undefined ? doc() : o.published, versions: o.versions ?? [V(1, 'ready')], queued: false, ends: o.ends ?? 'ready' }
  const users = (d: Draft | null) => d?.users ?? {}
  const unpublished = () => {
    const was = users(s.published)
    const edge = new Set([...Object.keys(s.draft.users ?? {}).filter((k) => !(k in was)), ...Object.keys(was).filter((k) => !(k in (s.draft.users ?? {})))])     // as the API: a new user's group place is theirs
    const parts = (d: Draft | null) => Object.fromEntries(Object.entries({ ...(d ?? {}), groups: Object.fromEntries(Object.entries(d?.groups ?? {}).map(([g, v]) => [g, { ...v, members: v.members.filter((m) => !edge.has(m)) }])) })
      .filter(([k]) => k !== 'users' && k !== 'version'))
    const other = Object.keys({ ...parts(s.draft), ...parts(s.published) }).filter((k) => JSON.stringify(parts(s.draft)[k]) !== JSON.stringify(parts(s.published)[k])).sort()
    return { changed: JSON.stringify(s.draft) !== JSON.stringify(s.published), other, users: Object.keys(s.draft.users ?? {}).filter((k) => JSON.stringify(was[k]) !== JSON.stringify(s.draft.users![k])),
      added: Object.keys(s.draft.users ?? {}).filter((k) => !(k in was)), removed: Object.entries(was).filter(([k]) => !(k in (s.draft.users ?? {}))).map(([key, u]) => ({ key, name: u.name, extension: u.extension })) }
  }
  const summary = (): PhoneSystemSummary => ({ id: 'ps1', status: 'ready', domain: 'x.sip.photoninfra.xyz', instance: 'colo-a', published_version: s.published ? 1 : null, adopted: false, apps: false, draft: s.draft,
    draft_updated_at: '2026-12-13T12:00:00Z', unpublished: unpublished(), problems: o.problems ?? [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] } })
  const routes = {
    [`GET ${B}/phone-system`]: () => summary(),
    [`GET ${B}/sites`]: SITES,
    [`GET ${B}/phone-system/versions`]: () => {
      if (s.queued && s.versions[0].state === 'queued') { s.queued = false; return s.versions }              // seen once as queued, then it runs
      if (s.versions[0]?.state === 'queued') { s.versions = [V(s.versions[0].number, s.ends, { error: s.ends === 'failed' ? 'the engine refused it' : '' }), ...s.versions.slice(1)]; if (s.ends === 'ready') s.published = s.draft }
      return s.versions
    },
    [`PUT ${B}/phone-system/draft`]: (body: unknown) => { s.draft = (body as { document: Draft }).document; return summary() },
    [`POST ${B}/phone-system/publish`]: () => { const v = V(s.versions.length + 1, 'queued'); s.versions = [v, ...s.versions]; s.queued = true; return v },
    [`DELETE ${B}/phone-system/users/u-ben`]: () => { const { 'u-ben': _gone, ...rest } = s.draft.users!; s.draft = { ...s.draft, users: rest }; return summary() },
    ...Object.fromEntries(Object.entries(o.removal ?? {}).map(([k, v]) => [`GET ${B}/phone-system/users/${k}/removal`, v])),
  }
  return { s, routes }
}
const OK: UserRemoval = { ok: true, code: '', reason: '' }
const view = (...c: string[]) => meWith({ ...OWNER, capabilities: ['vox.phone_system.view', ...c] })

beforeEach(() => { PUBLISH_POLL.ms = 20 })
afterEach(() => { PUBLISH_POLL.ms = 3000 })

describe('adding one user', () => {
  it('is offered in the header and, with no users yet, in the empty page; not to a person who cannot build', async () => {
    const { routes } = backend({ draft: doc({ users: {} }), published: doc({ users: {} }) })
    const { unmount } = renderApp(<UsersPage />, { routes })
    expect(await screen.findByText(/No users yet\. Add the first one, or import them/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Add user' })).toHaveLength(2)
    unmount()
    renderApp(<UsersPage />, { me: view(), routes })
    expect(await screen.findByText(/Someone who can build the phone system adds them/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add user' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Import users' })).toBeNull()
  })

  it('asks for what is missing in words, puts the focus on it, and says each extension rule as it is typed', async () => {
    const { routes } = backend({ draft: doc({ sites: { s1: SITE, s2: SITE } }), published: doc({ sites: { s1: SITE, s2: SITE } }) })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    const name = within(dialog).getByRole('textbox', { name: 'Name' })
    expect(name).toHaveFocus()                                                  // the dialog opens on its first field
    expect(within(dialog).getByRole('combobox', { name: 'Site' })).toHaveValue('')        // two sites: the person chooses
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(name).toHaveFocus()
    expect(name).toBeInvalid()
    expect(within(dialog).getByText('Enter a name.')).toBeInTheDocument()
    expect(within(dialog).getByText('Choose the site this person works at.')).toBeInTheDocument()
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Fix the marked fields')
    await userEvent.type(name, 'Cy New')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(within(dialog).getByRole('combobox', { name: 'Site' })).toHaveFocus()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Site' }), 's2')
    const ext = within(dialog).getByRole('textbox', { name: 'Extension' })
    expect(ext).toHaveValue('102')
    expect(within(dialog).getByText('The next free number is 102. Change it if you like.')).toBeInTheDocument()
    await userEvent.clear(ext)
    await userEvent.type(ext, '9')
    expect(within(dialog).getByText('An extension is 2 to 5 digits.')).toBeInTheDocument()
    await userEvent.type(ext, '11')
    expect(within(dialog).getByText(/can’t start with 9/)).toBeInTheDocument()
    await userEvent.clear(ext)
    await userEvent.type(ext, '411')
    expect(within(dialog).getByText(/411 is a service number/)).toBeInTheDocument()
    await userEvent.clear(ext)
    await userEvent.type(ext, '100')
    expect(within(dialog).getByText('Extension 100 is already Ada Front’s.')).toBeInTheDocument()
    expect(ext).toBeInvalid()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(ext).toHaveFocus()
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Email (optional)' }), 'nope')
    await userEvent.clear(ext)
    await userEvent.type(ext, '120')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(within(dialog).getByRole('textbox', { name: 'Email (optional)' })).toHaveFocus()
    expect(within(dialog).getByText('That doesn’t look like an email address.')).toBeInTheDocument()
  })

  it('saves the user into the draft with their choices, and then offers to publish and to add their phone', async () => {
    const { routes, s } = backend()
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).getByRole('combobox', { name: 'Site' })).toHaveValue('s1')               // one site: chosen already
    expect(within(dialog).getByRole('textbox', { name: 'Extension' })).toHaveValue('102')
    expect(within(dialog).getByRole('combobox', { name: 'Also add them to' })).toHaveValue('everyone')
    expect(within(dialog).getByRole('checkbox', { name: 'Give them a voicemail box' })).toBeChecked()
    expect(within(dialog).getAllByRole('option').map((o) => o.textContent)).toEqual(['Main office', 'None: show the site’s number', '(724) 555-0100', '(724) 555-0123', 'no ring group', 'everyone'])
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy New')
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Email (optional)' }), 'cy@example.com')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Direct number (optional)' }), '+17245550100')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Give them a voicemail box' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const done = await screen.findByRole('dialog', { name: 'User added' })
    expect(within(done).getByRole('status')).toHaveTextContent('Cy New is added with extension 102. They are not on the phones yet.')
    expect(within(done).getByRole('status')).toHaveFocus()
    expect(s.draft.users!['u-cy-new']).toEqual({ name: 'Cy New', site: 's1', extension: '102', voicemail: false, email: 'cy@example.com', direct_number: '+17245550100', show: 'direct' })
    expect(s.draft.groups!.everyone.members).toEqual(['u-ada', 'u-cy-new'])
    expect(s.draft.users!['u-ada']).toEqual(doc().users!['u-ada'])                                  // nobody else changed
    expect(within(done).getByText(/The phones only get the change when you publish it/)).toBeInTheDocument()
    expect(within(done).queryByRole('button', { name: 'Add a phone for Cy New' })).toBeNull()               // not a dead button: the line below says why
    expect(within(done).getByText(/publish first: a phone can only be added for someone who is already on the phones/)).toBeInTheDocument()
    await userEvent.click(within(done).getByRole('button', { name: 'Publish to the phones now' }))
    expect(await within(done).findByText(/Sending version 2 to the phones|waiting its turn/)).toBeInTheDocument()
    const link = await within(done).findByRole('link', { name: 'Add a phone for Cy New' })
    expect(link).toHaveAttribute('href', '/org/t1/phones/add?site=s1&user=u-cy-new')
    expect(screen.getAllByText(/Version 2 is on the phones\. 4 of 4 test calls passed\./).length).toBeGreaterThan(0)
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual([`${B}/phone-system/publish`])
    expect(within(done).queryByRole('button', { name: 'Publish to the phones now' })).toBeNull()
  })

  it('without a group or a direct number it sends only the name, extension, site and the voicemail box choice', async () => {
    const d = doc({ groups: {} })
    const { routes, s } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).queryByRole('combobox', { name: 'Also add them to' })).toBeNull()
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Dee')
    await userEvent.clear(within(dialog).getByRole('textbox', { name: 'Extension' }))
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Extension' }), '1a2b')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    await screen.findByRole('dialog', { name: 'User added' })
    expect(s.draft.users!['u-dee']).toEqual({ name: 'Dee', site: 's1', extension: '12', voicemail: true })
  })

  it('tells a person who cannot add phones, and one whose phone system cannot be published yet, what to do instead', async () => {
    const problems = [{ path: 'sites.s1.emergency_location', code: 'emergency_location_unvalidated', message: 'The emergency address is not validated yet.' }]
    const { routes } = backend({ problems })
    renderApp(<UsersPage />, { me: meWith({ ...OWNER, capabilities: ['vox.phone_system.view', 'vox.phone_system.build'] }), routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const done = await screen.findByRole('dialog', { name: 'User added' })
    expect(within(done).getByText(/It can’t be published yet\. One thing needs fixing first: The emergency address is not validated yet\./)).toBeInTheDocument()
    expect(within(done).getByRole('link', { name: 'Open the Overview' })).toHaveAttribute('href', '/org/t1/phone-system')
    expect(within(done).getByRole('button', { name: 'Publish to the phones now' })).toHaveAttribute('aria-disabled', 'true')
    expect(within(done).getByText(/Your role does not include adding phones/)).toBeInTheDocument()
    expect(within(done).queryByRole('button', { name: /Add a phone for/ })).toBeNull()
    await userEvent.click(within(done).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('says the other changes that publishing sends too, and says a failed server save in the dialog', async () => {
    const d = doc({ users: { ...doc().users, 'u-old': { name: 'Old Hand', site: 's1', extension: '150' } } })
    const { routes, s } = backend({ draft: d, published: doc() })
    renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: new Response(JSON.stringify({ detail: { code: 'invalid_document', detail: 'x', errors: [{ path: 'users.u-cy.email', message: 'bad' }] } }), { status: 422 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Email: bad')
    expect(screen.getAllByRole('alert')).toHaveLength(1)                                             // once: the page's own copy waits while a dialog is open
    expect(s.draft).toBe(d)
  })

  it('notes the other changes waiting when it offers to publish', async () => {
    const d = doc({ users: { ...doc().users, 'u-old': { name: 'Old Hand', site: 's1', extension: '150' } } })
    const { routes } = backend({ draft: d, published: doc() })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(await screen.findByText(/Publishing also sends what else is waiting: 1 other user change\./)).toBeInTheDocument()
  })
})

describe('what is not on the phones yet', () => {
  it('marks added and changed users, says what waits and who was removed, and publishes from the header with its progress and result', async () => {
    const d = doc({ users: { ...doc().users, 'u-cy': { name: 'Cy New', site: 's1', extension: '102' }, 'u-ben': { name: 'Benjamin Office', site: 's1', extension: '101' } } })
    const published = doc({ users: { ...doc().users, 'u-gone': { name: 'Gone Away', site: 's1', extension: '140' } } })
    const { routes, s } = backend({ draft: d, published })
    renderApp(<UsersPage />, { routes })
    expect(await screen.findByText('Cy New')).toBeInTheDocument()
    expect(screen.getByText('Not yet on the phones')).toBeInTheDocument()
    expect(screen.getByText('Change not yet on the phones')).toBeInTheDocument()
    expect(screen.getByText(/1 user added, 1 user changed, 1 user removed\. Publish sends them to the phones\./)).toBeInTheDocument()
    expect(screen.getByText('Removed, and still on the phones until you publish: Gone Away (140).')).toBeInTheDocument()
    expect(screen.getByText(/saved, but the phones don’t get it until you publish: the Publish button above, or the Overview\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText(/Version 2 is on the phones\. 4 of 4 test calls passed\./)).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
    await waitFor(() => expect(screen.queryByText('Not yet on the phones')).toBeNull())
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()                           // nothing waits any more
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByText(/Version 2 is on the phones/)).toBeNull()
  })

  it('says a publish that failed, plainly and as an alert', async () => {
    const { routes } = backend({ draft: doc({ users: { ...doc().users, 'u-cy': { name: 'Cy New', site: 's1', extension: '102' } } }), ends: 'failed' })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed Version 2 did not go to the phones: the engine refused it. The Overview has the details.')
    expect(screen.getByText('Not yet on the phones')).toBeInTheDocument()                           // still not there
  })

  it('shows a publish the API refuses', async () => {
    const { routes } = backend({ draft: doc({ users: { ...doc().users, 'u-cy': { name: 'Cy New', site: 's1', extension: '102' } } }) })
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: new Response(JSON.stringify({ detail: { code: 'busy', detail: 'Version 3 is still being published.' } }), { status: 409 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Version 3 is still being published.')
  })

  it('does not offer Publish while something stops it, and says what, with the way to the Overview', async () => {
    const problems = [{ path: 'a', code: 'x', message: 'First thing.' }, { path: 'b', code: 'y', message: 'Second thing.' }]
    const { routes } = backend({ draft: doc({ users: { ...doc().users, 'u-cy': { name: 'Cy New', site: 's1', extension: '102' } } }), problems })
    renderApp(<UsersPage />, { routes })
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeDisabled()
    expect(screen.getByText(/2 things need fixing first: First thing\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open the Overview' })).toHaveAttribute('href', '/org/t1/phone-system')
  })

  it('a person who cannot build is told who publishes, and has no buttons', async () => {
    const { routes } = backend({ draft: doc({ users: { ...doc().users, 'u-cy': { name: 'Cy New', site: 's1', extension: '102' } } }) })
    renderApp(<UsersPage />, { me: view(), routes })
    expect(await screen.findByText(/Someone who can build the phone system publishes them/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^(Edit|Remove) / })).toBeNull()
    expect(screen.queryByRole('columnheader', { name: 'Actions' })).toBeNull()
  })

  it('names other changes when no user changed, and shows nothing when nothing waits', async () => {
    const { routes, s } = backend({ draft: doc({ hours: { office: { week: { mon: ['09:00-17:00'] } } } }) })
    const { unmount } = renderApp(<UsersPage />, { routes })
    expect(await screen.findByText(/Changes to hours\./)).toBeInTheDocument()          // named, not just "waiting"
    unmount()
    s.draft = doc()
    renderApp(<UsersPage />, { routes })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.queryByText(/Not yet on the phones/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
  })

  it('does nothing about an API that does not say what waits', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system`]: () => { const { unpublished: _u, ...rest } = (routes[`GET ${B}/phone-system`] as () => PhoneSystemSummary)(); return rest } } })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.queryByText(/Not yet on the phones/)).toBeNull()
  })
})

describe('editing a user', () => {
  it('changes the name, email, direct number and voicemail, and leaves the extension and everything else alone', async () => {
    const d = doc({ users: { ...doc().users, 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com', ring: 'desk', caller_id: '+17245550111' } } })
    const { routes, s } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    const ext = within(dialog).getByRole('textbox', { name: 'Extension' })
    expect(ext).toHaveValue('100')
    expect(ext).toHaveAttribute('readonly')
    expect(within(dialog).getByText(/The extension can’t be changed here: their phone is set up for it\. To use another number, add a new user and remove this one\./)).toBeInTheDocument()
    expect(within(dialog).getByRole('textbox', { name: 'Name' })).toHaveFocus()
    await userEvent.clear(within(dialog).getByRole('textbox', { name: 'Name' }))
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Ada Lovelace')
    await userEvent.clear(within(dialog).getByRole('textbox', { name: 'Email (optional)' }))
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Direct number (optional)' }), '+17245550123')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Their voicemail box answers' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(s.draft.users!['u-ada']).toEqual({ name: 'Ada Lovelace', site: 's1', extension: '100', ring: 'desk', caller_id: '+17245550111', voicemail: false, direct_number: '+17245550123', show: 'direct' })
    expect(s.draft.users!['u-ben']).toEqual(d.users!['u-ben'])
    expect(await screen.findByText('Change not yet on the phones')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit Ada Lovelace' })).toHaveFocus()                  // back where they were
  })

  it('can clear a direct number, keeps one another user shows out of the list, and checks the name and email before saving', async () => {
    const d = doc({ users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', direct_number: '+17245550123', show: 'direct' }, 'u-ben': { name: 'Ben Office', site: 's1', extension: '101' } } })
    const { routes, s } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ben Office' }))
    let dialog = await screen.findByRole('dialog', { name: 'Edit Ben Office' })
    expect(within(dialog).getAllByRole('option').map((o) => o.textContent)).toEqual(['None: show the site’s number', '(724) 555-0100'])      // Ada’s is Ada’s
    await userEvent.clear(within(dialog).getByRole('textbox', { name: 'Name' }))
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Email (optional)' }), 'bad')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByRole('textbox', { name: 'Name' })).toHaveFocus()
    expect(within(dialog).getByText('Enter a name.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Ben')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByRole('textbox', { name: 'Email (optional)' })).toHaveFocus()
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Fix the marked fields, then save.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(s.draft).toBe(d)                                                                         // nothing was sent
    await userEvent.click(screen.getByRole('button', { name: 'Edit Ada Front' }))
    dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    expect(within(dialog).getByRole('combobox', { name: 'Direct number (optional)' })).toHaveValue('+17245550123')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Direct number (optional)' }), '')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(s.draft.users!['u-ada']).toEqual({ name: 'Ada Front', site: 's1', extension: '100', show: 'site', voicemail: true })
  })

  it('shows a refused save inside the dialog and keeps it open', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: new Response(JSON.stringify({ detail: 'Not allowed for this site.' }), { status: 403 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not allowed for this site.')
    expect(screen.getByRole('dialog', { name: 'Edit Ada Front' })).toBeInTheDocument()
  })
})

describe('removing a user', () => {
  it('says exactly what the next publish does for a user on the phones, and removes only after the button', async () => {
    const { routes, s } = backend({ removal: { 'u-ben': OK } })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    expect(await within(dialog).findByText(/At the next publish, extension 101 and Ben Office’s voicemail box are deleted from the phones, and the number can be used again\. Until you publish, the phones keep working as they are\./)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove Ben Office' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(s.draft.users!['u-ben']).toBeUndefined()
    expect(await screen.findByText('Ben Office is taken off this list. Their extension is deleted from the phones when you publish.')).toBeInTheDocument()
    expect(screen.getByText('Removed, and still on the phones until you publish: Ben Office (101).')).toBeInTheDocument()
    expect(screen.getByText(/1 user removed\./)).toBeInTheDocument()
  })

  it('for a user never published, says nothing on the phones changes', async () => {
    const draft = doc()
    const { routes } = backend({ draft, published: doc({ users: { 'u-ada': draft.users!['u-ada'] } }), removal: { 'u-ben': OK } })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('They have not been published, so nothing on the phones changes. They just come off this list.')).toBeInTheDocument()
    await userEvent.click(await within(screen.getByRole('dialog')).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('Ben Office is taken off this list. Nothing on the phones changes.')).toBeInTheDocument()
  })

  it.each([
    ['user_has_phone', 'This user has a phone. Remove the phone first (Phones), then remove the user.', 'Go to Phones', '/org/t1/phones'],
    ['user_in_use', 'This user is still used by the ring group “everyone”. Take them out of there first (Call flows), then remove them.', 'Go to Call flows', '/org/t1/call-flows'],
  ] as const)('refuses with the API’s own sentence for %s, and links to where it is fixed', async (code, reason, link, href) => {
    const { routes } = backend({ removal: { 'u-ben': { ok: false, code, reason } } })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(reason)
    expect(within(dialog).getByRole('link', { name: link })).toHaveAttribute('href', href)
    expect(within(dialog).queryByRole('button', { name: 'Remove Ben Office' })).toBeNull()          // there is nothing to press
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it.each([
    ['user_not_removable', 'This user’s extension was there before PhotonVox managed the phone system, so it is never removed here. Ask Photon.'],
    ['safety_user', 'This is a safety line (an elevator or alarm adapter). Taking it off the phone system could silence it, so it is not removed here. Ask Photon.'],
    ['voicemail_not_empty', 'The user’s voicemail box still has 2 messages. Have them listen to or delete the messages on their phone first, then try again. If that is not possible, ask Photon.'],
  ] as const)('refuses %s with no link', async (code, reason) => {
    const { routes } = backend({ removal: { 'u-ben': { ok: false, code, reason } } })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(reason)
    expect(within(dialog).queryByRole('link')).toBeNull()
  })

  it('shows a removal the API refuses at the last moment, and a check that could not be made', async () => {
    const { routes } = backend({ removal: { 'u-ben': OK } })
    const { unmount } = renderApp(<UsersPage />, { routes: { ...routes, [`DELETE ${B}/phone-system/users/u-ben`]: new Response(JSON.stringify({ detail: { code: 'user_has_phone', detail: 'This user has a phone. Remove the phone first (Phones), then remove the user.' } }), { status: 409 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    await userEvent.click(await within(await screen.findByRole('dialog')).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('This user has a phone. Remove the phone first (Phones), then remove the user.')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    unmount()
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/users/u-ben/removal`]: new Response(JSON.stringify({ detail: 'There is no such user.' }), { status: 404 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('There is no such user.')).toBeInTheDocument()
  })
})

describe('the publish pieces', () => {
  it('says why a phone system cannot be published, and each way a version stands', () => {
    const ps = { problems: [], inFlight: false } as unknown as PhoneSystemSummary
    expect(whyNotPublishable(ps, false)).toBeNull()
    expect(whyNotPublishable(ps, true)).toBe('A version is being published now.')
    expect(whyNotPublishable({ ...ps, problems: [{ path: 'a', code: 'x', message: 'One.' }] }, false)).toBe('One thing needs fixing first: One.')
    const { rerender } = renderApp(<PublishStatus version={null} />, { routes: {}, bare: true })
    expect(screen.queryByRole('status')).toBeNull()
    rerender(<PublishStatus version={V(3, 'queued')} />)
    expect(screen.getByRole('status')).toHaveTextContent('Version 3 is waiting its turn to go to the phones')
    rerender(<PublishStatus version={V(3, 'publishing')} />)
    expect(screen.getByRole('status')).toHaveTextContent('Sending version 3 to the phones')
    rerender(<PublishStatus version={V(3, 'superseded', { checks: { passed: 0, total: 0, failed: [] } })} onDismiss={() => {}} />)
    expect(screen.getByRole('status')).toHaveTextContent('Version 3 is on the phones.')
    expect(screen.getByRole('status')).not.toHaveTextContent('test calls')
    rerender(<PublishStatus version={V(3, 'failed')} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Version 3 did not go to the phones.')
  })
})

describe('a dialog keeps the keyboard inside it', () => {
  it('wraps Tab from the last control to the first and Shift+Tab back, and Escape closes it', async () => {
    const onClose = vi.fn()
    renderApp(<><button>Behind</button><Modal title="Test" onClose={onClose}><input aria-label="One" /><button>Two</button></Modal></>, { routes: {}, bare: true })
    const dialog = screen.getByRole('dialog', { name: 'Test' })
    expect(dialog).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Two' })).toHaveFocus()                              // from the first to the last
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()                            // from the last to the first
    await userEvent.tab(); await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Two' })).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Behind' })).not.toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalled()
  })

  it('with nothing to focus keeps Tab where it is, and leaves other keys alone', async () => {
    renderApp(<Modal title="Empty" onClose={() => {}}>{null}</Modal>, { routes: {}, bare: true })
    const dialog = screen.getByRole('dialog', { name: 'Empty' })
    await userEvent.keyboard('a')
    await userEvent.tab()
    expect(document.activeElement === dialog || dialog.contains(document.activeElement)).toBe(true)
  })
})

it('Tab goes back into the dialog when the focused control went away, and Shift+Tab to its last', async () => {
  renderApp(<><button>Behind</button><Modal title="Test" onClose={() => {}}><button>Two</button></Modal></>, { routes: {}, bare: true })
  screen.getByRole('button', { name: 'Behind' }).focus()                                            // as when the focused button was switched off or removed: the page has it
  await userEvent.tab()
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
  ;(document.activeElement as HTMLElement).blur()
  await userEvent.tab({ shift: true })
  expect(screen.getByRole('button', { name: 'Two' })).toHaveFocus()
})

describe('what a person limited to some sites is offered', () => {
  const scoped = () => meWith({ ...OWNER, role: 'admin', scope: { sites: ['s1'] } })
  const twoSites = () => doc({ sites: { s1: SITE, s2: SITE }, users: { ...doc().users, 'u-cy': { name: 'Cy Annex', site: 's2', extension: '130' } } })

  it('has no Edit or Remove for someone at another site, says so, and is offered only their own sites and no ring group when adding', async () => {
    const { routes } = backend({ draft: twoSites(), published: twoSites() })
    renderApp(<UsersPage />, { me: scoped(), routes })
    expect(await screen.findByText('Cy Annex')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit Ada Front' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit Cy Annex' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Remove Cy Annex' })).toBeNull()
    expect(screen.getByText('Not at your sites')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).getByRole('combobox', { name: 'Site' })).toHaveValue('s1')               // the one site they can build at: chosen already
    expect(within(dialog).queryByRole('option', { name: 'Annex' })).toBeNull()
    expect(within(dialog).queryByRole('combobox', { name: 'Also add them to' })).toBeNull()        // ring groups are the whole organization’s
  })

  it('a person who may change the whole organization is offered every site and the ring groups', async () => {
    const { routes, s } = backend({ draft: twoSites(), published: twoSites() })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).getAllByRole('option').slice(0, 3).map((o) => o.textContent)).toEqual(['Choose a site…', 'Main office', 'Annex'])
    expect(within(dialog).getByRole('combobox', { name: 'Also add them to' })).toHaveValue('everyone')
    expect(s.draft.groups!.everyone.members).toEqual(['u-ada'])
  })
})

describe('the ring group choice', () => {
  it('says how the chosen group rings, in order or all at once', async () => {
    const d = doc({ groups: { everyone: { members: ['u-ada'] }, annex: { members: ['u-ben'], strategy: 'sequence' } } })
    const { routes } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).getByText('Calls to “everyone” ring everyone in it at once.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Also add them to' }), 'annex')
    expect(within(dialog).getByText('Calls to “annex” ring one person after another, in the order of its list. They go at the end.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Also add them to' }), '')
    expect(within(dialog).getByText('A ring group rings its people when someone calls it.')).toBeInTheDocument()
  })
})

describe('switching a voicemail box off', () => {
  const sends = () => doc({ menus: { after: { greeting: 'Closed', options: { '2': { voicemail: 'u-ben' } } } } })

  it('is refused while a menu, number or ring group still sends callers to it, naming where; and goes through when nothing does', async () => {
    const d = sends()
    const { routes, s } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ben Office' })
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Their voicemail box answers' }))
    expect(within(dialog).getByText(/Callers are still sent to their voicemail by the menu “after”/)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'Call flows' })).toHaveAttribute('href', '/org/t1/call-flows')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByRole('checkbox', { name: 'Their voicemail box answers' })).toHaveFocus()
    expect(s.draft).toBe(d)                                                                         // nothing was sent
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Their voicemail box answers' }))
    expect(within(dialog).queryByText(/Callers are still sent/)).toBeNull()                         // switched back on: fine
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit Ada Front' }))
    const other = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await userEvent.click(within(other).getByRole('checkbox', { name: 'Their voicemail box answers' }))
    expect(within(other).queryByText(/Callers are still sent/)).toBeNull()                          // nothing sends callers to Ada’s box
    await userEvent.click(within(other).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(s.draft.users!['u-ada'].voicemail).toBe(false)
  })

  it('does not hold back a box that was already off', async () => {
    const d = doc({ users: { ...doc().users, 'u-ben': { name: 'Ben Office', site: 's1', extension: '101', voicemail: false } }, menus: sends().menus })
    const { routes, s } = backend({ draft: d, published: d })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ben Office' })
    expect(within(dialog).queryByText(/Callers are still sent/)).toBeNull()
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Email (optional)' }), 'ben@example.com')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(s.draft.users!['u-ben'].email).toBe('ben@example.com')
  })
})

describe('a page that is out of date', () => {
  it('sends the draft it was shown, and when the draft changed since says so in the dialog and shows what is there now', async () => {
    const { routes, s } = backend()
    let sent: unknown = null
    let stale = true
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (body: unknown) => {
      sent = body
      if (stale) { stale = false; s.draft = doc({ users: { 'u-ada': doc().users!['u-ada'] } }); return new Response(JSON.stringify({ detail: { code: 'draft_changed', detail: 'The phone system was changed by someone else since this page loaded. Nothing was saved: the page now shows their version. Make your change again.' } }), { status: 409 }) }
      return routes[`PUT ${B}/phone-system/draft`](body)
    } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('changed by someone else')
    expect((sent as { based_on: string }).based_on).toBe('2026-12-13T12:00:00Z')
    expect(dialog).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('Ben Office')).toBeNull())                       // the page reloaded: Ben is gone there now
    expect(calls.filter((c) => c.method === 'GET' && c.path === `${B}/phone-system`).length).toBeGreaterThan(1)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))                  // the second try is on the new copy and goes through
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

describe('the keyboard stays in a dialog while it works', () => {
  it('keeps the focus on the Add user button while it saves and after a failed save, and on Remove after a refusal', async () => {
    const { routes } = backend({ removal: { 'u-ben': OK } })
    const refuse = new Response(JSON.stringify({ detail: 'Not allowed for this site.' }), { status: 403 })
    const { unmount } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: refuse } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    const add = within(dialog).getByRole('button', { name: 'Add user' })
    add.focus()
    await userEvent.keyboard('{Enter}')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not allowed for this site.')
    expect(add).toHaveFocus()                                                                       // never dropped to the page behind
    unmount()
    renderApp(<UsersPage />, { routes: { ...routes, [`DELETE ${B}/phone-system/users/u-ben`]: new Response(JSON.stringify({ detail: { code: 'user_has_phone', detail: 'This user has a phone.' } }), { status: 409 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const remove = await within(await screen.findByRole('dialog')).findByRole('button', { name: 'Remove Ben Office' })
    remove.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('This user has a phone.')).toBeInTheDocument()
    expect(remove).toHaveFocus()
  })

  it('the Publish in the dialog does not take the focus out of it when pressed', async () => {
    const { routes } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return (routes[`POST ${B}/phone-system/publish`] as () => unknown)() } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const done = await screen.findByRole('dialog', { name: 'User added' })
    const publish = within(done).getByRole('button', { name: 'Publish to the phones now' })
    publish.focus()
    await userEvent.keyboard('{Enter}')
    expect(publish).toHaveTextContent('Publishing…')
    expect(publish).toHaveFocus()
    expect(publish).toHaveAttribute('aria-disabled', 'true')                                        // busy: it does nothing a second time, and still holds the focus
    release()
    expect(await within(done).findByText(/Version 2 is on the phones/)).toBeInTheDocument()
  })
})
