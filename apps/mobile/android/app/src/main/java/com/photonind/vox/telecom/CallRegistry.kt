package com.photonind.vox.telecom

/**
 * callId -> the call's Connection, for the process. A call exists first as *pending* (handed to Telecom, whose ConnectionService has
 * not yet been asked to make the Connection); operations that arrive in that gap (JS calling setActive right after startOutgoingCall)
 * wait on the pending entry and run when the Connection is created. Thread-safe.
 */
class CallRegistry<C : Any> {
  private class Pending<C>(var info: CallInfo) {
    val ops = ArrayList<(C) -> Unit>()
  }

  private val lock = Any()
  private val live = LinkedHashMap<String, C>()
  private val pending = HashMap<String, Pending<C>>()

  /** False when the id is already pending or live (the push and JS both reported the call). */
  fun markPending(info: CallInfo): Boolean = synchronized(lock) {
    if (info.callId in live || info.callId in pending) return false
    pending[info.callId] = Pending(info)
    true
  }

  fun isKnown(callId: String): Boolean = synchronized(lock) { callId in live || callId in pending }

  /** The Connection exists: it replaces the pending entry, and the operations that waited run now. */
  fun attach(callId: String, connection: C) {
    val ops = synchronized(lock) {
      live[callId] = connection
      pending.remove(callId)?.ops ?: emptyList<(C) -> Unit>()
    }
    for (op in ops) op(connection)
  }

  /** Runs `op` on the call's Connection now, or when it is created. False when the call is unknown. */
  fun withCall(callId: String, op: (C) -> Unit): Boolean {
    val c = synchronized(lock) {
      val l = live[callId]
      if (l == null) {
        val p = pending[callId] ?: return false
        p.ops.add(op)
        return true
      }
      l
    }
    op(c)
    return true
  }

  fun get(callId: String): C? = synchronized(lock) { live[callId] }

  /** The most recently created live call (the one audio routing and mute apply to). */
  fun primary(): C? = synchronized(lock) { live.values.lastOrNull() }

  /** Forgets the call. True if there was one (so callers end their per-call work exactly once). */
  fun remove(callId: String): Boolean = synchronized(lock) {
    val a = live.remove(callId) != null
    val b = pending.remove(callId) != null
    a || b
  }

  fun size(): Int = synchronized(lock) { live.size + pending.size }

  fun ids(): List<String> = synchronized(lock) { live.keys.toList() + pending.keys.toList() }

  fun clear() = synchronized(lock) {
    live.clear()
    pending.clear()
  }
}
