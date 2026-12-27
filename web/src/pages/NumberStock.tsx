import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import type { CarrierStatus, E911Location, HeldNumber, NumberSearch, NumberSearchResult, OrderResult, PlatformOrganization } from '../api/types'
import { NUMBER_TRANSFERS } from '../api/transfers'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { E911_BADGE, NOT_CONNECTED, ORDER_NOT_DONE, carrierError, money, newPrice, onAccount, spaced } from '../lib/carrier'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { toE164 } from './Numbers'

/** How often the list is read again while Telnyx is still working on an order or a 911 registration. */
const POLL_MS = 5000
const STATES = ('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY').split(' ')

const isTelnyx = (n: HeldNumber) => n.carrier === 'telnyx'
const orderState = (n: HeldNumber) => n.state ?? 'active'
const e911Of = (n: HeldNumber) => n.e911 ?? { status: 'none' as const, detail: '', location_id: null, address_line: null, at: null }
const working = (n: HeldNumber) => orderState(n) === 'ordering' || (isTelnyx(n) && e911Of(n).status === 'provisioning')

/** What a member of staff who is not a platform administrator reads, and the state of the buttons that are not theirs. */
const ADMIN_ONLY = 'Only a platform administrator can order a number, give one back to Telnyx, or remove a 911 registration. Ask one to do it.'
const adminOnly = (admin: boolean) => (admin ? {} : { disabled: true, 'aria-describedby': 'pv-admin-only' })

interface Ask { title: string; text: string; button: string; run: () => Promise<unknown> }

/** Photon's numbers and which organization each is assigned to (security review C2): a phone system may use only its organization's numbers,
 *  and only Photon staff assign them. A number goes back to the carrier only once it is assigned to nobody. Telnyx numbers are ordered here,
 *  and each needs a 911 address registered with Telnyx before a site can use it as its emergency number. Ordering, giving back to Telnyx and
 *  removing a 911 registration are a platform administrator's (December audit VOX-A-12); the API refuses them for other staff. */
export function NumberStockPage() {
  const { api, me } = useAuth()
  const admin = me?.is_platform_admin === true
  const numbers = useLoad(() => api.get<HeldNumber[]>('/platform/numbers'), [api])
  const orgs = useLoad(() => api.get<PlatformOrganization[]>('/platform/organizations'), [api])
  const carriers = useLoad(() => api.get<CarrierStatus[]>('/platform/carriers'), [api])
  const [number, setNumber] = useState('')
  const [org, setOrg] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [ordering, setOrdering] = useState<NumberSearchResult | null>(null)
  const [registering, setRegistering] = useState<string | null>(null)
  const [asking, setAsking] = useState<Ask | null>(null)
  usePolling(numbers.reload, POLL_MS, !!numbers.data?.some(working))
  const act = async (fn: () => Promise<unknown>) => {
    setError(null)
    try { await fn(); await numbers.reload() } catch (e) { setError(carrierError(e)) }
  }
  const assign = (n: string, tenant: string | null) => act(() => api.put(`/platform/numbers/${encodeURIComponent(n)}`, { tenant_id: tenant }))
  const path = (n: string, more = '') => `/platform/numbers/${encodeURIComponent(n)}${more}`
  const ask = (a: Ask) => setAsking(a)
  const telnyx = carriers.data?.find((c) => c.provider === 'telnyx')
  return (
    <>
      <PageHeader title="Number stock" as="h2" />
      <div className="pv-row">
        <div className="ph-field"><label htmlFor="pv-stock-number">Number</label>
          <input id="pv-stock-number" className="ph-input" inputMode="tel" value={number} onChange={(e) => setNumber(e.target.value)} /></div>
        <div className="ph-field"><label htmlFor="pv-stock-org">Assign to</label>
          <select id="pv-stock-org" className="ph-input" value={org} onChange={(e) => setOrg(e.target.value)}>
            <option value="">Photon’s stock</option>
            {(orgs.data ?? []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select></div>
      </div>
      <div className="ph-actions"><button className="ph-btn" disabled={!number.trim()} onClick={() => void assign(toE164(number), org || null).then(() => setNumber(''))}>Save</button></div>
      <FindNumber connected={telnyx?.connected} loaded={!carriers.loading} admin={admin} onOrder={setOrdering} />
      {!admin && <p id="pv-admin-only" className="ph-hint">{ADMIN_ONLY}</p>}
      <ErrorText>{error ?? numbers.error}</ErrorText>
      {notice && <p className="ph-hint" role="status">{notice}</p>}
      {numbers.loading && !numbers.data && <Loading what="numbers" />}
      {numbers.data?.length === 0 && <p className="ph-hint">No numbers yet.</p>}
      {!!numbers.data?.length && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>Number</th><th>Organization</th><th>Carrier</th><th>911</th><th><span className="ph-sr-only">Change</span></th></tr></thead>
            <tbody>
              {numbers.data.map((n) => (
                <tr key={n.number}>
                  <td data-label="Number" className="pv-who"><strong>{n.number}</strong></td>
                  <td data-label="Organization">{n.organization ?? 'Photon’s stock'}</td>
                  <td data-label="Carrier">{isTelnyx(n) ? 'Telnyx' : n.carrier.toUpperCase()}</td>
                  <td data-label="911">{isTelnyx(n) ? <E911Cell n={n} /> : <span className="ph-hint">Handled by Hickory</span>}</td>
                  <td data-label="">
                    <div className="ph-actions">
                      {isTelnyx(n) && <TelnyxActions n={n} admin={admin} register={() => setRegistering(n.number)}
                        check={() => void act(() => api.post(path(n.number, '/refresh')))}
                        remove={() => ask({ title: `Remove 911 registration for ${n.number}?`, button: 'Remove registration',
                          text: 'The number stays with Photon, but it can no longer be a site’s emergency number until it is registered again.',
                          run: () => api.del(path(n.number, `/e911?confirm=${encodeURIComponent(n.number)}`)) })} />}
                      {orderState(n) === 'porting' ? me?.features?.includes(NUMBER_TRANSFERS) && <Link className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`See the transfers: ${n.number}`} to="/platform/transfers">See the transfers</Link> : n.tenant_id
                        ? <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Back to stock: ${n.number}`} onClick={() => void assign(n.number, null)}>Back to stock</button>
                        : orderState(n) !== 'ordering' && (isTelnyx(n)
                          ? <button className="ph-btn ph-btn-danger ph-btn-sm" aria-label={`Give ${n.number} back to the carrier`} {...adminOnly(admin)}
                            onClick={() => ask({ title: `Give ${n.number} back?`, button: 'Give back',
                              text: orderState(n) === 'failed' ? 'This takes the failed order off the list.'
                                : 'This gives the number back to Telnyx. It can not be undone and the one-time cost is not refunded.',
                              run: () => api.del(path(n.number, `?confirm=${encodeURIComponent(n.number)}`)) })}>Give back</button>
                          : <button className="ph-btn ph-btn-danger ph-btn-sm" aria-label={`Give ${n.number} back to the carrier`} onClick={() => void act(() => api.del(path(n.number)))}>Give back</button>)}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ordering && <OrderModal found={ordering} orgs={orgs.data ?? []} onClose={() => setOrdering(null)}
        onDone={(r) => { setOrdering(null); setNotice(r.state === 'ordering' ? 'Telnyx is still processing the order.' : r.state === 'active' ? null : ORDER_NOT_DONE); void numbers.reload() }} />}
      {registering && <RegisterModal number={registering} onClose={() => setRegistering(null)} onDone={() => { setRegistering(null); void numbers.reload() }} />}
      {asking && <ConfirmModal ask={asking} onClose={() => setAsking(null)} onDone={() => { setAsking(null); void numbers.reload() }} />}
    </>
  )
}

function E911Cell({ n }: { n: HeldNumber }) {
  if (orderState(n) === 'porting') return <><StatusBadge tone="info">On its way</StatusBadge> <small className="ph-hint">Still with the old provider. 911 can be registered once it has moved.</small></>
  if (orderState(n) === 'ordering') return <><StatusBadge tone="warning">Ordering</StatusBadge> <small className="ph-hint">Telnyx is processing the order.</small></>
  if (orderState(n) === 'failed') return <><StatusBadge tone="error">Order failed</StatusBadge> <small className="ph-hint">{n.state_detail}</small></>
  const e = e911Of(n)
  const b = E911_BADGE[e.status]
  return <><StatusBadge tone={b.tone}>{b.label}</StatusBadge> <small className="ph-hint">{b.detail(e.address_line, e.detail)}</small></>
}

function TelnyxActions({ n, admin, register, check, remove }: { n: HeldNumber; admin: boolean; register: () => void; check: () => void; remove: () => void }) {
  const s = e911Of(n).status
  const live = orderState(n) === 'active'
  return (
    <>
      {live && n.tenant_id && ['none', 'failed', 'stale'].includes(s) && <button className="ph-btn ph-btn-sm" aria-label={`Register 911 address: ${n.number}`} onClick={register}>Register 911 address</button>}
      {live && ['registered', 'failed', 'stale'].includes(s) && <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Remove 911 registration: ${n.number}`} {...adminOnly(admin)} onClick={remove}>Remove 911 registration</button>}
      {(s === 'provisioning' || (live && s === 'failed') || orderState(n) === 'ordering') && <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Check again: ${n.number}`} onClick={check}>Check again</button>}
    </>
  )
}

/** Search Telnyx's available numbers by place; Order opens the confirm dialog (an order spends Photon's money). */
function FindNumber({ connected, loaded, admin, onOrder }: { connected: boolean | undefined; loaded: boolean; admin: boolean; onOrder: (r: NumberSearchResult) => void }) {
  const { api } = useAuth()
  const [state, setState] = useState('PA')
  const [area, setArea] = useState('')
  const [city, setCity] = useState('')
  const [type, setType] = useState<'local' | 'toll_free'>('local')
  const [found, setFound] = useState<NumberSearch | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const areaOk = area === '' || /^[2-9][0-9]{2}$/.test(area)
  const ready = connected === true && !busy && areaOk && !!(state || area || city.trim())
  const search = async () => {
    setBusy(true); setError(null)
    const q = new URLSearchParams()
    if (state) q.set('state', state)
    if (area) q.set('area_code', area)
    if (city.trim()) q.set('city', city.trim())
    q.set('type', type)
    try { setFound(await api.get<NumberSearch>(`/platform/carriers/telnyx/numbers/search?${q}`)) } catch (e) { setError(carrierError(e)); setFound(null) } finally { setBusy(false) }
  }
  return (
    <section aria-labelledby="pv-find-number" className="pv-find-number">
      <h3 id="pv-find-number">Find and order a number</h3>
      {loaded && !connected && <p className="ph-hint">{NOT_CONNECTED}</p>}
      <div className="pv-row">
        <div className="ph-field"><label htmlFor="pv-find-state">State</label>
          <select id="pv-find-state" className="ph-input" value={state} disabled={!connected} onChange={(e) => setState(e.target.value)}>
            <option value="">Any</option>{STATES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select></div>
        <div className="ph-field"><label htmlFor="pv-find-area">Area code</label>
          <input id="pv-find-area" className="ph-input" inputMode="numeric" maxLength={3} value={area} disabled={!connected} onChange={(e) => setArea(e.target.value.replace(/\D/g, ''))} /></div>
        <div className="ph-field"><label htmlFor="pv-find-city">City</label>
          <input id="pv-find-city" className="ph-input" maxLength={60} value={city} disabled={!connected} onChange={(e) => setCity(e.target.value)} /></div>
        <div className="ph-field"><label htmlFor="pv-find-type">Type</label>
          <select id="pv-find-type" className="ph-input" value={type} disabled={!connected} onChange={(e) => setType(e.target.value as 'local' | 'toll_free')}>
            <option value="local">Local</option><option value="toll_free">Toll-free</option>
          </select></div>
      </div>
      {!areaOk && area.length === 3 && <p className="ph-error">An area code is three digits and does not start with 0 or 1.</p>}
      <div className="ph-actions"><button className="ph-btn" disabled={!ready} onClick={() => void search()}>Search</button></div>
      <ErrorText>{error}</ErrorText>
      {found?.results.length === 0 && <p className="ph-hint">No numbers match. Try another area code or city.</p>}
      {!!found?.results.length && (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table">
            <thead><tr><th>Number</th><th>Place</th><th>One-time</th><th>Monthly</th><th><span className="ph-sr-only">Order</span></th></tr></thead>
            <tbody>
              {found.results.map((r) => (
                <tr key={r.number}>
                  <td data-label="Number" className="pv-who"><strong>{r.number}</strong></td>
                  <td data-label="Place">{[r.city, r.state].filter(Boolean).join(', ')}</td>
                  <td data-label="One-time">{money(r.upfront_cents)}</td>
                  <td data-label="Monthly">{money(r.monthly_cents)}</td>
                  <td data-label=""><button className="ph-btn ph-btn-sm" aria-label={`Order ${r.number}`} {...adminOnly(admin)} onClick={() => onOrder(r)}>Order</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** The confirm step: the price quoted here is a promise, so the order carries it and Photon's API refuses if Telnyx's price moved. */
function OrderModal({ found, orgs, onClose, onDone }: { found: NumberSearchResult; orgs: PlatformOrganization[]; onClose: () => void; onDone: (r: OrderResult) => void }) {
  const { api } = useAuth()
  const [price, setPrice] = useState({ monthly: found.monthly_cents, upfront: found.upfront_cents })
  const [changed, setChanged] = useState(false)
  const [mine, setMine] = useState(false)           // Telnyx says the account already has it: the next click uses it (nothing is bought)
  const [tenant, setTenant] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const order = async () => {
    setBusy(true); setError(null)
    try {
      onDone(await api.post<OrderResult>('/platform/numbers/order', { number: found.number, tenant_id: tenant || null, expect_monthly_cents: price.monthly, expect_upfront_cents: price.upfront, ...(mine ? { adopt: true } : {}) }))
    } catch (e) {
      const p = newPrice(e)
      if (p) { setPrice(p); setChanged(true); setError(null) } else if (onAccount(e)) { setMine(true); setError(null) } else setError(carrierError(e))
      setBusy(false)
    }
  }
  return (
    <Modal title={`Order ${spaced(found.number)}?`} onClose={onClose}>
      {changed && <p className="ph-error" role="alert">Telnyx changed the price while you were looking. Check it, then order again.</p>}
      {mine && <p className="ph-error" role="alert">Telnyx already has this number on Photon’s account. Use it, and nothing is bought, or cancel.</p>}
      <p>This buys the number from Telnyx now. It costs {money(price.upfront)} once and {money(price.monthly)} a month, charged to Photon’s Telnyx account. Giving it back later does not refund the one-time cost.</p>
      <div className="ph-field"><label htmlFor="pv-order-org">Assign to</label>
        <select id="pv-order-org" className="ph-input" value={tenant} onChange={(e) => setTenant(e.target.value)}>
          <option value="">Photon’s stock</option>
          {orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select></div>
      <ErrorText>{error}</ErrorText>
      <div className="ph-actions">
        <button className="ph-btn" disabled={busy} onClick={() => void order()}>{mine ? 'Use this number' : 'Order number'}</button>
        <button className="ph-btn ph-btn-secondary" onClick={onClose}>Cancel</button>
      </div>
    </Modal>
  )
}

/** Which of the organization's validated 911 addresses this number is registered at with Telnyx. */
function RegisterModal({ number, onClose, onDone }: { number: string; onClose: () => void; onDone: () => void }) {
  const { api } = useAuth()
  const places = useLoad(() => api.get<E911Location[]>(`/platform/numbers/${encodeURIComponent(number)}/e911/locations`), [api, number])
  const [pick, setPick] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chosen = places.data?.find((l) => l.id === pick)
  const register = async () => {
    setBusy(true); setError(null)
    try { await api.post(`/platform/numbers/${encodeURIComponent(number)}/e911`, { location_id: pick }); onDone() } catch (e) { setError(carrierError(e)); setBusy(false) }
  }
  return (
    <Modal title={`Register 911 address for ${number}`} onClose={onClose}>
      <ErrorText>{places.error}</ErrorText>
      {places.loading && !places.data && <Loading what="911 addresses" />}
      {places.data?.length === 0 && <p className="ph-error">This organization has no validated 911 address yet. Add the site’s 911 address in PhotonVox first.</p>}
      {!!places.data?.length && (
        <div className="ph-field"><label htmlFor="pv-e911-loc">911 address</label>
          <select id="pv-e911-loc" className="ph-input" value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">Choose…</option>
            {places.data.map((l) => <option key={l.id} value={l.id}>{l.site_name}</option>)}
          </select></div>
      )}
      {chosen && <p className="ph-hint">{chosen.address_line}</p>}
      <ErrorText>{error}</ErrorText>
      <div className="ph-actions">
        <button className="ph-btn" disabled={!pick || busy} onClick={() => void register()}>Register</button>
        <button className="ph-btn ph-btn-secondary" onClick={onClose}>Cancel</button>
      </div>
    </Modal>
  )
}

function ConfirmModal({ ask, onClose, onDone }: { ask: Ask; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const go = async () => {
    setBusy(true); setError(null)
    try { await ask.run(); onDone() } catch (e) { setError(carrierError(e)); setBusy(false) }
  }
  return (
    <Modal title={ask.title} onClose={onClose}>
      <p>{ask.text}</p>
      <ErrorText>{error}</ErrorText>
      <div className="ph-actions">
        <button className="ph-btn ph-btn-danger" disabled={busy} onClick={() => void go()}>{ask.button}</button>
        <button className="ph-btn ph-btn-secondary" onClick={onClose}>Cancel</button>
      </div>
    </Modal>
  )
}
