// In-app calls: incoming (Answer/Decline; Telecom's own notification does the lock screen), and the call in progress with mute, audio route,
// hold, keypad (DTMF), transfer (blind and attended), park, hang up, the timer and the line label. Several calls: tap one to bring it forward.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native'
import type { CallView } from '@photonvox/calling'
import { useHub, useNow, useSnapshot } from '../calling/HubProvider'
import { noticeLine } from '../calling/noticeText'
import { EMERGENCY_TRY_DIALER, emergencyCallText } from '../emergency/notice'
import type { AudioRoute } from '../native/contract'
import { Banner, Body, Button, Card } from '../ui/kit'
import { useTheme } from '../ui/theme'
import { STATE_TEXT, clock, outcomeText } from '../ui/text'
import { Keypad } from './DialerScreen'

const ROUTE_LABEL: Record<AudioRoute, string> = { earpiece: 'Phone', speaker: 'Speaker', bluetooth: 'Bluetooth' }
const ACTIVE = new Set(['active', 'holding', 'held', 'resuming', 'transferring', 'parking'])

export const callLabel = (c: CallView): string => (c.remote.name !== undefined && c.remote.name !== '' ? c.remote.name : c.remote.number)

export function CallScreen({ onAddCall }: { onAddCall: () => void }): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [picked, setPicked] = useState<string | undefined>()
  const [pad, setPad] = useState(false)
  const [transfer, setTransfer] = useState(false)
  const [to, setTo] = useState('')
  const [message, setMessage] = useState('')
  const now = useNow(snap.calls.length > 0, hub.now)

  const calls = snap.calls
  const ringing = calls.filter((c) => c.state === 'ringing_in')
  const others = calls.filter((c) => c.state !== 'ringing_in')
  const focus = others.find((c) => c.id === picked) ?? others.find((c) => c.state === 'active') ?? others[0]

  // The panels belong to one call: when another comes forward they close.
  useEffect(() => {
    setPad(false)
    setTransfer(false)
    setMessage('')
  }, [focus?.id])

  const urgent = calls.map((c) => snap.notices[c.id]).filter((n) => n !== undefined).map((n) => noticeLine(n)).filter((l) => l.urgent)
  const emergency = calls.find((c) => c.emergency)
  // Its own dialer was tried first and failed, or there is none: then PhotonVox is all this device has.
  const tryDialer = emergency !== undefined && !ACTIVE.has(emergency.state) && emergency.state !== 'ending' && snap.hasPhone && !snap.dialerFailedCalls.includes(emergency.id)
  const line = snap.line !== undefined ? `${snap.line.name !== '' ? snap.line.name : snap.line.user}${snap.line.extension !== '' ? `, ext. ${snap.line.extension}` : ''}` : ''

  return (
    <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
      {urgent.map((u) => (
        <Banner key={u.text} tone="urgent">{u.text}</Banner>
      ))}
      {emergency !== undefined && <Banner tone="urgent">{emergencyCallText(snap.emergencyAddress, snap.dialerFailedCalls.includes(emergency.id))}</Banner>}
      {tryDialer && (
        <Card>
          <Body>{EMERGENCY_TRY_DIALER}</Body>
          <Button kind="danger" label="Open this phone's dialer" onPress={() => void hub.openPhone(emergency.remote.number).then((o) => setMessage(outcomeText(o)))} />
        </Card>
      )}
      {ringing.map((c) => (
        <Card key={c.id}>
          <Text style={[styles.small, { color: t.sub }]}>{calls.length > 1 ? 'Call waiting' : 'Incoming call'}</Text>
          <Text style={[styles.big, { color: t.text }]}>{callLabel(c)}</Text>
          {c.remote.name !== undefined && c.remote.name !== '' && <Body sub>{c.remote.number}</Body>}
          <View style={styles.row}>
            <Button kind="danger" label="Decline" style={styles.flex} onPress={() => hub.decline(c.id)} />
            <Button kind="ok" label="Answer" style={styles.flex} onPress={() => hub.answer(c.id)} />
          </View>
        </Card>
      ))}

      {focus !== undefined && (
        <Card>
          {line !== '' && <Text style={[styles.small, { color: t.sub }]}>{`Line: ${line}`}</Text>}
          <Text accessibilityRole="header" style={[styles.big, { color: t.text }]}>{callLabel(focus)}</Text>
          {focus.remote.name !== undefined && focus.remote.name !== '' && <Body sub>{focus.remote.number}</Body>}
          <Text style={[styles.status, { color: focus.state === 'held' ? t.warn : t.sub }]}>
            {STATE_TEXT[focus.state]}
            {ACTIVE.has(focus.state) && snap.times[focus.id]?.answeredAt !== undefined ? `  ${clock(now - (snap.times[focus.id]?.answeredAt ?? now))}` : ''}
            {focus.emergency ? '  (emergency)' : ''}
          </Text>
          {snap.tone === 'ringback' && focus.state !== 'active' && focus.direction === 'out' && <Body sub>Ringing the other end.</Body>}
          {snap.notices[focus.id] !== undefined && !noticeLine(snap.notices[focus.id] as never).urgent && <Banner tone="warn">{noticeLine(snap.notices[focus.id] as never).text}</Banner>}
          {message !== '' && <Banner tone="info">{message}</Banner>}

          <View style={styles.grid}>
            <Button label={focus.muted ? 'Unmute' : 'Mute'} kind="quiet" selected={focus.muted} style={styles.cell} onPress={() => hub.setMuted(focus.id, !focus.muted)} />
            <Button
              label={focus.state === 'held' ? 'Resume' : 'Hold'}
              kind="quiet"
              style={styles.cell}
              disabled={!(focus.state === 'active' || focus.state === 'held')}
              onPress={() => (focus.state === 'held' ? hub.resume(focus.id) : hub.hold(focus.id))}
            />
            <Button label="Keypad" kind="quiet" selected={pad} style={styles.cell} onPress={() => setPad((p) => !p)} />
            {!focus.emergency && <Button label="Transfer" kind="quiet" selected={transfer} style={styles.cell} onPress={() => setTransfer((p) => !p)} />}
            {!focus.emergency && (
              <Button
                label="Park"
                kind="quiet"
                style={styles.cell}
                disabled={focus.state !== 'active'}
                onPress={() => {
                  if (!hub.park(focus.id)) setMessage("The call can't be parked now.")
                }}
              />
            )}
            <Button label="Add call" kind="quiet" style={styles.cell} onPress={onAddCall} />
          </View>

          <View style={styles.row} accessibilityLabel="Audio">
            {snap.audio.available.map((r) => (
              <Button
                key={r}
                label={ROUTE_LABEL[r]}
                kind="quiet"
                selected={snap.audio.current === r}
                style={styles.flex}
                onPress={() => void hub.setAudioRoute(r).then((ok) => setMessage(ok ? '' : `${ROUTE_LABEL[r]} isn't available.`))}
              />
            ))}
          </View>

          {pad && <Keypad onKey={(k) => hub.dtmf(focus.id, k)} />}

          {transfer && !focus.emergency && (
            <View style={styles.panel}>
              <TextInput
                accessibilityLabel="Transfer to"
                style={[styles.input, { color: t.text, borderColor: t.line, backgroundColor: t.bg }]}
                value={to}
                onChangeText={setTo}
                placeholder="Transfer to (extension or number)"
                placeholderTextColor={t.sub}
                keyboardType="phone-pad"
              />
              <View style={styles.row}>
                <Button
                  label="Transfer now"
                  style={styles.flex}
                  disabled={to.trim() === ''}
                  onPress={() =>
                    void hub.transfer(focus.id, to.trim()).then((ok) => {
                      if (ok) setTransfer(false)
                      else setMessage("The call can't be transferred to that number now. An emergency number can never be a transfer target.")
                    })
                  }
                />
                <Button
                  label="Ask first"
                  kind="quiet"
                  style={styles.flex}
                  disabled={to.trim() === ''}
                  onPress={() =>
                    void hub.consult(focus.id, to.trim()).then((o) => {
                      setMessage(outcomeText(o))
                      if (o.kind === 'call') {
                        setTransfer(false)
                        setTo('')
                        setPicked(o.id)
                      }
                    })
                  }
                />
              </View>
            </View>
          )}

          {snap.consults[focus.id] !== undefined && (
            <View style={styles.panel}>
              <Body sub>You are asking first. Finish the transfer when they agree.</Body>
              <View style={styles.row}>
                <Button
                  label="Complete transfer"
                  style={styles.flex}
                  disabled={focus.state !== 'active'}
                  onPress={() => {
                    const original = snap.consults[focus.id] as string
                    if (!hub.attend(original, focus.id)) setMessage("The call can't be transferred now.")
                  }}
                />
                <Button
                  label="Cancel"
                  kind="quiet"
                  style={styles.flex}
                  onPress={() => {
                    const original = snap.consults[focus.id] as string
                    hub.hangup(focus.id)
                    hub.resume(original)
                    setPicked(original)
                  }}
                />
              </View>
            </View>
          )}

          <Button kind="danger" label="Hang up" onPress={() => hub.hangup(focus.id)} />
        </Card>
      )}

      {others.length > 1 && (
        <Card>
          <Text style={[styles.small, { color: t.sub }]}>Other calls</Text>
          {others
            .filter((c) => c.id !== focus?.id)
            .map((c) => (
              <Button key={c.id} kind="quiet" label={`${callLabel(c)}: ${STATE_TEXT[c.state]}`} onPress={() => setPicked(c.id)} />
            ))}
        </Card>
      )}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, gap: 14 },
  big: { fontSize: 30, fontWeight: '700' },
  small: { fontSize: 13 },
  status: { fontSize: 18 },
  row: { flexDirection: 'row', gap: 10 },
  flex: { flex: 1 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  cell: { width: '31%' },
  panel: { gap: 10 },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, fontSize: 18, minHeight: 56 },
})
