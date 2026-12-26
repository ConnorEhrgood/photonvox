// The browser softphone's words (docs/A1-PLAN.md §13.3; the notices @photonvox/calling's README lists): one plain sentence each, never a
// code. Status is a badge with a word, never color alone.

import type { EndReason, FailureCode, LineReason, Notice, PresenceState } from '@photonvox/calling'
import type { LineState, Ring } from '../api/types'
import type { IconName } from '../shell/icons'
import type { BrowserInfo } from './deps'
import type { LiveCall, Phase } from './hub'

export const NOT_LINKED = 'Your PhotonVox phone isn’t set up yet. Ask your admin to link your account to your extension.'
/** For someone who can link people to extensions themselves (an admin): the advice is not "ask your admin". */
export const NOT_LINKED_ADMIN = 'Your PhotonVox phone isn’t set up yet. Link your account to your extension on the Users page.'
/** The organization's phone system does not offer the app or the browser softphone at all (no gateway). The Calls tab is not shown then; this is
 *  for someone who opens the page by its address. */
export const NOT_OFFERED = 'Calling from the browser isn’t available for your organization yet.'
/** The first read of the person's lines failed (a later failed read keeps what was read). */
export const LINE_CHECK_FAILED = 'We couldn’t check your phone line right now.'
/** A line that says `ready` but has nowhere to connect: the gateway's address is missing from the phone system's app settings. */
export const NOT_SET_UP = 'Calling from the browser isn’t set up for your line yet. Ask your admin to check the phone system’s app settings.'
/** A partner's or other access that is not direct holds no line here (D7). */
export const NO_LINES_HERE = 'You have access to this organization through a partner, so no PhotonVox phone here is yours.'
export const SETUP = 'Make and take calls in this browser.'
/** Under "Turn on calls": where calls will ring, as the line's ring setting says (D10: desk only means the app never rings). */
export function setupMore(ring: Ring): string {
  const where = {
    everywhere: 'Calls to your extension ring here while this page is open, as well as on your desk phone.',
    app: 'Calls to your extension ring here while this page is open, not on a desk phone.',
    desk: 'You can make calls from here. Calls to your extension ring only on your desk phone; your admin sets this.',
  }[ring]
  return `${where} The browser will ask to use your microphone.`
}
export const SETTING_UP_ELSEWHERE = 'Calls are being turned on for this line in another tab. Finish there, then come back.'
/** Why a listed line cannot be used from the browser (GET /me/lines `state`; a `ready` line has a session and says more). */
export const LINE_STATE: Record<Exclude<LineState, 'ready'>, string> = {
  not_published: 'Your line was taken off the phone system, so calls can’t be made from here. Ask your admin about it.',
  adopted: 'Your organization’s phone system doesn’t offer calling from the browser yet.',
  no_gateway: NOT_OFFERED,
  no_credential: 'Calling from the browser isn’t ready for your line yet. Your admin needs to publish the phone system; it will start working then.',
}
export const lineStateText = (s: LineState): string => (s === 'ready' ? NOT_SET_UP : LINE_STATE[s])
/** The most active devices a line may have (vox-api's devices.MAX_DEVICES_PER_LINE; src/api/devices.test.ts holds it to it). */
export const MAX_DEVICES_PER_LINE = 10
/** POST /me/devices answered 409 too_many_devices. vox-api's own sentence ("Sign one out first") counts phones an admin paired, which no
 *  person's own device list shows, so only an admin can sign those out. */
export const ENROLL_LINE_FULL = `This line already has ${MAX_DEVICES_PER_LINE} devices. Sign out one you no longer use under Your devices on My phone, or ask your admin to sign one out.`
/** POST /me/devices answered 429: 20 enrollments an hour a person. */
export const ENROLL_TOO_MANY = 'Calls were turned on too many times in the last hour. Try again later.'
/** POST /me/devices answered 422 with no code: vox-api could not read what this browser sent (its key, most likely). */
export const ENROLL_UNREADABLE = 'PhotonVox couldn’t use this browser’s key, so calls weren’t turned on. Try again; if it happens again, use a current version of Chrome, Edge, Firefox or Safari.'
/** POST …/pairing-codes answered 429: 30 codes an hour an organization. */
export const CODES_TOO_MANY = 'Too many pairing codes were made in this organization in the last hour. Try again later.'
/** A line whose phone system does not serve the app (no gateway, or taken over in place): vox-api refuses every code (409). */
export const NO_PAIRING = 'The PhotonVox app isn’t available on this phone system yet, so no phone can be paired.'
export const NOT_IN_BUILD = 'Calling isn’t available in this build.'
export const OTHER_TAB = 'Calls are open in another tab.'
/** (An admin, or "Sign out everywhere": the person may not have done it, and counts on being reachable and on 911.) */
export const SIGNED_OUT = 'This browser was signed out of calls: it doesn’t ring and can’t call, 911 included. Set it up again to use calls here. In an emergency, use another phone.'
export const NOT_RECOGNIZED = 'This browser isn’t recognized. Set it up again.'
/** The line's gateway moved (a new address) since this browser was set up: its device still names the old one. */
export const MOVED = 'The phone system’s address for calls changed since this browser was set up. Set it up again to use calls here.'
export const INSECURE = 'Calls need a secure (https) connection to this page.'
export const UNSUPPORTED = 'This browser can’t make calls. Use a current version of Chrome, Edge, Firefox or Safari.'
export const STORE_STALE = 'PhotonVox was updated in another tab. Reload this page to use calls here.'
export const STORE_FAILED = 'This browser won’t keep the key that calls need (a private window, or site data blocked). Use a normal window, or allow this site to store data.'
export const SOUND = 'Click to turn on sound for incoming calls'
export const MIC_BLOCKED = 'The microphone is blocked for this site, so calls are off in this browser.'
export const MIC_MISSING_911 = 'Without a microphone, a 911 operator can’t hear you. In an emergency, use another phone if you can.'
/** Under the keypad while the browser can't call: a 911 number is dialed all the same (hub.dial), but with no connection it reaches nobody. */
export const NOT_READY_911 = 'In an emergency, use another phone: a 911 call from here may not go through.'
/** The sign-in ended (or failed) while a call is up: the call stays, and signing in waits for it (D15 for 911). */
export const SIGN_IN_AFTER_CALL = 'PhotonVox needs you to sign in again. Your call stays connected: finish it here, and signing in goes on once it ends.'
export const SIGN_IN_AFTER_911 = 'PhotonVox needs you to sign in again, but your 911 call stays connected. Stay on the line: you can sign in again after the call.'
export const SIGN_OUT_AFTER_911 = 'You can sign out after the 911 call ends. Stay on the line.'

/** A badge for each phase a set-up line can be in: [tone, word]. */
export const BADGE: Record<Phase, ['ok' | 'info' | 'warning' | 'error', string]> = {
  available: ['ok', 'Available'],
  connecting: ['info', 'Connecting'],
  reconnecting: ['warning', 'Reconnecting'],
  offline: ['error', 'Offline'],
  line_unavailable: ['error', 'Offline'],
  other_tab: ['info', 'In another tab'],
  mic_denied: ['warning', 'Microphone blocked'],
  signed_out: ['warning', 'Signed out'],
  not_recognized: ['error', 'Not recognized'],
  moved: ['warning', 'Setup needed'],
  not_enrolled: ['info', 'Not set up'],
  enrolling: ['info', 'Setting up'],
  loading: ['info', 'Loading'],
  not_in_build: ['warning', 'Not available'],
  insecure: ['warning', 'Not available'],
  unsupported: ['warning', 'Not available'],
  store_stale: ['warning', 'Reload needed'],
  store_failed: ['warning', 'Not available'],
}

/** What a phase means, under the badge; empty where the badge says it all. */
export const PHASE_TEXT: Partial<Record<Phase, string>> = {
  loading: 'Getting your line ready…',
  line_unavailable: 'Your line isn’t available right now. It comes back on its own.',
  connecting: 'Connecting to the phone system…',
  reconnecting: 'The connection dropped. Reconnecting; calls in progress keep going if they can.',
  offline: 'Can’t reach the phone system. Trying again.',
  other_tab: OTHER_TAB,
  mic_denied: MIC_BLOCKED,
  signed_out: SIGNED_OUT,
  not_recognized: NOT_RECOGNIZED,
  moved: MOVED,
  not_in_build: NOT_IN_BUILD,
  insecure: INSECURE,
  unsupported: UNSUPPORTED,
  store_stale: STORE_STALE,
  store_failed: STORE_FAILED,
}

/** Why the gateway cannot use a line while connected (ready.line.reason). */
export const LINE_REASON: Record<LineReason, string> = {
  registry_stale: 'The phone system hasn’t heard from PhotonVox in a while, so calls from this browser are paused. They come back on their own.',
  credential_refused: 'The phone system refused this line’s sign-in. Ask your admin to check the line.',
  no_credential: 'This line isn’t ready for calls from the app yet. Ask your admin to publish the phone system.',
  engine_unavailable: 'The phone system can’t be reached right now. Calls come back on their own.',
}

/** How to unblock the microphone, per browser (only for the words; nothing is decided from the user agent). */
export function micHelp(b: BrowserInfo['browser']): string {
  switch (b) {
    case 'chrome':
    case 'edge':
      return 'Click the icon at the left of the address bar, set Microphone to Allow, then reload this page.'
    case 'firefox':
      return 'Click the crossed-out microphone in the address bar, clear the block for this site, then reload this page.'
    case 'safari':
      return 'Choose Safari > Settings for This Website, set Microphone to Allow, then reload this page.'
    default:
      return 'Allow this site to use the microphone in your browser’s site settings, then reload this page.'
  }
}

export const ERROR_TEXT: Partial<Record<FailureCode, string>> = {
  not_allowed: 'That number can’t be called from your line.',
  busy: 'The line is busy.',
  too_many: 'Too many calls at once. End one and try again.',
  line_unavailable: 'Your line isn’t available right now.',
  engine_unavailable: 'The phone system can’t be reached right now.',
  timeout: 'The phone system didn’t answer in time.',
  offline: 'This browser isn’t connected to the phone system.',
  lost: 'The connection dropped.',
  not_supported: 'The phone system doesn’t offer that yet.',
  draining: 'The phone system is restarting. Try again in a moment.',
  call_gone: 'The call had already ended.',
}
const errorText = (code?: FailureCode): string => (code && ERROR_TEXT[code]) || 'Something went wrong with the call.'

const MEDIA_TEXT: Record<string, string> = {
  microphone: 'The microphone couldn’t be used.',
  ice: 'The call’s audio connection failed.',
}

/** Something to say on a live call, or about one that just changed. Empty for a notice the call's state already shows. */
export function noticeText(n: Notice): string {
  switch (n.code) {
    case 'reconnecting_media': return 'Reconnecting the audio…'
    case 'hold_failed': return 'The call couldn’t be put on hold.'
    case 'resume_failed': return 'The call couldn’t be taken off hold.'
    case 'transfer_failed': return `The transfer didn’t go through. ${errorText(n.error)}`
    case 'park_failed': return `The call couldn’t be parked. ${errorText(n.error)}`
    case 'parked': return n.slot ? `Parked in ${n.slot}. Pick it up from any phone.` : 'Parked.'
    case 'no_microphone': return 'The 911 operator can’t hear you: your microphone isn’t working. Call 911 from another phone if you can, and say where you are. If not, stay on the line: the operator may see your call-back number and the address registered for it.'
    case 'emergency_waiting': return 'Connecting your 911 call…'
    case 'emergency_no_line': return 'This browser can’t reach the phone system. Call 911 from another phone now.'
    case 'control_lost': return 'The phone system restarted. You can still talk, but hold, transfer and park won’t work on this call.'
    case 'media_failed': return MEDIA_TEXT[n.what ?? ''] ?? 'The call’s audio failed.'
    case 'call_failed': return errorText(n.error)
  }
}

/**
 * Why a call ended, in a sentence. A transfer that failed because the call had already ended (`transfer_failed` with `call_gone`, which
 * ends the call at once) says so: the call is only in Recent calls by then, where this is all that shows (P6b review, 2026-12-12).
 */
export function endText(c: Pick<LiveCall, 'reason' | 'direction' | 'notice' | 'micBlocked'>): string {
  if (c.micBlocked) return 'Missed: the microphone is blocked in this browser.'
  if (c.notice?.code === 'transfer_failed' && c.notice.error === 'call_gone') return noticeText(c.notice)
  const r: EndReason | undefined = c.reason
  switch (r) {
    case 'hung_up': return 'You hung up.'
    case 'remote_hung_up': return 'They hung up.'
    case 'declined': return 'Declined.'
    case 'answered_elsewhere': return 'Answered on another phone.'
    case 'caller_gone': case 'timeout': return c.direction === 'in' ? 'Missed call.' : 'No answer.'
    case 'transferred': return 'Transferred.'
    case 'parked': return c.notice?.code === 'parked' && c.notice.slot ? `Parked in ${c.notice.slot}.` : 'Parked.'
    case 'signed_out': return 'This browser was signed out.'
    case 'shutdown': return 'The phone system restarted.'
    case 'lost': return 'The connection was lost.'
    default: return c.notice && (c.notice.code === 'call_failed' || c.notice.code === 'media_failed') ? noticeText(c.notice) : 'The call couldn’t be connected.'
  }
}

/** A number as people read it: (724) 555-0199 for a North American number, anything else as it is. */
export function showNumber(n: string): string {
  const m = /^(?:\+?1)?([2-9][0-9]{2})([2-9][0-9]{2})([0-9]{4})$/.exec(n)
  return m ? `(${m[1]}) ${m[2]}-${m[3]}` : n
}

/** The other party: their name, else their number. */
export const who = (c: Pick<LiveCall, 'remote'>): string => c.remote.name || showNumber(c.remote.number)

/** A call's length, m:ss or h:mm:ss. */
export function duration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(s / 3600)
  const mm = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`
}

/** What a live call is doing, in words. */
export function stateText(c: LiveCall, now: number): string {
  switch (c.state) {
    case 'dialing': return 'Calling…'
    case 'ringing_out': return 'Ringing…'
    case 'early': return 'Connecting…'
    case 'ringing_in': return 'Incoming call'
    case 'answering': return 'Answering…'
    case 'holding': return 'Putting on hold…'
    case 'held': return 'On hold'
    case 'resuming': return 'Taking off hold…'
    case 'transferring': return 'Transferring…'
    case 'parking': return 'Parking…'
    case 'ending': return 'Hanging up…'
    case 'ended': return endText(c)
    default: return duration(now - (c.answeredAt ?? now))
  }
}

/** A colleague's state on the People list (P11, §13.3): its word, its icon and its badge's tone (none: the plain badge). Never color alone. */
export const PRESENCE: Record<PresenceState['state'], { text: string; icon: IconName; tone?: 'ok' | 'info' | 'warning' }> = {
  available: { text: 'Available', icon: 'phone', tone: 'ok' },
  ringing: { text: 'Ringing', icon: 'events', tone: 'info' },
  on_call: { text: 'On a call', icon: 'calls', tone: 'warning' },
  offline: { text: 'Offline', icon: 'phone' },
}
/** The People list while the gateway's first answer is on its way. */
export const PRESENCE_WAITING = 'Checking who’s available…'
/** The People list while the gateway cannot say who is available (its engine), or the connection is down. */
export const PRESENCE_UNAVAILABLE = 'Who’s available can’t be shown right now. You can still call and transfer.'
/** The People list while the gateway says its states are out of date (P6c): the states shown are the last known. */
export const PRESENCE_STALE = 'PhotonVox can’t check who’s available right now, so these are the last known states. You can still call and transfer.'

/** How long ago `since` was, in words: "just now", "4 min ago", "2 hr ago". */
export function ago(since: string, now: number): string {
  const min = Math.floor((now - Date.parse(since)) / 60_000)
  if (!(min >= 1)) return 'just now'
  return min < 60 ? `${min} min ago` : `${Math.floor(min / 60)} hr ago`
}
