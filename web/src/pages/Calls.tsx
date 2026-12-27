// Calls (docs/A1-PLAN.md §13.2, §13.3): the browser softphone. Your line and its status, the dialer (keypad and paste), every call in
// progress with its controls (mute, hold, keypad, transfer, park, hang up), call waiting and the consultation call of an attended transfer,
// this session's recent calls (D20: no server history in A1), and (P11) the People list: colleagues' states while the page is open, a click
// to call or transfer, and the calls parked on the phone system for pickup. Emergency calls are placed at once, never delayed or confirmed.

import { useEffect, useState } from 'react'
import type { ActionResult, PresenceState, PresenceView } from '@photonvox/calling'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { DirectoryEntry } from '../api/types'
import { useCalling, type Calling } from '../calling/CallingProvider'
import {
  LINE_CHECK_FAILED, MIC_MISSING_911, NOT_LINKED, NOT_LINKED_ADMIN, NOT_OFFERED, NOT_READY_911, NO_LINES_HERE, PRESENCE, PRESENCE_STALE, PRESENCE_UNAVAILABLE, PRESENCE_WAITING, ago, endText, lineStateText, noticeText, showNumber,
  stateText, who,
} from '../calling/copy'
import { isAnswered, isEmergencyNumber, type DialOutcome, type LiveCall, type SessionView } from '../calling/hub'
import { LineStatus, PhaseBadge, SoundButton } from '../components/LineStatus'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { useLoad, type Loaded } from '../lib/useLoad'
import { Icon } from '../shell/icons'
import { ringLabel } from './Users'

/** How long a passing notice (a failed hold, a park's slot) stays on its call. */
export const NOTICE_MS = 8000
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#']
/** Sessions that can place a call (911 at least): every one with a device in this browser. */
const DIALABLE = new Set(['available', 'connecting', 'reconnecting', 'offline', 'line_unavailable', 'mic_denied', 'other_tab', 'not_recognized'])

const DIAL_TEXT: Record<Exclude<DialOutcome, { ok: true }>['why'], string> = {
  invalid: 'Enter a number or extension to call.',
  not_available: 'Calls aren’t available in this browser right now.',
  emergency_unavailable: 'This browser can’t place the call. Call 911 from another phone now.',
  too_many: 'You’re on as many calls as your line allows. End one first.',
  not_supported: 'The phone system doesn’t offer that yet.',
  unknown_call: 'That call has already ended.',
  not_allowed: 'That can’t be done on this call now.',
  offline: 'This browser isn’t connected to the phone system.',
}
const actionText = (r: ActionResult): string | null => (r.ok ? null : DIAL_TEXT[r.reason])

/** Re-renders every second while a call is up, for its timer and to let passing notices go. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [running])
  return running ? now : Date.now()
}

/**
 * The other party by name: their caller ID's name, else the number. A call this person made on one of this organization's lines to one of
 * its extensions is named from its directory. An incoming call never is: its number is the caller's claim, and an outside caller can send
 * an extension's number (the gateway does not say which calls are internal).
 */
const named = (c: LiveCall, names: Record<string, string>, tid: string): LiveCall =>
  c.remote.name || c.direction !== 'out' || !c.slot.startsWith(`${tid}:`) || !names[c.remote.number] ? c : { ...c, remote: { ...c.remote, name: names[c.remote.number] } }

export function CallsPage() {
  const calling = useCalling()
  const { api } = useAuth()
  const { current, can } = useTenant()
  const tid = current!.id
  const hub = calling?.hub
  useEffect(() => { hub?.refresh(tid) }, [hub, tid])
  // Colleagues' states while this page is open (P11): the gateway polls the engine only while someone watches.
  useEffect(() => hub?.watchPresence(tid), [hub, tid])
  const [picker, setPicker] = useState<{ call: string; to?: string } | null>(null)
  const sessions = calling?.sessionsOf(tid) ?? []
  // The company's people (GET /me/directory): names for extensions, and the transfer picker's list. Only for a person with a line here.
  const hasLine = sessions.length > 0
  const directory = useLoad(async () => (hasLine ? api.get<{ people: DirectoryEntry[] }>(`/tenants/${tid}/me/directory`) : null), [api, tid, hasLine])
  const names = Object.fromEntries((directory.data?.people ?? []).map((p) => [p.extension, p.name]))
  const live = (calling?.sessions.flatMap((s) => s.calls) ?? []).map((c) => named(c, names, tid))
  const now = useNow(live.length > 0)
  if (!calling) return <><PageHeader title="Calls" /><Loading what="calls" /></>
  const load = calling.lines[tid]
  const history = calling.sessions.flatMap((s) => s.history).sort((a, b) => (b.endedAt ?? 0) - (a.endedAt ?? 0)).slice(0, 50).map((c) => named(c, names, tid))
  const dialable = sessions.filter((s) => s.deviceId !== undefined && DIALABLE.has(s.phase))
  const lines = load?.status === 'ok' ? load.lines : []
  // Lines that cannot be used from the browser now, each with its own reason (the ones that can have a card of their own below).
  const busy = sessions.length > 0 || live.length > 0       // a call or a line in use: no banner about the line above it
  const unusable = lines.filter((l) => !(l.state === 'ready' && l.device_url))
  const presence = sessions.find((s) => s.presence !== undefined && s.features.presence)?.presence
  const pickerCall = picker && live.find((c) => c.id === picker.call)
  const people = directory.data?.people ?? []
  return (
    <>
      <PageHeader title="Calls">
        <SoundButton calling={calling} />
      </PageHeader>
      {live.some((c) => c.emergency) && (
        <div className="ph-banner ph-banner-error pv-emergency" role="alert"><strong>Emergency call</strong> in progress.{!live.some((c) => c.emergency && c.noMicrophone) && ' Stay on the line.'}</div>
      )}
      {(!load || load.status === 'loading') && <Loading what="your line" />}
      {load?.status === 'none' && <div className="ph-empty"><p>{current!.source === 'partner' ? NO_LINES_HERE : NOT_LINKED}</p></div>}
      {load?.status === 'error' && (
        <div className="ph-empty">
          <p>{LINE_CHECK_FAILED}</p>
          <button type="button" className="ph-btn ph-btn-secondary" onClick={() => hub?.refresh(tid)}>Try again</button>
        </div>
      )}
      {load?.status === 'ok' && !load.gateway && !busy && <div className="ph-empty"><p>{NOT_OFFERED}</p></div>}
      {load?.status === 'ok' && load.gateway && lines.length === 0 && !busy && <div className="ph-empty"><p>{can('vox.phone.enroll') ? NOT_LINKED_ADMIN : NOT_LINKED}</p></div>}
      {load?.status === 'ok' && load.gateway && unusable.length > 0 && (
        <div className="ph-empty">
          {unusable.map((l) => (
            <p key={l.user}>{lines.length > 1 && l.name && <strong>{l.name}{l.extension ? ` (${l.extension})` : ''}: </strong>}{lineStateText(l.state)}</p>
          ))}
        </div>
      )}
      {(sessions.length > 0 || live.length > 0) && (
        <div className="pv-calls">
          <div className="pv-calls-main">
            {sessions.map((s) => <LineCard key={s.slot} s={s} />)}
            {live.map((c) => <CallCard key={c.id} c={c} calling={calling} now={now} onTransfer={() => setPicker({ call: c.id })} />)}
            {dialable.length > 0 && <Dialer sessions={dialable} calling={calling} />}
          </div>
          <div className="pv-calls-side">
            {presence && <Parked presence={presence} sessions={sessions} calling={calling} now={now} />}
            {dialable.length > 0 && people.length > 0 && (
              <People people={people} sessions={sessions} presence={presence} calling={calling} live={live} tid={tid}
                onTransfer={(call, to) => setPicker({ call, to })} />
            )}
            {(dialable.length > 0 || history.length > 0) && <Recent history={history} calling={calling} />}
          </div>
        </div>
      )}
      {pickerCall && (
        <TransferPicker key={pickerCall.id} c={pickerCall} s={calling.sessions.find((x) => x.slot === pickerCall.slot) as SessionView} calling={calling}
          people={pickerCall.slot.startsWith(`${tid}:`) ? directory : NO_DIRECTORY} presence={presence} initial={picker?.to} onClose={() => setPicker(null)} />
      )}
    </>
  )
}

/** A colleague's state: its word beside its icon in a badge (never color alone). `lastKnown` (the gateway's states are stale, P6c):
 * plain, with no tone, since a color would say it is current, and "last known" for a screen reader (the list's note says it for
 * everyone). */
function PresenceBadge({ state, lastKnown = false }: { state: PresenceState['state']; lastKnown?: boolean }) {
  const p = PRESENCE[state]
  if (lastKnown) {
    return <span className="ph-badge pv-presence pv-presence-stale"><Icon name={p.icon} size={14} />{p.text}<span className="ph-sr-only">, last known</span></span>
  }
  return <span className={`ph-badge${p.tone ? ` ph-badge-${p.tone}` : ''} pv-presence`}><Icon name={p.icon} size={14} />{p.text}</span>
}

/** The states to show while the gateway says them (live) or says they are the last known (stale), and whether they are. */
function shownStates(presence: PresenceView | undefined): { states?: PresenceView['states']; lastKnown: boolean } {
  if (presence?.status === 'live') return { states: presence.states, lastKnown: false }
  if (presence?.status === 'stale') return { states: presence.states, lastKnown: true }
  return { lastKnown: false }
}

/** The answered call a click on a colleague transfers, on one of this organization's lines: one that may be transferred now. */
function transferable(live: LiveCall[], sessions: SessionView[]): LiveCall | undefined {
  return live.find((c) => {
    const s = sessions.find((x) => x.slot === c.slot)
    return s?.features.transfer && c.state === 'active' && !c.emergency && !c.controlLost && c.consultFor === undefined
      && !live.some((x) => x.consultFor === c.id)
  })
}

/**
 * People (P11, §13.3): the company's people with each one's state as text and icon, while the gateway says it. A click calls them, or,
 * while a call is up here, opens the transfer for it with them picked. Your own lines are left out.
 */
function People({ people, sessions, presence, calling, live, tid, onTransfer }: {
  people: DirectoryEntry[]; sessions: SessionView[]; presence: PresenceView | undefined; calling: Calling; live: LiveCall[]; tid: string
  onTransfer: (call: string, to: string) => void
}) {
  const [q, setQ] = useState('')
  const [error, setError] = useState<string | null>(null)
  const own = new Set(sessions.map((s) => s.line.extension))
  const term = q.trim().toLowerCase()
  const list = people.filter((p) => !own.has(p.extension)).filter((p) => !term || p.name.toLowerCase().includes(term) || p.extension.startsWith(term))
  const from = sessions.find((s) => s.phase === 'available')
  const call = transferable(live, sessions.filter((s) => s.tenantId === tid))
  const { states, lastKnown } = shownStates(presence)
  return (
    <section className="ph-card pv-people" aria-label="People">
      <h2 className="pv-h">People</h2>
      {presence?.status === 'waiting' && Object.keys(presence.states).length === 0 && <p className="ph-hint">{PRESENCE_WAITING}</p>}
      {lastKnown && <p className="ph-hint">{PRESENCE_STALE}</p>}
      {presence && (presence.status === 'unavailable' || (presence.status === 'waiting' && Object.keys(presence.states).length > 0)) && (
        <p className="ph-hint">{PRESENCE_UNAVAILABLE}</p>
      )}
      {people.length > 12 && (
        <input className="ph-input pv-people-find" aria-label="Find a person" placeholder="Find a person" autoComplete="off" value={q}
          onChange={(e) => setQ(e.target.value)} />
      )}
      <ul className="pv-people-list">
        {list.map((p) => (
          <li key={p.user}>
            <div className="pv-people-who">
              <strong>{p.name}</strong>
              <span className="ph-hint">{p.extension}{p.site_name ? ` · ${p.site_name}` : ''}</span>
            </div>
            <div className="pv-people-act">
              {states && <PresenceBadge state={states[p.extension]?.state ?? 'offline'} lastKnown={lastKnown} />}
              {call ? (
                <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Transfer to ${p.name}`} onClick={() => onTransfer(call.id, p.extension)}>Transfer</button>
              ) : (
                <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Call ${p.name}`} disabled={!from} onClick={() => {
                  const d = calling.hub.dial((from as SessionView).slot, p.extension)
                  setError(d.ok ? null : DIAL_TEXT[d.why])
                }}>Call</button>
              )}
            </div>
          </li>
        ))}
      </ul>
      {list.length === 0 && <p className="ph-hint">No one matches.</p>}
      <ErrorText>{error}</ErrorText>
    </section>
  )
}

/**
 * The calls parked on the phone system (P11), each with Pick up while a line here can take it. Shown only while there are some, and only
 * while the gateway says them (live): a slot that emptied meanwhile would park the caller who dials it, so stale ones are not offered.
 */
function Parked({ presence, sessions, calling, now }: { presence: PresenceView; sessions: SessionView[]; calling: Calling; now: number }) {
  const [error, setError] = useState<string | null>(null)
  const from = sessions.find((s) => s.phase === 'available' && s.features.park)
  if (presence.status !== 'live' || presence.parked.length === 0) return null
  return (
    <section className="ph-card pv-parked" aria-label="Parked calls">
      <h2 className="pv-h">Parked calls</h2>
      <ul className="pv-people-list">
        {presence.parked.map((p) => (
          <li key={p.slot}>
            <div className="pv-people-who">
              <strong>Parked in {p.slot}</strong>
              <span className="ph-hint">{ago(p.since, now)}</span>
            </div>
            <button className="ph-btn ph-btn-sm" aria-label={`Pick up the call parked in ${p.slot}`} disabled={!from} onClick={() => {
              const d = calling.hub.pickup((from as SessionView).slot, p.slot)
              setError(d.ok ? null : DIAL_TEXT[d.why])
            }}>Pick up</button>
          </li>
        ))}
      </ul>
      <ErrorText>{error}</ErrorText>
    </section>
  )
}

function LineCard({ s }: { s: SessionView }) {
  const healthy = s.phase === 'available'
  return (
    <section className="ph-card pv-line" aria-label={`Line ${s.line.extension ?? ''}`}>
      <div className="pv-line-head">
        <div><strong>{s.line.name}</strong> <span className="ph-hint">Extension {s.line.extension}</span></div>
        <PhaseBadge s={s} />
      </div>
      {healthy ? <p className="ph-hint pv-line-ring">Calls ring: {ringLabel(s.line.ring).toLowerCase()}</p> : <LineStatus s={s} />}
    </section>
  )
}

function Dialer({ sessions, calling }: { sessions: SessionView[]; calling: Calling }) {
  const [number, setNumber] = useState('')
  const [from, setFrom] = useState(sessions[0].slot)
  const [error, setError] = useState<string | null>(null)
  const s = sessions.find((x) => x.slot === from) ?? sessions[0]
  const emergency = isEmergencyNumber(number)
  const ready = s.phase === 'available'
  const call = () => {
    const d = calling.hub.dial(s.slot, number)
    if (d.ok) {
      setNumber('')
      setError(null)
    } else setError(DIAL_TEXT[d.why])
  }
  return (
    <form className="ph-card pv-dialer" aria-label="Dial" onSubmit={(e) => { e.preventDefault(); call() }}>
      {sessions.length > 1 && (
        <div className="ph-field">
          <label htmlFor="pv-from">Call from</label>
          <select id="pv-from" className="ph-input" value={s.slot} onChange={(e) => setFrom(e.target.value)}>
            {sessions.map((x) => <option key={x.slot} value={x.slot}>{x.line.name} ({x.line.extension})</option>)}
          </select>
        </div>
      )}
      <input className="ph-input pv-number" aria-label="Number to call" inputMode="tel" autoComplete="off" placeholder="Number or extension"
        value={number} onChange={(e) => { setNumber(e.target.value); setError(null) }} />
      <Keypad onKey={(k) => setNumber((n) => n + k)} />
      <div className="pv-dial-actions">
        <button type="submit" className={`ph-btn${emergency ? ' ph-btn-danger' : ''}`} disabled={!number.trim() || (!emergency && !ready)}>
          {emergency ? 'Call 911' : 'Call'}
        </button>
        <button type="button" className="ph-btn ph-btn-ghost" disabled={!number} onClick={() => setNumber((n) => n.slice(0, -1))}>Delete</button>
      </div>
      <ErrorText>{error}</ErrorText>
      {!ready && !emergency && <p className="ph-hint">You can call once this browser is available. {s.phase === 'mic_denied' ? MIC_MISSING_911 : NOT_READY_911}</p>}
    </form>
  )
}

function Keypad({ onKey }: { onKey: (k: string) => void }) {
  return (
    <div className="pv-keypad" role="group" aria-label="Keypad">
      {KEYS.map((k) => <button key={k} type="button" className="ph-btn ph-btn-secondary" onClick={() => onKey(k)}>{k}</button>)}
    </div>
  )
}

type Directory = Loaded<{ people: DirectoryEntry[] } | null>
/** A call on another organization's line (a person linked in two) transfers by number only: this page has this organization's people. */
const NO_DIRECTORY: Directory = { data: null, error: null, loading: false, reload: async () => undefined, read: async () => null }

function CallCard({ c, calling, now, onTransfer }: { c: LiveCall; calling: Calling; now: number; onTransfer: () => void }) {
  const hub = calling.hub
  const s = calling.sessions.find((x) => x.slot === c.slot) as SessionView
  const [keypad, setKeypad] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const act = (r: ActionResult) => setError(actionText(r))
  const id = c.id
  const passing = c.notice && c.noticeAt !== undefined && now - c.noticeAt < NOTICE_MS
  const waiting = c.state === 'dialing' && (c.notice?.code === 'emergency_waiting' || c.notice?.code === 'emergency_no_line')
  const notice = c.notice && (waiting || (passing && !['no_microphone', 'control_lost', 'call_failed', 'media_failed'].includes(c.notice.code))) ? noticeText(c.notice) : null
  const control = !c.controlLost
  const answered = c.state === 'active' || c.state === 'held'
  const consulting = s.calls.some((x) => x.consultFor === id)
  return (
    <article className={`ph-card pv-call${c.emergency ? ' pv-call-emergency' : ''}`} aria-label={`Call with ${who(c)}`}>
      {c.emergency && <p className="pv-call-flag"><StatusBadge tone="error">Emergency call</StatusBadge></p>}
      <div className="pv-call-head">
        <div className="pv-call-who">
          <strong>{who(c)}</strong>
          {c.remote.name && <span className="ph-hint">{showNumber(c.remote.number)}</span>}
          {c.consultFor && <span className="ph-hint">Talking first, before a transfer</span>}
          {consulting && <span className="ph-hint">On hold for a transfer</span>}
        </div>
        <span className="pv-call-state" role="status">{stateText(c, now)}{c.muted && ' · Muted'}</span>
      </div>
      {c.noMicrophone && <p className="ph-error">{noticeText({ code: 'no_microphone' })}</p>}
      {c.controlLost && <p className="ph-hint">{noticeText({ code: 'control_lost' })}</p>}
      {notice && <p className={c.emergency ? 'ph-error' : 'ph-hint'}>{notice}</p>}
      <div className="pv-call-actions">
        {c.state === 'ringing_in' ? (
          <>
            <button className="ph-btn" onClick={() => act(hub.answer(c.slot, id))}>Answer</button>
            <button className="ph-btn ph-btn-danger" onClick={() => act(hub.decline(c.slot, id))}>Decline</button>
          </>
        ) : (
          <>
            {isAnswered(c) && <button className="ph-btn ph-btn-secondary" aria-pressed={c.muted} onClick={() => act(hub.mute(c.slot, id, !c.muted))}>{c.muted ? 'Unmute' : 'Mute'}</button>}
            {control && s.features.hold && c.state === 'active' && !c.emergency && <button className="ph-btn ph-btn-secondary" onClick={() => act(hub.hold(c.slot, id))}>Hold</button>}
            {control && s.features.hold && c.state === 'held' && <button className="ph-btn ph-btn-secondary" onClick={() => act(hub.resume(c.slot, id))}>Resume</button>}
            {(c.state === 'active' || c.state === 'early') && <button className="ph-btn ph-btn-secondary" aria-expanded={keypad} onClick={() => setKeypad(!keypad)}>Keypad</button>}
            {c.consultFor !== undefined ? (
              <>
                {isAnswered(c) && <button className="ph-btn" onClick={() => act(hub.completeConsult(c.slot, id))}>Complete transfer</button>}
                <button className="ph-btn ph-btn-secondary" onClick={() => act(hub.cancelConsult(c.slot, id))}>Cancel transfer</button>
              </>
            ) : control && answered && !c.emergency && !consulting && (
              <>
                {s.features.transfer && <button className="ph-btn ph-btn-secondary" onClick={onTransfer}>Transfer</button>}
                {s.features.park && <button className="ph-btn ph-btn-secondary" onClick={() => act(hub.park(c.slot, id))}>Park</button>}
              </>
            )}
            {c.state !== 'ending' && <button className="ph-btn ph-btn-danger" onClick={() => act(hub.hangup(c.slot, id))}>Hang up</button>}
          </>
        )}
      </div>
      {keypad && <Keypad onKey={(k) => act(hub.dtmf(c.slot, id, k))} />}
      <ErrorText>{error}</ErrorText>
    </article>
  )
}

/**
 * Transfer: a colleague from the company directory (with their state, while the People list watches it) or a number; "Transfer now"
 * (blind) or "Talk first" (attended). `initial`: a colleague picked already (a click on the People list).
 */
function TransferPicker({ c, s, calling, people, presence, initial, onClose }: {
  c: LiveCall; s: SessionView; calling: Calling; people: Directory; presence: PresenceView | undefined; initial?: string; onClose: () => void
}) {
  const [q, setQ] = useState('')
  const [to, setTo] = useState(initial ?? '')
  const { states, lastKnown } = shownStates(presence)
  const [error, setError] = useState<string | null>(null)
  const term = q.trim().toLowerCase()
  const list = (people.data?.people ?? []).filter((p) => p.extension !== s.line.extension)
    .filter((p) => !term || p.name.toLowerCase().includes(term) || p.extension.startsWith(term))
  const target = to || q.replace(/[^0-9*#+]/g, '')
  const go = (r: ActionResult | DialOutcome) => {
    if (r.ok) return onClose()
    setError('why' in r ? DIAL_TEXT[r.why] : actionText(r))
  }
  return (
    <Modal title={`Transfer ${who(c)}`} onClose={onClose}>
      <div className="ph-field">
        <label htmlFor="pv-transfer-q">Name, extension or number</label>
        <input id="pv-transfer-q" className="ph-input" autoComplete="off" value={q} onChange={(e) => { setQ(e.target.value); setTo('') }} />
      </div>
      <ErrorText>{people.error}</ErrorText>
      {people.loading && !people.data && <Loading what="the directory" />}
      <ul className="pv-pick" aria-label="People">
        {list.slice(0, 50).map((p) => (
          <li key={p.user}>
            <button type="button" className={`pv-pick-item${to === p.extension ? ' pv-picked' : ''}`} aria-pressed={to === p.extension} onClick={() => setTo(p.extension)}>
              <span>{p.name}</span>
              <span className="pv-pick-meta">
                {states && <PresenceBadge state={states[p.extension]?.state ?? 'offline'} lastKnown={lastKnown} />}
                <span className="ph-hint">{p.extension}{p.site_name ? ` · ${p.site_name}` : ''}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <ErrorText>{error}</ErrorText>
      <div className="ph-modal-footer">
        <button className="ph-btn ph-btn-secondary" disabled={!target} onClick={() => go(calling.hub.consult(c.slot, c.id, target))}>Talk first</button>
        <button className="ph-btn" disabled={!target} onClick={() => go(calling.hub.transfer(c.slot, c.id, target))}>Transfer now</button>
      </div>
    </Modal>
  )
}

/**
 * Recent calls, with "Call back" from the line the call was on, while that line is available here. Never for an emergency call: 911 is
 * placed from the dialer only, never by a click on a past call.
 */
function Recent({ history, calling }: { history: LiveCall[]; calling: Calling }) {
  const [error, setError] = useState<string | null>(null)
  const back = (c: LiveCall): boolean =>
    !c.emergency && /^\+?[0-9*#]+$/.test(c.remote.number) && !isEmergencyNumber(c.remote.number)
    && calling.sessions.some((s) => s.slot === c.slot && s.phase === 'available')
  return (
    <section className="ph-card pv-recent" aria-label="Recent calls">
      <h2 className="pv-h">Recent calls</h2>
      <p className="ph-hint">Calls made and taken in this browser since the page opened.</p>
      {history.length === 0 ? <p className="ph-hint">None yet.</p> : (
        <ul className="pv-recent-list">
          {history.map((c) => (
            <li key={c.id}>
              <div className="pv-recent-who">
                <strong>{who(c)}</strong>
                <span className="ph-hint">{c.direction === 'in' ? 'Incoming' : 'Outgoing'} · {new Date(c.startedAt).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })} · {endText(c)}</span>
              </div>
              {back(c) && (
                <button className="ph-btn ph-btn-ghost ph-btn-sm" aria-label={`Call ${who(c)} back`} onClick={() => {
                  const d = calling.hub.dial(c.slot, c.remote.number)
                  setError(d.ok ? null : DIAL_TEXT[d.why])
                }}>Call back</button>
              )}
            </li>
          ))}
        </ul>
      )}
      <ErrorText>{error}</ErrorText>
    </section>
  )
}
