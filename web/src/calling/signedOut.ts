// The lines this browser was signed out of by somebody else (an admin, or "Sign out everywhere"), until they are set up again or the person says it is fine. The key is
// deleted at once and the page goes on to PhotonID; back from there nothing else would say why this browser no longer rings and can't call 911. Without storage (a
// private window) it is said until the page is left.
const KEY = 'pv.signed-out'

const read = (): string[] => {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []
  } catch { return [] }
}
const write = (slots: string[]): void => {
  try {
    if (slots.length > 0) localStorage.setItem(KEY, JSON.stringify(slots))
    else localStorage.removeItem(KEY)
  } catch { /* not kept */ }
}

export const wasSignedOut = (slot: string): boolean => read().includes(slot)
export const rememberSignedOut = (slot: string): void => write([...new Set([...read(), slot])])
export const forgetSignedOut = (slot: string): void => { if (wasSignedOut(slot)) write(read().filter((s) => s !== slot)) }
