import { describe, expect, it } from 'vitest'
import { counted, decode, readFiles, templateCsv, TOO_BIG, type FileReview } from './moveover'

const bytes = (...b: number[]) => new Uint8Array(b)

describe('a file as text, whatever Excel saved it as', () => {
  it('reads UTF-8, with and without the mark at the front', () => {
    expect(decode(new TextEncoder().encode('Zoë,101'))).toBe('Zoë,101')
    expect(decode(bytes(0xef, 0xbb, 0xbf, 0x41))).toBe('A')
  })
  it('reads the Windows character set of a plain CSV, and Excel’s “Unicode text”', () => {
    expect(decode(bytes(0x5a, 0x6f, 0xeb))).toBe('Zoë')
    expect(decode(bytes(0xff, 0xfe, 0x5a, 0, 0xeb, 0))).toBe('Zë')
    expect(decode(bytes(0xfe, 0xff, 0, 0x5a))).toBe('Z')
  })
  it('leaves a workbook recognizable for the API, which says what to do', () => {
    expect(decode(bytes(0x50, 0x4b, 3, 4, 0xff)).startsWith('PK\x03\x04')).toBe(true)
  })
  it('does not read a file no list of a phone system can be', async () => {
    await expect(readFiles([{ name: 'movie.mp4', size: TOO_BIG + 1 } as File])).rejects.toThrow('movie.mp4 is too big')
    expect(await readFiles([new File(['name\n'], 'people.csv')])).toEqual([{ name: 'people.csv', text: 'name\n' }])
  })
})

it('makes the template’s files as Excel opens them', () => {
  const t = { key: 'menus', title: 'Menus', about: '', columns: [{ title: 'menu', help: '', needed: true }, { title: 'goes to', help: '', needed: true }], example: [['Main', 'Say "hello", then wait.']] }
  expect(templateCsv(t)).toBe('\ufeffmenu,goes to\r\nMain,"Say ""hello"", then wait."\r\n')
})

it('counts in words, and says nothing of what is none', () => {
  const r = { counts: { people: { new: 2, there: 1 }, sites: { new: 1 }, phones: { listed: 4 }, hours: { out: 2 } } } as unknown as FileReview
  expect([counted(r, 'new'), counted(r, 'there'), counted(r, 'kept'), counted(r, 'out')]).toEqual(['1 site, 2 people', '1 person', '', '2 sets of hours'])
})
