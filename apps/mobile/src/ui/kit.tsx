// The app's building blocks, after the Photon kit (photon-ui: DESIGN.md and src/components.css): buttons, cards, banners, badges, inputs
// and the brand row. Colors are tokens (theme.ts); shapes are the tokens' radius and the 4 dp grid. Sizes are a phone's: every button is
// 56 dp or more.
//
// The rules the blocks keep, so a screen cannot get them wrong:
//   - A filled button's fill is a "strong" token, and its text passes 4.5:1 on it (__tests__/tokens.test.ts walks buttonPaint).
//   - An icon stands beside a word, in the word's color, and says nothing to a screen reader.
//   - A status is a color plus a word or a shape: Banner and Badge always carry both.
//   - The brand (its mark and its name) is drawn by Brand alone, from what brand.ts says. No yellow is painted here: the theme has none.

import React, { useState } from 'react'
import { Image, Pressable, StyleSheet, Text, TextInput, View, useWindowDimensions } from 'react-native'
import type { StyleProp, TextInputProps, TextStyle, ViewStyle } from 'react-native'
import { alpha, mix } from './color'
import { Icon } from './Icon'
import { PHOTON, useBrand } from './brand'
import type { IconName } from './icons'
import { TOUCH, radius, space, useTheme } from './theme'
import type { Theme } from './theme'

// ---- buttons ------------------------------------------------------------------------------------------------------------------------------
/**
 * primary: the one main action of a view (filled, --accent-strong). secondary: every other action, "Dismiss" too (raised surface with an
 * edge). ghost: the least weight (a tab). danger: destructive or urgent (filled, --danger-strong). call: start or answer a call
 * (filled, --ok-strong, white words: --on-ok, always a large label: labelStyle).
 */
export type ButtonKind = 'primary' | 'secondary' | 'ghost' | 'danger' | 'call'

/** A label size and weight. */
export interface LabelStyle {
  fontSize: number
  fontWeight: '500' | '600' | '700'
}
/**
 * Large text (WCAG): 19 dp bold (the 14 pt bold mark, 18.66 dp, rounded up) or 24 dp and up. White on the filled green is under 4.5:1
 * (photon-ui DESIGN.md: white on --ok-strong is for large text only), so a Call or Answer label is always large, and so is the Decline
 * beside an Answer (pair), so the two look alike. Every other button keeps the kit's 17 semibold.
 */
export const LARGE_LABEL: LabelStyle = { fontSize: 19, fontWeight: '700' }
export const isLargeText = (s: LabelStyle): boolean => s.fontSize >= 24 || (s.fontSize >= 18.66 && Number(s.fontWeight) >= 700)
/**
 * A large label's size at the phone's font size setting (fontScale), so it is drawn at 19 dp or more. Android scales every label by that
 * setting, so "Small" (0.85) would draw 19 as 16 dp, which is not large text: below 1 the size is raised to keep 19 dp. A large label
 * never shrinks to fit (no adjustsFontSizeToFit: Android ignores minimumFontScale and would shrink it toward 4 dp); its row makes room.
 */
export function largeLabelAt(fontScale: number): { fontSize: number } {
  const s = Number.isFinite(fontScale) && fontScale > 0 ? fontScale : 1
  return { fontSize: s < 1 ? LARGE_LABEL.fontSize / s : LARGE_LABEL.fontSize }
}
export function labelStyle(kind: ButtonKind, opts: { pair?: boolean; big?: boolean } = {}): LabelStyle {
  if (kind === 'call' || opts.pair === true) return LARGE_LABEL
  if (opts.big === true) return { fontSize: 26, fontWeight: '500' }
  return { fontSize: 17, fontWeight: '600' }
}

export interface Paint {
  /** The fill. May be see-through (the soft accent of a selected button): it then shows the surface behind it. */
  fill: string
  /** The 1 dp edge. A filled button's edge is its fill, so every kind is the same size. */
  edge: string
  label: string
  icon: string
}

/** What a button is painted with. Pure, so the contrast test can walk every kind and state. */
export function buttonPaint(t: Theme, kind: ButtonKind, state: { selected?: boolean; pressed?: boolean } = {}): Paint {
  const pressed = state.pressed === true
  if (state.selected === true && (kind === 'secondary' || kind === 'ghost')) {
    // The page you are on, the audio route in use, an open panel: the soft accent pill. The word stays in the text color (accent text on
    // the soft fill is under 4.5:1); the icon and the edge carry the accent.
    return { fill: pressed ? alpha(t.accent, 24) : t.accentSoft, edge: kind === 'ghost' ? 'transparent' : t.accent, label: t.text, icon: t.accent }
  }
  switch (kind) {
    case 'primary': {
      const fill = pressed ? t.accentStrongHover : t.accentStrong
      return { fill, edge: fill, label: t.onAccent, icon: t.onAccent }
    }
    case 'danger': {
      const fill = pressed ? t.dangerStrongHover : t.dangerStrong
      return { fill, edge: fill, label: t.onDanger, icon: t.onDanger }
    }
    case 'call': {
      const fill = pressed ? t.okStrongHover : t.okStrong
      return { fill, edge: fill, label: t.onOk, icon: t.onOk }
    }
    case 'ghost':
      return { fill: pressed ? t.surfaceHover : 'transparent', edge: 'transparent', label: t.textDim, icon: t.textDim }
    case 'secondary':
      return { fill: pressed ? t.surfaceHover : t.surfaceRaised, edge: t.borderStrong, label: t.text, icon: t.text }
  }
}

export function Button(p: {
  label: string
  onPress: () => void
  kind?: ButtonKind
  /** Drawn beside the label, in its color. Hidden from the screen reader: the label says it. */
  icon?: IconName | undefined
  /** The icon above the label instead of before it: a tab, a control in the call grid. */
  stack?: boolean
  /** A larger label: the keypad's digits. */
  big?: boolean
  /** The Decline beside an Answer: the same large label as the Answer (labelStyle). */
  pair?: boolean
  disabled?: boolean
  style?: StyleProp<ViewStyle>
  accessibilityLabel?: string
  selected?: boolean | undefined
  testID?: string
}): React.JSX.Element {
  const t = useTheme()
  const kind = p.kind ?? 'primary'
  const stack = p.stack === true
  const label = labelStyle(kind, { pair: p.pair === true, big: p.big === true })
  const large = label === LARGE_LABEL
  const { fontScale } = useWindowDimensions()
  const drawn = large ? largeLabelAt(fontScale) : { fontSize: label.fontSize }
  return (
    <Pressable
      accessibilityRole="button"
      {...(p.testID === undefined ? {} : { testID: p.testID })}
      accessibilityLabel={p.accessibilityLabel ?? p.label}
      accessibilityState={{ disabled: p.disabled === true, selected: p.selected === true }}
      disabled={p.disabled}
      onPress={p.onPress}
      style={({ pressed }) => {
        const c = buttonPaint(t, kind, { selected: p.selected === true, pressed })
        return [styles.button, stack ? styles.stacked : null, { backgroundColor: c.fill, borderColor: c.edge, opacity: p.disabled === true ? 0.55 : 1 }, p.style]
      }}
    >
      {({ pressed }) => {
        const c = buttonPaint(t, kind, { selected: p.selected === true, pressed })
        return (
          <>
            {p.icon === undefined ? null : <Icon name={p.icon} color={c.icon} size={stack ? 24 : 22} />}
            <Text
              style={[styles.buttonText, label, { fontSize: drawn.fontSize }, stack ? null : styles.inlineText, { color: c.label }]}
              // A large label, and a stacked one, stays on one line (its row makes room: CallScreen's rows wrap a button that does not fit
              // to a line of its own). A stacked label may shrink to fit as a last resort; a large one never does (largeLabelAt).
              {...(large ? { numberOfLines: 1 } : stack ? { numberOfLines: 1, adjustsFontSizeToFit: true, minimumFontScale: 0.8 } : {})}
            >
              {p.label}
            </Text>
          </>
        )
      }}
    </Pressable>
  )
}

// ---- status -------------------------------------------------------------------------------------------------------------------------------
export type Tone = 'neutral' | 'info' | 'ok' | 'warn' | 'error'

/** The status color of a tone. A status never rests on this alone: there is always a word or an icon with it. */
export function toneColor(t: Theme, tone: Tone): string {
  return tone === 'info' ? t.sevInfo : tone === 'ok' ? t.sevOk : tone === 'warn' ? t.sevWarning : tone === 'error' ? t.sevError : t.textDim
}

/** A badge's paint, after .ph-badge: a soft tint of the status color, a stronger edge. The word is in the text color; the icon has the color. */
export function badgePaint(t: Theme, tone: Tone, dashed = false): Paint {
  if (dashed) return { fill: 'transparent', edge: t.borderStrong, label: t.textDim, icon: t.textDim }
  if (tone === 'neutral') return { fill: t.surfaceRaised, edge: t.border, label: t.textDim, icon: t.textDim }
  const c = toneColor(t, tone)
  return { fill: alpha(c, tone === 'ok' ? 14 : 16), edge: alpha(c, 45), label: t.text, icon: c }
}

/** A short status: a word, with an icon and a color that say the same. `dashed` is for what may be out of date. */
export function Badge(p: { label: string; tone?: Tone | undefined; icon?: IconName | undefined; dashed?: boolean | undefined; testID?: string }): React.JSX.Element {
  const t = useTheme()
  const c = badgePaint(t, p.tone ?? 'neutral', p.dashed === true)
  return (
    <View
      {...(p.testID === undefined ? {} : { testID: p.testID })}
      style={[styles.badge, { backgroundColor: c.fill, borderColor: c.edge, borderStyle: p.dashed === true ? 'dashed' : 'solid' }]}
    >
      {p.icon === undefined ? null : <Icon name={p.icon} color={c.icon} size={16} />}
      <Text style={[styles.badgeText, { color: c.label }]}>{p.label}</Text>
    </View>
  )
}

const BANNER: Record<'info' | 'warn' | 'urgent', { tone: Tone; icon: IconName }> = {
  info: { tone: 'info', icon: 'info' },
  warn: { tone: 'warn', icon: 'warning' },
  urgent: { tone: 'error', icon: 'urgent' },
}

/** A banner's paint, after .ph-banner: the status color as the edge (3 dp on the left) and as the icon; a warning or an error also tints the fill. */
export function bannerPaint(t: Theme, tone: 'info' | 'warn' | 'urgent'): Paint {
  const c = toneColor(t, BANNER[tone].tone)
  return { fill: tone === 'info' ? t.surface : mix(c, 8, t.surface), edge: c, label: t.text, icon: c }
}

/** A message about the whole screen or a whole card. `dense` takes less padding: the notice above the dialer on a short phone. */
export function Banner({ children, tone, dense }: { children: React.ReactNode; tone: 'info' | 'warn' | 'urgent'; dense?: boolean }): React.JSX.Element {
  const t = useTheme()
  const c = bannerPaint(t, tone)
  return (
    <View accessible accessibilityRole="alert" style={[styles.banner, dense === true ? styles.bannerDense : null, { borderColor: c.edge, backgroundColor: c.fill }]}>
      <View style={styles.bannerIcon}>
        <Icon name={BANNER[tone].icon} color={c.icon} size={20} />
      </View>
      <Text style={[styles.bannerText, { color: c.label }]}>{children}</Text>
    </View>
  )
}

// ---- surfaces and text --------------------------------------------------------------------------------------------------------------------
/** A card. `edge` is the 3 dp status edge on the left: use it only with a word or an icon inside that says the same. */
export function Card({ children, style, edge, testID }: { children: React.ReactNode; style?: StyleProp<ViewStyle>; edge?: Tone | undefined; testID?: string }): React.JSX.Element {
  const t = useTheme()
  return (
    <View
      {...(testID === undefined ? {} : { testID })}
      style={[styles.card, { backgroundColor: t.surface, borderColor: t.border }, edge === undefined ? null : { borderLeftWidth: 3, borderLeftColor: toneColor(t, edge), paddingLeft: space[4] - 2 }, style]}
    >
      {children}
    </View>
  )
}

/** An empty list, after .ph-empty: a dashed edge and dim words in the middle. */
export function Empty({ children, testID }: { children: React.ReactNode; testID?: string }): React.JSX.Element {
  const t = useTheme()
  return (
    <View {...(testID === undefined ? {} : { testID })} style={[styles.empty, { borderColor: t.borderStrong }]}>
      <Text style={[styles.emptyText, { color: t.textDim }]}>{children}</Text>
    </View>
  )
}

/** A page's heading, at the web's page-heading size (--fs-xl, 22 dp): it stands under the brand row and is not larger than it needs. */
export function H1({ children }: { children: React.ReactNode }): React.JSX.Element {
  const t = useTheme()
  return (
    <Text accessibilityRole="header" style={[styles.h1, { color: t.text }]}>
      {children}
    </Text>
  )
}

/** A card's title, with its icon when it has one. */
export function H2({ children, icon }: { children: React.ReactNode; icon?: IconName | undefined }): React.JSX.Element {
  const t = useTheme()
  return (
    <View style={styles.line}>
      {icon === undefined ? null : <Icon name={icon} color={t.text} size={20} />}
      <Text style={[styles.h2, { color: t.text }]}>{children}</Text>
    </View>
  )
}

export function Body({ children, sub, style, testID }: { children: React.ReactNode; sub?: boolean; style?: StyleProp<TextStyle>; testID?: string }): React.JSX.Element {
  const t = useTheme()
  return <Text testID={testID} style={[styles.body, { color: sub === true ? t.textDim : t.text }, style]}>{children}</Text>
}

/** A line of text with its icon in front. The icon has the text's color unless `iconColor` gives it a status color. */
export function Line(p: { icon: IconName; children: React.ReactNode; sub?: boolean | undefined; iconColor?: string | undefined; size?: number; style?: StyleProp<TextStyle>; testID?: string }): React.JSX.Element {
  const t = useTheme()
  const color = p.sub === true ? t.textDim : t.text
  const size = p.size ?? 16
  return (
    <View style={styles.line}>
      <Icon name={p.icon} color={p.iconColor ?? color} size={Math.round(size * 1.25)} />
      <Text testID={p.testID} style={[styles.lineText, { color, fontSize: size }, p.style]}>
        {p.children}
      </Text>
    </View>
  )
}

/** The brand row's sizes, after photon-ui's .ph-brand: a mark 20 dp high, the name at 17 dp in weight 600, 8 dp between the two. */
export const BRAND_ROW = { height: 24, mark: 20, markMaxWidth: 96 } as const
const BRAND_HEADING_MARK = 26

/**
 * The brand: a mark and a name, from brand.ts. As the row at the top of every tab (AppShell) it draws what useBrand() gives, whatever the
 * mark's shape: every mark gets the same height, a wide one is capped in width, only a one-color mark is tinted, and the name stays on one
 * line. As a `heading` (the Pair screen) it is large and always Photon's: before pairing the app does not know who sold the service.
 */
export function Brand({ heading }: { heading?: boolean }): React.JSX.Element {
  const t = useTheme()
  const shown = useBrand()
  const large = heading === true
  const { name, mark } = large ? PHOTON : shown
  const height = large ? BRAND_HEADING_MARK : BRAND_ROW.mark
  const width = large ? height * mark.ratio : Math.min(height * mark.ratio, BRAND_ROW.markMaxWidth)
  return (
    <View testID={large ? 'brand-heading' : 'brand-row'} style={large ? styles.brandHeading : styles.brandRow}>
      <Image
        testID="brand-mark"
        source={mark.source}
        {...(mark.tint === undefined ? {} : { tintColor: mark.tint })}
        style={{ height, width }}
        resizeMode="contain"
        fadeDuration={0}
        accessible={false}
        aria-hidden
        importantForAccessibility="no"
      />
      <Text
        testID="brand-name"
        numberOfLines={1}
        ellipsizeMode="tail"
        {...(large ? { accessibilityRole: 'header' as const } : {})}
        style={[large ? styles.brandHeadingText : styles.brandRowText, { color: t.text }]}
      >
        {name}
      </Text>
    </View>
  )
}

/** A text field, after .ph-input: a raised fill, an edge that passes 3:1, the accent as the edge while it has the focus. */
export function Input(p: TextInputProps): React.JSX.Element {
  const t = useTheme()
  const [focused, setFocused] = useState(false)
  const { style, onFocus, onBlur, ...rest } = p
  return (
    <TextInput
      placeholderTextColor={t.textDim}
      selectionColor={alpha(t.accent, 40)}
      cursorColor={t.accent}
      {...rest}
      onFocus={(e) => {
        setFocused(true)
        onFocus?.(e)
      }}
      onBlur={(e) => {
        setFocused(false)
        onBlur?.(e)
      }}
      style={[styles.input, { color: t.text, backgroundColor: t.surfaceRaised, borderColor: focused ? t.accent : t.borderStrong }, style]}
    />
  )
}

const styles = StyleSheet.create({
  button: {
    minHeight: TOUCH,
    minWidth: TOUCH,
    borderRadius: radius.md,
    borderWidth: 1,
    paddingHorizontal: space[4],
    paddingVertical: space[2],
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space[2],
  },
  stacked: { flexDirection: 'column', gap: 2, paddingHorizontal: space[1] },
  buttonText: { textAlign: 'center' },
  inlineText: { flexShrink: 1 },
  badge: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', borderRadius: radius.pill, borderWidth: 1, paddingHorizontal: 10, paddingVertical: space[1] },
  badgeText: { fontSize: 14, fontWeight: '600' },
  banner: { flexDirection: 'row', gap: space[2], borderWidth: 1, borderLeftWidth: 3, borderRadius: radius.md, padding: space[3] },
  bannerDense: { padding: space[2] },
  bannerIcon: { paddingTop: 1 },
  bannerText: { flex: 1, fontSize: 15, lineHeight: 21 },
  card: { borderRadius: radius.md, padding: space[4], gap: space[3], borderWidth: 1 },
  h1: { fontSize: 22, lineHeight: 28, fontWeight: '700' },
  h2: { fontSize: 17, fontWeight: '600', flexShrink: 1 },
  body: { fontSize: 16 },
  line: { flexDirection: 'row', alignItems: 'center', gap: space[2] },
  lineText: { flexShrink: 1 },
  empty: { borderWidth: 1, borderStyle: 'dashed', borderRadius: radius.md, padding: space[6], alignItems: 'center' },
  emptyText: { fontSize: 16, textAlign: 'center' },
  // minHeight, not height: large system type may make the name taller, and the mark (always 20 dp) never does.
  brandRow: { flexDirection: 'row', alignItems: 'center', gap: space[2], minHeight: BRAND_ROW.height },
  brandRowText: { flexShrink: 1, fontSize: 17, lineHeight: 22, fontWeight: '600', letterSpacing: 0.17 },
  brandHeading: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  brandHeadingText: { flexShrink: 1, fontSize: 24, fontWeight: '600' },
  input: { borderWidth: 1, borderRadius: radius.md, paddingHorizontal: space[3], paddingVertical: space[3], fontSize: 18, minHeight: TOUCH },
})
