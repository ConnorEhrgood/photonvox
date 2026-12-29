// Settings: the account (line, connection), "Stay connected", the microphone, the server fields for developers, the version, sign out,
// and at the bottom the open-source notices (NoticesScreen, in place of Settings until Back).

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Switch, Text, View } from 'react-native'
import { CallingHub } from '../calling/hub'
import { useHub, useSnapshot } from '../calling/HubProvider'
import type { NativeBundle } from '../native/registry'
import { runSelfTest } from '../selftest'
import type { SelfTestRow } from '../selftest'
import { INPUT_MESSAGES, parsePairInput } from '../pairing/link'
import type { IconName } from '../ui/icons'
import { Badge, Banner, Body, Button, Card, H1, H2, Line } from '../ui/kit'
import type { Tone } from '../ui/kit'
import { RingCheck } from '../ui/RingCheck'
import { NOTICES_TEXT } from '../ui/text'
import { space, useTheme } from '../ui/theme'
import { DevSettings } from './DevSettings'
import { EmergencyText } from './EmergencyNoticeScreen'
import { NoticesScreen } from './NoticesScreen'

/** How the connection shows beside its words (CallingHub.linkText): connected, on its way, or not. Never the color alone. */
export function linkBadge(link: string): { tone: Tone; icon: IconName } {
  if (link === 'ready') return { tone: 'ok', icon: 'ok' }
  if (link === 'connecting' || link === 'waiting') return { tone: 'info', icon: 'connecting' }
  return { tone: 'warn', icon: 'disconnected' }
}

export function SettingsScreen({ bundle, pending, onPendingDone }: { bundle: NativeBundle; pending?: string | undefined; onPendingDone?: () => void }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [dev, setDev] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [rows, setRows] = useState<SelfTestRow[] | undefined>()
  const [error, setError] = useState('')
  const [blocked, setBlocked] = useState('')
  const [notices, setNotices] = useState(false)
  // A pairing link that arrives waits here for the person's say: it is never hidden behind the notices.
  useEffect(() => {
    if (pending !== undefined) setNotices(false)
  }, [pending])
  const config = snap.config
  const line = snap.line
  const link = linkBadge(snap.link)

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

  if (notices && pending === undefined) return <NoticesScreen onClose={() => setNotices(false)} />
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
          <Button label="Ignore" kind="secondary" style={styles.flex} onPress={() => onPendingDone?.()} />
        </View>
      )}
      {snap.banner !== undefined && <Banner tone="warn">{snap.banner.text}</Banner>}
      {(snap.link === 'not_recognized' || snap.link === 'replaced') && <Button kind={pending === undefined ? 'primary' : 'secondary'} label={snap.link === 'replaced' ? 'Use it here' : 'Try again'} onPress={() => hub.reconnect()} />}

      <Card edge={link.tone}>
        <H2>Account</H2>
        <Body>{line === undefined ? '' : `${line.name !== '' ? line.name : line.user}${line.extension !== '' ? `, extension ${line.extension}` : ''}`}</Body>
        <Badge testID="link-state" label={CallingHub.linkText(snap.link)} tone={link.tone} icon={link.icon} />
      </Card>

      {snap.ringProblems.length > 0 && (
        <Card>
          <H2>Can this phone ring?</H2>
          <RingCheck all />
        </Card>
      )}

      <Card>
        <View style={styles.row}>
          <View style={styles.flex}>
            <H2>Stay connected</H2>
            <Body sub>Keeps PhotonVox running in the background, so calls ring while you use other apps or the screen is off. Uses more battery. After the phone restarts, open PhotonVox once.</Body>
          </View>
          <Switch
            accessibilityLabel="Stay connected"
            value={snap.stayConnected}
            onValueChange={(v) => void stay(v)}
            trackColor={{ false: t.borderStrong, true: t.accentStrong }}
            thumbColor={t.text}
          />
        </View>
        {error !== '' && <Banner tone="warn">{error}</Banner>}
        {snap.micDenied && (
          <>
            <Banner tone="warn">The microphone is off for PhotonVox, so calls can't carry your voice.</Banner>
            <Button kind="secondary" icon="mic" label="Allow the microphone" onPress={() => void hub.requestMicrophone()} />
          </>
        )}
      </Card>

      <Card>
        <H2>911 on this phone</H2>
        <EmergencyText />
      </Card>

      <Card>
        <H2>About</H2>
        <Body>{`Version ${config?.versionName ?? '...'} (${config?.versionCode ?? '...'}), ${config?.debug === true ? 'debug' : 'release'} build`}</Body>
        {config !== undefined && config.commit !== '' && <Body sub>{`Commit ${config.commit}`}</Body>}
        <Body sub>{`Server: ${config?.apiOrigin !== undefined && config.apiOrigin !== '' ? config.apiOrigin : 'not set'}`}</Body>
        {!dev && config?.debug === true && <Button label="Developer settings" kind="secondary" onPress={() => setDev(true)} />}
        {dev && config?.debug === true && (
          <DevSettings
            config={config}
            build={bundle.buildConfig}
            store={bundle.native.secureStore}
            onSaved={(c) => hub.setConfig(c)}
            onClose={() => setDev(false)}
          />
        )}
        <Button label="Run diagnostics" kind="secondary" onPress={() => void runSelfTest(bundle.native).then(setRows)} />
        {rows?.map((r) => (
          <View key={r.module} style={styles.result}>
            <Text style={[styles.module, { color: t.text }]}>{r.module}</Text>
            <Line icon={r.outcome === 'ok' ? 'ok' : 'warning'} iconColor={r.outcome === 'ok' ? t.sevOk : t.sevWarning} sub={r.outcome === 'ok'} size={14}>
              {r.detail}
            </Line>
          </View>
        ))}
      </Card>

      <Card>
        {blocked !== '' && <Banner tone="urgent">{blocked}</Banner>}
        {!confirm && <Button kind="danger" icon="signout" label="Sign out" onPress={() => setConfirm(true)} />}
        {confirm && (
          <>
            <Body>Signing out erases this phone's key and settings. To use PhotonVox again, pair it with a new code.</Body>
            <View style={styles.row}>
              <Button kind="secondary" label="Cancel" style={styles.flex} onPress={() => setConfirm(false)} />
              <Button kind="danger" label={snap.busy ? 'Signing out...' : 'Sign out and erase'} disabled={snap.busy} style={styles.flex} onPress={() => void signOut()} />
            </View>
          </>
        )}
      </Card>

      <Button testID="open-source-notices" kind="secondary" label={NOTICES_TEXT.heading} onPress={() => setNotices(true)} />
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: space[4], gap: space[4] },
  row: { flexDirection: 'row', gap: space[3], alignItems: 'center' },
  flex: { flex: 1, gap: space[1] },
  result: { gap: 2 },
  module: { fontSize: 14, fontWeight: '600' },
})
