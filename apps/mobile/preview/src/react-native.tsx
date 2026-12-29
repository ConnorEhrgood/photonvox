// "react-native" for the browser preview: react-native-web, with one addition. ?fontScale=N stands in for Android's font size setting
// (2 is its largest): Android multiplies every Text's size by it, unless the Text opts out (allowFontScaling={false}) or caps it
// (maxFontSizeMultiplier); pictures stay in dp. react-native-web has no such setting, so here each Text's own size is scaled the same
// way, and useWindowDimensions() reports the same fontScale as Android's does (the app lays some rows out by it). A look, not Android's
// own layout.
import React from 'react'
import * as Web from 'react-native-web-itself'
import type { TextProps } from 'react-native'

export * from 'react-native-web-itself'

const fontScale = Number(new URLSearchParams(globalThis.location?.search ?? '').get('fontScale') ?? '1')

function ScaledText(props: TextProps & { children?: React.ReactNode }): React.ReactElement {
  if (props.allowFontScaling === false) return React.createElement(Web.Text, props)
  const flat = (Web.StyleSheet.flatten(props.style) ?? {}) as { fontSize?: number; lineHeight?: number }
  const max = props.maxFontSizeMultiplier ?? 0
  const k = max >= 1 ? Math.min(fontScale, max) : fontScale
  const scaled = { fontSize: (flat.fontSize ?? 14) * k, ...(flat.lineHeight === undefined ? {} : { lineHeight: flat.lineHeight * k }) }
  return React.createElement(Web.Text, { ...props, style: [props.style, scaled] })
}

export const Text = fontScale === 1 ? Web.Text : (ScaledText as unknown as typeof Web.Text)

/** The window's size, with the font size setting as Android reports it. */
export function useWindowDimensions(): ReturnType<typeof Web.useWindowDimensions> {
  const d = Web.useWindowDimensions()
  return fontScale === 1 ? d : { ...d, fontScale }
}
