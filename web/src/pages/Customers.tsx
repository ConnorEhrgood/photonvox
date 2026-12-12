import { useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { orgPath, useTenant } from '../auth/TenantContext'
import type { CustomerLines } from '../api/monitor'
import { ROLE_LABEL } from '../api/types'
import { byId, CallingCell, ChangeCell, inLineOrder, LINES_REFRESH_MS, PhonesCell, ProblemsCell, StateCell, TotalsLine } from '../components/CustomerLine'
import { ErrorText, PageHeader, StatusBadge } from '../components/ui'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'

/** The integrator's home: every customer they work on, with each one's phones, outside calls and problems as the monitor last read them
 *  (GET /monitor/customers, docs/STEP5-PLAN.md §3.12, WP9), the ones with problems first. A customer where the person may not view the
 *  phone system (a plain user there) has no line: only its name and their access. Opening one makes it the current organization and goes
 *  to its dashboard. Asks again every 30 seconds while the page is visible. */
export function CustomersPage() {
  const { api } = useAuth()
  const { tenants } = useTenant()
  const nav = useNavigate()
  const d = useLoad(() => api.get<CustomerLines>('/monitor/customers'), [api])
  usePolling(d.reload, LINES_REFRESH_MS)
  const lines = byId(d.data)
  const open = (t: (typeof tenants)[number]) => nav(orgPath(t) + '/')
  return (
    <>
      <PageHeader title="Customers" />
      <TotalsLine data={d.data} />
      <ErrorText>{d.error && `The customers’ status could not be loaded: ${d.error}`}</ErrorText>
      <div className="ph-table-wrap">
        <table className="ph-table pv-table-wide pv-customers">
          <thead><tr><th>Customer</th><th>Status</th><th>Phones</th><th>Outside calls</th><th>Problems</th><th>Last change</th><th><span className="ph-sr-only">Open</span></th></tr></thead>
          <tbody>
            {inLineOrder(tenants, d.data).map((t) => {
              const line = lines.get(t.id)
              return (
                <tr key={t.id}>
                  <td data-label="Customer" className="pv-who">
                    <strong>{t.name}</strong>
                    {line?.demo && <> <StatusBadge tone="info">Demo</StatusBadge></>}
                    {t.status !== 'active' && <> <StatusBadge tone="warning">Restricted</StatusBadge></>}
                    <div className="ph-hint">{ROLE_LABEL[t.role]}{t.source === 'partner' ? ' (partner)' : ''}</div>
                  </td>
                  <td data-label="Status">{line ? <StateCell line={line} /> : <span className="ph-hint">{!d.data ? (d.loading ? 'Loading…' : '—') : 'Your role there doesn’t include its status'}</span>}</td>
                  <td data-label="Phones">{line ? <PhonesCell line={line} /> : ''}</td>
                  <td data-label="Outside calls">{line ? <CallingCell line={line} /> : ''}</td>
                  <td data-label="Problems">{line ? <ProblemsCell line={line} /> : ''}</td>
                  <td data-label="Last change">{line ? <ChangeCell line={line} /> : ''}</td>
                  <td data-label=""><button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Open ${t.name}`} onClick={() => open(t)}>Open</button></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="ph-hint">New customers are created in Manage organization, with PhotonVox switched on. They appear here by themselves.</p>
    </>
  )
}
