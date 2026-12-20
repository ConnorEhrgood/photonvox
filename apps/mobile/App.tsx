// M0: the app's skeleton screen. It shows the name, the version, the build's configuration and what each native module answered to its
// cheapest call, so a built APK on a phone shows what the Kotlin side says. The lanes replace the body; the shape (a bundle of native
// modules passed down, config loaded once) stays.

import React, { useEffect, useState } from 'react'
import { Pressable, ScrollView, StatusBar, StyleSheet, Text, View } from 'react-native'
import { VERSION as CALLING_VERSION } from '@photonvox/calling'
import { loadConfig } from './src/config'
import type { AppConfig } from './src/config'
import { realNative } from './src/native'
import type { NativeBundle } from './src/native'
import { DevSettings } from './src/screens/DevSettings'
import { runSelfTest } from './src/selftest'
import type { SelfTestRow } from './src/selftest'

export const APP_NAME = 'PhotonVox'

interface Props {
  /** The native modules; the real ones unless a test (or a preview) passes fakes. */
  bundle?: NativeBundle | (() => NativeBundle)
}

export default function App({ bundle }: Props): React.JSX.Element {
  const [state, setState] = useState<{ bundle: NativeBundle } | { error: string } | undefined>()
  const [config, setConfig] = useState<AppConfig | undefined>()
  const [rows, setRows] = useState<SelfTestRow[]>([])
  const [dev, setDev] = useState(false)

  useEffect(() => {
    let live = true
    let b: NativeBundle
    try {
      b = typeof bundle === 'function' ? bundle() : (bundle ?? realNative())
    } catch (e) {
      setState({ error: (e as Error).message })
      return
    }
    setState({ bundle: b })
    void loadConfig(b.buildConfig, b.native.secureStore).then((c) => live && setConfig(c))
    void runSelfTest(b.native).then((r) => live && setRows(r))
    return () => {
      live = false
    }
  }, [bundle])

  return (
    <View style={styles.root}>
      <StatusBar barStyle="light-content" />
      <ScrollView contentContainerStyle={styles.scroll}>
        <Text style={styles.title} accessibilityRole="header">
          {APP_NAME}
        </Text>
        <Text style={styles.sub}>
          Version {config?.versionName ?? '...'} ({config?.versionCode ?? '...'}), {config?.debug ? 'debug' : 'release'} build, calling engine{' '}
          {CALLING_VERSION}
        </Text>

        {state !== undefined && 'error' in state && <Text style={styles.error}>{state.error}</Text>}

        {config !== undefined && (
          <View style={styles.card}>
            <Text style={styles.h2}>Configuration</Text>
            <Line k="API origin" v={config.apiOrigin || 'not set'} note={config.source.apiOrigin} />
            <Line k="Gateway URL" v={config.gatewayUrl || 'not set'} note={config.source.gatewayUrl} />
            <Line k="Gateway pins" v={String(config.gatewaySpkiPins.length)} note={config.source.gatewaySpkiPins} />
            <Line k="Push (Firebase)" v={config.firebaseConfigured ? 'built in' : 'not configured'} />
          </View>
        )}

        <View style={styles.card}>
          <Text style={styles.h2}>Native modules</Text>
          {rows.length === 0 && <Text style={styles.small}>Asking...</Text>}
          {rows.map((r) => (
            <View key={r.module} style={styles.row}>
              <Text style={styles.mod}>{r.module}</Text>
              <Text style={styles.call}>{r.call}</Text>
              <Text style={r.outcome === 'ok' ? styles.ok : styles.bad}>{r.detail}</Text>
            </View>
          ))}
        </View>

        {state !== undefined && 'bundle' in state && config !== undefined && (
          <>
            {!dev && (
              <Pressable accessibilityRole="button" style={styles.button} onPress={() => setDev(true)}>
                <Text style={styles.buttonText}>Developer settings</Text>
              </Pressable>
            )}
            {dev && (
              <View style={styles.card}>
                <DevSettings
                  config={config}
                  build={state.bundle.buildConfig}
                  store={state.bundle.native.secureStore}
                  onSaved={setConfig}
                  onClose={() => setDev(false)}
                />
              </View>
            )}
          </>
        )}
      </ScrollView>
    </View>
  )
}

function Line({ k, v, note }: { k: string; v: string; note?: string }): React.JSX.Element {
  return (
    <View style={styles.line}>
      <Text style={styles.k}>{k}</Text>
      <Text style={styles.v}>
        {v}
        {note !== undefined ? `  (${note})` : ''}
      </Text>
    </View>
  )
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#0e121b' },
  scroll: { padding: 16, paddingTop: 56, gap: 16 },
  title: { fontSize: 32, fontWeight: '700', color: '#e8ecf3' },
  sub: { fontSize: 14, color: '#aab3c2' },
  card: { backgroundColor: '#161c28', borderRadius: 12, padding: 14, gap: 8 },
  h2: { fontSize: 16, fontWeight: '600', color: '#e8ecf3' },
  line: { flexDirection: 'row', gap: 8 },
  k: { width: 110, color: '#aab3c2', fontSize: 13 },
  v: { flex: 1, color: '#e8ecf3', fontSize: 13 },
  row: { gap: 2, paddingVertical: 4 },
  mod: { color: '#e8ecf3', fontWeight: '600', fontSize: 14 },
  call: { color: '#8a93a3', fontSize: 12 },
  ok: { color: '#4ade80', fontSize: 13 },
  bad: { color: '#fbbf24', fontSize: 13 },
  small: { color: '#aab3c2', fontSize: 13 },
  error: { color: '#f87171', fontSize: 14 },
  button: { backgroundColor: '#3b82f6', borderRadius: 8, paddingVertical: 12, alignItems: 'center' },
  buttonText: { color: '#fff', fontWeight: '600' },
})
