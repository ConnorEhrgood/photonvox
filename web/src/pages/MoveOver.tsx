import { Fragment, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import { ErrorText, Loading, PageHeader } from '../components/ui'
import { phone } from '../lib/format'
import { counted, readFiles, several, templateCsv, type FileFinding, type FileReview, type Level, type Offered, type TemplateTable, type TextFile } from '../lib/moveover'
import { useLoad } from '../lib/useLoad'

const SAID: Record<Level, { title: string; hint: string }> = {
  error: { title: 'To fix', hint: 'Correct these in the files, then choose the files again. Nothing goes into the draft until this list is empty.' },
  gap: { title: 'What PhotonVox can’t do', hint: 'Each line says what comes instead. Talk these through with the customer.' },
  note: { title: 'Good to know', hint: '' },
}

/** So many names are read at a glance; more are folded. */
const FEW = 12

/** Moving a customer over (docs/MOVE-OVER.md): the files of the template are checked, every problem with its line, and put into the draft by a person who looked at
 *  the result. Nothing here publishes. Reached from the Overview, only where the API offers it. */
export function MoveOverPage() {
  const { api } = useAuth()
  const { current } = useTenant()
  const at = useOrgPath()
  const base = `/tenants/${current!.id}/move-over`
  const offered = useLoad(() => api.get<Offered>(base), [api, base])
  const [files, setFiles] = useState<TextFile[]>([])
  const [review, setReview] = useState<FileReview | null>(null)
  const [busy, setBusy] = useState<'' | 'checking' | 'saving'>('')
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const result = useRef<HTMLHeadingElement>(null)
  const seq = useRef(0)

  // The answer is below what was clicked: take the reader there.
  useEffect(() => { if (review || done) result.current?.focus() }, [review, done])

  const run = async (what: 'checking' | 'saving', fn: (mine: () => boolean) => Promise<void>) => {
    const id = ++seq.current
    const mine = () => id === seq.current
    setBusy(what); setError(null)
    try { await fn(mine) } catch (e) { if (mine()) setError(e instanceof Error ? e.message : String(e)) } finally { if (mine()) setBusy('') }
  }
  const check = (list: TextFile[]) => api.post<FileReview>(`${base}/check`, { source: 'template', files: list })
  const choose = (chosen: File[]) => run('checking', async (mine) => {
    setReview(null); setDone(null)
    const list = await readFiles(chosen)
    if (mine()) setFiles(list)
    const r = await check(list)
    if (mine()) setReview(r)
  })
  const putIn = () => run('saving', async (mine) => {
    try {
      const r = await api.post<FileReview>(`${base}/draft`, { source: 'template', files, based_on: review!.draft_updated_at })
      if (mine()) { setDone(counted(r, 'new')); setReview(null) }
    } catch (e) {
      // Somebody changed the draft, or a number was given away, since the check: what is shown is out of date, so check again and say why.
      if (e instanceof ApiError && (e.data?.code === 'draft_changed' || e.data?.code === 'rows_need_attention') && mine()) {
        const again = await check(files)
        if (mine()) setReview(again)
      }
      throw e
    }
  })

  return (
    <>
      <PageHeader title="Read from a spreadsheet"><Link className="ph-btn ph-btn-secondary" to={at('/phone-system')}>Back to the phone system</Link></PageHeader>
      <p>For a customer who comes from another provider. The files are checked, then put into the draft. <strong>Nothing reaches the phones</strong> until somebody publishes.</p>
      <ErrorText>{offered.error}</ErrorText>
      {!offered.data && !offered.error && <Loading what="the template" />}
      {offered.data && (
        <>
          <section aria-labelledby="pv-mo-1">
            <h2 id="pv-mo-1">1. Fill in the template</h2>
            <p className="ph-hint">One file for each table. Leave out the ones you don’t need. Write over the examples, and save as “CSV UTF-8”.</p>
            <ul className="pv-plain pv-mo-files">{offered.data.tables.map((t) => <TemplateFile key={t.key} table={t} />)}</ul>
          </section>
          <section aria-labelledby="pv-mo-2">
            <h2 id="pv-mo-2">2. Check the files</h2>
            <div className="ph-field">
              <label htmlFor="pv-mo-choose">Files (all of them at once)</label>
              <input id="pv-mo-choose" type="file" multiple accept=".csv,.txt,text/csv,text/plain" className="ph-input" disabled={busy === 'saving'}
                onClick={(e) => { e.currentTarget.value = '' }}          // the same files, corrected, are a new choice
                onChange={(e) => { const chosen = [...(e.target.files ?? [])]; if (chosen.length) void choose(chosen) }} />
            </div>
            {files.length > 0 && <p className="ph-hint">Chosen: {files.map((f) => f.name).join(', ')}</p>}
            <p role="status">{busy === 'checking' ? 'Checking…' : ''}</p>
            <ErrorText>{error}</ErrorText>
          </section>
          {done !== null && (
            <section aria-labelledby="pv-mo-3">
              <h2 id="pv-mo-3" ref={result} tabIndex={-1}>In the draft</h2>
              <p>Added: {done}. Look at every page before you publish: <Link to={at('/users')}>Users</Link>, <Link to={at('/numbers')}>Numbers</Link>, <Link to={at('/call-flows')}>Call flows</Link>{' '}
                and <Link to={at('/sites')}>Sites</Link>.</p>
            </section>
          )}
          {review && (
            <section aria-labelledby="pv-mo-3">
              <h2 id="pv-mo-3" ref={result} tabIndex={-1}>3. {review.right ? 'Look it through' : `${review.found.error} ${review.found.error === 1 ? 'thing' : 'things'} to fix`}</h2>
              <Review r={review} />
              {review.right && (review.new > 0
                ? <button className="ph-btn" disabled={busy !== ''} onClick={() => void putIn()}>{busy === 'saving' ? 'Saving…' : 'Put it into the draft'}</button>
                : <p>Everything in these files that can go into the draft is there already.</p>)}
            </section>
          )}
        </>
      )}
    </>
  )
}

function TemplateFile({ table }: { table: TemplateTable }) {
  const name = `${table.key}.csv`
  const download = () => {
    const url = URL.createObjectURL(new Blob([templateCsv(table)], { type: 'text/csv;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url; a.download = name
    a.click()
    URL.revokeObjectURL(url)
  }
  return (
    <li>
      <details>
        <summary><strong>{table.title}</strong> <span className="ph-hint">{table.about}</span></summary>
        <dl className="ph-kv">
          {table.columns.map((c) => <Fragment key={c.title}><dt>{c.title}</dt><dd>{c.help || '—'}{c.needed && <span className="ph-hint"> (the column must be there)</span>}</dd></Fragment>)}
        </dl>
      </details>
      <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={download} aria-label={`Download ${name}`}>Download</button>
    </li>
  )
}

function Review({ r }: { r: FileReview }) {
  const [there, kept] = [counted(r, 'there'), counted(r, 'kept')]
  const findings = (['error', 'gap', 'note'] as const).map((level) => <Findings key={level} level={level} found={r.findings.filter((f) => f.level === level)} all={r.found[level]} />)
  if (!r.right) return findings          // what would go in is only half of it until the mistakes are out
  return (
    <>
      {findings}
      {r.added.length > 0 && (
        <>
          <h3>Goes into the draft</h3>
          {there && <p className="ph-hint">Look at the names. Somebody or something you don’t expect here was taken out of the draft, or given another name or extension, since these files were written.</p>}
          <ul className="pv-plain">
            {r.added.map(({ table, names }) => (
              <li key={table}>
                {names.length <= FEW ? <>{several(table, names.length)}: <span className="ph-hint">{names.join(', ')}</span></>
                  : <details><summary>{several(table, names.length)}</summary> <span className="ph-hint">{names.join(', ')}</span></details>}
              </li>
            ))}
          </ul>
        </>
      )}
      {there && <p className="ph-hint">In the draft already: {there}.</p>}
      {kept && <p className="ph-hint">Different in the draft, and left as they are there: {kept}.</p>}
      {r.addresses.length > 0 && (
        <>
          <h3>New 911 addresses</h3>
          <p className="ph-hint">Photon checks each one before the site can have phones.</p>
          <ul className="pv-plain">{r.addresses.map((a) => <li key={a.site}>{a.site}: {a.address}</li>)}</ul>
        </>
      )}
      {r.waiting.length > 0 && (
        <>
          <h3>Numbers that wait</h3>
          <p className="ph-hint">Photon doesn’t hold these for this customer yet. On the day they move, choose the same files again and they go in.</p>
          <div className="ph-table-wrap">
            <table className="ph-table pv-table">
              <thead><tr><th>Number</th><th>Will ring</th><th>Direct number of</th></tr></thead>
              <tbody>{r.waiting.map((w) => <tr key={w.number}><td data-label="Number">{phone(w.number)}</td><td data-label="Will ring">{w.rings}</td><td data-label="Direct number of">{w.person}</td></tr>)}</tbody>
            </table>
          </div>
        </>
      )}
      {r.phones.length > 0 && (
        <>
          <h3>Phones</h3>
          <p className="ph-hint">For the person who adds them on the Phones page. Nothing was sent to a phone.</p>
          <div className="ph-table-wrap">
            <table className="ph-table pv-table">
              <thead><tr><th>Person</th><th>Extension</th><th>Model</th><th>MAC</th><th>Site</th></tr></thead>
              <tbody>
                {r.phones.map((p) => (
                  <tr key={p.mac}>
                    <td data-label="Person" className="pv-who">{p.name || 'Nobody yet'}</td><td data-label="Extension">{p.extension}</td>
                    <td data-label="Model">{p.model}{p.keep ? ' (stays)' : ''}</td><td data-label="MAC">{p.mac}</td><td data-label="Site">{p.site}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {([['Still to do before it can be published', r.before_publishing], ['About this draft', r.worth_knowing]] as const).map(([title, list]) => list.length > 0 && (
        <Fragment key={title}>
          <h3>{title}</h3>
          <ul className="pv-plain">{list.map((p) => <li key={`${p.path} ${p.code}`}>{p.message} <span className="ph-hint">{p.path}</span></li>)}</ul>
        </Fragment>
      ))}
    </>
  )
}

function Findings({ level, found, all }: { level: Level; found: FileFinding[]; all: number }) {
  if (!all) return null
  return (
    <section aria-label={SAID[level].title}>
      <h3>{SAID[level].title}</h3>
      {SAID[level].hint && <p className="ph-hint">{SAID[level].hint}</p>}
      <div className="ph-table-wrap">
        <table className="ph-table pv-table">
          <thead><tr><th>File</th><th>Line</th><th>What</th></tr></thead>
          <tbody>
            {found.map((f, i) => (
              <tr key={i}>
                <td data-label="File">{f.file || 'All files'}</td><td data-label="Line">{f.line || ''}</td>
                <td data-label="What">{f.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {all > found.length && <p className="ph-hint">And {all - found.length} more. Fix these first, then check again.</p>}
    </section>
  )
}
