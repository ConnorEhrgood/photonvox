package com.photonind.vox

import com.photonind.vox.socket.SocketEvents
import com.photonind.vox.socket.SocketException
import com.photonind.vox.socket.SocketManager
import com.photonind.vox.socket.SpkiPins
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/** Events as the module sees them, in order, with a way to wait for the next. */
private class Log : SocketEvents {
  val events = LinkedBlockingQueue<String>()
  val all = CopyOnWriteArrayList<String>()
  private fun add(s: String) { all.add(s); events.add(s) }
  override fun onOpen(socketId: Int, protocol: String) = add("open $socketId [$protocol]")
  override fun onMessage(socketId: Int, text: String) = add("message $socketId $text")
  override fun onClose(socketId: Int, code: Int, reason: String) = add("close $socketId $code $reason")
  override fun onError(socketId: Int, message: String) = add("error $socketId")
  fun next(): String = events.poll(10, TimeUnit.SECONDS) ?: fail("no event within 10 s; so far: $all").let { "" }
}

/** PVSocket's engine against a real TLS WebSocket server on the JVM: pinning, no pins, subprotocols, headers, close rules. */
class SocketTest {
  private lateinit var server: MockWebServer
  private lateinit var leaf: HeldCertificate
  private lateinit var ca: HeldCertificate
  private val serverSide = LinkedBlockingQueue<String>()
  private var serverSocket: WebSocket? = null
  private val log = Log()
  private lateinit var manager: SocketManager

  private fun pinOf(c: HeldCertificate) = SpkiPins.hashOf(c.certificate.publicKey.encoded)

  @Before
  fun setUp() {
    ca = HeldCertificate.Builder().certificateAuthority(0).commonName("test ca").build()
    leaf = HeldCertificate.Builder().commonName("localhost").addSubjectAlternativeName("localhost").signedBy(ca).build()
    val certs = HandshakeCertificates.Builder().heldCertificate(leaf, ca.certificate).build()
    server = MockWebServer().apply { useHttps(certs.sslSocketFactory(), false) }
    server.start()
    manager = SocketManager(log, allowCleartext = false)
  }

  @After
  fun tearDown() {
    manager.shutdown()
    server.shutdown()
  }

  private fun upgrade(protocol: String? = null, onMessage: (WebSocket, String) -> Unit = { ws, t -> ws.send("echo:$t") }) {
    val r = MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
      override fun onOpen(webSocket: WebSocket, response: Response) { serverSocket = webSocket; serverSide.add("open") }
      override fun onMessage(webSocket: WebSocket, text: String) { serverSide.add("got:$text"); onMessage(webSocket, text) }
      override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { serverSide.add("closing:$code"); webSocket.close(code, reason) }
    })
    if (protocol != null) r.addHeader("Sec-WebSocket-Protocol", protocol)
    server.enqueue(r)
  }

  private val url get() = "wss://localhost:${server.port}/v1/device"

  @Test
  fun aMatchingLeafPinOpensTheSocketAndMessagesFlowBothWays() {
    upgrade(protocol = "photonvox.calling.v1")
    val id = manager.open(url, listOf("photonvox.calling.v1"), listOf(pinOf(leaf)), mapOf("Origin" to "https://vox.example"))
    assertEquals("open $id [photonvox.calling.v1]", log.next())
    manager.send(id, "hello")
    assertEquals("message $id echo:hello", log.next())
    val req = server.takeRequest()
    assertEquals("photonvox.calling.v1", req.getHeader("Sec-WebSocket-Protocol"))
    assertEquals("https://vox.example", req.getHeader("Origin"))
  }

  @Test
  fun aPinOnAnyCertificateInTheChainIsEnough() {
    upgrade()
    val id = manager.open(url, emptyList(), listOf("sha256/" + pinOf(ca)), emptyMap()) // the CA's, with OkHttp's prefix
    assertEquals("open $id []", log.next())
  }

  /**
   * Serves `held`'s key with `chain` as the certificate list, whether or not the chain is honest: what a man in the middle does (a
   * keystore refuses to hold such a chain, so a key manager hands it out directly). The handshake runs on the key of `chain[0]`.
   */
  private fun serveChain(held: HeldCertificate, vararg rest: HeldCertificate) {
    server.shutdown()
    val chain = (listOf(held.certificate) + rest.map { it.certificate }).toTypedArray()
    val km = object : javax.net.ssl.X509ExtendedKeyManager() {
      override fun getServerAliases(keyType: String?, issuers: Array<out java.security.Principal>?) = arrayOf("mitm")
      override fun chooseServerAlias(keyType: String?, issuers: Array<out java.security.Principal>?, socket: java.net.Socket?) = "mitm"
      override fun chooseEngineServerAlias(keyType: String?, issuers: Array<out java.security.Principal>?, engine: javax.net.ssl.SSLEngine?) = "mitm"
      override fun getCertificateChain(alias: String?) = chain
      override fun getPrivateKey(alias: String?) = held.keyPair.private
      override fun getClientAliases(keyType: String?, issuers: Array<out java.security.Principal>?): Array<String>? = null
      override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out java.security.Principal>?, socket: java.net.Socket?): String? = null
    }
    val ctx = javax.net.ssl.SSLContext.getInstance("TLS").apply { init(arrayOf(km), null, null) }
    server = MockWebServer().apply { useHttps(ctx.socketFactory, false) }
    server.start()
  }

  private fun assertRefused(id: Int) {
    assertEquals("error $id", log.next())
    assertEquals("close $id 1006 ", log.next())
    assertTrue("the forged server must not see a websocket", serverSide.isEmpty())
  }

  @Test
  fun anAttackersLeafBehindTheRealLeafDoesNotPassALeafPin() {
    // The real leaf is public; presenting it second proves nothing: the handshake runs on the first certificate's key.
    val evil = HeldCertificate.Builder().commonName("localhost").addSubjectAlternativeName("localhost").build()
    serveChain(evil, leaf)
    upgrade()
    assertRefused(manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap()))
  }

  @Test
  fun anAttackersLeafBehindThePinnedCaDoesNotPassACaPin() {
    val evil = HeldCertificate.Builder().commonName("localhost").addSubjectAlternativeName("localhost").build()
    serveChain(evil, ca)
    upgrade()
    assertRefused(manager.open(url, emptyList(), listOf(pinOf(ca)), emptyMap()))
  }

  @Test
  fun aPinnedIntermediateCertifiesTheLeafThroughTwoLinks() {
    val root = HeldCertificate.Builder().certificateAuthority(1).commonName("root").build()
    val mid = HeldCertificate.Builder().certificateAuthority(0).commonName("mid").signedBy(root).build()
    val l = HeldCertificate.Builder().commonName("localhost").addSubjectAlternativeName("localhost").signedBy(mid).build()
    serveChain(l, mid, root)
    upgrade()
    val id = manager.open(url, emptyList(), listOf(pinOf(mid)), emptyMap())
    assertEquals("open $id []", log.next())
  }

  @Test
  fun aLeafSignedByAnotherCaIsRefusedEvenIfThePinnedCaIsSent() {
    val other = HeldCertificate.Builder().certificateAuthority(0).commonName("other ca").build()
    val l = HeldCertificate.Builder().commonName("localhost").addSubjectAlternativeName("localhost").signedBy(other).build()
    serveChain(l, ca)
    upgrade()
    assertRefused(manager.open(url, emptyList(), listOf(pinOf(ca)), emptyMap()))
  }

  @Test
  fun aWrongPinFailsTheHandshakeWithErrorThenCloseAndOpensNothing() {
    upgrade()
    val other = HeldCertificate.Builder().commonName("someone else").build()
    val id = manager.open(url, emptyList(), listOf(pinOf(other)), emptyMap())
    assertEquals("error $id", log.next())
    assertEquals("close $id 1006 ", log.next())
    assertTrue(serverSide.isEmpty())
    try { manager.send(id, "x"); fail() } catch (e: SocketException) { assertEquals("not_open", e.code) }
  }

  @Test
  fun withNoPinsASelfSignedServerIsRefusedByNormalVerification() {
    upgrade()
    val id = manager.open(url, emptyList(), emptyList(), emptyMap())
    assertEquals("error $id", log.next())
    assertEquals("close $id 1006 ", log.next())
  }

  @Test
  fun withNoPinsAServerTheSystemTrustsIsAccepted() {
    // The same server, with the test CA installed as a trust root of the client (what a system root would be).
    upgrade()
    val trust = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
    val base = okhttp3.OkHttpClient.Builder().sslSocketFactory(trust.sslSocketFactory(), trust.trustManager).build()
    val m = SocketManager(log, allowCleartext = false, base = base)
    val id = m.open(url, emptyList(), emptyList(), emptyMap())
    assertEquals("open $id []", log.next())
    m.shutdown()
  }

  @Test
  fun hostNameIsNotConsultedWhenPinned() {
    upgrade()
    val id = manager.open("wss://127.0.0.1:${server.port}/v1/device", emptyList(), listOf(pinOf(leaf)), emptyMap()) // cert is for localhost
    assertEquals("open $id []", log.next())
  }

  @Test
  fun theClientClosesOnceAndTheEventIsLast() {
    upgrade()
    val id = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    assertEquals("open $id []", log.next())
    manager.close(id, 1000, "bye")
    assertEquals("close $id 1000 bye", log.next())
    manager.close(id, 1000, "again") // closed: harmless
    manager.close(9999, 1000, "unknown") // unknown: harmless
    Thread.sleep(200)
    assertEquals(1, log.all.count { it.startsWith("close") })
    assertEquals(0, manager.count())
  }

  @Test
  fun theServerClosesAndTheEventCarriesItsCode() {
    upgrade()
    val id = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    assertEquals("open $id []", log.next())
    assertEquals("open", serverSide.poll(10, TimeUnit.SECONDS))
    serverSocket!!.close(4401, "not recognized")
    assertEquals("close $id 4401 not recognized", log.next())
  }

  @Test
  fun aCloseCodeThatCannotBeSentBecomes1000() {
    assertEquals(1000 to "", SocketManager.sanitizeClose(1006, ""))
    assertEquals(1000 to "", SocketManager.sanitizeClose(1005, ""))
    assertEquals(1000 to "", SocketManager.sanitizeClose(0, ""))
    assertEquals(4410 to "x", SocketManager.sanitizeClose(4410, "x"))
    assertEquals(1000 to "x", SocketManager.sanitizeClose(2999, "x"))
    assertTrue(SocketManager.sanitizeClose(1000, "é".repeat(100)).second.toByteArray().size <= 123)
  }

  @Test
  fun closingBeforeTheHandshakeEndsStillGivesOneClose() {
    // an unreachable port: the connect is refused, but the app asked to close first
    val m = SocketManager(log, allowCleartext = true)
    val id = m.open("ws://127.0.0.1:1/x", emptyList(), emptyList(), emptyMap())
    m.close(id, 1000, "never mind")
    assertEquals("close $id 1000 never mind", log.next())
    Thread.sleep(200)
    assertEquals(1, log.all.count { it.startsWith("close") })
  }

  @Test
  fun sendBeforeOpenIsNotOpenAndAnUnknownIdToo() {
    upgrade()
    val id = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    // the promise-before-handshake rule: the id exists at once, but nothing can be sent until `open`
    try { manager.send(id, "too early"); fail("expected not_open") } catch (e: SocketException) { assertEquals("not_open", e.code) }
    try { manager.send(4242, "x"); fail() } catch (e: SocketException) { assertEquals("not_open", e.code) }
    assertEquals("open $id []", log.next())
  }

  @Test
  fun idsAreUniqueAndIncreasing() {
    upgrade(); upgrade()
    val a = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    val b = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    assertTrue(b > a)
  }

  @Test
  fun urlsAndPinsAreValidated() {
    fun code(block: () -> Unit): String = try { block(); "ok" } catch (e: SocketException) { e.code }
    assertEquals("insecure_url", code { manager.open("ws://example.com/x", emptyList(), emptyList(), emptyMap()) })
    assertEquals("insecure_url", code { manager.open("http://example.com/x", emptyList(), emptyList(), emptyMap()) })
    assertEquals("insecure_url", code { manager.open("ftp://example.com/x", emptyList(), emptyList(), emptyMap()) })
    assertEquals("bad_url", code { manager.open("not a url", emptyList(), emptyList(), emptyMap()) })
    assertEquals("bad_pin", code { manager.open(url, emptyList(), listOf("not-a-pin"), emptyMap()) })
    assertEquals("bad_pin", code { manager.open(url, emptyList(), listOf(java.util.Base64.getEncoder().encodeToString(ByteArray(31))), emptyMap()) })
  }

  @Test
  fun aDebugBuildMayUseCleartext() {
    val plain = MockWebServer()
    plain.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {}))
    plain.start()
    val m = SocketManager(log, allowCleartext = true)
    val id = m.open("ws://127.0.0.1:${plain.port}/x", emptyList(), emptyList(), emptyMap())
    assertEquals("open $id []", log.next())
    m.shutdown()
    plain.shutdown()
  }

  @Test
  fun headersJsMaySetAreFiltered() {
    val h = SocketManager.usableHeaders(
      mapOf("Origin" to "https://x", "Host" to "evil", "sec-websocket-key" to "k", "Upgrade" to "u", "X-A" to "1", "X-B" to "a\r\nInjected: 1", "" to "v"),
    )
    assertEquals(mapOf("Origin" to "https://x", "X-A" to "1"), h)
  }

  @Test
  fun shutdownDropsSocketsWithoutEvents() {
    upgrade()
    val id = manager.open(url, emptyList(), listOf(pinOf(leaf)), emptyMap())
    assertEquals("open $id []", log.next())
    manager.shutdown()
    Thread.sleep(300)
    assertEquals(1, log.all.size)
    assertEquals(0, manager.count())
  }

  @Test
  fun pinsNormalizeAndMatch() {
    val spki = leaf.certificate.publicKey.encoded
    val pin = SpkiPins.hashOf(spki)
    assertEquals(pin, SpkiPins.normalize("  sha256/$pin  "))
    assertNull(SpkiPins.normalize("%%%"))
    assertNull(SpkiPins.normalize(""))
    assertTrue(SpkiPins.matches(listOf(leaf.certificate, ca.certificate), setOf(pin)))
    assertFalse(SpkiPins.matches(listOf(ca.certificate), setOf(pin)))
    assertNotNull(pin)
  }
}
