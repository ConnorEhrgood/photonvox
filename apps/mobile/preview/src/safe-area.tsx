// Stands in for react-native-safe-area-context in the browser preview (build.mjs aliases the package to this file): the app reads the
// system bars' insets from SafeAreaInsetsContext (src/ui/insets.ts). Here they are the preview phone's (main.tsx, PHONES), set before
// the app is drawn: a Pixel's in gesture navigation unless the scene says another phone.

import React from 'react'

export interface EdgeInsets {
  top: number
  right: number
  bottom: number
  left: number
}

let insets: EdgeInsets = { top: 40, right: 0, bottom: 24, left: 0 }

/** Before the app is drawn: the status bar's and the navigation bar's height on the preview's phone. */
export function setPreviewInsets(top: number, bottom: number): void {
  insets = { top, right: 0, bottom, left: 0 }
}

export const SafeAreaInsetsContext = React.createContext<EdgeInsets | null>(null)

export function SafeAreaProvider({ children }: { children: React.ReactNode }): React.JSX.Element {
  return <SafeAreaInsetsContext.Provider value={insets}>{children}</SafeAreaInsetsContext.Provider>
}
