// The PhotonVox app on the Users page (docs/A1-PLAN.md §7.2, §13.2), for admins (vox.phone.enroll): who each published user is linked to
// (or the people whose email matches, as suggestions, never links), the user's app devices with Sign out, and "Pair a phone": a one-time
// code with a QR code of the app's link (A3, lane Q), a Copy link button and a 15-minute countdown. Shown whether or not the phone system's
// engine serves the app yet, so links and devices can be managed ahead of it.

import { useEffect, useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { ApiError } from '../api/client'
import type { LinkBody, Linked, LinkRow, Links, NewPairingCode, PairingCode, Scope, TeamDevice } from '../api/types'
import { useCalling } from '../calling/CallingProvider'
import { CODES_TOO_MANY, NO_PAIRING } from '../calling/copy'
import { QrCode } from '../components/QrCode'
import { RingHealth } from '../components/RingHealth'
import { ErrorText, Modal, StatusBadge } from '../components/ui'
import { ago } from '../lib/format'
import { useLoad, type Loaded } from '../lib/useLoad'

export interface AppAdmin {
  links: Loaded<Links | null>
  devices: Loaded<TeamDevice[] | null>
  codes: Loaded<PairingCode[] | null>
  reload: () => Promise<void>
  /** The user's published row, or undefined (not published yet, or the links are not loaded). */
  row: (user: string) => LinkRow | undefined
  /** The user's active devices. */
  active: (user: string) => TeamDevice[]
}

/** The app's admin data for the organization; nothing is read without vox.phone.enroll. Reading it again after an admin's action also reads
 *  the admin's own lines again: linking themselves (or being unlinked) changes what their browser can call on, and the Calls item with it. */
export function useAppAdmin(enabled: boolean, base: string): AppAdmin {
  const { api } = useAuth()
  const { current } = useTenant()
  const hub = useCalling()?.hub
  const links = useLoad(async () => (enabled ? api.get<Links>(`${base}/phone-system/links`) : null), [api, base, enabled])
  const devices = useLoad(async () => (enabled ? (await api.get<{ devices: TeamDevice[] }>(`${base}/devices`)).devices : null), [api, base, enabled])
  const codes = useLoad(async () => (enabled ? (await api.get<{ codes: PairingCode[] }>(`${base}/phone-system/pairing-codes`)).codes : null), [api, base, enabled])
  return {
    links, devices, codes,
    reload: async () => {
      await Promise.all([links.reload(), devices.reload(), codes.reload()])
      if (current) hub?.refresh(current.id)
    },
    row: (user) => links.data?.users.find((u) => u.user === user),
    active: (user) => (devices.data ?? []).filter((d) => d.user === user && d.state === 'active'),
  }
}

/** The users with no link and exactly one suggestion: "Link all suggested" links each of them (one PUT each; there is no bulk route). */
export const suggestedLinks = (links: Links | null): LinkRow[] => (links?.users ?? []).filter((u) => u.link === null && u.suggested.length === 1)

/** Whether the person's access reaches a site (GET …/phone-system/links lists only the published users at the admin's sites). */
export const reaches = (scope: Scope, site: string): boolean => 'all' in scope || scope.sites.includes(site)

/** The app column's cell for one user. A user missing from the links is not published yet, or (for an admin limited to some sites) is at
 *  a site outside their access: the draft lists every user, the links only those the admin may link. */
export function AppCell({ admin, user, name, reached, onManage }: { admin: AppAdmin; user: string; name: string; reached: boolean; onManage: () => void }) {
  const row = admin.row(user)
  if (row === undefined) return <span className="ph-hint">{reached ? 'Publish first' : 'Not at your sites'}</span>
  const n = admin.active(user).length
  return (
    <div className="pv-app-cell">
      {row.link ? <span>{row.link.name ?? 'Linked'}{n > 0 && <span className="ph-hint"> · {n} {n === 1 ? 'device' : 'devices'}</span>}</span>
        : <span className="ph-hint">Not linked{row.suggested[0] ? ` · suggested: ${row.suggested[0].name}` : ''}</span>}
      <button className="ph-btn ph-btn-ghost ph-btn-sm" aria-label={`Manage the PhotonVox app for ${name}`} onClick={onManage}>Manage</button>
    </div>
  )
}

const mmss = (ms: number): string => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** One user's app: the link, the devices and pairing. `pairable`: the phone system's engine serves the app and was built by PhotonVox (not
 *  taken over in place), without which vox-api refuses every code (409 no_gateway or adopted). */
export function AppModal({ admin, base, row, pairable, onClose }: { admin: AppAdmin; base: string; row: LinkRow; pairable: boolean; onClose: () => void }) {
  const { api } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [person, setPerson] = useState(row.link?.person_id ?? row.suggested[0]?.person_id ?? '')
  const [code, setCode] = useState<NewPairingCode | null>(null)
  const people = admin.links.data?.people ?? []
  const devices = admin.active(row.user)
  const waiting = (admin.codes.data ?? []).filter((c) => c.user === row.user)
  // After a refusal too, the lists are read again: most say something changed meanwhile (the user was unpublished, the link moved, a
  // device or code is gone or outside your sites now).
  const run = async (f: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await f()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
    await admin.reload()
    setBusy(false)
  }
  const link = (id: string) => run(() => api.put<Linked>(`${base}/phone-system/users/${row.user}/link`, { person_id: id } satisfies LinkBody))
  const pair = () => run(async () => {
    try {
      setCode(await api.post<NewPairingCode>(`${base}/phone-system/users/${row.user}/pairing-codes`))
    } catch (e) {
      throw e instanceof ApiError && e.status === 429 ? new Error(CODES_TOO_MANY) : e
    }
  })
  const cancel = (id: string) => run(async () => {
    await api.del(`${base}/phone-system/pairing-codes/${id}`)
    if (code?.id === id) setCode(null)
  })
  const title = `PhotonVox app: ${row.name} (${row.extension})`
  if (code) {
    return (
      <Modal title={`Pair a phone for ${row.name}`} onClose={onClose}>
        <PairingCodeView code={code} onExpire={() => setCode(scrubbed)} />
        <ErrorText>{error}</ErrorText>
        <div className="ph-modal-footer">
          <button className="ph-btn ph-btn-secondary" disabled={busy} onClick={() => void cancel(code.id)}>Cancel code</button>
          <button className="ph-btn" onClick={() => setCode(null)}>Done</button>
        </div>
      </Modal>
    )
  }
  return (
    <Modal title={title} onClose={onClose} wide>
      <section className="pv-app-part" aria-label="Linked person">
        <h3 className="pv-h3">Person</h3>
        {row.link ? (
          <p>Linked to <strong>{row.link.name ?? 'a person'}</strong>{row.link.email ? ` (${row.link.email})` : ''}, by {row.link.linked_by}.</p>
        ) : <p>Not linked. Only the person linked to this line can turn on calls for it in their own browser.</p>}
        {!row.link && row.suggested.length > 0 && (
          <div className="ph-actions">
            {row.suggested.map((p) => (
              <button key={p.person_id} className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy} onClick={() => void link(p.person_id)}>Link {p.name || p.email}</button>
            ))}
          </div>
        )}
        <div className="pv-row">
          <div className="ph-field">
            <label htmlFor="pv-link-person">Link to</label>
            <select id="pv-link-person" className="ph-input" value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">Choose a person…</option>
              {people.map((p) => <option key={p.person_id} value={p.person_id}>{p.name || p.email}{p.email && p.name ? ` (${p.email})` : ''}</option>)}
            </select>
          </div>
        </div>
        <div className="ph-actions pv-app-actions">
          <button className="ph-btn" disabled={busy || !person || person === row.link?.person_id} onClick={() => void link(person)}>Link</button>
          {row.link && <button className="ph-btn ph-btn-secondary" disabled={busy} onClick={() => void run(() => api.del(`${base}/phone-system/users/${row.user}/link`))}>Unlink</button>}
        </div>
        <p className="ph-hint">Linking someone else, or unlinking, signs out every device on this line.</p>
      </section>
      <section className="pv-app-part" aria-label="Devices">
        <h3 className="pv-h3">Devices</h3>
        {devices.length === 0 ? <p className="ph-hint">No devices on this line.</p> : (
          <ul className="pv-plain">
            {devices.map((d) => (
              <li key={d.id} className="pv-app-device">
                <span><strong>{d.label || d.model || d.platform}</strong> <span className="ph-hint">{d.person_name ? `${d.person_name} · ` : ''}{d.enrolled_via === 'pairing' ? 'paired' : 'signed in'} · {d.last_seen_at ? `used ${ago(d.last_seen_at)}` : 'not used yet'}</span><RingHealth d={d} /></span>
                <button className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy} onClick={() => void run(() => api.del(`${base}/devices/${d.id}`))}>Sign out</button>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="pv-app-part" aria-label="Pair a phone">
        <h3 className="pv-h3">Pair a phone</h3>
        <p className="ph-hint">A one-time code puts this line on a phone with the PhotonVox app, without the person signing in there.</p>
        {waiting.map((c) => (
          <p key={c.id} className="pv-app-device">
            <span>A code starting <strong>{c.hint}</strong>, made by {c.created_by}, is waiting until {new Date(c.expires_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.</span>
            <button className="ph-btn ph-btn-secondary ph-btn-sm" disabled={busy} onClick={() => void cancel(c.id)}>Cancel code</button>
          </p>
        ))}
        {pairable ? <button className="ph-btn" disabled={busy} onClick={() => void pair()}>Pair a phone</button> : <p className="ph-hint">{NO_PAIRING}</p>}
      </section>
      <ErrorText>{error}</ErrorText>
    </Modal>
  )
}

/** What an expired code leaves in the panel's state: no code, no link (the view then says Expired). */
const scrubbed = (c: NewPairingCode | null): NewPairingCode | null => c && { id: c.id, code: '', payload: '', expires_at: c.expires_at, expires_in: 0 }

/** The code, once, for the admin who just made it: a QR code of the app's link (A3's PhotonVox app scans it), the code to type instead, how long
 *  it lasts, and a button to copy the link (to send it to the phone). Held in this component's state only (nothing is stored, nothing is
 *  requested), and gone when the code expires or the panel closes (`onExpire` lets the owner of the state drop it too). The countdown runs from the
 *  server's `expires_in` against this page's own timer, so an admin whose clock is off still sees a fresh code. Printing it prints this panel alone (`.pv-pair` in app.css). */
export function PairingCodeView({ code, onExpire }: { code: NewPairingCode; onExpire?: () => void }) {
  const [start] = useState(() => Date.now())
  const [now, setNow] = useState(start)
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null)
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  // An API from before `expires_in` sends only the time of day, which is right when this clock is.
  const left = (code.expires_in !== undefined ? start + code.expires_in * 1000 : new Date(code.expires_at).getTime()) - now
  const expired = left <= 0
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (expired) onExpire?.() }, [expired])
  // An API from before the app link existed sends only the web link, which the app also accepts (docs/A3-ANDROID.md).
  const link = code.app_link ?? code.payload
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link)
      setCopied('yes')
    } catch {
      setCopied('no')          // no clipboard (a page on plain http, or permission refused): the link is under "Links", ready to select
    }
  }
  if (expired) return <div className="pv-pair"><p role="alert"><StatusBadge tone="warning">Expired</StatusBadge> Make a new code.</p></div>
  return (
    <div className="pv-pair">
      <div className="pv-pair-grid">
        <figure className="pv-pair-qr">
          <QrCode text={link} label="QR code to scan with the PhotonVox app" />
          <figcaption className="ph-hint">Scan with the PhotonVox app</figcaption>
        </figure>
        <div className="pv-pair-text">
          <p className="pv-code-label"><strong>Enter this code in the app</strong> if you can’t scan. It works once.</p>
          <p className="pv-code" aria-label="Pairing code">{code.code}</p>
          <p role="timer" aria-live="off"><StatusBadge tone="info">Expires in {mmss(left)}</StatusBadge></p>
          <p className="pv-noprint">
            <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void copy()}>Copy link</button>
            <span className="ph-hint" role="status"> {copied === 'yes' ? 'Link copied.' : copied === 'no' ? 'Couldn’t copy. Select the link under “Links” instead.' : ''}</span>
          </p>
        </div>
      </div>
      <details className="pv-noprint pv-pair-links">
        <summary>Links</summary>
        <p className="ph-hint">Open on the phone with PhotonVox installed (the app link), or the web link:</p>
        <p className="pv-payload"><code>{link}</code></p>
        {link !== code.payload && <p className="pv-payload"><code>{code.payload}</code></p>}
      </details>
    </div>
  )
}
