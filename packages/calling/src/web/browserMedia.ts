// The MediaAdapter over the browser's WebRTC (docs/A1-PLAN.md §11.2): RTCPeerConnection for the call, getUserMedia for the microphone,
// RTCDTMFSender for RFC 4733 digits. Audio only. Non-trickle: an offer or answer is read after bounded gathering (Guard's gathered()).
// Electron (A2) reuses it. Everything the browser provides can be injected, so it is tested in Node with fakes (test/web/browserMedia.test.ts).

import type { Direction, MediaAdapter, OfferOptions, Peer, PeerState, Permission } from '../core/media/adapter'
import type { IceServer } from '../core/protocol/messages'

export interface BrowserMediaOptions {
  RTCPeerConnection?: typeof RTCPeerConnection
  mediaDevices?: Pick<MediaDevices, 'getUserMedia'>
  permissions?: Pick<Permissions, 'query'>
  /** Plays the far end's audio; returns a function that stops it. The default plays it through an <audio> element. */
  play?: (stream: MediaStream) => () => void
  /** Builds a MediaStream for a track that came without one (the default is the browser's MediaStream). */
  stream?: (track: MediaStreamTrack) => MediaStream
}

/** A failure the engine reports by name (media_failed's `what`). */
export class MediaFailure extends Error {
  override readonly name = 'MediaFailure'
  readonly what: string
  constructor(what: string, message: string) {
    super(message)
    this.what = what
  }
}

/** Voice processing on: echo cancellation matters for a softphone on laptop speakers. */
export const AUDIO: MediaTrackConstraints = { echoCancellation: true, noiseSuppression: true, autoGainControl: true }

function playThroughAudioElement(stream: MediaStream): () => void {
  const audio = new Audio()
  audio.autoplay = true
  audio.srcObject = stream
  void audio.play().catch(() => undefined) // autoplay rules: the user's click on Call or Answer allows it
  return () => {
    audio.pause()
    audio.srcObject = null
  }
}

const STATES: Record<RTCIceConnectionState, PeerState> = {
  new: 'new', checking: 'checking', connected: 'connected', completed: 'connected', disconnected: 'disconnected', failed: 'failed', closed: 'closed',
}

class BrowserPeer implements Peer {
  private readonly pc: RTCPeerConnection
  private readonly o: Required<BrowserMediaOptions>
  private mic: Promise<void> | undefined
  private track: MediaStreamTrack | undefined
  private sender: RTCRtpSender | undefined
  private muted = false
  private closed = false
  /** An emergency call's peer that went on without the microphone (createOffer's `microphone: false`): it receives audio only. */
  private receiveOnly = false
  private stopPlaying: (() => void) | undefined

  constructor(o: Required<BrowserMediaOptions>, iceServers: IceServer[]) {
    this.o = o
    // 'balanced', not 'max-bundle': FreeSWITCH's WebRTC answer carries no a=mid, and with max-bundle Chrome takes the BUNDLE group as
    // established by the offer and refuses that answer ("cannot remove m= section with mid='0' from already-established BUNDLE
    // group"; L1 on CT 610, 2026-12-12). One audio m= section, so bundling changes nothing on the wire.
    this.pc = new o.RTCPeerConnection({ iceServers, bundlePolicy: 'balanced', rtcpMuxPolicy: 'require' })
    this.pc.ontrack = (e: RTCTrackEvent) => {
      this.stopPlaying?.()
      this.stopPlaying = o.play(e.streams[0] ?? o.stream(e.track))
    }
  }

  /** The microphone, asked for once, when the first offer or answer needs it; its track joins the call (an offer's audio m-line if any). */
  private microphone(): Promise<void> {
    this.mic ??= this.o.mediaDevices.getUserMedia({ audio: AUDIO, video: false }).then(
      (stream) => this.use(stream),
      (err: unknown) => {
        throw new MediaFailure('microphone', err instanceof Error ? err.name : 'getUserMedia failed')
      },
    )
    return this.mic
  }

  /**
   * The granted stream's first audio track joins the call. When the call ended while the browser asked (the user allowed the microphone
   * after the desk phone answered, say), or the connection will not take the track, every track of the stream is stopped at once: the
   * microphone is never left captured by a call that is gone.
   */
  private use(stream: MediaStream): void {
    const release = (what: string, message: string): MediaFailure => {
      for (const t of stream.getTracks()) t.stop()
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
  }

  /** Receives audio only, from here on: an emergency call whose microphone could not be had (OfferOptions). */
  private withoutMicrophone(): void {
    this.receiveOnly = true
    if (this.pc.getTransceivers().length === 0) this.pc.addTransceiver('audio', { direction: 'recvonly' })
  }

  async createOffer(o?: OfferOptions): Promise<string> {
    if (o?.microphone === false) this.withoutMicrophone()
    else if (!this.receiveOnly) await this.microphone()
    const offer = await this.pc.createOffer({ iceRestart: o?.iceRestart === true })
    await this.pc.setLocalDescription(offer)
    return offer.sdp ?? ''
  }

  async createAnswer(): Promise<string> {
    if (!this.receiveOnly) await this.microphone()
    const answer = await this.pc.createAnswer()
    await this.pc.setLocalDescription(answer)
    return answer.sdp ?? ''
  }

  async setRemote(type: 'offer' | 'pranswer' | 'answer', sdp: string): Promise<void> {
    await this.pc.setRemoteDescription({ type, sdp })
  }

  async gathered(maxMs: number): Promise<string> {
    if (this.pc.iceGatheringState !== 'complete') {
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
    return this.pc.localDescription?.sdp ?? ''
  }

  /** Every transceiver is audio (the device never offers video), so hold changes them all. Without the microphone nothing is sent either way. */
  setDirection(d: Direction): void {
    const direction: RTCRtpTransceiverDirection = !this.receiveOnly ? d : d === 'sendrecv' ? 'recvonly' : 'inactive'
    for (const t of this.pc.getTransceivers()) t.direction = direction
  }

  setMuted(m: boolean): void {
    this.muted = m
    if (this.track !== undefined) this.track.enabled = !m
  }

  insertDTMF(digits: string): boolean {
    const dtmf = this.sender?.dtmf
    if (dtmf == null || dtmf.canInsertDTMF === false) return false
    dtmf.insertDTMF(digits, 100, 70)
    return true
  }

  onState(cb: (s: PeerState) => void): void {
    this.pc.oniceconnectionstatechange = () => cb(STATES[this.pc.iceConnectionState])
  }

  async candidateTypes(): Promise<string> {
    const n = { host: 0, srflx: 0, relay: 0 }
    const stats = await this.pc.getStats()
    stats.forEach((s: { type?: string; candidateType?: string }) => {
      if (s.type === 'local-candidate' && (s.candidateType === 'host' || s.candidateType === 'srflx' || s.candidateType === 'relay')) n[s.candidateType]++
    })
    return `host=${n.host} srflx=${n.srflx} relay=${n.relay}`
  }

  close(): void {
    this.closed = true
    this.track?.stop()
    this.stopPlaying?.()
    this.pc.close()
  }
}

/** The browser's media. Defaults are the page's own WebRTC, microphone and permissions. */
export function browserMedia(options: BrowserMediaOptions = {}): MediaAdapter {
  const o: Required<BrowserMediaOptions> = {
    RTCPeerConnection: options.RTCPeerConnection ?? globalThis.RTCPeerConnection,
    mediaDevices: options.mediaDevices ?? globalThis.navigator?.mediaDevices,
    permissions: options.permissions ?? globalThis.navigator?.permissions,
    play: options.play ?? playThroughAudioElement,
    stream: options.stream ?? ((track) => new MediaStream([track])),
  }
  return {
    microphone: async (): Promise<Permission> => {
      try {
        return (await o.permissions.query({ name: 'microphone' as PermissionName })).state
      } catch {
        return 'prompt' // a browser that cannot say (Firefox before 131): asking will tell
      }
    },
    peers: { create: (iceServers) => new BrowserPeer(o, iceServers) },
  }
}
