// contract/calling/v1 in TypeScript (docs/A1-PLAN.md §6.1–6.2): the frames a device and vox-gateway exchange, kept by hand beside the
// schema. test/contract.test.ts holds these constants to the schema, and guard.ts (the runtime check) to every sample and invalid case.
// No message carries a SIP credential: the only credential is a TURN REST credential inside an ICE server.

/** The WebSocket subprotocol; the gateway refuses an upgrade without it. */
export const SUBPROTOCOL = 'photonvox.calling.v1'

/** The largest frame either side accepts; a larger one closes the session with 4413. */
export const MAX_FRAME_BYTES = 65536
/** The longest SDP, in characters. */
export const MAX_SDP = 16384
/** Calls at once per device (`limits.calls` in ready); emergency calls bypass it (docs/A1-PLAN.md §10.7). */
export const MAX_CALLS = 3
/** The most calls a connect may resume and a ready may list: `limits.calls` at its most (10) and the emergency calls that bypass it. */
export const MAX_LISTED_CALLS = 16

/** WebSocket close codes (§6.2). */
export const CLOSE = {
  normal: 1000,
  restarting: 1012, // after going_away
  badMessage: 4400, // a bad message, or no subprotocol
  unauthorized: 4401, // every authentication failure alike; never proof of revocation, so never a wipe
  noConnect: 4408, // no connect within 10 s
  replaced: 4409, // a newer session of the same device
  signedOut: 4410, // only after a valid signature by a revoked key: the device wipes its key
  tooLarge: 4413,
  tooMany: 4429,
} as const

export const ERROR_CODES = [
  'bad_request', 'unknown_call', 'call_gone', 'not_allowed', 'busy', 'too_many', 'line_unavailable', 'engine_unavailable', 'timeout',
  'not_supported', 'draining', 'internal',
] as const
export type ErrorCode = (typeof ERROR_CODES)[number]

/** Features a gateway may announce in hello. A device uses a feature's messages only when it is announced, and ignores names it does not know. */
export const FEATURES = ['hold', 'dtmf', 'transfer', 'park', 'presence', 'presence_stale', 'parked_party'] as const
export type Feature = (typeof FEATURES)[number]

export const PLATFORMS = ['browser', 'desktop', 'ios', 'android'] as const
export type Platform = (typeof PLATFORMS)[number]
export const RING_MODES = ['everywhere', 'app', 'desk'] as const
export type RingMode = (typeof RING_MODES)[number]
export const LINE_REASONS = ['registry_stale', 'credential_refused', 'no_credential', 'engine_unavailable'] as const
export type LineReason = (typeof LINE_REASONS)[number]
export const PROGRESS_STATES = ['trying', 'ringing', 'early'] as const
export const DECLINE_REASONS = ['busy', 'decline'] as const
export const CANCEL_REASONS = ['answered_elsewhere', 'caller_gone', 'timeout'] as const
export const BYE_REASONS = ['hung_up', 'remote_hung_up', 'failed', 'transferred', 'signed_out', 'shutdown', 'lost'] as const
export const REOFFER_PURPOSES = ['hold', 'resume', 'ice_restart', 'remote'] as const
export const TRANSFER_STATES = ['trying', 'ringing', 'done', 'failed'] as const
export const PRESENCE_STATES = ['available', 'ringing', 'on_call', 'offline'] as const
export const SIGNED_OUT_REASONS = ['signed_out', 'revoked', 'removed'] as const
export const RESUMED_STATES = ['setup', 'ringing', 'active'] as const

/** One frame. `ts` is RFC 3339 in UTC with milliseconds; `id` is ^[A-Za-z0-9_-]{1,64}$ and idempotent per session. */
export interface Envelope<T extends string, B> {
  id: string
  type: T
  ts: string
  body: B
}

export type Empty = Record<string, never>

export interface IceServer { urls: string[]; username?: string; credential?: string }
export interface IceConfig { servers: IceServer[]; ttl_s: number }

export type LineState =
  | { user: string; extension: string; name: string; ring: RingMode; state: 'ready' }
  | { user: string; extension: string; name: string; ring: RingMode; state: 'unavailable'; reason: LineReason }

export interface PresenceState { extension: string; state: (typeof PRESENCE_STATES)[number]; since: string }
/** A call waiting in a parking slot. `from` (feature parked_party, only to a watch that asked) is who is parked: the parked leg's caller ID, as a ring's `from`. */
export interface ParkedCall { slot: string; since: string; from?: { number: string; name?: string } }

export interface Ready {
  session: string
  line: LineState
  features: string[]
  limits: { calls: number; message_bytes: number }
  ice: IceConfig
  calls: { call_id: string; state: (typeof RESUMED_STATES)[number] }[]
}
export interface SdpResult { sdp: string }
/** slot is null when the gateway could not tell which slot the call went to. */
export interface ParkResult { slot: string | null }
export interface PresenceSnapshot { states: PresenceState[]; parked: ParkedCall[] }
export type AckResult = Ready | IceConfig | SdpResult | ParkResult | PresenceSnapshot | Empty

export interface AckError { code: ErrorCode; detail: string; sip_status?: number; retry_after_ms?: number }
export type AckBody = { ack: string; ok: true; result: AckResult } | { ack: string; ok: false; error: AckError }

// ---- gateway -> device ----
export type Hello = Envelope<'hello', { protocol: 1; nonce: string; server_time: string; expires_in_s: number; features: string[] }>
export type Ping = Envelope<'ping', Empty>
export type Progress = Envelope<'progress', { call_id: string; state: (typeof PROGRESS_STATES)[number]; sdp?: string }>
export type Answered = Envelope<'answered', { call_id: string; sdp: string }>
export type Ring = Envelope<'ring', { call_id: string; from: { number: string; name?: string }; sdp: string; ice: IceConfig }>
export type CancelNotice = Envelope<'cancel', { call_id: string; reason: (typeof CANCEL_REASONS)[number] }>
export type TransferProgress = Envelope<'transfer_progress', { call_id: string; status: (typeof TRANSFER_STATES)[number]; sip_status?: number }>
export type Line = Envelope<'line', LineState>
/** `stale` (feature presence_stale, only to a watch that asked): true, the states are the last known; false, they are current again. */
export type Presence = Envelope<'presence', { changes: PresenceState[]; parked?: ParkedCall[]; stale?: boolean }>
export type SignedOut = Envelope<'signed_out', { reason: (typeof SIGNED_OUT_REASONS)[number] }>
export type GoingAway = Envelope<'going_away', { retry_after_ms: number }>

// ---- device -> gateway ----
export type Connect = Envelope<'connect', { device_id: string; sig: string; platform: Platform; app_version: string; resume?: string[] }>
export type IceRequest = Envelope<'ice', Empty>
export type Call = Envelope<'call', { call_id: string; to: string; sdp: string }>
export type Answer = Envelope<'answer', { call_id: string; sdp: string }>
export type Decline = Envelope<'decline', { call_id: string; reason: (typeof DECLINE_REASONS)[number] }>
export type CancelRequest = Envelope<'cancel', { call_id: string }>
export type Dtmf = Envelope<'dtmf', { call_id: string; digits: string; duration_ms: number }>
export type Transfer = Envelope<'transfer', { call_id: string; to: string } | { call_id: string; replaces: string }>
export type Park = Envelope<'park', { call_id: string }>
export type Pickup = Envelope<'pickup', { call_id: string; slot: string; sdp: string }>
/**
 * `stale: true` (sent only when presence_stale is announced) asks to be told when the states go out of date (Presence's stale);
 * `parties: true` (only when parked_party is announced) asks that each parked call carries who is parked (ParkedCall's from).
 */
export type PresenceWatch = Envelope<'presence_watch', { stale?: boolean; parties?: boolean }>
export type PresenceUnwatch = Envelope<'presence_unwatch', Empty>

// ---- both ways ----
export type Bye = Envelope<'bye', { call_id: string; reason?: (typeof BYE_REASONS)[number]; sip_status?: number }>
export type Reoffer = Envelope<'reoffer', { call_id: string; sdp: string; purpose: (typeof REOFFER_PURPOSES)[number] }>
export type Ack = Envelope<'ack', AckBody>

/** What the gateway sends (the contract's to_device). */
export type ToDevice =
  | Hello | Ping | Progress | Answered | Ring | CancelNotice | Bye | Reoffer | TransferProgress | Line | Presence | SignedOut | GoingAway | Ack
/** What a device sends (the contract's to_gateway). */
export type ToGateway =
  | Connect | IceRequest | Call | Answer | Decline | CancelRequest | Bye | Reoffer | Dtmf | Transfer | Park | Pickup | PresenceWatch
  | PresenceUnwatch | Ack
