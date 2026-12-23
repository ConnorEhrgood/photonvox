// What this phone tells vox-api about itself (contract/calling/v1 README "What a device tells vox-api about itself"): that the person confirmed the
// 911 notice, that 911 was dialed in the app, and whether the phone can ring. Events wait in PVSecureStore until vox-api has taken them, so one that
// happens offline, or with an older server that has no such route yet, is sent later. Nothing here ever holds up a call: adding an event returns at
// once. No digits, no location, no names, no token.

import { REPORT_MAX } from '@photonvox/calling'
import type { RouteReason } from '@photonvox/calling'
import type { PVSecureStore } from '../native/contract'
import { APP_KEYS } from '../pairing/pair'

export type ReportEvent =
  | { type: 'emergency_notice'; version: string }
  | {
      type: 'emergency_dial'
      number: 'emergency' | 'test_933' | 'test_number'
      route: 'handoff' | 'voip911'
      reason: RouteReason
      outcome: 'dialer_opened' | 'dialer_failed' | 'call_placed' | 'refused'
      fallback?: boolean
    }
  | { type: 'ring_check'; problems: string[] }

type Stored = ReportEvent & { id: string; at: string }

export interface ReportsDeps {
  store: Pick<PVSecureStore, 'get' | 'set' | 'remove'>
  now: () => number
  appVersion: () => string
  /** Signs and sends the report's text; the HTTP status, or undefined when there was no answer (or nothing to sign with). */
  send: (report: string) => Promise<number | undefined>
}

/** The most events in one report, and the most kept while none can be sent (the oldest that is not about 911 goes first). */
const BATCH = 20
const KEEP = 60
/** How long a report that was not taken waits before the next try, unless something new about 911 happens. */
export const REPORT_RETRY_MS = 15 * 60_000

export class Reports {
  private events: Stored[] = []
  private readonly loaded: Promise<void>
  private notBefore = 0
  private n = 0
  private sending: Promise<void> | undefined
  private saving: Promise<unknown> = Promise.resolve()

  constructor(private readonly d: ReportsDeps) {
    this.loaded = d.store.get(APP_KEYS.reports).then(
      (text) => {
        const kept: unknown = JSON.parse(text ?? '[]')
        if (Array.isArray(kept)) this.events = [...(kept as Stored[]), ...this.events]
      },
    ).catch(() => undefined) // an unreadable queue is an empty one
  }

  /** Keeps the event and sends what waits. Returns at once. */
  add(event: ReportEvent): void {
    const now = this.d.now()
    // Only the newest ring check says anything: an older one still waiting is replaced.
    if (event.type === 'ring_check') this.events = this.events.filter((e) => e.type !== 'ring_check')
    this.events.push({ id: `${now.toString(36)}-${++this.n}`, at: new Date(now).toISOString(), ...event })
    while (this.events.length > KEEP) {
      const other = this.events.findIndex((e) => e.type === 'ring_check')
      this.events.splice(other === -1 ? 0 : other, 1)
    }
    if (event.type !== 'ring_check') this.notBefore = 0
    this.save()
    void this.flush()
  }

  /** Sends what waits, oldest first; resolves when it is sent or this try is over. Never rejects. */
  flush(): Promise<void> {
    this.sending ??= this.run().catch(() => undefined).finally(() => (this.sending = undefined))
    return this.sending
  }

  /** Signing out: nothing of this pairing is kept or sent any more. Resolves when the last write to the store is over, so the wipe comes after it. */
  forget(): Promise<unknown> {
    this.events = []
    this.notBefore = 0
    this.save()
    return this.saving
  }

  private async run(): Promise<void> {
    await this.loaded
    while (this.events.length > 0 && this.d.now() >= this.notBefore) {
      let batch = this.events.slice(0, BATCH)
      let text = this.text(batch)
      while (text.length > REPORT_MAX && batch.length > 1) {
        batch = batch.slice(0, Math.ceil(batch.length / 2))
        text = this.text(batch)
      }
      const status = await this.d.send(text)
      // 400 and 413 mean these events would never be taken; anything else that is not 200 may pass (no network, an older server, a clock that is off).
      if (status !== 200 && status !== 400 && status !== 413) {
        this.notBefore = this.d.now() + REPORT_RETRY_MS
        return
      }
      const done = new Set(batch.map((e) => e.id))
      this.events = this.events.filter((e) => !done.has(e.id))
      this.save()
    }
  }

  private text(events: readonly Stored[]): string {
    return JSON.stringify({ v: 1, platform: 'android', app_version: this.d.appVersion(), events })
  }

  private save(): void {
    this.saving = this.saving
      .then(() => this.loaded)
      .then(() => (this.events.length === 0 ? this.d.store.remove(APP_KEYS.reports) : this.d.store.set(APP_KEYS.reports, JSON.stringify(this.events))))
      .catch(() => undefined)
  }
}
