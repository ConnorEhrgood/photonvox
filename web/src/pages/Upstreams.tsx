import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import type { CarrierStatus } from '../api/types'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { carrierError, money, toCents } from '../lib/carrier'
import { timeIn } from '../lib/format'
import { useLoad } from '../lib/useLoad'

// Platform's Upstreams tab: the carriers PhotonVox sends calls through. Telnyx here (key, balance, connection, engines); Hickory Telephone's state is on
// the Instances page. Photon staff's alone. The key is never shown, not even a hint: an operator sets it with `manage carrier-set telnyx`.

export function UpstreamsPage() {
  const { api } = useAuth()
  const carriers = useLoad(() => api.get<CarrierStatus[]>('/platform/carriers'), [api])
  const [checked, setChecked] = useState<CarrierStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const telnyx = checked ?? carriers.data?.find((c) => c.provider === 'telnyx') ?? null
  const check = async () => {
    setBusy(true); setError(null)
    try {
      const out = await api.post<CarrierStatus | CarrierStatus[]>('/platform/carriers/telnyx/check')
      setChecked(Array.isArray(out) ? (out.find((c) => c.provider === 'telnyx') ?? null) : out)
    } catch (e) {
      setError(carrierError(e))
      setChecked(null)
      await carriers.reload()           // the API kept what Telnyx said (last_error): show it on the card
    } finally { setBusy(false) }
  }
  return (
    <>
      <PageHeader title="Upstreams" as="h2" />
      <ErrorText>{carriers.error}</ErrorText>
      {carriers.loading && !carriers.data && <Loading what="upstreams" />}
      {telnyx && <TelnyxCard t={telnyx} busy={busy} error={error} check={check} />}
      <p className="ph-hint">Hickory Telephone is the other upstream; its state is on the <Link to="/platform/instances">Instances</Link> page.</p>
    </>
  )
}

function TelnyxCard({ t, busy, error, check }: { t: CarrierStatus; busy: boolean; error: string | null; check: () => Promise<void> }) {
  const available = toCents(t.balance?.available_credit)
  const low = t.connected && available !== null && available < t.low_balance_cents
  const refused = /refused/i.test(t.last_error)
  return (
    <section className="ph-card pv-platform-card" aria-labelledby="upstream-telnyx">
      <div className="pv-line-head">
        <h3 id="upstream-telnyx" className="pv-h">Telnyx</h3>
        <span>
          {!t.connected ? <StatusBadge tone="info">Not connected</StatusBadge>
            : t.last_error ? <StatusBadge tone={refused ? 'error' : 'warning'}>{refused ? 'Key refused' : 'Last check failed'}</StatusBadge>
              : <StatusBadge tone="ok">Connected</StatusBadge>}
          {low && <> <StatusBadge tone="warning">Low balance</StatusBadge></>}
        </span>
      </div>
      {!t.connected ? <p className="ph-hint">Telnyx is not connected. An operator runs: manage carrier-set telnyx (the key goes on standard input).</p> : (
        <>
          {t.last_error && <p className="ph-error">{t.last_error}</p>}
          <dl className="ph-kv">
            <dt>Balance</dt>
            <dd>{t.balance ? `$${t.balance.available_credit} available` : 'Not read yet'}{t.checked_at && <span className="ph-hint"> (checked {timeIn(t.checked_at)})</span>}
              {low && <span className="pv-problem-warning"> Under {money(t.low_balance_cents)}: Telnyx should have refilled it by itself. Look at the payment method and the refill setting in Telnyx’s portal.</span>}</dd>
            <dt>Connection</dt><dd>{t.connection_name} <span className="ph-hint">{t.connection_id}</span></dd>
            <dt>Outbound profile</dt><dd>{t.profile_name} <span className="ph-hint">{t.profile_id}</span></dd>
            <dt>Engine address</dt><dd>{t.engine ? `${t.engine.address}:${t.engine.port}` : 'Not recorded'}</dd>
            <dt>Numbers</dt><dd>{t.numbers.active} active, {t.numbers.ordering} ordering, {t.numbers.e911_registered} registered for 911</dd>
          </dl>
          <h4 className="pv-h">Engines</h4>
          {t.instances.length === 0 && <p className="ph-hint">No engine is registered yet.</p>}
          <ul>
            {t.instances.map((i) => (
              <li key={i.name}><strong>{i.name}</strong>{' '}
                {i.gateway_present ? <StatusBadge tone="ok">Telnyx gateway present</StatusBadge>
                  : <StatusBadge tone="warning">Telnyx gateway missing: an operator runs set-own-gateway</StatusBadge>}</li>
            ))}
          </ul>
          <ErrorText>{error}</ErrorText>
          <div className="ph-actions"><button className="ph-btn ph-btn-secondary" disabled={busy} onClick={() => void check()}>{busy ? 'Checking…' : 'Check now'}</button></div>
        </>
      )}
    </section>
  )
}
