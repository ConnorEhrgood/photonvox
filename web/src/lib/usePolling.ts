import { useEffect, useRef } from 'react'

/** A request with no answer after this long is given up on: the next turn asks again. */
export const GIVE_UP_MS = 60_000

/** Calls `fn` every `ms` while the page is visible, and at once when it becomes visible again (a tab brought back, a phone woken), so a
 *  wall of open dashboards asks nothing while hidden. A turn is skipped while the last one's answer (the promise `fn` gives back) is still
 *  outstanding, so a slow server is never asked again by the page that is waiting for it. `enabled` false: nothing. The first load is the
 *  caller's (useLoad's). */
export function usePolling(fn: () => unknown, ms: number, enabled = true): void {
  const latest = useRef(fn)
  latest.current = fn
  useEffect(() => {
    if (!enabled) return
    let asked = 0                    // when the request still outstanding was made (0: none is)
    let turn = 0
    const run = () => {
      if (document.visibilityState !== 'visible' || (asked && Date.now() - asked < GIVE_UP_MS)) return
      const mine = ++turn
      asked = Date.now()
      const done = () => { if (mine === turn) asked = 0 }
      const answer = latest.current()
      if (answer instanceof Promise) answer.then(done, done)
      else done()
    }
    const t = window.setInterval(run, ms)
    document.addEventListener('visibilitychange', run)
    return () => { window.clearInterval(t); document.removeEventListener('visibilitychange', run) }
  }, [ms, enabled])
}
