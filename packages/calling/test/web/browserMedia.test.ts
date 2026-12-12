// src/web/browserMedia.ts over fakes of RTCPeerConnection, getUserMedia and the Permissions API (Node has no WebRTC): what it asks of the
// browser for each Peer operation, and how it reports a microphone that is refused.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AUDIO, MediaFailure, browserMedia } from '../../src/web/browserMedia'
import type { BrowserMediaOptions } from '../../src/web/browserMedia'

class FakeSender {
  track: unknown = null
  dtmf: { canInsertDTMF?: boolean; tones: [string, number, number][]; insertDTMF(d: string, dur: number, gap: number): void } | null = {
    tones: [],
    insertDTMF(d, dur, gap) { this.tones.push([d, dur, gap]) },
  }
}

interface Transceiver { direction: string; sender: FakeSender; receiver: { track: { kind: string } } }

class FakePc {
  static made: FakePc[] = []
  readonly config: RTCConfiguration
  iceGatheringState = 'new'
  iceConnectionState = 'new'
  localDescription: { type: string; sdp: string } | null = null
  readonly remote: { type: string; sdp: string }[] = []
  readonly transceivers: Transceiver[] = []
  offerOptions: unknown
  ontrack: ((e: unknown) => void) | null = null
  oniceconnectionstatechange: (() => void) | null = null
  readonly listeners = new Map<string, Set<() => void>>()
  stats: object[] = []
  closed = false

  constructor(config: RTCConfiguration) {
    this.config = config
    FakePc.made.push(this)
  }

  async createOffer(o: unknown): Promise<{ type: string; sdp: string }> {
    this.offerOptions = o
    return { type: 'offer', sdp: 'v=0 offer' }
  }

  async createAnswer(): Promise<{ type: string; sdp?: string }> {
    return { type: 'answer', sdp: 'v=0 answer' }
  }

  async setLocalDescription(d: { type: string; sdp: string }): Promise<void> {
    this.localDescription = { type: d.type, sdp: d.sdp ? `${d.sdp} a=candidate` : '' }
  }

  async setRemoteDescription(d: { type: string; sdp: string }): Promise<void> {
    this.remote.push(d)
    if (d.type === 'offer') this.transceivers.push({ direction: 'recvonly', sender: new FakeSender(), receiver: { track: { kind: 'audio' } } })
  }

  addTransceiver(kind: string, init: { direction: string }): Transceiver {
    const t = { direction: init.direction, sender: new FakeSender(), receiver: { track: { kind } } }
    this.transceivers.push(t)
    return t
  }

  addTrack(track: unknown): FakeSender {
    if (this.closed) throw new DOMException('The RTCPeerConnection is closed.', 'InvalidStateError')
    let t = this.transceivers.find((x) => x.sender.track === null)
    if (t === undefined) {
      t = { direction: 'sendrecv', sender: new FakeSender(), receiver: { track: { kind: 'audio' } } }
      this.transceivers.push(t)
    }
    t.sender.track = track
    t.direction = 'sendrecv'
    return t.sender
  }

  getTransceivers(): Transceiver[] {
    return this.transceivers
  }

  addEventListener(type: string, f: () => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)?.add(f)
  }

  removeEventListener(type: string, f: () => void): void {
    this.listeners.get(type)?.delete(f)
  }

  fire(type: string): void {
    for (const f of [...(this.listeners.get(type) ?? [])]) f()
  }

  async getStats(): Promise<Map<string, object>> {
    return new Map(this.stats.map((s, i) => [String(i), s]))
  }

  close(): void {
    this.closed = true
  }
}

class FakeTrack {
  enabled = true
  stopped = false
  readonly kind = 'audio'
  stop(): void {
    this.stopped = true
  }
}

const ICE = [{ urls: ['stun:10.10.0.60:3478'] }]

/** A granted stream: its audio track (or none), and any other tracks it holds. */
const streamOf = (track: FakeTrack | null, others: FakeTrack[] = []): MediaStream =>
  ({ getAudioTracks: () => (track === null ? [] : [track]), getTracks: () => [...(track === null ? [] : [track]), ...others] }) as unknown as MediaStream

function setup(over: Partial<BrowserMediaOptions> & { track?: FakeTrack | null; deny?: unknown; others?: FakeTrack[]; grant?: Promise<void> } = {}) {
  FakePc.made = []
  const track = over.track === undefined ? new FakeTrack() : over.track
  const asked: unknown[] = []
  const played: { stream: unknown; stopped: boolean }[] = []
  const media = browserMedia({
    RTCPeerConnection: FakePc as unknown as typeof RTCPeerConnection,
    mediaDevices: {
      getUserMedia: async (c?: MediaStreamConstraints) => {
        asked.push(c)
        await over.grant // the user answering the browser's prompt
        if (over.deny !== undefined) throw over.deny
        return streamOf(track, over.others)
      },
    },
    permissions: { query: async () => ({ state: 'granted' }) as PermissionStatus },
    play: (stream) => {
      const p = { stream, stopped: false }
      played.push(p)
      return () => { p.stopped = true }
    },
    stream: (t) => ({ made: t }) as unknown as MediaStream,
    ...over,
  })
  const peer = media.peers.create(ICE)
  const pc = FakePc.made.at(-1) as FakePc
  return { media, peer, pc, track, asked, played }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('browserMedia', () => {
  it('makes an audio-only peer with the ICE servers, bundled', () => {
    const { pc } = setup()
    expect(pc.config).toEqual({ iceServers: ICE, bundlePolicy: 'max-bundle', rtcpMuxPolicy: 'require' })
  })

  it('an offer asks for the microphone once, sends its track, and is set as the local description', async () => {
    const { peer, pc, asked, track } = setup()
    expect(await peer.createOffer()).toBe('v=0 offer')
    expect(asked).toEqual([{ audio: AUDIO, video: false }])
    expect(pc.transceivers.map((t) => [t.direction, t.sender.track])).toEqual([['sendrecv', track]])
    expect(pc.localDescription?.type).toBe('offer')
    await peer.createOffer({ iceRestart: true })
    expect(pc.offerOptions).toEqual({ iceRestart: true })
    expect(asked).toHaveLength(1)
  })

  it("an answer reuses the offer's audio transceiver", async () => {
    const { peer, pc } = setup()
    await peer.setRemote('offer', 'v=0 caller')
    expect(await peer.createAnswer()).toBe('v=0 answer')
    expect(pc.remote).toEqual([{ type: 'offer', sdp: 'v=0 caller' }])
    expect(pc.transceivers).toHaveLength(1)
    expect(pc.transceivers[0]?.direction).toBe('sendrecv')
    await peer.setRemote('pranswer', 'v=0 early')
    await peer.setRemote('answer', 'v=0 final')
    expect(pc.remote.map((r) => r.type)).toEqual(['offer', 'pranswer', 'answer'])
  })

  it('an SDP the browser left out reads as empty', async () => {
    const { peer, pc } = setup()
    pc.createAnswer = async () => ({ type: 'answer' })
    pc.createOffer = async () => ({ type: 'offer' }) as { type: string; sdp: string }
    expect(await peer.createAnswer()).toBe('')
    expect(await peer.createOffer()).toBe('')
    pc.localDescription = null
    pc.iceGatheringState = 'complete'
    expect(await peer.gathered(10)).toBe('')
  })

  it('a refused microphone is a MediaFailure named microphone', async () => {
    const denied = setup({ deny: new DOMException('Permission denied', 'NotAllowedError') })
    const e = await denied.peer.createOffer().catch((x: unknown) => x)
    expect(e).toBeInstanceOf(MediaFailure)
    expect([(e as MediaFailure).what, (e as MediaFailure).message]).toEqual(['microphone', 'NotAllowedError'])
    const odd = setup({ deny: 'no' })
    expect(((await odd.peer.createAnswer().catch((x: unknown) => x)) as MediaFailure).message).toBe('getUserMedia failed')
    const other = new FakeTrack()
    const none = setup({ track: null, others: [other] })
    expect(((await none.peer.createOffer().catch((x: unknown) => x)) as MediaFailure).message).toBe('no microphone track')
    expect(other.stopped).toBe(true)
  })

  it('a microphone granted after the call ended is stopped at once, never left captured', async () => {
    let allow = (): void => undefined
    const { peer, track, pc } = setup({ grant: new Promise<void>((resolve) => { allow = resolve }) })
    const answering = peer.createAnswer().catch((x: unknown) => x)
    peer.close() // the desk phone answered while the browser's prompt was up
    allow()
    const e = (await answering) as MediaFailure
    expect([e.what, (track as FakeTrack).stopped, pc.transceivers.length]).toEqual(['closed', true, 0])
  })

  it('a track the connection will not take is stopped, and the failure names the microphone', async () => {
    const { peer, pc, track } = setup()
    pc.closed = true // closed under it (addTrack throws InvalidStateError)
    const e = (await peer.createOffer().catch((x: unknown) => x)) as MediaFailure
    expect([e.what, e.message, (track as FakeTrack).stopped]).toEqual(['microphone', 'InvalidStateError', true])
    const odd = setup()
    odd.pc.addTrack = () => { throw 'no' }
    expect(((await odd.peer.createOffer().catch((x: unknown) => x)) as MediaFailure).message).toBe('addTrack failed')
  })

  it('an offer without the microphone receives audio only, and never asks for it again', async () => {
    const { peer, pc, asked } = setup({ deny: new DOMException('Permission denied', 'NotAllowedError') })
    expect(((await peer.createOffer().catch((x: unknown) => x)) as MediaFailure).what).toBe('microphone')
    expect(await peer.createOffer({ microphone: false })).toBe('v=0 offer')
    expect(pc.transceivers.map((t) => [t.direction, t.sender.track])).toEqual([['recvonly', null]])
    await peer.createOffer({ iceRestart: true })
    await peer.createOffer({ microphone: false }) // one audio transceiver, however often
    expect(pc.transceivers).toHaveLength(1)
    expect(asked).toHaveLength(1)
    peer.setDirection('sendonly')
    expect(pc.transceivers[0]?.direction).toBe('inactive')
    peer.setDirection('sendrecv')
    expect(pc.transceivers[0]?.direction).toBe('recvonly')
    expect(await peer.createAnswer()).toBe('v=0 answer')
    expect(asked).toHaveLength(1)
  })

  it('gathered: at once when complete, on the change to complete, or after maxMs', async () => {
    const { peer, pc } = setup()
    await peer.createOffer()
    pc.iceGatheringState = 'complete'
    expect(await peer.gathered(5000)).toBe('v=0 offer a=candidate')
    pc.iceGatheringState = 'gathering'
    const p = peer.gathered(5000)
    pc.fire('icegatheringstatechange')
    pc.iceGatheringState = 'complete'
    pc.fire('icegatheringstatechange')
    expect(await p).toBe('v=0 offer a=candidate')
    expect(pc.listeners.get('icegatheringstatechange')?.size).toBe(0)
    pc.iceGatheringState = 'gathering'
    const started = Date.now()
    expect(await peer.gathered(20)).toBe('v=0 offer a=candidate')
    expect(Date.now() - started).toBeGreaterThanOrEqual(15)
    expect(pc.listeners.get('icegatheringstatechange')?.size).toBe(0)
  })

  it('hold changes every transceiver; mute disables the track, before or after it exists', async () => {
    const { peer, pc, track } = setup()
    peer.setMuted(true)
    await peer.createOffer()
    expect((track as FakeTrack).enabled).toBe(false)
    peer.setMuted(false)
    expect((track as FakeTrack).enabled).toBe(true)
    peer.setDirection('sendonly')
    expect(pc.transceivers.map((t) => t.direction)).toEqual(['sendonly'])
  })

  it('DTMF goes in the media when the sender can, and says so when it cannot', async () => {
    const { peer, pc } = setup()
    expect(peer.insertDTMF('1')).toBe(false)
    await peer.createOffer()
    const sender = pc.transceivers[0]?.sender as FakeSender
    expect(peer.insertDTMF('12#')).toBe(true)
    expect(sender.dtmf?.tones).toEqual([['12#', 100, 70]])
    ;(sender.dtmf as { canInsertDTMF?: boolean }).canInsertDTMF = false
    expect(peer.insertDTMF('3')).toBe(false)
    sender.dtmf = null
    expect(peer.insertDTMF('3')).toBe(false)
  })

  it('reports ICE states, with completed as connected', () => {
    const { peer, pc } = setup()
    const seen: string[] = []
    peer.onState((s) => seen.push(s))
    for (const s of ['checking', 'connected', 'completed', 'disconnected', 'failed', 'closed', 'new']) {
      pc.iceConnectionState = s
      pc.oniceconnectionstatechange?.()
    }
    expect(seen).toEqual(['checking', 'connected', 'connected', 'disconnected', 'failed', 'closed', 'new'])
  })

  it('counts candidate types, never addresses', async () => {
    const { peer, pc } = setup()
    pc.stats = [
      { type: 'local-candidate', candidateType: 'host', address: '192.168.1.20' }, { type: 'local-candidate', candidateType: 'host' },
      { type: 'local-candidate', candidateType: 'srflx' }, { type: 'local-candidate', candidateType: 'relay' },
      { type: 'local-candidate', candidateType: 'prflx' }, { type: 'remote-candidate', candidateType: 'host' }, { type: 'transport' },
    ]
    expect(await peer.candidateTypes()).toBe('host=2 srflx=1 relay=1')
  })

  it("plays the far end's audio, replaces it on a new track, and stops it all on close", async () => {
    const { peer, pc, played, track } = setup()
    await peer.createOffer()
    pc.ontrack?.({ streams: ['stream-1'], track: 't1' })
    pc.ontrack?.({ streams: [], track: 't2' })
    expect(played.map((p) => [p.stream, p.stopped])).toEqual([['stream-1', true], [{ made: 't2' }, false]])
    peer.close()
    expect([played[1]?.stopped, (track as FakeTrack).stopped, pc.closed]).toEqual([true, true, true])
  })

  it('closing before the microphone was asked for only closes the connection', () => {
    const { peer, pc } = setup()
    peer.close()
    expect(pc.closed).toBe(true)
  })

  it('reports the microphone permission, or prompt when the browser cannot say', async () => {
    expect(await setup().media.microphone()).toBe('granted')
    const cannot = setup({ permissions: { query: () => Promise.reject(new TypeError('microphone is not a permission name')) } })
    expect(await cannot.media.microphone()).toBe('prompt')
  })

  it("uses the page's WebRTC, microphone, permissions, audio element and MediaStream by default", async () => {
    const audios: { srcObject: unknown; autoplay: boolean; paused: boolean }[] = []
    vi.stubGlobal('RTCPeerConnection', FakePc)
    vi.stubGlobal('Audio', class {
      srcObject: unknown = null
      autoplay = false
      paused = false
      constructor() { audios.push(this) }
      play(): Promise<void> { return Promise.reject(new Error('autoplay blocked')) }
      pause(): void { this.paused = true }
    })
    vi.stubGlobal('MediaStream', class { readonly tracks: unknown[]; constructor(t: unknown[]) { this.tracks = t } })
    FakePc.made = []
    const media = browserMedia()
    expect(await media.microphone()).toBe('prompt') // Node has a navigator, but no Permissions API
    const peer = media.peers.create(ICE)
    const pc = FakePc.made.at(-1) as FakePc
    pc.ontrack?.({ streams: [], track: 't' })
    await Promise.resolve()
    expect(audios.map((a) => [a.autoplay, (a.srcObject as { tracks: unknown[] }).tracks])).toEqual([[true, ['t']]])
    peer.close()
    expect([audios[0]?.paused, audios[0]?.srcObject]).toEqual([true, null])
  })
})
