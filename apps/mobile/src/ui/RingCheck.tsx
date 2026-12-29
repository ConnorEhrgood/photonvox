// The "can this phone ring?" warnings: one line and one button for each thing that keeps a call from being heard (src/calling/ring.ts). Shown above the
// keypad and in Settings; nothing shows when all is well. The one that is no fault today can be put off ("Not now"): then only Settings shows it.

import React, { useState } from 'react'
import { View, StyleSheet } from 'react-native'
import { useHub, useSnapshot } from '../calling/HubProvider'
import { isLater, isSilent } from '../calling/ring'
import type { RingProblem } from '../calling/ring'
import { Banner, Body, Button } from './kit'
import { space } from './theme'

export function ringText(p: RingProblem, firebase: boolean): { text: string; button: string } {
  switch (p) {
    case 'notifications':
      return { text: 'Calls make no sound on this phone. Notifications are off for PhotonVox, and the ringtone is one of them.', button: 'Turn on notifications' }
    case 'channel':
      return { text: 'Calls make no sound on this phone. The "Incoming calls" notifications of PhotonVox are off or silent.', button: 'Open the call settings' }
    case 'background':
      return { text: "Calls don't ring on this phone while the app is closed. Its battery setting stops PhotonVox in the background.", button: 'Open the app settings' }
    case 'full_screen':
      return { text: 'When the phone is locked, a call shows only as a small notification. Allow full-screen notifications to see it.', button: 'Allow full-screen calls' }
    case 'stay_connected':
      return { text: "Stay connected is on, but Android isn't running it. Calls ring only while the app is open.", button: 'Start it again' }
    case 'push':
      return firebase
        ? { text: "The phone system can't wake this phone yet. Calls ring only while the app is open or Stay connected is on.", button: 'Try again' }
        : { text: "This version of the app can't be woken for a call. Calls ring only while the app is open or Stay connected is on.", button: 'Turn on Stay connected' }
    case 'unused':
      return {
        text: 'If nobody calls this phone or opens PhotonVox for a few months, Android stops the app and calls no longer ring. To prevent that, turn off "Pause app activity if unused" in the app settings (older phones: "Remove permissions").',
        button: 'Open the app settings',
      }
  }
}

export function RingCheck({ all = false }: { all?: boolean }): React.JSX.Element | null {
  const hub = useHub()
  const snap = useSnapshot()
  const [failed, setFailed] = useState<RingProblem | undefined>()
  const shown = snap.ringProblems.filter((p) => all || !isLater(p) || !snap.unusedLater)
  if (shown.length === 0) return null
  return (
    <View testID="ring-check" style={styles.box}>
      {shown.map((p) => {
        const { text, button } = ringText(p, snap.config?.firebaseConfigured === true)
        return (
          <View key={p} style={styles.box}>
            <Banner tone={isSilent(p) ? 'urgent' : 'warn'}>{text}</Banner>
            {isLater(p) && !all && <Button kind="secondary" label="Not now" onPress={() => void hub.unusedNotNow()} />}
            <Button kind="secondary" label={button} onPress={() => void hub.fixRing(p).then((ok) => setFailed(ok ? undefined : p))} />
            {failed === p && <Body sub>That didn't work. Open PhotonVox in the phone's settings, under Apps.</Body>}
          </View>
        )
      })}
    </View>
  )
}

const styles = StyleSheet.create({ box: { gap: space[2] } })
