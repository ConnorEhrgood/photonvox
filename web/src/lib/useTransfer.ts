import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { Api } from '../api/client'
import type { Transfer } from '../api/transfers'
import { isConflict, isOver, words } from './transfers'
import { usePolling } from './usePolling'

const isTransfer = (x: unknown): x is Transfer => !!x && typeof x === 'object' && 'numbers' in x && 'can' in x

/** How often the page reads the transfer again: PhotonVox itself asks Telnyx every few minutes, and an answer about the old provider's record is waited for. */
const everyMs = (t: Transfer | null) => (t?.record.state === 'asked' ? 5000 : t?.state === 'moving' ? 15_000 : 60_000)

/** One transfer, read again while the page is open. */
export function useTransfer(api: Api, id: string) {
  const path = `/platform/transfers/${encodeURIComponent(id)}`
  const [t, setT] = useState<Transfer | null>(null)
  const [error, setError] = useState<unknown>(null)
  const seq = useRef(0)
  const read = useCallback(async (): Promise<Transfer> => {
    const mine = ++seq.current
    try {
      const got = await api.get<Transfer>(path)
      if (mine === seq.current) { setT(got); setError(null) }
      return got
    } catch (e) {
      if (mine === seq.current) setError(e)
      throw e
    }
  }, [api, path])
  /** Reads it, and answers null when that failed (the page says so by itself). */
  const look = useCallback(() => read().catch(() => null), [read])
  /** Changes something, then shows the transfer as it is now. A reading that began before the change can't put the old one back. A refusal is the caller's to say; one because the transfer
   *  isn't any more what the page shows (409) shows it as it is. */
  const change = useCallback(async (fn: (path: string) => Promise<unknown>): Promise<Transfer | null> => {
    const answer = await fn(path).catch(async (e) => { if (isConflict(e)) await look(); throw e })
    if (!isTransfer(answer)) return look()
    seq.current++
    setT(answer); setError(null)
    return answer
  }, [path, look])
  useEffect(() => { void look() }, [look])
  usePolling(look, everyMs(t), !!t && !isOver(t.state))
  return { t, error, path, read, look, change }
}

/** What came of a button. `bad`: it went wrong, or only half of it went through. */
export interface Said { place: string; text: string; bad: boolean }
type Outcome = string | { text: string; bad: boolean } | null
/** One thing at a time on a page that writes: a second press does nothing until the first has its answer, and what came of it is said where it was pressed. */
export function useOneAtATime(clean: (text: string) => string) {
  const lock = useRef(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [said, setSaid] = useState<Said | null>(null)
  const tidy = useRef(clean)
  tidy.current = clean
  /** `fn` answers with what to say, or null for nothing. Whether it went through. */
  const run = useCallback(async (place: string, fn: () => Promise<Outcome>): Promise<boolean> => {
    if (lock.current) return false
    lock.current = true
    setBusy(place); setSaid(null)
    try {
      const came = await fn()
      setSaid(came ? { place, ...(typeof came === 'string' ? { text: came, bad: false } : { text: tidy.current(came.text), bad: came.bad }) } : null)
      return true
    } catch (e) {
      setSaid({ place, text: tidy.current(words(e)), bad: true })
      return false
    } finally { lock.current = false; setBusy(null) }
  }, [])
  return useMemo(() => ({ busy, said, run, hush: () => setSaid(null) }), [busy, said, run])
}
export type OneAtATime = ReturnType<typeof useOneAtATime>
