import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../api/client'
import type { PhoneCard, PhonesSetup, PhoneUser } from '../api/types'
import type { MoveState, YealinkAddress, YealinkCheck, YealinkChecked, YealinkMove } from '../api/yealink'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { ErrorText, Loading, Modal, StatusBadge } from '../components/ui'
import { ago, plural } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { readYealinkList, type YealinkRow } from '../phones/yealinkList'

// Yealink phones on the Phones pages (docs/YEALINK.md): adding them from a list, telling a phone its address, and moving a site's phones from another provider.
// PhotonVox writes these phones' settings itself, so nothing here is Grandstream's.

export const isYealink = (p: Pick<PhoneCard, 'vendor'>) => p.vendor === 'yealink'
export const phoneName = (p: Pick<PhoneCard, 'vendor' | 'model'>) => (isYealink(p) ? `Yealink ${p.model || 'phone'}` : p.model || 'Grandstream phone')
const words = (e: unknown) => (e instanceof Error ? e.message : String(e))

export const REDIRECT_ASK = 'These phones are new, or their owner and the provider they come from agree to the move.'
export const REDIRECT_WHY = 'PhotonVox then enters them at Yealink’s redirect service, so they find their settings by themselves when they are new or were reset. '
  + 'That takes them away from the provider that has them there now.'

/** What the Remove dialog says for a Yealink phone (the API's `removal` says which case it is). */
export function removeYealinkSentence(card: PhoneCard, withUser: boolean): string {
  const clears = ' The phone clears its line the next time it looks for settings (at night, or when it is restarted). If it leaves the building before that, reset it by hand.'
  if (withUser && card.user) {
    return `Remove the phone ${card.mac} and its user ${card.user.name} (extension ${card.user.extension})? Its password stops working at once.${clears} The user, their extension and `
      + 'voicemail box are removed from the phone system, and the extension number can be used again.'
  }
  const stays = ' Its user and extension stay.'
  switch (card.removal?.password) {
    case 'shared': return `Remove the phone ${card.mac}? This extension is shared with ${plural(card.removal.others, 'other phone')}, so its password is not changed (that would interrupt them).${clears}${stays}`
    case 'original': return `Remove the phone ${card.mac}? This extension was there before PhotonVox managed the phone system, so its password is not changed.${clears}${stays}`
    case 'none': return `Remove the phone ${card.mac}? It has no user, so there is no password to change.`
    case 'not_enrolled': case 'safety_user': case 'adopted': return `Remove the phone ${card.mac}? Its password is not changed.${clears}${stays}`
    default: return `Remove the phone ${card.mac}? Its password stops working at once.${clears}${stays} The extension gets a new password.`
  }
}

/** What to tell the integrator when a Yealink phone is added but not yet working. */
export function yealinkHint(card: PhoneCard): string {
  if (!card.steps.online) {
    return card.yealink?.redirect === 'registered' ? 'Plug the phone in. A new or reset phone finds its settings by itself in a minute or two.' : 'The phone has to be told its address: open “How it gets its settings”.'
  }
  if (!card.user) return 'It has its settings. It has no line until a user is chosen.'
  return card.steps.registered ? 'Ready: it can make and take calls.' : 'It has its settings. Waiting for it to sign in to the phone system.'
}

// ---- adding, one or many ----

/** What the API refused a list with, row by row, or null for another failure. */
const refusedRows = (e: unknown) => (e instanceof ApiError && Array.isArray(e.data?.rows) ? (e.data.rows as YealinkChecked[]) : null)

export function AddYealink({ base, siteId, setup, onAdded }: { base: string; siteId: string; setup: PhonesSetup; onAdded: (cards: PhoneCard[]) => void }) {
  const { api } = useAuth()
  const [pasted, setPasted] = useState('')
  const list = useMemo(() => readYealinkList(pasted), [pasted])
  const [people, setPeople] = useState<Record<string, string>>({})             // by MAC: the extension chosen here, over the list's own
  const [checked, setChecked] = useState<YealinkChecked[]>([])
  const [here, setHere] = useState('')                                        // what the 911 tick was made for: gone when the site, the address or the phones change
  const [agreed, setAgreed] = useState('')
  const [follow, setFollow] = useState('')
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const rows = useMemo(() => list.rows.map((r) => ({ ...r, extension: people[r.mac] ?? r.extension })), [list, people])
  // Somebody whose 911 calls show their own number is registered somewhere of their own, and is added alone: then that is the address to confirm.
  const address = (rows.length === 1 && checked[0]?.address) || setup.address
  const key = JSON.stringify([siteId, address, rows])
  const body = useCallback((r: YealinkRow[]) => r.map(({ mac, serial, model, extension }) => ({ mac, serial, model, extension })), [])

  // Checked by the API as it is typed: the same rules that decide when it is added.
  useEffect(() => {
    setChecked([])
    if (!rows.length) return
    let alive = true
    const timer = window.setTimeout(() => {
      api.post<YealinkCheck>(`${base}/yealink/phones`, { site_id: siteId, phones: body(rows), check: true })
        .then((r) => { if (alive) { setChecked(r.rows); setError(null) } }, (e) => { if (alive) setError(words(e)) })
    }, 400)
    return () => { alive = false; window.clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `body` never changes
  }, [api, base, siteId, rows])

  const problems = checked.filter((c) => !c.ok).length
  const before = checked.filter((c) => c.was_here).length                      // removed here lately: they still look at their old address
  const add = async () => {
    setAdding(true); setError(null)
    try {
      const r = await api.post<{ phones: PhoneCard[] }>(`${base}/yealink/phones`,
        { site_id: siteId, phones: body(rows), location_confirmed: here === key, redirect_confirmed: agreed === key, follow_confirmed: before > 0 && follow === key })
      onAdded(r.phones); setPasted(''); setPeople({}); setHere(''); setAgreed(''); setFollow('')
    } catch (e) {
      const found = refusedRows(e)
      if (found) setChecked(found)
      setError(words(e))
    } finally { setAdding(false) }
  }
  return (
    <div className="pv-type pv-yl-add">
      <label className="ph-field">Phones, one per line
        <textarea className="ph-input" rows={4} value={pasted} placeholder={'00:15:65:AB:CD:EF  1106312113402006  T46S  101'} onChange={(e) => setPasted(e.target.value)} />
      </label>
      <p className="ph-hint">The MAC address, then the serial number, the model and the person’s extension if you have them. Paste a spreadsheet’s rows or the list that came with an order: phones can be added before they arrive, and get their user later.</p>
      {pasted.trim() && rows.length === 0 && <p className="ph-error">No MAC address found. A MAC address is 12 characters (0–9, A–F).</p>}
      {rows.length > 0 && list.skipped > 0 && <p className="ph-hint">{plural(list.skipped, 'line')} without a MAC address {list.skipped === 1 ? 'was' : 'were'} left out.</p>}
      {rows.length > 0 && (
        <>
          <div className="ph-table-wrap">
            <table className="ph-table pv-table" data-testid="yealink-rows">
              <thead><tr><th>Phone</th><th>For</th><th>Check</th></tr></thead>
              <tbody>{rows.map((r, i) => <CheckedRow key={`${r.mac}-${i}`} row={r} found={checked[i]} users={setup.users} onPick={(ext) => setPeople((p) => ({ ...p, [r.mac]: ext }))} />)}</tbody>
            </table>
          </div>
          <label className="ph-check pv-confirm">
            <input type="checkbox" checked={here === key} onChange={(e) => setHere(e.target.checked ? key : '')} /> I confirm {rows.length === 1 ? 'this phone' : `these ${rows.length} phones`} will be at {address || 'this site’s 911 address'}
          </label>
          {address !== setup.address && <p className="ph-hint pv-warning">A 911 call from this person shows their own number, which is registered there and not at this site’s address.</p>}
          <label className="ph-check pv-confirm">
            <input type="checkbox" checked={agreed === key} onChange={(e) => setAgreed(e.target.checked ? key : '')} /> {REDIRECT_ASK}
          </label>
          <p className="ph-hint">{REDIRECT_WHY} Leave it open if you are not sure: you can do it later.</p>
          {before > 0 && (
            <>
              <label className="ph-check pv-confirm">
                <input type="checkbox" checked={follow === key} onChange={(e) => setFollow(e.target.checked ? key : '')} /> {before === 1 ? 'One phone was here before: let it' : `${before} phones were here before: let them`} come over by {before === 1 ? 'itself' : 'themselves'}.
              </label>
              <p className="ph-hint">It then finds its new settings at its old address, at night or when it is restarted. Leave this open if the phone was lost, or if somebody else may know its old address.</p>
            </>
          )}
          <ErrorText>{error}</ErrorText>
          <button className="ph-btn ph-btn-block" disabled={adding || here !== key || checked.length !== rows.length || problems > 0} onClick={() => void add()}>
            {adding ? 'Adding…' : `Add ${plural(rows.length, 'phone')}`}
          </button>
          {problems > 0 && <p className="ph-hint">{plural(problems, 'phone')} can’t be added as written. Put {problems === 1 ? 'it' : 'them'} right above, or take {problems === 1 ? 'its line' : 'their lines'} out.</p>}
        </>
      )}
    </div>
  )
}

function CheckedRow({ row, found, users, onPick }: { row: YealinkRow; found?: YealinkChecked; users: PhoneUser[]; onPick: (extension: string) => void }) {
  const known = users.some((u) => u.extension === row.extension)
  return (
    <tr>
      <td data-label="Phone"><strong>{row.model ? `Yealink ${row.model}` : 'Yealink phone'}</strong><br /><small className="ph-hint">{row.mac}{row.serial ? ` · SN ${row.serial}` : ' · no serial number'}</small></td>
      <td data-label="For">
        <select className="ph-input" aria-label={`Who ${row.mac} is for`} value={row.extension} onChange={(e) => onPick(e.target.value)}>
          <option value="">Nobody yet</option>
          {row.extension && !known && <option value={row.extension}>{row.extension} (not at this site)</option>}
          {users.map((u) => <option key={u.key} value={u.extension} disabled={!!u.restricted}>{u.name} ({u.extension}){u.has_phone ? ' · has a phone' : ''}</option>)}
        </select>
      </td>
      <td data-label="Check">
        {!found ? <span className="ph-hint">Checking…</span> : found.ok ? <StatusBadge tone="ok">Can be added</StatusBadge> : <span className="ph-error">{found.detail}</span>}
        {found?.warnings.map((w) => <small key={w} className="ph-hint pv-warning pv-block">{w}</small>)}
      </td>
    </tr>
  )
}

// ---- how one phone gets its settings ----

/** A value to be typed into the phone or sent to the other provider: shown whole, with a button that copies it. */
function Copy({ name, value }: { name: string; value: string }) {
  const [done, setDone] = useState(false)
  const copy = () => { void navigator.clipboard?.writeText(value).then(() => { setDone(true); window.setTimeout(() => setDone(false), 2000) }, () => {}) }
  return (
    <div className="pv-yl-copy">
      <dt>{name}</dt>
      <dd><code>{value}</code> <button type="button" className="ph-btn ph-btn-ghost ph-btn-sm" aria-label={`Copy ${name.toLowerCase()}`} onClick={copy}>{done ? 'Copied' : 'Copy'}</button></dd>
    </div>
  )
}

/** One Yealink phone: when it was here, Yealink's redirect service, its address to type in by hand, and its user when it has none yet. */
export function YealinkDialog({ phone, onClose, onChanged }: { phone: PhoneCard; onClose: () => void; onChanged: (card: PhoneCard) => void }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}`
  const [card, setCard] = useState(phone)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [address, setAddress] = useState<YealinkAddress | null>(null)
  const [agreed, setAgreed] = useState(false)
  const [serial, setSerial] = useState(phone.serial)
  const y = card.yealink
  const run = async (fn: () => Promise<void>) => { setBusy(true); setError(null); try { await fn() } catch (e) { setError(words(e)) } finally { setBusy(false) } }
  const changed = (c: PhoneCard) => { setCard(c); onChanged(c) }
  const register = () => run(async () => {
    changed(await api.post<PhoneCard>(`${base}/yealink/phones/${card.id}/redirect`, { confirmed: agreed, serial }))
    changed(await api.get<PhoneCard>(`${base}/phones/${card.id}`))                    // it was asked straight after the answer: what Yealink said is on the phone now
  })
  return (
    <Modal title={`${phoneName(card)} ${card.mac}`} onClose={onClose} wide>
      <div className="pv-yl">
        <ErrorText>{error}</ErrorText>
        <p>{y?.last_at ? <>It last fetched its settings {ago(y.last_at)}{y.firmware ? ` (firmware ${y.firmware})` : ''}. It looks for new ones every night, and whenever it starts.</> : 'It has not fetched its settings yet.'}</p>
        {y?.note && <p className="ph-banner ph-banner-warning">{y.note}</p>}
        {!card.user && card.state === 'ready' && <ChooseUser base={base} card={card} busy={busy} onSave={(user) => run(async () => changed(await api.put<PhoneCard>(`${base}/yealink/phones/${card.id}/user`, { user, location_confirmed: true })))} />}
        <h3>By itself</h3>
        <p>{y?.redirect_words || 'Not entered at Yealink’s redirect service.'}</p>
        {(y?.redirect === 'not_confirmed' || y?.redirect === 'no_serial' || y?.redirect === 'refused') && (
          <div className="pv-yl-form">
            <label className="ph-field">Serial number (S/N on the label)<input className="ph-input" value={serial} onChange={(e) => setSerial(e.target.value)} /></label>
            <label className="ph-check"><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /> This phone is new, or its owner and the provider it comes from agree to the move.</label>
            <button className="ph-btn ph-btn-sm" disabled={busy || !agreed || !serial.trim()} onClick={() => void register()}>Enter it at the redirect service</button>
          </div>
        )}
        <h3>By hand</h3>
        <p>On the phone’s own web page, under Settings, Auto Provision, type these three in and press Auto Provision Now.</p>
        {address
          ? (
            <>
              <dl className="pv-yl-list">
                <Copy name="Server URL" value={address.url} /><Copy name="User name" value={address.username} /><Copy name="Password" value={address.password} />
                <Copy name="The phone’s admin password, once it has its settings" value={address.admin_password} />
              </dl>
              <p className="ph-hint">Whoever has these can read this phone’s settings. Send them to nobody who does not need them.</p>
            </>)
          : <button className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy || card.state !== 'ready'} onClick={() => void run(async () => setAddress(await api.post<YealinkAddress>(`${base}/yealink/phones/${card.id}/address`)))}>Show the address</button>}
        <h3>By the provider it comes from</h3>
        <p>For phones that are on their desks already: open the site’s address for the other provider under Add phones, Yealink. No visit is needed.</p>
      </div>
    </Modal>
  )
}

/** Who a phone is for that was added for nobody yet (an order's list, say). The 911 address is confirmed for that person, as when a phone is added. */
function ChooseUser({ base, card, busy, onSave }: { base: string; card: PhoneCard; busy: boolean; onSave: (user: string) => void }) {
  const { api } = useAuth()
  const setup = useLoad(() => api.get<PhonesSetup>(`${base}/phones/setup?site_id=${card.site_id}&vendor=yealink`), [api, base, card.site_id])
  const [user, setUser] = useState('')
  const [here, setHere] = useState('')
  const who = (setup.data?.users ?? []).find((u) => u.key === user)
  const address = who?.own_number ? who.address : setup.data?.address
  if (!setup.data) return setup.error ? <ErrorText>{setup.error}</ErrorText> : <Loading what="the people" />
  return (
    <>
      <h3>Who is it for?</h3>
      <div className="pv-yl-form">
        <select className="ph-input" aria-label="User" value={user} onChange={(e) => { setUser(e.target.value); setHere('') }}>
          <option value="">Choose a user…</option>
          {setup.data.users.map((u) => <option key={u.key} value={u.key} disabled={!!u.restricted}>{u.name} ({u.extension}){u.has_phone ? ' · has a phone' : ''}</option>)}
        </select>
        {who && <label className="ph-check"><input type="checkbox" checked={here === user} onChange={(e) => setHere(e.target.checked ? user : '')} /> I confirm this phone will be at {address || 'this site’s 911 address'}</label>}
        <button className="ph-btn ph-btn-sm" disabled={busy || !who || here !== user} onClick={() => onSave(user)}>Give it to {who ? who.name : 'them'}</button>
      </div>
    </>
  )
}

// ---- a site's phones, moved by the provider they come from ----

const MOVE: Record<MoveState, { tone: 'ok' | 'info' | 'warning'; word: string }> = {
  waiting: { tone: 'info', word: 'Not here yet' }, told: { tone: 'info', word: 'On its way' }, here: { tone: 'warning', word: 'Has its settings' }, working: { tone: 'ok', word: 'Working' },
}

/** One address for all of a site's Yealink phones, for the provider they come from: that provider puts it into the phones, and each phone is told its own. */
export function MoveSite({ base, siteId, siteName, refresh }: { base: string; siteId: string; siteName: string; refresh: number }) {
  const { api } = useAuth()
  const path = `${base}/yealink/move`
  const [move, setMove] = useState<YealinkMove | null>(null)
  const [shown, setShown] = useState<YealinkMove | null>(null)              // the answer that opened it: the only one with the address in it
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [networks, setNetworks] = useState('')
  const load = useCallback(() => api.get<YealinkMove>(`${path}?site_id=${siteId}`).then(setMove, (e) => setError(words(e))), [api, path, siteId])
  useEffect(() => { setShown(null); setMove(null); setError(null); void load() }, [load])
  useEffect(() => { if (refresh) void load() }, [load, refresh])
  useEffect(() => {
    if (!move?.open) return
    const timer = window.setInterval(() => void load(), 10_000)
    return () => window.clearInterval(timer)
  }, [move?.open, load])
  const run = async (fn: () => Promise<void>) => { setBusy(true); setError(null); try { await fn() } catch (e) { setError(words(e)) } finally { setBusy(false) } }
  const open = () => {
    if (move?.open && !window.confirm('Open a new address? The one you gave out before stops working.')) return
    void run(async () => { const r = await api.post<YealinkMove>(path, { site_id: siteId, days: 7, networks: networks.trim() }); setShown(r); setMove(r) })
  }
  const close = () => void run(async () => { await api.del(`${path}?site_id=${siteId}`); setShown(null); await load() })
  if (!move) return error ? <ErrorText>{error}</ErrorText> : <Loading what="the move" />
  const moved = move.phones.filter((p) => p.state === 'here' || p.state === 'working').length
  return (
    <section className="ph-card pv-yl" aria-labelledby="yl-move">
      <h2 id="yl-move" className="pv-h">Phones that are on their desks already</h2>
      <p>The provider these phones come from can send them here, without a visit. Add the phones above first. Then open an address for {siteName} and send it to that provider: they put it into the phones’ settings, one phone first, and every phone finds its own.</p>
      <ErrorText>{error}</ErrorText>
      {move.phones.length === 0 ? <p className="ph-hint">No Yealink phone was added at {siteName} yet.</p> : (
        <>
          <p>{moved} of {plural(move.phones.length, 'phone')} moved.{move.open && move.until ? ` The address is open until ${new Date(move.until).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}.` : ' No address is open.'}</p>
          {move.open && <p className="ph-hint">{move.networks.length ? <>It answers phones at {move.networks.join(' and ')} only. If that is not this site’s internet address, close it, and remove and add again each phone that is “On its way” or “Has its settings”.</> : 'It will answer only the internet address the first phone comes from.'}</p>}
          {move.phones.some((p) => !p.extension && p.state === 'waiting') && <p className="ph-hint">A phone without a user stays with the other provider until it has one: it would lose its line, and 911 with it.</p>}
          {shown?.url && (
            <>
              <dl className="pv-yl-list">
                <Copy name="static.auto_provision.server.url" value={shown.url} /><Copy name="static.auto_provision.server.username" value={shown.username!} /><Copy name="static.auto_provision.server.password" value={shown.password!} />
              </dl>
              <p className="ph-hint">Shown only now. The other provider sets these three in each phone’s configuration and restarts the phones. It gives out no password of a line, and only phones added here are answered.</p>
            </>
          )}
          <label className="ph-field">The site’s internet address, if you know it
            <input className="ph-input" value={networks} placeholder="203.0.113.7" autoComplete="off" onChange={(e) => setNetworks(e.target.value)} />
          </label>
          <p className="ph-hint">What a “what is my IP” page says there, or what the other provider sees. Two lines: both, with a comma. Nobody anywhere else can then take a phone’s settings with this address.</p>
          <div className="ph-actions">
            <button className="ph-btn ph-btn-secondary" disabled={busy} onClick={open}>{move.open ? 'Open a new address' : 'Open an address for 7 days'}</button>
            {move.open && <button className="ph-btn ph-btn-ghost" disabled={busy} onClick={close}>Close it</button>}
          </div>
          <ul className="pv-plain pv-yl-phones">
            {move.phones.map((p) => (
              <li key={p.id}><StatusBadge tone={MOVE[p.state].tone}>{MOVE[p.state].word}</StatusBadge> {p.name ? `${p.name} (${p.extension})` : 'No user yet'} <small className="ph-hint">{phoneName({ vendor: 'yealink', model: p.model })} · {p.mac}</small></li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
