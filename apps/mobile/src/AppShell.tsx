// The app's frame: which screen shows. Not paired: the Pair screen. Paired: four tabs (Dialer, Recents, People, Settings), and the call
// screen takes over while a call is up or ringing. Before the tabs show for the first time, the 911 notice does (never in the way of a call). A pairing link the system opens goes to Pair, which shows it and waits for a tap (or, when
// paired, to Settings, which asks). The frame also owns the system-bar insets: the app draws edge to edge, so the status bar and the
// navigation bar would otherwise cover the screens' top and the tab bar (src/ui/insets.ts).

import React, { useEffect, useState } from 'react'
import { AppState, Linking, StatusBar, StyleSheet, Text, View } from 'react-native'
import { useHub, usePresenceWatch, useSnapshot } from './calling/HubProvider'
import type { NativeBundle } from './native/registry'
import { CallScreen } from './screens/CallScreen'
import { DialerScreen } from './screens/DialerScreen'
import { EmergencyFailedBanner } from './screens/EmergencyFailedBanner'
import { EmergencyNoticeScreen } from './screens/EmergencyNoticeScreen'
import { PairScreen } from './screens/PairScreen'
import { PeopleScreen } from './screens/PeopleScreen'
import { RecentsScreen } from './screens/RecentsScreen'
import { SettingsScreen } from './screens/SettingsScreen'
import { isCallback } from './auth/oidc'
import { signInConfig } from './config'
import { Banner, Button } from './ui/kit'
import { useInsets } from './ui/insets'
import { useTheme } from './ui/theme'
import { partyText } from './ui/text'

type Tab = 'dialer' | 'recents' | 'people' | 'settings'
const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'dialer', label: 'Dialer' },
  { id: 'recents', label: 'Recents' },
  { id: 'people', label: 'People' },
  { id: 'settings', label: 'Settings' },
]

/** The presence watch while the dialer (its parked calls) or the People list shows: one watch across the two, so switching between them asks nothing. */
function PresenceWatch(): null {
  usePresenceWatch()
  return null
}

const isPairLink = (url: string | null | undefined): url is string => url != null && /^photonvox:\/\/pair/iu.test(url)

export function AppShell({ bundle }: { bundle: NativeBundle }): React.JSX.Element {
  const snap = useSnapshot()
  const hub = useHub()
  const t = useTheme()
  const [tab, setTab] = useState<Tab>('dialer')
  const [adding, setAdding] = useState(false)
  const insets = useInsets()
  // `n` counts the links that arrived, so a newer one (even the same text) replaces what the Pair screen shows.
  const [linked, setLinked] = useState<{ url: string; n: number } | undefined>()
  const link = linked?.url
  const setLink = (url: string | undefined): void => setLinked((p) => (url === undefined ? undefined : { url, n: (p?.n ?? 0) + 1 }))

  useEffect(() => {
    const redirect = signInConfig(bundle.buildConfig)?.redirect // read from the build: the redirect may start the app, before the hub has its config
    const arrived = (u: string | null | undefined): void => {
      if (isPairLink(u)) setLink(u)
      else if (u != null && isCallback(u, redirect)) void hub.signInFinish(u) // the PhotonID sign-in's redirect: never to the Pair field
    }
    void Linking.getInitialURL().then(arrived).catch(() => undefined)
    const sub = Linking.addEventListener('url', (e) => arrived(e.url))
    return () => sub.remove()
  }, [hub, bundle])

  // A link used to pair is spent; one that arrives on a paired phone waits in Settings for the person's say.
  const phase = snap.phase
  const before = React.useRef(phase)
  useEffect(() => {
    if (phase === 'paired' && before.current === 'unpaired') setLink(undefined)
    before.current = phase
  }, [phase])
  useEffect(() => {
    if (link !== undefined && phase === 'paired') setTab('settings')
  }, [link, phase])

  // A new call brings the call screen back (after "Add call" took the person to the dialer).
  const count = snap.calls.length
  useEffect(() => {
    if (count === 0) setAdding(false)
  }, [count])

  // Over the lock screen only the call screen may be reachable (MainActivity shows the app there only while a call exists). Leaving the call
  // screen (Add call) asks the phone to be unlocked first; and when the app goes to the background (the screen was locked, the person went
  // elsewhere) the app returns to the call screen, so a locked phone never wakes on the dialer or the tabs.
  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => s !== 'active' && setAdding(false))
    return () => sub.remove()
  }, [])
  const addCall = (): void => {
    void hub.requestUnlock().then((ok) => {
      if (!ok) return
      setTab('dialer')
      setAdding(true)
    })
  }

  let body: React.JSX.Element
  let tabbed = false
  if (snap.phase === 'loading') body = <View style={styles.center}><Text style={{ color: t.sub }}>Starting...</Text></View>
  else if (snap.phase === 'unpaired') body = <PairScreen initial={link ?? ''} linkKey={linked?.n ?? 0} />
  else if (count > 0 && !adding) body = <CallScreen onAddCall={addCall} />
  else if (!snap.emergencyConfirmed) {
    body = (
      <View style={styles.flex}>
        <View style={styles.flex}><EmergencyNoticeScreen /></View>
        {adding && <Button kind="quiet" label="Back to the call" style={styles.back} onPress={() => setAdding(false)} />}
      </View>
    )
  }
  else {
    tabbed = true
    const back = (): void => setAdding(false)
    body = (
      <View style={styles.flex}>
        {snap.lastPark !== undefined && (
          <Banner tone="info">
            {snap.lastPark.slot === null ? 'The call is parked.' : `${partyText(snap.lastPark)} is parked in slot ${snap.lastPark.slot}. Pick it up from the dialer.`}
          </Banner>
        )}
        <View style={styles.flex}>
          {(tab === 'dialer' || tab === 'people') && <PresenceWatch />}
          {tab === 'dialer' && <DialerScreen onCalled={back} />}
          {tab === 'recents' && <RecentsScreen />}
          {tab === 'people' && <PeopleScreen onCalled={back} />}
          {tab === 'settings' && <SettingsScreen bundle={bundle} pending={link} onPendingDone={() => setLink(undefined)} />}
        </View>
        {adding && <Button kind="quiet" label="Back to the call" style={styles.back} onPress={back} />}
        <View testID="tab-bar" style={[styles.tabs, { backgroundColor: t.card, borderColor: t.line, paddingBottom: 8 + insets.bottom }]} accessibilityRole="tablist">
          {TABS.map((x) => (
            <Button key={x.id} label={x.label} kind="quiet" selected={tab === x.id} style={styles.tab} onPress={() => setTab(x.id)} />
          ))}
        </View>
      </View>
    )
  }
  return (
    <View
      testID="app-frame"
      style={[styles.flex, { backgroundColor: t.bg, paddingTop: insets.top, paddingLeft: insets.left, paddingRight: insets.right, paddingBottom: tabbed ? 0 : insets.bottom }]}
    >
      <StatusBar barStyle={t.dark ? 'light-content' : 'dark-content'} />
      {(count === 0 || adding) && <EmergencyFailedBanner />}
      {body}
    </View>
  )
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  tabs: { flexDirection: 'row', gap: 6, padding: 8, borderTopWidth: StyleSheet.hairlineWidth },
  tab: { flex: 1, paddingHorizontal: 4 },
  back: { marginHorizontal: 16, marginBottom: 8 },
})
