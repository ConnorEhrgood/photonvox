// The brand the app shows INSIDE: the row at the top of every tab (kit.tsx, Brand). This file is the one place that says what it is, and
// today it always says Photon: the ring and "PhotonVox".
//
// Prepared, not built: one day a resale partner's brand (the partner who sold the service) may stand in that row. Nothing sets one today.
// There is no setting, nothing comes from a server, and the app mounts no BrandContext provider: only the tests and the preview do, with a
// made-up partner. A customer never gets a brand of their own. Where a partner's brand would come from is not decided.
//
// What stays Photon whatever this file says: the launcher icon and the app's name under it, the launch screen, the notification icons and
// their color, the Pair screen's heading (before pairing the app does not know who sold the service), and every sentence that names the
// app the way the phone's settings do ("Allow the microphone for PhotonVox ...").
//
// The brand yellow is used here and nowhere else in src/: the theme does not carry it (theme.ts), so another brand leaves no yellow behind.
// A brand has no colors of its own beyond the tint of its mark; the app's accent stays Photon's (docs/A3-ANDROID.md, "The look").

import { createContext, useContext } from 'react'
import type { ImageSourcePropType } from 'react-native'
import { RING, RING_RATIO } from './iconFiles'
import { SCHEME } from './theme'
import { dark, light } from './tokens'

export interface BrandMark {
  source: ImageSourcePropType
  /** Width over height. The row gives every mark the same height and caps its width (kit.tsx), so any shape fits. */
  ratio: number
  /** For a one-color mark (white on transparent): the color it is drawn in. A full-color logo has none and is drawn as it is. */
  tint?: string | undefined
}

export interface AppBrand {
  /** The name beside the mark. It stays on one line; a long one ends with an ellipsis. */
  name: string
  mark: BrandMark
}

/** The Photon default: the ring in the brand yellow, and the product's name. */
export const PHOTON: AppBrand = {
  name: 'PhotonVox',
  mark: { source: RING, ratio: RING_RATIO, tint: (SCHEME === 'light' ? light : dark).brand },
}

/** Only for tests and the preview. The app itself mounts no provider, so useBrand() gives the Photon default. */
export const BrandContext = createContext<AppBrand>(PHOTON)

/** The brand the app shows inside. Read it where it is drawn, like useTheme(). */
export function useBrand(): AppBrand {
  return useContext(BrandContext)
}
