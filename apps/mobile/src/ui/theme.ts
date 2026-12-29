// The app's colors and sizes: the Photon tokens (tokens.ts, generated from web/src/tokens.css), never a color typed here.
//
// Dark only, like every Photon product: the app does not follow the system's light setting. The light values stay in tokens.ts, and SCHEME
// below is the one switch. (The Android side says the same in res/values/styles.xml and MainApplication.kt.)
//
// Sizes are a phone's, not the web's: touch targets are 56 dp or more, and type sizes are set where the text is.

import { dark, light, radius, space } from './tokens'
import type { Tokens } from './tokens'

export type Scheme = 'dark' | 'light'

/** THE switch. To offer the light theme one day: make this follow a setting (or useColorScheme) and re-check the Android window colors. */
export const SCHEME = 'dark' as Scheme

/**
 * What a screen can paint with: every token but the brand yellow. That one is identity only (the ring, the launcher icon, the launch
 * screen, the notification color), and inside the app it belongs to brand.ts alone.
 */
export interface Theme extends Omit<Tokens, 'brand'> {
  dark: boolean
  /**
   * Text and icon on a control filled with sevOk ("Answer", "Call"). The tokens have no --on-ok and no strong green; white on sevOk is
   * about 2:1. The page background on sevOk passes in both themes (9.5:1 dark, 5.4:1 light), so that is what the app uses.
   */
  onOk: string
}

export function themeFor(scheme: Scheme): Theme {
  const { brand: _identityOnly, ...c } = scheme === 'light' ? light : dark
  return { ...c, dark: scheme !== 'light', onOk: c.bg }
}

const THEME = themeFor(SCHEME)

export function useTheme(): Theme {
  return THEME
}

/** The smallest touch target, dp. */
export const TOUCH = 56

export { radius, space }
