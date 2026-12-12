// What the calling engine needs from a platform (docs/A1-PLAN.md §11.2): a peer connection, the microphone and a clock. The browser fills
// these with RTCPeerConnection and getUserMedia (src/web/browserMedia.ts) and Electron (A2) reuses that; react-native-webrtc (A3) fills the
// same interfaces. Nothing here names a DOM type.

import type { IceServer } from '../protocol/messages'

export type PeerState = 'new' | 'checking' | 'connected' | 'disconnected' | 'failed' | 'closed'
export type Direction = 'sendrecv' | 'sendonly'
export interface OfferOptions { iceRestart?: boolean; microphone?: false }

/** One call's media. SDP is non-trickle (contract/calling/v1 §6.1): offers and answers are read after bounded gathering. */
export interface Peer {
  /**
   * Makes an offer and sets it as the local description. Its SDP is read with gathered(). `microphone: false` offers without the
   * microphone, to receive audio only: an emergency call goes on when the microphone is refused, missing or busy (the PSAP still gets the
   * call-back number and the site's address, and the caller hears the PSAP). Later offers on that peer do not ask for it again.
   */
  createOffer(o?: OfferOptions): Promise<string>
  /** Makes an answer to the remote offer and sets it as the local description. A peer that offered without the microphone answers without it. */
  createAnswer(): Promise<string>
  /**
   * Sets the remote description. `pranswer` is early media (a 183's SDP), which the 200's `answer` then replaces: WebRTC takes a second
   * remote description after a pranswer, never after an answer.
   */
  setRemote(type: 'offer' | 'pranswer' | 'answer', sdp: string): Promise<void>
  /** The local SDP after ICE gathering completes or `maxMs` passes, whichever is first (Guard's gathered()). */
  gathered(maxMs: number): Promise<string>
  /**
   * Hold: `sendonly` (the far end hears hold music from FreeSWITCH); `sendrecv` resumes. Takes effect with the next offer. A peer without
   * the microphone holds as `inactive` and resumes as `recvonly`.
   */
  setDirection(d: Direction): void
  /** Mute is local: the microphone track is disabled, and nothing is signaled. */
  setMuted(m: boolean): void
  /** RFC 4733 in the media (RTCDTMFSender). False when the platform cannot, so the engine sends the `dtmf` message instead. */
  insertDTMF(digits: string): boolean
  onState(cb: (s: PeerState) => void): void
  /** Candidate types only, never addresses: "host=1 srflx=1 relay=0" (for diagnostics). */
  candidateTypes(): Promise<string>
  close(): void
}

export interface PeerFactory {
  create(iceServers: IceServer[]): Peer
}

export type Permission = 'granted' | 'denied' | 'prompt'

export interface MediaAdapter {
  /** The microphone permission as the platform reports it, without asking (asking happens when a call needs it). */
  microphone(): Promise<Permission>
  peers: PeerFactory
}

/** Time, injected so the engine and client run under a fake clock in tests. */
export interface Clock {
  now(): number
  setTimeout(f: () => void, ms: number): unknown
  clearTimeout(h: unknown): void
  /** In [0, 1): reconnect jitter. */
  random(): number
}
