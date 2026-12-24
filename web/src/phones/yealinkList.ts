// Reading a list of Yealink phones that somebody pasted: a spreadsheet's rows, or a distributor's list of an order. One phone per line; the columns may be in
// any order. What each part is, is told by its shape:
// - the MAC address: 12 letters A–F and digits, with or without colons or dashes. A line without one is not a phone (a heading, a total) and is left out;
// - the serial number: 8 to 24 letters and digits. Yealink's may be digits only (1106312113402006), unlike Grandstream's;
// - the model: T46S, SIP-T48S, CP960…;
// - an extension: 2 to 5 digits, for a list that says whose phone it is.
// Anything else (a price, a description, a purchase order) is skipped. The API checks every part again (api/app/routes/yealink.py).

export interface YealinkRow { mac: string; serial: string; model: string; extension: string }
export interface YealinkList { rows: YealinkRow[]; skipped: number }

const MODEL = /^(?:YEALINK[ -]?)?(?:SIP-?)?((?:T|CP|W|AX|VP)\d{2,3}[A-Z]{0,2})$/
const mac = (t: string) => { const m = t.replace(/[:.-]/g, '').toUpperCase(); return /^[0-9A-F]{12}$/.test(m) ? m.match(/.{2}/g)!.join(':') : '' }

function row(line: string): YealinkRow | null {
  const out: YealinkRow = { mac: '', serial: '', model: '', extension: '' }
  // "00 15 65 AB CD EF" is one address, not six parts.
  const parts = line.replace(/\b([0-9A-Fa-f]{2})(?: ([0-9A-Fa-f]{2})){5}\b/g, (m) => m.replace(/ /g, ':')).split(/[\s,;|"']+/).filter(Boolean)
  for (const part of parts) {
    const t = part.toUpperCase()
    const model = MODEL.exec(t)
    if (!out.mac && mac(t)) out.mac = mac(t)
    else if (!out.model && model) out.model = model[1]
    else if (!out.extension && /^[1-8]\d{1,4}$/.test(t)) out.extension = t
    else if (!out.serial && /^[0-9A-Z]{8,24}$/.test(t) && /\d/.test(t)) out.serial = t
  }
  return out.mac ? out : null
}

/** The phones of a pasted list, and how many lines were left out because they name none. */
export function readYealinkList(text: string): YealinkList {
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  const rows = lines.map(row).filter((r): r is YealinkRow => r !== null)
  return { rows, skipped: lines.length - rows.length }
}
