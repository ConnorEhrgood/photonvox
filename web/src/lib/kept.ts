import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'

// What someone has typed in a long form, kept while the tab is open: it survives closing the dialog and reloading the page. Session storage, so it goes with the
// tab and other tabs never see it.

export function readKept<T>(key: string): T | null {
  try { return JSON.parse(sessionStorage.getItem(key) ?? 'null') as T | null } catch { return null }
}
export function keep(key: string, value: unknown): void {
  try { sessionStorage.setItem(key, JSON.stringify(value)) } catch { /* storage off or full: what is typed lasts as long as the dialog */ }
}
export function forgetKept(...keys: string[]): void {
  try { for (const k of keys) sessionStorage.removeItem(k) } catch { /* storage off: nothing was kept */ }
}

/** `useState` for an object that is kept under `key` from its first change on. A field that what was kept lacks (an older page's) has its initial value. */
export function useKept<T extends object>(key: string, initial: T): [T, Dispatch<SetStateAction<T>>, () => void] {
  const [value, setValue] = useState<T>(() => ({ ...initial, ...readKept<Partial<T>>(key) }))
  const first = useRef(value)
  useEffect(() => { if (value !== first.current) keep(key, value) }, [key, value])
  const start = useRef(initial)
  const reset = useCallback(() => { forgetKept(key); first.current = start.current; setValue(start.current) }, [key])
  return [value, setValue, reset]
}
