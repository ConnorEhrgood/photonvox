import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { Troubles, Trouble, Whose } from '../api/monitor'
import { plural, timeIn } from '../lib/format'
import { usePolling } from '../lib/usePolling'
import { ErrorText, StatusBadge } from './ui'

/** Whose problem it is (the rules' `whose`), as the badge in front of each one: never color alone. */
export const WHOSE: Record<Whose, string> = { phone: 'Phone', site: 'Site', photon: 'Photon', carrier: 'Carrier', config: 'Setup' }
/** How often the nav badge asks again (the monitor reads each phone system every 15 s). */
export const BADGE_MS = 30_000

/** How long a site's alerts can be snoozed from here (the API allows up to a week). */
export const SNOOZE_HOURS = [1, 4, 24]

/** The problems about 911 whose emails no acknowledgement holds back (api/app/alerts.py EXEMPT_KINDS; the ones an organization sees). */
const NEVER_HELD = new Set(['emergency_call', 'emergency_route_down', 'emergency_address_invalid'])

/** The open problems (docs/STEP5-PLAN.md §3.12): the rules' own words, whose problem it is, since when, and what callers get meanwhile; one
 *  back to normal says so while it waits out its hold. Its actions are the ones the server offers this person (WP7): acknowledge it with a
 *  note (its email to the organization's contacts is held; Photon's never), withdraw an acknowledgement, snooze its site's alerts; and
 *  fixing a 911 address. `onChange`: reload after an action. */
export function Problems({ problems, tz, sites, onChange }: { problems: Trouble[]; tz?: string; sites: number; onChange?: () => unknown }) {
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
              {p.snoozed_until && !back && <p className="ph-hint">This site’s alerts are snoozed until {timeIn(p.snoozed_until, tz)}.</p>}
              {p.kind === 'emergency_address_invalid' && can('vox.site.emergency') && (
                <Link className="ph-btn ph-btn-secondary ph-btn-sm" to={at('/sites')}>Fix the 911 address</Link>
              )}
              {!back && p.actions && p.actions.length > 0 && <Actions p={p} onChange={onChange} />}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** Acknowledge (with a note), withdraw, snooze or end a snooze: each a request, then the list is read again. */
function Actions({ p, onChange }: { p: Trouble; onChange?: () => unknown }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}`
  const [open, setOpen] = useState<'ack' | 'snooze' | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const acts = p.actions ?? []
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError(null)
    try { await fn(); setOpen(null); setNote(''); await onChange?.() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const snooze = (until: string | null) => run(() => api.post(`${base}/sites/${p.site}/snooze`, { until }))
  return (
    <div className="pv-problem-actions">
      {open === 'ack' ? (
        <form className="pv-ack-form" onSubmit={(e) => { e.preventDefault(); void run(() => api.post(`${base}/problems/${p.id}/acknowledge`, { note: note.trim() })) }}>
          <label className="ph-field">
            <span>Note <span className="ph-hint">(optional)</span></span>
            <input className="ph-input" value={note} maxLength={500} placeholder="ISP ticket 123" onChange={(e) => setNote(e.target.value)} />
          </label>
          <p className="ph-hint">{NEVER_HELD.has(p.kind) ? 'This is about 911: acknowledging it shows that somebody is looking at it, and stops none of its emails.'
            : 'While it is acknowledged, this organization’s contacts are not emailed about it. Emails about 911 are not affected.'}</p>
          <div className="ph-actions">
            <button className="ph-btn ph-btn-sm" type="submit" disabled={busy}>Acknowledge</button>
            <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" onClick={() => setOpen(null)}>Cancel</button>
          </div>
        </form>
      ) : open === 'snooze' ? (
        <div className="ph-actions pv-snooze-group" role="group" aria-labelledby={`snooze-${p.id}`}>
          <span className="ph-hint" id={`snooze-${p.id}`}>Snooze this site’s alerts</span>
          {SNOOZE_HOURS.map((h) => (
            <button key={h} className="ph-btn ph-btn-secondary ph-btn-sm" type="button" disabled={busy}
              onClick={() => void snooze(new Date(Date.now() + h * 3600_000).toISOString())}>For {plural(h, 'hour')}</button>
          ))}
          <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" onClick={() => setOpen(null)}>Cancel</button>
        </div>
      ) : (
        <div className="ph-actions">
          {acts.includes('acknowledge') && <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" onClick={() => setOpen('ack')}>Acknowledge</button>}
          {acts.includes('withdraw') && (
            <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" disabled={busy}
              onClick={() => void run(() => api.del(`${base}/problems/${p.id}/acknowledge`))}>Withdraw acknowledgement</button>
          )}
          {acts.includes('snooze') && (p.snoozed_until
            ? <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" disabled={busy} onClick={() => void snooze(null)}>End the snooze</button>
            : <button className="ph-btn ph-btn-secondary ph-btn-sm" type="button" onClick={() => setOpen('snooze')}>Snooze this site’s alerts</button>)}
        </div>
      )}
      <ErrorText>{error}</ErrorText>
    </div>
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
