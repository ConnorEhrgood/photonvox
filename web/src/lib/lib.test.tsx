import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ago, length, phone, plural, timeIn, whenIn } from './format'
import { useLoad } from './useLoad'
import { GIVE_UP_MS, usePolling } from './usePolling'

describe('ago', () => {
  const now = Date.parse('2026-11-13T12:00:00Z')
  const at = (s: number) => new Date(now - s * 1000).toISOString()
  it('says how long ago in words', () => {
    expect(ago(at(30), now)).toBe('just now')
    expect(ago(at(-30), now)).toBe('just now')                 // a clock slightly ahead is not "in the future"
    expect(ago(at(600), now)).toBe('10 minutes ago')
    expect(ago(at(3 * 3600), now)).toBe('3 hours ago')
    expect(ago(at(5 * 86400), now)).toBe('5 days ago')
  })
  it('uses the real clock by default', () => {
    expect(ago(new Date().toISOString())).toBe('just now')
  })
})

describe('useLoad', () => {
  it('loads, and keeps the newest answer when an older one arrives late', async () => {
    let release: (v: string) => void = () => {}
    const slow = new Promise<string>((r) => { release = r })
    const { result, rerender } = renderHook(({ fn }) => useLoad(fn, [fn]), { initialProps: { fn: () => slow } })
    expect(result.current.loading).toBe(true)
    rerender({ fn: () => Promise.resolve('new') })
    await waitFor(() => expect(result.current.data).toBe('new'))
    await act(async () => { release('old') })
    expect(result.current.data).toBe('new') && expect(result.current.loading).toBe(false)
  })
  it('says what went wrong, Error or not, and an older failure arriving late is ignored', async () => {
    const { result, rerender } = renderHook(({ fn }) => useLoad(fn, [fn]), { initialProps: { fn: (): Promise<string> => Promise.reject(new Error('nope')) } })
    await waitFor(() => expect(result.current.error).toBe('nope'))
    let fail: (e: unknown) => void = () => {}
    rerender({ fn: () => new Promise<string>((_, rej) => { fail = rej }) })
    rerender({ fn: () => Promise.reject('plain') })
    await waitFor(() => expect(result.current.error).toBe('plain'))
    await act(async () => { fail(new Error('late')) })
    expect(result.current.error).toBe('plain')
  })
})

describe('the dashboard’s words for numbers and times', () => {
  it('plural, a call’s length, a time of day, a phone number', () => {
    expect([plural(1, 'call'), plural(1200, 'call'), plural(2, 'new', 'new')]).toEqual(['1 call', '1,200 calls', '2 new'])
    expect([length(45), length(185), length(4320)]).toEqual(['45s', '3:05', '1h 12m'])
    expect([timeIn('2026-11-12T20:10:00Z', 'America/New_York'), timeIn(null), timeIn(undefined)]).toEqual(['3:10 PM', null, null])
    expect([phone('+14125550100'), phone('4125550100'), phone('911')]).toEqual(['(412) 555-0100', '(412) 555-0100', '911'])
    expect(whenIn('2026-11-14T15:10:00Z', 'America/New_York', new Date('2026-11-14T16:00:00Z'))).toBe('10:10 AM')
  })
})

describe('usePolling', () => {
  const visibility = (v: 'visible' | 'hidden') => Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => v })
  beforeEach(() => { vi.useFakeTimers(); visibility('visible') })
  afterEach(() => { vi.useRealTimers(); visibility('visible') })

  it('asks every interval while the page is visible, not while it is hidden, and at once when it comes back', () => {
    const fn = vi.fn()
    const { unmount } = renderHook(() => usePolling(fn, 1000))
    expect(fn).not.toHaveBeenCalled()                   // the first load is the caller's
    vi.advanceTimersByTime(1000)
    expect(fn).toHaveBeenCalledTimes(1)
    visibility('hidden')
    vi.advanceTimersByTime(5000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(1)
    visibility('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(2)
    unmount()
    vi.advanceTimersByTime(5000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('skips its turns while the last answer is outstanding, failed or not, and asks again after a minute without one', async () => {
    const waiting: { yes: () => void; no: () => void }[] = []
    const fn = vi.fn(() => new Promise<void>((yes, no) => { waiting.push({ yes, no }) }))
    renderHook(() => usePolling(fn, 1000))
    vi.advanceTimersByTime(5000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(1)                 // five turns and a wake-up, one request
    waiting[0].yes()
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(2)
    waiting[1].no()                                     // it failed: the next turn asks again
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(GIVE_UP_MS - 1000)
    expect(fn).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(4)                 // never answered: given up on
    waiting[2].yes()                                    // and its late answer says nothing about the one now outstanding
    await vi.advanceTimersByTimeAsync(2000)
    expect(fn).toHaveBeenCalledTimes(4)
  })

  it('always calls the newest function, and nothing while it is off', () => {
    const first = vi.fn(), second = vi.fn()
    const { rerender } = renderHook(({ fn, on }) => usePolling(fn, 1000, on), { initialProps: { fn: first, on: true } })
    rerender({ fn: second, on: true })
    vi.advanceTimersByTime(1000)
    expect([first.mock.calls.length, second.mock.calls.length]).toEqual([0, 1])
    rerender({ fn: second, on: false })
    vi.advanceTimersByTime(3000)
    expect(second).toHaveBeenCalledTimes(1)
  })
})
