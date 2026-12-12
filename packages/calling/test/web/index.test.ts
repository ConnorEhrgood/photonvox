import { describe, expect, it } from 'vitest'
import * as core from '../../src/core/index'
import * as web from '../../src/web/index'

describe('@photonvox/calling/web', () => {
  it('re-exports the core version and the browser adapters', () => {
    expect(web.VERSION).toBe(core.VERSION)
    for (const name of ['webCryptoKeys', 'webSigner', 'IdbKeyStore', 'wsTransport', 'browserMedia', 'systemClock', 'randomUuid']) expect(web).toHaveProperty(name)
  })

  it('the clock runs real timers and can cancel them', async () => {
    const fired: string[] = []
    web.systemClock.setTimeout(() => fired.push('a'), 1)
    const h = web.systemClock.setTimeout(() => fired.push('b'), 1)
    web.systemClock.clearTimeout(h)
    await new Promise((r) => setTimeout(r, 20))
    expect(fired).toEqual(['a'])
    expect(Math.abs(web.systemClock.now() - Date.now())).toBeLessThan(1000)
    const r = web.systemClock.random()
    expect(r >= 0 && r < 1).toBe(true)
  })

  it('call ids are lower-case UUIDs, as the contract wants', () => {
    expect(core.FORMS.uuid.re.test(web.randomUuid())).toBe(true)
  })
})

describe('@photonvox/calling', () => {
  it('exports the engine, the client, route() and the machine', () => {
    for (const name of ['CallingEngine', 'SignalingClient', 'route', 'step', 'TRANSITIONS', 'signConnect', 'decodeFrame', 'BROWSER_DEVICE', 'COMMON_EMERGENCY', 'GSM_EMERGENCY_112', 'EMERGENCY_WAIT_MS']) {
      expect(core).toHaveProperty(name)
    }
  })
})
