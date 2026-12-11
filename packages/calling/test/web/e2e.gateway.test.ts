// End to end against the real gateway (docs/A1-PLAN.md P7 "Done when"): the browser adapters' WebSocket and WebCrypto, the signaling
// client and the engine, talking to vox-gateway-testbed (P6: the gateway and fakefs in one process; vitest.testbed.ts starts it). The
// contract's TEST-ONLY device key, imported non-extractable, signs the connect, which the gateway's own devauth verifies. Media is the
// FakeMedia (Node has no WebRTC); fakefs answers with canned SDP. Skipped, with the reason, while the testbed is not built.
//
// It lives in test/web/ rather than test/ (as §11.1 drew it) because it uses the browser's WebSocket, a DOM type.
import { describe, expect, inject, it } from 'vitest'
import { CallingEngine } from '../../src/core/call/engine'
import { COMMON_EMERGENCY } from '../../src/core/emergency/numbers'
import { BROWSER_DEVICE } from '../../src/core/emergency/route'
import { SignalingClient } from '../../src/core/signaling/client'
import { VERSION, randomUuid, systemClock } from '../../src/web/index'
import { webSigner } from '../../src/web/webcrypto'
import { wsTransport } from '../../src/web/wsTransport'
import { FakeMedia } from '../fakePeer'
import { bytes, vectors } from '../vectors'

async function until(what: string, ok: () => boolean, ms = 10_000): Promise<void> {
  const end = Date.now() + ms
  while (!ok()) {
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`)
    await new Promise((r) => setTimeout(r, 20))
  }
}

describe('against vox-gateway-testbed', () => {
  const tb = inject('testbed')

  it('connects with the device key, calls, is answered, and hangs up', async (ctx) => {
    if ('skip' in tb) return ctx.skip(tb.skip)
    const KEY = { name: 'ECDSA', namedCurve: 'P-256' } as const
    const k = vectors().keys['device'] as { pkcs8: string; spki: string }
    const signer = await webSigner({
      privateKey: await crypto.subtle.importKey('pkcs8', Uint8Array.from(bytes(k.pkcs8)), KEY, false, ['sign']),
      publicKey: await crypto.subtle.importKey('spki', Uint8Array.from(bytes(k.spki)), KEY, true, ['verify']),
    })
    const client = new SignalingClient({ transport: wsTransport(), url: tb.url, deviceId: tb.deviceId, signer, platform: 'browser', appVersion: VERSION, clock: systemClock })
    const engine = new CallingEngine({ client, media: new FakeMedia(), clock: systemClock, uuid: randomUuid, device: BROWSER_DEVICE, route: { emergency: COMMON_EMERGENCY, outsidePrefixes: [] } })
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
})
