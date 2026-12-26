// Reading a customer's phone system from a spreadsheet into the draft (docs/MOVE-OVER.md; api/app/routes/move_over.py): what the API answers, a file as text,
// and the template's files.

export interface TemplateTable { key: string; title: string; about: string; columns: { title: string; help: string; needed: boolean }[]; example: string[][] }
export interface Offered { sources: { key: string; title: string }[]; tables: TemplateTable[] }

export type Level = 'error' | 'gap' | 'note'
export interface FileFinding { file: string; line: number; column: string; level: Level; message: string }

/** What a check (and a draft that was refused) answers. */
export interface FileReview {
  files: { name: string; table: string; rows: number }[]
  /** Nothing has to be put right first. */
  right: boolean
  /** How many things would go into the draft. */
  new: number
  counts: Record<string, Partial<Record<'new' | 'there' | 'kept' | 'waiting' | 'out' | 'listed', number>>>
  /** What is new, by name. */
  added: { table: string; names: string[] }[]
  findings: FileFinding[]
  /** All of them by level: `findings` is cut off after 500. */
  found: Record<Level, number>
  waiting: { file: string; line: number; number: string; rings: string; person: string }[]
  phones: { file: string; line: number; mac: string; serial: string; model: string; extension: string; name: string; site: string; keep: boolean }[]
  addresses: { site: string; address: string }[]
  /** What the draft would have to have put right before it can be published, and what is only worth knowing about it. */
  before_publishing: { path: string; code: string; message: string }[]
  worth_knowing: { path: string; code: string; message: string }[]
  draft_updated_at: string
}

export interface TextFile { name: string; text: string }

/** Bigger than any list of a phone system: not even read. (The API's own limit is a million characters for all files together.) */
export const TOO_BIG = 2_000_000

/** A file as text, whatever Excel saved it as: "CSV UTF-8", "Unicode text" (UTF-16), or plain "CSV" in the Windows character set. */
export function decode(bytes: Uint8Array): string {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes)
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder('utf-16be').decode(bytes)
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes) } catch { return new TextDecoder('windows-1252').decode(bytes) }
}

export async function readFiles(files: File[]): Promise<TextFile[]> {
  const big = files.find((f) => f.size > TOO_BIG)
  if (big) throw new Error(`${big.name} is too big for a list of a phone system. Is it the right file?`)
  return Promise.all(files.map(async (f) => ({ name: f.name, text: decode(new Uint8Array(await f.arrayBuffer())) })))
}

const cell = (s: string) => (/[",;\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)
/** One table of the template as a CSV file Excel opens as it is (it needs the mark at the front to read UTF-8). */
export const templateCsv = (t: TemplateTable): string =>
  '\ufeff' + [t.columns.map((c) => c.title), ...t.example].map((r) => r.map(cell).join(',')).join('\r\n') + '\r\n'

/** "3 people, 1 group": what goes into the draft, table by table. */
const NOUN: Record<string, [string, string]> = { sites: ['site', 'sites'], people: ['person', 'people'], numbers: ['number', 'numbers'], groups: ['group', 'groups'],
  menus: ['menu', 'menus'], hours: ['set of hours', 'sets of hours'], mailboxes: ['mailbox', 'mailboxes'] }
export const several = (table: string, n: number): string => `${n} ${NOUN[table][n === 1 ? 0 : 1]}`
export function counted(r: FileReview, state: 'new' | 'there' | 'kept' | 'out'): string {
  return Object.keys(NOUN).flatMap((k) => {
    const n = r.counts[k]?.[state] ?? 0
    return n ? [several(k, n)] : []
  }).join(', ')
}
