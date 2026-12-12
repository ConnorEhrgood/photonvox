// The call banner (docs/A1-PLAN.md §13.2): through Layout's banner slot, on every page and at every size, so a call rings and can be
// answered wherever the person is. A ringing call shows Answer and Decline; a call in progress shows its time, Mute, Hang up and a link to
// Calls. The Calls page shows its own controls, so the banner keeps out of the way there.

import { useEffect, useState } from 'react'
import { Link, useMatch } from 'react-router-dom'
import type { ActionResult } from '@photonvox/calling'
import { useOrgPath } from '../auth/TenantContext'
import { useCalling, type Calling } from '../calling/CallingProvider'
import { SOUND, noticeText, showNumber, stateText, who } from '../calling/copy'
import { isAnswered, type LiveCall } from '../calling/hub'

/** Whether the banner has anything to show: a call, or sound to turn on (Layout leaves its banner slot empty otherwise). */
export function useCallBanner(): boolean {
  const calling = useCalling()
  const onCalls = useMatch('/org/:orgSlug/calls') !== null
  return shown(calling, onCalls)
}

const shown = (calling: Calling | null, onCalls: boolean): boolean =>
  calling !== null && !onCalls && (calling.soundLocked || calling.sessions.some((s) => s.calls.length > 0))

/** Layout shows it only when useCallBanner() says there is something to show. */
export function CallBanner({ calling }: { calling: Calling }) {
  const at = useOrgPath()
  const live = calling.sessions.flatMap((s) => s.calls)
  const [now, setNow] = useState(() => Date.now())
  const ticking = live.length > 0
  useEffect(() => {
    if (!ticking) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [ticking])
  const [error, setError] = useState<string | null>(null)
  const hub = calling.hub
  const act = (r: ActionResult) => setError(r.ok ? null : 'That didn’t work. Open Calls to see the call.')
  const row = (c: LiveCall) => (
    <div key={c.id} className={`ph-banner ${c.emergency ? 'ph-banner-error' : c.state === 'ringing_in' ? 'ph-banner-info' : 'ph-banner-ok'} pv-callbar`}
      role={c.state === 'ringing_in' || c.emergency ? 'alert' : 'status'}>
      <div className="pv-callbar-text">
        {c.emergency && <strong>Emergency call. </strong>}
        <strong>{c.state === 'ringing_in' ? `Incoming call from ${who(c)}` : who(c)}</strong>
        {c.remote.name && <span className="ph-hint"> {showNumber(c.remote.number)}</span>}
        {c.state !== 'ringing_in' && <span> · {stateText(c, now)}{c.muted && ' · Muted'}</span>}
        {c.noMicrophone && <span className="pv-callbar-note">{noticeText({ code: 'no_microphone' })}</span>}
        {c.state === 'dialing' && c.notice?.code === 'emergency_no_line' && <span className="pv-callbar-note">{noticeText(c.notice)}</span>}
      </div>
      <div className="ph-actions">
        {c.state === 'ringing_in' ? (
          <>
            <button className="ph-btn ph-btn-sm" onClick={() => act(hub.answer(c.slot, c.id))}>Answer</button>
            <button className="ph-btn ph-btn-danger ph-btn-sm" onClick={() => act(hub.decline(c.slot, c.id))}>Decline</button>
          </>
        ) : (
          <>
            {isAnswered(c) && <button className="ph-btn ph-btn-secondary ph-btn-sm" aria-pressed={c.muted} onClick={() => act(hub.mute(c.slot, c.id, !c.muted))}>{c.muted ? 'Unmute' : 'Mute'}</button>}
            {c.state !== 'ending' && <button className="ph-btn ph-btn-danger ph-btn-sm" onClick={() => act(hub.hangup(c.slot, c.id))}>Hang up</button>}
            <Link className="ph-btn ph-btn-ghost ph-btn-sm" to={at('/calls')}>Calls</Link>
          </>
        )}
      </div>
    </div>
  )
  return (
    <div className="pv-callbars">
      {live.map(row)}
      {calling.soundLocked && live.length === 0 && (
        <div className="ph-banner ph-banner-info pv-callbar" role="status">
          <div className="pv-callbar-text">Calls can ring in this browser, but the browser keeps their sound off until you click.</div>
          <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => hub.unlockSound()}>{SOUND}</button>
        </div>
      )}
      {error && <p className="ph-error" role="alert">{error}</p>}
    </div>
  )
}
