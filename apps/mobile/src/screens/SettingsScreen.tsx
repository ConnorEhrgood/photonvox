// Settings: the account (line, connection), "Stay connected", the microphone, the server fields for developers, the version, sign out.

import React, { useState } from 'react'
import { ScrollView, StyleSheet, Switch, Text, View } from 'react-native'
import { CallingHub } from '../calling/hub'
import { useHub, useSnapshot } from '../calling/HubProvider'
import type { NativeBundle } from '../native/registry'
import { runSelfTest } from '../selftest'
import type { SelfTestRow } from '../selftest'
import { INPUT_MESSAGES, parsePairInput } from '../pairing/link'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { RingCheck } from '../ui/RingCheck'
import { useTheme } from '../ui/theme'
import { DevSettings } from './DevSettings'
import { EmergencyText } from './EmergencyNoticeScreen'

export function SettingsScreen({ bundle, pending, onPendingDone }: { bundle: NativeBundle; pending?: string | undefined; onPendingDone?: () => void }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [dev, setDev] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [rows, setRows] = useState<SelfTestRow[] | undefined>()
  const [error, setError] = useState('')
  const [blocked, setBlocked] = useState('')
  const config = snap.config
  const line = snap.line

  // A sign-out is refused while an emergency call is up: finishing that call comes first.
  const signOut = async (): Promise<void> => {
    setBlocked('')
    if (!(await hub.signOut())) setBlocked('An emergency call is up. Finish it first; signing out would end it.')
  }

  // A pairing link that waited here: where it would send this phone is shown before anything is erased, and a link this build can't use
  // (a release build given another server) cannot erase anything.
  const parsedLink = pending === undefined || config === undefined ? undefined : parsePairInput(pending, { debug: config.debug, apiOrigin: config.apiOrigin })
  const linkServer = parsedLink?.ok === true ? (parsedLink.input.apiOrigin ?? config?.apiOrigin ?? '') : ''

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
      {pending !== undefined && parsedLink?.ok === false && (
        <Banner tone="warn">{`A pairing link was opened, but it can't be used. ${INPUT_MESSAGES[parsedLink.error]}`}</Banner>
      )}
      {pending !== undefined && parsedLink?.ok !== false && (
        <Banner tone="warn">
          {`A pairing link was opened${linkServer === '' ? '' : ` for ${linkServer}`}. Using it signs this phone out of its current line first, and you then confirm the pairing.`}
        </Banner>
      )}
      {pending !== undefined && blocked !== '' && <Banner tone="urgent">{blocked}</Banner>}
      {pending !== undefined && (
        <View style={styles.row}>
          {parsedLink?.ok !== false && <Button label="Use the link" style={styles.flex} onPress={() => void signOut()} />}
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

      {snap.ringProblems.length > 0 && (
        <Card>
          <Text style={[styles.h2, { color: t.text }]}>Can this phone ring?</Text>
          <RingCheck all />
        </Card>
      )}

      <Card>
        <View style={styles.row}>
          <View style={styles.flex}>
            <Text style={[styles.h2, { color: t.text }]}>Stay connected</Text>
            <Body sub>Keeps PhotonVox running in the background, so calls ring while you use other apps or the screen is off. Uses more battery. After the phone restarts, open PhotonVox once.</Body>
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
        <Text style={[styles.h2, { color: t.text }]}>911 on this phone</Text>
        <EmergencyText />
      </Card>

      <Card>
        <Text style={[styles.h2, { color: t.text }]}>About</Text>
        <Body>{`Version ${config?.versionName ?? '...'} (${config?.versionCode ?? '...'}), ${config?.debug === true ? 'debug' : 'release'} build`}</Body>
        {config !== undefined && config.commit !== '' && <Body sub>{`Commit ${config.commit}`}</Body>}
        <Body sub>{`Server: ${config?.apiOrigin !== undefined && config.apiOrigin !== '' ? config.apiOrigin : 'not set'}`}</Body>
        {!dev && config?.debug === true && <Button label="Developer settings" kind="quiet" onPress={() => setDev(true)} />}
        {dev && config?.debug === true && (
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
        {blocked !== '' && <Banner tone="urgent">{blocked}</Banner>}
        {!confirm && <Button kind="danger" label="Sign out" onPress={() => setConfirm(true)} />}
        {confirm && (
          <>
            <Body>Signing out erases this phone's key and settings. To use PhotonVox again, pair it with a new code.</Body>
            <View style={styles.row}>
              <Button kind="quiet" label="Cancel" style={styles.flex} onPress={() => setConfirm(false)} />
              <Button kind="danger" label={snap.busy ? 'Signing out...' : 'Sign out and erase'} disabled={snap.busy} style={styles.flex} onPress={() => void signOut()} />
            </View>
          </>
        )}
      </Card>
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, gap: 14 },
  h2: { fontSize: 17, fontWeight: '600' },
  row: { flexDirection: 'row', gap: 10, alignItems: 'center' },
  flex: { flex: 1 },
})
