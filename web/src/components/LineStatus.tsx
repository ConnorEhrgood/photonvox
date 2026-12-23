// One line in this browser (docs/A1-PLAN.md §13.3): its status as a badge with a word, what it means, and the one thing to do about it
// (turn calls on, use here, set up again, allow the microphone, reload). Used by the Calls and My phone pages.

import { useState } from 'react'
import { useCalling, type Calling } from '../calling/CallingProvider'
import { BADGE, LINE_REASON, MIC_BLOCKED, PHASE_TEXT, SETUP, SOUND, micHelp, setupMore } from '../calling/copy'
import type { SessionView } from '../calling/hub'
import { EMERGENCY_NOTICE_VERSION } from '../calling/notice911'
import { Notice911 } from './Notice911'
import { ErrorText, StatusBadge } from './ui'

export function PhaseBadge({ s }: { s: SessionView }) {
  const [tone, word] = BADGE[s.phase]
  return <StatusBadge tone={tone}>{word}</StatusBadge>
}

/** "Allow the microphone": how, in this browser, and a button to ask again. */
export function MicBlocked({ calling }: { calling: Calling }) {
  return (
    <div className="pv-mic" role="note">
      <p><strong>{MIC_BLOCKED}</strong></p>
      <p>{micHelp(calling.hub.browser)}</p>
      <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void calling.hub.askMicrophone()}>Try again</button>
    </div>
  )
}

/** What the person can see and do about one line in this browser. */
export function LineStatus({ s }: { s: SessionView }) {
  const calling = useCalling() as Calling
  const [busy, setBusy] = useState(false)
  const [read, setRead] = useState(false)          // the 911 notice, before calls are turned on for the first time
  const hub = calling.hub
  const run = (f: () => Promise<void>) => {
    setBusy(true)
    void f().finally(() => setBusy(false))
  }
  const text = s.phase === 'line_unavailable' && s.gatewayLine?.state === 'unavailable' ? LINE_REASON[s.gatewayLine.reason] : PHASE_TEXT[s.phase]
  const setup = s.phase === 'not_enrolled' || s.phase === 'enrolling'
  return (
    <div className="pv-line-status">
      {setup ? (
        <>
          <p><strong>{SETUP}</strong></p>
          <p className="ph-hint">{setupMore(s.line.ring)}</p>
          {calling.microphone === 'denied' && <MicBlocked calling={calling} />}
          <ErrorText>{s.error}</ErrorText>
          <Notice911 read={read} onRead={setRead} />
          <button className="ph-btn" disabled={s.phase === 'enrolling' || busy || !read} onClick={() => run(() => hub.enroll(s.slot, EMERGENCY_NOTICE_VERSION))}>
            {s.phase === 'enrolling' ? 'Turning on calls…' : 'Turn on calls'}
          </button>
        </>
      ) : s.phase === 'mic_denied' ? (
        <MicBlocked calling={calling} />
      ) : (
        <>
          {text && <p>{text}</p>}
          {(s.phase === 'signed_out' || s.phase === 'not_recognized' || s.phase === 'moved') && s.calls.length === 0 && (
            <button className="ph-btn" disabled={busy} onClick={() => run(() => hub.enroll(s.slot))}>Set up again</button>
          )}
          {s.phase === 'other_tab' && <button className="ph-btn" disabled={busy} onClick={() => run(() => hub.useHere(s.slot))}>Use here</button>}
          {s.phase === 'store_stale' && <button className="ph-btn" onClick={() => location.reload()}>Reload</button>}
        </>
      )}
    </div>
  )
}

/** "Click to turn on sound for incoming calls": the browser plays nothing until the page is clicked (after a reload). */
export function SoundButton({ calling }: { calling: Calling }) {
  if (!calling.soundLocked) return null
  return <button className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => calling.hub.unlockSound()}>{SOUND}</button>
}
