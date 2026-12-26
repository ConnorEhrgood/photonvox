// The wiring (src/calling/hub.ts) over fakes: pairing, the session, Telecom <-> engine, route() on every dial, the 911 handoff, sign-out and
// the wipe, stay connected, the network. The gateway is packages/calling's scripted one, on the fake PVSocket.

import { fromBase64url, signOutString } from '@photonvox/calling'
import { FakeMedia } from '../../../packages/calling/test/fakePeer'
import { SECURE_KEYS } from '../src/native/contract'
import { stubNative } from '../src/native/fakes'
import { CallingHub, EMERGENCY_LABEL, EMERGENCY_NAME, EXTENSION_LABEL, SIGNED_OUT_UNTOLD, extensionName, telecomReason } from '../src/calling/hub'
import { rnMedia } from '../src/media/rnMedia'
import { routeConfig } from '../src/calling/routeConfig'
import { FakeClock, harness, uuidN, settle, API, DEVICE, GATEWAY_URL, TENANT } from './helpers/harness'
import type { Harness } from './helpers/harness'
import type { GatewayScript } from './helpers/gateway'
import { fakeWebrtc } from './helpers/fakeWebrtc'
import { OIDC_BUILD, TENANT2, TOKEN, callbackFor, line, signInServer, tenant } from './helpers/signinServer'
import type { Routes } from './helpers/signinServer'
import { APP_KEYS } from '../src/pairing/pair'
import { SIGNED_OUT_BY_OTHERS } from '../src/emergency/notice'
import { SIGNIN_MESSAGES } from '../src/ui/text'

const IN = uuidN(900)
/** A gateway that never gets the phone to `ready`. */
const SILENT: GatewayScript = { onConnect: () => 'silent' }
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

  test("a new build's spare pin covers a phone that was paired with one pin; a build that says 'none' uses the ordinary certificate check", async () => {
    const live = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
    const spare = 'ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210+/ZyXwV='
    const link = `photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://api2.vox.example')}&p=${encodeURIComponent(live)}`
    for (const [build, want] of [[[live, spare], [live, spare]], [['none'], []]] as const) {
      const h = await harness({ paired: false, native: { buildConfig: { gatewaySpkiPins: [...build] } } })
      await h.pair(link)
      await h.clock.advance(10)
      expect(h.b.fake.store.get(SECURE_KEYS.pin)).toBe(live)
      expect(h.b.fake.sockets.get(1)?.spkiPinsBase64).toEqual(want)
    }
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

  test("Android's own verdict adds a number (112 on a phone that says so): handed off as dialed when it is not an extension in the directory", async () => {
    const h = await harness({ native: { emergencyNumbers: ['112'] } })
    expect(await h.hub.dial('112')).toEqual({ kind: 'phone', number: '112' })
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '112'])
    expect(callFrames(h)).toEqual([])
    expect(h.b.fake.telecomCalls.size).toBe(0)
    // and it does not stick: 112 on a phone that does not say so is an ordinary extension
    h.b.native.device.isEmergencyNumber = async () => false
    expect((await h.hub.dial('112')).kind).toBe('call')
  })

  describe("112 as a colleague's extension (docs/A1-PLAN.md §11.6): the OS calls it an emergency number, the directory says it is a line", () => {
    const since = '2026-12-20T15:00:00.000Z'
    const directory = (...extensions: string[]) => ({ answer: (m: { type: string }) => (m.type === 'presence_watch' ? { states: extensions.map((extension) => ({ extension, state: 'available', since })), parked: [] } : undefined) })
    const withDirectory = async (extensions: string[], native: { emergencyNumbers: string[] } = { emergencyNumbers: ['112', '999'] }) => {
      const h = await harness({ native, script: directory(...extensions) })
      const off = h.hub.watchPresence()
      await h.settle()
      return { h, off }
    }

    test('in the directory: an ordinary call through PhotonVox to that extension, never the dialer, and Telecom is told a label with no digit', async () => {
      const { h } = await withDirectory(['112', '202'])
      const o = await h.hub.dial('112')
      expect(o.kind).toBe('call')
      await h.settle()
      expect(h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')).toEqual([])
      expect(h.gw.of('call')).toHaveLength(1)
      expect(h.gw.last('call')).toMatchObject({ to: '112' })
      const id = (o as { id: string }).id
      expect(h.hub.snapshot().calls[0]).toMatchObject({ id, emergency: false, remote: { number: '112' } })
      expect(telecom(h, id)?.call.number).toBe(EXTENSION_LABEL)
      expect(telecom(h, id)?.call.name).toBe('Extension 112') // Telecom gets a name (digits are fine in a name, not in the address)
      expect([...h.b.fake.telecomCalls.values()].map((c) => c.call.number).filter((n) => n.includes('112'))).toEqual([]) // 112 never reaches Telecom
      expect(h.b.fake.telecomCalls.size).toBe(1)
      // it answers, holds and ends like any call, and an ordinary extension beside it is unaffected
      h.gw.send('answered', { call_id: id, sdp: 'v=0 far end' })
      await h.settle()
      expect(telecom(h, id)?.state).toBe('active')
      const other = (await h.hub.dial('202')) as { id: string }
      await h.settle()
      expect(telecom(h, other.id)?.call.number).toBe('202')
      h.hub.hangup(id)
      await h.settle()
      expect(telecom(h, id)?.state).toBe('ended')
    })

    test('the name Telecom shows for an extension call is the colleague name when known, else Extension N', () => {
      expect(extensionName({ number: '112' })).toBe('Extension 112')
      expect(extensionName({ number: '112', name: '  ' })).toBe('Extension 112')
      expect(extensionName({ number: '112', name: 'Ada Park' })).toBe('Ada Park')
    })

    test('a path that sends the digits to Telecom is refused by the fake as Kotlin does (so a path that forgot the label fails)', async () => {
      const h = await harness({ native: { emergencyNumbers: ['112'] } })
      await expect(h.b.native.telecom.startOutgoingCall({ callId: 'x', number: '112', name: '' })).rejects.toMatchObject({ code: 'emergency_number' })
      await expect(h.b.native.telecom.startOutgoingCall({ callId: 'x', number: '911', name: '' })).rejects.toMatchObject({ code: 'emergency_number' })
      await expect(h.b.native.telecom.startOutgoingCall({ callId: 'y', number: EXTENSION_LABEL, name: '' })).resolves.toBeUndefined()
      await expect(h.b.native.telecom.startOutgoingCall({ callId: 'z', number: '202', name: '' })).resolves.toBeUndefined()
    })

    test('the number the OS also calls an emergency number but the directory does not hold is still handed off', async () => {
      const { h } = await withDirectory(['112', '202'])
      for (const n of ['999', '1120', '1121', '2112']) {
        // 999 is not a colleague; 1120, 1121 and 2112 are not 112 (and the OS does not call them emergency numbers: ordinary calls)
        const o = await h.hub.dial(n)
        expect(`${n} ${o.kind}`).toBe(`${n} ${n === '999' ? 'phone' : 'call'}`)
      }
      expect(h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')).toEqual([['PVDevice.openDialer', '999']])
      // 112 written with a plus or an outside-line prefix is not the extension either
      h.b.native.device.isEmergencyNumber = async (n) => n === '+112' || n === '9112' || n === '8112'
      for (const n of ['+112', '9112', '8112']) expect(await h.hub.dial(n)).toEqual({ kind: 'phone', number: n })
    })

    test('911 and 933 are never an extension: a directory that holds them changes nothing', async () => {
      const { h } = await withDirectory(['911', '933', '988', '211', '202'], { emergencyNumbers: ['112', '988', '211'] })
      expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
      expect(await h.hub.dial('9911')).toEqual({ kind: 'phone', number: '911' })
      expect(await h.hub.dial('933')).toEqual({ kind: 'phone', number: '933' })
      expect(await h.hub.dial('9933')).toEqual({ kind: 'phone', number: '933' })
      // 988 and N11 codes: the OS decides, as before
      expect(await h.hub.dial('988')).toEqual({ kind: 'phone', number: '988' })
      expect(await h.hub.dial('211')).toEqual({ kind: 'phone', number: '211' })
      expect(callFrames(h)).toEqual([])
      expect(h.b.fake.telecomCalls.size).toBe(0)
    })

    test('with no service, 911 is still carried over PhotonVox and 112 as an extension is an ordinary call (the label, not 112)', async () => {
      const h = await harness({ native: { emergencyNumbers: ['112'], cellular: { serviceState: 'out_of_service' } }, script: directory('112') })
      h.hub.watchPresence()
      await h.settle()
      const o = (await h.hub.dial('112')) as { id: string }
      await h.settle()
      expect(h.hub.snapshot().calls[0]).toMatchObject({ emergency: false })
      expect(h.gw.last('call')).toMatchObject({ to: '112' })
      expect(telecom(h, o.id)?.call.number).toBe(EXTENSION_LABEL)
      const e = (await h.hub.dial('911')) as { id: string }
      await h.settle()
      expect(telecom(h, e.id)?.call.number).toBe(EMERGENCY_LABEL)
    })

    test('the directory is the last one heard: it stays when the People list stops watching, comes from the phone system, and goes with the session', async () => {
      const { h, off } = await withDirectory(['112'])
      off()
      await h.settle()
      expect(h.hub.snapshot().presence.status).toBe('off')
      const o = await h.hub.dial('112')
      expect(o.kind).toBe('call') // known from the last list, even with the watch off
      h.hub.hangup((o as { id: string }).id)
      await h.settle()
      // a phone system whose list does not name 112 leaves it an emergency number
      const gone = await harness({ native: { emergencyNumbers: ['112'] }, script: directory('202') })
      gone.hub.watchPresence()
      await gone.settle()
      expect(await gone.hub.dial('112')).toEqual({ kind: 'phone', number: '112' })
      // signing out empties it
      const { h: h2 } = await withDirectory(['112'])
      await h2.hub.signOut()
      await h2.settle()
      expect(await h2.hub.dial('112')).toEqual({ kind: 'phone', number: '112' })
      expect(h2.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')).toContainEqual(['PVDevice.openDialer', '112'])
    })

    test('a phone system that cannot say who is there leaves 112 an emergency number', async () => {
      const h = await harness({ native: { emergencyNumbers: ['112'] }, script: { answer: (m) => (m.type === 'presence_watch' ? { error: 'engine_unavailable' } : undefined) } })
      h.hub.watchPresence()
      await h.settle()
      expect(await h.hub.dial('112')).toEqual({ kind: 'phone', number: '112' })
    })

    test('a blind transfer to the extension goes through; to 112 where it is not one, it does not', async () => {
      const { h } = await withDirectory(['112', '202'])
      const id = await active(h)
      expect(await h.hub.transfer(id, '112')).toBe(true)
      const { h: h2 } = await withDirectory(['202'])
      const id2 = await active(h2)
      expect(await h2.hub.transfer(id2, '112')).toBe(false)
    })

    test('an attended-transfer consult call to the extension is an ordinary call, registered with Telecom under the label', async () => {
      const { h } = await withDirectory(['112', '202'])
      const a = await active(h, '202')
      const c = await h.hub.consult(a, '112')
      expect(c.kind).toBe('call')
      await h.settle()
      const consult = (c as { id: string }).id
      expect(h.gw.last('call')).toMatchObject({ to: '112' })
      expect(h.hub.snapshot().consults).toEqual({ [consult]: a })
      expect(telecom(h, consult)?.call.number).toBe(EXTENSION_LABEL)
      expect(telecom(h, consult)?.call.name).toBe('Extension 112')
      expect(telecom(h, a)?.call.number).toBe('202')
    })

    test('call back from Recents is an ordinary call to the extension too', async () => {
      const { h } = await withDirectory(['112'])
      const o = (await h.hub.dial('112')) as { id: string }
      await h.settle()
      h.hub.hangup(o.id)
      await h.settle()
      const recent = h.hub.snapshot().recents.find((r) => r.number === '112')
      expect(recent).toBeDefined()
      const back = await h.hub.callBack((recent as { id: string }).id)
      expect(back.kind).toBe('call')
      await h.settle()
      expect(telecom(h, (back as { id: string }).id)?.call.number).toBe(EXTENSION_LABEL)
    })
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

  test('Call tapped twice is one 911 call; a new try later is a new one', async () => {
    const h = await harness({ native: { cellular: { hasTelephony: false } }, script: SILENT })
    const [a, b] = (await Promise.all([h.hub.dial('911'), h.hub.dial('911')])) as Array<{ id: string }>
    expect(b).toEqual(a)
    expect(h.hub.snapshot().calls).toHaveLength(1)
    expect((await h.hub.dial('933')).kind).toBe('call') // another number is another call
    await h.clock.advance(3000)
    expect((await h.hub.dial('911')) as { id: string }).not.toEqual(a)
    expect(h.hub.snapshot().calls).toHaveLength(3)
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

  describe("the phone's dialer can't be opened (December audit, APP-7)", () => {
    test.each([['911', 'no_dialer', '911'], ['9-911', 'dialer_blocked', '911'], ['112', 'no_dialer', '911'], ['933', 'no_dialer', '933']])(
      'dialing %s on a paired phone with service (%s): PhotonVox places the call itself, at once, and says so',
      async (typed, code, to) => {
        const h = await harness({ native: { emergencyNumbers: ['112'] } })
        h.b.fake.telecomPermissions.microphone = 'denied'
        const asked = calls(h).filter((c) => c === 'PVTelecom.requestPermissions').length
        h.b.fake.failNextDialer(code)
        const o = (await h.hub.dial(typed)) as { kind: string; id: string }
        expect(o.kind).toBe('call')
        await h.settle()
        expect(h.gw.of('call')).toHaveLength(1)
        expect(h.gw.last('call')).toMatchObject({ call_id: o.id, to })
        expect(telecom(h, o.id)?.call.number).toBe(EMERGENCY_LABEL) // and Telecom still never gets a number it could dial itself
        expect(h.hub.snapshot().calls[0]).toMatchObject({ id: o.id, emergency: true })
        expect(h.hub.snapshot().dialerFailedCalls).toEqual([o.id])
        expect(calls(h).filter((c) => c === 'PVTelecom.requestPermissions')).toHaveLength(asked) // nothing asked first
        expect(await h.hub.signOut()).toBe(false) // an emergency call like any other
        expect(h.reports.flatMap((r) => r.events).filter((e) => e.type === 'emergency_dial')).toEqual([
          expect.objectContaining({ number: to === '933' ? 'test_933' : 'emergency', route: 'handoff', reason: 'cellular', outcome: 'dialer_failed', fallback: true }),
        ])
        h.hub.hangup(o.id)
        await h.settle()
        // it was one refusal, not a setting: the next 911 tries the dialer first again, and an ordinary call is an ordinary call
        expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
        h.media.permission = 'granted'
        const next = (await h.hub.dial('202')) as { id: string }
        await h.settle()
        expect(h.gw.last('call')).toMatchObject({ to: '202' })
        expect(telecom(h, next.id)?.call.number).toBe('202')
      },
    )

    test('while the line is down the call is placed and waits for the line, as any emergency call does', async () => {
      const h = await harness({ script: SILENT })
      h.b.fake.failNextDialer()
      const o = (await h.hub.dial('911')) as { id: string }
      await h.settle()
      expect(h.hub.snapshot().calls[0]).toMatchObject({ id: o.id, emergency: true })
      expect(callFrames(h)).toEqual([])
    })

    test('a phone that is not paired can only say so', async () => {
      const h = await harness({ paired: false })
      h.b.fake.failNextDialer()
      expect(await h.hub.dial('911')).toEqual({ kind: 'refused', reason: 'dialer_failed' })
      expect(h.hub.snapshot().recents.filter((r) => r.emergency)).toEqual([])
      expect(h.reports).toEqual([]) // no device, nobody to tell
    })

    test('a call back still never opens the dialer nor falls back', async () => {
      const h = await harness()
      h.b.fake.failNextDialer()
      expect(await h.hub.dial('911', { handoff: false })).toEqual({ kind: 'refused', reason: 'emergency' })
      expect(h.gw.of('call')).toEqual([])
    })
  })

  test('a phone that is not paired and reports no service still gets its own dialer: nothing else is left to try', async () => {
    const h = await harness({ paired: false, native: { cellular: { serviceState: 'out_of_service' } } })
    expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
  })

  describe('PhotonVox cannot carry the 911 call (review of APP-7): nobody is left with a call screen that goes away', () => {
    const OUT = { serviceState: 'out_of_service' as const }
    const DOWN: GatewayScript = { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) }
    const dialers = (h: Harness) => h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')

    test("the phone system's engine is down: a phone without service opens its own dialer, and it is said until it is dismissed or 911 is dialed again", async () => {
      const h = await harness({ native: { cellular: OUT }, script: DOWN })
      expect((await h.hub.dial('9911')).kind).toBe('call')
      await h.settle()
      expect(h.hub.snapshot().calls).toEqual([])
      expect(dialers(h)).toEqual([['PVDevice.openDialer', '911']])
      expect(h.hub.snapshot().emergencyFailed).toMatchObject({ number: '911' })
      expect(h.reports.flatMap((r) => r.events).filter((e) => e.type === 'emergency_dial').map((e) => [e.route, e.outcome])).toEqual([['voip911', 'call_placed'], ['handoff', 'dialer_opened']])
      await h.clock.advance(30_000) // once, not again and again
      expect(dialers(h)).toHaveLength(1)
      h.hub.dismissEmergencyFailed()
      expect(h.hub.snapshot().emergencyFailed).toBeUndefined()
      h.gw.script = {}
      await h.hub.dial('911')
      await h.settle()
      expect(h.hub.snapshot().emergencyFailed).toBeUndefined()
      expect(h.gw.of('call')).toHaveLength(2)
    })

    test('a tablet has no dialer to open: it is said, and nothing else happens', async () => {
      const h = await harness({ native: { cellular: { hasTelephony: false } }, script: DOWN })
      await h.hub.dial('911')
      await h.settle()
      expect(dialers(h)).toEqual([])
      expect(h.hub.snapshot()).toMatchObject({ emergencyFailed: { number: '911' }, hasPhone: false })
      await h.hub.signOut()
      expect(h.hub.snapshot().emergencyFailed).toBeUndefined()
    })

    test('the dialer failed first and PhotonVox after it: the two do not hand the call back and forth', async () => {
      const h = await harness({ script: DOWN })
      h.b.fake.failNextDialer()
      await h.hub.dial('911')
      await h.settle()
      expect(dialers(h)).toHaveLength(1)
      expect(h.gw.of('call')).toHaveLength(1)
      expect(h.hub.snapshot().emergencyFailed).toMatchObject({ number: '911' })
    })

    test('a call the person hangs up, and one that was answered, are no failures', async () => {
      const h = await harness({ native: { cellular: OUT } })
      const a = (await h.hub.dial('911')) as { id: string }
      await h.settle()
      h.hub.hangup(a.id)
      await h.settle()
      const b = (await h.hub.dial('911')) as { id: string }
      await h.settle()
      h.gw.send('answered', { call_id: b.id, sdp: 'v=0 far end' })
      await h.settle()
      h.gw.send('bye', { call_id: b.id, reason: 'remote_hung_up' })
      await h.settle()
      expect(h.hub.snapshot().calls).toEqual([])
      expect(h.hub.snapshot().emergencyFailed).toBeUndefined()
      expect(dialers(h)).toEqual([])
    })

    test('signed out by an admin while the call waits for the line: it is still said, on the Pair screen', async () => {
      const h = await harness({ native: { cellular: OUT }, script: SILENT })
      await h.hub.dial('911')
      await h.settle()
      h.gw.shim?.drop(4410)
      await h.settle()
      await h.clock.advance(10)
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', calls: [], emergencyFailed: { number: '911' } })
      expect(dialers(h)).toEqual([['PVDevice.openDialer', '911']])
    })

    test('an ordinary call that fails opens nothing', async () => {
      const h = await harness({ script: DOWN })
      await h.hub.dial('202')
      await h.settle()
      expect(dialers(h)).toEqual([])
      expect(h.hub.snapshot().emergencyFailed).toBeUndefined()
      expect(await h.hub.openPhone('202')).toEqual({ kind: 'refused', reason: 'invalid' })
      expect(dialers(h)).toEqual([])
    })

    test('the line rests (the app was in the back): 911 takes it up again', async () => {
      const h = await harness({ native: { cellular: { hasTelephony: false } } })
      h.hub.setVisible(false)
      expect(h.hub.snapshot().link).toBe('stopped')
      expect((await h.hub.dial('911')).kind).toBe('call')
      await h.settle()
      expect(h.gw.last('call')).toMatchObject({ to: '911' })
    })

    test('the line is between two tries (up to 30 seconds): 911 tries at once', async () => {
      let down = true
      const h = await harness({ native: { cellular: { hasTelephony: false } }, script: { onConnect: () => (down ? 1011 : 'ready') } })
      await h.clock.advance(120_000) // the wait between two tries has grown to 15 seconds or more
      expect(h.hub.snapshot().link).toBe('waiting')
      down = false
      await h.hub.dial('911')
      await h.settle()
      expect(h.gw.last('call')).toMatchObject({ to: '911' }) // the clock has not moved
    })

    test('the engine refuses to try at all: the dialer, whatever service the phone shows; without one, in words', async () => {
      for (const [cellular, want] of [[OUT, { kind: 'phone', number: '911' }], [{ hasTelephony: false }, { kind: 'refused', reason: 'offline' }]] as const) {
        const h = await harness({ native: { cellular } })
        ;(h.hub as unknown as { session: { engine: { dial: unknown } } }).session.engine.dial = () => ({ ok: false, reason: 'offline' })
        expect(await h.hub.dial('911')).toEqual(want)
      }
    })

    test("while the call waits for the line, the person's tap opens the dialer and the call goes on trying", async () => {
      const h = await harness({ native: { cellular: OUT }, script: SILENT })
      const o = (await h.hub.dial('911')) as { id: string }
      await h.settle()
      expect(dialers(h)).toEqual([])
      expect(await h.hub.openPhone('911')).toEqual({ kind: 'phone', number: '911' })
      expect(h.hub.snapshot().calls[0]).toMatchObject({ id: o.id, emergency: true })
      h.b.fake.failNextDialer()
      expect(await h.hub.openPhone('911')).toEqual({ kind: 'refused', reason: 'dialer_failed' })
    })
  })

  test("Recents never calls 911: 112 was a colleague's extension, and before the phone system's list has come the OS calls it an emergency number", async () => {
    for (const cellular of [{}, { serviceState: 'out_of_service' as const }, { hasTelephony: false }]) {
      const h = await harness({ native: { emergencyNumbers: ['112'], cellular } })
      await h.ring(IN, { number: '112', name: 'Ada Park' })
      h.gw.send('cancel', { call_id: IN, reason: 'caller_gone' })
      await h.settle()
      expect(h.hub.snapshot().recents).toMatchObject([{ number: '112', outcome: 'missed', emergency: false }])
      expect(await h.hub.callBack(IN)).toEqual({ kind: 'refused', reason: 'emergency' })
      await h.settle()
      expect(callFrames(h)).toEqual([])
      expect(h.b.fake.calls.filter((c) => c[0] === 'PVDevice.openDialer')).toEqual([])
    }
  })

  describe('what 911 does right now (December audit, APP-2): emergencyPath is what a dial would do', () => {
    const OUT = { serviceState: 'out_of_service' as const }
    test.each([
      ['service, connected', {}, {}, 'dialer'],
      ['service, not connected', {}, { script: SILENT }, 'dialer'],
      ['service, not paired', {}, { paired: false }, 'dialer'],
      ['airplane mode', { ...OUT, airplaneMode: true }, {}, 'dialer'],
      ['emergency calls only', { serviceState: 'emergency_only' as const }, {}, 'dialer'],
      ['no service, connected', OUT, {}, 'photonvox'],
      ['no service, not connected', OUT, { script: SILENT }, 'none'],
      ['no service, not paired (the dialer is the last resort)', OUT, { paired: false }, 'dialer'],
      ['a Wi-Fi tablet, connected', { hasTelephony: false }, {}, 'photonvox'],
      ['a Wi-Fi tablet, not paired', { hasTelephony: false }, { paired: false }, 'none'],
    ] as const)('%s', async (_name, cellular, options, want) => {
      const h = await harness({ ...options, native: { cellular } } as never)
      expect(h.hub.snapshot().emergencyPath).toBe(want)
      const o = await h.hub.dial('911')
      if (want === 'dialer') expect(o.kind).toBe('phone')
      if (want === 'photonvox') expect(o.kind).toBe('call')
      if (want === 'none') expect(h.b.fake.calls).not.toContainEqual(['PVDevice.openDialer', '911'])
    })

    test('it follows the phone: coming back to the app, a new network and the open dialer read the cellular state again', async () => {
      const h = await harness()
      expect(h.hub.snapshot().emergencyPath).toBe('dialer')
      h.b.fake.cellular = { hasTelephony: true, serviceState: 'out_of_service', airplaneMode: false, simState: 'ready' }
      h.hub.setVisible(true)
      await h.settle()
      expect(h.hub.snapshot().emergencyPath).toBe('photonvox')
      h.b.fake.cellular = { hasTelephony: true, serviceState: 'in_service', airplaneMode: false, simState: 'ready' }
      h.network.emit({ connected: true, type: 'cellular' })
      await h.settle()
      expect(h.hub.snapshot().emergencyPath).toBe('dialer')
      h.b.fake.failNextDialer()
      await h.hub.dial('911')
      expect(h.hub.snapshot().emergencyPath).toBe('photonvox') // its dialer did not open: that is what the next words must say
    })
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

  describe('vox-api is told (December audit, APP-4)', () => {
    const signOuts = (h: Harness) => h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/sign-out'))

    test('before the key goes: signed with it, once however often it is tapped, and the push address is dropped', async () => {
      const h = await harness({ native: { pushToken: 'TESTONLY-token-0123456789' } })
      const key = (await h.b.native.keystore.ensureKey([...h.b.fake.aliases][0] as string)).publicKeySpki
      await Promise.all([h.hub.signOut(), h.hub.signOut()])
      expect(signOuts(h)).toHaveLength(1)
      const body = signOuts(h)[0]?.body as { device_id: string; proof: { t: number; sig: string } }
      expect(signOuts(h)[0]?.url).toBe(`${API}/devices/v1/self/sign-out`)
      expect(Object.keys(body).sort()).toEqual(['device_id', 'proof'])
      const pub = await crypto.subtle.importKey('spki', Uint8Array.from(fromBase64url(key) as Uint8Array), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
      const said = new TextEncoder().encode(signOutString(DEVICE, body.proof.t))
      expect(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, pub, Uint8Array.from(fromBase64url(body.proof.sig) as Uint8Array), said)).toBe(true)
      expect(calls(h)).toContain('PVPush.deleteToken')
      expect(await h.b.native.push.getToken()).toBeNull()
      expect(h.b.fake.aliases.size).toBe(0)
      expect(h.b.fake.store.size).toBe(0)
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: undefined, busy: false })
    })

    test.each([[404, 'an older server'], [500, 'a failing server']])('%s (%s): signed out all the same, and the person hears what is left to do', async (status) => {
      const h = await harness({ signOutStatus: status, signOutJson: { detail: 'Not Found' } }) // what FastAPI says for a route it does not have
      expect(await h.hub.signOut()).toBe(true)
      expect(h.b.fake.store.size).toBe(0)
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: { kind: 'signed_out', text: SIGNED_OUT_UNTOLD } })
    })

    test('a phone the server no longer lists (404 from the route itself) has nothing left to do', async () => {
      const h = await harness({ signOutStatus: 404, signOutJson: { detail: 'Not found' } })
      await h.hub.signOut()
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: undefined })
    })

    test('no answer: it waits a few seconds, not longer', async () => {
      const h = await harness({ signOutStatus: 0 })
      h.b.native.push.deleteToken = () => new Promise(() => undefined) // Firebase does not answer either
      const done = h.hub.signOut()
      await h.settle()
      expect(h.hub.snapshot()).toMatchObject({ phase: 'paired', busy: true })
      await h.clock.advance(5000)
      await h.clock.advance(3000)
      expect(await done).toBe(true)
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', busy: false, banner: { text: SIGNED_OUT_UNTOLD } })
      expect(h.b.fake.store.size).toBe(0)
    })

    test("the gateway's own signed_out that follows is not read as an admin's doing", async () => {
      const h = await harness()
      const real = h.hub['d'].fetch
      h.hub['d'].fetch = async (url, init) => {
        if (String(url).endsWith('/self/sign-out')) h.gw.shim?.drop(4410)
        return real(url, init)
      }
      await h.hub.signOut()
      await h.settle()
      expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: undefined })
    })

    test("a sign-out by an admin drops the push address too and asks nothing of vox-api", async () => {
      const h = await harness()
      h.gw.shim?.drop(4410)
      await h.settle()
      await h.clock.advance(10)
      expect(h.hub.snapshot().phase).toBe('unpaired')
      expect(calls(h)).toContain('PVPush.deleteToken')
      expect(signOuts(h)).toEqual([])
    })

    test('911 dialed while signing out stops the sign-out', async () => {
      const h = await harness({ native: { cellular: { hasTelephony: false } } })
      await h.hub.dial('202')
      await h.settle()
      const done = h.hub.signOut()
      await h.hub.dial('911')
      await h.clock.advance(1500)
      await h.clock.advance(2000)
      expect(await done).toBe(false)
      expect(h.hub.snapshot().calls.some((c) => c.emergency)).toBe(true)
      expect(h.b.fake.store.size).toBeGreaterThan(5)
      expect(signOuts(h)).toEqual([])
    })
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
    expect(s.banner).toEqual({ kind: 'signed_out', text: SIGNED_OUT_BY_OTHERS })
    expect(SIGNED_OUT_BY_OTHERS).toMatch(/911 included/u)
    expect(h.b.fake.calls).not.toContainEqual(['PVPush.setSignedOutNotice', true]) // it is on the screen
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(h.b.fake.foreground.running).toBe(false)
    await h.clock.advance(120_000)
    expect(h.gw.connects).toBe(1)
  })

  test('signed out while the app is out of sight: a notification says it, 911 included, until the phone is paired again', async () => {
    const h = await harness()
    await h.hub.setStayConnected(true)
    h.hub.setVisible(false)
    h.gw.send('signed_out', { reason: 'signed_out' })
    await h.settle()
    await h.clock.advance(10)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', banner: { kind: 'signed_out' } })
    const notices = () => h.b.fake.calls.filter((c) => c[0] === 'PVPush.setSignedOutNotice').map((c) => c[1])
    expect(notices()).toEqual([false, true]) // (false: when it was paired)
    h.hub.setVisible(true)
    expect((await h.hub.pair('ABCD2345')).ok).toBe(true)
    await h.settle()
    expect(notices()).toEqual([false, true, false])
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
    expect(await hub.dial('911')).toEqual({ kind: 'refused', reason: 'dialer_failed' }) // not paired: nothing to place it with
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


describe('PhotonID sign-in', () => {
  async function signInHarness(routes: Routes = {}, options: { debug?: boolean; build?: Record<string, string> } = {}) {
    const server = signInServer(routes)
    const h = await harness({
      paired: false, debug: options.debug ?? false, fetchImpl: server.fetch, native: { buildConfig: { ...OIDC_BUILD, ...options.build } },
    })
    return { h, server }
  }
  const steps = (h: Harness): string[] => {
    const seen: string[] = []
    h.hub.subscribe(() => {
      const step = h.hub.snapshot().signIn.step
      if (seen[seen.length - 1] !== step) seen.push(step)
    })
    return seen
  }
  const everything = (h: Harness): string =>
    `${JSON.stringify(h.hub.snapshot())} ${[...h.b.fake.store.values()].join(' ')} ${JSON.stringify(h.b.fake.calls)} ${h.b.fake.browserUrls.join(' ')}`

  test('the snapshot says whether the build has a sign-in, and starts idle', async () => {
    const { h } = await signInHarness()
    expect(h.hub.snapshot().config?.signIn).toEqual({ issuer: 'https://id.vox.example', clientId: '1234567890123', project: '399485154214543363' })
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle' })
    const plain = await harness({ paired: false })
    expect(plain.hub.snapshot().config?.signIn).toBeUndefined()
    expect(await plain.hub.signInStart()).toEqual({ ok: false, message: SIGNIN_MESSAGES.not_set_up })
    expect(plain.b.fake.browserUrls).toEqual([])
  })

  test('Sign in, the browser, the callback: one line enrolls the phone with no code, in order, and the session opens', async () => {
    const { h, server } = await signInHarness()
    const seen = steps(h)
    expect(await h.hub.signInStart()).toEqual({ ok: true })
    expect(h.hub.snapshot().signIn).toEqual({ step: 'browser' })
    expect(h.b.fake.browserUrls).toHaveLength(1)
    expect(await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))).toEqual({ ok: true })
    await h.clock.advance(10)
    const s = h.hub.snapshot()
    expect(seen).toEqual(['starting', 'browser', 'finishing', 'idle'])
    expect(s).toMatchObject({ phase: 'paired', signIn: { step: 'idle' }, line: { user: 'ada', extension: '201', name: 'Ada Park' }, link: 'ready', busy: false })
    expect(s.signIn.message).toBeUndefined()
    expect(h.gw.of('connect')[0]?.body).toMatchObject({ device_id: DEVICE, platform: 'android' })
    expect(h.b.fake.sockets.get(1)?.url).toBe(GATEWAY_URL)
    expect(calls(h)).toContain('PVTelecom.requestPermissions')
    expect(h.gw.refused).toEqual([])
    expect(server.seen.filter((x) => x.url.includes('/devices/v1/pair'))).toEqual([]) // no code was involved
    // the enrollment went to this API with the token; PhotonID never saw it
    const enroll = server.seen.find((x) => x.url === `${API}/tenants/${TENANT}/me/devices`)
    expect(enroll?.headers.authorization).toBe(`Bearer ${TOKEN}`)
    for (const x of server.seen.filter((y) => y.url.startsWith('https://id.vox.example'))) expect(x.headers.authorization).toBeUndefined()
    // the token is nowhere: not the snapshot, the store, a native call or a URL
    expect(everything(h)).not.toContain('HUB-SIGNATURE-PART')
    expect(h.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
  })

  test('two lines: the person picks; the token waits in memory only, and the pick enrolls that line', async () => {
    const { h } = await signInHarness({
      [`GET ${API}/me`]: { json: { tenants: [tenant(TENANT, 'Hickory Church'), tenant(TENANT2, 'Second Org')] } },
      [`GET ${API}/tenants/${TENANT2}/me/lines`]: { json: { lines: [line({ user: 'bob', extension: '305', name: 'Bob Lee' })], gateway: true } },
      [`POST ${API}/tenants/${TENANT2}/me/devices`]: {
        status: 201, json: { device_id: DEVICE, gateway_url: GATEWAY_URL, line: { user: 'bob', extension: '305', name: 'Bob Lee' } },
      },
    })
    const seen = steps(h)
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    const s = h.hub.snapshot()
    expect(s.phase).toBe('unpaired')
    expect(s.signIn.step).toBe('choose')
    expect(s.signIn.choices).toEqual([
      { tenantId: TENANT, userKey: 'ada', label: '201 Ada Park', org: 'Hickory Church' },
      { tenantId: TENANT2, userKey: 'bob', label: '305 Bob Lee', org: 'Second Org' },
    ])
    expect(everything(h)).not.toContain('HUB-SIGNATURE-PART')
    expect(h.b.fake.aliases.size).toBe(0) // nothing is enrolled until the person picks
    expect(await h.hub.signInChoose(1)).toEqual({ ok: true })
    await h.clock.advance(10)
    expect(seen).toEqual(['starting', 'browser', 'finishing', 'choose', 'finishing', 'idle'])
    expect(h.hub.snapshot()).toMatchObject({ phase: 'paired', line: { user: 'bob', extension: '305' } })
    expect(h.b.fake.store.get('tenant_id')).toBe(TENANT2)
    expect(everything(h)).not.toContain('HUB-SIGNATURE-PART')
    // a pick that does not exist, or a second pick, does nothing
    expect(await h.hub.signInChoose(0)).toEqual({ ok: false, message: SIGNIN_MESSAGES.expired })
  })

  test('a pick out of range, with no list up, says the sign-in is over and sends nothing', async () => {
    const { h, server } = await signInHarness()
    expect(await h.hub.signInChoose(0)).toEqual({ ok: false, message: SIGNIN_MESSAGES.expired })
    expect(server.seen).toEqual([])
  })

  test('Cancel in the browser forgets the pending sign-in; a callback after it is ignored without a word', async () => {
    const { h, server } = await signInHarness()
    await h.hub.signInStart()
    const cb = callbackFor(h.b.fake.browserUrls)
    await h.hub.signInCancel()
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle' })
    expect(h.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
    const before = server.seen.length
    expect(await h.hub.signInFinish(cb)).toEqual({ ok: true })
    expect(server.seen).toHaveLength(before)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', signIn: { step: 'idle' } })
    expect(h.hub.snapshot().signIn.message).toBeUndefined()
    // and Sign in works again
    expect(await h.hub.signInStart()).toEqual({ ok: true })
  })

  test('Cancel from the list of lines drops the token', async () => {
    const { h, server } = await signInHarness({
      [`GET ${API}/me`]: { json: { tenants: [tenant(TENANT, 'A'), tenant(TENANT2, 'B')] } },
      [`GET ${API}/tenants/${TENANT2}/me/lines`]: { json: { lines: [line({ user: 'bob' })], gateway: true } },
    })
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    expect(h.hub.snapshot().signIn.step).toBe('choose')
    await h.hub.signInCancel()
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle' })
    expect(await h.hub.signInChoose(0)).toEqual({ ok: false, message: SIGNIN_MESSAGES.expired })
    expect(server.seen.some((x) => x.method === 'POST' && x.url.endsWith('/me/devices'))).toBe(false)
  })

  test('a callback with nothing waiting (a link replayed at a cold start) is silent', async () => {
    const { h, server } = await signInHarness()
    expect(await h.hub.signInFinish('com.photonind.vox:/auth/callback?code=a&state=b')).toEqual({ ok: true })
    expect(server.seen).toEqual([])
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle' })
  })

  test.each([
    ['PhotonID cannot be reached', { [`GET https://id.vox.example/.well-known/openid-configuration`]: { throws: true } }, 'network', 'start'],
    ['the person cancels in the browser', {}, 'cancelled', 'cancel'],
    ['the code is spent', { [`POST https://id.vox.example/oauth/v2/token`]: { status: 400, json: { error: 'invalid_grant' } } }, 'expired', 'finish'],
    ['PhotonID does not know this app', { [`POST https://id.vox.example/oauth/v2/token`]: { status: 400, json: { error: 'invalid_client' } } }, 'not_set_up', 'finish'],
    ['vox-api does not take the token', { [`GET ${API}/me`]: { status: 401, json: { detail: 'x' } } }, 'not_accepted', 'finish'],
    ['the account has no access', { [`GET ${API}/me`]: { status: 403, json: { detail: { code: 'no_access', detail: 'x' } } } }, 'no_access', 'finish'],
    ['the access is still being set up', { [`GET ${API}/me`]: { status: 503, json: { detail: { code: 'access_pending', detail: 'x' } } } }, 'access_pending', 'finish'],
    ['no line is linked', { [`GET ${API}/tenants/${TENANT}/me/lines`]: { json: { lines: [], gateway: true } } }, 'no_lines', 'finish'],
    ['the line has ten phones already', { [`POST ${API}/tenants/${TENANT}/me/devices`]: { status: 409, json: { detail: { code: 'too_many_devices', detail: 'x' } } } }, 'too_many_devices', 'finish'],
    ['the clock is wrong', { [`POST ${API}/tenants/${TENANT}/me/devices`]: { status: 422, json: { detail: { code: 'stale_proof', detail: 'x' } } } }, 'stale_proof', 'finish'],
  ] as Array<[string, Routes, keyof typeof SIGNIN_MESSAGES, string]>)('%s: back to idle with the words, no key, nothing stored', async (_n, routes, want, at) => {
    const { h } = await signInHarness(routes)
    const started = await h.hub.signInStart()
    let r = started
    if (at === 'start') expect(h.b.fake.browserUrls).toEqual([])
    else if (at === 'cancel') r = await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls, (st) => `error=access_denied&state=${st}`))
    else r = await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    expect(r).toEqual({ ok: false, message: SIGNIN_MESSAGES[want] })
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', busy: false, signIn: { step: 'idle', message: SIGNIN_MESSAGES[want] } })
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
    expect(h.b.fake.store.has('device_id')).toBe(false)
    expect(everything(h)).not.toContain('HUB-SIGNATURE-PART')
    // the next try starts clean (the message goes with the new attempt)
    if (at !== 'start') {
      await h.hub.signInStart()
      expect(h.hub.snapshot().signIn).toEqual({ step: 'browser' })
    }
  })

  test('a debug build says what the refused token carried; a release build does not', async () => {
    const routes = { [`GET ${API}/me`]: { status: 401, json: { detail: 'x' } } }
    const dbg = await signInHarness(routes, { debug: true })
    await dbg.h.hub.signInStart()
    await dbg.h.hub.signInFinish(callbackFor(dbg.h.b.fake.browserUrls))
    expect(dbg.h.hub.snapshot().signIn.message).toBe(`${SIGNIN_MESSAGES.not_accepted} (aud 399485154214543363; client 1234567890123)`)
    const rel = await signInHarness(routes)
    await rel.h.hub.signInStart()
    await rel.h.hub.signInFinish(callbackFor(rel.h.b.fake.browserUrls))
    expect(rel.h.hub.snapshot().signIn.message).toBe(SIGNIN_MESSAGES.not_accepted)
  })

  test('a state that is not this sign-in\'s is refused and sends nothing to PhotonID', async () => {
    const { h, server } = await signInHarness()
    await h.hub.signInStart()
    const tokenCalls = (): number => server.seen.filter((x) => x.url.endsWith('/oauth/v2/token')).length
    const r = await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls, () => 'code=AUTHCODE&state=forged'))
    expect(r).toEqual({ ok: false, message: SIGNIN_MESSAGES.state_mismatch })
    expect(tokenCalls()).toBe(0)
    expect(h.b.fake.store.has(APP_KEYS.signInPending)).toBe(false)
  })

  test('no browser on the phone: the words, and the screen is back to idle', async () => {
    const { h } = await signInHarness()
    h.b.fake.failNextBrowser('no_browser')
    expect(await h.hub.signInStart()).toEqual({ ok: false, message: SIGNIN_MESSAGES.browser })
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle', message: SIGNIN_MESSAGES.browser })
  })

  test('a second Sign in while one is under way is refused; so is one on a paired phone', async () => {
    const { h } = await signInHarness()
    const [a, b] = await Promise.all([h.hub.signInStart(), h.hub.signInStart()])
    expect([a.ok, b.ok].sort()).toEqual([false, true])
    expect(h.b.fake.browserUrls).toHaveLength(1)
    expect(await h.hub.signInStart()).toEqual({ ok: false, message: SIGNIN_MESSAGES.busy })
    await h.hub.signInCancel()
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    await h.clock.advance(10)
    expect(h.hub.snapshot().phase).toBe('paired')
    expect(await h.hub.signInStart()).toEqual({ ok: false, message: expect.stringContaining('already paired') })
  })

  test('a callback that arrives on a paired phone is ignored: no token request, nothing changes', async () => {
    const { h, server } = await signInHarness()
    await h.hub.signInStart()
    const cb = callbackFor(h.b.fake.browserUrls)
    // the person pairs with a code while the browser is open
    expect(await h.pair('ABCD-2345')).toEqual({ ok: true })
    await h.clock.advance(10)
    expect(h.hub.snapshot().phase).toBe('paired')
    const tokenCalls = (): number => server.seen.filter((x) => x.url.endsWith('/oauth/v2/token')).length
    expect(await h.hub.signInFinish(cb)).toEqual({ ok: true })
    expect(tokenCalls()).toBe(0)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'paired', signIn: { step: 'idle' } })
    expect(h.b.fake.aliases.size).toBe(1)
  })

  test('pairing by code still works on a build with sign-in, and leaves the sign-in idle', async () => {
    const { h } = await signInHarness()
    expect(await h.pair('abcd 2345')).toEqual({ ok: true })
    await h.clock.advance(10)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'paired', signIn: { step: 'idle' }, line: { extension: '201' } })
  })

  test('sign-out after a sign-in enrollment wipes the key, the record and every stored value, like a paired phone', async () => {
    const { h } = await signInHarness()
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    await h.clock.advance(10)
    expect(h.b.fake.aliases.size).toBe(1)
    expect(await h.hub.signOut()).toBe(true)
    await h.settle()
    expect(h.b.fake.aliases.size).toBe(0)
    expect(h.b.fake.store.size).toBe(0)
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', line: undefined, signIn: { step: 'idle' } })
    expect(h.hub.snapshot().config?.signIn).toBeDefined() // and the button is back
    expect(await h.hub.signInStart()).toEqual({ ok: true })
  })

  test('an emergency call blocks sign-out on a phone that signed in, exactly as on a paired one', async () => {
    const server = signInServer()
    const h = await harness({ paired: false, fetchImpl: server.fetch, native: { buildConfig: OIDC_BUILD, cellular: { hasTelephony: false } } })
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    await h.clock.advance(10)
    const o = await h.hub.dial('911')
    await h.settle()
    h.gw.send('answered', { call_id: (o as { id: string }).id, sdp: 'v=0 psap' })
    await h.settle()
    expect(await h.hub.signOut()).toBe(false)
    expect(h.hub.snapshot().phase).toBe('paired')
    h.hub.hangup((o as { id: string }).id)
    await h.settle()
    expect(await h.hub.signOut()).toBe(true)
  })

  test('the FCM token goes with the enrollment, as with a pairing', async () => {
    const server = signInServer()
    const h = await harness({ paired: false, fetchImpl: server.fetch, native: { buildConfig: OIDC_BUILD, pushToken: 'fcm-token-0123456789-abcdefghij' } })
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    const body = JSON.parse(server.seen.find((x) => x.url.endsWith('/me/devices') && x.method === 'POST')?.body ?? '{}') as Record<string, unknown>
    expect(body.push).toEqual({ kind: 'fcm', token: 'fcm-token-0123456789-abcdefghij' })
  })

  test('enrolled, but the phone cannot read back what it kept: it is wiped, the device is signed out at vox-api, and the words say so', async () => {
    const { h, server } = await signInHarness()
    await h.hub.signInStart()
    const get = h.b.native.secureStore.get.bind(h.b.native.secureStore)
    h.b.native.secureStore.get = async (k) => (k === 'device_id' ? null : get(k))
    const r = await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    expect(r).toEqual({ ok: false, message: SIGNIN_MESSAGES.storage })
    expect(h.hub.snapshot()).toMatchObject({ phase: 'unpaired', signIn: { step: 'idle', message: SIGNIN_MESSAGES.storage } })
    expect(h.b.fake.aliases.size).toBe(0)
    expect(server.seen.some((x) => x.method === 'DELETE' && x.url === `${API}/me/devices/${DEVICE}`)).toBe(true)
  })

  test('picking a line that vox-api then refuses is answered in words and the list is gone (the token with it)', async () => {
    const { h } = await signInHarness({
      [`GET ${API}/me`]: { json: { tenants: [tenant(TENANT, 'A'), tenant(TENANT2, 'B')] } },
      [`GET ${API}/tenants/${TENANT2}/me/lines`]: { json: { lines: [line({ user: 'bob' })], gateway: true } },
      [`POST ${API}/tenants/${TENANT}/me/devices`]: { status: 409, json: { detail: { code: 'too_many_devices', detail: 'x' } } },
    })
    await h.hub.signInStart()
    await h.hub.signInFinish(callbackFor(h.b.fake.browserUrls))
    expect(await h.hub.signInChoose(0)).toEqual({ ok: false, message: SIGNIN_MESSAGES.too_many_devices })
    expect(h.hub.snapshot().signIn).toEqual({ step: 'idle', message: SIGNIN_MESSAGES.too_many_devices })
    expect(h.b.fake.aliases.size).toBe(0)
    expect(await h.hub.signInChoose(1)).toEqual({ ok: false, message: SIGNIN_MESSAGES.expired })
  })

  test('a callback before the app has started waits for it (a cold start through the redirect)', async () => {
    const server = signInServer()
    const h = await harness({ paired: false, fetchImpl: server.fetch, native: { buildConfig: OIDC_BUILD } })
    await h.hub.signInStart()
    const cb = callbackFor(h.b.fake.browserUrls)
    // a second hub over the same phone: the process was killed in the browser, and starts again from the redirect
    const second = new CallingHub((h.hub as unknown as { d: ConstructorParameters<typeof CallingHub>[0] }).d)
    const finished = second.signInFinish(cb)
    await second.init()
    expect(await finished).toEqual({ ok: true })
    await h.clock.advance(10)
    expect(second.snapshot().phase).toBe('paired')
    second.dispose()
  })
})
