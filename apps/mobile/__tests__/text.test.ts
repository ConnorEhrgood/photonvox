import { ago, partyText } from '../src/ui/text'

describe('ago', () => {
  const now = Date.parse('2026-12-20T12:00:00.000Z')
  test.each([
    ['2026-12-20T11:59:59.000Z', 'just now'], ['2026-12-20T12:00:30.000Z', 'just now'], ['2026-12-20T11:58:00.000Z', '2 min ago'],
    ['2026-12-20T11:15:00.000Z', '45 min ago'], ['2026-12-20T09:00:00.000Z', '3 h ago'], ['2026-12-18T12:00:00.000Z', '2 d ago'],
    ['not a time', ''],
  ])('%s -> %s', (since, text) => {
    expect(ago(since, now)).toBe(text)
  })
})

describe('partyText', () => {
  test('a name with its number, or the number alone', () => {
    expect(partyText({ number: '201', name: 'Ada Park' })).toBe('Ada Park (201)')
    expect(partyText({ number: '201' })).toBe('201')
    expect(partyText({ number: '201', name: '' })).toBe('201')
  })
})
