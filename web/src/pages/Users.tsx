import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { DraftSite, DraftUser, ImportRow, LinkBody, Linked, Ring, Site, Unpublished } from '../api/types'
import { useDraft } from '../components/draft'
import { PublishStatus, usePublish, whyNotPublishable } from '../components/publish'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { plural } from '../lib/format'
import { alsoSent } from '../lib/users'
import { useLoad } from '../lib/useLoad'
import { ImportReview } from './Setup'
import { AddUserModal, EditUserModal, RemoveUserModal } from './UserForms'
import { AppCell, AppModal, reaches, suggestedLinks, useAppAdmin } from './UsersApp'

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
  const { ps, change, saving, error, canBuild } = useDraft()
  const sites = useLoad(() => api.get<Site[]>(`${base}/sites`), [api, base])
  const path = useOrgPath()
  const pub = usePublish(base, ps)
  const [importing, setImporting] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const admin = useAppAdmin(can('vox.phone.enroll'), base)
  const [managing, setManaging] = useState<string | null>(null)
  const [linking, setLinking] = useState(false)
  const [linkError, setLinkError] = useState<string | null>(null)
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
          <button className="ph-btn ph-btn-secondary" disabled={pub.busy || !!whyNot} onClick={() => void pub.publish()}>{pub.busy ? 'Publishing…' : 'Publish'}</button>
        )}
        {ps.data && canBuild && <button className="ph-btn" onClick={() => setAdding(true)}>Add user</button>}
      </PageHeader>
      <ErrorText>{ps.error}</ErrorText>
      <ErrorText>{linkError}</ErrorText>
      <ErrorText>{pub.error}</ErrorText>
      <PublishStatus version={pub.last} onDismiss={pub.dismiss} />
      {notice && <div className="ph-banner ph-banner-info pv-notice" role="status">{notice} <button className="ph-btn ph-btn-ghost ph-btn-sm" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {ps.data && waiting?.changed && !pub.last && <NotYet waiting={waiting} canBuild={canBuild} whyNot={whyNot} overview={path('/phone-system')} />}
      {ps.loading && !ps.data && <Loading what="users" />}
      {!ps.loading && ps.data === null && <div className="ph-empty"><p>This customer has no phone system yet. Set it up from the Overview.</p></div>}
      {ps.data && users.length === 0 && (
        <div className="ph-empty">
          <p>No users yet. {canBuild ? 'Add the first one, or import them by pasting rows from a spreadsheet.' : 'Someone who can build the phone system adds them.'}</p>
          {canBuild && <button className="ph-btn" onClick={() => setAdding(true)}>Add user</button>}
        </div>
      )}
      {users.length > 0 && (
        <div className="ph-table-wrap">
          <table className={`ph-table pv-table${appShown ? ' pv-table-wide' : ''}`}>
            <thead><tr><th>Name</th><th>Extension</th><th>Site</th><th>Shows</th>{ringShown && <th>Where calls ring</th>}{appShown && <th>PhotonVox app</th>}{canBuild && <th><span className="ph-sr-only">Actions</span></th>}</tr></thead>
            <tbody>
              {users.map(([id, u]) => (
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
                        <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={saving} aria-label={`Edit ${u.name}`} onClick={() => { setNotice(null); setEditing(id) }}>Edit</button>
                        <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={saving} aria-label={`Remove ${u.name}`} onClick={() => { setNotice(null); setRemoving(id) }}>Remove</button>
                      </> : <span className="ph-hint">Not at your sites</span>}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {!dialog && <ErrorText>{error}</ErrorText>}
          <p className="ph-hint">What you change here is saved, but the phones don’t get it until you publish: the Publish button above, or the Overview.
            {ringShown && !ringable && ' Where calls ring can’t be changed on this phone system yet.'}</p>
          {waiting && waiting.removed.length > 0 && (
            <p className="ph-hint">Removed, and still on the phones until you publish: {waiting.removed.map((r) => `${r.name} (${r.extension})`).join(', ')}.</p>
          )}
        </div>
      )}
      {adding && ps.data && (
        <AddUserModal ps={ps.data} sites={sites.data ?? []} change={change} saving={saving} error={error} pub={pub} canEnroll={can('vox.phone.enroll')}
          reaches={(site) => reaches(current!.scope, site)} wholeOrg={'all' in current!.scope} onClose={() => setAdding(false)} />
      )}
      {editing !== null && ps.data?.draft.users?.[editing] && (
        <EditUserModal id={editing} user={ps.data.draft.users[editing]} draft={ps.data.draft} change={change} saving={saving} error={error}
          onClose={() => setEditing(null)} />
      )}
      {removing !== null && ps.data?.draft.users?.[removing] && (
        <RemoveUserModal base={base} id={removing} user={ps.data.draft.users[removing]} published={!added.has(removing)} onClose={() => setRemoving(null)}
          onRemoved={async () => {
            setNotice(`${ps.data!.draft.users![removing].name} is taken off this list. ${added.has(removing) ? 'Nothing on the phones changes.' : 'Their extension is deleted from the phones when you publish.'}`)
            setRemoving(null); await ps.reload()
          }} />
      )}
      {managed && <AppModal admin={admin} base={base} row={managed} pairable={ringable} onClose={() => setManaging(null)} />}
      {importing && ps.data && (
        <ImportModal groups={Object.keys(ps.data.draft.groups ?? {})} sites={sites.data ?? []} onClose={() => setImporting(false)}
          onDone={async () => { setImporting(false); await ps.reload() }} />
      )}
    </>
  )
}

/** The banner over the list while the draft holds changes the phones do not have: what they are, and how to send them. */
function NotYet({ waiting, canBuild, whyNot, overview }: { waiting: Unpublished; canBuild: boolean; whyNot: string | null; overview: string }) {
  const parts = [waiting.added.length && `${plural(waiting.added.length, 'user')} added`, waiting.users.length - waiting.added.length > 0 && `${plural(waiting.users.length - waiting.added.length, 'user')} changed`,
    waiting.removed.length && `${plural(waiting.removed.length, 'user')} removed`, alsoSent({ ...waiting, users: [], removed: [] })].filter(Boolean)
  return (
    <div className="ph-banner ph-banner-info pv-notyet-banner" role="note">
      <strong>Not yet on the phones.</strong> {parts.length ? `${parts.join(', ').replace(/^./, (c) => c.toUpperCase())}.` : 'Changes to the phone system are waiting.'}{' '}
      {canBuild ? 'Publish sends them to the phones.' : 'Someone who can build the phone system publishes them.'}
      {canBuild && whyNot && <> <span className="ph-hint">It can’t be published yet. {whyNot} <Link to={overview}>Open the Overview</Link></span></>}
    </div>
  )
}

function ImportModal({ groups, sites, onClose, onDone }: { groups: string[]; sites: Site[]; onClose: () => void; onDone: () => Promise<void> }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const [text, setText] = useState('')
  const [site, setSite] = useState(sites[0]?.id ?? '')
  const [group, setGroup] = useState(groups.includes('everyone') ? 'everyone' : '')
  const [rows, setRows] = useState<ImportRow[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const call = (apply: boolean) => api.post<{ rows: ImportRow[]; ready: number }>(`/tenants/${current!.id}/phone-system/import`,
    { text, site_id: site, group: group || null, apply })
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const good = rows?.filter((r) => !r.problems.length).length ?? 0
  return (
    <Modal title="Import users" onClose={onClose} wide>
      <div className="ph-field">
        <label htmlFor="pv-import">One per line: name, extension, email, direct number, site</label>
        <textarea id="pv-import" className="ph-input pv-paste" value={text} onChange={(e) => { setText(e.target.value); setRows(null) }} />
      </div>
      <div className="pv-row">
        <div className="ph-field">
          <label htmlFor="pv-import-site">Site, when a row names none</label>
          <select id="pv-import-site" className="ph-input" value={site} onChange={(e) => setSite(e.target.value)}>
            {sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </div>
        {groups.length > 0 && (
          <div className="ph-field">
            <label htmlFor="pv-import-group">Also add them to</label>
            <select id="pv-import-group" className="ph-input" value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="">no ring group</option>
              {groups.map((g) => <option key={g} value={g}>{g}</option>)}
            </select>
          </div>
        )}
      </div>
      {rows && <ImportReview rows={rows} />}
      <ErrorText>{error}</ErrorText>
      <div className="ph-modal-footer">
        <button className="ph-btn ph-btn-secondary" disabled={busy || !text.trim() || !site} onClick={() => void run(async () => setRows((await call(false)).rows))}>Check</button>
        <button className="ph-btn" disabled={busy || good === 0} onClick={() => void run(async () => { await call(true); await onDone() })}>Add {good} {good === 1 ? 'user' : 'users'}</button>
      </div>
    </Modal>
  )
}
