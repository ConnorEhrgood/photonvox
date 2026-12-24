// My phone (docs/A1-PLAN.md §13.2): your lines in this organization and where their calls ring (read only in A1), turning on calls in
// this browser, and your devices in every organization, with "This browser" marked and Sign out.

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import { ignoreNotFound } from '../api/client'
import type { AppDevice, Line, MyDevice } from '../api/types'
import { useCalling, type Calling } from '../calling/CallingProvider'
import { LINE_CHECK_FAILED, NOT_LINKED, NOT_LINKED_ADMIN, NO_LINES_HERE, lineStateText } from '../calling/copy'
import type { SessionView } from '../calling/hub'
import { LineStatus, PhaseBadge } from '../components/LineStatus'
import { MyButtons } from '../components/MyButtons'
import { About911 } from '../components/Notice911'
import { RingHealth } from '../components/RingHealth'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { ago } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { ringLabel } from './Users'

const PLATFORM: Record<AppDevice['platform'], string> = { browser: 'Browser', desktop: 'Desktop app', ios: 'iPhone app', android: 'Android app' }

export function MyPhonePage() {
  const calling = useCalling()
  const { current, can } = useTenant()
  const tid = current!.id
  const hub = calling?.hub
  useEffect(() => { hub?.refresh(tid) }, [hub, tid])
  const load = calling?.lines[tid]
  const notLinked = can('vox.phone.enroll') ? NOT_LINKED_ADMIN : NOT_LINKED
  return (
    <>
      <PageHeader title="My phone" />
      {!load || load.status === 'loading' ? <Loading what="your phone" />
        : load.status === 'error' ? (
          <div className="ph-empty">
            <p>{LINE_CHECK_FAILED}</p>
            <button type="button" className="ph-btn ph-btn-secondary" onClick={() => hub?.refresh(tid)}>Try again</button>
          </div>
        )
        : load.status === 'none' ? <div className="ph-empty"><p>{current!.source === 'partner' ? NO_LINES_HERE : notLinked}</p></div>
        : load.lines.length === 0 ? <div className="ph-empty"><p>{notLinked}</p></div>
        : (
          <section aria-label="Your lines" className="pv-lines">
            {load.lines.map((l) => <MyLine key={l.user} line={l} s={(calling as Calling).sessions.find((s) => s.tenantId === tid && s.line.user === l.user)} />)}
          </section>
        )}
      {load?.status === 'ok' && load.lines.length > 0 && <About911 />}
      <MyButtons />
      <MyDevices calling={calling} />
      <p className="ph-hint pv-later">Your voicemail, greetings and call forwarding come here in a later step.</p>
    </>
  )
}

function MyLine({ line, s }: { line: Line; s?: SessionView }) {
  const at = useOrgPath()
  return (
    <div className="ph-card pv-line">
      <div className="pv-line-head">
        <div><strong>{line.name ?? 'A line no longer on the phone system'}</strong>{line.extension && <span className="ph-hint"> Extension {line.extension}</span>}</div>
        {s && <PhaseBadge s={s} />}
      </div>
      {/* A line no longer published has no ring of its own (vox-api fills in everywhere); on a phone system taken over in place, everywhere
          is the engine's own setting (D11). */}
      {line.state !== 'not_published' && <p className="ph-hint">Where calls ring: {ringLabel(line.ring, line.state === 'adopted')}. Your admin sets this.</p>}
      {!s ? <p>{lineStateText(line.state)}</p> : (
        <>
          <LineStatus s={s} />
          {s.phase === 'available' && <p><Link to={at('/calls')}>Open Calls</Link> to make a call.</p>}
        </>
      )}
    </div>
  )
}

function MyDevices({ calling }: { calling: Calling | null }) {
  const { api } = useAuth()
  const devices = useLoad(() => api.get<{ devices: MyDevice[] }>('/me/devices'), [api])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const mine = calling?.hub.localDevices() ?? new Set<string>()
  const here = (id: string) => calling?.sessions.find((s) => s.deviceId === id)
  const active = (devices.data?.devices ?? []).filter((d) => d.state === 'active')
  const orgs = new Set(active.map((d) => d.tenant_id))
  const signOut = async (d: MyDevice) => {
    setBusy(d.id)
    setError(null)
    try {
      const s = here(d.id)
      if (s && calling) await calling.hub.signOutHere(s.slot)
      // 404: not this person's device any more (or not there): the list, read again, shows what is left.
      else await api.del(`/me/devices/${d.id}`).catch(ignoreNotFound)
      await devices.reload()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally { setBusy(null) }
  }
  return (
    <section className="pv-devices" aria-label="Your devices">
      <h2 className="pv-h">Your devices</h2>
      <p className="ph-hint">Browsers and apps that can make and take calls on your lines. Sign out one you no longer use.</p>
      <ErrorText>{devices.error}</ErrorText>
      {devices.loading && !devices.data && <Loading what="your devices" />}
      {devices.data && active.length === 0 && <p className="ph-hint">None yet.</p>}
      {active.length > 0 && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>Device</th>{orgs.size > 1 && <th>Organization</th>}<th>Added</th><th>Last used</th><th /></tr></thead>
            <tbody>
              {active.map((d) => {
                // Not while a call is up on this browser's device: signing it out would end that call (and never a 911 call, D15).
                const up = here(d.id)?.calls ?? []
                const held = up.length === 0 ? undefined : up.some((c) => c.emergency) ? 'You can sign out after the 911 call ends.' : 'You can sign out after the call ends.'
                return (
                  <tr key={d.id}>
                    <td data-label="Device" className="pv-who">
                      <strong>{d.label || d.model || PLATFORM[d.platform]}</strong> {mine.has(d.id) && <StatusBadge tone="info">This browser</StatusBadge>}
                      <div className="ph-hint">{PLATFORM[d.platform]}</div>
                      <RingHealth d={d} />
                    </td>
                    {orgs.size > 1 && <td data-label="Organization">{d.organization ?? ''}</td>}
                    <td data-label="Added">{new Date(d.created_at).toLocaleDateString()}</td>
                    <td data-label="Last used">{d.last_seen_at ? ago(d.last_seen_at) : '—'}</td>
                    <td data-label="">
                      <button className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy === d.id || held !== undefined} title={held}
                        onClick={() => void signOut(d)}>Sign out</button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <ErrorText>{error}</ErrorText>
    </section>
  )
}
