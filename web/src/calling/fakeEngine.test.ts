import { SignalingClient, decodeFrame, type ToDevice } from '@photonvox/calling'
import { systemClock } from '@photonvox/calling/web'
import { waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Api } from '../api/client'
import { OWNER } from '../test/helpers'
import { FAKE_MARK, FAKE_ORIGIN, FAKE_URL, FakeGateway, devFake, fakeCalling, fakeKeys } from './fakeEngine'
import { Hub } from './hub'

// The fake itself: every frame it sends is one the contract's guard accepts, and the scenarios screenshots use do what they say.

function client(gw: FakeGateway) {
  const frames: ToDevice[] = []
  const c = new SignalingClient({ transport: gw, url: FAKE_URL, deviceId: '6a9e2f14-3b7c-4d18-a5e0-000000000001', platform: 'browser', appVersion: '0.1.0', clock: systemClock,
    signer: { publicKeySpki: () => new Uint8Array(91), sign: async () => new Uint8Array(64).fill(1) } })
  c.on({ protocolError: (field, reason) => frames.push({ field, reason } as never) })
  return { c, frames }
}

describe('the fake gateway', () => {
  it('answers a connect with a ready the guard accepts, pings, and closes as a test says', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] }) // only the gateway's ping; testing-library's waitFor polls with setInterval, so vi.waitFor here
    try {
      const gw = new FakeGateway()
      const { c, frames } = client(gw)
      const states: string[] = []
      c.on({ state: (s) => states.push(s) })
      c.start()
      await vi.waitFor(() => expect(c.state).toBe('ready'))
      expect(gw.connected).toBe(true)
      expect(c.current?.session).toBe(FAKE_MARK)
      vi.advanceTimersByTime(25_000)
      await vi.waitFor(() => expect(gw.received.filter((m) => m.type === 'ack')).toHaveLength(1)) // the device acked the ping
      gw.sendLine({ user: 'u-ada', extension: '201', name: 'Ada Park', ring: 'app', state: 'ready' })
      await vi.waitFor(() => expect(c.current?.line.ring).toBe('app'))
      gw.drop()
      await vi.waitFor(() => expect(states).toContain('waiting'))
      expect(frames).toEqual([])
      c.stop()
    } finally { vi.useRealTimers() }
  })

  it('refuses connects with the close code it is given', async () => {
    const gw = new FakeGateway()
    gw.refuse = 4410
    const { c } = client(gw)
    c.start()
    await waitFor(() => expect(c.state).toBe('signed_out'))
  })

  it('keeps an outgoing call ringing until answered, and hangs one up', async () => {
    const gw = new FakeGateway({ answers: false })
    const sent: string[] = []
    const socket = await gw.open(FAKE_URL)
    await new Promise((r) => setTimeout(r, 5)) // the hello waits for someone to read it
    socket.onMessage((t) => sent.push(t))
    socket.send(JSON.stringify({ id: 'd0', type: 'ice', ts: '2026-12-12T09:00:00.000Z', body: {} }))
    socket.send(JSON.stringify({ id: 'd1', type: 'call', ts: '2026-12-12T09:00:00.000Z', body: { call_id: '00000000-0000-4000-8000-000000000001', to: '201', sdp: 'v=0\r\n' } }))
    gw.answer('00000000-0000-4000-8000-000000000001')
    gw.bye('00000000-0000-4000-8000-000000000001')
    gw.bye('00000000-0000-4000-8000-000000000001', 'failed')
    socket.send('{"not": "a frame"}')
    socket.send(JSON.stringify({ id: 'd2', type: 'presence_watch', ts: '2026-12-12T09:00:00.000Z', body: {} }))
    await waitFor(() => expect(sent).toHaveLength(8))
    const types = sent.map((t) => JSON.parse(t).type)
    expect(types).toEqual(['hello', 'ack', 'ack', 'progress', 'answered', 'bye', 'bye', 'ack'])
    expect(JSON.parse(sent[1]).body.result).toEqual({ servers: [], ttl_s: 14400 })
    for (const t of sent) expect(decodeFrame(t, 'to_device').ok).toBe(true)
    expect(gw.refused).toHaveLength(1)
    socket.close()
    socket.send('{}')
    gw.replace()
    expect(gw.connected).toBe(false)
  })
})

describe('the fake’s other parts', () => {
  it('keys sign as a P-256 key would look, and refuse a key that is not theirs', async () => {
    const k = fakeKeys()
    const s = await k.signer(await k.generate())
    expect(s.publicKeySpki()).toHaveLength(91)
    expect(await s.sign(new Uint8Array(1))).toHaveLength(64)
    await expect(k.signer('someone else’s')).rejects.toThrow('not a fake key')
  })

  it('the store, the locks and the ringer behave as their browser counterparts', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    expect(await f.store.get('t1:u-ada')).toBe(rec)
    await f.store.remove('t1:u-ada')
    expect(await f.store.get('t1:u-ada')).toBeUndefined()
    const held = await f.locks.acquire('x')
    expect(f.locks.holds('x')).toBe(true)
    f.locks.steal('x')
    await held!.lost
    expect(await f.locks.acquire('x')).toBeNull()
    const mine = await f.locks.acquire('x', true)
    held!.release() // the old holder letting go changes nothing for the new one
    expect(f.locks.holds('x')).toBe(true)
    mine!.release()
    expect(f.locks.holds('x')).toBe(false)
    const changed = vi.fn()
    const off = f.ringer.onChange(changed)
    f.ringer.setLocked(true)
    f.ringer.setLocked(true)
    expect(changed).toHaveBeenCalledTimes(1)
    off()
    f.ringer.play('ring')
    f.ringer.close()
    expect(f.ringer.tone).toBe('off')
    expect(await f.media.microphone()).toBe('granted')
    expect(await f.microphone.state()).toBe('granted')
    const p = f.media.peers.create([])
    expect(await p.candidateTypes()).toBe('host=1 srflx=0 relay=0')
  })
})

describe('the development fake (VITE_FAKE_CALLING)', () => {
  const api = { get: async () => ({ lines: [{ phone_system_id: 'ps1', user: 'u-bo', extension: '201', name: 'Bo User', site_id: 's1', ring: 'everywhere', state: 'ready', device_url: FAKE_URL }] }) } as unknown as Api

  it('sets up what the scenario says: devices, the microphone, sound, and a call that rings and is missed', async () => {
    const deps = devFake(JSON.stringify({ enrolled: [['t1', 'u-bo', '6a9e2f14-3b7c-4d18-a5e0-000000000001']], microphone: 'granted', soundLocked: true,
      ring: { number: '+17245550199', name: 'Dana Whitfield', missed: true } }))
    expect(deps.origins).toEqual([]) // the build's own list (none in tests)
    expect(deps.ringer.locked()).toBe(true)
    const hub = new Hub({ ...deps, origins: [FAKE_ORIGIN] })
    hub.setTenants(api, [OWNER])
    const release = hub.retain()
    try {
      await waitFor(() => expect(hub.getSnapshot().sessions[0]?.history[0]?.reason).toBe('caller_gone'), { timeout: 3000 })
      expect(hub.getSnapshot().sessions[0].history[0].remote.name).toBe('Dana Whitfield')
    } finally { release() }
  })

  it('a scenario’s presence (P11): colleagues’ states and parked calls, so many minutes ago; parked calls may be left out', async () => {
    const deps = devFake(JSON.stringify({ enrolled: [['t1', 'u-bo', '6a9e2f14-3b7c-4d18-a5e0-000000000001']],
      presence: { states: [['100', 'on_call', 4], ['200', 'available', 30]], parked: [['5901', 2]] } }))
    const hub = new Hub({ ...deps, origins: [FAKE_ORIGIN] })
    hub.setTenants(api, [OWNER])
    const release = hub.retain()
    const watch = hub.watchPresence('t1')
    try {
      await waitFor(() => expect(hub.getSnapshot().sessions[0]?.presence?.status).toBe('live'), { timeout: 3000 })
      const p = hub.getSnapshot().sessions[0].presence!
      expect(p.states['100']?.state).toBe('on_call')
      expect(Date.now() - Date.parse(p.states['100']!.since)).toBeGreaterThanOrEqual(4 * 60_000)
      expect(p.parked.map((x) => x.slot)).toEqual(['5901'])
    } finally { watch(); release() }
    const plain = devFake(JSON.stringify({ presence: { states: [['100', 'available', 0]] } }))
    expect(plain).toBeDefined()
  })

  it('a scenario’s stale presence (P6c): once a page watches, the gateway says the states are the last known', async () => {
    const deps = devFake(JSON.stringify({ enrolled: [['t1', 'u-bo', '6a9e2f14-3b7c-4d18-a5e0-000000000001']],
      presence: { states: [['100', 'on_call', 4]], stale: true } }))
    const hub = new Hub({ ...deps, origins: [FAKE_ORIGIN] })
    hub.setTenants(api, [OWNER])
    const release = hub.retain()
    await new Promise((r) => setTimeout(r, 250)) // nobody watches yet: the scenario waits for a watch
    const watch = hub.watchPresence('t1')
    try {
      await waitFor(() => expect(hub.getSnapshot().sessions[0]?.presence?.status).toBe('stale'), { timeout: 3000 })
      expect(hub.getSnapshot().sessions[0].presence!.states['100']?.state).toBe('on_call')
    } finally { watch(); release() }
  })

  it('a presence change while nobody watches is kept for the next watch, not sent', async () => {
    const g = new FakeGateway()
    g.presenceChange([{ extension: '100', state: 'ringing', since: '2026-12-15T14:00:00.000Z' }])
    g.presenceChange([{ extension: '100', state: 'on_call', since: '2026-12-15T14:01:00.000Z' }], [{ slot: '5902', since: '2026-12-15T14:01:00.000Z' }])
    expect(g.presence).toEqual({ states: [{ extension: '100', state: 'on_call', since: '2026-12-15T14:01:00.000Z' }], parked: [{ slot: '5902', since: '2026-12-15T14:01:00.000Z' }] })
  })

  it('a scenario without a name rings with the number alone; no scenario, or a broken one, is a plain fake', async () => {
    const deps = devFake(JSON.stringify({ enrolled: [['t1', 'u-bo', '6a9e2f14-3b7c-4d18-a5e0-000000000001']], microphone: 'denied', ring: { number: '201' } }))
    expect(await deps.microphone.state()).toBe('denied')
    expect(await deps.store.get('t1:u-bo')).toBeDefined()
    expect(await devFake('{broken').store.get('t1:u-bo')).toBeUndefined()
    sessionStorage.setItem('pv-fake-calling', JSON.stringify({ soundLocked: true }))
    expect(devFake().ringer.locked()).toBe(true)
    expect(devFake(null).ringer.locked()).toBe(false)
    const hub = new Hub({ ...deps, origins: [FAKE_ORIGIN] })
    await deps.microphone.ask()
    hub.setTenants(api, [OWNER])
    const release = hub.retain()
    try {
      await waitFor(() => expect(hub.getSnapshot().sessions[0]?.calls[0]?.remote).toEqual({ number: '201' }), { timeout: 3000 })
    } finally { release() }
  })
})
