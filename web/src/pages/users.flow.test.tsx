import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Draft, PhoneSystemSummary, UserRemoval, Version } from '../api/types'
import { PUBLISH_POLL, PublishStatus, whyNotPublishable } from '../components/publish'
import { outcomeOf, reasonOf } from '../components/userChange'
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
function backend(o: { draft?: Draft; published?: Draft | null; problems?: PhoneSystemSummary['problems']; removal?: Record<string, UserRemoval>; versions?: Version[]; ends?: Version['state'];
  status?: PhoneSystemSummary['status']; drift?: Partial<PhoneSystemSummary['drift']>; error?: string; held?: string } = {}) {
  const s = { draft: o.draft ?? doc(), published: o.published === undefined ? doc() : o.published, versions: o.versions ?? [V(1, 'ready')], queued: false, ends: o.ends ?? 'ready', stamp: 0 }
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
  const summary = (): PhoneSystemSummary => ({ id: 'ps1', status: o.status ?? 'ready', domain: 'x.sip.photoninfra.xyz', instance: 'colo-a', published_version: s.published ? 1 : null, adopted: false, apps: false, held: o.held ?? null, draft: s.draft,
    draft_updated_at: `2026-12-13T12:00:${String(s.stamp).padStart(2, '0')}Z`, unpublished: unpublished(), problems: o.problems ?? [], drift: { checked_at: null, changed: 0, missing: 0, extra: [], ...o.drift } })
  const routes = {
    [`GET ${B}/phone-system`]: () => summary(),
    [`GET ${B}/sites`]: SITES,
    [`GET ${B}/phone-system/versions`]: () => {
      if (s.queued && s.versions[0].state === 'queued') { s.queued = false; return s.versions }              // seen once as queued, then it runs
      if (s.versions[0]?.state === 'queued') { s.versions = [V(s.versions[0].number, s.ends, { error: s.ends === 'failed' ? (o.error ?? 'publish failed: the engine did not take the change (Photon has been told); version 1 restored') : '' }), ...s.versions.slice(1)]; if (s.ends === 'ready') s.published = s.draft }
      return s.versions
    },
    [`PUT ${B}/phone-system/draft`]: (body: unknown) => { s.draft = (body as { document: Draft }).document; s.stamp++; return summary() },
    [`POST ${B}/phone-system/publish`]: (body?: unknown) => {
      const named = (body as { based_on?: string } | undefined)?.based_on
      if (named !== undefined && named !== summary().draft_updated_at) {          // as the API: the draft changed since the page saw it
        return new Response(JSON.stringify({ detail: { code: 'draft_changed', detail: 'The phone system was changed by someone else a moment ago. Nothing was published: look at what is waiting, then publish again.' } }), { status: 409 })
      }
      const v = V(s.versions.length + 1, 'queued'); s.versions = [v, ...s.versions]; s.queued = true; return v
    },
    [`DELETE ${B}/phone-system/users/u-ben`]: () => { const { 'u-ben': _gone, ...rest } = s.draft.users!; s.draft = { ...s.draft, users: rest }; s.stamp++; return null },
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
    await userEvent.click(screen.getAllByRole('button', { name: 'Add user' })[1])               // the one in the empty page opens it too
    expect(await screen.findByRole('dialog', { name: 'Add user' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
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

  it('saves the user with their choices and puts them on the phones in the same dialog, with nothing to publish by hand', async () => {
    const { routes, s } = backend()
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).getByRole('combobox', { name: 'Site' })).toHaveValue('s1')               // one site: chosen already
    expect(within(dialog).getByRole('textbox', { name: 'Extension' })).toHaveValue('102')
    expect(within(dialog).getByRole('combobox', { name: 'Also add them to' })).toHaveValue('everyone')
    expect(within(dialog).getByRole('checkbox', { name: 'Give them a voicemail box' })).toBeChecked()
    expect(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' })).not.toBeChecked()      // off unless asked for
    expect(within(dialog).getByText('Adds one person to the phone system and puts them on the phones.')).toBeInTheDocument()
    expect(within(dialog).getAllByRole('option').map((o) => o.textContent)).toEqual(['Main office', 'None: show the site’s number', '(724) 555-0100', '(724) 555-0123', 'no ring group', 'everyone'])
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy New')
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Email (optional)' }), 'cy@example.com')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Direct number (optional)' }), '+17245550100')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Give them a voicemail box' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const done = await screen.findByRole('dialog', { name: 'User added' })
    expect(await within(done).findByText('Cy New is on the phone system')).toBeInTheDocument()
    expect(within(done).getByRole('status')).toHaveTextContent('Their extension is 102. 4 of 4 test calls passed.')
    expect(within(done).getByRole('status')).toHaveFocus()                                          // the news took the focus from the form it replaced
    expect(s.draft.users!['u-cy-new']).toEqual({ name: 'Cy New', site: 's1', extension: '102', voicemail: false, email: 'cy@example.com', direct_number: '+17245550100', show: 'direct' })
    expect(s.draft.groups!.everyone.members).toEqual(['u-ada', 'u-cy-new'])
    expect(s.draft.users!['u-ada']).toEqual(doc().users!['u-ada'])                                  // nobody else changed
    expect(s.published).toBe(s.draft)
    // one publish, the page's own, naming the draft it had just saved (so a change made meanwhile is not sent unseen)
    expect(calls.filter((c) => c.method === 'POST')).toEqual([{ method: 'POST', path: `${B}/phone-system/publish`, body: { based_on: '2026-12-13T12:00:01Z' } }])
    expect(within(done).queryByText(/publish/i)).toBeNull()                                          // the person is never asked to publish
    expect(within(done).getByRole('link', { name: 'Add a phone for Cy New' })).toHaveAttribute('href', '/org/t1/phones/add?site=s1&user=u-cy-new')
    expect(screen.queryByText(/Version 2 is on the phones/)).toBeNull()                              // said once, in the dialog
    await userEvent.click(within(done).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByText(/Version 2 is on the phones/)).toBeNull()                              // and not again on the page behind
    expect(screen.queryByText(/Not yet on the phones/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Add user' })).toHaveFocus()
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

  it('offers no phone to a person who cannot add phones, and has nothing to say about publishing', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { me: meWith({ ...OWNER, capabilities: ['vox.phone_system.view', 'vox.phone_system.build'] }), routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    expect(within(dialog).queryByRole('checkbox', { name: 'Also set up a phone for them' })).toBeNull()
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const done = await screen.findByRole('dialog', { name: 'User added' })
    expect(await within(done).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(within(done).queryByRole('link', { name: /Add a phone for/ })).toBeNull()
    await userEvent.click(within(done).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('a phone system that cannot be published yet saves the user and says so, with the way to the Overview and nothing sent', async () => {
    const problems = [{ path: 'sites.s1.emergency_location', code: 'emergency_location_unvalidated', message: 'The emergency address is not validated yet.' }]
    const { routes, s } = backend({ problems })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('Cy is saved, but it is not on the phones yet.')
    expect(kept).toHaveTextContent('It can’t be published yet. One thing needs fixing first: The emergency address is not validated yet.')
    expect(kept).toHaveTextContent('To add Cy’s phone, publish first')
    expect(within(kept).getByRole('link', { name: 'Open Phone system' })).toHaveAttribute('href', '/org/t1/phone-system')
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()               // nothing a button can fix
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.path === `${B}/phone-system/publish`)).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText('Not yet on the phones')).toBeInTheDocument()                          // the page still says it waits
  })

  it('says a failed server save in the dialog, shows the form again with the focus on the button, and sends nothing', async () => {
    const { routes, s } = backend()
    const d = s.draft
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: new Response(JSON.stringify({ detail: { code: 'invalid_document', detail: 'x', errors: [{ path: 'users.u-cy.email', message: 'bad' }] } }), { status: 422 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Email: bad')
    expect(screen.getAllByRole('alert')).toHaveLength(1)                                             // once: the page’s own copy waits while a dialog is open
    expect(within(dialog).getByRole('button', { name: 'Add user' })).toHaveFocus()
    expect(s.draft).toBe(d)
    expect(calls.some((c) => c.path === `${B}/phone-system/publish`)).toBe(false)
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
    expect(screen.getByText(/Adding, editing or removing a user goes to the phones as soon as you confirm it\. Where calls ring is saved, and goes to the phones when you publish/)).toBeInTheDocument()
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
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed Version 2 did not go to the phones: publish failed: the engine did not take the change (Photon has been told); version 1 restored. The Phone system page has the details.')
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
    expect(screen.getByRole('link', { name: 'Open Phone system' })).toHaveAttribute('href', '/org/t1/phone-system')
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

  it('during Photon’s maintenance a change is saved and said to go live after it: nothing is asked, sent or offered, on a page that already has changes waiting', async () => {
    const HELD = 'Photon is preparing maintenance on this phone system. Your changes are saved and go live after it.'
    const { routes, s } = backend({ held: HELD, draft: doc({ users: { ...doc().users, 'u-old': { name: 'Old Hand', site: 's1', extension: '150' } } }) })
    const { calls } = renderApp(<UsersPage />, { routes })
    expect(await screen.findByRole('note')).toHaveTextContent(`Not yet on the phones. 1 user added. ${HELD}`)
    expect(screen.getByRole('note')).not.toHaveTextContent('Publish sends them')
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('Cy is saved, but it is not on the phones yet.')
    expect(kept).toHaveTextContent(HELD)
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.path === `${B}/phone-system/publish`)).toBe(false)
  })

  it('a maintenance that began after the page loaded is said in the same words, with no button that cannot work', async () => {
    const HELD = 'Photon is preparing maintenance on this phone system.'
    const o: Parameters<typeof backend>[0] = {}
    const { routes, s } = backend(o)
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    o.held = HELD
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(`not on the phones yet.${HELD}`)
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.path === `${B}/phone-system/publish`)).toBe(false)
  })

  it('during the maintenance no form says that its button puts anything on the phones', async () => {
    const HELD = 'Photon is preparing maintenance on this phone system.'
    const { routes } = backend({ held: HELD, removal: { 'u-ben': OK } })
    renderApp(<UsersPage />, { routes })
    expect(await screen.findByText(HELD)).toBeInTheDocument()                                      // said before anybody changes anything
    expect(screen.queryByText(/goes to the phones as soon as you confirm it/)).toBeNull()
    for (const [button, title] of [['Add user', 'Add user'], ['Edit Ada Front', 'Edit Ada Front'], ['Remove Ben Office', 'Remove Ben Office']]) {
      await userEvent.click(screen.getByRole('button', { name: button }))
      const dialog = await screen.findByRole('dialog', { name: title })
      expect(await within(dialog).findByText(new RegExp(HELD))).toBeInTheDocument()
      expect(dialog).not.toHaveTextContent(/puts them on the phones|puts the change on the phones|as soon as you press/)
      await userEvent.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    }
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
    expect(within(dialog).getByText('Saving puts the change on the phones.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText('The change to Ada Lovelace is on the phones')).toBeInTheDocument()
    expect(within(dialog).getByRole('status')).toHaveTextContent('Their extension is still 100. 4 of 4 test calls passed.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(s.draft.users!['u-ada']).toEqual({ name: 'Ada Lovelace', site: 's1', extension: '100', ring: 'desk', caller_id: '+17245550111', voicemail: false, direct_number: '+17245550123', show: 'direct' })
    expect(s.draft.users!['u-ben']).toEqual(d.users!['u-ben'])
    expect(s.published).toBe(s.draft)
    expect(screen.queryByText('Change not yet on the phones')).toBeNull()                            // it is there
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
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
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
  it('says exactly what happens to the phones for a user on them, removes only after the button, and then takes them off the phones', async () => {
    const { routes, s } = backend({ removal: { 'u-ben': OK } })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    expect(await within(dialog).findByText(/Extension 101 and Ben Office’s voicemail box are deleted from the phones as soon as you press the button, and the number can be used again\./)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove Ben Office' }))
    expect(await within(dialog).findByText('Ben Office is off the phone system')).toBeInTheDocument()
    expect(within(dialog).getByRole('status')).toHaveTextContent('Extension 101 and Ben Office’s voicemail box are deleted from the phones, and the number can be used again. 4 of 4 test calls passed.')
    expect(s.draft.users!['u-ben']).toBeUndefined()
    expect(s.published).toBe(s.draft)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByText(/Removed, and still on the phones/)).toBeNull()
    expect(screen.queryByText(/Not yet on the phones/)).toBeNull()
  })

  it('tells a user whose extension was set up by hand, and that PhotonVox took over, what it cannot see (the API’s note), and says nothing of the sort otherwise', async () => {
    const note = 'This extension was set up by hand before PhotonVox managed the phone system. PhotonVox cannot see what else was set up by hand on the engine (a dial plan that sends calls to this extension, for example), so ask whoever set it up if you are not sure.'
    const { routes } = backend({ removal: { 'u-ben': { ...OK, note }, 'u-ada': OK } })
    const { unmount } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    expect(await within(dialog).findByText(note)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Remove Ben Office' })).toBeEnabled()
    unmount()
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ada Front' }))
    const plain = await screen.findByRole('dialog', { name: 'Remove Ada Front' })
    expect(await within(plain).findByRole('button', { name: 'Remove Ada Front' })).toBeEnabled()
    expect(within(plain).queryByText(/set up by hand/)).toBeNull()
  })

  it('for a user never published, says nothing on the phones changes', async () => {
    const draft = doc()
    const { routes } = backend({ draft, published: doc({ users: { 'u-ada': draft.users!['u-ada'] } }), removal: { 'u-ben': OK } })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('They have not been put on the phones, so nothing on the phones changes. They just come off this list.')).toBeInTheDocument()
    await userEvent.click(await within(screen.getByRole('dialog')).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await screen.findByText('Ben Office is taken off the list')).toBeInTheDocument()
    expect(screen.getByText('They were never on the phones, so nothing on the phones changed.')).toBeInTheDocument()
    expect(calls.some((c) => c.path === `${B}/phone-system/publish`)).toBe(false)                    // nothing to send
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
    expect(whyNotPublishable({ ...ps, held: 'Photon is preparing maintenance.' }, true)).toBe('Photon is preparing maintenance.')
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

it('Tab wraps from a message the dialog moved the focus to, when no control comes after it (and Shift+Tab when none comes before)', async () => {
  renderApp(<><button>Behind</button><Modal title="Test" onClose={() => {}}><p tabIndex={-1}>News</p></Modal></>, { routes: {}, bare: true })
  const news = screen.getByText('News')
  news.focus()
  await userEvent.tab()                                                                              // nothing after it: round to the first control, the ✕
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
  news.focus()
  await userEvent.tab({ shift: true })                                                               // the ✕ is before it: the browser’s own step back
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
  document.querySelector<HTMLElement>('.ph-modal')!.insertAdjacentHTML('afterbegin', '<p id="top" tabindex="-1">Top</p>')
  document.getElementById('top')!.focus()
  await userEvent.tab({ shift: true })                                                               // nothing before it: round to the last
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
})

it('Shift+Tab from a message with controls before it and after it steps back to the one before, not round to the last', async () => {
  renderApp(<Modal title="Test" onClose={() => {}}><button>Before</button><p tabIndex={-1}>News</p><button>After</button></Modal>, { routes: {}, bare: true })
  screen.getByText('News').focus()
  await userEvent.tab({ shift: true })
  expect(screen.getByRole('button', { name: 'Before' })).toHaveFocus()                               // wrapping to the last control would be After
  screen.getByText('News').focus()
  await userEvent.tab()
  expect(screen.getByRole('button', { name: 'After' })).toHaveFocus()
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
    await userEvent.click(await within(other).findByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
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
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Done' }))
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
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))                  // the second try is on the new copy: Ben’s removal is waiting there
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Publishing this also puts 1 other waiting change on the phones: Ben Office removed.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish everything' }))
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('the keyboard stays in a dialog while it works', () => {
  it('keeps the focus in the dialog: on the button after a refused save, and on Remove after a refusal', async () => {
    const { routes } = backend({ removal: { 'u-ben': OK } })
    const refuse = new Response(JSON.stringify({ detail: 'Not allowed for this site.' }), { status: 403 })
    const { unmount } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: refuse } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    within(dialog).getByRole('button', { name: 'Add user' }).focus()
    await userEvent.keyboard('{Enter}')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not allowed for this site.')
    expect(within(dialog).getByRole('button', { name: 'Add user' })).toHaveFocus()                  // never dropped to the page behind
    unmount()
    renderApp(<UsersPage />, { routes: { ...routes, [`DELETE ${B}/phone-system/users/u-ben`]: new Response(JSON.stringify({ detail: { code: 'user_has_phone', detail: 'This user has a phone.' } }), { status: 409 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const remove = await within(await screen.findByRole('dialog')).findByRole('button', { name: 'Remove Ben Office' })
    remove.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('This user has a phone.')).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove Ben Office' })).toHaveFocus()
  })

  it('while it is being put on the phones the focus stays in the dialog, on the news, which is read out; and it keeps going if the dialog is closed', async () => {
    const { routes, s } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return (routes[`POST ${B}/phone-system/publish`] as () => unknown)() } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Cy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add user' }))
    const working = await within(dialog).findByRole('status')
    expect(working).toHaveTextContent('Adding Cy to the phone system…')
    expect(working).toHaveTextContent('Sending it to the phones. You can close this: it keeps going, and the page shows how it ended.')
    expect(working).toHaveFocus()
    await userEvent.tab()
    expect(within(dialog).getByRole('button', { name: 'Close, keep going' })).toHaveFocus()          // the trap holds: the only controls are in the dialog
    expect(screen.getByRole('button', { name: 'Add user' })).toBeDisabled()                          // and no second change is started meanwhile
    await userEvent.keyboard('{Escape}')                                                             // closing it does not stop it
    expect(screen.queryByRole('dialog')).toBeNull()
    const banner = await screen.findByRole('status')
    expect(banner).toHaveTextContent('Adding Cy to the phone system…')                               // the page shows it
    release()
    expect(await screen.findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
    expect(screen.queryByText(/Version 2/)).toBeNull()                                              // said once, by the change, not again by the publish message
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByText('Cy is on the phone system')).toBeNull()
    expect(screen.getByRole('button', { name: 'Add user' })).toBeEnabled()
  })
})

// ---- the change publishes itself (docs/ENGINE.md "The Users page") ----

const json = (status: number, body: unknown) => () => new Response(JSON.stringify(body), { status })
const WAITING = () => doc({ users: { ...doc().users, 'u-old': { name: 'Old Hand', site: 's1', extension: '150' } }, menus: { main: { greeting: 'Hello', options: {} } } })
const openAdd = async (name = 'Cy') => {
  await userEvent.click(await screen.findByRole('button', { name: 'Add user' }))
  const dialog = await screen.findByRole('dialog', { name: 'Add user' })
  await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), name)
  return dialog
}
const press = (dialog: HTMLElement, name: string) => userEvent.click(within(dialog).getByRole('button', { name }))

describe('when other changes are waiting', () => {
  it('asks before sending them: names each, and sends nothing until the person chooses', async () => {
    const { routes, s } = backend({ draft: WAITING(), published: doc() })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const ask = await within(dialog).findByRole('status')
    expect(ask).toHaveTextContent('Publishing this also puts 2 other waiting changes on the phones: Old Hand added and changes to menus.')
    expect(ask).toHaveFocus()
    expect(calls.some((c) => c.method === 'PUT' || c.method === 'POST')).toBe(false)                // not saved, not sent
    expect(within(dialog).getByText(/Publish everything sends them with Cy’s adding\. Save only keeps this change and sends nothing yet\./)).toBeInTheDocument()
    await press(dialog, 'Publish everything')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
    expect(s.draft.users!['u-old']).toBeDefined()                                                    // what waited went too, as agreed
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
  })

  it('"Save only" keeps the change and sends nothing, and says how it goes later', async () => {
    const { routes, s } = backend({ draft: WAITING(), published: doc() })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('status')
    await press(dialog, 'Save only (publish later)')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('Cy is saved, but it is not on the phones yet.')
    expect(kept).toHaveTextContent('It goes to the phones when you publish: the Publish button at the top of the page, or the Phone system page.')
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(s.published).not.toBe(s.draft)
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await press(dialog, 'Done')
    expect(screen.getByRole('button', { name: 'Publish' })).toBeEnabled()                           // the header Publish is still the way
    expect(screen.getAllByText('Not yet on the phones', { selector: '.ph-badge' })).toHaveLength(2)                // Old Hand’s and Cy’s
  })

  it('"Back" returns to the form with what was typed, and Escape puts the question away; neither saves', async () => {
    const { routes } = backend({ draft: WAITING(), published: doc() })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd('Cy Typed')
    await press(dialog, 'Add user')
    await within(dialog).findByRole('status')
    await press(dialog, 'Back')
    expect(within(dialog).getByRole('textbox', { name: 'Name' })).toHaveValue('Cy Typed')
    expect(within(dialog).getByRole('button', { name: 'Add user' })).toHaveFocus()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('status')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByText(/Publishing this also puts/)).toBeNull()
    expect(calls.some((c) => c.method === 'PUT' || c.method === 'POST')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Add user' }))                         // a new dialog starts clean
    expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('')
  })

  it('says one waiting change in the singular, and a changed or earlier-changed user by name', async () => {
    const d = doc({ users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100' }, 'u-ben': { name: 'Benjamin Office', site: 's1', extension: '101', voicemail: true } } })
    const { routes } = backend({ draft: d, published: doc() })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await press(dialog, 'Save')
    // Ada’s own earlier change (the email gone) and Ben’s are both waiting
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Publishing this also puts 2 other waiting changes on the phones: Benjamin Office changed and earlier changes to Ada Front.')
    await press(dialog, 'Back')
    await press(dialog, 'Cancel')
    await userEvent.click(screen.getByRole('button', { name: 'Edit Benjamin Office' }))
    const other = await screen.findByRole('dialog', { name: 'Edit Benjamin Office' })
    await press(other, 'Save')
    expect(await within(other).findByRole('status')).toHaveTextContent('Publishing this also puts 2 other waiting changes on the phones: Ada Front changed and earlier changes to Benjamin Office.')
  })

  it('asks the same way before taking a user off the phones', async () => {
    const { routes, s } = backend({ draft: WAITING(), published: doc(), removal: { 'u-ben': OK } })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Publishing this also puts 2 other waiting changes on the phones: Old Hand added and changes to menus.')
    expect(within(dialog).getByText(/Publish everything sends them with Ben Office’s removal\./)).toBeInTheDocument()
    expect(s.draft.users!['u-ben']).toBeDefined()                                                    // not taken out yet
    await press(dialog, 'Back')
    expect(within(dialog).getByRole('button', { name: 'Remove Ben Office' })).toHaveFocus()
    await press(dialog, 'Cancel')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('names the whole change in the question for an edit, and sends it on "Publish everything"', async () => {
    const { routes, s } = backend({ draft: WAITING(), published: doc() })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await press(dialog, 'Save')
    expect(await within(dialog).findByText(/Publish everything sends them with the change to Ada Front\./)).toBeInTheDocument()
    await press(dialog, 'Publish everything')
    expect(await within(dialog).findByText('The change to Ada Front is on the phones')).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
  })

  it('something that turned up while it was saving is not sent: it is told, and asked about', async () => {
    const { routes, s } = backend()
    // Someone else’s change lands between the question (none) and the save: the save’s answer shows a menu change besides this one.
    const put = routes[`PUT ${B}/phone-system/draft`] as (b: unknown) => PhoneSystemSummary
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (b: unknown) => {
      const out = put(b)
      s.draft = { ...s.draft, menus: { main: { greeting: 'Hi', options: {} } } }
      return { ...out, unpublished: { ...out.unpublished!, other: ['menus'] } }
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('More changes were waiting by the time this saved (changes to menus). Nothing was sent to the phones.')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await press(dialog, 'Publish now')                                                               // asks, since more waits than was agreed
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Publishing this also puts 1 other waiting change on the phones: changes to menus.')
    expect(within(dialog).getByText('They are saved and not on the phones yet.')).toBeInTheDocument()
    await press(dialog, 'Not now')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It goes to the phones when you publish')
    await press(dialog, 'Done')
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText(/Version 2 is on the phones/)).toBeInTheDocument()
  })

  it('and when it is asked about again, "Publish everything" sends what was saved', async () => {
    const { routes, s } = backend()
    const put = routes[`PUT ${B}/phone-system/draft`] as (b: unknown) => PhoneSystemSummary
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (b: unknown) => {
      const out = put(b)
      s.draft = { ...s.draft, menus: { main: { greeting: 'Hi', options: {} } } }
      return { ...out, unpublished: { ...out.unpublished!, other: ['menus'] } }
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('alert')
    await press(dialog, 'Publish now')
    await within(dialog).findByRole('status')
    await press(dialog, 'Publish everything')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    expect(s.published).toBe(s.draft)
  })
})

describe('when the phones do not take it', () => {
  it('says plainly that the phones are as they were, with the reason, keeps the change, and publishes again on request', async () => {
    const { routes, s } = backend({ ends: 'failed' })
    renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const failed = await within(dialog).findByRole('alert')
    expect(failed).toHaveTextContent('Not on the phones It didn’t go through; the phones are as they were.')
    expect(failed).toHaveTextContent('The phone system did not take the change. Photon has been told.')
    expect(failed).not.toHaveTextContent('version 1 restored')
    expect(failed).toHaveTextContent('Cy is kept in your list, waiting to go to the phones.')
    expect(failed).toHaveFocus()
    expect(within(failed).getByRole('link', { name: 'Open Phone system' })).toHaveAttribute('href', '/org/t1/phone-system')
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(screen.getAllByRole('alert')).toHaveLength(1)                                             // not also on the page behind
    s.ends = 'ready'
    await press(dialog, 'Publish again')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
  })

  it.each([['Photon has been told', 'Photon has been told.'], ['contact Photon', 'Contact Photon.']])('does not claim the phones were put back when putting them back failed too (%s)', async (told, words) => {
    const { routes, s } = backend({ ends: 'failed' })
    const versions = routes[`GET ${B}/phone-system/versions`] as () => Version[]
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: () => versions().map((v) => (v.state === 'failed'
      ? { ...v, error: `publish failed: the engine did not take the change (${told}); putting the previous version back failed too (${told})` } : v)) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const failed = await within(dialog).findByRole('alert')
    expect(failed).toHaveTextContent(`It didn’t go through, and putting the phones back may not have worked. PhotonVox tries again by itself. ${words}`)
    expect(failed).not.toHaveTextContent('the phones are as they were')
    expect(failed).toHaveTextContent(`The phone system did not take the change. ${words}`)
    expect(s.draft.users!['u-cy']).toBeDefined()
  })

  it('a failure with no reason still says it did not go through, for an edit and a removal too', async () => {
    const { routes } = backend({ ends: 'failed', removal: { 'u-ben': OK } })
    const versions = routes[`GET ${B}/phone-system/versions`] as () => Version[]
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: () => versions().map((v) => (v.state === 'failed' ? { ...v, error: '' } : v)) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await press(dialog, 'Save')
    const failed = await within(dialog).findByRole('alert')
    expect(failed).toHaveTextContent('The change to Ada Front is kept, waiting to go to the phones.')
    expect(failed.querySelectorAll('p')).toHaveLength(3)                                             // the headline, the next step and the Overview: no empty reason
    await press(dialog, 'Done')
    cleanup()
    const again = backend({ ends: 'failed', removal: { 'u-ben': OK } }).routes
    renderApp(<UsersPage />, { routes: { ...again, [`GET ${B}/phone-system/versions`]: () => (again[`GET ${B}/phone-system/versions`] as () => Version[])().map((v) => (v.state === 'failed' ? { ...v, error: '' } : v)) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const rm = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(rm).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await within(rm).findByRole('alert')).toHaveTextContent('Ben Office is still taken off your list, waiting to go to the phones.')
  })

  it.each([
    ['busy', 409, 'Version 3 is still being published.', true],
    ['not_allowed_change', 403, 'Your access is limited to some sites: this would publish changes to other sites or to the whole organization. Ask an admin of the whole organization to publish it.', false],
    ['draft_changed', 409, 'The phone system was changed by someone else a moment ago. Nothing was published: look at what is waiting, then publish again.', true],
  ])('a publish refused with %s: the change is kept, the API’s sentence is shown, and Publish now is offered only where it can help', async (code, status, detail, retry) => {
    const { routes, s } = backend()
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: json(status, { detail: { code, detail } }) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('Cy is saved, but it is not on the phones yet.')
    expect(kept).toHaveTextContent(detail)
    expect(!!within(dialog).queryByRole('button', { name: 'Publish now' })).toBe(retry)
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    expect(screen.getAllByRole('alert')).toHaveLength(1)                                             // the page’s own publish error stays quiet: this is the answer
  })

  it('"Publish now" after a refusal sends it, and shows it on the phones', async () => {
    const { routes, s } = backend()
    let refuse = true
    const post = routes[`POST ${B}/phone-system/publish`] as (b: unknown) => unknown
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: (b: unknown) => (refuse ? new Response(JSON.stringify({ detail: { code: 'busy', detail: 'Version 3 is still being published.' } }), { status: 409 }) : post(b)) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('alert')
    refuse = false
    await press(dialog, 'Publish now')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(s.published).toBe(s.draft)
  })

  it('a network failure while asking for the publish is said in words too', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: () => { throw new TypeError('network down') } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Can’t reach the server. Check your connection and try again.')
    expect(within(dialog).getByRole('button', { name: 'Publish now' })).toBeInTheDocument()
  })

  it('does not ask for a publish while another is running: saves, says so, and offers Publish now', async () => {
    const { routes, s } = backend({ versions: [V(2, 'publishing'), V(1, 'ready')] })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('It can’t be published yet. A version is being published now.')
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    expect(within(dialog).getByRole('button', { name: 'Publish now' })).toBeInTheDocument()
  })

  it('a problem the save itself brings is told, with the way to the Overview, and nothing is sent', async () => {
    const { routes } = backend()
    const put = routes[`PUT ${B}/phone-system/draft`] as (b: unknown) => PhoneSystemSummary
    const problems = [{ path: 'users.u-cy.extension', code: 'x', message: 'That extension is taken.' }, { path: 'b', code: 'y', message: 'Second.' }]
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (b: unknown) => ({ ...put(b), problems }) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('It can’t be published yet. 2 things need fixing first: That extension is taken.')
    expect(within(kept).getByRole('link', { name: 'Open Phone system' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()
  })

  it('says what the phones are doing while a version runs: waiting, then sending and checking', async () => {
    const { routes } = backend()
    let looks = 0
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: () => (looks++ < 1 ? [V(1, 'ready')] : looks < 4 ? [V(2, 'queued'), V(1, 'ready')] : looks < 7 ? [V(2, 'publishing'), V(1, 'ready')] : [V(2, 'ready'), V(1, 'superseded')]) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText(/Waiting its turn to go to the phones\./)).toBeInTheDocument()
    expect(await within(dialog).findByText(/Sending it to the phones and checking it with test calls\. This takes a minute or so\./)).toBeInTheDocument()
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
  })

  it('an API that does not say what waits saves the change and leaves publishing to the person', async () => {
    const { routes } = backend()
    const get = routes[`GET ${B}/phone-system`] as () => PhoneSystemSummary
    const bare = () => { const { unpublished: _u, ...rest } = get(); return rest }
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system`]: bare } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It goes to the phones when you publish.')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('a save that changes nothing says so and sends nothing', async () => {
    const same = doc({ users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', voicemail: true, show: 'site' }, 'u-ben': doc().users!['u-ben'] } })
    const { routes } = backend({ draft: same, published: same })
    const { calls } = renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await press(dialog, 'Save')
    expect(await within(dialog).findByRole('status')).toHaveTextContent('SavedNothing is different from what is on the phones, so nothing was sent.')
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toBe(false)
  })

  it('a version the list does not show yet is waited for, not shown as done', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: [V(1, 'ready')] } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Waiting to hear how it went.')
  })
})

describe('when the dialog is closed while it goes on', () => {
  it('a publish that fails is shown on the page, with the same words and Publish again', async () => {
    const { routes, s } = backend({ ends: 'failed' })
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    const post = routes[`POST ${B}/phone-system/publish`] as () => unknown
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return post() } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByText(/Adding Cy to the phone system…/)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: /Publish/ })).toBeDisabled()                           // nothing else is started meanwhile
    expect(screen.getByRole('button', { name: 'Edit Ada Front' })).toBeDisabled()
    release()
    const banner = await screen.findByRole('alert')
    expect(banner).toHaveTextContent('It didn’t go through; the phones are as they were.')
    expect(s.draft.users!['u-cy']).toBeDefined()
    s.ends = 'ready'
    await userEvent.click(within(banner).getByRole('button', { name: 'Publish again' }))
    expect(await screen.findByText('Cy is on the phone system')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByText('Cy is on the phone system')).toBeNull()
  })

  it('a save that is refused after the dialog was closed is not lost: the page says it', async () => {
    const { routes } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: async () => { await held; return new Response(JSON.stringify({ detail: 'Not allowed for this site.' }), { status: 403 }) } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByText(/Adding Cy to the phone system…/)
    await userEvent.keyboard('{Escape}')
    release()
    const banner = await screen.findByRole('alert')
    expect(banner).toHaveTextContent('Cy was not added.')
    expect(banner).toHaveTextContent('Not allowed for this site.')
    await userEvent.click(within(banner).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a publish that has to wait is shown as waiting, and a change that ended while closed is kept on the page until dismissed', async () => {
    const { routes, s } = backend({ removal: { 'u-ben': OK } })
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })          // the publish ends after the dialog was closed, however slow the machine is
    const post = routes[`POST ${B}/phone-system/publish`] as () => unknown
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return post() } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove Ben Office' }))
    await within(dialog).findByText(/Taking Ben Office off the phone system…/)
    await userEvent.keyboard('{Escape}')
    release()
    const banner = await screen.findByText('Ben Office is off the phone system')
    expect(banner.closest('[role]')).toHaveAttribute('role', 'status')
    expect(s.published).toBe(s.draft)
  })
})

describe('Also set up a phone for them', () => {
  const where = () => <Where />
  it('goes straight on to Add phones with the site and the user chosen once they are on the phones', async () => {
    const { routes } = backend()
    renderApp(<><UsersPage />{where()}</>, { routes })
    const dialog = await openAdd('Cy New')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await press(dialog, 'Add user')
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/org/t1/phones/add?site=s1&user=u-cy-new'))
  })

  it('does not go on when the person closed the dialog first, and the page still offers it once they are on the phones', async () => {
    const { routes } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    const post = routes[`POST ${B}/phone-system/publish`] as () => unknown
    renderApp(<><UsersPage />{where()}</>, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return post() } } })
    const dialog = await openAdd('Cy New')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await press(dialog, 'Add user')
    await within(dialog).findByText(/Adding Cy New to the phone system…/)
    await userEvent.keyboard('{Escape}')
    release()
    expect(await screen.findByText('Cy New is on the phone system')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/')
    expect(screen.getByTestId('where')).not.toHaveTextContent('phones/add')
  })

  it('does not go on when it did not reach the phones, and says to publish first', async () => {
    const { routes } = backend({ ends: 'failed' })
    renderApp(<><UsersPage />{where()}</>, { routes })
    const dialog = await openAdd('Cy New')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It didn’t go through')
    expect(screen.getByTestId('where')).not.toHaveTextContent('phones/add')
  })

  it('shows "Opening Add phones…" in the result for the short moment before it goes', async () => {
    const { routes } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: async () => { await held; return (routes[`GET ${B}/phone-system/versions`] as () => Version[])() } } })
    const dialog = await openAdd('Cy New')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText(/Adding Cy New to the phone system…/)).toBeInTheDocument()
    release()
    expect(await screen.findByText(/Their extension is 102\..*Opening Add phones…|Opening Add phones…/)).toBeInTheDocument()
  })
})

function Where() {
  const l = useLocation()
  return <p data-testid="where">{l.pathname}{l.search}</p>
}

// ---- the review's findings on the one-step flow (2026-12-14) ----

describe('when someone changed the phones by hand on the engine', () => {
  const HAND = { status: 'changed' as const, drift: { changed: 3, missing: 1 } }
  const PUT_BACK = 'The phones were changed by hand on the engine (3 changes, 1 removed). Publishing puts PhotonVox’s saved version back over them.'

  it('asks before an add, naming the hand changes, and sends nothing until the person chooses', async () => {
    const { routes, s } = backend({ ...HAND })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('status')).toHaveTextContent(PUT_BACK)
    expect(calls.some((c) => c.method === 'PUT' || c.method === 'POST')).toBe(false)
    expect(s.draft.users!['u-cy']).toBeUndefined()
    await press(dialog, 'Publish anyway')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    expect(s.published).toBe(s.draft)
  })

  it('"Save only" keeps the change and does not publish over the hand changes', async () => {
    const { routes, s } = backend({ ...HAND })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('status')
    await press(dialog, 'Save only (publish later)')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It goes to the phones when you publish')
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('asks the same way for an edit and a removal, and says both when other changes wait too', async () => {
    const { routes } = backend({ ...HAND, draft: WAITING(), published: doc(), removal: { 'u-ben': OK } })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Ada Front' }))
    const edit = await screen.findByRole('dialog', { name: 'Edit Ada Front' })
    await press(edit, 'Save')
    const asking = await within(edit).findByRole('status')
    expect(asking).toHaveTextContent('Publishing this also puts 2 other waiting changes on the phones')
    expect(asking).toHaveTextContent(PUT_BACK)
    await press(edit, 'Back')
    await press(edit, 'Cancel')
    await userEvent.click(screen.getByRole('button', { name: 'Remove Ben Office' }))
    const rm = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(rm).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await within(rm).findByRole('status')).toHaveTextContent(PUT_BACK)
  })

  it('a hand change that turned up while it was saving is told and asked about, not sent', async () => {
    const { routes } = backend()
    const put = routes[`PUT ${B}/phone-system/draft`] as (b: unknown) => PhoneSystemSummary
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (b: unknown) => ({ ...put(b), status: 'changed' as const, drift: { checked_at: null, changed: 2, missing: 0, extra: [] } }) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The phones were changed by hand on the engine (2 changes). Nothing was sent to the phones.')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('says nothing about it when the phones are as PhotonVox left them', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(screen.queryByText(/changed by hand/)).toBeNull()
  })
})

describe('a publish refused because the draft changed', () => {
  it('reads the page again, so Publish now asks about what is there now and then sends it', async () => {
    const { routes, s } = backend()
    const post = routes[`POST ${B}/phone-system/publish`] as (b: unknown) => unknown
    let once = true
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: (b: unknown) => {
      if (once) { once = false; s.draft = { ...s.draft, menus: { main: { greeting: 'Hi', options: {} } } }; s.stamp++ }          // another admin saved a menu right after this save
      return post(b)
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('changed by someone else a moment ago')
    const reads = calls.filter((c) => c.method === 'GET' && c.path === `${B}/phone-system`).length
    expect(reads).toBeGreaterThanOrEqual(3)                                                           // the page read it again after the refusal
    await press(dialog, 'Publish now')
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Publishing this also puts 1 other waiting change on the phones: changes to menus.')
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)                                  // asked first: nothing sent unseen
    await press(dialog, 'Publish everything')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2)
    expect(s.published).toBe(s.draft)
  })

  it('a second Publish now press while it reads does not ask twice', async () => {
    const { routes, s } = backend()
    const post = routes[`POST ${B}/phone-system/publish`] as (b: unknown) => unknown
    let once = true
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: (b: unknown) => {
      if (once) { once = false; s.stamp++ }
      return post(b)
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('alert')
    await press(dialog, 'Publish now')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
  })
})

describe('a version the page cannot see right after it was sent', () => {
  it('is looked for again, and the page does not stay locked or waiting when one read failed', async () => {
    const { routes } = backend()
    const versions = routes[`GET ${B}/phone-system/versions`] as () => Version[]
    let reads = 0
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: () => {
      reads++
      if (reads === 2) return new Response(JSON.stringify({ detail: 'busy' }), { status: 503 })           // the read right after the publish was queued
      return versions()
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()            // found by the next look, with no reload
    expect(reads).toBeGreaterThanOrEqual(3)
  })

  it('does not lock the page while it is unknown, and after a while says it was sent but cannot be seen, with the Overview', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: [V(1, 'ready')] } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Waiting to hear how it went.')
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Add user' })).toBeEnabled()                               // not locked behind a change that cannot be seen
    const banner = await screen.findByText(/can’t see how it went/)
    expect(banner.closest('[role]')).toHaveTextContent('Cy was sent to the phones')
    expect(within(banner.closest('[role]') as HTMLElement).getByRole('link', { name: 'Phone system' })).toHaveAttribute('href', '/org/t1/phone-system')
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByText(/can’t see how it went/)).toBeNull()
  })

  it('a change that is being published says so in the dialog when the server cannot be reached, and can be closed by a button', async () => {
    const { routes } = backend()
    const versions = routes[`GET ${B}/phone-system/versions`] as () => Version[]
    let down = false
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/versions`]: () => (down ? new Response('nope', { status: 502 }) : versions()),
      [`POST ${B}/phone-system/publish`]: () => { down = true; return V(2, 'queued') } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText(/can’t reach the server just now/)).toBeInTheDocument()
    expect(dialog.querySelector('.ph-spinner')).not.toBeNull()
    await press(dialog, 'Close, keep going')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Adding Cy to the phone system…')               // the page keeps showing it
  })
})

describe('what a failed version says about the phones', () => {
  const failing = (error: string) => {
    const { routes } = backend({ ends: 'failed', error })
    return renderApp(<UsersPage />, { routes })
  }
  it('an interrupted publish is not reported as the phones being as they were', async () => {
    failing('publish interrupted (PhotonVox stopped while publishing it); the engine may hold part of it: publish again or undo')
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const failed = await within(dialog).findByRole('alert')
    expect(failed).toHaveTextContent('It may not have gone through, and the phones may hold part of it.')
    expect(failed).toHaveTextContent('PhotonVox was restarted while this was going to the phones.')
    expect(failed).not.toHaveTextContent('the phones are as they were')
    expect(failed).not.toHaveTextContent('the engine may hold')
    expect(within(dialog).getByRole('button', { name: 'Publish again' })).toBeInTheDocument()
  })

  it.each([
    ['the engine wrote nothing', '1 of 6 checks failed; the first: inbound +17245550110; refused before anything was written to the engine'],
    ['the previous version was put back', 'publish failed: the engine did not take the change (Photon has been told); version 3 restored'],
    ['it removed what it wrote', 'publish failed: a number is already in use on the engine by another organization (Photon has been told); removed what it had written'],
    ['it failed before the engine', 'not publishable: the app’s gateway was turned off'],
    ['it could not even prepare it', 'publish failed: PhotonVox could not prepare it (Photon has been told)'],
  ])('says the phones are as they were only when %s', async (_why, error) => {
    failing(error)
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It didn’t go through; the phones are as they were.')
  })

  it('an error nobody recognized is not reported as the phones being as they were', async () => {
    failing('something new')
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('It may not have gone through, and the phones may hold part of it.')
  })

  it('says a failed test call in plain words, with a capital and a full stop', async () => {
    failing('1 of 6 checks failed; the first: inbound +17245550110; refused before anything was written to the engine')
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const failed = await within(dialog).findByRole('alert')
    expect(failed).toHaveTextContent('1 of 6 test calls did not ring where they should; the first was a call in to (724) 555-0110.')
    expect(failed).not.toHaveTextContent('checks failed')
    expect(failed).not.toHaveTextContent('inbound')
  })

  it('turns the engine’s sentences into plain ones', () => {
    expect(reasonOf('publish failed: the engine did not take the change (Photon has been told); version 2 restored')).toBe('The phone system did not take the change. Photon has been told.')
    expect(reasonOf('not publishable: the app’s gateway was turned off.')).toBe('The app’s gateway was turned off.')
    expect(reasonOf('')).toBe('')
    expect(reasonOf('2 of 4 checks failed; the first: outbound 9115550100')).toContain('the first was the outbound call to')
    expect(outcomeOf('')).toBe('unsure')
    expect(outcomeOf('x; putting the previous version back failed too (Photon has been told)')).toBe('stuck')
  })
})

describe('"Also set up a phone" when the dialog was closed meanwhile', () => {
  it('does not say it is opening Add phones, and offers a link to it on the page', async () => {
    const { routes } = backend()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    const post = routes[`POST ${B}/phone-system/publish`] as () => unknown
    renderApp(<><UsersPage /><Where /></>, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return post() } } })
    const dialog = await openAdd('Cy New')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Also set up a phone for them' }))
    await press(dialog, 'Add user')
    await within(dialog).findByText(/Adding Cy New to the phone system…/)
    await userEvent.keyboard('{Escape}')
    release()
    const done = await screen.findByText('Cy New is on the phone system')
    const banner = done.closest('[role]') as HTMLElement
    expect(banner).not.toHaveTextContent('Opening Add phones')
    expect(within(banner).getByRole('link', { name: 'Add a phone for Cy New' })).toHaveAttribute('href', '/org/t1/phones/add?site=s1&user=u-cy-new')
  })

  it('a person who cannot add phones is offered no link', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes, me: view('vox.phone_system.build') })
    const dialog = await openAdd('Cy New')
    await press(dialog, 'Add user')
    await within(dialog).findByText('Cy New is on the phone system')
    expect(screen.queryByRole('link', { name: /Add a phone for/ })).toBeNull()
  })
})

describe('the second question after a failed publish', () => {
  it('has no Back: the change is already saved, so it cannot fall back to an empty form', async () => {
    const { routes, s } = backend({ draft: WAITING(), published: doc(), ends: 'failed' })
    renderApp(<UsersPage />, { routes })
    const dialog = await openAdd('Dee Newhire')
    await press(dialog, 'Add user')
    expect(await within(dialog).findByRole('button', { name: 'Back' })).toBeInTheDocument()            // the first question: nothing saved yet
    await press(dialog, 'Publish everything')
    await within(dialog).findByRole('alert')
    s.ends = 'failed'
    await press(dialog, 'Publish again')
    const again = await within(dialog).findByRole('status')
    expect(again).toHaveTextContent('Publishing this also puts')
    expect(within(dialog).queryByRole('button', { name: 'Back' })).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Not now' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('textbox', { name: 'Name' })).toBeNull()                       // never the entry form again
    expect(Object.values(s.draft.users!).filter((u) => u.name === 'Dee Newhire')).toHaveLength(1)
  })

  it('asks again when something else turned up between the question and the answer', async () => {
    const { routes, s } = backend()
    const put = routes[`PUT ${B}/phone-system/draft`] as (b: unknown) => PhoneSystemSummary
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`PUT ${B}/phone-system/draft`]: (b: unknown) => {
      const out = put(b)
      s.draft = { ...s.draft, menus: { main: { greeting: 'Hi', options: {} } } }
      return { ...out, unpublished: { ...out.unpublished!, other: ['menus'] } }
    } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByRole('alert')
    await press(dialog, 'Publish now')
    await within(dialog).findByRole('status')
    s.draft = { ...s.draft, groups: { everyone: { members: ['u-ada', 'u-cy'], strategy: 'sequence' } } }       // and one more, while the question is on the screen
    await press(dialog, 'Publish everything')
    const more = await within(dialog).findByRole('status')
    expect(more).toHaveTextContent('Publishing this also puts 2 other waiting changes')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })
})

describe('a problem that this change fixed', () => {
  it('does not hold the publish: it is saved first, and sent when the saved phone system has no problems', async () => {
    const o = { problems: [{ path: 'users.u-ben.extension', code: 'x', message: 'Ben’s extension clashes' }] as PhoneSystemSummary['problems'], removal: { 'u-ben': OK } }
    const { routes, s } = backend(o)
    const del = routes[`DELETE ${B}/phone-system/users/u-ben`] as () => unknown
    const { calls } = renderApp(<UsersPage />, { routes: { ...routes, [`DELETE ${B}/phone-system/users/u-ben`]: () => { o.problems = []; return del() } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Ben Office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Remove Ben Office' }))
    expect(await within(dialog).findByText('Ben Office is off the phone system')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    expect(s.published).toBe(s.draft)
  })

  it('a problem the change did not fix is still said, after the save, with nothing sent', async () => {
    const { routes, s } = backend({ problems: [{ path: 'users.u-ben.extension', code: 'x', message: 'Ben’s extension clashes' }] })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    const kept = await within(dialog).findByRole('alert')
    expect(kept).toHaveTextContent('It can’t be published yet. One thing needs fixing first: Ben’s extension clashes')
    expect(within(dialog).queryByRole('button', { name: 'Publish now' })).toBeNull()
    expect(s.draft.users!['u-cy']).toBeDefined()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })
})

describe('the PhotonVox app column after a change reaches the phones', () => {
  it('shows the user as on the phones, not "Publish first"', async () => {
    const { routes, s } = backend()
    const row = (user: string, name: string, extension: string) => ({ user, name, extension, site_id: 's1', email: null, link: null, suggested: [] })
    const links = () => ({ users: [row('u-ada', 'Ada Front', '100'), row('u-ben', 'Ben Office', '101'), ...(s.published?.users?.['u-cy'] ? [row('u-cy', 'Cy', '102')] : [])], people: [] })
    renderApp(<UsersPage />, { routes: { ...routes, [`GET ${B}/phone-system/links`]: links, [`GET ${B}/devices`]: { devices: [] }, [`GET ${B}/phone-system/pairing-codes`]: { codes: [] },
      [`GET ${B}/phone-system`]: () => ({ ...(routes[`GET ${B}/phone-system`] as () => PhoneSystemSummary)(), published_version: s.versions.filter((v) => v.state === 'ready').length }) } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    expect(await within(dialog).findByText('Cy is on the phone system')).toBeInTheDocument()
    await press(dialog, 'Done')
    const cy = (await screen.findByText('Cy')).closest('tr') as HTMLElement
    await waitFor(() => expect(cy).not.toHaveTextContent('Publish first'))
    expect(within(cy).getByRole('button', { name: 'Manage the PhotonVox app for Cy' })).toBeInTheDocument()
  })
})

describe('where the keyboard goes when a dialog closes', () => {
  it('goes to the page’s news when the button it came from is switched off, and to the heading when its row is gone', async () => {
    const { routes } = backend({ removal: { 'u-ben': OK } })
    let release: () => void = () => {}
    const held = new Promise<void>((r) => { release = r })
    const post = routes[`POST ${B}/phone-system/publish`] as () => unknown
    renderApp(<UsersPage />, { routes: { ...routes, [`POST ${B}/phone-system/publish`]: async () => { await held; return post() } } })
    const dialog = await openAdd()
    await press(dialog, 'Add user')
    await within(dialog).findByText(/Adding Cy to the phone system…/)
    await userEvent.keyboard('{Escape}')
    expect(document.activeElement).not.toBe(document.body)
    expect(document.activeElement).toBe(screen.getByRole('status'))                                      // the news on the page, which reads it out
    release()
    await screen.findByText('Cy is on the phone system')
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove Ben Office' }))
    const rm = await screen.findByRole('dialog', { name: 'Remove Ben Office' })
    await userEvent.click(await within(rm).findByRole('button', { name: 'Remove Ben Office' }))
    await within(rm).findByText('Ben Office is off the phone system')
    await press(rm, 'Done')
    expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Users' }))                  // their row is gone: the heading, not the top of the document
  })
})
