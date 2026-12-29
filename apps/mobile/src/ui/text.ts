// The words the screens use for the hub's outcomes and the engine's states.

import type { StateName } from '@photonvox/calling'
import type { PairInputError } from '../pairing/link'
import type { DialOutcome, Refusal } from '../calling/hub'

export const REFUSAL_TEXT: Record<Refusal, string> = {
  invalid: "That number can't be called.",
  too_many: 'Too many calls at once. End one first.',
  offline: "You're not connected to the phone system. Check the connection, or call from another phone.",
  not_supported: "The phone system doesn't offer that.",
  microphone: 'PhotonVox needs the microphone to place a call. Allow it in Settings.',
  emergency: 'An emergency call is never called back from here. Use the phone dialer.',
  not_paired: "This phone isn't connected to the phone system. If this is an emergency, call 911 from another phone.",
  dialer_failed: "This phone's dialer couldn't be opened, and PhotonVox can't place the call. Call 911 from another phone now.",
}

export function outcomeText(o: DialOutcome): string {
  if (o.kind === 'phone') return `Opened the phone's dialer with ${o.number}. Tap its call button.`
  if (o.kind === 'refused') return REFUSAL_TEXT[o.reason]
  return ''
}

export const STATE_TEXT: Record<StateName, string> = {
  dialing: 'Calling...',
  ringing_out: 'Ringing...',
  early: 'Ringing...',
  ringing_in: 'Incoming call',
  answering: 'Connecting...',
  active: 'In call',
  holding: 'Putting on hold...',
  held: 'On hold',
  resuming: 'Resuming...',
  transferring: 'Transferring...',
  parking: 'Parking...',
  ending: 'Ending...',
  ended: 'Ended',
}

export const PRESENCE_TEXT = { available: 'Available', ringing: 'Ringing', on_call: 'On a call', offline: 'Offline' } as const

/** m:ss, or h:mm:ss. */
export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

export type { PairInputError }

/** How long ago something was, in words ("just now", "3 min ago", "2 h ago"). `since` is an ISO time; an unreadable one gives ''. */
export function ago(since: string, now: number): string {
  const t = Date.parse(since)
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.floor((now - t) / 1000))
  if (s < 45) return 'just now'
  const m = Math.round(s / 60)
  if (m < 60) return `${m} min ago`
  const h = Math.floor(m / 60)
  return h < 24 ? `${h} h ago` : `${Math.floor(h / 24)} d ago`
}

/** A party as the person reads it: "Ada Park (201)", or just the number. */
export const partyText = (p: { number: string; name?: string }): string => (p.name !== undefined && p.name !== '' ? `${p.name} (${p.number})` : p.number)

// ---- the PhotonID sign-in (src/auth, docs/A3-SIGNIN.md) ----

/** Why the in-app sign-in stopped. Each has a plain sentence; none carries a token, a code or a server's own words. */
export type SignInFailure =
  | 'not_set_up' // the build has no PhotonID client, or PhotonID does not know this app's client id
  | 'network' // no answer
  | 'bad_discovery' // PhotonID's settings page is not what this app expects (another issuer, an endpoint elsewhere, not https)
  | 'browser' // the phone could not open a browser
  | 'cancelled' // the person backed out in the browser
  | 'denied' // PhotonID refused (any error but access_denied)
  | 'state_mismatch' // the answer is not for the sign-in this app started
  | 'bad_callback' // the address the browser handed back is not in the form
  | 'expired' // no sign-in is waiting (too old, or already used)
  | 'token_failed' // PhotonID would not give a token for the code
  | 'not_accepted' // vox-api refused the token (401)
  | 'no_access' // 403: PhotonID knows the person, PhotonVox does not
  | 'access_pending' // 503: the directory has not told PhotonVox about this person yet
  | 'no_lines' // no organization has linked this person to an extension
  | 'no_gateway' // the organization's phone system does not serve the app
  | 'not_published' | 'adopted' | 'no_credential' // the line's own state (vox-api's /me/lines)
  | 'too_many_devices' | 'suspended' | 'site_not_reached' | 'stale_proof' | 'too_many' | 'refused'
  | 'storage' // vox-api enrolled the phone, but the phone could not keep it
  | 'bad_answer' // an answer that is not in the contract's form
  | 'busy' // a sign-in is already under way

export const SIGNIN_MESSAGES: Record<SignInFailure, string> = {
  not_set_up: "Sign-in isn't set up for this app yet. Use a pairing code, or ask your admin.",
  network: "Couldn't reach the server. Check the connection and try again.",
  bad_discovery: "PhotonID's answer wasn't what this app expects. Try again later.",
  browser: "This phone couldn't open a browser. Use a pairing code instead.",
  cancelled: 'Sign-in was cancelled.',
  denied: "PhotonID didn't sign you in. Try again.",
  state_mismatch: "That sign-in didn't match the one this app started. Tap Sign in to try again.",
  bad_callback: "PhotonID's answer wasn't what this app expects. Tap Sign in to try again.",
  expired: 'That sign-in took too long, or was already used. Tap Sign in to start again.',
  token_failed: "PhotonID wouldn't finish the sign-in. Try again.",
  not_accepted: "The server didn't accept this sign-in. Ask your admin.",
  no_access: 'This account has no access to PhotonVox.',
  access_pending: 'Your access is being set up. Try again in a minute.',
  no_lines: "Your PhotonVox phone isn't set up yet. Ask your admin to link your account to your extension.",
  no_gateway: "Calling from the app isn't available for your organization yet.",
  not_published: 'Your line was taken off the phone system, so calls cannot be made from the app. Ask your admin about it.',
  adopted: "Your organization's phone system doesn't offer calling from the app yet.",
  no_credential: "Calling from the app isn't ready for your line yet. Your admin needs to publish the phone system.",
  too_many_devices: 'This line already has 10 phones. Sign one out in the PhotonVox web app (My phone), then try again.',
  suspended: 'This organization is suspended. Contact Photon.',
  site_not_reached: "Your access doesn't include this line's site.",
  stale_proof: "This phone's clock is more than five minutes off. Check its date and time, then try again.",
  too_many: 'Too many tries. Try again later.',
  refused: "PhotonVox wouldn't set up this phone.",
  storage: "The sign-in worked, but this phone couldn't keep it. Try again.",
  bad_answer: "The server's answer wasn't what this app expects.",
  busy: 'A sign-in is already under way.',
}

// ---- Settings, "Open-source notices" (src/screens/NoticesScreen.tsx). The words are fixed (a test holds them); the list is generated. ----
export const NOTICES_TEXT = {
  heading: 'Open-source notices',
  intro: 'This app includes open-source software. Each component is listed with its license.',
  back: 'Back',
} as const
