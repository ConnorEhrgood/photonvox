package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.ReadableType
import com.photonind.vox.BuildConfig
import com.photonind.vox.socket.SocketEvents
import com.photonind.vox.socket.SocketException
import com.photonind.vox.socket.SocketManager

/**
 * PVSocket (docs/A3-ANDROID.md, src/native/contract.ts): the signaling client's WebSocket on OkHttp, with SPKI pinning. The work is in
 * [SocketManager]; this is the bridge. Events are never held for JS (EventHub `hold = false`): they belong to this JS instance.
 */
class PVSocketModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVSocket"
    /** Emitted as "PVSocket.<event>" through PVEvents. */
    val EVENTS = listOf("open", "message", "close", "error")

    private fun emit(event: String, payload: Map<String, Any?>) = EventHub.emit("$NAME.$event", payload, hold = false)
  }

  private val manager = SocketManager(
    object : SocketEvents {
      override fun onOpen(socketId: Int, protocol: String) = emit("open", mapOf("socketId" to socketId, "protocol" to protocol))
      override fun onMessage(socketId: Int, text: String) = emit("message", mapOf("socketId" to socketId, "text" to text))
      override fun onClose(socketId: Int, code: Int, reason: String) =
        emit("close", mapOf("socketId" to socketId, "code" to code, "reason" to reason))
      override fun onError(socketId: Int, message: String) = emit("error", mapOf("socketId" to socketId, "message" to message))
    },
    allowCleartext = BuildConfig.DEBUG,
  )

  override fun getName(): String = NAME

  override fun initialize() {
    super.initialize()
    EventHub.attach(reactApplicationContext)
  }

  override fun invalidate() {
    manager.shutdown()
    EventHub.detach(reactApplicationContext)
    super.invalidate()
  }

  private fun strings(a: ReadableArray): List<String> = (0 until a.size()).mapNotNull { if (a.getType(it) == ReadableType.String) a.getString(it) else null }

  private fun stringMap(m: ReadableMap): Map<String, String> {
    val out = LinkedHashMap<String, String>()
    val it = m.keySetIterator()
    while (it.hasNextKey()) {
      val k = it.nextKey()
      if (m.getType(k) == ReadableType.String) m.getString(k)?.let { v -> out[k] = v }
    }
    return out
  }

  @ReactMethod
  fun open(url: String, subprotocols: ReadableArray, spkiPinsBase64: ReadableArray, headers: ReadableMap, promise: Promise) {
    try {
      promise.resolve(manager.open(url, strings(subprotocols), strings(spkiPinsBase64), stringMap(headers)).toDouble())
    } catch (e: SocketException) {
      promise.reject(e.code, e.message)
    } catch (e: Exception) {
      promise.reject("socket_error", "open failed: ${e.javaClass.simpleName}")
    }
  }

  @ReactMethod
  fun send(socketId: Double, text: String, promise: Promise) {
    try {
      manager.send(socketId.toInt(), text)
      promise.resolve(null)
    } catch (e: SocketException) {
      promise.reject(e.code, e.message)
    }
  }

  @ReactMethod
  fun close(socketId: Double, code: Double, reason: String, promise: Promise) {
    manager.close(socketId.toInt(), code.toInt(), reason)
    promise.resolve(null)
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {
    EventHub.listenerAdded(eventName)
  }

  @ReactMethod
  fun removeListeners(count: Double) {}
}
