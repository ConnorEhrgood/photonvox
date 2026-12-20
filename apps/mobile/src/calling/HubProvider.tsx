// React's door to the hub: a context holding the one CallingHub, and the hooks the screens use. The hub is made by the app (App.tsx) from
// the native bundle; tests make it over fakes.

import React, { createContext, useContext, useEffect, useSyncExternalStore } from 'react'
import { AppState } from 'react-native'
import type { CallingHub, HubSnapshot } from './hub'

const HubContext = createContext<CallingHub | undefined>(undefined)

export function HubProvider({ hub, children }: { hub: CallingHub; children: React.ReactNode }): React.JSX.Element {
  useEffect(() => {
    void hub.init()
    const sub = AppState.addEventListener('change', (s) => hub.setVisible(s === 'active'))
    return () => sub.remove()
  }, [hub])
  return <HubContext.Provider value={hub}>{children}</HubContext.Provider>
}

export function useHub(): CallingHub {
  const hub = useContext(HubContext)
  if (hub === undefined) throw new Error('useHub outside HubProvider')
  return hub
}

export function useSnapshot(): HubSnapshot {
  const hub = useHub()
  return useSyncExternalStore(hub.subscribe, hub.snapshot)
}

/** The hub's presence watch while the component is mounted (the People list). */
export function usePresenceWatch(): void {
  const hub = useHub()
  useEffect(() => hub.watchPresence(), [hub])
}

/** The time now, every second while `active` (call timers). */
export function useNow(active: boolean, now: () => number = Date.now): number {
  const [t, setT] = React.useState(now())
  useEffect(() => {
    if (!active) return
    setT(now())
    const h = setInterval(() => setT(now()), 1000)
    return () => clearInterval(h)
  }, [active, now])
  return t
}
