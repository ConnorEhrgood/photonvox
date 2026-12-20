// What route() is told on this phone (docs/A1-PLAN.md §11.4; ARCHITECTURE §18a part 4): 911 only (COMMON_EMERGENCY; 112 waits for vox-api
// to reserve it), the site's outside-line prefixes as the web app has them, and, in a debug build only, the test emergency number.

import { COMMON_EMERGENCY } from '@photonvox/calling'
import type { RouteConfig } from '@photonvox/calling'

export const OUTSIDE_PREFIXES: readonly string[] = ['8', '9']

/**
 * The route config. The test emergency number (layer 2, GATE A4b) is a number Photon owns that route() treats exactly like 911; it exists
 * in debug builds only: `testNumber` is dropped here whenever `debug` is false, so a release build never has one.
 */
export function routeConfig(options: { debug: boolean; testNumber?: string }): RouteConfig {
  const base: RouteConfig = { emergency: COMMON_EMERGENCY, outsidePrefixes: OUTSIDE_PREFIXES }
  const t = options.testNumber?.trim() ?? ''
  return options.debug && t !== '' ? { ...base, testNumber: t } : base
}

