// The ring, the call-waiting beep and ringback (docs/A1-PLAN.md §13.2), made with WebAudio: no audio file ships. A browser runs an
// AudioContext only after a click on the page, so the "Turn on calls" click unlocks it; after a reload the page offers "Click to turn on
// sound for incoming calls" while the context is still suspended.

import type { Tone } from '@photonvox/calling'

export interface Ringer {
  /** What to play now: the engine's tone (ring, a call-waiting beep, ringback) or nothing. */
  play(t: Tone): void
  /** Starts the audio. Call it inside a click handler: the browser allows it only there. */
  unlock(): void
  /** Sound needs a click before a call can ring out loud (the context is suspended). */
  locked(): boolean
  /** Calls back when `locked()` may have changed. */
  onChange(cb: () => void): () => void
  close(): void
}

/** North American cadences: the ring is 440 + 480 Hz, 2 s on and 4 s off; ringback the same, quieter; call waiting a 0.3 s beep every 10 s. */
export const CADENCE: Record<Exclude<Tone, 'off'>, { freqs: number[]; on: number; period: number; gain: number }> = {
  ring: { freqs: [440, 480], on: 2, period: 6, gain: 0.15 },
  ringback: { freqs: [440, 480], on: 2, period: 6, gain: 0.05 },
  waiting: { freqs: [440], on: 0.3, period: 10, gain: 0.1 },
}

export interface Timers {
  every(f: () => void, ms: number): unknown
  cancel(h: unknown): void
}

const realTimers: Timers = {
  every: (f, ms) => globalThis.setInterval(f, ms),
  cancel: (h) => globalThis.clearInterval(h as ReturnType<typeof setInterval>),
}

/** A Ringer over WebAudio. Without an AudioContext (none in this browser) it plays nothing and is never locked. */
export function webRinger(Ctx: typeof AudioContext | undefined = globalThis.AudioContext, timers: Timers = realTimers): Ringer {
  let ctx: AudioContext | undefined
  let tone: Tone = 'off'
  let playing: (() => void) | undefined
  const listeners = new Set<() => void>()
  const context = (): AudioContext | undefined => {
    if (ctx === undefined && Ctx !== undefined) {
      ctx = new Ctx()
      ctx.onstatechange = () => { for (const l of [...listeners]) l() }
    }
    return ctx
  }
  const start = (c: AudioContext, t: Exclude<Tone, 'off'>): (() => void) => {
    const k = CADENCE[t]
    const gain = c.createGain()
    gain.gain.value = 0
    gain.connect(c.destination)
    const oscillators = k.freqs.map((f) => {
      const o = c.createOscillator()
      o.frequency.value = f
      o.connect(gain)
      o.start()
      return o
    })
    const burst = (): void => {
      gain.gain.setValueAtTime(k.gain, c.currentTime)
      gain.gain.setValueAtTime(0, c.currentTime + k.on)
    }
    burst()
    const timer = timers.every(burst, k.period * 1000)
    return () => {
      timers.cancel(timer)
      for (const o of oscillators) o.stop()
      gain.disconnect()
    }
  }
  return {
    play(t) {
      if (t === tone) return
      tone = t
      playing?.()
      playing = undefined
      const c = context()
      if (c !== undefined && t !== 'off') playing = start(c, t)
    },
    unlock() {
      void context()?.resume().catch(() => undefined)
    },
    locked: () => context()?.state === 'suspended',
    onChange(cb) {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    close() {
      this.play('off')
      void ctx?.close().catch(() => undefined)
      ctx = undefined
    },
  }
}
