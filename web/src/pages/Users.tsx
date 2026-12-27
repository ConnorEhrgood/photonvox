import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { Draft, DraftSite, DraftUser, LinkBody, Linked, PhoneSystemSummary, Ring, Site, Unpublished } from '../api/types'
import { useDraft } from '../components/draft'
import { PeopleButton, PeopleTable, usePeople } from '../components/PeopleTable'
import { PublishStatus, usePublish, whyNotPublishable } from '../components/publish'
import { ChangeStatus, useUserChange } from '../components/userChange'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { plural } from '../lib/format'
import type { Around } from '../lib/people'
import { useOnTheWay } from '../lib/useOnTheWay'
import { alsoSent, directNumbers } from '../lib/users'
import { useLoad } from '../lib/useLoad'
import { refusedRows } from './Setup'
import { AddUserModal, EditUserModal, RemoveUserModal } from './UserForms'
import { AppCell, AppModal, reaches, suggestedLinks, useAppAdmin } from './UsersApp'
import { Find, FIND_FROM, matches } from '../components/Find'

/** Where calls ring (docs/A1-PLAN.md D10), as the select offers it. */
export const RINGS: [Ring, string][] = [['everywhere', 'Everywhere'], ['app', 'PhotonVox app only'], ['desk', 'Desk phone only']]
/** On a phone system taken over in place, "everywhere" means the engine's own setting, which may have been set by hand there (D11). */
export const ringLabel = (r?: Ring, adopted = false): string =>
  adopted && (r ?? 'everywhere') === 'everywhere' ? 'As set on the engine' : (RINGS.find(([k]) => k === (r ?? 'everywhere')) ?? RINGS[0])[1]
/** Shown under "app only" for a person with no app device: nothing else rings, so they miss their calls. Where those calls go is the
 *  site's choice when nobody answers (voicemail or hang up) and the person's own voicemail. Without the device list (it needs
 *  vox.phone.enroll), every app-only user is shown it. */
export const APP_ONLY_VOICEMAIL = 'Calls will go to voicemail until this person sets up the app.'
export const APP_ONLY_UNANSWERED = 'Calls will go unanswered until this person sets up the app.'
export const appOnlyNote = (u: DraftUser, site?: DraftSite): string =>
  u.voicemail !== false && (site?.unreachable ?? 'voicemail') === 'voicemail' ? APP_ONLY_VOICEMAIL : APP_ONLY_UNANSWERED

/** The phone system's people (the draft: what the next publish will put on the phones), where each one's calls ring, who uses the
 *  PhotonVox app for them (admins), and bulk import into it. */
export function UsersPage() {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const base = `/tenants/${current!.id}`
  const { ps, change, save, saving, error, canBuild } = useDraft()
  const sites = useLoad(() => api.get<Site[]>(`${base}/sites`), [api, base])
  const path = useOrgPath()
  const pub = usePublish(base, ps)
  const uc = useUserChange(ps, pub)
  const [importing, setImporting] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  // The user being removed, as they were when Remove was pressed: the dialog goes on showing the change after they are out of the list.
  const [removing, setRemoving] = useState<{ id: string; user: DraftUser; published: boolean } | null>(null)
  const admin = useAppAdmin(can('vox.phone.enroll'), base)
  const [managing, setManaging] = useState<string | null>(null)
  const [linking, setLinking] = useState(false)
  const [linkError, setLinkError] = useState<string | null>(null)
  // A version went to the phones (this page's change or its Publish button): who is on the phones, and so who the app can be set up for, has changed.
  const livePublished = ps.data?.published_version
  const seenPublished = useRef(livePublished)
  useEffect(() => {
    const was = seenPublished.current
    seenPublished.current = livePublished
    if (was !== undefined && livePublished !== undefined && was !== livePublished) void admin.reload()          // not the first load: the page's own reads have it
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [livePublished])
  const suggested = suggestedLinks(admin.links.data)
  const linkAll = async () => {
    setLinking(true)
    setLinkError(null)
    try {
      for (const u of suggested) await api.put<Linked>(`${base}/phone-system/users/${u.user}/link`, { person_id: u.suggested[0].person_id } satisfies LinkBody)
    } catch (e) {
      setLinkError(e instanceof Error ? e.message : String(e))
    }
    await admin.reload()
    setLinking(false)
  }
  const appShown = admin.links.data !== null && admin.links.data !== undefined
  const managed = managing === null ? undefined : admin.row(managing)
  const siteName = Object.fromEntries((sites.data ?? []).map((s) => [s.id, s.name]))
  const users = Object.entries(ps.data?.draft.users ?? {}).sort((a, b) => a[1].extension.localeCompare(b[1].extension, undefined, { numeric: true }))
  const [find, setFind] = useState('')
  const listed = users.filter(([, u]) => matches(find, u.name, u.extension, u.email, siteName[u.site], u.direct_number))
  const adopted = !!ps.data?.adopted
  // Where calls ring is a choice only where the engine serves the PhotonVox app (its instance has a gateway: A1 lands dormant) and the phone
  // system was built by PhotonVox (one taken over in place keeps the engine's own: D11). Elsewhere the column shows only to put back a
  // choice the server refuses there.
  const ringable = !!ps.data?.apps && !adopted
  const ringShown = ringable || users.some(([, u]) => (u.ring ?? 'everywhere') !== 'everywhere')
  const ringProblem = Object.fromEntries((ps.data?.problems ?? []).filter((x) => /^users\.[^.]+\.ring$/.test(x.path)).map((x) => [x.path.slice(6, -5), x.message]))
  const waiting = ps.data?.unpublished
  const added = new Set(waiting?.added ?? [])
  const changed = new Set(waiting?.users ?? [])
  const whyNot = ps.data ? whyNotPublishable(ps.data, pub.inFlight) : null
  const dialog = adding || importing || editing !== null || removing !== null
  // The dialog of a change that is still going can be closed: the change carries on and the page shows how it goes (below), so nothing is abandoned silently.
  const closeDialog = () => { uc.close(); setAdding(false); setEditing(null); setRemoving(null) }
  const open = (go: () => void) => { uc.reset(); go() }
  /** Taking a user out of the draft, and the phone system as it is then (the DELETE answers with it, but not through the client's `del`). */
  const removeUser = (key: string) => async (): Promise<{ summary: PhoneSystemSummary } | { error: string }> => {
    try {
      await api.del(`${base}/phone-system/users/${key}`)
      const summary = await api.get<PhoneSystemSummary>(`${base}/phone-system`)
      await ps.reload()
      return { summary }
    } catch (e) { return { error: e instanceof Error ? e.message : String(e) } }
  }
  const setRing = (id: string, u: DraftUser, ring: Ring) => change((d) => ({ ...d, users: { ...d.users, [id]: { ...u, ring } } }))
  return (
    <>
      <PageHeader title="Users">
        {suggested.length > 0 && (
          <button className="ph-btn ph-btn-secondary" disabled={linking} onClick={() => void linkAll()}>
            Link all suggested ({suggested.length})
          </button>
        )}
        {ps.data && canBuild && <button className="ph-btn ph-btn-secondary" onClick={() => setImporting(true)}>Import users</button>}
        {ps.data && canBuild && waiting?.changed && (
          <button className="ph-btn ph-btn-secondary" disabled={pub.busy || uc.working || !!whyNot} onClick={() => void pub.publish()}>{pub.busy ? 'Publishing…' : 'Publish'}</button>
        )}
        {ps.data && canBuild && <button className="ph-btn" disabled={uc.working} onClick={() => open(() => setAdding(true))}>Add user</button>}
      </PageHeader>
      <ErrorText>{ps.error}</ErrorText>
      <ErrorText>{linkError}</ErrorText>
      <ErrorText>{pub.error}</ErrorText>
      {!dialog && uc.view && <ChangeStatus uc={uc} variant="banner" overview={path('/phone-system')} onDone={uc.reset} />}
      <PublishStatus version={uc.owns(pub.last) ? null : pub.last} onDismiss={pub.dismiss} />
      {ps.data && waiting?.changed && !pub.last && !uc.working && <NotYet waiting={waiting} canBuild={canBuild} whyNot={whyNot} held={ps.data.held ?? null} overview={path('/phone-system')} />}
      {ps.loading && !ps.data && <Loading what="users" />}
      {!ps.loading && ps.error && !ps.data && <button className="ph-btn ph-btn-secondary" onClick={() => void ps.reload()}>Try again</button>}
      {!ps.loading && !ps.error && ps.data === null && <div className="ph-empty"><p>This organization has no phone system yet. Set it up on the <Link to="../phone-system" relative="path">Phone system</Link> page.</p></div>}
      {ps.data && users.length === 0 && (
        <div className="ph-empty">
          <p>No users yet. {canBuild ? 'Add the first one, or import them by pasting rows from a spreadsheet.' : 'Someone who can build the phone system adds them.'}</p>
          {canBuild && <button className="ph-btn" disabled={uc.working} onClick={() => open(() => setAdding(true))}>Add user</button>}
        </div>
      )}
      {users.length >= FIND_FROM && <Find what="a user" value={find} onChange={setFind} />}
      {users.length > 0 && listed.length === 0 && <p className="ph-hint">Nobody matches “{find}”.</p>}
      {users.length > 0 && (
        <div className="ph-table-wrap">
          <table className={`ph-table pv-table${appShown ? ' pv-table-wide' : ''}`}>
            <thead><tr><th>Name</th><th>Extension</th><th>Site</th><th>Shows</th>{ringShown && <th>Where calls ring</th>}{appShown && <th>PhotonVox app</th>}{canBuild && <th><span className="ph-sr-only">Actions</span></th>}</tr></thead>
            <tbody>
              {listed.map(([id, u]) => (
                <tr key={id}>
                  <td data-label="Name" className="pv-who"><strong>{u.name}</strong>
                    {u.email && <small className="ph-hint pv-email">{u.email}</small>}
                    {added.has(id) ? <> <StatusBadge tone="info">Not yet on the phones</StatusBadge></>
                      : changed.has(id) ? <> <StatusBadge tone="info">Change not yet on the phones</StatusBadge></> : null}</td>
                  <td data-label="Extension">{u.extension}</td>
                  <td data-label="Site">{siteName[u.site] ?? '—'}</td>
                  <td data-label="Shows">{u.show === 'direct' && u.direct_number ? u.direct_number : 'the site’s number'}</td>
                  {ringShown && (
                    <td data-label="Calls ring">
                      {canBuild ? (
                        <select className="ph-input pv-ring" aria-label={`Where calls ring for ${u.name}`} disabled={saving} value={u.ring ?? 'everywhere'}
                          onChange={(e) => void setRing(id, u, e.target.value as Ring)}>
                          {RINGS.filter(([k]) => ringable || k === 'everywhere' || k === u.ring).map(([k]) => <option key={k} value={k}>{ringLabel(k, adopted)}</option>)}
                        </select>
                      ) : ringLabel(u.ring, adopted)}
                      {ringProblem[id] ? <small className="ph-error pv-ring-note">{ringProblem[id]}</small>
                        : u.ring === 'app' && !(admin.devices.data && admin.active(id).length > 0)
                          && <small className="ph-hint pv-ring-note">{appOnlyNote(u, ps.data?.draft.sites?.[u.site])}</small>}
                    </td>
                  )}
                  {appShown && <td data-label="App"><AppCell admin={admin} user={id} name={u.name} reached={reaches(current!.scope, u.site)} onManage={() => setManaging(id)} /></td>}
                  {canBuild && (
                    <td data-label="" className="pv-row-actions">
                      {reaches(current!.scope, u.site) ? <>
                        <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={saving || uc.working} aria-label={`Edit ${u.name}`} onClick={() => open(() => setEditing(id))}>Edit</button>
                        <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={saving || uc.working} aria-label={`Remove ${u.name}`} onClick={() => open(() => setRemoving({ id, user: u, published: !added.has(id) }))}>Remove</button>
                      </> : <span className="ph-hint">Not at your sites</span>}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {!dialog && <ErrorText>{error}</ErrorText>}
          <p className="ph-hint">{uc.held ? !waiting?.changed && uc.held : <>Adding, editing or removing a user goes to the phones as soon as you confirm it. Where calls ring is saved, and goes to the phones when you publish:
            the Publish button above, or the Phone system page.</>}{ringShown && !ringable && ' Where calls ring can’t be changed on this phone system yet.'}</p>
          <p className="ph-hint">How long someone’s phone rings and where a call goes when they don’t answer: Edit them. For everyone at once: <Link to={path('/call-flows')}>Call flows, When nobody answers</Link>.</p>
          {waiting && waiting.removed.length > 0 && (
            <p className="ph-hint">Removed, and still on the phones until {uc.held ? 'the maintenance' : 'you publish'}: {waiting.removed.map((r) => `${r.name} (${r.extension})`).join(', ')}.</p>
          )}
        </div>
      )}
      {adding && ps.data && (
        <AddUserModal ps={ps.data} sites={sites.data ?? []} save={save} saving={saving} uc={uc} canEnroll={can('vox.phone.enroll')}
          reaches={(site) => reaches(current!.scope, site)} wholeOrg={'all' in current!.scope} onClose={closeDialog} />
      )}
      {editing !== null && ps.data?.draft.users?.[editing] && (
        <EditUserModal id={editing} user={ps.data.draft.users[editing]} draft={ps.data.draft} save={save} saving={saving} uc={uc} onClose={closeDialog} />
      )}
      {removing !== null && (
        <RemoveUserModal base={base} id={removing.id} user={removing.user} published={removing.published} uc={uc} remove={removeUser(removing.id)} onClose={closeDialog} />
      )}
      {managed && <AppModal admin={admin} base={base} row={managed} pairable={ringable} onClose={() => setManaging(null)} />}
      {importing && ps.data && (
        <ImportModal draft={ps.data.draft} all={sites.data ?? []} read={ps.read} onClose={() => setImporting(false)}
          onDone={async () => { setImporting(false); await ps.reload() }} />
      )}
    </>
  )
}

/** The banner over the list while the draft holds changes the phones do not have: what they are, and how to send them. */
function NotYet({ waiting, canBuild, whyNot, held, overview }: { waiting: Unpublished; canBuild: boolean; whyNot: string | null; held: string | null; overview: string }) {
  const parts = [waiting.added.length && `${plural(waiting.added.length, 'user')} added`, waiting.users.length - waiting.added.length > 0 && `${plural(waiting.users.length - waiting.added.length, 'user')} changed`,
    waiting.removed.length && `${plural(waiting.removed.length, 'user')} removed`, alsoSent({ ...waiting, users: [], removed: [] })].filter(Boolean)
  return (
    <div className="ph-banner ph-banner-info pv-notyet-banner" role="note">
      <strong>Not yet on the phones.</strong> {parts.length ? `${parts.join(', ').replace(/^./, (c) => c.toUpperCase())}.` : 'Changes to the phone system are waiting.'}{' '}
      {held ?? (canBuild ? 'Publish sends them to the phones.' : 'Someone who can build the phone system publishes them.')}
      {canBuild && whyNot && !held && <> <span className="ph-hint">It can’t be published yet. {whyNot} <Link to={overview}>Open Phone system</Link></span></>}
    </div>
  )
}

/** Several people at once into the phone system, in the wizard's table (components/PeopleTable.tsx): typed or pasted, checked as they are entered, all added or none. */
function ImportModal({ draft, all, read, onClose, onDone }: { draft: Draft; all: Site[]; read: () => Promise<PhoneSystemSummary | null>; onClose: () => void; onDone: () => Promise<void> }) {
  const { api, me } = useAuth()
  const { current } = useTenant()
  const scope = current!.scope
  const groups = 'all' in scope ? Object.keys(draft.groups ?? {}) : []          // a ring group is the whole organization's (as in Add user)
  const sites = useMemo(() => all.filter((x) => reaches(scope, x.id)), [all, scope])
  const [picked, setPicked] = useState('')
  const site = picked || ((sites.find((x) => draft.sites?.[x.id]) ?? sites[0])?.id ?? '')          // one the phone system has: people at another stop the publish
  const [chosen, setGroup] = useState(groups.includes('everyone') ? 'everyone' : '')
  const group = groups.includes(chosen) ? chosen : ''
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { away } = useOnTheWay()
  const around = useMemo<Around>(() => ({ draft, site, sites, numbers: directNumbers(draft).filter((n) => !away.has(n)), away }), [draft, site, sites, away])
  const people = usePeople(`pv.import.${me!.id}.${current!.id}`, around, 500)
  const send = async () => {
    setBusy(true); setError(null)
    const { text, ids } = people.text()
    try {
      await api.post(`/tenants/${current!.id}/phone-system/import`, { text, site_id: site, group: group || null, apply: true, strict: true })
      people.forget()
      await onDone()
    } catch (e) {
      // The phone system as it is now: an answer can be lost after the save (then they are all in), and somebody else may have taken an extension.
      const now = await read()
      if (now && people.allIn(now.draft)) { people.forget(); await onDone(); return }
      const rows = refusedRows(e)
      if (rows) people.refuse(rows, ids)
      else setError(e instanceof Error ? e.message : String(e))
    } finally { setBusy(false) }
  }
  return (
    <Modal title="Import users" onClose={onClose} wide>
      <div className="pv-row">
        {sites.length > 1 && (
          <div className="ph-field">
            <label htmlFor="pv-import-site">Default site</label>
            <select id="pv-import-site" className="ph-input" disabled={busy} value={site} onChange={(e) => setPicked(e.target.value)}>
              {sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            {draft.sites && !draft.sites[site] && <small className="ph-hint">This site isn’t in the phone system yet. Add it under Sites before you publish.</small>}
          </div>
        )}
        {groups.length > 0 && (
          <div className="ph-field">
            <label htmlFor="pv-import-group">Also add them to</label>
            <select id="pv-import-group" className="ph-input" disabled={busy} value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="">no ring group</option>
              {groups.map((g) => <option key={g} value={g}>{g}</option>)}
            </select>
          </div>
        )}
      </div>
      <PeopleTable people={people} busy={busy} error={error} />
      <div className="ph-modal-footer">
        <PeopleButton people={people} busy={busy} onSend={() => void send()} words={(n) => (busy ? 'Adding…' : n ? `Add ${plural(n, 'user')}` : 'Add users')} />
      </div>
    </Modal>
  )
}
