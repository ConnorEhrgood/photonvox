import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { NUMBER_TRANSFERS, type NumberCheck, type Transfer, type TransferRow } from '../api/transfers'
import type { PlatformOrganization } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { Find, FIND_FROM, matches } from '../components/Find'
import { NumberList } from '../components/NumberList'
import { goTo, Reason } from '../components/TransferBits'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { phone, plural } from '../lib/format'
import { dateWords, dayText, isOver, MOST_NUMBERS, NOTE_MOST, numbersOf, readNumbers, stateOf, unsure, words } from '../lib/transfers'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { PHOTON_ZONE } from '../lib/useZone'
import { NotForYou } from './Hubs'
import { LIST } from './Transfer'
import '../transfers.css'

const POLL_MS = 60_000

/** Platform, Transfers (docs/PORTING.md): every customer's numbers on their way from another provider, open ones first. */
export function TransfersPage() {
  const { me } = useAuth()
  return me?.features?.includes(NUMBER_TRANSFERS) ? <Transfers /> : <NotForYou as="h2" />
}

function Transfers() {
  const { api } = useAuth()
  const list = useLoad(() => api.get<TransferRow[]>(LIST), [api])
  usePolling(list.reload, POLL_MS, !!list.data?.some((r) => !isOver(r.state)))
  const [find, setFind] = useState('')
  const all = list.data ?? []
  const rows = all.filter((r) => matches(find, r.organization, r.first_number))
  const [open, over] = [rows.filter((r) => !isOver(r.state)), rows.filter((r) => isOver(r.state))]
  return (
    <>
      <PageHeader title="Transfers" as="h2"><Link className="ph-btn" to="new">Move numbers in</Link></PageHeader>
      <p className="ph-hint">Numbers customers bring from another provider. They stay in service there until the day they move.</p>
      {list.error && <><ErrorText>{list.data ? `This list couldn’t be read again: ${list.error}` : list.error}</ErrorText><button className="ph-btn ph-btn-secondary" onClick={() => void list.reload()}>Try again</button></>}
      {list.loading && !list.data && <Loading what="transfers" />}
      {list.data && all.length === 0 && <div className="ph-empty"><p>No transfers yet.</p><p className="ph-hint">“Move numbers in” starts one. Nothing reaches the old provider until you send it.</p></div>}
      {all.length >= FIND_FROM && <Find what="a customer or a number" value={find} onChange={setFind} />}
      {all.length > 0 && rows.length === 0 && <p className="ph-hint">Nothing matches “{find}”.</p>}
      {open.length > 0 && <Rows label="Open" rows={open} />}
      {over.length > 0 && <><h3>Moved or canceled</h3><Rows label="Moved or canceled" rows={over} /></>}
    </>
  )
}

function Rows({ label, rows }: { label: string; rows: TransferRow[] }) {
  return (
    <div className="ph-table-wrap">
      <table className="ph-table pv-table pv-tr-list" aria-label={label}>
        <thead><tr><th>Customer</th><th>Numbers</th><th>Where it stands</th><th>Day</th><th>Started</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td data-label="Customer" className="pv-who"><Link to={r.id}><strong>{r.organization}</strong></Link></td>
              <td data-label="Numbers">{r.count === 1 ? phone(r.first_number) : <>{r.count}<br /><small className="ph-hint">{phone(r.first_number)}, …</small></>}</td>
              <td data-label="Where it stands"><StatusBadge tone={stateOf(r.state).tone}>{stateOf(r.state).label}</StatusBadge>
                {r.canceled > 0 && r.state !== 'canceled' && <><br /><small>{r.canceled} {r.canceled === 1 ? 'stays' : 'stay'} with the old provider</small></>}
                {r.text && <><br /><small>{r.code ? <Reason listed problem={{ code: r.code, text: r.text }} /> : r.text}</small></>}</td>
              <td data-label="Day">{dayText(r, PHOTON_ZONE) ?? '—'}</td>
              <td data-label="Started">{dateWords(r.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** "Move numbers in": the customer, the numbers in any usual form, whether each can be moved, then a draft. Nothing is sent to anybody from here. */
export function NewTransferPage() {
  const { me } = useAuth()
  return me?.features?.includes(NUMBER_TRANSFERS) ? <NewTransfer /> : <NotForYou />
}

const NO_ANSWER = 'Telnyx gave no answer for this one. Check again.'

function NewTransfer() {
  const { api } = useAuth()
  const navigate = useNavigate()
  const orgs = useLoad(() => api.get<PlatformOrganization[]>('/platform/organizations'), [api])
  const [org, setOrg] = useState('')
  const [text, setText] = useState('')
  const [note, setNote] = useState('')
  const [known, setKnown] = useState<ReadonlyMap<string, NumberCheck>>(new Map())
  const [busy, setBusy] = useState<'' | 'checking' | 'starting'>('')
  const [error, setError] = useState<string | null>(null)
  const [lost, setLost] = useState(false)                     // the answer to "start" never came
  const lock = useRef(false)
  // The answer is below what was pressed: take the reader there.
  const [checks, setChecks] = useState(0)
  const found = useRef<HTMLHeadingElement>(null)
  useEffect(() => { if (checks) found.current?.focus() }, [checks])
  const { numbers, twice, unread } = useMemo(() => readNumbers(text), [text])
  const answers = numbers.map((n) => known.get(n))
  const bad = answers.filter((a): a is NumberCheck => !!a && !a.portable)
  const good = answers.filter((a) => a?.portable).map((a) => a!.number)
  const open = numbers.length - bad.length - good.length
  const once = async (what: 'checking' | 'starting', fn: () => Promise<void>) => {
    if (lock.current) return
    lock.current = true
    setBusy(what); setError(null); setLost(false)
    try { await fn() } catch (e) {
      setError(words(e))
      const why = numbersOf(e)
      if (why.length) setKnown((k) => new Map([...k, ...why.map((w): [string, NumberCheck] => [w.number, { ...w, portable: false }])]))
      setLost(what === 'starting' && unsure(e))
    } finally { lock.current = false; setBusy('') }
  }
  const check = () => once('checking', async () => {
    const all = new Map(known)
    // As many at a time as one transfer holds.
    for (let i = 0; i < numbers.length; i += MOST_NUMBERS) {
      const part = numbers.slice(i, i + MOST_NUMBERS)
      const got = new Map((await api.post<NumberCheck[]>(`${LIST}/check`, { numbers: part })).map((c) => [c.number, c]))
      for (const n of part) all.set(n, got.get(n) ?? { number: n, portable: false, reason: NO_ANSWER })
      setKnown(new Map(all))
    }
    setChecks((n) => n + 1)
  })
  const start = () => once('starting', async () => {
    const t = await api.post<Transfer>(LIST, { tenant_id: org, numbers, note: note.trim() })
    navigate(`${LIST}/${t.id}`, { replace: true })
  })
  const why = !org ? 'Choose the customer first.' : !numbers.length ? 'Paste the numbers first.' : bad.length ? 'Leave out the numbers that can’t be moved.' : open ? 'Check the numbers first.'
    : unread.length ? 'Correct what couldn’t be read, or take it out.' : numbers.length > MOST_NUMBERS ? `One transfer holds ${MOST_NUMBERS} numbers. Start this one with ${MOST_NUMBERS} of them, and another for the rest.` : null
  return (
    <div className="pv-tr">
      <PageHeader title="Move numbers in"><Link className="ph-btn ph-btn-secondary" to={LIST}>All transfers</Link></PageHeader>
      <p>This starts a draft. Nothing reaches the old provider, and nothing moves, until the transfer is sent.</p>
      <section className="ph-card">
        <div className="ph-field"><label htmlFor="pv-new-org">Customer</label>
          <select id="pv-new-org" className="ph-input" value={org} onChange={(e) => setOrg(e.target.value)}>
            <option value="">{orgs.data ? 'Choose…' : 'Loading…'}</option>
            {(orgs.data ?? []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select></div>
        {orgs.error && <><ErrorText>The customers couldn’t be read: {orgs.error}</ErrorText><button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void orgs.reload()}>Try again</button></>}
        <div className="ph-field"><label htmlFor="pv-new-numbers">Numbers</label>
          <textarea id="pv-new-numbers" className="ph-input" rows={6} value={text} placeholder={'(724) 555-0142\n724-555-0143'} spellCheck={false} disabled={busy !== ''} aria-describedby="pv-new-numbers-hint" onChange={(e) => setText(e.target.value)} />
          <small className="ph-hint" id="pv-new-numbers-hint">Paste them as they are: from an email, a bill or a spreadsheet. US local numbers only, {MOST_NUMBERS} at most.</small></div>
        <p role="status" className="ph-hint">{numbers.length > 0 && `${plural(numbers.length, 'number')} read.`}{twice > 0 && ` ${twice === 1 ? 'One was' : `${twice} were`} there twice.`}</p>
        {unread.length > 0 && (
          <div className="ph-error"><p>Not read as a number. Write each one out, with its area code:</p><ul className="pv-tr-open">{unread.slice(0, 10).map((u, i) => <li key={i}>{u.slice(0, 80)}</li>)}</ul>{unread.length > 10 && <p>And {unread.length - 10} more.</p>}</div>
        )}
        <div className="ph-actions pv-tr-save">
          <button type="button" className="ph-btn ph-btn-secondary" disabled={!numbers.length || busy !== ''} onClick={() => void check()}>{busy === 'checking' ? 'Asking Telnyx…' : good.length + bad.length > 0 && !open ? 'Check again' : 'Check whether they can be moved'}</button>
        </div>
      </section>
      {(good.length > 0 || bad.length > 0) && (
        <section className="ph-card" aria-labelledby="pv-new-found">
          <h2 id="pv-new-found" tabIndex={-1} ref={found}>{bad.length === 0 ? (open ? `${plural(good.length, 'number')} can be moved` : numbers.length === 1 ? 'It can be moved' : `All ${numbers.length} can be moved`) : `${bad.length} of ${numbers.length} can’t be moved`}</h2>
          {bad.length > 0 && (
            <>
              <ul className="pv-plain pv-tr-bad">{bad.map((b) => <li key={b.number}><strong>{phone(b.number)}</strong> <StatusBadge tone="error">Can’t be moved</StatusBadge> <span>{b.reason || 'Telnyx gives no reason.'}</span></li>)}</ul>
              <button type="button" className="ph-btn ph-btn-secondary" disabled={busy !== ''} onClick={() => { setText([...numbers.filter((n) => known.get(n)?.portable !== false).map(phone), ...unread].join('\n')); goTo('pv-new-numbers') }}>{bad.length === 1 ? 'Leave it out' : `Leave these ${bad.length} out`}</button>
            </>
          )}
          {good.length > 0 && <><p><StatusBadge tone="ok">Can be moved</StatusBadge></p><NumberList numbers={good} /></>}
          {open > 0 && <p className="ph-hint">{open === 1 ? 'One number isn’t' : `${open} numbers aren’t`} checked yet.</p>}
        </section>
      )}
      <section className="ph-card">
        <div className="ph-field pv-tr-first"><label htmlFor="pv-new-note">Note for Photon’s staff (optional)</label>
          <input id="pv-new-note" className="ph-input" maxLength={NOTE_MOST} autoComplete="off" value={note} onChange={(e) => setNote(e.target.value)} /></div>
        <ErrorText>{error}</ErrorText>
        {lost && <p>It may have been started all the same. <Link to={LIST}>Look at the list</Link> before you try again.</p>}
        <div className="pv-tr-act">
          <button type="button" className="ph-btn" disabled={why !== null || busy !== ''} aria-describedby={why ? 'pv-new-why' : undefined} onClick={() => void start()}>{busy === 'starting' ? 'Starting…' : 'Start the transfer'}</button>
          {why && <span className="ph-hint" id="pv-new-why">{why}</span>}
        </div>
      </section>
    </div>
  )
}
