// A few plain building blocks: buttons with large touch targets, cards, a banner. Themed from the system.

import React from 'react'
import { Pressable, StyleSheet, Text, View } from 'react-native'
import type { StyleProp, ViewStyle } from 'react-native'
import { TOUCH, useTheme } from './theme'

export function Button(p: {
  label: string
  onPress: () => void
  kind?: 'primary' | 'quiet' | 'danger' | 'ok'
  disabled?: boolean
  style?: StyleProp<ViewStyle>
  accessibilityLabel?: string
  selected?: boolean
  testID?: string
}): React.JSX.Element {
  const t = useTheme()
  const kind = p.kind ?? 'primary'
  const bg = kind === 'primary' ? t.accent : kind === 'danger' ? t.danger : kind === 'ok' ? t.ok : p.selected === true ? t.accent : t.card
  const fg = kind === 'quiet' && p.selected !== true ? t.text : t.accentText
  return (
    <Pressable
      accessibilityRole="button"
      {...(p.testID === undefined ? {} : { testID: p.testID })}
      accessibilityLabel={p.accessibilityLabel ?? p.label}
      accessibilityState={{ disabled: p.disabled === true, selected: p.selected === true }}
      disabled={p.disabled}
      onPress={p.onPress}
      style={[styles.button, { backgroundColor: bg, borderColor: t.line, opacity: p.disabled === true ? 0.5 : 1 }, p.style]}
    >
      <Text style={[styles.buttonText, { color: fg }]}>{p.label}</Text>
    </Pressable>
  )
}

export function Card({ children, style }: { children: React.ReactNode; style?: StyleProp<ViewStyle> }): React.JSX.Element {
  const t = useTheme()
  return <View style={[styles.card, { backgroundColor: t.card, borderColor: t.line }, style]}>{children}</View>
}

export function H1({ children }: { children: React.ReactNode }): React.JSX.Element {
  const t = useTheme()
  return (
    <Text accessibilityRole="header" style={[styles.h1, { color: t.text }]}>
      {children}
    </Text>
  )
}

export function Body({ children, sub, style, testID }: { children: React.ReactNode; sub?: boolean; style?: object; testID?: string }): React.JSX.Element {
  const t = useTheme()
  return <Text testID={testID} style={[styles.body, { color: sub === true ? t.sub : t.text }, style]}>{children}</Text>
}

export function Banner({ children, tone }: { children: React.ReactNode; tone: 'info' | 'warn' | 'urgent' }): React.JSX.Element {
  const t = useTheme()
  const c = tone === 'urgent' ? t.danger : tone === 'warn' ? t.warn : t.accent
  return (
    <View accessible accessibilityRole="alert" style={[styles.banner, { borderColor: c, backgroundColor: t.card }]}>
      <Text style={[styles.bannerText, { color: t.text }]}>{children}</Text>
    </View>
  )
}

const styles = StyleSheet.create({
  button: { minHeight: TOUCH, minWidth: TOUCH, borderRadius: 14, paddingHorizontal: 18, alignItems: 'center', justifyContent: 'center', borderWidth: StyleSheet.hairlineWidth },
  buttonText: { fontSize: 17, fontWeight: '600' },
  card: { borderRadius: 14, padding: 14, gap: 10, borderWidth: StyleSheet.hairlineWidth },
  h1: { fontSize: 28, fontWeight: '700' },
  body: { fontSize: 16 },
  banner: { borderLeftWidth: 5, borderRadius: 10, padding: 12 },
  bannerText: { fontSize: 15 },
})
