import type { CustomerLine, CustomerLines, LineState } from '../api/monitor'
import { ago, plural } from '../lib/format'
import { StatusBadge } from './ui'

// The all-customers level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP9): one organization's line as cells, shared by the
// integrator's Customers list and Platform's Organizations tab, so the two say the same. The words are the server's
// (api/app/monitor/customers.py, the Dashboard's own): these only lay them out.

/** How often the Customers list asks again while it is visible (the server caches each person's lines for 30 s). */
export const LINES_REFRESH_MS = 30_000

const STATE: Record<LineState, ['ok' | 'warning' | 'error' | 'info', string]> = {
  ok: ['ok', 'Working'], attention: ['warning', 'Needs a look'], down: ['error', 'Down'], unknown: ['info', 'Not known'],
}

/** The organization's state as a word and color (never color alone), then its line ("4 of 5 phones online · Main office lost its
 *  connection"). Before its phone system is published there is no state to show: the line alone ("Being set up"). */
export function StateCell({ line }: { line: CustomerLine }) {
  if (!line.phone_system || line.view === null) return <span className="ph-hint">{line.summary}</span>
  const [tone, word] = STATE[line.state]
  return <><StatusBadge tone={tone}>{word}</StatusBadge> <span className="pv-line-words">{line.summary}</span></>
}

/** "4 of 5 online · 1 offline"; "Not known now" while they can't be seen (never "0 of N"). */
export function phonesText(line: CustomerLine): string {
  const p = line.phones
  if (!p) return '—'
  if (p.online === null) return p.total ? 'Not known now' : '—'
  if (!p.total) return p.no_phone ? `No phone yet (${plural(p.no_phone, 'extension')})` : 'No phones yet'
  return [`${p.online} of ${p.total} online`, p.offline ? `${p.offline} offline` : null, p.unknown ? `${p.unknown} being checked` : null]
    .filter(Boolean).join(' · ')
}

/** The phones' counts on two lines: how many are online, then the offline ones (red) and those being checked. */
export function PhonesCell({ line }: { line: CustomerLine }) {
  const [head, ...rest] = phonesText(line).split(' · ')
  return (
    <>
      <span className={line.phones?.online === null ? 'ph-hint' : undefined}>{head}</span>
      {rest.map((r) => <span key={r} className={`pv-cell-line${r.endsWith('offline') ? ' pv-problem-error' : ' ph-hint'}`}>{r}</span>)}
    </>
  )
}

/** Outside calls as customers are told of them; staff also see one carrier gateway of two down (failed over: customers are not told). */
export function CallingCell({ line }: { line: CustomerLine }) {
  const staff = line.carrier?.state === 'some_down' ? <span className="ph-hint"> (a carrier gateway is down; calls fail over)</span> : null
  if (line.calling === 'down') return <><StatusBadge tone="error">Not getting through</StatusBadge>{staff}</>
  if (line.calling === 'ok') return <>Working{staff}</>
  if (line.calling === 'unknown') return <span className="ph-hint">Not known now</span>
  return <span className="ph-hint">—</span>
}

/** The most urgent open problem in its words, and how many more; "None" when there is none. */
export function ProblemsCell({ line }: { line: CustomerLine }) {
  const open = line.problems.filter((p) => p.cleared_at === null)
  if (!open.length) {
    return <span className="ph-hint">{line.problems.length ? `Back to normal (${plural(line.problems.length, 'problem')} closing)` : 'None'}</span>
  }
  const [first] = open
  return (
    <>
      <span className={first.severity === 'error' ? 'pv-problem-error' : undefined}>{first.words}</span>
      {open.length > 1 && <span className="ph-hint"> and {plural(open.length - 1, 'more problem')}</span>}
    </>
  )
}

/** "Main office: Lost its connection · 5 minutes ago". */
export function ChangeCell({ line }: { line: CustomerLine }) {
  if (!line.last_change) return <span className="ph-hint">—</span>
  return <>{line.last_change.words} <span className="ph-hint">· {ago(line.last_change.at)}</span></>
}

/** The line across every organization listed, as the suite's home says it; the demo organization is not counted. */
export function TotalsLine({ data }: { data: CustomerLines | null }) {
  if (!data) return null
  const t = data.totals
  const [tone, word] = STATE[t.state]
  return (
    <p className="pv-totals">
      {t.organizations > 0 && <><StatusBadge tone={tone}>{word}</StatusBadge> </>}{t.summary}.
      {t.demo > 0 && <span className="ph-hint"> {t.demo === 1 ? 'The demo organization is' : `${t.demo} demo organizations are`} not counted.</span>}
    </p>
  )
}

/** Lines by organization id, and the order the server gave (problems first). */
export function byId(data: CustomerLines | null): Map<string, CustomerLine> {
  return new Map((data?.customers ?? []).map((c) => [c.id, c]))
}

/** `items` in the lines' order (problems first), then any without a line, in their own order. */
export function inLineOrder<T extends { id: string }>(items: T[], data: CustomerLines | null): T[] {
  const rank = new Map((data?.customers ?? []).map((c, i) => [c.id, i]))
  const last = rank.size
  return [...items].sort((a, b) => (rank.get(a.id) ?? last) - (rank.get(b.id) ?? last))
}
