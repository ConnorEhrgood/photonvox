// The system bars' insets (status bar, display cutout, 3-button or gesture navigation bar). The app draws edge to edge (Android 15+
// enforces it for targetSdk 35 and up, and gradle.properties turns it on), and React Native's SafeAreaView is a plain View on Android,
// so the frame (AppShell) pads itself with these, and the tab bar adds the bottom inset to its own padding.
//
// react-native-safe-area-context's provider (App.tsx) measures them natively. Without a provider (a test that renders a screen alone) every
// inset reads 0 instead of throwing.

import { useContext } from 'react'
import { SafeAreaInsetsContext } from 'react-native-safe-area-context'

export interface Insets {
  top: number
  right: number
  bottom: number
  left: number
}

const NONE: Insets = { top: 0, right: 0, bottom: 0, left: 0 }

export function useInsets(): Insets {
  return useContext(SafeAreaInsetsContext) ?? NONE
}
