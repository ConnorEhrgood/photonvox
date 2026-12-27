import type { Draft, Site } from '../api/types'
import { phone } from './format'
import { emailProblem, extensionProblem, nameProblem, nextExtension, RESERVED } from './users'

// The people table (components/PeopleTable.tsx): what a row holds, the free extension it is given, what is wrong with it, what a paste from a spreadsheet
// puts where, and the text the API reads. The rules are the API's (api/app/document/importer.py, which stays the judge: its errors come back to the table by row
// and column); lib/people.test.ts holds each one.

export type Field = 'name' | 'extension' | 'email' | 'direct' | 'site'
/** The columns, in the order the API reads them. */
export const FIELDS: Field[] = ['name', 'extension', 'email', 'direct', 'site']
export const LABEL: Record<Field, string> = { name: 'Name', extension: 'Extension', email: 'Email', direct: 'Direct number', site: 'Site' }

/** One person as typed. `auto`: the extension is PhotonVox's suggestion (the person has not typed one), so it moves aside for one that is typed. `direct` is one
 *  of the phone system's numbers in + form, or what was pasted when it is none of them; `site` is a site's id, '' for the table's own site, or likewise. */
export interface Row { id: number; name: string; extension: string; auto: boolean; email: string; direct: string; site: string }

/** What the rows are checked against: the phone system they go into, the site of a row that names none, the sites and the numbers a row may have. `numbers`
 *  null: nobody is given a direct number here (a new phone system has only its main number, which every call shows already). */
export interface Around { draft: Draft; site: string; sites: Site[]; numbers: string[] | null
  /** Numbers that are still with the old provider (docs/PORTING.md): nobody's direct number yet. */
  away?: ReadonlySet<string> }

/** What is said beside a field. `note`: worth knowing, and it stops nothing. */
export interface Finding { text: string; note?: boolean }
export type Findings = Partial<Record<Field, Finding>>

let last = 0
export const newRow = (over: Partial<Row> = {}): Row => ({ name: '', extension: '', auto: true, email: '', direct: '', site: '', ...over, id: ++last })

/** Nobody was entered in this row (a site alone, or the suggested extension, is not a person): it is never sent or complained about. */
export const isBlank = (r: Row): boolean => !r.name.trim() && !r.email.trim() && !r.direct && (r.auto || !r.extension)

const siteOf = (r: Row, around: Around): string => r.site || around.site

/** Why an extension can't be used at this site whoever has it (its length, a reserved number, the site's outside-line digit), in a few words: the column is
 *  narrow. The rule itself is lib/users.ts's. */
function shapeProblem(ext: string, around: Around, site: string): string | null {
  if (!extensionProblem(ext, around.draft, site, NOBODY)) return null
  if (!/^\d+$/.test(ext)) return 'Use digits only.'
  if (ext.length < 2 || ext.length > 5) return 'Use 2 to 5 digits.'
  if (RESERVED.has(ext)) return `${ext} is kept for emergency and service calls.`
  if (ext.startsWith('9')) return 'It can’t start with 9: people dial 9 first to call out.'
  if (ext.startsWith('0')) return 'It can’t start with 0.'
  return `It can’t start with ${ext[0]}: people at this site dial ${ext[0]} first to call out.`
}
const NOBODY = new Map<string, string>()

/** Who has each extension in the phone system already. */
function holders(d: Draft): Map<string, string> {
  const out = new Map<string, string>()
  for (const [k, x] of Object.entries(d.pages ?? {})) out.set(x.extension, `The paging group “${x.name || k}”`)
  for (const [k, x] of Object.entries(d.doors ?? {})) out.set(x.extension, `The door station “${x.name || k}”`)
  for (const u of Object.values(d.users ?? {})) out.set(u.extension, u.name)
  return out
}

/** The rows with an extension in every one that has none typed. A suggestion stays as it is while it is free and its row is in use, so numbers don't jump about;
 *  it moves when someone types that number elsewhere. The next one follows the last suggestion (or, before there is one, the last extension typed: someone who
 *  starts at 200 goes on with 201), from the first free one in the pattern the site already uses. */
export function fill(rows: Row[], around: Around): Row[] {
  const taken = new Set(holders(around.draft).keys())
  for (const r of rows) if (!r.auto && r.extension) taken.add(r.extension)
  const kept = new Set<number>()
  for (const r of rows) {
    if (!r.auto || !r.extension || isBlank(r) || taken.has(r.extension) || shapeProblem(r.extension, around, siteOf(r, around))) continue
    kept.add(r.id)
    taken.add(r.extension)
  }
  let suggested = ''
  let typed = ''
  const free = (site: string): string => {
    const after = Number(suggested || typed)
    const ok = (n: number) => !taken.has(String(n)) && !shapeProblem(String(n), around, site)
    for (let n = after ? after + 1 : Number(nextExtension(around.draft, site) || 100); n < 90000; n++) if (ok(n)) return String(n)
    for (let n = 100; n < 90000; n++) if (ok(n)) return String(n)
    return ''
  }
  return rows.map((r) => {
    if (!r.auto) {
      if (!shapeProblem(r.extension, around, siteOf(r, around))) typed = r.extension
      return r
    }
    const extension = kept.has(r.id) ? r.extension : free(siteOf(r, around))
    taken.add(extension)
    suggested = extension
    return extension === r.extension ? r : { ...r, extension }
  })
}

/** "Row 2 (Ben Office)": who else has it, so both can be found. */
const rowName = (rows: Row[], i: number): string => (rows[i].name.trim() ? `Row ${i + 1} (${rows[i].name.trim()})` : `Row ${i + 1}`)

/** Everything wrong (or worth knowing) with the rows, by row id. Blank rows have nothing, nor has an extension left empty (it is given the next free one). Two rows
 *  with the same extension are both told, each about the other. */
export function check(rows: Row[], around: Around): Map<number, Findings> {
  const held = holders(around.draft)
  const users = Object.values(around.draft.users ?? {})
  const emails = new Map(users.filter((u) => u.email).map((u) => [u.email!.toLowerCase(), u.name]))
  const directs = new Map(users.filter((u) => u.direct_number).map((u) => [u.direct_number!, u.name]))
  const at = { extension: new Map<string, number[]>(), email: new Map<string, number[]>(), direct: new Map<string, number[]>() }
  const key = { extension: (r: Row) => r.extension, email: (r: Row) => r.email.trim().toLowerCase(), direct: (r: Row) => r.direct }
  const live = rows.map((r) => !isBlank(r))
  rows.forEach((r, i) => {
    if (live[i]) for (const f of ['extension', 'email', 'direct'] as const) at[f].set(key[f](r), [...(at[f].get(key[f](r)) ?? []), i])
  })
  const other = (f: 'extension' | 'email' | 'direct', i: number): string | null => {
    const j = at[f].get(key[f](rows[i]))!.find((x) => x !== i)
    return j === undefined ? null : rowName(rows, j)
  }
  const out = new Map<number, Findings>()
  rows.forEach((r, i) => {
    if (!live[i]) return
    const f: Findings = {}
    const say = (field: Field, text: string | null | undefined, note = false) => { if (text && !f[field]) f[field] = note ? { text, note } : { text } }
    say('name', nameProblem(r.name))
    if (r.extension) say('extension', shapeProblem(r.extension, around, siteOf(r, around)))
    if (r.extension && !f.extension) {
      const who = held.get(r.extension) ?? other('extension', i)
      say('extension', who && (who === tidy(r.name) ? `${who} is in the phone system already, with ${r.extension}. Remove this row.` : `${who} already has ${r.extension}.`))
    }
    say('email', emailProblem(r.email))
    if (r.email.trim()) {
      const who = emails.get(r.email.trim().toLowerCase()) ?? other('email', i)
      say('email', who && `${who} has this email too. That’s fine if they share it.`, true)
    }
    if (r.direct) {
      if (around.away?.has(r.direct)) say('direct', `${phone(r.direct)} is still with the old provider. It can be a direct number once it has moved.`)
      if (!around.numbers?.includes(r.direct) && !directs.has(r.direct)) say('direct', `${phone(r.direct)} isn’t a number of this phone system. Choose another.`)
      const who = directs.get(r.direct) ?? other('direct', i)
      say('direct', who && `${who} already has this number.`)
    }
    if (r.site && !around.sites.some((s) => s.id === r.site)) {
      say('site', around.sites.some((s) => s.name.toLowerCase() === r.site.toLowerCase()) ? `More than one site is called “${r.site}”. Choose one.` : `There’s no site called “${r.site}”. Choose one.`)
    }
    else if (r.site && r.site !== around.site && around.draft.sites && !around.draft.sites[r.site]) {
      say('site', 'This site isn’t in the phone system yet. Add it under Sites before you publish.', true)
    }
    if (Object.keys(f).length) out.set(r.id, f)
  })
  return out
}

// ---- a paste from Excel, Google Sheets or a CSV file ----

const tidy = (s: string) => s.replace(/\s+/g, ' ').trim()

/** The cells of pasted text: tabs or commas between columns, quotes as spreadsheets write them (a cell with a line break or the separator in it). */
export function cells(text: string, separator: '\t' | ','): string[][] {
  const out: string[][] = [[]]
  const s = text.replace(/\r\n?/g, '\n')
  let i = 0
  for (;;) {
    while (separator === ',' && s[i] === ' ') i++
    let cell: string | null = null
    if (s[i] === '"') {                                           // quoted, if the quote closes at the end of the cell; otherwise it is just a character ("Bo" Smith)
      const m = /"((?:[^"]|"")*)"[ ]*(?=[\t,\n]|$)/y
      m.lastIndex = i
      const hit = m.exec(s)
      const end = hit ? i + hit[0].length : -1
      if (hit && (end >= s.length || s[end] === '\n' || s[end] === separator)) { cell = hit[1].replace(/""/g, '"'); i = end }
    }
    if (cell === null) {
      let end = i
      while (end < s.length && s[end] !== '\n' && s[end] !== separator) end++
      cell = s.slice(i, end)
      i = end
    }
    out[out.length - 1].push(tidy(cell))
    if (i >= s.length) break
    if (s[i] === '\n') out.push([])
    i++
  }
  return out.filter((line) => line.some(Boolean))
}

type Column = Field | 'first' | 'last'
/** Headings that say exactly what a column is, letters and digits only. The API's importer knows the ones in contract/people/headings.json (it has one name column). */
const HEADERS: Record<string, Column> = { name: 'name', fullname: 'name', displayname: 'name', person: 'name', employee: 'name', first: 'first', firstname: 'first', givenname: 'first',
  last: 'last', lastname: 'last', surname: 'last', familyname: 'last', extension: 'extension', ext: 'extension', extn: 'extension', extensionnumber: 'extension',
  email: 'email', emailaddress: 'email', mail: 'email', workemail: 'email', directnumber: 'direct', direct: 'direct', did: 'direct', number: 'direct', directline: 'direct',
  directdial: 'direct', site: 'site', location: 'site' }
const exactly = (cell: string): Column | undefined => HEADERS[cell.toLowerCase().replace(/[^a-z0-9]/g, '')]
/** A heading that is none of those, by the words in it: "Employee Name", "Phone Ext.", "Voicemail E-mail". The first that fits counts. */
const WORDS: [RegExp, Column][] = [[/\blast\b.*\bfirst\b|\bfirst\b.*\blast\b/, 'name'], [/\b(first|given)\b.*\bname\b/, 'first'], [/\b(last|family)\b.*\bname\b/, 'last'], [/\b(site|location)\b/, 'site'],
  [/\bname\b/, 'name'], [/\be ?mail\b/, 'email'], [/\b(ext|extn|extension)\b/, 'extension'], [/\bdid\b|\bdirect (number|line|dial|phone)\b/, 'direct'],
  [/^(user|staff|contact|(staff |team )?member)$/, 'name']]
/** Headings with such a word that are about something else. */
const ELSE = /\b(company|business|customer|department|dept|group|team name|job|middle|nick|domain|host|computer|device|manager|supervisor|emergency|street|city)\b/
const roughly = (cell: string): Column | undefined => {
  const words = cell.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()
  return ELSE.test(words) ? undefined : WORDS.find(([re]) => re.test(words))?.[1]
}
const headerOf = (cell: string): Column | undefined => exactly(cell) ?? roughly(cell)
/** The columns a header line names: what a heading says exactly goes before what another one says roughly. */
function named(line: string[], width: number): (Column | null)[] {
  const out: (Column | null)[] = Array.from({ length: width }, (_, i) => exactly(line[i] ?? '') ?? null)
  line.forEach((cell, i) => { const c = roughly(cell); if (!out[i] && c && !out.includes(c)) out[i] = c })
  return out
}

const isExtension = (s: string) => /^(?:ext\.? ?|x ?)?\d{2,5}$/i.test(s)
const isEmail = (s: string) => /^[^@\s]+@[^@\s]+$/.test(s)
const isPhone = (s: string) => /^[+\d().\s/-]+$/.test(s) && /^1?\d{10}$/.test(s.replace(/\D/g, ''))
/** What a cell looks like, when it can only be one thing. */
const kindOf = (s: string): Field | null => (isEmail(s) ? 'email' : isPhone(s) ? 'direct' : isExtension(s) ? 'extension' : null)

/** What a paste holds for the table. `left`: its columns that have no place there, by their heading; `noDirect`: direct numbers are among them. */
export interface Pasted { lines: Partial<Record<Field, string>>[]; left: string[]; noDirect: boolean }

/** What pasted text puts in the table, from the column `at` on, or null when it is one value for one field (the browser pastes it as always). With a header line
 *  the columns go by its names, in any order. Without one they go left to right from where the paste was made, unless what is in them says otherwise (a second
 *  column full of email addresses is not extensions). */
export function readPaste(text: string, at: Field, shown: Field[]): Pasted | null {
  const tabs = text.includes('\t')
  const byComma = tabs || at !== 'name' ? [] : cells(text, ',')
  // Commas are columns when what follows one reads like a column of ours (or is empty); "Front, Ada" copied from one column of a sheet is one name.
  const commas = byComma.some((l) => l.slice(1).some((c) => !c || kindOf(c))) || (byComma.length > 1 && byComma[0].length > 1 && isHeader(byComma[0], at))
  const lines = tabs ? cells(text, '\t') : commas ? byComma : text.split(/\r\n?|\n/).map((l) => [tidy(l)]).filter((l) => l[0])
  if (!lines.length || (lines.length === 1 && lines[0].length === 1)) return null
  const width = Math.max(...lines.map((l) => l.length))
  // A sheet may have its title above the column names. Those lines are passed over (and said), unless one of them reads like a person's.
  const top = isHeader(lines[0], at) ? 0 : lines.slice(0, 6).findIndex((l) => l.map(headerOf).includes('name') && isHeader(l, at) && l.filter(Boolean).length > 1)
  const header = top === 0 || (top > 0 && !lines.slice(0, top).some((l) => l.some(kindOf)))
  const heads = header ? lines[top] : []
  const body = header ? lines.slice(top + 1) : lines
  const columns: (Column | null)[] = header ? named(heads, width) : guess(body, width, at, shown)
  const placed = (c: Column | null, i: number) => c !== null && (c === 'first' || c === 'last' || shown.includes(c)) && columns.indexOf(c) === i
  const heading = (c: Column | null, i: number) => heads[i] || (c && c !== 'first' && c !== 'last' ? LABEL[c] : `column ${i + 1}`)
  const left = header && top > 0 ? [`the ${top === 1 ? 'line' : 'lines'} above the column names`] : []
  left.push(...columns.flatMap((c, i) => (placed(c, i) || !body.some((l) => l[i]) ? [] : [heading(c, i)])))
  return {
    left, noDirect: !shown.includes('direct') && columns.some((c, i) => c === 'direct' && body.some((l) => l[i])),
    lines: body.map((l) => {
      const get = (c: Column) => { const i = columns.indexOf(c); return i < 0 ? undefined : l[i] ?? '' }
      const out: Partial<Record<Field, string>> = {}
      for (const f of shown) { const v = get(f); if (v !== undefined) out[f] = v }
      if (columns.includes('first') || columns.includes('last')) out.name ||= tidy(`${get('first') ?? ''} ${get('last') ?? ''}`)
      if (out.extension) out.extension = out.extension.replace(/^(?:ext\.? ?|x ?)(?=\d)/i, '')
      return out
    }),
  }
}

/** Whether a line of a paste names the columns. One cell alone must name the column it was pasted in (a phone called "Location" is a person's name here), and
 *  "Staff" alone may be a phone's name too: beside another heading it is a heading. */
function isHeader(line: string[], at: Field): boolean {
  const known = line.map(headerOf).filter(Boolean)
  const name = line.some((c) => exactly(c) === 'name' || (roughly(c) === 'name' && /name|first/i.test(c)))
  if (line.some(kindOf)) return false                      // "ext. 101" is somebody's
  return line.length === 1 ? (at === 'name' ? name : known[0] === at) : new Set(known).size > 1 || name
}

/** The columns of a paste without a header line. */
function guess(lines: string[][], width: number, at: Field, shown: Field[]): (Field | null)[] {
  const order = at === 'name' ? FIELDS : shown.slice(shown.indexOf(at))
  const inOrder = Array.from({ length: width }, (_, i) => order[i] ?? null)
  if (width === 1) return inOrder
  const kinds = inOrder.map((_, i): Field | 'count' | null => {
    if (lines.length > 1 && lines.every((l, n) => l[i] === String(n + 1))) return 'count'          // 1, 2, 3...: the sheet's own row numbers, nobody's extension
    const filled = lines.map((l) => l[i]).filter(Boolean)
    const kind = (['email', 'direct', 'extension'] as const).find((k) => filled.length > 0 && filled.filter((c) => kindOf(c) === k).length * 2 > filled.length)
    return kind ?? null
  })
  if (kinds.every((k, i) => !k || k === inOrder[i])) return inOrder
  const text = at === 'name' ? kinds.findIndex((k, i) => !k && lines.some((l) => l[i])) : -1
  return kinds.map((k, i) => (k ? (k !== 'count' && kinds.indexOf(k) === i ? k : null) : i === text ? 'name' : inOrder[i] === 'site' ? 'site' : null))
}

/** A pasted number in + form ("(724) 555-0100" is +17245550100), or as it came when it is not one. */
const asNumber = (s: string): string => (isPhone(s) ? `+1${s.replace(/\D/g, '').slice(-10)}` : s)
/** A pasted site by its name (or id), or as it came: also when two sites have that name, so somebody chooses (a person's site is where 911 sends help). */
const asSite = (s: string, sites: Site[]): string => {
  const found = sites.filter((x) => x.id === s || x.name.toLowerCase() === s.toLowerCase())
  return found.length === 1 ? found[0].id : s
}

/** The rows with a paste put in from row `from` on: over what is there, and as many rows more as it needs, up to `max` in all. `over`: how many did not fit. */
export function applyPaste(rows: Row[], from: number, p: Pasted, sites: Site[], max: number): { rows: Row[]; over: number } {
  const room = Math.max(0, Math.min(p.lines.length, max - from))
  const out = [...rows]
  for (let i = 0; i < room; i++) {
    const { extension, direct, site, ...rest } = p.lines[i]
    out[from + i] = {
      ...(rows[from + i] ?? newRow()), ...rest,
      ...(extension === undefined ? {} : { extension, auto: !extension }),
      ...(direct === undefined ? {} : { direct: asNumber(direct) }),
      ...(site === undefined ? {} : { site: asSite(site, sites) }),
    }
  }
  return { rows: out, over: p.lines.length - room }
}

// ---- to and from the API ----

const quoted = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)

/** The people as the API reads them: a header line and one line each, blank rows left out. `ids` says which row each line is. */
export function toText(rows: Row[]): { text: string; ids: number[] } {
  const people = rows.filter((r) => !isBlank(r))
  const lines = people.map((r) => [r.name, r.extension, r.email, r.direct, r.site].map((c) => quoted(tidy(c))).join(','))
  return { text: ['name,extension,email,direct_number,site', ...lines].join('\n'), ids: people.map((r) => r.id) }
}

/** Whether everybody in the rows is in the phone system, with the extension that was sent. */
export function allIn(rows: Row[], d: Draft): boolean {
  const there = new Set(Object.values(d.users ?? {}).map((u) => `${u.extension} ${u.name}`))
  return rows.every((r) => isBlank(r) || there.has(`${r.extension} ${tidy(r.name)}`))
}

/** The API's errors by row and field. A row of its answer is the line it was sent on. */
export function serverFindings(answer: { errors?: { field: string; message: string }[]; problems: string[] }[], ids: number[]): Map<number, Findings> {
  const out = new Map<number, Findings>()
  answer.forEach((a, i) => {
    const errors = a.errors ?? a.problems.map((message) => ({ field: 'name', message }))
    if (!errors.length || ids[i] === undefined) return
    const f: Findings = {}
    for (const e of errors) f[e.field === 'direct_number' ? 'direct' : (e.field as Field)] ??= { text: `${e.message.charAt(0).toUpperCase()}${e.message.slice(1)}${/[.!?]$/.test(e.message) ? '' : '.'}` }
    out.set(ids[i], f)
  })
  return out
}
