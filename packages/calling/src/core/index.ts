// @photonvox/calling: the PhotonVox app's calling engine (docs/A1-PLAN.md §11), one for the browser, desktop and mobile apps.
// Platform-neutral: no DOM and no Node APIs here (tsconfig.core.json); platforms plug in through interfaces (media/adapter.ts,
// signaling/transport.ts, device/keys.ts), and the browser's are in @photonvox/calling/web. No runtime dependencies.

/** The package's version, kept equal to package.json's (test/version.test.ts). */
export const VERSION = '0.1.0'

// The protocol (contract/calling/v1): message types, the runtime guard, the envelope's bookkeeping.
export * from './protocol/messages'
export { FORMS, decodeFrame, guardToDevice, guardToGateway } from './protocol/guard'
export type { Direction, Guarded } from './protocol/guard'
export { ACK_TIMEOUT_MS, RequestError, isoMs } from './protocol/envelope'
export type { FailureCode, LocalCode, Outgoing } from './protocol/envelope'

// Device identity: keys, key stores and what a device signs (§6.3, §7.1).
export { slotOf } from './device/keys'
export type { DeviceRecord, KeyMaker, KeyStore, Signer } from './device/keys'
export {
  LABELS, SIGNATURE_BYTES, SPKI_BYTES, SigningError, base64url, connectHost, connectString, enrollProof, enrollString, fromBase64url, hex,
  isP256Spki, keySha256, normalizePairingCode, p1363FromDer, pairProof, pairString, signConnect, signString,
} from './device/sign'
export type { Proof } from './device/sign'
export { PUSH_LABEL, PUSH_TOKEN, pushProof, pushString, tokenSha256 } from './device/push'
export type { PushKind, PushRegistration } from './device/push'
export { REPORT_LABEL, REPORT_MAX, SIGN_OUT_LABEL, reportProof, reportString, signOutProof, signOutString } from './device/self'
export { sha256 } from './device/sha256'

// The platform's side (§11.2).
export type { Clock, Direction as MediaDirection, MediaAdapter, OfferOptions, Peer, PeerFactory, PeerState, Permission } from './media/adapter'
export type { Socket, Transport } from './signaling/transport'

// The session with the gateway.
export {
  BACKOFF_MAX_MS, BACKOFF_MIN_MS, DEAD_LINK_MS, HEALTHY_MS, OPEN_TIMEOUT_MS, SignalingClient, UNRECOGNIZED_AFTER_MS,
} from './signaling/client'
export type { CallMessage, ClientEvents, ClientOptions, ClientState, Served } from './signaling/client'

// Calls: the state machine (§11.3) and the engine.
export { EMERGENCY_WAIT_MS, END_REASONS, EVENTS, RESUME_GRACE_MS, STATES, TRANSITIONS, dial, pickup, resumable, ring, step } from './call/machine'
export type { Call, Effect, EndReason, Event, EventType, Notice, NoticeCode, Op, ResumedState, StateName, Step } from './call/machine'
export { CallingEngine, GATHER_MS, HISTORY } from './call/engine'
export type { ActionResult, CallView, DialResult, EngineEvents, EngineOptions, Refusal, Tone } from './call/engine'

// Presence (§11.5, P11): colleagues' states and the parked calls, for a People list and the pickup picker.
export { PRESENCE_RETRY_MAX_MS, PRESENCE_RETRY_MIN_MS, PresenceWatcher } from './presence/watch'
export type { PresenceEvents, PresenceOptions, PresenceStatus, PresenceView } from './presence/watch'

// What a dialed number does (§11.4; ARCHITECTURE §18a part 4, layer 1).
export { ADDRESS_TEST_933, COMMON_EMERGENCY, EMERGENCY_911, GSM_EMERGENCY_112, normalize } from './emergency/numbers'
export type { Dialed } from './emergency/numbers'
export { BROWSER_DEVICE, route } from './emergency/route'
export type { Action as RouteAction, Cellular, DeviceState, Kind as RouteKind, Platform as DevicePlatform, Reason as RouteReason, Route, RouteConfig, Sim } from './emergency/route'
