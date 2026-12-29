// In-app calls: incoming (Answer/Decline; Telecom's own notification does the lock screen), and the call in progress with mute, audio route,
// hold, keypad (DTMF), transfer (blind and attended), park, hang up, the timer and the line label. Several calls: tap one to bring it forward.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native'
import type { CallView, StateName } from '@photonvox/calling'
import { useHub, useNow, useSnapshot } from '../calling/HubProvider'
import { noticeLine } from '../calling/noticeText'
import { EMERGENCY_TRY_DIALER, emergencyCallText } from '../emergency/notice'
import type { AudioRoute } from '../native/contract'
import type { IconName } from '../ui/icons'
import { Banner, Body, Button, Card, Input, Line } from '../ui/kit'
import { TOUCH, space, useTheme } from '../ui/theme'
import { STATE_TEXT, clock, outcomeText } from '../ui/text'
import { Keypad } from './DialerScreen'

const ROUTE_LABEL: Record<AudioRoute, string> = { earpiece: 'Phone', speaker: 'Speaker', bluetooth: 'Bluetooth' }
const ROUTE_ICON: Record<AudioRoute, IconName> = { earpiece: 'handset', speaker: 'speaker', bluetooth: 'bluetooth' }
/** The shape that goes with a call's state word: a call on hold is told by its icon and its word, not by a color alone. */
const stateIcon = (s: StateName): IconName =>
  s === 'held' || s === 'holding' ? 'held' : s === 'active' ? 'calls' : s === 'ringing_in' ? 'incoming' : s === 'dialing' || s === 'ringing_out' || s === 'early' ? 'outgoing' : s === 'ending' || s === 'ended' ? 'hangup' : 'phone'
const ACTIVE = new Set(['active', 'holding', 'held', 'resuming', 'transferring', 'parking'])

export const callLabel = (c: CallView): string => (c.remote.name !== undefined && c.remote.name !== '' ? c.remote.name : c.remote.number)

/**
 * `compact` is for a short phone (AppShell, isCompact), as on the dialer: smaller gaps, and the stacked controls (the call grid, the audio
 * row) and the keypad's keys at 56 dp instead of 64, so Hang up sits no lower on a small phone than before the controls had icons.
 */
export function CallScreen({ onAddCall, compact = false }: { onAddCall: () => void; compact?: boolean }): React.JSX.Element {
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
  const card = compact ? styles.cardCompact : undefined
  // The phone's font size setting: above the default, the call grid and the audio row let a long word take a line of its own. On a short
  // phone that costs the grid a row, so there its words stand without their icons (the words are large), and Hang up stays on the screen.
  const largeType = useWindowDimensions().fontScale > 1
  const cell = [largeType ? styles.cellLarge : styles.cell, compact ? styles.controlCompact : null]
  const gridIcons = !(largeType && compact)

  return (
    <ScrollView contentContainerStyle={[styles.scroll, compact ? styles.scrollCompact : null]} keyboardShouldPersistTaps="handled">
      {urgent.map((u) => (
        <Banner key={u.text} tone="urgent">{u.text}</Banner>
      ))}
      {emergency !== undefined && <Banner tone="urgent">{emergencyCallText(snap.emergencyAddress, snap.dialerFailedCalls.includes(emergency.id))}</Banner>}
      {tryDialer && (
        <Card style={card}>
          <Body>{EMERGENCY_TRY_DIALER}</Body>
          <Button kind="danger" icon="phone" label="Open this phone's dialer" onPress={() => void hub.openPhone(emergency.remote.number).then((o) => setMessage(outcomeText(o)))} />
        </Card>
      )}
      {ringing.map((c) => (
        <Card key={c.id} edge="info" style={card}>
          <Line icon="incoming" sub iconColor={t.sevInfo} size={14}>{calls.length > 1 ? 'Call waiting' : 'Incoming call'}</Line>
          <Text style={[styles.big, { color: t.text }]}>{callLabel(c)}</Text>
          {c.remote.name !== undefined && c.remote.name !== '' && <Body sub>{c.remote.number}</Body>}
          {/* The same width side by side; when large type will not fit them both on a line, each takes a line of its own. */}
          <View style={styles.answerRow}>
            <Button kind="danger" pair icon="hangup" label="Decline" style={styles.answerButton} onPress={() => hub.decline(c.id)} />
            <Button kind="call" icon="phone" label="Answer" style={styles.answerButton} onPress={() => hub.answer(c.id)} />
          </View>
        </Card>
      ))}

      {focus !== undefined && (
        <Card style={card}>
          {line !== '' && <Text style={[styles.small, { color: t.textDim }]}>{`Line: ${line}`}</Text>}
          <Text accessibilityRole="header" style={[styles.big, { color: t.text }]}>{callLabel(focus)}</Text>
          {focus.remote.name !== undefined && focus.remote.name !== '' && <Body sub>{focus.remote.number}</Body>}
          <Line icon={stateIcon(focus.state)} sub={focus.state !== 'held'} iconColor={focus.state === 'held' ? t.sevWarning : undefined} size={18}>
            {STATE_TEXT[focus.state]}
            {ACTIVE.has(focus.state) && snap.times[focus.id]?.answeredAt !== undefined ? `  ${clock(now - (snap.times[focus.id]?.answeredAt ?? now))}` : ''}
            {focus.emergency ? '  (emergency)' : ''}
          </Line>
          {snap.tone === 'ringback' && focus.state !== 'active' && focus.direction === 'out' && <Body sub>Ringing the other end.</Body>}
          {snap.notices[focus.id] !== undefined && !noticeLine(snap.notices[focus.id] as never).urgent && <Banner tone="warn">{noticeLine(snap.notices[focus.id] as never).text}</Banner>}
          {message !== '' && <Banner tone="info">{message}</Banner>}

          <View style={[styles.grid, largeType ? styles.gridLarge : null]}>
            <Button label={focus.muted ? 'Unmute' : 'Mute'} icon={gridIcons ? (focus.muted ? 'micOff' : 'mic') : undefined} stack kind="secondary" selected={focus.muted} style={cell} onPress={() => hub.setMuted(focus.id, !focus.muted)} />
            <Button
              label={focus.state === 'held' ? 'Resume' : 'Hold'}
              icon={gridIcons ? (focus.state === 'held' ? 'resume' : 'hold') : undefined}
              stack
              kind="secondary"
              style={cell}
              disabled={!(focus.state === 'active' || focus.state === 'held')}
              onPress={() => (focus.state === 'held' ? hub.resume(focus.id) : hub.hold(focus.id))}
            />
            <Button label="Keypad" icon={gridIcons ? 'numbers' : undefined} stack kind="secondary" selected={pad} style={cell} onPress={() => setPad((p) => !p)} />
            {!focus.emergency && <Button label="Transfer" icon={gridIcons ? 'transfer' : undefined} stack kind="secondary" selected={transfer} style={cell} onPress={() => setTransfer((p) => !p)} />}
            {!focus.emergency && (
              <Button
                label="Park"
                icon={gridIcons ? 'park' : undefined}
                stack
                kind="secondary"
                style={cell}
                disabled={focus.state !== 'active'}
                onPress={() => {
                  if (!hub.park(focus.id)) setMessage("The call can't be parked now.")
                }}
              />
            )}
            <Button label="Add call" icon={gridIcons ? 'addCall' : undefined} stack kind="secondary" style={cell} onPress={onAddCall} />
          </View>

          {/* The route in use shows a check in place of its icon, as well as the soft accent: not a color alone. */}
          <View style={largeType ? styles.wrapRow : styles.row} accessibilityLabel="Audio">
            {snap.audio.available.map((r) => (
              <Button
                key={r}
                label={ROUTE_LABEL[r]}
                icon={snap.audio.current === r ? 'check' : ROUTE_ICON[r]}
                stack
                kind="secondary"
                selected={snap.audio.current === r}
                style={[largeType ? styles.route : styles.flex, compact ? styles.controlCompact : null]}
                onPress={() => void hub.setAudioRoute(r).then((ok) => setMessage(ok ? '' : `${ROUTE_LABEL[r]} isn't available.`))}
              />
            ))}
          </View>

          {pad && <Keypad compact={compact} onKey={(k) => hub.dtmf(focus.id, k)} />}

          {transfer && !focus.emergency && (
            <View style={styles.panel}>
              <Input accessibilityLabel="Transfer to" value={to} onChangeText={setTo} placeholder="Transfer to (extension or number)" keyboardType="phone-pad" />
              <View style={styles.row}>
                <Button
                  label="Transfer now"
                  icon="transfer"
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
                  kind="secondary"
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
                  kind="secondary"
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

          <Button kind="danger" icon="hangup" label="Hang up" onPress={() => hub.hangup(focus.id)} />
        </Card>
      )}

      {others.length > 1 && (
        <Card style={card}>
          <Text style={[styles.small, { color: t.textDim }]}>Other calls</Text>
          {others
            .filter((c) => c.id !== focus?.id)
            .map((c) => (
              <Button key={c.id} kind="secondary" icon={stateIcon(c.state)} label={`${callLabel(c)}: ${STATE_TEXT[c.state]}`} onPress={() => setPicked(c.id)} />
            ))}
        </Card>
      )}
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: space[4], gap: space[4] },
  scrollCompact: { paddingVertical: space[2], gap: space[2] },
  cardCompact: { gap: space[2] },
  big: { fontSize: 30, fontWeight: '700' },
  small: { fontSize: 14 },
  row: { flexDirection: 'row', gap: space[2] },
  answerRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space[2] },
  // Each at least half the row (less the gap), never narrower than its one-line label: two that do not fit wrap, and then fill the line.
  answerButton: { flexGrow: 1, flexShrink: 0, flexBasis: 'auto', minWidth: '45%' },
  flex: { flex: 1 },
  // Three to a row, from edge to edge of the card, so the grid lines up with the rows under it.
  grid: { flexDirection: 'row', flexWrap: 'wrap', rowGap: space[2], justifyContent: 'space-between' },
  cell: { width: '31.8%', minHeight: 64 },
  // With the phone's font size set larger: a cell is never narrower than its word. A word that does not fit takes the next line, and the
  // cells of a line share it, so no word is cut ("Key..."); the audio routes the same way.
  gridLarge: { justifyContent: 'flex-start', columnGap: space[2] },
  cellLarge: { flexGrow: 1, flexShrink: 0, flexBasis: 'auto', minWidth: '30%', minHeight: 64 },
  wrapRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space[2] },
  route: { flexGrow: 1, flexShrink: 0, flexBasis: 'auto', minWidth: '30%' },
  // 56 dp (the touch size) instead of the 64 the icon and the word make with the usual padding, as the tabs have it on a short phone.
  controlCompact: { minHeight: TOUCH, paddingVertical: space[1] },
  panel: { gap: space[3] },
})
