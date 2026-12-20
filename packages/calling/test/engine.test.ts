// The calling engine (docs/A1-PLAN.md §11.1, §11.3 "Engine rules") end to end inside the package: the real signaling client and call
// machine, against the scripted FakeGateway, with FakePeers, under a FakeClock. Each test is a call as a user and a gateway would make it.
import { describe, expect, it } from 'vitest'
import { CallingEngine, HISTORY } from '../src/core/call/engine'
import type { CallView, EngineOptions, Tone } from '../src/core/call/engine'
import type { Notice } from '../src/core/call/machine'
import { COMMON_EMERGENCY, GSM_EMERGENCY_112 } from '../src/core/emergency/numbers'
import { BROWSER_DEVICE } from '../src/core/emergency/route'
import { CLOSE } from '../src/core/protocol/messages'
import { SignalingClient } from '../src/core/signaling/client'
import { FakeClock, settle } from './fakeClock'
import { FakeGateway, ICE, VECTOR } from './fakeGateway'
import type { GatewayScript } from './fakeGateway'
import { FakeMedia } from './fakePeer'
import { FakeTransport } from './fakeTransport'
import { vectorSigner } from './vectors'

const RING_ICE = { servers: [{ urls: ['stun:ring.example:3478'] }], ttl_s: 3600 }
const uuidN = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const IN = '7b1d6c2e-1f3a-4c5d-8e9f-0a1b2c3d4e5f'
const IN2 = '7b1d6c2e-1f3a-4c5d-8e9f-0a1b2c3d4e60'

async function setup(script: GatewayScript = {}, o: Partial<EngineOptions> = {}, start = true) {
  const clock = new FakeClock()
  const transport = new FakeTransport()
  const gw = new FakeGateway(transport, clock, script)
  const client = new SignalingClient({ transport, url: VECTOR.url, deviceId: VECTOR.deviceId, signer: vectorSigner(), platform: 'browser', appVersion: '0.1.0', clock })
  const media = new FakeMedia()
  let n = 0
  const engine = new CallingEngine({
    client, media, clock, uuid: () => uuidN(++n), device: BROWSER_DEVICE, route: { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'] }, ...o,
  })
  const tones: Tone[] = []
  const notices: [string, Notice][] = []
  const snapshots: CallView[][] = []
  let wipes = 0
  engine.on({ tone: (t) => tones.push(t), notice: (c, x) => notices.push([c, x]), calls: (c) => snapshots.push([...c]), wipe: () => wipes++ })
  if (start) {
    client.start()
    await settle()
  }
  const state = (id: string): string | undefined => engine.list().find((c) => c.id === id)?.state
  return { clock, transport, gw, client, media, engine, tones, notices, snapshots, wipes: () => wipes, state }
}

type T = Awaited<ReturnType<typeof setup>>

/** Dials and lets the offer go out. */
async function dialed(t: T, number = '202'): Promise<string> {
  const r = t.engine.dial(number)
  if (!r.ok || !('call' in r)) throw new Error(`not dialed: ${JSON.stringify(r)}`)
  await settle()
  return r.call
}

/** An outgoing call, answered. */
async function active(t: T, number = '202'): Promise<string> {
  const id = await dialed(t, number)
  t.gw.send('answered', { call_id: id, sdp: 'v=0 far end' })
  await settle()
  expect(t.state(id)).toBe('active')
  return id
}

/** An incoming call, ringing. */
async function ringing(t: T, id = IN): Promise<string> {
  t.gw.send('ring', { call_id: id, from: { number: '+15551234567', name: 'Bea Ortiz' }, sdp: 'v=0 caller', ice: RING_ICE })
  await settle()
  return id
}

describe('outgoing calls', () => {
  it('route, offer, call, ringback, answer, hang up, history', async () => {
    const t = await setup()
    const r = t.engine.dial('(202)')
    expect(r).toEqual({ ok: true, call: uuidN(1), kind: 'ordinary' })
    await settle()
    const peer = t.media.last
    expect(peer.ice).toEqual(ICE.servers)
    expect(peer.log).toEqual(['offer', 'gathered:2500'])
    expect(t.gw.last('call')).toEqual({ call_id: uuidN(1), to: '202', sdp: 'v=0 offer 1' })
    expect(t.state(uuidN(1))).toBe('ringing_out')
    t.gw.send('progress', { call_id: uuidN(1), state: 'ringing' })
    await settle()
    expect(t.tones).toEqual(['ringback'])
    t.gw.send('answered', { call_id: uuidN(1), sdp: 'v=0 far end' })
    await settle()
    expect([t.state(uuidN(1)), t.tones.at(-1)]).toEqual(['active', 'off'])
    expect(peer.log.at(-1)).toBe('remote:answer:v=0 far end')
    expect(t.engine.hangup(uuidN(1))).toEqual({ ok: true })
    expect(peer.closed).toBe(true)
    await settle()
    expect(t.gw.last('bye')).toEqual({ call_id: uuidN(1), reason: 'hung_up' })
    expect(t.engine.list()).toEqual([])
    expect(t.engine.history()).toEqual([{ id: uuidN(1), direction: 'out', state: 'ended', remote: { number: '202' }, emergency: false, muted: false, reason: 'hung_up' }])
    expect(t.gw.refused).toEqual([])
  })

  it('early media is applied as a provisional answer, then the answer', async () => {
    const t = await setup()
    const id = await dialed(t)
    t.gw.send('progress', { call_id: id, state: 'early', sdp: 'v=0 early' })
    t.gw.send('answered', { call_id: id, sdp: 'v=0 early' })
    await settle()
    expect(t.media.last.log.slice(-2)).toEqual(['remote:pranswer:v=0 early', 'remote:answer:v=0 early'])
  })

  it('refuses what route() refuses, hands off what it hands off, and dials 911 over PhotonVox in a browser', async () => {
    const t = await setup()
    expect(t.engine.dial('abc')).toEqual({ ok: false, reason: 'invalid' })
    expect(t.engine.dial(' ')).toEqual({ ok: false, reason: 'invalid' })
    expect(t.engine.dial('9-911')).toEqual({ ok: true, call: uuidN(1), kind: 'emergency' })
    await settle()
    expect(t.gw.last('call')).toMatchObject({ to: '911' })
    expect(t.engine.list()[0]?.emergency).toBe(true)
    const phone = await setup({}, {
      device: { platform: 'android', hasPhoneRadio: true, cellular: 'in_service', airplaneMode: false, sim: 'absent' },
      route: { emergency: [...COMMON_EMERGENCY, GSM_EMERGENCY_112], outsidePrefixes: ['9'] },
    })
    expect(phone.engine.dial('112')).toEqual({ ok: true, handoff: '112', kind: 'emergency' })
    expect(phone.engine.list()).toEqual([])
  })

  it('holds 3 calls; a 4th is refused, but 911 still goes', async () => {
    const t = await setup()
    for (let i = 0; i < 3; i++) await dialed(t, `20${i}`)
    expect(t.engine.dial('209')).toEqual({ ok: false, reason: 'too_many' })
    expect(t.engine.dial('911')).toMatchObject({ ok: true, kind: 'emergency' })
    expect(t.engine.dial('933')).toMatchObject({ ok: true, kind: 'test_933' })
    expect(t.engine.list()).toHaveLength(5)
  })

  it('a call the gateway refuses ends with a notice', async () => {
    const t = await setup({ answer: (m) => (m.type === 'call' ? { error: 'not_allowed', sip_status: 403 } : undefined) })
    const id = await dialed(t, '1900555')
    expect(t.state(id)).toBeUndefined()
    expect(t.notices).toEqual([[id, { code: 'call_failed', error: 'not_allowed', sip_status: 403 }]])
    expect(t.engine.history()[0]?.reason).toBe('failed')
  })

  it('a hangup before the peer is made makes none; a hangup while it waits for ICE closes it once made', async () => {
    const t = await setup()
    t.engine.dial('202')
    t.engine.hangup(uuidN(1))
    await settle()
    expect(t.media.made).toHaveLength(0)
    // The session's ICE is stale and the gateway does not answer `ice`: the peer waits for it, and the user hangs up meanwhile.
    const u = await setup({ ice: { servers: [{ urls: ['stun:old.example:3478'] }], ttl_s: 60 }, answer: (m) => (m.type === 'ice' ? 'none' : undefined) })
    await u.clock.advance(55_000)
    u.engine.dial('202')
    await settle()
    u.engine.hangup(uuidN(1))
    await u.clock.advance(10_000)
    expect(u.media.made).toHaveLength(1)
    expect(u.media.last.ice).toEqual([{ urls: ['stun:old.example:3478'] }])
    expect(u.media.last.log).toEqual(['close'])
  })

  it('no microphone: the call ends with a notice naming it', async () => {
    const t = await setup()
    t.media.prepare = (p) => { p.fail.offer = Object.assign(new Error('denied'), { what: 'microphone' }) }
    t.engine.dial('202')
    await settle()
    expect(t.notices).toEqual([[uuidN(1), { code: 'media_failed', what: 'microphone' }]])
    expect(t.gw.of('call')).toHaveLength(0)
  })

  it('a platform that cannot make a peer: the call fails as media, once (the offer that finds no peer is not heard again)', async () => {
    const t = await setup()
    t.media.broken = true
    t.engine.dial('202')
    await settle()
    expect(t.notices).toEqual([[uuidN(1), { code: 'media_failed', what: 'webrtc' }]])
  })
})

describe('incoming calls', () => {
  it('rings with its own ICE, answers, and is active', async () => {
    const t = await setup()
    await ringing(t)
    expect(t.gw.of('ack').at(-1)?.body).toMatchObject({ ok: true, result: {} })
    expect(t.engine.list()).toEqual([{ id: IN, direction: 'in', state: 'ringing_in', remote: { number: '+15551234567', name: 'Bea Ortiz' }, emergency: false, muted: false }])
    expect(t.tones).toEqual(['ring'])
    expect(t.media.last.ice).toEqual(RING_ICE.servers)
    expect(t.engine.answer(IN)).toEqual({ ok: true })
    await settle()
    expect(t.media.last.log).toEqual(['remote:offer:v=0 caller', 'answer', 'gathered:2500'])
    expect(t.gw.last('answer')).toEqual({ call_id: IN, sdp: 'v=0 answer 1' })
    expect([t.state(IN), t.tones.at(-1)]).toEqual(['active', 'off'])
  })

  it('a repeated ring changes nothing; a message for no call is an unknown call', async () => {
    const t = await setup()
    await ringing(t)
    await ringing(t)
    expect(t.engine.list()).toHaveLength(1)
    const id = t.gw.send('bye', { call_id: IN2 })
    await settle()
    expect(t.gw.acks.get(id)).toMatchObject({ ok: false, error: { code: 'unknown_call' } })
  })

  it('declined, or answered elsewhere', async () => {
    const t = await setup()
    await ringing(t)
    expect(t.engine.decline(IN, 'busy')).toEqual({ ok: true })
    await settle()
    expect(t.gw.last('decline')).toEqual({ call_id: IN, reason: 'busy' })
    expect(t.engine.history()[0]?.reason).toBe('declined')
    await ringing(t, IN2)
    t.gw.send('cancel', { call_id: IN2, reason: 'answered_elsewhere' })
    await settle()
    expect(t.engine.history()[0]).toMatchObject({ id: IN2, reason: 'answered_elsewhere' })
    expect(t.tones).toEqual(['ring', 'off', 'ring', 'off'])
  })

  it('remoteCancel ends a call that is still ringing (a push cancel), sends nothing, and leaves any other call alone', async () => {
    const t = await setup()
    expect(t.engine.remoteCancel(IN)).toEqual({ ok: false, reason: 'unknown_call' })
    await ringing(t)
    const sent = t.gw.frames.length
    expect(t.engine.remoteCancel(IN)).toEqual({ ok: true })
    await settle()
    expect(t.engine.list()).toEqual([])
    expect(t.engine.history()[0]).toMatchObject({ id: IN, reason: 'caller_gone' })
    expect(t.gw.frames).toHaveLength(sent)
    expect(t.tones).toEqual(['ring', 'off'])
    expect(t.engine.remoteCancel(IN)).toEqual({ ok: false, reason: 'unknown_call' })
    // another device answered
    await ringing(t, IN2)
    expect(t.engine.remoteCancel(IN2, 'answered_elsewhere')).toEqual({ ok: true })
    expect(t.engine.history()[0]).toMatchObject({ id: IN2, reason: 'answered_elsewhere' })
    // a call that is up is not the push's to end
    const up = await active(t)
    expect(t.engine.remoteCancel(up)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.state(up)).toBe('active')
  })

  it('the microphone refused while answering declines this device as busy', async () => {
    const t = await setup()
    t.media.prepare = (p) => { p.fail.answer = Object.assign(new Error('denied'), { what: 'microphone' }) }
    await ringing(t)
    t.engine.answer(IN)
    await settle()
    expect(t.gw.last('decline')).toEqual({ call_id: IN, reason: 'busy' })
    expect(t.notices).toEqual([[IN, { code: 'media_failed', what: 'microphone' }]])
  })

  it('call waiting: a second call beeps, and answering it holds the first', async () => {
    const t = await setup()
    const a = await active(t)
    await ringing(t)
    expect(t.tones.at(-1)).toBe('waiting')
    t.engine.answer(IN)
    await settle()
    expect(t.gw.last('reoffer')).toMatchObject({ call_id: a, purpose: 'hold' })
    expect([t.state(a), t.state(IN)]).toEqual(['held', 'active'])
    // Resuming the first holds the second.
    expect(t.engine.resume(a)).toEqual({ ok: true })
    await settle()
    expect([t.state(a), t.state(IN)]).toEqual(['active', 'held'])
  })
})

describe('mid-call', () => {
  it('hold and resume re-offer with the direction changed', async () => {
    const t = await setup()
    const id = await active(t)
    expect(t.engine.hold(id)).toEqual({ ok: true })
    await settle()
    expect(t.media.last.log.slice(-4)).toEqual(['direction:sendonly', 'offer', 'gathered:2500', 'remote:answer:v=0 gateway answer'])
    expect(t.gw.last('reoffer')).toEqual({ call_id: id, sdp: 'v=0 offer 2', purpose: 'hold' })
    expect(t.state(id)).toBe('held')
    expect(t.engine.hold(id)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.resume(uuidN(9))).toEqual({ ok: false, reason: 'unknown_call' })
    t.engine.resume(id)
    await settle()
    expect(t.gw.last('reoffer')).toMatchObject({ purpose: 'resume' })
    expect(t.state(id)).toBe('active')
    expect(t.engine.resume(id)).toEqual({ ok: false, reason: 'not_allowed' })
  })

  it("features the gateway did not announce are not supported", async () => {
    const t = await setup({ features: [] })
    const id = await active(t)
    expect([t.engine.hold(id), t.engine.resume(id), t.engine.transfer(id, '203'), t.engine.park(id), t.engine.pickup('5901')]).toEqual(
      Array(5).fill({ ok: false, reason: 'not_supported' }))
    // Without the dtmf feature, digits the peer cannot send in-band are dropped.
    t.media.last.dtmf = false
    expect(t.engine.dtmf(id, '1')).toEqual({ ok: true })
    await settle()
    expect(t.gw.of('dtmf')).toHaveLength(0)
  })

  it('DTMF in the media first, else the dtmf message', async () => {
    const t = await setup()
    const id = await active(t)
    t.engine.dtmf(id, '5')
    await settle()
    expect(t.gw.of('dtmf')).toHaveLength(0)
    t.media.last.dtmf = false
    t.engine.dtmf(id, '#')
    await settle()
    expect(t.gw.last('dtmf')).toEqual({ call_id: id, digits: '#', duration_ms: 100 })
    expect(t.engine.dtmf(id, 'x')).toEqual({ ok: false, reason: 'invalid' })
  })

  it('mute is local', async () => {
    const t = await setup()
    const id = await active(t)
    const sent = t.gw.frames.length
    expect(t.engine.mute(id, true)).toEqual({ ok: true })
    expect(t.engine.mute(id, true)).toEqual({ ok: false, reason: 'not_allowed' })
    await settle()
    expect(t.media.last.log.at(-1)).toBe('muted:true')
    expect(t.gw.frames.length).toBe(sent)
    expect(t.engine.list()[0]?.muted).toBe(true)
  })

  it('a remote re-offer is answered on the peer; during a hold it is refused as busy; a failed answer is an error', async () => {
    const t = await setup({ answer: (m) => (m.type === 'reoffer' ? 'none' : undefined) })
    const id = await active(t)
    const r1 = t.gw.send('reoffer', { call_id: id, sdp: 'v=0 moh', purpose: 'remote' })
    await settle()
    expect(t.gw.acks.get(r1)).toEqual({ ack: r1, ok: true, result: { sdp: 'v=0 answer 2' } })
    expect(t.media.last.log.slice(-3)).toEqual(['remote:offer:v=0 moh', 'answer', 'gathered:2500'])
    t.engine.hold(id)
    await settle()
    const r2 = t.gw.send('reoffer', { call_id: id, sdp: 'v=0 glare', purpose: 'remote' })
    await settle()
    expect(t.gw.acks.get(r2)).toMatchObject({ ok: false, error: { code: 'busy' } })
  })

  it('a re-offer the peer cannot take is acked as an error; one after the call ended is call_gone', async () => {
    const t = await setup()
    const id = await active(t)
    t.media.last.fail.remote = new Error('bad sdp')
    const r = t.gw.send('reoffer', { call_id: id, sdp: 'v=0 odd', purpose: 'remote' })
    await settle()
    expect(t.gw.acks.get(r)).toMatchObject({ ok: false, error: { code: 'internal' } })
    expect(t.state(id)).toBe('active')
    const u = await setup()
    const id2 = await active(u)
    const m = (u.engine as unknown as { media: Map<string, { closed: boolean }> }).media.get(id2) as { closed: boolean }
    m.closed = true
    const r2 = u.gw.send('reoffer', { call_id: id2, sdp: 'v=0 late', purpose: 'remote' })
    await settle()
    expect(u.gw.acks.get(r2)).toMatchObject({ ok: false, error: { code: 'call_gone' } })
  })

  it('blind and attended transfer, and the rules for them', async () => {
    const t = await setup()
    const a = await active(t, '202')
    expect(t.engine.transfer(a, 'x')).toEqual({ ok: false, reason: 'invalid' })
    expect(t.engine.transfer(a, '20-3')).toEqual({ ok: true })
    await settle()
    expect(t.gw.last('transfer')).toEqual({ call_id: a, to: '203' })
    t.gw.send('transfer_progress', { call_id: a, status: 'done' })
    t.gw.send('bye', { call_id: a, reason: 'transferred' })
    await settle()
    expect(t.engine.history()[0]).toMatchObject({ id: a, reason: 'transferred' })
    const b = await active(t, '204')
    const c = await active(t, '205')
    expect(t.state(b)).toBe('held')
    expect(t.engine.attend(b, b)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.attend(b, IN)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.attend(b, c)).toEqual({ ok: true })
    await settle()
    expect(t.gw.last('transfer')).toEqual({ call_id: b, replaces: c })
    expect(t.engine.attend(IN, c)).toEqual({ ok: false, reason: 'unknown_call' })
  })

  it("a transfer the engine refuses: the call stays, or, when FreeSWITCH had hung it up, the user is told both (P6b, 2026-12-12)", async () => {
    // The gateway acks a transfer with its result: refused (the transferor's call class), the call is the user's again.
    const t = await setup({ answer: (m) => (m.type === 'transfer' ? { error: 'not_allowed', sip_status: 403 } : undefined) })
    const a = await active(t, '202')
    expect(t.engine.transfer(a, '9005550100')).toEqual({ ok: true })
    await settle()
    expect(t.state(a)).toBe('active')
    expect(t.notices).toEqual([[a, { code: 'transfer_failed', error: 'not_allowed', sip_status: 403 }]])
    // The call was gone: the gateway's bye (held until the result) comes before the ack, which then says call_gone.
    const u = await setup({ answer: (m) => (m.type === 'transfer' ? 'none' : undefined) })
    const b = await active(u, '202')
    u.engine.transfer(b, '9005550100')
    await settle()
    u.gw.send('bye', { call_id: b, reason: 'remote_hung_up', sip_status: 403 })
    await settle()
    expect(u.engine.history()[0]).toMatchObject({ id: b, reason: 'remote_hung_up' })
    expect(u.notices).toEqual([[b, { code: 'transfer_failed', error: 'call_gone', sip_status: 403 }]])
  })

  it('park learns its slot; pickup dials it', async () => {
    const t = await setup({ answer: (m) => (m.type === 'park' ? { slot: '5901' } : undefined) })
    const id = await active(t)
    t.engine.park(id)
    await settle()
    expect(t.notices).toEqual([[id, { code: 'parked', slot: '5901' }]])
    t.gw.send('bye', { call_id: id, reason: 'transferred' })
    await settle()
    expect(t.engine.history()[0]).toMatchObject({ reason: 'parked', parkedSlot: '5901' })
    expect(t.engine.pickup('59x1')).toEqual({ ok: false, reason: 'invalid' })
    expect(t.engine.pickup('5901')).toEqual({ ok: true, call: uuidN(2), kind: 'ordinary' })
    await settle()
    expect(t.gw.last('pickup')).toEqual({ call_id: uuidN(2), slot: '5901', sdp: 'v=0 offer 1' })
  })

  it("park's slot reaches the user when FreeSWITCH's bye comes before the park's ack (A1 harness finding, 2026-12-12)", async () => {
    const t = await setup({ answer: (m) => (m.type === 'park' ? 'none' : undefined) })
    const id = await active(t)
    const peer = t.media.last
    expect(t.engine.park(id)).toEqual({ ok: true })
    await settle()
    const park = t.gw.of('park').at(-1)
    t.gw.send('bye', { call_id: id, reason: 'transferred' })
    await settle()
    // Over for the user (media stopped), but waiting for the slot.
    expect([t.state(id), peer.closed, t.notices]).toEqual(['ending', true, []])
    t.gw.send('ack', { ack: park?.id as string, ok: true, result: { slot: '5901' } })
    await settle()
    expect(t.notices).toEqual([[id, { code: 'parked', slot: '5901' }]])
    expect(t.engine.list()).toEqual([])
    expect(t.engine.history()[0]).toMatchObject({ id, reason: 'parked', parkedSlot: '5901' })
    expect(t.gw.refused).toEqual([])
  })

  it("a park whose ack never comes after FreeSWITCH's bye ends as parked in a slot it cannot tell", async () => {
    const t = await setup({ answer: (m) => (m.type === 'park' ? 'none' : undefined) })
    const id = await active(t)
    t.engine.park(id)
    await settle()
    t.gw.send('bye', { call_id: id, reason: 'transferred' })
    await settle()
    expect(t.state(id)).toBe('ending')
    await t.clock.advance(10_000)
    expect(t.notices).toEqual([[id, { code: 'parked', slot: null }]])
    expect(t.engine.history()[0]).toMatchObject({ id, reason: 'parked', parkedSlot: null })
  })

  it('a hangup while the park is out waits for its answer: the slot still reaches the user, and no bye goes (review, 2026-12-12)', async () => {
    const t = await setup({ answer: (m) => (m.type === 'park' ? 'none' : undefined) })
    const id = await active(t)
    const peer = t.media.last
    t.engine.park(id)
    await settle()
    expect(t.engine.hangup(id)).toEqual({ ok: true })
    await settle()
    expect([t.state(id), peer.closed, t.gw.of('bye')]).toEqual(['ending', true, []])
    // The gateway's order: FreeSWITCH's bye at once, then the park's ack with the slot.
    t.gw.send('bye', { call_id: id, reason: 'transferred' })
    t.gw.send('ack', { ack: t.gw.of('park').at(-1)?.id as string, ok: true, result: { slot: '5901' } })
    await settle()
    expect(t.notices).toEqual([[id, { code: 'parked', slot: '5901' }]])
    expect(t.engine.history()[0]).toMatchObject({ id, reason: 'parked', parkedSlot: '5901' })
    expect(t.gw.of('bye')).toEqual([])
    // A park that failed (the far end hung up as it began): the bye goes, and the call ends as hung up.
    const u = await setup({ answer: (m) => (m.type === 'park' ? { error: 'call_gone', sip_status: 481 } : m.type === 'bye' ? { error: 'call_gone' } : undefined) })
    const id2 = await active(u)
    u.engine.park(id2)
    u.engine.hangup(id2)
    await settle()
    expect(u.gw.of('bye').map((m) => m.body)).toEqual([{ call_id: id2, reason: 'hung_up' }])
    expect([u.notices, u.engine.history()[0]?.reason]).toEqual([[], 'hung_up'])
  })

  it('park and transfer are refused for an emergency call, and an attended transfer of one, either way (review, 2026-12-12)', async () => {
    const t = await setup()
    const e = await active(t, '911')
    const o = await active(t, '202')
    expect(t.engine.park(e)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.transfer(e, '203')).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.attend(e, o)).toEqual({ ok: false, reason: 'not_allowed' })
    expect(t.engine.attend(o, e)).toEqual({ ok: false, reason: 'not_allowed' })
    await settle()
    expect([t.gw.of('park'), t.gw.of('transfer')]).toEqual([[], []])
    expect(t.engine.list().find((c) => c.id === e)?.state).toBe('active')
  })

  it('ICE failure restarts ICE; a second failure during the restart ends the call clearly', async () => {
    const t = await setup()
    const id = await active(t)
    t.media.last.emit('disconnected')
    t.media.last.emit('failed')
    await settle()
    expect(t.gw.last('reoffer')).toMatchObject({ purpose: 'ice_restart' })
    expect(t.media.last.log).toContain('offer:restart')
    expect(t.notices).toEqual([[id, { code: 'reconnecting_media' }]])
    t.media.last.emit('connected')
    t.media.last.emit('failed')
    t.media.last.emit('failed')
    await settle()
    expect(t.gw.last('bye')).toEqual({ call_id: id, reason: 'failed' })
    expect(t.engine.history()[0]?.reason).toBe('failed')
  })

  it('actions on a call that does not exist', async () => {
    const t = await setup()
    for (const r of [t.engine.answer(IN), t.engine.hangup(IN), t.engine.decline(IN), t.engine.mute(IN, true), t.engine.park(IN)]) {
      expect(r).toEqual({ ok: false, reason: 'unknown_call' })
    }
    const id = await dialed(t)
    expect(t.engine.answer(id)).toEqual({ ok: false, reason: 'not_allowed' })
  })
})

describe('sessions', () => {
  it('a dropped session keeps the calls; the new session resumes them; a call it no longer holds ends as lost', async () => {
    const held = new Set<string>()
    const t = await setup({ calls: (c) => (c.resume ?? []).filter((x) => held.has(x)).map((call_id) => ({ call_id, state: 'active' as const })) })
    const a = await active(t, '202')
    const b = await active(t, '203')
    held.add(b)
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.clock.pending).toBeGreaterThanOrEqual(3)
    await t.clock.advance(1000)
    expect(t.gw.of('connect').at(-1)?.body.resume).toEqual([a, b])
    expect(t.engine.list().map((c) => [c.id, c.state])).toEqual([[b, 'active']])
    expect(t.engine.history()[0]).toMatchObject({ id: a, reason: 'lost' })
  })

  it("a park acked before its bye, then the session drops: the new session no longer holds the call, which went to the lot", async () => {
    const t = await setup({ answer: (m) => (m.type === 'park' ? { slot: null } : undefined), calls: () => [] })
    const id = await active(t)
    t.engine.park(id)
    await settle()
    expect([t.state(id), t.notices]).toEqual(['parking', [[id, { code: 'parked', slot: null }]]])
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect(t.engine.list()).toEqual([])
    expect(t.engine.history()[0]).toMatchObject({ id, reason: 'parked', parkedSlot: null })
  })

  it('without a session for 30 s, an ordinary call ends as lost and an emergency call goes on', async () => {
    const t = await setup()
    const a = await active(t, '202')
    const e = await active(t, '911')
    t.transport.plan = Array<'refuse'>(20).fill('refuse')
    t.gw.socket?.drop(1006)
    await t.clock.advance(30_000)
    expect(t.engine.list().map((c) => c.id)).toEqual([e])
    expect(t.engine.history()[0]).toMatchObject({ id: a, reason: 'lost' })
  })

  it('911 dialed with no session waits for one, and is sent when it comes', async () => {
    const t = await setup()
    t.transport.plan = ['refuse']
    t.gw.socket?.drop(1006)
    await settle()
    const r = t.engine.dial('911')
    await settle()
    expect(r.ok).toBe(true)
    expect(t.engine.list()[0]?.state).toBe('dialing')
    await t.clock.advance(5000)
    expect(t.gw.last('call')).toMatchObject({ to: '911' })
    expect(t.engine.list()[0]?.state).toBe('ringing_out')
    // An ordinary call with no session fails at once.
    t.transport.plan = ['refuse']
    t.gw.socket?.drop(1006)
    await settle()
    t.engine.dial('202')
    await settle()
    expect(t.notices.at(-1)?.[1]).toEqual({ code: 'call_failed', error: 'offline' })
  })

  it('signed out: ordinary calls end, the emergency call goes on, and the wipe waits for it', async () => {
    const t = await setup()
    await active(t, '202')
    const e = await active(t, '911')
    t.gw.send('signed_out', { reason: 'revoked' })
    await settle()
    expect(t.engine.list().map((c) => c.id)).toEqual([e])
    expect(t.engine.history()[0]?.reason).toBe('signed_out')
    expect(t.wipes()).toBe(0)
    expect(t.engine.dial('202')).toEqual({ ok: false, reason: 'offline' })
    expect(t.engine.pickup('5901')).toEqual({ ok: false, reason: 'offline' })
    t.engine.hangup(e)
    await settle()
    expect(t.engine.list()).toEqual([])
    expect(t.wipes()).toBe(1)
    t.client.start()
    t.gw.script.onConnect = () => CLOSE.signedOut
    await settle()
    expect(t.wipes()).toBe(1)
  })

  it('signed out with no calls wipes at once', async () => {
    const t = await setup({ onConnect: () => CLOSE.signedOut })
    expect(t.client.state).toBe('signed_out')
    expect(t.wipes()).toBe(1)
  })

  it('signed out while a 911 bye is owed: the call ends, and the wipe follows', async () => {
    const t = await setup({ answer: (m) => (m.type === 'bye' ? 'none' : undefined) })
    const e = await active(t, '911')
    t.engine.hangup(e)
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.state(e)).toBe('ending')
    t.gw.script.onConnect = () => CLOSE.signedOut
    await t.clock.advance(1000)
    expect([t.engine.list(), t.engine.history()[0]?.reason, t.wipes()]).toEqual([[], 'hung_up', 1])
  })

  it('a 911 bye owed to a gateway that stops recognizing the device is given up once the client stops', async () => {
    const t = await setup({ answer: (m) => (m.type === 'bye' ? 'none' : undefined) })
    const e = await active(t, '911')
    t.engine.hangup(e)
    await settle()
    t.gw.script.onConnect = () => CLOSE.unauthorized
    t.gw.socket?.drop(1006)
    await t.clock.advance(30_000)
    expect([t.client.state, t.state(e)]).toEqual(['waiting', 'ending'])
    await t.clock.advance(60_000)
    expect([t.client.state, t.engine.list(), t.engine.history()[0]?.reason]).toEqual(['not_recognized', [], 'hung_up'])
  })

  it('911 waiting for a session fails, with a notice, when the device turns out to be signed out', async () => {
    const t = await setup()
    t.transport.plan = ['refuse']
    t.gw.socket?.drop(1006)
    t.engine.dial('911')
    await settle()
    t.gw.script.onConnect = () => CLOSE.signedOut
    await t.clock.advance(5000)
    expect(t.engine.list()).toEqual([])
    expect(t.notices.at(-1)?.[1]).toEqual({ code: 'call_failed', error: 'line_unavailable' })
    expect(t.wipes()).toBe(1)
  })

  it('911 whose offer was still being made when the client stopped for good fails, with a notice', async () => {
    const t = await setup()
    t.engine.dial('911')
    t.client.stop()
    await settle()
    expect(t.engine.list()).toEqual([])
    expect(t.notices).toEqual([[uuidN(1), { code: 'call_failed', error: 'line_unavailable', sip_status: undefined }]])
  })

  it('call waiting never puts an emergency call on hold', async () => {
    const t = await setup()
    const e = await active(t, '911')
    await ringing(t)
    t.engine.answer(IN)
    await settle()
    expect([t.state(e), t.state(IN)]).toEqual(['active', 'active'])
    expect(t.gw.of('reoffer')).toHaveLength(0)
  })

  it('pickup is refused past the call limit', async () => {
    const t = await setup()
    for (let i = 0; i < 3; i++) await dialed(t, `20${i}`)
    expect(t.engine.pickup('5901')).toEqual({ ok: false, reason: 'too_many' })
  })
})

describe('emergency calls (D15: nothing PhotonVox does may block 911)', () => {
  const holds = (state: 'active' | 'ringing') => (c: { resume?: string[] }) => (c.resume ?? []).map((call_id) => ({ call_id, state }))

  it('911 with the microphone refused, missing or busy still goes out, receiving only, with a notice; an ordinary call fails', async () => {
    const t = await setup()
    t.media.prepare = (p) => { p.fail.microphone = Object.assign(new Error('NotAllowedError'), { what: 'microphone' }) }
    expect(t.engine.dial('911')).toEqual({ ok: true, call: uuidN(1), kind: 'emergency' })
    await settle()
    expect(t.gw.of('call').map((f) => f.body.to)).toEqual(['911'])
    expect(t.media.last.log.slice(0, 3)).toEqual(['offer', 'offer:no_microphone', 'gathered:2500'])
    expect(t.notices).toEqual([[uuidN(1), { code: 'no_microphone' }]])
    expect(t.engine.list()[0]).toMatchObject({ state: 'ringing_out', emergency: true, noMicrophone: true })
    t.engine.dial('202')
    await settle()
    expect(t.notices.at(-1)).toEqual([uuidN(2), { code: 'media_failed', what: 'microphone' }])
    expect(t.gw.of('call')).toHaveLength(1)
  })

  it('a gateway that restarted without the 911 call: the call stays up without control, is not resumed, and hangs up here', async () => {
    const t = await setup()
    const a = await active(t, '202')
    const e = await active(t, '911')
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000) // a new session, whose ready holds neither call
    expect(t.engine.list()).toEqual([expect.objectContaining({ id: e, state: 'active', controlLost: true })])
    expect(t.engine.history()[0]).toMatchObject({ id: a, reason: 'lost' })
    expect(t.media.made[1]?.closed).toBe(false)
    t.gw.socket?.drop(1006)
    await t.clock.advance(2000)
    expect(t.gw.of('connect').at(-1)?.body.resume).toEqual([])
    expect(t.notices.filter(([, n]) => n.code === 'control_lost')).toEqual([[e, { code: 'control_lost' }]])
    t.engine.hangup(e)
    await settle()
    expect(t.gw.of('bye')).toHaveLength(0)
    expect([t.engine.list(), t.engine.history()[0]?.reason, t.media.made[1]?.closed]).toEqual([[], 'hung_up', true])
  })

  it('911 answered while the link was down is never hung up: an ICE restart asks the gateway for the answer again', async () => {
    const t = await setup({ calls: holds('active') })
    const o = await dialed(t, '202')
    const e = await dialed(t, '911')
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect(t.gw.of('connect').at(-1)?.body.resume).toEqual([o, e])
    expect(t.gw.of('bye').map((f) => f.body)).toEqual([{ call_id: o, reason: 'failed' }]) // the ordinary call cannot get its SDP back
    expect(t.gw.last('reoffer')).toMatchObject({ call_id: e, purpose: 'ice_restart' })
    expect(t.state(e)).toBe('active')
    expect(t.media.made[1]?.log.slice(-3)).toEqual(['offer:restart', 'gathered:2500', 'remote:answer:v=0 gateway answer'])
  })

  it('911 answered after early media while the link was down takes the early SDP as its answer', async () => {
    const t = await setup({ calls: holds('active') })
    const e = await dialed(t, '911')
    t.gw.send('progress', { call_id: e, state: 'early', sdp: 'v=0 early' })
    await settle()
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect([t.state(e), t.gw.of('reoffer').length, t.gw.of('bye').length]).toEqual(['active', 0, 0])
    expect(t.media.last.log.slice(-2)).toEqual(['remote:pranswer:v=0 early', 'remote:answer:v=0 early'])
  })

  it('911 being set up that a restarted gateway no longer holds is dialed again', async () => {
    const t = await setup()
    const e = await dialed(t, '911')
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect(t.gw.of('call').map((f) => [f.body.call_id, f.body.to])).toEqual([[e, '911'], [e, '911']])
    expect(t.state(e)).toBe('ringing_out')
  })

  it("911 hung up as the link drops: its bye is sent again on the next session that holds the call, and dropped by one that does not", async () => {
    let byes = 0
    const held = new Set<string>()
    const t = await setup({
      calls: (c) => (c.resume ?? []).filter((x) => held.has(x)).map((call_id) => ({ call_id, state: 'active' as const })),
      answer: (m) => (m.type === 'bye' && byes++ < 2 ? 'none' : undefined),
    })
    const e = await active(t, '911')
    const f = await active(t, '9-911')
    held.add(e)
    t.engine.hangup(e)
    t.engine.hangup(f)
    await settle()
    expect(t.gw.of('bye')).toHaveLength(2)
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.engine.list().map((c) => c.state)).toEqual(['ending', 'ending'])
    await t.clock.advance(1000)
    expect(t.gw.of('connect').at(-1)?.body.resume).toEqual([e, f])
    expect(t.gw.of('bye').map((x) => x.body.call_id)).toEqual([e, f, e])
    expect(t.engine.list()).toEqual([])
    expect(t.engine.history().map((c) => [c.id, c.reason])).toEqual([[e, 'hung_up'], [f, 'hung_up']])
  })

  it('911 on a device another tab took over: hanging up takes the line back to send the bye', async () => {
    const t = await setup({ calls: holds('active') })
    const e = await active(t, '911')
    t.gw.socket?.drop(CLOSE.replaced)
    await settle()
    expect([t.client.state, t.state(e)]).toEqual(['replaced', 'active'])
    t.engine.hangup(e)
    await settle()
    expect(t.client.state).toBe('ready')
    expect(t.gw.of('connect').at(-1)?.body.resume).toEqual([e])
    expect(t.gw.of('bye').map((x) => x.body)).toEqual([{ call_id: e, reason: 'hung_up' }])
    expect(t.engine.history()[0]).toMatchObject({ id: e, reason: 'hung_up' })
  })

  it('911 dialed on a device another tab took over, or that the gateway did not recognize, takes the line back; signed out, it cannot', async () => {
    const t = await setup()
    t.gw.socket?.drop(CLOSE.replaced)
    await settle()
    expect(t.engine.dial('202')).toEqual({ ok: false, reason: 'offline' })
    expect(t.engine.dial('911')).toMatchObject({ ok: true, kind: 'emergency' })
    await settle()
    expect([t.client.state, t.gw.last('call')?.['to']]).toEqual(['ready', '911'])

    const u = await setup({ onConnect: () => CLOSE.unauthorized })
    await u.clock.advance(70_000)
    expect(u.client.state).toBe('not_recognized')
    u.gw.script.onConnect = undefined
    expect(u.engine.dial('911')).toMatchObject({ ok: true, kind: 'emergency' })
    await settle()
    expect([u.client.state, u.gw.last('call')?.['to']]).toEqual(['ready', '911'])

    const v = await setup({}, {}, false)
    expect(v.engine.dial('911')).toMatchObject({ ok: true, kind: 'emergency' }) // a client never started starts too
    await settle()
    expect([v.client.state, v.gw.last('call')?.['to']]).toEqual(['ready', '911'])

    const w = await setup({ onConnect: () => CLOSE.signedOut })
    expect(w.engine.dial('911')).toEqual({ ok: false, reason: 'offline' })
  })

  it('911 waiting when another tab takes over keeps waiting (and says so), and goes with the next start()', async () => {
    const t = await setup({ answer: (m) => (m.type === 'call' ? 'none' : undefined) })
    const e = await dialed(t, '911')
    t.gw.socket?.drop(CLOSE.replaced)
    await t.clock.advance(10_000)
    expect([t.client.state, t.state(e)]).toEqual(['replaced', 'dialing'])
    expect(t.notices.map(([, n]) => n.code)).toEqual(['emergency_waiting', 'emergency_no_line'])
    t.gw.script.answer = undefined
    t.client.start()
    await settle()
    expect(t.gw.of('call').map((f) => f.body.to)).toEqual(['911', '911'])
    expect(t.state(e)).toBe('ringing_out')
  })

  it('911 with no gateway to reach says so at once, says to use another phone after 10 s, and still goes when a session comes', async () => {
    const t = await setup()
    t.transport.plan = Array<'refuse'>(8).fill('refuse')
    t.gw.socket?.drop(1006)
    await settle()
    const r = t.engine.dial('911')
    if (!r.ok || !('call' in r)) throw new Error('not dialed')
    await settle()
    expect(t.notices).toEqual([[r.call, { code: 'emergency_waiting' }]])
    await t.clock.advance(9_999)
    expect(t.notices).toHaveLength(1)
    await t.clock.advance(1)
    expect(t.notices.at(-1)).toEqual([r.call, { code: 'emergency_no_line' }])
    expect([t.client.state, t.state(r.call)]).toEqual(['waiting', 'dialing'])
    await t.clock.advance(5 * 60_000)
    expect(t.gw.last('call')).toMatchObject({ call_id: r.call, to: '911' })
    expect(t.state(r.call)).toBe('ringing_out')
    expect(t.notices).toHaveLength(2)
  })

  it('911 that never reached a gateway hangs up at once, owing it nothing', async () => {
    const t = await setup()
    t.transport.plan = ['refuse', 'refuse']
    t.gw.socket?.drop(1006)
    await settle()
    const r = t.engine.dial('911')
    if (!r.ok || !('call' in r)) throw new Error('not dialed')
    await settle()
    t.engine.hangup(r.call)
    expect([t.engine.list(), t.engine.history()[0]?.reason]).toEqual([[], 'hung_up'])
    await t.clock.advance(10_000)
    expect([t.client.state, t.gw.of('call').length, t.gw.of('cancel').length]).toEqual(['ready', 0, 0])
  })

  it('ICE failure on a gateway without hold ends the call clearly, with no re-offer it may not send', async () => {
    const t = await setup({ features: [] })
    const id = await active(t)
    t.media.last.emit('failed')
    await settle()
    expect(t.gw.of('reoffer')).toHaveLength(0)
    expect(t.media.last.log).not.toContain('offer:restart')
    expect(t.gw.last('bye')).toEqual({ call_id: id, reason: 'failed' })
    expect(t.notices).toEqual([[id, { code: 'media_failed', what: 'ice' }]])
  })
})

describe('edges', () => {
  it('a call the gateway never acks is canceled after 10 s', async () => {
    const t = await setup({ answer: (m) => (m.type === 'call' ? 'none' : undefined) })
    const id = await dialed(t)
    await t.clock.advance(10_000)
    expect(t.gw.last('cancel')).toEqual({ call_id: id })
    expect(t.notices).toEqual([[id, { code: 'call_failed', error: 'timeout' }]])
  })

  it('before any session the peer is made with no ICE servers, and the call fails as offline', async () => {
    const t = await setup({}, {}, false)
    t.engine.dial('202')
    await settle()
    expect(t.media.last.ice).toEqual([])
    expect(t.notices).toEqual([[uuidN(1), { code: 'call_failed', error: 'offline', sip_status: undefined }]])
  })

  it('a dtmf message the gateway refuses is dropped', async () => {
    const t = await setup({ answer: (m) => (m.type === 'dtmf' ? { error: 'not_supported' } : undefined) })
    const id = await active(t)
    t.media.last.dtmf = false
    expect(t.engine.dtmf(id, '9')).toEqual({ ok: true })
    await settle()
    expect([t.gw.of('dtmf').length, t.state(id)]).toEqual([1, 'active'])
  })

  it('an offer the peer cannot take fails as media, named by the operation', async () => {
    const t = await setup()
    t.media.prepare = (p) => { p.fail.remote = new Error('bad sdp') }
    await ringing(t)
    expect(t.gw.last('decline')).toEqual({ call_id: IN, reason: 'busy' })
    expect(t.notices).toEqual([[IN, { code: 'media_failed', what: 'offer' }]])
  })

  it('events for a call that has ended do nothing', async () => {
    const t = await setup()
    const id = await active(t)
    const peer = t.media.last
    t.engine.hangup(id)
    await settle()
    const before = t.snapshots.length
    peer.emit('failed')
    peer.emit('connected')
    await settle()
    expect(t.snapshots.length).toBe(before)
  })
})

describe('the rest', () => {
  it('keeps the last 50 ended calls, newest first', async () => {
    const t = await setup({ answer: (m) => (m.type === 'call' ? { error: 'busy' } : undefined) })
    for (let i = 0; i < HISTORY + 5; i++) await dialed(t, '202')
    expect(t.engine.history()).toHaveLength(HISTORY)
    expect(t.engine.history()[0]?.id).toBe(uuidN(HISTORY + 5))
  })

  it('reports the microphone permission, and stops listening when disposed', async () => {
    const t = await setup()
    t.media.permission = 'denied'
    expect(await t.engine.microphone()).toBe('denied')
    const seen: number[] = []
    const off = t.engine.on({ calls: (c) => seen.push(c.length) })
    off()
    t.engine.dispose()
    await ringing(t)
    expect(seen).toEqual([])
    expect(t.engine.list()).toEqual([])
  })

  it('a request that fails for a reason that is not a RequestError is an internal error', async () => {
    const t = await setup()
    const client = t.client as unknown as { request: () => Promise<never> }
    client.request = () => Promise.reject(new Error('odd'))
    t.engine.dial('202')
    await settle()
    expect(t.notices).toEqual([[uuidN(1), { code: 'call_failed', error: 'internal', sip_status: undefined }]])
  })

  it('every snapshot is a list of plain views', async () => {
    const t = await setup()
    await active(t)
    expect(t.snapshots.length).toBeGreaterThan(2)
    for (const s of t.snapshots) for (const c of s) expect(Object.keys(c).sort()).toEqual(['direction', 'emergency', 'id', 'muted', 'remote', 'state'])
  })
})
