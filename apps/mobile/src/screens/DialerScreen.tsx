// The dialer: a keypad, a number field (long-press pastes), Call, and the calls parked on the phone system.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native'
import { useHub, useNow, useSnapshot } from '../calling/HubProvider'
import { emergencyBanner } from '../emergency/notice'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { RingCheck } from '../ui/RingCheck'
import { useTheme } from '../ui/theme'
import { ago, outcomeText, partyText } from '../ui/text'

/** How often the cellular state is read again while the dialer shows. */
const DEVICE_CHECK_MS = 20_000
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'] as const

/** Who is parked in a slot: what the gateway says (parked_party), else what this phone knows of a call it parked; '' when neither. */
const partyOf = (p: { from?: { number: string; name?: string } }, mine: { number: string; name?: string } | undefined): string =>
  p.from !== undefined ? partyText(p.from) : mine === undefined ? '' : partyText(mine)

export function Keypad({ onKey }: { onKey: (k: string) => void }): React.JSX.Element {
  return (
    <View style={styles.pad}>
      {KEYS.map((k) => (
        <Button key={k} kind="quiet" label={k} accessibilityLabel={`key ${k}`} style={styles.key} onPress={() => onKey(k)} />
      ))}
    </View>
  )
}

export function DialerScreen({ initial = '', onCalled }: { initial?: string; onCalled?: () => void }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const now = useNow(snap.presence.parked.length > 0) // the "parked 3 min ago" lines tick
  const t = useTheme()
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
    <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
      <H1>Dialer</H1>
      {warning !== undefined && <Banner tone={snap.emergencyPath === 'none' ? 'urgent' : 'warn'}>{`${!connected && (snap.line?.name ?? '') !== '' ? `${snap.line?.name}: ` : ''}${warning}`}</Banner>}
      <RingCheck />
      <TextInput
        accessibilityLabel="Number to call"
        style={[styles.input, { color: t.text, borderColor: t.line, backgroundColor: t.card }]}
        value={number}
        onChangeText={setNumber}
        placeholder="Enter a number"
        placeholderTextColor={t.sub}
        keyboardType="phone-pad"
        autoCorrect={false}
        onSubmitEditing={() => void call()}
      />
      <Keypad onKey={(k) => setNumber((n) => n + k)} />
      <View style={styles.row}>
        <Button kind="quiet" label="Delete" style={styles.flex} onPress={() => setNumber((n) => n.slice(0, -1))} />
        <Button kind="ok" label="Call" style={styles.flex2} disabled={number.trim() === ''} onPress={() => void call()} />
      </View>
      {message !== '' && <Banner tone="info">{message}</Banner>}
      {snap.presence.parked.length > 0 && (
        <Card>
          <Text style={{ color: t.text, fontWeight: '600', fontSize: 16 }}>Parked calls</Text>
          {snap.presence.parked.map((p) => (
            <View key={p.slot} style={styles.row}>
              <View style={styles.flex}>
                <Body>{`Slot ${p.slot}`}</Body>
                <Body sub>{[partyOf(p, snap.parkedHere[p.slot]), ago(p.since, now) === '' ? '' : `parked ${ago(p.since, now)}`].filter((x) => x !== '').join(' · ')}</Body>
              </View>
              <Button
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
  scroll: { padding: 16, gap: 14 },
  input: { borderWidth: 1, borderRadius: 12, padding: 14, fontSize: 28, minHeight: 64, textAlign: 'center' },
  pad: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, justifyContent: 'center' },
  key: { width: '30%', minHeight: 64 },
  row: { flexDirection: 'row', gap: 10, alignItems: 'center' },
  flex: { flex: 1 },
  flex2: { flex: 2 },
})
