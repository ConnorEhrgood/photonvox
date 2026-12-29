// One icon of the Photon set (icons.ts). React Native draws no SVG of its own, so scripts/make-icons.mjs drew each path into a white picture
// and the core Image tints it here: no native code is added for icons. An icon always stands beside a word, in that word's color, and says
// nothing to a screen reader (the word does).

import React from 'react'
import { Image } from 'react-native'
import { ICON_FILES } from './iconFiles'
import type { IconName } from './icons'

export function Icon(p: { name: IconName; color: string; size?: number }): React.JSX.Element {
  const size = p.size ?? 24
  return (
    <Image
      testID={`icon-${p.name}`}
      source={ICON_FILES[p.name]}
      tintColor={p.color}
      style={{ width: size, height: size }}
      resizeMode="contain"
      fadeDuration={0}
      accessible={false}
      aria-hidden
      importantForAccessibility="no"
    />
  )
}
