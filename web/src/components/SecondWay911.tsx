import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import type { EmergencyLineRow, EmergencyWays, EmergencyWaysOrganization } from '../api/types'
import { inOrder, lineWays } from '../lib/ways911'
import { useLoad } from '../lib/useLoad'
import { ErrorText, Loading, Modal, StatusBadge } from './ui'

const called = (l: EmergencyLineRow) => (l.name ? `${l.name}, ${l.site}` : l.site || 'a site')

/** Platform > 911: which phones' 911 calls have a second way out, through which carriers, and setting one (Photon staff only; docs/911-SECOND-WAY-OUT.md). It is
 *  saved in the organization's draft, so it reaches the phones with the next publish. */
export function SecondWay911() {
  const { api } = useAuth()
  const ways = useLoad(() => api.get<EmergencyWays>('/platform/911-ways'), [api])
  const [editing, setEditing] = useState<{ org: EmergencyWaysOrganization; line: EmergencyLineRow } | null>(null)
  const orgs = (ways.data?.organizations ?? []).filter((o) => o.lines.length > 0)
  return (
    <>
      <h3>Second way out for 911</h3>
      <p className="ph-hint">When the first carrier does not take a 911 call, it goes out through a second one, showing a number of that carrier’s own, registered for 911 at the
        same address. Without a second way out, a 911 call fails with its one carrier.</p>
      <ErrorText>{ways.error}</ErrorText>
      {ways.loading && !ways.data && <Loading what="911’s ways out" />}
      {ways.data && orgs.length === 0 && <p className="ph-hint">No phone system has a site with a 911 number yet.</p>}
      {orgs.map((o) => (
        <div key={o.tenant_id} className="ph-card">
          <p><strong>{o.organization}</strong>{o.held && <> <StatusBadge tone="warning">Changes held</StatusBadge></>}</p>
          <ul className="pv-plain">
            {o.lines.map((l) => (
              <li key={l.path}>
                <strong>{called(l)}</strong>{' '}
                {l.problems.length > 0 ? <StatusBadge tone="error">Can’t be published</StatusBadge>
                  : l.waiting ? <StatusBadge tone="warning">Waits for a publish</StatusBadge>
                  : l.live ? <StatusBadge tone="ok">Two ways out</StatusBadge> : <StatusBadge tone="info">One way out</StatusBadge>}{' '}
                <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Second way out for ${called(l)}, ${o.organization}`} onClick={() => setEditing({ org: o, line: l })}>
                  {l.second ? 'Change' : 'Set up'}</button>
                <br /><span className="ph-hint">{inOrder(lineWays(o.first.carrier_label, l, l.second))} {l.address ? `Address: ${l.address}.` : 'No 911 address yet.'}</span>
                {l.waiting && <><br /><span className="ph-hint">On the phones now: {inOrder(lineWays(o.first.carrier_label, l, l.live))}</span></>}
                {l.problems.map((p) => <p key={p} className="ph-error">{p}</p>)}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {editing && ways.data && <WayForm {...editing} carriers={ways.data.carriers} onClose={() => setEditing(null)} onSaved={async () => { setEditing(null); await ways.reload() }} />}
    </>
  )
}

function WayForm({ org, line, carriers, onClose, onSaved }: {
  org: EmergencyWaysOrganization; line: EmergencyLineRow; carriers: EmergencyWays['carriers']; onClose: () => void; onSaved: () => Promise<void>
}) {
  const { api } = useAuth()
  const [number, setNumber] = useState(line.second?.number ?? '')
  const [leads, setLeads] = useState(line.second?.leads ?? false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chosen = line.choices.find((c) => c.number === number)
  const second = chosen?.carrier_label ?? 'the second carrier'
  const send = async (to: string | null) => {
    setBusy(true); setError(null)
    try {
      await api.put(`/platform/911-ways/${org.tenant_id}`, { line: line.path, number: to, leads: to !== null && leads })
      await onSaved()
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); setBusy(false) }
  }
  return (
    <Modal title={`911 from ${called(line)}`} onClose={onClose}>
      <p className="ph-hint">First way: {org.first.carrier_label}, showing {line.number}. {line.address ? `Address: ${line.address}.` : ''}</p>
      {line.choices.length === 0
        ? <p>This organization has no number of another carrier that is free for this. Order one and assign it to the organization, then register it for 911 at this address (Number stock).</p>
        : (
          <div className="ph-field">
            <label htmlFor="pv-way-number">Number for the second way out</label>
            <select id="pv-way-number" className="ph-input" value={number} onChange={(e) => setNumber(e.target.value)}>
              <option value="">Choose…</option>
              {line.choices.map((c) => <option key={c.number} value={c.number}>{c.number} ({c.carrier_label}){c.problem ? ', not ready' : ''}</option>)}
            </select>
            {chosen?.problem && <small className="ph-error">{chosen.problem}</small>}
            <small className="ph-hint">The 911 center may call this number back, so from then on it rings what {line.number} rings.</small>
          </div>
        )}
      {line.choices.length > 0 && (
        <fieldset className="ph-field">
          <legend>Order</legend>
          <label className="ph-check"><input type="radio" name="pv-way-order" checked={!leads} onChange={() => setLeads(false)} /> {org.first.carrier_label} first, then {second}</label>
          <label className="ph-check"><input type="radio" name="pv-way-order" checked={leads} onChange={() => setLeads(true)} /> {second} first, then {org.first.carrier_label}</label>
          <small className="ph-hint">The second is tried when the first is down, refuses the call, is busy, says nothing for {org.after_s} seconds, or breaks the call off before
            anybody answered. Never while it rings, and never once somebody was heard. Turn the order around while a number moves between carriers, or while the first one has trouble.</small>
        </fieldset>
      )}
      {carriers.filter((c) => c.why_not && c.key !== org.first.carrier).map((c) => <p key={c.key} className="ph-hint">{c.why_not}</p>)}
      <p className="ph-hint">Saved in the organization’s draft. It reaches the phones with the next publish, together with whatever else waits there.</p>
      <ErrorText>{error}</ErrorText>
      <div className="ph-modal-footer">
        {line.second && <button className="ph-btn ph-btn-danger" disabled={busy} onClick={() => void send(null)}>Take the second way out away</button>}
        <button className="ph-btn" disabled={busy || !chosen || !!chosen.problem} onClick={() => void send(number)}>Save</button>
      </div>
    </Modal>
  )
}
