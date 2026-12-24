import { useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { ApiError } from '../api/client'
import type { PhoneSystemSummary, Version } from '../api/types'
import { useLoad, type Loaded } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { StatusBadge } from './ui'

/** How often a version being published is looked at again (an object, so a test can speed it up). */
export const PUBLISH_POLL = { ms: 3000 }

/** Publishing the phone system: the versions, whether one is on its way, and the Publish itself (the one the Overview and the Users page share). A
 *  version that is queued or being published is read again every few seconds, so the person sees it finish; `last` is the version this page started. */
export function usePublish(base: string, ps: Loaded<PhoneSystemSummary | null>, pollMs = PUBLISH_POLL.ms) {
  const { api } = useAuth()
  const versions = useLoad(() => (ps.data ? api.get<Version[]>(`${base}/phone-system/versions`) : Promise.resolve([])), [api, base, ps.data?.id, ps.data?.status])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [started, setStarted] = useState<number | null>(null)
  const inFlight = !!versions.data?.some((v) => v.state === 'queued' || v.state === 'publishing')
  // A publish this page started that the list of versions does not show (the read after it failed, or is slow): keep looking, so the page learns how it ended.
  const unseen = started !== null && !versions.data?.some((v) => v.number === started)
  usePolling(async () => { await versions.reload(); await ps.reload() }, pollMs, inFlight || unseen)
  /** Starts a publish. `basedOn`: the draft's `draft_updated_at` as the caller last saw it, so a draft someone else changed since is refused, not sent unseen.
   *  `quiet`: the caller shows a refusal itself (it is the answer, not also `error`). */
  const publish = async (opts: { basedOn?: string; quiet?: boolean } = {}): Promise<{ version: Version } | { error: string; code: string }> => {
    setBusy(true); setError(null)
    try {
      const v = await api.post<Version>(`${base}/phone-system/publish`, opts.basedOn ? { based_on: opts.basedOn } : undefined)
      setStarted(v.number)
      await ps.reload(); await versions.reload()
      return { version: v }
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e)
      const code = e instanceof ApiError ? String(e.data?.code ?? '') : ''
      if (!opts.quiet) setError(message)
      if (code === 'draft_changed') await ps.reload()         // the draft is not the one the caller saw: the page shows what is there now
      return { error: message, code }
    } finally { setBusy(false) }
  }
  return { versions, inFlight, busy, error, publish, last: versions.data?.find((v) => v.number === started) ?? null, dismiss: () => setStarted(null) }
}

/** Whether the phone system can be published now, and the reason when it can't (said in words, never by a button that does nothing). */
export function whyNotPublishable(p: PhoneSystemSummary, inFlight: boolean): string | null {
  if (p.held) return p.held
  if (inFlight) return 'A version is being published now.'
  if (p.problems.length > 0) return `${p.problems.length === 1 ? 'One thing needs' : `${p.problems.length} things need`} fixing first: ${p.problems[0].message}`
  return null
}

/** What the publish just started is doing, and how it ended: waiting, publishing, running on the phones with its test calls, or failed with why. */
export function PublishStatus({ version, onDismiss }: { version: Version | null; onDismiss?: () => void }) {
  if (!version) return null
  const done = version.state === 'ready' || version.state === 'failed' || version.state === 'superseded'
  const failed = version.state === 'failed'
  const tests = version.checks.total ? ` ${version.checks.passed} of ${version.checks.total} test calls passed.` : ''
  return (
    <div className={`ph-banner ${failed ? 'ph-banner-error' : done ? 'ph-banner-ok' : ''} pv-publish`} role={failed ? 'alert' : 'status'}>
      {version.state === 'queued' && <><StatusBadge tone="info">Waiting</StatusBadge> Version {version.number} is waiting its turn to go to the phones…</>}
      {version.state === 'publishing' && <><StatusBadge tone="info">Publishing</StatusBadge> Sending version {version.number} to the phones. This takes a minute or so…</>}
      {(version.state === 'ready' || version.state === 'superseded') && <><StatusBadge tone="ok">On the phones</StatusBadge> Version {version.number} is on the phones.{tests}</>}
      {failed && <><StatusBadge tone="error">Failed</StatusBadge> Version {version.number} did not go to the phones{version.error ? `: ${version.error.replace(/\.?$/, '.')}` : '.'} The Phone system page has the details.</>}
      {done && onDismiss && <button className="ph-btn ph-btn-ghost ph-btn-sm" onClick={onDismiss}>Dismiss</button>}
    </div>
  )
}
