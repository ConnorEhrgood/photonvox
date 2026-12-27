import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { Draft, DraftUser, PhoneSystemSummary, Site, UserRemoval } from '../api/types'
import { CallRulesFields } from '../components/CallRulesFields'
import { numberOptions, StillThere } from '../components/OnTheWay'
import { ChangeStatus, type UserChange } from '../components/userChange'
import { ErrorText, Modal, StatusBadge } from '../components/ui'
import { directNumbers, emailProblem, extensionProblem, nameProblem, newUserKey, nextExtension, voicemailUses, withDirect } from '../lib/users'
import { formOf, formProblem, rulesOf, sameForm } from '../lib/callrules'
import { useCallPreview } from '../lib/useCallPreview'
import { useLoad } from '../lib/useLoad'
import { useOnTheWay } from '../lib/useOnTheWay'

type Save = (fn: (d: Draft) => Draft) => Promise<{ summary: PhoneSystemSummary } | { error: string }>

/** What a form field says about itself: its problem (once the person has tried to go on) tied to the field for screen readers. */
function Field({ id, label, hint, problem, children }: { id: string; label: string; hint?: string; problem?: string | null; children: ReactNode }) {
  return (
    <div className="ph-field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <small className="ph-hint" id={`${id}-hint`}>{hint}</small>}
      {problem && <small className="ph-error" id={`${id}-problem`}>{problem}</small>}
    </div>
  )
}
const describedBy = (id: string, hint?: boolean, problem?: string | null) => [hint ? `${id}-hint` : '', problem ? `${id}-problem` : ''].filter(Boolean).join(' ') || undefined

/** While a change is being made the dialog shows how it goes instead of the form. When the form comes back (the change was refused, or the person went back from a question),
 *  the focus returns to the button they pressed, so the keyboard is never dropped to the page behind. */
function useReturnFocus(away: boolean, button: React.RefObject<HTMLButtonElement | null>) {
  const was = useRef(false)
  useEffect(() => {
    if (was.current && !away) button.current?.focus()
    was.current = away
  }, [away, button])
}

/** The numbers a person can pick as a user's direct number, as a select: none (the site's number shows) or one of the phone system's. */
function DirectSelect({ id, value, onChange, numbers, away }: { id: string; value: string; onChange: (v: string) => void; numbers: string[]; away: ReadonlySet<string> }) {
  return (
    <>
      <select id={id} className="ph-input" value={value} onChange={(e) => onChange(e.target.value)} aria-describedby={`${id}-hint${numbers.some((n) => away.has(n)) ? ` ${id}-away` : ''}`}>
        <option value="">None: show the site’s number</option>
        {numberOptions(numbers, away)}
      </select>
      <StillThere id={`${id}-away`} numbers={numbers} away={away} />
    </>
  )
}
/** What calling a ring group does, by the group's own way of ringing. */
const ringWords = (group: string, strategy?: 'simultaneous' | 'sequence'): string =>
  strategy === 'sequence' ? `Calls to “${group}” ring one person after another, in the order of its list. They go at the end.` : `Calls to “${group}” ring everyone in it at once.`
const DIRECT_HINT = 'The number their outside calls show. It must be one of the organization’s numbers.'

/** "Add user": one person into the phone system (name, extension, and the few choices that matter). Pressing Add saves them and puts them on the phones, in this
 *  same dialog (components/userChange.tsx): what it is doing, then that they are on the phone system, or what went wrong and what was kept. With "Also set up a phone
 *  for them" it goes straight on to Add phones once they are there. */
export function AddUserModal({ ps, sites, save, saving, uc, canEnroll, reaches, wholeOrg, onClose }: {
  ps: PhoneSystemSummary; sites: Site[]; save: Save; saving: boolean; uc: UserChange; canEnroll: boolean
  /** Whether this person may build at a site (the sites offered are those), and whether they may change the whole organization's parts (ring groups). */
  reaches: (site: string) => boolean; wholeOrg: boolean; onClose: () => void
}) {
  const path = useOrgPath()
  const id = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  const extRef = useRef<HTMLInputElement>(null)
  const siteRef = useRef<HTMLSelectElement>(null)
  const emailRef = useRef<HTMLInputElement>(null)
  const d = ps.draft
  const siteIds = Object.keys(d.sites ?? {}).filter(reaches)
  const siteName = (s: string) => sites.find((x) => x.id === s)?.name ?? s
  // A ring group is the whole organization's, not a site's: a person limited to some sites may not change one, so it is not offered to them.
  const groups = wholeOrg ? Object.keys(d.groups ?? {}) : []
  const [name, setName] = useState('')
  const [site, setSite] = useState(siteIds.length === 1 ? siteIds[0] : '')
  const [ext, setExt] = useState<string | null>(null)             // null: not typed in, so the suggestion follows the site
  const [email, setEmail] = useState('')
  const [direct, setDirect] = useState('')
  const { away } = useOnTheWay()
  const [voicemail, setVoicemail] = useState(true)
  const [group, setGroup] = useState(groups.includes('everyone') ? 'everyone' : '')
  const [tried, setTried] = useState(false)
  const [phoneToo, setPhoneToo] = useState(false)
  const navigate = useNavigate()
  const suggestion = nextExtension(d, site)
  const extension = ext ?? suggestion
  const problem = {
    name: nameProblem(name),
    extension: extensionProblem(extension, d, site),
    site: site ? null : 'Choose the site this person works at.',
    email: emailProblem(email),
  }
  const first = problem.name ? nameRef : problem.site ? siteRef : problem.extension ? extRef : problem.email ? emailRef : null
  const { flow, view } = uc
  const going = !!flow && view?.kind !== 'refused'                     // saving, publishing or told: this dialog shows that, not the form
  const done = view?.kind === 'done'
  const submitRef = useRef<HTMLButtonElement>(null)
  useReturnFocus(going, submitRef)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (saving) return
    if (first) { setTried(true); first.current?.focus(); return }
    const key = newUserKey(name, d)
    const user: DraftUser = { name: name.trim(), site, extension, voicemail, ...(email.trim() ? { email: email.trim() } : {}), ...(direct ? { direct_number: direct, show: 'direct' } : {}) }
    await uc.start({
      verb: 'add', key, name: user.name, extension,
      save: () => save((doc) => ({
        ...doc,
        users: { ...doc.users, [key]: user },
        ...(group && doc.groups?.[group] ? { groups: { ...doc.groups, [group]: { ...doc.groups[group], members: [...doc.groups[group].members, key] } } } : {}),
      })),
      ...(canEnroll ? { phoneAt: path(`/phones/add?site=${site}&user=${key}`), ...(phoneToo ? { phone: true } : {}) } : {}),
    })
  }
  // They are on the phone system: on to Add phones with them chosen, with nothing more to press (a dialog closed meanwhile does not take the person anywhere).
  const next = flow?.spec.phone ? flow.spec.phoneAt : undefined
  useEffect(() => { if (done && next) navigate(next) }, [done, next, navigate])
  const show = (p: string | null, always = false) => (tried || always ? p : null)
  return (
    <Modal title={done ? 'User added' : 'Add user'} onClose={onClose}>
      {going ? <ChangeStatus uc={uc} variant="dialog" overview={path('/phone-system')} onDone={onClose} />
        : <form onSubmit={(e) => void submit(e)} noValidate>
        <p className="ph-hint">{uc.held ? `Adds one person to the phone system. ${uc.held}` : 'Adds one person to the phone system and puts them on the phones.'}</p>
        <Field id={`${id}-name`} label="Name" problem={show(problem.name)}>
          <input id={`${id}-name`} ref={nameRef} className="ph-input" autoFocus required maxLength={100} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)}
            aria-invalid={!!show(problem.name)} aria-describedby={describedBy(`${id}-name`, false, show(problem.name))} />
        </Field>
        <Field id={`${id}-site`} label="Site" problem={show(problem.site)}>
          <select id={`${id}-site`} ref={siteRef} className="ph-input" required value={site} onChange={(e) => setSite(e.target.value)} aria-invalid={!!show(problem.site)}
            aria-describedby={describedBy(`${id}-site`, false, show(problem.site))}>
            {siteIds.length !== 1 && <option value="">Choose a site…</option>}
            {siteIds.map((s) => <option key={s} value={s}>{siteName(s)}</option>)}
          </select>
        </Field>
        <Field id={`${id}-ext`} label="Extension" hint={ext === null && suggestion ? `The next free number is ${suggestion}. Change it if you like.` : 'The number people dial to reach them.'}
          problem={show(problem.extension, ext !== null)}>
          <input id={`${id}-ext`} ref={extRef} className="ph-input" inputMode="numeric" maxLength={5} autoComplete="off" value={extension}
            onChange={(e) => setExt(e.target.value.replace(/\D/g, '').slice(0, 5))} aria-invalid={!!show(problem.extension, ext !== null)}
            aria-describedby={describedBy(`${id}-ext`, true, show(problem.extension, ext !== null))} />
        </Field>
        <Field id={`${id}-email`} label="Email (optional)" hint="Voicemail messages are sent here." problem={show(problem.email)}>
          <input id={`${id}-email`} ref={emailRef} className="ph-input" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)}
            aria-invalid={!!show(problem.email)} aria-describedby={describedBy(`${id}-email`, true, show(problem.email))} />
        </Field>
        <Field id={`${id}-direct`} label="Direct number (optional)" hint={DIRECT_HINT}>
          <DirectSelect id={`${id}-direct`} value={direct} onChange={setDirect} numbers={directNumbers(d)} away={away} />
        </Field>
        {groups.length > 0 && (
          <Field id={`${id}-group`} label="Also add them to" hint={group ? ringWords(group, d.groups?.[group]?.strategy) : 'A ring group rings its people when someone calls it.'}>
            <select id={`${id}-group`} className="ph-input" value={group} onChange={(e) => setGroup(e.target.value)} aria-describedby={`${id}-group-hint`}>
              <option value="">no ring group</option>
              {groups.map((g) => <option key={g} value={g}>{g}</option>)}
            </select>
          </Field>
        )}
        <label className="ph-check"><input type="checkbox" checked={voicemail} onChange={(e) => setVoicemail(e.target.checked)} /> Give them a voicemail box</label>
        {canEnroll && <label className="ph-check"><input type="checkbox" checked={phoneToo} onChange={(e) => setPhoneToo(e.target.checked)} /> Also set up a phone for them</label>}
        <ErrorText>{view?.kind === 'refused' ? view.error : tried && first ? 'Fix the marked fields, then add the user.' : null}</ErrorText>
        <div className="ph-modal-footer">
          <button type="button" className="ph-btn ph-btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" ref={submitRef} className="ph-btn" aria-disabled={saving}>{saving ? 'Adding…' : 'Add user'}</button>
        </div>
      </form>}
    </Modal>
  )
}

/** Edit: name, email, direct number and voicemail. The extension is shown and not changed here: the phone is set up for it. Save puts the change on the phones, in this
 *  same dialog (components/userChange.tsx). */
export function EditUserModal({ id, user, draft, save, saving, uc, onClose }: {
  id: string; user: DraftUser; draft: Draft; save: Save; saving: boolean; uc: UserChange; onClose: () => void
}) {
  const uid = useId()
  const path = useOrgPath()
  const nameRef = useRef<HTMLInputElement>(null)
  const emailRef = useRef<HTMLInputElement>(null)
  const [name, setName] = useState(user.name)
  const [email, setEmail] = useState(user.email ?? '')
  const [direct, setDirect] = useState(user.direct_number ?? '')
  const { away } = useOnTheWay()
  const [voicemail, setVoicemail] = useState(user.voicemail !== false)
  const [tried, setTried] = useState(false)
  const [noCheck, setNoCheck] = useState(false)
  const { current } = useTenant()
  // "When someone calls": the person's own ring time and where a call goes when nobody answers. The API says what the form's settings would do (its sentence is made by the
  // same resolution the phones are built from), and what would stop them going to the phones.
  const [calls, setCalls] = useState(() => formOf(user.call_rules, id))
  const callsProblem = formProblem(calls)
  const callsDirty = !sameForm(calls, formOf(user.call_rules, id))
  const newRules = callsProblem ? null : rulesOf(calls, user.call_rules, id)
  const preview = useCallPreview(`/tenants/${current!.id}`, 'user', id, newRules, voicemail, !!callsProblem)
  const callsRef = useRef<HTMLFieldSetElement>(null)
  const callsBlocked = !!callsProblem || (callsDirty && preview.fresh && (preview.preview?.problems.length ?? 0) > 0)
  const problem = { name: nameProblem(name, user.name), email: emailProblem(email) }
  const first = problem.name ? nameRef : problem.email ? emailRef : null
  const numbers = [...new Set([...directNumbers(draft, id), ...(user.direct_number ? [user.direct_number] : [])])].sort()
  // Switching their voicemail off while a number, menu or ring group still sends callers to it would leave those callers at a box that does not answer.
  const uses = user.voicemail !== false && !voicemail ? voicemailUses(draft, id) : []
  const voicemailRef = useRef<HTMLInputElement>(null)
  const { flow, view } = uc
  const going = !!flow && view?.kind !== 'refused'                     // saving, publishing or told: this dialog shows that, not the form
  const submitRef = useRef<HTMLButtonElement>(null)
  useReturnFocus(going, submitRef)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (saving) return
    if (uses.length) { setTried(true); voicemailRef.current?.focus(); return }
    if (first) { setTried(true); first.current?.focus(); return }
    // A call setting that is not complete, or that the phones would refuse, is said here and not saved. The answer for what the form says now is waited for: a setting
    // the phones would refuse is never saved on a guess (a change typed a moment ago, or an answer that did not come).
    setNoCheck(false)
    const answer = callsProblem || !callsDirty ? null : await preview.check()           // settings left as they were are not asked about again
    if (!callsProblem && callsDirty && !answer) { setNoCheck(true); return }
    if (callsProblem || (answer?.problems.length ?? 0) > 0) {
      setTried(true)
      // To the field the problem is about: the one marked, else the first.
      window.setTimeout(() => (callsRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]') ?? callsRef.current?.querySelector<HTMLElement>('select'))?.focus(), 0)
      return
    }
    // A direct number that is still with the old provider rings them already (an import can say so), and their calls can't show it yet: left alone, it stays like that.
    const base = { ...user, name: name.trim(), voicemail }
    const { email: _email, call_rules: _rules, ...rest } = away.has(direct) && direct === user.direct_number && user.show === 'site' ? base : withDirect(base, direct)
    await uc.start({
      verb: 'edit', key: id, name: name.trim(), extension: user.extension,
      save: () => save((doc) => ({ ...doc, users: { ...doc.users, [id]: { ...rest, ...(email.trim() ? { email: email.trim() } : {}), ...(newRules ? { call_rules: newRules } : user.call_rules ? { call_rules: null } : {}) } } })),
    })
  }
  return (
    <Modal title={`Edit ${user.name}`} onClose={onClose}>
      {going ? <ChangeStatus uc={uc} variant="dialog" overview={path('/phone-system')} onDone={onClose} /> : <form onSubmit={(e) => void submit(e)} noValidate>
        <Field id={`${uid}-name`} label="Name" problem={tried ? problem.name : null}>
          <input id={`${uid}-name`} ref={nameRef} className="ph-input" autoFocus required maxLength={100} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)}
            aria-invalid={tried && !!problem.name} aria-describedby={describedBy(`${uid}-name`, false, tried ? problem.name : null)} />
        </Field>
        <Field id={`${uid}-ext`} label="Extension" hint="The extension can’t be changed here: their phone is set up for it. To use another number, add a new user and remove this one.">
          <input id={`${uid}-ext`} className="ph-input pv-readonly" readOnly value={user.extension} aria-describedby={`${uid}-ext-hint`} />
        </Field>
        <Field id={`${uid}-email`} label="Email (optional)" hint="Voicemail messages are sent here." problem={tried ? problem.email : null}>
          <input id={`${uid}-email`} ref={emailRef} className="ph-input" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)}
            aria-invalid={tried && !!problem.email} aria-describedby={describedBy(`${uid}-email`, true, tried ? problem.email : null)} />
        </Field>
        <Field id={`${uid}-direct`} label="Direct number (optional)" hint={DIRECT_HINT}>
          <DirectSelect id={`${uid}-direct`} value={direct} onChange={setDirect} numbers={numbers} away={away} />
        </Field>
        <label className="ph-check"><input ref={voicemailRef} type="checkbox" checked={voicemail} onChange={(e) => setVoicemail(e.target.checked)}
          aria-describedby={`${uid}-vm-hint${uses.length ? ` ${uid}-vm-problem` : ''}`} /> Their voicemail box answers</label>
        <small className="ph-hint" id={`${uid}-vm-hint`}>{voicemail ? 'A caller who gets no answer can leave a message.'
          : 'Callers can’t leave a message. Their saved messages are kept. A call nobody answers goes where “If they don’t answer” says below, or the call ends.'}</small>
        {uses.length > 0 && <small className="ph-error" id={`${uid}-vm-problem`} role={tried ? 'alert' : undefined}>Callers are still sent to their voicemail by {uses.join(', ')}. Change where those calls go first
          (<Link to={path('/call-flows')}>Call flows</Link>), then switch their voicemail off.</small>}
        <fieldset className="pv-cr-set" ref={callsRef}>
          <legend>When someone calls</legend>
          <CallRulesFields id={`${uid}-calls`} scope="user" draft={draft} self={id} voicemail={voicemail} form={calls} onChange={setCalls} preview={preview.preview} fresh={preview.fresh}
            failed={preview.failed} tried={tried} />
          <small className="ph-hint">This applies when someone calls this person directly. Ring groups use their own time.</small>
        </fieldset>
        <p className="ph-hint">{uc.held ?? 'Saving puts the change on the phones.'}</p>
        <ErrorText>{view?.kind === 'refused' ? view.error : tried && first ? 'Fix the marked fields, then save.' : noCheck ? 'Can’t check the call settings just now, so nothing was saved. Try again.' : tried && callsBlocked ? 'Fix the call settings, then save.' : null}</ErrorText>
        <div className="ph-modal-footer">
          <button type="button" className="ph-btn ph-btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" ref={submitRef} className="ph-btn" aria-disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        </div>
      </form>}
    </Modal>
  )
}

/** Remove: asks the API whether this user may go before offering the button; says exactly what pressing it does to the phones; and, when it may not, says why
 *  in the API's own sentence with the place to go next. Pressing it takes them out and puts that on the phones, in this same dialog (components/userChange.tsx). */
export function RemoveUserModal({ base, id, user, published, uc, remove, onClose }: {
  base: string; id: string; user: DraftUser; published: boolean; uc: UserChange; remove: () => Promise<{ summary: PhoneSystemSummary } | { error: string }>; onClose: () => void
}) {
  const { api } = useAuth()
  const path = useOrgPath()
  const check = useLoad(() => api.get<UserRemoval>(`${base}/phone-system/users/${id}/removal`), [api, base, id])
  const { flow, view } = uc
  const going = !!flow && view?.kind !== 'refused'
  const go = useRef<HTMLButtonElement>(null)
  useReturnFocus(going, go)
  const verdict = check.data
  return (
    <Modal title={`Remove ${user.name}`} onClose={onClose}>
      {going ? <ChangeStatus uc={uc} variant="dialog" overview={path('/phone-system')} onDone={onClose} /> : <>
        {check.loading && !verdict && <p className="ph-hint" role="status">Checking whether {user.name} can be removed…</p>}
        <ErrorText>{check.error}</ErrorText>
        {verdict && !verdict.ok && (
          <>
            <p role="alert"><StatusBadge tone="warning">Can’t be removed yet</StatusBadge> {verdict.reason}</p>
            {verdict.code === 'user_has_phone' && <p><Link to={path('/phones')}>Go to Phones</Link></p>}
            {verdict.code === 'user_in_use' && <p><Link to={path('/call-flows')}>Go to Call flows</Link></p>}
          </>
        )}
        {verdict?.ok && (
          <>
            <p>This takes <strong>{user.name}</strong> (extension {user.extension}) out of the phone system.</p>
            {verdict.note && <p className="ph-hint">{verdict.note}</p>}
            {published
              ? <p>Extension {user.extension} and {user.name}’s voicemail box are deleted from the phones {uc.held ? 'after the maintenance' : 'as soon as you press the button'}, and the number can be used again.{uc.held && ` ${uc.held}`}</p>
              : <p>They have not been put on the phones, so nothing on the phones changes. They just come off this list.</p>}
            <ErrorText>{view?.kind === 'refused' ? view.error : null}</ErrorText>
          </>
        )}
        <div className="ph-modal-footer">
          <button className="ph-btn ph-btn-ghost" onClick={onClose}>{verdict?.ok ? 'Cancel' : 'Done'}</button>
          {verdict?.ok && <button ref={go} className="ph-btn ph-btn-danger" onClick={() => void uc.start({ verb: 'remove', key: id, name: user.name, extension: user.extension, save: remove })}>Remove {user.name}</button>}
        </div>
      </>}
    </Modal>
  )
}
