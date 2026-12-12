import { waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type Api } from '../api/client'
import type { Line, TenantAccess } from '../api/types'
import { OWNER, TECH_A, USER } from '../test/helpers'
import { FAKE_URL, fakeCalling, type FakeCalling } from './fakeEngine'
import { Hub, lineTenants, ROUTE, type SessionView } from './hub'
import { lockName } from './lock'

const LINE: Line = { phone_system_id: 'ps1', user: 'u-ada', extension: '201', name: 'Ada Park', site_id: 's1', ring: 'everywhere', state: 'ready', device_url: FAKE_URL }
const SLOT = 't1:u-ada'

/** An Api whose answers a test sets per "METHOD path"; anything else fails loudly. */
function fakeApi(routes: Record<string, unknown | ((body?: unknown) => unknown)>) {
  const calls: { method: string; path: string; body?: unknown }[] = []
  const run = async (method: string, path: string, body?: unknown) => {
    calls.push({ method, path, body })
    const h = routes[`${method} ${path}`]
    if (h === undefined) throw new Error(`unmocked ${method} ${path}`)
    const out = typeof h === 'function' ? (h as (b?: unknown) => unknown)(body) : h
    if (out instanceof Error) throw out
    return out
  }
  const api: Api = {
    get: (p) => run('GET', p) as never, post: (p, b) => run('POST', p, b) as never, put: (p, b) => run('PUT', p, b) as never,
    patch: (p, b) => run('PATCH', p, b) as never, del: async (p) => { await run('DELETE', p) }, blobUrl: async () => '',
  }
  return { api, calls }
}

let hubs: Hub[] = []
afterEach(() => { for (const h of hubs) (h as unknown as { detach(): void }).detach(); hubs = [] })

function start(f: FakeCalling, lines: Line[] | Error = [LINE], tenants: TenantAccess[] = [OWNER], extra: Record<string, unknown> = {}) {
  const { api, calls } = fakeApi({ 'GET /tenants/t1/me/lines': lines instanceof Error ? lines : { lines }, ...extra })
  const hub = new Hub(f.deps)
  hubs.push(hub)
  hub.setTenants(api, tenants)
  const release = hub.retain()
  const session = (): SessionView | undefined => hub.getSnapshot().sessions.find((s) => s.slot === SLOT)
  const phase = () => session()?.phase
  return { hub, api, calls, release, session, phase }
}

describe('the hub', () => {
  it('loads lines only where the person is a direct member with their own phone', () => {
    expect(lineTenants([OWNER, USER, TECH_A, { ...OWNER, id: 't9', capabilities: [] }]).map((t) => t.id)).toEqual(['t1', 't1'])
    expect(ROUTE.outsidePrefixes).toEqual(['8', '9'])
  })

  it('connects an enrolled device, rings, answers, hangs up and keeps the call in this session’s history', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    expect(f.gateway.urls).toEqual([FAKE_URL])
    expect(f.locks.holds(lockName(session()!.deviceId!))).toBe(true)
    const id = f.gateway.ring()
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('ringing_in'))
    expect(f.ringer.tone).toBe('ring')
    expect(hub.answer(SLOT, id)).toEqual({ ok: true })
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    expect(session()!.calls[0].answeredAt).toBeGreaterThan(0)
    expect(f.ringer.tone).toBe('off')
    hub.hangup(SLOT, id)
    await waitFor(() => expect(session()!.calls).toEqual([]))
    expect(session()!.history[0]).toMatchObject({ id, reason: 'hung_up', remote: { number: '+17245550199', name: 'Dana Whitfield' } })
    expect(session()!.history[0].endedAt).toBeGreaterThan(0)
    expect(f.gateway.refused).toEqual([])
  })

  it('dials out, and refuses an ordinary call while not available but places 911 at once', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    f.microphone.permission = 'denied'
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('mic_denied'))
    expect(hub.dial(SLOT, 'abc')).toEqual({ ok: false, why: 'invalid' })
    expect(hub.dial(SLOT, '202')).toEqual({ ok: false, why: 'not_available' })
    expect(hub.dial('t1:nobody', '911')).toEqual({ ok: false, why: 'emergency_unavailable' })
    expect(hub.dial('t1:nobody', '202')).toEqual({ ok: false, why: 'not_available' })
    const d = hub.dial(SLOT, '9-911')
    expect(d).toMatchObject({ ok: true, emergency: true })
    await waitFor(() => expect(session()!.calls[0]?.noMicrophone).toBe(true))
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    expect(f.gateway.received.find((m) => m.type === 'call')?.body).toMatchObject({ to: '911' })
  })

  it('an ordinary call goes out when available', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const d = hub.dial(SLOT, '(724) 555-0100')
    expect(d).toMatchObject({ ok: true, emergency: false })
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    expect(f.gateway.received.find((m) => m.type === 'call')?.body).toMatchObject({ to: '7245550100' })
  })

  it('enrolls: the microphone, a key, the proof, the POST, the key store, then connects', async () => {
    const f = fakeCalling()
    const posted = vi.fn(() => ({ device_id: '6a9e2f14-3b7c-4d18-a5e0-000000000001', gateway_url: FAKE_URL, line: { user: 'u-ada', extension: '201', name: 'Ada Park' } }))
    const { hub, phase, calls } = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': posted })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    await hub.enroll(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    const body = calls.find((c) => c.method === 'POST')!.body as Record<string, unknown>
    expect(body).toMatchObject({ user_key: 'u-ada', key_alg: 'ES256', platform: 'browser', label: 'Chrome on macOS', model: 'Chrome on macOS', app_version: '0.1.0' })
    expect((body.proof as { sig: string }).sig).toMatch(/^[A-Za-z0-9_-]{86}$/)
    expect(f.store.records.get(SLOT)?.device_id).toBe('6a9e2f14-3b7c-4d18-a5e0-000000000001')
    expect(f.ringer.unlocks).toBeGreaterThan(0)
  })

  it('a refused microphone or a refused enrollment leaves the line to set up, saying why', async () => {
    const f = fakeCalling()
    const { hub, phase, session } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': new ApiError(409, 'This line already has 10 devices. Sign one out first.', { code: 'too_many_devices' }),
    })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    f.microphone.answer = 'denied'
    await hub.enroll(SLOT)
    expect(phase()).toBe('not_enrolled')
    expect(hub.getSnapshot().microphone).toBe('denied')
    f.microphone.answer = 'missing'
    await hub.enroll(SLOT)
    expect(session()!.error).toMatch(/No microphone could be used/)
    f.microphone.answer = 'granted'
    await hub.enroll(SLOT)
    expect(session()!.error).toBe('This line already has 10 devices. Sign one out first.')
    expect(f.store.records.size).toBe(0)
  })

  it('signed out by the gateway: the key is deleted and the page says so', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { phase } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    f.gateway.signOut()
    await waitFor(() => expect(phase()).toBe('signed_out'))
    await waitFor(() => expect(f.store.records.size).toBe(0))
  })

  it('another tab holds the device: nothing connects until "Use here"', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    f.locks.elsewhere.add(lockName(rec.device_id))
    const { hub, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('other_tab'))
    expect(f.gateway.urls).toEqual([])
    await hub.useHere(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    // and back: the other tab takes it, and the gateway replaces this session
    f.locks.steal(lockName(rec.device_id))
    f.gateway.replace()
    await waitFor(() => expect(phase()).toBe('other_tab'))
  })

  it('a build without the gateway’s origin, an insecure page and a key store upgraded elsewhere each say so', async () => {
    const a = fakeCalling({ origins: [] })
    expect((await settle(start(a))).phase()).toBe('not_in_build')
    const b = fakeCalling({ support: 'insecure' })
    expect((await settle(start(b))).phase()).toBe('insecure')
    const c = fakeCalling()
    c.store.fail = Object.assign(new Error('upgraded'), { name: 'VersionError' })
    expect((await settle(start(c))).phase()).toBe('store_stale')
    const d = fakeCalling()
    d.store.fail = new Error('blocked')
    expect((await settle(start(d))).phase()).toBe('store_failed')
  })

  it('lines that fail to load say why; a line that is not ready gets no session', async () => {
    const f = fakeCalling()
    const { hub } = start(f, new Error('Can’t reach the server.'))
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'error', error: 'Can’t reach the server.' }))
    const g = fakeCalling()
    const { hub: h2 } = start(g, [{ ...LINE, state: 'no_gateway', device_url: undefined }])
    await waitFor(() => expect(h2.getSnapshot().lines.t1?.status).toBe('ok'))
    expect(h2.getSnapshot().sessions).toEqual([])
  })
})

/** Lets the hub's async start settle. */
async function settle<T extends { phase: () => unknown }>(x: T): Promise<T> {
  await waitFor(() => expect(x.phase()).not.toBe('loading'))
  await new Promise((r) => setTimeout(r, 0))
  return x
}

describe('the hub, less often', () => {
  it('StrictMode’s unmount and mount keep one session; the last release stops it, and a new hold starts again', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, release, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    release()
    const again = hub.retain() // within the same tick: nothing was let go
    await new Promise((r) => setTimeout(r, 10))
    expect(phase()).toBe('available')
    expect(f.gateway.urls).toHaveLength(1)
    again()
    await waitFor(() => expect(hub.getSnapshot().sessions).toEqual([]))
    expect(f.gateway.connected).toBe(false)
    const third = hub.retain()
    await waitFor(() => expect(phase()).toBe('available'))
    expect(f.gateway.urls).toHaveLength(2)
    third()
  })

  it('follows the organizations: a new one is loaded, one that is gone ends its sessions', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, api, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    hub.setTenants(api, [])
    expect(hub.getSnapshot().sessions).toEqual([])
    expect(hub.getSnapshot().lines).toEqual({})
  })

  it('reads lines again on request: a newer read wins, a line that changed is kept, one that is gone ends', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    let answers: ((v: unknown) => void)[] = []
    const api = { get: vi.fn(() => new Promise((r) => answers.push(r))) } as unknown as Api
    const hub = new Hub(f.deps)
    hubs.push(hub)
    hub.setTenants(api, [OWNER])
    hub.retain()
    hub.refresh('t1') // still loading: not asked twice
    expect(answers).toHaveLength(1)
    answers[0]({ lines: [LINE] })
    await waitFor(() => expect(hub.getSnapshot().sessions[0]?.phase).toBe('available'))
    hub.refresh('t9') // not one of this person's organizations
    hub.refresh('t1')
    expect(hub.getSnapshot().lines.t1?.status).toBe('ok') // the lines on screen stay while they are read again
    hub.refresh('t1')
    expect(answers).toHaveLength(2)
    answers = []
    ;(hub as unknown as { load(t: string): Promise<void> }).load('t1')
    ;(hub as unknown as { load(t: string): Promise<void> }).load('t1')
    answers[1]({ lines: [{ ...LINE, ring: 'app' }] })
    answers[0]({ lines: [] }) // older: ignored
    await waitFor(() => expect(hub.getSnapshot().sessions[0]?.line.ring).toBe('app'))
    ;(hub as unknown as { load(t: string): Promise<void> }).load('t1')
    answers[2]({ lines: [] })
    await waitFor(() => expect(hub.getSnapshot().sessions).toEqual([]))
  })

  it('a stored key that cannot sign is not recognized; setting up again signs the old device out', async () => {
    const f = fakeCalling()
    f.store.records.set(SLOT, { device_id: 'old-device', gateway_url: FAKE_URL, keys: 'not a fake key', created_at: '2026-12-01T00:00:00.000Z' })
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': { device_id: '6a9e2f14-3b7c-4d18-a5e0-000000000002', gateway_url: FAKE_URL, line: { user: 'u-ada', extension: '201', name: 'Ada Park' } },
      'DELETE /me/devices/old-device': new Error('gone already'),
    })
    await waitFor(() => expect(phase()).toBe('not_recognized'))
    await hub.enroll(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/old-device'])
  })

  it('a device enrolled but not kept (the key store failed) is signed out again', async () => {
    const f = fakeCalling()
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': () => {
        f.store.fail = Object.assign(new Error('upgraded'), { name: 'VersionError' })
        return { device_id: 'new-device', gateway_url: FAKE_URL, line: { user: 'u-ada', extension: '201', name: 'Ada Park' } }
      },
      'DELETE /me/devices/new-device': null,
    })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    const busy = hub.enroll(SLOT)
    await hub.enroll(SLOT) // a second click while the first runs does nothing
    await hub.enroll('t1:nobody')
    await busy
    expect(phase()).toBe('store_stale')
    await waitFor(() => expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/new-device']))
  })

  it('a stored gateway URL this build does not allow is not used', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada', undefined, 'wss://elsewhere.example/v1/device')
    const { phase } = start(f)
    await waitFor(() => expect(phase()).toBe('not_in_build'))
  })

  it('signs this browser out: the API, then the key; never during a 911 call', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    const { hub, phase, session, calls } = start(f, [LINE], [OWNER], { [`DELETE /me/devices/${rec.device_id}`]: null })
    await waitFor(() => expect(phase()).toBe('available'))
    hub.dial(SLOT, '911')
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    await hub.signOutHere(SLOT)
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    hub.hangup(SLOT, session()!.calls[0].id)
    await waitFor(() => expect(session()!.calls).toEqual([]))
    await hub.signOutHere(SLOT)
    expect(phase()).toBe('not_enrolled')
    expect(f.store.records.size).toBe(0)
    expect(hub.localDevices().size).toBe(0)
    await hub.signOutHere(SLOT) // nothing left to sign out
    await hub.signOutHere('t1:nobody')
  })

  it('911 from a tab that does not own the device takes it back at once', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    f.locks.elsewhere.add(lockName(rec.device_id))
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('other_tab'))
    expect(hub.dial(SLOT, '911')).toMatchObject({ ok: true, emergency: true })
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    expect(f.locks.holds(lockName(rec.device_id))).toBe(true)
  })

  it('"Use here" waits for the microphone when it is blocked, and the session starts once it is allowed', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    f.locks.elsewhere.add(lockName(rec.device_id))
    const { hub, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('other_tab'))
    f.microphone.set('denied')
    await hub.useHere(SLOT)
    expect(phase()).toBe('mic_denied')
    await hub.useHere('t1:nobody')
    f.microphone.set('granted')
    await waitFor(() => expect(phase()).toBe('available'))
    f.microphone.set('granted') // the same again changes nothing
    // another tab takes it; this one keeps its session until the gateway replaces it
    f.locks.steal(lockName(rec.device_id))
    await new Promise((r) => setTimeout(r, 0))
    expect(phase()).toBe('available')
  })

  it('offline before the first session; reconnecting after one; the gateway can say the line is unavailable', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    f.gateway.refuse = 1011
    const { phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('offline'))
    f.gateway.refuse = undefined
    await waitFor(() => expect(phase()).toBe('available'), { timeout: 4000 })
    f.gateway.sendLine({ user: 'u-ada', extension: '201', name: 'Ada Park', ring: 'everywhere', state: 'unavailable', reason: 'engine_unavailable' })
    await waitFor(() => expect(phase()).toBe('line_unavailable'))
    expect(session()!.gatewayLine).toMatchObject({ reason: 'engine_unavailable' })
    f.gateway.drop()
    await waitFor(() => expect(phase()).toBe('reconnecting'))
  })

  it('not recognized for a minute (4401) is never a wipe', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      const f = fakeCalling()
      f.enrolled('t1', 'u-ada')
      f.gateway.refuse = 4401
      const { phase } = start(f)
      await vi.waitFor(() => expect(f.gateway.urls.length).toBeGreaterThan(0))
      vi.setSystemTime(Date.now() + 61_000)
      await vi.waitFor(() => expect(phase()).toBe('not_recognized'), { timeout: 4000 })
      expect(f.store.records.size).toBe(1)
    } finally { vi.useRealTimers() }
  })

  it('actions on a line or call it does not know are refused', () => {
    const f = fakeCalling()
    const { hub } = start(f)
    expect(hub.answer('t1:nobody', 'x')).toEqual({ ok: false, reason: 'unknown_call' })
    expect(hub.completeConsult('t1:nobody', 'x')).toEqual({ ok: false, reason: 'unknown_call' })
    expect(hub.cancelConsult('t1:nobody', 'x')).toEqual({ ok: false, reason: 'unknown_call' })
    expect(hub.consult('t1:nobody', 'x', '911')).toEqual({ ok: false, why: 'emergency_unavailable' })
  })

  it('sound that needs a click is said only while a line is available', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    f.ringer.isLocked = true
    const { hub, phase } = start(f)
    expect(hub.getSnapshot().soundLocked).toBe(false)
    await waitFor(() => expect(phase()).toBe('available'))
    expect(hub.getSnapshot().soundLocked).toBe(true)
    hub.unlockSound()
    expect(hub.getSnapshot().soundLocked).toBe(false)
  })

  it('keeps the times and notices of the last 50 calls only', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { session, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const ids = Array.from({ length: 52 }, () => f.gateway.ring({ number: '201' }))
    await waitFor(() => expect(session()!.calls).toHaveLength(52))
    for (const id of ids) f.gateway.cancel(id, 'timeout')
    await waitFor(() => expect(session()!.history).toHaveLength(50))
    expect(session()!.calls).toEqual([])
    expect(session()!.history.every((c) => c.endedAt !== undefined)).toBe(true)
  })

  it('a line whose session holds a call stays until the call ends', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    let lines = [LINE]
    const { hub, phase, session } = start(f, [LINE], [OWNER], {})
    await waitFor(() => expect(phase()).toBe('available'))
    ;(hub as unknown as { api: Api }).api = { get: async () => ({ lines }) } as unknown as Api
    f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    lines = []
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [] }))
    expect(session()).toBeDefined()
  })
})

/** A promise a test settles. */
function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}

describe('the hub when things change while it waits', () => {
  it('the same organizations again change nothing', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, api, phase, calls } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    hub.setTenants(api, [OWNER])
    expect(calls.filter((c) => c.path === '/tenants/t1/me/lines')).toHaveLength(1)
    expect(phase()).toBe('available')
  })

  it('a session that ends while the key store, the key or the lock is still answering goes no further', async () => {
    for (const wait of ['store', 'signer', 'lock'] as const) {
      const f = fakeCalling()
      f.enrolled('t1', 'u-ada')
      const d = deferred<void>()
      if (wait === 'store') { const get = f.store.get.bind(f.store); f.store.get = async (slot) => { await d.promise; return get(slot) } }
      if (wait === 'signer') { const signer = f.deps.keys.signer; f.deps.keys = { ...f.deps.keys, signer: async (k) => { await d.promise; return signer(k) } } }
      if (wait === 'lock') { const acquire = f.locks.acquire.bind(f.locks); f.locks.acquire = async (n, st) => { await d.promise; return acquire(n, st) } }
      const { hub, api } = start(f)
      await waitFor(() => expect(hub.getSnapshot().sessions).toHaveLength(1))
      await new Promise((r) => setTimeout(r, 0))
      hub.setTenants(api, [])
      d.resolve()
      await new Promise((r) => setTimeout(r, 10))
      expect(f.gateway.urls).toEqual([])
      expect(f.locks.holds(lockName('00000000-0000-4000-8000-00000000d0d0'))).toBe(false)
    }
  })

  it('a microphone blocked while the lock was being taken keeps calls off', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const d = deferred<void>()
    const acquire = f.locks.acquire.bind(f.locks)
    f.locks.acquire = async (n, st) => { await d.promise; return acquire(n, st) }
    const { hub, phase } = start(f)
    await waitFor(() => expect(hub.getSnapshot().sessions).toHaveLength(1))
    await new Promise((r) => setTimeout(r, 0))
    f.microphone.set('denied')
    d.resolve()
    await waitFor(() => expect(phase()).toBe('mic_denied'))
    expect(f.gateway.urls).toEqual([])
  })

  it('"Use here" on a session that ends meanwhile does nothing', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    f.locks.elsewhere.add(lockName(rec.device_id))
    const { hub, api, phase } = start(f)
    await waitFor(() => expect(phase()).toBe('other_tab'))
    const using = hub.useHere(SLOT)
    hub.setTenants(api, [])
    await using
    expect(f.gateway.urls).toEqual([])
    expect(f.locks.holds(lockName(rec.device_id))).toBe(false)
  })

  it('a microphone allowed again while a 911 call already runs the session changes nothing', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    f.microphone.permission = 'denied'
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('mic_denied'))
    hub.dial(SLOT, '911')
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    f.microphone.set('granted')
    expect(f.gateway.urls).toHaveLength(1)
  })
})

describe('a sign-out during a 911 call', () => {
  it('keeps the call; the key goes once it ends, and setting up again waits for it', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': { device_id: '6a9e2f14-3b7c-4d18-a5e0-000000000003', gateway_url: FAKE_URL, line: { user: 'u-ada', extension: '201', name: 'Ada Park' } },
    })
    await waitFor(() => expect(phase()).toBe('available'))
    hub.dial(SLOT, '911')
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    f.gateway.signOut()
    await waitFor(() => expect(phase()).toBe('signed_out'))
    expect(session()!.calls[0].state).toBe('active') // D15
    expect(f.store.records.size).toBe(1)
    await hub.enroll(SLOT)
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    hub.hangup(SLOT, session()!.calls[0].id)
    await waitFor(() => expect(f.store.records.size).toBe(0))
    expect(phase()).toBe('signed_out')
  })
})

