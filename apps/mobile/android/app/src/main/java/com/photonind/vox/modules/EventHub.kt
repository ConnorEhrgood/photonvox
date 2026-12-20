package com.photonind.vox.modules

import com.facebook.react.bridge.ReactApplicationContext

/**
 * The one door from Kotlin to JS events (PVEvents is the bridge call underneath). Telecom and push events can happen while JS is not
 * running or has not yet subscribed (a call answered from the lock screen before the bundle has loaded); those are held and delivered
 * when JS subscribes to that event name (NativeEventEmitter calls the module's `addListener("<Module>.<event>")`). Socket events are
 * never held: they belong to one JS instance and one socket id. Held events expire (a ringing call is stale after two minutes) and the
 * queue is bounded. Thread-safe; delivery happens outside the lock.
 */
object EventHub {
  fun interface Sink {
    fun deliver(name: String, payload: Map<String, Any?>)
  }

  private class Held(val name: String, val payload: Map<String, Any?>, val at: Long)

  const val MAX_HELD = 32
  const val MAX_AGE_MS = 120_000L

  @Volatile var clock: () -> Long = System::currentTimeMillis

  private val lock = Any()
  private var owner: Any? = null
  private var sink: Sink? = null
  private val ready = HashSet<String>()
  private val held = ArrayDeque<Held>()

  /** JS is up: a module's `initialize` calls this with its React context. */
  fun attach(context: ReactApplicationContext) {
    attach(context) { name, payload ->
      val dot = name.indexOf('.')
      PVEvents.emit(context, name.substring(0, dot), name.substring(dot + 1), Payloads.fromMap(payload))
    }
  }

  fun attach(who: Any, s: Sink) {
    synchronized(lock) {
      if (owner !== who) ready.clear()
      owner = who
      sink = s
    }
  }

  /** JS went away (a module's `invalidate`). Only the owner that attached last can detach. */
  fun detach(who: Any) {
    synchronized(lock) {
      if (owner === who) {
        owner = null
        sink = null
        ready.clear()
      }
    }
  }

  /** True while a JS instance is attached: push uses it to decide between handing JS the message and booting JS itself. */
  fun hasJs(): Boolean = synchronized(lock) { sink != null }

  fun reset() {
    synchronized(lock) {
      owner = null
      sink = null
      ready.clear()
      held.clear()
    }
  }

  /** `name` is "<Module>.<event>". With `hold`, an event nobody can receive yet waits; without, it is dropped. */
  fun emit(name: String, payload: Map<String, Any?>, hold: Boolean = true) {
    val target: Sink? = synchronized(lock) {
      val s = sink
      if (s != null && (!hold || name in ready)) s
      else {
        if (hold) {
          held.addLast(Held(name, payload, clock()))
          while (held.size > MAX_HELD) held.removeFirst()
        }
        null
      }
    }
    target?.deliver(name, payload)
  }

  /** JS subscribed to `name`: mark it live and deliver what is waiting for it, oldest first. */
  fun listenerAdded(name: String) {
    val out = ArrayList<Held>()
    val target: Sink?
    synchronized(lock) {
      ready.add(name)
      target = sink
      val now = clock()
      val it = held.iterator()
      while (it.hasNext()) {
        val h = it.next()
        if (now - h.at > MAX_AGE_MS) it.remove()
        else if (h.name == name && target != null) {
          out.add(h)
          it.remove()
        }
      }
    }
    for (h in out) target?.deliver(h.name, h.payload)
  }
}
