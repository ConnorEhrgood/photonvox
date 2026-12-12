/**
 * Reading a Grandstream box or phone label: from whatever barcodes the camera decoded (each one's text), the MAC, the serial number and, if
 * present, the model. ARCHITECTURE §13. The rules live here and only here (api/app/phones/rules.py holds the server's copy of the MAC and
 * serial checks), so a photo of a real GRP2602G label can tighten them in one place.
 *
 * Known (2026-12-12):
 * - Grandstream's MAC prefixes in the IEEE registry (MA-L): 00:0B:82, 14:4C:FF, C0:74:AD, EC:74:D7. A MAC with another prefix is still taken
 *   when its barcode says "MAC", with a warning.
 * - The GDMS reference's examples show 16-character serials ending with the MAC's last six hex digits (MAC 00:0B:82:ED:16:CF, serial
 *   20EYZK0JA0ED16CF). Used to pick the serial among several candidates, and as a warning when they disagree; never as a refusal.
 * Not known until Connor sends a photo of a GRP2602G box: which symbologies the labels use (Code 128 is assumed for MAC and serial; a QR code
 * holding several fields is read too), and whether the barcodes carry prefixes such as "MAC:" or "S/N:". Each barcode may be bare or prefixed.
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
export const serialMatchesMac = (serial: string, mac: string) => serial.endsWith(mac.slice(-6))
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
    return sn ? { kind: 'serial', value: sn, labelled: true } : null
  }
  if (MODEL_LABEL.test(t)) {
    const m = MODEL.exec(t.replace(MODEL_LABEL, '').toUpperCase())
    return m ? { kind: 'model', value: m[1], labelled: true } : null
  }
  // Exactly 12 hex digits: a MAC (Grandstream's serials are longer); another vendor's prefix is warned about later.
  const mac = normalizeMac(t)
  if (mac) return { kind: 'mac', value: mac, labelled: false }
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
  const matching = mac ? serials.find((f) => serialMatchesMac(f.value, mac)) : undefined
  const serial = (matching ?? serials.find((f) => f.labelled) ?? serials[0])?.value
  const model = found.find((f) => f.kind === 'model')?.value
  return { mac, serial, model, warnings: warnings(mac, serial) }
}

export function warnings(mac?: string, serial?: string): string[] {
  const out: string[] = []
  if (mac && !isGrandstream(mac)) out.push('This MAC is not one of Grandstream’s. Check it against the label.')
  if (mac && serial && !serialMatchesMac(serial, mac)) out.push('The serial number does not end with the MAC’s last six characters, as Grandstream’s usually do. Check both.')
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
