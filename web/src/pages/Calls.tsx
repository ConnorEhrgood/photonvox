// Calls (docs/A1-PLAN.md §13.2, §13.3): the browser softphone. Your line and its status, the dialer (keypad and paste), every call in
// progress with its controls (mute, hold, keypad, transfer, park, hang up), call waiting and the consultation call of an attended transfer,
// and this session's recent calls (D20: no server history in A1). Emergency calls are placed at once, never delayed or confirmed.

import { useEffect, useState } from 'react'
import type { ActionResult } from '@photonvox/calling'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { DirectoryEntry } from '../api/types'
import { useCalling, type Calling } from '../calling/CallingProvider'
import { NOT_CALLABLE, NOT_LINKED, NO_LINES_HERE, endText, lineStateText, noticeText, showNumber, stateText, who } from '../calling/copy'
import { isAnswered, isEmergencyNumber, type DialOutcome, type LiveCall, type SessionView } from '../calling/hub'
import { LineStatus, PhaseBadge, SoundButton } from '../components/LineStatus'
import { ErrorText, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { useLoad, type Loaded } from '../lib/useLoad'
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
  const { current } = useTenant()
  const tid = current!.id
  const hub = calling?.hub
  useEffect(() => { hub?.refresh(tid) }, [hub, tid])
  const sessions = calling?.sessionsOf(tid) ?? []
  // The company's people (GET /me/directory): names for extensions, and the transfer picker's list. Only for a person with a line here.
  const people = sessions.length > 0
  const directory = useLoad(async () => (people ? api.get<{ people: DirectoryEntry[] }>(`/tenants/${tid}/me/directory`) : null), [api, tid, people])
  const names = Object.fromEntries((directory.data?.people ?? []).map((p) => [p.extension, p.name]))
  const live = (calling?.sessions.flatMap((s) => s.calls) ?? []).map((c) => named(c, names, tid))
  const now = useNow(live.length > 0)
  if (!calling) return <><PageHeader title="Calls" /><Loading what="calls" /></>
  const load = calling.lines[tid]
  const history = calling.sessions.flatMap((s) => s.history).sort((a, b) => (b.endedAt ?? 0) - (a.endedAt ?? 0)).slice(0, 50).map((c) => named(c, names, tid))
  const dialable = sessions.filter((s) => s.deviceId !== undefined && DIALABLE.has(s.phase))
  const lines = load?.status === 'ok' ? load.lines : []
  return (
    <>
      <PageHeader title="Calls">
        <SoundButton calling={calling} />
      </PageHeader>
      {live.some((c) => c.emergency) && (
        <div className="ph-banner ph-banner-error pv-emergency" role="alert"><strong>Emergency call</strong> in progress. Stay on the line.</div>
      )}
      {(!load || load.status === 'loading') && <Loading what="your line" />}
      {load?.status === 'none' && <div className="ph-empty"><p>{current!.source === 'partner' ? NO_LINES_HERE : NOT_LINKED}</p></div>}
      {load?.status === 'error' && <ErrorText>{load.error}</ErrorText>}
      {load?.status === 'ok' && lines.length === 0 && <div className="ph-empty"><p>{NOT_LINKED}</p></div>}
      {load?.status === 'ok' && lines.length > 0 && sessions.length === 0 && live.length === 0 && (
        <div className="ph-empty"><p>{lines.every((l) => l.state === lines[0].state) ? lineStateText(lines[0].state) : NOT_CALLABLE}</p></div>
      )}
      {(sessions.length > 0 || live.length > 0) && (
        <div className="pv-calls">
          <div className="pv-calls-main">
            {sessions.map((s) => <LineCard key={s.slot} s={s} />)}
            {live.map((c) => <CallCard key={c.id} c={c} calling={calling} now={now} directory={c.slot.startsWith(`${tid}:`) ? directory : NO_DIRECTORY} />)}
            {dialable.length > 0 && <Dialer sessions={dialable} calling={calling} />}
          </div>
          {(dialable.length > 0 || history.length > 0) && <Recent history={history} calling={calling} />}
        </div>
      )}
    </>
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
      {!ready && !emergency && <p className="ph-hint">You can call once this browser is available. A 911 call always goes through.</p>}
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
const NO_DIRECTORY: Directory = { data: null, error: null, loading: false, reload: async () => undefined }

function CallCard({ c, calling, now, directory }: { c: LiveCall; calling: Calling; now: number; directory: Directory }) {
  const hub = calling.hub
  const s = calling.sessions.find((x) => x.slot === c.slot) as SessionView
  const [keypad, setKeypad] = useState(false)
  const [transfer, setTransfer] = useState(false)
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
                {s.features.transfer && <button className="ph-btn ph-btn-secondary" onClick={() => setTransfer(true)}>Transfer</button>}
                {s.features.park && <button className="ph-btn ph-btn-secondary" onClick={() => act(hub.park(c.slot, id))}>Park</button>}
              </>
            )}
            {c.state !== 'ending' && <button className="ph-btn ph-btn-danger" onClick={() => act(hub.hangup(c.slot, id))}>Hang up</button>}
          </>
        )}
      </div>
      {keypad && <Keypad onKey={(k) => act(hub.dtmf(c.slot, id, k))} />}
      <ErrorText>{error}</ErrorText>
      {transfer && <TransferPicker c={c} s={s} calling={calling} people={directory} onClose={() => setTransfer(false)} />}
    </article>
  )
}

/** Transfer: a colleague from the company directory or a number; "Transfer now" (blind) or "Talk first" (attended). */
function TransferPicker({ c, s, calling, people, onClose }: { c: LiveCall; s: SessionView; calling: Calling; people: Directory; onClose: () => void }) {
  const [q, setQ] = useState('')
  const [to, setTo] = useState('')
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
              <span>{p.name}</span><span className="ph-hint">{p.extension}{p.site_name ? ` · ${p.site_name}` : ''}</span>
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
