// The 911 notice (December audit, APP-2): what 911 does on this phone, shown once before the app is used and again when its text changes. The words are
// in src/emergency/notice.ts (a draft for the attorney). It never stands between a person and a call: a call that rings or is up has the call screen,
// and 911 can be called from here before anything is confirmed.

import React, { useState } from 'react'
import { ScrollView, StyleSheet } from 'react-native'
import { useHub, useSnapshot } from '../calling/HubProvider'
import { EMERGENCY_NOTICE_TITLE, EMERGENCY_NOTICE_VERSION, emergencyNotice, emergencyNow, isDraftNotice } from '../emergency/notice'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { space } from '../ui/theme'
import { outcomeText } from '../ui/text'

/** The notice's text, for this screen and for Settings, where it can be read again. */
export function EmergencyText(): React.JSX.Element {
  const snap = useSnapshot()
  return (
    <>
      {emergencyNotice(snap.emergencyAddress).map((p) => (
        <Body key={p}>{p}</Body>
      ))}
      <Banner tone={snap.emergencyPath === 'dialer' ? 'info' : 'warn'}>{emergencyNow(snap.emergencyPath, snap.hasPhone)}</Banner>
      {isDraftNotice() && <Body sub testID="emergency-draft">{`Draft text, not final (${EMERGENCY_NOTICE_VERSION}).`}</Body>}
    </>
  )
}

export function EmergencyNoticeScreen(): React.JSX.Element {
  const hub = useHub()
  const [message, setMessage] = useState('')
  return (
    <ScrollView testID="emergency-notice" contentContainerStyle={styles.scroll}>
      <H1>{EMERGENCY_NOTICE_TITLE}</H1>
      <Card>
        <EmergencyText />
      </Card>
      <Button label="I have read this" onPress={() => void hub.confirmEmergency()} />
      <Button kind="danger" icon="phone" label="Call 911 now" onPress={() => void hub.dial('911').then((o) => setMessage(outcomeText(o)))} />
      {message !== '' && <Banner tone="info">{message}</Banner>}
    </ScrollView>
  )
}

const styles = StyleSheet.create({ scroll: { padding: space[4], gap: space[4] } })
