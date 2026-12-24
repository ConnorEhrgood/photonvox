import { memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ClipboardEvent, type FocusEvent, type KeyboardEvent } from 'react'
import type { Draft, ImportRow, Site } from '../api/types'
import { phone, plural } from '../lib/format'
import { forgetKept, keep, readKept } from '../lib/kept'
import { allIn, applyPaste, check, FIELDS, fill, isBlank, LABEL, newRow, readPaste, serverFindings, toText, type Around, type Field, type Findings, type Row } from '../lib/people'
import { ErrorText } from './ui'

// Entering many people at once: a table with a row each, checked while it is typed. The wizard (pages/Setup.tsx) and Import users (pages/Users.tsx) use it:
// `usePeople` holds the rows, <PeopleTable> shows them, and <PeopleButton> is the dialog's main button, which goes on only when every row is right.

/** How long after the last key a field is checked while the person is still in it. */
const PAUSE_MS = 900

type Undo = { say: string } & ({ row: Row; at: number } | { rows: Row[]; over: number })
/** `over`: how many rows of the last paste did not fit. It is said until they are dealt with: nobody may think they are in. */
interface State { rows: Row[]; undo: Undo[]; news: string; over: number }
/** What to put the keyboard on next: a field of a row, or its Remove button. */
type Place = { id: number; field: Field | 'remove' }

const spot = (id: number, field: Field) => `${id}.${field}`
const whose = (r: Row, i: number) => r.name.trim() || `Row ${i + 1}`
const blanks = () => Array.from({ length: window.matchMedia?.('(max-width: 720px)').matches ? 1 : 3 }, () => newRow())      // on a phone each is a whole card
/** The rows as they were kept (lib/kept.ts), whatever shape an older page left. */
const restored = (key: string): Row[] => {
  const kept = readKept<Partial<Row>[]>(key)
  return Array.isArray(kept) ? kept.map((r) => newRow({ ...Object.fromEntries(FIELDS.map((f) => [f, String(r?.[f] ?? '')])), auto: r?.auto !== false })) : []
}

export type People = ReturnType<typeof usePeople>

/** The people being entered. `key`: where they are kept while the tab is open. `around` says what they are checked against (memoized by the page). */
export function usePeople(key: string, around: Around, max: number) {
  const [state, setState] = useState<State>(() => {
    const rows = restored(key)
    return { rows: fill(rows.length ? rows : blanks(), around), undo: [], news: '', over: 0 }
  })
  const { rows } = state
  // The fields whose finding may be shown: the ones the person has left, or stopped typing in. A field that is right leaves the list when it is typed in again.
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set(rows.flatMap((r) => (isBlank(r) ? [] : FIELDS.map((f) => spot(r.id, f))))))
  const [refused, setRefused] = useState<ReadonlyMap<number, Findings>>(new Map())
  const [empty, setEmpty] = useState(false)
  const [place, setPlace] = useState<Place | null>(null)

  const local = useMemo(() => check(rows, around), [rows, around])
  const findings = useMemo(() => {
    if (!refused.size) return local
    const out = new Map(local)
    for (const [id, f] of refused) {
      const mine = Object.fromEntries(Object.entries(local.get(id) ?? {}).filter(([k, v]) => !v.note || !f[k as Field]))       // the API's refusal over a mere note
      out.set(id, { ...f, ...mine })
    }
    return out
  }, [local, refused])
  const latest = useRef({ rows, findings, around })
  latest.current = { rows, findings, around }

  useEffect(() => { if (rows.some((r) => !isBlank(r))) keep(key, rows.map(({ id: _id, ...r }) => r)); else forgetKept(key) }, [key, rows])
  // The sites or the phone system changed under the rows: the suggested extensions follow.
  useEffect(() => { setState((s) => { const next = fill(s.rows, around); return next.every((r, i) => r === s.rows[i]) ? s : { ...s, rows: next } }) }, [around])

  /** Lets a field say what is wrong with it. The same column speaks up in every other row too: two rows with one extension are told together. */
  const settle = useCallback((id: number, fields: readonly Field[]) => {
    const { rows: now, findings: found } = latest.current
    const wrong = fields.filter((f) => found.get(id)?.[f])
    if (wrong.length) setOpen((o) => new Set([...o, ...now.flatMap((r) => wrong.filter((f) => found.get(r.id)?.[f]).map((f) => spot(r.id, f)))]))
    // An extension that was emptied is given the next free one again.
    if (fields.includes('extension') && now.some((r) => r.id === id && !r.auto && !r.extension)) {
      setState((s) => ({ ...s, rows: fill(s.rows.map((r) => (r.id === id ? { ...r, auto: true } : r)), latest.current.around) }))
    }
  }, [])

  // A click takes the focus out of a field before it is a click: what the field then says would push the button away from under the pointer. So it waits until
  // the click is over.
  const pointer = useRef(false)
  const waiting = useRef<(() => void)[]>([])
  useEffect(() => {
    const down = () => { pointer.current = true }
    const up = () => window.setTimeout(() => { pointer.current = false; waiting.current.splice(0).forEach((f) => f()) }, 0)
    window.addEventListener('pointerdown', down, true)
    window.addEventListener('pointerup', up, true)
    window.addEventListener('pointercancel', up, true)
    return () => {
      window.removeEventListener('pointerdown', down, true)
      window.removeEventListener('pointerup', up, true)
      window.removeEventListener('pointercancel', up, true)
    }
  }, [])
  const timer = useRef(0)
  useEffect(() => () => window.clearTimeout(timer.current), [])

  const act = useMemo(() => {
    const change = (fn: (s: State) => Partial<State>) => { setEmpty(false); setState((s) => { const next = { ...s, ...fn(s) }; return { ...next, rows: fill(next.rows, latest.current.around) } }) }
    /** An API refusal goes when its field is typed in; one about an extension or a direct number goes in every row, because the row it clashed with may be the one that changed. */
    const forgive = (id: number | null, field?: Field) => setRefused((m) => (m.size === 0 ? m : new Map([...m].flatMap(([k, f]): [number, Findings][] => {
      const rest = Object.fromEntries(Object.entries(f).filter(([x]) => x !== 'extension' && x !== 'direct' && !(k === id && x === field)))
      return Object.keys(rest).length ? [[k, rest]] : []
    }))))
    const add = () => {
      const row = newRow()
      change((s) => ({ rows: [...s.rows, row] }))
      setPlace({ id: row.id, field: 'name' })
    }
    return {
      edit(id: number, field: Field, value: string) {
        if (!latest.current.findings.get(id)?.[field]) setOpen((o) => { if (!o.has(spot(id, field))) return o; const next = new Set(o); next.delete(spot(id, field)); return next })
        change((s) => {
          const undo = s.undo.filter((u) => 'row' in u)            // a paste is taken back whole, so not once its rows have been worked on
          return { undo, news: undo[undo.length - 1]?.say ?? '', rows: s.rows.map((r) => (r.id !== id ? r : { ...r, [field]: value, ...(field === 'extension' ? { auto: false } : {}) })) }
        })
        forgive(id, field)
        window.clearTimeout(timer.current)
        timer.current = window.setTimeout(() => settle(id, [field]), PAUSE_MS)
      },
      leave(id: number, fields: readonly Field[]) {
        if (pointer.current) waiting.current.push(() => settle(id, fields))
        else settle(id, fields)
      },
      add,
      /** On to the next person: the row below, or a new one under the last. False when this is the last row and nobody is in it yet. */
      next(id: number): boolean {
        const { rows: now } = latest.current
        const i = now.findIndex((r) => r.id === id)
        if (i < now.length - 1) { setPlace({ id: now[i + 1].id, field: 'name' }); return true }
        if (isBlank(now[i]) || now.length >= max) return false
        add()
        return true
      },
      /** Tab in the last field: only under the last row, so everything after the table stays within the keyboard's reach. */
      tab(id: number): boolean { return latest.current.rows[latest.current.rows.length - 1].id === id && act.next(id) },
      remove(id: number) {
        const { rows: now } = latest.current
        const at = now.findIndex((r) => r.id === id)
        const row = now[at]
        const left = now.filter((r) => r.id !== id)
        if (!left.length) left.push(newRow())
        const undo: Undo[] = isBlank(row) ? [] : [{ row, at, say: `${whose(row, at)} removed.` }]
        change((s) => ({ rows: left, undo: [...s.undo.filter((u) => 'row' in u), ...undo], news: undo[0]?.say ?? s.news }))
        forgive(null)
        const near = left[Math.min(at, left.length - 1)]
        setPlace({ id: near.id, field: left.length > 1 ? 'remove' : 'name' })
      },
      clear() {
        const fresh = blanks()
        const n = latest.current.rows.filter((r) => !isBlank(r)).length
        const say = `${plural(n, 'person', 'people')} removed.`
        change((s) => ({ rows: fresh, undo: n ? [{ rows: s.rows, over: s.over, say }] : [], news: n ? say : '', over: 0 }))
        setPlace({ id: fresh[0].id, field: 'name' })
      },
      undo() {
        change((s) => {
          const u = s.undo[s.undo.length - 1]
          const undo = s.undo.slice(0, -1)
          const back = 'row' in u ? [...s.rows.slice(0, u.at), u.row, ...s.rows.slice(u.at)] : u.rows
          return { rows: back, undo, ...('row' in u ? {} : { over: u.over }), news: undo[undo.length - 1]?.say ?? ('row' in u ? `${whose(u.row, u.at)} is back.` : 'That was undone.') }
        })
      },
      /** A paste into a field: true when it filled the table, false when it is one value for this field. */
      paste(id: number, field: Field, text: string): boolean {
        const { rows: now, around: a } = latest.current
        const p = readPaste(text, field, FIELDS.filter((f) => f !== 'direct' || a.numbers !== null))
        if (!p) return false
        if (!p.lines.length) { setState((s) => ({ ...s, news: 'Only the column names were pasted. Copy the rows under them too.' })); return true }
        const { rows: next, over } = applyPaste(now, now.findIndex((r) => r.id === id), p, a.sites, max)
        const say = [`${plural(p.lines.length - over, 'row')} pasted.`, p.left.length && `Not used: ${p.left.join(', ')}.`,
          p.noDirect && 'Give people their direct numbers under Users, once the phone system is set up.'].filter(Boolean).join(' ')
        change((s) => ({ rows: next, undo: [{ rows: now, over: s.over, say }], news: say, over }))
        forgive(null)
        setOpen(new Set(next.flatMap((r) => FIELDS.map((f) => spot(r.id, f)))))
        return true
      },
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [max, settle])

  const wrongIn = (f: Findings | undefined, id: number, all = false): Field[] => FIELDS.filter((x) => f?.[x] && !f[x]!.note && (all || open.has(spot(id, x))))
  const go = (found: ReadonlyMap<number, Findings>): boolean => {
    const row = rows.find((r) => wrongIn(found.get(r.id), r.id, true).length)
    setOpen(new Set(rows.flatMap((r) => FIELDS.map((f) => spot(r.id, f)))))
    if (row) setPlace({ id: row.id, field: wrongIn(found.get(row.id), row.id, true)[0] })
    return !row
  }
  const count = rows.filter((r) => !isBlank(r)).length
  return {
    ...state, max, around, open, findings, act, count, empty, place,
    /** Rows with something wrong that is already shown. */
    wrong: rows.filter((r) => wrongIn(findings.get(r.id), r.id).length).length,
    /** Whether the people may be sent. If not, everything wrong is shown and the keyboard goes to the first of it. */
    ready(): boolean {
      if (count) return go(findings)
      setEmpty(true)
      setPlace({ id: rows[0].id, field: 'name' })
      return false
    },
    /** The people as the API reads them. What is sent keeps its extension from here on: if the answer is lost on its way back they may be in already, and after a
     *  reload a suggestion that moved on would add them a second time. */
    text() {
      setState((s) => (s.rows.some((r) => r.auto && !isBlank(r)) ? { ...s, rows: s.rows.map((r) => (r.auto && !isBlank(r) ? { ...r, auto: false } : r)) } : s))
      return toText(rows)
    },
    /** Whether they are all in this phone system: a save whose answer was lost got through after all. */
    allIn: (d: Draft) => allIn(rows, d),
    /** The API refused rows (`strict`): each error beside its field. */
    refuse(answer: Pick<ImportRow, 'errors' | 'problems'>[], ids: number[]) { const f = serverFindings(answer, ids); setRefused(f); go(f) },
    forget: () => forgetKept(key),
  }
}

/** The dialog's main button. While rows need attention it says how many, and goes to the first; `words` says what it does once they are right. */
export function PeopleButton({ people, busy, words, onSend }: { people: People; busy: boolean; words: (n: number) => string; onSend: () => void }) {
  const { wrong, count } = people
  return (
    <button type="button" className="ph-btn" aria-disabled={busy} onClick={() => { if (!busy && people.ready()) onSend() }}>
      {wrong ? `Fix ${wrong === 1 ? '1 row that needs' : `${wrong} rows that need`} attention` : words(count)}
    </button>
  )
}

/** `error`: why sending them failed, when no row is to blame; it stands with the buttons, which stay in sight in a long table. `busy`: they are being sent, and what
 *  was typed meanwhile would not be among them, so nothing can be. */
export function PeopleTable({ people, busy = false, error, label = 'People' }: { people: People; busy?: boolean; error?: string | null; label?: string }) {
  const uid = useId()
  const { rows, around, open, findings, act, undo, news, over, count, empty, place, max } = people
  const { sites, numbers } = around
  // A direct number and a site are asked for only where there is a choice, or where a paste brought one that has to be put right.
  const direct = numbers !== null && (numbers.length > 0 || rows.some((r) => r.direct))
  const site = sites.length > 1 || rows.some((r) => r.site && !sites.some((s) => s.id === r.site))
  const fields = useMemo(() => FIELDS.filter((f) => (f === 'direct' ? direct : f === 'site' ? site : true)), [direct, site])
  const shown = useMemo(() => new Map(rows.map((r) => {
    const f = findings.get(r.id)
    return [r.id, f ? Object.fromEntries(Object.entries(f).filter(([k]) => open.has(spot(r.id, k as Field)))) as Findings : NOTHING]
  })), [rows, findings, open])

  // Coming here from the step before leaves the keyboard nowhere (its button is gone): it goes to the first row to fill in.
  useEffect(() => {
    if (document.activeElement && document.activeElement !== document.body) return
    document.getElementById(`${uid}-${(rows.find(isBlank) ?? rows[0]).id}-name`)?.focus()
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const seen = useRef(place)          // where the keyboard was sent before this table was shown is old news
  useLayoutEffect(() => {
    if (busy || !place || place === seen.current) return
    seen.current = place
    const el = document.getElementById(`${uid}-${place.id}-${place.field}`)
    el?.focus()
    if (el instanceof HTMLInputElement) el.select()
  }, [place, uid, busy])

  return (
    <fieldset className="pv-people-entry" disabled={busy}>
      <p className="ph-hint" id={`${uid}-how`}><span className="pv-people-keys">Press Enter to go to the next person. </span>You can paste rows from Excel or Google Sheets into the table.</p>
      <table role="table" className={`ph-table pv-people-table${fields.length > 3 ? ' pv-people-wide' : ''}`} aria-label={label} aria-describedby={`${uid}-how`}>
        <thead role="rowgroup">
          <tr role="row">
            <th role="columnheader" scope="col"><span className="ph-sr-only">Row</span></th>
            {fields.map((f) => <th key={f} role="columnheader" scope="col" className={`pv-people-${f}`}>{LABEL[f]}{f === 'email' && <span className="pv-people-optional"> (optional)</span>}</th>)}
            <th role="columnheader" scope="col"><span className="ph-sr-only">Remove</span></th>
          </tr>
        </thead>
        <tbody role="rowgroup">
          {rows.map((r, i) => <PersonRow key={r.id} uid={uid} row={r} n={i + 1} shown={shown.get(r.id)!} fields={fields} sites={sites} numbers={numbers ?? NONE} site={around.site} act={act} />)}
        </tbody>
      </table>
      <div className="pv-people-foot">
        <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" disabled={rows.length >= max} onClick={act.add}>Add a person</button>
        {count > 1 && <button type="button" className="ph-btn ph-btn-ghost ph-btn-sm" onClick={act.clear}>Clear the table</button>}
        <span className="pv-people-news"><span role="status">{news}</span>
          {undo.length > 0 && <> <button type="button" className="ph-link-button" onClick={act.undo}>Undo</button></>}</span>
        {over > 0 && <p className="pv-people-note" role="status">{`${over === 1 ? 'The last row you pasted is' : `The last ${over} rows you pasted are`} not in the table: it holds ${max}. ` +
          'Add these first, then the rest under Users, Import users.'}</p>}
        <ErrorText>{empty ? 'Add at least one person.' : error}</ErrorText>
      </div>
      <Spoken rows={rows} shown={shown} />
    </fieldset>
  )
}
const NOTHING: Findings = {}
const NONE: string[] = []

/** Tells a screen reader what a field turned out to have wrong, once the person has moved on from it: one message in full, several as a number. */
function Spoken({ rows, shown }: { rows: Row[]; shown: ReadonlyMap<number, Findings> }) {
  const [text, setText] = useState('')
  const before = useRef<ReadonlySet<string>>(new Set())
  useEffect(() => {
    const all = rows.flatMap((r, i) => FIELDS.flatMap((f) => { const x = shown.get(r.id)?.[f]; return x ? [{ row: i, note: x.note, said: `Row ${i + 1}, ${LABEL[f].toLowerCase()}: ${x.text}` }] : [] }))
    const wrong = new Set(all.filter((x) => !x.note).map((x) => x.row)).size
    const fresh = all.filter((x) => !before.current.has(x.said))
    before.current = new Set(all.map((x) => x.said))
    if (!all.length) setText('')
    else if (fresh.length) setText(fresh.length === 1 || !wrong ? fresh[0].said : `${wrong} rows need attention.`)
  }, [rows, shown])
  return <p className="ph-sr-only" role="status">{text}</p>
}

type Act = People['act']
interface RowProps { uid: string; row: Row; n: number; shown: Findings; fields: Field[]; sites: Site[]; numbers: string[]; site: string; act: Act }
const sameFindings = (a: Findings, b: Findings) => a === b || FIELDS.every((f) => a[f]?.text === b[f]?.text)
/** One person. Drawn again only when something in the row changed, so a key press in a table of a hundred draws one row. */
const PersonRow = memo(function PersonRow({ uid, row, n, shown, fields, sites, numbers, site, act }: RowProps) {
  const end = fields[fields.length - 1]
  const at = (f: Field | 'remove') => `${uid}-${row.id}-${f}`
  const on = (f: Field) => ({
    id: at(f), className: `ph-input${f === 'extension' && isBlank(row) ? ' pv-people-auto' : ''}`, 'aria-label': `${LABEL[f]}, row ${n}`, 'aria-invalid': (!!shown[f] && !shown[f]!.note) || undefined,
    'aria-describedby': shown[f] ? `${at(f)}-said` : undefined, 'data-field': f,
    onChange: (e: { target: { value: string } }) => act.edit(row.id, f, f === 'extension' ? e.target.value.replace(/\D/g, '') : e.target.value),
    onPaste: (e: ClipboardEvent) => { if (act.paste(row.id, f, e.clipboardData.getData('text'))) e.preventDefault() },
    onKeyDown: (e: KeyboardEvent) => {
      if (e.nativeEvent.isComposing) return
      if (e.key === 'Enter') { e.preventDefault(); act.next(row.id) }
      else if (e.key === 'Tab' && !e.shiftKey && f === end && act.tab(row.id)) e.preventDefault()
    },
  })
  const leave = (e: FocusEvent<HTMLElement>) => {
    const f = (e.target as HTMLElement).dataset.field as Field | undefined
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) act.leave(row.id, FIELDS)
    else if (f) act.leave(row.id, [f])
  }
  const field = (f: Field) => {
    switch (f) {
      case 'name': return <input {...on(f)} value={row.name} autoComplete="off" autoCapitalize="words" enterKeyHint="next" />
      case 'extension': return <input {...on(f)} value={row.extension} autoComplete="off" inputMode="numeric" enterKeyHint="next" />
      case 'email': return <input {...on(f)} value={row.email} autoComplete="off" inputMode="email" autoCapitalize="none" spellCheck={false} enterKeyHint="next" />
      case 'direct': return (
        <select {...on(f)} value={row.direct}>
          <option value="">Site’s number</option>
          {row.direct && !numbers.includes(row.direct) && <option value={row.direct}>{phone(row.direct)}</option>}
          {numbers.map((x) => <option key={x} value={x}>{phone(x)}</option>)}
        </select>)
      case 'site': return (
        <select {...on(f)} value={row.site || site}>
          {row.site && !sites.some((s) => s.id === row.site) && <option value={row.site}>{row.site}</option>}
          {sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>)
    }
  }
  return (
    <tr role="row" onBlur={leave}>
      <th role="rowheader" scope="row" className="pv-people-n">{n}</th>
      {fields.map((f) => (
        <td key={f} role="cell" className={`pv-people-${f}`} data-label={f === 'email' ? 'Email (optional)' : LABEL[f]}>
          {field(f)}
          {shown[f] && <small id={`${at(f)}-said`} className={shown[f]!.note ? 'pv-people-note' : 'ph-error'}>{shown[f]!.text}</small>}
        </td>
      ))}
      <td role="cell" className="pv-people-remove">
        <button type="button" id={at('remove')} className="ph-btn ph-btn-ghost ph-btn-sm" aria-label={`Remove ${row.name.trim() || `row ${n}`}`} onClick={() => act.remove(row.id)}>✕</button>
      </td>
    </tr>
  )
}, (a, b) => a.row === b.row && a.n === b.n && a.fields === b.fields && a.sites === b.sites && a.numbers === b.numbers && a.site === b.site && a.act === b.act && sameFindings(a.shown, b.shown))
