// What route() is told on this phone (docs/A1-PLAN.md §11.4, §11.6; ARCHITECTURE §18a part 4): 911 only (COMMON_EMERGENCY; 112 is not in the
// list: where the OS calls it an emergency number it is one, unless it is an extension in this phone system's presence list (the People list), which
// the hub passes as `extensions`), the site's outside-line prefixes as the web app has them, and, in a debug build only, the test emergency number.

import { COMMON_EMERGENCY } from '@photonvox/calling'
import type { RouteConfig } from '@photonvox/calling'

export const OUTSIDE_PREFIXES: readonly string[] = ['8', '9']

/**
 * The route config. The test emergency number (layer 2, GATE A4b) is a number Photon owns that route() treats exactly like 911; it exists
 * in debug builds only: `testNumber` is dropped here whenever `debug` is false, so a release build never has one.
 */
export function routeConfig(options: { debug: boolean; testNumber?: string; extensions?: ReadonlySet<string> }): RouteConfig {
  const base: RouteConfig = { emergency: COMMON_EMERGENCY, outsidePrefixes: OUTSIDE_PREFIXES, ...(options.extensions === undefined ? {} : { extensions: options.extensions }) }
  const t = options.testNumber?.trim() ?? ''
  return options.debug && t !== '' ? { ...base, testNumber: t } : base
}

