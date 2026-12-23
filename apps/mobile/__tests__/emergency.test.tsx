// The December audit's 911 findings on the phone (APP-2, and the reports of APP-7): the notice before first use, texts that follow route(), and what the
// phone tells vox-api. No number is dialed anywhere: the dialer, Telecom, the gateway and vox-api are in-process fakes.

import React from 'react'
import { Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { SIGN_OUT_LABEL } from '@photonvox/calling'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { REPORT_RETRY_MS, Reports } from '../src/calling/reports'
import { EMERGENCY_NOTICE_TITLE, EMERGENCY_NOTICE_VERSION, EMERGENCY_NOW, EMERGENCY_TRY_DIALER, emergencyBanner, emergencyCallText, emergencyFailedText, emergencyNotice, emergencyNow, isDraftNotice } from '../src/emergency/notice'
import { APP_KEYS } from '../src/pairing/pair'
import { REFUSAL_TEXT } from '../src/ui/text'
import { API, DEVICE, harness, uuidN } from './helpers/harness'
import type { Harness, Options } from './helpers/harness'

const NO_SERVICE = { serviceState: 'out_of_service' as const }
const silent = { onConnect: () => 'silent' as const }

async function mounted(options: Options = {}): Promise<Harness> {
  const h = await harness(options)
  render(<HubProvider hub={h.hub}><AppShell bundle={h.b} /></HubProvider>)
  await act(async () => h.settle())
  return h
}
const press = async (h: Harness, name: string | RegExp): Promise<void> => {
  fireEvent.press(screen.getByRole('button', { name }))
  await act(async () => h.settle())
}
const has = (name: string | RegExp): boolean => screen.queryByRole('button', { name }) !== null
const text = (t: string | RegExp): boolean => screen.queryByText(t) !== null
const events = (h: Harness, type?: string) => h.reports.flatMap((r) => r.events).filter((e) => type === undefined || e.type === type)

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

describe('the 911 notice before first use', () => {
  test('it stands before the tabs, says what 911 does here, and goes once it is confirmed; the confirmation is kept and reported', async () => {
    const h = await mounted({ confirmed: false })
    expect(screen.getByTestId('emergency-notice')).toBeTruthy()
    expect(text(EMERGENCY_NOTICE_TITLE)).toBe(true)
    for (const p of emergencyNotice(undefined)) expect(text(p)).toBe(true)
    expect(text(EMERGENCY_NOW.dialer)).toBe(true)
    expect(screen.queryByLabelText('Number to call')).toBeNull()
    expect(has('Settings')).toBe(false)
    await press(h, 'I have read this')
    expect(screen.queryByTestId('emergency-notice')).toBeNull()
    expect(screen.getByLabelText('Number to call')).toBeTruthy()
    expect(JSON.parse(h.b.fake.store.get(APP_KEYS.emergencyNotice) as string)).toEqual({ version: EMERGENCY_NOTICE_VERSION, at: new Date(h.clock.now()).toISOString() })
    expect(events(h, 'emergency_notice')).toEqual([expect.objectContaining({ version: EMERGENCY_NOTICE_VERSION, at: new Date(h.clock.now()).toISOString() })])
  })

  test('911 works from it before anything is confirmed', async () => {
    const h = await mounted({ confirmed: false })
    await press(h, 'Call 911 now')
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
    expect(text(/Opened the phone's dialer with 911/)).toBe(true)
    expect(h.hub.snapshot().emergencyConfirmed).toBe(false)
  })

  test('without cellular service 911 from it goes over PhotonVox and the call screen takes over', async () => {
    const h = await mounted({ confirmed: false, native: { cellular: NO_SERVICE } })
    expect(text(EMERGENCY_NOW.photonvox)).toBe(true)
    await press(h, 'Call 911 now')
    expect(h.gw.last('call')).toMatchObject({ to: '911' })
    expect(has('Hang up')).toBe(true)
  })

  test('a call that rings is never behind it', async () => {
    const h = await mounted({ confirmed: false })
    await act(async () => h.ring(uuidN(900)))
    expect(screen.queryByTestId('emergency-notice')).toBeNull()
    expect(has('Answer')).toBe(true)
    await press(h, 'Answer')
    await press(h, 'Add call')
    expect(screen.getByTestId('emergency-notice')).toBeTruthy()
    await press(h, 'Back to the call')
    expect(has('Hang up')).toBe(true)
  })

  test('it is asked once per version and per pairing: kept over a restart, asked again when the text changes and after signing out', async () => {
    const h = await harness()
    const stored = h.b.fake.store.get(APP_KEYS.emergencyNotice) as string
    const again = async (value: string | null): Promise<boolean> => {
      if (value === null) await h.b.native.secureStore.remove(APP_KEYS.emergencyNotice)
      else await h.b.native.secureStore.set(APP_KEYS.emergencyNotice, value)
      return (await h.hub['readEmergency']()).emergencyConfirmed
    }
    expect(await again(stored)).toBe(true)
    expect(await again(JSON.stringify({ version: 'an-older-text' }))).toBe(false)
    expect(await again('not json')).toBe(false)
    expect(await again(null)).toBe(false)
    await again(stored)
    await h.hub.signOut()
    expect(h.hub.snapshot().emergencyConfirmed).toBe(false)
    expect(h.b.fake.store.size).toBe(0)
  })

  test('it can be read again in Settings, and says it is a draft while it is one', async () => {
    const h = await mounted()
    await press(h, 'Settings')
    expect(text('911 on this phone')).toBe(true)
    for (const p of emergencyNotice(undefined)) expect(text(p)).toBe(true)
    expect(isDraftNotice()).toBe(EMERGENCY_NOTICE_VERSION.startsWith('draft'))
    expect(screen.queryByTestId('emergency-draft') !== null).toBe(isDraftNotice())
    expect(isDraftNotice('2027-01-15')).toBe(false)
  })
})

describe('the texts follow what route() does', () => {
  const dialerLine = /opens this phone's own dialer\.$/
  test('the line above the keypad: nothing when all is well, and never a promise the phone cannot keep', async () => {
    await mounted()
    expect(text(dialerLine)).toBe(false)
    expect(text(/Not connected to the phone system/)).toBe(false)
    screen.unmount()
    await mounted({ script: silent })
    expect(text(/Ada Park: Not connected to the phone system\. 911 still opens this phone's own dialer\./)).toBe(true)
    screen.unmount()
    await mounted({ script: silent, native: { cellular: { hasTelephony: false } } }) // the finding: a tablet that is not connected
    expect(text(dialerLine)).toBe(false)
    expect(text(/911 can't be called from it now\. Use another phone\./)).toBe(true)
    screen.unmount()
    await mounted({ native: { cellular: NO_SERVICE } })
    expect(text(/911 goes over PhotonVox and sends your site's address, which may not be where you are\./)).toBe(true)
  })

  test('every state has a true sentence', () => {
    expect(emergencyBanner('dialer', true)).toBeUndefined()
    expect(emergencyBanner('dialer', false)).toMatch(dialerLine)
    for (const connected of [true, false]) {
      expect(emergencyBanner('photonvox', connected)).not.toMatch(/dialer/)
      if (!connected) expect(emergencyBanner('none', connected)).not.toMatch(/use its own dialer|opens this phone's/)
    }
    // the phone's dialer may also be what failed, so no sentence for `photonvox` blames the cellular service alone
    expect(emergencyBanner('photonvox', true)).not.toMatch(/no cellular service/)
    // a phone without a SIM card shows no service, and its own dialer can still call 911: nobody is told that it can't
    expect(emergencyBanner('none', false, true)).toMatch(/Try this phone's own dialer/)
    expect(emergencyNow('none', true)).toMatch(/Try this phone's own dialer/)
    expect(emergencyNow('none', false)).toBe(EMERGENCY_NOW.none)
  })

  test("while 911 over PhotonVox is not answered, a phone's own dialer is one tap away; not once it is answered, and never on a tablet", async () => {
    const h = await mounted({ native: { cellular: NO_SERVICE }, script: silent })
    await act(async () => { await h.hub.dial('911'); await h.settle() })
    expect(text(EMERGENCY_TRY_DIALER)).toBe(true)
    await press(h, "Open this phone's dialer")
    expect(h.b.fake.calls).toContainEqual(['PVDevice.openDialer', '911'])
    expect(has('Hang up')).toBe(true)
    screen.unmount()
    const up = await mounted({ native: { cellular: NO_SERVICE } })
    await act(async () => {
      const o = (await up.hub.dial('911')) as { id: string }
      await up.settle()
      up.gw.send('answered', { call_id: o.id, sdp: 'v=0 far end' })
      await up.settle()
    })
    expect(text(EMERGENCY_TRY_DIALER)).toBe(false)
    screen.unmount()
    const t = await mounted({ native: { cellular: { hasTelephony: false } }, script: silent })
    await act(async () => { await t.hub.dial('911'); await t.settle() })
    expect(has('Hang up')).toBe(true)
    expect(text(EMERGENCY_TRY_DIALER)).toBe(false)
  })

  test('a 911 call PhotonVox could not carry is said over every tab, with what is left to do', async () => {
    const h = await mounted({ native: { cellular: { hasTelephony: false } }, script: { answer: (m) => (m.type === 'call' ? { error: 'engine_unavailable' } : undefined) } })
    await act(async () => { await h.hub.dial('911'); await h.settle() })
    expect(has('Hang up')).toBe(false)
    expect(text(emergencyFailedText('911', false))).toBe(true)
    expect(has("Open this phone's dialer")).toBe(false)
    await press(h, 'Settings')
    expect(text(emergencyFailedText('911', false))).toBe(true)
    await press(h, 'Call 911 again')
    expect(h.gw.of('call')).toHaveLength(2)
    await press(h, 'Dismiss')
    expect(screen.queryByTestId('emergency-failed')).toBeNull()
  })

  test('an emergency call over PhotonVox says which address the operator is sent; after a failed dialer also why it is here', async () => {
    const h = await mounted({ native: { cellular: NO_SERVICE }, report: () => ({ status: 200, json: { emergency_address: ' 12 Main St, Anytown PA ' } }) })
    expect(h.hub.snapshot().emergencyAddress).toBe('12 Main St, Anytown PA')
    await act(async () => { await h.hub.dial('911'); await h.settle() })
    expect(text(emergencyCallText('12 Main St, Anytown PA', false))).toBe(true)
    expect(emergencyCallText('12 Main St, Anytown PA', false)).toContain('this address: 12 Main St, Anytown PA')
    screen.unmount()
    const t = await mounted()
    t.b.fake.failNextDialer()
    await act(async () => { await t.hub.dial('911'); await t.settle() })
    expect(text(/^This phone's dialer couldn't be opened, so PhotonVox is placing this call\./)).toBe(true)
  })

  test('the Pair screen warns on a device that has no phone in it, and an ordinary phone sees no warning', async () => {
    await mounted({ paired: false, native: { cellular: { hasTelephony: false } } })
    expect(text(/no phone of its own/)).toBe(true)
    screen.unmount()
    await mounted({ paired: false })
    expect(text(/no phone of its own/)).toBe(false)
  })

  test('no text says the operator knows where the person is, or that a failed dialer leaves the phone app to try', () => {
    for (const t of [...emergencyNotice(undefined), emergencyCallText(undefined, true)]) expect(t).not.toMatch(/has your address/)
    expect(REFUSAL_TEXT.dialer_failed).toContain('another phone')
  })
})

describe('what the phone tells vox-api', () => {
  test('a hand-off and a call over PhotonVox are reported: signed, with what the app did, without digits', async () => {
    const h = await harness()
    await h.hub.dial('9911')
    await h.settle()
    h.b.fake.cellular = { hasTelephony: false, serviceState: 'out_of_service', airplaneMode: false, simState: 'absent' }
    await h.hub.dial('933')
    await h.settle()
    expect(events(h, 'emergency_dial')).toEqual([
      { id: expect.any(String), at: expect.any(String), type: 'emergency_dial', number: 'emergency', route: 'handoff', reason: 'cellular', outcome: 'dialer_opened' },
      { id: expect.any(String), at: expect.any(String), type: 'emergency_dial', number: 'test_933', route: 'voip911', reason: 'no_phone_radio', outcome: 'call_placed' },
    ])
    const last = h.reports[h.reports.length - 1]
    expect(last?.url).toBe(`${API}/devices/v1/self/report`)
    expect(last?.body.device_id).toBe(DEVICE)
    expect(last?.body.proof.sig).toMatch(/^[A-Za-z0-9_-]{86}$/)
    expect(JSON.parse(last?.body.report as string)).toMatchObject({ v: 1, platform: 'android', app_version: '0.1.0' })
    expect(new Set(events(h).map((e) => e.id)).size).toBe(events(h).length)
    expect(SIGN_OUT_LABEL).not.toBe('')
    // an ordinary call is nobody's business here
    const before = events(h).length
    await h.hub.dial('202')
    await h.settle()
    expect(events(h)).toHaveLength(before)
  })

  test('the hand-off never waits for it: a server that does not answer changes nothing for the person', async () => {
    const h = await harness()
    h.hub['d'].fetch = () => new Promise(() => undefined)
    expect(await h.hub.dial('911')).toEqual({ kind: 'phone', number: '911' })
  })

  test('with no network, or an older server (404), it waits on the phone and goes out later; the same events, once', async () => {
    let answer: { status: number } | undefined
    const h = await harness({ report: () => answer, confirmed: false })
    await h.hub.dial('911')
    await h.settle()
    const waiting = JSON.parse(h.b.fake.store.get(APP_KEYS.reports) as string) as Array<{ type: string }>
    expect(waiting.map((e) => e.type).sort()).toEqual(['emergency_dial', 'ring_check'])
    const tries = h.reports.length
    answer = { status: 404 }
    h.hub.setVisible(true)
    await h.settle()
    expect(h.reports).toHaveLength(tries) // not at every turn
    await h.clock.advance(REPORT_RETRY_MS)
    h.hub.setVisible(true)
    await h.settle()
    expect(h.reports).toHaveLength(tries + 1)
    answer = { status: 200 }
    await h.clock.advance(REPORT_RETRY_MS)
    h.hub.setVisible(true)
    await h.settle()
    expect(h.b.fake.store.has(APP_KEYS.reports)).toBe(false)
    expect(new Set(events(h).map((e) => e.id)).size).toBe(2)
    h.hub.setVisible(true)
    await h.settle()
    expect(h.reports).toHaveLength(tries + 2)
  })

  test('the address it answers is kept for the next start, and goes when the server says there is none', async () => {
    let address: unknown = '12 Main St'
    const h = await harness({ report: () => ({ status: 200, json: { emergency_address: address } }) })
    expect(h.b.fake.store.get(APP_KEYS.emergencyAddress)).toBe('12 Main St')
    address = 5 // not in the contract's form: nothing changes
    await h.hub.dial('911')
    await h.settle()
    expect(h.hub.snapshot().emergencyAddress).toBe('12 Main St')
    address = null
    await h.hub.dial('911')
    await h.settle()
    expect(h.hub.snapshot().emergencyAddress).toBeUndefined()
    expect(h.b.fake.store.has(APP_KEYS.emergencyAddress)).toBe(false)
  })

  describe('the queue (src/calling/reports.ts)', () => {
    const make = (status: () => number | undefined, kept?: string) => {
      const store = new Map<string, string>(kept === undefined ? [] : [[APP_KEYS.reports, kept]])
      const sent: Array<Array<{ type: string; id: string }>> = []
      let now = 1_800_000_000_000
      const r = new Reports({
        store: { get: async (k) => store.get(k) ?? null, set: async (k, v) => void store.set(k, v), remove: async (k) => void store.delete(k) },
        now: () => now, appVersion: () => '1',
        send: async (t) => {
          sent.push((JSON.parse(t) as { events: Array<{ type: string; id: string }> }).events)
          return status()
        },
      })
      return { r, store, sent, later: (ms: number) => (now += ms) }
    }
    const dialed = { type: 'emergency_dial', number: 'emergency', route: 'handoff', reason: 'cellular', outcome: 'dialer_opened' } as const

    test('sends what a killed app left behind, oldest first and at most 20 at a time', async () => {
      const old = Array.from({ length: 25 }, (_, i) => ({ id: `old-${i}`, at: 'x', ...dialed }))
      const q = make(() => 200, JSON.stringify(old))
      await q.r.flush()
      expect(q.sent.map((s) => s.length)).toEqual([20, 5])
      expect(q.sent[0]?.[0]?.id).toBe('old-0')
      expect(q.store.size).toBe(0)
    })

    test('events the server will never take are dropped, an unreadable queue is an empty one', async () => {
      const q = make(() => 400, 'not json')
      q.r.add(dialed)
      await q.r.flush()
      expect(q.sent).toHaveLength(1)
      await q.r.flush()
      expect(q.sent).toHaveLength(1)
    })

    test('only the newest ring check waits, and a long queue gives up ring checks before anything about 911', async () => {
      const q = make(() => undefined)
      q.r.add({ type: 'ring_check', problems: ['push'] })
      q.r.add({ type: 'ring_check', problems: [] })
      for (let i = 0; i < 61; i++) q.r.add(dialed)
      await q.r.flush()
      await Promise.resolve()
      await new Promise((resolve) => setTimeout(resolve, 0))
      const kept = JSON.parse(q.store.get(APP_KEYS.reports) as string) as Array<{ type: string }>
      expect(kept).toHaveLength(60)
      expect(kept.some((e) => e.type === 'ring_check')).toBe(false)
    })

    test('forget drops everything and the store is clean when it resolves', async () => {
      const q = make(() => undefined)
      q.r.add(dialed)
      await q.r.forget()
      expect(q.store.size).toBe(0)
      q.later(REPORT_RETRY_MS)
      const n = q.sent.length
      await q.r.flush()
      expect(q.sent).toHaveLength(n)
    })
  })
})
