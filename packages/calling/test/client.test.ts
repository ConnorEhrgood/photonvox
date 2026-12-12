// The signaling client (docs/A1-PLAN.md §11.1, §6.1–6.3) against the scripted FakeGateway on a FakeTransport, under a FakeClock: the
// handshake (the connect signature over the stored URL's host, byte for byte the contract vector), acks both ways, keepalive, reconnect and
// resume, and what each close code does (4410 wipes; 4401 never does).
import { describe, expect, it } from 'vitest'
import { RequestError } from '../src/core/protocol/envelope'
import type { Outgoing } from '../src/core/protocol/envelope'
import { CLOSE, SUBPROTOCOL } from '../src/core/protocol/messages'
import type { AckResult } from '../src/core/protocol/messages'
import {
  BACKOFF_MAX_MS, DEAD_LINK_MS, HEALTHY_MS, OPEN_TIMEOUT_MS, REMEMBERED_IDS, SignalingClient, UNRECOGNIZED_AFTER_MS,
} from '../src/core/signaling/client'
import type { CallMessage, ClientOptions } from '../src/core/signaling/client'
import { FakeClock, settle } from './fakeClock'
import { FakeGateway, ICE, LINE, VECTOR } from './fakeGateway'
import type { GatewayScript } from './fakeGateway'
import { FakeTransport } from './fakeTransport'
import { vectorSigner } from './vectors'

const CALL = '7b1d6c2e-1f3a-4c5d-8e9f-0a1b2c3d4e5f'

function setup(script: GatewayScript = {}, o: Partial<ClientOptions> = {}) {
  const clock = new FakeClock()
  const transport = new FakeTransport()
  const gw = new FakeGateway(transport, clock, script)
  const client = new SignalingClient({ transport, url: VECTOR.url, deviceId: VECTOR.deviceId, signer: vectorSigner(), platform: 'browser', appVersion: '0.1.0', clock, ...o })
  const events: string[] = []
  client.on({
    state: (s) => events.push(`state:${s}`),
    ready: (r) => events.push(`ready:${r.session}`),
    down: () => events.push('down'),
    line: (l) => events.push(`line:${l.state}`),
    presence: (p) => events.push(`presence:${p.changes.length}`),
    signedOut: (r) => events.push(`signedOut:${r}`),
    protocolError: (f, r) => events.push(`protocolError:${f} ${r}`),
  })
  return { clock, transport, gw, client, events }
}

async function up(script: GatewayScript = {}, o: Partial<ClientOptions> = {}) {
  const t = setup(script, o)
  t.client.start()
  await settle()
  expect(t.client.state).toBe('ready')
  return t
}

describe('the handshake', () => {
  it('opens with the subprotocol, signs the hello nonce over the stored URL, and is ready', async () => {
    const t = await up()
    expect(t.transport.opened.map((o) => [o.url, o.protocol])).toEqual([[VECTOR.url, SUBPROTOCOL]])
    const connect = t.gw.of('connect')[0]
    expect(connect?.body).toEqual({ device_id: VECTOR.deviceId, sig: VECTOR.sig, platform: 'browser', app_version: '0.1.0', resume: [] })
    expect(t.gw.refused).toEqual([])
    expect(t.events).toEqual(['state:connecting', 'state:ready', 'ready:session-0'])
    expect(t.client.current?.line).toEqual(LINE)
    expect([t.client.has('hold'), t.client.has('presence')]).toEqual([true, false])
    expect(t.client.halted).toBe(false)
  })

  it('signs the host of the URL it stored, never another (port 443 is left out)', async () => {
    const signer = vectorSigner()
    const t = await up({}, { url: 'wss://GW1.vox.example:443/v1/device', signer })
    expect(signer.signed).toEqual(['connect to a gateway on port 443 (no port in the host)'])
    expect(t.gw.refused).toEqual([])
  })

  it('lists the calls to resume: unique, call ids only, at most 16', async () => {
    const ids = Array.from({ length: 20 }, (_, i) => `7b1d6c2e-1f3a-4c5d-8e9f-${String(i).padStart(12, '0')}`)
    const t = setup()
    t.client.serve({ resume: () => [ids[0] as string, ids[0] as string, 'not-a-call', ...ids.slice(1)], message: async () => ({}) })
    t.client.start()
    await settle()
    expect(t.gw.of('connect')[0]?.body.resume).toEqual(ids.slice(0, 16))
  })

  it('ignores a second hello on the same socket', async () => {
    const t = await up()
    t.gw.send('hello', { protocol: 1, nonce: VECTOR.nonce, server_time: '2026-12-15T14:03:11.402Z', expires_in_s: 30, features: [] })
    await settle()
    expect(t.gw.of('connect')).toHaveLength(1)
    expect(t.client.has('hold')).toBe(true)
  })

  it('gives up for good when it cannot sign (no wipe), or when its own connect would be refused', async () => {
    const t = setup({}, { signer: { publicKeySpki: () => new Uint8Array(91), sign: () => Promise.reject(new Error('key gone')) } })
    t.client.start()
    await settle()
    expect(t.client.state).toBe('not_recognized')
    expect(t.events).not.toContain('signedOut:signed_out')
    const u = setup({}, { appVersion: 'not a version!' })
    u.client.start()
    await settle()
    expect(u.client.state).toBe('not_recognized')
    expect(u.gw.of('connect')).toHaveLength(0)
    expect(u.gw.refused).toEqual([])
  })

  it('retries when the connect ack is not a ready', async () => {
    const t = setup({ answer: () => ({}) , onConnect: (_c, n) => (n === 0 ? 'silent' : 'ready') })
    t.client.start()
    await settle()
    // The fake answers the first connect with an empty ack by hand.
    const id = t.gw.of('connect')[0]?.id as string
    t.gw.send('ack', { ack: id, ok: true, result: {} })
    await settle()
    expect(t.client.state).toBe('waiting')
    await t.clock.advance(BACKOFF_MAX_MS)
    expect(t.client.state).toBe('ready')
  })

  it('abandons an open that hangs or a hello that never comes, and closes a socket that opens too late', async () => {
    const t = setup({ hello: false })
    t.transport.plan = ['hang']
    t.client.start()
    await t.clock.advance(OPEN_TIMEOUT_MS)
    expect(t.client.state).toBe('waiting')
    const late = t.transport.release()
    await settle()
    expect(late.closedWith).toBe(1000)
    await t.clock.advance(1000)
    expect(t.transport.opened).toHaveLength(1)
    await t.clock.advance(OPEN_TIMEOUT_MS)
    expect(t.transport.last.closedWith).toBe(1000)
    expect(t.client.state).toBe('waiting')
  })
})

describe('handshake edges', () => {
  it('a connect refused with an error ack is abandoned and retried', async () => {
    const t = setup({ onConnect: (_c, n) => (n === 0 ? 'silent' : 'ready') })
    t.client.start()
    await settle()
    t.gw.send('ack', { ack: t.gw.of('connect')[0]?.id as string, ok: false, error: { code: 'internal', detail: 'No.' } })
    await settle()
    expect(t.client.state).toBe('waiting')
    await t.clock.advance(1000)
    expect(t.client.state).toBe('ready')
  })

  it('an answer that comes after the session dropped is not sent', async () => {
    const t = await up()
    let answer: (r: AckResult) => void = () => undefined
    t.client.serve({ resume: () => [], message: () => new Promise<AckResult>((r) => { answer = r }) })
    const id = t.gw.send('progress', { call_id: CALL, state: 'trying' })
    await settle()
    const socket = t.gw.socket
    socket?.drop(1006)
    answer({})
    await settle()
    expect(t.gw.acks.has(id)).toBe(false)
  })

  it('frames on a socket it has let go, and a signature that comes after, change nothing', async () => {
    let release: () => void = () => undefined
    const slow = vectorSigner()
    const signer = { publicKeySpki: slow.publicKeySpki, sign: (b: Uint8Array) => new Promise<Uint8Array>((r) => { release = () => void slow.sign(b).then(r) }) }
    const t = setup({}, { signer })
    t.client.start()
    await settle()
    const old = t.gw.socket
    old?.drop(1006)
    release()
    await settle()
    expect(t.gw.of('connect')).toHaveLength(0)
    old?.deliver({ id: 'g-old', type: 'ping', ts: '2026-12-15T14:03:11.402Z', body: {} })
    await settle()
    expect(old?.sent).toEqual([])
  })

  it('a line that comes before the ready is passed on', async () => {
    const t = setup({ onConnect: () => 'silent' })
    t.client.start()
    await settle()
    t.gw.send('line', LINE)
    await settle()
    expect([t.events.at(-1), t.client.current]).toEqual(['line:ready', undefined])
  })

  it('stopping twice says stopped once', async () => {
    const t = await up()
    t.client.stop()
    t.client.stop()
    expect(t.events.filter((e) => e === 'state:stopped')).toHaveLength(1)
  })
})

describe('requests', () => {
  it('resolve to the ack result, or reject with the gateway error and SIP status', async () => {
    const t = await up({ answer: (m) => (m.type === 'call' && m.body.to === '486' ? { error: 'busy', sip_status: 486 } : undefined) })
    expect(await t.client.request({ type: 'call', body: { call_id: CALL, to: '202', sdp: 'v=0' } })).toEqual({})
    const e = await t.client.request({ type: 'call', body: { call_id: CALL, to: '486', sdp: 'v=0' } }).catch((x: unknown) => x)
    expect(e).toBeInstanceOf(RequestError)
    expect([(e as RequestError).code, (e as RequestError).sipStatus, (e as RequestError).message]).toEqual(['busy', 486, 'Refused by the fake gateway.'])
  })

  it('time out after 10 s without an ack', async () => {
    const t = await up({ answer: () => 'none' })
    const p = t.client.request({ type: 'park', body: { call_id: CALL } }).catch((x: unknown) => x)
    await t.clock.advance(10_000)
    expect((await p as RequestError).code).toBe('timeout')
  })

  it('are refused at once without a session, and never sent when the gateway would refuse them', async () => {
    const t = setup()
    const off = await t.client.request({ type: 'ice', body: {} }).catch((x: unknown) => x)
    expect((off as RequestError).code).toBe('offline')
    t.client.start()
    await settle()
    const bad = await t.client.request({ type: 'call', body: { call_id: CALL, to: 'sip:evil@example', sdp: 'v=0' } }).catch((x: unknown) => x)
    expect((bad as RequestError).code).toBe('bad_request')
    expect(t.gw.of('call')).toHaveLength(0)
    expect(t.gw.refused).toEqual([])
  })

  it("of a feature the gateway did not announce are refused as not_supported, and never sent", async () => {
    const t = await up({ features: ['dtmf'] })
    const refused: [string, unknown][] = []
    const featured: Outgoing[] = [
      { type: 'reoffer', body: { call_id: CALL, sdp: 'v=0', purpose: 'ice_restart' } }, { type: 'transfer', body: { call_id: CALL, to: '202' } },
      { type: 'park', body: { call_id: CALL } }, { type: 'pickup', body: { call_id: CALL, slot: '5901', sdp: 'v=0' } },
      { type: 'presence_watch', body: {} }, { type: 'presence_unwatch', body: {} },
    ]
    for (const m of featured) refused.push([m.type, ((await t.client.request(m).catch((x: unknown) => x)) as RequestError).code])
    expect(refused).toEqual(featured.map((m) => [m.type, 'not_supported']))
    expect(await t.client.request({ type: 'dtmf', body: { call_id: CALL, digits: '1', duration_ms: 100 } })).toEqual({})
    expect(t.gw.frames.map((f) => f.type)).toEqual(['connect', 'dtmf'])
  })

  it('in flight when the session drops reject as lost; an ack for nothing is ignored', async () => {
    const t = await up({ answer: () => 'none' })
    const p = t.client.request({ type: 'park', body: { call_id: CALL } }).catch((x: unknown) => x)
    await settle()
    t.gw.send('ack', { ack: 'nobody', ok: true, result: {} })
    t.gw.socket?.drop(1006)
    expect((await p as RequestError).code).toBe('lost')
    expect(t.events).toContain('down')
  })

  it('ICE: the session set while fresh, asked for when stale, the stale one when it cannot ask', async () => {
    const first = { servers: [{ urls: ['stun:first.example:3478'] }], ttl_s: 60 }
    const fresh = { servers: [{ urls: ['stun:fresh.example:3478'] }], ttl_s: 60 }
    const t = await up({ ice: first, answer: (m) => (m.type === 'ice' ? fresh : undefined) })
    expect(await t.client.iceConfig()).toEqual(first)
    await t.clock.advance(55_000)
    expect(await t.client.iceConfig()).toEqual(fresh)
    expect(t.gw.of('ice')).toHaveLength(1)
    t.gw.send('ping', {})
    t.gw.script.answer = () => ({ error: 'internal' })
    await t.clock.advance(55_000)
    expect(await t.client.iceConfig()).toEqual(fresh)
    expect(t.gw.of('ice')).toHaveLength(2)
    t.gw.socket?.drop(1006)
    expect(await t.client.iceConfig()).toEqual(fresh)
    expect(t.gw.of('ice')).toHaveLength(2)
    expect(await setup().client.iceConfig()).toBeUndefined()
  })
})

describe('messages from the gateway', () => {
  it('pings, lines and presence are acked {}; a line updates the session', async () => {
    const t = await up()
    const ping = t.gw.send('ping', {})
    const line = t.gw.send('line', { ...LINE, state: 'unavailable', reason: 'credential_refused' })
    const presence = t.gw.send('presence', { changes: [{ extension: '202', state: 'on_call', since: '2026-12-15T14:03:11.402Z' }] })
    await settle()
    for (const id of [ping, line, presence]) expect(t.gw.acks.get(id)).toEqual({ ack: id, ok: true, result: {} })
    expect(t.client.current?.line.state).toBe('unavailable')
    expect(t.events).toEqual(expect.arrayContaining(['line:unavailable', 'presence:1']))
  })

  it('call messages go to the engine, and its answer or error is the ack; a repeated id is answered once, the same way', async () => {
    const t = await up()
    const seen: CallMessage[] = []
    t.client.serve({
      resume: () => [],
      message: async (m): Promise<AckResult> => {
        seen.push(m)
        if (m.type === 'reoffer') return { sdp: 'v=0 answer' }
        if (m.type === 'bye') throw new RequestError('unknown_call', 'no such call')
        if (m.type === 'cancel') throw new Error('boom')
        if (m.type === 'answered') throw new RequestError('lost', 'x')
        return {}
      },
    })
    const ring = t.gw.send('ring', { call_id: CALL, from: { number: '202' }, sdp: 'v=0', ice: ICE })
    const reoffer = t.gw.send('reoffer', { call_id: CALL, sdp: 'v=0', purpose: 'remote' })
    const bye = t.gw.send('bye', { call_id: CALL })
    const cancel = t.gw.send('cancel', { call_id: CALL, reason: 'caller_gone' })
    const answered = t.gw.send('answered', { call_id: CALL, sdp: 'v=0' })
    await settle()
    t.gw.socket?.deliver({ id: ring, type: 'ring', ts: '2026-12-15T14:03:11.402Z', body: { call_id: CALL, from: { number: '202' }, sdp: 'v=0', ice: ICE } })
    await settle()
    expect(seen.map((m) => m.type)).toEqual(['ring', 'reoffer', 'bye', 'cancel', 'answered'])
    expect(t.gw.of('ack').filter((a) => a.body.ack === ring)).toHaveLength(2)
    expect(t.gw.acks.get(reoffer)).toEqual({ ack: reoffer, ok: true, result: { sdp: 'v=0 answer' } })
    expect(t.gw.acks.get(bye)).toMatchObject({ ok: false, error: { code: 'unknown_call' } })
    expect(t.gw.acks.get(cancel)).toMatchObject({ ok: false, error: { code: 'internal' } })
    expect(t.gw.acks.get(answered)).toMatchObject({ ok: false, error: { code: 'internal' } })
  })

  it('without an engine, a call message is an unknown call', async () => {
    const t = await up()
    const id = t.gw.send('progress', { call_id: CALL, state: 'trying' })
    await settle()
    expect(t.gw.acks.get(id)).toMatchObject({ ok: false, error: { code: 'unknown_call', detail: 'This device has no such call.' } })
  })

  it('an answer the contract would refuse is acked as an internal error instead', async () => {
    const t = await up()
    t.client.serve({ resume: () => [], message: async () => ({ sdp: 'not an sdp' }) })
    const id = t.gw.send('reoffer', { call_id: CALL, sdp: 'v=0', purpose: 'remote' })
    await settle()
    expect(t.gw.acks.get(id)).toMatchObject({ ok: false, error: { code: 'internal' } })
    expect(t.gw.refused).toEqual([])
  })

  it('remembers the last 64 ids', async () => {
    const t = await up()
    let n = 0
    t.client.serve({ resume: () => [], message: async () => { n++; return {} } })
    const first = t.gw.send('progress', { call_id: CALL, state: 'trying' })
    for (let i = 0; i < REMEMBERED_IDS; i++) t.gw.send('progress', { call_id: CALL, state: 'trying' })
    await settle()
    t.gw.socket?.deliver({ id: first, type: 'progress', ts: '2026-12-15T14:03:11.402Z', body: { call_id: CALL, state: 'trying' } })
    await settle()
    expect(n).toBe(REMEMBERED_IDS + 2)
  })

  it('a frame the guard refuses is dropped and reported, and acked bad_request when it names an acked message', async () => {
    const t = await up()
    t.gw.socket?.deliver({ id: 'g-bad', type: 'progress', ts: '2026-12-15T14:03:11.402Z', body: { call_id: CALL, state: 'loud' } })
    t.gw.socket?.deliver({ id: 'g-hello', type: 'hello', ts: 'x', body: {} })
    t.gw.socket?.deliver({ id: 'bad id!', type: 'ping', ts: 'x', body: {} })
    t.gw.socket?.deliver('[1]')
    t.gw.socket?.deliver('{"id":')
    t.gw.socket?.deliver('null')
    await settle()
    expect(t.events.filter((e) => e.startsWith('protocolError'))).toEqual([
      'protocolError:/body/state must be one of trying, ringing, early', "protocolError:/ts is not in the contract's form",
      "protocolError:/id is not in the contract's form", 'protocolError: must be an object', 'protocolError: is not JSON', 'protocolError: must be an object',
    ])
    expect([...t.gw.acks.keys()]).toEqual(['g-bad'])
    expect(t.gw.acks.get('g-bad')).toMatchObject({ ok: false, error: { code: 'bad_request' } })
  })
})

describe('keeping the session', () => {
  it('a dead link (60 s without a frame) is closed and dialed again; any frame keeps it alive', async () => {
    const t = await up()
    await t.clock.advance(DEAD_LINK_MS - 1000)
    t.gw.send('ping', {})
    await t.clock.advance(DEAD_LINK_MS - 1000)
    expect(t.transport.opened).toHaveLength(1)
    await t.clock.advance(1000)
    expect(t.transport.opened[0]?.socket.closedWith).toBe(1000)
    expect(t.events).toContain('down')
    await t.clock.advance(1000)
    expect(t.transport.opened).toHaveLength(2)
    expect(t.client.state).toBe('ready')
  })

  it('backs off from 1 s doubling to 30 s with jitter, and resets after 30 s healthy', async () => {
    const t = setup()
    t.clock.rnd = 0
    t.transport.plan = Array<'refuse'>(8).fill('refuse')
    t.client.start()
    const delays: number[] = []
    for (let i = 0; i < 8; i++) {
      await settle()
      delays.push(t.clock.nextIn as number)
      await t.clock.advance(t.clock.nextIn as number)
    }
    expect(delays).toEqual([500, 1000, 2000, 4000, 8000, 15000, 15000, 15000])
    t.clock.rnd = 0.999
    expect(t.client.state).toBe('ready')
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.clock.nextIn).toBeCloseTo(29_985, -2)
    await t.clock.advance(t.clock.nextIn as number)
    await t.clock.advance(HEALTHY_MS)
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.clock.nextIn).toBeLessThan(1000)
  })

  it('after going_away, comes back after its retry_after_ms', async () => {
    const t = await up()
    t.gw.send('going_away', { retry_after_ms: 3210 })
    await settle()
    t.gw.socket?.drop(CLOSE.restarting)
    await settle()
    expect(t.clock.nextIn).toBe(3210)
    await t.clock.advance(3210)
    expect(t.client.state).toBe('ready')
    expect(t.gw.connects).toBe(2)
  })

  it('a resumed session says ready again with the calls the gateway holds', async () => {
    const t = await up({ calls: (c) => (c.resume ?? []).map((call_id) => ({ call_id, state: 'active' as const })) })
    const readies: AckResult[] = []
    t.client.on({ ready: (r) => readies.push(r) })
    t.client.serve({ resume: () => [CALL], message: async () => ({}) })
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect(readies).toHaveLength(1)
    expect(readies[0]).toMatchObject({ session: 'session-1', calls: [{ call_id: CALL, state: 'active' }] })
  })
})

describe('close codes', () => {
  it('4410 signs the device out: the wipe, and no reconnect', async () => {
    const t = await up()
    t.gw.socket?.drop(CLOSE.signedOut)
    await t.clock.advance(BACKOFF_MAX_MS * 4)
    expect(t.client.state).toBe('signed_out')
    expect(t.events).toEqual(expect.arrayContaining(['down', 'state:signed_out', 'signedOut:signed_out']))
    expect(t.transport.opened).toHaveLength(1)
    expect(t.client.halted).toBe(true)
  })

  it('a signed_out message signs it out at once, with its reason', async () => {
    const t = setup({ onConnect: () => 'silent' })
    t.client.start()
    await settle()
    t.gw.send('signed_out', { reason: 'revoked' })
    await settle()
    expect(t.client.state).toBe('signed_out')
    expect(t.events.at(-1)).toBe('signedOut:revoked')
    expect(t.transport.last.closedWith).toBe(1000)
  })

  it('4401 is retried with backoff for 60 s, then "not recognized", and never wipes', async () => {
    const t = setup({ onConnect: () => CLOSE.unauthorized })
    t.client.start()
    await t.clock.advance(UNRECOGNIZED_AFTER_MS + BACKOFF_MAX_MS)
    expect(t.client.state).toBe('not_recognized')
    expect(t.gw.connects).toBeGreaterThan(3)
    expect(t.events.some((e) => e.startsWith('signedOut'))).toBe(false)
    const n = t.gw.connects
    await t.clock.advance(BACKOFF_MAX_MS * 4)
    expect(t.gw.connects).toBe(n)
    // start() tries again (an admin may have fixed the registry), and a ready clears the count.
    t.gw.script.onConnect = () => 'ready'
    t.client.start()
    await settle()
    expect(t.client.state).toBe('ready')
  })

  it('4401 then a ready resets the 60 s count', async () => {
    let refuse = true
    const t = setup({ onConnect: () => (refuse ? CLOSE.unauthorized : 'ready') })
    t.client.start()
    await t.clock.advance(UNRECOGNIZED_AFTER_MS - 10_000)
    refuse = false
    await t.clock.advance(BACKOFF_MAX_MS)
    expect(t.client.state).toBe('ready')
    refuse = true
    t.gw.socket?.drop(1006)
    await t.clock.advance(UNRECOGNIZED_AFTER_MS - 5_000)
    expect(t.client.state).not.toBe('not_recognized')
  })

  it('4409: replaced by another session of this device; it stops until start()', async () => {
    const t = await up()
    t.gw.socket?.drop(CLOSE.replaced)
    await t.clock.advance(BACKOFF_MAX_MS * 2)
    expect(t.client.state).toBe('replaced')
    expect(t.transport.opened).toHaveLength(1)
    t.client.start()
    await settle()
    expect(t.client.state).toBe('ready')
  })

  it('other codes reconnect with backoff', async () => {
    for (const code of [1000, 1006, 4400, 4408, 4413, 4429]) {
      const t = await up()
      t.gw.socket?.drop(code)
      await settle()
      expect(t.client.state).toBe('waiting')
      await t.clock.advance(1000)
      expect(t.client.state).toBe('ready')
    }
  })

  it('stop() closes, and start() while going does nothing', async () => {
    const t = await up()
    t.client.start()
    expect(t.transport.opened).toHaveLength(1)
    t.client.stop()
    expect([t.client.state, t.transport.last.closedWith]).toEqual(['stopped', 1000])
    await t.clock.advance(BACKOFF_MAX_MS)
    expect(t.transport.opened).toHaveLength(1)
    t.client.start()
    await settle()
    expect(t.client.state).toBe('ready')
  })

  it('a listener can stop listening', async () => {
    const t = setup()
    const seen: string[] = []
    const off = t.client.on({ state: (s) => seen.push(s) })
    off()
    t.client.start()
    await settle()
    expect(seen).toEqual([])
  })
})
