import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { CheckResult, DeviceDetail, Expect, ExtensionDetail, PhoneAction, Tone } from '../api/monitor'
import { classLabel, devicesLine, FromLine, since, ToneBadge, VerdictBadge } from '../components/Extensions'
import { REFRESH_MS } from '../components/PhonesCard'
import { Problems } from '../components/Problems'
import { ErrorText, Loading, PageHeader } from '../components/ui'
import { timeIn, whenIn } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { NotForYou } from './Hubs'
import { phoneName } from './Yealink'

const VIEW = 'vox.phone_system.view'
/** The expectation's choices as the select says them (rules.EXPECT), short enough to read closed on a phone; the hint under the select
 *  says what the choice means for this extension (expect.words). */
export const EXPECT_LABEL: Record<Expect, string> = {
  auto: 'Automatically', yes: 'Expected: a phone belongs here', no: 'Not monitored',
}
/** The phone's own controls PhotonVox can't do yet (rebooting, re-provisioning or resetting it through GDMS, moving it): listed disabled,
 *  with the server's reason, until they are built (STEP5-PLAN §3.12). */
const LATER = ['reboot', 'reprovision', 'factory_reset', 'move']
const EDGE: Record<Tone, string> = { good: ' ph-edge ph-edge-ok', info: ' ph-edge ph-edge-info', warning: ' ph-edge ph-edge-warning', error: ' ph-edge ph-edge-error', neutral: '' }

/** The disabled actions grouped by their reason, in order: one sentence under the buttons it explains (each button described by it). */
export function reasons(actions: PhoneAction[]): [string, PhoneAction[]][] {
  const out = new Map<string, PhoneAction[]>()
  for (const a of actions) {
    const why = a.why ?? 'Not on this page yet.'
    out.set(why, [...(out.get(why) ?? []), a])
  }
  return [...out]
}

/** When a device must register again, at the monitor's last read: "within 5 min". */
export const renews = (s: number | null) => (s === null ? '—' : s < 90 ? `within ${s} s` : `within ${Math.round(s / 60)} min`)

/** One extension (docs/STEP5-PLAN.md §3.12, WP8: the phone level before Step 4's GDMS data is wired), at phones/ext/:extension: its
 *  verdict from the phone system and Grandstream, its problems with what may be done about them, every device on it (the PhotonVox app
 *  beside the desk phone), Step 4's phones on it, whether it is monitored, where its calls go while it is offline, what needs GDMS (shown
 *  disabled with why) and its history. Check now asks the phone system once and changes nothing. The admins' and owners'. */
export function PhonePage() {
  const { can } = useTenant()
  return can(VIEW) ? <Extension /> : <NotForYou />
}

function Extension() {
  const { extension = '' } = useParams()
  const { api } = useAuth()
  const { current, can } = useTenant()
  const at = useOrgPath()
  const path = `/tenants/${current!.id}/phones/ext/${encodeURIComponent(extension)}`
  const d = useLoad(() => api.get<ExtensionDetail>(path), [api, path])
  usePolling(d.reload, REFRESH_MS)
  const [result, setResult] = useState<CheckResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const back = <Link className="ph-btn ph-btn-ghost" to={at('/phones')}>All phones</Link>
  const x = d.data
  if (!x) return <><PageHeader title={`Extension ${extension}`}>{back}</PageHeader>{d.error ? <ErrorText>{d.error}</ErrorText> : <Loading what="the extension" />}</>
  const tz = x.site.timezone
  const act = Object.fromEntries(x.actions.map((a) => [a.key, a]))
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const check = () => run(async () => { setResult(await api.post<CheckResult>(`${path}/check`)) })
  const expect = (value: Expect) => run(async () => { await api.put(`${path}/expect`, { expect: value }); await d.reload() })
  const devices: DeviceDetail[] = [...x.devices, ...x.app_devices]
  const later = x.actions.filter((a) => LATER.includes(a.key))
  return (
    <div className="pv-ext-page">
      <PageHeader title={`${x.name} (${x.extension})`}>
        {back}
        {act.check?.available && <button className="ph-btn" type="button" disabled={busy} onClick={() => void check()}>{busy ? 'Checking…' : 'Check now'}</button>}
      </PageHeader>
      <p className="ph-hint pv-ext-where">{x.kind === 'door' ? 'Door station' : 'Extension'} at {x.site.name}</p>
      <ErrorText>{error}</ErrorText>
      {result && <CheckPanel r={result} tz={tz} />}

      <div className={`ph-card pv-ext-verdict${EDGE[x.verdict.tone]}`}>
        <p className="pv-ext-verdict-head"><VerdictBadge v={x.verdict} /> <span>{x.verdict.words}<span className="ph-hint">{since(x.verdict.since, tz)}</span></span></p>
        <dl className="pv-ext-sources">
          <div><dt>Phone system</dt><dd>{x.engine.words ?? '—'}</dd></div>
          <div><dt>{x.gdms.vendor ? 'Yealink' : 'Grandstream'}</dt><dd><ToneBadge tone={x.gdms.tone}>{x.gdms.words}</ToneBadge>
            {x.gdms.since && <small className="ph-hint"> {x.gdms.vendor ? 'Last here' : 'Last read'} {whenIn(x.gdms.since, tz)}</small>}</dd></div>
        </dl>
        <FromLine sources={x.sources} tz={tz} />
      </div>

      <Problems problems={x.problems} tz={tz} sites={1} onChange={d.reload} />

      <section className="pv-ext-part" aria-labelledby="devices">
        <h2 id="devices" className="pv-h">Devices</h2>
        {devices.length === 0
          ? <p className="ph-hint">{x.sources.engine.state === 'ok' && x.listed ? 'No device is registered on this extension now.' : 'Not known right now.'}</p>
          : (
            <div className="ph-table-wrap">
              <table className="ph-table pv-table">
                <thead><tr><th>Device</th><th>Kind</th><th>Firmware</th><th>Pings</th><th>Registers again</th></tr></thead>
                <tbody>{devices.map((v, i) => (
                  <tr key={i}>
                    <td className="pv-who" data-label="Device"><strong>{v.name}</strong>{v.ua && v.ua !== v.name && <><br /><small className="ph-hint">{v.ua}</small></>}</td>
                    <td data-label="Kind">{classLabel(v.class)}</td>
                    <td data-label="Firmware">{v.firmware ?? '—'}</td>
                    <td data-label="Pings">{v.ping ?? '—'}{v.profile && <><br /><small className="ph-hint">profile {v.profile}</small></>}</td>
                    <td data-label="Registers again">{renews(v.expires_s)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        {x.app_devices.length > 0 && <p className="ph-hint">The PhotonVox app is listed beside the phones. It never counts as a desk phone online.</p>}
        {x.last_seen_at && <p className="ph-hint">A phone was last seen on it {whenIn(x.last_seen_at, tz)}.</p>}
      </section>

      <section className="pv-ext-part" aria-labelledby="grandstream">
        <h2 id="grandstream" className="pv-h">{x.phones.some((p) => p.vendor) ? 'Phones' : 'Grandstream'}</h2>
        {x.gdms.state === 'not_connected' && !x.phones.some((p) => p.vendor)
          ? <p className="ph-hint">Not connected yet. Each phone’s own status shows here once Photon’s Grandstream GDMS account is connected.</p>
          : x.phones.length === 0
            ? <p className="ph-hint">No phone was added on this extension through Grandstream GDMS. {can('vox.phone.enroll') && <Link to={at('/phones/add')}>Add phones</Link>}</p>
            : (
              <ul className="pv-plain">
                {x.phones.map((p) => (
                  <li key={p.id} className="ph-card pv-ext-gdms">
                    <strong>{phoneName(p)}</strong> <span className="ph-hint">MAC {p.mac}</span> <ToneBadge tone={p.tone}>{p.words}</ToneBadge>
                    {p.adopted && <> <ToneBadge tone="info">Not taken over yet</ToneBadge></>}
                    <br /><small className="ph-hint">{[p.firmware && `Firmware ${p.firmware}`, p.checked_at && `${p.vendor ? 'fetched its settings' : 'read'} ${whenIn(p.checked_at, tz)}`].filter(Boolean).join(' · ')}</small>
                    {p.error && <small className="ph-error">{p.error}</small>}
                  </li>
                ))}
              </ul>
            )}
      </section>

      <section className="pv-ext-part" aria-labelledby="monitoring">
        <h2 id="monitoring" className="pv-h">Monitoring</h2>
        {act.expect?.available && (
          <label className="ph-field pv-ext-expect">Monitor this extension
            <select className="ph-input" value={x.expect.value} disabled={busy} onChange={(e) => void expect(e.target.value as Expect)}>
              {x.expect.choices.map((c) => <option key={c} value={c}>{EXPECT_LABEL[c] ?? c}</option>)}
            </select>
          </label>
        )}
        <p className="ph-hint">{x.expect.words}{x.expect.set_by ? ` Set by ${x.expect.set_by}${x.expect.set_at ? `, ${whenIn(x.expect.set_at, tz)}` : ''}.` : ''}</p>
      </section>

      {(x.offline_calls || later.length > 0) && (
        <section className="pv-ext-part" aria-labelledby="can-do">
          <h2 id="can-do" className="pv-h">What you can do</h2>
          {x.offline_calls && (
            <p>{x.offline_calls.words}{' '}
              {act.unreachable?.available && <Link to={at(`/site/${x.site.slug}`)}>Where calls go at {x.site.name}</Link>}</p>
          )}
          {later.length > 0 && (
            <ul className="pv-plain pv-ext-later">
              {reasons(later).map(([why, acts], i) => (
                <li key={why}>
                  {acts.map((a) => <button key={a.key} className="ph-btn ph-btn-secondary ph-btn-sm" type="button" disabled aria-describedby={`why-${i}`}>{a.label}</button>)}
                  {' '}<small className="ph-hint" id={`why-${i}`}>{why}</small>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section className="pv-ext-part" aria-labelledby="history">
        <h2 id="history" className="pv-h">History</h2>
        {x.events.length === 0 ? <p className="ph-hint">No changes yet.</p> : (
          <ol className="pv-plain pv-ext-history">
            {x.events.map((e, i) => <li key={i}><time dateTime={e.at}>{whenIn(e.at, tz)}</time> <span>{e.words}</span></li>)}
          </ol>
        )}
      </section>
    </div>
  )
}

/** Check now's answer: what the phone system says now. Nothing is stored; the page follows at the monitor's next read. */
function CheckPanel({ r, tz }: { r: CheckResult; tz: string }) {
  return (
    <div className={`ph-banner ph-banner-${r.ok && r.registered ? 'ok' : 'warning'} pv-ext-check`} role="status">
      <p><strong>Checked at {timeIn(r.at, tz)}.</strong> {r.words}</p>
      {r.devices.length > 0 && <p className="ph-hint">{devicesLine(r.devices)}</p>}
      <p className="ph-hint">Nothing was changed. This page follows at PhotonVox’s next read, within a minute.</p>
    </div>
  )
}
