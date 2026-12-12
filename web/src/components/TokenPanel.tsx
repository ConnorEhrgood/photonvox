import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { IntegrationToken } from '../api/types'
import { ErrorText, Loading } from './ui'
import { useLoad } from '../lib/useLoad'

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : 'never')

/** One product's connection tokens (api/app/tokens.py): the live ones with when each was made and last used, Make a token (shown once,
 *  with Copy; PhotonVox keeps only its hash) and Revoke, which disconnects that product at once. Settings → PhotonEntry and
 *  PhotonConsole connection share it; `kind` is the API's path under /tenants/{id}/integrations, `label` the token's name. */
export function TokenPanel({ kind, label, revokeWords }: { kind: 'entry-tokens' | 'console-tokens'; label: string; revokeWords: string }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}/integrations/${kind}`
  const tokens = useLoad(() => api.get<IntegrationToken[]>(base), [api, base])
  const [made, setMade] = useState<IntegrationToken | null>(null)
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const make = () => run(async () => { setCopied(false); setMade(await api.post<IntegrationToken>(base, { label })); await tokens.reload() })
  const revoke = (t: IntegrationToken) => run(async () => {
    if (!window.confirm(revokeWords)) return
    await api.del(`${base}/${t.id}`); await tokens.reload()
  })
  const live = (tokens.data ?? []).filter((t) => !t.revoked_at)
  return (
    <>
      <ErrorText>{tokens.error ?? error}</ErrorText>
      {tokens.loading && !tokens.data && <Loading what="tokens" />}
      {made?.token && (
        <div className="ph-card pv-token" role="status">
          <p><strong>Copy this token now.</strong> PhotonVox does not keep it and cannot show it again.</p>
          <code className="pv-secret">{made.token}</code>
          <div className="ph-actions">
            <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void navigator.clipboard?.writeText(made.token!).then(() => setCopied(true))}>
              {copied ? 'Copied' : 'Copy'}</button>
            <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => setMade(null)}>Done</button>
          </div>
        </div>
      )}
      {tokens.data && (live.length === 0 ? <p className="ph-hint">Not connected.</p> : (
        <ul className="pv-plain pv-tokens">{live.map((t) => (
          <li key={t.id}><strong>{t.label}</strong> <span className="ph-hint">…{t.hint}, made {when(t.created_at)}, last used {when(t.last_used_at)}</span>{' '}
            <button className="ph-btn ph-btn-danger ph-btn-sm" disabled={busy} onClick={() => void revoke(t)}>Revoke</button></li>
        ))}</ul>
      ))}
      <button className="ph-btn" disabled={busy || !tokens.data} onClick={() => void make()}>{live.length ? 'Make another token' : 'Make a token'}</button>
    </>
  )
}
