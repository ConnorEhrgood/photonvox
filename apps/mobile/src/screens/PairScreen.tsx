// Sign-in. Two ways in: PhotonID ("Sign in", the system browser; only when the build has a PhotonID client) or a pairing code (typed, or from a
// pasted link, or the link the system opened; an admin makes the code in the web app). The code way is always there.

import React, { useEffect, useState } from 'react'
import { ScrollView, StyleSheet, Text, View } from 'react-native'
import { useHub, useSnapshot } from '../calling/HubProvider'
import { hostOf, parsePairInput } from '../pairing/link'
import { Banner, Body, Brand, Button, Card, Input } from '../ui/kit'
import { space, useTheme } from '../ui/theme'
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

  // Where the code would go. A debug build (demo, look, dev stacks) honors a server a link names, so it shows the server, and the person sees
  // it before tapping. A release build sends the code only to the server it was built for, whatever a link says (src/pairing/link.ts,
  // pair.ts; a link naming another is refused in its own words), so it shows no server: only that none is set, when none is.
  const config = snap.config
  const showServer = config?.debug === true
  const parsed = text.trim() === '' || config === undefined ? undefined : parsePairInput(text, { debug: config.debug, apiOrigin: config.apiOrigin })
  const signIn = config?.signIn !== undefined
  const step = snap.signIn.step
  const server = parsed?.ok === true ? (parsed.input.apiOrigin ?? config?.apiOrigin ?? '') : ''
  const gateway = parsed?.ok === true ? parsed.input.gatewayUrl : undefined

  return (
    <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
      {/* The ring and the product's name are this screen's heading: always Photon's (src/ui/brand.ts). */}
      <Brand heading />
      <Body sub>
        {signIn ? 'Sign in with your PhotonID account to use your phone line.' : 'Sign in with the pairing code your admin made for your phone line.'}
      </Body>
      {config !== undefined && (showServer || hostOf(config.apiOrigin) === '') && (
        <Body sub testID="pair-server">
          {hostOf(config.apiOrigin) === ''
            ? 'No server is set. Open your admin\'s pairing link, or set one in Developer settings.'
            : `Will pair with ${hostOf(config.apiOrigin)}${hostOf(config.gatewayUrl) === '' ? '' : `, calls through ${hostOf(config.gatewayUrl)}`}`}
        </Body>
      )}
      {snap.banner !== undefined && <Banner tone="warn">{snap.banner.text}</Banner>}
      {signIn && (
        <Card>
          {(step === 'idle' || step === 'starting') && (
            <>
              <Button
                testID="sign-in"
                label={step === 'starting' ? 'Opening PhotonID...' : 'Sign in'}
                onPress={() => void hub.signInStart()}
                disabled={snap.busy || step === 'starting'}
              />
              {snap.signIn.message !== undefined && <Banner tone="warn">{snap.signIn.message}</Banner>}
            </>
          )}
          {step === 'browser' && (
            <>
              <Banner tone="info">Finish signing in in your browser, then come back to this app.</Banner>
              <Button kind="secondary" label="Cancel" onPress={() => void hub.signInCancel()} />
            </>
          )}
          {step === 'finishing' && <Body>Setting up your phone...</Body>}
          {step === 'choose' && (
            <>
              <Body>Pick your line</Body>
              {(snap.signIn.choices ?? []).map((c, i) => (
                <Button key={`${c.tenantId}:${c.userKey}`} kind="secondary" icon="phone" label={c.org === '' ? c.label : `${c.label}, ${c.org}`} onPress={() => void hub.signInChoose(i)} />
              ))}
              <Button kind="secondary" label="Cancel" onPress={() => void hub.signInCancel()} />
            </>
          )}
        </Card>
      )}
      <Card>
        {signIn && <Body sub>Have a pairing code instead?</Body>}
        <Text style={[styles.label, { color: t.textDim }]}>Pairing code or link</Text>
        <Input
          accessibilityLabel="Pairing code or link"
          style={styles.input}
          value={text}
          onChangeText={setText}
          placeholder="ABCD-2345, or paste the link"
          autoCapitalize="characters"
          autoCorrect={false}
          autoComplete="off"
          multiline={false}
          editable={!snap.busy}
          onSubmitEditing={() => void submit(text)}
        />
        {/* One main action on the screen: Sign in when the build offers it, else this. */}
        <Button kind={signIn ? 'secondary' : 'primary'} icon="claim" label={snap.busy ? 'Pairing...' : 'Pair this phone'} onPress={() => void submit(text)} disabled={snap.busy || text.trim() === ''} />
        {showServer && server !== '' && <Body sub>{`This pairs the phone with ${server}${gateway === undefined ? '' : `, gateway ${gateway}`}.`}</Body>}
        {message !== '' && <Banner tone="warn">{message}</Banner>}
        <Body sub>
          Long-press the field to paste a code or link. The code works once, and only for 15 minutes.
        </Body>
      </Card>
      <Card>
        <Body>In an emergency, don't wait for this app.</Body>
        <Button
          kind="danger"
          icon="phone"
          label="Call 911 with the phone's dialer"
          onPress={() => void hub.dial('911').then((o) => setPhone(outcomeText(o)))}
        />
        {snap.emergencyPath !== 'dialer' && <Banner tone="warn">This device has no phone of its own that can call 911 now. Use another phone.</Banner>}
        {phone !== '' && <Body sub>{phone}</Body>}
      </Card>
      <View />
    </ScrollView>
  )
}

const styles = StyleSheet.create({
  scroll: { padding: space[4], gap: space[4] },
  label: { fontSize: 14 },
  input: { fontSize: 20 },
})
