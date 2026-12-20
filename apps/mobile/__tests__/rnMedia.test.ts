// src/media/rnMedia.ts over fakes of react-native-webrtc: what it asks of the platform for each Peer operation, the settings learned on
// staging (bundlePolicy 'balanced'), the error names the engine reads, and a microphone that is refused or released.

import { AUDIO, MediaFailure, rnMedia } from '../src/media/rnMedia'
import type { WebRtcApi, WebRtcPc, WebRtcStream, WebRtcTrack } from '../src/media/rnMedia'

class FakeTrack implements WebRtcTrack {
  enabled = true
  stopped = false
  stop(): void {
    this.stopped = true
  }
}

class FakeStream implements WebRtcStream {
  released = false
  readonly track = new FakeTrack()
  constructor(private readonly audio = true) {}
  getTracks(): WebRtcTrack[] {
    return [this.track]
  }
  getAudioTracks(): WebRtcTrack[] {
    return this.audio ? [this.track] : []
  }
  release(): void {
    this.released = true
  }
}

class FakePc implements WebRtcPc {
  static made: FakePc[] = []
  iceGatheringState = 'new'
  signalingState: string | undefined
  iceConnectionState = 'new'
  localDescription: { sdp?: string } | null = null
  oniceconnectionstatechange: (() => void) | null = null
  ontrack: ((e: unknown) => void) | null = null
  readonly listeners = new Map<string, Set<() => void>>()
  readonly transceivers: Array<{ direction: string }> = []
  readonly added: unknown[] = []
  offerOptions: unknown
  remote: Array<{ type: string; sdp: string }> = []
  stats: Array<{ type?: string; candidateType?: string }> = []
  dtmf: { insertDTMF(t: string, d?: number, g?: number): void; canInsertDTMF?: boolean } | null | undefined
  tones: Array<[string, number | undefined, number | undefined]> = []
  closed = false
  addTrackFails = false

  constructor(readonly config: Record<string, unknown>) {
    FakePc.made.push(this)
  }
  addEventListener(type: string, l: () => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)?.add(l)
  }
  removeEventListener(type: string, l: () => void): void {
    this.listeners.get(type)?.delete(l)
  }
  fire(type: string): void {
    for (const l of [...(this.listeners.get(type) ?? [])]) l()
  }
  async createOffer(o?: Record<string, unknown>): Promise<{ type: string; sdp?: string }> {
    this.offerOptions = o
    return { type: 'offer', sdp: 'v=0 offer' }
  }
  async createAnswer(): Promise<{ type: string; sdp?: string }> {
    return { type: 'answer', sdp: 'v=0 answer' }
  }
  async setLocalDescription(d: { type: string; sdp?: string }): Promise<void> {
    this.localDescription = { sdp: `${d.sdp} a=candidate:1` }
  }
  async setRemoteDescription(d: { type: string; sdp: string }): Promise<void> {
    this.remote.push(d)
    if (d.type === 'offer') this.transceivers.push({ direction: 'recvonly' })
  }
  addTrack(track: WebRtcTrack): { dtmf?: FakePc['dtmf'] } {
    if (this.addTrackFails) throw Object.assign(new Error('closed'), { name: 'InvalidStateError' })
    this.added.push(track)
    if (this.transceivers.length === 0) this.transceivers.push({ direction: 'sendrecv' })
    return { dtmf: this.dtmf }
  }
  addTransceiver(kind: 'audio', init: { direction: string }): unknown {
    this.transceivers.push({ direction: init.direction })
    return kind
  }
  getTransceivers(): Array<{ direction: string }> {
    return this.transceivers
  }
  async getStats(): Promise<{ forEach(cb: (r: { type?: string; candidateType?: string }) => void): void }> {
    return { forEach: (cb) => this.stats.forEach(cb) }
  }
  close(): void {
    this.closed = true
  }
}

interface Rig {
  api: WebRtcApi
  asked: Array<Record<string, unknown>>
  streams: FakeStream[]
  queried: string[]
}

function rig(options: { getUserMedia?: () => Promise<WebRtcStream>; permission?: unknown | Error } = {}): Rig {
  FakePc.made = []
  const r: Rig = { asked: [], streams: [], queried: [], api: undefined as never }
  r.api = {
    RTCPeerConnection: FakePc,
    mediaDevices: {
      getUserMedia: async (c) => {
        r.asked.push(c)
        if (options.getUserMedia !== undefined) return options.getUserMedia()
        const s = new FakeStream()
        r.streams.push(s)
        return s
      },
    },
    permissions: {
      query: async (d) => {
        r.queried.push(d.name)
        if (options.permission instanceof Error) throw options.permission
        return options.permission ?? 'granted'
      },
    },
  }
  return r
}

const pc = (): FakePc => FakePc.made[FakePc.made.length - 1] as FakePc

describe('rnMedia', () => {
  test('microphone() reports the permission without asking for the microphone', async () => {
    const r = rig({ permission: 'granted' })
    expect(await rnMedia({ webrtc: r.api, networkSettleMs: 0 }).microphone()).toBe('granted')
    expect(r.queried).toEqual(['microphone'])
    expect(r.asked).toEqual([])
    expect(await rnMedia({ webrtc: rig({ permission: 'prompt' }).api }).microphone()).toBe('prompt')
    expect(await rnMedia({ webrtc: rig({ permission: 'denied' }).api }).microphone()).toBe('denied')
    expect(await rnMedia({ webrtc: rig({ permission: new Error('nope') }).api }).microphone()).toBe('prompt')
    expect(await rnMedia({ webrtc: { ...rig().api, permissions: undefined } }).microphone()).toBe('prompt')
  })

  test("the connection is made with the ICE servers, rtcpMux required and bundlePolicy 'balanced' (FreeSWITCH's answer has no a=mid)", () => {
    const r = rig()
    const ice = [{ urls: ['stun:s.example:3478'] }, { urls: ['turn:t.example:3478'], username: 'u', credential: 'c' }]
    rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create(ice)
    expect(pc().config).toEqual({ iceServers: ice, bundlePolicy: 'balanced', rtcpMuxPolicy: 'require' })
  })

  test('an offer asks for the microphone once (audio only, voice processing on), adds its track, and reads the SDP after gathering', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    expect(await peer.createOffer()).toBe('v=0 offer')
    expect(await peer.createOffer({ iceRestart: true })).toBe('v=0 offer')
    expect(r.asked).toEqual([{ audio: AUDIO, video: false }])
    expect(pc().added).toHaveLength(1)
    expect(pc().offerOptions).toEqual({ iceRestart: true })
    pc().iceGatheringState = 'complete'
    expect(await peer.gathered(2500)).toBe('v=0 offer a=candidate:1')
  })

  test('gathered() waits for the end of gathering, and gives up after maxMs', async () => {
    jest.useFakeTimers()
    try {
      const r = rig()
      const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
      await peer.createOffer()
      const done = peer.gathered(2500)
      pc().iceGatheringState = 'complete'
      pc().fire('icegatheringstatechange')
      await expect(done).resolves.toBe('v=0 offer a=candidate:1')
      expect(pc().listeners.get('icegatheringstatechange')?.size).toBe(0)
      pc().iceGatheringState = 'gathering'
      const late = peer.gathered(2500)
      await jest.advanceTimersByTimeAsync(2500)
      await expect(late).resolves.toBe('v=0 offer a=candidate:1')
    } finally {
      jest.useRealTimers()
    }
  })

  test('gathering that ends with no candidate (Android had not listed its networks yet) is restarted until an offer carries one', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.createOffer()
    const fake = pc()
    fake.signalingState = 'have-local-offer'
    fake.iceGatheringState = 'complete'
    fake.localDescription = { sdp: 'v=0 offer' } // what the phone produced: complete at once, no a=candidate line
    let restarts = 0
    fake.createOffer = async (o?: Record<string, unknown>) => {
      restarts += 1
      fake.offerOptions = o
      return { type: 'offer', sdp: 'v=0 offer' }
    }
    fake.setLocalDescription = async (d: { type: string; sdp?: string }) => {
      fake.localDescription = { sdp: restarts >= 2 ? `${d.sdp}\na=candidate:1 1 udp 1 172.25.4.61 5000 typ host` : (d.sdp ?? '') }
    }
    const sdp = await peer.gathered(50)
    expect(sdp).toContain('a=candidate:1')
    expect(restarts).toBe(2)
    expect(fake.offerOptions).toEqual({ iceRestart: true })
  })

  test('candidates that arrive just after gathering says complete are in the SDP, for an answer too (it cannot be restarted)', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.setRemote('offer', 'v=0 caller')
    await peer.createAnswer()
    const fake = pc()
    fake.signalingState = 'stable'
    fake.iceGatheringState = 'complete'
    fake.localDescription = { sdp: 'v=0 answer' }
    let restarts = 0
    fake.createOffer = async () => ({ type: 'offer', sdp: `v=0 offer ${(restarts += 1)}` })
    setTimeout(() => {
      fake.localDescription = { sdp: 'v=0 answer\na=candidate:1 1 udp 1 172.25.4.61 5000 typ host' }
    }, 60)
    const sdp = await peer.gathered(1000)
    expect(sdp).toContain('a=candidate:1')
    expect(restarts).toBe(0)
  })

  test('an SDP that already has a candidate is returned without waiting', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.createOffer()
    const fake = pc()
    fake.iceGatheringState = 'complete'
    fake.localDescription = { sdp: 'v=0 offer\na=candidate:1 1 udp 1 172.25.4.61 5000 typ host' }
    const t0 = Date.now()
    await peer.gathered(1000)
    expect(Date.now() - t0).toBeLessThan(20)
  })

  test('an offer that never gets a candidate is sent after gatherRetries restarts, and an answer is never restarted', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0, gatherRetries: 2 }).peers.create([])
    await peer.createOffer()
    const fake = pc()
    fake.signalingState = 'have-local-offer'
    fake.iceGatheringState = 'complete'
    fake.localDescription = { sdp: 'v=0 offer' }
    let restarts = 0
    fake.createOffer = async () => ({ type: 'offer', sdp: `v=0 offer ${(restarts += 1)}` })
    fake.setLocalDescription = async (d: { type: string; sdp?: string }) => {
      fake.localDescription = { sdp: d.sdp ?? '' }
    }
    expect(await peer.gathered(50)).toBe('v=0 offer 2')
    expect(restarts).toBe(2)
    // an answer's peer is in 'stable' once answered: nothing to restart
    fake.signalingState = 'stable'
    restarts = 0
    await peer.gathered(50)
    expect(restarts).toBe(0)
  })

  test('the peer waits for the platform to list its networks before it sets the local description', async () => {
    jest.useFakeTimers()
    try {
      const r = rig()
      const peer = rnMedia({ webrtc: r.api, networkSettleMs: 400 }).peers.create([])
      let offered = false
      const started = peer.createOffer().then(() => {
        offered = true
      })
      await jest.advanceTimersByTimeAsync(399)
      expect(offered).toBe(false)
      expect(pc().localDescription).toBeNull()
      await jest.advanceTimersByTimeAsync(2)
      await started
      expect(offered).toBe(true)
      expect(pc().localDescription).not.toBeNull()
    } finally {
      jest.useRealTimers()
    }
  })

  test('an answer sets the remote offer first, then answers with the microphone', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.setRemote('offer', 'v=0 caller')
    expect(await peer.createAnswer()).toBe('v=0 answer')
    expect(pc().remote).toEqual([{ type: 'offer', sdp: 'v=0 caller' }])
    expect(r.asked).toHaveLength(1)
  })

  test('the microphone is asked through requestMicrophone first, and a refusal is a MediaFailure named microphone', async () => {
    const r = rig()
    const asked: string[] = []
    const peer = rnMedia({ webrtc: r.api, requestMicrophone: async () => (asked.push('asked'), false) }).peers.create([])
    const err = await peer.createOffer().catch((e: unknown) => e)
    expect(err).toBeInstanceOf(MediaFailure)
    expect(err).toMatchObject({ name: 'MediaFailure', what: 'microphone', message: 'NotAllowedError' })
    expect(asked).toEqual(['asked'])
    expect(r.asked).toEqual([]) // getUserMedia was never reached
    const throwing = rnMedia({ webrtc: r.api, requestMicrophone: async () => { throw new Error('x') } }).peers.create([])
    await expect(throwing.createAnswer()).rejects.toMatchObject({ what: 'microphone' })
    const ok = rnMedia({ webrtc: r.api, requestMicrophone: async () => true }).peers.create([])
    await expect(ok.createOffer()).resolves.toBe('v=0 offer')
  })

  test('getUserMedia failing names the platform error; a stream with no audio track is a failure and is released', async () => {
    const r1 = rig({ getUserMedia: async () => { throw Object.assign(new Error('denied'), { name: 'SecurityError' }) } })
    await expect(rnMedia({ webrtc: r1.api }).peers.create([]).createOffer()).rejects.toMatchObject({ what: 'microphone', message: 'SecurityError' })
    const empty = new FakeStream(false)
    const r2 = rig({ getUserMedia: async () => empty })
    await expect(rnMedia({ webrtc: r2.api }).peers.create([]).createOffer()).rejects.toMatchObject({ what: 'microphone', message: 'no microphone track' })
    expect(empty.track.stopped).toBe(true)
    expect(empty.released).toBe(true)
    const r3 = rig({ getUserMedia: async () => { throw 'plain' } })
    await expect(rnMedia({ webrtc: r3.api }).peers.create([]).createOffer()).rejects.toMatchObject({ message: 'getUserMedia failed' })
  })

  test('a connection that will not take the track releases the microphone at once', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    pc().addTrackFails = true
    await expect(peer.createOffer()).rejects.toMatchObject({ what: 'microphone', message: 'InvalidStateError' })
    expect(r.streams[0]?.track.stopped).toBe(true)
    expect(r.streams[0]?.released).toBe(true)
  })

  test('a microphone granted after the call ended is released, never left captured', async () => {
    let grant!: (s: WebRtcStream) => void
    const stream = new FakeStream()
    const r = rig({ getUserMedia: () => new Promise<WebRtcStream>((resolve) => (grant = resolve)) })
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    const offer = peer.createOffer()
    await Promise.resolve()
    await Promise.resolve()
    peer.close()
    grant(stream)
    await expect(offer).rejects.toMatchObject({ what: 'closed' })
    expect(stream.track.stopped).toBe(true)
    expect(stream.released).toBe(true)
  })

  test('mute disables the track (also one added later), hold and resume set every transceiver, close releases everything', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    peer.setMuted(true)
    await peer.createOffer()
    const track = r.streams[0]?.track as FakeTrack
    expect(track.enabled).toBe(false)
    peer.setMuted(false)
    expect(track.enabled).toBe(true)
    peer.setDirection('sendonly')
    expect(pc().transceivers.map((t) => t.direction)).toEqual(['sendonly'])
    peer.setDirection('sendrecv')
    expect(pc().transceivers.map((t) => t.direction)).toEqual(['sendrecv'])
    peer.close()
    expect(track.stopped).toBe(true)
    expect(r.streams[0]?.released).toBe(true)
    expect(pc().closed).toBe(true)
  })

  test('close before any microphone only closes the connection', () => {
    const peer = rnMedia({ webrtc: rig().api }).peers.create([])
    peer.close()
    expect(pc().closed).toBe(true)
  })

  test('a stream that will not stop is still released', async () => {
    const stream = new FakeStream()
    stream.track.stop = () => { throw new Error('stuck') }
    stream.release = () => { throw new Error('stuck') }
    const r = rig({ getUserMedia: async () => stream })
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.createOffer()
    expect(() => peer.close()).not.toThrow()
  })

  test("an emergency call without the microphone offers receive-only, never asks for it, and holds as inactive", async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    await peer.createOffer({ microphone: false })
    expect(r.asked).toEqual([])
    expect(pc().transceivers).toEqual([{ direction: 'recvonly' }])
    await peer.createOffer({ iceRestart: true }) // later offers do not ask either
    expect(r.asked).toEqual([])
    peer.setDirection('sendonly')
    expect(pc().transceivers).toEqual([{ direction: 'inactive' }])
    peer.setDirection('sendrecv')
    expect(pc().transceivers).toEqual([{ direction: 'recvonly' }])
    await peer.createAnswer()
    expect(r.asked).toEqual([])
  })

  test('DTMF: false (the engine sends the gateway message) unless the sender has an RTCDTMFSender, which react-native-webrtc has not', async () => {
    const r = rig()
    const peer = rnMedia({ webrtc: r.api, networkSettleMs: 0 }).peers.create([])
    expect(peer.insertDTMF('1')).toBe(false) // no sender yet
    await peer.createOffer()
    expect(peer.insertDTMF('1')).toBe(false) // a sender without dtmf
    const second = rnMedia({ webrtc: rig().api }).peers.create([])
    pc().dtmf = { canInsertDTMF: false, insertDTMF: () => undefined }
    await second.createOffer()
    expect(second.insertDTMF('1')).toBe(false)
    const third = rnMedia({ webrtc: rig().api }).peers.create([])
    pc().dtmf = { insertDTMF: (t, d, g) => void pc().tones.push([t, d, g]) }
    await third.createOffer()
    expect(third.insertDTMF('12#')).toBe(true)
    expect(pc().tones).toEqual([['12#', 100, 70]])
  })

  test('ICE connection states map to the engine\'s, and an unknown one reads as new', () => {
    const peer = rnMedia({ webrtc: rig().api }).peers.create([])
    const seen: string[] = []
    peer.onState((s) => seen.push(s))
    for (const s of ['checking', 'connected', 'completed', 'disconnected', 'failed', 'closed', 'whatever']) {
      pc().iceConnectionState = s
      pc().oniceconnectionstatechange?.()
    }
    expect(seen).toEqual(['checking', 'connected', 'connected', 'disconnected', 'failed', 'closed', 'new'])
  })

  test('candidateTypes counts types only, never addresses', async () => {
    const peer = rnMedia({ webrtc: rig().api }).peers.create([])
    pc().stats = [
      { type: 'local-candidate', candidateType: 'host' }, { type: 'local-candidate', candidateType: 'srflx' }, { type: 'local-candidate', candidateType: 'relay' },
      { type: 'local-candidate', candidateType: 'prflx' }, { type: 'remote-candidate', candidateType: 'host' },
    ]
    expect(await peer.candidateTypes()).toBe('host=1 srflx=1 relay=1')
  })

  test('the remote description is set as given (offer, pranswer, answer)', async () => {
    const peer = rnMedia({ webrtc: rig().api }).peers.create([])
    await peer.setRemote('pranswer', 'early')
    await peer.setRemote('answer', 'final')
    expect(pc().remote.map((d) => d.type)).toEqual(['pranswer', 'answer'])
  })
})
