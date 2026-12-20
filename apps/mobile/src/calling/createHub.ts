// The hub with the app's real parts: react-native-webrtc's media (loaded the first time a call needs it), the system clock, fetch and
// NetInfo. Tests make a CallingHub directly, with fakes.

import { rnMedia } from '../media/rnMedia'
import type { WebRtcApi } from '../media/rnMedia'
import { loadWebrtc } from '../media/webrtc'
import type { NativeBundle } from '../native/registry'
import { CallingHub } from './hub'
import { netInfoMonitor } from './network'
import { randomUuid, systemClock } from './platform'

/** react-native-webrtc, resolved on first use (its module is not touched until a call is made). */
const lazyWebrtc: WebRtcApi = {
  get RTCPeerConnection() {
    return loadWebrtc().RTCPeerConnection
  },
  get mediaDevices() {
    return loadWebrtc().mediaDevices
  },
  get permissions() {
    return loadWebrtc().permissions
  },
}

const NETWORK_SETTLE_MS = 400

export function createHub(bundle: NativeBundle, options: { webrtc?: WebRtcApi } = {}): CallingHub {
  // eslint-disable-next-line prefer-const
  let hub: CallingHub
  const media = rnMedia({
    webrtc: options.webrtc ?? lazyWebrtc,
    requestMicrophone: () => hub.requestMicrophone(),
    // the network-list wait is skipped while an emergency call is being placed: 911 is never delayed
    networkSettleMs: () => (hub.emergencyUp() ? 0 : NETWORK_SETTLE_MS),
  })
  hub = new CallingHub({
    bundle, media, clock: systemClock, uuid: randomUuid, fetch: (input, init) => fetch(input, init), network: netInfoMonitor(),
  })
  return hub
}
