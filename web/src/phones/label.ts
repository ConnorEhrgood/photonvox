/**
 * Reading a Grandstream box or phone label: from whatever barcodes the camera decoded (each one's text), the MAC, the serial number and, if
 * present, the model. ARCHITECTURE §13. The scanner's rules live here (api/app/phones/rules.py checks the shape of the
 * two values again on the server).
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
 *   serials) and is wrong for real phones, so nothing here compares a serial with a MAC. A serial is 8-24 letters and digits. A pure-digit
 *   string (EAN-13, UPC-A, a 12-digit decimal) is never a serial. A serial read from a barcode with no "S/N" in front must hold a letter and a
 *   digit; one labelled "S/N" needs a letter only.
 * - A camera read of 12 decimal digits with no label is a UPC-A retail barcode, not a MAC (no Grandstream prefix is all digits). Typed or pasted
 *   12-digit input is taken as a MAC (with the non-Grandstream warning): the person meant it.
 * - A label word ("S/N", "MAC", "P/N", "Model") counts only when a colon, "=", "#" or a space follows it, so a bare serial that starts with
 *   "SN" or "PN" is still a serial.
 * - Several serial-like strings: the one labelled "S/N" wins, else the first one read. Nothing prefers a serial by how it ends.
 * - api/app/phones/rules.py holds the server's checks of the same two fields; web and API tests read one table of cases
 *   (api/tests/fixtures/phone_label_rules.json) so the two cannot drift apart.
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

// The same white space on the server (api/app/phones/rules.py): JavaScript's \s and Python's differ at the edges (BOM, U+0085, U+001C-U+001F).
const SPACE = '\\t\\n\\v\\f\\r \\u00a0'

/** 12 hex digits, upper case, with separators removed; null when it is not a MAC. */
export function normalizeMac(raw: string): string | null {
  const m = raw.replace(new RegExp(`[${SPACE}:.-]`, 'g'), '').toUpperCase()
  return /^[0-9A-F]{12}$/.test(m) ? m : null
}

/** 8-24 letters and digits, upper case, with spaces and dashes removed; null when it is not a serial. A string of digits only never is. */
export function normalizeSerial(raw: string): string | null {
  const s = raw.replace(new RegExp(`[${SPACE}-]`, 'g'), '').toUpperCase()
  return /^[0-9A-Z]{8,24}$/.test(s) && /[A-Z]/.test(s) ? s : null
}

export const isGrandstream = (mac: string) => GRANDSTREAM_OUIS.includes(mac.slice(0, 6))
export const formatMac = (mac: string) => mac.match(/.{2}/g)!.join(':')

// A label word counts only with a separator after it (a colon, "=", "#" or a space): a bare serial may start with "SN", "SER" or "PN".
const MAC_LABEL = /^(?:MAC(?:\s*ADDR(?:ESS)?)?|ETH(?:ERNET)?\s*MAC)\s*[:#=]?\s*/i
const SN_LABEL = /^(?:S\/?N|SER(?:IAL)?(?:\s*(?:NO|NUMBER))?\.?)(?:\s*[:#=]\s*|\s+)/i
const MODEL_LABEL = /^(?:MODEL|P\/?N|PN)(?:\s*[:#=]\s*|\s+)/i
const labelled = (t: string) => MAC_LABEL.test(t) || SN_LABEL.test(t) || MODEL_LABEL.test(t)

/** One field: a barcode's whole text, or one part of a text that holds several (a QR code, "MAC:…;SN:…"). `typed`: a person's entry, not a camera read. */
function field(part: string, typed: boolean): Finding | null {
  const t = part.trim()
  if (!t) return null
  if (MAC_LABEL.test(t)) {
    const mac = normalizeMac(t.replace(MAC_LABEL, ''))
    return mac ? { kind: 'mac', value: mac, labelled: true } : null
  }
  if (SN_LABEL.test(t)) {
    const sn = normalizeSerial(t.replace(SN_LABEL, ''))
    return sn ? { kind: 'serial', value: sn, labelled: true } : null
  }
  if (MODEL_LABEL.test(t)) {
    const m = MODEL.exec(t.replace(MODEL_LABEL, '').toUpperCase())
    return m ? { kind: 'model', value: m[1], labelled: true } : null
  }
  // Exactly 12 hex digits: a MAC (Grandstream's serials are 10 characters); another vendor's prefix is warned about later. From a camera, twelve
  // decimal digits with no separator are a UPC-A retail barcode, not a MAC (no Grandstream prefix is all digits); typed, they are the person's MAC.
  const mac = normalizeMac(t)
  if (mac) return !typed && /^\d{12}$/.test(t) ? null : { kind: 'mac', value: mac, labelled: false }
  const model = MODEL.exec(t.toUpperCase())
  if (model && model[1].length === t.replace(/\s/g, '').length) return { kind: 'model', value: model[1], labelled: false }
  // An unlabelled serial is one run of characters: "MAC SERIAL" with a space between them is two fields, never one long serial.
  const sn = /\s/.test(t) ? null : normalizeSerial(t)
  if (sn && /[0-9]/.test(sn)) return { kind: 'serial', value: sn, labelled: false }
  return null
}

/**
 * Every field a barcode's text holds. Several fields may be separated by new lines, semicolons, commas, "|" or tabs; a part with no label word
 * may also hold several separated by spaces ("EC74D76CE70E 34C04Y06FC"). A spaced MAC ("EC 74 D7 6C E7 0E") has no field among its pieces and is read whole.
 */
export function parseText(text: string, typed = false): Finding[] {
  return text.split(/[\n\r;,|\t]+/).flatMap((part) => {
    const t = part.trim()
    if (labelled(t) || !/\s/.test(t)) return [field(t, typed)]
    const pieces = t.split(/\s+/).map((p) => field(p, typed)).filter((f) => f !== null)
    return pieces.length ? pieces : [field(t, typed)]
  }).filter((f): f is Finding => f !== null)
}

/** The label, from every barcode text read so far (in any order, repeats allowed). */
export function readLabel(texts: string[], typed = false): Label {
  const found = texts.flatMap((t) => parseText(t, typed))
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
    return readLabel(parts, true)
  }).filter((l) => l.mac || l.serial)
}
