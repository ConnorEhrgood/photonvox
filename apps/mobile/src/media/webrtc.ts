// The real react-native-webrtc, loaded only when the app runs on a device: importing it needs its native module, which Jest (and a
// binary without it) does not have. Tests give rnMedia() a fake WebRtcApi instead.

import type { WebRtcApi } from './rnMedia'

export function loadWebrtc(): WebRtcApi {
  return require('react-native-webrtc') as WebRtcApi
}
