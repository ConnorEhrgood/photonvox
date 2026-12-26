import { waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type Api } from '../api/client'
import * as API from '../api/fixtures'
import type { EnrollRefusal, Line, TenantAccess } from '../api/types'
import { ENROLL_LINE_FULL, ENROLL_TOO_MANY, ENROLL_UNREADABLE } from './copy'
import { OWNER, TECH_A, USER } from '../test/helpers'
import { FAKE_ORIGIN, FAKE_URL, fakeCalling, type FakeCalling } from './fakeEngine'
import { Hub, lineTenants, ROUTE, type SessionView } from './hub'
import { lockName } from './lock'
import { rememberSignedOut, wasSignedOut } from './signedOut'

// vox-api's answers are src/api/fixtures.ts's (as the API answers, src/api/devices.test.ts), with this test's names.
const LINE: Line = { ...API.LINE, phone_system_id: 'ps1', user: 'u-ada', extension: '201', name: 'Ada Park', site_id: 's1', device_url: FAKE_URL }
const SLOT = 't1:u-ada'
const ENROLLED = (device_id: string) => ({ ...API.ENROLLED, device_id, gateway_url: FAKE_URL, line: { user: 'u-ada', extension: '201', name: 'Ada Park' } })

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
let fakes: FakeCalling[] = []
afterEach(() => {
  for (const h of hubs) (h as unknown as { detach(): void }).detach()
  // Every frame the device sent passed the contract's guard (the fake records any it refuses).
  for (const f of fakes) expect(f.gateway.refused).toEqual([])
  hubs = []
  fakes = []
})

function start(f: FakeCalling, lines: Line[] | Error = [LINE], tenants: TenantAccess[] = [OWNER], extra: Record<string, unknown> = {}) {
  fakes.push(f)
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
    const posted = vi.fn(() => ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000001'))
    const { hub, phase, calls } = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': posted })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    await hub.enroll(SLOT, 'draft-2026-12-22')
    await waitFor(() => expect(phase()).toBe('available'))
    const body = calls.find((c) => c.method === 'POST')!.body as Record<string, unknown>
    expect(body).toMatchObject({ emergency_notice: 'draft-2026-12-22', user_key: 'u-ada', key_alg: 'ES256', platform: 'browser', label: 'Chrome on macOS', model: 'Chrome on macOS', app_version: '0.1.0' })
    // Exactly vox-api's EnrollIn and Proof (src/api/devices.test.ts reads them from routes/devices.py): t whole seconds, sig P1363.
    expect(Object.keys(body).sort()).toEqual([...API.KEYS.enrollBody].sort())
    expect(Object.keys(body.proof as object).sort()).toEqual([...API.KEYS.proof].sort())
    expect(Number.isInteger((body.proof as { t: number }).t)).toBe(true)
    expect((body.proof as { sig: string }).sig).toMatch(/^[A-Za-z0-9_-]{86}$/)
    expect(atob((body.public_key as string).replace(/-/g, '+').replace(/_/g, '/'))).toHaveLength(91) // the uncompressed P-256 SPKI
    expect(f.store.records.get(SLOT)?.device_id).toBe('6a9e2f14-3b7c-4d18-a5e0-000000000001')
    expect(f.ringer.unlocks).toBeGreaterThan(0)
  })

  it('a refused microphone or a refused enrollment leaves the line to set up, saying why', async () => {
    const f = fakeCalling()
    const { hub, phase, session } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': API.apiError(API.REFUSED.too_many_devices),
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
    expect(session()!.error).toBe(ENROLL_LINE_FULL)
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
    expect(wasSignedOut(SLOT)).toBe(true)
  })

  it('what the page remembers of a sign-out goes once the line is set up again, and rubbish in the storage says nothing', async () => {
    rememberSignedOut(SLOT)
    rememberSignedOut('t9:u-else')
    const { hub, phase, session } = start(fakeCalling(), [LINE], [OWNER], { 'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000009') })
    await waitFor(() => expect(phase()).toBe('signed_out'))
    await hub.enroll(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    expect(wasSignedOut(SLOT)).toBe(false)
    hub.dismissSignedOut(SLOT)                    // nothing to dismiss: the line goes on
    expect(session()!.phase).toBe('available')
    expect(wasSignedOut('t9:u-else')).toBe(true)
    for (const bad of ['{', '"x"', '{"a":1}']) { localStorage.setItem('pv.signed-out', bad); expect(wasSignedOut(SLOT)).toBe(false) }
    localStorage.removeItem('pv.signed-out')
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

  it('each enrollment refusal is said in vox-api’s sentence (but a full line); those that say the line changed read the lines again', async () => {
    // routes/devices.py REFUSALS: the link moved, the line's state or site changed → the list of lines is out of date.
    const stale: EnrollRefusal[] = ['not_linked', 'site_not_reached', 'not_published', 'adopted', 'no_credential', 'no_gateway']
    for (const code of API.ENROLL_CODES) {
      const f = fakeCalling()
      const refused = code === 'organization_suspended' ? API.REFUSED.suspended : API.REFUSED[code]
      const { hub, phase, session, calls } = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': API.apiError(refused) })
      await waitFor(() => expect(phase()).toBe('not_enrolled'))
      await hub.enroll(SLOT)
      expect(session()!.error, code).toBe(code === 'too_many_devices' ? ENROLL_LINE_FULL : (refused.body.detail as { detail: string }).detail)
      await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines'), code).toHaveLength(stale.includes(code) ? 2 : 1))
      expect(f.store.records.size).toBe(0)
    }
  })

  it('too many enrollments (429) and a body vox-api cannot read (422, no code) are said in our words', async () => {
    for (const [refused, said] of [[API.REFUSED.too_many, ENROLL_TOO_MANY], [API.REFUSED.unreadable, ENROLL_UNREADABLE]] as const) {
      const f = fakeCalling()
      const { hub, phase, session, calls } = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': API.apiError(refused) })
      await waitFor(() => expect(phase()).toBe('not_enrolled'))
      await hub.enroll(SLOT)
      expect(session()!.error).toBe(said)
      expect(calls.filter((c) => c.path === '/tenants/t1/me/lines')).toHaveLength(1)
    }
  })

  it('a stored key that cannot sign is not recognized; setting up again signs the old device out', async () => {
    const f = fakeCalling()
    f.store.records.set(SLOT, { device_id: 'old-device', gateway_url: FAKE_URL, keys: 'not a fake key', created_at: '2026-12-01T00:00:00.000Z' })
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000002'),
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
        return ENROLLED('new-device')
      },
      'DELETE /me/devices/new-device': API.SIGNED_OUT,
    })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    const busy = hub.enroll(SLOT)
    await hub.enroll(SLOT) // a second click while the first runs does nothing
    await hub.enroll('t1:nobody')
    await busy
    expect(phase()).toBe('store_stale')
    await waitFor(() => expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/new-device']))
  })

  it('a full line says who can sign a device out: vox-api counts phones an admin paired, which the person’s own list never shows', async () => {
    const f = fakeCalling()
    const { hub, phase, session } = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': API.apiError(API.REFUSED.too_many_devices) })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    await hub.enroll(SLOT)
    expect(session()!.error).toBe('This line already has 10 devices. Sign out one you no longer use under Your devices on My phone, or ask your admin to sign one out.')
  })

  it('signs this browser out: the API, then the key; never during a 911 call', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    const { hub, phase, session, calls } = start(f, [LINE], [OWNER], { [`DELETE /me/devices/${rec.device_id}`]: API.SIGNED_OUT })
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
    await waitFor(() => expect(phase()).toBe('available'), { timeout: 8000 })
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
      // The minute runs from the first refusal, which on a busy machine comes after this line: so another minute goes by at each look, not one before it.
      await vi.waitFor(() => { vi.setSystemTime(Date.now() + 61_000); expect(phase()).toBe('not_recognized') }, { timeout: 15_000, interval: 100 })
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
    const id = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    hub.answer(SLOT, id)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    lines = []
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [], gateway: false }))
    expect(session()).toBeDefined()
  })
})

describe('what a failed or older answer does to the lines', () => {
  it('a failed refresh keeps the lines already read when the network or the server failed, and not when the API refused', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase } = start(f, [LINE], [OWNER], {})
    await waitFor(() => expect(phase()).toBe('available'))
    const before = hub.getSnapshot().lines.t1
    expect(before).toMatchObject({ status: 'ok', lines: [LINE] })
    let fail: unknown = new ApiError(0, 'Can’t reach the server. Check your connection and try again.')
    ;(hub as unknown as { api: Api }).api = { get: async () => { throw fail } } as unknown as Api
    hub.refresh('t1')
    await new Promise((r) => setTimeout(r, 20))
    expect(hub.getSnapshot().lines.t1).toEqual(before)                       // the network: what was read stays
    fail = new ApiError(503, 'Unavailable')
    hub.refresh('t1')
    await new Promise((r) => setTimeout(r, 20))
    expect(hub.getSnapshot().lines.t1).toEqual(before)                       // the server: stays
    fail = new ApiError(403, 'Not allowed')
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1?.status).toBe('error'))   // the API refused: access changed, the old answer is not kept
  })

  it('an API that does not say whether the app is offered is taken at what its lines show', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase } = start(f, [LINE], [OWNER], {})
    await waitFor(() => expect(phase()).toBe('available'))
    const answer = (lines: Line[]) => { ;(hub as unknown as { api: Api }).api = { get: async () => ({ lines }) } as unknown as Api }
    answer([LINE])
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [LINE], gateway: true }))     // a ready line: offered
    answer([])
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [], gateway: false }))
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

describe('the line’s gateway moves (P3’s set-gateway writes a new device_url)', () => {
  const OLD_URL = 'wss://gw-old.example.com:8443/v1/device'
  const NEW_URL = 'wss://gw-new.example.com:8443/v1/device'

  it('a device stored for the old address is never dialed: the line says to set it up again, which signs the old device out', async () => {
    // With the old origin still in the build, and without it (where it used to end at "not in this build" with nothing to click).
    for (const origins of [[FAKE_ORIGIN, 'wss://gw-old.example.com:8443'], [FAKE_ORIGIN]]) {
      const f = fakeCalling({ origins })
      f.enrolled('t1', 'u-ada', 'old-device', OLD_URL)
      const { hub, phase, session, calls } = start(f, [LINE], [OWNER], {
        'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000004'),
        'DELETE /me/devices/old-device': API.SIGNED_OUT,
      })
      await waitFor(() => expect(phase()).toBe('moved'))
      expect(f.gateway.urls).toEqual([])
      expect(session()!.deviceId).toBe('old-device') // "This browser" on My phone, with its Sign out
      expect(hub.localDevices()).toEqual(new Set(['old-device']))
      await hub.enroll(SLOT)
      await waitFor(() => expect(phase()).toBe('available'))
      expect(f.gateway.urls).toEqual([FAKE_URL])
      expect(f.store.records.get(SLOT)?.gateway_url).toBe(FAKE_URL)
      expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/old-device'])
    }
  })

  it('the same address written another way is no move; a stored address that is not a URL is one', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada', undefined, 'wss://GATEWAY.fake.test:8443/v1/device')
    const { phase } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const g = fakeCalling()
    g.enrolled('t1', 'u-ada', undefined, 'not a url')
    const { phase: p2 } = start(g)
    await waitFor(() => expect(p2()).toBe('moved'))
  })

  it('a line that moves between two reads lets the device at the old address go, but never while a call is up', async () => {
    const f = fakeCalling({ origins: [FAKE_ORIGIN, 'wss://gw-new.example.com:8443'] })
    f.enrolled('t1', 'u-ada')
    let lines = [LINE]
    const { hub, phase, session } = start(f, [LINE], [OWNER], { 'GET /tenants/t1/me/lines': () => ({ lines }) })
    await waitFor(() => expect(phase()).toBe('available'))
    const id = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    hub.answer(SLOT, id)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    lines = [{ ...LINE, device_url: NEW_URL }]
    hub.refresh('t1')
    await waitFor(() => expect(session()!.line.device_url).toBe(NEW_URL))
    expect(phase()).toBe('available')
    expect(session()!.calls[0].state).toBe('active')
    hub.hangup(SLOT, id)
    await waitFor(() => expect(session()!.calls).toEqual([]))
    hub.refresh('t1') // the next read, once the call is over
    await waitFor(() => expect(phase()).toBe('moved'))
    expect(f.gateway.connected).toBe(false)
    expect(f.store.records.size).toBe(1) // kept, to sign it out after setting up again
    lines = [LINE] // and back (set-gateway to the first address again): the device there is used again
    hub.refresh('t1')
    await waitFor(() => expect(phase()).toBe('available'))
    expect(f.gateway.urls).toEqual([FAKE_URL, FAKE_URL])
  })

  it('a line not set up here follows its address out of this build and back; the same address again changes nothing', async () => {
    const f = fakeCalling()
    let lines = [LINE]
    const { hub, phase, calls } = start(f, [LINE], [OWNER], { 'GET /tenants/t1/me/lines': () => ({ lines }) })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    lines = [{ ...LINE, device_url: OLD_URL }]
    hub.refresh('t1')
    await waitFor(() => expect(phase()).toBe('not_in_build'))
    lines = [LINE]
    hub.refresh('t1')
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    hub.refresh('t1')
    await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines')).toHaveLength(4))
    await new Promise((r) => setTimeout(r, 0))
    expect(phase()).toBe('not_enrolled')
  })

  it('an enrollment that answers another gateway than the line named reads the lines again; the device dials what vox-api answered', async () => {
    const f = fakeCalling({ origins: [FAKE_ORIGIN, 'wss://gw-new.example.com:8443'] })
    let lines = [LINE]
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'GET /tenants/t1/me/lines': () => ({ lines }),
      'POST /tenants/t1/me/devices': () => {
        lines = [{ ...LINE, device_url: NEW_URL }]
        return { ...ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000005'), gateway_url: NEW_URL }
      },
    })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    await hub.enroll(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    await waitFor(() => expect(hub.getSnapshot().sessions[0].line.device_url).toBe(NEW_URL))
    expect(calls.filter((c) => c.path === '/tenants/t1/me/lines')).toHaveLength(2)
    await new Promise((r) => setTimeout(r, 0))
    expect(phase()).toBe('available')
    expect(f.gateway.urls).toEqual([NEW_URL])
  })
})

describe('the line’s gateway moves, at enrollment', () => {
  it('a gateway outside this build is never dialed, even one vox-api answers when enrolling (the device stores and signs that URL, D9)', async () => {
    const f = fakeCalling()
    const ELSEWHERE = 'wss://gw-elsewhere.example/v1/device'
    let lines = [LINE]
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'GET /tenants/t1/me/lines': () => ({ lines }),
      'POST /tenants/t1/me/devices': () => {
        lines = [{ ...LINE, device_url: ELSEWHERE }]
        return { ...ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000006'), gateway_url: ELSEWHERE }
      },
    })
    await waitFor(() => expect(phase()).toBe('not_enrolled'))
    await hub.enroll(SLOT)
    expect(phase()).toBe('not_in_build')
    await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines')).toHaveLength(2))
    await waitFor(() => expect(hub.getSnapshot().sessions[0].line.device_url).toBe(ELSEWHERE))
    await new Promise((r) => setTimeout(r, 0))
    expect(phase()).toBe('not_in_build')
    expect(f.gateway.urls).toEqual([])
  })
})

describe('a sign-out during a 911 call', () => {
  it('keeps the call; the key goes once it ends, and setting up again waits for it', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000003'),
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


describe('a call is never left without its controls (review fixes, 2026-12-12)', () => {
  const sent = (f: FakeCalling, type: string) => f.gateway.received.filter((m) => m.type === type).map((m) => m.body as { call_id: string; reason?: string })

  it('this browser cannot be signed out while any call is up on it', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    const { hub, phase, session, calls } = start(f, [LINE], [OWNER], { [`DELETE /me/devices/${rec.device_id}`]: API.SIGNED_OUT })
    await waitFor(() => expect(phase()).toBe('available'))
    const id = f.gateway.ring()
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('ringing_in'))
    hub.answer(SLOT, id)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    await hub.signOutHere(SLOT)
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(phase()).toBe('available')
    expect(f.store.records.size).toBe(1)
  })

  it('signing this browser out: a 404 (no such device of this person’s) still deletes the key; any other failure keeps it', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    let answer: unknown = new ApiError(0, 'Can’t reach the server. Check your connection and try again.')
    const { hub, phase } = start(f, [LINE], [OWNER], { [`DELETE /me/devices/${rec.device_id}`]: () => answer })
    await waitFor(() => expect(phase()).toBe('available'))
    await expect(hub.signOutHere(SLOT)).rejects.toThrow('Can’t reach the server')
    expect(f.store.records.size).toBe(1)
    answer = API.apiError(API.REFUSED.not_found)
    await hub.signOutHere(SLOT)
    expect(phase()).toBe('not_enrolled')
    expect(f.store.records.size).toBe(0)
  })

  it('a 911 call placed while the sign-out was on its way keeps the session; the gateway’s sign-out deletes the key after it (D15)', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    let hub: Hub | undefined
    const t = start(f, [LINE], [OWNER], { [`DELETE /me/devices/${rec.device_id}`]: () => { hub!.dial(SLOT, '911'); return API.SIGNED_OUT } })
    hub = t.hub
    await waitFor(() => expect(t.phase()).toBe('available'))
    await hub.signOutHere(SLOT)
    expect(t.session()!.calls[0]?.emergency).toBe(true)
    await waitFor(() => expect(t.session()!.calls[0]?.state).toBe('active'))
    expect(f.gateway.connected).toBe(true)
    expect(f.store.records.size).toBe(1)
  })

  it('a session shut with ordinary calls up ends them cleanly: bye or busy sent, peers closed, nothing left on screen', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session, release } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const active = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    hub.answer(SLOT, active)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    const ringing = f.gateway.ring({ number: '+17245550123' })
    await waitFor(() => expect(session()!.calls).toHaveLength(2))
    release()
    await waitFor(() => expect(hub.getSnapshot().sessions).toEqual([]))
    expect(sent(f, 'bye')).toEqual([{ call_id: active, reason: 'hung_up' }])
    expect(sent(f, 'decline')).toEqual([{ call_id: ringing, reason: 'busy' }])
    expect(f.media.made.every((p) => p.closed)).toBe(true)
    expect(f.gateway.connected).toBe(false)
    expect(hub.hangup(SLOT, active)).toEqual({ ok: false, reason: 'unknown_call' })
    expect(f.gateway.refused).toEqual([])
  })

  it('a hub let go during a 911 call keeps it, ends the ordinary calls, rings nothing, and closes once the 911 call ends (D15)', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session, release } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const ordinary = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    hub.answer(SLOT, ordinary)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    const d = hub.dial(SLOT, '911')
    expect(d).toMatchObject({ ok: true, emergency: true })
    await waitFor(() => expect(session()!.calls.find((c) => c.emergency)?.state).toBe('active'))
    release()
    await waitFor(() => expect(session()!.calls.map((c) => c.emergency)).toEqual([true]))
    expect(sent(f, 'bye').map((b) => b.call_id)).toEqual([ordinary])
    expect(f.gateway.connected).toBe(true)
    expect(f.media.made.filter((p) => !p.closed)).toHaveLength(1)
    const late = f.gateway.ring({ number: '+17245550123' }) // no one could answer here: declined busy at once, never rings out loud
    await waitFor(() => expect(sent(f, 'decline')).toEqual([{ call_id: late, reason: 'busy' }]))
    expect(session()!.calls.map((c) => c.emergency)).toEqual([true])
    expect(f.ringer.tone).toBe('off')
    f.gateway.bye((d as { call: string }).call)
    await waitFor(() => expect(hub.getSnapshot().sessions).toEqual([]))
    expect(f.gateway.connected).toBe(false)
    expect(f.media.made.every((p) => p.closed)).toBe(true)
  })

  it('an organization gone from the list keeps a session with a call up until the call ends', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, api, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    hub.dial(SLOT, '911')
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    hub.setTenants(api, [])
    await new Promise((r) => setTimeout(r, 10))
    expect(session()!.calls[0].state).toBe('active')
    expect(f.gateway.connected).toBe(true)
    expect(f.media.made[0].closed).toBe(false)
    hub.hangup(SLOT, session()!.calls[0].id)
    await waitFor(() => expect(hub.getSnapshot().sessions).toEqual([]))
    expect(sent(f, 'bye')).toHaveLength(1)
    expect(f.gateway.connected).toBe(false)
  })

  it('a line gone from the list keeps its session while a call is up, comes back with the line, and closes once the call ends', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    let lines = [LINE]
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    ;(hub as unknown as { api: Api }).api = { get: async () => ({ lines }) } as unknown as Api
    const id = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    hub.answer(SLOT, id)
    await waitFor(() => expect(session()!.calls[0]?.state).toBe('active'))
    lines = []
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [], gateway: false }))
    const late = f.gateway.ring({ number: '+17245550123' }) // a closing session only finishes its calls: a new one is declined busy
    await waitFor(() => expect(sent(f, 'decline')).toEqual([{ call_id: late, reason: 'busy' }]))
    lines = [LINE]
    hub.refresh('t1') // back: it stays when the call ends
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [LINE], gateway: true }))
    lines = []
    hub.refresh('t1')
    await waitFor(() => expect(hub.getSnapshot().lines.t1).toEqual({ status: 'ok', lines: [], gateway: false }))
    expect(session()).toBeDefined()
    f.gateway.bye(id)
    await waitFor(() => expect(session()).toBeUndefined())
    expect(f.gateway.connected).toBe(false)
  })

  it('a microphone blocked after the session is up turns calls off: nothing rings, each call is declined busy here, 911 still goes', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, phase, session } = start(f)
    await waitFor(() => expect(phase()).toBe('available'))
    const before = f.gateway.ring()
    await waitFor(() => expect(session()!.calls).toHaveLength(1))
    f.microphone.set('denied')
    expect(phase()).toBe('mic_denied')
    expect(hub.dial(SLOT, '202')).toEqual({ ok: false, why: 'not_available' })
    const after = f.gateway.ring({ number: '+17245550123' })
    await waitFor(() => expect(sent(f, 'decline').map((b) => [b.call_id, b.reason])).toEqual([[before, 'busy'], [after, 'busy']]))
    expect(session()!.calls).toEqual([])
    expect(f.ringer.tone).toBe('off')
    await waitFor(() => expect(session()!.history).toHaveLength(2))
    expect(session()!.history.every((c) => c.micBlocked)).toBe(true)
    expect(f.gateway.connected).toBe(true)
    expect(hub.dial(SLOT, '911')).toMatchObject({ ok: true, emergency: true })
    await waitFor(() => expect(session()!.calls[0]?.noMicrophone).toBe(true))
    hub.hangup(SLOT, session()!.calls[0].id)
    f.microphone.set('granted')
    await waitFor(() => expect(phase()).toBe('available'))
  })

  it('two tabs of one browser never enroll one line twice', async () => {
    const f = fakeCalling() // one browser: the key store and the Web Locks are shared
    let n = 0
    const posted = vi.fn(() => ENROLLED(`6a9e2f14-3b7c-4d18-a5e0-00000000000${++n}`))
    const a = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': posted })
    const b = start(f, [LINE], [OWNER], { 'POST /tenants/t1/me/devices': posted })
    await waitFor(() => { expect(a.phase()).toBe('not_enrolled'); expect(b.phase()).toBe('not_enrolled') })
    // B clicks while A is still setting up: told so, and nothing is enrolled
    const answer = deferred<void>()
    const ask = f.microphone.ask.bind(f.microphone)
    f.microphone.ask = async () => { await answer.promise; return ask() }
    const setting = a.hub.enroll(SLOT)
    await waitFor(() => expect(a.phase()).toBe('enrolling'))
    await new Promise((r) => setTimeout(r, 0))
    await b.hub.enroll(SLOT)
    expect(b.phase()).toBe('not_enrolled')
    expect(b.session()!.error).toBe('Calls are being turned on for this line in another tab. Finish there, then come back.')
    answer.resolve()
    await setting
    await waitFor(() => expect(a.phase()).toBe('available'))
    // B clicks again: A's device is taken up, not a second one made; A's tab runs it
    await b.hub.enroll(SLOT)
    await waitFor(() => expect(b.phase()).toBe('other_tab'))
    expect(posted).toHaveBeenCalledTimes(1)
    expect(b.session()!.deviceId).toBe(a.session()!.deviceId)
    expect(f.store.records.get(SLOT)?.device_id).toBe(a.session()!.deviceId)
  })

  it('setting up again never takes up a device this tab let go, and a key store that fails then says so', async () => {
    const f = fakeCalling()
    const rec = f.enrolled('t1', 'u-ada')
    const { hub, phase, calls } = start(f, [LINE], [OWNER], {
      'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-000000000009'),
    })
    await waitFor(() => expect(phase()).toBe('available'))
    const remove = f.store.remove.bind(f.store)
    f.store.remove = async () => { throw new Error('blocked') } // the wipe could not delete the key
    f.gateway.signOut()
    await waitFor(() => expect(phase()).toBe('signed_out'))
    expect(f.store.records.get(SLOT)?.device_id).toBe(rec.device_id)
    f.store.remove = remove
    await hub.enroll(SLOT)
    await waitFor(() => expect(phase()).toBe('available'))
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    f.gateway.signOut()
    await waitFor(() => expect(phase()).toBe('signed_out'))
    f.store.fail = Object.assign(new Error('upgraded'), { name: 'VersionError' })
    await hub.enroll(SLOT)
    expect(phase()).toBe('store_stale')
  })

  it('an organization whose lines are not read says so instead of loading', async () => {
    const f = fakeCalling()
    const { hub } = start(f, [LINE], [OWNER, { ...TECH_A, id: 't2' }])
    await waitFor(() => expect(hub.getSnapshot().lines.t1?.status).toBe('ok'))
    expect(hub.getSnapshot().lines.t2).toEqual({ status: 'none' })
  })
})

describe('presence (P11)', () => {
  const STATES = [{ extension: '202', state: 'on_call' as const, since: '2026-12-15T14:00:00.000Z' }]
  const watches = (f: FakeCalling) => f.gateway.received.filter((m) => m.type === 'presence_watch').length

  it('watches only while a page asks, counting pages; a session set up while one asks watches too', async () => {
    const f = fakeCalling({ gateway: { presence: { states: STATES, parked: [{ slot: '5901', since: '2026-12-15T14:01:00.000Z' }] } } })
    f.enrolled('t1', 'u-ada')
    const { hub, session } = start(f)
    await waitFor(() => expect(session()?.phase).toBe('available'))
    expect(session()?.features.presence).toBe(true)
    expect(session()?.presence).toBeUndefined()
    expect(watches(f)).toBe(0)
    const one = hub.watchPresence('t1')
    const two = hub.watchPresence('t1')
    await waitFor(() => expect(session()?.presence?.status).toBe('live'))
    expect(session()?.presence?.states['202']?.state).toBe('on_call')
    expect(session()?.presence?.parked).toEqual([{ slot: '5901', since: '2026-12-15T14:01:00.000Z' }])
    expect(watches(f)).toBe(1)
    f.gateway.presenceChange([{ extension: '202', state: 'available', since: '2026-12-15T14:02:00.000Z' }], [])
    await waitFor(() => expect(session()?.presence?.states['202']?.state).toBe('available'))
    expect(session()?.presence?.parked).toEqual([])
    one()
    one() // twice: once
    expect(session()?.presence?.status).toBe('live')
    two()
    expect(session()?.presence).toBeUndefined()
    await waitFor(() => expect(f.gateway.received.some((m) => m.type === 'presence_unwatch')).toBe(true))
    expect(f.gateway.watching).toBe(false)
  })

  it('a page that asks before the line’s session is up gets it watched once it is', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, session } = start(f)
    const release = hub.watchPresence('t1')
    await waitFor(() => expect(session()?.presence?.status).toBe('live'))
    expect(f.gateway.watching).toBe(true)
    release()
  })

  it('picks up a parked call from a line that is available, and not otherwise', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-ada')
    const { hub, session } = start(f)
    expect(hub.pickup(SLOT, '5901')).toEqual({ ok: false, why: 'not_available' })
    await waitFor(() => expect(session()?.phase).toBe('available'))
    const d = hub.pickup(SLOT, '5901')
    expect(d).toMatchObject({ ok: true, emergency: false })
    await waitFor(() => expect(f.gateway.received.find((m) => m.type === 'pickup')?.body).toMatchObject({ slot: '5901' }))
    expect(hub.pickup(SLOT, 'not-a-slot')).toEqual({ ok: false, why: 'invalid' })
  })
})
