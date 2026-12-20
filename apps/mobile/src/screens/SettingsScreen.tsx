// Settings: the account (line, connection), "Stay connected", the microphone, the server fields for developers, the version, sign out.

import React, { useState } from 'react'
import { ScrollView, StyleSheet, Switch, Text, View } from 'react-native'
import { CallingHub } from '../calling/hub'
import { useHub, useSnapshot } from '../calling/HubProvider'
import type { NativeBundle } from '../native/registry'
import { runSelfTest } from '../selftest'
import type { SelfTestRow } from '../selftest'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { useTheme } from '../ui/theme'
import { DevSettings } from './DevSettings'

export function SettingsScreen({ bundle, pending, onPendingDone }: { bundle: NativeBundle; pending?: string | undefined; onPendingDone?: () => void }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [dev, setDev] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [rows, setRows] = useState<SelfTestRow[] | undefined>()
  const [error, setError] = useState('')
  const config = snap.config
  const line = snap.line

  const stay = async (on: boolean): Promise<void> => {
    setError('')
    try {
      await hub.setStayConnected(on)
    } catch {
      setError("Couldn't change this. Allow notifications and the microphone for PhotonVox in the phone's settings.")
    }
  }

  return (
    <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
      <H1>Settings</H1>
      {pending !== undefined && (
        <Banner tone="warn">A pairing link was opened. Using it signs this phone out of its current line first.</Banner>
      )}
      {pending !== undefined && (
        <View style={styles.row}>
          <Button
            label="Use the link"
            style={styles.flex}
            onPress={() => {
              void hub.signOut().then(() => onPendingDone?.())
            }}
          />
          <Button label="Ignore" kind="quiet" style={styles.flex} onPress={() => onPendingDone?.()} />
        </View>
      )}
      {snap.banner !== undefined && <Banner tone="warn">{snap.banner.text}</Banner>}
      {(snap.link === 'not_recognized' || snap.link === 'replaced') && <Button label={snap.link === 'replaced' ? 'Use it here' : 'Try again'} onPress={() => hub.reconnect()} />}

      <Card>
        <Text style={[styles.h2, { color: t.text }]}>Account</Text>
        <Body>{line === undefined ? '' : `${line.name !== '' ? line.name : line.user}${line.extension !== '' ? `, extension ${line.extension}` : ''}`}</Body>
        <Body sub>{CallingHub.linkText(snap.link)}</Body>
      </Card>

      <Card>
        <View style={styles.row}>
          <View style={styles.flex}>
            <Text style={[styles.h2, { color: t.text }]}>Stay connected</Text>
            <Body sub>Keeps PhotonVox running so calls ring even when the app is closed to the background. Uses more battery.</Body>
          </View>
          <Switch accessibilityLabel="Stay connected" value={snap.stayConnected} onValueChange={(v) => void stay(v)} />
        </View>
        {error !== '' && <Banner tone="warn">{error}</Banner>}
        {snap.micDenied && (
          <>
            <Banner tone="warn">The microphone is off for PhotonVox, so calls can't carry your voice.</Banner>
            <Button label="Allow the microphone" onPress={() => void hub.requestMicrophone()} />
          </>
        )}
      </Card>

      <Card>
        <Text style={[styles.h2, { color: t.text }]}>About</Text>
        <Body>{`Version ${config?.versionName ?? '...'} (${config?.versionCode ?? '...'}), ${config?.debug === true ? 'debug' : 'release'} build`}</Body>
        <Body sub>{`Server: ${config?.apiOrigin !== undefined && config.apiOrigin !== '' ? config.apiOrigin : 'not set'}`}</Body>
        {!dev && <Button label="Developer settings" kind="quiet" onPress={() => setDev(true)} />}
        {dev && config !== undefined && (
          <DevSettings
            config={config}
            build={bundle.buildConfig}
            store={bundle.native.secureStore}
            onSaved={(c) => hub.setConfig(c)}
            onClose={() => setDev(false)}
          />
        )}
        <Button label="Run diagnostics" kind="quiet" onPress={() => void runSelfTest(bundle.native).then(setRows)} />
        {rows?.map((r) => (
          <View key={r.module}>
            <Text style={{ color: t.text, fontWeight: '600' }}>{r.module}</Text>
            <Text style={{ color: r.outcome === 'ok' ? t.ok : t.warn }}>{r.detail}</Text>
          </View>
        ))}
      </Card>

      <Card>
        {!confirm && <Button kind="danger" label="Sign out" onPress={() => setConfirm(true)} />}
        {confirm && (
          <>
            <Body>Signing out erases this phone's key and settings. To use PhotonVox again, pair it with a new code.</Body>
            <View style={styles.row}>
              <Button kind="quiet" label="Cancel" style={styles.flex} onPress={() => setConfirm(false)} />
              <Button kind="danger" label="Sign out and erase" style={styles.flex} onPress={() => void hub.signOut()} />
            </View>
          </>
        )}
      </Card>
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, paddingTop: 40, gap: 14 },
  h2: { fontSize: 17, fontWeight: '600' },
  row: { flexDirection: 'row', gap: 10, alignItems: 'center' },
  flex: { flex: 1 },
})
