import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { TransferState } from '../api/transfers'
import { order, SAMPLES, transfer } from '../test/transfers'
import {
  canTellAgain, customerWords, dateWords, dayAgain, dayAndZone, dayText, dayWords, differences, errorOf, fieldsOf, fileProblem, hasWords, headline, isGone, numbersOf, numbersWords, placeOf, readNumbers, shortName, sizeWords, STATE, stateOf,
  storedWords, unsure, withoutSecrets, words, zoneWords, plainly,
} from './transfers'

const NY = 'America/New_York'
const NOW = new Date('2026-12-27T15:00:00Z')
const DAY = '2027-01-12T15:00:00+00:00'
/** Words of the trade that nobody is to read here. */
const TRADE = /\bport(s|ed|ing|ability|able)?\b|\bFOC\b|\bLOA\b|\bCSR\b|\bBTN\b|RespOrg/i

describe('the numbers somebody pastes', () => {
  it('reads every usual form, with anything between them', () => {
    const typed = '(724) 555-0142\n724-555-0143, 724.555.0144; 7245550145\t+1 724 555 0146 | 1-724-555-0147\r\n17245550148 7245550149\n+17245550150\n724/555/0151\n2. (724)555-0152'
    expect(readNumbers(typed)).toEqual({ numbers: Array.from({ length: 11 }, (_, i) => `+17245550${142 + i}`), twice: 0, unread: [] })
  })
  it('takes one that is there twice once, and says so', () => {
    expect(readNumbers('724-555-0142\n(724) 555-0142')).toEqual({ numbers: ['+17245550142'], twice: 1, unread: [] })
  })
  it('names what looks like a number and isn’t one: nothing is left out unseen', () => {
    expect(readNumbers('555-0142\n724-555-0143 to 0149\n+44 20 7946 0958\n91724555014299\n124-555-0142').unread).toEqual(['555-0142', 'to 0149', '+44 20 7946 0958', '91724555014299', '124-555-0142'])
  })
  it('reads the words of an email around them', () => {
    expect(readNumbers('Hi Sam, our main line is 724-555-0142 (since 98) and the fax is 412 555 0143. Thanks!')).toEqual({ numbers: ['+17245550142', '+14125550143'], twice: 0, unread: [] })
  })
  it('reads 200 and nothing', () => {
    const many = Array.from({ length: 200 }, (_, i) => `(724) 555-${String(1000 + i)}`)
    expect(readNumbers(many.join('\n')).numbers).toHaveLength(200)
    expect(readNumbers('  \n')).toEqual({ numbers: [], twice: 0, unread: [] })
    expect(numbersWords(['+17245550142'])).toBe('(724) 555-0142')
    expect(numbersWords(['+17245550142', '+17245550143'])).toBe('2 numbers')
  })
})

describe('days', () => {
  it('says a day in one zone, and names it', () => {
    expect(dayWords(DAY, NY, NOW)).toBe('Tuesday, January 12, at 10:00 AM')
    expect(dayAndZone(DAY, NY, NOW)).toBe('Tuesday, January 12, at 10:00 AM (Eastern Time)')
    expect(dayAndZone(DAY, 'America/Chicago', NOW)).toBe('Tuesday, January 12, at 9:00 AM (Central Time)')
    expect(zoneWords(DAY, 'America/Phoenix')).toMatch(/Mountain/)
  })
  it('names the year only when it is far away, and keeps a date without a time on its day', () => {
    expect(dateWords('2027-01-12', NOW)).toBe('January 12')
    expect(dateWords('2025-01-12', NOW)).toBe('January 12, 2025')
    expect(dateWords('2026-12-26T15:00:00Z', NOW)).toBe('December 26')
  })
  it('never says a wish as if it were confirmed', () => {
    expect(dayText({ day: null, wished: DAY, state: 'waiting', count: 2 }, NY)).toBe('Asked for Tuesday, January 12, at 10:00 AM (Eastern Time). Not confirmed yet.')
    expect(dayText({ day: DAY, wished: DAY, state: 'confirmed', count: 2 }, NY)).toBe('Tuesday, January 12, at 10:00 AM (Eastern Time)')
    expect(dayText({ day: null, wished: null, state: 'draft', count: 2 }, NY)).toBeNull()
    expect(dayText({ day: null, wished: DAY, state: 'done', count: 2 }, NY)).toBeNull()
    expect(dayText({ day: DAY, wished: DAY, state: 'canceled', count: 2 }, NY)).toBeNull()
  })
  it('nor a part’s day as if it were everybody’s, nor one that won’t come', () => {
    for (const state of ['draft', 'waiting', 'attention'] as const) expect(dayText({ day: DAY, wished: DAY, state, count: 2 }, NY)).toBe('Only a part so far: Tuesday, January 12, at 10:00 AM (Eastern Time)')
    expect(dayText({ day: DAY, wished: DAY, state: 'attention', count: 1 }, NY)).toBe('Tuesday, January 12, at 10:00 AM (Eastern Time)')          // one number has no parts
    expect(dayText({ day: DAY, wished: DAY, state: 'moving', count: 2 }, NY)).toBe('Tuesday, January 12, at 10:00 AM (Eastern Time)')
    expect(dayText({ day: DAY, wished: DAY, state: 'canceling', count: 2 }, NY)).toBe('It was to be Tuesday, January 12, at 10:00 AM (Eastern Time).')
  })
  it('the same day is asked for again only where that does something', () => {
    const now = Date.parse('2026-12-28T12:00:00Z')
    const confirmed = (day: string | null, over = {}) => transfer('confirmed', { orders: [order('confirmed', { confirmed: day })], ...over })          // 2027-01-05 was asked for
    expect(dayAgain(confirmed('2027-01-05T15:00:00.000Z'), now)).toBe(false)
    expect(dayAgain(confirmed('2027-01-11T15:00:00+00:00'), now)).toBe(true)
    expect(dayAgain(confirmed('2026-12-31T11:00:00+00:00'), now)).toBe(false)                                         // 71 hours: too late for that one
    expect(dayAgain(confirmed('2027-01-11T15:00:00+00:00', { day: { wished: null } }), now)).toBe(false)
    expect(dayAgain(transfer('waiting'), now)).toBe(false)
    const untold = 'Saved here, but not at Telnyx yet: Telnyx is not answering right now. Choose the day again to ask for it.'
    expect(dayAgain(transfer('waiting', { error: untold }), now)).toBe(true)
    const agreed = confirmed('2027-01-05T15:00:00.000Z', { error: untold, day: { confirmed: '2027-01-05T15:00:00+00:00' } })
    expect([dayAgain(agreed, now), errorOf(agreed)]).toEqual([false, ''])                                              // they confirmed that very day: Telnyx has it
    expect(errorOf(transfer('waiting', { error: untold }))).toBe(untold)
    expect(errorOf({ ...agreed, error: 'Another one.' })).toBe('Another one.')
    expect(dayAgain(transfer('waiting', { error: 'Telnyx may not have canceled all of it.' }), now)).toBe(false)
    expect(dayAgain(transfer('draft', { error: untold }), now)).toBe(false)                                           // that one is told everything again
    expect([canTellAgain(transfer('draft', { error: untold })), canTellAgain(transfer('waiting', { error: untold })), canTellAgain(transfer('draft'))]).toEqual([true, false, false])
  })
})

describe('where it stands, in one sentence', () => {
  const say = (state: TransferState, over = {}) => headline(transfer(state, over), NY, NOW)
  it('for each state', () => {
    expect(say('draft')).toBe('Not sent yet. Nothing moves until it is sent.')
    expect(say('waiting')).toBe('Waiting for the old provider.')
    expect(say('confirmed', { day: { confirmed: DAY } })).toBe('The numbers move on Tuesday, January 12, at 10:00 AM (Eastern Time).')
    expect(say('confirmed')).toBe('The old provider agreed. The day isn’t here yet.')
    expect(say('moving')).toBe('The numbers are moving now.')
    expect(say('done', { day: { confirmed: DAY } })).toBe('The numbers moved on Tuesday, January 12.')
    expect(say('done')).toBe('The numbers have moved.')
    expect(say('canceling')).toMatch(/^Being canceled/)
    expect(say('canceled')).toBe('Canceled. The numbers stay with the old provider.')
    expect(headline(SAMPLES.attention, NY, NOW)).toBe('Something was refused. Correct it below.')
    expect(say('attention')).toBe('Telnyx can’t go on with this yet.')
  })
  it('of one number as of one', () => {
    const numbers = [{ number: '+17245550142', state: 'draft' as const, order_id: null }]
    expect(say('confirmed', { numbers, day: { confirmed: DAY } })).toBe('The number moves on Tuesday, January 12, at 10:00 AM (Eastern Time).')
    expect(say('confirmed', { numbers, day: { confirmed: '2026-12-24T15:00:00Z' } })).toMatch(/^The number was due to move on .* that it moved\.$/)
    expect([say('moving', { numbers }), say('done', { numbers }), say('done', { numbers, day: { confirmed: DAY } }), say('canceled', { numbers })]).toEqual(['The number is moving now.', 'The number has moved.', 'The number moved on Tuesday, January 12.',
      'Canceled. The number stays with the old provider.'])
  })
  it('a day that has passed is no promise any more', () => {
    expect(say('confirmed', { day: { confirmed: '2026-12-24T15:00:00Z' } })).toBe('The numbers were due to move on Thursday, December 24, at 10:00 AM (Eastern Time). Telnyx doesn’t say yet that they moved.')
  })
  it('parts with days of their own: the first, and that the others follow', () => {
    const orders = [order('confirmed', { id: 'a', confirmed: DAY }), order('confirmed', { id: 'b', confirmed: '2027-01-14T15:00:00Z' })]
    expect(say('confirmed', { day: { confirmed: DAY }, orders })).toMatch(/^The first numbers move on Tuesday, January 12, at 10:00 AM \(Eastern Time\)\. The others follow/)
    expect(say('done', { day: { confirmed: DAY }, orders })).toBe('The numbers have moved.')
  })
  it('a state nobody knows is said as it came', () => {
    expect(say('on-hold' as TransferState)).toBe('Telnyx’s word for where it stands: “on-hold”.')
    expect(stateOf('on-hold' as TransferState)).toEqual({ tone: 'warning', label: 'on-hold' })
  })
  it('uses none of the trade’s words, for staff and customers', () => {
    for (const s of Object.keys(STATE) as TransferState[]) expect([STATE[s].label, customerWords(s), say(s), say(s, { day: { confirmed: DAY } })].join(' ')).not.toMatch(TRADE)
    expect(customerWords('draft')).toBe('Being prepared')
    expect(customerWords('attention')).toBe('Photon is working on it')
    expect(customerWords('moving')).toBe('Moving now')
  })
})

describe('where things are corrected', () => {
  it('has a place for every field and paper the contract names', () => {
    for (const fix of ['holder.name', 'holder.signer', 'holder.billing_number', 'holder.account_number', 'holder.pin', 'holder.address', 'holder.address.zip', 'scope', 'scope.new_billing_number', 'day', 'papers.bill', 'papers.letter']) {
      expect(placeOf(fix), fix).not.toBeNull()
      expect(placeOf(fix)!.words).not.toMatch(TRADE)
    }
    expect(placeOf(null, 'bill')).toEqual({ id: 'pv-tr-papers-bill', words: 'the bill' })
    expect(placeOf('orders')).toBeNull()
    expect(placeOf(null)).toBeNull()
  })
  it('the common refusals in plain words: short, and without the trade’s', () => {
    for (const code of ['ENTITY_NAME_MISMATCH', 'LOCATION_MISMATCH', 'ACCOUNT_NUMBER_MISMATCH', 'PASSCODE_PIN_INVALID', 'AUTH_PERSON_MISMATCH', 'INVALID_OR_MISSING_INVOICE', 'INVALID_OR_MISSING_LOA', 'BTN_ATN_MISMATCH', 'PHONE_NUMBER_MISMATCH',
      'ALL_DATA_MISMATCH', 'POSTAL_CODE_MISMATCH', 'UNAUTHORIZED_PERSON_SIGNATURE', 'INVALID_SIGNATURE_ON_THE_LOA', 'INCORRECT_LOA_TEMPLATE', 'DOCUMENT_BLOCKED', 'MAIN_BTN_PORTING', 'STRANDED_SERVICES_NEED_NEW_BTN',
      'NUMBER_HAS_ASSOCIATED_SERVICES', 'TNS_ON_MULTIPLE_ACCOUNTS', 'TN_DISCONNECTED', 'TN_BUILD_CONFLICT', 'PHONE_NUMBER_NOT_PORTABLE', 'RATE_CENTER_NOT_PORTABLE', 'FOC_REJECTED', 'FOC_EXPIRED', 'LSR_PENDING', 'OSP_IRRESPONSIVE']) {
      expect(plainly(code), code).toMatch(/^[A-Z].{20,130}\.$/)
      expect(plainly(code), code).not.toMatch(TRADE)
      expect(plainly(code), code).not.toMatch(/carrier|invoice|entity|mismatch/i)
    }
    expect(plainly('SOMETHING_NEW')).toBeNull()
  })
  it('compares with the old provider’s record: capitals are no difference, a street is', () => {
    const t = SAMPLES.attention
    const f = fieldsOf(t)
    const account = { stored: t.holder.account_number }
    expect(differences(t.record.holder!, (k) => f[k], account)).toEqual([{ key: 'holder.address.street', theirs: '1 EXAMPLE STREET' }])
    const other = { ...t.record.holder!, billing_number: '+17245550199', account_number: { set: true, ends_in: '9876' } }
    expect(differences(other, (k) => f[k], account).map((d) => [d.key, d.theirs])).toEqual([['holder.billing_number', '+17245550199'], ['holder.address.street', '1 EXAMPLE STREET'], ['holder.account_number', 'ends in 9876']])
    expect(differences(other, (k) => f[k], { typed: '00009876 ', stored: { set: false } }).some((d) => d.key === 'holder.account_number')).toBe(false)
    expect(differences({ account_number: { set: true } }, (k) => f[k], { stored: { set: false } })).toEqual([{ key: 'holder.account_number', theirs: 'another one' }])
    expect(differences({ account_number: { set: true } }, (k) => f[k], account)).toEqual([])           // too short to say its end: nothing to compare
  })
  it('says a stored secret only by its end', () => {
    expect([storedWords({ set: true, ends_in: '1234' }), storedWords({ set: true, ends_in: '' }), storedWords({ set: false }), storedWords(null)]).toEqual(['set, ends in 1234', 'set', '', ''])
  })
})

describe('papers', () => {
  const file = (name: string, type: string, size = 1000) => ({ name, type, size })
  it('takes a PDF, JPEG or PNG of up to 5 MB, and says before it is sent why another can’t go', () => {
    for (const f of [file('a.pdf', 'application/pdf'), file('SCAN.PDF', ''), file('a.jpeg', ''), file('photo', 'image/png'), file('a.pdf', '', 5 * 1024 * 1024)]) expect(fileProblem(f)).toBeNull()
    expect(fileProblem(file('letter.heic', 'image/heic'))).toBe('“letter.heic” isn’t a PDF, JPEG or PNG. Save it as one of these, then choose it again.')
    expect(fileProblem(file('letter.docx', ''))).toMatch(/isn’t a PDF/)
    expect(fileProblem(file('a.pdf', '', 0))).toBe('“a.pdf” is empty. Choose another file.')
    expect(fileProblem(file('a.pdf', '', 5 * 1024 * 1024 + 60_000))).toMatch(/^“a\.pdf” has 5\.1 MB, and 5 MB is the most\./)
  })
  it('sizes and names', () => {
    expect([sizeWords(10), sizeWords(48211), sizeWords(3 * 1024 * 1024)]).toEqual(['1 KB', '47 KB', '3.0 MB'])
    expect(shortName('letter.pdf')).toBe('letter.pdf')
    expect(shortName(`${'x'.repeat(200)}.pdf`)).toBe(`${'x'.repeat(96)}.pdf`)
    expect(shortName('y'.repeat(200))).toBe('y'.repeat(100))
  })
})

describe('failures', () => {
  it('a secret somebody typed isn’t read back to them', () => {
    expect(withoutSecrets('The account number 99887766 with PIN 4321 is wrong.', ['99887766', ' 4321 ', undefined, ''])).toBe('The account number … with PIN … is wrong.')
    expect(withoutSecrets('1 of 12 numbers', ['1'])).toBe('1 of 12 numbers')          // too short to be one: it would only garble the sentence
  })
  it('knows a lost answer from a refusal', () => {
    expect([0, 502].map((s) => unsure(new ApiError(s, 'x')))).toEqual([true, true])
    expect([409, 404].map((s) => unsure(new ApiError(s, 'x')))).toEqual([false, false])
    expect(unsure(new Error('x'))).toBe(false)
    expect([isGone(new ApiError(404, 'x')), isGone(new Error('x'))]).toEqual([true, false])
    expect([hasWords(new ApiError(502, 'x', { code: 'carrier_unreachable' })), hasWords(new ApiError(502, 'x'))]).toEqual([true, false])
    expect([words(new Error('boom')), words('text')]).toEqual(['boom', 'text'])
  })
  it('reads the numbers a refusal names', () => {
    expect(numbersOf(new ApiError(409, 'x', SAMPLES.refusals.not_portable))).toEqual([{ number: '+17245550199', reason: 'Telnyx: No coverage' }])
    expect([numbersOf(new ApiError(409, 'x')), numbersOf(new Error('x'))]).toEqual([[], []])
  })
})
