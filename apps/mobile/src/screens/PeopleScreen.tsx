// People: the colleagues on the phone system and their states (PresenceWatcher; the gateway polls only while this shows). Tap to call.
// A state is a badge: a word, an icon and a color that say the same (the web app's mapping, web/src/calling/copy.ts). States that may be
// out of date lose their color and get a dashed edge.

import React, { useState } from 'react'
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native'
import { useHub, usePresenceWatch, useSnapshot } from '../calling/HubProvider'
import type { IconName } from '../ui/icons'
import { Badge, Banner, Empty, H1 } from '../ui/kit'
import type { Tone } from '../ui/kit'
import { radius, space, useTheme } from '../ui/theme'
import { PRESENCE_TEXT, outcomeText } from '../ui/text'

const STATUS_TEXT = {
  off: '',
  waiting: 'Waiting for the phone system...',
  live: '',
  stale: "The phone system can't read states right now. These are the last known.",
  unavailable: "The phone system can't say right now. Trying again.",
  not_supported: "This phone system doesn't show who is available.",
} as const

/** How each state shows. Offline has no status color: it is not a fault. */
export const PRESENCE_BADGE: Record<keyof typeof PRESENCE_TEXT, { tone: Tone; icon: IconName }> = {
  available: { tone: 'ok', icon: 'phone' },
  ringing: { tone: 'info', icon: 'events' },
  on_call: { tone: 'warn', icon: 'calls' },
  offline: { tone: 'neutral', icon: 'phone' },
}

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
  const stale = snap.presence.status === 'stale'
  return (
    <ScrollView contentContainerStyle={styles.scroll}>
      <H1>People</H1>
      {STATUS_TEXT[snap.presence.status] !== '' && <Banner tone="warn">{STATUS_TEXT[snap.presence.status]}</Banner>}
      {message !== '' && <Banner tone="info">{message}</Banner>}
      {people.length === 0 && snap.presence.status === 'live' && <Empty>No one else is on this phone system yet.</Empty>}
      {people.map((p) => (
        <Pressable
          key={p.extension}
          accessibilityRole="button"
          accessibilityLabel={`Call extension ${p.extension}, ${PRESENCE_TEXT[p.state]}`}
          style={({ pressed }) => [styles.row, { backgroundColor: pressed ? t.surfaceHover : t.surface, borderColor: t.border }]}
          onPress={() =>
            void hub.dial(p.extension).then((o) => {
              setMessage(outcomeText(o))
              if (o.kind === 'call') onCalled?.()
            })
          }
        >
          <Text style={[styles.name, { color: t.text }]}>{`Extension ${p.extension}`}</Text>
          <View>
            <Badge label={PRESENCE_TEXT[p.state]} tone={stale ? 'neutral' : PRESENCE_BADGE[p.state].tone} icon={PRESENCE_BADGE[p.state].icon} dashed={stale} />
          </View>
        </Pressable>
      ))}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: space[4], gap: space[2] },
  row: { flexDirection: 'row', alignItems: 'center', gap: space[3], minHeight: 64, borderRadius: radius.md, paddingHorizontal: space[4], paddingVertical: space[2], borderWidth: 1 },
  name: { flex: 1, fontSize: 18, fontWeight: '600' },
})
