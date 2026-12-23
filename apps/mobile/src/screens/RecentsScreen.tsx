// Recents: the last 100 calls, kept on the phone until it signs out (hub.ts keepRecents). Call back is never offered for an emergency call. Opening this
// screen takes the missed-call notifications away.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, View } from 'react-native'
import { useHub, useNow, useSnapshot } from '../calling/HubProvider'
import type { RecentEntry } from '../calling/hub'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { useTheme } from '../ui/theme'
import { ago, clock, outcomeText } from '../ui/text'

const OUTCOME: Record<RecentEntry['outcome'], string> = {
  answered: '',
  missed: 'Missed',
  declined: 'Declined',
  unanswered: 'No answer',
  failed: 'Failed',
  phone_dialer: "Opened the phone's dialer",
  elsewhere: 'Answered on another phone',
}

export const describe = (r: RecentEntry): string => {
  const way = r.direction === 'in' ? 'Incoming' : 'Outgoing'
  const length = r.answeredAt !== undefined && r.endedAt !== undefined ? ` ${clock(r.endedAt - r.answeredAt)}` : ''
  return OUTCOME[r.outcome] !== '' ? `${way}, ${OUTCOME[r.outcome]}` : `${way}${length}`
}

export function RecentsScreen(): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const now = useNow(false, hub.now)
  const [message, setMessage] = useState('')
  useEffect(() => hub.seenRecents(), [hub])
  return (
    <ScrollView contentContainerStyle={styles.scroll}>
      <H1>Recents</H1>
      {message !== '' && <Banner tone="info">{message}</Banner>}
      {snap.recents.length === 0 && <Body sub>No calls yet.</Body>}
      {snap.recents.map((r) => (
        <Card key={r.id}>
          <View style={styles.row}>
            <View style={styles.flex}>
              <Text style={{ color: r.outcome === 'missed' ? t.danger : t.text, fontSize: 18, fontWeight: '600' }}>{r.name !== undefined && r.name !== '' ? r.name : r.number}</Text>
              <Body sub>{`${r.name !== undefined && r.name !== '' ? `${r.number}, ` : ''}${describe(r)}${r.emergency ? ', emergency' : ''}${r.startedAt > 0 ? `, ${ago(new Date(r.startedAt).toISOString(), now)}` : ''}`}</Body>
            </View>
            {!r.emergency && (
              <Button label="Call back" accessibilityLabel={`Call back ${r.number}`} onPress={() => void hub.callBack(r.id).then((o) => setMessage(outcomeText(o)))} />
            )}
          </View>
        </Card>
      ))}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, gap: 12 },
  row: { flexDirection: 'row', gap: 10, alignItems: 'center' },
  flex: { flex: 1 },
})
