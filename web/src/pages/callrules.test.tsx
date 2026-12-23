// Call handling's screens (docs/CALL-HANDLING-PLAN.md, wave 2): "When someone calls" in Edit user, "When nobody answers" on Call flows (the organization) and Sites, the words
// each choice has, and that every change goes to the phones through the Users page's own change flow. The API's answers are shaped as api/app/routes/phone_system.py
// gives them (GET and POST .../call-rules[/preview]); the sentences are the API's, so these tests hold what the page does with them, not how they are made.
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { CallLayer, CallPerson, CallPreview, CallPreviewBody, CallRules, CallRulesView, Draft, PhoneSystemSummary, Version } from '../api/types'
import { CallRulesFields } from '../components/CallRulesFields'
import { PUBLISH_POLL } from '../components/publish'
import { formOf, formProblem, inheritRing, inheritWhere, outcomeNoun, outcomeOf, ringProblem, rulesOf, sameForm, sourceWords } from '../lib/callrules'
import { otherChanges } from '../lib/users'
import { meWith, OWNER, renderApp } from '../test/helpers'
import { CallFlowsPage } from './CallFlows'
import { SitesPage } from './Sites'
import { UsersPage } from './Users'

const B = '/tenants/t1'
const SITE = { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' }
const SITES = [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'UTC' }]
const GENERAL = { voicemail: 'general' }
const V = (n: number, state: Version['state'], over: Partial<Version> = {}): Version => ({
  number: n, state, note: '', error: '', created_by: 'Tech', created_at: '2026-12-18T12:00:00Z', published_at: null, checks: { passed: 4, total: 4, failed: [] }, ...over })
const DRAFT: Draft = {
  version: 1, sites: { s1: SITE }, groups: { everyone: { members: ['u-ada', 'u-pat'] } }, menus: { main: { greeting: 'Hello', options: {}, timeout: { group: 'everyone' } } },
  boxes: { general: { name: 'General mailbox', email: 'office@example.com', number: 9901 }, office: { name: 'Office voicemail', email: null, number: 9902 } },
  users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100' }, 'u-pat': { name: 'Pat Pastor', site: 's1', extension: '102' }, 'u-lift': { name: 'Elevator', site: 's1', extension: '701' } },
}
const FOLLOW: CallPerson['no_answer'] = { outcome: GENERAL, source: 'organization', path: 'call_rules.no_answer' }
const INHERITED = { ring_seconds: 25, ring_source: 'organization' as const, no_answer: FOLLOW }
const person = (over: Partial<CallPerson> = {}): CallPerson => ({
  name: 'Pat Pastor', extension: '102', site: 's1', voicemail: true, own: null, ring_seconds: 25, ring_source: 'organization', no_answer: FOLLOW, busy: null, offline: null,
  engine_ring_seconds: null, sentence: { text: 'Calls ring here for 25 seconds, then go to the General mailbox.', seconds: 25, warning: '' }, safety: false, inherited: INHERITED, ...over })
const layer = (over: Partial<CallLayer> = {}): CallLayer => ({
  sentence: { text: 'Calls ring for 25 seconds, then go to the General mailbox.', seconds: 25, warning: '' }, ring_seconds: 25, ring_source: 'organization', no_answer: FOLLOW,
  inherited: { ring_seconds: 30, ring_source: null, no_answer: null }, follow: ['u-ada', 'u-pat'], own: [], keep: ['u-lift'], sites: [], ...over })
const view = (over: Partial<CallRulesView> = {}): CallRulesView => ({
  organization: { ring_seconds: 25, no_answer: GENERAL }, can_edit_organization: true, organization_view: layer(), sites: { s1: null }, site_views: { s1: layer({ inherited: INHERITED }) },
  users: { 'u-ada': person({ name: 'Ada Front', extension: '100' }), 'u-pat': person(), 'u-lift': person({ name: 'Elevator', extension: '701', safety: true }) }, changes: [], ...over })

/** The API as these pages see it: the draft, what waits, a publish that runs on the next look, the call settings and the preview (a function of what was asked). */
function backend(o: { draft?: Draft; waiting?: string[]; part?: string; rules?: CallRulesView; preview?: (b: CallPreviewBody) => CallPreview | Response; puts?: Draft[] } = {}) {
  const s = { draft: o.draft ?? DRAFT, stamp: 0, changed: false, versions: [V(1, 'ready')], queued: false, asked: [] as CallPreviewBody[] }
  const summary = (): PhoneSystemSummary => ({ id: 'ps1', status: 'ready', domain: 'x', instance: 'colo-a', published_version: 1, adopted: false, apps: false, draft: s.draft,
    draft_updated_at: `2026-12-18T12:00:0${s.stamp}Z`, problems: [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] },
    unpublished: { changed: s.changed || !!o.waiting?.length, users: s.changed && !o.part ? ['u-pat'] : [], added: [], removed: [], other: [...(o.waiting ?? []), ...(s.changed && o.part ? [o.part] : [])] } })
  const routes = {
    [`GET ${B}/phone-system`]: () => summary(),
    [`GET ${B}/sites`]: SITES,
    [`GET ${B}/phone-system/call-rules`]: () => o.rules ?? view(),
    [`POST ${B}/phone-system/call-rules/preview`]: (b: unknown) => { s.asked.push(b as CallPreviewBody); return o.preview ? o.preview(b as CallPreviewBody) : { problems: [], notes: [], view: person() } },
    [`PUT ${B}/phone-system/draft`]: (b: unknown) => { s.draft = (b as { document: Draft }).document; o.puts?.push(s.draft); s.stamp++; s.changed = true; return summary() },
    [`POST ${B}/phone-system/publish`]: () => { const v = V(2, 'queued'); s.versions = [v, ...s.versions]; s.queued = true; return v },
    [`GET ${B}/phone-system/versions`]: () => {
      if (s.queued && s.versions[0].state === 'queued') { s.queued = false; return s.versions }
      if (s.versions[0].state === 'queued') s.versions = [V(2, 'ready'), ...s.versions.slice(1)]
      return s.versions
    },
  }
  return { s, routes }
}
beforeEach(() => { PUBLISH_POLL.ms = 20 })
afterEach(() => { PUBLISH_POLL.ms = 3000 })

const edit = async (name = 'Pat Pastor') => {
  await userEvent.click(await screen.findByRole('button', { name: `Edit ${name}` }))
  const dialog = await screen.findByRole('dialog', { name: `Edit ${name}` })
  await within(dialog).findByRole('combobox', { name: 'Ring for' })           // the call settings have been read
  return dialog
}
const asked = (s: { asked: CallPreviewBody[] }) => s.asked[s.asked.length - 1]

describe('the form as a document: words in, call_rules out', () => {
  it('reads a stored setting into the form and writes the form back, keeping what the form does not show', () => {
    expect(formOf(null)).toEqual({ custom: false, ring: '', kind: 'inherit', target: '' })
    expect(formOf({ ring_seconds: 20, no_answer: { voicemail: 'u-pat' } }, 'u-pat')).toEqual({ custom: true, ring: '20', kind: 'own-voicemail', target: '' })
    expect(formOf({ no_answer: { voicemail: 'general' } }, 'u-pat')).toEqual({ custom: false, ring: '', kind: 'box', target: 'general' })
    expect(formOf({ no_answer: { user: 'u-ada' } })).toEqual({ custom: false, ring: '', kind: 'user', target: 'u-ada' })
    expect(formOf({ no_answer: { group: 'everyone' } }).kind).toBe('group')
    expect(formOf({ no_answer: { menu: 'main' } }).kind).toBe('menu')
    expect(formOf({ no_answer: { hangup: true } }).kind).toBe('hangup')
    expect(formOf({ no_answer: {} as never }).kind).toBe('inherit')
    const was: CallRules = { ring_seconds: 20, no_answer: GENERAL, busy: { user: 'u-ada' }, offline: { hangup: true } }
    expect(rulesOf({ custom: false, ring: '', kind: 'inherit', target: '' }, was)).toEqual({ busy: { user: 'u-ada' }, offline: { hangup: true } })           // a busy line's and an offline phone's stay as they were
    expect(rulesOf({ custom: false, ring: '', kind: 'inherit', target: '' }, null)).toBeNull()                                                                // nothing set at all: no settings
    expect(rulesOf({ custom: true, ring: ' 30 ', kind: 'own-voicemail', target: '' }, null, 'u-pat')).toEqual({ ring_seconds: 30, no_answer: { voicemail: 'u-pat' } })
    expect(outcomeOf({ custom: false, ring: '', kind: 'own-voicemail', target: '' })).toBeNull()                                                             // a default has no "their own"
    for (const [kind, target, out] of [['user', 'u-ada', { user: 'u-ada' }], ['box', 'general', GENERAL], ['group', 'everyone', { group: 'everyone' }], ['menu', 'main', { menu: 'main' }],
      ['hangup', '', { hangup: true }]] as const) expect(outcomeOf({ custom: false, ring: '', kind, target })).toEqual(out)
  })

  it('says what is wrong with a ring time or a missing choice, and compares forms', () => {
    expect(ringProblem('', false)).toBeNull()
    expect(ringProblem('')).toBe('Enter the number of seconds, from 5 to 120.')
    expect(ringProblem('5')).toBeNull()
    expect(ringProblem('120')).toBeNull()
    for (const bad of ['4', '121', '2.5', 'ten', '-1']) expect(ringProblem(bad)).toBe('Ring for a whole number of seconds from 5 to 120.')
    expect(formProblem({ custom: true, ring: '3', kind: 'inherit', target: '' })).toMatch(/from 5 to 120/)
    expect(formProblem({ custom: false, ring: '', kind: 'user', target: '' })).toBe('Choose who the call rings.')
    expect(formProblem({ custom: false, ring: '', kind: 'box', target: '' })).toBe('Choose the voicemail box.')
    expect(formProblem({ custom: false, ring: '', kind: 'group', target: '' })).toBe('Choose the ring group.')
    expect(formProblem({ custom: false, ring: '', kind: 'menu', target: '' })).toBe('Choose the menu.')
    expect(formProblem({ custom: false, ring: '', kind: 'hangup', target: '' })).toBeNull()
    expect(sameForm({ custom: true, ring: '20', kind: 'box', target: 'general' }, { custom: true, ring: ' 20', kind: 'box', target: 'general' })).toBe(true)
    expect(sameForm({ custom: true, ring: '20', kind: 'box', target: 'general' }, { custom: true, ring: '20', kind: 'box', target: 'office' })).toBe(false)
    expect(sameForm({ custom: true, ring: '', kind: 'inherit', target: '' }, { custom: false, ring: '', kind: 'inherit', target: '' })).toBe(false)
  })

  it('names a place a call can go, where a setting comes from, and what "same as above" stands for', () => {
    expect(outcomeNoun(DRAFT, null)).toBe('their own voicemail')
    expect(outcomeNoun(DRAFT, { hangup: true })).toBe('nowhere: the call ends')
    expect(outcomeNoun(DRAFT, { user: 'u-ada' })).toBe('Ada Front (100)')
    expect(outcomeNoun(DRAFT, { user: 'u-gone' })).toBe('someone who is not there')
    expect(outcomeNoun(DRAFT, { group: 'everyone' })).toBe('the ring group “everyone”')
    expect(outcomeNoun(DRAFT, { menu: 'main' })).toBe('the menu “main”')
    expect(outcomeNoun(DRAFT, { voicemail: 'u-pat' }, 'u-pat')).toBe('their own voicemail')
    expect(outcomeNoun(DRAFT, GENERAL)).toBe('the General mailbox')
    expect(outcomeNoun({ ...DRAFT, boxes: { front: { name: 'Front desk' } } }, { voicemail: 'front' })).toBe('the Front desk mailbox')
    expect(outcomeNoun(DRAFT, { voicemail: 'u-ada' })).toBe('Ada Front’s voicemail')
    expect(outcomeNoun(DRAFT, { voicemail: 'nope' })).toBe('a voicemail box that is not there')
    expect(sourceWords('user')).toBe('this person’s own setting')
    expect(sourceWords('user', 'site')).toBe('a person’s own setting')
    expect(sourceWords('site')).toBe('the site setting')
    expect(sourceWords('organization')).toBe('the organization setting')
    expect(sourceWords('site-unreachable')).toBe('the site’s offline setting')
    expect(sourceWords(null)).toBe('the phone system’s standard')
    // short enough for a phone's select to show whole: the number or the box comes first after the colon
    expect(inheritRing(INHERITED, 'user')).toBe('Organization: 25 seconds')
    expect(inheritRing(INHERITED, 'site')).toBe('Organization: 25 seconds')
    expect(inheritRing({ ring_seconds: 40, ring_source: 'site', no_answer: null }, 'user')).toBe('Site: 40 seconds')
    expect(inheritRing(undefined, 'organization')).toBe('Standard: 30 seconds')
    expect(inheritRing(INHERITED, 'user', 120)).toBe('Not set (phone has 120 s)')
    expect(inheritWhere(DRAFT, INHERITED, 'user', 'u-pat', true)).toBe('Organization: the General mailbox')
    expect(inheritWhere(DRAFT, INHERITED, 'site', undefined, true)).toBe('Organization: the General mailbox')
    expect(inheritWhere(DRAFT, { ring_seconds: 30, ring_source: null, no_answer: { outcome: { user: 'u-ada' }, source: 'site', path: '' } }, 'user', 'u-pat', true)).toBe('Site: Ada Front (100)')
    expect(inheritWhere(DRAFT, undefined, 'user', 'u-pat', true)).toBe('Their voicemail (standard)')
    expect(inheritWhere(DRAFT, undefined, 'user', 'u-pat', false)).toBe('The call ends (no voicemail)')
    expect(inheritWhere(DRAFT, undefined, 'site', undefined, true)).toBe('Organization: their voicemail')
    expect(inheritWhere(DRAFT, undefined, 'organization', undefined, true)).toBe('Their own voicemail (standard)')
    for (const label of [inheritRing(INHERITED, 'user', 120), inheritWhere(DRAFT, INHERITED, 'user', 'u-pat', true), inheritWhere(DRAFT, undefined, 'site', undefined, true)]) expect(label.length).toBeLessThanOrEqual(34)
  })

  it('names the unanswered-call settings among the other changes that wait, unless the change is that setting itself', () => {
    const ps = { ...backend().routes[`GET ${B}/phone-system`]() as PhoneSystemSummary }
    const waiting = { ...ps, unpublished: { changed: true, users: [], added: [], removed: [], other: ['call_rules', 'site_call_rules', 'menus'] } }
    expect(otherChanges(waiting)?.words).toBe('changes to the unanswered-call setting, the unanswered-call settings of sites and menus')
    expect(otherChanges(waiting, '', false, ['call_rules'])?.items).toEqual(['the unanswered-call settings of sites', 'menus'])
  })
})

describe('"When someone calls" in Edit user', () => {
  it('shows what the person gets with nothing of their own, in plain words, with the API’s sentence and why', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    const ring = within(dialog).getByRole('combobox', { name: 'Ring for' })
    expect(ring).toHaveValue('inherit')
    expect(within(ring).getAllByRole('option').map((o) => o.textContent)).toEqual(['Organization: 25 seconds', 'A number of seconds'])
    const where = within(dialog).getByRole('combobox', { name: 'If they don’t answer' })
    expect(where).toHaveValue('inherit')
    expect(within(where).getAllByRole('option').map((o) => o.textContent)).toEqual(['Organization: the General mailbox', 'Their voicemail', 'Another extension',
      'A shared voicemail box', 'A ring group', 'A menu', 'The call ends'])
    expect(within(dialog).getByText('Calls ring here for 25 seconds, then go to the General mailbox.')).toBeInTheDocument()
    expect(within(dialog).getByText('The organization setting decides both.')).toBeInTheDocument()
    expect(within(dialog).getByText('This also covers a busy line and Do Not Disturb.')).toBeInTheDocument()
    expect(within(dialog).getByText('This applies when someone calls this person directly. Ring groups use their own time.')).toBeInTheDocument()
    expect(within(dialog).getByText('A caller who gets no answer can leave a message.')).toBeInTheDocument()
  })

  it('asks the API what the choices would do as they are made, and saves them and puts them on the phones in the same dialog', async () => {
    const puts: Draft[] = []
    const { routes, s } = backend({ puts, preview: (b) => ({ problems: [], notes: [], view: person({
      own: b.call_rules, ring_seconds: b.call_rules?.ring_seconds ?? 25, ring_source: b.call_rules?.ring_seconds ? 'user' : 'organization', no_answer: b.call_rules?.no_answer ? { outcome: b.call_rules.no_answer, source: 'user', path: '' } : FOLLOW,
      sentence: { text: b.call_rules ? `Calls ring here for ${b.call_rules.ring_seconds} seconds, then go to the Office voicemail.` : 'x', seconds: 20, warning: '' } }) }) })
    const { calls } = renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    expect(secs).toHaveValue(25)                                           // starts from what they have now
    await userEvent.clear(secs)
    await userEvent.type(secs, '20')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'box')
    expect(within(dialog).getByRole('combobox', { name: 'Which box' })).toHaveValue('')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Which box' }), 'office')
    expect(await within(dialog).findByText('Calls ring here for 20 seconds, then go to the Office voicemail.')).toBeInTheDocument()
    await waitFor(() => expect(asked(s)).toEqual({ scope: 'user', key: 'u-pat', call_rules: { ring_seconds: 20, no_answer: { voicemail: 'office' } }, voicemail: true }))
    expect(within(dialog).queryByText('The organization setting decides both.')).toBeNull()      // nothing is inherited any more: no "why"
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText(/The change to Pat Pastor is on the phones/, undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(puts[0].users!['u-pat'].call_rules).toEqual({ ring_seconds: 20, no_answer: { voicemail: 'office' } })
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toHaveLength(1)            // the one publish, not a second path
  })

  it('offers "their voicemail" as the opt-out of the organization’s default, and not while their box is off', async () => {
    const { routes, s } = backend()
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    const where = within(dialog).getByRole('combobox', { name: 'If they don’t answer' })
    await userEvent.selectOptions(where, 'own-voicemail')
    await waitFor(() => expect(asked(s).call_rules).toEqual({ no_answer: { voicemail: 'u-pat' } }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Their voicemail box answers' }))
    expect(within(dialog).getByRole('option', { name: 'Their voicemail (switched off)' })).toBeDisabled()
    expect(within(dialog).getByText(/Callers can’t leave a message\. Their saved messages are kept\./)).toBeInTheDocument()
    await waitFor(() => expect(asked(s).voicemail).toBe(false))
  })

  it('does not offer "their voicemail" twice when nothing above sets where calls go', async () => {
    const rules = view({ users: { 'u-pat': person({ inherited: { ring_seconds: 30, ring_source: null, no_answer: null }, no_answer: null, ring_source: null, ring_seconds: 30 }) } })
    const { routes } = backend({ rules, preview: () => ({ problems: [], notes: [], view: person({ ring_seconds: 30, ring_source: null, no_answer: null, inherited: { ring_seconds: 30, ring_source: null, no_answer: null },
      sentence: { text: 'Calls ring here for 30 seconds, then go to voicemail.', seconds: 30, warning: '' } }) }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    const where = within(dialog).getByRole('combobox', { name: 'If they don’t answer' })
    expect(within(where).getAllByRole('option').map((o) => o.textContent)).toEqual(['Their voicemail (standard)', 'Another extension', 'A shared voicemail box', 'A ring group', 'A menu', 'The call ends'])
    expect(within(dialog).getByText('The phone system’s standard decides both.')).toBeInTheDocument()
  })

  it('refuses a ring time that is not a whole number of seconds from 5 to 120, in words, and asks nothing about it', async () => {
    const puts: Draft[] = []
    const { routes, s } = backend({ puts })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const before = s.asked.length
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    await userEvent.type(secs, '300')
    expect(within(dialog).getByText('Ring for a whole number of seconds from 5 to 120.')).toBeInTheDocument()
    expect(secs).toBeInvalid()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByText('Fix the call settings, then save.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    expect(s.asked.length).toBe(before + 0)
    await userEvent.clear(secs)                                                       // cleared to be typed again: the field stays, and asks for the number
    expect(within(dialog).getByText('Enter the number of seconds, from 5 to 120.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'inherit')
    expect(within(dialog).queryByText(/Enter the number of seconds/)).toBeNull()
  })

  it('asks which one when a kind needs a choice, and does not save until it is made', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    const where = within(dialog).getByRole('combobox', { name: 'If they don’t answer' })
    await userEvent.selectOptions(where, 'user')
    expect(within(within(dialog).getByRole('combobox', { name: 'Which extension' })).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose…', 'Ada Front (100)', 'Elevator (701)'])   // not themselves
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByText('Choose who the call rings.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    for (const [kind, label, key] of [['group', 'Which ring group', 'everyone'], ['menu', 'Which menu', 'main']] as const) {
      await userEvent.selectOptions(where, kind)
      await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: label }), key)
    }
    await userEvent.selectOptions(where, 'hangup')
    expect(within(dialog).queryByRole('combobox', { name: /Which/ })).toBeNull()
  })

  it('shows a choice the phones would refuse, in the API’s words, and does not save it', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts, preview: (b) => ({ problems: b.call_rules?.no_answer ? [{ path: 'users.u-pat.call_rules.no_answer', code: 'rule_voicemail_off', message: 'Pat Pastor’s voicemail is switched off, so a call can\'t go there.' }] : [],
      notes: [{ path: 'x', code: 'box_no_email', message: 'Nobody is emailed when a message arrives in the Office voicemail: it is heard by dialing *98 and its number.' }], view: person() }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'own-voicemail')
    expect(await within(dialog).findByText('Pat Pastor’s voicemail is switched off, so a call can\'t go there.')).toBeInTheDocument()
    expect(within(dialog).getByText(/Nobody is emailed when a message arrives in the Office voicemail/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByText('Fix the call settings, then save.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
  })

  it('keeps a safety line’s own time: says it is not set here, "Keep 120 seconds" stores it on the person, and the organization never applies', async () => {
    const puts: Draft[] = []
    const lift = person({ name: 'Elevator', extension: '701', safety: true, ring_seconds: 120, ring_source: null, no_answer: null, engine_ring_seconds: 120,
      inherited: { ring_seconds: 120, ring_source: null, no_answer: null }, sentence: { text: 'Calls ring here for 120 seconds, then go to voicemail.', seconds: 120, warning: 'A caller can wait up to 120 seconds before this ends.' } })
    const { routes, s } = backend({ puts, preview: (b) => ({ problems: [], notes: [], view: b.call_rules?.ring_seconds ? { ...lift, own: b.call_rules, engine_ring_seconds: null, ring_source: 'user' } : lift }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit('Elevator')
    expect(within(dialog).getByRole('combobox', { name: 'Ring for' })).toHaveDisplayValue('Not set (phone has 120 s)')
    expect(within(dialog).getByText('The phone system has 120 seconds for this phone; it is not set here.')).toBeInTheDocument()
    expect(within(dialog).getByText(/This is a safety line: the organization’s and the site’s settings never apply to it/)).toBeInTheDocument()
    expect(within(dialog).getByText('A safety line keeps what the phone system has; the organization and site settings never apply to it.')).toBeInTheDocument()
    expect(within(dialog).getByText('A caller can wait up to 120 seconds before this ends.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Keep 120 seconds' }))
    expect(within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })).toHaveValue(120)
    await waitFor(() => expect(asked(s).call_rules).toEqual({ ring_seconds: 120 }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts[0]?.users!['u-lift'].call_rules).toEqual({ ring_seconds: 120 }))
  })

  it('clears a setting the person had back to nothing, and keeps their busy and offline settings', async () => {
    const puts: Draft[] = []
    const draft: Draft = { ...DRAFT, users: { ...DRAFT.users!, 'u-pat': { ...DRAFT.users!['u-pat'], call_rules: { ring_seconds: 20, no_answer: GENERAL, busy: { user: 'u-ada' } } } } }
    const { routes } = backend({ draft, puts })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    expect(within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })).toHaveValue(20)
    expect(within(dialog).getByRole('combobox', { name: 'Which box' })).toHaveValue('general')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'inherit')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'inherit')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0].users!['u-pat'].call_rules).toEqual({ busy: { user: 'u-ada' } })
  })

  it('writes no call settings at all when the person had none and sets none', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.clear(within(dialog).getByRole('textbox', { name: 'Name' }))
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Pat P')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0].users!['u-pat']).not.toHaveProperty('call_rules')
  })

  it('says so when the call settings can’t be read, and the rest of the form still saves', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts, preview: () => new Response(JSON.stringify({ detail: 'down' }), { status: 500 }) })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Pat Pastor' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Pat Pastor' })
    expect(await within(dialog).findByText('The call settings can’t be shown just now. The rest of this form still saves.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toHaveLength(1))
  })

  it('says the call settings are loading until the API has answered', async () => {
    const { routes } = backend({ preview: () => new Promise<never>(() => {}) as never })
    renderApp(<UsersPage />, { routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Pat Pastor' }))
    expect(await screen.findByText('Loading the call settings…')).toBeInTheDocument()
  })

  it('warns when a caller could wait a long time', async () => {
    const { routes } = backend({ preview: () => ({ problems: [], notes: [], view: person({ sentence: { text: 'Calls ring here for 90 seconds, then go to voicemail.', seconds: 90, warning: 'A caller can wait up to 90 seconds before this ends.' } }) }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    expect(within(dialog).getByText('A caller can wait up to 90 seconds before this ends.')).toBeInTheDocument()
  })
})

describe('the fields on their own', () => {
  const props = { id: 'x', draft: DRAFT, form: { custom: false, ring: '', kind: 'inherit' as const, target: '' }, onChange: () => {}, fresh: true, failed: false, tried: false }
  it('says where each part comes from when they differ, and shows nothing of it when the person set both', () => {
    const { rerender } = render(<CallRulesFields {...props} scope="user" self="u-pat" preview={{ problems: [], notes: [], view: person({ ring_source: 'user', ring_seconds: 15 }) }} />)
    expect(screen.getByText('The ring time comes from this person’s own setting; where unanswered calls go comes from the organization setting.')).toBeInTheDocument()
    rerender(<CallRulesFields {...props} scope="user" self="u-pat" preview={{ problems: [], notes: [], view: person({ ring_source: 'user', no_answer: { outcome: GENERAL, source: 'user', path: '' } }) }} />)
    expect(screen.queryByText(/Why:/)).toBeNull()
  })
})

describe('"When nobody answers" on Call flows', () => {
  it('shows the organization’s setting with its sentence, who uses their own, and what keeps its own', async () => {
    const rules = view({ organization_view: layer({ own: ['u-ada'], sites: ['s1'], follow: ['u-pat'] }) })
    const { routes } = backend({ rules })
    renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    expect(await within(card).findByText('calls ring for 25 seconds, then go to the General mailbox.')).toBeInTheDocument()
    expect(within(card).queryByText(/Why:/)).toBeNull()                                  // it is the organization's own setting: nothing to explain
    expect(within(card).getByText('For everyone with no setting of their own:')).toBeInTheDocument()
    expect(within(card).getByRole('combobox', { name: 'Ring for' })).toHaveValue('custom')
    expect(within(card).getByRole('spinbutton', { name: 'Seconds to ring' })).toHaveValue(25)
    expect(within(card).getByRole('combobox', { name: 'Which box' })).toHaveValue('general')
    expect(within(card).getByText(/1 person uses their own setting: Ada Front\./)).toBeInTheDocument()
    expect(within(card).getByText(/1 site has a setting of their own: Main office\./)).toBeInTheDocument()
    expect(within(card).getByText(/Elevator is a safety line and keeps what the phone system has/)).toBeInTheDocument()
    expect(within(card).getByText('1 person follows it. Door stations never use it.')).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: 'Users' }).getAttribute('href')).toMatch(/\/users$/)
    expect(within(card).getByText('Nothing is changed.')).toBeInTheDocument()
  })

  it('says nobody has their own, and who follows it, when that is so', async () => {
    const rules = view({ organization: null, organization_view: layer({ follow: [], keep: ['u-lift', 'u-ada'] }) })
    const { routes } = backend({ rules })
    renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    expect(await within(card).findByText(/Nobody has a setting of their own yet\./)).toBeInTheDocument()
    expect(within(card).getByText('Nobody follows it yet. Door stations never use it.')).toBeInTheDocument()
    expect(within(card).getByText(/Elevator, Ada Front are safety lines and keep what the phone system has: this never applies to them\./)).toBeInTheDocument()
    expect(within(card).getByRole('combobox', { name: 'Ring for' })).toHaveValue('inherit')
  })

  it('saves a change to the organization’s setting and puts it on the phones through the one change flow, then shows it is on the phones', async () => {
    const puts: Draft[] = []
    const rules = view({ organization: null, organization_view: layer({ inherited: { ring_seconds: 30, ring_source: null, no_answer: null }, sentence: { text: 'Calls ring for 30 seconds, then go to their own voicemail.', seconds: 30, warning: '' } }) })
    const { routes, s } = backend({ rules, puts, part: 'call_rules', preview: (b) => ({ problems: [], notes: [], layer: layer({ sentence: { text: `Calls ring for ${b.call_rules?.ring_seconds} seconds, then go to the General mailbox.`, seconds: 25, warning: '' } }) }) })
    const { calls } = renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    await within(card).findByText('calls ring for 30 seconds, then go to their own voicemail.')
    expect(within(card).getByRole('combobox', { name: 'Ring for' })).toHaveDisplayValue('Standard: 30 seconds')
    expect(within(card).getByRole('combobox', { name: 'If they don’t answer' })).toHaveDisplayValue('Their own voicemail (standard)')
    expect(within(card).queryByRole('option', { name: 'Their voicemail' })).toBeNull()                   // that is the standard here: a default has no "their own" to name
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(card).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    await userEvent.type(secs, '25')
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'If they don’t answer' }), 'box')
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'Which box' }), 'general')
    expect(await within(card).findByText('calls ring for 25 seconds, then go to the General mailbox.')).toBeInTheDocument()
    await waitFor(() => expect(asked(s)).toEqual({ scope: 'organization', call_rules: { ring_seconds: 25, no_answer: GENERAL } }))
    await userEvent.click(within(card).getByRole('button', { name: 'Save and put on the phones' }))
    expect(await screen.findByText(/The change to the unanswered-call setting is on the phones/, undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.getByText(/Everyone who has no setting of their own follows it now\./)).toBeInTheDocument()
    expect(puts[0].call_rules).toEqual({ ring_seconds: 25, no_answer: GENERAL })
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toHaveLength(1)
  })

  it('asks before sending other waiting changes along, and does not count the setting itself as one', async () => {
    const puts: Draft[] = []
    const rules = view({ organization: null, organization_view: layer() })
    const { routes } = backend({ rules, puts, waiting: ['menus', 'call_rules'] })
    const { calls } = renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    await within(card).findByText('calls ring for 25 seconds, then go to the General mailbox.')
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'Ring for' }), 'custom')
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Save and put on the phones' })).toHaveAttribute('aria-disabled', 'false'))
    await userEvent.click(within(card).getByRole('button', { name: 'Save and put on the phones' }))
    expect(await screen.findByText('Publishing this also puts 1 other waiting change on the phones: changes to menus.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    expect(calls.some((c) => c.path.endsWith('/publish'))).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Save only (publish later)' }))
    expect(await screen.findByText(/The change to the unanswered-call setting is saved, but it is not on the phones yet/)).toBeInTheDocument()
    expect(puts).toHaveLength(1)
  })

  it('during Photon’s maintenance the button only saves, and says what becomes of it', async () => {
    const HELD = 'Photon is preparing maintenance on this phone system.'
    const { routes } = backend({ rules: view({ organization: null, organization_view: layer() }) })
    const page = routes[`GET ${B}/phone-system`]
    renderApp(<CallFlowsPage />, { routes: { ...routes, [`GET ${B}/phone-system`]: () => ({ ...(typeof page === 'function' ? (page as () => object)() : page), held: HELD }) } })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    expect(await within(card).findByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(within(card).getByText(HELD)).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Save and put on the phones' })).toBeNull()
  })

  it('does nothing when nothing changed, and refuses what is incomplete or what the phones would refuse', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts, preview: () => ({ problems: [{ path: 'call_rules.no_answer', code: 'unknown_voicemail', message: 'Nobody is there.' }], notes: [], layer: layer() }) })
    renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    const save = await within(card).findByRole('button', { name: 'Save and put on the phones' })
    await userEvent.click(save)
    expect(puts).toHaveLength(0)
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'If they don’t answer' }), 'hangup')
    expect(await within(card).findByText('Nobody is there.')).toBeInTheDocument()
    await userEvent.click(save)
    expect(await within(card).findByText('Fix the call settings first.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    await userEvent.selectOptions(within(card).getByRole('combobox', { name: 'If they don’t answer' }), 'user')
    await userEvent.click(save)
    expect(within(card).getByText('Choose who the call rings.')).toBeInTheDocument()
  })

  it('is read-only for a person who may not change the whole organization, or may not build', async () => {
    for (const [me, rules] of [[meWith(OWNER), view({ can_edit_organization: false })], [meWith({ ...OWNER, capabilities: ['vox.phone_system.view'] }), view()]] as const) {
      const { routes } = backend({ rules })
      const { unmount } = renderApp(<CallFlowsPage />, { routes, me })
      const card = await screen.findByRole('region', { name: 'When nobody answers' })
      expect(await within(card).findByText('Only an owner or an admin of the whole organization changes this.')).toBeInTheDocument()
      expect(within(card).getByRole('combobox', { name: 'Ring for' })).toBeDisabled()
      expect(within(card).queryByRole('button', { name: 'Save and put on the phones' })).toBeNull()
      unmount()
    }
  })

  it('says when the call settings can’t be read', async () => {
    const { routes } = backend()
    renderApp(<CallFlowsPage />, { routes: { ...routes, [`GET ${B}/phone-system/call-rules`]: () => new Response(JSON.stringify({ detail: 'down' }), { status: 500 }) } })
    expect(await screen.findByText('down')).toBeInTheDocument()
  })
})

describe('a site’s own setting on Sites', () => {
  const draft: Draft = { ...DRAFT }
  it('shows each site’s setting and sentence, opens its dialog, and saves a change to the site through the same flow', async () => {
    const puts: Draft[] = []
    const rules = view({ sites: { s1: null }, site_views: { s1: layer({ sentence: { text: 'Calls ring for 25 seconds, then go to the General mailbox.', seconds: 25, warning: '' }, inherited: INHERITED }) } })
    const { routes, s } = backend({ draft, rules, puts, part: 'site_call_rules', preview: (b) => ({ problems: [], notes: [], layer: layer({ ring_source: 'site', sentence: { text: `Calls ring for ${b.call_rules?.ring_seconds} seconds, then go to the General mailbox.`, seconds: 40, warning: '' } }) }) })
    const { calls } = renderApp(<SitesPage />, { routes: { ...routes, [`GET ${B}/emergency`]: { locations: [], requests: [], numbers: [] } } })
    expect(await screen.findByText('Same as the organization')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Edit when nobody answers at Main office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Main office: when nobody answers' })
    expect(within(dialog).getByRole('combobox', { name: 'Ring for' })).toHaveDisplayValue('Organization: 25 seconds')
    expect(within(dialog).getByText('For people here with no setting of their own:')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    await userEvent.type(secs, '40')
    await waitFor(() => expect(asked(s)).toEqual({ scope: 'site', key: 's1', call_rules: { ring_seconds: 40 } }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save and put on the phones' }))
    expect(await within(dialog).findByText(/The change to the unanswered-call setting for Main office is on the phones/, undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(puts[0].sites!.s1.call_rules).toEqual({ ring_seconds: 40 })
    expect(puts[0].sites!.s1.emergency_number).toBe('+17245550100')                            // the rest of the site is as it was
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toHaveLength(1)
  })

  it('names a site’s own setting, and a site the person may not change has no button', async () => {
    const rules = view({ sites: { s1: { ring_seconds: 40 } }, site_views: { s1: layer({ sentence: { text: 'Calls ring for 40 seconds, then go to their own voicemail.', seconds: 40, warning: '' } }) } })
    const { routes } = backend({ draft, rules })
    const me = meWith({ ...OWNER, scope: { sites: ['other'] } })
    renderApp(<SitesPage />, { routes: { ...routes, [`GET ${B}/emergency`]: { locations: [], requests: [], numbers: [] } }, me })
    expect(await screen.findByText('Its own setting')).toBeInTheDocument()
    expect(screen.getByText('Calls ring for 40 seconds, then go to their own voicemail.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /when nobody answers/ })).toBeNull()
  })
})


// ---- the review's findings (wave 2) ----

describe('the sentence is never left standing for a form it no longer describes', () => {
  it('says what is missing instead of the last good sentence, and the sentence returns when the form is whole', async () => {
    const { routes } = backend()
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    expect(within(dialog).getByText('Calls ring here for 25 seconds, then go to the General mailbox.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'user')
    expect(within(dialog).getByText('Choose who the call rings to see what happens.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/then go to the General mailbox/)).toBeNull()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'inherit')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    expect(within(dialog).getByText('Fix the ring time to see what happens.')).toBeInTheDocument()
    await userEvent.type(secs, '500')
    expect(within(dialog).getByText('Fix the ring time to see what happens.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/Calls ring here for/)).toBeNull()
    await userEvent.clear(secs)
    await userEvent.type(secs, '30')
    expect(await within(dialog).findByText('Calls ring here for 25 seconds, then go to the General mailbox.')).toBeInTheDocument()
  })

  it('says it can’t check when the answer fails after an earlier one, and does not save the call setting on a guess', async () => {
    const puts: Draft[] = []
    let down = false
    const { routes } = backend({ puts, preview: () => (down ? new Response(JSON.stringify({ detail: 'down' }), { status: 500 }) : { problems: [], notes: [], view: person() }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    down = true
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    expect(await within(dialog).findByText('Can’t check this change just now.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/Calls ring here for/)).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByText('Can’t check the call settings just now, so nothing was saved. Try again.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    down = false
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toHaveLength(1))
  })

  it('waits for the answer to what the form says now before saving, so a setting the phones refuse is not saved', async () => {
    const puts: Draft[] = []
    const { routes } = backend({ puts, preview: (b) => (b.call_rules?.no_answer
      ? new Promise((done) => setTimeout(() => done({ problems: [{ path: 'users.u-pat.call_rules.no_answer', code: 'rule_voicemail_off', message: 'Their voicemail is switched off.' }], notes: [], view: person() }), 800))
      : { problems: [], notes: [], view: person() }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'own-voicemail')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))            // before the answer is in
    expect(await within(dialog).findByText('Their voicemail is switched off.', undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    expect(within(dialog).getByText('Fix the call settings, then save.')).toBeInTheDocument()
  })
})

describe('where the keyboard goes when Save is refused', () => {
  it('goes to the field the problem is in: the ring time, then the missing choice, then the choice the phones refuse', async () => {
    const { routes } = backend({ preview: (b) => ({ problems: b.call_rules?.no_answer && 'voicemail' in b.call_rules.no_answer ? [{ path: 'p', code: 'rule_voicemail_off', message: 'No.' }] : [], notes: [], view: person() }) })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    await userEvent.type(secs, '500')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(secs).toHaveFocus())
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'inherit')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'user')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(within(dialog).getByRole('combobox', { name: 'Which extension' })).toHaveFocus())
    expect(within(dialog).getByRole('combobox', { name: 'Which extension' })).toBeInvalid()
    expect(within(dialog).getByText('Choose who the call rings.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'If they don’t answer' }), 'own-voicemail')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(within(dialog).getByRole('combobox', { name: 'If they don’t answer' })).toHaveFocus())
  })
})

describe('the review’s finds in the pieces', () => {
  it('a ring time that differs is a change to save', () => {
    expect(sameForm({ custom: true, ring: '25', kind: 'inherit', target: '' }, { custom: true, ring: '30', kind: 'inherit', target: '' })).toBe(false)
  })

  const props = { id: 'x', form: { custom: false, ring: '', kind: 'inherit' as const, target: '' }, onChange: () => {}, fresh: true, failed: false, tried: false }
  const kindsIn = (draft: Draft, scope: 'user' | 'site' | 'organization') => {
    const { unmount } = render(<CallRulesFields {...props} draft={draft} scope={scope} self="u-pat" preview={{ problems: [], notes: [], view: person() }} />)
    const out = within(screen.getByRole('combobox', { name: 'If they don’t answer' })).getAllByRole('option').map((o) => o.textContent)
    unmount()
    return out
  }
  it('offers a kind only when there is something to choose from, and "their voicemail" only for a person', () => {
    const alone: Draft = { version: 1, sites: { s1: SITE }, users: { 'u-pat': DRAFT.users!['u-pat'] } }
    expect(kindsIn(alone, 'user').slice(1)).toEqual(['Their voicemail', 'The call ends'])      // no other person, box, ring group or menu to choose
    expect(kindsIn({ ...alone, boxes: DRAFT.boxes }, 'user')).toContain('A shared voicemail box')
    expect(kindsIn({ ...alone, groups: DRAFT.groups }, 'user')).toContain('A ring group')
    expect(kindsIn({ ...alone, menus: DRAFT.menus }, 'user')).toContain('A menu')
    expect(kindsIn(DRAFT, 'user')).toContain('Another extension')
    expect(kindsIn(DRAFT, 'site')).not.toContain('Their voicemail')
    expect(kindsIn(DRAFT, 'organization')).not.toContain('Their voicemail')
  })

  it('names a box that is not a shared one (a person’s voicemail) when it is the chosen target', () => {
    const form = { custom: false, ring: '', kind: 'box' as const, target: 'u-ada' }
    render(<CallRulesFields {...props} form={form} draft={DRAFT} scope="user" self="u-pat" preview={{ problems: [], notes: [], view: person() }} />)
    expect(within(screen.getByRole('combobox', { name: 'Which box' })).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose…', 'General mailbox', 'Office voicemail', 'Ada Front’s voicemail'])
  })
})

describe('a site and an organization default', () => {
  it('a site never offers "their voicemail" when the organization sets where calls go', async () => {
    const { routes } = backend({ draft: DRAFT, rules: view({ site_views: { s1: layer({ inherited: INHERITED }) } }) })
    renderApp(<SitesPage />, { routes: { ...routes, [`GET ${B}/emergency`]: { locations: [], requests: [], numbers: [] } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit when nobody answers at Main office' }))
    const dialog = await screen.findByRole('dialog', { name: 'Main office: when nobody answers' })
    const where = within(dialog).getByRole('combobox', { name: 'If they don’t answer' })
    expect(within(where).queryByRole('option', { name: 'Their voicemail' })).toBeNull()
    expect(within(where).getAllByRole('option')[0]).toHaveTextContent('Organization: the General mailbox')
  })

  it('a person who may only look has no button for a site’s setting', async () => {
    const { routes } = backend({ draft: DRAFT })
    const me = meWith({ ...OWNER, capabilities: ['vox.phone_system.view'] })
    renderApp(<SitesPage />, { routes: { ...routes, [`GET ${B}/emergency`]: { locations: [], requests: [], numbers: [] } }, me })
    expect(await screen.findByText('Same as the organization')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /when nobody answers/ })).toBeNull()
  })

  it('an answer that arrives after a newer question is ignored', async () => {
    const { routes } = backend({ preview: (b) => {
      const text = `Calls ring here for ${b.call_rules?.ring_seconds ?? 25} seconds, then go to the General mailbox.`
      const answer = { problems: [], notes: [], view: person({ sentence: { text, seconds: 25, warning: '' } }) }
      return b.call_rules?.ring_seconds === 20 ? new Promise((done) => setTimeout(() => done(answer), 900)) : answer
    } })
    renderApp(<UsersPage />, { routes })
    const dialog = await edit()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Ring for' }), 'custom')
    const secs = within(dialog).getByRole('spinbutton', { name: 'Seconds to ring' })
    await userEvent.clear(secs)
    await userEvent.type(secs, '20')                                  // a slow answer is on its way...
    await new Promise((r) => setTimeout(r, 400))
    await userEvent.clear(secs)
    await userEvent.type(secs, '30')                                  // ...and a newer question gets its answer first
    expect(await within(dialog).findByText('Calls ring here for 30 seconds, then go to the General mailbox.')).toBeInTheDocument()
    await new Promise((r) => setTimeout(r, 1200))
    expect(within(dialog).getByText('Calls ring here for 30 seconds, then go to the General mailbox.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/for 20 seconds/)).toBeNull()
  })
})

describe('a default that would write over settings made by hand', () => {
  const replaces = [{ user: 'u-ada', name: 'Ada Front', extension: '100', was: 'rings 25 seconds, unanswered calls go to 102' }]
  it('lists the phones, and does not save until the person agrees to that list', async () => {
    const puts: Draft[] = []
    const rules = view({ organization: null, organization_view: layer({ inherited: { ring_seconds: 30, ring_source: null, no_answer: null } }) })
    const { routes } = backend({ rules, puts, part: 'call_rules', preview: (b) => ({ problems: [], notes: [], layer: layer(), replaces: b.call_rules ? replaces : [] }) })
    renderApp(<CallFlowsPage />, { routes })
    const card = await screen.findByRole('region', { name: 'When nobody answers' })
    await userEvent.selectOptions(await within(card).findByRole('combobox', { name: 'Ring for' }), 'custom')
    const box = await within(card).findByRole('group', { name: 'Phones this would change' })
    expect(within(box).getByText('Ada Front (100): rings 25 seconds, unanswered calls go to 102')).toBeInTheDocument()
    await userEvent.click(within(card).getByRole('button', { name: 'Save and put on the phones' }))
    expect(await within(card).findByText('Tick the box to replace what is set by hand, or change the setting.')).toBeInTheDocument()
    expect(puts).toHaveLength(0)
    await userEvent.click(within(box).getByRole('checkbox', { name: 'Replace them and put this on the phones' }))
    await userEvent.click(within(card).getByRole('button', { name: 'Save and put on the phones' }))
    await waitFor(() => expect(puts).toHaveLength(1))
  })
})
