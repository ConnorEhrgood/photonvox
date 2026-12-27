import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

/** What somebody typed over a value, and what the value was when they began: a change by somebody else since then is told, never written over. */
interface Edit { base: string; value: string
  /** The version of the whole when they began. */
  seen: string }
type Table<K extends string> = Record<K, string>

export interface Edits<K extends string> {
  /** What a field shows: what was typed, else what is stored. */
  value: (k: K) => string
  set: (k: K, value: string) => void
  /** The fields that would be saved, with what to send. */
  changed: K[]
  /** Those among them that somebody else has changed too, or may have (`maybe`), and to what. */
  theirs: Partial<Record<K, string>>
  /** Something was saved since, and whether it was this can't be seen (`hidden`). */
  maybe: (k: K) => boolean
  /** Forget what was typed (all of it, or these fields). */
  drop: (keys?: readonly K[]) => void
  /** Keep what was typed, knowing what it replaces. */
  keep: (k: K) => void
  /** The same against values just read, for the moment before a save. */
  against: (fresh: Table<K>, version: string, keys: readonly K[]) => K[]
  /** This page's own save took the whole from one version to the next: that is nobody else's change. */
  own: (from: string, to: string) => void
  /** What is typed at this moment, also for a function that was made before the last key press. */
  typed: (k: K) => string | undefined
  /** After a save: what was sent is stored now. What was typed meanwhile stays. */
  saved: (sent: Partial<Record<K, string>>) => void
}

/** What was typed and not saved on pages somebody left, by the sign-in (its `Api`) and the page's address. In this window's memory only and never stored: an account number may be in it. */
const LEFT = new WeakMap<object, Map<string, unknown>>()
const leftBy = (session: object) => LEFT.get(session) ?? LEFT.set(session, new Map()).get(session)!

/** The fields of a form over values that are read again and again: a reading fills in the fields nobody touched and leaves the others alone.
 *  `norm`: a value as it is stored ("724 555 0100" is what is there already). `session`, `page`: whose page it is, so that what was typed is still there after "Back" or a look at another
 *  page. `version`: another word after each change of anything stored; it alone tells of a change to a field that is `hidden` (of a PIN only "set" is known). */
export function useEdits<K extends string>(stored: Table<K>, norm: (k: K, v: string) => string, { session, page, version, hidden }: {
  session: object; page: string; version: string; hidden: (k: K) => boolean
}): Edits<K> {
  const [edits, setEdits] = useState<Partial<Record<K, Edit>>>(() => (leftBy(session).get(page) as Partial<Record<K, Edit>> | undefined) ?? {})
  useEffect(() => { leftBy(session).set(page, edits) }, [session, page, edits])
  const now = useRef({ edits, stored, version })
  now.current = { edits, stored, version }
  // The stored value has become what was typed (this page's own save, or the same correction made by somebody else): nothing is left to save.
  useEffect(() => {
    setEdits((all) => {
      const rest = Object.entries<Edit | undefined>(all).filter(([k, e]) => !(e && stored[k as K] !== e.base && norm(k as K, e.value) === stored[k as K]))
      return rest.length === Object.keys(all).length ? all : (Object.fromEntries(rest) as Partial<Record<K, Edit>>)
    })
  }, [stored, norm])

  const since = useCallback((k: K, e: Edit, there: Table<K>, v: string) => there[k] !== e.base || (hidden(k) && v !== e.seen), [hidden])
  const against = useCallback((fresh: Table<K>, v: string, keys: readonly K[]) => keys.filter((k) => {
    const e = now.current.edits[k]
    return !!e && norm(k, e.value) !== fresh[k] && since(k, e, fresh, v)
  }), [norm, since])
  const changed = useMemo(() => (Object.keys(edits) as K[]).filter((k) => norm(k, edits[k]!.value) !== stored[k]), [edits, stored, norm])
  const theirs = useMemo(() => Object.fromEntries(changed.filter((k) => since(k, edits[k]!, stored, version)).map((k) => [k, stored[k]])) as Partial<Record<K, string>>, [changed, edits, stored, since, version])
  return {
    changed, theirs, against,
    maybe: (k) => edits[k]?.base === stored[k],
    own: useCallback((from: string, to: string) => setEdits((all) =>
      Object.fromEntries(Object.entries<Edit | undefined>(all).map(([k, e]) => [k, e?.seen === from ? { ...e, seen: to } : e])) as Partial<Record<K, Edit>>), []),
    value: (k) => edits[k]?.value ?? stored[k],
    typed: useCallback((k: K) => now.current.edits[k]?.value, []),
    set: useCallback((k: K, value: string) => setEdits((all) => {
      const base = all[k]?.base ?? now.current.stored[k]
      const seen = all[k]?.seen ?? now.current.version
      const { [k]: _was, ...rest } = all
      return (value === base && base === now.current.stored[k] ? rest : { ...rest, [k]: { base, value, seen } }) as Partial<Record<K, Edit>>
    }), []),
    drop: useCallback((keys?: readonly K[]) => setEdits((all) => (keys ? Object.fromEntries(Object.entries(all).filter(([k]) => !keys.includes(k as K))) : {}) as Partial<Record<K, Edit>>), []),
    keep: useCallback((k: K) => setEdits((all) => (all[k] ? { ...all, [k]: { ...all[k], base: now.current.stored[k], seen: now.current.version } } : all)), []),
    saved: useCallback((sent: Partial<Record<K, string>>) => setEdits((all) =>
      Object.fromEntries(Object.entries<Edit | undefined>(all).filter(([k, e]) => sent[k as K] === undefined || sent[k as K] !== e?.value)) as Partial<Record<K, Edit>>), []),
  }
}
