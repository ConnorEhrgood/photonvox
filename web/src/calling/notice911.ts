// What this page says about 911 before calls are turned on (December audit, APP-2).
//
// *** DRAFT WORDING. NOT REVIEWED BY COUNSEL. ***  Every sentence here is for the attorney to check and replace (WAITING-ON-CONNOR, item 48). The
// phone app has the same draft in apps/mobile/src/emergency/notice.ts: change the two together, and the version with them. IN_THE_APP is that file's
// text word for word, for a phone whose app knows no address; IN_A_BROWSER is the part of it that is true of a browser, which has no cellular service
// and so always calls 911 over PhotonVox. When the reviewed text goes in, give the version a value without "draft".

/** Which text a person confirmed: sent with the enrollment and kept by vox-api. Change it with every change of the text's meaning. */
export const EMERGENCY_NOTICE_VERSION = 'draft-2026-12-22'
export const isDraftNotice = (version: string = EMERGENCY_NOTICE_VERSION): boolean => version.startsWith('draft')

export const EMERGENCY_NOTICE_TITLE = 'Calling 911 with this app'

const OVER_PHOTONVOX = 'The operator is then sent the address registered for your organization\'s site. That may not be where you are. Say where you are first.'
const NEEDS = "911 over PhotonVox needs internet and power. It can't be called from this app when the app is not connected, is signed out, or when your internet or the phone system is down. Then use another phone."

export const IN_A_BROWSER: readonly string[] = [`In this browser, 911 is called over PhotonVox. ${OVER_PHOTONVOX}`, NEEDS]

export const IN_THE_APP: readonly string[] = [
  "When this phone has cellular service, 911 opens the phone's own dialer. You then tap its call button. The mobile network carries the call and helps to find you.",
  `When it has no cellular service, or has no phone in it (a Wi-Fi tablet), 911 is called over PhotonVox. ${OVER_PHOTONVOX}`,
  NEEDS,
]
