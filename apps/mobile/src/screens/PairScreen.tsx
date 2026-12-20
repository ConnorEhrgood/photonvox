// Pairing sign-in: a code (typed, or from a pasted link) or the link the system opened. An admin makes the code in the web app.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native'
import { useHub, useSnapshot } from '../calling/HubProvider'
import { hostOf, parsePairInput } from '../pairing/link'
import { Banner, Body, Button, Card, H1 } from '../ui/kit'
import { useTheme } from '../ui/theme'
import { outcomeText } from '../ui/text'

interface Props {
  /** A link or code to put in the field (the app was opened by a pairing link). It is never sent on its own: the person taps Pair. */
  initial?: string
  /** Changes each time a link arrives, so the same link delivered again (or a new one after a failure) fills the field again. */
  linkKey?: number
}

export function PairScreen({ initial = '', linkKey = 0 }: Props): React.JSX.Element {
  const hub = useHub()
  const snap = useSnapshot()
  const t = useTheme()
  const [text, setText] = useState(initial)
  const [message, setMessage] = useState('')
  const [phone, setPhone] = useState('')

  const submit = async (value: string): Promise<void> => {
    setMessage('')
    const r = await hub.pair(value)
    if (!r.ok) setMessage(r.message)
  }

  // A link the system opened is put in the field for the person to look at; a newer link replaces an older one (and its error).
  useEffect(() => {
    if (initial === '') return
    setText(initial)
    setMessage('')
  }, [initial, linkKey])

  // Where the code would go: a link can name a server, and the person sees it before anything is sent.
  const config = snap.config
  const parsed = text.trim() === '' || config === undefined ? undefined : parsePairInput(text, { debug: config.debug, apiOrigin: config.apiOrigin })
  const server = parsed?.ok === true ? (parsed.input.apiOrigin ?? config?.apiOrigin ?? '') : ''
  const gateway = parsed?.ok === true ? parsed.input.gatewayUrl : undefined

  return (
    <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
      <H1>PhotonVox</H1>
      <Body sub>Sign in with the pairing code your admin made for your phone line.</Body>
      {config !== undefined && (
        <Body sub testID="pair-server">
          {hostOf(config.apiOrigin) === ''
            ? 'No server is set. Open your admin\'s pairing link, or set one in Developer settings.'
            : `Will pair with ${hostOf(config.apiOrigin)}${hostOf(config.gatewayUrl) === '' ? '' : `, calls through ${hostOf(config.gatewayUrl)}`}`}
        </Body>
      )}
      {snap.banner !== undefined && <Banner tone="warn">{snap.banner.text}</Banner>}
      <Card>
        <Text style={[styles.label, { color: t.sub }]}>Pairing code or link</Text>
        <TextInput
          accessibilityLabel="Pairing code or link"
          style={[styles.input, { color: t.text, borderColor: t.line, backgroundColor: t.bg }]}
          value={text}
          onChangeText={setText}
          placeholder="ABCD-2345, or paste the link"
          placeholderTextColor={t.sub}
          autoCapitalize="characters"
          autoCorrect={false}
          autoComplete="off"
          multiline={false}
          editable={!snap.busy}
          onSubmitEditing={() => void submit(text)}
        />
        <Button label={snap.busy ? 'Pairing...' : 'Pair this phone'} onPress={() => void submit(text)} disabled={snap.busy || text.trim() === ''} />
        {server !== '' && <Body sub>{`This pairs the phone with ${server}${gateway === undefined ? '' : `, gateway ${gateway}`}.`}</Body>}
        {message !== '' && <Banner tone="warn">{message}</Banner>}
        <Body sub>
          Long-press the field to paste a code or link. The code works once, and only for 15 minutes.
        </Body>
      </Card>
      <Card>
        <Body>In an emergency, don't wait for this app.</Body>
        <Button
          kind="danger"
          label="Call 911 with the phone's dialer"
          onPress={() => void hub.dial('911').then((o) => setPhone(outcomeText(o)))}
        />
        {phone !== '' && <Body sub>{phone}</Body>}
      </Card>
      <View />
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: 16, gap: 16 },
  label: { fontSize: 13 },
  input: { borderWidth: 1, borderRadius: 12, padding: 14, fontSize: 20, minHeight: 56 },
})
