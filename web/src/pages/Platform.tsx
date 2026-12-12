import { useAuth } from '../auth/AuthContext'
import type { CustomerLines, InstanceState } from '../api/monitor'
import type { DirectoryStatus, PlatformOrganization } from '../api/types'
import { byId, CallingCell, ChangeCell, inLineOrder, PhonesCell, ProblemsCell, StateCell, TotalsLine } from '../components/CustomerLine'
import { ErrorText, Loading, StatusBadge } from '../components/ui'
import { ago } from '../lib/format'
import { useLoad } from '../lib/useLoad'

/** An engine's state in a word (Photon staff's: never shown to customers). */
export const ENGINE: Record<InstanceState, ['ok' | 'warning' | 'error' | 'info', string]> = {
  ok: ['ok', 'Working'], engine_down: ['error', 'Broken'], blind: ['error', 'Can’t see it'], unknown: ['info', 'Not read yet'],
}

/** The organization's other Photon products ("also console, guard"), or nothing. */
const also = (products?: string[]) => {
  const other = (products ?? []).filter((k) => k !== 'vox')
  return other.length ? `also ${other.join(', ')}` : ''
}

/** PhotonVox’s view of every organization entitled to it, with each one's phones, outside calls and problems as the monitor last read them
 *  (GET /monitor/customers?all=true: the same line an integrator sees, for the whole organization, plus the engine it runs on and its carrier
 *  gateways' own state). Opening this records a staff view in the audit log of each organization where you hold no grant, so it is read
 *  once, not polled. Partners and people are managed in the PhotonID directory. */
export function PlatformOrganizationsPage() {
  const { api } = useAuth()
  const orgs = useLoad(() => api.get<PlatformOrganization[]>('/platform/organizations'), [api])
  const dir = useLoad(() => api.get<DirectoryStatus>('/platform/directory'), [api])
  const lines = useLoad(() => api.get<CustomerLines>('/monitor/customers?all=true'), [api])
  const by = byId(lines.data)
  return (
    <>
      <h2 className="ph-sr-only">Organizations</h2>
      {dir.data && (
        dir.data.last_error
          ? <div className="ph-banner ph-banner-error" role="alert">The directory copy could not be refreshed: {dir.data.last_error}. {dir.data.last_ok_at ? `Last good pull ${ago(dir.data.last_ok_at)}.` : 'It has never succeeded.'}</div>
          : <p className="ph-hint">Directory copy: {dir.data.last_ok_at ? `up to date ${ago(dir.data.last_ok_at)}` : 'not pulled yet'}.</p>
      )}
      <ErrorText>{orgs.error}</ErrorText>
      <ErrorText>{lines.error && `The organizations’ status could not be loaded: ${lines.error}`}</ErrorText>
      {orgs.data && orgs.data.length > 0 && <TotalsLine data={lines.data} />}
      {orgs.loading && !orgs.data && <Loading what="organizations" />}
      {orgs.data && orgs.data.length === 0 && <div className="ph-empty"><p>No organization has PhotonVox switched on yet. Switch it on in the PhotonID directory.</p></div>}
      {orgs.data && orgs.data.length > 0 && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table-wide pv-customers">
            <thead><tr><th>Organization</th><th>Status</th><th>Phones</th><th>Outside calls</th><th>Problems</th><th>Engine</th><th>Last change</th></tr></thead>
            <tbody>
              {inLineOrder(orgs.data, lines.data).map((o) => {
                const line = by.get(o.id)
                const engine = line?.instance ? ENGINE[line.instance.state] : null
                return (
                  <tr key={o.id}>
                    <td data-label="Organization" className="pv-who">
                      <strong>{o.name}</strong>
                      {line?.demo && <> <StatusBadge tone="info">Demo</StatusBadge></>}
                      {o.status !== 'active' && <> <StatusBadge tone="warning">Restricted</StatusBadge></>}
                      <div className="ph-hint">{[o.plan_key, o.home_region, also(o.products)].filter(Boolean).join(' · ')}</div>
                    </td>
                    <td data-label="Status">{line ? <StateCell line={line} /> : <span className="ph-hint">{lines.loading && !lines.data ? 'Loading…' : '—'}</span>}</td>
                    <td data-label="Phones">{line ? <PhonesCell line={line} /> : ''}</td>
                    <td data-label="Outside calls">{line ? <CallingCell line={line} /> : ''}</td>
                    <td data-label="Problems">{line ? <ProblemsCell line={line} /> : ''}</td>
                    <td data-label="Engine">{line?.instance && engine ? <>{line.instance.name} <StatusBadge tone={engine[0]}>{engine[1]}</StatusBadge></> : ''}</td>
                    <td data-label="Last change">{line ? <ChangeCell line={line} /> : ''}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
