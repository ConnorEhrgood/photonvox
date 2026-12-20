// What the engine's notices say to a person (packages/calling README, "What the app must do with the events"). Plain sentences, no codes.

import type { Notice } from '@photonvox/calling'

export interface NoticeLine {
  text: string
  /** An emergency call's notice: shown first and loud. */
  urgent: boolean
}

export function noticeLine(n: Notice): NoticeLine {
  switch (n.code) {
    case 'call_failed':
      return { urgent: false, text: n.error === 'offline' ? "You're not connected, so the call couldn't be placed." : "The call couldn't be placed." }
    case 'media_failed':
      return {
        urgent: false,
        text: n.what === 'microphone' ? "The microphone isn't available, so the call couldn't use audio. Allow the microphone for PhotonVox in Settings." : 'The call lost its audio.',
      }
    case 'reconnecting_media':
      return { urgent: false, text: 'Reconnecting the audio...' }
    case 'hold_failed':
      return { urgent: false, text: "The call couldn't be put on hold." }
    case 'resume_failed':
      return { urgent: false, text: "The call couldn't be resumed." }
    case 'transfer_failed':
      return { urgent: false, text: n.error === 'call_gone' ? 'The transfer failed and the call has ended.' : "The transfer didn't go through." }
    case 'park_failed':
      return { urgent: false, text: "The call couldn't be parked." }
    case 'parked':
      return { urgent: false, text: n.slot === null || n.slot === undefined ? 'The call is parked.' : `The call is parked in slot ${n.slot}.` }
    case 'no_microphone':
      return { urgent: true, text: "This phone's microphone isn't available. The emergency operator can't hear you, but has your call-back number and address. Stay on the line." }
    case 'emergency_waiting':
      return { urgent: true, text: 'Connecting your emergency call...' }
    case 'emergency_no_line':
      return { urgent: true, text: 'Your emergency call has not connected. Call 911 from another phone now. This call keeps trying.' }
    case 'control_lost':
      return { urgent: true, text: "The phone system restarted. The call may still be connected, but hold and transfer won't work. Hang up to end it." }
  }
}
