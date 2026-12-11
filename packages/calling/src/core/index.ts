// @photonvox/calling: the PhotonVox app's calling engine (docs/A1-PLAN.md §11), one for the browser, desktop and mobile apps.
// Platform-neutral: no DOM and no Node APIs here (tsconfig.core.json); platforms plug in through interfaces. No runtime dependencies.
// P1 adds the protocol (contract/calling/v1): the message types and the runtime guard. The signaling client, call state machine and route()
// come in P7.

/** The package's version, kept equal to package.json's (test/version.test.ts). */
export const VERSION = '0.1.0'

export * from './protocol/messages'
export { decodeFrame, guardToDevice, guardToGateway } from './protocol/guard'
export type { Direction, Guarded } from './protocol/guard'
