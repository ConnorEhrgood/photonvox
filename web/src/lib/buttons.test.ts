import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { Button, ButtonPerson, Shape } from '../api/buttons'
import { allSpots, changePlaces, checkLabel, labelOf, type Layer, merge, MESSAGES, modulesIn, namesOf, prettyNumber, problemsOf, readNumber, sameLayout, saysOf, spotName, spotsOn, tidy } from './buttons'

const file = (p: string) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))
/** The server's own table of cases (api/tests/unit/test_buttons.py reads it too), so that the page and the server say the same. */
const CASES = file('../api/tests/fixtures/button_rules.json') as {
  numbers: { text: string; number?: string; code?: string; server_only?: boolean }[]; labels: { text: string; ok: boolean }[]; messages: Record<string, string>
}
const SHAPES = file('../contract/phone-buttons/shapes.json') as Shape[]
const shape = (m: string) => SHAPES.find((s) => s.model === m)!
const person = (key: string, name: string, extension: string, o: Partial<ButtonPerson> = {}): ButtonPerson => ({ key, name, extension, site_id: 's1', live: true, private: false, refused: '', ...o })
const PEOPLE = [person('ada', 'Ada Front', '100'), person('ben', 'Ben Office', '101', { private: true }), person('odd', 'Odd One', '112', { refused: 'Odd One has extension 112' })]
const NAMES = namesOf(PEOPLE, [{ key: 'all', name: 'Everybody', extension: '700' }], { cleo: { name: 'Cleo Annex', extension: '150' }, left: { name: '', extension: '' } })
const plain = (s: string) => s.replace(/’/g, "'")

describe('numbers and labels', () => {
  it.each(CASES.numbers.filter((c) => !c.server_only))('$text', ({ text, number, code }) => {
    const got = readNumber(text)
    if (number) expect(got).toBe(number)
    else expect(got).toMatchObject({ code })
  })
  it.each(CASES.labels)('label "$text"', ({ text, ok }) => expect(checkLabel(text) === null).toBe(ok))
  it('says the server’s own two sentences about 911', () => {
    expect(plain(MESSAGES.emergency)).toBe(CASES.messages.emergency)
    expect(plain(MESSAGES.emergency_label)).toBe(CASES.messages.emergency_label)
  })
  it('names the digit to leave out', () => expect(readNumber('8 724 555 0123')).toMatchObject({ message: 'Leave out the 8 for an outside line. The button doesn’t need it.' }))
  it('shows a US number in groups and any other as it is', () => expect([prettyNumber('+17245550123'), prettyNumber('+442079460000')]).toEqual(['724-555-0123', '+442079460000']))
})

describe('places', () => {
  it('counts down the left side, then the right, then the next page', () => {
    const first = spotsOn(shape('GRP2612'), 'main', 0, 0)
    expect(first.map((s) => [s.place, s.side, s.row])).toEqual([['1', 'left', 0], ['2', 'left', 1], ['3', 'right', 0], ['4', 'right', 1]])
    expect(spotsOn(shape('GRP2612'), 'main', 0, 3).map((s) => s.place)).toEqual(['13', '14', '15', '16'])
    expect(spotsOn(shape('GRP2612'), 'extra', 0, 0)).toEqual([])
  })
  it('knows every key of a phone and of its side modules', () => {
    expect(SHAPES.map((s) => [s.model, allSpots(s, 0).length])).toContainEqual(['GRP2602', 8])
    expect(allSpots(shape('GRP2614'), 0).at(-1)!.place).toBe('e24')
    const big = allSpots(shape('GRP2650'), 9)
    expect([big.length, big.at(-1)!.place]).toEqual([56 + 160, 'm4.40'])
    expect(['3', 'e2', 'm1.21'].map((p) => spotName([...allSpots(shape('GRP2614'), 0), ...big].find((s) => s.place === p)!))).toEqual(['Button 3', 'Lower button 2', 'Side module 1, button 21'])
  })
  it('sees how many side modules have buttons', () => {
    expect(modulesIn([{ 'm2.3': { kind: 'voicemail' }, 'm3.1': { kind: 'none' } }, { 2: { kind: 'voicemail' } }])).toBe(2)
    expect(modulesIn([])).toBe(0)
  })
})

describe('which layout wins', () => {
  const org: Layer = { scope: 'org', ref: '', name: 'everybody', layout: { 2: { kind: 'park', slot: 1 }, 3: { kind: 'voicemail' }, 1: { kind: 'voicemail' } } }
  const own: Layer = { scope: 'person', ref: 'ada', name: 'Ada Front', layout: { 3: { kind: 'none' }, 4: { kind: 'dial', person: 'ada' } } }
  it('the later one, place by place, and button 1 stays the line', () => {
    const got = merge([org, own])
    expect([got[1].button.kind, got[2].from?.name, got[3].button.kind, got[4].from?.name, got[5]]).toEqual(['line', 'everybody', 'none', 'Ada Front', undefined])
    expect(merge([{ ...org, layout: { 1: { kind: 'line', label: 'Desk' } } }])[1].button.label).toBe('Desk')
  })
  it('two buttons change places in the layout one works on; one from a layer above comes along', () => {
    expect(changePlaces(own.layout, merge([org, own]), '2', '4', shape('GRP2612'))).toEqual({ 3: { kind: 'none' }, 2: { kind: 'dial', person: 'ada' }, 4: { kind: 'park', slot: 1 } })
    expect(changePlaces({}, merge([org]), '2', '9', shape('GRP2612'))).toEqual({ 2: { kind: 'none' }, 9: { kind: 'park', slot: 1 } })
  })
  it('the phone’s own line never moves, and a second line only to where a line can be', () => {
    const shown = merge([org, { ...own, layout: { 2: { kind: 'line' } } }])
    for (const [a, b] of [['1', '3'], ['3', '1'], ['3', '3'], ['2', '9'], ['9', '2']]) expect(changePlaces(own.layout, shown, a, b, shape('GRP2612'))).toBe(own.layout)
    expect(changePlaces({}, shown, '2', '4', shape('GRP2612'))[4]).toEqual({ kind: 'line' })
  })
  it('two layouts are the same whatever is left empty in them', () => {
    expect(sameLayout({ 2: { kind: 'voicemail', label: ' ' } }, { 2: { label: '', kind: 'voicemail' } })).toBe(true)
    expect(sameLayout({ 2: { kind: 'voicemail' } }, {})).toBe(false)
    expect(tidy({ label: ' Boss ', kind: 'watch', person: 'ada', number: '' })).toEqual({ kind: 'watch', person: 'ada', label: 'Boss' })
    expect(tidy({ kind: 'page', group: 'all' })).toEqual({ kind: 'page', group: 'all' })
    expect(tidy({ kind: 'park', slot: 3 })).toEqual({ kind: 'park', slot: 3 })
  })
})

describe('words', () => {
  const words = (b: Button) => [labelOf(b, NAMES), saysOf(b, NAMES)]
  it.each<[Button, string, string]>([
    [{ kind: 'line' }, '', 'The phone’s line'], [{ kind: 'watch', person: 'ada' }, 'Ada Front', 'Shows when Ada Front is on a call, and calls them'],
    [{ kind: 'watch', person: 'ada', label: 'Boss' }, 'Boss', 'Shows when Ada Front is on a call, and calls them'], [{ kind: 'dial', person: 'cleo' }, 'Cleo Annex', 'Calls Cleo Annex'],
    [{ kind: 'dial', number: '7245550123', label: 'Supplier' }, 'Supplier', 'Calls 724-555-0123'], [{ kind: 'dial', number: '12' }, '12', 'Calls 12'], [{ kind: 'dial' }, '', 'Calls …'],
    [{ kind: 'park', slot: 2 }, 'Park 2', 'Parked calls, place 2'], [{ kind: 'park' }, 'Park', 'Parked calls, place …'], [{ kind: 'voicemail' }, 'Voicemail', 'Voicemail'],
    [{ kind: 'transfer', person: 'left' }, 'Somebody who left', 'Transfers the call to somebody who left'], [{ kind: 'page', group: 'all' }, 'Everybody', 'Pages Everybody'],
    [{ kind: 'intercom', person: 'ada' }, 'Ada Front', 'Intercom to Ada Front'], [{ kind: 'none' }, '', 'Nothing'],
  ])('%j', (b, label, says) => expect(words(b)).toEqual([label, says]))
})

describe('what is still wrong', () => {
  const wrong = (b: Button) => problemsOf(b, PEOPLE, NAMES).map((p) => p.field)
  it('a label with a sign the phone’s file can’t hold', () => {
    expect(problemsOf({ kind: 'voicemail', label: 'R&D <x>' }, PEOPLE, NAMES)).toEqual([{ field: 'label', message: 'A label can’t have <, > or % in it.' }])
    expect(wrong({ kind: 'voicemail', label: 'R&D é' })).toEqual([])
  })
  it.each<[Button, string[]]>([
    [{ kind: 'watch' }, ['person']], [{ kind: 'watch', person: 'ada' }, []], [{ kind: 'watch', person: 'ben' }, ['person']], [{ kind: 'dial', person: 'ben' }, []], [{ kind: 'dial', person: 'odd' }, ['person']],
    [{ kind: 'dial' }, ['person']], [{ kind: 'dial', number: '911' }, ['number']], [{ kind: 'transfer', number: '7245550123' }, []], [{ kind: 'park' }, ['slot']], [{ kind: 'park', slot: 100 }, ['slot']],
    [{ kind: 'park', slot: 9 }, []], [{ kind: 'page' }, ['group']], [{ kind: 'page', group: 'all', label: '911' }, ['label']], [{ kind: 'watch', person: 'left' }, ['person']], [{ kind: 'none' }, []],
  ])('%j', (b, fields) => expect(wrong(b)).toEqual(fields))
})
