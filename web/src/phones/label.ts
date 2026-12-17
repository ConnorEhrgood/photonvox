/**
 * Reading a Grandstream box or phone label: from whatever barcodes the camera decoded (each one's text), the MAC, the serial number and, if
 * present, the model. ARCHITECTURE §13. The rules live here and only here (api/app/phones/rules.py holds the server's copy of the MAC and
 * serial checks).
 *
 * The real GRP2602G box label (Connor's photo, 2026-12-17), top to bottom:
 * - "GRANDSTREAM" and the model "GRP2602G": printed text only, no barcode (the model comes from GDMS once the phone is added).
 * - "S/N 34C04Y06FC" with a Code 128 barcode above it, and "MAC EC74D76CE70E" with a Code 128 barcode above it. The barcodes are assumed to
 *   carry the bare values (no "S/N:" or "MAC:"); prefixed forms are read too.
 * - "P/N 962-00146-12A": printed text only.
 * - A large EAN-13 barcode, 6947273704133: the product's retail barcode. It is all digits, so it is never a serial, and at 13 digits it is not a MAC.
 *
 * Known:
 * - Grandstream's MAC prefixes in the IEEE registry (MA-L): 00:0B:82, 14:4C:FF, C0:74:AD, EC:74:D7. A MAC with another prefix is still taken
 *   when its barcode says "MAC", with a warning.
 * - Real serials are letters and digits, 10 characters (the seven devices in Hickory's GDMS account and this label: 34C04Y06FC, 34C04YF9B4,
 *   34702F8407, ...). They do NOT end with the MAC's last six digits: that was an assumption from GDMS's reference examples (16-character
 *   serials) and is wrong for real phones, so nothing here compares a serial with a MAC. A serial is 8-24 letters and digits with at least one of
 *   each; pure-digit strings (EAN-13, UPC-A, a 12-digit decimal) are never serials, and an unlabelled 12-digit decimal is never a MAC.
 * - Several serial-like strings: the one labelled "S/N" wins, else the first one read.
 */

export const GRANDSTREAM_OUIS = ['000B82', '144CFF', 'C074AD', 'EC74D7']
const MODEL = /\b((?:GRP|GXP|GXV|DP|HT|WP|GAC|GSC|GHP)\d{3,4}[A-Z]{0,2})\b/

export type Finding = { kind: 'mac' | 'serial' | 'model'; value: string; labelled: boolean }

export interface Label {
  mac?: string            // 12 upper-case hex digits
  serial?: string         // upper case, letters and digits
  model?: string
  warnings: string[]
}

export function normalizeMac(raw: string): string | null {
  const m = raw.replace(/[\s:.-]/g, '').toUpperCase()
  return /^[0-9A-F]{12}$/.test(m) ? m : null
}

export function normalizeSerial(raw: string): string | null {
  const s = raw.replace(/[\s-]/g, '').toUpperCase()
  return /^[0-9A-Z]{8,24}$/.test(s) ? s : null
}

export const isGrandstream = (mac: string) => GRANDSTREAM_OUIS.includes(mac.slice(0, 6))
export const formatMac = (mac: string) => mac.match(/.{2}/g)!.join(':')

const MAC_LABEL = /^(?:MAC(?:\s*ADDR(?:ESS)?)?|ETH(?:ERNET)?\s*MAC)\s*[:#=]?\s*/i
const SN_LABEL = /^(?:S\/?N|SER(?:IAL)?(?:\s*(?:NO|NUMBER))?\.?)\s*[:#=]?\s*/i
const MODEL_LABEL = /^(?:MODEL|P\/?N|PN)\s*[:#=]?\s*/i

/** One field: a barcode's whole text, or one part of a text that holds several (a QR code, "MAC:…;SN:…"). */
function field(part: string): Finding | null {
  const t = part.trim()
  if (!t) return null
  if (MAC_LABEL.test(t)) {
    const mac = normalizeMac(t.replace(MAC_LABEL, ''))
    return mac ? { kind: 'mac', value: mac, labelled: true } : null
  }
  if (SN_LABEL.test(t)) {
    const sn = normalizeSerial(t.replace(SN_LABEL, ''))
    return sn && /[A-Z]/.test(sn) ? { kind: 'serial', value: sn, labelled: true } : null
  }
  if (MODEL_LABEL.test(t)) {
    const m = MODEL.exec(t.replace(MODEL_LABEL, '').toUpperCase())
    return m ? { kind: 'model', value: m[1], labelled: true } : null
  }
  // Exactly 12 hex digits: a MAC (Grandstream's serials are 10 characters); another vendor's prefix is warned about later. Twelve decimal digits with
  // no separator are a UPC-A retail barcode, not a MAC (no Grandstream prefix is all digits).
  const mac = normalizeMac(t)
  if (mac) return /^\d{12}$/.test(t) ? null : { kind: 'mac', value: mac, labelled: false }
  const model = MODEL.exec(t.toUpperCase())
  if (model && model[1].length === t.replace(/\s/g, '').length) return { kind: 'model', value: model[1], labelled: false }
  const sn = normalizeSerial(t)
  if (sn && /[A-Z]/.test(sn) && /[0-9]/.test(sn)) return { kind: 'serial', value: sn, labelled: false }
  return null
}

/** Every field a barcode's text holds. Several fields may be separated by new lines, semicolons, commas, "|" or tabs. */
export function parseText(text: string): Finding[] {
  return text.split(/[\n\r;,|\t]+/).map(field).filter((f): f is Finding => f !== null)
}

/** The label, from every barcode text read so far (in any order, repeats allowed). */
export function readLabel(texts: string[]): Label {
  const found = texts.flatMap(parseText)
  const macs = found.filter((f) => f.kind === 'mac')
  const mac = (macs.find((f) => f.labelled && isGrandstream(f.value)) ?? macs.find((f) => isGrandstream(f.value)) ?? macs.find((f) => f.labelled) ?? macs[0])?.value
  const serials = found.filter((f) => f.kind === 'serial' && f.value !== mac)
  const serial = (serials.find((f) => f.labelled) ?? serials[0])?.value
  const model = found.find((f) => f.kind === 'model')?.value
  return { mac, serial, model, warnings: warnings(mac) }
}

export function warnings(mac?: string): string[] {
  const out: string[] = []
  if (mac && !isGrandstream(mac)) out.push('This MAC is not one of Grandstream’s. Check it against the label.')
  return out
}

/**
 * Typed or pasted entry: one phone per line, MAC and serial in either order, separated by spaces, commas, tabs or semicolons (a spreadsheet's
 * two columns pasted). Lines that hold neither are skipped; a line with only one of the two comes back without the other.
 */
export function parsePasted(text: string): Label[] {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
    const parts = line.split(/[\s,;|\t]+/).filter(Boolean)
    return readLabel(parts)
  }).filter((l) => l.mac || l.serial)
}
