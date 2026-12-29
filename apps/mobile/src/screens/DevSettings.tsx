// Developer settings (a stub): the three values the demo needs, saved on the phone. The build's defaults (gradle.properties) show as the
// starting point; an empty field removes the override. Debug builds only (SettingsScreen shows it, config.ts reads it, there and nowhere else).

import React, { useState } from 'react'
import { StyleSheet, Text, View } from 'react-native'
import { loadConfig, saveOverrides, splitPins } from '../config'
import type { AppConfig } from '../config'
import type { BuildConfigValues, PVSecureStore } from '../native/contract'
import { Body, Button, H2, Input } from '../ui/kit'
import { space, useTheme } from '../ui/theme'

interface Props {
  config: AppConfig
  build: BuildConfigValues
  store: PVSecureStore
  onSaved: (next: AppConfig) => void
  onClose: () => void
}

export function DevSettings({ config, build, store, onSaved, onClose }: Props): React.JSX.Element {
  const [apiOrigin, setApiOrigin] = useState(config.source.apiOrigin === 'device' ? config.apiOrigin : '')
  const [gatewayUrl, setGatewayUrl] = useState(config.source.gatewayUrl === 'device' ? config.gatewayUrl : '')
  const [pins, setPins] = useState(config.source.gatewaySpkiPins === 'device' ? config.gatewaySpkiPins.join(',') : '')
  const [message, setMessage] = useState('')

  const save = async (): Promise<void> => {
    try {
      await saveOverrides(store, { apiOrigin, gatewayUrl, gatewaySpkiPins: pins })
      onSaved(await loadConfig(build, store))
      setMessage('Saved.')
    } catch (e) {
      setMessage(`Could not save: ${(e as { code?: string }).code ?? (e as Error).message}`)
    }
  }

  return (
    <View style={styles.box}>
      <H2>Developer settings</H2>
      <Field label="API origin" hint={build.apiOrigin || 'not set in the build'} value={apiOrigin} onChange={setApiOrigin} />
      <Field label="Gateway URL" hint={build.gatewayUrl || 'not set in the build'} value={gatewayUrl} onChange={setGatewayUrl} />
      <Field
        label="Gateway SPKI pins (comma separated, base64 SHA-256)"
        hint={build.gatewaySpkiPins.length > 0 ? `${build.gatewaySpkiPins.length} in the build` : 'none in the build: normal TLS'}
        value={pins}
        onChange={setPins}
      />
      <Body sub style={styles.small}>Pins now: {splitPins(pins).length || config.gatewaySpkiPins.length}</Body>
      <View style={styles.row}>
        <Button label="Save" style={styles.flex} onPress={() => void save()} />
        <Button kind="secondary" label="Close" style={styles.flex} onPress={onClose} />
      </View>
      {message !== '' && <Body sub style={styles.small}>{message}</Body>}
    </View>
  )
}

function Field(p: { label: string; hint: string; value: string; onChange: (v: string) => void }): React.JSX.Element {
  const t = useTheme()
  return (
    <View style={styles.field}>
      <Text style={[styles.small, { color: t.textDim }]}>{p.label}</Text>
      <Input accessibilityLabel={p.label} style={styles.input} value={p.value} onChangeText={p.onChange} placeholder={p.hint} autoCapitalize="none" autoCorrect={false} />
    </View>
  )
}

const styles = StyleSheet.create({
  box: { gap: space[3] },
  field: { gap: space[1] },
  input: { fontSize: 16 },
  row: { flexDirection: 'row', gap: space[3] },
  flex: { flex: 1 },
  small: { fontSize: 14 },
})
