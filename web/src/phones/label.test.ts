import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { formatMac, isGrandstream, normalizeMac, normalizeSerial, parsePasted, parseText, readLabel, warnings } from './label'

/** Real pairs: this box label (photo, 2026-12-17) and devices in Hickory's GDMS account (read 2026-12-17). None of the serials ends with its MAC's tail. */
const REAL = [
  { mac: 'EC74D76CE70E', serial: '34C04Y06FC', where: 'the GRP2602G box label' },
  { mac: 'EC74D76CE584', serial: '34C04YF9B4', where: 'Hickory GRP2602' },
  { mac: 'EC74D76CE5A0', serial: '34C04Y7D16', where: 'Hickory GRP2602' },
  { mac: 'EC74D74005BC', serial: '34702F8407', where: 'Hickory HT801V2' },
  { mac: 'EC74D7B10B4A', serial: '357089F977', where: 'Hickory GRP2650' },
]
const EAN = '6947273704133'
/** The table api/tests/unit/test_phone_rules.py reads too: the server's checks and these must give the same answers. */
const CASES: { mac: [string, string | null][]; serial: [string, string | null][] } = JSON.parse(
  readFileSync(resolve(process.cwd(), '../api/tests/fixtures/phone_label_rules.json'), 'utf8'))
const permutations = <T,>(a: T[]): T[][] => (a.length <= 1 ? [a] : a.flatMap((x, i) => permutations([...a.slice(0, i), ...a.slice(i + 1)]).map((r) => [x, ...r])))

describe('a Grandstream label', () => {
  it('normalizes MACs and serials', () => {
    expect(normalizeMac('00:0b:82:ed:16:cf')).toBe('000B82ED16CF')
    expect(normalizeMac('000b.82ed.16cf')).toBe('000B82ED16CF')
    expect(normalizeMac('000B82ED16C')).toBeNull()
    expect(normalizeSerial('20ey-zk0j a0ed16cf')).toBe('20EYZK0JA0ED16CF')
    expect(normalizeSerial('short')).toBeNull()
    expect(formatMac('000B82ED16CF')).toBe('00:0B:82:ED:16:CF')
  })

  it("gives the same answers as the server's checks (one shared table)", () => {
    expect(CASES.mac.length).toBeGreaterThan(10)
    for (const [raw, want] of CASES.mac) expect([raw, normalizeMac(raw)]).toEqual([raw, want])
    for (const [raw, want] of CASES.serial) expect([raw, normalizeSerial(raw)]).toEqual([raw, want])
  })

  it("knows Grandstream's IEEE prefixes", () => {
    for (const p of ['000B82', '144CFF', 'C074AD', 'EC74D7']) expect(isGrandstream(p + '123456')).toBe(true)
    expect(isGrandstream('001565123456')).toBe(false)
  })

  it('reads bare barcodes: a Grandstream MAC, a serial, a model', () => {
    expect(parseText('000B82ED16CF')).toEqual([{ kind: 'mac', value: '000B82ED16CF', labelled: false }])
    expect(parseText('20EYZK0JA0ED16CF')).toEqual([{ kind: 'serial', value: '20EYZK0JA0ED16CF', labelled: false }])
    expect(parseText('GRP2602G')).toEqual([{ kind: 'model', value: 'GRP2602G', labelled: false }])
    expect(parseText('00:15:65:A1:B2:C3')).toEqual([{ kind: 'mac', value: '001565A1B2C3', labelled: false }])   // separators say MAC
    expect(parseText('001565A1B2C3')).toEqual([{ kind: 'mac', value: '001565A1B2C3', labelled: false }])      // 12 hex digits: a MAC
    expect(parseText('12345678')).toEqual([])          // digits only: neither
    expect(parseText(EAN)).toEqual([])                 // the box's EAN-13 retail barcode
    expect(parseText('036000291452')).toEqual([])      // a UPC-A: twelve decimal digits are not a MAC
    expect(parseText('MAC: 123456789012')).toEqual([{ kind: 'mac', value: '123456789012', labelled: true }])
    expect(parseText('S/N: 12345678901')).toEqual([])  // a serial has letters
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

  it('reads a real label in every order, with repeats and with prefixes: the MAC and the serial, no warnings', () => {
    for (const { mac, serial } of REAL) {
      const bare = [mac, serial, EAN]
      for (const order of permutations(bare)) {
        expect(readLabel(order)).toEqual({ mac, serial, model: undefined, warnings: [] })
        expect(readLabel([...order, ...order, serial, mac, EAN])).toEqual({ mac, serial, model: undefined, warnings: [] })
      }
      for (const order of permutations([`MAC:${mac}`, `S/N:${serial}`, EAN])) expect(readLabel(order)).toMatchObject({ mac, serial, warnings: [] })
      expect(readLabel([`S/N ${serial}`, `MAC ${mac.match(/.{2}/g)!.join(':')}`])).toMatchObject({ mac, serial, warnings: [] })
      expect(readLabel([`MAC:${mac};SN:${serial};MODEL:GRP2602G`])).toEqual({ mac, serial, model: 'GRP2602G', warnings: [] })
      // Only the two Code 128 barcodes in view, one at a time and together.
      expect(readLabel([mac])).toMatchObject({ mac, serial: undefined })
      expect(readLabel([serial, EAN])).toMatchObject({ mac: undefined, serial })
    }
  })

  it('never takes the EAN-13 for a serial or a MAC, and a serial need not look like the MAC', () => {
    expect(readLabel([EAN])).toEqual({ mac: undefined, serial: undefined, model: undefined, warnings: [] })
    expect(readLabel([EAN, '036000291452', '12345678901234'])).toMatchObject({ mac: undefined, serial: undefined })
    expect(readLabel(['EC74D76CE70E', '34C04Y06FC']).warnings).toEqual([])
  })

  it('reads one text that holds the MAC and the serial separated by a space, in either order', () => {
    for (const { mac, serial } of REAL) {
      for (const text of [`${mac} ${serial}`, `${serial} ${mac}`, `${mac}  ${serial}`, `${formatMac(mac)} ${serial}`]) {
        expect(parseText(text).map((f) => [f.kind, f.value]).sort()).toEqual([['mac', mac], ['serial', serial]])
        expect(readLabel([text])).toEqual({ mac, serial, model: undefined, warnings: [] })
      }
    }
    expect(readLabel([`EC74D76CE70E ${EAN}`])).toMatchObject({ mac: 'EC74D76CE70E', serial: undefined })
    expect(parseText('EC 74 D7 6C E7 0E')).toEqual([{ kind: 'mac', value: 'EC74D76CE70E', labelled: false }])   // a spaced MAC is still one MAC
    expect(parseText('34C04 Y06FC')).toEqual([])                                                            // a camera read never glues pieces into a serial
    expect(parseText('S/N 34C04 Y06FC')).toEqual([{ kind: 'serial', value: '34C04Y06FC', labelled: true }])  // after "S/N" the person's spaces are kept out
  })

  it('does not cut or drop a bare serial that starts with a label word', () => {
    for (const sn of ['SN1A2B3C4D5E', 'SERIAL12345', 'SER1A2B3C4D', 'PN1A2B3C4D5E', 'MODEL12345']) {
      expect(parseText(sn)).toEqual([{ kind: 'serial', value: sn, labelled: false }])
    }
    expect(parseText('SN 1A2B3C4D5E')).toEqual([{ kind: 'serial', value: '1A2B3C4D5E', labelled: true }])
    expect(parseText('S/N:1A2B3C4D5E')).toEqual([{ kind: 'serial', value: '1A2B3C4D5E', labelled: true }])
    expect(parseText('SN=1A2B3C4D5E')).toEqual([{ kind: 'serial', value: '1A2B3C4D5E', labelled: true }])
    expect(parseText('Serial No. 1A2B3C4D5E')).toEqual([{ kind: 'serial', value: '1A2B3C4D5E', labelled: true }])
    expect(parseText('P/N: GRP2602G')).toEqual([{ kind: 'model', value: 'GRP2602G', labelled: true }])
    expect(parseText('PN GRP2602G')).toEqual([{ kind: 'model', value: 'GRP2602G', labelled: true }])
  })

  it('gives no preference to a serial by how it ends: the labelled one, else the first one read, whatever the MAC', () => {
    const mac = 'EC74D76CE70E'
    const tail = `XYZ1${mac.slice(-6)}`      // 10 characters ending with the MAC's last six
    expect(tail.endsWith(mac.slice(-6))).toBe(true)
    expect(readLabel(['34C04Y06FC', tail, mac]).serial).toBe('34C04Y06FC')
    expect(readLabel([tail, '34C04Y06FC', mac]).serial).toBe(tail)
    expect(readLabel([tail, 'S/N 34C04Y06FC', mac]).serial).toBe('34C04Y06FC')
    expect(readLabel([mac, '34C04Y06FC', tail]).warnings).toEqual([])
  })

  it('picks the labelled serial, else the one read first', () => {
    const l = readLabel(['6947273701234', '34C04Y06FC', 'GRP2602G', 'EC74D76CE70E', '34C04Y06FC', 'ABCD1234EFGH'])
    expect(l).toEqual({ mac: 'EC74D76CE70E', serial: '34C04Y06FC', model: 'GRP2602G', warnings: [] })
    expect(readLabel(['EC74D76CE70E', 'X1Y2Z3W4', 'SN: A1B2C3D4E5']).serial).toBe('A1B2C3D4E5')
    expect(readLabel(['SN: A1B2C3D4E5', '34C04Y06FC', 'EC74D76CE70E']).serial).toBe('A1B2C3D4E5')
    // A Grandstream MAC wins over another 12-hex barcode; a labelled one over an unlabelled one.
    expect(readLabel(['001565A1B2C3', 'EC74D76CE70E']).mac).toBe('EC74D76CE70E')
    expect(readLabel(['MAC: 001565A1B2C3', 'ABCDEF012345']).mac).toBe('001565A1B2C3')
    expect(readLabel(['ABCDEF012345']).mac).toBe('ABCDEF012345')
    expect(readLabel([])).toEqual({ mac: undefined, serial: undefined, model: undefined, warnings: [] })
  })

  it('warns, never refuses, when the MAC is not Grandstream’s', () => {
    expect(warnings('001565A1B2C3')).toEqual(['This MAC is not one of Grandstream’s. Check it against the label.'])
    expect(readLabel(['001565A1B2C3', '34C04Y06FC']).warnings).toHaveLength(1)
    expect(warnings('EC74D76CE70E')).toEqual([])
    expect(warnings(undefined)).toEqual([])
  })

  it('keeps a typed or pasted MAC of digits only (another vendor or a test unit), with the warning; a camera read of the same digits is a UPC-A', () => {
    const rows = parsePasted('001565123456 34C04Y06FC')
    expect(rows).toEqual([{ mac: '001565123456', serial: '34C04Y06FC', model: undefined, warnings: ['This MAC is not one of Grandstream’s. Check it against the label.'] }])
    expect(parsePasted('34C04Y06FC 036000291452')[0].mac).toBe('036000291452')
    expect(parsePasted(`${EAN} 34C04Y06FC`)).toEqual([{ mac: undefined, serial: '34C04Y06FC', model: undefined, warnings: [] }])
    expect(readLabel(['001565123456', '34C04Y06FC']).mac).toBeUndefined()      // the camera: a UPC-A
  })

  it('reads typed or pasted phones, one per line, in either order', () => {
    const rows = parsePasted('EC74D76CE70E 34C04Y06FC\n\n34C04YF9B4,EC:74:D7:6C:E5:84\nhello\nEC74D76CE5A0')
    expect(rows.map((r) => [r.mac, r.serial, r.warnings])).toEqual([['EC74D76CE70E', '34C04Y06FC', []], ['EC74D76CE584', '34C04YF9B4', []], ['EC74D76CE5A0', undefined, []]])
    for (const { mac, serial } of REAL) {
      for (const line of [`${mac} ${serial}`, `${serial} ${mac}`, `${serial}\t${mac}`, `${mac};${serial}`, `${serial}, ${mac}`, `${formatMac(mac)} ${serial}`]) {
        expect(parsePasted(line)).toEqual([{ mac, serial, model: undefined, warnings: [] }])
      }
    }
    const old = parsePasted('00:0B:82:ED:16:CF 20EYZK0JA0ED16CF\n20EYZK0JA0A1B2C3,000B82A1B2C3')
    expect(old.map((r) => [r.mac, r.serial])).toEqual([['000B82ED16CF', '20EYZK0JA0ED16CF'], ['000B82A1B2C3', '20EYZK0JA0A1B2C3']])
  })
})
