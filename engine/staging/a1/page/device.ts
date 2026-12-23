// The A1 harness's page (docs/A1-PLAN.md §12.7): a headless browser device built from the REAL @photonvox/calling, core and src/web (WebCrypto
// keys kept non-extractable in IndexedDB, the WebSocket transport, RTCPeerConnection through browserMedia), driven by device.mjs through
// `window.a1`. Media is the browser's own (Chromium's fake microphone plays the harness's tone) unless the driver asks for the package's own
// FakeMedia, which only the test against vox-gateway-testbed does (its fake FreeSWITCH answers with SDP no browser can take).
//
// What it reports never holds a secret, SDP, an ICE candidate's address or a TURN credential: states, reasons, counts, codec names,
// candidate types and audio levels only.

import {
  BROWSER_DEVICE, COMMON_EMERGENCY, CallingEngine, SUBPROTOCOL, SignalingClient, VERSION, base64url, connectHost, connectString, isoMs,
  enrollProof, pairProof, route, signConnect, signString,
} from '@photonvox/calling'
import type { CallView, ClientState, MediaAdapter, RouteConfig, Signer } from '@photonvox/calling'
import { IdbKeyStore, browserMedia, randomUuid, systemClock, webCryptoKeys, webSigner, wsTransport } from '@photonvox/calling/web'
import { browserSdp, FakeMedia } from '../../../../packages/calling/test/fakePeer'

export interface StartOptions {
  slot: string
  media: 'browser' | 'fake'
  /** Relay only (iceTransportPolicy relay), keeping only the TURN servers of this transport: L2 #11. */
  relay?: 'any' | 'udp' | 'tcp' | 'tls'
  /** On a sign-out, keep the key (and say so) instead of wiping it, so a reconnect can show the gateway's 4410 (L2 #7). */
  keepKey?: boolean
  timeoutMs: number
}

type Result = Record<string, unknown> & { ok: boolean }

const t0 = performance.now()
const ms = (): number => Math.round(performance.now() - t0)
const sleep = (n: number): Promise<void> => new Promise((r) => setTimeout(r, n))
const log: string[] = []
const note = (e: string): void => {
  log.push(`${ms()}ms ${e}`)
  if (log.length > 500) log.shift()
}

const store = new IdbKeyStore()
const keys = webCryptoKeys()
let pending: CryptoKeyPair | undefined
let client: SignalingClient | undefined
let engine: CallingEngine | undefined
let opts: StartOptions | undefined
let lastState: ClientState = 'idle'
let wiped = false
let signedOutAt: number | undefined
/** When the driver said a sign-out was about to be asked for (`mark`, right before the API call): what wait-signed-out measures from. */
let markAt: number | undefined
/** The engine's route() configuration, also used here to refuse an emergency or service number before the engine is asked to dial it. */
const ROUTE: RouteConfig = { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'] }
const rings: { id: string; at: number }[] = []
const notices: { call: string; code: string; slot?: string | null; at: number }[] = []

// ---- media: the browser's, with every peer and remote stream kept for measuring ----

interface Leg { pc: RTCPeerConnection; stream?: MediaStream }
const legs: Leg[] = []

function media(o: StartOptions): MediaAdapter {
  if (o.media === 'fake') {
    const media = new FakeMedia()
    media.prepare = (p) => { p.sdp = browserSdp }
    return media
  }
  const Native = globalThis.RTCPeerConnection
  class Tracked extends Native {
    constructor(config?: RTCConfiguration) {
      const c: RTCConfiguration = { ...config }
      if (o.relay) {
        const want = (u: string): boolean => o.relay === 'any' || (o.relay === 'tls' ? u.startsWith('turns:')
          : u.startsWith('turn:') && u.includes(`transport=${o.relay}`))
        c.iceServers = (config?.iceServers ?? []).map((s) => ({ ...s, urls: [s.urls].flat().filter(want) })).filter((s) => s.urls.length > 0)
        c.iceTransportPolicy = 'relay'
      }
      super(c)
      legs.push({ pc: this })
    }
  }
  return browserMedia({
    RTCPeerConnection: Tracked,
    play: (stream) => {
      const leg = [...legs].reverse().find((l) => l.pc.getReceivers().some((r) => stream.getTracks().includes(r.track)))
      if (leg) leg.stream = stream
      // Chromium decodes remote WebRTC audio for Web Audio only while a media element plays it (muted here).
      const el = new Audio()
      el.muted = true
      el.srcObject = stream
      void el.play().catch(() => undefined)
      return () => {
        el.pause()
        el.srcObject = null
      }
    },
  })
}

// ---- pairing: the key made here, its proof signed here; device.mjs posts it to vox-api (a page here cannot: CORS) ----

async function keygen(): Promise<Result> {
  pending = await keys.generate()
  const s = await keys.signer(pending)
  return { ok: true, public_key: base64url(s.publicKeySpki()), extractable: pending.privateKey.extractable }
}

async function proof(code: string, t: number): Promise<Result> {
  if (pending === undefined) return { ok: false, error: 'no key made' }
  const p = await pairProof(await keys.signer(pending), code, t)
  return { ok: true, t: p.t, sig: p.sig }
}

/** PhotonID's way in (§7.3): the proof over the enroll string (organization, user, the key's SHA-256, the time), for device.mjs to post. */
async function enrollWith(tenant: string, user: string, t: number): Promise<Result> {
  if (pending === undefined) return { ok: false, error: 'no key made' }
  const p = await enrollProof(await keys.signer(pending), tenant, user, t)
  return { ok: true, t: p.t, sig: p.sig }
}

async function keep(slot: string, deviceId: string, gatewayUrl: string): Promise<Result> {
  if (pending === undefined) return { ok: false, error: 'no key made' }
  await store.put(slot, { device_id: deviceId, gateway_url: gatewayUrl, keys: pending, created_at: new Date().toISOString() })
  pending = undefined
  return { ok: true }
}

async function held(slot: string): Promise<Result> {
  const r = await store.get(slot)
  return r === undefined ? { ok: true, held: false }
    : { ok: true, held: true, device_id: r.device_id, gateway_url: r.gateway_url, extractable: r.keys.privateKey.extractable }
}

async function forget(slot: string): Promise<Result> {
  await store.remove(slot)
  return { ok: true }
}

// ---- the session ----

async function until(what: string, ok: () => boolean, timeoutMs: number): Promise<boolean> {
  const end = performance.now() + timeoutMs
  while (!ok()) {
    if (performance.now() > end) {
      note(`timed out waiting for ${what}`)
      return false
    }
    await sleep(25)
  }
  return true
}

const view = (c: CallView): Record<string, unknown> => ({ call: c.id, direction: c.direction, state: c.state, emergency: c.emergency,
  ...(c.reason ? { reason: c.reason } : {}), ...(c.parkedSlot !== undefined ? { slot: c.parkedSlot } : {}) })

function find(id: string): CallView | undefined {
  return engine?.list().find((c) => c.id === id) ?? engine?.history().find((c) => c.id === id)
}

const LIVE = new Set(['active', 'held', 'holding', 'resuming', 'transferring', 'parking'])
function current(): CallView | undefined {
  return [...(engine?.list() ?? [])].reverse().find((c) => LIVE.has(c.state))
}

async function start(o: StartOptions): Promise<Result> {
  if (client !== undefined) return { ok: true, state: client.state, already: true }
  const rec = await store.get(o.slot)
  if (rec === undefined) return { ok: false, error: 'no device here: pair first' }
  opts = o
  let signer: Signer
  try {
    signer = await webSigner(rec.keys)
  } catch (e) {
    return { ok: false, error: `the stored key cannot sign: ${(e as Error).message}` }
  }
  const began = performance.now()
  client = new SignalingClient({ transport: wsTransport(), url: rec.gateway_url, deviceId: rec.device_id, signer, platform: 'browser',
                                 appVersion: VERSION, clock: systemClock })
  engine = new CallingEngine({ client, media: media(o), clock: systemClock, uuid: randomUuid, device: BROWSER_DEVICE, route: ROUTE })
  client.on({
    state: (s) => {
      lastState = s
      note(`client ${s}`)
      if (s === 'signed_out' && signedOutAt === undefined) signedOutAt = performance.now()
    },
    down: () => note('session down'),
    line: (l) => note(`line ${l.state}${'reason' in l ? ` (${l.reason})` : ''}`),
    signedOut: (reason) => note(`signed out (${reason})`),
    protocolError: (field, reason) => note(`protocol error at ${field}: ${reason}`),
  })
  engine.on({
    calls: (cs) => {
      for (const c of cs) if (c.state === 'ringing_in' && !rings.some((r) => r.id === c.id)) rings.push({ id: c.id, at: performance.now() })
    },
    notice: (call, n) => {
      notices.push({ call, code: n.code, ...(n.slot !== undefined ? { slot: n.slot } : {}), at: performance.now() })
      note(`notice ${n.code}${n.what ? ` [${n.what}]` : ''}${n.error ? ` (${n.error})` : ''}${n.sip_status ? ` ${n.sip_status}` : ''}`)
    },
    tone: (t) => note(`tone ${t}`),
    wipe: () => {
      note(o.keepKey ? 'wipe asked: key KEPT (--keep-key)' : 'wipe: key removed')
      if (!o.keepKey) void store.remove(o.slot).then(() => { wiped = true })
    },
  })
  client.start()
  const TERMINAL = new Set(['ready', 'not_recognized', 'replaced', 'signed_out', 'stopped'])
  await until('a session', () => TERMINAL.has(client?.state ?? ''), o.timeoutMs)
  const r = client.current
  return { ok: client.state === 'ready', state: client.state, ms_to_ready: Math.round(performance.now() - began),
           ...(r ? { line: { user: r.line.user, extension: r.line.extension, state: r.line.state, ring: r.line.ring,
                             ...('reason' in r.line ? { reason: r.line.reason } : {}) },
                     features: r.features, ice_servers: r.ice.servers.map((s) => [s.urls].flat().map((u) => u.split(':')[0]).join(',')) } : {}) }
}

/** Ends the session (calls left as they are) so a later start opens a new one: after a sign-out with --keep-key, it shows the gateway's 4410. */
function stop(): Result {
  const was = client?.state ?? 'idle'
  client?.stop()
  engine?.dispose()
  client = undefined
  engine = undefined
  signedOutAt = undefined
  markAt = undefined
  wiped = false
  return { ok: true, was }
}

/** What device.mjs refuses already, again here, through the package's own route(): never ask the engine to dial an emergency, 933 or
 *  test number (dial() places one at once, as a softphone must, so a check after it would come too late). */
function refusedHere(to: string): string | undefined {
  const r = route(to, BROWSER_DEVICE, ROUTE)
  return r.kind === 'ordinary' ? undefined : `a ${r.kind} number: the harness never dials one`
}

/** Whether the device can be rung now: its session and its line both ready. A "not rung" means nothing unless this held throughout. */
function readiness(): { session: string; line: string } {
  return { session: client?.state ?? 'idle', line: client?.current?.line.state ?? 'none' }
}
const ready = (r: { session: string; line: string }): boolean => r.session === 'ready' && r.line === 'ready'

async function waitCall(id: string, states: Set<string>, timeoutMs: number): Promise<CallView | undefined> {
  await until(`call ${states.size === 1 ? [...states][0] : 'state'}`, () => {
    const c = find(id)
    return c !== undefined && (states.has(c.state) || c.state === 'ended')
  }, timeoutMs)
  return find(id)
}

async function call(to: string, timeoutMs: number): Promise<Result> {
  if (engine === undefined) return { ok: false, error: 'not started' }
  const no = refusedHere(to)
  if (no !== undefined) return { ok: false, refused: no }
  const began = performance.now()
  const r = engine.dial(to)
  if (!r.ok) return { ok: false, refused: r.reason }
  if (!('call' in r)) return { ok: false, refused: 'handoff' }
  const c = await waitCall(r.call, new Set(['active']), timeoutMs)
  return { ok: c?.state === 'active', ...(c ? view(c) : {}), ms_to_answer: Math.round(performance.now() - began) }
}

async function answerNext(delayMs: number, timeoutMs: number, decline?: 'busy' | 'decline'): Promise<Result> {
  if (engine === undefined) return { ok: false, error: 'not started' }
  const seen = rings.length
  const began = performance.now()
  // A ring that arrived before this command counts if it is still ringing.
  const ringing = (): CallView | undefined => engine?.list().find((c) => c.state === 'ringing_in')
  if (!(await until('a ring', () => ringing() !== undefined || rings.length > seen, timeoutMs))) return { ok: false, rang: false, ...readiness() }
  const id = ringing()?.id ?? rings[rings.length - 1]?.id ?? ''
  const rangAt = performance.now()
  if (delayMs > 0) await until('the delay', () => find(id)?.state === 'ended', delayMs)
  let c = find(id)
  if (c?.state !== 'ringing_in') return { ok: false, rang: true, ...(c ? view(c) : {}), note: 'the ring ended before it was answered' }
  const act = decline ? engine.decline(id, decline) : engine.answer(id)
  if (!act.ok) return { ok: false, rang: true, refused: act.reason }
  c = await waitCall(id, new Set(decline ? ['ended'] : ['active']), timeoutMs)
  return { ok: decline ? c?.state === 'ended' : c?.state === 'active', rang: true, ...(c ? view(c) : {}),
           ms_to_ring: Math.round(rangAt - began), ms_ring_to_active: Math.round(performance.now() - rangAt) }
}

/** Nothing rings for <seconds>. ok only if nothing rang AND the session and the line were ready from start to end (sampled every 100 ms):
 *  a device that was not connected is never rung either, and must not pass for one the gateway chose not to ring. */
async function noRing(seconds: number): Promise<Result> {
  const seen = rings.length
  const before = readiness()
  let throughout = ready(before)
  const end = performance.now() + seconds * 1000
  while (performance.now() < end) {
    await sleep(100)
    if (!ready(readiness())) throughout = false
  }
  const after = readiness()
  throughout = throughout && ready(after)
  const rang = rings.length > seen
  return { ok: !rang && throughout, rang, ready_throughout: throughout, before, after }
}

async function action(kind: 'hold' | 'resume' | 'transfer' | 'park' | 'hangup' | 'dtmf' | 'attend', arg: string, timeoutMs: number): Promise<Result> {
  if (engine === undefined) return { ok: false, error: 'not started' }
  if (kind === 'hangup') {
    const live = engine.list().filter((c) => c.state !== 'ended')
    for (const c of live) engine.hangup(c.id)
    await until('the calls to end', () => (engine?.list().length ?? 0) === 0, timeoutMs)
    return { ok: (engine.list().length === 0), ended: live.map((c) => find(c.id)).filter((c) => c !== undefined).map(view) }
  }
  const c = current()
  if (c === undefined) return { ok: false, error: 'no call up' }
  if (kind === 'hold' || kind === 'resume') {
    const r = kind === 'hold' ? engine.hold(c.id) : engine.resume(c.id)
    if (!r.ok) return { ok: false, refused: r.reason }
    const after = await waitCall(c.id, new Set([kind === 'hold' ? 'held' : 'active']), timeoutMs)
    return { ok: after?.state === (kind === 'hold' ? 'held' : 'active'), ...(after ? view(after) : {}) }
  }
  if (kind === 'dtmf') {
    const r = engine.dtmf(c.id, arg)
    return { ok: r.ok, ...(r.ok ? {} : { refused: r.reason }) }
  }
  if (kind === 'transfer') {
    // Done when the call ends as transferred; refused (the engine's call class, a bad target) when the call says transfer_failed.
    const no = refusedHere(arg)
    if (no !== undefined) return { ok: false, refused: no }
    const since = notices.length
    const r = engine.transfer(c.id, arg)
    if (!r.ok) return { ok: false, refused: r.reason }
    const failed = (): boolean => notices.slice(since).some((n) => n.call === c.id && n.code === 'transfer_failed')
    await until('the transfer', () => failed() || find(c.id)?.state === 'ended', timeoutMs)
    const after = find(c.id)
    return { ok: after?.reason === 'transferred', ...(after ? view(after) : {}), ...(failed() ? { transfer_failed: true } : {}) }
  }
  if (kind === 'attend') {
    const b = await call(arg, timeoutMs)                    // the consultation call; A is put on hold by the engine
    if (!b['ok']) return { ok: false, consultation: b }
    const r = engine.attend(c.id, b['call'] as string)
    if (!r.ok) return { ok: false, refused: r.reason, consultation: b }
    const a = await waitCall(c.id, new Set(['ended']), timeoutMs)
    const bb = await waitCall(b['call'] as string, new Set(['ended']), timeoutMs)
    return { ok: a?.reason === 'transferred', a: a ? view(a) : null, b: bb ? view(bb) : null }
  }
  // park: the gateway acks with the slot it saw appear, or null (§10.6). FreeSWITCH BYEs the transferor before the slot shows up; the gateway
  // tells that bye at once and the call waits in `ending` for the ack's slot (§12.7 as built). A `note` here says the slot did not come
  // anyway (prove-apps.sh then reads valet_info on the engine for its pickup).
  const since = notices.length
  const r = engine.park(c.id)
  if (!r.ok) return { ok: false, refused: r.reason }
  const told = (): { code: string; slot?: string | null } | undefined =>
    notices.slice(since).find((x) => x.call === c.id && (x.code === 'parked' || x.code === 'park_failed'))
  await until('the park', () => told() !== undefined || find(c.id)?.state === 'ended', timeoutMs)
  const after = await waitCall(c.id, new Set(['ended']), 3000)
  const n = told()
  const slot = n?.slot ?? after?.parkedSlot ?? null
  return { ok: n?.code === 'parked' || after?.reason === 'parked', ...(after ? view(after) : {}), slot,
           ...(n === undefined && after?.reason === 'parked' ? { note: 'the call ended as parked before the gateway said the slot' } : {}) }
}

async function pickup(slot: string, timeoutMs: number): Promise<Result> {
  if (engine === undefined) return { ok: false, error: 'not started' }
  const r = engine.pickup(slot)
  if (!r.ok || !('call' in r)) return { ok: false, refused: r.ok ? 'handoff' : r.reason }
  const c = await waitCall(r.call, new Set(['active']), timeoutMs)
  return { ok: c?.state === 'active', ...(c ? view(c) : {}) }
}

/** The sign-out's time: from the `mark` the driver sent right before the API call (or, without one, from this command), to signed_out. */
async function waitSignedOut(timeoutMs: number): Promise<Result> {
  const began = markAt ?? performance.now()
  const from = markAt === undefined ? 'this command' : 'the mark'
  markAt = undefined
  await until('the sign-out', () => signedOutAt !== undefined, timeoutMs)
  if (signedOutAt === undefined) return { ok: false, state: lastState, from }
  if (!opts?.keepKey) await until('the wipe', () => wiped, 2000)
  return { ok: true, ms: Math.round(signedOutAt - began), from, state: lastState, wiped, key_kept: opts?.keepKey === true }
}

// ---- measuring what the user would hear, and the call's transport (types and counts only, never an address) ----

async function analyze(stream: MediaStream, seconds: number): Promise<Record<string, unknown>> {
  const ac = new AudioContext()
  await Promise.race([ac.resume().catch(() => undefined), sleep(1500)])
  if (ac.state !== 'running') {          // Firefox on a machine without a sound card: its AudioContext never starts, its MediaRecorder does
    void ac.close().catch(() => undefined)
    return analyzeDecoded(stream, seconds)
  }
  const an = ac.createAnalyser()
  an.fftSize = 4096
  ac.createMediaStreamSource(stream).connect(an)
  const buf = new Float32Array(an.fftSize)
  const freq = new Float32Array(an.frequencyBinCount)
  const peaks: number[] = []
  const tones = new Map<number, number>()
  const end = performance.now() + seconds * 1000
  while (performance.now() < end) {
    await sleep(100)
    an.getFloatTimeDomainData(buf)
    let m = 0
    for (const v of buf) m = Math.max(m, Math.abs(v))
    peaks.push(m)
    if (m > 0.01) {
      an.getFloatFrequencyData(freq)
      let best = 0
      for (let i = 1; i < freq.length; i++) if ((freq[i] ?? -Infinity) > (freq[best] ?? -Infinity)) best = i
      const hz = Math.round((best * ac.sampleRate) / an.fftSize / 10) * 10
      tones.set(hz, (tones.get(hz) ?? 0) + 1)
    }
  }
  await ac.close()
  return summary(peaks, tones)
}

/** The same figures from what the browser decoded: kept in memory for these seconds, read, and gone. Tones only, like everything here. */
async function analyzeDecoded(stream: MediaStream, seconds: number): Promise<Record<string, unknown>> {
  const rec = new MediaRecorder(stream)
  const parts: Blob[] = []
  rec.ondataavailable = (e) => { parts.push(e.data) }
  const done = new Promise<void>((resolve) => { rec.onstop = () => resolve() })
  rec.start()
  await sleep(seconds * 1000)
  rec.stop()
  await done
  const rate = 48000
  const pcm = (await new OfflineAudioContext(1, rate, rate).decodeAudioData(await new Blob(parts).arrayBuffer())).getChannelData(0)
  const peaks: number[] = []
  const tones = new Map<number, number>()
  for (let at = 0; at + 4800 <= pcm.length; at += 4800) {
    let m = 0
    let up = 0
    for (let i = at + 1; i < at + 4800; i++) {
      const v = pcm[i] ?? 0
      m = Math.max(m, Math.abs(v))
      if ((pcm[i - 1] ?? 0) < 0 && v >= 0) up++
    }
    peaks.push(m)
    if (m > 0.01) tones.set(up * 10, (tones.get(up * 10) ?? 0) + 1)
  }
  return summary(peaks, tones)
}

function summary(peaks: number[], tones: Map<number, number>): Record<string, unknown> {
  // Gaps: runs of 3 or more silent windows (300 ms) after the first audible one, while the far end should be sending (a looped tone).
  let gaps = 0
  let run = 0
  let heard = false
  for (const p of peaks) {
    if (p > 0.01) {
      if (heard && run >= 3) gaps++
      heard = true
      run = 0
    } else if (heard) run++
  }
  const top = [...tones.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([hz, n]) => ({ hz, share: +(n / peaks.length).toFixed(2) }))
  return { peak_max: +Math.max(0, ...peaks).toFixed(3), share_audible: +(peaks.filter((p) => p > 0.01).length / Math.max(peaks.length, 1)).toFixed(2),
           silent_gaps: gaps, tones: top, windows: peaks.length }
}

async function transport(pc: RTCPeerConnection): Promise<Record<string, unknown>> {
  const by = new Map<string, Record<string, unknown>>()
  ;(await pc.getStats()).forEach((r: Record<string, unknown>) => by.set(r['id'] as string, r))
  const out: Record<string, unknown> = {}
  for (const r of by.values()) {
    if (r['type'] === 'inbound-rtp' && r['kind'] === 'audio') {
      out['inbound'] = { codec: by.get(r['codecId'] as string)?.['mimeType'], packets_received: r['packetsReceived'],
                         packets_lost: r['packetsLost'], jitter: r['jitter'] }
    }
    if (r['type'] === 'outbound-rtp' && r['kind'] === 'audio') {
      out['outbound'] = { codec: by.get(r['codecId'] as string)?.['mimeType'], packets_sent: r['packetsSent'] }
    }
    if (r['type'] === 'transport') {
      out['dtls'] = r['dtlsState']
      out['srtp'] = r['srtpCipher']
      const pair = by.get(r['selectedCandidatePairId'] as string) ?? [...by.values()].find((x) => x['type'] === 'candidate-pair' && x['selected'] === true)
      const local = pair ? by.get(pair['localCandidateId'] as string) : undefined
      const remote = pair ? by.get(pair['remoteCandidateId'] as string) : undefined
      if (local && remote) {
        out['path'] = { local: local['candidateType'], local_protocol: local['protocol'], relay_protocol: local['relayProtocol'] ?? null,
                        remote: remote['candidateType'], remote_protocol: remote['protocol'] }
      }
    }
  }
  out['ice'] = pc.iceConnectionState
  return out
}

async function measure(seconds: number): Promise<Result> {
  const leg = [...legs].reverse().find((l) => l.stream !== undefined && l.pc.connectionState !== 'closed')
  if (leg?.stream === undefined) return { ok: false, error: 'no call with audio to measure' }
  const audio = await analyze(leg.stream, seconds)
  return { ok: true, audio, ...(await transport(leg.pc)) }
}

/** A call inside the page, peer to peer: the fake microphone's tone through Opus, measured as measure() would. Proves the measuring. */
async function selftest(seconds: number): Promise<Result> {
  const a = new RTCPeerConnection()
  const b = new RTCPeerConnection()
  a.onicecandidate = (e) => { if (e.candidate) void b.addIceCandidate(e.candidate) }
  b.onicecandidate = (e) => { if (e.candidate) void a.addIceCandidate(e.candidate) }
  const mic = await navigator.mediaDevices.getUserMedia({ audio: true })
  for (const t of mic.getTracks()) a.addTrack(t, mic)
  const got = new Promise<MediaStream>((resolve) => { b.ontrack = (e) => resolve(e.streams[0] ?? new MediaStream([e.track])) })
  await a.setLocalDescription(await a.createOffer())
  await b.setRemoteDescription(a.localDescription as RTCSessionDescriptionInit)
  await b.setLocalDescription(await b.createAnswer())
  await a.setRemoteDescription(b.localDescription as RTCSessionDescriptionInit)
  const stream = await got
  const el = new Audio()
  el.muted = true
  el.srcObject = stream
  void el.play().catch(() => undefined)
  await until('ICE', () => b.iceConnectionState === 'connected' || b.iceConnectionState === 'completed', 5000)
  const audio = await analyze(stream, seconds)
  const t = await transport(b)
  for (const tr of mic.getTracks()) tr.stop()
  a.close()
  b.close()
  return { ok: true, audio, ...t }
}

// ---- raw connects (L2 #12): what the gateway answers a replayed connect, another key's signature, or a wrong host ----

function socket(url: string): Promise<{ ws: WebSocket; first: () => Promise<Record<string, unknown> | null>; closed: Promise<number> }> {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url, SUBPROTOCOL)
    const inbox: Record<string, unknown>[] = []
    let wake: (() => void) | undefined
    const closed = new Promise<number>((r) => { ws.onclose = (e) => { r(e.code); wake?.() } })
    ws.onmessage = (e) => { if (typeof e.data === 'string') inbox.push(JSON.parse(e.data) as Record<string, unknown>); wake?.() }
    ws.onerror = () => reject(new Error('the socket did not open'))
    ws.onopen = () => resolve({
      ws, closed,
      first: async () => {
        const end = performance.now() + 10_000
        while (inbox.length === 0 && ws.readyState === WebSocket.OPEN && performance.now() < end) {
          await new Promise<void>((r) => { wake = r; setTimeout(r, 100) })
        }
        return inbox.shift() ?? null
      },
    })
  })
}

const envelope = (type: string, body: Record<string, unknown>): string =>
  JSON.stringify({ id: `a1-${Math.random().toString(36).slice(2, 10)}`, type, ts: isoMs(Date.now()), body })
const connectBody = (deviceId: string, sig: string): Record<string, unknown> =>
  ({ device_id: deviceId, sig, platform: 'browser', app_version: VERSION, resume: [] })

async function probe(slot: string, kind: 'good' | 'replay' | 'other-key' | 'wrong-host'): Promise<Result> {
  const rec = await store.get(slot)
  if (rec === undefined) return { ok: false, error: 'no device here: pair first' }
  const signer = await webSigner(rec.keys)
  const one = await socket(rec.gateway_url)
  const hello = await one.first()
  const nonce = (hello?.['body'] as Record<string, unknown> | undefined)?.['nonce'] as string | undefined
  if (hello?.['type'] !== 'hello' || nonce === undefined) return { ok: false, error: 'no hello' }
  let sig: string
  if (kind === 'other-key') sig = await signString(await webSigner(await keys.generate()), connectString(rec.device_id, nonce, connectHost(rec.gateway_url) ?? ''))
  else if (kind === 'wrong-host') sig = await signString(signer, connectString(rec.device_id, nonce, 'wrong-host.invalid:8443'))
  else sig = await signConnect(signer, rec.device_id, nonce, rec.gateway_url)
  if (kind === 'replay') {
    // The first socket's connect, signed over its nonce, sent on a second socket whose hello carried another: the gateway must refuse it.
    one.ws.close(1000)
    await one.closed
    const two = await socket(rec.gateway_url)
    await two.first()
    two.ws.send(envelope('connect', connectBody(rec.device_id, sig)))
    const reply = await two.first()
    const code = await two.closed
    return { ok: code === 4401, close_code: code, got_ready: reply?.['type'] === 'ack' }
  }
  one.ws.send(envelope('connect', connectBody(rec.device_id, sig)))
  const reply = await one.first()
  const ready = reply?.['type'] === 'ack' && (reply['body'] as Record<string, unknown>)['ok'] === true
  if (ready) one.ws.close(1000)
  const code = await one.closed
  return { ok: kind === 'good' ? ready : code === 4401, close_code: code, got_ready: ready }
}

// ---- what device.mjs calls ----

export async function run(cmd: string, a: Record<string, unknown>): Promise<Result> {
  const timeoutMs = (a['timeout_s'] as number | undefined ?? 30) * 1000
  try {
    switch (cmd) {
      case 'keygen': return await keygen()
      case 'proof': return await proof(a['code'] as string, a['t'] as number)
      case 'enroll-proof': return await enrollWith(a['tenant'] as string, a['user'] as string, a['t'] as number)
      case 'keep': return await keep(a['slot'] as string, a['device_id'] as string, a['gateway_url'] as string)
      case 'held': return await held(a['slot'] as string)
      case 'forget': return await forget(a['slot'] as string)
      case 'start': return await start({ ...(a as unknown as StartOptions), timeoutMs })
      case 'status': return { ok: true, state: client?.state ?? 'idle', calls: (engine?.list() ?? []).map(view) }
      case 'call': return await call(a['to'] as string, timeoutMs)
      case 'answer-next': return await answerNext(a['delay_ms'] as number, timeoutMs)
      case 'decline-next': return await answerNext(0, timeoutMs, a['reason'] as 'busy' | 'decline')
      case 'no-ring': return await noRing(a['seconds'] as number)
      case 'hold': case 'resume': case 'park': case 'hangup': return await action(cmd, '', timeoutMs)
      case 'transfer': case 'attend': return await action(cmd, a['to'] as string, timeoutMs)
      case 'dtmf': return await action('dtmf', a['digits'] as string, timeoutMs)
      case 'pickup': return await pickup(a['slot'] as string, timeoutMs)
      case 'measure': return await measure(a['seconds'] as number)
      case 'wait': await sleep((a['seconds'] as number) * 1000); return { ok: true }
      case 'mark': markAt = performance.now(); return { ok: true }
      case 'wait-signed-out': return await waitSignedOut(timeoutMs)
      case 'probe': return await probe(a['slot'] as string, a['kind'] as 'good' | 'replay' | 'other-key' | 'wrong-host')
      case 'selftest': return await selftest(a['seconds'] as number)
      case 'events': return { ok: true, events: log.slice() }
      case 'stop': return stop()
      default: return { ok: false, error: `no command ${cmd}` }
    }
  } catch (e) {
    note(`${cmd} failed: ${(e as Error).name}`)
    return { ok: false, error: `${(e as Error).name}: ${(e as Error).message}`.slice(0, 300) }
  }
}

declare global {
  interface Window { a1: { run: typeof run; version: string } }
}
window.a1 = { run, version: VERSION }
