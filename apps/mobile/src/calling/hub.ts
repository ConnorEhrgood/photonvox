// The app's calling hub (the Android twin of web/src/calling/hub.ts): ONE per app, kept outside React so calls survive navigation. It owns
//
//   pairing / sign-out        PVKeystore, PVSecureStore, vox-api's POST /devices/v1/pair (src/pairing)
//   PhotonID sign-in          the browser, PKCE, then vox-api's POST /tenants/{id}/me/devices with the person's token (src/auth); the token
//                             lives in this object's memory until the phone is enrolled, and nowhere else
//   the session               SignalingClient + CallingEngine + PresenceWatcher over PVSocket (pvSocketTransport), keys in the Keystore
//   Telecom                   engine ring -> reportIncomingCall; system Answer/Reject/Disconnect/Hold/Mute -> engine; engine state -> setActive/
//                             setHeld/endCall; audio routes
//   every dial                route() with PVDevice's cellular state: an emergency number on a phone with service goes to PVDevice.openDialer
//                             (ACTION_DIAL) and NEVER to the gateway, the engine, or Telecom; voip911 only where route() says so
//   "stay connected"          PVForeground plus keeping the client up in the background; reconnect on a network change
//   push (FCM, A3-PUSH.md)    a call push makes the session connect and claim the call (src/calling/incomingCall.ts runs it for a killed
//                             app); a cancel push ends a ringing call here; a new token goes to POST /devices/v1/self/push
//
// React reads it through snapshot()/subscribe() (useSyncExternalStore in HubProvider). The hub never logs or shows a key, code or token.

import {
  BROWSER_DEVICE, CallingEngine, EMERGENCY_911, PresenceWatcher, SignalingClient, normalize, pushProof, reportProof, route, signOutProof, slotOf, tokenSha256,
} from '@photonvox/calling'
import type {
  CallView, Clock, DeviceState, Route, RouteConfig, EndReason as EngineEndReason, Refusal as EngineRefusal, KeyMaker, KeyStore, MediaAdapter, Notice, PresenceView, Signer,
  Tone, Transport,
} from '@photonvox/calling'
import { NO_PINS, loadConfig } from '../config'
import type { AppConfig } from '../config'
import type { AudioRoute, AudioRoutes, CellularState, EndReason, Native, TelecomPermissions } from '../native/contract'
import { deviceKeyStore, keystoreKeyMaker, pvSocketTransport, routeDeviceState } from '../native/adapters'
import type { NativeBundle } from '../native/registry'
import { dropPending, enrollWithToken, findLines, finishSignIn, startSignIn, undoEnrollment } from '../auth/signin'
import type { Choice, SignInDeps } from '../auth/signin'
import { SIGNIN_MESSAGES, SignInError } from '../auth/oidc'
import { APP_KEYS, PairError, cleanModel, cleanVersion, pairDevice, pushable, readPaired } from '../pairing/pair'
import type { Line, Paired } from '../pairing/pair'
import { INPUT_MESSAGES, parsePairInput, splitPins } from '../pairing/link'
import { EMERGENCY_NOTICE_VERSION, SIGNED_OUT_BY_OTHERS } from '../emergency/notice'
import { noticeLine } from './noticeText'
import { Reports } from './reports'
import { isLater, ringProblems } from './ring'
import type { RingProblem } from './ring'
import type { NetworkMonitor, NetworkState } from './network'
import { routeConfig } from './routeConfig'

export type Phase = 'loading' | 'unpaired' | 'paired'

export interface CallTimes {
  startedAt: number
  answeredAt?: number
  endedAt?: number
}

export interface RecentEntry {
  id: string
  direction: 'in' | 'out'
  number: string
  name?: string
  startedAt: number
  answeredAt?: number
  endedAt?: number
  /** `elsewhere`: another phone of the line answered it. */
  outcome: 'answered' | 'missed' | 'declined' | 'unanswered' | 'failed' | 'phone_dialer' | 'elsewhere'
  /** An emergency, 933 or test call: it can never be called back from here. */
  emergency: boolean
}

export interface Banner {
  kind: 'signed_out' | 'not_recognized' | 'replaced' | 'wipe_failed' | 'error'
  text: string
}

/** The other party of a call this phone parked: what the parked-calls list and the picked-up call are labelled with. */
export interface ParkedParty {
  number: string
  name?: string
}

/** The park that just happened on this phone (the call is over, so the person is told where it went). */
export interface LastPark extends ParkedParty {
  /** null: the gateway could not say. */
  slot: string | null
  at: number
}

/** Where the PhotonID sign-in is. `message` says why it went back to idle (a failure or a cancel), until the next try. */
export interface SignInView {
  step: 'idle' | 'starting' | 'browser' | 'finishing' | 'choose'
  /** The lines to pick from (step 'choose'). */
  choices?: readonly Choice[]
  message?: string
}

/**
 * What 911 does on this phone right now, by the same route() a dial takes: `dialer` opens the phone's own dialer, `photonvox` places the call over
 * PhotonVox (no cellular service, or no phone in the device, or its dialer could not be opened), `none` can do neither.
 */
export type EmergencyPath = 'dialer' | 'photonvox' | 'none'

export interface EmergencyFailed {
  /** 911, 933 or the test number. */
  number: string
  at: number
}

const SIGNED_OUT_IDLE: SignInView = { step: 'idle' }

export interface HubSnapshot {
  phase: Phase
  config: AppConfig | undefined
  line: Line | undefined
  /** The gateway link: the client's state, or 'off' with no session. */
  link: string
  calls: readonly CallView[]
  times: Readonly<Record<string, CallTimes>>
  /** consult call id -> the call it was made for (an attended transfer in progress). */
  consults: Readonly<Record<string, string>>
  /** The newest notice of each call (live or ended). */
  notices: Readonly<Record<string, Notice>>
  recents: readonly RecentEntry[]
  /** slot -> the party of a call this phone parked there (only what this phone knows; a colleague's park has no entry). */
  parkedHere: Readonly<Record<string, ParkedParty>>
  lastPark: LastPark | undefined
  presence: PresenceView
  audio: AudioRoutes
  tone: Tone
  stayConnected: boolean
  micDenied: boolean
  banner: Banner | undefined
  /** A pairing is in progress. */
  busy: boolean
  /** The PhotonID sign-in (the Pair screen's "Sign in"); `idle` unless the person started one. */
  signIn: SignInView
  emergencyPath: EmergencyPath
  /** The address a 911 call over PhotonVox sends, as vox-api said it; undefined when it has not. */
  emergencyAddress: string | undefined
  /** The person confirmed the 911 notice this version of the app has (src/emergency/notice.ts). */
  emergencyConfirmed: boolean
  /** The emergency calls PhotonVox carries because the phone's dialer could not be opened. */
  dialerFailedCalls: readonly string[]
  /** This device has a phone in it: its own dialer can be tried for 911 even where it shows no service (Android looks for any network then). */
  hasPhone: boolean
  /** The last emergency call PhotonVox could not carry: it ended before anyone answered, and not by the person. Until it is dismissed or 911 is dialed again. */
  emergencyFailed: EmergencyFailed | undefined
  /** What keeps an incoming call from being heard on this phone; empty when nothing does (or it could not be read). */
  ringProblems: readonly RingProblem[]
  /** The person said "Not now" to the one that is no fault today (ring.ts isLater): Settings alone says it from then on. */
  unusedLater: boolean
}

export type Refusal = 'invalid' | 'too_many' | 'offline' | 'not_supported' | 'microphone' | 'emergency' | 'not_paired' | 'dialer_failed'

export type DialOutcome =
  | { kind: 'call'; id: string }
  /** Handed to the phone's own dialer (ACTION_DIAL): an emergency number on a phone with service. */
  | { kind: 'phone'; number: string }
  | { kind: 'refused'; reason: Refusal }

export type PairOutcome = { ok: true } | { ok: false; message: string }

export interface HubDeps {
  bundle: NativeBundle
  media: MediaAdapter
  clock: Clock
  uuid: () => string
  fetch: typeof fetch
  network?: NetworkMonitor
  /** The test emergency number (debug builds only; routeConfig drops it in a release build). */
  testNumber?: string
  /** How long a cellular-state read may take before route() runs on what was last known (an emergency number is never held up). */
  deviceTimeoutMs?: number
}

/** How long the "parked in slot" line stays up. */
const PARK_LINE_MS = 15_000
/** The most calls Recents keeps on the phone. */
const RECENTS_KEPT = 100
/** How long a parked call is kept in mind before a presence list that lacks it counts as the slot being empty. */
const PARK_GRACE_MS = 30_000
const EMPTY_PRESENCE: PresenceView = { status: 'off', states: {}, parked: [] }
/** Engine states in which the call has been answered. */
const ANSWERED: ReadonlySet<string> = new Set(['active', 'holding', 'held', 'resuming', 'transferring', 'parking'])
/** A phone with service, which is what a read that cannot be had is taken to be: an emergency number then goes to the phone's dialer. */
const ASSUMED_CELL: CellularState = { hasTelephony: true, serviceState: 'in_service', airplaneMode: false, simState: 'ready' }
const NO_CALLS_MS = 1500
const PUSH_TOKEN_MS = 3000
const PUSH_POST_MS = 15_000
const REPORT_POST_MS = 15_000
/** A second tap on Call this soon after the first is the same 911 call, not another one (no call limit holds an emergency call back). */
const SAME_TAP_MS = 3000
const RING_STATE_MS = 2000
/** vox-api is told how a phone stands when it changes, and at least this often (so that "can ring" is not a year old). */
const RING_REPORT_MS = 24 * 3600_000
/** Signing out waits this long for the last reports, for vox-api, and for Firebase: a phone with no network still signs out in seconds. */
const LEAVE_REPORTS_MS = 2000
const LEAVE_TELL_MS = 5000
const LEAVE_PUSH_MS = 3000
/** A connect that gets no `ring` for a pushed call this long after `ready` means the gateway no longer holds the call (A3-ANDROID.md, PVPush). */
export const CLAIM_GRACE_MS = 3000
/** The most a pushed call waits to be claimed (the native side ends an unclaimed one as missed after 60 s). */
export const CLAIM_MAX_MS = 40_000
/** How long what Telecom said about a call the engine does not have yet (answered, declined, ended) is kept for the ring that follows. */
const EARLY_MS = 120_000
/** A call id in a push message (the native PushPayload's own form). */
const PUSH_ID = /^[A-Za-z0-9._:-]{1,64}$/u
const ID_KEYS = ['c', 'call', 'call_id', 'callId', 'id']
const TYPE_KEYS = ['t', 'type', 'kind']
const firstOf = (data: Record<string, string>, keys: string[]): string | undefined => {
  for (const k of keys) {
    const v = data[k]
    if (typeof v === 'string' && v.trim() !== '') return v.trim()
  }
  return undefined
}
const errorCode = (e: unknown): string => String((e as { code?: unknown } | null)?.code ?? '')
/** On the Pair screen after a sign-out vox-api did not hear of. */
export const SIGNED_OUT_UNTOLD =
  "Signed out on this phone, but the phone system couldn't be told. This phone may still be listed for your line: remove it under My phone in the PhotonVox web app, or ask your admin."
/** What Telecom is told for an emergency call: not a number (see syncTelecom). */
export const EMERGENCY_LABEL = 'emergency'
export const EMERGENCY_NAME = 'Emergency call over PhotonVox'
/**
 * What Telecom is told for a call to an extension whose digits the OS also calls an emergency number (112 where it is a colleague's line,
 * docs/A1-PLAN.md §11.6). Not a number and with no digit in it: Telecom is never handed digits it could take for an emergency dial, as
 * with EMERGENCY_LABEL. The call itself goes through PhotonVox's engine to the extension, like any other.
 */
export const EXTENSION_LABEL = 'extension'

/**
 * The name Telecom shows for a call to an extension it is given under EXTENSION_LABEL: the colleague's name when the app has one (the
 * engine's remote name; the presence list carries none today), else 'Extension 112'. The digits may be in the name: Telecom reads the
 * address (`sip:extension@photonvox.invalid`, built from the number alone: CallAddress.of), never the display name, as a number.
 */
export function extensionName(remote: { number: string; name?: string }): string {
  const n = remote.name?.trim() ?? ''
  return n !== '' ? n : `Extension ${remote.number}`
}

/** Why Telecom is told a call ended (the engine's reason, and which way the call went). */
export function telecomReason(reason: EngineEndReason | undefined, direction: 'in' | 'out'): EndReason {
  switch (reason) {
    case 'hung_up':
    case 'transferred':
    case 'parked':
      return 'local'
    case 'remote_hung_up':
      return 'remote'
    case 'declined':
      return direction === 'in' ? 'rejected' : 'remote'
    case 'answered_elsewhere':
      return 'answered_elsewhere'
    case 'caller_gone':
      return 'missed'
    case 'timeout':
      return direction === 'in' ? 'missed' : 'error'
    default:
      return 'error'
  }
}

/** The engine's refusals as the screens know them. */
const refusal = (r: EngineRefusal): Refusal => (r === 'unknown_call' || r === 'not_allowed' ? 'invalid' : r)

interface Session {
  client: SignalingClient
  engine: CallingEngine
  presence: PresenceWatcher
  paired: Paired
  alias: string
  offs: Array<() => void>
}

type TelecomState = 'ringing' | 'dialing' | 'active' | 'held'
/** What Telecom told us about a call before the engine had it: the user answered, declined, or the call is gone. */
type Early = 'answer' | 'reject' | 'gone'
export type ClaimResult = 'claimed' | 'gone'

export class CallingHub {
  private readonly d: HubDeps
  private readonly native: Native
  private readonly keyMaker: KeyMaker<string>
  private readonly keyStore: KeyStore<string>
  private readonly listeners = new Set<() => void>()
  private readonly offs: Array<() => void> = []
  private readonly told = new Map<string, TelecomState>()
  private readonly times = new Map<string, CallTimes>()
  private readonly notices = new Map<string, Notice>()
  private readonly parkedHere = new Map<string, { party: ParkedParty; at: number }>()
  /** Calls whose party is not what the engine knows (a pickup is a call to a slot): call id -> the parked party. */
  private readonly labels = new Map<string, ParkedParty>()
  /**
   * The "directory" route() reads (RouteConfig.extensions, §11.6) is the gateway's PRESENCE list, the same one the People screen shows: the
   * extensions the gateway has seen registered or on a call (gateway/internal/presence/derive.go: first digit 1-8, 2 to 5 digits), kept as
   * offline afterwards within the session, and replaced whole by each full snapshot. An extension that is offline and has never been seen in
   * this session is NOT in it, so dialing it still follows the OS rule (the dialer, or voip911): the safe direction. A complete directory
   * (every published user, from vox-api /tenants/{id}/me/directory) would be a better source and is a follow-up.
   * Presence is watched for the whole shell (src/AppShell.tsx usePresenceWatch), so the set is empty only until the first presence snapshot
   * after the session opens. A snapshot replaces the set, so an extension deleted mid-session stays in it until the next full snapshot
   * (accepted: the call would go to the phone system as an ordinary extension and fail there, never to the cellular network). The engine
   * holds this same Set, so a change reaches it at once. Emptied when the session closes; kept (as last known) when the watch stops.
   */
  private readonly extensions = new Set<string>()
  /** Calls placed to an extension whose digits the OS calls an emergency number: Telecom gets EXTENSION_LABEL for them, never the digits. */
  private readonly extensionCalls = new Set<string>()
  /** The numbers being dialed that way right now (set only around engine.dial, so a call the engine reports at once is already labelled). */
  private readonly extensionDials = new Set<string>()
  /** A pickup being placed: the engine's call to this slot gets the party's label as soon as it exists. */
  private pickingUp: { slot: string; party: ParkedParty } | undefined
  private lastPark: LastPark | undefined
  private parkTimer: unknown
  private readonly consults = new Map<string, string>()
  private readonly handoffs: RecentEntry[] = []
  /** Recents from before: earlier sessions, calls the engine has let go of, and pushed calls nobody took. Newest first. */
  private kept: RecentEntry[] = []
  private keptText = ''
  private readonly device: DeviceState = { ...BROWSER_DEVICE }
  private lastCell: CellularState = ASSUMED_CELL
  private session: Session | undefined
  private link: { close(code?: number, reason?: string): void } | undefined
  private queue: Promise<unknown> = Promise.resolve()
  private watching = 0
  private visible = true
  private lastNetwork: NetworkState | undefined
  private started = false
  private snap: HubSnapshot
  private appVersion = '0.1.0'
  private model = ''
  private micGranted: boolean | undefined
  private permissionsAsked: Promise<TelecomPermissions> | undefined
  private readonly early = new Map<string, { what: Early; at: number }>()
  private readonly claims = new Map<string, Promise<ClaimResult>>()
  private ringbackOn = false
  private pushChain: Promise<unknown> = Promise.resolve()
  /** The person's PhotonID access token between the sign-in and the enrollment. In memory only; cleared on every way out. */
  private token: string | null = null
  private signInRunning = false
  /** Settles when init() has finished (the session is open, or there is none): a push held by the native side until JS subscribed must wait for it. */
  private readonly booted: Promise<void>
  private bootDone: () => void = () => undefined
  private lastPushT = 0
  /** A sign-out under way: a second tap waits for the same one. */
  private leaving: Promise<boolean> | undefined
  private readonly reports: Reports
  private pushRenewed = false
  /** The last try to open the phone's dialer failed: until one works, 911 is said to go over PhotonVox, because it does (handOff). */
  private dialerBroken = false
  private readonly dialerFailedCalls = new Set<string>()
  private emergencyFailed: EmergencyFailed | undefined
  /** The ended emergency calls that were looked at (emergencyOver): each once. */
  private readonly emergencyOvers = new Set<string>()
  /** Pushed calls another phone of the line answered, as their cancel push said. */
  private readonly answeredElsewhere = new Set<string>()

  constructor(deps: HubDeps) {
    this.d = deps
    this.booted = new Promise<void>((resolve) => (this.bootDone = resolve))
    this.native = deps.bundle.native
    this.keyMaker = keystoreKeyMaker(this.native.keystore)
    this.keyStore = deviceKeyStore(this.native.secureStore, this.native.keystore)
    this.reports = new Reports({ store: this.native.secureStore, now: () => this.d.clock.now(), appVersion: () => this.appVersion, send: (text) => this.sendReport(text) })
    this.snap = {
      phase: 'loading', config: undefined, line: undefined, link: 'off', calls: [], times: {}, consults: {}, notices: {}, recents: [], parkedHere: {}, lastPark: undefined,
      presence: EMPTY_PRESENCE, audio: { current: 'earpiece', available: ['earpiece', 'speaker'] }, tone: 'off', stayConnected: false,
      micDenied: false, banner: undefined, busy: false, signIn: SIGNED_OUT_IDLE,
      emergencyPath: 'dialer', emergencyAddress: undefined, emergencyConfirmed: false, dialerFailedCalls: [], hasPhone: true, emergencyFailed: undefined, ringProblems: [], unusedLater: false,
    }
  }

  // ---- React's side ----

  /** The hub's clock, for timers on screen (call lengths are measured on it). */
  now = (): number => this.d.clock.now()

  snapshot = (): HubSnapshot => this.snap

  subscribe = (cb: () => void): (() => void) => {
    this.listeners.add(cb)
    return () => void this.listeners.delete(cb)
  }

  private publish(patch: Partial<HubSnapshot> = {}): void {
    const s = this.session
    const calls = s === undefined ? [] : s.engine.list().map((c) => this.labelled(c))
    this.snap = {
      ...this.snap,
      ...patch,
      calls,
      parkedHere: Object.fromEntries([...this.parkedHere].map(([slot, e]) => [slot, e.party])),
      lastPark: this.lastPark,
      times: Object.fromEntries(this.times),
      consults: Object.fromEntries(this.consults),
      notices: Object.fromEntries(this.notices),
      recents: this.recents(),
      link: s === undefined ? 'off' : s.client.state,
      presence: s === undefined ? EMPTY_PRESENCE : s.presence.view(),
      emergencyPath: this.emergencyPath(),
      dialerFailedCalls: [...this.dialerFailedCalls],
      hasPhone: this.lastCell.hasTelephony,
      emergencyFailed: this.emergencyFailed,
    }
    for (const l of [...this.listeners]) l()
  }

  private routeConfig(): RouteConfig {
    return routeConfig({
      debug: this.snap.config?.debug ?? false,
      extensions: this.extensions,
      ...(this.d.testNumber === undefined ? {} : { testNumber: this.d.testNumber }),
    })
  }

  // ---- start ----

  /** Reads the config and the paired device, wires Telecom and the network, and connects when the phone is paired. Once. */
  async init(): Promise<void> {
    if (this.started) return
    this.started = true
    try {
      await this.start()
    } catch {
      // Whatever went wrong, the person gets a screen to pair on, never a spinner that does not end.
      this.publish({ phase: 'unpaired', banner: { kind: 'error', text: "PhotonVox couldn't start. Pair this phone again, or restart the app." } })
    } finally {
      this.bootDone()
    }
  }

  private async start(): Promise<void> {
    const b = this.d.bundle
    const [config, version, model] = await Promise.all([
      loadConfig(b.buildConfig, this.native.secureStore),
      this.native.device.getAppVersion().catch(() => ''),
      this.native.device.getModel().catch(() => ''),
    ])
    this.appVersion = cleanVersion(version, cleanVersion(config.versionName, '0.1.0'))
    this.model = cleanModel(model)
    this.listen()
    await this.native.telecom.registerPhoneAccount().catch(() => undefined)
    const stay = (await this.native.secureStore.get(APP_KEYS.stayConnected).catch(() => null)) === '1'
    const found = await readPaired(this.native.secureStore, this.keyStore).catch(() => null)
    this.kept = await this.readRecents()
    const unusedLater = (await this.native.secureStore.get(APP_KEYS.unusedLater).catch(() => null)) === '1'
    this.snap = { ...this.snap, config, stayConnected: stay, unusedLater, ...(await this.readEmergency()) }
    if (found === null) {
      void this.refreshDevice()
      return this.publish({ phase: 'unpaired' })
    }
    // A key the Keystore no longer has (the phone was restored from a backup, the key was lost) can never sign in: start over.
    if (!(await this.native.keystore.hasKey(found.alias).catch(() => true))) {
      this.session = undefined
      return void (await this.wipeStored(found, { kind: 'error', text: "This phone's key is gone, so it can't sign in to PhotonVox. Pair it again." }))
    }
    await this.openSession(found.paired, found.alias)
    this.publish({ phase: 'paired', line: found.paired.line })
    void this.refreshDevice()
    if (stay) void this.native.foreground.start(this.notification()).catch(() => undefined)
    void this.refreshAudio()
    void this.syncPushToken().then(() => this.checkRing())
  }

  /** Re-reads the configuration (after the developer settings changed). */
  setConfig(config: AppConfig): void {
    this.publish({ config })
  }

  dispose(): void {
    for (const o of this.offs.splice(0)) o()
    this.closeSession()
  }

  private listen(): void {
    const ev = this.d.bundle.events
    this.offs.push(
      ev.PVTelecom.on('answer', (e) => this.systemAnswer(e.callId)),
      ev.PVTelecom.on('reject', (e) => this.systemReject(e.callId)),
      ev.PVTelecom.on('disconnect', (e) => this.systemDisconnect(e.callId)),
      ev.PVTelecom.on('hold', (e) => {
        if (this.callState(e.callId) === 'active') this.session?.engine.hold(e.callId)
      }),
      ev.PVTelecom.on('unhold', (e) => {
        if (this.callState(e.callId) === 'held') this.session?.engine.resume(e.callId)
      }),
      ev.PVTelecom.on('mute', (e) => {
        for (const c of this.session?.engine.list() ?? []) this.session?.engine.mute(c.id, e.muted)
        this.publish()
      }),
      ev.PVTelecom.on('audioRoute', (r) => this.publish({ audio: r })),
      // A data message is the gateway's wake-up for a call or its cancel (inert without Firebase).
      ev.PVPush.on('message', (e) => this.pushMessage(e.data)),
      // FCM rotated the token: the server must learn the new one.
      ev.PVPush.on('token', (e) => void this.sendPushToken(e.token)),
    )
    const net = this.d.network
    if (net !== undefined) this.offs.push(net.subscribe((s) => this.networkChanged(s)))
  }

  // ---- pairing and sign-out ----

  /** Pairs with a typed code, a pasted link or a link the system opened. The microphone and notifications are asked for after. */
  async pair(text: string): Promise<PairOutcome> {
    const config = this.snap.config
    if (config === undefined) return { ok: false, message: 'The app is still starting.' }
    if (this.session !== undefined) return { ok: false, message: 'This phone is already paired. Sign out first.' }
    if (this.snap.busy) return { ok: false, message: 'Pairing is already under way.' }
    const parsed = parsePairInput(text, { debug: config.debug, apiOrigin: config.apiOrigin })
    if (!parsed.ok) return { ok: false, message: INPUT_MESSAGES[parsed.error] }
    this.publish({ busy: true, banner: undefined })
    try {
      // The FCM token goes with the pairing, so the gateway can wake this phone (null without Firebase).
      const pushToken = (await this.within(this.native.push.getToken(), PUSH_TOKEN_MS)) ?? null
      const paired = await pairDevice(
        {
          keystore: this.native.keystore, secureStore: this.native.secureStore, keyMaker: this.keyMaker, keyStore: this.keyStore, fetch: this.d.fetch,
          now: () => this.d.clock.now(), model: this.model, appVersion: this.appVersion, defaultApiOrigin: config.apiOrigin, debug: config.debug,
          pushToken,
        },
        parsed.input,
      )
      await this.adopt(paired)
      return { ok: true }
    } catch (e) {
      this.publish({ busy: false })
      return { ok: false, message: e instanceof PairError ? e.message : "Pairing didn't work. Try again." }
    }
  }

  /** The tail both ways in share: read back what was kept, open the session, show the app, ask for the permissions. */
  private async adopt(paired: Paired): Promise<void> {
    const found = await readPaired(this.native.secureStore, this.keyStore)
    if (found === null) throw new PairError('bad_answer', 'The pairing could not be stored on this phone.')
    this.snap = { ...this.snap, config: await loadConfig(this.d.bundle.buildConfig, this.native.secureStore) }
    await this.openSession(found.paired, found.alias)
    this.publish({ busy: false, phase: 'paired', line: paired.line, signIn: SIGNED_OUT_IDLE })
    void this.native.push.setSignedOutNotice(false).catch(() => undefined)
    void this.ensurePermissions().catch(() => undefined).then(() => this.checkRing())
  }

  // ---- PhotonID sign-in (docs/A3-SIGNIN.md) ----

  /** What the sign-in steps need, or undefined when this build has no PhotonID client (or the app is still starting). */
  private signInDeps(): SignInDeps | undefined {
    const config = this.snap.config
    if (config === undefined || config.signIn === undefined) return undefined
    return {
      device: this.native.device, keystore: this.native.keystore, secureStore: this.native.secureStore, keyMaker: this.keyMaker, keyStore: this.keyStore,
      fetch: this.d.fetch, now: () => this.d.clock.now(), model: this.model, appVersion: this.appVersion, config: config.signIn, apiOrigin: config.apiOrigin,
      debug: config.debug,
    }
  }

  /** Back to idle, the token gone, and (when given) the reason in words. Never throws. */
  private signInEnded(message?: string): void {
    this.token = null
    this.publish({ signIn: message === undefined ? SIGNED_OUT_IDLE : { step: 'idle', message } })
  }

  private signInFailed(e: unknown): PairOutcome {
    const message = e instanceof SignInError ? (e.detail === undefined ? e.message : `${e.message} (${e.detail})`) : SIGNIN_MESSAGES.refused
    this.signInEnded(message)
    return { ok: false, message }
  }

  /** "Sign in": discovery, then the system browser. The answer comes back through `signInFinish`. */
  async signInStart(): Promise<PairOutcome> {
    const d = this.signInDeps()
    if (d === undefined) return { ok: false, message: SIGNIN_MESSAGES.not_set_up }
    if (this.session !== undefined) return { ok: false, message: 'This phone is already paired. Sign out first.' }
    if (this.snap.busy || this.signInRunning || this.snap.signIn.step !== 'idle') return { ok: false, message: SIGNIN_MESSAGES.busy }
    this.signInRunning = true
    this.publish({ signIn: { step: 'starting' }, banner: undefined })
    try {
      await startSignIn(d)
      this.publish({ signIn: { step: 'browser' } })
      return { ok: true }
    } catch (e) {
      return this.signInFailed(e)
    } finally {
      this.signInRunning = false
    }
  }

  /**
   * The browser handed `url` (the app's redirect) back. Ignored when nothing is waiting or the phone is paired. Otherwise: the code becomes a token,
   * the token finds the person's line(s), and with one it enrolls; with several the person picks (`signInChoose`).
   */
  async signInFinish(url: string): Promise<PairOutcome> {
    await this.booted
    const d = this.signInDeps()
    if (d === undefined || this.session !== undefined || this.snap.phase !== 'unpaired' || this.signInRunning || this.snap.signIn.step === 'finishing') return { ok: true }
    this.signInRunning = true
    try {
      const token = await finishSignIn(d, url, () => this.publish({ signIn: { step: 'finishing' } }))
      if (token === null) return { ok: true } // nothing was waiting: a replayed link is no error
      const choices = await findLines(d, token)
      if (choices.length > 1) {
        this.token = token // kept on the hub, in memory, for the person's pick
        this.publish({ signIn: { step: 'choose', choices } })
        return { ok: true }
      }
      return await this.enroll(d, token, choices[0] as Choice)
    } catch (e) {
      return this.signInFailed(e)
    } finally {
      this.signInRunning = false
    }
  }

  /** The person picked line `index` of the list `signIn.choices` showed. */
  async signInChoose(index: number): Promise<PairOutcome> {
    const d = this.signInDeps()
    const choice = this.snap.signIn.step === 'choose' ? this.snap.signIn.choices?.[index] : undefined
    const token = this.token
    if (d === undefined || choice === undefined || token === null || this.signInRunning || this.session !== undefined) return { ok: false, message: SIGNIN_MESSAGES.expired }
    this.signInRunning = true
    this.publish({ signIn: { step: 'finishing' } })
    try {
      return await this.enroll(d, token, choice)
    } catch (e) {
      return this.signInFailed(e)
    } finally {
      this.signInRunning = false
    }
  }

  private async enroll(d: SignInDeps, token: string, choice: Choice): Promise<PairOutcome> {
    this.publish({ signIn: { step: 'finishing' } })
    try {
      const pushToken = (await this.within(this.native.push.getToken(), PUSH_TOKEN_MS)) ?? null
      const paired = await enrollWithToken({ ...d, pushToken }, token, choice)
      this.token = null
      try {
        await this.adopt(paired)
      } catch (e) {
        // vox-api enrolled the phone and it was kept, but the session could not start: leave nothing half there (this phone, and vox-api's row).
        const kept = await this.keyStore.get(slotOf(paired.tenantId, paired.userKey)).catch(() => undefined)
        await this.wipeData(kept === undefined ? undefined : { alias: kept.keys, tenantId: paired.tenantId, userKey: paired.userKey }, undefined)
        await undoEnrollment(d, token, paired.deviceId)
        throw e instanceof SignInError ? e : new SignInError('storage')
      }
      return { ok: true }
    } finally {
      this.token = null
    }
  }

  /** "Cancel" while the browser is in front (or the list of lines is up): the waiting sign-in and the token are dropped. */
  async signInCancel(): Promise<void> {
    if (this.signInRunning) return
    this.token = null
    const d = this.signInDeps()
    if (d !== undefined) await dropPending(d)
    this.publish({ signIn: SIGNED_OUT_IDLE })
  }

  /** Whether a call to emergency services is up (or being placed): nothing may end it but the person or the far end. */
  emergencyUp(): boolean {
    return (this.session?.engine.list() ?? []).some((c) => c.emergency && c.state !== 'ending')
  }

  /**
   * Signs out on purpose: ends the calls, tells vox-api (so the line stops being pushed here and the phone leaves the person's list), then wipes the
   * device (the key, the record, every stored value) and stops the engine. Refused (false) while an emergency call is up: hanging up on the PSAP and
   * erasing the key is never one tap away (the gateway's own sign-out waits for it too).
   */
  async signOut(): Promise<boolean> {
    if (this.emergencyUp()) return false
    this.leaving ??= this.leave().finally(() => (this.leaving = undefined))
    return this.leaving
  }

  private async leave(): Promise<boolean> {
    const s = this.session
    if (s === undefined) {
      await this.wipe(undefined)
      return true
    }
    this.publish({ busy: true })
    try {
      for (const c of s.engine.list()) s.engine.hangup(c.id)
      await this.drained(NO_CALLS_MS)
      await this.within(this.reports.flush(), LEAVE_REPORTS_MS)
      if (this.emergencyUp()) return false // dialed in the meantime
      this.emergencyFailed = undefined
      this.closeSession() // before vox-api is told: the gateway's "signed out" would else read as an admin's doing
      const res = await this.postSelf(s, 'sign-out', (signer, t) => signOutProof(signer, s.paired.deviceId, t), LEAVE_TELL_MS)
      // vox-api's own 404 ("Not found") says that it lists no such device any more, which is as good. A server without the route says "Not Found".
      const gone = res?.status === 200 || (res?.status === 404 && (res.json as { detail?: unknown } | null)?.detail === 'Not found')
      // No network, or a server that has no such route yet: the phone is wiped all the same, and the person is told what is left to do.
      await this.wipeData(
        { alias: s.alias, tenantId: s.paired.tenantId, userKey: s.paired.userKey },
        gone ? undefined : { kind: 'signed_out', text: SIGNED_OUT_UNTOLD },
      )
      return true
    } finally {
      this.publish({ busy: false })
    }
  }

  /** The wipe: the session stops, Telecom is told, the foreground service stops, the key and every stored value go. Each step is tried. */
  private async wipe(banner: Banner | undefined): Promise<void> {
    const s = this.session
    return this.wipeData(s === undefined ? undefined : { alias: s.alias, tenantId: s.paired.tenantId, userKey: s.paired.userKey }, banner)
  }

  /** The wipe of a pairing that never got a session (its key was lost). */
  private wipeStored(found: { paired: Paired; alias: string }, banner: Banner): Promise<void> {
    return this.wipeData({ alias: found.alias, tenantId: found.paired.tenantId, userKey: found.paired.userKey }, banner)
  }

  private async wipeData(device: { alias: string; tenantId: string; userKey: string } | undefined, banner: Banner | undefined): Promise<void> {
    const alias = device?.alias
    const failures: string[] = []
    const attempt = async (what: string, f: () => Promise<unknown>): Promise<void> => {
      try {
        await f()
      } catch {
        failures.push(what)
      }
    }
    for (const id of [...this.told.keys()]) await attempt('telecom', () => this.native.telecom.endCall(id, 'local'))
    this.told.clear()
    this.closeSession()
    this.kept = []
    this.keptText = '' // a write still waiting then does nothing
    if (device !== undefined) {
      await attempt('record', () => this.keyStore.remove(slotOf(device.tenantId, device.userKey)))
    }
    if (alias !== undefined) await attempt('key', () => this.native.keystore.deleteKey(alias))
    await attempt('foreground', () => this.native.foreground.stop())
    // Not a failure when it can't be done now (no network): the native side ignores every push once the pairing is gone.
    await this.within(this.native.push.deleteToken(), LEAVE_PUSH_MS)
    await this.native.telecom.clearMissedCalls().catch(() => undefined)
    await this.reports.forget()
    await attempt('store', () => this.native.secureStore.clear())
    this.times.clear()
    this.notices.clear()
    this.consults.clear()
    this.handoffs.length = 0
    this.answeredElsewhere.clear()
    this.early.clear()
    this.dialerFailedCalls.clear()
    this.emergencyOvers.clear()
    const config = await loadConfig(this.d.bundle.buildConfig, this.native.secureStore).catch(() => this.snap.config)
    this.token = null
    this.publish({
      phase: 'unpaired', line: undefined, config, stayConnected: false, tone: 'off', signIn: SIGNED_OUT_IDLE,
      emergencyAddress: undefined, emergencyConfirmed: false, ringProblems: [], unusedLater: false,
      banner: failures.length > 0 ? { kind: 'wipe_failed', text: `Signed out, but this phone could not erase everything (${failures.join(', ')}). Try Sign out again.` } : banner,
    })
  }

  // ---- the session ----

  /**
   * The pins for the gateway: the pairing's, with the build's and the developer settings'. A new build that carries the spare key's pin therefore
   * covers a phone that was paired with the first one only. A build that says NO_PINS uses the ordinary certificate check instead.
   */
  private pins(paired: Paired): string[] {
    const own = this.snap.config?.gatewaySpkiPins ?? []
    return own.includes(NO_PINS) ? [] : [...new Set([...splitPins(paired.pin), ...own])]
  }

  private async openSession(paired: Paired, alias: string): Promise<void> {
    const b = this.d.bundle
    const signer = await this.keyMaker.signer(alias)
    const inner = pvSocketTransport(this.native.socket, b.events.PVSocket, { spkiPinsBase64: this.pins(paired) })
    const transport: Transport = {
      open: async (url, protocol) => {
        const socket = await inner.open(url, protocol)
        this.link = socket
        return socket
      },
    }
    const client = new SignalingClient({
      transport, url: paired.gatewayUrl, deviceId: paired.deviceId, signer, platform: 'android', appVersion: this.appVersion, clock: this.d.clock,
    })
    const config = this.routeConfig()
    const engine = new CallingEngine({ client, media: this.d.media, clock: this.d.clock, uuid: this.d.uuid, device: this.device, route: config })
    const presence = new PresenceWatcher({ client, clock: this.d.clock })
    const session: Session = { client, engine, presence, paired, alias, offs: [] }
    this.session = session
    session.offs.push(
      client.on({
        state: () => this.onClientState(session),
      }),
      engine.on({
        calls: (calls) => this.onCalls(session, calls),
        tone: (tone) => {
          this.publish({ tone })
          // Ringback is the engine's own tone for an outgoing call that rings with no early media: PVTelecom plays it (and Kotlin stops it
          // at setActive). Only an engine call ever makes it, so an emergency handoff to the dialer plays nothing.
          this.setRingback(tone === 'ringback')
        },
        notice: (id, n) => {
          this.notices.set(id, n)
          if (n.code === 'parked') this.rememberPark(session, id, n.slot ?? null)
          this.publish()
        },
        wipe: () => {
          // Out of sight nobody reads the banner, and the phone no longer rings: a notification says it. (An app that is not connected is told by push: PushHandler.kt.)
          if (!this.visible) void this.native.push.setSignedOutNotice(true).catch(() => undefined)
          void this.wipe({ kind: 'signed_out', text: SIGNED_OUT_BY_OTHERS })
        },
      }),
      presence.on({ presence: () => { const v = presence.view(); this.rememberExtensions(v); this.prunePark(v); this.publish() } }),
    )
    if (this.watching > 0) presence.watch()
    if (this.visible || this.snap.stayConnected) client.start()
    this.publish()
  }

  private closeSession(): void {
    const s = this.session
    if (s === undefined) return
    this.session = undefined
    this.extensions.clear()
    this.setRingback(false)
    for (const o of s.offs) o()
    s.presence.dispose()
    s.engine.dispose()
    s.client.stop()
    this.link = undefined
  }

  private onClientState(s: Session): void {
    if (s !== this.session) return
    const st = s.client.state
    let banner: Banner | undefined = this.snap.banner
    if (st === 'not_recognized') banner = { kind: 'not_recognized', text: "The phone system doesn't recognize this phone. Try again, or pair it again." }
    else if (st === 'replaced') banner = { kind: 'replaced', text: 'PhotonVox is open on another device with this line. Use it here?' }
    else if (st === 'ready' || st === 'connecting') banner = banner?.kind === 'not_recognized' || banner?.kind === 'replaced' ? undefined : banner
    this.publish({ banner })
    if (st === 'ready') void this.reports.flush()
    else void this.refreshDevice() // what the screens say about 911 depends on it
  }

  /** Takes the line back after `replaced`, or tries again after `not_recognized`. */
  reconnect(): void {
    this.session?.client.start()
    this.publish({ banner: undefined })
  }

  // ---- calls: what the engine says ----

  /** `c` as the person knows it: a call picked up from a slot carries the parked party, not the slot. */
  private labelled(c: CallView): CallView {
    const p = this.pickingUp
    if (p !== undefined && !this.labels.has(c.id) && c.direction === 'out' && !c.emergency && c.remote.number === p.slot) this.labels.set(c.id, p.party)
    const l = this.labels.get(c.id)
    return l === undefined ? c : { ...c, remote: { number: l.number, ...(l.name === undefined ? {} : { name: l.name }) } }
  }

  private onCalls(s: Session, rawCalls: readonly CallView[]): void {
    if (s !== this.session) return
    const calls = rawCalls.map((c) => this.labelled(c))
    const now = this.d.clock.now()
    for (const c of calls) {
      const t = this.times.get(c.id) ?? { startedAt: now }
      if (t.answeredAt === undefined && ANSWERED.has(c.state)) t.answeredAt = now
      this.times.set(c.id, t)
    }
    const history = s.engine.history().map((c) => this.labelled(c))
    for (const h of history) {
      const t = this.times.get(h.id)
      if (t !== undefined) t.endedAt ??= now
    }
    this.syncTelecom(s, calls, history)
    this.applyEarly(s, calls)
    const kept = new Set([...calls, ...history].map((c) => c.id))
    for (const m of [this.times, this.notices, this.labels] as Array<Map<string, unknown>>) for (const id of [...m.keys()]) if (!kept.has(id)) m.delete(id)
    for (const id of [...this.extensionCalls]) if (!kept.has(id)) this.extensionCalls.delete(id)
    for (const h of history) if (h.emergency && !this.emergencyOvers.has(h.id)) this.emergencyOver(h)
    for (const ids of [this.dialerFailedCalls, this.emergencyOvers]) for (const id of [...ids]) if (!kept.has(id)) ids.delete(id)
    const live = new Set(calls.filter((c) => c.state !== 'ending').map((c) => c.id))
    for (const [consult, original] of [...this.consults]) if (!live.has(consult) || !live.has(original)) this.consults.delete(consult)
    this.publish()
    this.keepRecents()
    void this.refreshAudio()
  }

  /** Tells Telecom what the engine did, in order (every call to the native side goes through one queue). */
  private syncTelecom(s: Session, calls: readonly CallView[], history: readonly CallView[]): void {
    const tel = this.native.telecom
    for (const c of calls) {
      if (!this.told.has(c.id)) {
        // An emergency call is registered under a label, never the dialable '911': Telecom treats a tel: address that is an emergency number
        // as a call for the phone's own emergency path (TelecomManager.placeCall), not for this self-managed account.
        // A call to an extension whose digits the OS also calls an emergency number is registered under EXTENSION_LABEL for the same reason.
        const asExtension = c.direction === 'out' && !c.emergency && (this.extensionCalls.has(c.id) || this.extensionDials.has(c.remote.number))
        const call = c.emergency
          ? { callId: c.id, number: EMERGENCY_LABEL, name: EMERGENCY_NAME }
          : { callId: c.id, number: asExtension ? EXTENSION_LABEL : c.remote.number, name: asExtension ? extensionName(c.remote) : c.remote.name ?? '' }
        if (c.direction === 'in') {
          this.told.set(c.id, 'ringing')
          const before = this.earlyOf(c.id)
          // Telecom already ended this call (a cancel push, the user declined) before the engine heard of it: it must not ring again.
          if (before !== 'gone' && before !== 'reject') {
            // Telecom refused to ring (another call has the line, a cellular call is up): the caller hears busy.
            this.later(() => tel.reportIncomingCall(call), () => void s.engine.decline(c.id, 'busy'))
          }
        } else {
          this.told.set(c.id, 'dialing')
          // Telecom refused the outgoing call: an ordinary one is dropped; an emergency call goes on in the app without it.
          this.later(() => tel.startOutgoingCall(call), () => (c.emergency ? undefined : void s.engine.hangup(c.id)))
        }
      }
      const was = this.told.get(c.id)
      if (c.state === 'held' && was !== 'held') {
        this.told.set(c.id, 'held')
        this.later(() => tel.setHeld(c.id), (e) => this.telecomLost(s, c.id, e))
      } else if (ANSWERED.has(c.state) && c.state !== 'held' && was !== 'active') {
        this.told.set(c.id, 'active')
        this.later(() => tel.setActive(c.id), (e) => this.telecomLost(s, c.id, e))
      }
    }
    const live = new Set(calls.map((c) => c.id))
    for (const id of [...this.told.keys()]) {
      if (live.has(id)) continue
      const h = history.find((x) => x.id === id)
      this.told.delete(id)
      this.later(() => tel.endCall(id, telecomReason(h?.reason, h?.direction ?? 'out')))
    }
  }

  private later(f: () => Promise<unknown>, onError?: (e: unknown) => void): void {
    this.queue = this.queue.then(f).then(
      () => undefined,
      (e: unknown) => onError?.(e),
    )
  }

  /**
   * setActive or setHeld said 'no_call': Telecom (or the user, in the system UI) already ended the call. The app's own call state follows:
   * the call is ended here (declined while it still rings, else hung up), so nothing is left holding a call the system no longer has.
   */
  private telecomLost(s: Session, id: string, e: unknown): void {
    if (errorCode(e) !== 'no_call' || s !== this.session) return
    const state = this.callState(id)
    if (state === undefined) return
    if (state === 'ringing_in') s.engine.decline(id)
    else s.engine.hangup(id)
    this.publish()
  }

  /** The local ringback tone, once per change, in order with the other calls to Telecom. */
  private setRingback(on: boolean): void {
    if (on === this.ringbackOn) return
    this.ringbackOn = on
    this.later(() => this.native.telecom.setRingback(on))
  }

  private callState(id: string): string | undefined {
    return this.session?.engine.list().find((c) => c.id === id)?.state
  }

  /** The system ended a call (the lock screen's hang-up, an emergency or cellular call took over). */
  private systemDisconnect(id: string): void {
    const e = this.session?.engine
    if (e === undefined || this.callState(id) === undefined) return this.remember(id, 'gone')
    if (this.callState(id) === 'ringing_in') e.decline(id)
    else e.hangup(id)
  }

  /** The user answered in the system UI. A pushed call can be answered before the engine has heard of it: it is answered when its ring arrives. */
  private systemAnswer(id: string): void {
    if (this.callState(id) === undefined) return this.remember(id, 'answer')
    this.answer(id)
  }

  private systemReject(id: string): void {
    if (this.callState(id) === undefined) return this.remember(id, 'reject')
    this.decline(id)
  }

  private remember(id: string, what: Early): void {
    const now = this.d.clock.now()
    for (const [k, v] of [...this.early]) if (now - v.at > EARLY_MS) this.early.delete(k)
    // an answer is never turned into a decline by a later event of the same call, and a gone call stays gone
    const was = this.early.get(id)?.what
    if (was === 'gone' || (was === 'answer' && what !== 'gone')) return
    this.early.set(id, { what, at: now })
    while (this.early.size > 16) this.early.delete(this.early.keys().next().value as string)
  }

  private earlyOf(id: string): Early | undefined {
    const e = this.early.get(id)
    if (e === undefined) return undefined
    if (this.d.clock.now() - e.at > EARLY_MS) {
      this.early.delete(id)
      return undefined
    }
    return e.what
  }

  /** A ring the engine just got for a call Telecom already answered, declined or ended: do what was done, once the engine's own work is done. */
  private applyEarly(s: Session, calls: readonly CallView[]): void {
    for (const c of calls) {
      if (c.direction !== 'in' || c.state !== 'ringing_in') continue
      const what = this.earlyOf(c.id)
      if (what === undefined) continue
      this.early.delete(c.id)
      void Promise.resolve().then(() => {
        if (s !== this.session) return
        if (what === 'answer') this.answer(c.id)
        else if (what === 'reject') this.decline(c.id)
        else s.engine.remoteCancel(c.id)
        this.publish()
      })
    }
  }

  // ---- push (FCM): the gateway's wake-up, its cancel, and this device's token ----

  /** What a push message from the gateway means (the shapes of the native PushPayload): a call wakes the session, a cancel ends the call. */
  private pushMessage(data: Record<string, string>): void {
    const id = firstOf(data, ID_KEYS)
    const type = firstOf(data, TYPE_KEYS)
    if (id === undefined || !PUSH_ID.test(id)) return void this.session?.client.start()
    if (type === 'cancel') return this.pushCancel(id, data['r'] === 'answered')
    if (type === undefined || type === 'call' || type === 'incoming_call') void this.claimPushed(id, { number: firstOf(data, ['n', 'number']) ?? '', name: data['name'] ?? '' })
  }

  /**
   * The caller hung up or another device answered: a call still ringing here ends as a remote cancel (Telecom was told by the native side,
   * and the engine may not be connected to hear the gateway's own cancel). If the engine has not heard of the call yet, its ring, when it
   * comes, is dropped instead of ringing again.
   */
  private pushCancel(id: string, elsewhere: boolean): void {
    const s = this.session
    if (s !== undefined && this.callState(id) !== undefined) {
      s.engine.remoteCancel(id, elsewhere ? 'answered_elsewhere' : 'caller_gone')
      this.publish()
    } else this.remember(id, 'gone')
    if (!elsewhere) return
    this.answeredElsewhere.add(id)
    while (this.answeredElsewhere.size > 32) this.answeredElsewhere.delete(this.answeredElsewhere.values().next().value as string)
    this.kept = this.kept.map((r) => (r.id === id && r.outcome === 'missed' ? { ...r, outcome: 'elsewhere' } : r)) // it said "missed" before this came
    this.publish()
    this.keepRecents()
  }

  /**
   * A call the gateway pushed: Telecom may already be ringing for it (the native side reported it) and JS must connect and take it. Makes
   * sure the session is up and resolves 'claimed' when the engine has the call (the gateway sends its `ring` straight after `ready`; an
   * answer the user already gave is then applied), or 'gone' when no ring came within CLAIM_GRACE_MS of `ready`, the line is not paired,
   * or CLAIM_MAX_MS passed: Telecom is told the call is over (missed) and a ring that still comes is dropped.
   */
  claimPushed(callId: string, from: { number: string; name: string } = { number: '', name: '' }): Promise<ClaimResult> {
    const known = this.claims.get(callId)
    if (known !== undefined) return known
    // The native side holds a push until JS subscribes, which happens while the hub starts: the session is looked at only once it has.
    const p = this.booted.then(() => new Promise<ClaimResult>((resolve) => {
      const s = this.session
      const clock = this.d.clock
      const timers: unknown[] = []
      const offs: Array<() => void> = []
      const finish = (r: ClaimResult): void => {
        for (const t of timers) clock.clearTimeout(t)
        for (const o of offs) o()
        if (r === 'gone') {
          this.remember(callId, 'gone')
          this.later(() => this.native.telecom.endCall(callId, this.answeredElsewhere.has(callId) ? 'answered_elsewhere' : 'missed'))
          this.keepPushed(callId, from)
        }
        resolve(r)
      }
      if (s === undefined) return finish('gone')
      const has = (): boolean => s.engine.list().some((c) => c.id === callId)
      if (has()) return finish('claimed')
      if (this.earlyOf(callId) === 'gone') return finish('gone')
      offs.push(s.engine.on({ calls: (cs) => cs.some((c) => c.id === callId) && finish('claimed') }))
      const arm = (): void => {
        if (timers.length > 1) return
        timers.push(clock.setTimeout(() => finish(has() ? 'claimed' : 'gone'), CLAIM_GRACE_MS))
      }
      offs.push(s.client.on({ state: () => s.client.state === 'ready' && arm() }))
      timers.push(clock.setTimeout(() => finish(has() ? 'claimed' : 'gone'), CLAIM_MAX_MS))
      if (s.client.state === 'ready') arm()
      else s.client.start()
    }))
    this.claims.set(callId, p)
    void p.then(() => clearClaim(this.claims, callId, p))
    return p
  }

  /** Sends the FCM token to vox-api when it is not the one it already has (the pairing sent one; FCM rotates it now and then). */
  private syncPushToken(): Promise<void> {
    return this.within(this.native.push.getToken(), PUSH_TOKEN_MS).then((t) => (t === undefined || t === null ? undefined : this.sendPushToken(t)), () => undefined)
  }

  /** `POST /devices/v1/self/push`, signed with the device key (pushProof); one at a time, each proof newer than the last. Never logs the token. */
  private sendPushToken(token: string): Promise<void> {
    const run = async (): Promise<void> => {
      const s = this.session
      if (s === undefined || !pushable(token) || s.paired.apiOrigin === '') return
      const sha = tokenSha256(token)
      if ((await this.native.secureStore.get(APP_KEYS.pushSent).catch(() => null)) === sha) return
      const t = Math.max(Math.floor(this.d.clock.now() / 1000), this.lastPushT + 1)
      this.lastPushT = t
      const signer = await this.keyMaker.signer(s.alias)
      const body = await pushProof(signer, s.paired.deviceId, { kind: 'fcm', token }, t)
      const res = await this.within(
        this.d.fetch(`${s.paired.apiOrigin}/devices/v1/self/push`, {
          method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' }, body: JSON.stringify(body),
        }),
        PUSH_POST_MS,
      )
      if (res !== undefined && res.status === 200 && s === this.session) {
        await this.native.secureStore.set(APP_KEYS.pushSent, sha)
        if (this.snap.ringProblems.includes('push')) void this.checkRing()
      }
    }
    this.pushChain = this.pushChain.then(run).then(() => undefined, () => undefined)
    return this.pushChain as Promise<void>
  }

  /** A promise, or undefined when it does not settle in `ms` or fails. */
  private within<T>(p: Promise<T>, ms: number): Promise<T | undefined> {
    return new Promise((resolve) => {
      const t = this.d.clock.setTimeout(() => resolve(undefined), ms)
      p.then(
        (v) => {
          this.d.clock.clearTimeout(t)
          resolve(v)
        },
        () => {
          this.d.clock.clearTimeout(t)
          resolve(undefined)
        },
      )
    })
  }

  /**
   * Leaving the call screen over the lock screen (to add a call) needs the phone unlocked: the keyguard shows only the call screen. True when
   * it is not locked or the person unlocks it; false when they cancel, or the native side cannot say.
   */
  requestUnlock(): Promise<boolean> {
    return this.native.device.requestUnlock().then((ok) => ok === true, () => false)
  }

  // ---- what the person does ----

  private ok(r: { ok: boolean }): boolean {
    this.publish()
    return r.ok
  }

  answer(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.answer(id))
  }

  decline(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.decline(id))
  }

  hangup(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.hangup(id))
  }

  setMuted(id: string, muted: boolean): boolean {
    const e = this.session?.engine
    if (e === undefined) return false
    const r = e.mute(id, muted)
    if (r.ok) this.later(() => this.native.telecom.setMuted(muted))
    return this.ok(r)
  }

  hold(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.hold(id))
  }

  resume(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.resume(id))
  }

  dtmf(id: string, digits: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.dtmf(id, digits))
  }

  /**
   * A blind transfer. The target goes through route() like every dial: an emergency number (911, 933, the OS's own list, the test number) is
   * never sent to the gateway as a transfer target; the answer is false and nothing is sent.
   */
  async transfer(id: string, to: string): Promise<boolean> {
    const target = to.trim()
    const device = await this.readDevice(target)
    const r = route(target, device, this.routeConfig())
    if (r.action !== 'voip') return false
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.transfer(id, target))
  }

  /** Completes an attended transfer: `id` goes to the far end of `consult`. */
  attend(id: string, consult: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.attend(id, consult))
  }

  park(id: string): boolean {
    const e = this.session?.engine
    return e === undefined ? false : this.ok(e.park(id))
  }

  /** The call `id` just ended as parked (in `slot`): the person is told where it went, and the slot remembers who is in it. */
  private rememberPark(s: Session, id: string, slot: string | null): void {
    const h = s.engine.history().find((c) => c.id === id) ?? s.engine.list().find((c) => c.id === id)
    if (h === undefined) return
    const c = this.labelled(h)
    const party: ParkedParty = { number: c.remote.number, ...(c.remote.name === undefined || c.remote.name === '' ? {} : { name: c.remote.name }) }
    const at = this.d.clock.now()
    if (slot !== null) this.parkedHere.set(slot, { party, at })
    this.lastPark = { ...party, slot, at }
    this.d.clock.clearTimeout(this.parkTimer)
    this.parkTimer = this.d.clock.setTimeout(() => {
      if (this.lastPark?.at === at) this.dismissPark()
    }, PARK_LINE_MS)
  }

  /**
   * Keeps `extensions` (see there) as the presence list last said. A live or stale list replaces it (a live list that is empty empties it);
   * while the watch is off or the phone system cannot say, what is known stays. It is only ever read to treat an OS-emergency number as a
   * colleague's extension, so a lost or empty list leaves the OS's own rule in force.
   */
  private rememberExtensions(v: PresenceView): void {
    const listed = Object.values(v.states).map((p) => p.extension)
    if (v.status === 'off' || (listed.length === 0 && v.status !== 'live' && v.status !== 'stale')) return
    this.extensions.clear()
    for (const e of listed) this.extensions.add(e)
  }

  /**
   * A slot the phone system no longer lists is empty (picked up, or hung up): what was remembered of it goes. Only a live list says so,
   * and not for the first PARK_GRACE_MS: the gateway's list lags the park by a poll, so an update in between does not mean the slot is empty.
   */
  private prunePark(v: PresenceView): void {
    if (v.status !== 'live') return
    const listed = new Set(v.parked.map((p) => p.slot))
    const now = this.d.clock.now()
    for (const [slot, e] of [...this.parkedHere]) if (!listed.has(slot) && now - e.at > PARK_GRACE_MS) this.parkedHere.delete(slot)
  }

  /** The "parked" line is done with (it shows for a while, or until the person dismisses it). */
  dismissPark(): void {
    this.lastPark = undefined
    this.publish()
  }

  /** Picks up the call parked in `slot`. The call carries the party this phone knows to be in it. */
  pickup(slot: string): DialOutcome {
    const e = this.session?.engine
    if (e === undefined) return { kind: 'refused', reason: 'not_paired' }
    // who is parked there: what the gateway says (a colleague's park too), else what this phone remembers of its own
    const from = this.session?.presence.view().parked.find((p) => p.slot === slot)?.from
    const party = from === undefined ? this.parkedHere.get(slot)?.party : { number: from.number, ...(from.name === undefined ? {} : { name: from.name }) }
    this.pickingUp = party === undefined ? undefined : { slot, party }
    let r: ReturnType<typeof e.pickup>
    try {
      r = e.pickup(slot)
    } finally {
      this.pickingUp = undefined
    }
    if (r.ok && 'call' in r && party !== undefined) {
      this.labels.set(r.call, party)
      this.parkedHere.delete(slot)
    }
    this.publish()
    return r.ok && 'call' in r ? { kind: 'call', id: r.call } : { kind: 'refused', reason: r.ok ? 'invalid' : refusal(r.reason) }
  }

  /** Starts an attended transfer: dials `to` while `original` waits on hold; the consult call is remembered for `attend`. */
  consult(original: string, to: string): Promise<DialOutcome> {
    return this.dial(to).then((o) => {
      if (o.kind === 'call') {
        this.consults.set(o.id, original)
        this.publish()
      }
      return o
    })
  }

  /** Calls the number of a recent call back. Never an emergency call. */
  callBack(recentId: string): Promise<DialOutcome> {
    const r = this.recents().find((x) => x.id === recentId)
    if (r === undefined) return Promise.resolve({ kind: 'refused', reason: 'invalid' })
    if (r.emergency) return Promise.resolve({ kind: 'refused', reason: 'emergency' })
    return this.dial(r.number, { handoff: false })
  }

  /**
   * Dials what was typed, as route() decides with the phone's own cellular state read now:
   *   handoff  -> PVDevice.openDialer(number) and nothing else: not the engine, not Telecom, not the gateway;
   *   voip911  -> the engine places it at once (no permission asked first, nothing waited for);
   *   voip     -> the engine, after the microphone is allowed.
   */
  async dial(typed: string, options: { handoff?: boolean } = {}): Promise<DialOutcome> {
    const device = await this.readDevice(typed)
    const r = route(typed, device, this.routeConfig())
    if (r.action === 'refuse') return { kind: 'refused', reason: 'invalid' }
    // A call back never calls an emergency number: not in the phone's dialer, and not over PhotonVox on a phone without service. 112 in Recents was a
    // colleague's extension, and before the phone system's list has come (right after a start) the OS's word for it would make it a 911 call.
    if (options.handoff === false && r.kind !== 'ordinary') return { kind: 'refused', reason: 'emergency' }
    if (r.action === 'handoff') return this.handOff(r, typed, device)
    const s = this.session
    if (s === undefined) {
      // PhotonVox can't carry an emergency call from a phone that is not paired. One with a radio still gets its own dialer, whatever service it
      // reported a moment ago: the network may be back, and nothing else is left to try.
      if (r.action === 'voip911' && device.hasPhoneRadio) return this.handOff(r, typed, device)
      return { kind: 'refused', reason: 'not_paired' }
    }
    if (r.action === 'voip911') {
      const now = this.d.clock.now()
      const first = s.engine.list().find((c) =>
        c.emergency && c.remote.number === r.number && c.state === 'dialing' && now - (this.times.get(c.id)?.startedAt ?? 0) < SAME_TAP_MS)
      if (first !== undefined) return { kind: 'call', id: first.id }
      this.emergencyFailed = undefined
      // The engine takes the line back from every pause but these two: resting while the app is in the back, and waiting between two tries, which can take
      // 30 seconds after the network came back. That wait is only cut short with no other call here: stopping the client would end one being set up.
      if (s.client.state === 'waiting' && s.engine.list().length === 0) s.client.stop()
      if (s.client.state === 'stopped') s.client.start()
    }
    if (r.action === 'voip' && (await this.microphoneDenied())) return { kind: 'refused', reason: 'microphone' }
    delete this.device.osSaysEmergency
    Object.assign(this.device, device)
    // An OS-emergency number that is a colleague's extension (§11.6): the engine places it as the ordinary call route() said, and Telecom is
    // told EXTENSION_LABEL for it, never the digits.
    const asExtension = r.reason === 'extension'
    if (asExtension) this.extensionDials.add(r.number)
    let res: ReturnType<typeof s.engine.dial>
    try {
      res = s.engine.dial(typed)
    } finally {
      this.extensionDials.delete(r.number)
    }
    if (asExtension && res.ok && 'call' in res) this.extensionCalls.add(res.call)
    this.publish()
    if (r.action === 'voip911') this.reportDial(r, 'voip911', res.ok ? 'call_placed' : 'refused')
    // PhotonVox can't even try (this phone was just signed out): its own dialer is all that is left.
    if (!res.ok && r.action === 'voip911' && device.hasPhoneRadio) return this.handOff(r, typed, device)
    if (!res.ok) return { kind: 'refused', reason: refusal(res.reason) }
    if ('handoff' in res) return this.handOff({ ...r, number: res.handoff }, typed, device)
    return { kind: 'call', id: res.call }
  }

  /**
   * Opens the phone's own dialer for an emergency number. When the system can't (a tablet that reports a radio but has no phone app, or a refusal),
   * PhotonVox places the call itself, at once: nobody is left with a sentence instead of a call.
   */
  private async handOff(r: Route, typed: string, device: DeviceState): Promise<DialOutcome> {
    const number = r.number
    this.emergencyFailed = undefined
    try {
      await this.native.device.openDialer(number)
    } catch {
      this.dialerBroken = true
      const id = this.placeWithoutDialer(typed, device)
      this.reportDial(r, 'handoff', 'dialer_failed', id !== undefined)
      this.publish()
      return id === undefined ? { kind: 'refused', reason: 'dialer_failed' } : { kind: 'call', id }
    }
    this.handedOff(r, number)
    return { kind: 'phone', number }
  }

  /** The emergency number as a call over PhotonVox (route()'s voip911: a device without a phone in it). Undefined when this phone has no session or it refuses. */
  private placeWithoutDialer(typed: string, device: DeviceState): string | undefined {
    const engine = this.session?.engine
    if (engine === undefined) return undefined
    // The engine reads this object at the moment of the dial, and nowhere else.
    delete this.device.osSaysEmergency
    Object.assign(this.device, device, { hasPhoneRadio: false, cellular: 'out_of_service', airplaneMode: false } satisfies Partial<DeviceState>)
    const res = engine.dial(typed)
    Object.assign(this.device, device)
    if (!res.ok || !('call' in res)) return undefined
    this.dialerFailedCalls.add(res.call)
    return res.call
  }

  /**
   * An emergency call PhotonVox carried is over. When it ended before anyone answered and the person did not hang up (the phone system or its engine is
   * down, the carrier refused it), nobody is left looking at an empty keypad: it is said in words, and a device with a phone in it opens that phone's own
   * dialer, unless that is what failed first.
   */
  private emergencyOver(h: CallView): void {
    this.emergencyOvers.add(h.id)
    if (h.reason === 'hung_up' || h.reason === 'signed_out' || this.times.get(h.id)?.answeredAt !== undefined) return
    this.emergencyFailed = { number: h.remote.number, at: this.d.clock.now() }
    if (this.lastCell.hasTelephony && !this.dialerFailedCalls.has(h.id)) void this.openPhone(h.remote.number)
  }

  dismissEmergencyFailed(): void {
    this.emergencyFailed = undefined
    this.publish()
  }

  /**
   * The phone's own dialer with an emergency number, whatever service the phone shows: the person's tap while PhotonVox can't get the call through, or
   * after it failed. A call over PhotonVox that still tries goes on.
   */
  async openPhone(number: string): Promise<DialOutcome> {
    const device = routeDeviceState(this.lastCell)
    const r = route(number, device, this.routeConfig())
    if (r.kind === 'ordinary') return { kind: 'refused', reason: 'invalid' }
    try {
      await this.native.device.openDialer(number)
    } catch {
      this.dialerBroken = true
      this.reportDial(r, 'handoff', 'dialer_failed')
      this.publish()
      return { kind: 'refused', reason: 'dialer_failed' }
    }
    this.handedOff(r, number)
    return { kind: 'phone', number }
  }

  private handedOff(r: Route, number: string): void {
    const now = this.d.clock.now()
    this.dialerBroken = false
    this.reportDial(r, 'handoff', 'dialer_opened')
    this.handoffs.unshift({ id: `phone-${now}-${this.handoffs.length}`, direction: 'out', number, startedAt: now, outcome: 'phone_dialer', emergency: true })
    this.publish()
    this.keepRecents()
  }

  /** Tells vox-api that 911 (or 933, or the test number) was dialed here and what the app did: never the digits, and nothing waits for it. */
  private reportDial(r: Route, way: 'handoff' | 'voip911', outcome: 'dialer_opened' | 'dialer_failed' | 'call_placed' | 'refused', fallback = false): void {
    if (this.session === undefined || r.kind === 'ordinary') return
    this.reports.add({ type: 'emergency_dial', number: r.kind, route: way, reason: r.reason, outcome, ...(fallback ? { fallback } : {}) })
  }

  /** What 911 does right now, by route() over the cellular state last read (refreshDevice). */
  private emergencyPath(): EmergencyPath {
    const device = routeDeviceState(this.lastCell)
    const s = this.session
    const dialer = route(EMERGENCY_911, device, this.routeConfig()).action === 'handoff' || (s === undefined && device.hasPhoneRadio)
    if (dialer && !this.dialerBroken) return 'dialer'
    return s?.client.state === 'ready' ? 'photonvox' : 'none'
  }

  /** Reads the cellular state again, so that what the screens say about 911 is true now. */
  async refreshDevice(): Promise<void> {
    const cell = await this.within(this.native.device.getCellularState(), this.d.deviceTimeoutMs ?? 1000)
    if (cell !== undefined) this.lastCell = cell
    if (this.emergencyPath() !== this.snap.emergencyPath || this.lastCell.hasTelephony !== this.snap.hasPhone) this.publish()
  }

  private async readEmergency(): Promise<Pick<HubSnapshot, 'emergencyConfirmed' | 'emergencyAddress'>> {
    const store = this.native.secureStore
    const [confirmed, address] = await Promise.all([store.get(APP_KEYS.emergencyNotice).catch(() => null), store.get(APP_KEYS.emergencyAddress).catch(() => null)])
    let version: unknown
    try {
      version = (JSON.parse(confirmed ?? 'null') as { version?: unknown } | null)?.version
    } catch {
      // unreadable: ask again
    }
    return { emergencyConfirmed: version === EMERGENCY_NOTICE_VERSION, emergencyAddress: address ?? undefined }
  }

  /** The person read the 911 notice and confirmed it: kept here, and told to vox-api with the version and the time. */
  async confirmEmergency(): Promise<void> {
    this.publish({ emergencyConfirmed: true })
    this.reports.add({ type: 'emergency_notice', version: EMERGENCY_NOTICE_VERSION })
    await this.native.secureStore
      .set(APP_KEYS.emergencyNotice, JSON.stringify({ version: EMERGENCY_NOTICE_VERSION, at: new Date(this.d.clock.now()).toISOString() }))
      .catch(() => undefined) // it is asked again at the next start
  }

  /** `POST /devices/v1/self/report`; the answer may carry the address a 911 call from this line sends. */
  private async sendReport(report: string): Promise<number | undefined> {
    const s = this.session
    if (s === undefined) return undefined
    const res = await this.postSelf(s, 'report', (signer, t) => reportProof(signer, s.paired.deviceId, report, t), REPORT_POST_MS)
    const answer = res?.json as { emergency_address?: unknown; wake?: unknown } | null | undefined
    const address = answer?.emergency_address
    // Firebase dropped the address, or vox-api never got it: make a new one, so that calls can wake this phone again.
    if (res?.status === 200 && s === this.session && answer?.wake === 'none' && this.snap.config?.firebaseConfigured === true && !this.pushRenewed && this.leaving === undefined) {
      this.pushRenewed = true // once per start: a server that keeps saying so is not argued with
      void this.renewPush().then(() => this.checkRing())
    }
    if (res?.status === 200 && s === this.session && (address === null || typeof address === 'string')) {
      const known = address === null || address.trim() === '' ? undefined : address.trim().slice(0, 200)
      if (known !== this.snap.emergencyAddress) {
        this.publish({ emergencyAddress: known })
        await (known === undefined ? this.native.secureStore.remove(APP_KEYS.emergencyAddress) : this.native.secureStore.set(APP_KEYS.emergencyAddress, known)).catch(() => undefined)
      }
    }
    return res?.status
  }

  /** What this phone says about itself, signed with its key (no person's token). The answer, or undefined when there was none in `ms`. Never rejects. */
  private postSelf(s: Session, path: string, body: (signer: Signer, t: number) => Promise<unknown>, ms: number): Promise<{ status: number; json: unknown } | undefined> {
    if (s.paired.apiOrigin === '') return Promise.resolve(undefined)
    const run = async (): Promise<{ status: number; json: unknown }> => {
      const signed = await body(await this.keyMaker.signer(s.alias), Math.floor(this.d.clock.now() / 1000))
      const res = await this.d.fetch(`${s.paired.apiOrigin}/devices/v1/self/${path}`, {
        method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' }, body: JSON.stringify(signed),
      })
      return { status: res.status, json: await res.json().catch(() => null) }
    }
    return this.within(run(), ms)
  }

  /** The device state route() reads, with each OS read bounded: on a read that fails or is slow, what was last known (a phone with service). */
  private async readDevice(typed: string): Promise<DeviceState> {
    const limit = this.d.deviceTimeoutMs ?? 1000
    const bounded = <T>(p: Promise<T>): Promise<T | undefined> => this.within(p, limit)
    const [cell, os] = await Promise.all([
      bounded(this.native.device.getCellularState()),
      bounded(this.native.device.isEmergencyNumber(normalize(typed).text)),
    ])
    if (cell !== undefined) this.lastCell = cell
    return routeDeviceState(this.lastCell, os)
  }

  // ---- permissions, audio, presence ----

  /** Asks (once) for the microphone, notifications and the rest; the result is kept. */
  ensurePermissions(): Promise<TelecomPermissions> {
    this.permissionsAsked ??= this.native.telecom.requestPermissions().then((p) => {
      this.micGranted = p.microphone === 'granted'
      this.publish({ micDenied: !this.micGranted })
      return p
    })
    return this.permissionsAsked.catch((e: unknown) => {
      this.permissionsAsked = undefined
      throw e
    })
  }

  /** Whether the microphone is already allowed, asked without a prompt (react-native-webrtc's permission query). */
  private async micAllowed(): Promise<boolean> {
    try {
      return (await this.d.media.microphone()) === 'granted'
    } catch {
      return false
    }
  }

  /**
   * The microphone is refused: an ordinary call cannot be placed (it would be heard as silence). Nothing is asked while it is allowed (the
   * full-screen-intent page Telecom's permissions can open must not open on every call); when it is not, it asks again.
   */
  private async microphoneDenied(): Promise<boolean> {
    if (await this.micAllowed()) return this.setMic(true)
    this.permissionsAsked = undefined
    try {
      await this.ensurePermissions()
    } catch {
      return false // the native side cannot say: placing the call asks again, and the engine reports a microphone it cannot get
    }
    return this.micGranted === false
  }

  private setMic(granted: boolean): boolean {
    if (this.micGranted !== granted || this.snap.micDenied === granted) {
      this.micGranted = granted
      this.publish({ micDenied: !granted })
    }
    return !granted
  }

  /**
   * What the media adapter calls to ask for the microphone: no prompt when it is allowed already. While an emergency call is up (voip911) it
   * never prompts and never waits: the permission flow can sit on a system dialog or open the full-screen-intent settings page, and the 911
   * offer must go out at once. A microphone not allowed then answers false, and the engine places the call receive-only and says so.
   */
  requestMicrophone = async (): Promise<boolean> => {
    if (await this.micAllowed()) return !this.setMic(true)
    if (this.emergencyUp()) return false
    this.permissionsAsked = undefined
    return (await this.ensurePermissions()).microphone === 'granted'
  }

  async setAudioRoute(route: AudioRoute): Promise<boolean> {
    try {
      await this.native.telecom.setAudioRoute(route)
      await this.refreshAudio()
      return true
    } catch {
      await this.refreshAudio()
      return false
    }
  }

  private async refreshAudio(): Promise<void> {
    try {
      const audio = await this.native.telecom.getAudioRoutes()
      if (audio.current !== this.snap.audio.current || audio.available.join() !== this.snap.audio.available.join()) this.publish({ audio })
    } catch {
      // the routes stay as last known
    }
  }

  /** The People list asks for presence while it shows. */
  watchPresence(): () => void {
    this.watching++
    if (this.watching === 1) this.session?.presence.watch()
    let released = false
    return () => {
      if (released) return
      released = true
      this.watching--
      if (this.watching === 0) this.session?.presence.unwatch()
    }
  }

  // ---- stay connected, background, network ----

  private notification(): { title: string; text: string } {
    return { title: 'PhotonVox is connected', text: 'Calls to your line ring on this phone.' }
  }

  async setStayConnected(on: boolean): Promise<void> {
    if (on) {
      await this.ensurePermissions().catch(() => undefined)
      await this.native.foreground.start(this.notification())
      await this.native.secureStore.set(APP_KEYS.stayConnected, '1')
      this.session?.client.start()
    } else {
      await this.native.foreground.stop()
      await this.native.secureStore.remove(APP_KEYS.stayConnected)
    }
    this.publish({ stayConnected: on })
    if (!on && !this.visible) this.rest()
    await this.checkRing()
  }

  // ---- can this phone ring? (src/calling/ring.ts) ----

  /**
   * Reads what stands in the way of a call being heard here: when the app starts, comes to the front, and after anything that may have changed it.
   * "Stay connected" that Android stopped (a restart, a killed process) is started again first, which it allows once the app is in front.
   */
  async checkRing(): Promise<void> {
    const s = this.session
    if (s === undefined) return
    const read = () => this.within(this.native.telecom.getRingState(), RING_STATE_MS)
    let state = await read()
    if (state === undefined) return
    if (this.snap.stayConnected && !state.stayConnected && this.visible) {
      await this.native.foreground.start(this.notification()).catch(() => undefined)
      state = (await read()) ?? state
    }
    const pushRegistered = (await this.native.secureStore.get(APP_KEYS.pushSent).catch(() => null)) !== null
    if (s !== this.session) return
    const problems = ringProblems({ state, stayWanted: this.snap.stayConnected, pushRegistered })
    if (problems.join() !== this.snap.ringProblems.join()) this.publish({ ringProblems: problems })
    await this.reportRing(problems.filter((p) => !isLater(p)))
  }

  /** "Not now" to the pause of unused apps: it is not shown above the keypad again. */
  async unusedNotNow(): Promise<void> {
    this.publish({ unusedLater: true })
    await this.native.secureStore.set(APP_KEYS.unusedLater, '1').catch(() => undefined) // it is asked again at the next start
  }

  private async reportRing(problems: RingProblem[]): Promise<void> {
    const store = this.native.secureStore
    const now = this.d.clock.now()
    const told = await store.get(APP_KEYS.ringReported).then((t) => JSON.parse(t ?? '{}') as { problems?: unknown; at?: unknown }).catch(() => ({ problems: undefined, at: undefined }))
    if (told.problems === problems.join() && typeof told.at === 'number' && now >= told.at && now - told.at < RING_REPORT_MS) return
    this.reports.add({ type: 'ring_check', problems })
    await store.set(APP_KEYS.ringReported, JSON.stringify({ problems: problems.join(), at: now })).catch(() => undefined)
  }

  /** The button next to a problem: the phone's settings page for it, or what the app can do itself. False when nothing could be opened. */
  async fixRing(p: RingProblem): Promise<boolean> {
    try {
      if (p === 'push' && this.snap.config?.firebaseConfigured === true) await this.renewPush()
      else if (p === 'push' || p === 'stay_connected') await this.setStayConnected(true)
      else await this.native.telecom.openRingSettings(p)
      await this.checkRing()
      return true
    } catch {
      return false
    }
  }

  /** A new push address, registered from scratch: vox-api has none that works for this phone. */
  private async renewPush(): Promise<void> {
    await this.native.secureStore.remove(APP_KEYS.pushSent).catch(() => undefined)
    await this.within(this.native.push.deleteToken(), LEAVE_PUSH_MS)
    await this.syncPushToken()
  }

  /** Resolves true when the line is up, false when this phone has no session or it is not up within `ms`. */
  whenReady(ms: number): Promise<boolean> {
    const client = this.session?.client
    if (client === undefined) return Promise.resolve(false)
    if (client.state === 'ready') return Promise.resolve(true)
    return new Promise((resolve) => {
      const done = (up: boolean): void => {
        this.d.clock.clearTimeout(timer)
        off()
        resolve(up)
      }
      const timer = this.d.clock.setTimeout(() => done(false), ms)
      const off = client.on({ state: () => client.state === 'ready' && done(true) })
    })
  }

  /** The app came to the front (true) or went to the back. Not staying connected, the socket rests in the background unless a call is up. */
  setVisible(visible: boolean): void {
    this.visible = visible
    if (visible) void this.refreshDevice()
    const s = this.session
    if (s === undefined) return
    if (visible) {
      void this.reports.flush()
      void this.checkRing()
      const st = s.client.state
      if (st === 'idle' || st === 'stopped') s.client.start()
    } else if (!this.snap.stayConnected) this.rest()
  }

  private rest(): void {
    const s = this.session
    if (s !== undefined && s.engine.list().length === 0) s.client.stop()
  }

  /** A new network: drop the old socket so the client reconnects on this one. */
  networkChanged(n: NetworkState): void {
    const before = this.lastNetwork
    this.lastNetwork = n
    void this.refreshDevice()
    const s = this.session
    if (s === undefined || !n.connected || before === undefined) return
    if (before.connected && before.type === n.type) return
    if (s.client.state === 'ready' || s.client.state === 'connecting') this.link?.close(1000, 'network_changed')
    else if (s.client.state === 'idle' || s.client.state === 'stopped') {
      if (this.visible || this.snap.stayConnected) s.client.start()
    }
  }

  // ---- derived ----

  /** A pushed call this phone never took over: the engine never had it, so Recents would not know of it. */
  private keepPushed(id: string, from: { number: string; name: string }): void {
    if (this.session === undefined || from.number === '' || this.recents().some((r) => r.id === id)) return
    this.kept.unshift({
      id, direction: 'in', number: from.number, ...(from.name === '' ? {} : { name: from.name }), startedAt: this.d.clock.now(),
      outcome: this.answeredElsewhere.has(id) ? 'elsewhere' : 'missed', emergency: false,
    })
    this.publish()
    this.keepRecents()
  }

  /** Writes Recents to the phone when they changed (encrypted like everything in PVSecureStore, and gone with the sign-out). */
  private keepRecents(): void {
    if (this.session === undefined) return
    this.kept = this.recents().filter((r) => !this.isLive(r.id))
    const text = JSON.stringify(this.kept)
    if (text === this.keptText) return
    this.keptText = text
    this.later(() => (this.keptText === text ? this.native.secureStore.set(APP_KEYS.recents, text) : Promise.resolve()))
  }

  private isLive(id: string): boolean {
    return (this.session?.engine.list() ?? []).some((c) => c.id === id)
  }

  private async readRecents(): Promise<RecentEntry[]> {
    try {
      const kept = JSON.parse((await this.native.secureStore.get(APP_KEYS.recents)) ?? '[]') as RecentEntry[]
      return Array.isArray(kept) ? kept.filter((r) => typeof r?.id === 'string' && typeof r.number === 'string' && typeof r.startedAt === 'number') : []
    } catch {
      return []
    }
  }

  /** The person is looking at Recents: the missed-call notifications have done their work. */
  seenRecents(): void {
    void this.native.telecom.clearMissedCalls().catch(() => undefined)
  }

  private recents(): RecentEntry[] {
    const s = this.session
    const done = (s?.engine.history() ?? []).map((raw): RecentEntry => {
      const h = this.labelled(raw)
      const t = this.times.get(h.id)
      const answered = t?.answeredAt !== undefined
      const outcome: RecentEntry['outcome'] = answered
        ? 'answered'
        : h.reason === 'declined' ? 'declined'
          : h.direction === 'in' ? (h.reason === 'answered_elsewhere' ? 'elsewhere' : 'missed')
            : h.reason === 'failed' ? 'failed' : 'unanswered'
      return {
        id: h.id, direction: h.direction, number: h.remote.number, ...(h.remote.name === undefined ? {} : { name: h.remote.name }),
        startedAt: t?.startedAt ?? 0, ...(t?.answeredAt === undefined ? {} : { answeredAt: t.answeredAt }),
        ...(t?.endedAt === undefined ? {} : { endedAt: t.endedAt }), outcome, emergency: h.emergency,
      }
    })
    const now = [...done, ...this.handoffs]
    const known = new Set(now.map((r) => r.id))
    return [...now, ...this.kept.filter((r) => !known.has(r.id))].sort((a, b) => b.startedAt - a.startedAt).slice(0, RECENTS_KEPT)
  }

  /** Every notice line the screen shows for a call, urgent first (the UI formats; this is for tests and the call screen). */
  noticeFor(id: string): string | undefined {
    const n = this.notices.get(id)
    return n === undefined ? undefined : noticeLine(n).text
  }

  private async drained(ms: number): Promise<void> {
    const s = this.session
    if (s === undefined) return
    await new Promise<void>((resolve) => {
      let off: (() => void) | undefined
      const timer = this.d.clock.setTimeout(() => finish(), ms)
      const finish = (): void => {
        this.d.clock.clearTimeout(timer)
        off?.()
        resolve()
      }
      if (s.engine.list().length === 0) return finish()
      off = s.engine.on({ calls: (c) => c.length === 0 && finish() })
    })
  }

  /** Connection state the way the screens say it. */
  static linkText(link: string): string {
    switch (link) {
      case 'ready':
        return 'Connected'
      case 'connecting':
      case 'waiting':
        return 'Connecting...'
      case 'not_recognized':
        return 'Not recognized'
      case 'replaced':
        return 'In use on another device'
      case 'signed_out':
        return 'Signed out'
      case 'stopped':
      case 'idle':
        return 'Not connected'
      default:
        return 'Not connected'
    }
  }
}

/** Forgets a settled claim (a later push for the same id then starts a new one). */
function clearClaim(map: Map<string, Promise<ClaimResult>>, id: string, p: Promise<ClaimResult>): void {
  if (map.get(id) === p) map.delete(id)
}
