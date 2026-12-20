package com.photonind.vox.socket

import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/** What the socket manager reports; PVSocketModule turns each into an `PVSocket.<event>` event. Called on OkHttp's threads. */
interface SocketEvents {
  fun onOpen(socketId: Int, protocol: String)
  fun onMessage(socketId: Int, text: String)
  fun onClose(socketId: Int, code: Int, reason: String)
  fun onError(socketId: Int, message: String)
}

class SocketException(val code: String, message: String) : Exception(message)

/**
 * The signaling client's WebSocket (docs/A3-ANDROID.md, PVSocket): OkHttp, standard TLS verification, or [PinnedTrustManager] when pins
 * are given. Every call returns at once; nothing blocks the caller's thread. Events carry the numeric socket id; `close` is emitted
 * once per socket and last.
 */
class SocketManager(
  private val events: SocketEvents,
  private val allowCleartext: Boolean,
  private val base: OkHttpClient = OkHttpClient(),
  private val pingSeconds: Long = 20,
) {
  private class Entry(val closedOnce: AtomicBoolean = AtomicBoolean(false)) {
    @Volatile var ws: WebSocket? = null
    @Volatile var open = false
    /** The code the app asked to close with: reported if the socket ends because of that request. */
    @Volatile var wanted: Pair<Int, String>? = null
  }

  private val nextId = AtomicInteger(1)
  private val sockets = ConcurrentHashMap<Int, Entry>()

  companion object {
    /** Headers JS may not set: OkHttp writes the handshake's own. */
    private val FORBIDDEN = setOf(
      "host", "upgrade", "connection", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol",
      "content-length", "transfer-encoding",
    )

    fun usableHeaders(headers: Map<String, String>): Map<String, String> =
      headers.filterKeys { it.lowercase() !in FORBIDDEN }.filter { (k, v) -> k.isNotBlank() && !k.any { it < ' ' } && v.none { it == '\r' || it == '\n' } }

    /** 1000 and 3000-4999 may be sent; anything else (1005, 1006, 0, out of range) becomes 1000. The reason is cut to 123 UTF-8 bytes. */
    fun sanitizeClose(code: Int, reason: String): Pair<Int, String> {
      val ok = code == 1000 || code in 3000..4999
      var r = reason
      while (r.toByteArray(Charsets.UTF_8).size > 123) r = r.dropLast(1)
      return (if (ok) code else 1000) to r
    }

    fun shortMessage(t: Throwable): String = "${t.javaClass.simpleName}: ${t.message ?: ""}".take(200)
  }

  /** Starts the connection and returns its id before the handshake finishes. Throws [SocketException] for a URL it will not open. */
  fun open(url: String, subprotocols: List<String>, pins: List<String>, headers: Map<String, String>): Int {
    if (!url.contains("://")) throw SocketException("bad_url", "not a URL")
    val scheme = url.substringBefore(':').lowercase()
    if (scheme != "wss" && scheme != "https" && !(allowCleartext && (scheme == "ws" || scheme == "http"))) {
      throw SocketException("insecure_url", "only wss:// is allowed in this build")
    }
    val builder = try {
      Request.Builder().url(url)
    } catch (e: IllegalArgumentException) {
      throw SocketException("bad_url", "not a URL")
    }
    val normalized = pins.map { SpkiPins.normalize(it) ?: throw SocketException("bad_pin", "a pin is not the base64 of a SHA-256") }.toSet()
    try {
      for ((k, v) in usableHeaders(headers)) builder.header(k, v)
      if (subprotocols.isNotEmpty()) builder.header("Sec-WebSocket-Protocol", subprotocols.joinToString(", "))
    } catch (e: IllegalArgumentException) {
      throw SocketException("bad_header", "a header name or value is not valid")
    }

    val client = clientFor(normalized)
    val id = nextId.getAndIncrement()
    val entry = Entry()
    sockets[id] = entry
    entry.ws = client.newWebSocket(builder.build(), Listener(id, entry))
    return id
  }

  private fun clientFor(pins: Set<String>): OkHttpClient {
    val b = base.newBuilder()
      .pingInterval(pingSeconds, TimeUnit.SECONDS)
      .connectTimeout(15, TimeUnit.SECONDS)
      .readTimeout(0, TimeUnit.MILLISECONDS)
    if (pins.isNotEmpty()) {
      val tm = PinnedTrustManager(pins)
      val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }
      b.sslSocketFactory(ctx.socketFactory, tm)
      b.hostnameVerifier(HostnameVerifier { _, _ -> true })
    }
    return b.build()
  }

  /** Rejects with `not_open` (via the exception) when the socket is unknown, closed or still connecting. */
  fun send(socketId: Int, text: String) {
    val e = sockets[socketId]
    val ws = e?.ws
    if (e == null || ws == null || !e.open || !ws.send(text)) throw SocketException("not_open", "the socket is not open")
  }

  /** Starts the close handshake; harmless for an unknown or closed id. */
  fun close(socketId: Int, code: Int, reason: String) {
    val e = sockets[socketId] ?: return
    val ws = e.ws ?: return
    val c = sanitizeClose(code, reason)
    e.wanted = c
    if (e.open) ws.close(c.first, c.second) else ws.cancel()
  }

  /** The module is going away (JS reloaded): drop every socket without events. */
  fun shutdown() {
    for ((_, e) in sockets) {
      e.closedOnce.set(true)
      e.ws?.cancel()
    }
    sockets.clear()
  }

  fun count(): Int = sockets.size

  private inner class Listener(private val id: Int, private val entry: Entry) : WebSocketListener() {
    private fun finish(code: Int, reason: String) {
      if (entry.closedOnce.compareAndSet(false, true)) {
        sockets.remove(id)
        events.onClose(id, code, reason)
      }
    }

    override fun onOpen(webSocket: WebSocket, response: Response) {
      entry.open = true
      events.onOpen(id, response.header("Sec-WebSocket-Protocol") ?: "")
    }

    override fun onMessage(webSocket: WebSocket, text: String) {
      events.onMessage(id, text)
    }

    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
      entry.open = false
      webSocket.close(code.takeIf { it == 1000 || it in 3000..4999 } ?: 1000, "")
      finish(code, reason)
    }

    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
      entry.open = false
      finish(code, reason)
    }

    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
      entry.open = false
      val wanted = entry.wanted
      if (wanted != null) {
        finish(wanted.first, wanted.second)
        return
      }
      if (!entry.closedOnce.get()) events.onError(id, shortMessage(t))
      finish(1006, "")
    }
  }
}
