import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath } from '../auth/TenantContext'
import type { Draft, DraftUser, PhoneSystemSummary, Site, UserRemoval } from '../api/types'
import { PublishStatus, whyNotPublishable, type usePublish } from '../components/publish'
import { ErrorText, Modal, StatusBadge } from '../components/ui'
import { phone } from '../lib/format'
import { directNumbers, emailProblem, extensionProblem, nameProblem, newUserKey, nextExtension, withDirect } from '../lib/users'
import { useLoad } from '../lib/useLoad'

type Change = (fn: (d: Draft) => Draft) => Promise<boolean>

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

/** The numbers a person can pick as a user's direct number, as a select: none (the site's number shows) or one of the phone system's. */
function DirectSelect({ id, value, onChange, numbers }: { id: string; value: string; onChange: (v: string) => void; numbers: string[] }) {
  return (
    <select id={id} className="ph-input" value={value} onChange={(e) => onChange(e.target.value)} aria-describedby={`${id}-hint`}>
      <option value="">None: show the site’s number</option>
      {numbers.map((n) => <option key={n} value={n}>{phone(n)}</option>)}
    </select>
  )
}
const DIRECT_HINT = 'The number their outside calls show. It must be one of the organization’s numbers.'

/** "Add user": one person into the draft (name, extension, and the few choices that matter), then, in the same dialog, what comes next: publish now,
 *  and add their phone. The draft is saved the way every other change on the page is (`change`); nothing reaches the phones until it is published. */
export function AddUserModal({ ps, sites, change, saving, error, pub, canEnroll, onClose }: {
  ps: PhoneSystemSummary; sites: Site[]; change: Change; saving: boolean; error: string | null; pub: ReturnType<typeof usePublish>; canEnroll: boolean; onClose: () => void
}) {
  const path = useOrgPath()
  const id = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  const extRef = useRef<HTMLInputElement>(null)
  const siteRef = useRef<HTMLSelectElement>(null)
  const emailRef = useRef<HTMLInputElement>(null)
  const d = ps.draft
  const siteIds = Object.keys(d.sites ?? {})
  const siteName = (s: string) => sites.find((x) => x.id === s)?.name ?? s
  const groups = Object.keys(d.groups ?? {})
  const [name, setName] = useState('')
  const [site, setSite] = useState(siteIds.length === 1 ? siteIds[0] : '')
  const [ext, setExt] = useState<string | null>(null)             // null: not typed in, so the suggestion follows the site
  const [email, setEmail] = useState('')
  const [direct, setDirect] = useState('')
  const [voicemail, setVoicemail] = useState(true)
  const [group, setGroup] = useState(groups.includes('everyone') ? 'everyone' : '')
  const [tried, setTried] = useState(false)
  const [added, setAdded] = useState<{ key: string; name: string; site: string; extension: string } | null>(null)
  const suggestion = nextExtension(d, site)
  const extension = ext ?? suggestion
  const problem = {
    name: nameProblem(name),
    extension: extensionProblem(extension, d, site),
    site: site ? null : 'Choose the site this person works at.',
    email: emailProblem(email),
  }
  const first = problem.name ? nameRef : problem.site ? siteRef : problem.extension ? extRef : problem.email ? emailRef : null
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (first) { setTried(true); first.current?.focus(); return }
    const key = newUserKey(name, d)
    const user: DraftUser = { name: name.trim(), site, extension, voicemail, ...(email.trim() ? { email: email.trim() } : {}), ...(direct ? { direct_number: direct, show: 'direct' } : {}) }
    const ok = await change((doc) => ({
      ...doc,
      users: { ...doc.users, [key]: user },
      ...(group && doc.groups?.[group] ? { groups: { ...doc.groups, [group]: { ...doc.groups[group], members: [...doc.groups[group].members, key] } } } : {}),
    }))
    if (ok) setAdded({ key, name: user.name, site, extension })
  }
  const show = (p: string | null, always = false) => (tried || always ? p : null)
  return (
    <Modal title={added ? 'User added' : 'Add user'} onClose={onClose}>
      {added ? <AddedBody ps={ps} added={added} pub={pub} canEnroll={canEnroll} enrollPath={path(`/phones/add?site=${added.site}&user=${added.key}`)} onClose={onClose} /> : <form onSubmit={(e) => void submit(e)} noValidate>
        <p className="ph-hint">Adds one person to the phone system. The phones get them when you publish, which you can do next.</p>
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
          <DirectSelect id={`${id}-direct`} value={direct} onChange={setDirect} numbers={directNumbers(d)} />
        </Field>
        {groups.length > 0 && (
          <Field id={`${id}-group`} label="Also add them to" hint="Calls to a ring group ring everyone in it at once.">
            <select id={`${id}-group`} className="ph-input" value={group} onChange={(e) => setGroup(e.target.value)} aria-describedby={`${id}-group-hint`}>
              <option value="">no ring group</option>
              {groups.map((g) => <option key={g} value={g}>{g}</option>)}
            </select>
          </Field>
        )}
        <label className="ph-check"><input type="checkbox" checked={voicemail} onChange={(e) => setVoicemail(e.target.checked)} /> Give them a voicemail box</label>
        <ErrorText>{error ?? (tried && first ? 'Fix the marked fields, then add the user.' : null)}</ErrorText>
        <div className="ph-modal-footer">
          <button type="button" className="ph-btn ph-btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="ph-btn" disabled={saving}>{saving ? 'Adding…' : 'Add user'}</button>
        </div>
      </form>}
    </Modal>
  )
}

/** After a user is added: they are in the draft and not on the phones. Publish now, then add their phone (a phone can only be added for a user who is
 *  already on the phone system, so that button waits for the publish). */
function AddedBody({ ps, added, pub, canEnroll, enrollPath, onClose }: {
  ps: PhoneSystemSummary; added: { key: string; name: string; extension: string }; pub: ReturnType<typeof usePublish>; canEnroll: boolean; enrollPath: string; onClose: () => void
}) {
  const path = useOrgPath()
  const said = useRef<HTMLParagraphElement>(null)
  useEffect(() => { said.current?.focus() }, [])           // the form this replaces had the focus: the news takes it
  const waiting = ps.unpublished ? ps.unpublished.users.length + ps.unpublished.removed.length : 1
  const onPhones = ps.published_version !== null && !!ps.unpublished && !ps.unpublished.users.includes(added.key)
  const why = whyNotPublishable(ps, pub.inFlight)
  return (
    <>
      <p role="status" tabIndex={-1} ref={said}><strong>{added.name}</strong> is added with extension {added.extension}. {onPhones ? 'They are on the phones.' : 'They are not on the phones yet.'}</p>
      {!onPhones && (
        <p className="ph-hint">Adding a user changes the phone system you are building. The phones only get the change when you publish it.
          {waiting > 1 ? ` Publishing also sends the other ${waiting - 1} change${waiting - 1 === 1 ? '' : 's'} waiting.` : ''}</p>
      )}
      <PublishStatus version={pub.last} />
      <ErrorText>{pub.error}</ErrorText>
      {!onPhones && !pub.last && why && <p className="ph-hint">It can’t be published yet. {why} <Link to={path('/phone-system')}>Open the Overview</Link></p>}
      {onPhones && canEnroll && <p className="ph-hint">Next, add their phone: scan the barcode on its box, or type its MAC and serial.</p>}
      {!onPhones && canEnroll && <p className="ph-hint">To add a phone for {added.name}, publish first: a phone can only be added for someone who is already on the phones.</p>}
      {!canEnroll && <p className="ph-hint">Your role does not include adding phones. An admin adds {added.name}’s phone.</p>}
      <div className="ph-modal-footer">
        <button className="ph-btn ph-btn-ghost" onClick={onClose}>Done</button>
        {canEnroll && (onPhones
          ? <Link className="ph-btn" to={enrollPath}>Add a phone for {added.name}</Link>
          : <button className="ph-btn ph-btn-secondary" disabled aria-disabled="true">Add a phone for {added.name}</button>)}
        {!onPhones && <button className="ph-btn" disabled={pub.busy || !!why} onClick={() => void pub.publish()}>{pub.busy ? 'Publishing…' : 'Publish to the phones now'}</button>}
      </div>
    </>
  )
}

/** Edit: name, email, direct number and voicemail. The extension is shown and not changed here: the phone is set up for it. */
export function EditUserModal({ id, user, draft, change, saving, error, onClose }: {
  id: string; user: DraftUser; draft: Draft; change: Change; saving: boolean; error: string | null; onClose: () => void
}) {
  const uid = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  const emailRef = useRef<HTMLInputElement>(null)
  const [name, setName] = useState(user.name)
  const [email, setEmail] = useState(user.email ?? '')
  const [direct, setDirect] = useState(user.direct_number ?? '')
  const [voicemail, setVoicemail] = useState(user.voicemail !== false)
  const [tried, setTried] = useState(false)
  const problem = { name: nameProblem(name), email: emailProblem(email) }
  const first = problem.name ? nameRef : problem.email ? emailRef : null
  const numbers = [...new Set([...directNumbers(draft, id), ...(user.direct_number ? [user.direct_number] : [])])].sort()
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (first) { setTried(true); first.current?.focus(); return }
    const { email: _email, ...rest } = withDirect({ ...user, name: name.trim(), voicemail }, direct)
    const ok = await change((doc) => ({ ...doc, users: { ...doc.users, [id]: { ...rest, ...(email.trim() ? { email: email.trim() } : {}) } } }))
    if (ok) onClose()
  }
  return (
    <Modal title={`Edit ${user.name}`} onClose={onClose}>
      <form onSubmit={(e) => void submit(e)} noValidate>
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
          <DirectSelect id={`${uid}-direct`} value={direct} onChange={setDirect} numbers={numbers} />
        </Field>
        <label className="ph-check"><input type="checkbox" checked={voicemail} onChange={(e) => setVoicemail(e.target.checked)} /> Their voicemail box answers</label>
        <p className="ph-hint">The phones get these changes when you publish.</p>
        <ErrorText>{error ?? (tried && first ? 'Fix the marked fields, then save.' : null)}</ErrorText>
        <div className="ph-modal-footer">
          <button type="button" className="ph-btn ph-btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="ph-btn" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        </div>
      </form>
    </Modal>
  )
}

/** Remove: asks the API whether this user may go before offering the button; says exactly what the next publish will do; and, when it may not, says why
 *  in the API's own sentence with the place to go next. */
export function RemoveUserModal({ base, id, user, published, onRemoved, onClose }: {
  base: string; id: string; user: DraftUser; published: boolean; onRemoved: () => Promise<void>; onClose: () => void
}) {
  const { api } = useAuth()
  const path = useOrgPath()
  const check = useLoad(() => api.get<UserRemoval>(`${base}/phone-system/users/${id}/removal`), [api, base, id])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const go = async () => {
    setBusy(true); setError(null)
    try { await api.del(`${base}/phone-system/users/${id}`); await onRemoved() } catch (e) { setError(e instanceof Error ? e.message : String(e)); setBusy(false) }
  }
  const verdict = check.data
  return (
    <Modal title={`Remove ${user.name}`} onClose={onClose}>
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
          {published
            ? <p>At the next publish, extension {user.extension} and {user.name}’s voicemail box are deleted from the phones, and the number can be used again. Until you publish, the phones keep working as they are.</p>
            : <p>They have not been published, so nothing on the phones changes. They just come off this list.</p>}
          <ErrorText>{error}</ErrorText>
        </>
      )}
      <div className="ph-modal-footer">
        <button className="ph-btn ph-btn-ghost" onClick={onClose}>{verdict?.ok ? 'Cancel' : 'Done'}</button>
        {verdict?.ok && <button className="ph-btn ph-btn-danger" disabled={busy} onClick={() => void go()}>{busy ? 'Removing…' : `Remove ${user.name}`}</button>}
      </div>
    </Modal>
  )
}
