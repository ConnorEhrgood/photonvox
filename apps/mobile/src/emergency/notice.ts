// What the app says about 911 (December audit, APP-2).
//
// *** DRAFT WORDING. NOT REVIEWED BY COUNSEL. ***  Every sentence in this file is for the attorney to check and replace (WAITING-ON-CONNOR, item 48;
// 47 CFR 9.11(b)(5) asks for a plain-language notice and a kept record that each person confirmed it). The facts are what the code does today
// (packages/calling/src/core/emergency/route.ts and src/calling/hub.ts); the choice of words is not settled. When the reviewed text goes in, give
// EMERGENCY_NOTICE_VERSION a value without "draft": everyone is then asked to confirm the new text, and scripts/build-release-apk.sh stops refusing it.

import type { EmergencyPath } from '../calling/hub'

/** Which text a person confirmed: kept on the phone and reported to vox-api. Change it with every change of the text's meaning. */
export const EMERGENCY_NOTICE_VERSION = 'draft-2026-12-22'

export const isDraftNotice = (version: string = EMERGENCY_NOTICE_VERSION): boolean => version.startsWith('draft')

export const EMERGENCY_NOTICE_TITLE = 'Calling 911 with this app'

/** The address as the texts name it: the one vox-api gave, or in words when the app has none. */
const place = (address: string | undefined): string => (address === undefined || address === '' ? "the address registered for your organization's site" : `this address: ${address}`)

/** The notice, a paragraph each. The same for every phone: a phone changes between the two ways as its cellular service comes and goes. */
export function emergencyNotice(address: string | undefined): string[] {
  return [
    "When this phone has cellular service, 911 opens the phone's own dialer. You then tap its call button. The mobile network carries the call and helps to find you.",
    `When it has no cellular service, or has no phone in it (a Wi-Fi tablet), 911 is called over PhotonVox. The operator is then sent ${place(address)}. That may not be where you are. Say where you are first.`,
    "911 over PhotonVox needs internet and power. It can't be called from this app when the app is not connected, is signed out, or when your internet or the phone system is down. Then use another phone.",
  ]
}

/** What 911 does on this phone right now, for the notice screen and Settings. */
export const EMERGENCY_NOW: Record<EmergencyPath, string> = {
  dialer: "Right now, 911 on this phone opens the phone's own dialer.",
  photonvox: "Right now, 911 would go over PhotonVox: this device has no cellular service, or its dialer couldn't be opened.",
  none: "Right now, 911 can't be called from this app. Use another phone.",
}

/** The same for a device with a phone in it, whose own dialer may still find a network when it shows no service (a phone without a SIM card does). */
export const emergencyNow = (path: EmergencyPath, hasPhone: boolean): string =>
  path === 'none' && hasPhone ? "Right now, PhotonVox can't call 911: it isn't connected. Try this phone's own dialer, or use another phone." : EMERGENCY_NOW[path]

/** The line above the keypad. Undefined: connected, and 911 opens the phone's dialer, so there is nothing to warn about. */
export function emergencyBanner(path: EmergencyPath, connected: boolean, hasPhone = false): string | undefined {
  if (path === 'photonvox') return "For now, 911 goes over PhotonVox and sends your site's address, which may not be where you are."
  if (connected) return undefined
  if (path === 'dialer') return "Not connected to the phone system. 911 still opens this phone's own dialer."
  return hasPhone
    ? "Not connected to the phone system, and this phone shows no cellular service. 911 may not go through. Try this phone's own dialer, or use another phone."
    : "Not connected to the phone system, and this phone has no cellular service. 911 can't be called from it now. Use another phone."
}

/** On the call screen while an emergency call over PhotonVox has not been answered, on a device with a phone in it; the button opens its dialer. */
export const EMERGENCY_TRY_DIALER = "If nobody answers, try this phone's own dialer. It can work even when the phone shows no service."

/** After an emergency call PhotonVox could not carry (hub.ts emergencyOver). `number`: 911, or 933 (the address test). */
export function emergencyFailedText(number: string, hasPhone: boolean): string {
  return `Your ${number} call over PhotonVox didn't go through. ${hasPhone ? "Use this phone's own dialer, or another phone, now." : `Call ${number} from another phone now.`}`
}

/** Over an emergency call that PhotonVox carries. `dialerFailed`: the phone's dialer was tried first and could not be opened. */
export function emergencyCallText(address: string | undefined, dialerFailed: boolean): string {
  const start = dialerFailed ? "This phone's dialer couldn't be opened, so PhotonVox is placing this call. " : ''
  return `${start}The operator is sent ${place(address)}. If you are somewhere else, say so first.`
}

/** On the Pair screen after somebody else signed this phone out (an admin, or "Sign out everywhere"). SignedOutNotice.kt says the same when the app isn't in front. */
export const SIGNED_OUT_BY_OTHERS =
  "This phone was signed out of PhotonVox. It doesn't ring and can't call over PhotonVox, 911 included, until you sign in or pair it again. In an emergency, use the phone's own dialer or another phone."

/** The microphone can't be used on an emergency call that PhotonVox carries. */
export const EMERGENCY_NO_MICROPHONE =
  "This phone's microphone isn't available, so the emergency operator can't hear you. They are sent a call-back number and your site's address, which may not be where you are. Stay on the line, and call from another phone if you can."
