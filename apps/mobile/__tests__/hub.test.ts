// The wiring (src/calling/hub.ts) over fakes: pairing, the session, Telecom <-> engine, route() on every dial, the 911 handoff, sign-out and
// the wipe, stay connected, the network. The gateway is packages/calling's scripted one, on the fake PVSocket.

import { FakeMedia } from '../../../packages/calling/test/fakePeer'
import { SECURE_KEYS } from '../src/native/contract'
import { stubNative } from '../src/native/fakes'
import { CallingHub, EMERGENCY_LABEL, EMERGENCY_NAME, telecomReason } from '../src/calling/hub'
import { rnMedia } from '../src/media/rnMedia'
import { routeConfig } from '../src/calling/routeConfig'
import { FakeClock, harness, uuidN, settle, API, DEVICE, GATEWAY_URL } from './helpers/harness'
import type { Harness } from './helpers/harness'
import { fakeWebrtc } from './helpers/fakeWebrtc'

const IN = uuidN(900)
const callFrames = (h: Harness): unknown[] => h.gw.frames.filter((f) => f.type === 'call' || f.type === 'pickup' || f.type === 'answer')
const telecom = (h: Harness, id: string) => h.b.fake.telecomCalls.get(id)
const calls = (h: Harness): string[] => h.b.fake.calls.map((c) => c[0] as string)

/** A connected, answered outgoing call to 202. */
async function active(h: Harness, number = '202'): Promise<string> {
  const o = await h.hub.dial(number)
  if (o.kind !== 'call') throw new Error(`not dialed: ${JSON.stringify(o)}`)
  await h.settle()
  h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far end' })
  await h.settle()
  return o.id
}

describe('pairing', () => {
  test('a phone that is not paired shows the Pair screen state, and pairs with a code: key, request, session, permissions', async () => {
    const h = await harness({ paired: false })
    expect(h.hub.snapshot().phase).toBe('unpaired')
    expect(h.hub.snapshot().link).toBe('off')
    const r = await h.pair('abcd 2345')
    expect(r).toEqual({ ok: true })
    expect(h.fetched).toHaveLength(1)
    expect(h.fetched[0]?.url).toBe(`${API}/devices/v1/pair`)
    expect(h.fetched[0]?.body).toMatchObject({ code: 'ABCD2345', platform: 'android', key_alg: 'ES256' })
    await h.clock.advance(10)
    const s = h.hub.snapshot()
    expect(s.phase).toBe('paired')
    expect(s.line).toEqual({ user: 'ada', extension: '201', name: 'Ada Park' })
    expect(s.link).toBe('ready')
    expect(h.gw.of('connect')[0]?.body).toMatchObject({ device_id: DEVICE, platform: 'android' })
    expect(h.b.fake.sockets.get(1)?.url).toBe(GATEWAY_URL)
    expect(h.b.fake.sockets.get(1)?.subprotocols).toEqual(['photonvox.calling.v1'])
    expect(calls(h)).toContain('PVTelecom.requestPermissions')
    expect(h.gw.refused).toEqual([])
  })

  test('a pairing link with two pins (key rotation) gives the socket both', async () => {
    const a = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
    const b = 'ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210+/ZyXwV='
    const h = await harness({ paired: false })
    await h.pair(`photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://api2.vox.example')}&p=${encodeURIComponent(`${a},${b}`)}`)
    await h.clock.advance(10)
    expect(h.b.fake.sockets.get(1)?.spkiPinsBase64).toEqual([a, b])
    expect(h.b.fake.store.get(SECURE_KEYS.pin)).toBe(`${a},${b}`)
  })

  test('a pairing link sets the gateway pin for the socket; the pairing keeps its api origin', async () => {
    const pin = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
    const h = await harness({ paired: false })
    await h.pair(`photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://api2.vox.example')}&p=${encodeURIComponent(pin)}`)
    await h.clock.advance(10)
    expect(h.fetched[0]?.url).toBe('https://api2.vox.example/devices/v1/pair')
    expect(h.b.fake.sockets.get(1)?.spkiPinsBase64).toEqual([pin])
    expect(h.b.fake.store.get(SECURE_KEYS.pin)).toBe(pin)
    expect(h.b.fake.store.get(SECURE_KEYS.apiOrigin)).toBe('https://api2.vox.example')
    expect(h.hub.snapshot().config?.apiOrigin).toBe('https://api2.vox.example')
  })

  test('bad input, a refused code, and a second pairing are answered in words and change nothing', async () => {
    const h = await harness({ paired: false })
    expect(await h.hub.pair('hello')).toMatchObject({ ok: false, message: expect.stringContaining('8 letters and numbers') })
    expect(h.fetched).toHaveLength(0)
    const bad = await harness({ paired: false, fetchStatus: 404, fetchJson: { detail: { code: 'invalid_code', detail: 'x' } } })
    const r = await bad.pair()
    expect(r).toEqual({ ok: false, message: expect.stringContaining("isn't valid") })
    expect(bad.hub.snapshot()).toMatchObject({ phase: 'unpaired', busy: false })
    expect(bad.b.fake.aliases.size).toBe(0)
    const again = await harness()
    expect(await again.hub.pair('ABCD2345')).toEqual({ ok: false, message: expect.stringContaining('already paired') })
  })

  test('a phone with no server configured says so; before init the app is still starting', async () => {
    const h = await harness({ paired: false, native: { buildConfig: { apiOrigin: '' } } })
    expect(await h.hub.pair('ABCD2345')).toEqual({ ok: false, message: expect.stringContaining('No server is set') })
    const early = new CallingHub((await harness({ paired: false })).hub['d'])
    expect(await early.pair('ABCD2345')).toEqual({ ok: false, message: 'The app is still starting.' })
  })

  test('a paired phone connects again when the app starts over what is stored', async () => {
    const h = await harness()
    h.hub.dispose()
    const second = new CallingHub(h.hub['d'])
    await second.init()
    await h.clock.advance(10)
    expect(second.snapshot()).toMatchObject({ phase: 'paired', link: 'ready' })
    expect(h.gw.connects).toBe(2)
    second.dispose()
  })
})

describe('starting over what is stored', () => {
  test('a key the Keystore no longer has means the phone starts over: record and values erased, a banner says why', async () => {
    const h = await harness()
    const alias = [...h.b.fake.aliases][0] as string
    h.hub.dispose()
    await h.b.native.keystore.deleteKey(alias)
    const second = new CallingHub(h.hub['d'])
    await second.init()
    expect(second.snapshot()).toMatchObject({ phase: 'unpaired', banner: { kind: 'error', text: expect.stringContaining('key is gone') } })
    expect(h.b.fake.store.size).toBe(0)
    second.dispose()
  })

  test('a start that fails on the way still ends on a screen to pair on', async () => {
    const h = await harness({ paired: false })
    const b = h.hub['d'].bundle
    b.native.telecom.registerPhoneAccount = async () => undefined
    const hub = new CallingHub({ ...h.hub['d'], bundle: { ...b, buildConfig: undefined as never, native: { ...b.native, secureStore: { ...b.native.secureStore, get: async () => 'x' } } } })
    await hub.init()
    expect(hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: { kind: 'error' } })
  })

  test('a second pairing while the first is under way is refused', async () => {
    const h = await harness({ paired: false })
    const first = h.hub.pair('ABCD2345')
    expect(await h.hub.pair('ABCD2345')).toEqual({ ok: false, message: 'Pairing is already under way.' })
    expect(await first).toEqual({ ok: true })
  })
})

describe('an incoming call through Telecom', () => {
  test('ring -> reportIncomingCall -> the system Answer -> the engine answers -> setActive', async () => {
    const h = await harness()
    await h.ring(IN)
    expect(telecom(h, IN)).toMatchObject({ state: 'ringing', call: { callId: IN, number: '+15551234567', name: 'Bea Ortiz' } })
    expect(h.hub.snapshot().tone).toBe('ring')
    expect(h.hub.snapshot().calls).toMatchObject([{ id: IN, state: 'ringing_in', direction: 'in' }])
    expect(h.media.made).toHaveLength(1)

    h.b.fake.telecom('answer', { callId: IN })
    await h.settle()
    expect(h.media.last.log).toEqual(['remote:offer:v=0 caller', 'answer', 'gathered:2500'])
    expect(h.gw.last('answer')).toEqual({ call_id: IN, sdp: 'v=0 answer 1' })
    expect(h.hub.snapshot().calls[0]?.state).toBe('active')
    expect(telecom(h, IN)?.state).toBe('active')
    expect(h.hub.snapshot().times[IN]?.answeredAt).toBeDefined()
    expect(h.gw.refused).toEqual([])
  })

  test('the system Reject declines; Telecom hears the call end as rejected; it shows in Recents as declined', async () => {
    const h = await harness()
    await h.ring(IN)
    h.b.fake.telecom('reject', { callId: IN })
    await h.settle()
    expect(h.gw.last('decline')).toMatchObject({ call_id: IN })
    expect(telecom(h, IN)).toMatchObject({ state: 'ended', endReason: 'rejected' })
    expect(h.hub.snapshot().calls).toEqual([])
    expect(h.hub.snapshot().recents[0]).toMatchObject({ id: IN, direction: 'in', outcome: 'declined' })
  })

  test('the system Disconnect of a ringing call declines it, of an answered one hangs it up', async () => {
    const h = await harness()
    await h.ring(IN)
    h.b.fake.telecom('disconnect', { callId: IN })
    await h.settle()
    expect(h.gw.of('decline')).toHaveLength(1)
    const other = uuidN(901)
    await h.ring(other)
    h.hub.answer(other)
    await h.settle()
    h.b.fake.telecom('disconnect', { callId: other })
    await h.settle()
    expect(h.gw.last('bye')).toMatchObject({ call_id: other, reason: 'hung_up' })
    expect(telecom(h, other)).toMatchObject({ state: 'ended', endReason: 'local' })
    h.b.fake.telecom('disconnect', { callId: other }) // a call already gone is ignored
    await h.settle()
  })

  test('the caller hanging up first is a missed call, told to Telecom as missed', async () => {
    const h = await harness()
    await h.ring(IN)
    h.gw.send('cancel', { call_id: IN, reason: 'caller_gone' })
    await h.settle()
    expect(telecom(h, IN)).toMatchObject({ state: 'ended', endReason: 'missed' })
    expect(h.hub.snapshot().recents[0]).toMatchObject({ id: IN, outcome: 'missed' })
  })

  test('answered on another phone of the line ends it here as answered_elsewhere', async () => {
    const h = await harness()
    await h.ring(IN)
    h.gw.send('cancel', { call_id: IN, reason: 'answered_elsewhere' })
    await h.settle()
    expect(telecom(h, IN)).toMatchObject({ endReason: 'answered_elsewhere' })
  })

  test('Telecom refusing to ring (another call has the line) declines the call as busy', async () => {
    const h = await harness()
    h.b.native.telecom.reportIncomingCall = async () => {
      throw new Error('busy')
    }
    await h.ring(IN)
    await h.settle()
    expect(h.gw.last('decline')).toMatchObject({ call_id: IN, reason: 'busy' })
  })

  test('call waiting: the second ring while one is up holds the first, and Telecom is told', async () => {
    const h = await harness()
    const first = await active(h)
    await h.ring(IN)
    expect(h.hub.snapshot().tone).toBe('waiting')
    h.b.fake.telecom('answer', { callId: IN })
    await h.settle()
    expect(telecom(h, first)?.state).toBe('held')
    expect(telecom(h, IN)?.state).toBe('active')
    expect(h.hub.snapshot().calls.map((c) => c.state).sort()).toEqual(['active', 'held'])
    h.b.fake.telecom('unhold', { callId: first }) // a Telecom resume of the held call
    await h.settle()
    expect(h.gw.of('reoffer').length).toBeGreaterThanOrEqual(2)
  })

  test('the system hold and unhold act on the engine (and an echo of our own hold does not)', async () => {
    const h = await harness()
    const id = await active(h)
    h.b.fake.telecom('unhold', { callId: id }) // not held: ignored
    await h.settle()
    expect(h.gw.of('reoffer')).toHaveLength(0)
    h.b.fake.telecom('hold', { callId: id })
    await h.settle()
    expect(h.hub.snapshot().calls[0]?.state).toBe('held')
    expect(telecom(h, id)?.state).toBe('held')
    h.b.fake.telecom('hold', { callId: id }) // already held: ignored
    h.b.fake.telecom('unhold', { callId: id })
    await h.settle()
    expect(h.hub.snapshot().calls[0]?.state).toBe('active')
    expect(telecom(h, id)?.state).toBe('active')
  })

  test('the system mute reaches every call and the screen', async () => {
    const h = await harness()
    const id = await active(h)
    h.b.fake.telecom('mute', { muted: true })
    await h.settle()
    expect(h.media.last.log).toContain('muted:true')
    expect(h.hub.snapshot().calls.find((c) => c.id === id)?.muted).toBe(true)
  })

  test('the audio route events and the route picker', async () => {
    const h = await harness({ native: { routes: { current: 'earpiece', available: ['earpiece', 'speaker', 'bluetooth'] } } })
    h.b.fake.telecom('audioRoute', { current: 'bluetooth', available: ['earpiece', 'bluetooth'] })
    expect(h.hub.snapshot().audio).toEqual({ current: 'bluetooth', available: ['earpiece', 'bluetooth'] })
    const h2 = await harness({ native: { routes: { current: 'earpiece', available: ['earpiece', 'speaker'] } } })
    expect(await h2.hub.setAudioRoute('speaker')).toBe(true)
    expect(h2.hub.snapshot().audio.current).toBe('speaker')
    expect(await h2.hub.setAudioRoute('bluetooth')).toBe(false)
    h2.b.native.telecom.getAudioRoutes = async () => {
      throw new Error('x')
    }
    expect(await h2.hub.setAudioRoute('earpiece')).toBe(true)
  })
})

describe('an outgoing call', () => {
  test('dial -> startOutgoingCall -> call frame -> answered -> setActive; hang up -> bye -> endCall local', async () => {
    const h = await harness()
    const o = await h.hub.dial('(202)')
    expect(o).toEqual({ kind: 'call', id: uuidN(1) })
    await h.settle()
    expect(telecom(h, uuidN(1))).toMatchObject({ state: 'dialing', call: { number: '202' } })
    expect(h.gw.last('call')).toMatchObject({ call_id: uuidN(1), to: '202' })
    h.gw.send('progress', { call_id: uuidN(1), state: 'ringing' })
    await h.settle()
    expect(h.hub.snapshot().tone).toBe('ringback')
    h.gw.send('answered', { call_id: uuidN(1), sdp: 'v=0 far end' })
    await h.settle()
    expect(telecom(h, uuidN(1))?.state).toBe('active')
    expect(h.hub.hangup(uuidN(1))).toBe(true)
    await h.settle()
    expect(h.gw.last('bye')).toMatchObject({ call_id: uuidN(1), reason: 'hung_up' })
    expect(telecom(h, uuidN(1))).toMatchObject({ state: 'ended', endReason: 'local' })
    expect(h.hub.snapshot().recents[0]).toMatchObject({ number: '202', direction: 'out', outcome: 'answered' })
  })

  test('the far end hanging up ends it as remote; a call that failed shows as failed', async () => {
    const h = await harness()
    const id = await active(h)
    h.gw.send('bye', { call_id: id, reason: 'remote_hung_up' })
    await h.settle()
    expect(telecom(h, id)).toMatchObject({ endReason: 'remote' })
    const o = await h.hub.dial('203')
    await h.settle()
    h.gw.send('bye', { call_id: (o as { id: string }).id, reason: 'failed' })
    await h.settle()
    expect(h.hub.snapshot().recents[0]).toMatchObject({ outcome: 'failed' })
  })

  test('mute from the screen reaches the media and Telecom; DTMF goes as the gateway message where the platform cannot', async () => {
    const h = await harness()
    h.media.prepare = (p) => {
      p.dtmf = false
    }
    const id = await active(h)
    expect(h.hub.setMuted(id, true)).toBe(true)
    await h.settle()
    expect(h.media.last.log).toContain('muted:true')
    expect(calls(h)).toContain('PVTelecom.setMuted')
    expect(h.hub.dtmf(id, '5')).toBe(true)
    await h.settle()
    expect(h.gw.last('dtmf')).toMatchObject({ call_id: id, digits: '5' })
    expect(h.hub.dtmf(id, 'x')).toBe(false)
  })

  test('hold, resume, transfer, an attended transfer and park (with its slot) go to the engine', async () => {
    const h = await harness({ script: { answer: (m) => (m.type === 'park' ? { slot: '5901' } : undefined) } })
    const a = await active(h, '202')
    expect(h.hub.hold(a)).toBe(true)
    await h.settle()
    expect(h.hub.snapshot().calls[0]?.state).toBe('held')
    expect(h.hub.resume(a)).toBe(true)
    await h.settle()
    // attended: ask first
    const c = await h.hub.consult(a, '203')
    expect(c.kind).toBe('call')
    const consult = (c as { id: string }).id
    await h.settle()
    expect(h.hub.snapshot().consults).toEqual({ [consult]: a })
    h.gw.send('answered', { call_id: consult, sdp: 'v=0 far' })
    await h.settle()
    expect(h.hub.attend(a, consult)).toBe(true)
    await h.settle()
    expect(h.gw.last('transfer')).toEqual({ call_id: a, replaces: consult })
    h.hub.hangup(a)
    h.hub.hangup(consult)
    await h.settle()
    // blind
    const b = await active(h, '204')
    expect(await h.hub.transfer(b, '205')).toBe(true)
    await h.settle()
    expect(h.gw.last('transfer')).toEqual({ call_id: b, to: '205' })
    // park
    const p = await active(h, '206')
    expect(h.hub.park(p)).toBe(true)
    await h.settle()
    expect(h.hub.snapshot().notices[p]).toEqual({ code: 'parked', slot: '5901' })
    h.hub.hangup(b)
    expect(h.hub.noticeFor(p)).toContain('5901')
    expect(h.hub.noticeFor('nope')).toBeUndefined()
    // an unknown call is refused, not thrown
    expect(h.hub.hold('nope')).toBe(false)
  })

  test('pickup of a parked slot dials it; with no session it is refused', async () => {
    const h = await harness()
    expect(h.hub.pickup('5901')).toMatchObject({ kind: 'call' })
    await h.settle()
    expect(h.gw.last('pickup')).toMatchObject({ slot: '5901' })
    expect(h.hub.pickup('!')).toEqual({ kind: 'refused', reason: 'invalid' })
    const none = await harness({ paired: false })
    expect(none.hub.pickup('5901')).toEqual({ kind: 'refused', reason: 'not_paired' })
  })

  test('actions with no session are refused without throwing', async () => {
    const h = await harness({ paired: false })
    for (const f of [() => h.hub.answer('x'), () => h.hub.decline('x'), () => h.hub.hangup('x'), () => h.hub.setMuted('x', true), () => h.hub.hold('x'), () => h.hub.resume('x'),
      () => h.hub.dtmf('x', '1'), () => h.hub.attend('x', 'y'), () => h.hub.park('x')]) expect(f()).toBe(false)
    expect(await h.hub.transfer('x', '1')).toBe(false)
    expect(await h.hub.dial('202')).toEqual({ kind: 'refused', reason: 'not_paired' })
  })

  test('refusals from the engine are named: no connection, too many calls', async () => {
    const h = await harness()
    h.gw.shim?.drop(4401) // a dropped link: the client reconnects, and until then dialing says offline
    await h.settle()
    h.hub.reconnect()
    await h.clock.advance(5000)
    const many = [await h.hub.dial('201'), await h.hub.dial('202'), await h.hub.dial('203'), await h.hub.dial('204')]
    expect(many.at(-1)).toEqual({ kind: 'refused', reason: 'too_many' })
  })
})

describe('911 and route()', () => {
  test.each(['911', '9-911', '9911', '+911', '(911)', 'tel:911', '8911'])(
    'dialing %s on a phone with service opens the phone dialer and NEVER reaches the gateway, the engine or Telecom',
    async (typed) => {
      const h = await harness()
      const framesBefore = h.gw.frames.length
      const socketCalls = h.b.fake.calls.filter((c) => c[0] === 'PVSocket.send').length
      const asked = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
      const o = await h.hub.dial(typed)
      await h.settle()
      expect(o).toEqual({ kind: 'phone', number: '911' })
      expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
      expect(h.gw.frames.length).toBe(framesBefore)
      expect(h.b.fake.calls.filter((c) => c[0] === 'PVSocket.send')).toHaveLength(socketCalls)
      expect(callFrames(h)).toEqual([])
      expect(h.b.fake.telecomCalls.size).toBe(0)
      expect(h.media.made).toHaveLength(0)
      expect(h.hub.snapshot().calls).toEqual([])
      expect(h.uuids).toEqual([])
      expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asked) // not even asked first
    },
  )

  test('the handoff needs no pairing, no session and no connection', async () => {
    const h = await harness({ paired: false })
    expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
    const offline = await harness()
    offline.hub.dispose()
    expect(await offline.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
  })

  test('with emergency-only service, or airplane mode (Android\'s dialer turns the radio on), it still hands off', async () => {
    const h = await harness({ native: { cellular: { serviceState: 'emergency_only' } } })
    expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
    const air = await harness({ native: { cellular: { serviceState: 'out_of_service', airplaneMode: true } } })
    expect(await air.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
    expect(callFrames(air)).toEqual([])
  })

  test("Android's own verdict adds a number (112 on a phone that says so) and it is handed off as dialed", async () => {
    const h = await harness({ native: { emergencyNumbers: ['112'] } })
    expect(await h.hub.dial('112')).toEqual({ kind: 'phone', number: '112' })
    expect(callFrames(h)).toEqual([])
    // and it does not stick: 112 on a phone that does not say so is an ordinary extension
    h.b.native.device.isEmergencyNumber = async () => false
    expect((await h.hub.dial('112')).kind).toBe('call')
  })

  test('a cellular state that cannot be read, or hangs, never holds an emergency number up: it is handed off', async () => {
    const h = await harness()
    h.b.native.device.getCellularState = () => new Promise(() => undefined)
    const pending = h.hub.dial('911')
    await settle(2)
    await h.clock.advance(1000)
    expect(await pending).toEqual({ kind: 'phone', number: '911' })
    h.b.native.device.getCellularState = async () => {
      throw new Error('boom')
    }
    h.b.native.device.isEmergencyNumber = async () => {
      throw new Error('boom')
    }
    expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
    expect(callFrames(h)).toEqual([])
  })

  test('a phone with no telephony, or no service, places 911 over PhotonVox at once (voip911), with no permission asked first', async () => {
    for (const cellular of [{ hasTelephony: false }, { serviceState: 'out_of_service' as const }, { serviceState: 'power_off' as const }]) {
      const h = await harness({ native: { cellular } })
      h.b.fake.telecomPermissions.microphone = 'denied'
      const asks = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
      const o = await h.hub.dial('911')
      expect(o.kind).toBe('call')
      await h.settle()
      expect(h.gw.last('call')).toMatchObject({ to: '911' })
      expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', '911'])
      expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asks)
      expect(h.hub.snapshot().calls[0]).toMatchObject({ emergency: true })
    }
  })

  test('a voip911 call whose microphone is refused goes on without it, and the person is told', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } } })
    h.media.prepare = (p) => {
      p.fail.microphone = Object.assign(new Error('denied'), { what: 'microphone' })
    }
    const o = await h.hub.dial('911')
    await h.settle()
    const id = (o as { id: string }).id
    expect(h.gw.last('call')).toMatchObject({ call_id: id, to: '911' })
    expect(h.hub.snapshot().notices[id]).toMatchObject({ code: 'no_microphone' })
    expect(h.hub.snapshot().calls[0]).toMatchObject({ noMicrophone: true })
  })

  test('911 when this phone is not connected says to call from another phone, never queues for later', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } }, paired: false })
    expect(await h.hub.dial('911')).toEqual({ kind: 'refused', reason: 'not_paired' })
  })

  test('the emergency handoff appears in Recents and can never be called back', async () => {
    const h = await harness()
    await h.hub.dial('911')
    const r = h.hub.snapshot().recents[0]
    expect(r).toMatchObject({ number: '911', outcome: 'phone_dialer', emergency: true })
    const opened = h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer').length
    expect(await h.hub.callBack((r as { id: string }).id)).toEqual({ kind: 'refused', reason: 'emergency' })
    expect(h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')).toHaveLength(opened)
    expect(callFrames(h)).toEqual([])
  })

  test('an emergency call placed over PhotonVox is never called back either', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } } })
    const o = await h.hub.dial('911')
    await h.settle()
    h.hub.hangup((o as { id: string }).id)
    await h.settle()
    const r = h.hub.snapshot().recents.find((x) => x.emergency)
    expect(r).toBeDefined()
    expect(await h.hub.callBack((r as { id: string }).id)).toEqual({ kind: 'refused', reason: 'emergency' })
    expect(await h.hub.callBack('nope')).toEqual({ kind: 'refused', reason: 'invalid' })
    expect(h.gw.of('call')).toHaveLength(1)
  })

  test('933 (the address test) and the test number follow 911; the test number exists in debug builds only', async () => {
    const dbg = await harness({ testNumber: '+15550100911', debug: true })
    expect(await dbg.hub.dial('933')).toEqual({ kind: 'phone', number: '933' })
    expect(await dbg.hub.dial('+15550100911')).toEqual({ kind: 'phone', number: '15550100911' })
    const rel = await harness({ testNumber: '+15550100911', debug: false })
    const o = await rel.hub.dial('+15550100911')
    expect(o.kind).toBe('call') // an ordinary number in a release build
    expect(rel.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', '+15550100911'])
    expect(routeConfig({ debug: false, testNumber: '+15550100911' }).testNumber).toBeUndefined()
    expect(routeConfig({ debug: true, testNumber: '+15550100911' }).testNumber).toBe('+15550100911')
    expect(routeConfig({ debug: true }).testNumber).toBeUndefined()
    expect(routeConfig({ debug: true, testNumber: '  ' }).testNumber).toBeUndefined()
  })

  test('a feature code that contains 911 is not an emergency call, and a bad number is refused', async () => {
    const h = await harness()
    expect((await h.hub.dial('*911')).kind).toBe('call')
    expect(await h.hub.dial('abc')).toEqual({ kind: 'refused', reason: 'invalid' })
    expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', '911'])
  })

  test('a failing system dialer is said at once', async () => {
    const h = await harness()
    h.b.native.device.openDialer = async () => {
      throw new Error('no dialer')
    }
    expect(await h.hub.dial('911')).toEqual({ kind: 'refused', reason: 'dialer_failed' })
    expect(h.hub.snapshot().recents.filter((r) => r.emergency)).toEqual([])
  })

  test('the device state is read fresh at each dial (no stale emergency verdict, no stale cellular state)', async () => {
    const h = await harness({ native: { emergencyNumbers: ['112'] } })
    expect((await h.hub.dial('112')).kind).toBe('phone')
    h.b.fake.cellular = { hasTelephony: false, serviceState: 'out_of_service', airplaneMode: false, simState: 'absent' }
    const o = await h.hub.dial('911')
    expect(o.kind).toBe('call')
    h.b.fake.cellular = { hasTelephony: true, serviceState: 'in_service', airplaneMode: false, simState: 'ready' }
    expect((await h.hub.dial('911')).kind).toBe('phone')
  })
})

describe('permissions', () => {
  test('an ordinary call needs the microphone: refused in words when it is denied, and it asks again each time', async () => {
    const h = await harness()
    h.media.permission = 'prompt'
    h.b.fake.telecomPermissions.microphone = 'denied'
    expect(await h.hub.dial('202')).toEqual({ kind: 'refused', reason: 'microphone' })
    expect(h.hub.snapshot().micDenied).toBe(true)
    h.b.fake.telecomPermissions.microphone = 'granted'
    expect((await h.hub.dial('202')).kind).toBe('call')
    expect(h.hub.snapshot().micDenied).toBe(false)
  })

  test('nothing is asked while the microphone is already allowed (the full-screen-intent page must not open on every call)', async () => {
    const h = await harness()
    const asked = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
    await h.hub.dial('202')
    await h.hub.dial('203')
    expect(await h.hub.requestMicrophone()).toBe(true)
    expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asked)
  })

  test('a media adapter that cannot say reads as not allowed, so Telecom is asked', async () => {
    const h = await harness()
    h.media.microphone = async () => {
      throw new Error('x')
    }
    const asked = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
    expect(await h.hub.requestMicrophone()).toBe(true)
    expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asked + 1)
  })

  test('a native side that cannot say lets the call try (the media reports a microphone it cannot get)', async () => {
    const h = await harness()
    h.media.permission = 'prompt'
    h.b.native.telecom.requestPermissions = async () => {
      throw new Error('x')
    }
    ;(h.hub as unknown as { permissionsAsked: unknown }).permissionsAsked = undefined
    expect((await h.hub.dial('202')).kind).toBe('call')
    await expect(h.hub.ensurePermissions()).rejects.toThrow('x')
  })

  test('requestMicrophone (the media adapter\'s) asks Telecom each time', async () => {
    const h = await harness()
    h.media.permission = 'prompt'
    expect(await h.hub.requestMicrophone()).toBe(true)
    h.b.fake.telecomPermissions.microphone = 'denied'
    expect(await h.hub.requestMicrophone()).toBe(false)
  })
})

describe('sign-out and the wipe', () => {
  test('sign out hangs up, stops the engine, deletes the key and the record, clears the store, stops the foreground service', async () => {
    const h = await harness()
    await h.hub.setStayConnected(true)
    const id = await active(h)
    expect(h.b.fake.aliases.size).toBe(1)
    expect(h.b.fake.store.size).toBeGreaterThan(5)
    const sockets = [...h.b.fake.sockets.values()]
    await h.hub.signOut()
    await h.settle()
    expect(h.gw.last('bye')).toMatchObject({ call_id: id, reason: 'hung_up' })
    expect(telecom(h, id)?.state).toBe('ended')
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(h.b.fake.foreground.running).toBe(false)
    expect(calls(h)).toEqual(expect.arrayContaining(['PVSecureStore.clear', 'PVKeystore.deleteKey', 'PVForeground.stop']))
    expect(sockets.every((s) => s.state === 'closed')).toBe(true)
    const s = h.hub.snapshot()
    expect(s).toMatchObject({ phase: 'unpaired', line: undefined, link: 'off', calls: [], recents: [], stayConnected: false })
    expect(s.config?.apiOrigin).toBe(API) // back to the build's own values
    expect(h.hub.dispose).toBeDefined()
    // nothing connects again by itself
    const connects = h.gw.connects
    await h.clock.advance(120_000)
    expect(h.gw.connects).toBe(connects)
  })

  test('sign out with no call up, and sign out when not paired, are fine', async () => {
    const h = await harness()
    await h.hub.signOut()
    expect(h.hub.snapshot().phase).toBe('unpaired')
    await h.hub.signOut()
    expect(h.hub.snapshot().phase).toBe('unpaired')
  })

  test('a wipe that cannot finish says so and still stops everything it can', async () => {
    const h = await harness()
    h.b.native.secureStore.clear = async () => {
      throw new Error('disk')
    }
    h.b.native.keystore.deleteKey = async () => {
      throw new Error('keystore')
    }
    await h.hub.signOut()
    const s = h.hub.snapshot()
    expect(s.phase).toBe('unpaired')
    expect(s.banner).toMatchObject({ kind: 'wipe_failed', text: expect.stringContaining('store') })
    expect(h.b.fake.foreground.running).toBe(false)
    expect(h.hub.snapshot().link).toBe('off')
  })

  test('"signed out" from the gateway (4410) wipes everything by itself, and says why', async () => {
    const h = await harness()
    h.gw.shim?.drop(4410)
    await h.settle()
    await h.clock.advance(10)
    const s = h.hub.snapshot()
    expect(s.phase).toBe('unpaired')
    expect(s.banner).toMatchObject({ kind: 'signed_out' })
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(h.b.fake.foreground.running).toBe(false)
    await h.clock.advance(120_000)
    expect(h.gw.connects).toBe(1)
  })

  test('a signed_out message wipes too; an emergency call up waits for the call to end first', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } } })
    const o = await h.hub.dial('911')
    await h.settle()
    h.gw.send('signed_out', { reason: 'revoked' })
    await h.settle()
    expect(h.hub.snapshot().phase).toBe('paired') // the 911 call is not cut off
    expect(h.b.fake.aliases.size).toBe(1)
    h.hub.hangup((o as { id: string }).id)
    await h.settle()
    await h.clock.advance(10)
    expect(h.hub.snapshot().phase).toBe('unpaired')
    expect(h.b.fake.aliases.size).toBe(0)
  })

  test('the wipe lets go of a reply that comes after it', async () => {
    const h = await harness()
    await h.hub.signOut()
    expect(h.hub.setMuted('x', true)).toBe(false)
    expect(await h.hub.dial('202')).toEqual({ kind: 'refused', reason: 'not_paired' })
  })
})

describe('the link', () => {
  test('4401 for a minute is "not recognized" (never a wipe) and Try again reconnects', async () => {
    let refuse = true
    const h = await harness({ script: { onConnect: () => (refuse ? 4401 : 'ready') } })
    await h.clock.advance(90_000)
    expect(h.hub.snapshot().link).toBe('not_recognized')
    expect(h.hub.snapshot().banner).toMatchObject({ kind: 'not_recognized' })
    expect(h.hub.snapshot().phase).toBe('paired')
    expect(h.b.fake.aliases.size).toBe(1)
    refuse = false
    h.hub.reconnect()
    await h.clock.advance(100)
    expect(h.hub.snapshot()).toMatchObject({ link: 'ready', banner: undefined })
  })

  test('4409 is "in use on another device"; Use it here takes the line back', async () => {
    const h = await harness()
    h.gw.shim?.drop(4409)
    await h.settle()
    expect(h.hub.snapshot()).toMatchObject({ link: 'replaced', banner: { kind: 'replaced' } })
    h.hub.reconnect()
    await h.clock.advance(100)
    expect(h.hub.snapshot().link).toBe('ready')
  })

  test('a dropped link reconnects by itself and the person sees Connecting then Connected', async () => {
    const h = await harness()
    h.gw.shim?.drop(1006)
    await h.settle()
    expect(CallingHub.linkText(h.hub.snapshot().link)).toBe('Connecting...')
    await h.clock.advance(3000)
    expect(CallingHub.linkText(h.hub.snapshot().link)).toBe('Connected')
    expect(h.gw.connects).toBe(2)
  })

  test('the connection reads in words', () => {
    expect(['ready', 'connecting', 'waiting', 'not_recognized', 'replaced', 'signed_out', 'stopped', 'idle', 'off', 'x'].map((s) => CallingHub.linkText(s))).toEqual([
      'Connected', 'Connecting...', 'Connecting...', 'Not recognized', 'In use on another device', 'Signed out', 'Not connected', 'Not connected', 'Not connected', 'Not connected',
    ])
  })

  test('a new network drops the old socket so the client reconnects; the same network does not', async () => {
    const h = await harness()
    h.network.emit({ connected: true, type: 'wifi' }) // the first report only says where we are
    await h.clock.advance(10)
    expect(h.gw.connects).toBe(1)
    h.network.emit({ connected: true, type: 'wifi' })
    await h.clock.advance(10)
    expect(h.gw.connects).toBe(1)
    h.network.emit({ connected: true, type: 'cellular' })
    await h.clock.advance(3000)
    expect(h.gw.connects).toBe(2)
    expect(h.hub.snapshot().link).toBe('ready')
    h.network.emit({ connected: false, type: 'none' })
    await h.clock.advance(10)
    expect(h.gw.connects).toBe(2)
    h.network.emit({ connected: true, type: 'wifi' })
    await h.clock.advance(3000)
    expect(h.gw.connects).toBe(3)
  })

  test('a call survives a network change: the engine resumes it on the new session', async () => {
    const h = await harness({ script: { calls: () => [{ call_id: uuidN(1), state: 'active' }] as never } })
    const id = await active(h)
    h.network.emit({ connected: true, type: 'wifi' })
    h.network.emit({ connected: true, type: 'cellular' })
    await h.clock.advance(3000)
    expect(h.hub.snapshot().link).toBe('ready')
    expect(h.hub.snapshot().calls.map((c) => c.id)).toContain(id)
    expect(h.gw.of('connect')[1]?.body).toMatchObject({ resume: [id] })
  })

  test('an unlinked network monitor and a network change before pairing do nothing', async () => {
    const h = await harness({ paired: false })
    h.network.emit({ connected: true, type: 'wifi' })
    h.network.emit({ connected: true, type: 'cellular' })
    await h.settle()
    expect(h.hub.snapshot().phase).toBe('unpaired')
  })

  test('a push message makes sure the session is up', async () => {
    const h = await harness()
    h.hub.setVisible(false)
    await h.settle()
    expect(h.hub.snapshot().link).toBe('stopped')
    h.b.fake.pushMessage({ type: 'call' })
    await h.clock.advance(10)
    expect(h.hub.snapshot().link).toBe('ready')
  })
})

describe('stay connected', () => {
  test('on: permissions, the foreground service with its notification, the setting kept; off: stopped and forgotten', async () => {
    const h = await harness()
    await h.hub.setStayConnected(true)
    expect(h.b.fake.foreground).toMatchObject({ running: true, title: 'PhotonVox is connected' })
    expect(h.b.fake.store.get('stay_connected')).toBe('1')
    expect(h.hub.snapshot().stayConnected).toBe(true)
    await h.hub.setStayConnected(false)
    expect(h.b.fake.foreground.running).toBe(false)
    expect(h.b.fake.store.has('stay_connected')).toBe(false)
    expect(h.hub.snapshot().stayConnected).toBe(false)
  })

  test('a failing foreground service is reported to the caller and leaves the setting off', async () => {
    const h = await harness()
    h.b.native.foreground.start = async () => {
      throw new Error('not allowed')
    }
    await expect(h.hub.setStayConnected(true)).rejects.toThrow('not allowed')
    expect(h.hub.snapshot().stayConnected).toBe(false)
    expect(h.b.fake.store.has('stay_connected')).toBe(false)
  })

  test('in the background the socket rests unless the person chose to stay connected, or a call is up', async () => {
    const h = await harness()
    h.hub.setVisible(false)
    await h.settle()
    expect(h.hub.snapshot().link).toBe('stopped')
    h.hub.setVisible(true)
    await h.clock.advance(100)
    expect(h.hub.snapshot().link).toBe('ready')
    const id = await active(h)
    h.hub.setVisible(false)
    await h.settle()
    expect(h.hub.snapshot().link).toBe('ready')
    expect(h.hub.snapshot().calls.map((c) => c.id)).toEqual([id])
    h.hub.hangup(id)
    await h.settle()

    await h.hub.setStayConnected(true)
    h.hub.setVisible(false)
    await h.settle()
    expect(h.hub.snapshot().link).toBe('ready')
    await h.hub.setStayConnected(false) // not visible: it rests now
    await h.settle()
    expect(h.hub.snapshot().link).toBe('stopped')
    h.hub.setVisible(true)
    await h.clock.advance(100)
  })

  test('the app opening on a phone that stays connected starts the foreground service again', async () => {
    const h = await harness()
    await h.hub.setStayConnected(true)
    h.hub.dispose()
    await h.hub.signOut().catch(() => undefined)
    const h2 = await harness()
    await h2.b.native.secureStore.set('stay_connected', '1')
    h2.hub.dispose()
    const second = new CallingHub(h2.hub['d'])
    await second.init()
    expect(h2.b.fake.foreground.running).toBe(true)
    expect(second.snapshot().stayConnected).toBe(true)
    second.dispose()
  })

  test('visibility and stay-connected before pairing do nothing', async () => {
    const h = await harness({ paired: false })
    h.hub.setVisible(false)
    h.hub.setVisible(true)
    expect(h.hub.snapshot().phase).toBe('unpaired')
  })
})

describe('presence', () => {
  test('the People list watches while it shows: one watch for any number of screens, an unwatch after the last', async () => {
    const h = await harness({ script: { answer: (m) => (m.type === 'presence_watch' ? { states: [{ extension: '202', state: 'available', since: '2026-12-20T15:00:00.000Z' }], parked: [{ slot: '5901', since: '2026-12-20T15:00:00.000Z' }] } : undefined) } })
    const a = h.hub.watchPresence()
    const b = h.hub.watchPresence()
    await h.settle()
    expect(h.gw.of('presence_watch')).toHaveLength(1)
    expect(h.hub.snapshot().presence).toMatchObject({ status: 'live', states: { '202': { state: 'available' } }, parked: [{ slot: '5901' }] })
    a()
    a() // twice is once
    expect(h.gw.of('presence_unwatch')).toHaveLength(0)
    b()
    await h.settle()
    expect(h.gw.of('presence_unwatch')).toHaveLength(1)
  })

  test('a watch asked before pairing starts when the session does', async () => {
    const h = await harness({ paired: false })
    const off = h.hub.watchPresence()
    await h.pair()
    await h.clock.advance(10)
    expect(h.gw.of('presence_watch')).toHaveLength(1)
    off()
  })
})

describe('notices and snapshot', () => {
  test('the engine\'s notices reach the snapshot, and times are kept for the timer', async () => {
    const h = await harness()
    h.media.prepare = (p) => {
      p.fail.microphone = Object.assign(new Error('denied'), { what: 'microphone' })
    }
    const o = await h.hub.dial('202')
    await h.settle()
    const id = (o as { id: string }).id
    expect(h.hub.snapshot().notices[id]).toMatchObject({ code: 'media_failed', what: 'microphone' })
    expect(h.hub.noticeFor(id)).toContain('microphone')
    expect(h.hub.snapshot().times[id]?.startedAt).toBeDefined()
  })

  test('subscribers hear every change and can leave', async () => {
    const h = await harness()
    let n = 0
    const off = h.hub.subscribe(() => n++)
    await h.ring(IN)
    expect(n).toBeGreaterThan(0)
    off()
    const before = n
    h.hub.hangup(IN)
    expect(n).toBe(before)
    expect(h.hub.snapshot()).toBe(h.hub.snapshot())
  })

  test('the developer settings\' new configuration reaches the snapshot', async () => {
    const h = await harness()
    const config = h.hub.snapshot().config
    if (config === undefined) throw new Error('no config')
    h.hub.setConfig({ ...config, apiOrigin: 'https://x.example' })
    expect(h.hub.snapshot().config?.apiOrigin).toBe('https://x.example')
  })

  test('the app starts over Kotlin stubs that all say not_implemented, without crashing', async () => {
    const hub = new CallingHub({ bundle: stubNative(), media: new FakeMedia(), clock: new FakeClock(), uuid: () => uuidN(1), fetch: (async () => {
      throw new Error('x')
    }) as never })
    await hub.init()
    expect(hub.snapshot().phase).toBe('unpaired')
    expect(await hub.dial('911')).toEqual({ kind: 'refused', reason: 'dialer_failed' })
    expect(await hub.pair('ABCD2345')).toMatchObject({ ok: false })
    hub.dispose()
  })
})

describe('telecomReason', () => {
  test.each([
    ['hung_up', 'out', 'local'], ['transferred', 'out', 'local'], ['parked', 'in', 'local'], ['remote_hung_up', 'in', 'remote'],
    ['declined', 'in', 'rejected'], ['declined', 'out', 'remote'], ['answered_elsewhere', 'in', 'answered_elsewhere'], ['caller_gone', 'in', 'missed'],
    ['timeout', 'in', 'missed'], ['timeout', 'out', 'error'], ['failed', 'out', 'error'], ['signed_out', 'in', 'error'], ['lost', 'out', 'error'],
    [undefined, 'out', 'error'],
  ] as const)('%s (%s) -> %s', (reason, direction, expected) => {
    expect(telecomReason(reason, direction)).toBe(expected)
  })
})

describe('911 with the app\'s real media wiring (rnMedia asking the hub for the microphone)', () => {
  // as createHub wires it: the network-list wait (ordinaryWaitMs) is 0 while an emergency call is up
  const wired = (webrtc: ReturnType<typeof fakeWebrtc>, ordinaryWaitMs = 0) => (hub: () => CallingHub) =>
    rnMedia({
      webrtc: webrtc.api, requestMicrophone: () => hub().requestMicrophone(), networkSettleMs: () => (hub().emergencyUp() ? 0 : ordinaryWaitMs),
    })

  test('a voip911 call with the microphone not yet allowed is sent at once: no permission flow, no waiting on a dialog, receive-only and said so', async () => {
    const w = fakeWebrtc('prompt')
    const h = await harness({ native: { cellular: { hasTelephony: false } }, media: wired(w) })
    // as if the system's permission dialog were open and unanswered
    h.b.native.telecom.requestPermissions = () => new Promise(() => undefined)
    const asked = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
    const o = await h.hub.dial('911')
    expect(o.kind).toBe('call')
    await h.settle()
    await h.clock.advance(100)
    expect(h.gw.last('call')).toMatchObject({ to: '911' })
    expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asked)
    expect(w.gotUserMedia).toBe(0)
    expect(h.hub.snapshot().notices[(o as { id: string }).id]).toMatchObject({ code: 'no_microphone' })
    expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', '911'])
  })

  test('a voip911 call does not wait for the phone\'s network list; an ordinary call does (the 400 ms wait is never taken by 911)', async () => {
    const w = fakeWebrtc('granted')
    const h = await harness({ native: { cellular: { hasTelephony: false } }, media: wired(w, 400) })
    const t0 = Date.now()
    await h.hub.dial('911')
    await h.settle()
    expect(h.gw.last('call')).toMatchObject({ to: '911' })
    expect(Date.now() - t0).toBeLessThan(300)
  })

  test('with the microphone already allowed, the voip911 call carries it', async () => {
    const w = fakeWebrtc('granted')
    const h = await harness({ native: { cellular: { hasTelephony: false } }, media: wired(w) })
    h.b.native.telecom.requestPermissions = () => new Promise(() => undefined)
    const o = await h.hub.dial('911')
    await h.settle()
    expect(h.gw.last('call')).toMatchObject({ to: '911' })
    expect(w.gotUserMedia).toBe(1)
    expect(h.hub.snapshot().notices[(o as { id: string }).id]).toBeUndefined()
  })

  test('an ordinary call still asks for the microphone first (the control: the same wiring waits for the permission)', async () => {
    const w = fakeWebrtc('prompt')
    const h = await harness({ media: wired(w) })
    type Granted = Awaited<ReturnType<typeof h.b.native.telecom.requestPermissions>>
    const granted: Granted = { microphone: 'granted', notifications: 'granted', fullScreenIntent: 'granted', phoneState: 'granted' }
    let answer: ((p: Granted) => void) | undefined
    let first = true
    h.b.native.telecom.requestPermissions = () => {
      if (!first) return Promise.resolve(granted)
      first = false
      return new Promise((resolve) => (answer = resolve))
    }
    const dialing = h.hub.dial('202')
    await h.settle()
    expect(answer).toBeDefined()
    expect(h.gw.of('call')).toHaveLength(0)
    answer?.(granted)
    expect((await dialing).kind).toBe('call')
    await h.settle()
    expect(h.gw.last('call')).toMatchObject({ to: '202' })
  })

  test('Telecom is told an emergency call under a label, never the dialable 911 (placeCall would treat it as the phone\'s own emergency call)', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } } })
    const o = await h.hub.dial('911')
    await h.settle()
    const told = telecom(h, (o as { id: string }).id)?.call
    expect(told).toEqual({ callId: (o as { id: string }).id, number: EMERGENCY_LABEL, name: EMERGENCY_NAME })
    expect(JSON.stringify(told)).not.toMatch(/911/)
    expect(h.gw.last('call')).toMatchObject({ to: '911' })
    // an ordinary call keeps its number
    const n = await h.hub.dial('202')
    await h.settle()
    expect(telecom(h, (n as { id: string }).id)?.call).toMatchObject({ number: '202' })
  })
})

describe('emergency numbers where they must never go', () => {
  test.each(['911', '933', '+911', '9911', '(911)', 'tel:911', '8911'])('a blind transfer to %s is refused and nothing is sent to the gateway', async (to) => {
    const h = await harness()
    const id = await active(h)
    expect(await h.hub.transfer(id, to)).toBe(false)
    await h.settle()
    expect(h.gw.of('transfer')).toEqual([])
    expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', expect.anything()])
  })

  test("the OS's own list and the debug test number are refused as transfer targets too; an ordinary extension still goes", async () => {
    const h = await harness({ native: { emergencyNumbers: ['112'] }, testNumber: '+15550100911', debug: true })
    const id = await active(h)
    expect(await h.hub.transfer(id, '112')).toBe(false)
    expect(await h.hub.transfer(id, '+15550100911')).toBe(false)
    expect(await h.hub.transfer(id, '*911')).toBe(true) // a feature code that merely contains 911
    await h.settle()
    expect(h.gw.of('transfer')).toHaveLength(1)
    expect(h.gw.last('transfer')).toEqual({ call_id: id, to: '*911' })
  })

  test('a call back never opens the phone dialer, even for a number the OS has since said is an emergency number', async () => {
    const numbers: string[] = []
    const h = await harness({ native: { emergencyNumbers: numbers } })
    const id = await active(h, '112')
    h.hub.hangup(id)
    await h.settle()
    const r = h.hub.snapshot().recents.find((x) => x.number === '112')
    expect(r).toMatchObject({ emergency: false })
    numbers.push('112')
    expect(await h.hub.callBack((r as { id: string }).id)).toEqual({ kind: 'refused', reason: 'emergency' })
    expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', expect.anything()])
    expect(h.hub.snapshot().recents.filter((x) => x.outcome === 'phone_dialer')).toEqual([])
  })

  test('Sign out is refused while an emergency call is up, and goes through when it has ended', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } } })
    const o = await h.hub.dial('911')
    await h.settle()
    h.gw.send('answered', { call_id: (o as { id: string }).id, sdp: 'v=0 psap' })
    await h.settle()
    expect(h.hub.emergencyUp()).toBe(true)
    expect(await h.hub.signOut()).toBe(false)
    expect(h.hub.snapshot().phase).toBe('paired')
    expect(h.gw.of('bye')).toEqual([])
    expect(h.b.fake.aliases.size).toBe(1)
    h.hub.hangup((o as { id: string }).id)
    await h.settle()
    expect(h.hub.emergencyUp()).toBe(false)
    expect(await h.hub.signOut()).toBe(true)
    expect(h.hub.snapshot().phase).toBe('unpaired')
  })
})

describe('a pairing link in a release build', () => {
  test('is never sent to a server other than the configured one, and leaves nothing behind', async () => {
    const h = await harness({ paired: false, debug: false })
    const pin = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
    const r = await h.hub.pair(`photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://evil.example')}&p=${encodeURIComponent(pin)}`)
    expect(r).toEqual({ ok: false, message: expect.stringContaining('different server') })
    expect(h.fetched).toEqual([])
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', busy: false })
    // its own server, with a pin, pairs
    const ok = await h.hub.pair(`photonvox://pair?c=ABCD2345&a=${encodeURIComponent(API)}&p=${encodeURIComponent(pin)}`)
    expect(ok).toEqual({ ok: true })
    expect(h.fetched[0]?.url).toBe(`${API}/devices/v1/pair`)
    // and a debug build keeps taking a demo stack's server
    const dbg = await harness({ paired: false, debug: true })
    expect(await dbg.hub.pair(`photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://evil.example')}`)).toEqual({ ok: true })
    expect(dbg.fetched[0]?.url).toBe('https://evil.example/devices/v1/pair')
  })
})
