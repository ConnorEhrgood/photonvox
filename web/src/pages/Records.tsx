import { useAuth } from '../auth/AuthContext'
import type { RecordKind, RecordKinds } from '../api/monitor'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { plural } from '../lib/format'
import { useLoad } from '../lib/useLoad'

// Platform's Records tab (December audit VOX-A-11): how long records of 911 and alert email are kept, and what the daily clean-up deletes, or would delete
// once RETENTION_DELETE names the kind. Photon staff's alone, read only (GET /platform/retention).

const day = (iso: string) => new Date(iso).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })

export function RecordsPage() {
  const { api } = useAuth()
  const got = useLoad(() => api.get<RecordKinds>('/platform/retention'), [api])
  const kinds = got.data?.kinds ?? []
  return (
    <>
      <PageHeader title="Records" as="h2" />
      <p className="ph-hint">How long PhotonVox keeps records of 911 calls and alert email. {kinds.length > 0 && !kinds.some((k) => k.deletes) && 'Nothing is deleted now: the figures show what would be.'}</p>
      <ErrorText>{got.error}</ErrorText>
      {got.loading && !got.data && <Loading what="records" />}
      {kinds.length > 0 && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>Records</th><th>Kept</th><th>Stored</th><th>Past that</th><th>Deletion</th></tr></thead>
            <tbody>
              {kinds.map((k) => (
                <tr key={k.key}>
                  <td data-label="Records" className="pv-who"><strong>{k.title}</strong></td>
                  <td data-label="Kept">{k.period} <span className="ph-hint">after {k.counts_from}</span></td>
                  <td data-label="Stored">{k.stored.toLocaleString()}</td>
                  <td data-label="Past that">{k.due.toLocaleString()}</td>
                  <td data-label="Deletion">{k.deletes ? <StatusBadge tone="ok">On, daily</StatusBadge> : <StatusBadge tone="info">Off</StatusBadge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {kinds.filter((k) => k.due > 0).map((k) => <Due key={k.key} k={k} />)}
      <p className="ph-hint">The audit log is never deleted. The engine keeps its own call records.</p>
    </>
  )
}

function Due({ k }: { k: RecordKind }) {
  return (
    <details>
      <summary>{k.title}: {k.deletes ? 'deleted at the next daily clean-up' : 'would be deleted'} ({k.due.toLocaleString()})</summary>
      <ul>
        {k.oldest.map((r, i) => <li key={i}>{day(r.since)} · {r.organization ?? 'Photon'} · {r.what}</li>)}
      </ul>
      {k.due > k.oldest.length && <p className="ph-hint">The oldest {k.oldest.length} are shown. {plural(k.due - k.oldest.length, 'more', 'more')} not shown.</p>}
    </details>
  )
}
