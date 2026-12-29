// The dialer: a keypad, a number field (long-press pastes), Call, and the calls parked on the phone system.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, View } from 'react-native'
import { useHub, useNow, useSnapshot } from '../calling/HubProvider'
import { emergencyBanner } from '../emergency/notice'
import { Banner, Body, Button, Card, H1, H2, Input } from '../ui/kit'
import { RingCheck } from '../ui/RingCheck'
import { TOUCH, space } from '../ui/theme'
import { ago, outcomeText, partyText } from '../ui/text'

/** How often the cellular state is read again while the dialer shows. */
const DEVICE_CHECK_MS = 20_000
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'] as const

/** Who is parked in a slot: what the gateway says (parked_party), else what this phone knows of a call it parked; '' when neither. */
const partyOf = (p: { from?: { number: string; name?: string } }, mine: { number: string; name?: string } | undefined): string =>
  p.from !== undefined ? partyText(p.from) : mine === undefined ? '' : partyText(mine)

export function Keypad({ onKey, compact }: { onKey: (k: string) => void; compact?: boolean }): React.JSX.Element {
  return (
    <View style={[styles.pad, compact === true ? styles.padCompact : null]}>
      {KEYS.map((k) => (
        <Button key={k} kind="secondary" big label={k} accessibilityLabel={`key ${k}`} style={[styles.key, compact === true ? styles.keyCompact : null]} onPress={() => onKey(k)} />
      ))}
    </View>
  )
}

/**
 * `compact` is for a short phone (AppShell, isCompact): smaller gaps, and the field and the keys at 56 dp, so the Call button shows without
 * scrolling under the brand row and the parked notice. A warning above the field (no 911 path, a ring problem) can still push Call down.
 */
export function DialerScreen({ initial = '', onCalled, compact = false }: { initial?: string; onCalled?: () => void; compact?: boolean }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const now = useNow(snap.presence.parked.length > 0) // the "parked 3 min ago" lines tick
  const [number, setNumber] = useState(initial)
  const [message, setMessage] = useState('')

  const call = async (): Promise<void> => {
    if (number.trim() === '') return
    const o = await hub.dial(number)
    setMessage(outcomeText(o))
    if (o.kind === 'call') {
      setNumber('')
      onCalled?.()
    }
  }

  const connected = snap.link === 'ready'
  const warning = emergencyBanner(snap.emergencyPath, connected, snap.hasPhone)
  // A phone can lose its cellular service while this screen is open, and the line above the keypad must stay true.
  useEffect(() => {
    void hub.refreshDevice()
    const h = setInterval(() => void hub.refreshDevice(), DEVICE_CHECK_MS)
    return () => clearInterval(h)
  }, [hub])
  return (
    <ScrollView contentContainerStyle={[styles.scroll, compact ? styles.scrollCompact : null]} keyboardShouldPersistTaps="handled">
      <H1>Dialer</H1>
      {warning !== undefined && <Banner tone={snap.emergencyPath === 'none' ? 'urgent' : 'warn'}>{`${!connected && (snap.line?.name ?? '') !== '' ? `${snap.line?.name}: ` : ''}${warning}`}</Banner>}
      <RingCheck />
      {/* The field, the keys and Call are one block: on a short phone it closes up (4 dp between its rows, as between the keys). */}
      <View testID="dial-block" style={[styles.dial, compact ? styles.dialCompact : null]}>
        <Input
          accessibilityLabel="Number to call"
          style={[styles.input, compact ? styles.inputCompact : null]}
          value={number}
          onChangeText={setNumber}
          placeholder="Enter a number"
          keyboardType="phone-pad"
          autoCorrect={false}
          onSubmitEditing={() => void call()}
        />
        <Keypad compact={compact} onKey={(k) => setNumber((n) => n + k)} />
        <View style={styles.row}>
          <Button kind="secondary" icon="backspace" label="Delete" style={styles.flex} onPress={() => setNumber((n) => n.slice(0, -1))} />
          <Button kind="call" icon="phone" label="Call" style={styles.flex2} disabled={number.trim() === ''} onPress={() => void call()} />
        </View>
      </View>
      {message !== '' && <Banner tone="info">{message}</Banner>}
      {snap.presence.parked.length > 0 && (
        <Card>
          <H2 icon="park">Parked calls</H2>
          {snap.presence.parked.map((p) => (
            <View key={p.slot} style={styles.row}>
              <View style={styles.flex}>
                <Body>{`Slot ${p.slot}`}</Body>
                <Body sub>{[partyOf(p, snap.parkedHere[p.slot]), ago(p.since, now) === '' ? '' : `parked ${ago(p.since, now)}`].filter((x) => x !== '').join(' · ')}</Body>
              </View>
              <Button
                kind="secondary"
                label="Pick up"
                accessibilityLabel={`Pick up slot ${p.slot}`}
                onPress={() => {
                  const o = hub.pickup(p.slot)
                  setMessage(outcomeText(o))
                  if (o.kind === 'call') onCalled?.()
                }}
              />
            </View>
          ))}
        </Card>
      )}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: space[4], gap: space[4] },
  scrollCompact: { paddingTop: space[1], paddingBottom: space[2], gap: space[2] },
  dial: { gap: space[4] },
  dialCompact: { gap: space[1] },
  input: { fontSize: 28, minHeight: 64, textAlign: 'center' },
  inputCompact: { minHeight: TOUCH, paddingVertical: space[2] },
  // Three to a row, from edge to edge, so the keys line up with the field above and the buttons below.
  pad: { flexDirection: 'row', flexWrap: 'wrap', rowGap: space[2], justifyContent: 'space-between' },
  padCompact: { rowGap: space[1] },
  key: { width: '31.8%', minHeight: 64 },
  keyCompact: { minHeight: TOUCH },
  row: { flexDirection: 'row', gap: space[2], alignItems: 'center' },
  flex: { flex: 1 },
  flex2: { flex: 2 },
})
