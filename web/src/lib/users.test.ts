import { describe, expect, it } from 'vitest'
import type { Draft, PhoneSystemSummary, Unpublished } from '../api/types'
import { alsoSent, directNumbers, handEdits, emailProblem, otherChanges, fieldWords, extensionProblem, nameProblem, newUserKey, nextExtension, RESERVED, voicemailUses, withDirect } from './users'

const S1 = 's1'
const D = (users: Record<string, { name: string; extension: string; site?: string; direct_number?: string }> = {}, over: Partial<Draft> = {}): Draft => ({
  version: 1, sites: { s1: { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' } },
  users: Object.fromEntries(Object.entries(users).map(([k, u]) => [k, { site: S1, ...u }])), ...over })

describe('a name and an email', () => {
  it('needs a name that the engine’s screens can show', () => {
    expect(nameProblem('')).toBe('Enter a name.')
    expect(nameProblem('   ')).toBe('Enter a name.')
    expect(nameProblem('Ada <b>')).toMatch(/can’t have < > %/)
    expect(nameProblem('100%')).toMatch(/can’t have/)
    expect(nameProblem('x'.repeat(101))).toMatch(/at most 100/)
    expect(nameProblem('  Ada Lovelace ')).toBeNull()
  })

  it('refuses a name the phone engine would run as a command (api/app/document/names.py), but never one that is there already', () => {
    for (const x of ['${lua ~x}', 'Ada $${domain}', 'x$\\{y}', 'Ben &#36;{hostname}', 'Ben &$#36;{hostname}', 'Ben &amp;#36;{x}']) expect(nameProblem(x)).toMatch(/would read it as a command/)
    for (const x of ['A$AP', 'Price $5 Desk', "O'Hara", 'Smith & Sons', 'Suite #4 & #5', 'Lobby {2}', 'Cash $$', 'R&D #2', 'A \\ B']) expect(nameProblem(x)).toBeNull()
    expect(nameProblem(' Ben ${x} ', 'Ben ${x}')).toBeNull()
    expect(nameProblem('Bea ${x}', 'Ben ${x}')).toMatch(/command/)
  })

  it('takes an email, or none', () => {
    expect(emailProblem('')).toBeNull()
    expect(emailProblem('  ')).toBeNull()
    expect(emailProblem('ada@example.com')).toBeNull()
    expect(emailProblem('ada@example')).toMatch(/doesn’t look like an email/)
    expect(emailProblem('a b@example.com')).toMatch(/doesn’t look like/)
    expect(emailProblem(`${'a'.repeat(320)}@example.com`)).toMatch(/doesn’t look like/)
  })
})

describe('an extension, in the compiler’s own words', () => {
  it('knows the service codes and the same after 8 or 9 (the API’s list)', () => {
    expect(RESERVED.size).toBe(30)
    for (const c of ['211', '311', '411', '511', '611', '711', '811', '911', '933', '988', '8911', '9911', '8988', '9933']) expect(RESERVED.has(c)).toBe(true)
    expect(RESERVED.has('912')).toBe(false)
  })

  it.each([
    ['', 'Enter an extension.'], ['12a', 'digits only'], ['1', '2 to 5 digits'], ['123456', '2 to 5 digits'],
    ['900', 'can’t start with 9'], ['911', 'can’t start with 9'], ['012', 'can’t start with 0'],
    ['911'.replace('9', '8') + '', 'service number'], ['411', 'service number'], ['933', 'can’t start with 9'], ['8911', 'service number'],
  ])('refuses %j: %s', (ext, said) => {
    expect(extensionProblem(ext, D(), S1)).toContain(said)
  })

  it('refuses a number the site dials for an outside line, and one already in use by a person, a door or a paging group', () => {
    const d = D({ 'u-ada': { name: 'Ada', extension: '100' } }, {
      sites: { s1: { emergency_location: 'main', emergency_number: '+1', caller_id: '+1', outside_prefix: '8' } },
      doors: { front: { name: 'Front door', site: S1, extension: '310', open: { user: 'u-ada' } }, side: { name: '', site: S1, extension: '320', open: { user: 'u-ada' } } },
      pages: { all: { name: 'All call', site: S1, extension: '300', members: ['u-ada'] }, np: { name: '', site: S1, extension: '301', members: ['u-ada'] } } })
    expect(extensionProblem('801', d, S1)).toBe('At this site 8 starts an outside call, so no extension may start with it.')
    expect(extensionProblem('801', d, 'elsewhere')).toBeNull()
    expect(extensionProblem('100', d, S1)).toBe('Extension 100 is already Ada’s.')
    expect(extensionProblem('310', d, S1)).toBe('Extension 310 is already the door station “Front door”’s.')
    expect(extensionProblem('320', d, S1)).toBe('Extension 320 is already the door station “side”’s.')
    expect(extensionProblem('300', d, S1)).toBe('Extension 300 is already the paging group “All call”’s.')
    expect(extensionProblem('301', d, S1)).toBe('Extension 301 is already the paging group “np”’s.')
    expect(extensionProblem('101', d, S1)).toBeNull()
  })

  it('suggests the next free one in the pattern the site already uses', () => {
    expect(nextExtension(D(), S1)).toBe('100')
    expect(nextExtension(D({ a: { name: 'A', extension: '100' }, b: { name: 'B', extension: '101' } }), S1)).toBe('102')
    const hickory = Object.fromEntries([...Array(9)].map((_, i) => [`u${i}`, { name: `U${i}`, extension: String(100 + i) }]))
    expect(nextExtension(D({ ...hickory, e: { name: 'Elevator', extension: '701' } }), S1)).toBe('109')       // the gap, not 702
    expect(nextExtension(D({ a: { name: 'A', extension: '200' }, b: { name: 'B', extension: '201' } }), S1)).toBe('202')    // the site’s own block
    expect(nextExtension(D({ a: { name: 'A', extension: '208' }, b: { name: 'B', extension: '209' }, c: { name: 'C', extension: '210' } }), S1)).toBe('212')  // 211 is a service code
    expect(nextExtension(D({ a: { name: 'A', extension: '100' } }), 'annex')).toBe('101')                       // a site with nobody follows the organization’s
    expect(nextExtension(D({ a: { name: 'A', extension: '10' }, b: { name: 'B', extension: '11' }, c: { name: 'C', extension: '2000' } }), S1)).toBe('12')     // two digits
    expect(nextExtension(D({ a: { name: 'A', extension: '99' } }), S1)).toBe('100')                              // nothing left in the pattern
  })

  it('gives up on the pattern, and then on everything, only when nothing is free', () => {
    const d = D({}, { sites: { s1: { emergency_location: 'main', emergency_number: '+1', caller_id: '+1', outside_prefix: '8' } } })
    expect(nextExtension(d, S1)).toBe('100')
    const all = Object.fromEntries([...Array(100000)].map((_, i) => [`u${i}`, { name: 'x', extension: String(i) }]).filter(([, u]) => /^[1-8]\d{1,4}$/.test((u as { extension: string }).extension)))
    expect(nextExtension(D(all), S1)).toBe('')
  })
})

describe('a key, a number and a direct number', () => {
  it('makes a short safe key from the name, and a new one when it is taken (as the import does)', () => {
    expect(newUserKey('Ada Lovelace', D())).toBe('u-ada-lovelace')
    expect(newUserKey('  ¡Ñandú! ', D())).toBe('u-and')
    expect(newUserKey('!!!', D())).toBe('u-user')
    expect(newUserKey('x'.repeat(50), D())).toBe(`u-${'x'.repeat(30)}`)
    expect(newUserKey('Ada', D({ 'u-ada': { name: 'Ada', extension: '100' } }))).toBe('u-ada-2')
    expect(newUserKey('Ada', D({ 'u-ada': { name: 'Ada', extension: '100' }, 'u-ada-2': { name: 'Ada', extension: '101' } }, { boxes: { 'u-ada-3': { name: 'Box' } } }))).toBe('u-ada-4')
  })

  it('offers the organization’s numbers that nobody else shows', () => {
    const d = D({ a: { name: 'A', extension: '100', direct_number: '+17245550123' }, b: { name: 'B', extension: '101' } }, {
      numbers: { '+17245550123': { site: S1, open: { user: 'a' } }, '+17245550100': { site: S1, open: { user: 'b' } }, '+17245550111': { site: S1, open: { user: 'b' } } } })
    expect(directNumbers(d)).toEqual(['+17245550100', '+17245550111'])
    expect(directNumbers(d, 'a')).toEqual(['+17245550100', '+17245550111', '+17245550123'])
    expect(directNumbers(D())).toEqual([])
  })

  it('shows a direct number on outside calls, and the site’s number when there is none', () => {
    expect(withDirect({ name: 'A', site: S1, extension: '100', ring: 'app' }, '+17245550123')).toEqual({ name: 'A', site: S1, extension: '100', ring: 'app', direct_number: '+17245550123', show: 'direct' })
    expect(withDirect({ name: 'A', site: S1, extension: '100', direct_number: '+17245550123', show: 'direct' }, '')).toEqual({ name: 'A', site: S1, extension: '100', show: 'site' })
  })
})

describe('what else a publish sends', () => {
  const U = (over: Partial<Parameters<typeof alsoSent>[0] & object> = {}) => ({ changed: true, users: [], added: [], removed: [], ...over })
  it('says nothing when nothing else waits, and nothing for an API that does not say', () => {
    expect(alsoSent(undefined)).toBe('')
    expect(alsoSent(U({ users: ['u-cy'], added: ['u-cy'], other: [] }), 'u-cy')).toBe('')
  })
  it('counts the other users, changed or removed, apart from the one in front of the person', () => {
    expect(alsoSent(U({ users: ['u-cy', 'u-ada'], removed: [{ key: 'u-old', name: 'Old', extension: '150' }] }), 'u-cy')).toBe('2 other user changes')
    expect(alsoSent(U({ users: ['u-cy', 'u-ada'] }), 'u-cy')).toBe('1 other user change')
  })
  it('names the other parts of the phone system in words, joined plainly', () => {
    expect(alsoSent(U({ other: ['menus'] }))).toBe('changes to menus')
    expect(alsoSent(U({ other: ['menus', 'numbers'] }))).toBe('changes to menus and numbers')
    expect(alsoSent(U({ users: ['u-ada'], other: ['groups', 'hours', 'sites', 'weird'] }))).toBe('1 other user change, and changes to ring groups, hours, site settings and weird')
  })
})

describe('what else waits besides one user’s change, by name', () => {
  const ps = (u: Partial<Unpublished> | undefined, users: Record<string, { name: string; extension: string }> = { 'u-cy': { name: 'Cy', extension: '120' }, 'u-ada': { name: 'Ada', extension: '100' } }) =>
    ({ draft: D(users), unpublished: u && { changed: true, users: [], added: [], removed: [], ...u } }) as unknown as PhoneSystemSummary
  it('is nothing when nothing else waits, for an API that does not say, and for the user’s own change', () => {
    expect(otherChanges(ps(undefined))).toBeNull()
    expect(otherChanges(ps({}))).toBeNull()
    expect(otherChanges(ps({ users: ['u-cy'], added: ['u-cy'], other: [] }), 'u-cy')).toBeNull()
    expect(otherChanges(ps({ removed: [{ key: 'u-cy', name: 'Cy', extension: '120' }] }), 'u-cy')).toBeNull()
  })
  it('names users added, changed and removed, then the parts, and counts each', () => {
    const got = otherChanges(ps({ users: ['u-cy', 'u-ada', 'u-gone'], added: ['u-ada'], removed: [{ key: 'u-old', name: 'Old Hand', extension: '150' }], other: ['menus', 'numbers'] }), 'u-cy')!
    expect(got.items).toEqual(['Ada added', 'u-gone changed', 'Old Hand removed', 'menus', 'numbers'])      // a user the draft no longer has is named by their key
    expect(got.words).toBe('Ada added, u-gone changed, Old Hand removed and changes to menus and numbers')
    expect(otherChanges(ps({ other: ['hours'] }))!.words).toBe('changes to hours')
    expect(otherChanges(ps({ users: ['u-ada'] }))!.words).toBe('Ada changed')
    expect(otherChanges(ps({ other: ['weird'] }))!.items).toEqual(['weird'])
  })
  it('counts the user’s own earlier waiting change only when asked to (an edit of someone who already has one)', () => {
    const waiting = ps({ users: ['u-cy'] })
    expect(otherChanges(waiting, 'u-cy')).toBeNull()
    expect(otherChanges(waiting, 'u-cy', true)!.items).toEqual(['earlier changes to Cy'])
    expect(otherChanges(ps({ users: ['u-ada'] }), 'u-cy', true)!.items).toEqual(['Ada changed'])        // not theirs: no "earlier"
    expect(otherChanges(waiting, undefined, true)!.items).toEqual(['Cy changed'])
  })
})

describe('where calls still go to a voicemail box', () => {
  const d = D({ 'u-ben': { name: 'Ben', extension: '101' } }, {
    numbers: { '+17245550100': { site: S1, open: { group: 'everyone' }, closed: { voicemail: 'u-ben' } } },
    menus: { after: { greeting: 'x', options: { '2': { voicemail: 'u-ben' }, '3': { user: 'u-ben' } } }, other: { greeting: 'x', options: {}, timeout: { voicemail: 'u-ben' } } },
    groups: { everyone: { members: ['u-ben'], then: { voicemail: 'u-ben' } }, plain: { members: ['u-ben'] } },
    doors: { front: { name: 'Front', site: S1, extension: '310', open: { user: 'u-ben' }, closed: { voicemail: 'u-ben' } } },
  })
  it('lists every place that sends callers there, in words, and none for a box nothing names', () => {
    expect(voicemailUses(d, 'u-ben')).toEqual(['the number (724) 555-0100', 'the menu “after”', 'the menu “other”', 'the ring group “everyone”', 'the door station “Front”'])
    expect(voicemailUses(d, 'u-ada')).toEqual([])
    expect(voicemailUses({ version: 1 }, 'u-ben')).toEqual([])
  })
})

describe('a save error’s field in words', () => {
  it('names the field a person sees, and nothing for one they do not', () => {
    expect(fieldWords('users.u-cy.direct_number')).toBe('Direct number')
    expect(fieldWords('users.u-cy.email')).toBe('Email')
    expect(fieldWords('numbers.+1')).toBe('')
  })
})

describe('changes made by hand on the engine', () => {
  const base = { id: 'p', status: 'ready', domain: 'd', instance: 'i', published_version: 1, adopted: false, apps: false, draft: D(), draft_updated_at: '', problems: [] } as unknown as PhoneSystemSummary
  const drift = (changed: number, missing: number) => ({ checked_at: null, changed, missing, extra: [] })
  it('says nothing when the phones are as PhotonVox left them (hand-added extras are left alone and not news)', () => {
    expect(handEdits({ ...base, drift: drift(0, 0) })).toBeNull()
    expect(handEdits({ ...base, drift: { ...drift(0, 0), extra: [{ table: 't', uuid: 'u', label: 'x' }] } })).toBeNull()
  })
  it('counts what changed and what was removed, and still says it when the status is changed with no counts', () => {
    expect(handEdits({ ...base, status: 'changed', drift: drift(3, 1) })).toBe('The phones were changed by hand on the engine (3 changes, 1 removed)')
    expect(handEdits({ ...base, status: 'changed', drift: drift(1, 0) })).toBe('The phones were changed by hand on the engine (1 change)')
    expect(handEdits({ ...base, status: 'changed', drift: drift(0, 2) })).toBe('The phones were changed by hand on the engine (2 removed)')
    expect(handEdits({ ...base, status: 'changed', drift: drift(0, 0) })).toBe('The phones were changed by hand on the engine')
    expect(handEdits({ ...base, drift: drift(2, 0) })).toBe('The phones were changed by hand on the engine (2 changes)')
  })
})
