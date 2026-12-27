import { useRef, useState, type DragEvent, type ReactNode } from 'react'
import type { Paper, PaperKind } from '../api/transfers'
import { plural } from '../lib/format'
import { dateWords, fileProblem, idOf, PAPER_RULE, PAPER_TYPES, shortName, sizeWords, today, unsure, waitsForUs } from '../lib/transfers'
import { type Desk, Outcome, problemsAt, Refusals } from './TransferBits'

/** Saves a file the API gives out under a name of its own. */
async function download(desk: Desk, path: string, name: string): Promise<void> {
  const url = await desk.api.blobUrl(path)
  const a = document.createElement('a')
  a.href = url; a.download = name
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)          // some browsers fetch it a moment after the click
}

/** Step 3: the letter the customer signs, and the bill that shows the numbers are theirs. */
export function TransferPapers({ desk }: { desk: Desk }) {
  const { t, one, edits } = desk
  const base = `/platform/transfers/${t.id}`
  const unsaved = edits.changed.some((k) => k !== 'day' && k !== 'note')
  const waiting = t.orders.filter(waitsForUs)                    // one that is under way takes no paper any more
  const parts = waiting.length > 1 ? waiting : []
  const letter = (order?: string, n = 0) => one.run('download', async () => { await download(desk, `${base}/letter${order ? `?order=${order}` : ''}`, `letter-to-sign${n ? `-${n}` : ''}.pdf`); return null })
  const { letter: signed, bill } = t.papers
  const open = t.can.edit
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-papers">
      <h2 id="pv-tr-h-papers">3. Papers</h2>
      <div className="pv-tr-papers">
        <PaperBox desk={desk} kind="letter" title="Letter to the old provider" date="When was it signed?" needsDate
          about={signed && <>
            {signed.signed_on && <> Signed {dateWords(signed.signed_on)}.</>} <Age paper={signed} open={open} again="Upload one with a new signature." />
          </>}
          more={signed && <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" disabled={one.busy !== null}
            onClick={() => void one.run('letter', async () => { await download(desk, `${base}/papers/letter`, signed.name); return null })}>Download the signed letter</button>}>
          <p>With this letter the customer allows the move. It is filled in already, from the record above. The person who may sign signs and dates it.</p>
          {parts.length > 0 && <p className="ph-hint">{parts.length < t.orders.length ? `${parts.length} parts of this transfer still have to be sent` : `Telnyx made ${parts.length} parts of this transfer`}, each with a letter of its own. The customer signs all of them. Upload them as one file.</p>}
          <div className="ph-actions">
            {(parts.length ? parts : [null]).map((o, i) => (
              <button key={o?.id ?? ''} type="button" className="ph-btn ph-btn-secondary" disabled={unsaved || one.busy !== null} aria-describedby={unsaved ? 'pv-tr-letter-why' : undefined}
                onClick={() => void letter(o?.id ?? (t.orders.length > 1 ? waiting[0]?.id : undefined), o ? i + 1 : 0)}>{one.busy === 'download' ? 'Getting it…' : o ? `Letter ${i + 1} (${plural(o.count, 'number')})` : 'Download the letter to sign'}</button>
            ))}
            {unsaved && <span className="ph-hint" id="pv-tr-letter-why">Save the record first, so that it is in the letter.</span>}
          </div>
          <Outcome one={one} place="download" />
        </PaperBox>
        <PaperBox desk={desk} kind="bill" title="Latest bill" date="Date of the bill (if you know it)"
          about={bill && <>{bill.signed_on && <> From {dateWords(bill.signed_on)}.</>} <Age paper={bill} open={open} again="Upload a newer one." /> Telnyx has it. PhotonVox keeps no copy.</>}>
          <p>From the old provider, not older than 30 days, with the numbers on it. If they are on another page, put both pages into one PDF.</p>
        </PaperBox>
      </div>
    </section>
  )
}

/** A paper is good for so many days: until when it has to be sent, or that it is too late. */
function Age({ paper, open, again }: { paper: Paper; open: boolean; again: string }) {
  if (!open || !paper.too_old_on) return null
  return paper.too_old_on <= today() ? <strong className="pv-problem-error">It is too old to send now. {again}</strong> : <>Send it before {dateWords(paper.too_old_on)}: then it is too old.</>
}

/** One paper: what is there, what was refused about it, and a place to drop or choose a file. The file and its date stay until it is uploaded. */
function PaperBox({ desk, kind, title, date, needsDate = false, about, more, children }: {
  desk: Desk; kind: PaperKind; title: string; date: string; needsDate?: boolean; about?: ReactNode; more?: ReactNode; children: ReactNode
}) {
  const { t, one } = desk
  const has = t.papers[kind]
  const id = idOf(`papers.${kind}`)
  const refused = problemsAt(t, { paper: kind })
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [day, setDay] = useState('')
  const [wrong, setWrong] = useState<string | null>(null)
  const [over, setOver] = useState(false)
  const busy = one.busy === kind
  const choose = (list: FileList | File[] | null) => {
    const files = [...(list ?? [])]
    if (!files.length || busy) return
    one.hush()
    const why = files.length > 1 ? 'One file at a time. Put the pages into one PDF.' : fileProblem(files[0])
    setWrong(why)
    if (!why) setFile(files[0])          // a wrong choice leaves the right one before it alone
  }
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); choose(e.dataTransfer.files) }
  const upload = () => one.run(kind, async () => {
    setWrong(null)
    const before = has?.uploaded_at
    let after
    try {
      after = await desk.change((p) => desk.api.upload(`${p}/papers/${kind}?name=${encodeURIComponent(shortName(file!.name))}${day ? `&signed_on=${day}` : ''}`, file!))
    } catch (e) {
      const now = unsure(e) ? await desk.look() : null          // the answer was lost, not the file
      if (!now?.papers[kind] || now.papers[kind].uploaded_at === before) throw e
      after = now
    }
    setFile(null); setDay('')
    return after?.error ? { bad: true, text: `Uploaded here, but Telnyx didn’t take it: ${after.error}` } : 'Uploaded.'
  })
  const late = needsDate && !!day && day > today()
  const ready = !!file && (!needsDate || !!day) && !late
  return (
    <div className="pv-tr-paper" role="group" aria-labelledby={id}>
      <h3 id={id} tabIndex={-1}>{title}</h3>
      {t.can.edit && children}
      {!has && !t.can.edit && <p className="ph-hint">None.</p>}
      {has && <p className="pv-tr-has"><strong>{has.name}</strong> <span className="ph-hint">{sizeWords(has.size)}, uploaded {dateWords(has.uploaded_at)}.{about}</span></p>}
      {more && <div className="ph-actions">{more}</div>}
      <Refusals id={`${id}-refused`} list={refused} />
      {t.can.edit && (
        <div className={`pv-tr-drop${over ? ' pv-tr-over' : ''}`} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={drop} data-testid={`drop-${kind}`}>
          <p id={`${id}-rule`}>{file ? <><strong>{file.name}</strong> <span className="ph-hint">{sizeWords(file.size)}</span></> : <>Drop the file here, or choose it. <span className="ph-hint">{PAPER_RULE}</span></>}</p>
          <input ref={input} type="file" hidden accept={PAPER_TYPES} aria-label={`${title}: the file`} onClick={(e) => { e.currentTarget.value = '' }} onChange={(e) => choose(e.target.files)} />
          <button type="button" className="ph-btn ph-btn-secondary" disabled={busy} aria-describedby={`${id}-rule`} aria-label={`${file ? 'Choose another file' : 'Choose a file'}: ${title}`} onClick={() => input.current?.click()}>
            {file ? 'Choose another file' : 'Choose a file'}</button>
          {wrong && <p className="ph-error" role="alert">{wrong}</p>}
          {file && (
            <div className="pv-tr-send-paper">
              <div className="ph-field"><label htmlFor={`${id}-date`}>{date}</label>
                <input id={`${id}-date`} type="date" className="ph-input" max={today()} value={day} onChange={(e) => setDay(e.target.value)} aria-invalid={late || undefined} aria-describedby={late ? `${id}-late` : undefined} /></div>
              {late && <p className="ph-error" id={`${id}-late`}>This day is still to come. Write the date on the letter.</p>}
              <div className="ph-actions">
                <button type="button" className="ph-btn" disabled={!ready || one.busy !== null} aria-label={busy ? undefined : `${has ? 'Replace' : 'Upload'}: ${title}`} onClick={() => void upload()}>{busy ? 'Uploading…' : has ? 'Replace the one that is there' : 'Upload'}</button>
                {!busy && <button type="button" className="ph-btn ph-btn-ghost" aria-label={`Leave it: ${title}`} onClick={() => { setFile(null); setWrong(null) }}>Leave it</button>}
              </div>
            </div>
          )}
        </div>
      )}
      <Outcome one={one} place={kind} />
    </div>
  )
}
