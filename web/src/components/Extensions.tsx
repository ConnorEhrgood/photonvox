import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import { ApiError } from '../api/client'
import type { DeviceBrief, ExtensionList, ExtensionRow, ExtensionSummary, Sources, Tone, Verdict } from '../api/monitor'
import { plural, timeIn, whenIn } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { Find, FIND_FROM, matches, SiteTabs } from './Find'
import { REFRESH_MS } from './PhonesCard'
import { ErrorText, Loading } from './ui'

// The extension and phone level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP8): every extension with its status from two sources,
// the phone system (through PhotonVox's monitor) and Grandstream (Step 4's phones), worst first. The words are the server's
// (api/app/monitor/phone_level.py): this file only lays them out.

/** A tone as a badge: word and color, never color alone; neutral is plain gray (never a failure). */
const BADGE: Record<Tone, string> = { good: 'ph-badge-ok', info: 'ph-badge-info', warning: 'ph-badge-warning', error: 'ph-badge-error', neutral: '' }
export function ToneBadge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`ph-badge ${BADGE[tone] ?? ''}`.trim()}>{children}</span>
}

/** The verdict in one or two words, for its badge (the sentence follows it). */
const VERDICT: Record<string, string> = {
  working: 'Working', unknown: 'Not known', no_phone: 'No phone yet', app_only: 'App only', offline: 'Offline', site_offline: 'Site offline',
  config_problem: 'Setup problem', removed: 'Removed',
}
export const verdictLabel = (v: Verdict) => (v.code === 'working' && v.tone === 'info' ? 'Registered' : VERDICT[v.code] ?? v.code)
export const VerdictBadge = ({ v }: { v: Verdict }) => <ToneBadge tone={v.tone}>{verdictLabel(v)}</ToneBadge>

/** What each class of device is (classify.CLASSES). A class this page does not know yet is a generic "Device" (A1 or Step 4 may add one). */
export const CLASS_LABEL: Record<string, string> = {
  desk: 'Desk phone', door: 'Door station', soft: 'Softphone', app: 'PhotonVox app', unknown: 'Unrecognized device',
}
export const classLabel = (c: string) => CLASS_LABEL[c] ?? 'Device'

/** "Grandstream GXP2170 · PhotonVox app": the devices side by side (the app never counts as a desk phone). */
export const devicesLine = (devices: DeviceBrief[]) => devices.map((d) => (d.class in CLASS_LABEL ? d.name : `${d.name} (${classLabel(d.class)})`)).join(' · ')

const GDMS_STATE: Record<Sources['gdms']['state'], string> = {
  not_connected: 'not connected yet', connected: 'connected', ok: 'connected', stale: 'not read recently', unavailable: 'not available',
}

/** Where the status comes from, and when the phone system was last read. */
export function FromLine({ sources, tz }: { sources?: Sources; tz?: string }) {
  if (!sources) return null
  const read = sources.engine.as_of && sources.engine.state === 'ok' ? `, read ${timeIn(sources.engine.as_of, tz)}` : ''
  return <p className="ph-hint pv-dash-from">From the phone system{read} · Grandstream GDMS: {GDMS_STATE[sources.gdms.state]}</p>
}

/** "4 of 5 phones online · 1 offline · 2 extensions without a phone". */
export function summaryLine(s: ExtensionSummary): string {
  const parts = [s.online === null ? null : `${s.online} of ${s.total} phones online`,
    s.offline ? `${s.offline} offline` : null, s.unknown ? `${s.unknown} being checked` : null,
    s.no_phone ? `${plural(s.no_phone, 'extension')} without a phone` : null,
    s.not_monitored ? `${plural(s.not_monitored, 'extension')} not monitored` : null,
    s.apps ? `${plural(s.apps, 'PhotonVox app')} connected, not counted as phones` : null]
  return parts.filter(Boolean).join(' · ')
}

/** "since 3:02 PM", in the site's time zone. */
export const since = (iso: string | null, tz?: string) => (iso ? ` (since ${whenIn(iso, tz)})` : '')

/** The Phones page's extensions: site tabs, the status said once when it can't be shown, then a row per extension, worst first, each
 *  linking to its page. Asks again every REFRESH_MS while the page is visible. The site is the address's ?site= (a slug), as the
 *  Dashboard's. */
export function Extensions() {
  const { api } = useAuth()
  const { current } = useTenant()
  const at = useOrgPath()
  const [params, setParams] = useSearchParams()
  const site = params.get('site')
  const base = `/tenants/${current!.id}`
  const d = useLoad(async () => {
    try { return await api.get<ExtensionList>(`${base}/phones/ext${site ? `?site=${encodeURIComponent(site)}` : ''}`) } catch (e) {
      if (e instanceof ApiError && e.data?.code === 'no_phone_system') return { published: false, site: null, sites: [] } as ExtensionList
      throw e
    }
  }, [api, base, site])
  usePolling(d.reload, REFRESH_MS)
  const [find, setFind] = useState('')
  const data = d.data
  if (!data) return d.error ? <ErrorText>{d.error}</ErrorText> : <Loading what="the extensions" />
  if (!data.published) return <p className="ph-hint">Each extension’s status shows here once the phone system is running.</p>
  const tz = data.timezone
  const all = data.rows ?? []
  const rows = all.filter((r) => matches(find, r.name, r.extension, r.site_name))
  const s = data.summary!
  const many = data.sites.length > 1
  return (
    <section className="pv-ext" aria-labelledby="extensions">
      <h2 id="extensions" className="pv-h">Extensions</h2>
      {many && <SiteTabs sites={data.sites} value={site ?? ''} onPick={(slug) => setParams(slug ? { site: slug } : {})} />}
      {s.state !== 'ok' && (
        <div className={`ph-banner ph-banner-${s.state === 'engine_down' ? 'error' : 'info'}`} role="status">{s.words}{since(s.since, tz)}</div>
      )}
      {s.state === 'ok' && s.checking && <p className="ph-hint">{s.checking.words}{since(s.checking.since, tz)}</p>}
      {summaryLine(s) && <p className="pv-ext-line">{summaryLine(s)}</p>}
      {s.unverified_words && <p className="ph-hint">{s.unverified_words}</p>}
      <FromLine sources={data.sources} tz={tz} />
      {all.length >= FIND_FROM && <Find what="an extension" value={find} onChange={setFind} />}
      {rows.length === 0 ? <p className="ph-hint">{all.length > 0 ? `Nothing matches “${find}”.` : `No extensions${data.site ? ' at this site' : ''} yet.`}</p> : (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table pv-ext-table">
            <thead><tr><th>Extension</th><th>Status</th><th>Phone system</th><th>{rows.some((r) => r.gdms.vendor) ? 'Its settings' : 'Grandstream'}</th></tr></thead>
            <tbody>{rows.map((r) => <Row key={r.id} r={r} tz={tz} site={many && !data.site} to={at(`/phones/ext/${r.extension}`)} />)}</tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Row({ r, tz, site, to }: { r: ExtensionRow; tz?: string; site: boolean; to: string }) {
  const devices = devicesLine(r.engine.devices)
  const plain = r.verdict.words === `${verdictLabel(r.verdict)}.`         // "Working." beside the badge "Working": say only since when
  return (
    <tr>
      <td className="pv-who" data-label="Extension">
        <Link to={to}><strong>{r.name}</strong></Link> <span className="ph-hint">{r.extension}</span>
        {(r.kind === 'door' || site) && <><br /><small className="ph-hint">{[r.kind === 'door' && 'Door station', site && r.site_name].filter(Boolean).join(' · ')}</small></>}
      </td>
      <td data-label="Status">
        <VerdictBadge v={r.verdict} />{r.listed && !r.monitored && r.state !== 'never_seen' && <> <ToneBadge tone="neutral">Not monitored</ToneBadge></>}
        <br /><small className="ph-hint">{plain ? (r.verdict.since ? `Since ${whenIn(r.verdict.since, tz)}` : null) : <>{r.verdict.words}{since(r.verdict.since, tz)}</>}</small>
      </td>
      <td data-label="Phone system">{r.engine.words ?? '—'}{devices && <><br /><small className="ph-hint">{devices}</small></>}</td>
      <td data-label={r.gdms.vendor ? 'Yealink' : 'Grandstream'}><ToneBadge tone={r.gdms.tone}>{r.gdms.words}</ToneBadge>
        {r.gdms.since && <><br /><small className="ph-hint">{r.gdms.vendor ? 'Last here' : 'Last read'} {whenIn(r.gdms.since, tz)}</small></>}</td>
    </tr>
  )
}
