import { ApiError } from '../api/client'
import type { HolderAddress, PaperKind, RecordHolder, Stored, Transfer, TransferOrder, TransferState } from '../api/transfers'
import { phone, plural } from './format'

// Moving numbers in from another provider (docs/PORTING.md): the words, the numbers somebody pastes, the days, and where on the page each thing is corrected.

type Tone = 'ok' | 'info' | 'warning' | 'error'

/** Shown on every page of a transfer until it is over. */
export const DONT_CANCEL = 'The customer must not cancel the old service before the numbers have moved, or they could lose them.'

export const STATE: Record<TransferState, { tone: Tone; label: string }> = {
  draft: { tone: 'info', label: 'Not sent yet' },
  waiting: { tone: 'info', label: 'Waiting for the old provider' },
  attention: { tone: 'error', label: 'Needs attention' },
  confirmed: { tone: 'ok', label: 'Day confirmed' },
  moving: { tone: 'warning', label: 'Moving now' },
  done: { tone: 'ok', label: 'Moved' },
  canceling: { tone: 'warning', label: 'Being canceled' },
  canceled: { tone: 'info', label: 'Canceled' },
}
/** A state this page doesn't know (a newer API's) is shown as it came. */
export const stateOf = (s: TransferState): { tone: Tone; label: string } => STATE[s] ?? { tone: 'warning', label: String(s) }
export const isOver = (s: TransferState): boolean => s === 'done' || s === 'canceled'
/** Whether a part is ours to correct and to send: a draft, or one that was refused (Telnyx's words; the API sends no other). */
export const waitsForUs = (o: TransferOrder): boolean => o.telnyx_status === 'draft' || o.telnyx_status === 'exception'

/** What was saved here and Telnyx hasn't taken: the API's sentence for it begins like this (docs/PORTING.md). */
const notAtTelnyx = (t: Transfer): boolean => t.error.startsWith('Saved here, but not at Telnyx yet')
/** Whether a save without changes tells Telnyx again what it didn't take: only what waits for us. */
export const canTellAgain = (t: Transfer): boolean => notAtTelnyx(t) && t.orders.some(waitsForUs)
const CHANGE_BEFORE = 72 * 36e5
/** Whether asking once more for the day that was asked for does something: another one was confirmed, or Telnyx didn't hear of this one. (One that waits for us is told it with the rest.) */
export function dayAgain(t: Transfer, now: number = Date.now()): boolean {
  if (!t.day.wished || !t.can.edit_day || t.orders.some(waitsForUs)) return false
  const at = Date.parse(t.day.wished)
  return t.orders.some((o) => (o.state === 'confirmed' && o.confirmed ? Date.parse(o.confirmed) !== at && now < Date.parse(o.confirmed) - CHANGE_BEFORE : o.state === 'waiting' && notAtTelnyx(t)))
}
/** What went wrong, as the API says it; nothing, when the old provider has confirmed the very day that Telnyx is said not to have. */
export function errorOf(t: Transfer): string {
  const agreed = t.day.confirmed !== null && t.orders.every((o) => isOver(o.state) || (!!o.confirmed && Date.parse(o.confirmed) === Date.parse(t.day.wished ?? '')))
  return notAtTelnyx(t) && agreed ? '' : t.error
}

/** The numbers that stand elsewhere than the transfer as a whole, which is only as far as the worst of its parts: some may move on a confirmed day while another was refused. */
export function apart(t: Pick<Transfer, 'state' | 'numbers' | 'orders'>): { state: TransferState; day: string | null; numbers: string[] }[] {
  const groups = new Map<string, { state: TransferState; day: string | null; numbers: string[] }>()
  for (const n of t.numbers) {
    if (n.state === t.state) continue
    const day = n.state === 'confirmed' ? t.orders.find((o) => o.id === n.order_id)?.confirmed ?? null : null
    const key = `${n.state} ${day}`
    groups.set(key, { state: n.state, day, numbers: [...(groups.get(key)?.numbers ?? []), n.number] })
  }
  return [...groups.values()]
}

// ---- days ----

/** Telnyx's days are moments; they are shown in one time zone, always named. */
const DAY_ONLY = /^\d{4}-\d{2}-\d{2}$/
const YEAR_AFTER = 180 * 864e5
const year = (at: Date, now: Date) => (Math.abs(at.getTime() - now.getTime()) > YEAR_AFTER ? { year: 'numeric' as const } : {})

/** "January 12" (with the year when it is far away). A date without a time is that date wherever the reader is. */
export function dateWords(iso: string, now: Date = new Date()): string {
  const at = new Date(DAY_ONLY.test(iso) ? `${iso}T12:00:00Z` : iso)
  return at.toLocaleDateString('en-US', { month: 'long', day: 'numeric', ...year(at, now), ...(DAY_ONLY.test(iso) ? { timeZone: 'UTC' } : {}) })
}
/** "Tuesday, January 12, at 10:00 AM". */
export function dayWords(iso: string, tz: string, now: Date = new Date()): string {
  const at = new Date(iso)
  return `${at.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', ...year(at, now), timeZone: tz })}, at ${at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: tz })}`
}
/** "Eastern Time". */
export const zoneWords = (iso: string, tz: string): string =>
  new Intl.DateTimeFormat('en-US', { timeZone: tz, timeZoneName: 'longGeneric' }).formatToParts(new Date(iso)).find((p) => p.type === 'timeZoneName')?.value ?? tz
export const dayAndZone = (iso: string, tz: string, now?: Date): string => `${dayWords(iso, tz, now)} (${zoneWords(iso, tz)})`

const NO_DAY_YET: TransferState[] = ['draft', 'waiting', 'attention']
/** The day as a list says it: a wish is never said without the word, nor a part's day as if it were everybody's. */
export function dayText({ day, wished, state, count }: { day: string | null; wished?: string | null; state: TransferState; count: number }, tz: string): string | null {
  if (state === 'canceled') return null
  if (day) return state === 'canceling' ? `It was to be ${dayAndZone(day, tz)}.` : NO_DAY_YET.includes(state) && count > 1 ? `Only a part so far: ${dayAndZone(day, tz)}` : dayAndZone(day, tz)
  return wished && state !== 'done' ? `Asked for ${dayAndZone(wished, tz)}. Not confirmed yet.` : null
}

/** One plain sentence: where the transfer stands. */
export function headline(t: Pick<Transfer, 'state' | 'day' | 'orders' | 'numbers'>, tz: string, now: Date = new Date()): string {
  const at = t.day.confirmed
  const several = new Set(t.orders.map((o) => (isOver(o.state) ? null : o.confirmed)).filter(Boolean)).size > 1
  const [one, many] = [t.numbers.length === 1, (single: string, all: string) => (t.numbers.length === 1 ? single : all)]
  switch (t.state) {
    case 'draft': return 'Not sent yet. Nothing moves until it is sent.'
    case 'waiting': return 'Waiting for the old provider.'
    case 'attention': return t.orders.some((o) => o.problems.length) ? 'Something was refused. Correct it below.' : 'Telnyx can’t go on with this yet.'
    case 'confirmed':
      if (!at) return 'The old provider agreed. The day isn’t here yet.'
      if (new Date(at) < now) return `The ${several ? 'first ' : ''}${many('number was', 'numbers were')} due to move on ${dayAndZone(at, tz, now)}. Telnyx doesn’t say yet that ${many('it', 'they')} moved.`
      return several ? `The first numbers move on ${dayAndZone(at, tz, now)}. The others follow, each on its own day.` : `The ${many('number moves', 'numbers move')} on ${dayAndZone(at, tz, now)}.`
    case 'moving': return `The ${many('number is', 'numbers are')} moving now.`
    case 'done': {
      const stayed = t.numbers.filter((n) => n.state === 'canceled').length
      if (stayed) return `${plural(t.numbers.length - stayed, 'number')} moved. ${stayed === 1 ? 'One was canceled and stays' : `${stayed} were canceled and stay`} with the old provider.`
      return at && new Set(t.orders.map((o) => o.confirmed).filter(Boolean)).size < 2 ? `The number${one ? '' : 's'} moved on ${dayWords(at, tz, now).split(', at ')[0]}.` : `The ${many('number has', 'numbers have')} moved.`
    }
    case 'canceling': return 'Being canceled. It counts once the old provider has agreed.'
    case 'canceled': return `Canceled. The ${many('number stays', 'numbers stay')} with the old provider.`
    default: return `Telnyx’s word for where it stands: “${String(t.state)}”.`
  }
}

/** What a customer reads: the same states, without what only staff can do about them. */
export function customerWords(state: TransferState): string {
  switch (state) {
    case 'draft': return 'Being prepared'
    case 'attention': return 'Photon is working on it'
    default: return stateOf(state).label
  }
}
export const stillThere = (n: string): string => `${phone(n)} is still with the old provider. It can be used for calls out and for 911 once it has moved.`

// ---- the numbers somebody pastes ----

const ONE = /(?<![\d+])(?:\+?1[\s.\-/]*)?\(?([2-9]\d{2})\)?[\s.\-/]*([2-9]\d{2})[\s.\-/]*(\d{4})(?!\d)/g
export interface ReadNumbers { numbers: string[]; twice: number; unread: string[] }

/** The North American numbers in a text, in any usual form and between anything; `unread`: what looks like a number and isn't one, so that nothing is left out unseen. */
export function readNumbers(text: string): ReadNumbers {
  const seen = new Set<string>()
  const unread: string[] = []
  let twice = 0
  for (const part of text.split(/[\n\r,;\t|]+/)) {
    const rest = part.replace(ONE, (_all, a: string, b: string, c: string) => {
      const n = `+1${a}${b}${c}`
      if (seen.has(n)) twice++
      seen.add(n)
      return ' '
    })
    if (rest.replace(/\D/g, '').length >= 4) unread.push(rest.trim())
  }
  return { numbers: [...seen], twice, unread }
}

/** "3 numbers" or the number itself. */
export const numbersWords = (ns: string[]): string => (ns.length === 1 ? phone(ns[0]) : plural(ns.length, 'number'))

// ---- the record's fields ----

export const SECRETS = ['holder.account_number', 'holder.pin'] as const
export const ADDRESS_FIELDS = ['street', 'unit', 'city', 'state', 'zip'] as const
export type FieldKey = 'holder.name' | 'holder.signer' | 'holder.billing_number' | (typeof SECRETS)[number] | `holder.address.${keyof HolderAddress}`
  | 'scope.type' | 'scope.rest' | 'scope.new_billing_number' | 'day' | 'note'
export const LABEL: Record<FieldKey, string> = {
  'holder.name': 'Name on the account', 'holder.signer': 'Who may sign', 'holder.billing_number': 'Main billing number', 'holder.account_number': 'Account number', 'holder.pin': 'PIN',
  'holder.address.street': 'Street', 'holder.address.unit': 'Suite or floor', 'holder.address.city': 'City', 'holder.address.state': 'State', 'holder.address.zip': 'ZIP code',
  'scope.type': 'Which numbers move', 'scope.rest': 'The numbers that stay', 'scope.new_billing_number': 'New main billing number', day: 'Day', note: 'Note',
}
/** The key's place on the page (an element's id). */
export const idOf = (what: string): string => `pv-tr-${what.replace(/[^a-z]+/g, '-')}`

const PLACES: Record<string, [string, string]> = {          // what the API names -> where it is, and how a button calls it
  'holder.name': [idOf('holder.name'), 'the name on the account'], 'holder.signer': [idOf('holder.signer'), 'who may sign'], 'holder.billing_number': [idOf('holder.billing_number'), 'the main billing number'],
  'holder.account_number': [idOf('holder.account_number'), 'the account number'], 'holder.pin': [idOf('holder.pin'), 'the PIN'], 'holder.address': [idOf('holder.address.street'), 'the address'],
  scope: [idOf('scope.type'), 'which numbers move'], 'scope.rest': [idOf('scope.rest'), 'the numbers that stay'], 'scope.new_billing_number': [idOf('scope.new_billing_number'), 'the new main billing number'],
  day: [idOf('day'), 'the day'], 'papers.letter': [idOf('papers.letter'), 'the letter'], 'papers.bill': [idOf('papers.bill'), 'the bill'],
}
/** Where something is corrected, or null for one this page has no place for. */
export function placeOf(what: string | null | undefined, paper?: PaperKind | null): { id: string; words: string } | null {
  const hit = PLACES[paper ? `papers.${paper}` : what ?? ''] ?? (what?.startsWith('holder.address') ? PLACES['holder.address'] : undefined)
  return hit ? { id: hit[0], words: hit[1] } : null
}

// Why an order was refused, by Telnyx's code for it (`GET /porting_orders/exception_types` explains them). Its own sentences are the trade's ("does not match that on the CSR"):
// they are shown behind ours, and alone for a code that isn't here.
const BECAUSE: [string, string][] = [
  ['ENTITY_NAME_MISMATCH', 'The old provider has another name for this account. Write it exactly as on their bill.'],
  ['AUTH_PERSON_MISMATCH', 'The old provider doesn’t know this person as somebody who may sign. Ask the customer who may.'],
  ['UNAUTHORIZED_PERSON_SIGNATURE', 'The person who signed the letter may not sign for this account. Somebody the old provider knows has to sign it.'],
  ['LOCATION_MISMATCH', 'The old provider has another address for this account. It can differ from the one on the bill: the customer can ask them.'],
  ['POSTAL_CODE_MISMATCH', 'The old provider has another ZIP code for this account. Compare it with their bill.'],
  ['ACCOUNT_NUMBER_MISMATCH ACCOUNT_NUMBER_MISMATCH_OR_MISSING ACCOUNT_NUMBER_REQUIRED', 'The account number is wrong or missing. Copy it from the latest bill.'],
  ['PASSCODE_PIN_INVALID J2_PASSCODE_PIN_INVALID', 'The PIN is wrong or missing. The customer gets it from the old provider.'],
  ['BTN_ATN_MISMATCH', 'The main billing number or the account number isn’t the one the old provider has. Both are often at the top of the bill.'],
  ['ALL_DATA_MISMATCH', 'More than one detail differs from the old provider’s record. Compare every field with the latest bill.'],
  ['INVALID_OR_MISSING_INVOICE', 'The bill wasn’t accepted. Upload the latest one, not older than 30 days, with the numbers on it.'],
  ['INVALID_OR_MISSING_LOA DOCUMENT_BLOCKED LOA_ILLEGIBLE', 'The letter wasn’t accepted. Download it here again, have it signed, and upload every page, clearly scanned.'],
  ['INCORRECT_LOA_TEMPLATE', 'The old provider wants this letter on a form of its own. The customer gets it from them. Upload that one, signed.'],
  ['INVALID_SIGNATURE_ON_THE_LOA', 'The signature on the letter wasn’t accepted. Have the letter signed and dated again, then upload it.'],
  ['PHONE_NUMBER_MISMATCH', 'A number isn’t on this account at the old provider. Compare the numbers with the bill.'],
  ['TNS_ON_MULTIPLE_ACCOUNTS', 'The numbers are on more than one account at the old provider. Each account needs a transfer of its own.'],
  ['TN_DISCONNECTED', 'A number isn’t in service at the old provider any more. The customer has to have it turned on again first.'],
  ['MAIN_BTN_PORTING', 'The main billing number moves too. If others stay, say which one takes its place. If none does, ask Telnyx’s team below.'],
  ['STRANDED_SERVICES_NEED_NEW_BTN', 'Other services stay on the account and need a new main billing number. Say which number that is.'],
  ['NUMBER_HAS_ASSOCIATED_SERVICES PHONE_NUMBER_HAS_SPECIAL_FEATURE', 'The old provider has another service on one of these numbers, often the internet. The customer has to have it taken off first.'],
  ['FOC_REJECTED', 'The old provider turned this day down. Choose another one, or ask Telnyx’s team below.'],
  ['FOC_EXPIRED', 'The day has passed. Choose another one.'],
  ['PHONE_NUMBER_NOT_PORTABLE RATE_CENTER_NOT_PORTABLE', 'Telnyx can’t take over one or more of these numbers. Ask Telnyx’s team below which ones.'],
  ['TN_BUILD_CONFLICT', 'Another account at Telnyx already has one of these numbers. Ask Telnyx’s team below.'],
  ['LSR_PENDING OSP_IRRESPONSIVE LOSING_CARRIER_OUTAGE ORDER_REFLOW', 'The old provider hasn’t answered yet. There is nothing to correct: wait, or ask Telnyx’s team below.'],
]
const PLAIN = new Map(BECAUSE.flatMap(([codes, text]) => codes.split(' ').map((c): [string, string] => [c, text])))
/** Why it was refused, in plain words; null for a code nobody wrote a sentence for. */
export const plainly = (code: string): string | null => PLAIN.get(code) ?? null

/** The transfer's values as the page's fields hold them. A stored secret is only what is known about it, never the thing itself. */
export function fieldsOf(t: Transfer): Record<FieldKey, string> {
  const { holder: h, scope: s } = t
  return {
    'holder.name': h.name ?? '', 'holder.signer': h.signer ?? '', 'holder.billing_number': h.billing_number ?? '', 'holder.account_number': storedWords(h.account_number), 'holder.pin': storedWords(h.pin),
    ...(Object.fromEntries(ADDRESS_FIELDS.map((k) => [`holder.address.${k}`, h.address?.[k] ?? ''])) as Record<`holder.address.${keyof HolderAddress}`, string>),
    'scope.type': s.type ?? '', 'scope.rest': s.rest ?? '', 'scope.new_billing_number': s.new_billing_number ?? '', day: t.day.wished ?? '', note: t.note ?? '',
  }
}
/** "set, ends in 1234". */
export const storedWords = (s: Stored | null | undefined): string => (s?.set ? (s.ends_in ? `set, ends in ${s.ends_in}` : 'set') : '')

/** An error's sentence without a secret somebody just typed: it could be quoted back. */
export function withoutSecrets(text: string, typed: (string | undefined)[]): string {
  return typed.reduce<string>((s, x) => (x && x.trim().length >= 3 ? s.replaceAll(x.trim(), '…') : s), text)
}

export const STATES = 'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(' ')

/** What the old provider has that isn't what is typed here: field by field. Most refusals are one of these. An account number is only known by its end. */
export function differences(record: RecordHolder, has: (k: FieldKey) => string, account: { typed?: string; stored: Stored }): { key: FieldKey; theirs: string }[] {
  const flat: [FieldKey, string | null | undefined][] = [['holder.name', record.name], ['holder.signer', record.signer], ['holder.billing_number', record.billing_number],
    ...ADDRESS_FIELDS.map((k): [FieldKey, string | null | undefined] => [`holder.address.${k}`, record.address?.[k]])]
  // Their systems write in capitals: that is no difference to anybody.
  const plain = (s: string) => s.trim().replace(/\s+/g, ' ').toLowerCase()
  const same = (k: FieldKey, a: string, b: string) => (k === 'holder.billing_number' ? a.replace(/\D/g, '').slice(-10) === b.replace(/\D/g, '').slice(-10) : plain(a) === plain(b))
  const out = flat.flatMap(([key, theirs]) => (theirs && !same(key, theirs, has(key)) ? [{ key, theirs }] : []))
  const { set, ends_in: end } = record.account_number ?? { set: false }
  const known = account.typed ? account.typed.trim().endsWith(end ?? '') : account.stored.set && (!end || !account.stored.ends_in || account.stored.ends_in === end)
  return set && !known ? [...out, { key: 'holder.account_number', theirs: end ? `ends in ${end}` : 'another one' }] : out
}

// ---- papers ----

const MOST = 5 * 1024 * 1024
export const PAPER_RULE = 'A PDF, JPEG or PNG, 5 MB at most.'
export const PAPER_TYPES = 'application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png'
/** Why a file can't be sent, or null. The API looks at what is in it. */
export function fileProblem(f: { name: string; type: string; size: number }): string | null {
  if (!/\.(pdf|jpe?g|png)$/i.test(f.name) && !['application/pdf', 'image/jpeg', 'image/png'].includes(f.type)) return `“${f.name}” isn’t a PDF, JPEG or PNG. Save it as one of these, then choose it again.`
  if (f.size === 0) return `“${f.name}” is empty. Choose another file.`
  if (f.size > MOST) return `“${f.name}” has ${sizeWords(f.size)}, and 5 MB is the most. Scan it in gray or with a lower resolution, then choose it again.`
  return null
}
export const sizeWords = (bytes: number): string => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`)
/** A file's name for the address: short enough, with its ending. */
export function shortName(name: string, most = 100): string {
  const ending = /\.[^.]{1,5}$/.exec(name)?.[0] ?? ''
  return name.length <= most ? name : name.slice(0, most - ending.length) + ending
}

/** Today where the reader is, as a date field wants it. */
export const today = (now: Date = new Date()): string => now.toLocaleDateString('en-CA')

// ---- failures ----

export const words = (e: unknown): string => (e instanceof Error ? e.message : String(e))
/** No answer came, or a broken one: whether it was done is not known. */
export const unsure = (e: unknown): boolean => e instanceof ApiError && (e.status === 0 || e.status >= 500)
/** The transfer isn't what the page took it for. */
export const isConflict = (e: unknown): boolean => e instanceof ApiError && e.status === 409
export const isChangedMeanwhile = (e: unknown): boolean => e instanceof ApiError && e.data?.code === 'changed_meanwhile'
/** The API wrote a sentence for it: it knows more than this page. */
export const hasWords = (e: unknown): boolean => e instanceof ApiError && typeof e.data?.code === 'string'
export const isGone = (e: unknown): boolean => e instanceof ApiError && e.status === 404
/** The reasons a refusal carries, number by number (`bad_numbers`, `not_portable`). */
export function numbersOf(e: unknown): { number: string; reason: string }[] {
  const list = e instanceof ApiError ? e.data?.numbers : null
  return Array.isArray(list) ? (list as { number: string; reason: string }[]) : []
}
/** Telnyx's limit for one transfer. */
export const MOST_NUMBERS = 50
/** The API's limit for the note. */
export const NOTE_MOST = 200
