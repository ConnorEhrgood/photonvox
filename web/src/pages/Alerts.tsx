import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { AlertSettings, AlertSite, Notice, RecentAlerts, RecentProblem } from '../api/monitor'
import { ErrorText, Loading, StatusBadge } from '../components/ui'
import { plural, whenIn } from '../lib/format'
import { useLoad } from '../lib/useLoad'

/** The capability that changes alerts, acknowledges and snoozes (api/app/routes/alerts.py ALERTS; STEP5-PLAN §9 7e). */
export const ALERTS = 'vox.phone_system.build'

/** The fixed set of alerts (ARCHITECTURE §14: not a rule engine), when each is emailed and who hears of it (STEP5-PLAN §3.7). */
export const FIXED: { what: string; when: string; who: string; about911?: boolean }[] = [
  { what: 'A site’s phones all go offline', when: 'After the site’s confirm time', who: 'Your contacts' },
  { what: 'One phone is offline', when: 'Only where a site switches it on below', who: 'Your contacts' },
  { what: 'Photon’s phone engine isn’t working right', when: 'After 5 minutes', who: 'Your contacts and Photon' },
  { what: 'Outside calls are not getting through', when: 'After 5 minutes', who: 'Your contacts and Photon' },
  { what: '911 calls cannot go through', when: 'At once', who: 'Your contacts and Photon', about911: true },
  { what: 'Someone called 911', when: 'At once', who: 'Your contacts and Photon', about911: true },
  { what: 'A 911 address was rejected', when: 'At once', who: 'Your contacts and Photon', about911: true },
  { what: 'Back to normal', when: 'After 5 minutes back, if the start was emailed', who: 'Whoever was told it started' },
]

const MODE: Record<AlertSettings['mode'], { tone: 'info' | 'warning'; words: string } | null> = {
  off: { tone: 'warning', words: 'Alert email is off on this server: PhotonVox records what it would send and sends nothing, not even for a 911 call. Problems still show on the Dashboard.' },
  staff: { tone: 'info', words: 'Alert email is in its trial week: every email goes to Photon staff only, so they can check the wording. 911 email also goes to the extra addresses this organization has set. Problems still show on the Dashboard.' },
  on: null,
}

/** When and to whom one of them goes on this server now (api/app/alerts.py `mails`): with alert email off nothing goes; in the trial week everything goes to Photon, and email about 911 also to
 *  the extra addresses. */
export function goes(f: (typeof FIXED)[number], d: AlertSettings): string {
  if (d.mode === 'off') return 'Not emailed: alert email is off'
  if (d.mode === 'staff') return `${f.when} · ${f.about911 && d.who.extra > 0 ? 'Photon and your extra addresses, for now' : 'Photon only, for now'}`
  return `${f.when} · ${f.who}`
}

const STATUS: Record<Notice['status'], { tone: 'ok' | 'info' | 'warning' | 'error'; label: string }> = {
  sent: { tone: 'ok', label: 'Sent' }, queued: { tone: 'info', label: 'Sending' }, skipped: { tone: 'warning', label: 'Not sent' },
  failed: { tone: 'error', label: 'Failed' },
}

const KIND: Record<string, string> = {
  site_offline: 'Site offline', phone_offline: 'Phone offline', engine_down: 'Phone engine', trunk_trouble: 'Outside calls',
  emergency_route_down: '911 route', emergency_call: '911 call', emergency_address_invalid: '911 address',
}

/** Who the organization's alerts go to now, in words. */
export function whoIsTold(who: AlertSettings['who']): string {
  const extra = who.extra ? ` and ${plural(who.extra, 'extra address', 'extra addresses')}` : ''
  if (who.source === 'partner') return `Your partner’s contacts (${plural(who.people, 'person', 'people')})${extra}.`
  if (who.source === 'organization') return `This organization’s owners and admins (${plural(who.people, 'person', 'people')})${extra}.`
  if (who.source === 'extra') return `Only the extra addresses (${who.extra}).`
  return 'Nobody: there is no owner or admin with an email address, and no extra address.'
}

/** What was emailed of a problem's start, in a few words. */
export function told(p: RecentProblem, tz?: string): string {
  const n = p.start
  if (!n) return p.cleared_at || p.closed_at ? 'Not emailed: back to normal before its confirm time.' : 'Not emailed yet.'
  if (n.status === 'sent') return `Emailed ${whenIn(n.at, tz)} to ${plural(n.to, 'address', 'addresses')}.`
  if (n.status === 'queued') return `Being sent to ${plural(n.to, 'address', 'addresses')}.`
  if (n.status === 'failed') return `Could not be sent${n.reason ? `: ${n.reason}` : '.'}`
  return n.reason ? `Not emailed: ${n.reason}` : 'Not emailed.'
}

interface Draft { confirm_min: number; phone_on: boolean; phone_offline_min: number; open_hours_only: boolean }

const draftOf = (s: AlertSite): Draft => ({ confirm_min: s.confirm_min, phone_on: s.phone_offline_min !== null, phone_offline_min: s.phone_offline_min ?? 30,
  open_hours_only: s.open_hours_only })

/** Settings → Alerts (docs/STEP5-PLAN.md §3.7, WP7): the fixed set of alerts and who is told, per site the confirm time for a site outage,
 *  the per-phone alert (off by default) and open hours only, the organization's extra addresses, your own "email me", and the last week's
 *  problems with what was emailed of each. A person limited to some sites sees and changes only theirs. */
export function AlertsPage() {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}`
  const settings = useLoad(() => api.get<AlertSettings>(`${base}/alert-settings`), [api, base])
  const recent = useLoad(() => api.get<RecentAlerts>(`${base}/alerts`), [api, base])
  const [saved, setSaved] = useState(false)
  const data = settings.data
  if (!data) return <section aria-label="Alerts"><h2>Alerts</h2>{settings.error ? <ErrorText>{settings.error}</ErrorText> : <Loading what="the alert settings" />}</section>
  const mode = MODE[data.mode]
  const tz = data.sites[0]?.timezone
  return (
    <section aria-label="Alerts" className="pv-alerts">
      <h2>Alerts</h2>
      <p>PhotonVox emails a small, fixed set of alerts about this phone system. Every problem also shows on the Dashboard within a minute,
        whether or not it is emailed.</p>
      {mode && <p className={`ph-card pv-alerts-mode ph-edge ph-edge-${mode.tone}`} role="status">{mode.words}</p>}

      <h3>What is emailed</h3>
      <ul className="pv-plain pv-alerts-fixed">
        {FIXED.map((f) => <li key={f.what} className="ph-card"><strong>{f.what}</strong><span className="ph-hint">{goes(f, data)}</span></li>)}
      </ul>
      <p><strong>{data.mode === 'on' ? 'Who is told:' : 'Who will be told once alert email is on:'}</strong> {whoIsTold(data.who)} A person limited to some sites hears only of theirs.
        {data.mode === 'on' && ' Alerts about 911 are sent at once, also while other alerts are snoozed or acknowledged.'}</p>

      {/* the form starts from what was read, afresh after each save */}
      <SettingsForm key={JSON.stringify(data)} data={data} base={base} reload={settings.reload} saved={saved} setSaved={setSaved} />

      <h3>The last week</h3>
      <ErrorText>{recent.error}</ErrorText>
      {recent.data && (recent.data.problems.length === 0 ? <p className="ph-hint">No problems in the last week.</p> : (
        <ul className="pv-plain pv-alerts-recent">
          {recent.data.problems.map((p) => (
            <li key={p.id} className="ph-card">
              <p className="pv-alerts-recent-head">
                <StatusBadge tone={p.closed_at || p.cleared_at ? 'ok' : 'warning'}>{KIND[p.kind] ?? 'Problem'}</StatusBadge>
                <span className="ph-hint">{whenIn(p.since, tz)}{p.site_name ? ` · ${p.site_name}` : ''}{p.acknowledged ? ' · acknowledged' : ''}</span>
              </p>
              <p className="pv-problem-words">{p.words}</p>
              <p className="ph-hint">{told(p, tz)}{p.recovery?.status === 'sent' ? ` Its end was emailed ${whenIn(p.recovery.at, tz)}.` : ''}</p>
            </li>
          ))}
        </ul>
      ))}
      {recent.data && recent.data.mails.length > 0 && (
        <>
          <h3>Recent alert email</h3>
          <ul className="pv-plain pv-alerts-mails">
            {recent.data.mails.map((m) => (
              <li key={m.id} className="ph-card pv-alerts-mail">
                <StatusBadge tone={STATUS[m.status].tone}>{STATUS[m.status].label}</StatusBadge>
                <span className="pv-alerts-mail-subject">{m.subject || '(no email)'}</span>
                <span className="ph-hint">{m.to ?? 'nobody'} · {whenIn(m.sent_at ?? m.created_at, tz)}{m.reason ? ` · ${m.reason}` : ''}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

/** Each site's settings, the extra addresses and "email me", from what was read; Save sends them all (only the sites the person may change). */
function SettingsForm({ data, base, reload, saved, setSaved }: { data: AlertSettings; base: string; reload: () => Promise<void>; saved: boolean;
  setSaved: (v: boolean) => void }) {
  const { api } = useAuth()
  const { can } = useTenant()
  const [drafts, setDrafts] = useState<Record<string, Draft>>(() => Object.fromEntries(data.sites.map((s) => [s.id, draftOf(s)])))
  const [extra, setExtra] = useState((data.extra_emails ?? []).join('\n'))
  const [mailMe, setMailMe] = useState(data.mail_me)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const mayChange = can(ALERTS)
  const set = (id: string, change: Partial<Draft>) => { setSaved(false); setDrafts((d) => ({ ...d, [id]: { ...d[id], ...change } })) }
  const run = async (fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(true); setError(null)
    try { await fn(); await reload(); after?.() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const save = () => {
    setSaved(false)
    const sites = Object.fromEntries(data.sites.filter((s) => s.can_change).map((s) => {
      const d = drafts[s.id]
      return [s.id, { confirm_min: d.confirm_min, phone_offline_min: d.phone_on ? d.phone_offline_min : null, open_hours_only: d.phone_on && d.open_hours_only }]
    }))
    const body: Record<string, unknown> = { sites, mail_me: mailMe }
    if (data.can_change_extra) body.extra_emails = extra.split(/[\s,;]+/).map((a) => a.trim()).filter(Boolean)
    return run(() => api.put(`${base}/alert-settings`, body), () => setSaved(true))
  }
  const [cmin, cmax] = data.ranges.confirm_min
  const [pmin, pmax] = data.ranges.phone_offline_min
  return (
    <>
      <h3>Each site</h3>
      <ul className="pv-plain pv-alerts-sites">
        {data.sites.map((s) => {
          const d = drafts[s.id]
          const off = !mayChange || !s.can_change || busy
          return (
            <li key={s.id} className="ph-card pv-alerts-site">
              <h4>{s.name}</h4>
              {s.snoozed_until && (
                <p className="pv-alerts-snoozed">
                  <StatusBadge tone="info">Snoozed</StatusBadge> Its alerts are held until {whenIn(s.snoozed_until, s.timezone)}.{' '}
                  {mayChange && s.can_change && (
                    <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy}
                      onClick={() => void run(() => api.post(`${base}/sites/${s.id}/snooze`, { until: null }))}>End the snooze</button>
                  )}
                </p>
              )}
              <label className="ph-field">
                <span>Email a site outage after (minutes)</span>
                <input className="ph-input pv-alerts-number" type="number" min={cmin} max={cmax} value={d.confirm_min} disabled={off}
                  aria-describedby={`confirm-${s.id}`} onChange={(e) => set(s.id, { confirm_min: Number(e.target.value) })} />
              </label>
              <p className="ph-hint pv-alerts-hint" id={`confirm-${s.id}`}>{cmin} to {cmax}. A shorter outage shows on the Dashboard and is not emailed.</p>
              <label className="pv-alerts-check">
                <input type="checkbox" checked={d.phone_on} disabled={off} onChange={(e) => set(s.id, { phone_on: e.target.checked })} />
                <span>Email when one phone is offline</span>
              </label>
              {d.phone_on && (
                <>
                  <label className="ph-field">
                    <span>After (minutes)</span>
                    <input className="ph-input pv-alerts-number" type="number" min={pmin} max={pmax} value={d.phone_offline_min} disabled={off}
                      onChange={(e) => set(s.id, { phone_offline_min: Number(e.target.value) })} />
                  </label>
                  <label className="pv-alerts-check">
                    <input type="checkbox" checked={d.open_hours_only} disabled={off || !s.has_hours} onChange={(e) => set(s.id, { open_hours_only: e.target.checked })} />
                    <span>Only during the site’s open hours{!s.has_hours && <span className="ph-hint"> (this site has no open hours set)</span>}</span>
                  </label>
                </>
              )}
            </li>
          )
        })}
      </ul>

      {data.extra_emails !== null && (
        <label className="ph-field">
          <span>Extra addresses <span className="ph-hint">(up to {data.ranges.extra_emails}, one per line)</span></span>
          <textarea className="ph-input pv-alerts-extra" rows={3} value={extra} disabled={!data.can_change_extra || busy}
            onChange={(e) => { setSaved(false); setExtra(e.target.value) }} placeholder="frontdesk@example.com" />
        </label>
      )}
      <label className="pv-alerts-check">
        <input type="checkbox" checked={mailMe} disabled={!mayChange || busy} onChange={(e) => { setSaved(false); setMailMe(e.target.checked) }} />
        <span>Email me these alerts <span className="ph-hint">(when I am one of the people told)</span></span>
      </label>
      <ErrorText>{error}</ErrorText>
      {mayChange && (
        <div className="ph-actions">
          <button className="ph-btn" type="button" disabled={busy} onClick={() => void save()}>Save</button>
          {saved && <span className="ph-hint" role="status">Saved.</span>}
        </div>
      )}
    </>
  )
}
