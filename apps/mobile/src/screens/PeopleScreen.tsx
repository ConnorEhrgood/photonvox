// People: the colleagues on the phone system and their states (PresenceWatcher; the gateway polls only while this shows). Tap to call.

import React, { useState } from 'react'
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native'
import { useHub, usePresenceWatch, useSnapshot } from '../calling/HubProvider'
import { Banner, Body, H1 } from '../ui/kit'
import { useTheme } from '../ui/theme'
import { PRESENCE_TEXT, outcomeText } from '../ui/text'

const STATUS_TEXT = {
  off: '',
  waiting: 'Waiting for the phone system...',
  live: '',
  stale: "The phone system can't read states right now. These are the last known.",
  unavailable: "The phone system can't say right now. Trying again.",
  not_supported: "This phone system doesn't show who is available.",
} as const

export function PeopleScreen({ onCalled }: { onCalled?: () => void }): React.JSX.Element {
  usePresenceWatch()
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [message, setMessage] = useState('')
  const own = snap.line?.extension
  const people = Object.values(snap.presence.states)
    .filter((s) => s.extension !== own)
    .sort((a, b) => a.extension.localeCompare(b.extension, undefined, { numeric: true }))
  const color = { available: t.ok, ringing: t.warn, on_call: t.danger, offline: t.sub } as const
  return (
    <ScrollView contentContainerStyle={styles.scroll}>
      <H1>People</H1>
      {STATUS_TEXT[snap.presence.status] !== '' && <Banner tone="warn">{STATUS_TEXT[snap.presence.status]}</Banner>}
      {message !== '' && <Banner tone="info">{message}</Banner>}
      {people.length === 0 && snap.presence.status === 'live' && <Body sub>No one else is on this phone system yet.</Body>}
      {people.map((p) => (
        <Pressable
          key={p.extension}
          accessibilityRole="button"
          accessibilityLabel={`Call extension ${p.extension}, ${PRESENCE_TEXT[p.state]}`}
          style={[styles.row, { backgroundColor: t.card, borderColor: t.line }]}
          onPress={() =>
            void hub.dial(p.extension).then((o) => {
              setMessage(outcomeText(o))
              if (o.kind === 'call') onCalled?.()
            })
          }
        >
          <View style={[styles.dot, { backgroundColor: color[p.state] }]} />
          <View style={styles.flex}>
            <Text style={{ color: t.text, fontSize: 18, fontWeight: '600' }}>{`Extension ${p.extension}`}</Text>
            <Text style={{ color: t.sub, fontSize: 14 }}>{PRESENCE_TEXT[p.state]}</Text>
          </View>
        </Pressable>
      ))}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, paddingTop: 40, gap: 10 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 64, borderRadius: 14, paddingHorizontal: 14, borderWidth: StyleSheet.hairlineWidth },
  dot: { width: 14, height: 14, borderRadius: 7 },
  flex: { flex: 1 },
})
