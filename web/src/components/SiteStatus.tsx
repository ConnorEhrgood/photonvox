import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { LineState } from '../api/monitor'
import type { Dashboard } from '../api/types'
import { plural } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { offlineLine, REFRESH_MS, sinceIn } from './PhonesCard'
import { StatusBadge } from './ui'

const TONE: Record<LineState, ['ok' | 'warning' | 'error' | 'info', string]> = {
  ok: ['ok', 'Working'], attention: ['warning', 'Needs a look'], down: ['error', 'Down'], unknown: ['info', 'Checking'],
}

/** A site's home (/org/<slug>/site/<site-slug>/): its phones in one small card above the site's setup (docs/STEP5-PLAN.md §3.12), from
 *  the Dashboard's answer for that site. Nothing for someone who may not view the phone system, nor before it runs. Whether the site home
 *  becomes the site's whole dashboard waits for Connor (STEP5-PLAN §9, 7f). */
export function SiteStatus({ slug }: { slug: string }) {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const at = useOrgPath()
  const base = `/tenants/${current!.id}`
  const allowed = can('vox.phone_system.view')
  const d = useLoad(() => (allowed ? api.get<Dashboard>(`${base}/dashboard?site=${encodeURIComponent(slug)}`) : Promise.resolve(null)),
    [api, base, slug, allowed])
  usePolling(d.reload, REFRESH_MS, allowed)
  const data = d.data
  if (!data?.published || !data.phones) return null
  const ph = data.phones
  const site = ph.sites[0]
  const shown = ph.state === 'ok'
  const [tone, word] = TONE[shown ? site?.summary ?? 'ok' : 'unknown']      // (no badge for a site no phone has used yet)
  const problems = (data.problems ?? []).filter((p) => p.cleared_at === null)
  const offline = ph.offline.filter((o) => !o.folded)
  return (
    <section className="ph-card pv-site-status" aria-labelledby="site-phones">
      <div className="pv-line-head">
        <h2 id="site-phones" className="pv-h">Phones</h2>
        {(site || !shown) && <StatusBadge tone={tone}>{word}</StatusBadge>}
      </div>
      {!shown && <p>{ph.words}{ph.since && <span className="ph-hint"> {sinceIn(ph.since, data.timezone)}</span>}</p>}
      {shown && !site && <p className="ph-hint">No phone has connected at this site yet.</p>}
      {shown && site && (site.outage
        ? <p>{site.words}{site.since && <span className="ph-hint"> {sinceIn(site.since, data.timezone)}</span>}</p>
        : <p>{site.online} of {site.total} phones online</p>)}
      {shown && offline.length > 0 && (
        <ul className="pv-plain">{offline.slice(0, 4).map((o) => <li key={o.id}>{offlineLine(o, data.timezone)}</li>)}</ul>
      )}
      <p className="ph-hint">
        {problems.length > 0 && <>{plural(problems.length, 'open problem')} · </>}
        <Link to={`${at('/')}?site=${encodeURIComponent(slug)}`}>This site’s dashboard</Link>
      </p>
    </section>
  )
}
