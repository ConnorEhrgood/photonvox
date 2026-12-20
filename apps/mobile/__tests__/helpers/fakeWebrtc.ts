// A small react-native-webrtc for tests that wire the real rnMedia adapter into the hub (rnMedia.test.ts has the detailed one). The
// microphone permission query answers what a test sets; getUserMedia hands out a track at once.

import type { WebRtcApi, WebRtcPc, WebRtcStream, WebRtcTrack } from '../../src/media/rnMedia'

export interface FakeWebrtc {
  api: WebRtcApi
  /** What `permissions.query({name: 'microphone'})` answers. */
  permission: 'granted' | 'prompt' | 'denied'
  queries: number
  gotUserMedia: number
  offers: number
}

export function fakeWebrtc(permission: FakeWebrtc['permission'] = 'prompt'): FakeWebrtc {
  const track: WebRtcTrack = { enabled: true, stop: () => undefined }
  const stream: WebRtcStream = { getTracks: () => [track], getAudioTracks: () => [track] }
  const f: FakeWebrtc = { permission, queries: 0, gotUserMedia: 0, offers: 0, api: undefined as never }
  class Pc implements WebRtcPc {
    iceGatheringState = 'complete'
    iceConnectionState = 'new'
    localDescription: { sdp?: string } | null = null
    oniceconnectionstatechange: (() => void) | null = null
    ontrack: ((e: unknown) => void) | null = null
    private readonly transceivers: Array<{ direction: string }> = []
    addEventListener(): void {}
    removeEventListener(): void {}
    async createOffer(): Promise<{ type: string; sdp?: string }> {
      f.offers++
      return { type: 'offer', sdp: 'v=0 offer' }
    }
    async createAnswer(): Promise<{ type: string; sdp?: string }> {
      return { type: 'answer', sdp: 'v=0 answer' }
    }
    async setLocalDescription(d: { type: string; sdp?: string }): Promise<void> {
      this.localDescription = { sdp: `${d.sdp ?? ''}\na=candidate:1 1 udp 1 10.0.0.2 5000 typ host` }
    }
    async setRemoteDescription(): Promise<void> {}
    addTrack(): { dtmf?: undefined } {
      this.transceivers.push({ direction: 'sendrecv' })
      return {}
    }
    addTransceiver(_kind: 'audio', init: { direction: string }): unknown {
      this.transceivers.push({ direction: init.direction })
      return undefined
    }
    getTransceivers(): Array<{ direction: string }> {
      return this.transceivers
    }
    async getStats(): Promise<{ forEach(cb: (r: { type?: string; candidateType?: string }) => void): void }> {
      return { forEach: () => undefined }
    }
    close(): void {}
  }
  f.api = {
    RTCPeerConnection: Pc,
    mediaDevices: {
      getUserMedia: async () => {
        f.gotUserMedia++
        return stream
      },
    },
    permissions: {
      query: async () => {
        f.queries++
        return f.permission
      },
    },
  }
  return f
}
