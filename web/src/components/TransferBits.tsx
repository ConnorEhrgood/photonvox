import type { ReactNode } from 'react'
import type { Api } from '../api/client'
import type { PaperKind, Transfer, TransferProblem } from '../api/transfers'
import { canTellAgain, idOf, LABEL, plainly, type FieldKey } from '../lib/transfers'
import type { Edits } from '../lib/useEdits'
import type { OneAtATime, useTransfer } from '../lib/useTransfer'
import { ErrorText } from './ui'

/** What the parts of a transfer's page share (pages/Transfer.tsx). */
export interface Desk {
  t: Transfer
  api: Api
  /** The time zone every day is shown in. */
  tz: string
  edits: Edits<FieldKey>
  one: OneAtATime
  look: ReturnType<typeof useTransfer>['look']
  change: ReturnType<typeof useTransfer>['change']
  /** A change of what is stored, based on the version it was made on: refused when somebody saved something since. */
  patch: (body: Record<string, unknown>, basedOn: string) => Promise<Transfer | null>
  /** Saves these fields, unless somebody else changed one of them meanwhile. */
  save: (place: string, keys: readonly FieldKey[]) => Promise<boolean>
}

/** Takes the reader, the keyboard and a screen reader to a place on the page. */
export function goTo(id: string): void {
  const el = document.getElementById(id)
  el?.focus({ preventScroll: true })
  el?.scrollIntoView?.({ block: 'center' })
}

/** The refusals that are corrected here. */
export function problemsAt(t: Transfer, at: { fix?: string; paper?: PaperKind }): TransferProblem[] {
  const all = t.orders.flatMap((o) => o.problems)
  return once(at.paper ? all.filter((p) => p.paper === at.paper) : all.filter((p) => !p.paper && !!p.fix && (p.fix === at.fix || (at.fix === 'holder.address' && p.fix.startsWith('holder.address.')))))
}
/** Two orders of one transfer are often refused for the same thing: it is said once. */
export const once = (list: TransferProblem[]): TransferProblem[] => list.filter((p, i) => list.findIndex((q) => q.code === p.code && q.text === p.text && q.fix === p.fix && q.paper === p.paper) === i)

/** Telnyx's own sentence, marked as such: its words are the trade's, not ours. */
export const Quoted = ({ text }: { text: string }) => <>Telnyx says: “{text}”</>

/** Why something was refused: in plain words where we have them, and always what Telnyx says. `listed`: not on the transfer's page, whose messages are what "below" means. */
export function Reason({ problem: { code, text }, listed = false }: { problem: Pick<TransferProblem, 'code' | 'text'>; listed?: boolean }) {
  const plain = listed ? plainly(code)?.replace(' below', '') : plainly(code)
  return plain ? <>{plain} <span className="ph-hint"><Quoted text={text} /></span></> : <Quoted text={text} />
}

/** What was refused, beside what has to be corrected. */
export function Refusals({ id, list }: { id: string; list: TransferProblem[] }) {
  if (!list.length) return null
  return <div id={id}>{list.map((p) => <p key={p.code + p.text} className="ph-error pv-tr-refused"><strong>Refused.</strong> <Reason problem={p} /></p>)}</div>
}

/** After a save that Telnyx didn't get: the API's own sentence, which mostly says already that it is saved here. */
export const savedOnlyHere = (error: string): { bad: true; text: string } => ({ bad: true, text: error.startsWith('Saved here') ? error : `Saved here. ${error}` })

/** Beside "Saved here, but not at Telnyx yet": says it to them once more. What came of it is said at `place`. */
export function TellAgain({ desk, place }: { desk: Desk; place: string }) {
  const { t, one, patch } = desk
  if (!canTellAgain(t)) return null
  const tell = () => one.run(place, async () => {
    const after = await patch({}, t.version)
    return after?.error ? savedOnlyHere(after.error) : 'Telnyx has it now.'
  })
  return <p><button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" disabled={one.busy !== null} onClick={() => void tell()}>Tell Telnyx again</button></p>
}

/** What came of the button that was pressed here. `stale`: something was typed since, so "Saved." isn't true of it any more. */
export function Outcome({ one, place, stale = false }: { one: OneAtATime; place: string; stale?: boolean }) {
  const mine = one.said?.place === place ? one.said : null
  return (
    <>
      <ErrorText>{mine?.bad && mine.text}</ErrorText>
      <p role="status" className="ph-hint pv-tr-news">{mine && !mine.bad && !stale ? mine.text : ''}</p>
    </>
  )
}

/** One field: its label, what it means on a bill, what was refused, and what somebody else wrote into it meanwhile. */
export function Field({ desk, k, label, hint, problem, refused, children }: {
  desk: Desk; k: FieldKey; label: string; hint?: ReactNode; problem?: string | null; refused?: TransferProblem[]; children: ReactNode
}) {
  const id = idOf(k)
  const theirs = desk.edits.theirs[k]
  return (
    <div className="ph-field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <small className="ph-hint" id={`${id}-hint`}>{hint}</small>}
      {problem && <small className="ph-error" id={`${id}-problem`}>{problem}</small>}
      {!!refused?.length && <Refusals id={`${id}-refused`} list={refused} />}
      {theirs !== undefined && <Theirs desk={desk} k={k} label={label} theirs={theirs} />}
    </div>
  )
}
/** What a field says about itself to a screen reader. */
export function about(desk: Desk, k: FieldKey, has: { hint?: boolean; problem?: string | null; refused?: TransferProblem[] }) {
  const id = idOf(k)
  const parts = [has.hint && `${id}-hint`, has.problem && `${id}-problem`, has.refused?.length && `${id}-refused`, desk.edits.theirs[k] !== undefined && `${id}-theirs`].filter(Boolean)
  return { id, 'aria-invalid': !!has.problem || !!has.refused?.length || undefined, 'aria-describedby': parts.join(' ') || undefined }
}

export function Theirs({ desk, k, label, theirs, say }: { desk: Desk; k: FieldKey; label: string; theirs: string; say?: (v: string) => string }) {
  return (
    <div className="pv-tr-theirs" id={`${idOf(k)}-theirs`} role="alert">
      <p>{desk.edits.maybe(k) ? `Somebody else saved this transfer while you were typing. They may have changed the ${LABEL[k] === 'PIN' ? 'PIN' : LABEL[k].toLowerCase()} too: what is stored can’t be shown.`
        : <>Somebody else changed this while you were typing. It is now: <strong>{theirs ? (say?.(theirs) ?? theirs) : 'empty'}</strong>.</>}</p>
      <div className="ph-actions">
        <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`${label}: take theirs`} onClick={() => { desk.edits.drop([k]); goTo(idOf(k)) }}>Take theirs</button>
        <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`${label}: keep mine`} onClick={() => { desk.edits.keep(k); goTo(idOf(k)) }}>Keep mine</button>
      </div>
    </div>
  )
}

/** Save and Undo under the fields they are about. `submit`: the button is the form's own, so that Enter saves too. */
export function SaveBar({ desk, place, keys, submit = false, children }: { desk: Desk; place: string; keys: readonly FieldKey[]; submit?: boolean; children?: ReactNode }) {
  const { one, edits } = desk
  const mine = edits.changed.filter((k) => keys.includes(k))
  return (
    <>
      <div className="ph-actions pv-tr-save">
        <button type={submit ? 'submit' : 'button'} className="ph-btn" disabled={!mine.length || one.busy !== null} onClick={submit ? undefined : () => void desk.save(place, keys)}>{one.busy === place ? 'Saving…' : 'Save'}</button>
        {mine.length > 0 && one.busy !== place && <button type="button" className="ph-btn ph-btn-ghost" onClick={() => { edits.drop(keys); one.hush() }}>Undo</button>}
        {mine.length > 0 && one.busy !== place && <span className="ph-hint">Not saved yet.</span>}
        {mine.length === 0 && children}
      </div>
      <Outcome one={one} place={place} stale={mine.length > 0} />
      {one.said?.place === place && one.said.bad && <TellAgain desk={desk} place={place} />}
    </>
  )
}
