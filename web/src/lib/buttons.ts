// What a phone button may be, and what it says, on the page while somebody works on it (docs/PHONE-BUTTONS.md). The server decides again when it is saved
// (api/app/buttons/rules.py): both follow one table of cases, api/tests/fixtures/button_rules.json, sentences included.
import type { Block, Button, ButtonPerson, Kind, Layout, LayoutScope, Named, Shape } from '../api/buttons'

export const FIRST = '1'                    // the phone's own line
export const MESSAGES = {
  emergency: '911, 988 and other short service numbers can’t be put on a button: it is too easily pressed by mistake. Dial them on the keypad.',
  emergency_label: 'A button can’t say 911 or 988: in an emergency somebody would press it, and it would call somewhere else. Dial those numbers on the keypad.',
  bad_number: 'That isn’t a phone number. A US number has 10 digits: 724 555 0123.',
  not_digits: 'Type a phone number, digits only: 724 555 0123.',
  extension: 'That looks like an extension. Choose the person by name instead: then the button follows them.',
  area_code: 'Add the area code.',
  outside_line: 'Leave out the {digit} for an outside line. The button doesn’t need it.',
  abroad: 'That isn’t a number in another country. Start with + and the country’s code: +44 20 7946 0000.',
} as const

const SHORT = new Set(['911', '933', '988', '711', '311', '211', '511', '611', '811', '411', '112'])
const NANP = /^[2-9][0-9]{2}[2-9][0-9]{6}$/
const N11 = /^[0-9]11$/
const CALLS_911 = /(?<![0-9])(?:9[\W_]{0,3}1[\W_]{0,3}1|9[\W_]{0,3}8[\W_]{0,3}8)(?![0-9])/

export interface Refusal { code: string; message: string }
const no = (code: string, message: string): Refusal => ({ code, message })

const isShort = (raw: string, digits: string): boolean =>
  [digits, raw.startsWith('*') ? digits.slice(2) : '', digits.startsWith('011') ? digits.slice(3) : '']
    .some((f) => SHORT.has(f) || ('0189'.includes(f[0] ?? 'x') && SHORT.has(f.slice(1))))

/** A typed number, in + form, or why it can't be on a button. (Which country codes exist only the server knows.) */
export function readNumber(text: string): string | Refusal {
  const raw = text.trim()
  let digits = raw.replace(/[^0-9]/g, '')
  if (isShort(raw, digits)) return no('emergency', MESSAGES.emergency)
  if (!digits || !/^\+?[0-9 ()./\- ]+$/.test(raw)) return no('bad_number', MESSAGES.not_digits)
  const abroad = raw.startsWith('+') || digits.startsWith('011')
  if (!raw.startsWith('+') && digits.startsWith('011')) digits = digits.slice(3)
  if (abroad && !digits.startsWith('1')) return digits.length >= 8 && digits.length <= 15 ? `+${digits}` : no('bad_number', MESSAGES.abroad)
  const ten = digits.length === 11 && digits.startsWith('1') ? digits.slice(1) : digits
  if (ten.length === 11 && '89'.includes(ten[0]) && NANP.test(ten.slice(1))) return no('outside_line', MESSAGES.outside_line.replace('{digit}', ten[0]))
  if (ten.length >= 2 && ten.length <= 5) return no('extension', MESSAGES.extension)
  if (ten.length === 7) return no('area_code', MESSAGES.area_code)
  if (!NANP.test(ten) || N11.test(ten.slice(0, 3)) || N11.test(ten.slice(3, 6))) return no('bad_number', MESSAGES.bad_number)
  return `+1${ten}`
}

export const checkLabel = (label: string): Refusal | null => (CALLS_911.test(label.normalize('NFKC')) ? no('emergency_label', MESSAGES.emergency_label) : null)

export const prettyNumber = (n: string) => (/^\+1[0-9]{10}$/.test(n) ? `${n.slice(2, 5)}-${n.slice(5, 8)}-${n.slice(8)}` : n)

// ---- places ----

export interface Spot { place: string; area: 'main' | 'extra' | 'module'; module: number; n: number; page: number; side: 'left' | 'right'; row: number }

const inBlock = (b: Block, area: Spot['area'], module: number, page: number): Spot[] => {
  const perPage = b.left + b.right
  return Array.from({ length: perPage }, (_, i) => {
    const n = page * perPage + i + 1
    return { place: area === 'main' ? `${n}` : area === 'extra' ? `e${n}` : `m${module}.${n}`, area, module, n, page, side: i < b.left ? 'left' : 'right', row: i < b.left ? i : i - b.left }
  })
}
/** The keys one sees at once: a page of the phone's keys, of the second block on its body, or of a side module. */
export const spotsOn = (shape: Shape, area: Spot['area'], module: number, page: number): Spot[] => {
  const b = area === 'main' ? shape.main : area === 'extra' ? shape.extra : shape.module
  return b ? inBlock(b, area, module, page) : []
}
export function allSpots(shape: Shape, modules: number): Spot[] {
  const pages = (b: Block | null, area: Spot['area'], m = 0) => (b ? Array.from({ length: b.pages }, (_, p) => inBlock(b, area, m, p)).flat() : [])
  return [...pages(shape.main, 'main'), ...pages(shape.extra, 'extra'), ...Array.from({ length: Math.min(modules, shape.modules) }, (_, i) => pages(shape.module, 'module', i + 1)).flat()]
}
/** How many side modules these layouts have buttons on. */
export const modulesIn = (layouts: Layout[]): number =>
  Math.max(0, ...layouts.flatMap((l) => Object.entries(l).filter(([, b]) => b.kind !== 'none').map(([p]) => Number(/^m(\d)\./.exec(p)?.[1] ?? 0))))

/** "Button 3", "Button 2 on the phone’s lower block", "Side module 1, button 21". */
export const spotName = (s: Pick<Spot, 'area' | 'module' | 'n'>): string =>
  s.area === 'main' ? `Button ${s.n}` : s.area === 'extra' ? `Lower button ${s.n}` : `Side module ${s.module}, button ${s.n}`

// ---- which layout wins ----

export interface Layer { scope: LayoutScope; ref: string; name: string; layout: Layout }
export interface Shown { button: Button; from: Layer | null }

/** What each place does with these layers, the one that wins last; the same rule as the server's `merge`. */
export function merge(layers: Layer[]): Record<string, Shown> {
  const out: Record<string, Shown> = {}
  for (const l of layers) for (const [place, button] of Object.entries(l.layout)) out[place] = { button, from: l }
  if (out[FIRST]?.button.kind !== 'line') out[FIRST] = { button: { kind: 'line' }, from: null }
  return out
}

/** Two places change what they do, in the layer that is being worked on (`own`), as one sees them (`shown`): a button from a layer above comes along as this layer's own.
 *  The phone's own line stays where it is, and so does a second line that wouldn't fit the other place. */
export function changePlaces(own: Layout, shown: Record<string, Shown>, a: string, b: string, shape: Shape): Layout {
  if (a === b || a === FIRST || b === FIRST) return own
  const at = (p: string): Button => shown[p]?.button ?? { kind: 'none' }
  const lineFits = (p: string) => /^\d+$/.test(p) && Number(p) <= shape.lines
  if ((at(a).kind === 'line' && !lineFits(b)) || (at(b).kind === 'line' && !lineFits(a))) return own
  return { ...own, [a]: at(b), [b]: at(a) }
}

export const same = (a: Button | undefined, b: Button | undefined) => JSON.stringify(a && tidy(a)) === JSON.stringify(b && tidy(b))
/** As it is stored: in one order, without what is empty. */
export function tidy(b: Button): Button {
  const out: Button = { kind: b.kind }
  if (b.person) out.person = b.person
  if (b.number?.trim()) out.number = b.number
  if (b.group) out.group = b.group
  if (b.slot) out.slot = b.slot
  if (b.label?.trim()) out.label = b.label.trim()
  return out
}
export const sameLayout = (a: Layout, b: Layout) => {
  const places = new Set([...Object.keys(a), ...Object.keys(b)])
  return [...places].every((p) => same(a[p], b[p]))
}

// ---- words ----

export const KIND_WORDS: Record<Kind, { name: string; hint: string }> = {
  line: { name: 'The phone’s line', hint: 'Shows this phone’s own calls. A press picks up, or starts a call.' },
  watch: { name: 'A colleague’s status', hint: 'The lamp is red while they are on a call. A press calls them.' },
  dial: { name: 'Speed dial', hint: 'A press calls a colleague or a number outside.' },
  park: { name: 'Parked calls', hint: 'During a call: parks it here. While the lamp is on: takes the parked call. Every phone here sees the same places.' },
  voicemail: { name: 'Voicemail', hint: 'Calls the person’s own voicemail.' },
  transfer: { name: 'Transfer to', hint: 'During a call: sends the caller there at once, without asking first.' },
  page: { name: 'Page a group', hint: 'Speaks through every phone in the group.' },
  intercom: { name: 'Intercom', hint: 'One colleague’s phone answers by itself, on its speaker.' },
  none: { name: 'Nothing', hint: 'The button is empty.' },
}
export const KINDS: Kind[] = ['watch', 'dial', 'park', 'voicemail', 'transfer', 'page', 'intercom', 'line', 'none']

export type Names = Record<string, Named>
/** Whose name a key has: everybody one can choose from, and those from elsewhere. */
export const namesOf = (people: ButtonPerson[], groups: (Named & { key: string })[], elsewhere: Names): Names =>
  ({ ...elsewhere, ...Object.fromEntries([...people, ...groups].map((p) => [p.key, { name: p.name, extension: p.extension }])) })

const GONE = 'Somebody who left'
/** What the phone shows beside the button. */
export function labelOf(b: Button, names: Names): string {
  if (b.label?.trim()) return b.label.trim()
  const key = b.person ?? b.group
  if (key) return names[key]?.name || GONE
  if (b.kind === 'park') return `Park ${b.slot ?? ''}`.trim()
  if (b.kind === 'voicemail') return 'Voicemail'
  if (b.number) { const n = readNumber(b.number); return typeof n === 'string' ? prettyNumber(n) : b.number }
  return ''
}
/** What it does, in words: "Shows when Ben Office is on a call, and calls them". */
export function saysOf(b: Button, names: Names): string {
  const key = b.person ?? b.group
  const who = key ? names[key]?.name || 'somebody who left' : b.number ? labelOf({ ...b, label: '' }, names) : '…'
  switch (b.kind) {
    case 'line': return 'The phone’s line'
    case 'watch': return `Shows when ${who} is on a call, and calls them`
    case 'dial': return `Calls ${who}`
    case 'park': return `Parked calls, place ${b.slot ?? '…'}`
    case 'voicemail': return 'Voicemail'
    case 'transfer': return `Transfers the call to ${who}`
    case 'page': return `Pages ${who}`
    case 'intercom': return `Intercom to ${who}`
    default: return 'Nothing'
  }
}

/** What is still wrong with a button, while somebody is at it. The server's own problems for it are shown the same way. */
export function problemsOf(b: Button, people: ButtonPerson[], names: Names): { field: string; message: string }[] {
  const out: { field: string; message: string }[] = []
  const label = checkLabel(b.label ?? '')
  if (label) out.push({ field: 'label', message: label.message })
  if (/[<>%]/.test(b.label ?? '')) out.push({ field: 'label', message: 'A label can’t have <, > or % in it.' })
  const p = people.find((x) => x.key === b.person)
  if (['watch', 'intercom'].includes(b.kind) && !b.person) out.push({ field: 'person', message: 'Choose a person.' })
  if (b.kind === 'page' && !b.group) out.push({ field: 'group', message: 'Choose a paging group.' })
  if (b.kind === 'park' && !(Number.isInteger(b.slot) && b.slot! >= 1 && b.slot! <= 99)) out.push({ field: 'slot', message: 'A parking place is a number from 1 to 99.' })
  if ((b.kind === 'dial' || b.kind === 'transfer') && !b.person) {
    if (b.number === undefined) out.push({ field: 'person', message: 'Choose a person, or type a number.' })
    else { const n = readNumber(b.number); if (typeof n !== 'string') out.push({ field: 'number', message: n.message }) }
  }
  if (p?.refused) out.push({ field: 'person', message: p.refused })
  if (b.kind === 'watch' && p?.private) out.push({ field: 'person', message: `Nobody can see when ${p.name} is on a call: your admin chose that.` })
  if (b.person && names[b.person] && !names[b.person].name) out.push({ field: 'person', message: 'This person is no longer here. Choose somebody else.' })
  return out
}
