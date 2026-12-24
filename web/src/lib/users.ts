import type { Draft, DraftUser, PhoneSystemSummary, Unpublished } from '../api/types'
import { phone } from './format'

// The rules a user must meet, as the document's validation states them (api/app/document/validate.py, model.py and importer.py), so the Add and Edit
// dialogs can say what is wrong in words as the person types. The API checks the same again when the draft is saved and when it is published; this
// only saves a round trip. A rule changed there is changed here (lib/users.test.ts holds each one).

/** N11 service codes and 933: never extensions. 911 is among them. */
const SERVICE_CODES = ['211', '311', '411', '511', '611', '711', '811', '911', '933', '988']
/** Those, and each one dialed after 8 or 9 for an outside line (8911, 9933…): an extension with that number would take an outside call. */
export const RESERVED: ReadonlySet<string> = new Set([...SERVICE_CODES, ...['8', '9'].flatMap((p) => SERVICE_CODES.map((c) => p + c))])

const EMAIL = /^[^@\s<>"'%,;]+@[^@\s<>"'%,;]+\.[^@\s<>"'%,;]+$/
// eslint-disable-next-line no-control-regex
const NAME = /^[^<>%\x00-\x1f\x7f]{1,100}$/

/** Whether the phone engine would run something in a name instead of showing it ("${...}", or a "$" written as "&#36;"): api/app/document/names.py. */
export const runs = (name: string): boolean => /\$[$\\]*\{/.test(name) || /&(?:amp;)*#/.test(name.replaceAll('$', ''))

/** `stored`: the name this user has already. It may stay whatever is in it (the API writes it harmless), so an old name never stops another change. */
export const nameProblem = (name: string, stored?: string): string | null =>
  !name.trim() ? 'Enter a name.' : !NAME.test(name.trim()) ? 'A name can’t have < > % in it, and is at most 100 characters.'
    : runs(name) && name.trim() !== stored ? 'A name can’t have “${” or “&#” in it: the phone system would read it as a command.' : null

export const emailProblem = (email: string): string | null =>
  !email.trim() || (email.trim().length <= 320 && EMAIL.test(email.trim())) ? null : 'That doesn’t look like an email address.'

/** Whose each extension in the draft is, in words ("Ada’s", "the door station “front”’s"): users, door stations and paging groups all take extensions. */
function holders(d: Draft): Map<string, string> {
  const out = new Map<string, string>()
  for (const u of Object.values(d.users ?? {})) out.set(u.extension, `${u.name}’s`)
  for (const [k, x] of Object.entries(d.doors ?? {})) out.set(x.extension, `the door station “${x.name || k}”’s`)
  for (const [k, x] of Object.entries(d.pages ?? {})) out.set(x.extension, `the paging group “${x.name || k}”’s`)
  return out
}

/** Why this extension can't be used for a user at this site, in plain words, or null when it can. */
export function extensionProblem(extension: string, d: Draft, siteId: string, held: Map<string, string> = holders(d)): string | null {
  if (!extension) return 'Enter an extension.'
  if (!/^\d+$/.test(extension)) return 'An extension is made of digits only.'
  if (extension.length < 2 || extension.length > 5) return 'An extension is 2 to 5 digits.'
  if (extension.startsWith('9')) return 'An extension can’t start with 9: people dial 9 first to reach an outside line.'
  if (extension.startsWith('0')) return 'An extension can’t start with 0.'
  if (RESERVED.has(extension)) return `${extension} is a service number (911, 988, 311…), or one dialed after 8 or 9 for an outside line, and can’t be an extension.`
  const prefix = d.sites?.[siteId]?.outside_prefix
  if (prefix && extension.startsWith(prefix)) return `At this site ${prefix} starts an outside call, so no extension may start with it.`
  const holder = held.get(extension)
  return holder ? `Extension ${extension} is already ${holder}.` : null
}

/** The next free extension in the pattern the site already uses: the length most of its people have, from the lowest of those up (100 for the first). */
export function nextExtension(d: Draft, siteId: string): string {
  const people = Object.values(d.users ?? {})
  const here = people.filter((u) => u.site === siteId)
  const mine = here.length ? here : people
  const counts = new Map<number, number>()
  for (const u of mine) counts.set(u.extension.length, (counts.get(u.extension.length) ?? 0) + 1)
  const len = [...counts.entries()].sort((a, b) => b[1] - a[1] || b[0] - a[0])[0]?.[0] ?? 3
  const start = mine.length ? Math.min(...mine.filter((u) => u.extension.length === len).map((u) => Number(u.extension))) : 100
  const held = holders(d)
  for (let n = start; n < 10 ** len; n++) if (!extensionProblem(String(n), d, siteId, held)) return String(n)
  for (let n = 100; n < 100000; n++) if (!extensionProblem(String(n), d, siteId, held)) return String(n)
  return ''
}

/** The key a new user gets in the document: "u-" and the name, made short and safe, and numbered when another user has it (as the import does). */
export function newUserKey(name: string, d: Draft): string {
  const taken = new Set([...Object.keys(d.users ?? {}), ...Object.keys(d.boxes ?? {})])
  const base = 'u-' + (name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30) || 'user')
  let key = base
  for (let i = 2; taken.has(key); i++) key = `${base}-${i}`
  return key
}

/** The organization's numbers a user can show as theirs: the ones in the phone system that no one else shows. */
export function directNumbers(d: Draft, exceptUser?: string): string[] {
  const used = new Set(Object.entries(d.users ?? {}).filter(([k, u]) => k !== exceptUser && u.direct_number).map(([, u]) => u.direct_number))
  return Object.keys(d.numbers ?? {}).filter((n) => !used.has(n)).sort()
}

/** The user as the document holds them once a direct number is chosen or cleared (a direct number is shown on outside calls; none shows the site's). */
export function withDirect(u: DraftUser, direct: string): DraftUser {
  const { direct_number: _gone, show: _show, ...rest } = u
  return direct ? { ...rest, direct_number: direct, show: 'direct' } : { ...rest, show: 'site' }
}

/** The parts of the phone system a publish sends besides users, in words (the keys the API names in `unpublished.other`). */
const PARTS: Record<string, string> = { sites: 'site settings', hours: 'hours', numbers: 'numbers', menus: 'menus', groups: 'ring groups', boxes: 'voicemail boxes', doors: 'door stations',
  pages: 'paging groups', calling: 'calling rules', features: 'features', voice: 'the menu voice', call_rules: 'the unanswered-call setting',
  site_call_rules: 'the unanswered-call settings of sites' }

const list = (xs: string[]): string => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`)

/** What else a publish sends, as a phrase ("2 other user changes, and changes to menus and numbers"), or '' when nothing else waits. `except`: the user the
 *  person is looking at, who is not "other". A publish sends the whole draft, so a person is told about every part of it, not only the users. */
export function alsoSent(u: Unpublished | undefined, except?: string): string {
  if (!u) return ''
  const users = new Set([...u.users, ...u.removed.map((r) => r.key)])
  if (except) users.delete(except)
  const parts = (u.other ?? []).map((k) => PARTS[k] ?? k)
  const bits = [users.size ? `${users.size} other user ${users.size === 1 ? 'change' : 'changes'}` : '', parts.length ? `changes to ${list(parts)}` : ''].filter(Boolean)
  return bits.join(', and ')
}

/** What else waits to go to the phones besides the change a person is making to `except` (a publish sends the whole phone system), by name: who was added, changed
 *  or removed, and which other parts differ. `items` is one entry per thing, so a count of them says how many; `words` is them as a phrase ("Dee Newhire added, and
 *  changes to menus and numbers"). `own`: the user's own earlier waiting change counts too (an edit of someone who already had one). Null: nothing else waits. */
export function otherChanges(ps: PhoneSystemSummary, except?: string, own = false, skip: string[] = []): { items: string[]; words: string } | null {
  const u = ps.unpublished
  if (!u) return null
  const name = (k: string) => ps.draft.users?.[k]?.name ?? k
  const added = new Set(u.added)
  const people = [
    ...u.users.filter((k) => k !== except).map((k) => `${name(k)} ${added.has(k) ? 'added' : 'changed'}`),
    ...u.removed.filter((r) => r.key !== except).map((r) => `${r.name} removed`),
    ...(own && except && u.users.includes(except) ? [`earlier changes to ${name(except)}`] : []),
  ]
  const parts = (u.other ?? []).filter((k) => !skip.includes(k)).map((k) => PARTS[k] ?? k)          // `skip`: the part this change itself is
  const items = [...people, ...parts]
  if (!items.length) return null
  return { items, words: list([...people, ...(parts.length ? [`changes to ${list(parts)}`] : [])]) }
}

/** Whether someone changed the phone system on the engine by hand (the Overview warns about it): the sentence that says so, or null. A publish puts PhotonVox's saved
 *  version back over those changes, so a person is told before it goes. */
export function handEdits(ps: PhoneSystemSummary): string | null {
  const changed = ps.drift?.changed ?? 0
  const missing = ps.drift?.missing ?? 0
  if (ps.status !== 'changed' && !changed && !missing) return null
  const counts = [changed > 0 && `${changed} change${changed === 1 ? '' : 's'}`, missing > 0 && `${missing} removed`].filter(Boolean).join(', ')
  return `The phones were changed by hand on the engine${counts ? ` (${counts})` : ''}`
}

/** Where calls still go to this user's voicemail box (a number, a menu, a ring group's next step, a door station), in words. A box that is switched off
 *  answers nothing, so the person who switches it off is told first. */
export function voicemailUses(d: Draft, user: string): string[] {
  const goes = (t?: Record<string, string> | null) => !!t && t.voicemail === user
  const out: string[] = []
  for (const [k, n] of Object.entries(d.numbers ?? {})) if (goes(n.open) || goes(n.closed)) out.push(`the number ${phone(k)}`)
  for (const [k, m] of Object.entries(d.menus ?? {})) if (goes(m.timeout) || Object.values(m.options).some(goes)) out.push(`the menu “${k}”`)
  for (const [k, g] of Object.entries(d.groups ?? {})) if (goes(g.then)) out.push(`the ring group “${k}”`)
  for (const [k, x] of Object.entries(d.doors ?? {})) if (goes(x.open) || goes(x.closed)) out.push(`the door station “${x.name || k}”`)
  return out
}

/** A save error's field path in words ("users.u-cy.direct_number" is "Direct number"), or '' for a path with no plain name. */
const FIELDS: Record<string, string> = { call_rules: 'Call settings', ring_seconds: 'Ring time', name: 'Name', extension: 'Extension', email: 'Email', direct_number: 'Direct number', site: 'Site', voicemail: 'Voicemail', ring: 'Where calls ring',
  show: 'Number shown' }
export const fieldWords = (path: string): string => FIELDS[path.split('.').pop() ?? ''] ?? ''
