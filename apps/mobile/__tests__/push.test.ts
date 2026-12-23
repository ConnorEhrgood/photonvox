// A pushed call (A3-PUSH.md): the headless task a killed app runs, the cancel push, the FCM token's registration, and the errors Telecom and the
// gateway can answer with. Everything over fakes: the fake native modules, packages/calling's scripted gateway, the fake clock.

import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fromBase64url } from '@photonvox/calling'
import { CallingHub, CLAIM_GRACE_MS } from '../src/calling/hub'
import { INCOMING_CALL_TASK, incomingCallTask, registerIncomingCallTask } from '../src/calling/incomingCall'
import { APP_KEYS } from '../src/pairing/pair'
import { STAY_CONNECTED_TASK, registerStayConnectedTask, stayConnectedTask } from '../src/calling/stayConnected'
import { harness, uuidN } from './helpers/harness'
import type { Harness } from './helpers/harness'

const CALL = uuidN(901)
const TOKEN_A = 'dGhpcy1pcy1hLXRva2VuLTAwMDAwMQ:APA91bFakeTokenAAAAAAAAAAAAAAAAAAAA'
const TOKEN_B = 'dGhpcy1pcy1hLXRva2VuLTAwMDAwMg:APA91bFakeTokenBBBBBBBBBBBBBBBBBBBB'
const telecom = (h: Harness, id: string) => h.b.fake.telecomCalls.get(id)
const names = (h: Harness): string[] => h.b.fake.calls.map((c) => c[0] as string)

/** What the OS does when the app is killed and a push arrives: a new process, the same phone (secure store, Keystore, sockets, Telecom). */
async function newProcess(h: Harness): Promise<CallingHub> {
  h.hub.dispose()
  await h.settle()
  let n = 100
  const hub = new CallingHub({
    bundle: h.b, media: h.media, clock: h.clock, uuid: () => uuidN(++n),
    fetch: (async (url: string, init: { body: string }) => {
      h.fetched.push({ url, body: JSON.parse(init.body) as Record<string, unknown> })
      return { status: 200, json: async () => ({}) }
    }) as unknown as typeof fetch,
  })
  return hub
}

/** The native PushHandler reports the call to Telecom itself before JS exists. */
function nativeRings(h: Harness, id = CALL): void {
  h.b.fake.telecomCalls.set(id, { call: { callId: id, number: '+15551234567', name: 'Bea Ortiz' }, state: 'ringing' })
}

describe('the headless task a pushed call boots', () => {
  test('index.js registers it under the name the Kotlin PushHandler runs', () => {
    const kotlin = readFileSync(join(__dirname, '../android/app/src/main/java/com/photonind/vox/push/PushHandler.kt'), 'utf8')
    expect(/const val HEADLESS_TASK = "(\w+)"/u.exec(kotlin)?.[1]).toBe(INCOMING_CALL_TASK)
    expect(INCOMING_CALL_TASK).toBe('PhotonVoxIncomingCall')
    jest.isolateModules(() => {
      // index.js gets its own module registry here, so spy on the AppRegistry it will import
      const { AppRegistry } = require('react-native') as typeof import('react-native')
      const spy = jest.spyOn(AppRegistry, 'registerHeadlessTask')
      const register = jest.spyOn(AppRegistry, 'registerComponent').mockImplementation(() => 'PhotonVox')
      require('../index')
      expect(spy).toHaveBeenCalledWith('PhotonVoxIncomingCall', expect.any(Function))
      expect(register).toHaveBeenCalledWith('PhotonVox', expect.any(Function))
      // the provider yields a task function
      const provider = spy.mock.calls[0]?.[1] as () => unknown
      expect(typeof provider()).toBe('function')
      expect(spy).toHaveBeenCalledWith(STAY_CONNECTED_TASK, expect.any(Function))
    })
    const stay = readFileSync(join(__dirname, '../android/app/src/main/java/com/photonind/vox/push/PhotonHeadlessService.kt'), 'utf8')
    expect(/const val STAY_TASK = "(\w+)"/u.exec(stay)?.[1]).toBe(STAY_CONNECTED_TASK)
  })

  describe('missed calls leave a trace (December audit, APP-12)', () => {
    const recents = (hub: CallingHub) => hub.snapshot().recents.map((r) => [r.number, r.name, r.outcome])

    test('a missed call is still in Recents after the app was killed, and an answered or placed one too; signing out erases them', async () => {
      const h = await harness()
      await h.ring(uuidN(910))
      h.gw.send('cancel', { call_id: uuidN(910), reason: 'caller_gone' })
      await h.settle()
      await h.hub.dial('911') // the dialer: listed, never called back
      await h.settle()
      const before = h.hub.snapshot().recents
      expect(before).toHaveLength(2)
      const hub = await newProcess(h)
      await hub.init()
      await h.settle()
      expect(hub.snapshot().recents).toEqual(before)
      expect(await hub.callBack(before.find((r) => r.emergency)?.id ?? '')).toEqual({ kind: 'refused', reason: 'emergency' })
      const missed = before.find((r) => !r.emergency)
      expect(missed).toMatchObject({ number: '+15551234567', name: 'Bea Ortiz', outcome: 'missed' })
      await h.clock.advance(10)
      expect((await hub.callBack(missed?.id ?? '')).kind).toBe('call')
      await hub.signOut()
      await h.settle()
      expect(hub.snapshot().recents).toEqual([])
      expect(h.b.fake.store.size).toBe(0)
      expect(names(h)).toContain('PVTelecom.clearMissedCalls')
    })

    test('a pushed call nobody took is listed, though the engine never had it', async () => {
      const h = await harness()
      const hub = await newProcess(h)
      nativeRings(h)
      void incomingCallTask(() => hub)({ callId: CALL, number: '+15551234567', name: 'Bea Ortiz' })
      await h.clock.advance(10)
      await h.clock.advance(CLAIM_GRACE_MS)
      expect(telecom(h, CALL)?.endReason).toBe('missed')
      expect(recents(hub)).toEqual([['+15551234567', 'Bea Ortiz', 'missed']])
      // the cancel push that says another phone took it comes late: it was not missed after all
      h.b.fake.pushMessage({ t: 'cancel', c: CALL, r: 'answered' })
      await h.settle()
      expect(recents(hub)).toEqual([['+15551234567', 'Bea Ortiz', 'elsewhere']])
      hub.dispose()
    })

    test('answered on another phone is not a missed call, whichever message says so', async () => {
      const h = await harness()
      await h.ring(CALL)
      h.b.fake.pushMessage({ t: 'cancel', c: CALL, r: 'answered' })
      await h.settle()
      expect(recents(h.hub)).toEqual([['+15551234567', 'Bea Ortiz', 'elsewhere']])
      expect(telecom(h, CALL)?.endReason).toBe('answered_elsewhere')
      const cold = await harness()
      cold.b.fake.pushMessage({ t: 'cancel', c: CALL, r: 'answered' }) // the cancel beats the call
      cold.b.fake.pushMessage({ t: 'call', c: CALL, n: '201', name: 'Ada' })
      await cold.settle()
      expect(telecom(cold, CALL)?.endReason).not.toBe('missed')
      expect(recents(cold.hub)).toEqual([['201', 'Ada', 'elsewhere']])
    })

    test('the list keeps the newest 100, and one that cannot be read is an empty one', async () => {
      const h = await harness()
      const old = Array.from({ length: 100 }, (_, i) => ({ id: `r${i}`, direction: 'in', number: String(300 + i), startedAt: 1000 - i, outcome: 'missed', emergency: false }))
      await h.b.native.secureStore.set(APP_KEYS.recents, JSON.stringify([...old, { id: 5 }]))
      const hub = await newProcess(h)
      await hub.init()
      await h.clock.advance(10)
      expect(hub.snapshot().recents).toHaveLength(100)
      await h.ring(CALL)
      h.gw.send('cancel', { call_id: CALL, reason: 'caller_gone' })
      await h.settle()
      expect(hub.snapshot().recents[0]).toMatchObject({ id: CALL })
      expect((JSON.parse(h.b.fake.store.get(APP_KEYS.recents) as string) as unknown[])).toHaveLength(100)
      hub.dispose()
      await h.b.native.secureStore.set(APP_KEYS.recents, '{broken')
      const again = await newProcess(h)
      await again.init()
      expect(again.snapshot().recents).toEqual([])
      again.dispose()
    })
  })

  describe('"Stay connected" after Android ended the process (APP-6)', () => {
    test('the task connects without a screen and resolves when the line is up', async () => {
      const h = await harness()
      await h.hub.setStayConnected(true)
      const hub = await newProcess(h)
      let registered: (() => () => Promise<unknown>) | undefined
      registerStayConnectedTask({ registerHeadlessTask: (_n, p) => void (registered = p) }, () => hub)
      let up: unknown
      void registered?.()().then((r) => (up = r))
      await h.clock.advance(10)
      expect(up).toBe(true)
      expect(hub.snapshot()).toMatchObject({ link: 'ready', stayConnected: true })
      hub.dispose()
    })

    test('it gives up after 30 seconds without a line, and at once on a phone that is not paired; it never rejects', async () => {
      const h = await harness()
      h.gw.script = { onConnect: () => 'silent' }
      const hub = await newProcess(h)
      let up: unknown
      void stayConnectedTask(() => hub)().then((r) => (up = r))
      await h.clock.advance(29_000)
      expect(up).toBeUndefined()
      await h.clock.advance(1_000)
      expect(up).toBe(false)
      hub.dispose()
      const none = await harness({ paired: false })
      expect(await stayConnectedTask(() => none.hub)()).toBe(false)
      expect(await stayConnectedTask(() => { throw new Error('no modules') })()).toBe(false)
    })
  })

  test('registerIncomingCallTask passes the hub to the task it registers', async () => {
    const h = await harness()
    let registered: (() => (d: { callId?: unknown }) => Promise<unknown>) | undefined
    registerIncomingCallTask({ registerHeadlessTask: (_n, p) => void (registered = p as never) }, () => h.hub)
    nativeRings(h)
    const done = registered?.()({ callId: CALL })
    await h.ring(CALL)
    expect(await done).toBe('claimed')
  })

  test('the app is killed, the user answers in the system UI first, the ring then arrives: the engine connects, claims and answers it', async () => {
    const h = await harness()
    const hub = await newProcess(h)
    nativeRings(h)
    const task = incomingCallTask(() => hub)
    let result: unknown
    void task({ callId: CALL, number: '+15551234567', name: 'Bea Ortiz' }).then((r) => (result = r))
    await h.clock.advance(10)
    expect(hub.snapshot().link).toBe('ready') // the line is up without any screen
    // the user answers from the lock screen before the gateway's ring has been heard
    h.b.fake.telecom('answer', { callId: CALL })
    await h.settle()
    expect(h.gw.of('answer')).toHaveLength(0)
    await h.ring(CALL)
    await h.clock.advance(10)
    expect(h.gw.of('answer').map((f) => f.body.call_id)).toEqual([CALL]) // answered as soon as the engine had the call
    expect(hub.snapshot().calls).toMatchObject([{ id: CALL, state: 'active' }])
    expect(telecom(h, CALL)?.state).toBe('active') // setActive: the native 30 s claim is satisfied long before
    expect(result).toBe('claimed')
    expect(h.gw.refused).toEqual([])
  })

  test('a push the native side held until JS subscribed (it arrives while the hub is still starting) is claimed once the session is up, not dropped', async () => {
    const h = await harness()
    const hub = await newProcess(h)
    nativeRings(h)
    const register = h.b.native.telecom.registerPhoneAccount.bind(h.b.native.telecom)
    h.b.native.telecom.registerPhoneAccount = async () => {
      await register()
      // start() has subscribed and not yet opened the session: this is where EventHub delivers what it held
      h.b.fake.pushMessage({ t: 'call', c: CALL, n: '+15551234567' })
      h.b.fake.telecom('answer', { callId: CALL })
    }
    await hub.init()
    await h.clock.advance(10)
    expect(telecom(h, CALL)?.state).toBe('ringing') // not ended as missed because no session existed yet
    await h.ring(CALL)
    await h.clock.advance(10)
    expect(h.gw.of('answer').map((f) => f.body.call_id)).toEqual([CALL])
    expect(hub.snapshot().calls).toMatchObject([{ id: CALL, state: 'active' }])
  })

  test('the user declines before the ring arrives: the ring is declined, never shown again', async () => {
    const h = await harness()
    const hub = await newProcess(h)
    nativeRings(h)
    void incomingCallTask(() => hub)({ callId: CALL })
    await h.clock.advance(10)
    h.b.fake.telecom('reject', { callId: CALL })
    h.b.fake.telecomCalls.get(CALL)!.state = 'ended' // the native side ended it with the reject
    await h.settle()
    await h.ring(CALL)
    await h.clock.advance(10)
    expect(h.gw.of('decline').map((f) => f.body.call_id)).toEqual([CALL])
    expect(hub.snapshot().calls).toEqual([])
    expect(telecom(h, CALL)?.state).toBe('ended') // not reported to Telecom a second time
  })

  test('no ring arrives within the grace period of `ready`: the call is gone, Telecom is told (missed), and a late ring is dropped', async () => {
    const h = await harness()
    const hub = await newProcess(h)
    nativeRings(h)
    let result: unknown
    void incomingCallTask(() => hub)({ callId: CALL }).then((r) => (result = r))
    await h.clock.advance(10)
    expect(result).toBeUndefined()
    await h.clock.advance(CLAIM_GRACE_MS)
    expect(result).toBe('gone')
    expect(telecom(h, CALL)).toMatchObject({ state: 'ended', endReason: 'missed' })
    await h.ring(CALL) // too late: nothing rings, nothing is sent
    await h.clock.advance(10)
    expect(hub.snapshot().calls).toEqual([])
    expect(telecom(h, CALL)?.state).toBe('ended')
    expect(h.gw.of('decline')).toHaveLength(0)
  })

  test('a phone that is not paired has nothing to claim with: the call is ended as missed', async () => {
    const h = await harness({ paired: false })
    nativeRings(h)
    expect(await incomingCallTask(() => h.hub)({ callId: CALL })).toBe('gone')
    expect(telecom(h, CALL)).toMatchObject({ state: 'ended', endReason: 'missed' })
  })

  test('a task without a usable call id, or whose hub cannot be made, does nothing and never throws', async () => {
    expect(await incomingCallTask()({})).toBe('ignored')
    expect(await incomingCallTask()({ callId: 'a b' })).toBe('ignored')
    expect(await incomingCallTask(() => { throw new Error('modules missing') })({ callId: CALL })).toBe('ignored')
  })

  test('the claim waits at most CLAIM_MAX_MS when the line never comes up', async () => {
    const h = await harness({ script: { onConnect: () => 'silent' } })
    const hub = await newProcess(h)
    nativeRings(h)
    let result: unknown
    void incomingCallTask(() => hub)({ callId: CALL }).then((r) => (result = r))
    await h.clock.advance(39_000)
    expect(result).toBeUndefined()
    await h.clock.advance(2_000)
    expect(result).toBe('gone')
    expect(telecom(h, CALL)?.endReason).toBe('missed')
  })
})

describe('a push message while the app is running', () => {
  test('a call push connects and claims the call; the ring is reported to Telecom once', async () => {
    const h = await harness()
    h.hub.setVisible(false)
    await h.settle()
    h.b.fake.pushMessage({ t: 'call', c: CALL, n: '+15551234567', name: 'Bea Ortiz' })
    await h.clock.advance(10)
    await h.ring(CALL)
    expect(h.hub.snapshot().calls).toMatchObject([{ id: CALL, state: 'ringing_in' }])
    expect(names(h).filter((n) => n === 'PVTelecom.reportIncomingCall')).toHaveLength(1)
    await h.clock.advance(CLAIM_GRACE_MS + 10) // claimed: no missed
    expect(telecom(h, CALL)?.state).toBe('ringing')
  })

  test('a cancel push ends the ringing call as a remote cancel: nothing sent to the gateway, Telecom told, history says missed', async () => {
    const h = await harness()
    await h.ring(CALL)
    expect(h.hub.snapshot().calls).toHaveLength(1)
    const sent = h.gw.frames.length
    h.b.fake.pushMessage({ t: 'cancel', c: CALL })
    await h.settle()
    expect(h.hub.snapshot().calls).toEqual([])
    expect(h.gw.frames).toHaveLength(sent)
    expect(telecom(h, CALL)).toMatchObject({ state: 'ended', endReason: 'missed' })
    expect(h.hub.snapshot().recents[0]).toMatchObject({ id: CALL, outcome: 'missed' })
  })

  test('a cancel that beats its ring: the ring, when it comes, is dropped and never reported to Telecom', async () => {
    const h = await harness()
    h.b.fake.pushMessage({ t: 'cancel', c: CALL })
    await h.settle()
    await h.ring(CALL)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls).toEqual([])
    expect(names(h)).not.toContain('PVTelecom.reportIncomingCall')
    expect(h.gw.of('decline')).toHaveLength(0)
  })

  test('a cancel push does not touch a call that is already up, and the long key names still read', async () => {
    const h = await harness()
    await h.ring(CALL)
    h.hub.answer(CALL)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls[0]?.state).toBe('active')
    h.b.fake.pushMessage({ type: 'cancel', call_id: CALL })
    await h.settle()
    expect(h.hub.snapshot().calls[0]?.state).toBe('active')
  })

  test('a push without a usable call id only makes sure the session is up', async () => {
    const h = await harness()
    h.b.fake.pushMessage({ t: 'cancel' })
    h.b.fake.pushMessage({ t: 'call', c: 'not a valid id!' })
    await h.settle()
    expect(h.hub.snapshot().calls).toEqual([])
  })
})

describe("Telecom's and the gateway's answers", () => {
  test('setActive rejects no_call for a call the system already ended: the app ends its own call too', async () => {
    const h = await harness()
    await h.ring(CALL)
    h.b.fake.telecomEnded(CALL) // the user hung up in the system UI a moment before the app answered
    h.hub.answer(CALL)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls).toEqual([])
    expect(h.gw.of('bye').map((f) => f.body.call_id)).toEqual([CALL])
  })

  test('setHeld rejects no_call: the held call is ended in the app', async () => {
    const h = await harness()
    const o = await h.hub.dial('202')
    if (o.kind !== 'call') throw new Error('not dialed')
    await h.settle()
    h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far end' })
    await h.clock.advance(10)
    h.b.fake.telecomEnded(o.id)
    h.hub.hold(o.id)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls).toEqual([])
    expect(h.gw.of('bye')).toHaveLength(1)
  })

  test('an answer the gateway refuses with call_gone ends the call at once (the ring screen goes away), Telecom told', async () => {
    const h = await harness({ script: { answer: (m) => (m.type === 'answer' ? { error: 'call_gone' } : undefined) } })
    await h.ring(CALL)
    h.hub.answer(CALL)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls).toEqual([])
    expect(telecom(h, CALL)).toMatchObject({ state: 'ended', endReason: 'missed' })
    expect(h.hub.snapshot().recents[0]).toMatchObject({ id: CALL, outcome: 'missed' })
  })

  test('a decline the gateway refuses with call_gone ends the call too', async () => {
    const h = await harness({ script: { answer: (m) => (m.type === 'decline' ? { error: 'call_gone' } : undefined) } })
    await h.ring(CALL)
    h.hub.decline(CALL)
    await h.clock.advance(10)
    expect(h.hub.snapshot().calls).toEqual([])
    expect(telecom(h, CALL)?.state).toBe('ended')
  })
})

describe('the ringback tone', () => {
  test('plays while an outgoing call rings with no early media; stops on answer', async () => {
    const h = await harness()
    const o = await h.hub.dial('202')
    if (o.kind !== 'call') throw new Error('not dialed')
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(false)
    h.gw.send('progress', { call_id: o.id, state: 'ringing' })
    await h.settle()
    expect(h.b.fake.ringback).toMatchObject({ on: true, starts: 1 })
    // the tone is asked after Telecom has the call (one queue)
    expect(names(h).indexOf('PVTelecom.startOutgoingCall')).toBeLessThan(names(h).indexOf('PVTelecom.setRingback'))
    h.gw.send('answered', { call_id: o.id, sdp: 'v=0 far end' })
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(false)
  })

  test('far-end early media replaces it; hanging up while it rings stops it; a second ringing does not restart it', async () => {
    const h = await harness()
    const o = await h.hub.dial('202')
    if (o.kind !== 'call') throw new Error('not dialed')
    await h.settle()
    h.gw.send('progress', { call_id: o.id, state: 'ringing' })
    await h.settle()
    h.gw.send('progress', { call_id: o.id, state: 'ringing' })
    await h.settle()
    expect(h.b.fake.ringback.starts).toBe(1)
    h.gw.send('progress', { call_id: o.id, state: 'early', sdp: 'v=0 early media' })
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(false)
    const p = await h.hub.dial('203')
    if (p.kind !== 'call') throw new Error('not dialed')
    await h.settle()
    h.gw.send('progress', { call_id: p.id, state: 'ringing' })
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(true)
    h.hub.hangup(p.id)
    await h.clock.advance(10)
    expect(h.b.fake.ringback.on).toBe(false)
  })

  test('an emergency number handed to the phone dialer plays nothing and never reaches Telecom', async () => {
    const h = await harness()
    const o = await h.hub.dial('911')
    expect(o).toMatchObject({ kind: 'phone' })
    await h.settle()
    expect(h.b.fake.ringback.starts).toBe(0)
    expect(names(h)).not.toContain('PVTelecom.setRingback')
    expect(names(h)).not.toContain('PVTelecom.startOutgoingCall')
  })

  test('sign-out stops it', async () => {
    const h = await harness()
    const o = await h.hub.dial('202')
    if (o.kind !== 'call') throw new Error('not dialed')
    await h.settle()
    h.gw.send('progress', { call_id: o.id, state: 'ringing' })
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(true)
    await h.hub.signOut()
    await h.settle()
    expect(h.b.fake.ringback.on).toBe(false)
  })
})

describe('the FCM token', () => {
  const sha = (t: string): string => createHash('sha256').update(t).digest('hex')

  test('it goes with the pairing as `push`, and is remembered as sent (by hash only)', async () => {
    const h = await harness({ paired: false, native: { pushToken: TOKEN_A } })
    expect((await h.pair()).ok).toBe(true)
    await h.clock.advance(10)
    expect(h.fetched[0]?.body.push).toEqual({ kind: 'fcm', token: TOKEN_A })
    expect(h.b.fake.store.get('push_sent')).toBe(sha(TOKEN_A))
    expect([...h.b.fake.store.values()]).not.toContain(TOKEN_A)
    // the app starting again with the same token sends nothing
    const posts = h.fetched.filter((f) => f.url.endsWith('/self/push'))
    expect(posts).toHaveLength(0)
  })

  test('without Firebase the pairing carries no push key', async () => {
    const h = await harness({ paired: false })
    await h.pair()
    expect('push' in (h.fetched[0]?.body ?? {})).toBe(false)
  })

  test('a rotated token is sent signed (the contract push string), once, and a repeat is not', async () => {
    const h = await harness({ paired: false, native: { pushToken: TOKEN_A } })
    await h.pair()
    await h.clock.advance(10)
    const spki = fromBase64url(h.fetched[0]?.body.public_key as string) as Uint8Array
    h.b.fake.pushToken(TOKEN_B)
    await h.settle()
    const posts = h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/push'))
    expect(posts).toHaveLength(1)
    const body = posts[0]?.body as { device_id: string; push: { kind: string; token: string }; proof: { t: number; sig: string } }
    expect(Object.keys(body).sort()).toEqual(['device_id', 'proof', 'push'])
    expect(body.push).toEqual({ kind: 'fcm', token: TOKEN_B })
    // the proof verifies as vox-api checks it: the push string of contract/calling/v1, written out here, not built by the package
    const message = `photonvox-push.v1\n${body.device_id}\nfcm\n${sha(TOKEN_B)}\n${body.proof.t}`
    const key = await crypto.subtle.importKey('spki', spki, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
    const sig = fromBase64url(body.proof.sig) as Uint8Array
    expect(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, sig, new TextEncoder().encode(message))).toBe(true)
    expect(body.proof.t).toBe(Math.floor(h.clock.now() / 1000))
    expect(h.b.fake.store.get('push_sent')).toBe(sha(TOKEN_B))
    // the same token again is not sent again
    h.b.fake.pushToken(TOKEN_B)
    await h.settle()
    expect(h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/push'))).toHaveLength(1)
  })

  test('two tokens in the same second get strictly increasing proof times; a refusal is not remembered and the next try goes out', async () => {
    const h = await harness({ paired: false, native: { pushToken: TOKEN_A }, pushStatus: 422 })
    await h.pair()
    await h.clock.advance(10)
    h.b.fake.pushToken(TOKEN_B)
    h.b.fake.pushToken(TOKEN_A + 'X')
    await h.settle()
    const posts = h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/push')).map((f) => (f.body.proof as { t: number }).t)
    expect(posts).toHaveLength(2)
    expect(posts[1]).toBeGreaterThan(posts[0] as number)
    expect(h.b.fake.store.get('push_sent')).toBe(sha(TOKEN_A)) // still the paired one
  })

  test('an app start finds a token the server does not have yet and sends it', async () => {
    const h = await harness({ native: { pushToken: TOKEN_B } }) // paired with no token, as before Firebase
    await h.settle()
    const posts = h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/push'))
    expect(posts).toHaveLength(0) // harness pairs after init with the token it has: sent with the pairing
    h.hub.dispose()
    const again = await newProcess(h)
    ;(h.b.fake.store as Map<string, string>).delete('push_sent') // a phone that lost the mark
    await again.init()
    await h.settle()
    expect(h.fetched.filter((f) => f.url.endsWith('/devices/v1/self/push')).length).toBe(1)
  })
})
