// The 911 notice (December audit, APP-2; the words, a draft, are in src/calling/notice911.ts): read and confirmed before calls are turned on in this
// browser, and open to be read again after. It never stands between a person and a 911 call: nothing can call from here before that anyway.

import { EMERGENCY_NOTICE_TITLE, EMERGENCY_NOTICE_VERSION, IN_A_BROWSER, IN_THE_APP, isDraftNotice } from '../calling/notice911'

const Draft = () => (isDraftNotice() ? <p className="ph-hint">Draft text, not final ({EMERGENCY_NOTICE_VERSION}).</p> : null)

/** Before "Turn on calls": the text, and "I have read this". */
export function Notice911({ read, onRead }: { read: boolean; onRead: (read: boolean) => void }) {
  return (
    <section className="ph-card" aria-label={EMERGENCY_NOTICE_TITLE}>
      <h3 className="pv-h3">{EMERGENCY_NOTICE_TITLE}</h3>
      {IN_A_BROWSER.map((p) => <p key={p}>{p}</p>)}
      <Draft />
      <label><input type="checkbox" checked={read} onChange={(e) => onRead(e.target.checked)} /> I have read this</label>
    </section>
  )
}

/** On My phone: what 911 does here and in the phone app, to read again. */
export function About911() {
  return (
    <details className="ph-card">
      <summary>{EMERGENCY_NOTICE_TITLE}</summary>
      <h3 className="pv-h3">In a browser</h3>
      {IN_A_BROWSER.map((p) => <p key={p}>{p}</p>)}
      <h3 className="pv-h3">In the PhotonVox app on a phone</h3>
      {IN_THE_APP.map((p) => <p key={p}>{p}</p>)}
      <Draft />
    </details>
  )
}
