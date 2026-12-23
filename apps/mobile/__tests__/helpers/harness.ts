// A whole app over fakes: the fake native modules (src/native/fakes.ts), packages/calling's scripted gateway and fake media on the fake
// PVSocket, a fake vox-api for the pairing, and a clock the test moves. Nothing here touches a network, a phone or a gateway.

import { FakeClock as BaseClock } from '../../../../packages/calling/test/fakeClock'
import { FakeMedia } from '../../../../packages/calling/test/fakePeer'
import { Gateway } from './gateway'
import type { GatewayScript, Shim } from './gateway'
import { CallingHub } from '../../src/calling/hub'
import type { HubDeps } from '../../src/calling/hub'
import type { NetworkMonitor, NetworkState } from '../../src/calling/network'
import type { MediaAdapter } from '@photonvox/calling'
import { createFakeNative } from '../../src/native/fakes'
import type { FakeBundle, FakeOptions } from '../../src/native/fakes'

/** The package's fake clock, whose advance() settles with settle() above. */
export class FakeClock extends BaseClock {
  override async advance(ms: number): Promise<void> {
    const end = this.t + ms
    for (;;) {
      await settle(12)
      let due: [number, { at: number; f: () => void }] | undefined
      const timers = (this as unknown as { timers: Map<number, { at: number; f: () => void }> }).timers
      for (const e of timers) if (e[1].at <= end && (due === undefined || e[1].at < due[1].at)) due = e
      if (due === undefined) break
      timers.delete(due[0])
      this.t = due[1].at
      due[1].f()
    }
    this.t = end
    await settle()
  }
}

/** Captured before any test installs fake timers. */
const realSetTimeout = setTimeout

/** Lets every promise chain finish, including the WebCrypto signing the fake Keystore does on another thread (which microtasks alone do not wait for). */
export async function settle(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await new Promise<void>((r) => realSetTimeout(r, 1))
    await microtasks(50)
  }
}
const microtasks = async (n: number): Promise<void> => {
  for (let i = 0; i < n; i++) await Promise.resolve()
}


export const TENANT = '11111111-1111-4111-8111-111111111111'
export const DEVICE = '22222222-2222-4222-8222-222222222222'
export const GATEWAY_URL = 'wss://gw.vox.example/v1/device'
export const API = 'https://api.vox.example'
export const CODE = 'ABCD-2345'

export interface Options {
  native?: FakeOptions
  script?: GatewayScript
  debug?: boolean
  testNumber?: string
  /** Start with the phone already paired (the usual) or not. */
  paired?: boolean
  /** The hub's media: the package's FakeMedia unless a test wires another (it gets the hub, for `hub.requestMicrophone`). */
  media?: (hub: () => CallingHub) => MediaAdapter
  fetchStatus?: number
  /** The person has confirmed the 911 notice (the usual) or not. */
  confirmed?: boolean
  /** What POST /devices/v1/self/report answers (default 200 with no address); undefined status: no answer. */
  report?: () => { status: number; json?: unknown } | undefined
  /** The status POST /devices/v1/self/sign-out answers (default 200); 0: no answer ever comes. */
  signOutStatus?: number
  signOutJson?: unknown
  /** The status POST /devices/v1/self/push answers (default 200). */
  pushStatus?: number
  fetchJson?: unknown
  /** Replaces the fake vox-api altogether (the sign-in tests script PhotonID and vox-api's own routes with it). */
  fetchImpl?: typeof fetch
}

export interface Harness {
  hub: CallingHub
  b: FakeBundle
  clock: FakeClock
  media: FakeMedia
  gw: Gateway
  fetched: Array<{ url: string; body: Record<string, unknown> }>
  /** The reports this phone sent (POST /devices/v1/self/report), not in `fetched`: the signed body, and the report's events. */
  reports: Array<{ url: string; body: { device_id: string; report: string; proof: { t: number; sig: string } }; events: Array<Record<string, unknown>> }>
  network: { emit(s: NetworkState): void }
  uuids: string[]
  /** Moves the fakes on until every promise chain has finished. */
  settle(): Promise<void>
  /** The device frames of one type the gateway heard. */
  sent(type: string): unknown[]
  /** The gateway rings this device. */
  ring(id: string, from?: { number: string; name?: string }): Promise<void>
  /** Pairs with the code and waits for the session. */
  pair(text?: string): Promise<{ ok: true } | { ok: false; message: string }>
}

export const uuidN = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`

export async function harness(options: Options = {}): Promise<Harness> {
  const b = createFakeNative({ ...options.native, buildConfig: { apiOrigin: API, debug: options.debug ?? true, versionName: '0.1.0', ...options.native?.buildConfig } })
  const clock = new FakeClock()
  const media = new FakeMedia()
  const fetched: Harness['fetched'] = []
  const uuids: string[] = []
  let n = 0
  const gw = new Gateway(clock, { ...(options.script ?? {}) })

  // The fake PVSocket is the gateway's link: a socket that opens gets a shim the scripted gateway attaches to.
  const shims = new Map<number, Shim>()
  b.events.PVSocket.on('open', (e) => {
    const shim: Shim = {
      deliver: (frame: unknown) => b.fake.serverSend(e.socketId, typeof frame === 'string' ? frame : JSON.stringify(frame)),
      drop: (code: number) => b.fake.serverClose(e.socketId, code),
    }
    shims.set(e.socketId, shim)
    // after the transport has seen the open event
    queueMicrotask(() => gw.attach(shim))
  })
  const send = b.native.socket.send.bind(b.native.socket)
  b.native.socket.send = async (id, text) => {
    await send(id, text)
    shims.get(id)?.onSend?.(text)
  }

  let netCb: ((s: NetworkState) => void) | undefined
  const network: NetworkMonitor & { emit(s: NetworkState): void } = {
    subscribe: (cb) => {
      netCb = cb
      return () => (netCb = undefined)
    },
    emit: (s) => netCb?.(s),
  }

  const reports: Harness['reports'] = []
  const fetchFake = (async (url: string, init: { body: string }) => {
    if (url.endsWith('/devices/v1/self/report')) {
      const body = JSON.parse(init.body) as Harness['reports'][number]['body']
      reports.push({ url, body, events: (JSON.parse(body.report) as { events: Array<Record<string, unknown>> }).events })
      const answer = options.report === undefined ? { status: 200, json: { emergency_address: null } } : options.report()
      if (answer === undefined) throw new Error('no network')
      return { status: answer.status, json: async () => answer.json ?? {} }
    }
    fetched.push({ url, body: JSON.parse(init.body) as Record<string, unknown> })
    if (url.endsWith('/devices/v1/self/sign-out')) return options.signOutStatus === 0 ? new Promise(() => undefined) : { status: options.signOutStatus ?? 200, json: async () => options.signOutJson ?? {} }
    // vox-api's POST /devices/v1/self/push answers 200 {} (options.pushStatus overrides); the pairing answers 201.
    if (url.endsWith('/devices/v1/self/push')) return { status: options.pushStatus ?? 200, json: async () => ({}) }
    return {
      status: options.fetchStatus ?? 201,
      json: async () =>
        options.fetchJson ?? { device_id: DEVICE, tenant_id: TENANT, gateway_url: GATEWAY_URL, line: { user: 'ada', extension: '201', name: 'Ada Park' } },
    }
  }) as unknown as typeof fetch

  let made: CallingHub | undefined
  const deps: HubDeps = {
    bundle: b, media: options.media === undefined ? media : options.media(() => made as CallingHub), clock, uuid: () => { const id = uuidN(++n); uuids.push(id); return id }, fetch: fetchFake, network,
    ...(options.testNumber === undefined ? {} : { testNumber: options.testNumber }),
  }
  if (options.fetchImpl !== undefined) deps.fetch = options.fetchImpl
  const hub = new CallingHub(deps)
  made = hub
  const h: Harness = {
    hub, b, clock, media, gw, fetched, reports, network, uuids,
    settle: () => settle(),
    sent: (type) => gw.frames.filter((f) => f.type === type),
    ring: async (id, from = { number: '+15551234567', name: 'Bea Ortiz' }) => {
      gw.send('ring', { call_id: id, from, sdp: 'v=0 caller', ice: { servers: [{ urls: ['stun:ring.example:3478'] }], ttl_s: 3600 } })
      await settle()
    },
    pair: async (text = CODE) => {
      const r = await hub.pair(text)
      await settle()
      return r
    },
  }
  await hub.init()
  await settle()
  if (options.paired !== false) {
    const r = await h.pair()
    if (!r.ok) throw new Error(`harness pairing failed: ${r.message}`)
    if (options.confirmed !== false) await hub.confirmEmergency()
    await clock.advance(10)
  }
  return h
}
