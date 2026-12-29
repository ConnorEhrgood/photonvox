// Over every screen but the call screen, after an emergency call PhotonVox could not carry (hub.ts emergencyOver): the call screen is gone then, and an
// empty keypad (or the Pair screen, when the admin signed this phone out meanwhile) would say nothing.

import React, { useState } from 'react'
import { StyleSheet, View } from 'react-native'
import { useHub, useSnapshot } from '../calling/HubProvider'
import type { DialOutcome } from '../calling/hub'
import { emergencyFailedText } from '../emergency/notice'
import { Banner, Body, Button } from '../ui/kit'
import { space } from '../ui/theme'
import { outcomeText } from '../ui/text'

export function EmergencyFailedBanner(): React.JSX.Element | null {
  const hub = useHub()
  const { emergencyFailed: failed, hasPhone } = useSnapshot()
  const [message, setMessage] = useState('')
  if (failed === undefined) return null
  const said = (o: DialOutcome): void => setMessage(outcomeText(o))
  return (
    <View testID="emergency-failed" style={styles.box}>
      <Banner tone="urgent">{emergencyFailedText(failed.number, hasPhone)}</Banner>
      <View style={styles.row}>
        {hasPhone && <Button kind="danger" icon="phone" label="Open this phone's dialer" style={styles.wide} onPress={() => void hub.openPhone(failed.number).then(said)} />}
        <Button kind="danger" label={`Call ${failed.number} again`} style={styles.flex} onPress={() => void hub.dial(failed.number).then(said)} />
        <Button kind="secondary" label="Dismiss" onPress={() => hub.dismissEmergencyFailed()} />
      </View>
      {message !== '' && <Body sub>{message}</Body>}
    </View>
  )
}

// The way out that works without PhotonVox has a line of its own. The row under it wraps: on a narrow phone, or with large type, a button
// moves to its own line instead of squeezing its words.
const styles = StyleSheet.create({
  box: { padding: space[4], gap: space[2] },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: space[2] },
  wide: { flexBasis: '100%' },
  flex: { flexGrow: 1, flexBasis: 150 },
})
