// Colors for light and dark, from the system. Large touch targets: every button is at least 56 dp tall.

import { useColorScheme } from 'react-native'

export interface Theme {
  dark: boolean
  bg: string
  card: string
  text: string
  sub: string
  line: string
  accent: string
  accentText: string
  danger: string
  ok: string
  warn: string
}

const DARK: Theme = {
  dark: true, bg: '#0e121b', card: '#161c28', text: '#e8ecf3', sub: '#aab3c2', line: '#2b3445', accent: '#3b82f6', accentText: '#ffffff',
  danger: '#ef4444', ok: '#4ade80', warn: '#fbbf24',
}
const LIGHT: Theme = {
  dark: false, bg: '#f4f6fa', card: '#ffffff', text: '#101828', sub: '#5b6577', line: '#d5dbe6', accent: '#2563eb', accentText: '#ffffff',
  danger: '#dc2626', ok: '#15803d', warn: '#b45309',
}

export const useTheme = (): Theme => (useColorScheme() === 'light' ? LIGHT : DARK)

export const TOUCH = 56
