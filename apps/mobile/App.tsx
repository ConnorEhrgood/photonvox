// The PhotonVox app: the native modules (the real ones unless a test passes fakes), the calling hub over them, and the screens
// (src/AppShell.tsx). The calling engine and everything it needs from the phone are in src/calling; pairing is in src/pairing.

import React, { useMemo } from 'react'
import { StyleSheet, Text, View } from 'react-native'
import { SafeAreaProvider } from 'react-native-safe-area-context'
import { AppShell } from './src/AppShell'
import { HubProvider } from './src/calling/HubProvider'
import { createHub } from './src/calling/createHub'
import { sharedApp } from './src/calling/shared'
import type { CallingHub } from './src/calling/hub'
import type { NativeBundle } from './src/native'

export const APP_NAME = 'PhotonVox'

interface Props {
  /** The native modules; the real ones unless a test (or a preview) passes fakes. */
  bundle?: NativeBundle | (() => NativeBundle)
  /** A hub made by the caller (tests, with a fake media adapter). */
  hub?: (bundle: NativeBundle) => CallingHub
}

export default function App({ bundle, hub }: Props): React.JSX.Element {
  const made = useMemo<{ bundle: NativeBundle; hub: CallingHub } | { error: string }>(() => {
    try {
      if (bundle === undefined && hub === undefined) return sharedApp() // the runtime's one hub, which a pushed call's headless task shares
      const b = typeof bundle === 'function' ? bundle() : (bundle ?? sharedApp().bundle)
      return { bundle: b, hub: (hub ?? createHub)(b) }
    } catch (e) {
      return { error: (e as Error).message }
    }
  }, [bundle, hub])

  if ('error' in made) {
    return (
      <View style={styles.error}>
        <Text style={styles.title}>{APP_NAME}</Text>
        <Text style={styles.message}>{made.error}</Text>
      </View>
    )
  }
  return (
    <SafeAreaProvider>
      <HubProvider hub={made.hub}>
        <AppShell bundle={made.bundle} />
      </HubProvider>
    </SafeAreaProvider>
  )
}

const styles = StyleSheet.create({
  error: { flex: 1, backgroundColor: '#0e121b', padding: 24, paddingTop: 72, gap: 12 },
  title: { fontSize: 32, fontWeight: '700', color: '#e8ecf3' },
  message: { fontSize: 16, color: '#f87171' },
})
