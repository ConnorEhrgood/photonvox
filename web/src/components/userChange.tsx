import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { PhoneSystemSummary, Version } from '../api/types'
import { phone } from '../lib/format'
import { handEdits, otherChanges } from '../lib/users'
import type { Loaded } from '../lib/useLoad'
import { PUBLISH_POLL, whyNotPublishable, type usePublish } from './publish'
import { StatusBadge } from './ui'

// Adding, editing or removing one user on the Users page puts the change on the phones itself: the person presses the one button, and the page saves the change and
// publishes (the same publish as the Publish button, never a second one), says how it is going in the same dialog, and says how it ended. What waits besides this
// change, and anything someone changed by hand on the engine, is never sent unasked, and a publish that fails puts the phones back as they were
// (api/app/engine/service.py `_fail`), which is said in words only when that is what happened.

/** One change to one user, as the Users page makes it. */
export interface ChangeSpec {
  verb: 'add' | 'edit' | 'remove'
  key: string
  name: string
  extension: string
  /** Saves the change: the phone system as it is after it, or the sentence why it could not be saved. */
  save: () => Promise<{ summary: PhoneSystemSummary } | { error: string }>
  /** Where Add phones for this user is (the page's path), for a person who may add phones: offered once they are on the phone system. */
  phoneAt?: string
  /** The person ticked "Also set up a phone": the dialog goes straight on to `phoneAt` once they are on the phone system. */
  phone?: boolean
  /** A change to the unanswered-call setting of the organization or of a site (not of a person): `verb` is 'edit', `key` is '' and `name` says whose ("the unanswered-call
   *  setting"). `part` is the part of the phone system the change is (as `unpublished.other` names it), which is not "another change" to the question that comes before it. */
  rules?: { part: 'call_rules' | 'site_call_rules' }
}

type Others = { items: string[]; words: string }
/** What the person has been asked about and agreed to send along: the other waiting changes (by item) and whether hand changes on the engine were named. */
type Asked = { items: string[]; hand: boolean }
/** Why a change is saved and not published: what to say, whether the Overview helps, and whether a Publish now button is worth offering. */
type Hold = { text: string; overview: boolean; retry: boolean }
/** Where a change stands. `kept`: saved and not published, and `text` says why in words (`retry`: the button that publishes now, if one is worth offering).
 *  `lost`: sent, and the page cannot see how it went. */
export type Flow =
  | { stage: 'asking'; spec: ChangeSpec; others: Others | null; hand: string | null; again: boolean }
  | { stage: 'saving'; spec: ChangeSpec }
  | { stage: 'refused'; spec: ChangeSpec; error: string }
  | { stage: 'sending'; spec: ChangeSpec }
  | { stage: 'sent'; spec: ChangeSpec; number: number }
  | { stage: 'lost'; spec: ChangeSpec; number: number }
  | { stage: 'kept'; spec: ChangeSpec; text: string; overview: boolean; retry: boolean }
  | { stage: 'nothing'; spec: ChangeSpec }

/** How a failed version left the phones: put back as they were, or not known to be (a failure that could not even put them back, or one that stopped half way). */
export type Outcome = 'back' | 'stuck' | 'unsure'

/** What a person sees of a change: the stage, with a version's state folded in once the publish has been asked for. */
export type View =
  | { kind: 'asking'; others: Others | null; hand: string | null; again: boolean }
  | { kind: 'working'; step: string; offline: boolean }
  | { kind: 'done'; tests: string }
  | { kind: 'failed'; reason: string; outcome: Outcome; told: boolean }
  | { kind: 'kept'; text: string; overview: boolean; retry: boolean }
  | { kind: 'lost' }
  | { kind: 'nothing' }
  | { kind: 'refused'; error: string }

/** The part of the phone system a change to the unanswered-call setting is: not "another change" (see `ChangeSpec.rules`). */
const skipOf = (spec: ChangeSpec): string[] => (spec.rules ? [spec.rules.part] : [])

/** What the engine adds to a failed version's sentence about the phones (service._fail), which the page says in words instead. */
const NOTE = /;\s*(version \d+ restored|removed what it had written|refused before anything was written(?: to the engine)?|putting the previous version back failed too[^;]*)\.?$/

/** A failed version's sentence in plain words: without the engine's note of what it put back, without its prefixes and jargon, and with a capital and a full stop. */
export function reasonOf(error: string): string {
  let t = error.replace(NOTE, '').trim()
  if (/^publish interrupted/.test(t)) return 'PhotonVox was restarted while this was going to the phones.'
  const checks = /^(\d+) of (\d+) checks failed; the first: (\w+) (\S+)/.exec(t)
  if (checks) {
    const [, n, of, kind, number] = checks
    return `${n} of ${of} test calls did not ring where they should; the first was ${kind === 'inbound' ? 'a call in to' : `the ${kind} call to`} ${phone(number)}.`
  }
  t = t.replace(/^(publish failed|not publishable|not published):\s*/i, '').replace(/\s*\(Photon has been told\)\.?$/, '. Photon has been told')
    .replace(/\s*\(contact Photon\)\.?$/, '. Contact Photon').replace(/\bthe engine\b/g, 'the phone system')
  if (!t) return ''
  return `${t[0].toUpperCase()}${t.slice(1)}`.replace(/\.?$/, '.')
}

/** Whether the phones were put back as they were. Only what says so counts: the engine's note that it put the version back, or that it never wrote anything, or a
 *  failure before it was reached. A failure that could not put them back says so; an interrupted publish (or anything not recognized) is not known to have left them as they were. */
export function outcomeOf(error: string): Outcome {
  if (/putting the previous version back failed/.test(error)) return 'stuck'
  if (NOTE.test(error) || /^(not publishable|not published|publish failed)/.test(error)) return 'back'
  return 'unsure'
}

/** Saved on purpose without publishing: the Publish button on the page does it later. */
const LATER: Hold = { text: 'It goes to the phones when you publish: the Publish button at the top of the page, or the Phone system page.', overview: false, retry: false }

/** The change to a user and its stages, kept by the page (not by a dialog), so a dialog closed while it runs does not abandon it: the page shows it. */
export function useUserChange(ps: Loaded<PhoneSystemSummary | null>, pub: ReturnType<typeof usePublish>) {
  const [flow, setFlow] = useState<Flow | null>(null)
  const latest = useRef({ ps, pub })
  latest.current = { ps, pub }          // a step that waits on the API reads the page as it is then, not as it was when the button was pressed
  const reading = useRef(false)
  const number = flow?.stage === 'sent' || flow?.stage === 'lost' ? flow.number : null
  const version: Version | null = number !== null && pub.last?.number === number ? pub.last : null

  // Sent, and the list of versions has not shown it (one read failed, or it is slow): the page keeps looking (usePublish polls while its version is unknown), and after
  // a while says it cannot see how it went, rather than waiting for ever.
  useEffect(() => {
    if (flow?.stage !== 'sent' || version) return
    const t = window.setTimeout(() => setFlow((f) => (f?.stage === 'sent' && f.number === flow.number ? { stage: 'lost', spec: f.spec, number: f.number } : f)), 10 * PUBLISH_POLL.ms)
    return () => window.clearTimeout(t)
  }, [flow, version])

  /** Publishes what was just saved, unless it cannot be published now, naming the draft as it was saved so a change made meanwhile is not sent unseen. */
  const publishNow = async (spec: ChangeSpec, summary: PhoneSystemSummary): Promise<void> => {
    const why = whyNotPublishable(summary, latest.current.pub.inFlight)
    if (why) { setFlow({ stage: 'kept', spec, text: summary.held ? why : `It can’t be published yet. ${why}`, overview: !summary.held, retry: !summary.held && !summary.problems.length }); return }
    setFlow({ stage: 'sending', spec })
    const sent = await latest.current.pub.publish({ basedOn: summary.draft_updated_at, quiet: true })
    if ('version' in sent) { setFlow({ stage: 'sent', spec, number: sent.version.number }); return }
    // Refused: nothing went to the phones. The API's own sentence says why (a publish already running, a phone or messages under a removed user, access limited to some
    // sites, a draft someone else changed meanwhile: the page has read it again by now, so Publish now asks about it).
    setFlow({ stage: 'kept', spec, text: sent.error, overview: false, retry: sent.code !== 'not_allowed_change' })
  }

  /** What turned up that the person was not asked about (see `Asked`), in words, or null. */
  const unasked = (summary: PhoneSystemSummary, spec: ChangeSpec, asked: Asked): string | null => {
    const now = otherChanges(summary, spec.key, false, skipOf(spec))        // this user's own change is the one just saved: not an "other" any more
    const more = now?.items.filter((i) => !asked.items.includes(i)) ?? []
    const hand = asked.hand ? null : handEdits(summary)
    if (!more.length && !hand) return null
    return [more.length ? `More changes were waiting by the time this saved (${now!.words}).` : '', hand ? `${hand}.` : ''].filter(Boolean).join(' ')
  }

  /** Saves, then publishes, unless `hold` says to wait (the person chose to, or it cannot be published now) or something else turned up that they were not asked about. */
  const run = async (spec: ChangeSpec, asked: Asked, hold: Hold | null): Promise<void> => {
    setFlow({ stage: 'saving', spec })
    const saved = await spec.save()
    if ('error' in saved) { setFlow({ stage: 'refused', spec, error: saved.error }); return }
    const summary = saved.summary
    if (hold) { setFlow({ stage: 'kept', spec, ...hold }); return }
    const more = unasked(summary, spec, asked)
    if (more) {
      // Someone saved something, or something was changed by hand, while this was being saved: it was not what the person agreed to send.
      setFlow({ stage: 'kept', spec, text: `${more} Nothing was sent to the phones.`, overview: false, retry: true })
      return
    }
    if (!summary.unpublished?.changed) { setFlow({ stage: 'nothing', spec }); return }
    await publishNow(spec, summary)
  }

  /** The question before a publish, when something else would go with it: other waiting changes, or hand changes the publish would put back. */
  const ask = (spec: ChangeSpec, p: PhoneSystemSummary, own: boolean, again: boolean): boolean => {
    const others = otherChanges(p, spec.key, own, skipOf(spec))
    const hand = handEdits(p)
    if (!others && !hand) return false
    setFlow({ stage: 'asking', spec, others, hand, again })
    return true
  }

  /** The person pressed the button: ask first when other changes wait or the phones were changed by hand, or when it cannot be published, say so; otherwise save and publish. */
  const start = async (spec: ChangeSpec): Promise<void> => {
    const p = latest.current.ps.data!          // the dialogs open only on a loaded phone system
    const none: Asked = { items: [], hand: false }
    // A version already going to the phones: this saves and waits. Problems found on the page as it was are not a reason to hold: the change may be what fixes them, so
    // the publish decides on the phone system as it is after the save (`publishNow`).
    if (p.held) await run(spec, none, { text: p.held, overview: false, retry: false })           // Photon's maintenance: saved, and nothing to ask or to send now
    else if (latest.current.pub.inFlight) await run(spec, none, { text: `It can’t be published yet. ${whyNotPublishable(p, true)}`, overview: true, retry: true })
    else if (!p.unpublished) await run(spec, none, { text: 'It goes to the phones when you publish.', overview: false, retry: true })
    else if (!ask(spec, p, spec.verb === 'edit', false)) await run(spec, none, null)
  }

  /** The answer to "this also publishes N other changes" (or the hand changes it puts back). */
  const choose = async (publish: boolean): Promise<void> => {
    const { spec, others, hand, again } = flow as Extract<Flow, { stage: 'asking' }>          // the buttons are shown only while it is asking
    const asked: Asked = { items: others?.items ?? [], hand: !!hand }
    if (!again) { await run(spec, asked, publish ? null : LATER); return }
    if (!publish) { setFlow({ stage: 'kept', spec, ...LATER }); return }
    // The change is saved: read the phone system as it is now, and ask again if anything else has turned up since the question.
    const p = (await latest.current.ps.read()) ?? latest.current.ps.data!
    const more = unasked(p, spec, asked)
    if (more) { ask(spec, p, false, true); return }
    await publishNow(spec, p)
  }

  /** Publish what was saved after all (the change is already in the phone system; this only sends it). The page reads the phone system again first, so a change someone
   *  else made meanwhile is seen and asked about, and the publish names the draft as it is now. */
  const retry = async (): Promise<void> => {
    if (reading.current) return
    reading.current = true
    try {
      const spec = flow!.spec                      // the button is shown only for a change that was made
      const p = (await latest.current.ps.read()) ?? latest.current.ps.data!
      if (!ask(spec, p, false, true)) await publishNow(spec, p)
    } finally { reading.current = false }
  }

  const reset = (): void => {
    if (number !== null) pub.dismiss()        // its result was seen here: the page does not say it again
    setFlow(null)
  }

  const unknown = (flow?.stage === 'sent') && !version             // sent, and not yet seen in the list of versions
  let view: View | null = null
  if (flow) {
    const offline = !!(pub.versions.error || ps.error)
    if (flow.stage === 'asking') view = { kind: 'asking', others: flow.others, hand: flow.hand, again: flow.again }
    else if (flow.stage === 'saving') view = { kind: 'working', step: 'Saving.', offline }
    else if (flow.stage === 'sending') view = { kind: 'working', step: 'Sending it to the phones.', offline }
    else if (flow.stage === 'refused') view = { kind: 'refused', error: flow.error }
    else if (flow.stage === 'kept') view = { kind: 'kept', text: flow.text, overview: flow.overview, retry: flow.retry }
    else if (flow.stage === 'nothing') view = { kind: 'nothing' }
    else if (!version && flow.stage === 'lost') view = { kind: 'lost' }
    else if (!version) view = { kind: 'working', step: 'Waiting to hear how it went.', offline }
    else if (version.state === 'queued') view = { kind: 'working', step: 'Waiting its turn to go to the phones.', offline }
    else if (version.state === 'publishing') view = { kind: 'working', step: 'Sending it to the phones and checking it with test calls. This takes a minute or so.', offline }
    else if (version.state === 'failed') view = { kind: 'failed', reason: reasonOf(version.error), outcome: outcomeOf(version.error), told: version.error.includes('Photon has been told') }
    else view = { kind: 'done', tests: version.checks.total ? `${version.checks.passed} of ${version.checks.total} test calls passed.` : '' }
  }
  const going = view?.kind === 'working'
  return {
    flow, view,
    /** Photon staff hold this organization's changes: the sentence the forms show in place of "goes to the phones when you press this". Null: not held. */
    held: ps.data?.held ?? null,
    /** Something is going on that the page's other buttons wait for. A change whose version the page cannot see yet does not lock the page: it would have no way out. */
    working: going && !unknown,
    start, choose, retry, reset,
    /** Whether this version is the one this change started (the page's own publish message leaves it to the change). */
    owns: (v: Version | null) => number !== null && v?.number === number,
    /** The dialog was closed. A change still going carries on and the page shows it; what has ended or was only asked is put away. */
    close: () => { if (!going) reset() },
  }
}
export type UserChange = ReturnType<typeof useUserChange>

const HEADLINE = {
  add: (n: string) => `Adding ${n} to the phone system…`,
  edit: (n: string) => `Putting the change to ${n} on the phones…`,
  remove: (n: string) => `Taking ${n} off the phone system…`,
}

/** What the change says, in the dialog that made it or (variant "banner") on the page when the dialog was closed meanwhile; with its buttons. */
export function ChangeStatus({ uc, variant, overview, onDone }: { uc: UserChange; variant: 'dialog' | 'banner'; overview: string; onDone: () => void }) {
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
    const n = view.others?.items.length ?? 0
    const what = spec.verb === 'add' ? `${name}’s adding` : spec.verb === 'edit' ? `the change to ${name}` : `${name}’s removal`
    head = view.others
      ? <>Publishing this also puts {n} other waiting {n === 1 ? 'change' : 'changes'} on the phones: {view.others.words}.</>
      : <>{view.hand}. Publishing puts PhotonVox’s saved version back over them.</>
    body = <>
      {view.others && view.hand && <p>{view.hand}. Publishing puts PhotonVox’s saved version back over them.</p>}
      <p className="ph-hint">{view.again ? 'They are saved and not on the phones yet.'
        : `${view.hand ? 'Publish anyway' : 'Publish everything'} sends ${view.others ? `them with ${what}` : what}. Save only keeps this change and sends nothing yet.`}</p>
    </>
    actions = <>
      {!view.again && <button className="ph-btn ph-btn-ghost" onClick={uc.reset}>Back</button>}
      <button className="ph-btn ph-btn-secondary" onClick={() => void uc.choose(false)}>{view.again ? 'Not now' : 'Save only (publish later)'}</button>
      <button className="ph-btn" onClick={() => void uc.choose(true)}>{view.hand ? 'Publish anyway' : 'Publish everything'}</button>
    </>
  } else if (view.kind === 'working') {
    head = <><span className="ph-spinner" aria-hidden="true" /> {HEADLINE[spec.verb](name)}</>
    body = <>
      <p className="ph-hint">{view.step} You can close this: it keeps going, and the page shows how it ended.</p>
      {view.offline && <p className="ph-error">This page can’t reach the server just now. It keeps trying; the change itself is not lost.</p>}
    </>
    actions = variant === 'dialog' ? <button className="ph-btn ph-btn-ghost" onClick={onDone}>Close, keep going</button> : null
  } else if (view.kind === 'done') {
    head = spec.verb === 'add' ? <><StatusBadge tone="ok">On the phones</StatusBadge> {name} is on the phone system</>
      : spec.verb === 'edit' ? <><StatusBadge tone="ok">On the phones</StatusBadge> The change to {name} is on the phones</>
      : <><StatusBadge tone="ok">Removed</StatusBadge> {name} is off the phone system</>
    const goesOn = variant === 'dialog' && spec.verb === 'add' && !!spec.phone && !!spec.phoneAt          // the dialog takes them on to Add phones by itself
    body = <p>{spec.rules ? 'Everyone who has no setting of their own follows it now.' : spec.verb === 'add' ? `Their extension is ${spec.extension}.` : spec.verb === 'edit' ? `Their extension is still ${spec.extension}.`
      : `Extension ${spec.extension} and ${name}’s voicemail box are deleted from the phones, and the number can be used again.`}{view.tests ? ` ${view.tests}` : ''}
      {goesOn ? ' Opening Add phones…' : ''}</p>
    actions = <>
      <button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>
      {spec.verb === 'add' && spec.phoneAt && !goesOn && <Link className="ph-btn" to={spec.phoneAt}>Add a phone for {name}</Link>}
    </>
  } else if (view.kind === 'nothing') {
    head = spec.verb === 'remove' ? `${name} is taken off the list` : 'Saved'
    body = <p>{spec.verb === 'remove' ? 'They were never on the phones, so nothing on the phones changed.' : 'Nothing is different from what is on the phones, so nothing was sent.'}</p>
    actions = <button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>
  } else if (view.kind === 'lost') {
    head = <><StatusBadge tone="info">Sent</StatusBadge> {spec.verb === 'add' ? `${name} was sent` : spec.verb === 'edit' ? `The change to ${name} was sent` : `${name}’s removal was sent`} to the phones, but this page can’t see how it went.</>
    body = <p>The <Link to={overview}>Phone system</Link> page shows whether it is on the phones.</p>
    actions = <button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>
  } else if (view.kind === 'failed') {
    head = <><StatusBadge tone="error">{view.outcome === 'back' ? 'Not on the phones' : 'Not finished'}</StatusBadge> {view.outcome === 'back' ? 'It didn’t go through; the phones are as they were.'
      : view.outcome === 'stuck' ? `It didn’t go through, and putting the phones back may not have worked. PhotonVox tries again by itself. ${view.told ? 'Photon has been told.' : 'Contact Photon.'}`
      : 'It may not have gone through, and the phones may hold part of it.'}</>
    body = <>
      {view.reason && <p>{view.reason}</p>}
      <p>{spec.verb === 'add' ? `${name} is kept in your list` : spec.verb === 'edit' ? `The change to ${name} is kept` : `${name} is still taken off your list`}, waiting to go to the phones.
        Publish again to {view.outcome === 'unsure' ? 'finish it' : 'try again'}.</p>
      <p><Link className="pv-change-link" to={overview}>Open Phone system</Link> for the details.</p>
    </>
    actions = <><button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button><button className="ph-btn" onClick={() => void uc.retry()}>Publish again</button></>
  } else if (view.kind === 'kept') {
    head = <><StatusBadge tone="info">Not on the phones yet</StatusBadge> {spec.verb === 'add' ? `${name} is saved` : spec.verb === 'edit' ? `The change to ${name} is saved` : `${name} is taken off your list`}, but it is not on the phones yet.</>
    body = <>
      <p>{view.text}{spec.verb === 'add' && spec.phone && !uc.held ? ` To add ${name}’s phone, publish first: a phone can only be added for someone who is already on the phones.` : ''}</p>
      {view.overview && <p><Link className="pv-change-link" to={overview}>Open Phone system</Link></p>}
    </>
    actions = <><button className="ph-btn ph-btn-ghost" onClick={onDone}>Done</button>{view.retry && <button className="ph-btn" onClick={() => void uc.retry()}>Publish now</button>}</>
  } else {
    head = <>{spec.verb === 'add' ? `${name} was not added` : spec.verb === 'edit' ? `The change to ${name} was not saved` : `${name} was not removed`}.</>
    body = <p className="ph-error">{view.error}</p>
    actions = <button className="ph-btn ph-btn-ghost" onClick={onDone}>{variant === 'banner' ? 'Dismiss' : 'Close'}</button>
  }
  const role = bad ? 'alert' : 'status'
  return (
    <>
      {/* key: a change from progress to a failure is a new alert, announced; progress and success are polite status text that changes in place */}
      <div key={role} ref={box} role={role} tabIndex={-1} data-return-focus={variant === 'banner' ? '' : undefined}
        className={`pv-change${variant === 'banner' ? ` ph-banner ${view.kind === 'done' ? 'ph-banner-ok' : bad ? 'ph-banner-error' : 'ph-banner-info'}` : ''}`}>
        <p className="pv-change-head"><strong>{head}</strong></p>
        {body}
        {variant === 'banner' && actions && <div className={buttons}>{actions}</div>}
      </div>
      {variant === 'dialog' && actions && <div className={buttons}>{actions}</div>}
    </>
  )
}
