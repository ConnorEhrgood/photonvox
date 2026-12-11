// A clock the test moves by hand (docs/A1-PLAN.md §11.1 test fakes). Timers run in due order as time advances, and microtasks settle
// between them, so promise chains started by one timer finish before the next fires.
import type { Clock } from '../src/core/media/adapter'

/** Lets every pending promise chain run (the core tests have no setTimeout to wait on). */
export async function settle(turns = 50): Promise<void> {
  for (let i = 0; i < turns; i++) await Promise.resolve()
}

export class FakeClock implements Clock {
  t = Date.UTC(2026, 11, 15, 14, 3, 11, 402)
  rnd = 0.5
  private timers = new Map<number, { at: number; f: () => void }>()
  private next = 1

  now(): number {
    return this.t
  }

  setTimeout(f: () => void, ms: number): unknown {
    const h = this.next++
    this.timers.set(h, { at: this.t + ms, f })
    return h
  }

  clearTimeout(h: unknown): void {
    this.timers.delete(h as number)
  }

  random(): number {
    return this.rnd
  }

  /** Timers still set. */
  get pending(): number {
    return this.timers.size
  }

  /** When the next timer is due, ms from now (undefined: none). */
  get nextIn(): number | undefined {
    const at = Math.min(...[...this.timers.values()].map((x) => x.at))
    return Number.isFinite(at) ? at - this.t : undefined
  }

  /** Moves time on by `ms`, running every timer that falls due, in order, settling promises after each. */
  async advance(ms: number): Promise<void> {
    const end = this.t + ms
    for (;;) {
      await settle()
      let due: [number, { at: number; f: () => void }] | undefined
      for (const e of this.timers) if (e[1].at <= end && (due === undefined || e[1].at < due[1].at)) due = e
      if (due === undefined) break
      this.timers.delete(due[0])
      this.t = due[1].at
      due[1].f()
    }
    this.t = end
    await settle()
  }
}
