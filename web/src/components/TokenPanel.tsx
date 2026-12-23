import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { IntegrationToken } from '../api/types'
import { ErrorText, Loading } from './ui'
import { useLoad } from '../lib/useLoad'

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : 'never')
const day = (iso: string) => new Date(iso).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })

/** How long a new token works. A year is the default (December audit VOX-A-13). */
const LASTS: [string, number][] = [['90 days', 90], ['1 year', 365], ['2 years', 730]]

/** What the API says to look at (api/app/token_age.py), in words. */
const warning = (t: IntegrationToken): Record<IntegrationToken['warnings'][number], string> => ({
  ended: 'Ended: it no longer works. Make another token and revoke this one.',
  ending: 'Ends soon. Make another token, use it in its place, then revoke this one.',
  no_end: 'No end date: it works until you revoke it. A new token in its place ends by itself.',
  unused: `${t.last_used_at ? 'Not used for 90 days or more' : 'Never used, and made 90 days ago or more'}. Revoke it if nobody needs it.`,
})

/** One product's connection tokens (api/app/tokens.py): the live ones with when each was made and last used, Make a token (shown once,
 *  with Copy; PhotonVox keeps only its hash; it ends by itself, after a year unless chosen otherwise) and Revoke, which disconnects that
 *  product at once. Settings → PhotonEntry and
 *  PhotonConsole connection share it; `kind` is the API's path under /tenants/{id}/integrations, `label` the token's name. */
export function TokenPanel({ kind, label, revokeWords }: { kind: 'entry-tokens' | 'console-tokens'; label: string; revokeWords: string }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}/integrations/${kind}`
  const tokens = useLoad(() => api.get<IntegrationToken[]>(base), [api, base])
  const [made, setMade] = useState<IntegrationToken | null>(null)
  const [copied, setCopied] = useState(false)
  const [days, setDays] = useState(365)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const make = () => run(async () => { setCopied(false); setMade(await api.post<IntegrationToken>(base, { label, days })); await tokens.reload() })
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
          <li key={t.id}><strong>{t.label}</strong> <span className="ph-hint">…{t.hint}, made {when(t.created_at)}, last used {when(t.last_used_at)}{t.expires_at && `, ${t.warnings.includes('ended') ? 'ended' : 'ends'} ${day(t.expires_at)}`}</span>{' '}
            <button className="ph-btn ph-btn-danger ph-btn-sm" disabled={busy} onClick={() => void revoke(t)}>Revoke</button>
            {t.warnings.map((w) => <p key={w} className={w === 'ended' ? 'pv-problem-error' : 'pv-problem-warning'}>{warning(t)[w]}</p>)}</li>
        ))}</ul>
      ))}
      <div className="ph-field"><label htmlFor="pv-token-days">A new token works for</label>
        <select id="pv-token-days" className="ph-input" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {LASTS.map(([words, n]) => <option key={n} value={n}>{words}</option>)}
        </select></div>
      <div className="ph-actions">
        <button className="ph-btn" disabled={busy || !tokens.data} onClick={() => void make()}>{live.length ? 'Make another token' : 'Make a token'}</button>
      </div>
    </>
  )
}
