// One owning tab per device (docs/A1-PLAN.md §13.2). The tab that holds the Web Lock `photonvox-calling:<device_id>` runs the device's
// session with the gateway; any other tab shows "Calls are open in another tab." with "Use here", which steals the lock. The gateway agrees:
// a newer session of the same device replaces the older one (close 4409), so even a browser without Web Locks ends with one session.
// The interface is injected because jsdom has no Web Locks.

export interface Held {
  /** Lets the lock go (the page is closing its session). */
  release(): void
  /** Resolves when another tab took the lock from this one ("Use here" there). */
  readonly lost: Promise<void>
}

export interface TabLock {
  /** The lock when it is free, or taken from the tab holding it with `steal`; null when another tab holds it. */
  acquire(name: string, steal?: boolean): Promise<Held | null>
}

export const lockName = (deviceId: string): string => `photonvox-calling:${deviceId}`
/** Held while a tab sets a line up, so two tabs of one browser never enroll the same line twice. */
export const enrollLockName = (slot: string): string => `photonvox-enroll:${slot}`

const never = new Promise<void>(() => undefined)

/** Without Web Locks (an older browser), every tab may run the session; the gateway's 4409 tells the tab that was replaced. */
export const everyTab: TabLock = { acquire: async () => ({ release: () => undefined, lost: never }) }

/** The browser's Web Locks. */
export function webLocks(locks: LockManager | undefined = globalThis.navigator?.locks): TabLock {
  if (locks === undefined) return everyTab
  return {
    acquire: (name, steal = false) =>
      new Promise<Held | null>((resolve) => {
        let lose!: () => void
        const lost = new Promise<void>((r) => { lose = r })
        locks.request(name, steal ? { steal: true } : { ifAvailable: true }, (lock) => {
          if (lock === null) return resolve(null)
          // The lock is held while this promise is pending; release() settles it.
          return new Promise<void>((release) => resolve({ release: () => release(), lost }))
        }).catch(() => lose()) // another tab stole it: the browser rejects the holder's request with an AbortError
      }),
  }
}
