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
  photonvox: 'Right now, this phone has no cellular service, so 911 would go over PhotonVox.',
  none: "Right now, 911 can't be called from this app. Use another phone.",
}

/** The line above the keypad. Undefined: connected, and 911 opens the phone's dialer, so there is nothing to warn about. */
export function emergencyBanner(path: EmergencyPath, connected: boolean): string | undefined {
  if (path === 'photonvox') return "This phone has no cellular service. 911 goes over PhotonVox and sends your site's address, which may not be where you are."
  if (connected) return undefined
  return path === 'dialer'
    ? "Not connected to the phone system. 911 still opens this phone's own dialer."
    : "Not connected to the phone system, and this phone has no cellular service. 911 can't be called from it now. Use another phone."
}

/** Over an emergency call that PhotonVox carries. `dialerFailed`: the phone's dialer was tried first and could not be opened. */
export function emergencyCallText(address: string | undefined, dialerFailed: boolean): string {
  const start = dialerFailed ? "This phone's dialer couldn't be opened, so PhotonVox is placing this call. " : ''
  return `${start}The operator is sent ${place(address)}. If you are somewhere else, say so first.`
}

/** The microphone can't be used on an emergency call that PhotonVox carries. */
export const EMERGENCY_NO_MICROPHONE =
  "This phone's microphone isn't available, so the emergency operator can't hear you. They are sent a call-back number and your site's address, which may not be where you are. Stay on the line, and call from another phone if you can."
