// The browser softphone in the page (docs/A1-PLAN.md §13.2): mounted in App.tsx's Protected, above the organization's pages, so calls
// survive navigation, organization switches and the two separate <Layout/> trees. One Hub per signed-in page, made once (never in an effect)
// and held while mounted; useCalling() reads it.

import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useAuth } from '../auth/AuthContext'
import { browserDeps, type CallingDeps } from './deps'
import { Hub, type SessionView, type Snapshot } from './hub'

const Ctx = createContext<Hub | null>(null)

/** Development only, with VITE_FAKE_CALLING: the scripted fake. Vite folds `import.meta.env.DEV` to false in a production build, which drops
 *  this and the fake's module from the bundle (scripts/smoke-stack.sh checks). */
const fakeWanted = (): boolean => import.meta.env.DEV && !!import.meta.env.VITE_FAKE_CALLING

/** `deps` replaces the browser (tests); without it, the real browser, or the fake in a development build that asks for it. */
export function CallingProvider({ deps, children }: { deps?: CallingDeps; children: ReactNode }) {
  const { api, me } = useAuth()
  const [hub, setHub] = useState<Hub | null>(() => (deps ? new Hub(deps) : fakeWanted() ? null : new Hub(browserDeps())))
  useEffect(() => {
    if (import.meta.env.DEV && import.meta.env.VITE_FAKE_CALLING && hub === null) void import('./fakeEngine').then((m) => setHub(new Hub(m.devFake())))
  }, [hub])
  useEffect(() => hub?.retain(), [hub])
  const tenants = me?.tenants
  useEffect(() => { hub?.setTenants(api, tenants ?? []) }, [hub, api, tenants])
  return <Ctx.Provider value={hub}>{children}</Ctx.Provider>
}

const EMPTY: Snapshot = { lines: {}, sessions: [], microphone: 'prompt', soundLocked: false }
const none = (): (() => void) => () => undefined

export interface Calling extends Snapshot {
  hub: Hub
  /** The sessions of one organization's lines. */
  sessionsOf(tenantId: string): SessionView[]
  /** The organization has a line a device can use now. */
  callable(tenantId: string): boolean
  /** The organization's phone system offers the app and the browser softphone at all (the Calls item in the sidebar: every member sees it
   *  then, and the page says what their own line still needs). False while loading, and where nothing is read (partner staff). */
  hasGateway(tenantId: string): boolean
}

/** The softphone's state, or null outside a CallingProvider (or while the development fake loads). */
export function useCalling(): Calling | null {
  const hub = useContext(Ctx)
  const snap = useSyncExternalStore(hub ? hub.subscribe : none, hub ? hub.getSnapshot : () => EMPTY)
  if (hub === null) return null
  return {
    ...snap, hub,
    sessionsOf: (t) => snap.sessions.filter((s) => s.tenantId === t),
    callable: (t) => {
      const l = snap.lines[t]
      return l?.status === 'ok' && l.lines.some((x) => x.state === 'ready' && !!x.device_url)
    },
    hasGateway: (t) => {
      const l = snap.lines[t]
      return l?.status === 'ok' && l.gateway
    },
  }
}
