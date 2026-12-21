import type { PhoneRow, Sources } from '../api/monitor'
import type { Dashboard } from '../api/types'
import { plural, timeIn, whenIn } from '../lib/format'
import { Meter } from './ui'

/** How often the Dashboard and a site's status ask again (the API caches ten seconds, so a wall of open dashboards asks the engine once;
 *  the monitor reads each phone system every 15 s). */
export const REFRESH_MS = 10_000

/** "since 3:02 PM", or "since yesterday 6:28 PM", in the site's time zone. */
export const sinceIn = (iso: string, tz?: string) => `since ${whenIn(iso, tz)}`

/** One offline phone: who, since when, and the rules' words for why (the phone, the site, Photon's engine). */
export function offlineLine(o: PhoneRow, tz?: string) {
  return (
    <>
      <strong>{o.name}</strong> ({o.extension}){o.kind === 'door' ? ' door station' : ''}{o.since ? `, offline ${sinceIn(o.since, tz)}` : ', offline'}
      <br /><span className="ph-hint">{o.words}</span>
    </>
  )
}

const GDMS: Partial<Record<Sources['gdms']['state'], string>> = {
  not_connected: 'not connected yet', connected: 'connected (each phone’s status is on the Phones page)',
}

/** Where the status comes from: the phone system (through PhotonVox's monitor) and, from Step 4, Grandstream's GDMS, which reads "not
 *  connected yet" until then, never as a failure (STEP5-PLAN §3.6), and "connected" once Photon's GDMS account is (the monitor does not
 *  read it yet). */
function fromWords(sources: Sources | undefined, tz?: string): string | null {
  if (!sources) return null
  const read = sources.engine.as_of && sources.engine.state === 'ok' ? `, read ${timeIn(sources.engine.as_of, tz)}` : ''
  return `From the phone system${read} · Grandstream GDMS: ${GDMS[sources.gdms.state] ?? sources.gdms.state}`
}

/** The same line for the cards that show only a state. */
function From({ sources, tz }: { sources?: Sources; tz?: string }) {
  const words = fromWords(sources, tz)
  return words ? <p className="ph-hint pv-dash-from">{words}</p> : null
}

/** The Dashboard's Phones card (STEP5-PLAN §3.12), from what the monitor stored: "6 of 7 phones online", each offline phone with since
 *  when and why, a site that lost its connection as one sentence, phones being checked with the rules' words for why (§3.1: "The phone
 *  engine restarted; phones are reconnecting."; never offline, never red), extensions no phone has used yet (never "offline"), the
 *  PhotonVox app counted on its own, and where the engine doesn't ping that a pulled cable shows late; or, when the status can't be shown
 *  (not read yet, stale, the engine down, PhotonVox blind), that sentence alone. */
export function PhonesCard({ data }: { data: Dashboard }) {
  const p = data.phones
  const tz = data.timezone
  if (!p) {
    return (
      <div className="ph-card pv-dash-card pv-dash-phones">
        <div className="pv-dash-big pv-dash-small"><b>—</b><span>phones online</span></div>
        <p className="ph-hint">Not available yet.</p>
      </div>
    )
  }
  if (p.state !== 'ok' || p.online === null) {
    return (
      <div className={`ph-card pv-dash-card pv-dash-phones ph-edge ph-edge-${p.state === 'engine_down' ? 'error' : 'info'}`}>
        <div className="pv-dash-big pv-dash-small"><b>—</b><span>phones online</span></div>
        <p className="pv-dash-words">{p.words}{p.since && <span className="ph-hint"> ({sinceIn(p.since, tz)})</span>}</p>
        <From sources={data.sources} tz={tz} />
      </div>
    )
  }
  const outages = p.sites.filter((s) => s.outage)
  const offline = p.offline.filter((o) => !o.folded)
  const checking = p.unknown ?? 0
  const all = p.total > 0 && p.online === p.total
  // The color says what is known: phones being checked never count against it (no customer is alarmed while the rules hold them).
  const tone = outages.length ? 'error' : p.offline.length === 0 ? (checking ? 'info' : 'ok')
    : p.online / Math.max(1, p.total - checking) >= 0.8 ? 'warning' : 'error'
  const counted = !(checking && p.online === 0)          // not one phone known online: no "0 of N", which reads as an outage
  const notes = [
    p.unverified_words,
    [p.no_phone > 0 && `${plural(p.no_phone, 'extension')} without a phone${p.app_only ? ` (${p.app_only} ${p.app_only === 1 ? 'uses' : 'use'} only the PhotonVox app)` : ''}`,
      p.apps > 0 && `${plural(p.apps, 'PhotonVox app')} connected, not counted as phones`,
      p.not_monitored > 0 && `${plural(p.not_monitored, 'extension')} not monitored`].filter(Boolean).join(' · '),
    fromWords(data.sources, tz),
  ].filter((n): n is string => !!n)
  return (
    <div className="ph-card pv-dash-card pv-dash-phones">
      <div className="pv-dash-big pv-dash-small"><b>{counted ? `${p.online} of ${p.total}` : '—'}</b><span>phones online</span></div>
      {p.total > 0 && counted && <Meter value={p.online} max={p.total} tone={tone} label={`${p.online} of ${p.total} phones online`} />}
      {p.checking && <p className="pv-dash-words">{p.checking.words}{p.checking.since && <span className="ph-hint"> ({sinceIn(p.checking.since, tz)})</span>}</p>}
      {outages.map((s) => (
        <p key={s.id} className="pv-dash-words pv-dash-outage">{s.words}{s.since && <span className="ph-hint"> ({sinceIn(s.since, tz)})</span>}</p>
      ))}
      {offline.length > 0 && (
        <ul className="pv-plain pv-dash-offline" aria-label="Phones offline">
          {offline.slice(0, 6).map((o) => <li key={o.id}>{offlineLine(o, tz)}</li>)}
          {offline.length > 6 && <li className="ph-hint">and {offline.length - 6} more</li>}
        </ul>
      )}
      {checking ? <p className="ph-hint">{plural(checking, 'phone')} being checked.</p> : null}
      {all && <p className="ph-hint">{p.unverified === p.online ? 'Every phone is registered.' : 'Every phone is connected.'}</p>}
      {p.total === 0 && <p className="ph-hint">No phone has connected yet.</p>}
      {/* The longer notes sit behind one line so the card stays short and the page's useful rows stay near the top. */}
      {notes.length > 0 && (
        <details className="pv-dash-notes">
          <summary className="ph-hint">More about these phones</summary>
          {notes.map((n) => <p key={n} className="ph-hint">{n}</p>)}
        </details>
      )}
    </div>
  )
}
