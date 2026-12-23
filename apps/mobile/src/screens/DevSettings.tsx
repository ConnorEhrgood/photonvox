// Developer settings (a stub): the three values the demo needs, saved on the phone. The build's defaults (gradle.properties) show as the
// starting point; an empty field removes the override. Debug builds only (SettingsScreen shows it, config.ts reads it, there and nowhere else).

import React, { useState } from 'react'
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native'
import { loadConfig, saveOverrides, splitPins } from '../config'
import type { AppConfig } from '../config'
import type { BuildConfigValues, PVSecureStore } from '../native/contract'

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
      <Text style={styles.h2}>Developer settings</Text>
      <Field label="API origin" hint={build.apiOrigin || 'not set in the build'} value={apiOrigin} onChange={setApiOrigin} />
      <Field label="Gateway URL" hint={build.gatewayUrl || 'not set in the build'} value={gatewayUrl} onChange={setGatewayUrl} />
      <Field
        label="Gateway SPKI pins (comma separated, base64 SHA-256)"
        hint={build.gatewaySpkiPins.length > 0 ? `${build.gatewaySpkiPins.length} in the build` : 'none in the build: normal TLS'}
        value={pins}
        onChange={setPins}
      />
      <Text style={styles.small}>Pins now: {splitPins(pins).length || config.gatewaySpkiPins.length}</Text>
      <View style={styles.row}>
        <Pressable accessibilityRole="button" style={styles.button} onPress={() => void save()}>
          <Text style={styles.buttonText}>Save</Text>
        </Pressable>
        <Pressable accessibilityRole="button" style={styles.buttonQuiet} onPress={onClose}>
          <Text style={styles.buttonQuietText}>Close</Text>
        </Pressable>
      </View>
      {message !== '' && <Text style={styles.small}>{message}</Text>}
    </View>
  )
}

function Field(p: { label: string; hint: string; value: string; onChange: (v: string) => void }): React.JSX.Element {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{p.label}</Text>
      <TextInput
        style={styles.input}
        value={p.value}
        onChangeText={p.onChange}
        placeholder={p.hint}
        placeholderTextColor="#8a93a3"
        autoCapitalize="none"
        autoCorrect={false}
      />
    </View>
  )
}

const styles = StyleSheet.create({
  box: { gap: 12 },
  h2: { fontSize: 18, fontWeight: '600', color: '#e8ecf3' },
  field: { gap: 4 },
  label: { fontSize: 13, color: '#aab3c2' },
  input: { borderWidth: 1, borderColor: '#2b3445', borderRadius: 8, padding: 10, color: '#e8ecf3', backgroundColor: '#161c28' },
  row: { flexDirection: 'row', gap: 12 },
  button: { backgroundColor: '#3b82f6', borderRadius: 8, paddingVertical: 10, paddingHorizontal: 18 },
  buttonText: { color: '#fff', fontWeight: '600' },
  buttonQuiet: { borderRadius: 8, paddingVertical: 10, paddingHorizontal: 18, borderWidth: 1, borderColor: '#2b3445' },
  buttonQuietText: { color: '#e8ecf3' },
  small: { fontSize: 13, color: '#aab3c2' },
})
