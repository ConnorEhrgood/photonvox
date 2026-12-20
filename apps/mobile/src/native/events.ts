// Typed events from the Kotlin modules. Kotlin emits "<Module>.<event>" through RCTDeviceEventEmitter (PVEvents.kt); a TypedEvents wraps a
// NativeEventEmitter for one module and gives `on(name, cb)` with the payload typed from contract.ts. Tests use the in-memory emitter.

export interface Subscription {
  remove(): void
}

/** What NativeEventEmitter offers, and the fake emitter too. */
export interface EventEmitterLike {
  // `any`: NativeEventEmitter's listener takes (...args: Object[]); the payload's type comes back through TypedEvents.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  addListener(eventType: string, listener: (...args: any[]) => unknown): Subscription
}

export type Unsubscribe = () => void

export interface TypedEvents<E> {
  on<K extends keyof E & string>(event: K, cb: (payload: E[K]) => void): Unsubscribe
}

/** `module`'s events over `emitter` (a NativeEventEmitter for the real module). */
export function typedEvents<E>(module: string, emitter: EventEmitterLike): TypedEvents<E> {
  return {
    on: (event, cb) => {
      const sub = emitter.addListener(`${module}.${event}`, cb)
      return () => sub.remove()
    },
  }
}

/** A small in-memory emitter: fakes.ts' stand-in for the native side, and the test double of NativeEventEmitter. */
export class MemoryEmitter implements EventEmitterLike {
  private readonly listeners = new Map<string, Set<(payload: unknown) => unknown>>()

  addListener(eventType: string, listener: (payload: unknown) => unknown): Subscription {
    let set = this.listeners.get(eventType)
    if (set === undefined) this.listeners.set(eventType, (set = new Set()))
    set.add(listener)
    return { remove: () => void set.delete(listener) }
  }

  emit(eventType: string, payload: unknown): void {
    for (const l of [...(this.listeners.get(eventType) ?? [])]) l(payload)
  }

  count(eventType: string): number {
    return this.listeners.get(eventType)?.size ?? 0
  }
}
