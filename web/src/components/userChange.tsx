import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { PhoneSystemSummary, Version } from '../api/types'
import { otherChanges } from '../lib/users'
import type { Loaded } from '../lib/useLoad'
import { whyNotPublishable, type usePublish } from './publish'
import { StatusBadge } from './ui'

// Adding, editing or removing one user on the Users page puts the change on the phones itself: the person presses the one button, and the page saves the change and
// publishes (the same publish as the Publish button, never a second one), says how it is going in the same dialog, and says how it ended. What waits besides this
// change is never sent unasked, and a publish that fails puts the phones back as they were (api/app/engine/service.py `_fail`), which is said in words.

/** One change to one user, as the Users page makes it. */
export interface ChangeSpec {
  verb: 'add' | 'edit' | 'remove'
  key: string
  name: string
  extension: string
  /** Saves the change: the phone system as it is after it, or the sentence why it could not be saved. */
  save: () => Promise<{ summary: PhoneSystemSummary } | { error: string }>
  /** Add phones for this user (the page's path), when the person asked to go on there once they are on the phone system. */
  phone?: string
}

type Others = { items: string[]; words: string }
/** Why a change is saved and not published: what to say, whether the Overview helps, and whether a Publish now button is worth offering. */
type Hold = { text: string; overview: boolean; retry: boolean }
/** Where a change stands. `kept`: saved and not published, and `text` says why in words (`retry`: the button that publishes now, if one is worth offering). */
export type Flow =
  | { stage: 'asking'; spec: ChangeSpec; others: Others; again: boolean }
  | { stage: 'saving'; spec: ChangeSpec }
  | { stage: 'refused'; spec: ChangeSpec; error: string }
  | { stage: 'sending'; spec: ChangeSpec }
  | { stage: 'sent'; spec: ChangeSpec; number: number }
  | { stage: 'kept'; spec: ChangeSpec; text: string; overview: boolean; retry: boolean }
  | { stage: 'nothing'; spec: ChangeSpec }

/** What a person sees of a change: the stage, with a version's state folded in once the publish has been asked for. */
export type View =
  | { kind: 'asking'; others: Others; again: boolean }
  | { kind: 'working'; step: string }
  | { kind: 'done'; tests: string }
  | { kind: 'failed'; reason: string; restored: boolean }
  | { kind: 'kept'; text: string; overview: boolean; retry: boolean }
  | { kind: 'nothing' }
  | { kind: 'refused'; error: string }

/** The sentence a failed version carries, without the engine's own note of what it put back (the page says that in words). */
const reasonOf = (error: string): string => error.replace(/;\s*(version \d+ restored|removed what it had written|putting the previous version back failed too[^;]*)\.?$/, '').replace(/\.?$/, '.').replace(/^\.$/, '')

/** Whether the phones were put back as they were: a failure that could not even do that says so (service._fail). */
const putBack = (error: string): boolean => !/putting the previous version back failed/.test(error)

/** Saved on purpose without publishing: the Publish button on the page does it later. */
const LATER: Hold = { text: 'It goes to the phones when you publish: the Publish button at the top of the page, or the Overview.', overview: false, retry: false }

/** The change to a user and its stages, kept by the page (not by a dialog), so a dialog closed while it runs does not abandon it: the page shows it. */
export function useUserChange(ps: Loaded<PhoneSystemSummary | null>, pub: ReturnType<typeof usePublish>) {
  const [flow, setFlow] = useState<Flow | null>(null)
  const latest = useRef({ ps, pub })
  latest.current = { ps, pub }          // a step that waits on the API reads the page as it is then, not as it was when the button was pressed
  const version: Version | null = flow?.stage === 'sent' && pub.last?.number === flow.number ? pub.last : null

  /** Publishes what was just saved, unless it cannot be published now, naming the draft as it was saved so a change made meanwhile is not sent unseen. */
  const publishNow = async (spec: ChangeSpec, summary: PhoneSystemSummary): Promise<void> => {
    const why = whyNotPublishable(summary, latest.current.pub.inFlight)
    if (why) { setFlow({ stage: 'kept', spec, text: `It can’t be published yet. ${why}`, overview: true, retry: !summary.problems.length }); return }
    setFlow({ stage: 'sending', spec })
    const sent = await latest.current.pub.publish({ basedOn: summary.draft_updated_at, quiet: true })
    if ('version' in sent) { setFlow({ stage: 'sent', spec, number: sent.version.number }); return }
    // Refused: nothing went to the phones. The API's own sentence says why (a publish already running, a phone or messages under a removed user, access limited to some sites).
    setFlow({ stage: 'kept', spec, text: sent.error, overview: false, retry: sent.code !== 'not_allowed_change' })
  }

  /** Saves, then publishes, unless `hold` says to wait (the person chose to, or it cannot be published now) or something else turned up that they were not asked about. */
  const run = async (spec: ChangeSpec, asked: string[], hold: Hold | null): Promise<void> => {
    setFlow({ stage: 'saving', spec })
    const saved = await spec.save()
    if ('error' in saved) { setFlow({ stage: 'refused', spec, error: saved.error }); return }
    const summary = saved.summary
    if (hold) { setFlow({ stage: 'kept', spec, ...hold }); return }
    const now = otherChanges(summary, spec.key)        // this user's own change is the one just saved: not an "other" any more
    const unasked = now?.items.filter((i) => !asked.includes(i)) ?? []
    if (unasked.length) {
      // Someone saved something while this was being saved: it was not what the person agreed to send.
      setFlow({ stage: 'kept', spec, text: `More changes were waiting by the time this saved (${now!.words}). Nothing was sent to the phones.`, overview: false, retry: true })
      return
    }
    if (!summary.unpublished?.changed) { setFlow({ stage: 'nothing', spec }); return }
    await publishNow(spec, summary)
  }

  /** The person pressed the button: ask first when other changes wait, or when it cannot be published, say so; otherwise save and publish. */
  const start = async (spec: ChangeSpec): Promise<void> => {
    const p = latest.current.ps.data!          // the dialogs open only on a loaded phone system
    const why = whyNotPublishable(p, latest.current.pub.inFlight)
    if (why) await run(spec, [], { text: `It can’t be published yet. ${why}`, overview: true, retry: !p.problems.length })
    else if (!p.unpublished) await run(spec, [], { text: 'It goes to the phones when you publish.', overview: false, retry: true })
    else {
      const others = otherChanges(p, spec.key, spec.verb === 'edit')
      if (others) setFlow({ stage: 'asking', spec, others, again: false })
      else await run(spec, [], null)
    }
  }

  /** The answer to "this also publishes N other changes". */
  const choose = async (publish: boolean): Promise<void> => {
    const { spec, others, again } = flow as Extract<Flow, { stage: 'asking' }>          // the buttons are shown only while it is asking
    if (!again) { await run(spec, others.items, publish ? null : LATER); return }
    if (publish) await publishNow(spec, latest.current.ps.data!)
    else setFlow({ stage: 'kept', spec, ...LATER })
  }

  /** Publish what was saved after all (the change is already in the phone system; this only sends it, asking first about anything else waiting). */
  const retry = (): void => {
    const spec = flow!.spec                      // the button is shown only for a change that was made
    const p = latest.current.ps.data!
    const others = otherChanges(p, spec.key, false)
    if (others) setFlow({ stage: 'asking', spec, others, again: true })
    else void publishNow(spec, p)
  }

  const reset = (): void => {
    if (flow?.stage === 'sent') pub.dismiss()        // its result was seen here: the page does not say it again
    setFlow(null)
  }

  let view: View | null = null
  if (flow) {
    if (flow.stage === 'asking') view = { kind: 'asking', others: flow.others, again: flow.again }
    else if (flow.stage === 'saving') view = { kind: 'working', step: 'Saving.' }
    else if (flow.stage === 'sending') view = { kind: 'working', step: 'Sending it to the phones.' }
    else if (flow.stage === 'refused') view = { kind: 'refused', error: flow.error }
    else if (flow.stage === 'kept') view = { kind: 'kept', text: flow.text, overview: flow.overview, retry: flow.retry }
    else if (flow.stage === 'nothing') view = { kind: 'nothing' }
    else if (!version || version.state === 'queued') view = { kind: 'working', step: 'Waiting its turn to go to the phones.' }
    else if (version.state === 'publishing') view = { kind: 'working', step: 'Sending it to the phones and checking it with test calls. This takes a minute or so.' }
    else if (version.state === 'failed') view = { kind: 'failed', reason: reasonOf(version.error), restored: putBack(version.error) }
    else view = { kind: 'done', tests: version.checks.total ? `${version.checks.passed} of ${version.checks.total} test calls passed.` : '' }
  }
  const working = view?.kind === 'working'
  return {
    flow, view, working, start, choose, retry, reset,
    /** Whether this version is the one this change started (the page's own publish message leaves it to the change). */
    owns: (v: Version | null) => flow?.stage === 'sent' && v?.number === flow.number,
    /** The dialog was closed. A change still going carries on and the page shows it; what has ended or was only asked is put away. */
    close: () => { if (!working) reset() },
  }
}
export type UserChange = ReturnType<typeof useUserChange>

const HEADLINE = {
  add: (n: string) => `Adding ${n} to the phone system…`,
  edit: (n: string) => `Putting the change to ${n} on the phones…`,
  remove: (n: string) => `Taking ${n} off the phone system…`,
}

/** What the change says, in the dialog that made it or (variant "banner") on the page when the dialog was closed meanwhile; with its buttons. */
export function ChangeStatus({ uc, variant, overview, onDone, extra }: {
  uc: UserChange; variant: 'dialog' | 'banner'; overview: string; onDone: () => void
  /** More buttons after a change that went through (Add a phone for them). */
  extra?: ReactNode
}) {
  const box = useRef<HTMLDivElement>(null)
  const flow = uc.flow!                      // only shown while there is a change to show
  const view = uc.view!
  const kind = view.kind
  // The news takes the focus (the form it replaces had it), so a keyboard user and a screen reader land on it; each ending is announced as it is shown.
  useEffect(() => { if (variant === 'dialog') box.current?.focus() }, [kind, variant])
  const { spec } = flow
  const name = spec.name
  const bad = view.kind === 'failed' || view.kind === 'kept' || view.kind === 'refused'
  const buttons = variant === 'dialog' ? 'ph-modal-footer' : 'pv-change-actions'
  let head: ReactNode
  let body: ReactNode = null
  let actions: ReactNode
  if (view.kind === 'asking') {
    const n = view.others.items.length
    head = <>Publishing this also puts {n} other waiting {n === 1 ? 'change' : 'changes'} on the phones: {view.others.words}.</>
    body = <p className="ph-hint">{view.again ? 'They are saved and not on the phones yet.' : `Publish everything sends them with ${spec.verb === 'add' ? `${name}’s adding` : spec.verb === 'edit' ? `the change to ${name}` : `${name}’s removal`}. Save only keeps this change and sends nothing yet.`}</p>
    actions = <>
      <button className="ph-btn ph-btn-ghost" onClick={uc.reset}>Back</button>
      <button className="ph-btn ph-btn-secondary" onClick={() => void uc.choose(false)}>{view.again ? 'Not now' : 'Save only (publish later)'}</button>
      <button className="ph-btn" onClick={() => void uc.choose(true)}>Publish everything</button>
    </>
  } else if (view.kind === 'working') {
    head = HEADLINE[spec.verb](name)
    body = <p className="ph-hint">{view.step} You can close this: it keeps going, and the page shows how it ended.</p>
    actions = null                                   // the dialog's own ✕ closes it; the change goes on
  } else if (view.kind === 'done') {
    head = spec.verb === 'add' ? <><StatusBadge tone="ok">On the phones</StatusBadge> {name} is on the phone system</>
      : spec.verb === 'edit' ? <><StatusBadge tone="ok">On the phones</StatusBadge> The change to {name} is on the phones</>
      : <><StatusBadge tone="ok">Removed</StatusBadge> {name} is off the phone system</>
    body = <p>{spec.verb === 'add' ? `Their extension is ${spec.extension}.` : spec.verb === 'edit' ? `Their extension is still ${spec.extension}.`
      : `Extension ${spec.extension} and ${name}’s voicemail box are deleted from the phones, and the number can be used again.`}{view.tests ? ` ${view.tests}` : ''}
      {spec.phone ? ' Opening Add phones…' : ''}</p>
    actions = <><button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>{extra}</>
  } else if (view.kind === 'nothing') {
    head = spec.verb === 'remove' ? `${name} is taken off the list` : 'Saved'
    body = <p>{spec.verb === 'remove' ? 'They were never on the phones, so nothing on the phones changed.' : 'Nothing is different from what is on the phones, so nothing was sent.'}</p>
    actions = <button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>
  } else if (view.kind === 'failed') {
    head = <><StatusBadge tone="error">Not on the phones</StatusBadge> {view.restored ? 'It didn’t go through; the phones are as they were.'
      : 'It didn’t go through, and putting the phones back may not have worked. Photon has been told.'}</>
    body = <>
      {view.reason && <p>{view.reason}</p>}
      <p>{spec.verb === 'add' ? `${name} is kept in your list` : spec.verb === 'edit' ? `The change to ${name} is kept` : `${name} is still taken off your list`}, waiting to go to the phones.
        Publish again to try again; the <Link to={overview}>Overview</Link> has the details.</p>
    </>
    actions = <><button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button><button className="ph-btn" onClick={uc.retry}>Publish again</button></>
  } else if (view.kind === 'kept') {
    head = <><StatusBadge tone="info">Not on the phones yet</StatusBadge> {spec.verb === 'add' ? `${name} is saved` : spec.verb === 'edit' ? `The change to ${name} is saved` : `${name} is taken off your list`}, but it is not on the phones yet.</>
    body = <p>{view.text}{view.overview && <> <Link to={overview}>Open the Overview</Link></>}
      {spec.verb === 'add' && spec.phone ? ` To add ${name}’s phone, publish first: a phone can only be added for someone who is already on the phones.` : ''}</p>
    actions = <><button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>{view.retry && <button className="ph-btn" onClick={uc.retry}>Publish now</button>}</>
  } else {
    head = <>{spec.verb === 'add' ? `${name} was not added` : spec.verb === 'edit' ? `The change to ${name} was not saved` : `${name} was not removed`}.</>
    body = <p className="ph-error">{view.error}</p>
    actions = <button className="ph-btn ph-btn-ghost" onClick={onDone}>{variant === 'banner' ? 'Dismiss' : 'Close'}</button>
  }
  const role = bad ? 'alert' : 'status'
  return (
    <>
      {/* key: a change from progress to a failure is a new alert, announced; progress and success are polite status text that changes in place */}
      <div key={role} ref={box} role={role} tabIndex={-1} className={`pv-change${variant === 'banner' ? ` ph-banner ${view.kind === 'done' ? 'ph-banner-ok' : bad ? 'ph-banner-error' : 'ph-banner-info'}` : ''}`}>
        <p className="pv-change-head"><strong>{head}</strong></p>
        {body}
        {variant === 'banner' && actions && <div className={buttons}>{actions}</div>}
      </div>
      {variant === 'dialog' && actions && <div className={buttons}>{actions}</div>}
    </>
  )
}
