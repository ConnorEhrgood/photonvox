// The app's frame: which screen shows. Not paired: the Pair screen. Paired: four tabs (Dialer, Recents, People, Settings), and the call
// screen takes over while a call is up or ringing. Before the tabs show for the first time, the 911 notice does (never in the way of a call). A pairing link the system opens goes to Pair, which shows it and waits for a tap (or, when
// paired, to Settings, which asks). The frame also owns the system-bar insets: the app draws edge to edge, so the status bar and the
// navigation bar would otherwise cover the screens' top and the tab bar (src/ui/insets.ts).
//
// Every tab starts with the same brand row (the mark and the name, kit.tsx Brand, fed by src/ui/brand.ts), like the top bar of the web
// products on a phone. The call screen, the 911 notice and the Pair screen have no brand row: nothing there may push a control or a
// warning down. On a short phone the frame goes compact, so the dialer's Call button needs no scrolling (isCompact below).

import React, { useEffect, useState } from 'react'
import { AppState, Linking, StatusBar, StyleSheet, Text, View, useWindowDimensions } from 'react-native'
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
import type { IconName } from './ui/icons'
import { Banner, Brand, Button } from './ui/kit'
import { useInsets } from './ui/insets'
import { space, useTheme } from './ui/theme'
import { partyText } from './ui/text'

type Tab = 'dialer' | 'recents' | 'people' | 'settings'
const TABS: Array<{ id: Tab; label: string; icon: IconName }> = [
  { id: 'dialer', label: 'Dialer', icon: 'numbers' },
  { id: 'recents', label: 'Recents', icon: 'history' },
  { id: 'people', label: 'People', icon: 'people' },
  { id: 'settings', label: 'Settings', icon: 'settings' },
]

/** The presence watch while the dialer (its parked calls) or the People list shows: one watch across the two, so switching between them asks nothing. */
function PresenceWatch(): null {
  usePresenceWatch()
  return null
}

/**
 * The height (dp, inside the system bars) the tabs need at their full sizes. Measured in the preview on a 360 dp wide phone: the brand row
 * (41), a parked notice of two lines (76), the dialer down to Call (492) and the tab bar (81) come to 690; one more line of notice is 21.
 * A frame with less is compact: smaller gaps, a slimmer brand row and tab bar, a 56 dp number field and keys (on the call screen: smaller
 * gaps, the stacked controls and the keys at 56 dp). Touch targets stay 56 dp and no type gets smaller. Compact, the same stack is 558
 * (33, 64, 396, 65): a 360 by 640 phone with a 24 dp status bar and a 48 dp three-button bar has 568 (preview scene dialer-small-buttons).
 */
export const ROOMY_HEIGHT = 712
export const isCompact = (frameHeight: number, insets: { top: number; bottom: number }): boolean => frameHeight - insets.top - insets.bottom < ROOMY_HEIGHT

const isPairLink = (url: string | null | undefined): url is string => url != null && /^photonvox:\/\/pair/iu.test(url)

export function AppShell({ bundle }: { bundle: NativeBundle }): React.JSX.Element {
  const snap = useSnapshot()
  const hub = useHub()
  const t = useTheme()
  const [tab, setTab] = useState<Tab>('dialer')
  const [adding, setAdding] = useState(false)
  const insets = useInsets()
  // The frame's own height once it is laid out (the truth on any phone); the window's until then.
  const windowHeight = useWindowDimensions().height
  const [frameHeight, setFrameHeight] = useState<number | undefined>()
  const compact = isCompact(frameHeight ?? windowHeight, insets)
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
  if (snap.phase === 'loading') body = <View style={styles.center}><Text style={[styles.starting, { color: t.textDim }]}>Starting...</Text></View>
  else if (snap.phase === 'unpaired') body = <PairScreen initial={link ?? ''} linkKey={linked?.n ?? 0} />
  else if (count > 0 && !adding) body = <CallScreen onAddCall={addCall} compact={compact} />
  else if (!snap.emergencyConfirmed) {
    body = (
      <View style={styles.flex}>
        <View style={styles.flex}><EmergencyNoticeScreen /></View>
        {adding && <Button kind="secondary" icon="calls" label="Back to the call" style={styles.back} onPress={() => setAdding(false)} />}
      </View>
    )
  }
  else {
    tabbed = true
    const back = (): void => setAdding(false)
    body = (
      <View style={styles.flex}>
        {/* The same row in the same place on every tab, so nothing jumps when the tab changes. */}
        <View testID="brand-bar" style={[styles.brandBar, compact ? styles.brandBarCompact : null, { backgroundColor: t.surface, borderColor: t.border }]}>
          <Brand />
        </View>
        {snap.lastPark !== undefined && (
          <View style={[styles.notice, compact ? styles.noticeCompact : null]}>
            <Banner tone="info" dense={compact}>
              {snap.lastPark.slot === null ? 'The call is parked.' : `${partyText(snap.lastPark)} is parked in slot ${snap.lastPark.slot}. Pick it up from the dialer.`}
            </Banner>
          </View>
        )}
        <View style={styles.flex}>
          {(tab === 'dialer' || tab === 'people') && <PresenceWatch />}
          {tab === 'dialer' && <DialerScreen onCalled={back} compact={compact} />}
          {tab === 'recents' && <RecentsScreen />}
          {tab === 'people' && <PeopleScreen onCalled={back} />}
          {tab === 'settings' && <SettingsScreen bundle={bundle} pending={link} onPendingDone={() => setLink(undefined)} />}
        </View>
        {adding && <Button kind="secondary" icon="calls" label="Back to the call" style={styles.back} onPress={back} />}
        {/* The page you are on is the soft accent pill: its icon in the accent, its word in the text color. */}
        <View
          testID="tab-bar"
          style={[styles.tabs, compact ? styles.tabsCompact : null, { backgroundColor: t.surface, borderColor: t.border, paddingBottom: (compact ? space[1] : space[2]) + insets.bottom }]}
          accessibilityRole="tablist"
        >
          {TABS.map((x) => (
            <Button key={x.id} label={x.label} icon={x.icon} stack kind="ghost" selected={tab === x.id} style={[styles.tab, compact ? styles.tabCompact : null]} onPress={() => setTab(x.id)} />
          ))}
        </View>
      </View>
    )
  }
  const failedShows = (count === 0 || adding) && snap.emergencyFailed !== undefined
  return (
    <View
      testID="app-frame"
      onLayout={(e) => setFrameHeight(e.nativeEvent.layout.height)}
      style={[styles.flex, { backgroundColor: t.bg, paddingTop: insets.top, paddingLeft: insets.left, paddingRight: insets.right, paddingBottom: tabbed ? 0 : insets.bottom }]}
    >
      <StatusBar barStyle={t.dark ? 'light-content' : 'dark-content'} />
      {/* Above the brand row the status bar's area has the row's surface (as the tab bar has under the navigation bar), unless the 911 banner stands between the two. */}
      {tabbed && !failedShows && <View testID="status-fill" pointerEvents="none" style={[styles.statusFill, { height: insets.top, backgroundColor: t.surface }]} />}
      {(count === 0 || adding) && <EmergencyFailedBanner />}
      {body}
    </View>
  )
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  starting: { fontSize: 16 },
  // After .ph-topbar: the surface, a hairline under it, the brand inside. 16 dp at the sides, in line with the screens' content.
  brandBar: { paddingHorizontal: space[4], paddingVertical: space[2], borderBottomWidth: 1 },
  brandBarCompact: { paddingVertical: space[1] },
  statusFill: { position: 'absolute', top: 0, left: 0, right: 0 },
  notice: { paddingHorizontal: space[4], paddingTop: space[2] },
  noticeCompact: { paddingTop: space[1] },
  tabs: { flexDirection: 'row', gap: space[1], padding: space[2], borderTopWidth: 1 },
  tabsCompact: { paddingTop: space[1] },
  tab: { flex: 1 },
  // 56 dp high (the touch size) instead of the 64 the icon and the word make with the usual padding.
  tabCompact: { paddingVertical: space[1] },
  back: { marginHorizontal: space[4], marginBottom: space[2] },
})
