// @photonvox/calling: the PhotonVox app's calling engine (docs/A1-PLAN.md §11), one for the browser, desktop and mobile apps.
// Platform-neutral: no DOM and no Node APIs here (tsconfig.core.json); platforms plug in through interfaces. No runtime dependencies.
// P0 is a skeleton: the protocol guard, signaling client, call state machine and route() come in P7.

/** The package's version, kept equal to package.json's (test/core/version.test.ts). */
export const VERSION = '0.1.0'
