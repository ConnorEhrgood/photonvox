// The browser softphone's state (docs/A1-PLAN.md §13): one per signed-in page, kept outside React (CallingProvider holds it), so calls
// survive navigation, organization switches and StrictMode's second mount. React reads it through snapshots (useSyncExternalStore).
//
// For each organization where the person uses their own phone (vox.self.manage, as a direct member: partner staff hold no lines, D7):
//   GET /tenants/{tid}/me/lines; for each line `ready` with a device_url, a Session:
//     the build's CSP allows the gateway's origin → this browser can call → the key store holds this line's device (else: set it up), stored
//     for the gateway the line names now (else: the gateway moved, set it up again) → a SignalingClient and its CallingEngine (always made,
//     so a 911 call can start them) → the microphone is not blocked → this tab owns the device (Web Lock) → client.start().
// The gateway signs a device out with 4410: the engine says `wipe` once no emergency call is left, and the key is deleted. 4401 is never a
// wipe (it proves nothing): after 60 s the device is "not recognized" and can be set up again.
//
// A call is never left without its controls: a session is shut only once its ordinary calls have been ended cleanly (the gateway told, the
// peer closed), and never while it holds an emergency call (D15). A session whose line or organization goes away, or whose page lets the hub
// go, while a call is up stays until that call ends ("retiring").
//
// Presence (P11): each session's PresenceWatcher watches its phone system's colleagues while a page asks for them (watchPresence, the Calls
// page's People list), so the gateway polls the engine only while someone looks.

import {
  BROWSER_DEVICE, COMMON_EMERGENCY, CallingEngine, PresenceWatcher, SignalingClient, VERSION, base64url, enrollProof, route, slotOf,
} from '@photonvox/calling'
import type {
  ActionResult, CallView, DeviceRecord, LineState as GatewayLine, Notice, Permission, PresenceView, RouteConfig, Tone,
} from '@photonvox/calling'
import { ApiError, ignoreNotFound, type Api } from '../api/client'
import type { EnrollBody, Enrolled, EnrollRefusal, Line, TenantAccess } from '../api/types'
import { wsOrigin } from '../config'
import { ENROLL_LINE_FULL, ENROLL_TOO_MANY, ENROLL_UNREADABLE, SETTING_UP_ELSEWHERE } from './copy'
import type { BrowserInfo, CallingDeps } from './deps'
import { enrollLockName, lockName, type Held } from './lock'
import { forgetSignedOut, rememberSignedOut, wasSignedOut } from './signedOut'

/** Where a line stands in this browser. */
export type Phase =
  | 'not_in_build' // the gateway's origin is not in this build's VITE_GATEWAY_ORIGINS (its CSP would refuse the connection)
  | 'insecure' | 'unsupported' // not https, or a browser without WebRTC, IndexedDB or WebCrypto
  | 'loading' // reading the key store
  | 'store_stale' // another tab (a newer build) upgraded the key store: this page must reload
  | 'store_failed' // the key store cannot be used (private browsing, blocked storage)
  | 'not_enrolled' | 'enrolling'
  | 'mic_denied' // the microphone is blocked: calls stay off
  | 'other_tab' // another tab runs this device's session
  | 'connecting' | 'reconnecting' | 'available' | 'offline'
  | 'line_unavailable' // connected, but the gateway cannot use the line now (gatewayLine.reason)
  | 'signed_out' // the gateway signed this browser out (4410): its key is deleted
  | 'not_recognized' // 4401 for 60 s, or a stored key that cannot sign
  | 'moved' // the line's gateway is at another address than the one this browser's device stored at enrollment (P3's set-gateway): set it up again

/** A call as the pages show it: the engine's view, which line it is on, its last notice, and when it started, was answered and ended. */
export interface LiveCall extends CallView {
  slot: string
  /** Declined busy on this device at once because the microphone is blocked here (it never rang). */
  micBlocked?: true
  /** The call's last notice and when it came: the pages show most for a few seconds (NOTICE_MS). */
  notice?: Notice
  noticeAt?: number
  /** A consultation call made to talk first before an attended transfer: the held call it would hand over. */
  consultFor?: string
  startedAt: number
  answeredAt?: number
  endedAt?: number
}

export interface SessionView {
  slot: string
  tenantId: string
  line: Line
  phase: Phase
  deviceId?: string
  /** The line as the gateway last said it, while connected. */
  gatewayLine?: GatewayLine
  features: { hold: boolean; transfer: boolean; park: boolean; presence: boolean }
  /** Colleagues' states and the parked calls on this line's phone system, while a page watches them (watchPresence). */
  presence?: PresenceView
  calls: LiveCall[]
  /** This session's ended calls, newest first (D20: no server history in A1). */
  history: LiveCall[]
  /** Why setting up failed, in a sentence. */
  error?: string
}

/** `none`: no lines are read in this organization (partner staff and other grants that are not direct hold none, D7). `gateway`: the
 *  organization's phone system offers the app and the browser softphone at all (an older API says nothing: then it does not). */
export type LinesLoad = { status: 'loading' } | { status: 'error'; error: string } | { status: 'ok'; lines: Line[]; gateway: boolean } | { status: 'none' }

export interface Snapshot {
  /** Your lines, by organization id. */
  lines: Readonly<Record<string, LinesLoad>>
  sessions: readonly SessionView[]
  microphone: Permission
  /** A call could not ring out loud until the person clicks (the browser's audio rule). */
  soundLocked: boolean
}

export type DialOutcome =
  | { ok: true; call: string; emergency: boolean }
  /** invalid: not a number. not_available: no session to call on. emergency_unavailable: 911 cannot be placed here: say to use another phone. */
  | { ok: false; why: 'invalid' | 'not_available' | 'emergency_unavailable' | 'too_many' | 'not_supported' | 'unknown_call' | 'not_allowed' | 'offline' }

/**
 * What route() is told. 911 only (COMMON_EMERGENCY; 112 is an ordinary extension here: a browser has no OS list of emergency numbers, A1-PLAN §11.6). The browser does not know its
 * site's outside-line prefix, so both are stripped before an emergency number: 8911 and 9911 are reserved and never extensions, so this can
 * only turn them into 911, never a colleague into an emergency call (packages/calling test/route.test.ts reads vox-api's rules).
 */
export const ROUTE: RouteConfig = { emergency: COMMON_EMERGENCY, outsidePrefixes: ['8', '9'] }

const ANSWERED = new Set(['active', 'holding', 'held', 'resuming', 'transferring', 'parking'])
export const isAnswered = (c: CallView): boolean => ANSWERED.has(c.state)

/** What route() makes of a typed number: an emergency (911, 933) call, which every state that has a session places at once. */
export function isEmergencyNumber(typed: string): boolean {
  const a = route(typed, BROWSER_DEVICE, ROUTE).action
  return a === 'voip911' || a === 'handoff'
}

const ownsLines = (t: TenantAccess): boolean => t.source === 'direct' && t.capabilities.includes('vox.self.manage')
/** The organizations whose lines this page loads: where the person may use their own phone as a direct member. */
export const lineTenants = (tenants: readonly TenantAccess[]): TenantAccess[] => tenants.filter(ownsLines)

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))
/** Refusals of POST /me/devices that say this page's list of lines is out of date (the link moved, the line's state or site changed). */
const STALE_LINE: ReadonlySet<EnrollRefusal> = new Set(['not_linked', 'site_not_reached', 'not_published', 'adopted', 'no_credential', 'no_gateway'])
const refusal = (e: unknown): string | undefined => (e instanceof ApiError && typeof e.data?.code === 'string' ? e.data.code : undefined)
/** Why setting up failed, in a sentence: vox-api's own for each refusal it names; ours for its throttle and for a body it could not read. */
function enrollError(e: unknown): string {
  if (e instanceof ApiError && refusal(e) === undefined) {
    if (e.status === 429) return ENROLL_TOO_MANY
    if (e.status === 422) return ENROLL_UNREADABLE
  }
  // vox-api's "Sign one out first" counts phones an admin paired, which the person's own device list never shows.
  if (refusal(e) === 'too_many_devices') return ENROLL_LINE_FULL
  return message(e)
}
/** Two WebSocket URLs that dial the same place (`wss://GW.example:443/v1/device` is `wss://gw.example/v1/device`). */
function sameUrl(a: string | null | undefined, b: string | null | undefined): boolean {
  try {
    return new URL(a as string).href === new URL(b as string).href
  } catch {
    return a === b
  }
}
/** For a request whose failure changes nothing (a best-effort sign-out, a key store that is already gone). */
const ignore = (): void => undefined
/** A key store that fails with VersionError was upgraded by another tab: only a reload helps (IdbKeyStore). */
const storeFailure = (e: unknown): Phase => ((e as { name?: unknown } | null)?.name === 'VersionError' ? 'store_stale' : 'store_failed')

interface Times { startedAt: number; answeredAt?: number; endedAt?: number }

class Session {
  readonly slot: string
  readonly tenantId: string
  line: Line
  fixed: Phase | undefined = 'loading'
  record: DeviceRecord<unknown> | undefined
  client: SignalingClient | undefined
  engine: CallingEngine | undefined
  presence: PresenceWatcher | undefined
  held: Held | undefined
  acquiring: Promise<void> | undefined
  everReady = false
  /** What an idle client waits for. */
  waitingFor: 'connecting' | 'mic_denied' | 'other_tab' = 'connecting'
  calls: readonly CallView[] = []
  history: readonly CallView[] = []
  tone: Tone = 'off'
  readonly notices = new Map<string, { notice: Notice; at: number }>()
  readonly times = new Map<string, Times>()
  /** consultation call → the held call an attended transfer would hand over */
  readonly consults = new Map<string, string>()
  /** Incoming calls declined busy at once, never shown as ringing: the microphone is blocked, or the session is closing. */
  readonly refused = new Map<string, 'microphone' | 'closing'>()
  /** Devices this session let go (signed out here or by the gateway): a stored record of one of them is never taken up again. */
  readonly dropped = new Set<string>()
  error: string | undefined
  offs: (() => void)[] = []
  /** Its line or organization went away, or the page let the hub go, while a call was up: it closes once no call is left. */
  retiring = false
  closed = false

  constructor(tenantId: string, line: Line) {
    this.tenantId = tenantId
    this.slot = slotOf(tenantId, line.user)
    this.line = line
  }
}

export class Hub {
  private readonly deps: CallingDeps
  private api: Api | undefined
  private tenants: readonly TenantAccess[] = []
  private readonly lines = new Map<string, LinesLoad>()
  private readonly loads = new Map<string, number>()
  /** Organizations whose lines are being read now. */
  private readonly reading = new Set<string>()
  private readonly sessions = new Map<string, Session>()
  /** How many pages watch each organization's presence now (watchPresence). */
  private readonly watching = new Map<string, number>()
  private mic: Permission = 'prompt'
  private readonly listeners = new Set<() => void>()
  private snap: Snapshot
  private attached = false
  private holds = 0
  private releaseTimer: ReturnType<typeof setTimeout> | undefined
  private offs: (() => void)[] = []

  constructor(deps: CallingDeps) {
    this.deps = deps
    this.snap = this.build()
  }

  // ---- React's side ----

  subscribe = (l: () => void): (() => void) => {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }

  getSnapshot = (): Snapshot => this.snap

  /** The provider holds the hub while mounted. The last release lets go a tick later, so StrictMode's unmount and mount connects once. */
  retain(): () => void {
    this.holds++
    clearTimeout(this.releaseTimer)
    if (!this.attached) this.attach()
    return () => {
      this.holds--
      if (this.holds === 0) this.releaseTimer = setTimeout(() => { if (this.holds === 0) this.detach() }, 0)
    }
  }

  /** The signed-in person's organizations and the API to read their lines with. */
  setTenants(api: Api, tenants: readonly TenantAccess[]): void {
    this.api = api
    this.tenants = tenants
    if (this.attached) this.sync()
  }

  /** Reads an organization's lines again (a page opened, a setup finished elsewhere). */
  refresh(tenantId: string): void {
    if (!this.attached || this.reading.has(tenantId)) return
    if (lineTenants(this.tenants).some((t) => t.id === tenantId)) void this.load(tenantId)
  }

  /** The browser, for the words about it (the microphone's settings). */
  get browser(): BrowserInfo['browser'] {
    return this.deps.browser.browser
  }

  // ---- the person's actions ----

  /**
   * "Turn on calls in this browser": the microphone, a new key, the enrollment (POST /tenants/{tid}/me/devices), then the session. Never
   * while a call is still up on the line here (an emergency call outlives a sign-out, D15): setting up again would drop its session.
   * One setup per line in this browser at a time (Web Lock `photonvox-enroll:<slot>`): a tab whose line another tab is setting up now is
   * told so, and a device another tab has set up meanwhile is taken up here instead of enrolling a second one.
   * `notice`: the version of the 911 notice the person just confirmed (notice911.ts), kept by vox-api with the new device.
   */
  async enroll(slot: string, notice?: string): Promise<void> {
    const s = this.sessions.get(slot)
    const api = this.api
    if (s === undefined || api === undefined || s.fixed === 'enrolling' || s.calls.length > 0) return
    this.deps.ringer.unlock() // inside the click: the browser lets audio start only there
    const old = s.record?.device_id // a device that is not recognized any more: signed out once the new one is enrolled
    this.shut(s)
    s.fixed = 'enrolling'
    s.error = undefined
    this.changed()
    const setup = await this.deps.locks.acquire(enrollLockName(s.slot))
    if (setup === null || s.closed) {
      setup?.release()
      s.fixed = 'not_enrolled'
      s.error = setup === null ? SETTING_UP_ELSEWHERE : undefined
      return this.changed()
    }
    try {
      await this.setUp(s, api, old, notice)
    } finally {
      setup.release()
    }
  }

  private async setUp(s: Session, api: Api, old: string | undefined, notice: string | undefined): Promise<void> {
    let stored: DeviceRecord<unknown> | undefined
    try {
      stored = await this.deps.store.get(s.slot)
    } catch (e) {
      return this.fix(s, storeFailure(e))
    }
    if (stored !== undefined && stored.device_id !== old && !s.dropped.has(stored.device_id)) {
      if (!s.closed) await this.open(s, stored) // another tab of this browser set the line up meanwhile: one device, run by one tab
      return
    }
    let enrolled: Enrolled | undefined
    try {
      const asked = await this.deps.microphone.ask()
      if (asked !== 'granted') {
        if (asked === 'denied') this.micChanged('denied')
        s.error = asked === 'missing' ? 'No microphone could be used. Check that one is connected and not in use by another app, then try again.' : undefined
        s.fixed = 'not_enrolled'
        return this.changed()
      }
      this.micChanged('granted')
      const keys = await this.deps.keys.generate()
      const signer = await this.deps.keys.signer(keys)
      const proof = await enrollProof(signer, s.tenantId, s.line.user, Math.floor(this.deps.clock.now() / 1000))
      const label = this.deps.browser.label
      const body: EnrollBody = {
        user_key: s.line.user, public_key: base64url(signer.publicKeySpki()), key_alg: 'ES256', platform: 'browser', model: label,
        app_version: VERSION, label, proof, ...(notice === undefined ? {} : { emergency_notice: notice }),
      }
      enrolled = await api.post<Enrolled>(`/tenants/${s.tenantId}/me/devices`, body)
      const record: DeviceRecord<unknown> = { device_id: enrolled.device_id, gateway_url: enrolled.gateway_url, keys, created_at: new Date(this.deps.clock.now()).toISOString() }
      await this.deps.store.put(s.slot, record)
      forgetSignedOut(s.slot)
      if (old !== undefined) {
        s.dropped.add(old)
        void api.del(`/me/devices/${old}`).catch(ignore)
      }
      // The gateway moved since the lines were read: read them again, so the line says where it is now.
      if (!sameUrl(record.gateway_url, s.line.device_url)) this.refresh(s.tenantId)
      if (!s.closed) await this.open(s, record)
    } catch (e) {
      // Enrolled but not kept (the key store failed): sign the new device out again, so it does not count against the line's ten.
      if (enrolled !== undefined) void api.del(`/me/devices/${enrolled.device_id}`).catch(ignore)
      const notKept = enrolled !== undefined && !(e instanceof ApiError)
      s.fixed = notKept ? storeFailure(e) : 'not_enrolled'
      s.error = notKept ? undefined : enrollError(e)
      this.changed()
      // The line changed since it was read (its link, its state, its site): read the lines again, so the page shows what is true now.
      if (STALE_LINE.has(refusal(e) as EnrollRefusal)) this.refresh(s.tenantId)
    }
  }

  /** "Use here": this tab takes the device from the tab that has it. */
  async useHere(slot: string): Promise<void> {
    const s = this.sessions.get(slot)
    if (s?.client === undefined) return
    if (s.held === undefined) await this.takeLock(s)
    if (s.closed || s.held === undefined) return
    if (this.mic === 'denied') s.waitingFor = 'mic_denied'
    else s.client.start()
    this.changed()
  }

  /** Signs this browser's device out (DELETE /me/devices/{id}; a 404 means vox-api holds no such device of this person's, so there is
   *  nothing left to sign out) and deletes its key here. Not while a call is up on it (the page says so). */
  async signOutHere(slot: string): Promise<void> {
    const s = this.sessions.get(slot)
    const id = s?.record?.device_id
    if (s === undefined || id === undefined || this.api === undefined || s.calls.length > 0) return
    await this.api.del(`/me/devices/${id}`).catch(ignoreNotFound)
    s.dropped.add(id)
    // A 911 call placed meanwhile keeps the session: the gateway's sign-out (4410) deletes the key once the call ends (D15).
    if (s.calls.some((c) => c.emergency)) return
    this.shut(s)
    await this.deps.store.remove(s.slot).catch(ignore)
    s.record = undefined
    s.fixed = 'not_enrolled'
    this.changed()
  }

  /** The person has read that this browser was signed out, and does not want calls here (again) now. */
  dismissSignedOut(slot: string): void {
    const s = this.sessions.get(slot)
    forgetSignedOut(slot)
    if (s?.fixed !== 'signed_out' || s.record !== undefined) return
    s.fixed = 'not_enrolled'
    this.changed()
  }

  /**
   * Dials what was typed, as route() decides. An emergency number is placed at once in every state that has a session, never delayed or
   * confirmed: it takes the line back from another tab and starts a client that waits (microphone blocked). Ordinary calls need `available`.
   */
  dial(slot: string, typed: string): DialOutcome {
    const r = route(typed, BROWSER_DEVICE, ROUTE)
    if (r.action === 'refuse') return { ok: false, why: 'invalid' }
    const emergency = r.action !== 'voip'
    const s = this.sessions.get(slot)
    const engine = s?.engine
    if (s === undefined || engine === undefined) return { ok: false, why: emergency ? 'emergency_unavailable' : 'not_available' }
    if (emergency) {
      if (s.held === undefined) void this.takeLock(s)
      const d = engine.dial(typed)
      return d.ok && 'call' in d ? { ok: true, call: d.call, emergency } : { ok: false, why: 'emergency_unavailable' }
    }
    if (this.phase(s) !== 'available') return { ok: false, why: 'not_available' }
    this.deps.ringer.unlock()
    const d = engine.dial(typed)
    return d.ok ? { ok: true, call: (d as { call: string }).call, emergency } : { ok: false, why: d.reason }
  }

  answer = (slot: string, id: string): ActionResult => { this.deps.ringer.unlock(); return this.on(slot, (e) => e.answer(id)) }
  decline = (slot: string, id: string): ActionResult => this.on(slot, (e) => e.decline(id))
  hangup = (slot: string, id: string): ActionResult => this.on(slot, (e) => e.hangup(id))
  mute = (slot: string, id: string, muted: boolean): ActionResult => this.on(slot, (e) => e.mute(id, muted))
  hold = (slot: string, id: string): ActionResult => this.on(slot, (e) => e.hold(id))
  resume = (slot: string, id: string): ActionResult => this.on(slot, (e) => e.resume(id))
  dtmf = (slot: string, id: string, digits: string): ActionResult => this.on(slot, (e) => e.dtmf(id, digits))
  transfer = (slot: string, id: string, to: string): ActionResult => this.on(slot, (e) => e.transfer(id, to))
  /** Completes an attended transfer: the held call `id` goes to the far end of `consult`. */
  attend = (slot: string, id: string, consult: string): ActionResult => this.on(slot, (e) => e.attend(id, consult))
  park = (slot: string, id: string): ActionResult => this.on(slot, (e) => e.park(id))

  /** Picks up a parked call (the People list's parked calls), from a line that is available. */
  pickup(slot: string, parked: string): DialOutcome {
    const s = this.sessions.get(slot)
    if (s?.engine === undefined || this.phase(s) !== 'available') return { ok: false, why: 'not_available' }
    this.deps.ringer.unlock()
    const d = s.engine.pickup(parked)
    return d.ok ? { ok: true, call: (d as { call: string }).call, emergency: false } : { ok: false, why: d.reason }
  }

  /**
   * Watches the colleagues of an organization's lines while the returned function is not called (a page that shows them: the Calls page's
   * People list). Pages count: the last to let go stops the watch, and the gateway stops polling the engine for it.
   */
  watchPresence(tenantId: string): () => void {
    this.watching.set(tenantId, (this.watching.get(tenantId) ?? 0) + 1)
    for (const s of this.sessions.values()) if (s.tenantId === tenantId) s.presence?.watch()
    this.changed()
    let done = false
    return () => {
      if (done) return
      done = true
      const n = (this.watching.get(tenantId) as number) - 1
      if (n > 0) this.watching.set(tenantId, n)
      else {
        this.watching.delete(tenantId)
        for (const s of this.sessions.values()) if (s.tenantId === tenantId) s.presence?.unwatch()
      }
      this.changed()
    }
  }

  /** "Talk first": a call to the transfer target (holding `original`), to hand `original` over to once they agree. */
  consult(slot: string, original: string, typed: string): DialOutcome {
    const d = this.dial(slot, typed)
    const s = this.sessions.get(slot)
    if (d.ok && !d.emergency && s !== undefined) {
      s.consults.set(d.call, original)
      this.changed()
    }
    return d
  }

  /** "Complete transfer": the held call goes to the far end of the consultation call. */
  completeConsult(slot: string, consult: string): ActionResult {
    const original = this.sessions.get(slot)?.consults.get(consult)
    return original === undefined ? { ok: false, reason: 'unknown_call' } : this.attend(slot, original, consult)
  }

  /** "Cancel transfer": the consultation call ends and the held call comes back. */
  cancelConsult(slot: string, consult: string): ActionResult {
    const s = this.sessions.get(slot)
    const original = s?.consults.get(consult)
    if (s === undefined || original === undefined) return { ok: false, reason: 'unknown_call' }
    s.consults.delete(consult)
    this.hangup(slot, consult)
    return this.resume(slot, original)
  }

  /** Asks for the microphone again ("Try again" under the instructions). */
  async askMicrophone(): Promise<void> {
    const a = await this.deps.microphone.ask()
    if (a !== 'missing') this.micChanged(a)
  }

  /** "Click to turn on sound for incoming calls". */
  unlockSound(): void {
    this.deps.ringer.unlock()
  }

  /** Ends every ordinary call cleanly, as the page is about to leave (a sign-out). An emergency call is never ended here. */
  endCalls(): void {
    for (const s of this.sessions.values()) this.endOrdinary(s)
  }

  /** The device ids this browser holds, to mark "This browser" in a device list. */
  localDevices(): Set<string> {
    return new Set([...this.sessions.values()].flatMap((s) => (s.record ? [s.record.device_id] : [])))
  }

  // ---- attaching ----

  private attach(): void {
    this.attached = true
    this.offs.push(this.deps.ringer.onChange(() => this.changed()))
    this.offs.push(this.deps.microphone.watch((p) => this.micChanged(p)))
    void this.deps.microphone.state().then((p) => this.micChanged(p))
    this.sync()
  }

  /** The page let the hub go: ordinary calls end cleanly and the sessions close; one that holds an emergency call stays until it ends (D15). */
  private detach(): void {
    this.attached = false
    for (const off of this.offs.splice(0)) off()
    for (const s of [...this.sessions.values()]) {
      if (s.calls.some((c) => c.emergency)) {
        this.endOrdinary(s)
        s.retiring = true
      } else this.close(s)
    }
    this.lines.clear()
    if (this.sessions.size === 0) this.deps.ringer.close()
    this.changed()
  }

  /** Loads the lines of organizations new to the list; forgets those gone from it (a session there that holds a call stays until it ends). */
  private sync(): void {
    const ids = new Set(lineTenants(this.tenants).map((t) => t.id))
    for (const id of [...this.lines.keys()]) {
      if (ids.has(id)) continue
      this.lines.delete(id)
      for (const s of [...this.sessions.values()]) if (s.tenantId === id) this.retire(s)
    }
    for (const id of ids) if (!this.lines.has(id)) void this.load(id)
    this.changed()
  }

  private async load(tenantId: string): Promise<void> {
    const api = this.api as Api
    const n = (this.loads.get(tenantId) ?? 0) + 1
    this.loads.set(tenantId, n)
    if (this.lines.get(tenantId)?.status !== 'ok') this.lines.set(tenantId, { status: 'loading' })
    this.reading.add(tenantId)
    this.changed()
    let got: LinesLoad
    try {
      const r = await api.get<{ lines: Line[]; gateway?: boolean }>(`/tenants/${tenantId}/me/lines`)
      // An API that does not say (older than the field) is taken at what its lines show: a ready line means the app is offered.
      got = { status: 'ok', lines: r.lines, gateway: r.gateway ?? r.lines.some((l) => l.state === 'ready') }
    } catch (e) {
      // A failed refresh keeps what was last read (the Calls tab and the lines do not vanish with one network blip or a restarting API), but
      // not when the API refused: that says the person's access changed, and the old answer would only hide it.
      const before = this.lines.get(tenantId)
      const refused = e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429
      got = before?.status === 'ok' && !refused ? before : { status: 'error', error: message(e) }
    }
    if (this.loads.get(tenantId) === n) this.reading.delete(tenantId)
    if (this.loads.get(tenantId) !== n || !this.attached || !this.lines.has(tenantId)) return // a newer load, or gone meanwhile
    this.lines.set(tenantId, got)
    if (got.status === 'ok') this.place(tenantId, got.lines)
    this.changed()
  }

  /** A session for each line a device can use now; a session whose line is gone ends, once no call is up on it. */
  private place(tenantId: string, lines: readonly Line[]): void {
    const usable = new Map(lines.filter((l) => l.state === 'ready' && l.device_url).map((l) => [slotOf(tenantId, l.user), l]))
    for (const s of [...this.sessions.values()]) if (s.tenantId === tenantId && !usable.has(s.slot)) this.retire(s)
    for (const [slot, line] of usable) {
      const s = this.sessions.get(slot)
      if (s !== undefined) {
        const was = s.line.device_url
        s.line = line
        s.retiring = false
        if (this.moved(s, was)) {
          this.shut(s)
          s.fixed = 'loading'
          void this.begin(s)
        }
        continue
      }
      const fresh = new Session(tenantId, line)
      this.sessions.set(slot, fresh)
      void this.begin(fresh)
    }
  }

  /**
   * The line's gateway moved since this session began (P3's `set-gateway` writes a new device_url and keeps the devices, or `off` and on
   * again signs them out first): the session begins again, and so says what is true now (set up again, or not in this build). A device
   * running here is let go only once it dials elsewhere than the line now says, and never while a call is up or a setup is under way.
   */
  private moved(s: Session, was: string | null | undefined): boolean {
    if (s.calls.length > 0 || s.fixed === 'enrolling' || s.fixed === 'loading') return false
    const now = s.line.device_url
    return s.client !== undefined && s.record !== undefined ? !sameUrl(s.record.gateway_url, now) : !sameUrl(was, now)
  }

  // ---- one device ----

  private allowed(url: string): boolean {
    const o = wsOrigin(url)
    return o !== null && this.deps.origins.includes(o)
  }

  private fix(s: Session, p: Phase): void {
    s.fixed = p
    this.changed()
  }

  private async begin(s: Session): Promise<void> {
    if (!this.allowed(s.line.device_url as string)) return this.fix(s, 'not_in_build')
    const support = this.deps.support()
    if (support !== 'ok') return this.fix(s, support)
    let record: DeviceRecord<unknown> | undefined
    try {
      record = await this.deps.store.get(s.slot)
    } catch (e) {
      return this.fix(s, storeFailure(e))
    }
    if (s.closed) return
    s.record = record
    if (record === undefined) return this.fix(s, wasSignedOut(s.slot) ? 'signed_out' : 'not_enrolled')
    // The device dials and signs the URL it stored at enrollment (D9), so one stored before the gateway moved is set up again ("Set up
    // again" signs it out once the new one is enrolled); it is never pointed at the new address.
    if (!sameUrl(record.gateway_url, s.line.device_url)) return this.fix(s, 'moved')
    await this.open(s, record)
  }

  /** The device's client and engine, from its stored record: the connect signs the host of the URL stored at enrollment (D9). */
  private async open(s: Session, record: DeviceRecord<unknown>): Promise<void> {
    s.record = record
    if (!this.allowed(record.gateway_url)) return this.fix(s, 'not_in_build')
    let signer
    try {
      signer = await this.deps.keys.signer(record.keys)
    } catch {
      return this.fix(s, 'not_recognized') // a stored key that cannot sign: set it up again
    }
    if (s.closed) return
    const d = this.deps
    const client = new SignalingClient({ transport: d.transport, url: record.gateway_url, deviceId: record.device_id, signer, platform: 'browser', appVersion: VERSION, clock: d.clock })
    const engine = new CallingEngine({ client, media: d.media, clock: d.clock, uuid: d.uuid, device: BROWSER_DEVICE, route: ROUTE })
    const presence = new PresenceWatcher({ client, clock: d.clock })
    s.client = client
    s.engine = engine
    s.presence = presence
    s.fixed = undefined
    s.everReady = false
    s.offs.push(client.on({
      state: (st) => {
        if (st === 'ready') s.everReady = true
        this.changed()
      },
      line: () => this.changed(),
    }))
    s.offs.push(engine.on({
      calls: (calls) => this.callsChanged(s, calls),
      tone: (t) => {
        s.tone = t
        this.tones()
      },
      notice: (id, n) => {
        s.notices.set(id, { notice: n, at: this.deps.clock.now() })
        this.changed()
      },
      wipe: () => void this.wiped(s),
    }))
    s.offs.push(presence.on({ presence: () => this.changed() }))
    if (this.watching.has(s.tenantId)) presence.watch()
    await this.activate(s)
  }

  /** Starts the client unless the microphone is blocked or another tab owns the device. */
  private async activate(s: Session): Promise<void> {
    const c = s.client
    if (c === undefined || s.closed || (c.state !== 'idle' && c.state !== 'stopped')) return
    if (this.mic === 'denied') {
      s.waitingFor = 'mic_denied'
      return this.changed()
    }
    if (s.held === undefined) {
      s.acquiring ??= this.deps.locks.acquire(lockName((s.record as DeviceRecord<unknown>).device_id)).then((held) => {
        s.acquiring = undefined
        if (held !== null && !s.closed) this.own(s, held)
        else held?.release()
      })
      await s.acquiring
      if (s.held === undefined) {
        if (!s.closed) s.waitingFor = 'other_tab'
        return this.changed()
      }
    }
    if (c !== s.client) return // set up again meanwhile
    if ((this.mic as Permission) === 'denied') s.waitingFor = 'mic_denied' // blocked while the lock was being taken
    else c.start()
    this.changed()
  }

  private async takeLock(s: Session): Promise<void> {
    const held = await this.deps.locks.acquire(lockName((s.record as DeviceRecord<unknown>).device_id), true)
    if (held === null || s.closed) return held?.release()
    this.own(s, held)
  }

  private own(s: Session, held: Held): void {
    s.held?.release()
    s.held = held
    void held.lost.then(() => {
      if (s.held !== held) return
      s.held = undefined
      this.changed()
    })
  }

  private callsChanged(s: Session, calls: readonly CallView[]): void {
    const now = this.deps.clock.now()
    for (const c of calls) {
      const t = s.times.get(c.id) ?? { startedAt: now }
      if (t.answeredAt === undefined && isAnswered(c)) t.answeredAt = now
      s.times.set(c.id, t)
    }
    s.calls = calls
    s.history = [...(s.engine as CallingEngine).history()]
    for (const h of s.history) {
      const t = s.times.get(h.id) as Times
      t.endedAt ??= now
    }
    // Only what the page can still show is kept: the live calls and the engine's last 50.
    const kept = new Set([...calls, ...s.history].map((c) => c.id))
    for (const m of [s.times, s.notices]) for (const id of [...m.keys()]) if (!kept.has(id)) m.delete(id)
    for (const id of [...s.refused.keys()]) if (!kept.has(id)) s.refused.delete(id)
    const live = new Set(calls.filter((c) => c.state !== 'ending').map((c) => c.id))
    for (const [consult, original] of [...s.consults]) if (!live.has(consult) || !live.has(original)) s.consults.delete(consult)
    if (this.mic === 'denied' || s.retiring) this.refuseRinging(s)
    // (after the engine has finished this change: its listeners run in the middle of one)
    if (s.retiring && calls.length === 0) {
      queueMicrotask(() => {
        if (!s.retiring || s.calls.length > 0 || s.closed) return
        this.close(s)
        this.changed()
      })
    }
    this.tones()
  }

  /**
   * With the microphone blocked a call cannot be answered here (§13.3: calls stay off), and a closing session only finishes the calls it
   * has. Each call that rings is declined busy on this device at once, so the desk phone rings on, nothing rings out loud here and no
   * Answer is offered. (After the engine's change, as above.)
   */
  private refuseRinging(s: Session): void {
    const ringing = s.calls.filter((c) => c.state === 'ringing_in' && !s.refused.has(c.id)).map((c) => c.id)
    for (const id of ringing) s.refused.set(id, this.mic === 'denied' ? 'microphone' : 'closing')
    if (ringing.length > 0) queueMicrotask(() => { for (const id of ringing) s.engine?.decline(id, 'busy') })
  }

  /** The gateway signed this device out and no emergency call is left: its key goes. */
  private async wiped(s: Session): Promise<void> {
    if (s.record !== undefined) s.dropped.add(s.record.device_id)
    this.shut(s)
    s.record = undefined
    s.fixed = 'signed_out'
    rememberSignedOut(s.slot)
    this.changed()
    await this.deps.store.remove(s.slot).catch(ignore) // a key left behind is refused (4410) again on the next connect
  }

  /** Hangs up the session's ordinary calls (a call ringing here is declined busy, so the desk phone rings on). Never an emergency call. */
  private endOrdinary(s: Session): void {
    const e = s.engine
    if (e === undefined) return
    for (const c of e.list()) {
      if (c.emergency || c.state === 'ending') continue
      if (c.state === 'ringing_in') e.decline(c.id, 'busy')
      else e.hangup(c.id)
    }
  }

  /**
   * Stops the device's client and engine and lets the tab lock go. Its ordinary calls are ended first, while the hub still hears the engine:
   * the gateway is told (bye, cancel or decline) and each peer closes, and the client's stop settles every ack still owed. Never called on a
   * session that holds an emergency call (D15: the callers keep those sessions).
   */
  private shut(s: Session): void {
    this.endOrdinary(s)
    s.client?.stop()
    for (const off of s.offs.splice(0)) off()
    s.engine?.dispose()
    s.presence?.dispose()
    s.presence = undefined
    s.held?.release()
    s.held = undefined
    s.client = undefined
    s.engine = undefined
    s.calls = []
    s.consults.clear()
    s.tone = 'off'
    this.tones()
  }

  private close(s: Session): void {
    s.closed = true
    this.shut(s)
    this.sessions.delete(s.slot)
    if (!this.attached && this.sessions.size === 0) this.deps.ringer.close()
  }

  /** A session whose line or organization is gone: it closes now, or once no call is left on it. */
  private retire(s: Session): void {
    if (s.calls.length === 0) return this.close(s)
    s.retiring = true
    this.refuseRinging(s)
  }

  private micChanged(p: Permission): void {
    if (p === this.mic) return
    this.mic = p
    if (p === 'denied') for (const s of this.sessions.values()) this.refuseRinging(s)
    else for (const s of this.sessions.values()) if (s.waitingFor === 'mic_denied') void this.activate(s)
    this.tones()
  }

  /**
   * One sound for the page: a ring anywhere rings (a call-waiting beep while a call is up anywhere), then ringback. Nothing rings with the
   * microphone blocked (those calls are declined, above), nor once the page has let the hub go (no one could answer here; the call rings on
   * elsewhere, or times out).
   */
  private tones(): void {
    const all = [...this.sessions.values()]
    const tones = all.map((s) => s.tone).filter((t) => (this.mic !== 'denied' && this.attached) || t === 'ringback')
    const answered = all.some((s) => s.calls.some(isAnswered))
    const t: Tone = tones.includes('ring') ? (answered ? 'waiting' : 'ring') : tones.includes('waiting') ? 'waiting' : tones.includes('ringback') ? 'ringback' : 'off'
    this.deps.ringer.play(t)
    this.changed()
  }

  private on(slot: string, f: (e: CallingEngine) => ActionResult): ActionResult {
    const e = this.sessions.get(slot)?.engine
    return e === undefined ? { ok: false, reason: 'unknown_call' } : f(e)
  }

  // ---- snapshots ----

  private phase(s: Session): Phase {
    const c = s.client
    if (s.fixed !== undefined || c === undefined) return s.fixed ?? 'loading' // (no client: only between shutting one and saying why)
    // Blocked after the session started (or a 911 call started it): calls stay off, though the client runs on so 911 still goes through.
    if (this.mic === 'denied' && (c.state === 'ready' || c.state === 'connecting' || c.state === 'waiting')) return 'mic_denied'
    switch (c.state) {
      case 'signed_out': return 'signed_out'
      case 'not_recognized': return 'not_recognized'
      case 'replaced': return 'other_tab'
      case 'idle': case 'stopped': return s.waitingFor
      case 'ready': return c.current?.line.state === 'unavailable' ? 'line_unavailable' : 'available'
      case 'connecting': return s.everReady ? 'reconnecting' : 'connecting'
      case 'waiting': return s.everReady ? 'reconnecting' : 'offline'
    }
  }

  private view(s: Session): SessionView {
    const live = (c: CallView): LiveCall => {
      const n = s.notices.get(c.id)
      const original = s.consults.get(c.id)
      return {
        ...c, slot: s.slot, ...(n ? { notice: n.notice, noticeAt: n.at } : {}), ...(original ? { consultFor: original } : {}),
        ...(s.refused.get(c.id) === 'microphone' ? { micBlocked: true } : {}), ...(s.times.get(c.id) as Times),
      }
    }
    const c = s.client
    return {
      slot: s.slot, tenantId: s.tenantId, line: s.line, phase: this.phase(s), deviceId: s.record?.device_id, gatewayLine: c?.current?.line,
      features: { hold: c?.has('hold') ?? false, transfer: c?.has('transfer') ?? false, park: c?.has('park') ?? false, presence: c?.has('presence') ?? false },
      ...(s.presence !== undefined && this.watching.has(s.tenantId) ? { presence: s.presence.view() } : {}),
      calls: s.calls.filter((x) => !s.refused.has(x.id)).map(live), history: s.history.map(live), ...(s.error ? { error: s.error } : {}),
    }
  }

  private build(): Snapshot {
    const sessions = [...this.sessions.values()].map((s) => this.view(s))
    // Organizations where no lines are read (a partner's or other grant that is not direct) say so, rather than loading for ever.
    const none = this.attached ? this.tenants.filter((t) => !ownsLines(t)).map((t) => [t.id, { status: 'none' } as LinesLoad]) : []
    return {
      lines: { ...Object.fromEntries(none), ...Object.fromEntries(this.lines) }, sessions, microphone: this.mic,
      soundLocked: sessions.some((s) => s.phase === 'available') && this.deps.ringer.locked(),
    }
  }

  private changed(): void {
    this.snap = this.build()
    for (const l of [...this.listeners]) l()
  }
}
