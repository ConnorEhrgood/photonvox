// The small parts: ids, the clock, the network monitor, the words the screens use, the notices in plain sentences.

import type { Notice } from '@photonvox/calling'
import { netInfoMonitor } from '../src/calling/network'
import { noticeLine } from '../src/calling/noticeText'
import { randomUuid, systemClock } from '../src/calling/platform'
import { REFUSAL_TEXT, STATE_TEXT, clock, outcomeText } from '../src/ui/text'
import { STATES } from '@photonvox/calling'

describe('randomUuid', () => {
  test('is a lower-case version 4 UUID, and different each time', () => {
    const ids = new Set(Array.from({ length: 200 }, randomUuid))
    expect(ids.size).toBe(200)
    for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/u)
  })

  test('works where there is no crypto (Hermes may not have it)', () => {
    const g = globalThis as { crypto?: unknown }
    const saved = g.crypto
    Object.defineProperty(globalThis, 'crypto', { value: undefined, configurable: true })
    try {
      expect(randomUuid()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4/u)
    } finally {
      Object.defineProperty(globalThis, 'crypto', { value: saved, configurable: true })
    }
  })
})

test('systemClock is the real time, with timers that can be cancelled', () => {
  jest.useFakeTimers()
  try {
    let fired = 0
    const t = systemClock.setTimeout(() => fired++, 100)
    systemClock.clearTimeout(systemClock.setTimeout(() => fired++, 50))
    jest.advanceTimersByTime(200)
    expect(fired).toBe(1)
    systemClock.clearTimeout(t)
    expect(systemClock.random()).toBeGreaterThanOrEqual(0)
    expect(systemClock.random()).toBeLessThan(1)
    expect(systemClock.now()).toBeGreaterThan(0)
  } finally {
    jest.useRealTimers()
  }
})

describe('netInfoMonitor', () => {
  test('reports NetInfo\'s changes and unsubscribes', () => {
    jest.resetModules()
    const remove = jest.fn()
    let listener: ((s: { isConnected: boolean | null; type: string }) => void) | undefined
    jest.doMock('@react-native-community/netinfo', () => ({
      default: { addEventListener: (l: typeof listener) => ((listener = l), remove) },
    }))
    const seen: Array<{ connected: boolean; type: string }> = []
    const off = netInfoMonitor().subscribe((s) => seen.push(s))
    listener?.({ isConnected: true, type: 'wifi' })
    listener?.({ isConnected: null, type: 'unknown' })
    expect(seen).toEqual([{ connected: true, type: 'wifi' }, { connected: false, type: 'unknown' }])
    off()
    expect(remove).toHaveBeenCalled()
    jest.dontMock('@react-native-community/netinfo')
  })

  test('without the native module the monitor is quiet instead of failing', () => {
    jest.resetModules()
    jest.doMock('@react-native-community/netinfo', () => {
      throw new Error('not linked')
    })
    const off = netInfoMonitor().subscribe(() => undefined)
    expect(() => off()).not.toThrow()
    jest.dontMock('@react-native-community/netinfo')
  })
})

describe('the words', () => {
  test('every engine state has a sentence, and every refusal has one', () => {
    for (const s of STATES) expect(STATE_TEXT[s]).not.toBe('')
    for (const r of Object.values(REFUSAL_TEXT)) expect(r).toMatch(/\.$/u)
  })

  test('outcomeText', () => {
    expect(outcomeText({ kind: 'call', id: 'x' })).toBe('')
    expect(outcomeText({ kind: 'phone', number: '911' })).toContain('911')
    expect(outcomeText({ kind: 'refused', reason: 'offline' })).toContain('not connected')
    expect(REFUSAL_TEXT.not_paired).toContain('911 from another phone')
    expect(REFUSAL_TEXT.dialer_failed).toContain('911')
  })

  test('clock formats m:ss and h:mm:ss', () => {
    expect([0, 999, 1000, 65_000, 3_600_000, 3_725_000, -5].map(clock)).toEqual(['0:00', '0:00', '0:01', '1:05', '1:00:00', '1:02:05', '0:00'])
  })
})

describe('noticeLine', () => {
  const cases: Array<[Notice, RegExp, boolean]> = [
    [{ code: 'call_failed', error: 'offline' }, /not connected/, false],
    [{ code: 'call_failed' }, /couldn't be placed/, false],
    [{ code: 'media_failed', what: 'microphone' }, /microphone/, false],
    [{ code: 'media_failed', what: 'ice' }, /lost its audio/, false],
    [{ code: 'reconnecting_media' }, /Reconnecting/, false],
    [{ code: 'hold_failed' }, /hold/, false],
    [{ code: 'resume_failed' }, /resumed/, false],
    [{ code: 'transfer_failed', error: 'call_gone' }, /call has ended/, false],
    [{ code: 'transfer_failed', error: 'not_allowed', sip_status: 403 }, /didn't go through/, false],
    [{ code: 'park_failed' }, /parked/, false],
    [{ code: 'parked', slot: '5901' }, /slot 5901/, false],
    [{ code: 'parked', slot: null }, /is parked\./, false],
    [{ code: 'parked' }, /is parked\./, false],
    [{ code: 'no_microphone' }, /Stay on the line/, true],
    [{ code: 'emergency_waiting' }, /Connecting your emergency call/, true],
    [{ code: 'emergency_no_line' }, /Call 911 from another phone/, true],
    [{ code: 'control_lost' }, /Hang up to end it/, true],
  ]
  test.each(cases)('%j', (notice, text, urgent) => {
    const l = noticeLine(notice)
    expect(l.text).toMatch(text)
    expect(l.urgent).toBe(urgent)
    expect(l.text).not.toMatch(/\b[a-z]+_[a-z_]+\b/u) // never a code name
  })
})

describe('the theme is dark only', () => {
  test('dark whatever the system says, with the light values kept behind the one switch', () => {
    const rn = jest.requireActual('react-native') as { useColorScheme: () => string }
    const spy = jest.spyOn(rn, 'useColorScheme')
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { useTheme, themeFor, SCHEME } = require('../src/ui/theme') as typeof import('../src/ui/theme')
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const tokens = require('../src/ui/tokens') as typeof import('../src/ui/tokens')
    const probe = (scheme: string | null): { dark: boolean; bg: string } => {
      spy.mockReturnValue(scheme as never)
      let seen = { dark: false, bg: '' }
      const React = require('react') as typeof import('react')
      const { create, act } = require('react-test-renderer') as typeof import('react-test-renderer')
      function P(): null {
        const t = useTheme()
        seen = { dark: t.dark, bg: t.bg }
        return null
      }
      act(() => void create(React.createElement(P)))
      return seen
    }
    const dark = { dark: true, bg: tokens.dark.bg }
    expect([probe('dark'), probe('light'), probe(null)]).toEqual([dark, dark, dark])
    expect(SCHEME).toBe('dark')
    // The light theme is ready for the day a product turns it on (theme.ts, SCHEME).
    expect(themeFor('light')).toMatchObject({ dark: false, bg: tokens.light.bg, text: tokens.light.text })
    expect(tokens.light.bg).not.toBe(tokens.dark.bg)
    spy.mockRestore()
  })
})
