import { memo, useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import type { ButtonPhone, ButtonPhoneDetail, PutOnAnswer } from '../api/buttons'
import { ago } from '../lib/format'
import { saysOf } from '../lib/buttons'
import { useLoad } from '../lib/useLoad'
import { PhonePicture, type KeyView } from './PhonePicture'
import { ErrorText, Loading, Modal, StatusBadge } from './ui'

export const RESTART_WORDS = 'A phone may restart while it takes its buttons. For about a minute nobody can call from it, 911 included. PhotonVox waits until the phone isn’t on a call.'
export const UNKNOWN_WORDS = 'PhotonVox doesn’t know what is on its buttons now. They are replaced.'
export const FETCH_WORDS = 'A Yealink phone fetches them when it next looks for its settings: at night, or whenever it starts.'
export const KEPT_WORDS = 'A button that somebody set on the Yealink itself stays as it is until it is cleared there. The others are replaced.'
const fetches = (p: ButtonPhone) => p.vendor === 'yealink'
export const FEW_WORDS = 'Do a few phones at a time, so that one that works is always near.'
export const BY_HAND_WORDS = 'A button that somebody changed on the phone itself is replaced too. PhotonVox can’t see whether there is one.'
const MANY = 12
/** Buttons that somebody should look at. One that a bigger phone has and this one doesn't isn't: a layout for everybody is made for the biggest. */
const wrong = (p: ButtonPhone) => p.problems.filter((x) => x.code !== 'no_room').length
const who = (p: ButtonPhone) => (p.user ? p.user.name : 'No user yet')

/** How one phone stands, as a word in a color and a sentence. */
export function PhoneButtonState({ phone: p }: { phone: ButtonPhone }) {
  if (p.refused && !p.state) return <StatusBadge tone="info">Can’t be changed here</StatusBadge>
  const badge = p.state === 'done' ? (p.differs ? <StatusBadge tone="warning">Changes not on it yet</StatusBadge> : <StatusBadge tone="ok">On the phone</StatusBadge>)
    : p.state === 'waiting' ? <StatusBadge tone={p.why === 'offline' ? 'warning' : 'info'}>{p.why === 'offline' ? 'Phone is offline' : 'Waiting'}</StatusBadge>
    : p.state === 'sent' ? <StatusBadge tone={p.why ? 'warning' : 'info'}>{p.why ? 'Not confirmed' : 'On its way'}</StatusBadge>
    : p.state === 'failed' ? <StatusBadge tone="error">Didn’t work</StatusBadge>
    : p.state === 'stopped' ? <StatusBadge tone="info">Taken back</StatusBadge>
    : <StatusBadge tone="info">Not known</StatusBadge>
  const words = p.state === 'done' && !p.differs ? '' : p.state === 'done' ? '' : p.words
  return <>{badge}{words && <small className="ph-hint pb-words">{words}</small>}{p.state === 'done' && p.at && <small className="ph-hint pb-words">Put on {ago(p.at)}{p.by && ` by ${p.by}`}</small>}</>
}

/** (memo: five hundred rows aren't drawn again for every letter somebody types above them.)
 *  The phones, each with how its buttons stand, and putting them on: a person ticks each phone, none is ticked beforehand. The tick of one whose buttons PhotonVox never set says that what is
 *  on it now goes; the others can go on together, after a sentence about what somebody may have changed on the phone itself. A phone that has them can get them again. */
export const PutOnPhones = memo(function PutOnPhones({ phones, base, siteNames, unsaved, onDone, own = false }: {
  phones: ButtonPhone[]; base: string; siteNames: Record<string, string>; unsaved: boolean; onDone: () => Promise<void>; own?: boolean
}) {
  const { api } = useAuth()
  const [ticked, setTicked] = useState<Record<string, boolean>>({})
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [said, setSaid] = useState<string | null>(null)
  const [look, setLook] = useState<ButtonPhone | null>(null)
  const [find, setFind] = useState('')
  const onTheWay = (p: ButtonPhone) => !p.differs && (p.state === 'waiting' || (p.state === 'sent' && !p.why))
  const ready = (p: ButtonPhone) => !p.refused && p.can_put && p.offer && !onTheWay(p)
  const changed = (p: ButtonPhone) => p.differs || p.state === 'failed'        // it has something else than it would get, as far as PhotonVox knows
  const isTicked = (p: ButtonPhone) => ready(p) && !!ticked[p.id]
  const chosen = phones.filter(isTicked)
  const known = phones.filter((p) => ready(p) && p.known && changed(p))
  const words = find.trim().toLowerCase()
  const shown = words ? phones.filter((p) => `${p.user ? `${p.user.name} ${p.user.extension}` : ''} ${p.model} ${p.mac} ${siteNames[p.site_id] ?? ''}`.toLowerCase().includes(words)) : phones

  const act = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null); setSaid(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const put = () => act(async () => {
    const r = await api.post<PutOnAnswer>(base, { phones: chosen.map((p) => ({ id: p.id, digest: p.digest, replace: !p.known })) })
    setAsking(false); setTicked({})
    const bad = r.phones.filter((x) => !x.ok)
    const good = r.phones.length - bad.length
    if (good) setSaid(`${good} phone${good === 1 ? ' gets' : 's get'} the buttons now. This page follows each one.`)
    if (bad.length) setError(bad.map((x) => `${who(phones.find((p) => p.id === x.id)!)}: ${x.detail}`).join(' '))
    await onDone()
  })
  const takeBack = (p: ButtonPhone) => act(async () => { await api.post(`${base}/${p.id}/take-back`); await onDone() })

  return (
    <section className="pb-phones" aria-labelledby="pb-phones">
      <h2 id="pb-phones" className="pv-h">{own ? 'On your phone' : 'On the phones'}</h2>
      <p className="ph-hint">{own ? 'Your phone keeps its buttons until you put these on it.' : 'Every phone keeps its buttons until somebody puts others on it here.'} What somebody changes on the phone itself PhotonVox can’t see.</p>
      {phones.length > MANY && <label className="ph-field pb-find">Find a phone<input className="ph-input" type="search" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Name, extension, model or site" /></label>}
      {phones.length === 0 ? <div className="ph-empty"><p>There is no phone here yet.</p></div> : shown.length === 0 ? <div className="ph-empty"><p>No phone here matches that.</p></div> : (
        <div className="ph-table-wrap">
          <table className="ph-table pv-table pb-table">
            <thead><tr><th><span className="ph-sr-only">Put on</span></th><th>Phone</th><th>Buttons</th><th><span className="ph-sr-only">Actions</span></th></tr></thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.id}>
                  <td className="pb-tick" data-label="">{ready(p) && (
                    <label className="ph-check"><input type="checkbox" checked={isTicked(p)} onChange={(e) => setTicked({ ...ticked, [p.id]: e.target.checked })}
                      aria-label={!p.known ? `Replace the buttons on ${who(p)}’s ${p.model}` : changed(p) ? `Put the buttons on ${who(p)}’s ${p.model}` : `Put the same buttons on ${who(p)}’s ${p.model} again`} /></label>
                  )}</td>
                  <td className="pv-who" data-label="Phone"><strong>{who(p)}</strong>{p.user && <span className="ph-hint"> {p.user.extension}</span>}<br />
                    <small className="ph-hint">{[p.model || 'Phone', own ? '' : siteNames[p.site_id] ?? p.mac, p.online ? '' : 'offline'].filter(Boolean).join(' · ')}</small></td>
                  <td data-label="Buttons"><PhoneButtonState phone={p} />
                    {p.refused ? <small className="ph-hint pb-words">{p.refused.detail}</small> : !p.offer ? <small className="ph-hint pb-words">Nobody set a button for this phone yet.</small> : null}
                    {ready(p) && !p.known && isTicked(p) && <small className="pb-words pv-warning">{fetches(p) ? KEPT_WORDS : 'What is on them now is replaced.'}</small>}
                    {!p.refused && wrong(p) > 0 && <small className="pb-words pv-warning">{wrong(p) === 1 ? 'One button needs a look.' : `${wrong(p)} buttons need a look.`}</small>}
                    {!p.refused && p.problems.length > wrong(p) && <small className="ph-hint pb-words">{p.problems.length - wrong(p) === 1 ? 'One button of the layouts has' : `${p.problems.length - wrong(p)} buttons of the layouts have`} no place on this phone.</small>}</td>
                  <td data-label="">
                    {(!p.refused || p.refused.code === 'not_connected') && p.offer && !own && <button type="button" className="ph-btn ph-btn-sm ph-btn-ghost" onClick={() => setLook(p)} aria-label={`Preview for ${who(p)}’s phone`}>Preview</button>}
                    {p.state === 'waiting' && p.can_put && !own && <button type="button" className="ph-btn ph-btn-sm ph-btn-ghost" disabled={busy} onClick={() => void takeBack(p)} aria-label={`Take back the buttons for ${who(p)}’s phone`}>Take back</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ErrorText>{error}</ErrorText>
      <div role="status" aria-live="polite">{said && <p className="ph-banner ph-banner-ok" tabIndex={-1} data-return-focus>{said}</p>}</div>
      {phones.some(ready) && (
        <div className="ph-actions pb-go">
          <button type="button" className="ph-btn" disabled={busy || chosen.length === 0 || unsaved} onClick={() => setAsking(true)}>
            {own ? 'Put on my phone' : chosen.length === 0 ? 'Put on the phones' : `Put on ${chosen.length} phone${chosen.length === 1 ? '' : 's'}`}</button>
          {!own && known.length > 1 && !known.every(isTicked) && <button type="button" className="ph-btn ph-btn-ghost" onClick={() => setTicked({ ...ticked, ...Object.fromEntries(known.map((p) => [p.id, true])) })}>Tick the {known.length} that already have ours</button>}
          {unsaved ? <span className="ph-hint">Save first.</span> : chosen.length === 0 && <span className="ph-hint">{own ? 'Tick your phone first.' : 'Tick the phones that should get them.'}</span>}
        </div>
      )}
      {asking && (
        <Modal title={own ? 'Put these buttons on your phone?' : `Put these buttons on ${chosen.length} phone${chosen.length === 1 ? '' : 's'}?`} onClose={() => setAsking(false)}>
          <ul className="pv-plain pb-asked">
            {chosen.map((p) => <li key={p.id}><strong>{who(p)}</strong> <span className="ph-hint">{p.model}</span>{!p.known && <div className="pv-warning">{fetches(p) ? KEPT_WORDS : UNKNOWN_WORDS}</div>}</li>)}
          </ul>
          {chosen.some((p) => p.known && !fetches(p)) && <p>{BY_HAND_WORDS}</p>}
          {chosen.some((p) => p.known && fetches(p)) && <p>{KEPT_WORDS}</p>}
          {chosen.some((p) => !fetches(p)) && <p>{RESTART_WORDS}{chosen.length > 1 && ` ${FEW_WORDS}`}</p>}
          {chosen.some(fetches) && <p>{FETCH_WORDS}</p>}
          <ErrorText>{error}</ErrorText>
          <div className="ph-modal-footer">
            <button type="button" className="ph-btn ph-btn-secondary" onClick={() => setAsking(false)}>Not now</button>
            <button type="button" className="ph-btn" disabled={busy} onClick={() => void put()}>{busy ? 'Sending…' : own || chosen.length === 1 ? 'Put them on the phone' : `Put them on ${chosen.length} phones`}</button>
          </div>
        </Modal>
      )}
      {look && <Preview phone={look} base={base} onClose={() => setLook(null)} />}
    </section>
  )
})

/** One phone as it would be, worked out by the server: the picture, page by page, and whatever can't be on it. */
function Preview({ phone, base, onClose }: { phone: ButtonPhone; base: string; onClose: () => void }) {
  const { api } = useAuth()
  const d = useLoad(() => api.get<ButtonPhoneDetail>(`${base}/${phone.id}`), [api, base, phone.id])
  const p = d.data
  const keys: Record<string, KeyView> = Object.fromEntries((p?.keys ?? []).map((k) => [k.place, {
    kind: k.kind, label: k.label, says: saysOf({ kind: k.kind, ...(k.kind === 'park' ? { slot: Number(k.value) - 5900 } : k.kind === 'page' ? { group: 'x' } : { person: 'x' }) }, { x: { name: k.label, extension: k.value } }),
    problem: p!.problems.some((x) => x.place === k.place),
  }]))
  return (
    <Modal title={`${who(phone)}’s ${phone.model}`} onClose={onClose} wide>
      <ErrorText>{d.error}</ErrorText>
      {d.loading && !p && <Loading what="the phone" />}
      {p?.shape && (
        <>
          <p className="ph-hint">What this phone gets when somebody puts the buttons on it.</p>
          <PhonePicture shape={p.shape} keys={keys} modules={Math.max(0, ...p.keys.map((k) => k.module))} title={`The buttons for ${who(phone)}’s phone`} />
          {p.problems.length > 0 && <><h3 className="pv-h">Have a look</h3><ul className="pb-problems">{p.problems.map((x) => <li key={`${x.place}${x.code}`}>Button {x.place}: {x.message}</li>)}</ul></>}
        </>
      )}
    </Modal>
  )
}
