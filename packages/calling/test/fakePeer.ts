// A Peer and MediaAdapter that log what the engine asks of them (docs/A1-PLAN.md §11.1 test fakes). SDP is canned; a test can make any
// operation fail, the way a denied microphone or an SDP the browser cannot take would.
import type { MediaAdapter, OfferOptions, Peer, PeerFactory, PeerState, Permission } from '../src/core/media/adapter'
import type { IceServer } from '../src/core/protocol/messages'

/** `microphone` fails an offer or answer that needs the microphone, the way a refused one does (an offer without it never asks). */
type Step = 'microphone' | 'offer' | 'answer' | 'remote' | 'gather'

export class FakePeer implements Peer {
  readonly log: string[] = []
  readonly ice: IceServer[]
  /** Errors to throw, by operation. */
  fail: Partial<Record<Step, unknown>> = {}
  dtmf = true
  closed = false
  /** It offered without the microphone (OfferOptions), so it never asks for it again. */
  receiveOnly = false
  /** What it calls its SDP: a canned word for the engine's tests; e2e.gateway.test.ts sets one the real gateway takes. */
  sdp: (kind: 'offer' | 'answer', n: number) => string = (kind, n) => `v=0 ${kind} ${n}`
  private state: ((s: PeerState) => void) | undefined
  private local = ''
  private n = 0

  constructor(ice: IceServer[]) {
    this.ice = ice
  }

  private check(s: Step): void {
    if (this.fail[s] !== undefined) throw this.fail[s]
  }

  async createOffer(o?: OfferOptions): Promise<string> {
    this.log.push(`offer${o?.iceRestart ? ':restart' : ''}${o?.microphone === false ? ':no_microphone' : ''}`)
    if (o?.microphone === false) this.receiveOnly = true
    else if (!this.receiveOnly) this.check('microphone')
    this.check('offer')
    this.local = this.sdp('offer', ++this.n)
    return this.local
  }

  async createAnswer(): Promise<string> {
    this.log.push('answer')
    if (!this.receiveOnly) this.check('microphone')
    this.check('answer')
    this.local = this.sdp('answer', ++this.n)
    return this.local
  }

  async setRemote(type: 'offer' | 'pranswer' | 'answer', sdp: string): Promise<void> {
    this.log.push(`remote:${type}:${sdp}`)
    this.check('remote')
  }

  async gathered(maxMs: number): Promise<string> {
    this.log.push(`gathered:${maxMs}`)
    this.check('gather')
    return this.local
  }

  setDirection(d: 'sendrecv' | 'sendonly'): void {
    this.log.push(`direction:${d}`)
  }

  setMuted(m: boolean): void {
    this.log.push(`muted:${String(m)}`)
  }

  insertDTMF(digits: string): boolean {
    this.log.push(`dtmf:${digits}`)
    return this.dtmf
  }

  onState(cb: (s: PeerState) => void): void {
    this.state = cb
  }

  /** The ICE connection state changes. */
  emit(s: PeerState): void {
    this.state?.(s)
  }

  async candidateTypes(): Promise<string> {
    return 'host=1 srflx=0 relay=0'
  }

  close(): void {
    this.log.push('close')
    this.closed = true
  }
}

export class FakeMedia implements MediaAdapter {
  readonly made: FakePeer[] = []
  permission: Permission = 'granted'
  /** Set up each new peer (to make it fail, say). */
  prepare: ((p: FakePeer) => void) | undefined
  /** Throw from create() instead (a platform without WebRTC). */
  broken = false

  readonly peers: PeerFactory = {
    create: (ice) => {
      if (this.broken) throw Object.assign(new Error('no WebRTC'), { what: 'webrtc' })
      const p = new FakePeer(ice)
      this.prepare?.(p)
      this.made.push(p)
      return p
    },
  }

  async microphone(): Promise<Permission> {
    return this.permission
  }

  get last(): FakePeer {
    const p = this.made.at(-1)
    if (p === undefined) throw new Error('no peer')
    return p
  }
}
