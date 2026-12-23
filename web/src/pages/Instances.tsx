import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import type { AlertMode, FailedMail, InstanceGateway, PlatformInstance, PlatformMonitor, StaffProblem } from '../api/monitor'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { ago, plural, whenIn } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { ENGINE, ENGINE_LATE_S } from './Platform'

// Platform's Instances tab (docs/STEP5-PLAN.md §3.12, WP9): the monitor's own health, the alert emails that failed in the last day, and
// each engine as the monitor last read it (its state, versions, operations, profiles, pinging, registrations and calls), its carrier
// gateways with the number stock of each carrier, Photon staff's open problems on it, and its maintenance window. Photon staff's alone
// (GET /platform/monitor and /platform/instances); nothing here is ever shown to a customer.

const REFRESH_MS = 30_000
const MONITOR: Record<PlatformMonitor['monitor']['state'], ['ok' | 'error' | 'warning', string]> = {
  running: ['ok', 'Running'], stopped: ['error', 'Stopped'], never: ['warning', 'No pass yet'],
}
const MODE: Record<AlertMode, string> = {
  off: 'Off: each alert is recorded with its words, and nothing is sent.',
  staff: 'Photon staff only (the shadow week): partners’ alerts are recorded, and staff get a copy of each. 911 alerts also go to the extra addresses an organization has set.',
  on: 'On: partners and Photon staff are emailed.',
}
const ROLE: Record<PlatformInstance['role'], string> = { active: 'Active', standby: 'Standby', draining: 'Draining' }
// A maintenance window holds partners' email about the engine (never staff's, never 911's), at most two days ahead.
const WINDOWS: [string, number][] = [['1 hour', 1], ['4 hours', 4], ['12 hours', 12], ['1 day', 24]]

/** "12 days 4 hours", "3 hours 10 minutes", "7 minutes". */
export function uptime(s: number): string {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  if (d) return `${plural(d, 'day')} ${plural(h, 'hour')}`
  if (h) return `${plural(h, 'hour')} ${plural(m, 'minute')}`
  return plural(m, 'minute')
}

export function InstancesPage() {
  const { api } = useAuth()
  const instances = useLoad(() => api.get<PlatformInstance[]>('/platform/instances'), [api])
  const monitor = useLoad(() => api.get<PlatformMonitor>('/platform/monitor'), [api])
  const [error, setError] = useState<string | null>(null)
  usePolling(() => Promise.all([instances.reload(), monitor.reload()]), REFRESH_MS)
  const maintain = async (id: string, until: string | null) => {
    setError(null)
    try { await api.put(`/platform/instances/${id}/maintenance`, { until }); await instances.reload() } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <>
      <PageHeader title="Instances" as="h2" />
      <ErrorText>{error ?? monitor.error ?? instances.error}</ErrorText>
      {monitor.data && <MonitorCard m={monitor.data} />}
      {monitor.data && <FailedMails mails={monitor.data.failed_mails} />}
      <h3>Engines</h3>
      {instances.loading && !instances.data && <Loading what="engines" />}
      {instances.data?.length === 0 && <p className="ph-hint">No engine is registered yet (manage add-instance).</p>}
      {instances.data?.map((i) => <InstanceCard key={i.id} i={i} maintain={maintain} />)}
    </>
  )
}

function MonitorCard({ m }: { m: PlatformMonitor }) {
  const [tone, word] = MONITOR[m.monitor.state]
  const carriers = Object.entries(m.stock.by_carrier).map(([c, n]) => `${c} ${n}`).join(' · ')
  return (
    <section className="ph-card pv-platform-card" aria-labelledby="monitor-health">
      <div className="pv-line-head">
        <h3 id="monitor-health" className="pv-h">The monitor</h3>
        <StatusBadge tone={tone}>{word}</StatusBadge>
      </div>
      <dl className="ph-kv">
        <dt>Last pass</dt>
        <dd>{m.monitor.last_cycle_at
          ? <>{whenIn(m.monitor.last_cycle_at)} <span className="ph-hint">({ago(m.monitor.last_cycle_at)})</span>
            {m.monitor.state === 'stopped' && <span className="pv-problem-error"> Phones, sites and engines are not being watched: look at the monitor service on the host.</span>}</>
          : 'None yet: the monitor has not completed a pass.'}</dd>
        {m.monitor.host && <><dt>Host</dt><dd>{m.monitor.host}</dd></>}
        <dt>Usage figures</dt><dd>{m.monitor.last_usage_at ? `Read ${ago(m.monitor.last_usage_at)}` : 'Not read yet'}</dd>
        <dt>Alert email</dt>
        <dd>{MODE[m.alerts.mode]}{!m.alerts.ops_email && <span className="pv-problem-warning"> OPS_ALERT_EMAIL is not set: Photon staff’s alerts are recorded, not sent.</span>}</dd>
        <dt>Number stock</dt><dd>{plural(m.stock.total, 'number')} assigned to no organization{carriers && <span className="ph-hint"> ({carriers})</span>}</dd>
        <dt>Fraud breaker</dt><dd><StatusBadge tone="info">Not built yet</StatusBadge> <span className="ph-hint">{m.fraud_breaker.words}</span></dd>
      </dl>
    </section>
  )
}

function FailedMails({ mails }: { mails: FailedMail[] }) {
  return (
    <>
      <h3>Alert emails that failed in the last day</h3>
      {mails.length === 0 ? <p className="ph-hint">None.</p> : (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>When</th><th>To</th><th>About</th><th>Subject</th><th>Why</th></tr></thead>
            <tbody>
              {mails.map((f) => (
                <tr key={f.id}>
                  <td data-label="When" className="pv-who">{whenIn(f.created_at)}{f.exempt && <> <StatusBadge tone="error">911</StatusBadge></>}</td>
                  <td data-label="To">{f.to || <span className="ph-hint">nobody</span>}<div className="ph-hint">{f.audience === 'staff' ? 'Photon staff' : 'Partner or organization'}</div></td>
                  <td data-label="About">{f.organization ?? <span className="ph-hint">{f.audience === 'staff' ? 'Photon staff' : 'Several organizations'}</span>}</td>
                  <td data-label="Subject">{f.subject}</td>
                  <td data-label="Why">{f.reason ?? '—'} <span className="ph-hint">({plural(f.tries, 'try', 'tries')})</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

function GatewayState({ g }: { g: InstanceGateway }) {
  if (g.down === null || g.state === null) return <span className="ph-hint">Not read yet</span>
  return <><StatusBadge tone={g.down ? 'error' : 'ok'}>{g.down ? 'Down' : 'Up'}</StatusBadge> <span className="ph-hint">{g.state}{g.status ? ` · ${g.status}` : ''}</span></>
}

function Problems({ problems }: { problems: StaffProblem[] }) {
  if (!problems.length) return <p className="ph-hint">No open problems.</p>
  return (
    <ul className="pv-plain">
      {problems.map((p) => (
        <li key={p.id}>
          <StatusBadge tone={p.cleared_at ? 'ok' : p.severity === 'error' ? 'error' : 'warning'}>{p.cleared_at ? 'Back to normal' : p.severity === 'error' ? 'Problem' : 'Warning'}</StatusBadge>{' '}
          {p.words} <span className="ph-hint">{p.since && `since ${whenIn(p.since)}`}{p.told_at ? ` · staff told ${ago(p.told_at)}` : ''}</span>
        </li>
      ))}
    </ul>
  )
}

function Maintenance({ i, maintain }: { i: PlatformInstance; maintain: (id: string, until: string | null) => Promise<void> }) {
  const [hours, setHours] = useState(WINDOWS[0][1])
  if (i.maintenance_until && new Date(i.maintenance_until).getTime() > Date.now()) {
    return (
      <p>Maintenance window until {whenIn(i.maintenance_until)}: partners’ email about this engine is held (Photon staff’s and 911’s never are).{' '}
        <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void maintain(i.id, null)}>End the maintenance window</button></p>
    )
  }
  return (
    <div className="ph-actions pv-maintenance">
      <label className="ph-hint" htmlFor={`maintain-${i.id}`}>Maintenance window</label>
      <select id={`maintain-${i.id}`} className="ph-input" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
        {WINDOWS.map(([label, h]) => <option key={h} value={h}>{label}</option>)}
      </select>
      <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void maintain(i.id, new Date(Date.now() + hours * 3600e3).toISOString())}>
        Start the maintenance window
      </button>
    </div>
  )
}

function InstanceCard({ i, maintain }: { i: PlatformInstance; maintain: (id: string, until: string | null) => Promise<void> }) {
  const h = i.health
  const [tone, word] = ENGINE[h?.state ?? 'unknown']
  const m = i.monitor
  const late = h && h.lag_s >= ENGINE_LATE_S
  return (
    <section className="ph-card pv-platform-card" aria-labelledby={`engine-${i.id}`}>
      <div className="pv-line-head">
        <h4 id={`engine-${i.id}`} className="pv-h">{i.name} <span className="ph-hint">{ROLE[i.role]} · {i.region}{i.simulated ? ' · simulated (the demo)' : ''}</span></h4>
        <StatusBadge tone={tone}>{word}</StatusBadge>
      </div>
      {!h && <p className="ph-hint">The monitor has not read this engine yet.</p>}
      <dl className="ph-kv">
        {h && <>
          <dt>Read</dt>
          <dd>{h.collected_at && whenIn(h.collected_at)} <span className="ph-hint">({h.lag_s < 90 ? 'just now' : ago(h.collected_at!)})</span>
            {late && <span className="pv-problem-error"> Not read for {plural(Math.floor(h.lag_s / 60), 'minute')}: staff are emailed “engines not monitored”.</span>}</dd>
          {h.since && <><dt>{word} since</dt><dd>{whenIn(h.since)}</dd></>}
          <dt>FreeSWITCH</dt><dd>{h.freeswitch ?? '—'}{h.uptime_s !== null && <span className="ph-hint"> · up {uptime(h.uptime_s)}</span>}</dd>
          <dt>vox-agent</dt>
          <dd>{h.agent_version ?? '—'} <span className="ph-hint">· {h.operations ? h.operations.join(', ') : 'operations not reported (vox-agent 0.1.0)'}</span>
            {!h.agent_ok && <span className="pv-problem-error"> Not answering{h.error ? `: ${h.error}` : ''}.</span>}</dd>
          <dt>Load</dt><dd>{h.registrations ?? '—'} registrations · {h.calls ?? '—'} calls</dd>
          <dt>Profiles</dt><dd>{h.profiles.length ? h.profiles.map((p) => `${p.name} ${p.state}`).join(' · ') : '—'}</dd>
        </>}
        <dt>Pinging</dt>
        <dd>{m.pinging_profiles.length ? m.pinging_profiles.join(', ')
          : <span className="ph-hint">No profile checked yet: a pulled cable shows only when its registration expires.</span>}</dd>
        <dt>Monitor reads</dt>
        <dd>every {m.live_every_s} s · required {m.required_profiles.join(', ')} · apps on {m.app_profiles.join(', ')}
          {Object.keys(m.trunk_profiles).length > 0 && <> · trunks {Object.entries(m.trunk_profiles).map(([p, k]) => `${p} → ${k}`).join(', ')}</>}
          <span className="ph-hint"> · {m.own_login ? 'its own login' : 'the instance’s normal login'}</span></dd>
        <dt>Phone systems</dt><dd>{i.phone_systems.total} <span className="ph-hint">({i.phone_systems.published} published)</span></dd>
      </dl>
      <h5 className="pv-sub">Carrier gateways</h5>
      {i.gateways.length === 0 ? <p className="ph-hint">None.</p> : (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>Carrier</th><th>State</th><th>Since</th><th>Numbers in stock</th></tr></thead>
            <tbody>
              {i.gateways.map((g) => (
                <tr key={g.gateway}>
                  <td data-label="Carrier" className="pv-who">{g.key ?? <span className="ph-hint">not PhotonVox’s</span>} <span className="ph-hint pv-mono">{g.gateway}</span></td>
                  <td data-label="State"><GatewayState g={g} /></td>
                  <td data-label="Since">{g.since ? whenIn(g.since) : '—'}</td>
                  <td data-label="In stock">{g.stock ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h5 className="pv-sub">Open problems</h5>
      <Problems problems={i.problems} />
      <Maintenance i={i} maintain={maintain} />
    </section>
  )
}
