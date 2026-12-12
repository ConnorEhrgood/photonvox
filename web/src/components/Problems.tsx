import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { Troubles, Trouble, Whose } from '../api/monitor'
import { plural, timeIn } from '../lib/format'
import { usePolling } from '../lib/usePolling'
import { StatusBadge } from './ui'

/** Whose problem it is (the rules' `whose`), as the badge in front of each one: never color alone. */
export const WHOSE: Record<Whose, string> = { phone: 'Phone', site: 'Site', photon: 'Photon', carrier: 'Carrier', config: 'Setup' }
/** How often the nav badge asks again (the monitor reads each phone system every 15 s). */
export const BADGE_MS = 30_000

/** The open problems (docs/STEP5-PLAN.md §3.12): the rules' own words, whose problem it is, since when, and what callers get meanwhile; one
 *  back to normal says so while it waits out its hold. The only action here is the one the person may take (fixing a 911 address);
 *  acknowledging and snoozing arrive with alerts (WP7). */
export function Problems({ problems, tz, sites }: { problems: Trouble[]; tz?: string; sites: number }) {
  const { can } = useTenant()
  const at = useOrgPath()
  if (problems.length === 0) return null
  return (
    <section className="pv-dash-section pv-problems" aria-labelledby="problems" aria-live="polite">
      <h2 id="problems" className="pv-dash-h">{problems.length === 1 ? 'A problem' : `${problems.length} problems`}</h2>
      <ul className="pv-plain pv-problem-list">
        {problems.map((p) => {
          const back = p.cleared_at !== null
          return (
            <li key={p.id} className={`ph-card pv-problem ph-edge ph-edge-${back ? 'ok' : p.severity}`}>
              <StatusBadge tone={back ? 'ok' : p.severity}>{back ? 'Back to normal' : WHOSE[p.whose]}</StatusBadge>
              <p className="pv-problem-words">{p.words}</p>
              <p className="ph-hint">
                {back ? `Back since ${timeIn(p.cleared_at, tz)}` : p.since ? `Since ${timeIn(p.since, tz)}` : null}
                {p.site_name && sites > 1 && <> · {p.site_name}</>}
                {p.meanwhile && !back && <> · {p.meanwhile}</>}
              </p>
              {p.acknowledged && (
                <p className="ph-hint">Acknowledged{p.acknowledged.by ? ` by ${p.acknowledged.by}` : ''}{p.acknowledged.note ? `: ${p.acknowledged.note}` : ''}</p>
              )}
              {p.kind === 'emergency_address_invalid' && can('vox.site.emergency') && (
                <Link className="ph-btn ph-btn-secondary ph-btn-sm" to={at('/sites')}>Fix the 911 address</Link>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** The number of open problems not yet back to normal, for the Dashboard nav item: asked again on every page and every BADGE_MS while
 *  the page is visible, and only of people who may see the pane. A failed read keeps the last count: the badge is a hint. */
export function useOpenProblems(): number {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const { pathname } = useLocation()
  const tid = current?.id
  const allowed = !!tid && can('vox.phone_system.view')
  const [count, setCount] = useState<{ tid: string; open: number } | null>(null)
  const load = useCallback(async () => {
    if (!allowed) return
    try {
      const r = await api.get<Troubles>(`/tenants/${tid}/problems`)
      setCount({ tid: tid!, open: r.open })
    } catch { /* kept as it was */ }
  }, [api, tid, allowed])
  useEffect(() => { void load() }, [load, pathname])
  usePolling(load, BADGE_MS, allowed)
  return allowed && count?.tid === tid ? count.open : 0
}

/** The badge itself: a count, said in words to screen readers. */
export function OpenBadge({ open }: { open: number }) {
  return <span className="ph-badge ph-badge-error pv-nav-badge"><span aria-hidden="true">{open}</span><span className="ph-sr-only">, {plural(open, 'open problem')}</span></span>
}
