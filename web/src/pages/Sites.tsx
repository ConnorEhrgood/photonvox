import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { CallRulesView, Draft, EmergencyState, PhoneSystemSummary, Site } from '../api/types'
import { useDraft } from '../components/draft'
import { DIRECTORY_URL } from '../components/Layout'
import { LayerRules, useCallRules } from '../components/LayerRules'
import { StillThere } from '../components/OnTheWay'
import { PublishStatus, usePublish } from '../components/publish'
import { ChangeStatus, useUserChange, type UserChange } from '../components/userChange'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { useLoad } from '../lib/useLoad'
import { useOnTheWay } from '../lib/useOnTheWay'
import { followers, inOrder } from '../lib/ways911'
import { reaches } from './UsersApp'

const LOCATION = { pending: ['info', 'Waiting for Photon to check'], validated: ['ok', 'Validated'], rejected: ['error', 'Not valid'] } as const
const EMPTY = { street: '', unit: '', city: '', state: '', zip: '' }

/** The organization's sites, from the PhotonID directory's copy (added and edited in the directory, for every Photon product). Here each site is
 *  set up for phones: its emergency address (911, validated before the site can have phones: ARCHITECTURE §11), the number a 911 call from it
 *  shows, the number its calls show, and its office hours. */
/** `only`: one site's home (/org/<slug>/site/<site-slug>/), the same page for that site alone; `status`: what goes under its title there
 *  (its phones, components/SiteStatus.tsx). */
export function SitesPage({ only, status }: { only?: string; status?: ReactNode } = {}) {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const base = `/tenants/${current!.id}`
  const sites = useLoad(() => api.get<Site[]>(`${base}/sites`), [api, base])
  const { draft, change, save, saving, error, ps } = useDraft()
  const path = useOrgPath()
  // "When nobody answers" for a site: saved and put on the phones in one step, through the same change flow as a user's (components/userChange.tsx).
  const pub = usePublish(base, ps)
  const uc = useUserChange(ps, pub)
  const rules = useCallRules(base, ps)
  const [calling, setCalling] = useState<Site | null>(null)
  const e911 = useLoad(() => (ps.data ? api.get<EmergencyState>(`${base}/emergency`) : Promise.resolve(null)), [api, base, ps.data?.id])
  const [setup, setSetup] = useState<Site | null>(null)
  const build = !!draft && can('vox.phone_system.build')
  const shown = sites.data ? (only ? sites.data.filter((s) => s.slug === only) : sites.data) : null
  return (
    <>
      <PageHeader title={only && shown?.[0] ? shown[0].name : 'Sites'}>
        <a className="ph-btn ph-btn-secondary" href={DIRECTORY_URL} target="_blank" rel="noopener noreferrer">Manage sites</a>
      </PageHeader>
      {status}
      {!calling && uc.view && <ChangeStatus uc={uc} variant="banner" overview={path('/phone-system')} onDone={uc.reset} />}
      <PublishStatus version={uc.owns(pub.last) ? null : pub.last} onDismiss={pub.dismiss} />
      <ErrorText>{sites.error}</ErrorText>
      {sites.loading && !sites.data && <Loading what="sites" />}
      {only && shown && shown.length === 0 && <div className="ph-empty"><p>This organization has no site at this address.</p></div>}
      {!only && sites.data && sites.data.length === 0 && (
        <div className="ph-empty"><p>No sites yet. Sites are added in <a href={DIRECTORY_URL} target="_blank" rel="noopener noreferrer">Manage organization</a> and appear here by themselves.</p></div>
      )}
      {shown && shown.length > 0 && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table pv-table-wide">
            <thead><tr><th>Site</th><th>Address</th><th>Time zone</th><th>Emergency address</th><th>Phones</th><th>When nobody answers</th><th><span className="ph-sr-only">Set up</span></th></tr></thead>
            <tbody>
              {shown.map((s) => {
                const inDraft = draft?.sites?.[s.id]
                const loc = e911.data?.locations.find((l) => l.site_id === s.id && (!inDraft || l.key === inDraft.emergency_location))
                const [tone, text] = loc ? LOCATION[loc.status] : (['warning', 'Not set up'] as const)
                return (
                  <tr key={s.id}>
                    <td data-label="Site" className="pv-who"><strong>{s.name}</strong><br /><small className="ph-hint">{s.slug}</small></td>
                    <td data-label="Address">{s.address || '—'}</td>
                    <td data-label="Time zone">{s.timezone} <a className="ph-hint" href={DIRECTORY_URL} target="_blank" rel="noopener noreferrer" aria-label={`Change the time zone of ${s.name}`}>Change</a></td>
                    <td data-label="Emergency address"><StatusBadge tone={tone}>{text}</StatusBadge>{loc?.note && loc.status !== 'validated' && <><br /><small className={loc.status === 'rejected' ? 'ph-error' : 'ph-hint'}>{loc.note}</small></>}</td>
                    <td data-label="Phones">{inDraft ? <>911 shows {inDraft.emergency_number}<br /><small className="ph-hint">calls show {inDraft.caller_id}</small></> : '—'}
                      {(e911.data?.ways ?? []).filter((w) => w.site_id === s.id).map((w) => (
                        <p key={w.name} className="ph-hint">{w.name ? `911 from ${w.name}` : '911 from here'} {w.ways.length > 1 ? 'has two ways out' : 'has one way out'}. {inOrder(w.ways)}</p>
                      ))}</td>
                    <td data-label="When nobody answers">{inDraft && rules.data?.site_views[s.id]
                      ? <>{rules.data.sites[s.id] ? 'Its own setting' : 'Same as the organization'}<br /><small className="ph-hint">{rules.data.site_views[s.id].sentence.text}</small>
                        {build && current && reaches(current.scope, s.id) && <><br /><button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Edit when nobody answers at ${s.name}`}
                          disabled={uc.working} onClick={() => { uc.reset(); setCalling(s) }}>Edit</button></>}</>
                      : '—'}</td>
                    <td data-label="">{build && <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Set up ${s.name} for phones`} onClick={() => setSetup(s)}>
                      {inDraft ? 'Change' : 'Set up for phones'}</button>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          <p className="ph-hint">Sites are edited in Manage sites, for every Photon product at once. A site needs a validated emergency address before it can have phones.</p>
        </div>
      )}
      {calling && draft && rules.data && (
        <SiteCalls site={calling} draft={draft} view={rules.data} base={base} uc={uc} save={save} names={Object.fromEntries((sites.data ?? []).map((x) => [x.id, x.name]))}
          onClose={() => { uc.close(); setCalling(null) }} />
      )}
      {setup && draft && (
        <SiteSetup site={setup} draft={draft} known={e911.data?.locations.find((l) => l.site_id === setup.id) ?? null} saving={saving} error={error}
          onClose={() => setSetup(null)}
          onSave={async (key, address, emergency, caller, hours, unreachable) => {
            if (address) await api.post(`${base}/sites/${setup.id}/emergency-locations`, { key, ...address })
            const ok = await change((d) => ({ ...d, sites: { ...d.sites, [setup.id]: { ...d.sites?.[setup.id], emergency_location: key,
              emergency_number: emergency, caller_id: caller, hours: hours || null, unreachable } } }))
            if (ok) { setSetup(null); await e911.reload() }
          }} />
      )}
    </>
  )
}

type Unreachable = 'voicemail' | 'none'

/** One site's "When nobody answers": the organization's setting, or its own. Saving puts it on the phones in this same dialog; the form stays (hidden) while the change shows how it
 *  goes, so a refusal brings back what was typed. */
function SiteCalls({ site, draft, view, base, uc, save, names, onClose }: {
  site: Site; draft: Draft; view: CallRulesView; base: string; uc: UserChange; names: Record<string, string>; onClose: () => void
  save: (fn: (d: Draft) => Draft) => Promise<{ summary: PhoneSystemSummary } | { error: string }>
}) {
  const path = useOrgPath()
  const going = !!uc.flow && uc.view?.kind !== 'refused'
  return (
    <Modal title={`${site.name}: when nobody answers`} onClose={onClose}>
      {going && <ChangeStatus uc={uc} variant="dialog" overview={path('/phone-system')} onDone={onClose} />}
      <div hidden={going}>
        <p className="ph-hint">How long the phones here ring, and where a call goes after that. “Same as the whole organization” follows <Link to={path('/call-flows')}>the organization’s setting</Link>.</p>
        <LayerRules key={JSON.stringify(view.sites[site.id])} id="pv-site-calls" scope="site" site={site.id} label={`the unanswered-call setting for ${site.name}`} draft={draft} view={view} base={base}
          canEdit uc={uc} save={save} siteNames={names} />
        <ErrorText>{uc.view?.kind === 'refused' ? uc.view.error : null}</ErrorText>
      </div>
    </Modal>
  )
}

const siteOptions = (numbers: string[], away: ReadonlySet<string>) =>
  numbers.map((n) => <option key={n} value={n} disabled={away.has(n)}>{n}{away.has(n) ? ' (still with the old provider)' : ''}</option>)

function SiteSetup({ site, draft, known, saving, error, onClose, onSave }: {
  site: Site; draft: Draft; known: { key: string } | null; saving: boolean; error: string | null; onClose: () => void
  onSave: (key: string, address: typeof EMPTY | null, emergency: string, caller: string, hours: string, unreachable: Unreachable) => Promise<void>
}) {
  const was = draft.sites?.[site.id]
  const follow = followers(draft)                     // (a number of 911's second way out is no choice here: Photon staff's, and not this carrier's)
  const numbers = Object.keys(draft.numbers ?? {}).filter((n) => !follow[n]).sort()
  const [address, setAddress] = useState(EMPTY)
  // Neither may show a number that is still with the old provider: the first one that is here stands there until somebody chooses.
  const { away } = useOnTheWay()
  const here = numbers.find((n) => !away.has(n)) ?? ''
  const [emergencyChosen, setEmergency] = useState(was?.emergency_number ?? null)
  const [callerChosen, setCaller] = useState(was?.caller_id ?? null)
  const [emergency, caller] = [emergencyChosen ?? here, callerChosen ?? here]
  const [hours, setHours] = useState(was?.hours ?? '')
  const [unreachable, setUnreachable] = useState<Unreachable>(was?.unreachable ?? 'voicemail')
  const [failed, setFailed] = useState<string | null>(null)
  const needAddress = !known
  const filled = !needAddress || (address.street && address.city && /^[A-Z]{2}$/.test(address.state) && /^[0-9]{5}$/.test(address.zip))
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement>) => setAddress({ ...address, [k]: k === 'state' ? e.target.value.toUpperCase() : e.target.value })
  const save = async () => {
    setFailed(null)
    try { await onSave(known?.key ?? 'main', needAddress ? address : null, emergency, caller, hours, unreachable) } catch (e) { setFailed(e instanceof Error ? e.message : String(e)) }
  }
  return (
    <Modal title={`${site.name}: phones`} onClose={onClose}>
      {needAddress ? (
        <>
          <p className="ph-hint">Where help should go when someone calls 911 from {site.name}: the street address, not a mailing address. Photon checks it before the site can have phones.</p>
          <div className="pv-row">
            <div className="ph-field"><label htmlFor="pv-s-street">Street</label><input id="pv-s-street" className="ph-input" value={address.street} onChange={set('street')} /></div>
            <div className="ph-field"><label htmlFor="pv-s-unit">Suite or floor</label><input id="pv-s-unit" className="ph-input" value={address.unit} onChange={set('unit')} /></div>
          </div>
          <div className="pv-row">
            <div className="ph-field"><label htmlFor="pv-s-city">City</label><input id="pv-s-city" className="ph-input" value={address.city} onChange={set('city')} /></div>
            <div className="ph-field"><label htmlFor="pv-s-state">State</label><input id="pv-s-state" className="ph-input" maxLength={2} value={address.state} onChange={set('state')} /></div>
            <div className="ph-field"><label htmlFor="pv-s-zip">ZIP code</label><input id="pv-s-zip" className="ph-input" value={address.zip} onChange={set('zip')} /></div>
          </div>
        </>
      ) : <p className="ph-hint">Its emergency address is set (the Phone system page shows whether Photon has validated it).</p>}
      {numbers.length === 0 ? <p className="ph-error">Add the site’s numbers first (Numbers): 911 calls must show one of them.</p>
        : !here && !was ? <p className="ph-error">All of the numbers are still with the old provider. Until they have moved, 911 calls and calls out need a number that is here already: ask Photon for one.</p> : (
        <><div className="pv-row">
          <div className="ph-field"><label htmlFor="pv-s-911">A 911 call from here shows</label>
            <select id="pv-s-911" className="ph-input" value={emergency} onChange={(e) => setEmergency(e.target.value)}>{siteOptions(numbers, away)}</select></div>
          <div className="ph-field"><label htmlFor="pv-s-cid">Other calls show</label>
            <select id="pv-s-cid" className="ph-input" value={caller} onChange={(e) => setCaller(e.target.value)}>{siteOptions(numbers, away)}</select></div>
        </div>
        <StillThere numbers={numbers} away={away} /></>
      )}
      <div className="ph-field"><label htmlFor="pv-s-hours">Office hours</label>
        <select id="pv-s-hours" className="ph-input" value={hours} onChange={(e) => setHours(e.target.value)}>
          <option value="">none</option>{Object.keys(draft.hours ?? {}).map((h) => <option key={h}>{h}</option>)}
        </select></div>
      {/* Where calls go while a user's phones are offline (the Phones page links here: STEP5-PLAN §3.12) */}
      <div className="ph-field"><label htmlFor="pv-s-unreachable">While a user’s phones are offline, calls to them</label>
        <select id="pv-s-unreachable" className="ph-input" value={unreachable} onChange={(e) => setUnreachable(e.target.value as Unreachable)}>
          <option value="voicemail">go to their voicemail</option><option value="none">go unanswered</option>
        </select></div>
      <ErrorText>{failed ?? error}</ErrorText>
      <div className="ph-modal-footer"><button className="ph-btn" disabled={saving || !filled || !emergency} onClick={() => void save()}>Save</button></div>
    </Modal>
  )
}
