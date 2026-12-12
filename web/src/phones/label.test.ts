import { describe, expect, it } from 'vitest'
import { formatMac, isGrandstream, normalizeMac, normalizeSerial, parsePasted, parseText, readLabel, serialMatchesMac, warnings } from './label'

describe('a Grandstream label', () => {
  it('normalizes MACs and serials', () => {
    expect(normalizeMac('00:0b:82:ed:16:cf')).toBe('000B82ED16CF')
    expect(normalizeMac('000b.82ed.16cf')).toBe('000B82ED16CF')
    expect(normalizeMac('000B82ED16C')).toBeNull()
    expect(normalizeSerial('20ey-zk0j a0ed16cf')).toBe('20EYZK0JA0ED16CF')
    expect(normalizeSerial('short')).toBeNull()
    expect(formatMac('000B82ED16CF')).toBe('00:0B:82:ED:16:CF')
  })

  it("knows Grandstream's IEEE prefixes and that serials end with the MAC's last six", () => {
    for (const p of ['000B82', '144CFF', 'C074AD', 'EC74D7']) expect(isGrandstream(p + '123456')).toBe(true)
    expect(isGrandstream('001565123456')).toBe(false)
    expect(serialMatchesMac('20EYZK0JA0ED16CF', '000B82ED16CF')).toBe(true)
    expect(serialMatchesMac('20EYZK0JA0ED16CE', '000B82ED16CF')).toBe(false)
  })

  it('reads bare barcodes: a Grandstream MAC, a serial, a model', () => {
    expect(parseText('000B82ED16CF')).toEqual([{ kind: 'mac', value: '000B82ED16CF', labelled: false }])
    expect(parseText('20EYZK0JA0ED16CF')).toEqual([{ kind: 'serial', value: '20EYZK0JA0ED16CF', labelled: false }])
    expect(parseText('GRP2602G')).toEqual([{ kind: 'model', value: 'GRP2602G', labelled: false }])
    expect(parseText('00:15:65:A1:B2:C3')).toEqual([{ kind: 'mac', value: '001565A1B2C3', labelled: false }])   // separators say MAC
    expect(parseText('001565A1B2C3')).toEqual([{ kind: 'mac', value: '001565A1B2C3', labelled: false }])      // 12 hex digits: a MAC
    expect(parseText('12345678')).toEqual([])          // digits only: neither
    expect(parseText('  ')).toEqual([])
  })

  it('reads labelled fields and texts that hold several (a QR code)', () => {
    expect(parseText('MAC: 00:0B:82:ED:16:CF;S/N: 20EYZK0JA0ED16CF;Model: GRP2602G')).toEqual([
      { kind: 'mac', value: '000B82ED16CF', labelled: true }, { kind: 'serial', value: '20EYZK0JA0ED16CF', labelled: true },
      { kind: 'model', value: 'GRP2602G', labelled: true }])
    expect(parseText('Serial No. 20EYZK0JA0ED16CF\nMAC ADDRESS=000B82ED16CF')).toHaveLength(2)
    expect(parseText('MAC:nonsense')).toEqual([])
    expect(parseText('SN:!!')).toEqual([])
    expect(parseText('P/N: something')).toEqual([])
  })

  it('picks the MAC and the serial that belong together, in one pass over every barcode read', () => {
    const l = readLabel(['6947273701234', '20EYZK0JA0ED16CF', 'GRP2602G', '000B82ED16CF', '20EYZK0JA0ED16CF', 'ABCD1234EFGH'])
    expect(l).toEqual({ mac: '000B82ED16CF', serial: '20EYZK0JA0ED16CF', model: 'GRP2602G', warnings: [] })
    // A labelled serial wins over an unlabelled one when neither matches; the matching one wins over both.
    expect(readLabel(['000B82ED16CF', 'X1Y2Z3W4', 'SN: A1B2C3D4E5']).serial).toBe('A1B2C3D4E5')
    expect(readLabel(['SN: A1B2C3D4E5', '20EYZK0JA0ED16CF', '000B82ED16CF']).serial).toBe('20EYZK0JA0ED16CF')
    // A Grandstream MAC wins over another 12-hex barcode; a labelled one over an unlabelled one.
    expect(readLabel(['001565A1B2C3', '000B82ED16CF']).mac).toBe('000B82ED16CF')
    expect(readLabel(['MAC: 001565A1B2C3', 'ABCDEF012345']).mac).toBe('001565A1B2C3')
    expect(readLabel(['ABCDEF012345']).mac).toBe('ABCDEF012345')
    expect(readLabel([])).toEqual({ mac: undefined, serial: undefined, model: undefined, warnings: [] })
    expect(readLabel(['20EYZK0JA0ED16CF']).serial).toBe('20EYZK0JA0ED16CF')
  })

  it('warns, never refuses, when the MAC is not Grandstream’s or the serial does not match it', () => {
    expect(warnings('001565A1B2C3', '20EYZK0JA0ED16CF')).toHaveLength(2)
    expect(warnings('000B82ED16CF', '20EYZK0JA0ED16CF')).toEqual([])
    expect(warnings(undefined, undefined)).toEqual([])
  })

  it('reads typed or pasted phones, one per line, in either order', () => {
    const rows = parsePasted('00:0B:82:ED:16:CF 20EYZK0JA0ED16CF\n\n20EYZK0JA0A1B2C3,000B82A1B2C3\nhello\n000B82123456')
    expect(rows.map((r) => [r.mac, r.serial])).toEqual([['000B82ED16CF', '20EYZK0JA0ED16CF'], ['000B82A1B2C3', '20EYZK0JA0A1B2C3'], ['000B82123456', undefined]])
  })
})
