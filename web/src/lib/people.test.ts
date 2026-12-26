import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Draft, Site } from '../api/types'
import { forgetKept, keep, readKept } from './kept'
import { allIn, applyPaste, cells, check, fill, isBlank, newRow, readPaste, serverFindings, toText, type Around, type Field, type Row } from './people'

const SITES: Site[] = [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'America/New_York' }, { id: 's2', slug: 'annex', name: 'Annex', address: '', timezone: 'America/New_York' }]
const SITE = { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' }
const DRAFT: Draft = {
  version: 1, sites: { s1: { ...SITE, outside_prefix: '8' } }, numbers: {},
  users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com' }, 'u-pat': { name: 'Pat Pastor', site: 's1', extension: '101', direct_number: '+17245550123' } },
  doors: { front: { name: 'Front door', site: 's1', extension: '103', open: { user: 'u-ada' } }, side: { name: '', site: 's1', extension: '104', open: { user: 'u-ada' } } },
  pages: { all: { name: 'All call', site: 's1', extension: '105', members: ['u-ada'] }, np: { name: '', site: 's1', extension: '106', members: ['u-ada'] } },
}
const NEW: Around = { draft: { version: 1 }, site: 's1', sites: SITES, numbers: null }
const THERE: Around = { draft: DRAFT, site: 's1', sites: SITES, numbers: ['+17245550124', '+17245550125'] }
const ALL: Field[] = ['name', 'extension', 'email', 'direct', 'site']
const NO_DIRECT: Field[] = ['name', 'extension', 'email', 'site']
const typed = (name: string, extension: string, over: Partial<Row> = {}) => newRow({ name, extension, auto: false, ...over })
const exts = (rows: Row[]) => rows.map((r) => r.extension)
/** What is said about each row's fields, notes marked with "note:". */
const said = (rows: Row[], around: Around) => rows.map((r) => Object.fromEntries(Object.entries(check(rows, around).get(r.id) ?? {}).map(([k, f]) => [k, `${f.note ? 'note: ' : ''}${f.text}`])))

describe('the next free extension', () => {
  it('is given to every row without one, in order, past what is taken', () => {
    expect(exts(fill([newRow(), newRow(), newRow()], NEW))).toEqual(['100', '101', '102'])
    expect(exts(fill([newRow({ name: 'Cy' }), newRow()], THERE))).toEqual(['102', '107'])                // people, doors and paging groups have the others
    expect(exts(fill([typed('Cy', '799'), newRow()], THERE))).toEqual(['799', '1000'])                  // 8 dials out at this site, and 9 at any
  })

  it('goes on from the last suggestion, or from the first number typed', () => {
    expect(exts(fill([typed('A', '200'), newRow(), newRow()], NEW))).toEqual(['200', '201', '202'])
    expect(exts(fill([newRow({ name: 'A' }), typed('Elevator', '701'), newRow()], NEW))).toEqual(['100', '701', '101'])
    expect(exts(fill([typed('A', '210'), newRow()], NEW))).toEqual(['210', '212'])                         // 211 is a service number
    expect(exts(fill([typed('A', '911'), newRow()], NEW))).toEqual(['911', '100'])                         // nothing to go on from
  })

  it('stays put while it is free and its row is in use, and moves aside for a number that is typed', () => {
    const rows = fill([newRow({ name: 'A' }), newRow({ name: 'B' }), newRow({ name: 'C' })], NEW)
    expect(exts(fill(rows.slice(1), NEW))).toEqual(['101', '102'])                                         // the first was removed
    const clash = fill([{ ...rows[0], extension: '101', auto: false }, rows[1], rows[2]], NEW)
    expect(exts(clash)).toEqual(['101', '103', '102'])
    expect(fill(clash, NEW)).toEqual(clash)                                                                // settled: filling again changes nothing
    expect(fill(clash, NEW).every((r, i) => r === clash[i])).toBe(true)
  })

  it('starts again at 100 when nothing is left after the last one, and gives up when nothing is free', () => {
    expect(exts(fill([typed('A', '89999'), newRow()], NEW))).toEqual(['89999', '100'])
    const all = Object.fromEntries(Array.from({ length: 100000 }, (_, i) => [`u${i}`, { name: 'x', site: 's1', extension: String(i) }]))
    expect(exts(fill([newRow()], { ...NEW, draft: { version: 1, users: all } }))).toEqual([''])
  })
})

describe('what is wrong with a row', () => {
  it('says nothing about a blank one, or an extension that is left to be filled in', () => {
    const rows = [...fill([newRow(), newRow({ site: 's2' })], NEW), typed('Ada', '')]
    expect(rows.map(isBlank)).toEqual([true, true, false])
    expect(check(rows, NEW).size).toBe(0)
  })

  it.each([
    ['911', '911 is kept for emergency and service calls.'], ['933', '933 is kept for'], ['988', '988 is kept for'], ['411', '411 is kept for'], ['9911', '9911 is kept for'], ['8911', '8911 is kept for'],
    ['1', 'Use 2 to 5 digits.'], ['123456', 'Use 2 to 5 digits.'], ['Front', 'Use digits only.'], ['901', 'It can’t start with 9'], ['050', 'It can’t start with 0.'],
    ['801', 'It can’t start with 8: people at this site dial 8 first to call out.'],
    ['100', 'Ada Front already has 100.'], ['103', 'The door station “Front door” already has 103.'], ['104', 'The door station “side” already has 104.'],
    ['105', 'The paging group “All call” already has 105.'], ['106', 'The paging group “np” already has 106.'],
  ])('extension %s: %s', (ext, text) => {
    expect(said([typed('Cy', ext)], THERE)[0].extension).toContain(text)
  })

  it('takes every other extension, 112 among them (an organization may have one: ARCHITECTURE, 2026-12-22)', () => {
    for (const ext of ['10', '112', '912'.replace('9', '7'), '89999']) expect(said([typed('Cy', ext)], NEW)[0]).toEqual({})
    expect(said([typed('Cy', '801', { site: 's2' })], THERE)[0].extension).toBeUndefined()                 // 8 is only the main office's
  })

  it('tells both rows about an extension or a direct number they share', () => {
    const rows = [typed('Ada', '200', { direct: '+17245550124' }), newRow(), typed('', '200', { direct: '+17245550124' })]
    expect(said(rows, THERE)).toEqual([
      { extension: 'Row 3 already has 200.', direct: 'Row 3 already has this number.' }, {},
      { name: 'Enter a name.', extension: 'Row 1 (Ada) already has 200.', direct: 'Row 1 (Ada) already has this number.' }])
  })

  it('checks a name, an email and a direct number; a shared email is only a note', () => {
    expect(said([typed('100%', '200', { email: 'cy@example' }), typed('Di', '201', { email: 'ADA@example.com', direct: '+17245550123' }), typed('Ed', '202', { email: 'x@example.com', direct: '555-0100' }),
      typed('Flo', '203', { email: 'x@example.com', direct: '+17245550199' })], THERE)).toEqual([
      { name: 'A name can’t have < > % in it, and is at most 100 characters.', email: 'That doesn’t look like an email address.' },
      { email: 'note: Ada Front has this email too. That’s fine if they share it.', direct: 'Pat Pastor already has this number.' },
      { email: 'note: Row 4 (Flo) has this email too. That’s fine if they share it.', direct: '555-0100 isn’t a number of this phone system. Choose another.' },
      { email: 'note: Row 3 (Ed) has this email too. That’s fine if they share it.', direct: '(724) 555-0199 isn’t a number of this phone system. Choose another.' }])
  })

  it('names a site there is not, and notes one the phone system lacks', () => {
    expect(said([typed('A', '200', { site: 'Warehouse' }), typed('B', '201', { site: 's2' }), typed('C', '202', { site: 's1' })], THERE)).toEqual([
      { site: 'There’s no site called “Warehouse”. Choose one.' }, { site: 'note: This site isn’t in the phone system yet. Add it under Sites before you publish.' }, {}])
  })

  it('never guesses between two sites with one name: a person’s site is where 911 sends help', () => {
    const twins = [SITES[0], { ...SITES[1], name: 'main OFFICE' }]
    const put = (site: string) => applyPaste([], 0, readPaste(`Name\tSite\nAda\t${site}`, 'name', ALL)!, twins, 200).rows
    expect(put('Main office')[0].site).toBe('Main office')
    expect([...check(put('Main office'), { ...THERE, sites: twins }).values()][0].site).toEqual({ text: 'More than one site is called “Main office”. Choose one.' })
    expect(put('s2')[0].site).toBe('s2')
  })
})

describe('a paste', () => {
  const lines = (text: string, at: Field = 'name', shown = ALL) => readPaste(text, at, shown)?.lines

  it('reads cells as spreadsheets write them', () => {
    expect(cells('a\t"b\tc\nd"\t"say ""hi"""\r\n\r\n"Bo" Smith\t"open\n', '\t')).toEqual([['a', 'b c d', 'say "hi"'], ['"Bo" Smith', '"open']])
    expect(cells('"Front, Ada" , 100,  ada@example.com ', ',')).toEqual([['Front, Ada', '100', 'ada@example.com']])
  })

  it('leaves one value to the field', () => {
    expect(readPaste('Ada Front', 'name', ALL)).toBeNull()
    expect(readPaste('Front, Ada', 'name', ALL)).toBeNull()                                               // a name with a comma in it
    expect(readPaste('ada@example.com, ben@example.com', 'email', ALL)).toBeNull()
    expect(readPaste(' \n ', 'name', ALL)).toBeNull()
  })

  it('takes columns in the list’s order, with tabs or commas (what the typed list understood)', () => {
    const want = [{ name: 'Ada Front', extension: '100', email: 'ada@example.com', direct: '724-555-0123', site: 'Annex' }, { name: 'Ben Office', extension: '', email: '', direct: '', site: '' }]
    expect(lines('Ada Front\t100\tada@example.com\t724-555-0123\tAnnex\nBen Office\n')).toEqual(want)
    expect(lines('Ada Front, 100, ada@example.com, 724-555-0123, Annex\nBen Office')).toEqual(want)
    expect(lines('Ada, 100')).toEqual([{ name: 'Ada', extension: '100' }])
    expect(lines('Ada,,,,Annex')).toEqual([{ name: 'Ada', extension: '', email: '', direct: '', site: 'Annex' }])
  })

  it('takes one column of a sheet, from the field it was pasted in', () => {
    expect(lines('Front, Ada\nOffice, Ben')).toEqual([{ name: 'Front, Ada' }, { name: 'Office, Ben' }])
    expect(lines('Name\nAda\nLocation')).toEqual([{ name: 'Ada' }, { name: 'Location' }])
    expect(lines('Location\nAda')).toEqual([{ name: 'Location' }, { name: 'Ada' }])
    expect(lines('ext. 101\nx102\n103', 'extension')).toEqual([{ extension: '101' }, { extension: '102' }, { extension: '103' }])
    expect(lines('a@example.com\tAnnex', 'email', NO_DIRECT)).toEqual([{ email: 'a@example.com', site: 'Annex' }])
  })

  it('goes by a header line, in any order, and says which columns it has no place for', () => {
    expect(readPaste('E-mail,Full name,Location,DID,Department\nann@example.com,Ann,s2,+1 (724) 555-0123,Sales\n', 'name', ALL)).toEqual({ left: ['Department'], noDirect: false,
      lines: [{ name: 'Ann', email: 'ann@example.com', direct: '+1 (724) 555-0123', site: 's2' }] })
    expect(readPaste('First name\tLast name\tExt\tDID\tNotes\nAda\tFront\t100\t7245550123\t\n', 'email', NO_DIRECT)).toEqual({ left: ['DID'], noDirect: true, lines: [{ name: 'Ada Front', extension: '100' }] })
    expect(readPaste('Name\tExt\n', 'name', ALL)).toEqual({ left: [], noDirect: false, lines: [] })
    expect(readPaste('Name, Title\nAda, CEO', 'name', ALL)).toEqual({ left: ['Title'], noDirect: false, lines: [{ name: 'Ada' }] })
    expect(readPaste('Name\tEmail\tEmail\nAda\ta@example.com\tb@example.com', 'name', ALL)).toMatchObject({ left: ['Email'], lines: [{ email: 'a@example.com' }] })
  })

  it('knows a heading by its words, as spreadsheets really have them', () => {
    expect(readPaste('Employee Name\tExt #\tE-Mail Address\nAda\t201\tada@example.com', 'name', ALL)).toEqual({ left: [], noDirect: false, lines: [{ name: 'Ada', extension: '201', email: 'ada@example.com' }] })
    expect(readPaste('Last Name\tFirst Name\tPhone Ext.\tVoicemail E-mail\tDepartment name\nFront\tAda\t201\tada@example.com\tSales', 'name', ALL)).toEqual({ left: ['Department name'], noDirect: false,
      lines: [{ name: 'Ada Front', extension: '201', email: 'ada@example.com' }] })
    expect(readPaste('Employee First Name,Family name,Site name,Direct line no.\nAda,Front,Annex,7245550123', 'name', ALL)!.lines).toEqual([{ name: 'Ada Front', site: 'Annex', direct: '7245550123' }])
    expect(readPaste('Staff member\tOffice\tEmail\nAda\tFront\tada@example.com', 'name', ALL)).toEqual({ left: ['Office'], noDirect: false, lines: [{ name: 'Ada', email: 'ada@example.com' }] })
    expect(readPaste('Name (Last, First)\tExtension No.\n"Front, Ada"\t201', 'name', ALL)!.lines).toEqual([{ name: 'Front, Ada', extension: '201' }])
    // What a heading says exactly goes before what another one says roughly, wherever it stands; one about something else is never taken.
    expect(readPaste('Display label name\tManager email\tName\tEmail\nX\tboss@example.com\tAda\tada@example.com', 'name', ALL)).toMatchObject({ left: ['Display label name', 'Manager email'],
      lines: [{ name: 'Ada', email: 'ada@example.com' }] })
  })

  it('never takes a person for a heading', () => {
    expect(lines('Staff\nAda')).toEqual([{ name: 'Staff' }, { name: 'Ada' }])                              // a phone called "Staff"
    expect(lines('Staff\t201\nAda\t202')).toEqual([{ name: 'Staff', extension: '201' }, { name: 'Ada', extension: '202' }])
    expect(lines('Location 1\t\t\t\tSite B\nAda')?.length).toBe(2)
  })

  it('passes over a title above the column names, and says so; never over a person', () => {
    expect(readPaste('Cedar Works staff\t\t\n\nName\tExtension\tEmail\nAda\t201\tada@example.com', 'name', ALL)).toEqual({ left: ['the line above the column names'], noDirect: false,
      lines: [{ name: 'Ada', extension: '201', email: 'ada@example.com' }] })
    expect(readPaste('Cedar Works\t\nPhones, 2026\t\nName\tExt\nAda\t201', 'name', ALL)!.left).toEqual(['the lines above the column names'])
    expect(readPaste('Ada\t201\nName\tExt\nBen\t202', 'name', ALL)!.lines.map((l) => l.name)).toEqual(['Ada', 'Name', 'Ben'])
  })

  it('leaves out the sheet’s own row numbers', () => {
    const twelve = Array.from({ length: 12 }, (_, i) => `${i + 1}\tP${i}\t${201 + i}`).join('\n')
    expect(readPaste(twelve, 'name', ALL)).toMatchObject({ left: ['column 1'], lines: [{ name: 'P0', extension: '201' }, ...Array(11).fill({})] })
    expect(readPaste('1\tAda\n2\tBen', 'name', ALL)!.lines).toEqual([{ name: 'Ada' }, { name: 'Ben' }])
  })

  it('without one, goes by what is in the columns when that is not the list’s order', () => {
    expect(readPaste('Ada\tada@example.com\t100\t7\nBen\tben@example.com\t101\t8', 'name', ALL)).toEqual({ left: ['column 4'], noDirect: false,
      lines: [{ name: 'Ada', extension: '100', email: 'ada@example.com' }, { name: 'Ben', extension: '101', email: 'ben@example.com' }] })
    expect(lines('100\tAda\tada@example.com\tx\tAnnex')).toEqual([{ name: 'Ada', extension: '100', email: 'ada@example.com', site: 'Annex' }])
    expect(readPaste('ada@example.com\t100\tb@example.com\nc@example.com\t101\td@example.com', 'extension', ALL)).toMatchObject({ left: ['column 3'], lines: [{ extension: '100', email: 'ada@example.com' }, {}] })
    expect(readPaste('Ada\t100\ta@example.com\t7245550123', 'name', NO_DIRECT)).toMatchObject({ left: ['Direct number'], noDirect: true })
  })

  it('goes over the rows that are there and adds the ones it needs, up to what the table holds', () => {
    const rows = [typed('Ada', '100', { email: 'ada@example.com' }), newRow()]
    const p = readPaste('Bo\t\t\t(724) 555-0124\tannex\nCy\t201\t\t555-0100\tWarehouse\nDi', 'name', ALL)!
    const r = applyPaste(rows, 1, p, SITES, 3)
    expect(r.over).toBe(1)
    expect(r.rows.map(({ id: _id, ...x }) => x)).toEqual([
      { name: 'Ada', extension: '100', auto: false, email: 'ada@example.com', direct: '', site: '' },
      { name: 'Bo', extension: '', auto: true, email: '', direct: '+17245550124', site: 's2' },
      { name: 'Cy', extension: '201', auto: false, email: '', direct: '555-0100', site: 'Warehouse' }])
    expect(r.rows.slice(0, 2).map((x) => x.id)).toEqual(rows.map((x) => x.id))
    expect(applyPaste(rows, 0, readPaste('a@example.com\nb@example.com', 'email', ALL)!, SITES, 200).rows[0]).toMatchObject({ name: 'Ada', extension: '100', email: 'a@example.com' })
  })
})

it('knows every heading the API’s importers know (one shared list)', () => {
  const shared: Record<string, string[]> = JSON.parse(readFileSync(resolve(process.cwd(), '../contract/people/headings.json'), 'utf8'))
  const field: Record<string, Field> = { name: 'name', extension: 'extension', email: 'email', direct_number: 'direct', site: 'site' }
  expect(Object.keys(shared).filter((k) => k !== '$comment')).toEqual(Object.keys(field))
  for (const [column, f] of Object.entries(field)) {
    for (const h of shared[column]) expect([h, Object.keys(readPaste(`${h}\t${f === 'name' ? 'ext' : 'name'}\nx\ty`, 'name', ALL)!.lines[0])]).toEqual([h, expect.arrayContaining([f])])
  }
})

describe('to and from the API', () => {
  it('sends a header and a line for each person, and knows which row each line is', () => {
    const rows = [typed(' Front,  Ada ', '100', { email: 'ada@example.com', direct: '+17245550124', site: 's2' }), newRow(), typed('Bo "B" Lee', '101')]
    expect(toText(rows)).toEqual({ text: 'name,extension,email,direct_number,site\n"Front, Ada",100,ada@example.com,+17245550124,s2\n"Bo ""B"" Lee",101,,,', ids: [rows[0].id, rows[2].id] })
  })

  it('knows when everybody is in already', () => {
    const rows = [typed(' Ada  Front', '100'), newRow(), typed('Pat Pastor', '101')]
    expect(allIn(rows, DRAFT)).toBe(true)
    expect(allIn([...rows, typed('Pat Pastor', '102')], DRAFT)).toBe(false)
    expect(allIn(rows, { version: 1 })).toBe(false)
  })

  it('puts the API’s errors beside their fields, by the line that was sent', () => {
    const f = serverFindings([{ problems: [], errors: [] }, { problems: ['x'], errors: [{ field: 'extension', message: 'extension 101 is taken' }, { field: 'direct_number', message: 'Not yours.' }, { field: 'extension', message: 'again' }] },
      { problems: ['no name'] }, { problems: ['a line that was never sent'] }], [7, 8, 9])
    expect(Object.fromEntries(f)).toEqual({ 8: { extension: { text: 'Extension 101 is taken.' }, direct: { text: 'Not yours.' } }, 9: { name: { text: 'No name.' } } })
  })
})

describe('what is kept while the tab is open', () => {
  afterEach(() => vi.restoreAllMocks())
  it('is read back, forgotten, and never in the way when storage is off or holds something else', () => {
    keep('k', { a: 1 })
    expect(readKept('k')).toEqual({ a: 1 })
    forgetKept('k')
    expect(readKept('k')).toBeNull()
    sessionStorage.setItem('k', '{')
    expect(readKept('k')).toBeNull()
    vi.stubGlobal('sessionStorage', { getItem() { throw new Error('off') }, setItem() { throw new Error('off') }, removeItem() { throw new Error('off') } })
    expect(() => { keep('k', 1); forgetKept('k') }).not.toThrow()
    expect(readKept('k')).toBeNull()
  })
})
