import { forwardRef, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { Assign, PhoneCard, PhonesSetup, Site } from '../api/types'
import { Extensions } from '../components/Extensions'
import { ErrorText, Loading, PageHeader, StatusBadge } from '../components/ui'
import { useLoad } from '../lib/useLoad'
import { formatMac, type Label, parsePasted, readLabel } from '../phones/label'
import { beep, type Camera, type Detector, openCamera, pickDetector, scanLoop } from '../phones/scanner'
import { NotForYou } from './Hubs'
import { isPagingSpeaker, PagingListDialog } from './PagingList'
import { AddYealink, isYealink, MoveSite, phoneName, removeYealinkSentence, YealinkDialog, yealinkHint } from './Yealink'

const ENROLL = 'vox.phone.enroll'
const CONTROL = 'vox.phone.control'       // what the API needs to change a paging speaker's list
const POLL_MS = 3000

/** Where a phone is on its way (ARCHITECTURE §13): added in GDMS, online in GDMS, registered on the phone system. Word and color, never color alone. */
export function PhoneProgress({ card }: { card: PhoneCard }) {
  if (card.state === 'failed') return <StatusBadge tone="error">Not added</StatusBadge>
  if (card.state === 'removing') return <RemovingProgress card={card} />
  if (card.state === 'removed') return <StatusBadge tone="info">Removed</StatusBadge>
  if (card.state === 'enrolling') {
    const why = card.enrollment?.waiting_for_publish ? 'Adding the user first' : card.enrollment?.retrying ? 'Retrying' : 'Adding'
    return <StatusBadge tone="info">{why}…</StatusBadge>
  }
  const steps: [boolean, string][] = [[card.steps.added, 'Added'], [card.steps.online, isYealink(card) ? 'Has its settings' : 'Online'], [card.steps.registered, 'Registered']]
  return (
    <ol className="pv-steps" aria-label="Progress">
      {steps.map(([done, word]) => <li key={word} className={done ? 'pv-step-done' : 'pv-step-todo'}>{done ? '✓ ' : '○ '}{word}</li>)}
    </ol>
  )
}

/** The seconds since an ISO time, counted on the page every second (never below zero: this clock and the server's may differ a little), or null without one. */
function useElapsed(since: string | null | undefined): number | null {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!since) return
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [since])
  const at = since ? Date.parse(since) : NaN
  return Number.isNaN(at) ? null : Math.max(0, Math.floor((now - at) / 1000))
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`

/** A phone that is being removed: while GDMS resets it the page says so, for how long at most, how long it has been, and (once it is true) that the password is already
 *  changed, so staff can see the phone is safe even before the reset ends. The device is deleted from GDMS only after the reset has ended. */
function RemovingProgress({ card }: { card: PhoneCard }) {
  const p = card.enrollment?.kind === 'remove' ? card.enrollment.progress : null
  const elapsed = useElapsed(p?.requested_at)
  if (!p) return <StatusBadge tone="info">Removing…</StatusBadge>
  const minutes = Math.max(1, Math.ceil(p.up_to_s / 60))
  return (
    <span className="pv-removing-badge">
      <StatusBadge tone="info">Removing: resetting the phone, up to {minutes} minute{minutes === 1 ? '' : 's'}</StatusBadge>
      <small className="pv-removing">
        {elapsed !== null && <>{clock(elapsed)} so far. </>}{p.password_changed && 'Its password is already changed.'}
      </small>
    </span>
  )
}

/** What to tell the integrator when a phone is added but not yet working. */
export function nextHint(card: PhoneCard): string {
  if (card.state !== 'ready') return ''
  if (isYealink(card)) return yealinkHint(card)
  if (!card.steps.online) return 'Plug the phone into the network. It sets itself up in a minute or two.'
  if (!card.steps.registered) return card.user ? 'Online. Waiting for it to sign in to the phone system.' : 'Online. It has no line until a user is chosen.'
  return 'Ready: it can make and take calls.'
}

/** Why a phone offers no action here, and who to ask (the API says which: `locked`; an older API that does not says only `adopted`). The same sentences as the API's own
 *  refusals (api/app/phones/rules.py ADOPTED_SENTENCE and SAFETY_LINE_SENTENCE, apostrophes aside): api/tests/unit/test_phone_rules.py reads these two lines and fails when they differ. */
export const LOCKED_WORDS = {
  adopted: 'This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here. Ask Photon.',
  safety: 'This phone is an analog adapter or carries a safety line (such as the elevator’s emergency line), so it is changed only by Photon staff. Ask Photon.',
} as const
/** A paging speaker that was set up before PhotonVox took over: its list of who can page it is the one thing that can still be changed here (the API allows only that). */
const PAGING_LOCKED = 'This speaker was set up before PhotonVox took over. Only who can page it can be changed here.'
/** The button for a paging speaker's allow list: on a ready speaker, taken over or not (not on a safety line). */
/** A ready phone whose model GDMS has not told PhotonVox yet (the status job fills it): it may be a speaker, so it says so instead of showing nothing. */
const pagingChecking = (p: PhoneCard) => p.state === 'ready' && !p.model && !isYealink(p) && lockOf(p) !== 'safety'
const pagingSpeaker = (p: PhoneCard) => isPagingSpeaker(p) && p.state === 'ready' && lockOf(p) !== 'safety'
export const lockOf = (p: PhoneCard): '' | 'adopted' | 'safety' => p.locked ?? (p.adopted ? 'adopted' : '')

/** Remove: the phone alone (its user and extension stay), and, for a user this phone was added with that nothing else uses, the phone and the user. */
function RemoveButtons({ card, busy, onRemove }: { card: PhoneCard; busy: boolean; onRemove: (withUser: boolean) => void }) {
  if (card.state !== 'ready' && card.state !== 'failed') return null
  return (
    <>
      <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={busy} onClick={() => onRemove(false)}>Remove</button>
      {card.user_removable?.ok && card.user && (
        <button className="ph-btn ph-btn-sm ph-btn-ghost" disabled={busy} onClick={() => onRemove(true)}>Remove phone and user</button>
      )}
    </>
  )
}

function PhoneCardView({ card, onRemove, onRetry, busy }: { card: PhoneCard; onRemove: (withUser: boolean) => void; onRetry: () => void; busy: boolean }) {
  return (
    <div className="ph-card pv-phone-card" data-testid="phone-card">
      <div className="pv-phone-head">
        <strong>{phoneName(card)}</strong>
        <span className="ph-hint">MAC {card.mac}{card.serial && ` · SN ${card.serial}`}</span>
      </div>
      <p className="pv-phone-user">{card.user ? `${card.user.name} (${card.user.extension})` : 'No user yet'}</p>
      <PhoneProgress card={card} />
      {card.error && <p className="ph-error">{card.error}</p>}
      {nextHint(card) && <p className="ph-hint">{nextHint(card)}</p>}
      {card.warnings.map((w) => <p key={w} className="ph-hint pv-warning">{w}</p>)}
      <div className="ph-actions">
        {card.state === 'failed' && <button className="ph-btn ph-btn-sm" disabled={busy} onClick={onRetry}>Try again</button>}
        <RemoveButtons card={card} busy={busy} onRemove={onRemove} />
      </div>
      {card.created_user && card.user && card.user_removable && !card.user_removable.ok && card.user_removable.reason && (
        <p className="ph-hint">{card.user_removable.reason}</p>
      )}
    </div>
  )
}

/** What the Remove dialog says will happen (plain words; the API's `removal` says which case it is, and the result afterwards says what did happen). */
export function removeSentence(card: PhoneCard, withUser: boolean): string {
  if (isYealink(card)) return removeYealinkSentence(card, withUser)
  const reset = 'The phone will be factory reset, and its password will stop working, so it can’t be used with this extension again. The password stops working at once; waiting for the reset to finish can take up to 5 minutes.'
  if (withUser && card.user) {
    return `Remove the phone ${card.mac} and its user ${card.user.name} (extension ${card.user.extension})? ${reset} The user, their extension, voicemail box and Grandstream account `
      + 'are removed from the phone system, and the extension number can be used again.'
  }
  const fx = card.removal
  const offline = card.gdms?.status !== 'online'
  const changes = !fx || fx.password === 'rotate'                       // the password stops working only when it is changed: not for a shared or a hand-built extension
  const tail = fx?.reset && offline ? ` This phone is offline, so the reset can only happen if it reconnects while PhotonVox waits for it (up to 5 minutes).${changes ? ' Its password stops working either way.' : ''}` : ''
  const byHand = ' If the reset does not happen, reset the phone by hand before it goes anywhere else.'
  const stays = ' Its user and extension stay.'
  const taken = card.converted ? ' It was set up by hand before PhotonVox took it over, so any settings made on the phone itself are lost.' : ''
  switch (fx?.password) {
    case 'shared':
      return `Remove the phone ${card.mac}? It will be factory reset (waiting for it can take up to 5 minutes). This extension is shared with ${fx.others} other phone${fx.others === 1 ? '' : 's'}, so its password is not changed (that would interrupt them).${tail}${byHand}${stays}${taken}`
    case 'original':
      return `Remove the phone ${card.mac}? It will be factory reset (waiting for it can take up to 5 minutes). This extension was there before PhotonVox managed the phone system, so its password is not changed.${tail}${byHand}${stays}`
    case 'account_not_ours':
      return `Remove the phone ${card.mac}? It will be factory reset (waiting for it can take up to 5 minutes). Grandstream had this extension’s account before PhotonVox, so its password is not changed and the account is not deleted.${tail}${byHand}${stays}`
    case 'none':
      return `Remove the phone ${card.mac}? It will be factory reset (waiting for it can take up to 5 minutes). It has no extension, so there is no password to change.${tail}`
    case 'adopted': case 'not_enrolled': case 'safety_user':
      return `Remove the phone ${card.mac}? PhotonVox did not set this phone up, so it will not be reset and its password is not changed. It is deleted from Grandstream’s device management.${stays}`
    default:
      return `Remove the phone ${card.mac}? ${reset}${tail}${stays}${taken} The extension gets a new password.${fx?.account === 'delete' ? ' Its Grandstream account is deleted: a new phone for this user gets a new one.' : ''}`
  }
}

/** What each removal came to, said once it has finished: the phone's memory, and the password it held. The live region is always on the page (a region that
 *  appears with its text already in it is not reliably read out), and a result is read as it is put in. `onDismiss` is told which result went. */
const RemovalResults = forwardRef<HTMLDivElement, { done: PhoneCard[]; onDismiss: (id: string) => void }>(function RemovalResults({ done, onDismiss }, ref) {
  return (
    <div ref={ref} tabIndex={-1} className="pv-removals" role="status" aria-live="polite" aria-label="Removed phones">
      {done.map((c) => (
        <div key={c.id} className="ph-banner ph-banner-info pv-removed" data-testid="removal-result">
          <strong>Phone {c.mac} was removed.</strong>
          {c.enrollment?.result?.reset && <p>{c.enrollment.result.reset.text}</p>}
          {c.enrollment?.result?.credential && <p>{c.enrollment.result.credential.text}</p>}
          <button className="ph-btn ph-btn-sm ph-btn-ghost" onClick={() => onDismiss(c.id)}>Dismiss</button>
        </div>
      ))}
    </div>
  )
})

/** The removals of the last day that this person has not dismissed, from the API (so a result is still there after the page was left or reloaded, and for a
 *  second person who opens the page), and what to do about them. Dismissed ones are remembered in this browser. */
function useRecentRemovals(base: string, tenantId: string) {
  const { api } = useAuth()
  const recent = useLoad(() => api.get<PhoneCard[]>(`${base}/phones/removed`), [api, base])
  const key = `pv.phones.dismissed.${tenantId}`
  const [gone, setGone] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem(key) ?? '[]') as string[] } catch { return [] } })
  const shown = (recent.data ?? []).filter((c) => !gone.includes(c.id))
  const dismiss = (id: string) => {
    const next = [...gone, id].slice(-100)
    setGone(next)
    try { localStorage.setItem(key, JSON.stringify(next)) } catch { /* not remembered: it comes back on a reload */ }
  }
  return { shown, dismiss, reload: recent.reload, loaded: recent.data !== null }
}

/** The cards' own actions: remove (after a confirm; then watched until it has finished, and what it came to is said) and try again. */
function useCardActions(onChanged: (card: PhoneCard) => void, pollMs = POLL_MS) {
  const { api } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}`
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [watching, setWatching] = useState<string[]>([])
  const [done, setDone] = useState<PhoneCard[]>([])
  const run = async (fn: () => Promise<PhoneCard>) => {
    setBusy(true); setError(null)
    try { onChanged(await fn()) } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const remove = (card: PhoneCard, askedWithUser = false) => {
    // A removal with the user that stopped after the user left the phone system is finished with the user, whichever button is pressed (the API does the same).
    const withUser = askedWithUser || !!(card.enrollment?.removal_stopped && card.enrollment.steps.includes('user_unpublished'))
    if (!window.confirm(removeSentence(card, withUser))) return
    void run(async () => {
      await api.del(`${base}/phones/${card.id}${withUser ? '?with_user=true' : ''}`)
      setWatching((w) => (w.includes(card.id) ? w : [...w, card.id]))
      return { ...card, state: 'removing' }
    })
  }
  const retry = (card: PhoneCard) => void run(() => api.post<PhoneCard>(`${base}/phones/${card.id}/retry`))
  // A removal can take up to six minutes (the reset is waited for): each one asked for is read again until it is removed (its result is shown) or stopped (its card says why).
  const ids = watching.join(',')
  useEffect(() => {
    if (!ids) return
    const timer = window.setInterval(() => {
      for (const id of ids.split(',')) {
        void api.get<PhoneCard>(`${base}/phones/${id}`).then((c) => {
          if (c.state === 'removing') return
          setWatching((w) => w.filter((x) => x !== id))
          if (c.state === 'removed') setDone((d) => [...d.filter((x) => x.id !== id), c])
          onChanged(c)
        }, () => {})
      }
    }, pollMs)
    return () => window.clearInterval(timer)
  }, [api, base, ids, onChanged, pollMs])
  const dismiss = (id: string) => setDone((d) => d.filter((c) => c.id !== id))
  return { busy, error, remove, retry, done, dismiss }
}

/** The organization's phones (docs/STEP5-PLAN.md §3.12, WP8; ARCHITECTURE §13): every extension with its status from the phone system
 *  and Grandstream, worst first (components/Extensions.tsx), then the phones added through Grandstream GDMS with their progress; "Add
 *  phones" opens the scanner. The admins' and owners' (a user is told it isn't theirs, and nothing is asked of the API). */
export function PhonesPage({ pollMs = POLL_MS }: { pollMs?: number }) {
  const { can } = useTenant()
  return can('vox.phone_system.view') ? <AllPhones pollMs={pollMs} /> : <NotForYou />
}

function AllPhones({ pollMs }: { pollMs: number }) {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const [params] = useSearchParams()
  const base = `/tenants/${current!.id}`
  const phones = useLoad(() => api.get<PhoneCard[]>(`${base}/phones`), [api, base])
  const sites = useLoad(() => api.get<Site[]>(`${base}/sites`), [api, base])
  const siteName = Object.fromEntries((sites.data ?? []).map((s) => [s.id, s.name]))
  const chosen = (sites.data ?? []).find((s) => [s.slug, s.id].includes(params.get('site') ?? ''))?.id
  const shown = (phones.data ?? []).filter((p) => !chosen || p.site_id === chosen)
  const removals = useRecentRemovals(base, current!.id)
  const [paging, setPaging] = useState<PhoneCard | null>(null)
  const [settings, setSettings] = useState<PhoneCard | null>(null)
  const reloadPhones = phones.reload
  const reloadRemovals = removals.reload
  const reload = useCallback(() => { void reloadPhones(); void reloadRemovals() }, [reloadPhones, reloadRemovals])
  const actions = useCardActions(reload, pollMs)
  // A removal started by someone else, or on another page, is followed too: while any phone is being removed the list is read again.
  const removing = (phones.data ?? []).some((p) => p.state === 'removing')
  useEffect(() => {
    if (!removing) return
    const timer = window.setInterval(reload, pollMs)
    return () => window.clearInterval(timer)
  }, [removing, reload, pollMs])
  // The button that was pressed leaves the page with its phone: focus goes to the result when it arrives (if it was not put somewhere else meanwhile), and to the
  // heading when a result is dismissed, so a keyboard or screen reader person is never left at the top of the page.
  const region = useRef<HTMLDivElement>(null)
  const seen = useRef<Set<string> | null>(null)
  useEffect(() => {
    if (!removals.loaded) return
    const ids = new Set(removals.shown.map((c) => c.id))
    if (seen.current && [...ids].some((i) => !seen.current!.has(i)) && (!document.activeElement || document.activeElement === document.body)) region.current?.focus()
    seen.current = ids
  }, [removals.loaded, removals.shown])
  const dismiss = (id: string) => { removals.dismiss(id); document.getElementById('added')?.focus() }
  return (
    <>
      <PageHeader title="Phones">
        {current!.features?.includes('phone_buttons') && <Link className="ph-btn ph-btn-secondary" to="buttons">Phone buttons</Link>}
        {can(ENROLL) && <Link className="ph-btn" to="add">Add phones</Link>}
      </PageHeader>
      <Extensions />
      <section className="pv-added" aria-labelledby="added">
        <h2 id="added" className="pv-h" tabIndex={-1}>{shown.some(isYealink) ? 'Added phones' : 'Added through Grandstream GDMS'}</h2>
        <ErrorText>{phones.error ?? actions.error}</ErrorText>
        <RemovalResults ref={region} done={removals.shown} onDismiss={dismiss} />
        {phones.loading && !phones.data && <Loading what="phones" />}
        {phones.data && shown.length === 0 && (
          <div className="ph-empty"><p>No phones added yet. {can(ENROLL) ? 'Add one by scanning the barcode on its box, or type its MAC and serial.' : ''}</p></div>
        )}
        {shown.length > 0 && (
          <div className="ph-table-wrap">
            <table className="ph-table pv-table">
              <thead><tr><th>Phone</th><th>User</th><th>Site</th><th>Status</th>{can(ENROLL) && <th><span className="ph-sr-only">Actions</span></th>}</tr></thead>
              <tbody>
                {shown.map((p) => (
                  <tr key={p.id}>
                    <td data-label="Phone"><strong>{phoneName(p)}</strong>{lockOf(p) === 'safety' && <> <StatusBadge tone="warning">Photon staff only</StatusBadge></>}{lockOf(p) === 'adopted' && <> <StatusBadge tone="info">Not taken over yet</StatusBadge></>}<br /><small className="ph-hint">{p.mac}</small></td>
                    <td data-label="User">{p.user ? `${p.user.name} (${p.user.extension})` : 'No user yet'}</td>
                    <td data-label="Site">{siteName[p.site_id] ?? '—'}</td>
                    <td data-label="Status"><PhoneProgress card={p} />{p.error && <small className="ph-error">{p.error}</small>}</td>
                    {can(ENROLL) && (
                      <td data-label="">
                        {pagingChecking(p) && <small className="ph-hint">Checking what this phone is…</small>}
                        {can(CONTROL) && pagingSpeaker(p) && <button className="ph-btn ph-btn-sm ph-btn-secondary" aria-label={`Who can page ${p.model} ${p.mac}`} onClick={() => setPaging(p)}>Who can page it</button>}
                        {isYealink(p) && p.state === 'ready' && <button className="ph-btn ph-btn-sm ph-btn-secondary" aria-label={`How ${phoneName(p)} ${p.mac} gets its settings`} onClick={() => setSettings(p)}>How it gets its settings</button>}
                        {lockOf(p) ? <small className="ph-hint pv-locked">{can(CONTROL) && pagingSpeaker(p) ? PAGING_LOCKED : LOCKED_WORDS[lockOf(p) as 'adopted' | 'safety']}</small> : <>
                        {p.state === 'failed' && <button className="ph-btn ph-btn-sm" disabled={actions.busy} onClick={() => actions.retry(p)}>Try again</button>}
                        <RemoveButtons card={p} busy={actions.busy} onRemove={(withUser) => actions.remove(p, withUser)} />
                        </>}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {paging && <PagingListDialog phone={paging} onClose={() => setPaging(null)} />}
      {settings && <YealinkDialog phone={settings} onClose={() => setSettings(null)} onChanged={reload} />}
    </>
  )
}

export interface ScanDeps {
  detector: () => Promise<Detector>
  camera: () => Promise<Camera>
  beep: () => void
  everyMs: number
}
export const DEFAULT_SCAN: ScanDeps = { detector: () => pickDetector(), camera: () => openCamera(), beep: () => beep(), everyMs: 200 }

/** Why a user cannot be chosen for a new phone (PhoneUser.restricted). */
const RESTRICTED: Record<string, string> = { safety: 'ask Photon (a safety line)', address_unknown: 'ask Photon (911 address unknown)', leaving: 'being removed' }

const remembered = (tid: string) => localStorage.getItem(`pv.phones.site.${tid}`)

/** Add phones (ARCHITECTURE §13): a site (its 911 address must be validated: said first), a phone read from its label or typed, who it is
 *  for, then Add; each phone's card follows it from added to online to registered. */
export function AddPhonesPage({ scan = DEFAULT_SCAN, pollMs = POLL_MS }: { scan?: ScanDeps; pollMs?: number }) {
  const { api } = useAuth()
  const { current, can } = useTenant()
  const tid = current!.id
  const base = `/tenants/${tid}`
  // "Add a phone for <name>" on the Users page arrives with the user's site and key: that site is chosen and "A user" is that person.
  const [params] = useSearchParams()
  const [siteId, setSiteId] = useState<string | null>(params.get('site') || remembered(tid))
  // Whose phones are added here: asked only where there is a choice (the API's `vendors`); a site may be ready for one make and not for the other.
  const [make, setMake] = useState<'grandstream' | 'yealink'>('grandstream')
  const [added, setAdded] = useState(0)
  const query = [siteId && `site_id=${siteId}`, make === 'yealink' && 'vendor=yealink'].filter(Boolean).join('&')
  const setup = useLoad(() => api.get<PhonesSetup>(`${base}/phones/setup${query ? `?${query}` : ''}`), [api, base, query])
  const sites = setup.data?.sites ?? []
  const address = setup.data?.address ?? ''
  const site = sites.find((s) => s.id === siteId) ?? null
  useEffect(() => {   // no site chosen yet (or one no longer offered): the first that can take phones, else the first
    if (setup.data && !site && sites.length) setSiteId((sites.find((s) => s.ready) ?? sites[0]).id)
  }, [setup.data, site, sites])
  const chooseSite = (id: string) => { localStorage.setItem(`pv.phones.site.${tid}`, id); setSiteId(id) }

  const [mode, setMode] = useState<'scan' | 'type'>('scan')
  const [reads, setReads] = useState<string[]>([])
  const [pasted, setPasted] = useState('')
  const [queue, setQueue] = useState<Label[]>([])
  const scanned = useMemo(() => readLabel(reads), [reads])
  const phone: Label | null = mode === 'scan' ? (scanned.mac || scanned.serial ? scanned : null) : (queue[0] ?? null)
  const complete = !!(phone?.mac && phone?.serial)

  const [assign, setAssign] = useState<'user' | 'new' | 'none'>('user')
  const [userKey, setUserKey] = useState(params.get('user') ?? '')
  const [filter, setFilter] = useState('')
  const [newName, setNewName] = useState('')
  const [newExt, setNewExt] = useState('')
  const [adding, setAdding] = useState(false)
  // The person says this phone will sit at the 911 address shown. The tick belongs to exactly what was shown when it was made (site, phone, user and the address
  // itself): any change of those and it is gone, so an address the person never saw is never confirmed.
  const [confirmedFor, setConfirmedFor] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [cards, setCards] = useState<PhoneCard[]>([])
  const users = (setup.data?.users ?? []).filter((u) => `${u.name} ${u.extension}`.toLowerCase().includes(filter.toLowerCase()))
  const chosenUser = assign === 'user' ? (setup.data?.users ?? []).find((u) => u.key === userKey) : undefined
  const fresh = !!site && setup.data?.site === site.id && !setup.loading          // what is shown is the chosen site's, not the one before it
  const shown911 = chosenUser?.own_number ? (chosenUser.address ?? '') : address     // a user with a number of their own: 911 shows that number's address
  const confirmKey = site && phone ? `${site.id}|${phone.mac}|${assign}|${userKey}|${shown911}` : ''
  const confirmed = fresh && confirmKey !== '' && confirmedFor === confirmKey

  const replace = useCallback((card: PhoneCard) => setCards((cs) => cs.map((c) => (c.id === card.id ? card : c))), [])
  const actions = useCardActions(replace, pollMs)
  const results = useRef<HTMLDivElement>(null)

  const add = async () => {
    if (!site || !phone?.mac || !phone.serial || !confirmed) return
    const a: Assign = assign === 'user' ? { kind: 'user', user: userKey } : assign === 'new' ? { kind: 'new', name: newName.trim(), ...(newExt ? { extension: newExt } : {}) } : { kind: 'none' }
    setAdding(true); setError(null)
    try {
      const card = await api.post<PhoneCard>(`${base}/phones`, { site_id: site.id, mac: phone.mac, serial: phone.serial, assign: a, location_confirmed: confirmed })
      setCards((cs) => [card, ...cs])
      const rest = queue.slice(1); setReads([]); setQueue(rest); if (!rest.length) setPasted(''); setNewName(''); setNewExt(''); setUserKey(''); setConfirmedFor('')
      if (assign === 'new') void setup.reload()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setAdding(false)
    }
  }

  // Each card that is still on its way is read again every few seconds.
  const open = cards.filter((c) => c.state === 'enrolling' || c.state === 'removing' || (c.state === 'ready' && !c.steps.registered && (c.user || !c.steps.online)))
  const openIds = open.map((c) => c.id).join(',')
  useEffect(() => {
    if (!openIds) return
    const id = window.setInterval(() => {
      for (const pid of openIds.split(',')) void api.get<PhoneCard>(`${base}/phones/${pid}`).then(replace, () => {})
    }, pollMs)
    return () => window.clearInterval(id)
  }, [api, base, openIds, replace, pollMs])

  if (!can(ENROLL)) return <><PageHeader title="Add phones" /><div className="ph-empty"><p>Your role does not include adding phones.</p></div></>
  return (
    <>
      <PageHeader title="Add phones"><Link className="ph-btn ph-btn-ghost" to="..">All phones</Link></PageHeader>
      <ErrorText>{setup.error}</ErrorText>
      {setup.loading && !setup.data && <Loading what="sites" />}
      {setup.data && sites.length === 0 && <div className="ph-empty"><p>There is no site where you can add phones.</p></div>}
      {site && (
        <div className="pv-enroll">
          <label className="ph-field">Site
            <select className="ph-input" value={site.id} onChange={(e) => chooseSite(e.target.value)}>
              {sites.map((s) => <option key={s.id} value={s.id}>{s.name}{s.ready ? '' : ' (not ready)'}</option>)}
            </select>
          </label>
          {site.ready
            ? (
              <div className="ph-banner ph-banner-warning pv-location" role="note" data-testid="location-warning">
                <strong>The phone must be at this site’s address.</strong>{' '}
                A 911 call from a phone added here sends {!fresh ? 'this site’s validated address (loading it…)' : address ? <>this address: <strong>{address}</strong></> : 'this site’s validated address'}, wherever the phone really is.
                One exception: for a user with a number of their own, the address of that number is sent. It shows below when you choose them.{' '}
                Add a phone only if it will be plugged in there; a phone that sits anywhere else would send emergency crews to the wrong place.
                <span className="ph-hint pv-block"> Its other calls follow the organization’s calling settings, like every phone here. Limiting one phone’s calling is not available.</span>
              </div>)
            : <div className="ph-banner ph-banner-warning" role="alert">{site.reason}</div>}
          {setup.data?.vendors && (
            <div className="ph-tabs" role="tablist" aria-label="Make of phone">
              {setup.data.vendors.map((v) => <button key={v} role="tab" aria-selected={make === v} className={make === v ? 'active' : ''} onClick={() => setMake(v)}>{v === 'yealink' ? 'Yealink' : 'Grandstream'}</button>)}
            </div>
          )}
          {site.ready && make === 'yealink' && setup.data?.site === site.id && (
            <>
              <AddYealink base={base} siteId={site.id} setup={setup.data} onAdded={(cs) => { setCards((c) => [...cs, ...c]); setAdded((n) => n + 1); void setup.reload() }} />
              <MoveSite base={base} siteId={site.id} siteName={site.name} refresh={added} />
            </>
          )}
          {site.ready && make === 'grandstream' && (
            <>
              <div className="ph-tabs" role="tablist">
                <button role="tab" aria-selected={mode === 'scan'} className={mode === 'scan' ? 'active' : ''} onClick={() => setMode('scan')}>Scan</button>
                <button role="tab" aria-selected={mode === 'type'} className={mode === 'type' ? 'active' : ''} onClick={() => setMode('type')}>Type or paste</button>
              </div>
              {mode === 'scan'
                ? <ScanPanel scan={scan} found={scanned} onTexts={(t) => setReads((r) => [...r, ...t.filter((x) => !r.includes(x))])} onReset={() => setReads([])} />
                : (
                  <div className="pv-type">
                    <label className="ph-field">MAC and serial, one phone per line
                      <textarea className="ph-input" rows={3} value={pasted} placeholder={'00:0B:82:ED:16:CF 20EYZK0JA0ED16CF'}
                        onChange={(e) => { setPasted(e.target.value); setQueue(parsePasted(e.target.value)) }} />
                    </label>
                    {queue.length > 1 && <p className="ph-hint">{queue.length} phones: add them one by one.</p>}
                    {pasted && queue.length === 0 && <p className="ph-error">No MAC or serial found. A MAC is 12 characters (0–9, A–F).</p>}
                  </div>
                )}
              {phone && (
                <div className="ph-card pv-found" data-testid="found">
                  <strong>{[phone.model || 'Grandstream phone', phone.mac ? `MAC ${formatMac(phone.mac)}` : 'MAC not read yet',
                    phone.serial ? `SN ${phone.serial}` : 'serial not read yet'].join(' · ')}</strong>
                  {phone.warnings.map((w) => <p key={w} className="ph-hint pv-warning">{w}</p>)}
                </div>
              )}
              {complete && (
                <fieldset className="pv-assign">
                  <legend>Who is it for?</legend>
                  <label className="ph-check"><input type="radio" name="assign" checked={assign === 'user'} onChange={() => setAssign('user')} /> A user</label>
                  {assign === 'user' && (
                    <div className="pv-assign-user">
                      <input className="ph-input" placeholder="Search by name or extension" aria-label="Search users" value={filter} onChange={(e) => setFilter(e.target.value)} />
                      <select className="ph-input" aria-label="User" value={userKey} onChange={(e) => setUserKey(e.target.value)}>
                        <option value="">Choose a user…</option>
                        {users.map((u) => (
                          <option key={u.key} value={u.key} disabled={!!u.restricted}>
                            {u.name} ({u.extension}){u.has_phone ? ' · has a phone' : ''}{u.restricted ? ` · ${RESTRICTED[u.restricted] ?? 'ask Photon'}` : ''}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                  <label className="ph-check"><input type="radio" name="assign" checked={assign === 'new'} onChange={() => setAssign('new')} /> A new user</label>
                  {assign === 'new' && (
                    <div className="pv-assign-new">
                      <input className="ph-input" placeholder="Name" aria-label="New user’s name" value={newName} onChange={(e) => setNewName(e.target.value)} />
                      <input className="ph-input" placeholder={`Extension (${setup.data?.next_extension ?? 'next free'})`} aria-label="Extension" inputMode="numeric"
                        value={newExt} onChange={(e) => setNewExt(e.target.value.replace(/\D/g, '').slice(0, 5))} />
                    </div>
                  )}
                  <label className="ph-check"><input type="radio" name="assign" checked={assign === 'none'} onChange={() => setAssign('none')} /> No user yet</label>
                  {chosenUser?.own_number && (
                    <p className="ph-hint pv-warning">A 911 call from {chosenUser.name}’s extension shows their own number ({chosenUser.own_number}), which is registered at {shown911 || 'an address PhotonVox cannot name'}, not necessarily this site’s.</p>
                  )}
                  <label className="ph-check pv-confirm">
                    <input type="checkbox" checked={confirmed} disabled={!fresh} onChange={(e) => setConfirmedFor(e.target.checked ? confirmKey : '')} /> I confirm this phone will be at {fresh ? (shown911 || 'this site’s 911 address') : 'the address now loading'}
                  </label>
                  <ErrorText>{error}</ErrorText>
                  <button className="ph-btn ph-btn-block" disabled={adding || !confirmed || (assign === 'user' && !chosenUser) || (assign === 'new' && !newName.trim())} onClick={() => void add()}>
                    {adding ? 'Adding…' : 'Add'}
                  </button>
                </fieldset>
              )}
            </>
          )}
          <ErrorText>{actions.error}</ErrorText>
          <RemovalResults ref={results} done={actions.done} onDismiss={(id) => { actions.dismiss(id); results.current?.focus() }} />
          {cards.length > 0 && (
            <section className="pv-cards" aria-label="Phones added">
              <h2>Added just now</h2>
              {cards.map((c) => <PhoneCardView key={c.id} card={c} busy={actions.busy} onRemove={(withUser) => actions.remove(c, withUser)} onRetry={() => actions.retry(c)} />)}
            </section>
          )}
        </div>
      )}
    </>
  )
}

/** The camera, once asked for; it reads until both the MAC and the serial are found, then stops and beeps. */
function ScanPanel({ scan, found, onTexts, onReset }: { scan: ScanDeps; found: Label; onTexts: (t: string[]) => void; onReset: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const stopRef = useRef<() => void>(() => {})
  const [on, setOn] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [kind, setKind] = useState('')
  const stop = useCallback(() => { stopRef.current(); stopRef.current = () => {}; setOn(false) }, [])
  useEffect(() => stop, [stop])
  const done = !!(found.mac && found.serial)
  useEffect(() => { if (done && on) { scan.beep(); stop() } }, [done, on, scan, stop])
  const start = async () => {
    setError(null)
    onReset()
    try {
      const [detector, camera] = await Promise.all([scan.detector(), scan.camera()])
      const v = video.current!
      v.srcObject = camera.stream
      try { await v.play() } catch { /* autoplay refused: the stream still feeds the reader */ }
      const stopLoop = scanLoop(v, detector, onTexts, scan.everyMs)
      stopRef.current = () => { stopLoop(); camera.stop(); v.srcObject = null }
      setKind(detector.kind === 'native' ? 'the browser’s barcode reader' : 'PhotonVox’s barcode reader')
      setOn(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <div className="pv-scan">
      <video ref={video} className={`pv-video${on ? '' : ' pv-video-off'}`} playsInline muted aria-label="Camera" />
      {on
        ? <p className="ph-hint" role="status">Point the camera at the barcodes on the box or the phone’s label ({kind}). MAC {found.mac ? 'found' : '…'} · serial {found.serial ? 'found' : '…'}</p>
        : <button className="ph-btn" onClick={() => void start()}>{done ? 'Scan another' : 'Start camera'}</button>}
      {on && <button className="ph-btn ph-btn-ghost ph-btn-sm" onClick={stop}>Stop</button>}
      <ErrorText>{error}</ErrorText>
    </div>
  )
}
