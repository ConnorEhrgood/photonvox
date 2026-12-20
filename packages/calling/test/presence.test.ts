// Presence (docs/A1-PLAN.md §11.5, P11): the PresenceWatcher against the scripted FakeGateway, under a FakeClock. The watch's snapshot, then
// each change; changes that come before the ack; a new session asks again; refusals asked again after retry_after_ms or a backoff; a
// gateway that does not offer presence; unwatch. Every frame the device sends passes the contract's guard (the fake records any it refuses).
import { describe, expect, it } from 'vitest'
import { PRESENCE_RETRY_MAX_MS, PRESENCE_RETRY_MIN_MS, PresenceWatcher } from '../src/core/presence/watch'
import type { PresenceView } from '../src/core/presence/watch'
import type { AckResult, PresenceSnapshot, ToGateway } from '../src/core/protocol/messages'
import { SignalingClient } from '../src/core/signaling/client'
import { FakeClock, settle } from './fakeClock'
import { FakeGateway, VECTOR } from './fakeGateway'
import type { GatewayScript } from './fakeGateway'
import { FakeTransport } from './fakeTransport'
import { vectorSigner } from './vectors'

const T0 = '2026-12-15T14:03:11.402Z'
const T1 = '2026-12-15T14:04:00.000Z'
const SNAPSHOT: PresenceSnapshot = {
  states: [{ extension: '201', state: 'available', since: T0 }, { extension: '202', state: 'on_call', since: T0 }],
  parked: [{ slot: '5901', since: T0 }],
}
const ALL = ['hold', 'dtmf', 'transfer', 'park', 'presence']

function setup(answer: (m: ToGateway) => AckResult | { error: 'engine_unavailable' | 'not_supported' | 'bad_request'; retry_after_ms?: number } | 'none' | undefined = () => undefined, script: GatewayScript = {}) {
  const clock = new FakeClock()
  const transport = new FakeTransport()
  const gw = new FakeGateway(transport, clock, {
    features: ALL,
    answer: (m) => (m.type === 'presence_watch' ? (answer(m) ?? SNAPSHOT) : answer(m)),
    ...script,
  })
  const client = new SignalingClient({ transport, url: VECTOR.url, deviceId: VECTOR.deviceId, signer: vectorSigner(), platform: 'browser', appVersion: '0.1.0', clock })
  const p = new PresenceWatcher({ client, clock })
  const views: PresenceView[] = []
  p.on({ presence: (v) => views.push(v) })
  return { clock, transport, gw, client, p, views }
}

const states = (v: PresenceView): string => Object.values(v.states).map((s) => `${s.extension}=${s.state}`).join(' ')

describe('watching', () => {
  it('watches once the session is up: the snapshot, then each change and the parked calls as they come', async () => {
    const t = setup()
    t.p.watch()
    expect(t.p.view()).toEqual({ status: 'waiting', states: {}, parked: [] })
    t.client.start()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(1)
    expect(t.p.view()).toEqual({ status: 'live', states: { 201: SNAPSHOT.states[0], 202: SNAPSHOT.states[1] }, parked: SNAPSHOT.parked })
    t.gw.send('presence', { changes: [{ extension: '202', state: 'available', since: T1 }, { extension: '203', state: 'ringing', since: T1 }] })
    await settle()
    expect(states(t.p.view())).toBe('201=available 202=available 203=ringing')
    expect(t.p.view().parked).toEqual(SNAPSHOT.parked) // left out: the parked calls did not change
    t.gw.send('presence', { changes: [], parked: [] })
    await settle()
    expect(t.p.view().parked).toEqual([])
    expect(t.views.map((v) => v.status)).toEqual(['waiting', 'live', 'live', 'live'])
    // Each presence message is acked {} by the client.
    expect([...t.gw.acks.values()].filter((a) => a.ok)).toHaveLength(2)
    expect(t.gw.refused).toEqual([])
  })

  it('keeps the changes that come before the snapshot, and applies them after it, in order', async () => {
    let held: (() => void) | undefined
    const t = setup((m) => {
      held = () => t.gw.send('ack', { ack: m.id, ok: true, result: SNAPSHOT })
      return 'none'
    })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.gw.send('presence', { changes: [{ extension: '202', state: 'available', since: T1 }] })
    t.gw.send('presence', { changes: [{ extension: '202', state: 'ringing', since: T1 }], parked: [] })
    await settle()
    expect(t.p.view().status).toBe('waiting')
    held?.()
    await settle()
    expect(t.p.view()).toMatchObject({ status: 'live', parked: [] })
    expect(states(t.p.view())).toBe('201=available 202=ringing')
  })

  it('a new session asks again (the gateway forgets a watch with its session); the last states stay meanwhile', async () => {
    const t = setup()
    t.p.watch()
    t.client.start()
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.p.view().status).toBe('waiting')
    expect(states(t.p.view())).toBe('201=available 202=on_call') // as last known
    t.gw.send('presence', { changes: [{ extension: '201', state: 'offline', since: T1 }] }) // to no socket: nothing
    await t.clock.advance(1000)
    expect(t.client.state).toBe('ready')
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('a watch whose session drops while it is on its way waits for the next session', async () => {
    const t = setup(() => 'none')
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.p.view().status).toBe('waiting')
    t.gw.script.answer = (m) => (m.type === 'presence_watch' ? SNAPSHOT : undefined)
    await t.clock.advance(1000)
    expect(t.p.view().status).toBe('live')
  })

  it('watching twice is one watch; unwatch tells the gateway and lets the states go', async () => {
    const t = setup()
    t.client.start()
    await settle()
    t.p.watch()
    t.p.watch()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(1)
    t.p.unwatch()
    t.p.unwatch()
    await settle()
    expect(t.gw.of('presence_unwatch')).toHaveLength(1)
    expect(t.p.view()).toEqual({ status: 'off', states: {}, parked: [] })
    // A change still on its way is ignored, and the next watch starts afresh.
    t.gw.send('presence', { changes: [{ extension: '204', state: 'available', since: T1 }] })
    await settle()
    expect(t.p.view().states).toEqual({})
    t.p.watch()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('a watch again on the session waits for the unwatch\'s ack: a change of the ended watch that comes before it is not kept', async () => {
    let ackUnwatch: (() => void) | undefined
    const t = setup((m) => {
      if (m.type !== 'presence_unwatch') return undefined
      ackUnwatch = () => t.gw.send('ack', { ack: m.id, ok: true, result: {} })
      return 'none'
    })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    expect(t.p.view().status).toBe('live')
    // The Calls page left and opened again (React StrictMode mounts do this too).
    t.p.unwatch()
    t.p.watch()
    await settle()
    expect(t.gw.of('presence_unwatch')).toHaveLength(1)
    expect(t.gw.of('presence_watch')).toHaveLength(1) // not asked yet
    expect(t.p.view().status).toBe('waiting')
    // The ended watch's last change (the gateway was writing it as the unwatch came): older than the snapshot to come.
    t.gw.send('presence', { changes: [{ extension: '202', state: 'ringing', since: T0 }] })
    await settle()
    ackUnwatch?.()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
    expect(states(t.p.view())).toBe('201=available 202=on_call') // the snapshot's, not the ended watch's ringing
  })

  it('a watch waits for the latest unwatch on its way, not only the first', async () => {
    const acks: (() => void)[] = []
    const t = setup((m) => {
      if (m.type !== 'presence_unwatch') return undefined
      acks.push(() => t.gw.send('ack', { ack: m.id, ok: true, result: {} }))
      return 'none'
    })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.p.unwatch()
    t.p.watch()
    t.p.unwatch()
    t.p.watch()
    await settle()
    expect(t.gw.of('presence_unwatch')).toHaveLength(2)
    acks[0]?.()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(1)
    acks[1]?.()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('a watch whose ack never came is let go (presence_unwatch) before it is asked again', async () => {
    let n = 0
    const t = setup((m) => (m.type === 'presence_watch' && n++ === 0 ? 'none' : undefined))
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    await t.clock.advance(10_000) // the request's own timeout
    expect(t.p.view().status).toBe('unavailable')
    expect(t.gw.of('presence_unwatch')).toHaveLength(1)
    await t.clock.advance(PRESENCE_RETRY_MIN_MS)
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('a watch waiting for the unwatch\'s ack whose session drops asks on the next session', async () => {
    const t = setup((m) => (m.type === 'presence_unwatch' ? 'none' : undefined))
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.p.unwatch()
    t.p.watch()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(1)
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.p.view().status).toBe('waiting')
    await t.clock.advance(1000)
    expect(t.client.state).toBe('ready')
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('unwatch while offline sends nothing; nor does it to a gateway without presence', async () => {
    const t = setup()
    t.p.watch()
    t.p.unwatch()
    t.client.start()
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(0)
    expect(t.gw.of('presence_unwatch')).toHaveLength(0)
    const u = setup(undefined, { features: ['hold'] })
    u.client.start()
    await settle()
    u.p.watch()
    u.p.unwatch()
    await settle()
    expect(u.gw.of('presence_unwatch')).toHaveLength(0)
  })

  it('a session that drops while nobody watches changes nothing; an unwatch whose session drops before its ack is let go', async () => {
    const t = setup((m) => (m.type === 'presence_unwatch' ? 'none' : undefined))
    t.client.start()
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.views).toEqual([])
    await t.clock.advance(1000)
    t.p.watch()
    await settle()
    t.p.unwatch()
    await settle()
    expect(t.gw.of('presence_unwatch')).toHaveLength(1)
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.p.view()).toEqual({ status: 'off', states: {}, parked: [] })
  })

  it('a refusal that comes after the watch was let go does nothing', async () => {
    let held: (() => void) | undefined
    const t = setup((m) => {
      held = () => t.gw.send('ack', { ack: m.id, ok: false, error: { code: 'engine_unavailable', detail: 'Not now.', retry_after_ms: 2000 } })
      return 'none'
    })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.p.unwatch()
    held?.()
    await settle()
    expect(t.p.view().status).toBe('off')
    expect(t.clock.nextIn).toBeGreaterThan(2000) // no retry was set (the next timer is the client's own)
  })

  it('a session that ends the watch on its way: a late snapshot does nothing', async () => {
    let held: (() => void) | undefined
    const t = setup((m) => {
      held = () => t.gw.send('ack', { ack: m.id, ok: true, result: SNAPSHOT })
      return 'none'
    })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.p.unwatch()
    held?.()
    await settle()
    expect(t.p.view()).toEqual({ status: 'off', states: {}, parked: [] })
  })
})

describe('when the gateway cannot say', () => {
  it('a refusal is asked again after its retry_after_ms', async () => {
    let n = 0
    const t = setup(() => (n++ === 0 ? { error: 'engine_unavailable', retry_after_ms: 2000 } : undefined))
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.p.view().status).toBe('unavailable')
    await t.clock.advance(1999)
    expect(t.gw.of('presence_watch')).toHaveLength(1)
    await t.clock.advance(1)
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('without a retry_after_ms, a backoff from 2 s doubling to 60 s; a success starts it over', async () => {
    const asked: number[] = []
    const t = setup(() => {
      asked.push(t.clock.now())
      return { error: 'bad_request' }
    })
    t.client.start()
    t.p.watch()
    await settle()
    for (let s = 1; s <= 200; s++) { // 2 + 4 + … + 60 + 60 = 182 s; the gateway pings every 20 s here, so the link stays up
      if (s % 20 === 0) t.gw.send('ping', {})
      await t.clock.advance(1000)
    }
    const gaps = asked.slice(1).map((at, i) => at - (asked[i] as number))
    expect(gaps).toEqual([PRESENCE_RETRY_MIN_MS, 4000, 8000, 16000, 32000, PRESENCE_RETRY_MAX_MS, PRESENCE_RETRY_MAX_MS])
    expect(t.p.view().status).toBe('unavailable')
    t.gw.script.answer = (m) => (m.type === 'presence_watch' ? SNAPSHOT : undefined)
    await t.clock.advance(PRESENCE_RETRY_MAX_MS)
    expect(t.p.view().status).toBe('live')
  })

  it('an ack of another shape is asked again; a change meanwhile is not applied', async () => {
    let n = 0
    const t = setup(() => (n++ === 0 ? {} : undefined))
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.p.view().status).toBe('unavailable')
    t.gw.send('presence', { changes: [{ extension: '209', state: 'available', since: T1 }] })
    await settle()
    expect(t.p.view().states).toEqual({})
    await t.clock.advance(PRESENCE_RETRY_MIN_MS)
    expect(t.p.view().status).toBe('live')
  })

  it('a session that drops cancels the retry; the next session asks at once', async () => {
    const t = setup(() => ({ error: 'engine_unavailable', retry_after_ms: 30_000 }))
    t.client.start()
    t.p.watch()
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    t.gw.script.answer = (m) => (m.type === 'presence_watch' ? SNAPSHOT : undefined)
    await t.clock.advance(1000)
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
  })

  it('a gateway that does not offer presence is not asked; a new session that offers it is', async () => {
    const t = setup(undefined, { features: ['hold'] })
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.p.view().status).toBe('not_supported')
    expect(t.gw.of('presence_watch')).toHaveLength(0)
    t.gw.script.features = ALL
    t.gw.socket?.drop(1006)
    await t.clock.advance(1000)
    expect(t.p.view().status).toBe('live')
  })

  it('a gateway that refuses presence_watch as not supported is not asked again on that session', async () => {
    const t = setup(() => ({ error: 'not_supported' }))
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.p.view().status).toBe('not_supported')
    await t.clock.advance(PRESENCE_RETRY_MAX_MS)
    expect(t.gw.of('presence_watch')).toHaveLength(1)
  })

  it('dispose stops listening and the retry; a listener let go hears nothing more', async () => {
    const t = setup(() => ({ error: 'engine_unavailable', retry_after_ms: 2000 }))
    const heard: string[] = []
    const off = t.p.on({ presence: (v) => heard.push(v.status) })
    t.client.start()
    t.p.watch()
    await settle()
    off()
    t.p.unwatch()
    t.p.watch()
    expect(heard).toEqual(['waiting', 'unavailable'])
    await settle()
    expect(t.gw.of('presence_watch')).toHaveLength(2) // the watch after unwatch, refused again
    t.p.dispose()
    await t.clock.advance(10_000)
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    t.gw.send('presence', { changes: [{ extension: '209', state: 'available', since: T1 }] })
    await settle()
    expect(t.p.view().states).toEqual({})
  })
})

describe('who is parked (parked_party)', () => {
  const PARTY = [...ALL, 'presence_stale', 'parked_party']
  const WITH_FROM: PresenceSnapshot = {
    states: SNAPSHOT.states,
    parked: [{ slot: '5901', since: T1, from: { number: '+15551234', name: 'Ada Park' } }, { slot: '5902', since: T1 }],
  }

  it('asks for the parties when the gateway announces parked_party, and keeps what comes with each parked call', async () => {
    const t = setup((m) => (m.type === 'presence_watch' ? WITH_FROM : undefined), { features: PARTY })
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.gw.last('presence_watch')).toEqual({ stale: true, parties: true })
    expect(t.p.view().parked).toEqual(WITH_FROM.parked)
    // A change of the list carries them too.
    t.gw.send('presence', { changes: [], parked: [{ slot: '5902', since: T1, from: { number: '202' } }] })
    await settle()
    expect(t.p.view().parked).toEqual([{ slot: '5902', since: T1, from: { number: '202' } }])
  })

  it('a gateway without parked_party is asked as before', async () => {
    const t = setup(undefined, { features: [...ALL, 'presence_stale'] })
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.gw.last('presence_watch')).toEqual({ stale: true })
  })

  it('a party that is not of the contract is refused with the whole message', async () => {
    const t = setup(undefined, { features: PARTY })
    t.client.start()
    t.p.watch()
    await settle()
    t.gw.send('presence', { changes: [], parked: [{ slot: '5901', since: T1, from: { name: 'No number' } as never }] })
    await settle()
    expect(t.p.view().parked).toEqual(SNAPSHOT.parked)
  })
})

describe('stale states (presence_stale, P6c)', () => {
  const STALE = [...ALL, 'presence_stale']

  it('asks to be told when the gateway announces presence_stale: stale shows the last known states, false makes them current again', async () => {
    const t = setup(undefined, { features: STALE })
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.gw.last('presence_watch')).toEqual({ stale: true })
    expect(t.p.view().status).toBe('live')
    t.gw.send('presence', { changes: [], stale: true })
    await settle()
    expect(t.p.view()).toEqual({ status: 'stale', states: { 201: SNAPSHOT.states[0], 202: SNAPSHOT.states[1] }, parked: SNAPSHOT.parked })
    // A change while stale is applied, and the states stay the last known until the gateway says otherwise.
    t.gw.send('presence', { changes: [{ extension: '203', state: 'available', since: T1 }] })
    await settle()
    expect(t.p.view().status).toBe('stale')
    expect(states(t.p.view())).toBe('201=available 202=on_call 203=available')
    t.gw.send('presence', { changes: [{ extension: '202', state: 'available', since: T1 }], parked: [], stale: false })
    await settle()
    expect(t.p.view()).toMatchObject({ status: 'live', parked: [] })
    expect(states(t.p.view())).toBe('201=available 202=available 203=available')
    expect(t.views.map((v) => v.status)).toEqual(['waiting', 'live', 'stale', 'stale', 'live'])
    // A new session forgets it: its snapshot is current.
    t.gw.send('presence', { changes: [], stale: true })
    await settle()
    t.gw.socket?.drop(1006)
    await settle()
    expect(t.p.view().status).toBe('waiting')
    await t.clock.advance(1000)
    expect(t.gw.of('presence_watch')).toHaveLength(2)
    expect(t.p.view().status).toBe('live')
    expect(t.gw.refused).toEqual([])
  })

  it('a gateway without presence_stale is asked as before, with an empty body', async () => {
    const t = setup()
    t.client.start()
    t.p.watch()
    await settle()
    expect(t.gw.last('presence_watch')).toEqual({})
    expect(t.p.view().status).toBe('live')
  })

  it('a stale that comes before the snapshot is applied after it', async () => {
    let held: (() => void) | undefined
    const t = setup((m) => {
      held = () => t.gw.send('ack', { ack: m.id, ok: true, result: SNAPSHOT })
      return 'none'
    }, { features: STALE })
    t.client.start()
    await settle()
    t.p.watch()
    await settle()
    t.gw.send('presence', { changes: [{ extension: '202', state: 'available', since: T1 }], stale: true })
    await settle()
    held?.()
    await settle()
    expect(t.p.view().status).toBe('stale')
    expect(states(t.p.view())).toBe('201=available 202=available')
    expect(t.views.map((v) => v.status)).toEqual(['waiting', 'stale'])
  })
})
