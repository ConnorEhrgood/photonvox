import { useEffect, useRef, useState, type ReactNode } from 'react'

const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const dialog = useRef<HTMLDivElement>(null)
  // What had the focus before the dialog opened (read during the first render, before a field that asks for focus takes it).
  const [before] = useState(() => document.activeElement as HTMLElement | null)
  // Keyboard and screen-reader users land in the dialog when it opens and go back to what they were on when it closes.
  useEffect(() => {
    // A field that asked for focus (autoFocus) keeps it; otherwise the dialog itself takes it.
    if (!dialog.current?.contains(document.activeElement)) dialog.current?.focus()
    return () => {
      before?.focus?.()
      // What they came from may be switched off or gone by now (the button of a change still going, a row that was removed): the focus goes to the page's news about
      // it, or to the page's heading, and never to the top of the document.
      if (!document.activeElement || document.activeElement === document.body) (document.querySelector<HTMLElement>('[data-return-focus]') ?? document.querySelector<HTMLElement>('h1'))?.focus()
    }
  }, [before])
  // Tab stays inside the dialog: from the last control it goes to the first, and Shift+Tab the other way. Heard on the whole page, not on the dialog: when the
  // focused control goes away or is switched off (a Publish that was pressed, a button that is busy) the browser drops the focus to the page, and the next Tab
  // would otherwise land on the page behind. Then it comes back into the dialog.
  useEffect(() => {
    const trap = (e: KeyboardEvent) => {
      const box = dialog.current
      if (e.key !== 'Tab' || !box) return
      const items = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)]
      const first = items[0]
      const last = items[items.length - 1]
      const at = document.activeElement
      if (!first) { e.preventDefault(); box.focus(); return }
      // Where focus is, there may be no control after it (or before it): it is on the last (first) one, or on a part of the dialog that takes focus but is not
      // itself reached by Tab (a message the dialog moved the focus to). Then Tab wraps.
      const none = (where: number) => !items.some((i) => at !== i && !!(at!.compareDocumentPosition(i) & where))
      if (!box.contains(at) || (e.shiftKey && (at === first || at === box || none(Node.DOCUMENT_POSITION_PRECEDING)))) { e.preventDefault(); (e.shiftKey ? last : first).focus() }
      else if (!e.shiftKey && (at === last || none(Node.DOCUMENT_POSITION_FOLLOWING))) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', trap)
    return () => document.removeEventListener('keydown', trap)
  }, [])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  // A click beside the dialog closes it, until something has been typed or chosen in it: a slip must not throw a half-filled form away.
  const touched = useRef(false)
  return (
    <div className="ph-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !touched.current) onClose() }}>
      <div ref={dialog} tabIndex={-1} onInput={() => { touched.current = true }} className={`ph-modal${wide ? ' ph-modal-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="ph-modal-header">
          <h2>{title}</h2>
          <button className="ph-btn ph-btn-ghost ph-btn-sm" onClick={onClose} aria-label="Close">✕</button>
        </div>
        {children}
      </div>
    </div>
  )
}

export const ErrorText = ({ children }: { children: ReactNode }) => (children ? <p className="ph-error" role="alert">{children}</p> : null)

/** `as="h2"` for a page that sits under a tabbed hub (Settings, Platform), whose own title is the h1. */
export function PageHeader({ title, children, as: Heading = 'h1' }: { title: string; children?: ReactNode; as?: 'h1' | 'h2' }) {
  // Under a tab the tab already says it; keep the heading for screen readers, show it only when there are actions to put beside it.
  if (Heading === 'h2' && !children) return <h2 className="ph-sr-only">{title}</h2>
  return (
    <div className="ph-page-header">
      <Heading tabIndex={-1}>{title}</Heading>
      <div className="ph-actions">{children}</div>
    </div>
  )
}

/** Remove, in a dialog's footer: asks once more in the same place (DESIGN.md: a destructive action confirms first). On a phone it lies right under Save, and a menu's greeting
 *  and keys must not go with one slip of the thumb. */
export function RemoveButton({ what, disabled, onRemove }: { what: string; disabled?: boolean; onRemove: () => void }) {
  const [asking, setAsking] = useState<boolean | null>(null)      // null: not asked yet
  // The button that had the focus goes away with each step: the next one takes it (the harmless one first), or a keyboard user would start again at the dialog's top.
  if (!asking) return <button className="ph-btn ph-btn-danger" disabled={disabled} autoFocus={asking === false} onClick={() => setAsking(true)}>Remove {what}</button>
  return (
    <div className="pv-sure" role="group" aria-label={`Remove ${what}?`}>
      <span>Remove {what}?</span>
      <button className="ph-btn ph-btn-danger" disabled={disabled} onClick={onRemove}>Yes, remove</button>
      <button className="ph-btn ph-btn-secondary" autoFocus onClick={() => setAsking(false)}>Keep it</button>
    </div>
  )
}

/** A page whose data did not load: what it was, why, and a way to ask again. Never "there is none yet": a failure and an empty page are not the same. */
export function LoadFailed({ title, error, retry }: { title: string; error: string; retry: () => void }) {
  return (
    <>
      <PageHeader title={title} />
      <ErrorText>{error}</ErrorText>
      <button className="ph-btn ph-btn-secondary" onClick={retry}>Try again</button>
    </>
  )
}

export function Loading({ what }: { what: string }) {
  return <p className="ph-hint">Loading {what}…</p>
}

/** The state of a person's access or an organization, as a word plus color (never color alone). */
export function StatusBadge({ tone, children }: { tone: 'ok' | 'info' | 'warning' | 'error'; children: ReactNode }) {
  return <span className={`ph-badge ph-badge-${tone}`}>{children}</span>
}

/** A page whose feature is not built yet says so plainly, and says when it arrives and what it will show. `badge`: its state in other words
 *  ("Not connected yet"). */
export function NotYet({ title, arrives, children, as, badge = 'Not built yet' }: { title: string; arrives: string; children: ReactNode; as?: 'h1' | 'h2'; badge?: string }) {
  return (
    <>
      <PageHeader title={title} as={as} />
      <div className="ph-empty pv-notyet">
        <p><StatusBadge tone="info">{badge}</StatusBadge> <span className="ph-hint">Planned for {arrives}</span></p>
        {children}
      </div>
    </>
  )
}

/** How much of something is so ("21 of 22 phones online"), as a bar with its words for screen readers. `info`: the rest is not known yet. */
export function Meter({ value, max, tone, label }: { value: number; max: number; tone: 'ok' | 'info' | 'warning' | 'error'; label: string }) {
  return (
    <div className="pv-meter" role="meter" aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} aria-label={label}>
      <span className={`pv-meter-fill pv-tone-${tone}`} style={{ width: `${max ? (100 * value) / max : 0}%` }} />
    </div>
  )
}

/** One figure with its label and an optional note; `tone` marks it with the edge of that status color. */
export function Tile({ value, label, note, tone }: { value: string; label: string; note?: string | null; tone?: 'warning' | 'info' }) {
  return (
    <div className={`ph-stat pv-dash-tile${tone ? ` ph-edge ph-edge-${tone}` : ''}`}>
      <b>{value}</b><span>{label}</span>
      {note && <small className="ph-hint">{note}</small>}
    </div>
  )
}
