// End to end against the real gateway (docs/A1-PLAN.md P7 "Done when"): the browser adapters' WebSocket and WebCrypto, the signaling
// client and the engine, talking to vox-gateway-testbed (P6: the gateway and fakefs in one process; vitest.testbed.ts starts it). The
// contract's TEST-ONLY device key, imported non-extractable, signs the connect, which the gateway's own devauth verifies. Media is the
// FakeMedia (Node has no WebRTC); fakefs answers with canned SDP. Skipped, with the reason, while the testbed is not built.
//
// It lives in test/web/ rather than test/ (as §11.1 drew it) because it uses the browser's WebSocket, a DOM type.
import { describe, expect, inject, it } from 'vitest'
import { CallingEngine } from '../../src/core/call/engine'
import { PresenceWatcher } from '../../src/core/presence/watch'
import type { Notice } from '../../src/core/call/machine'
import { COMMON_EMERGENCY } from '../../src/core/emergency/numbers'
import { BROWSER_DEVICE } from '../../src/core/emergency/route'
import { SignalingClient } from '../../src/core/signaling/client'
import { VERSION, randomUuid, systemClock } from '../../src/web/index'
import { webSigner } from '../../src/web/webcrypto'
import { wsTransport } from '../../src/web/wsTransport'
import { FakeMedia } from '../fakePeer'
import { bytes, vectors } from '../vectors'

/** An SDP of the form a browser makes: the gateway checks it and hands FreeSWITCH its own copy (contract §5 `sdp`; VOX-B-7). */
const browserSdp = (): string =>
  ['v=0', 'o=- 4611731400430051336 2 IN IP4 127.0.0.1', 's=-', 't=0 0', 'm=audio 9 UDP/TLS/RTP/SAVPF 111', 'c=IN IP4 0.0.0.0', 'a=ice-ufrag:abcd',
    'a=ice-pwd:0123456789abcdefghijkl', `a=fingerprint:sha-256 ${Array(32).fill('AB').join(':')}`, 'a=setup:actpass', 'a=sendrecv',
    'a=rtpmap:111 opus/48000/2', ''].join('\r\n')

async function until(what: string, ok: () => boolean, ms = 10_000): Promise<void> {
  const end = Date.now() + ms
  while (!ok()) {
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`)
    await new Promise((r) => setTimeout(r, 20))
  }
}

describe('against vox-gateway-testbed', () => {
  const tb = inject('testbed')

  /** The contract's TEST-ONLY device, with the browser's adapters, against the testbed. */
  async function device(url: string, deviceId: string): Promise<{ client: SignalingClient; engine: CallingEngine }> {
    const KEY = { name: 'ECDSA', namedCurve: 'P-256' } as const
    const k = vectors().keys['device'] as { pkcs8: string; spki: string }
    const signer = await webSigner({
      privateKey: await crypto.subtle.importKey('pkcs8', Uint8Array.from(bytes(k.pkcs8)), KEY, false, ['sign']),
      publicKey: await crypto.subtle.importKey('spki', Uint8Array.from(bytes(k.spki)), KEY, true, ['verify']),
    })
    const client = new SignalingClient({ transport: wsTransport(), url, deviceId, signer, platform: 'browser', appVersion: VERSION, clock: systemClock })
    const media = new FakeMedia()
    media.prepare = (p) => { p.sdp = browserSdp }
    const engine = new CallingEngine({ client, media, clock: systemClock, uuid: randomUuid, device: BROWSER_DEVICE, route: { emergency: COMMON_EMERGENCY, outsidePrefixes: [] } })
    return { client, engine }
  }

  it('connects with the device key, calls, is answered, and hangs up', async (ctx) => {
    if ('skip' in tb) return ctx.skip(tb.skip)
    const { client, engine } = await device(tb.url, tb.deviceId)
    try {
      client.start()
      await until('ready', () => client.state === 'ready')
      expect(client.current?.line.state).toBe('ready')
      const r = engine.dial(tb.answer)
      expect(r.ok && 'call' in r).toBe(true)
      const id = (r as { call: string }).call
      await until('answered', () => engine.list().some((c) => c.id === id && c.state === 'active'))
      expect(engine.hangup(id)).toEqual({ ok: true })
      await until('ended', () => engine.history().some((c) => c.id === id))
      expect(engine.history()[0]).toMatchObject({ id, reason: 'hung_up' })
    } finally {
      engine.dispose()
      client.stop()
    }
  }, 30_000)

  // P6b (2026-12-12): the gateway acks a transfer with its result, so one the engine refuses keeps the call and says why (L2 on CT 610 found
  // the device told ok on the REFER's 202). The testbed's fakefs reports 403 for a transfer to its refuse number, and 200 for any other, as
  // FreeSWITCH does only with confirm-blind-transfer (§12.8 item 19); with its default, the refused number would read as transferred.
  it('transfers a call; a transfer the engine refuses keeps the call and says so', async (ctx) => {
    if ('skip' in tb) return ctx.skip(tb.skip)
    if (tb.refuse === undefined) return ctx.skip('this testbed names no number it refuses a transfer to')
    const { client, engine } = await device(tb.url, tb.deviceId)
    const notices: [string, Notice][] = []
    engine.on({ notice: (c, n) => notices.push([c, n]) })
    try {
      client.start()
      await until('ready', () => client.state === 'ready')
      const r = engine.dial(tb.answer)
      const id = (r as { call: string }).call
      await until('answered', () => engine.list().some((c) => c.id === id && c.state === 'active'))
      expect(engine.transfer(id, tb.refuse)).toEqual({ ok: true })
      await until('refused', () => notices.some(([c, n]) => c === id && n.code === 'transfer_failed'))
      expect(notices).toContainEqual([id, { code: 'transfer_failed', error: 'not_allowed', sip_status: 403 }])
      expect(engine.list().find((c) => c.id === id)?.state).toBe('active')
      expect(engine.transfer(id, '202')).toEqual({ ok: true })
      await until('transferred', () => engine.history().some((c) => c.id === id))
      expect(engine.history()[0]).toMatchObject({ id, reason: 'transferred' })
    } finally {
      engine.dispose()
      client.stop()
    }
  }, 30_000)

  // The A1 harness's finding (2026-12-12): FreeSWITCH (fakefs too) hangs up the parked leg before the gateway has found the slot. The gateway
  // tells the device that bye at once and the slot in the park's ack after it; the call waits for the ack in `ending` (§11.6).
  it('parks a call: the slot reaches the device, and a pickup takes the call back', async (ctx) => {
    if ('skip' in tb) return ctx.skip(tb.skip)
    const { client, engine } = await device(tb.url, tb.deviceId)
    const notices: [string, Notice][] = []
    const states = new Map<string, string[]>()
    engine.on({
      notice: (c, n) => notices.push([c, n]),
      calls: (cs) => { for (const c of cs) states.set(c.id, [...(states.get(c.id) ?? []), c.state]) },
    })
    try {
      client.start()
      await until('ready', () => client.state === 'ready')
      const r = engine.dial(tb.answer)
      const id = (r as { call: string }).call
      await until('answered', () => engine.list().some((c) => c.id === id && c.state === 'active'))
      expect(engine.park(id)).toEqual({ ok: true })
      await until('parked', () => engine.history().some((c) => c.id === id))
      const parked = engine.history().find((c) => c.id === id)
      expect(parked).toMatchObject({ reason: 'parked' })
      const slot = parked?.parkedSlot as string
      expect(slot).toMatch(/^59[0-9]{2}$/u)
      expect(notices).toContainEqual([id, { code: 'parked', slot }])
      expect(notices.filter(([c, n]) => c === id && n.code === 'parked')).toHaveLength(1)
      expect(states.get(id)).toContain('parking')
      const p = engine.pickup(slot)
      const pid = (p as { call: string }).call
      await until('picked up', () => engine.list().some((c) => c.id === pid && c.state === 'active'))
      expect(engine.hangup(pid)).toEqual({ ok: true })
      await until('ended', () => engine.history().some((c) => c.id === pid))
      expect(engine.history()[0]).toMatchObject({ id: pid, reason: 'hung_up' })
    } finally {
      engine.dispose()
      client.stop()
    }
  }, 30_000)

  // P11: presence through the gateway's internal/presence and the testbed's vox-agent. The device's own extension (its registration, then
  // its call, as FreeSWITCH would list them) and a colleague's desk phone; parking a call puts it in the parked list for the pickup picker.
  it('watches presence: colleagues, its own line on a call, and a parked call', async (ctx) => {
    if ('skip' in tb) return ctx.skip(tb.skip)
    if (tb.extension === undefined || tb.colleagues === undefined) return ctx.skip('this testbed was built before presence (P11)')
    const own = tb.extension
    const { client, engine } = await device(tb.url, tb.deviceId)
    const presence = new PresenceWatcher({ client, clock: systemClock })
    const state = (ext: string): string | undefined => presence.view().states[ext]?.state
    try {
      presence.watch()
      client.start()
      await until('live with the line registered', () => presence.view().status === 'live' && state(own) === 'available')
      for (const ext of tb.colleagues) expect(state(ext)).toBe('available')
      const r = engine.dial(tb.answer)
      const id = (r as { call: string }).call
      await until('own line on a call', () => state(own) === 'on_call')
      expect(engine.park(id)).toEqual({ ok: true })
      await until('the parked call listed', () => presence.view().parked.length === 1)
      const slot = presence.view().parked[0]?.slot as string
      await until('own line free again', () => state(own) === 'available')
      const p = engine.pickup(slot)
      const pid = (p as { call: string }).call
      await until('the lot empty after the pickup', () => presence.view().parked.length === 0 && state(own) === 'on_call')
      engine.hangup(pid)
      presence.unwatch()
      expect(presence.view().status).toBe('off')
    } finally {
      presence.dispose()
      engine.dispose()
      client.stop()
    }
  }, 30_000)
})
