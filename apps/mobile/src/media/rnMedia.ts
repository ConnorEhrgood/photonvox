// The MediaAdapter over react-native-webrtc (docs/A1-PLAN.md §11.2, docs/A3-ANDROID.md "The app"): the same Peer the browser's
// src/web/browserMedia.ts is, with the same behavior and the same error names (MediaFailure, `what` 'microphone' | 'closed'). Audio only.
// What differs from the browser:
//   - the far end's audio needs no element: react-native-webrtc plays a remote audio track through the phone's audio output by itself;
//   - audio routing (earpiece, speaker, Bluetooth) is owned by PVTelecom, never by the WebRTC audio session;
//   - react-native-webrtc has no RTCDTMFSender, so insertDTMF says false and the engine sends the gateway's `dtmf` message instead;
//   - the microphone is asked for through `requestMicrophone` (PVTelecom.requestPermissions) before getUserMedia, which would ask on its own.
// Everything the platform provides is injected, so it is tested in Node with fakes (__tests__/rnMedia.test.ts).

import type { MediaDirection as Direction, IceServer, MediaAdapter, OfferOptions, Peer, PeerState, Permission } from '@photonvox/calling'

/** The slice of react-native-webrtc this adapter uses (its real classes satisfy it; tests pass fakes). */
export interface WebRtcApi {
  RTCPeerConnection: new (config: Record<string, unknown>) => WebRtcPc
  mediaDevices: { getUserMedia(constraints: Record<string, unknown>): Promise<WebRtcStream> }
  permissions?: { query(descriptor: { name: string }): Promise<unknown> }
}

export interface WebRtcTrack {
  enabled: boolean
  stop(): void
}

export interface WebRtcStream {
  getTracks(): WebRtcTrack[]
  getAudioTracks(): WebRtcTrack[]
  /** react-native-webrtc: frees the native stream. */
  release?(releaseTracks?: boolean): void
}

export interface WebRtcSender {
  dtmf?: { canInsertDTMF?: boolean; insertDTMF(tones: string, duration?: number, gap?: number): void } | null
}

export interface WebRtcTransceiver {
  direction: string
}

export interface WebRtcPc {
  iceGatheringState: string
  iceConnectionState: string
  localDescription: { sdp?: string } | null
  signalingState?: string
  oniceconnectionstatechange: ((e?: unknown) => void) | null
  ontrack: ((e: unknown) => void) | null
  addEventListener(type: string, listener: () => void): void
  removeEventListener(type: string, listener: () => void): void
  createOffer(options?: Record<string, unknown>): Promise<{ type: string; sdp?: string }>
  createAnswer(): Promise<{ type: string; sdp?: string }>
  setLocalDescription(d: { type: string; sdp?: string }): Promise<void>
  setRemoteDescription(d: { type: string; sdp: string }): Promise<void>
  addTrack(track: WebRtcTrack, ...streams: WebRtcStream[]): WebRtcSender
  addTransceiver(kind: 'audio', init: { direction: string }): unknown
  getTransceivers(): WebRtcTransceiver[]
  getStats(): Promise<{ forEach(cb: (report: { type?: string; candidateType?: string }) => void): void }>
  close(): void
}

export interface RnMediaOptions {
  webrtc: WebRtcApi
  /** Asks for the microphone (PVTelecom.requestPermissions) and resolves true when it is granted. Absent: getUserMedia asks by itself. */
  requestMicrophone?: () => Promise<boolean>
  /**
   * Android's WebRTC lists the phone's networks asynchronously after a peer connection is made, so gathering that starts at once ends in
   * milliseconds with no candidates (found on a Pixel 8 Pro, 2026-12-20: FreeSWITCH answered 488 'no suitable candidates'). The peer waits
   * this long (ms) after it is made before it sets a local description. Default 400; tests pass 0. A function is read each time, so the app
   * can return 0 while an emergency call is being placed: 911 is never held up (an empty gathering is still restarted, see gatherRetries).
   */
  networkSettleMs?: number | (() => number)
  /**
   * libwebrtc on Android starts listing the phone's networks only when the first local description is set, so gathering can report
   * 'complete' before the networks arrive; their candidates then show up in the local description a few ms later (seen on the Pixel 8 Pro
   * with the screen locked: 'complete' at +8 ms, candidates at +25 ms, and the answer had gone out with none). When gathering ended with no
   * candidate, the SDP waits up to this long (ms, never more than the gathering limit) for one. An answer cannot be restarted, so this is
   * its only remedy. Default 500.
   */
  lateCandidateMs?: number
  /** How many times an offer whose gathering ended with no candidate is restarted (ICE restart) before it goes as it is. Default 3. */
  gatherRetries?: number
}

/** A failure the engine reports by name (media_failed's `what`), as browserMedia's. */
export class MediaFailure extends Error {
  override readonly name = 'MediaFailure'
  readonly what: string
  constructor(what: string, message: string) {
    super(message)
    this.what = what
  }
}

/** Voice processing on, as in the browser. */
export const AUDIO = { echoCancellation: true, noiseSuppression: true, autoGainControl: true } as const

const STATES: Record<string, PeerState> = {
  new: 'new', checking: 'checking', connected: 'connected', completed: 'connected', disconnected: 'disconnected', failed: 'failed', closed: 'closed',
}

class RnPeer implements Peer {
  private readonly pc: WebRtcPc
  private readonly o: RnMediaOptions
  private mic: Promise<void> | undefined
  private track: WebRtcTrack | undefined
  private sender: WebRtcSender | undefined
  private stream: WebRtcStream | undefined
  private muted = false
  private closed = false
  /** An emergency call's peer that went on without the microphone (createOffer's `microphone: false`): it receives audio only. */
  private receiveOnly = false
  private readonly madeAt = Date.now()

  constructor(o: RnMediaOptions, iceServers: IceServer[]) {
    this.o = o
    // 'balanced', not 'max-bundle': FreeSWITCH's WebRTC answer carries no a=mid, and a max-bundle peer refuses it (learned on CT 610,
    // 2026-12-12; browserMedia.ts). One audio m= section, so bundling changes nothing on the wire.
    this.pc = new o.webrtc.RTCPeerConnection({ iceServers, bundlePolicy: 'balanced', rtcpMuxPolicy: 'require' })
  }

  /** The microphone, asked for once, when the first offer or answer needs it; its track joins the call. */
  private microphone(): Promise<void> {
    this.mic ??= this.acquire()
    return this.mic
  }

  private async acquire(): Promise<void> {
    if (this.o.requestMicrophone !== undefined) {
      let granted = false
      try {
        granted = await this.o.requestMicrophone()
      } catch {
        granted = false
      }
      if (!granted) throw new MediaFailure('microphone', 'NotAllowedError')
    }
    let stream: WebRtcStream
    try {
      stream = await this.o.webrtc.mediaDevices.getUserMedia({ audio: AUDIO, video: false })
    } catch (err) {
      throw new MediaFailure('microphone', err instanceof Error && err.name !== '' ? err.name : 'getUserMedia failed')
    }
    this.use(stream)
  }

  /** The granted stream's first audio track joins the call; when the call is gone meanwhile, the microphone is released at once. */
  private use(stream: WebRtcStream): void {
    const release = (what: string, message: string): MediaFailure => {
      releaseStream(stream)
      return new MediaFailure(what, message)
    }
    if (this.closed) throw release('closed', 'the call ended before the microphone was granted')
    const track = stream.getAudioTracks()[0]
    if (track === undefined) throw release('microphone', 'no microphone track')
    try {
      this.sender = this.pc.addTrack(track, stream)
    } catch (err) {
      throw release('microphone', err instanceof Error ? err.name : 'addTrack failed')
    }
    track.enabled = !this.muted
    this.track = track
    this.stream = stream
  }

  /** Receives audio only, from here on: an emergency call whose microphone could not be had. */
  private withoutMicrophone(): void {
    this.receiveOnly = true
    if (this.pc.getTransceivers().length === 0) this.pc.addTransceiver('audio', { direction: 'recvonly' })
  }

  async createOffer(o?: OfferOptions): Promise<string> {
    if (o?.microphone === false) this.withoutMicrophone()
    else if (!this.receiveOnly) await this.microphone()
    const offer = await this.pc.createOffer({ iceRestart: o?.iceRestart === true })
    await this.networksKnown()
    await this.pc.setLocalDescription(offer)
    return offer.sdp ?? ''
  }

  async createAnswer(): Promise<string> {
    if (!this.receiveOnly) await this.microphone()
    const answer = await this.pc.createAnswer()
    await this.networksKnown()
    await this.pc.setLocalDescription(answer)
    return answer.sdp ?? ''
  }

  async setRemote(type: 'offer' | 'pranswer' | 'answer', sdp: string): Promise<void> {
    await this.pc.setRemoteDescription({ type, sdp })
  }

  private settleMs(): number {
    const v = this.o.networkSettleMs
    return typeof v === 'function' ? v() : (v ?? 400)
  }

  /** Waits until the platform has had time to list the phone's networks (see RnMediaOptions.networkSettleMs). */
  private async networksKnown(): Promise<void> {
    const wait = this.settleMs() - (Date.now() - this.madeAt)
    if (wait > 0) await new Promise<void>((resolve) => setTimeout(resolve, wait))
  }

  private async gatheringEnded(maxMs: number): Promise<void> {
    if (this.pc.iceGatheringState === 'complete') return
    await new Promise<void>((resolve) => {
      const check = (): void => {
        if (this.pc.iceGatheringState === 'complete') finish()
      }
      const finish = (): void => {
        clearTimeout(timer)
        this.pc.removeEventListener('icegatheringstatechange', check)
        resolve()
      }
      const timer = setTimeout(finish, maxMs)
      this.pc.addEventListener('icegatheringstatechange', check)
    })
  }

  /**
   * The local SDP after bounded gathering. Non-trickle: FreeSWITCH needs the candidates in the offer. When gathering ended with none
   * (Android's network list was not ready), an offer is restarted (ICE restart) up to gatherRetries times; an answer cannot be.
   */
  async gathered(maxMs: number): Promise<string> {
    await this.gatheringEnded(maxMs)
    await this.lateCandidates(Math.min(maxMs, this.o.lateCandidateMs ?? 500))
    for (let tries = this.o.gatherRetries ?? 3; tries > 0 && !this.closed; tries--) {
      const sdp = this.pc.localDescription?.sdp ?? ''
      if (sdp.includes('a=candidate:') || !(this.pc.signalingState === 'have-local-offer')) break
      await new Promise<void>((resolve) => setTimeout(resolve, Math.max(this.settleMs(), 50)))
      const offer = await this.pc.createOffer({ iceRestart: true })
      await this.pc.setLocalDescription(offer)
      await this.gatheringEnded(maxMs)
      await this.lateCandidates(Math.min(maxMs, this.o.lateCandidateMs ?? 500))
    }
    return this.pc.localDescription?.sdp ?? ''
  }

  /** Polls the local description until it carries a candidate, the peer closes or `ms` pass; returns at once when it already has one. */
  private async lateCandidates(ms: number): Promise<void> {
    const end = Date.now() + ms
    while (!this.closed && Date.now() < end && !(this.pc.localDescription?.sdp ?? '').includes('a=candidate:')) {
      await new Promise<void>((resolve) => setTimeout(resolve, 25))
    }
  }

  /** Every transceiver is audio, so hold changes them all. Without the microphone nothing is sent either way. */
  setDirection(d: Direction): void {
    const direction = !this.receiveOnly ? d : d === 'sendrecv' ? 'recvonly' : 'inactive'
    for (const t of this.pc.getTransceivers()) t.direction = direction
  }

  setMuted(m: boolean): void {
    this.muted = m
    if (this.track !== undefined) this.track.enabled = !m
  }

  /** react-native-webrtc has no RTCDTMFSender: false unless the sender has one, and the engine then sends the gateway's `dtmf` message. */
  insertDTMF(digits: string): boolean {
    const dtmf = this.sender?.dtmf
    if (dtmf == null || typeof dtmf.insertDTMF !== 'function' || dtmf.canInsertDTMF === false) return false
    dtmf.insertDTMF(digits, 100, 70)
    return true
  }

  onState(cb: (s: PeerState) => void): void {
    this.pc.oniceconnectionstatechange = () => cb(STATES[this.pc.iceConnectionState] ?? 'new')
  }

  async candidateTypes(): Promise<string> {
    const n = { host: 0, srflx: 0, relay: 0 }
    const stats = await this.pc.getStats()
    stats.forEach((s) => {
      if (s.type === 'local-candidate' && (s.candidateType === 'host' || s.candidateType === 'srflx' || s.candidateType === 'relay')) n[s.candidateType]++
    })
    return `host=${n.host} srflx=${n.srflx} relay=${n.relay}`
  }

  close(): void {
    this.closed = true
    if (this.stream !== undefined) releaseStream(this.stream)
    else this.track?.stop()
    this.pc.close()
  }
}

/** Stops every track and frees the native stream; neither failing leaves the microphone captured on purpose. */
function releaseStream(stream: WebRtcStream): void {
  for (const t of stream.getTracks()) {
    try {
      t.stop()
    } catch {
      // a track that will not stop is released with the stream below
    }
  }
  try {
    stream.release?.()
  } catch {
    // nothing more to do
  }
}

/** The app's media over react-native-webrtc (src/media/webrtc.ts loads the real one). */
export function rnMedia(options: RnMediaOptions): MediaAdapter {
  return {
    microphone: async (): Promise<Permission> => {
      try {
        const r = await options.webrtc.permissions?.query({ name: 'microphone' })
        return r === 'granted' ? 'granted' : r === 'denied' ? 'denied' : 'prompt'
      } catch {
        return 'prompt' // cannot say: asking will tell
      }
    },
    peers: { create: (iceServers) => new RnPeer(options, iceServers) },
  }
}
