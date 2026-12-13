import type { Draft, DraftUser } from '../api/types'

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

export const nameProblem = (name: string): string | null =>
  !name.trim() ? 'Enter a name.' : NAME.test(name.trim()) ? null : 'A name can’t have < > % in it, and is at most 100 characters.'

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
