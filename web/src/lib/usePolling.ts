import { useEffect, useRef } from 'react'

/** Calls `fn` every `ms` while the page is visible, and at once when it becomes visible again (a tab brought back, a phone woken), so a
 *  wall of open dashboards asks nothing while hidden. `enabled` false: nothing. The first load is the caller's (useLoad's). */
export function usePolling(fn: () => unknown, ms: number, enabled = true): void {
  const latest = useRef(fn)
  latest.current = fn
  useEffect(() => {
    if (!enabled) return
    const run = () => { if (document.visibilityState === 'visible') void latest.current() }
    const t = window.setInterval(run, ms)
    document.addEventListener('visibilitychange', run)
    return () => { window.clearInterval(t); document.removeEventListener('visibilitychange', run) }
  }, [ms, enabled])
}
