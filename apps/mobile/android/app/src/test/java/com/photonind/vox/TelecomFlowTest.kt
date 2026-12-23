package com.photonind.vox

import android.app.Application
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.telecom.CallAudioState
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.DisconnectCause
import android.telecom.TelecomManager
import com.photonind.vox.modules.EventHub
import com.photonind.vox.telecom.CallActionReceiver
import com.photonind.vox.telecom.CallAddress
import com.photonind.vox.telecom.CallExtras
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.IncomingCallNotifier
import com.photonind.vox.telecom.MissedCalls
import com.photonind.vox.telecom.PhotonConnection
import com.photonind.vox.telecom.PhotonConnectionService
import com.photonind.vox.telecom.PhotonForegroundService
import com.photonind.vox.telecom.TelecomController
import com.photonind.vox.telecom.ToneSink
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper

/** The call flows through the real ConnectionService, controller and Connection, with Telecom itself played by the test. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class TelecomFlowTest {
  private val app get() = RuntimeEnvironment.getApplication()
  private val events = ArrayList<Pair<String, Map<String, Any?>>>()
  private lateinit var controller: TelecomController
  private lateinit var service: PhotonConnectionService

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    EventHub.reset()
    EventHub.attach(this) { name, payload -> events.add(name to payload) }
    for (n in listOf("answer", "reject", "disconnect", "hold", "unhold", "mute", "audioRoute")) EventHub.listenerAdded("PVTelecom.$n")
    controller = TelecomController.get(app)
    service = Robolectric.setupService(PhotonConnectionService::class.java)
  }

  private fun request(info: CallInfo): ConnectionRequest =
    ConnectionRequest(controller.accountHandle(), Uri.fromParts("tel", info.number, null), CallExtras.toBundle(info))

  /** What Telecom does after addNewIncomingCall: asks the service for the Connection, then to show the UI. */
  private fun incoming(info: CallInfo): PhotonConnection {
    val c = service.onCreateIncomingConnection(controller.accountHandle(), request(info)) as PhotonConnection
    c.onShowIncomingCallUi()
    return c
  }

  private fun names() = events.map { it.first }
  private val nm get() = app.getSystemService(NotificationManager::class.java)

  @Test
  fun anIncomingCallRingsWithAFullScreenNotificationAndTheFlowEndsCleanly() {
    val info = CallInfo("c1", "201", "Ada Park")
    assertTrue(controller.reportIncoming(info, fromPush = false))
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    assertEquals(1, tm.allIncomingCalls.size)
    assertEquals("c1", CallExtras.read(tm.allIncomingCalls[0].extras)?.callId)
    assertTrue(app.getSystemService(TelecomManager::class.java).getPhoneAccount(controller.accountHandle()).hasCapabilities(android.telecom.PhoneAccount.CAPABILITY_SELF_MANAGED))

    val c = incoming(info)
    assertEquals(Connection.STATE_RINGING, c.state)
    assertTrue(c.connectionProperties and Connection.PROPERTY_SELF_MANAGED != 0)
    assertEquals("Ada Park", c.callerDisplayName)

    // the incoming-call notification: high importance, call category, full-screen intent, Answer and Decline
    val shown = shadowOf(nm).allNotifications
    assertEquals(1, shown.size)
    val n = shown[0]
    assertNotNull(n.fullScreenIntent)
    assertEquals(android.app.Notification.CATEGORY_CALL, n.category)
    assertEquals(NotificationManager.IMPORTANCE_HIGH, nm.getNotificationChannel(IncomingCallNotifier.CHANNEL).importance)
    assertEquals(android.app.Notification.VISIBILITY_PUBLIC, nm.getNotificationChannel(IncomingCallNotifier.CHANNEL).lockscreenVisibility)
    assertTrue(n.flags and android.app.Notification.FLAG_INSISTENT != 0)

    // the foreground service is running for the call
    assertEquals(PhotonForegroundService::class.java.name, shadowOf(app).peekNextStartedService().component!!.className)

    // the user answers (notification, headset): JS is told; the notification is gone; the engine then connects and calls setActive
    c.onAnswer()
    assertEquals(listOf("PVTelecom.answer"), names())
    assertEquals(mapOf<String, Any?>("callId" to "c1"), events[0].second)
    assertEquals(0, shadowOf(nm).allNotifications.size)
    assertTrue(controller.setActive("c1"))
    assertEquals(Connection.STATE_ACTIVE, c.state)

    // hold / unhold from Telecom (another call took over)
    c.onHold()
    assertEquals(Connection.STATE_HOLDING, c.state)
    c.onUnhold()
    assertEquals(Connection.STATE_ACTIVE, c.state)
    assertEquals(listOf("PVTelecom.answer", "PVTelecom.hold", "PVTelecom.unhold"), names())
    // the app holds
    assertTrue(controller.setHeld("c1"))
    assertEquals(Connection.STATE_HOLDING, c.state)

    // the app ends it
    controller.endCall("c1", "remote")
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.REMOTE, c.disconnectCause.code)
    assertNull(controller.registry.get("c1"))
    assertFalse(controller.setActive("c1"))
    controller.endCall("c1", "remote") // again: nothing
    assertEquals(PhotonForegroundService::class.java.name, shadowOf(app).nextStoppedService.component!!.className)
  }

  @Test
  fun theUserDeclinesFromTheNotification() {
    val c = incoming(CallInfo("c2", "202", ""))
    CallActionReceiver().onReceive(
      app, Intent(app, CallActionReceiver::class.java).setAction(IncomingCallNotifier.ACTION_DECLINE).putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "c2"),
    )
    assertEquals(listOf("PVTelecom.reject"), names())
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.REJECTED, c.disconnectCause.code)
    assertNull(controller.registry.get("c2"))
    assertEquals(0, shadowOf(nm).allNotifications.size)
    // a stray action or a foreign id does nothing
    CallActionReceiver().onReceive(app, Intent(app, CallActionReceiver::class.java).setAction("other").putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "c2"))
    CallActionReceiver().onReceive(app, Intent(app, CallActionReceiver::class.java).setAction(IncomingCallNotifier.ACTION_DECLINE).putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "nope"))
    assertEquals(1, events.size)
  }

  @Test
  fun theAnswerActionOpensTheActivityWhichTellsJs() {
    incoming(CallInfo("c3", "203", "Ben"))
    // the Answer intent the notification itself holds (it carries the call's token)
    val intent = shadowOf(shadowOf(nm).allNotifications[0].actions.map { it.actionIntent }.first {
      shadowOf(it).savedIntent.getStringExtra(IncomingCallNotifier.EXTRA_ACTION) == IncomingCallNotifier.ACTION_ANSWER
    }).savedIntent
    controller.handleIntent(intent)
    assertEquals(listOf("PVTelecom.answer"), names())
    assertNull(intent.getStringExtra(IncomingCallNotifier.EXTRA_ACTION)) // consumed: a recreated activity does not answer twice
    controller.handleIntent(intent)
    controller.handleIntent(null)
    controller.handleIntent(Intent())
    assertEquals(1, events.size)
  }

  @Test
  fun telecomsOwnDisconnectAndMuteAndAudioCallbacksBecomeEvents() {
    val c = incoming(CallInfo("c4", "204", "Cy"))
    c.onMuteStateChanged(true)
    assertTrue(c.muted)
    c.onCallAudioStateChanged(CallAudioState(false, CallAudioState.ROUTE_SPEAKER, CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER or CallAudioState.ROUTE_BLUETOOTH))
    assertEquals("PVTelecom.audioRoute", events.last().first)
    assertEquals(mapOf<String, Any?>("current" to "speaker", "available" to listOf("earpiece", "speaker", "bluetooth")), events.last().second)
    assertEquals(mapOf<String, Any?>("muted" to true), events[0].second)
    assertEquals("speaker", (controller.audioRoutes()["current"]))
    assertEquals(listOf("earpiece", "speaker", "bluetooth"), controller.audioRoutes()["available"])
    c.onDisconnect() // the user hung up in the system UI
    assertEquals("PVTelecom.disconnect", events.last().first)
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertNull(controller.registry.get("c4"))
  }

  @Test
  fun audioRouteRequestsAreCheckedAgainstWhatTelecomOffers() {
    // no call yet: earpiece and speaker can be preferred, bluetooth cannot
    assertNull(controller.setAudioRoute("speaker"))
    assertEquals("speaker", controller.audioRoutes()["current"])
    assertEquals("route_unavailable", controller.setAudioRoute("bluetooth"))
    assertEquals("route_unavailable", controller.setAudioRoute("tin can"))
    val c = incoming(CallInfo("c5", "205", "Di"))
    c.onCallAudioStateChanged(CallAudioState(false, CallAudioState.ROUTE_EARPIECE, CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER))
    assertEquals("route_unavailable", controller.setAudioRoute("bluetooth"))
    assertNull(controller.setAudioRoute("speaker"))
    controller.setMuted(true)
    assertTrue(c.muted)
    controller.setMuted(false)
    assertFalse(c.muted)
  }

  @Test
  fun aCallReportedByPushIsClaimedWhenJsReportsTheSameId() {
    val info = CallInfo("c6", "206", "Ed")
    assertTrue(controller.reportIncoming(info, fromPush = true))
    assertEquals(1, shadowOf(app.getSystemService(TelecomManager::class.java)).allIncomingCalls.size)
    assertFalse("JS reporting the same call is the same call", controller.reportIncoming(info, fromPush = false))
    assertEquals(1, shadowOf(app.getSystemService(TelecomManager::class.java)).allIncomingCalls.size)
    val c = incoming(info)
    ShadowLooper.idleMainLooper(TelecomController.UNCLAIMED_MS + 1, TimeUnit.MILLISECONDS)
    assertEquals("claimed: not ended as missed", Connection.STATE_RINGING, c.state)
    assertTrue(events.isEmpty())
  }

  @Test
  fun aPushedCallNobodyClaimsIsMissedAfterAMinute() {
    val info = CallInfo("c7", "207", "Flo")
    controller.reportIncoming(info, fromPush = true)
    val c = incoming(info)
    ShadowLooper.idleMainLooper(TelecomController.UNCLAIMED_MS - 1000, TimeUnit.MILLISECONDS)
    assertEquals(Connection.STATE_RINGING, c.state)
    ShadowLooper.idleMainLooper(2000, TimeUnit.MILLISECONDS)
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.MISSED, c.disconnectCause.code)
    assertEquals(listOf("PVTelecom.disconnect"), names())
    assertEquals(listOf(MissedCalls.CHANNEL), shadowOf(nm).allNotifications.map { it.channelId }) // nothing rings; the missed call is said
  }

  @Test
  fun commandsThatBeatTheConnectionWaitForIt() {
    val info = CallInfo("c8", "208", "Gus")
    assertTrue(controller.startOutgoing(info))
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    assertTrue(controller.setActive("c8")) // before Telecom has made the Connection
    assertTrue(controller.setHeld("c8"))
    val c = service.onCreateOutgoingConnection(controller.accountHandle(), request(info)) as PhotonConnection
    assertEquals("queued commands ran in order at creation", Connection.STATE_HOLDING, c.state)
    assertFalse(c.incoming)
    assertNotNull(tm)
  }

  @Test
  fun anEndThatBeatsTheConnectionEndsItOnCreation() {
    val info = CallInfo("c9", "209", "Hal")
    assertTrue(controller.startOutgoing(info))
    controller.endCall("c9", "local")
    val c = service.onCreateOutgoingConnection(controller.accountHandle(), request(info)) as PhotonConnection
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.LOCAL, c.disconnectCause.code)
    assertNull(controller.registry.get("c9"))
  }

  @Test
  fun anEmergencyCallPhotonVoxCarriesItselfIsRegisteredUnderTheLabelAndNeverAsATelEmergencyNumber() {
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    // the JS hub tells Telecom 'emergency' for a voip911 call (a phone with no cellular service), never the dialed digits
    assertTrue(controller.startOutgoing(CallInfo("e1", CallAddress.EMERGENCY_LABEL, "Emergency call over PhotonVox")))
    val placed = tm.allOutgoingCalls.single()
    assertEquals("sip", placed.address.scheme) // never tel:, which Telecom would hand to the cellular network
    assertEquals("emergency@photonvox.invalid", placed.address.schemeSpecificPart)
    assertEquals(controller.accountHandle(), placed.extras.getParcelable<android.telecom.PhoneAccountHandle>(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE))
    // the connection is registered for the id and ends like any call
    val c = service.onCreateOutgoingConnection(controller.accountHandle(), request(CallInfo("e1", CallAddress.EMERGENCY_LABEL, ""))) as PhotonConnection
    assertFalse(c.incoming)
    assertEquals("emergency", c.address.schemeSpecificPart.substringBefore(":"))
  }

  @Test
  fun aCallToADirectoryExtensionThatLooksLikeAnEmergencyNumberIsRegisteredUnderTheExtensionLabelWithNoDigitInItsAddress() {
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    // the JS hub tells Telecom 'extension' for a call route() placed to 112 as a colleague's extension, never the digits
    assertTrue(controller.startOutgoing(CallInfo("x1", CallAddress.EXTENSION_LABEL, "Ada Park")))
    val placed = tm.allOutgoingCalls.single()
    assertEquals("sip", placed.address.scheme) // never tel:
    assertEquals("extension@photonvox.invalid", placed.address.schemeSpecificPart)
    // no digit in the address Telecom reads (the encoded form carries only the "%40" of the "@")
    assertTrue("nothing Telecom could read as a number: ${placed.address}", placed.address.toString().replace("%40", "@").none { it.isDigit() })
    assertEquals(controller.accountHandle(), placed.extras.getParcelable<android.telecom.PhoneAccountHandle>(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE))
    // the connection Telecom asks for takes the same address and ends like any call
    val c = service.onCreateOutgoingConnection(controller.accountHandle(), request(CallInfo("x1", CallAddress.EXTENSION_LABEL, ""))) as PhotonConnection
    assertFalse(c.incoming)
    assertTrue(c.address.schemeSpecificPart.startsWith("extension") && c.address.schemeSpecificPart.none { it.isDigit() })
    controller.endCall("x1", "local")
    // the digits themselves are never placed where the OS calls them an emergency number: that road is closed, not widened. Always run
    // (the Robolectric phone does not call 112 an emergency number, so the OS's verdict is passed in as the controller reads it).
    assertTrue(CallAddress.refusesPlaceCall("112", osSaysEmergency = true))
    assertFalse(CallAddress.refusesPlaceCall(CallAddress.EXTENSION_LABEL, osSaysEmergency = true))
    // a name that carries the digits ("Extension 112") is not an address: Telecom reads the sip: address, built from the number alone
    assertTrue(controller.startOutgoing(CallInfo("x3", CallAddress.EXTENSION_LABEL, "Extension 112")))
    val named = tm.allOutgoingCalls.last()
    assertEquals("extension@photonvox.invalid", named.address.schemeSpecificPart)
    assertTrue(named.address.toString().replace("%40", "@").none { it.isDigit() })
    controller.endCall("x3", "local")
    // 911 and 933 are refused even when sent next to a name: the label is the only pass, and it is a different string
    for (n in listOf("911", "933")) assertThrows(TelecomController.EmergencyNumberRefused::class.java) { controller.startOutgoing(CallInfo("y$n", n, "extension")) }
  }

  @Test
  fun aRealEmergencyNumberIsRefusedAndNeverGivenToTelecom() {
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    for (n in listOf("911", "933", "+911", " 911 ")) {
      assertThrows(TelecomController.EmergencyNumberRefused::class.java) { controller.startOutgoing(CallInfo("x$n", n, "")) }
      assertFalse(controller.registry.isKnown("x$n"))
    }
    assertTrue("nothing was placed", tm.allOutgoingCalls.isEmpty())
    // through the module, the way JS reaches it
    TestSupport.javaOnlyPayloads()
    val m = com.photonind.vox.modules.PVTelecomModule(TestSupport.reactContext())
    val r = Recorder().also { m.startOutgoingCall(com.facebook.react.bridge.JavaOnlyMap.of("callId", "e2", "number", "911"), it) }.await()
    assertEquals("emergency_number", r.code)
    assertTrue(tm.allOutgoingCalls.isEmpty())
    // the label and an ordinary number still go through
    assertTrue(Recorder().also { m.startOutgoingCall(com.facebook.react.bridge.JavaOnlyMap.of("callId", "e3", "number", "emergency"), it) }.await().resolved)
    assertEquals(1, tm.allOutgoingCalls.size)
  }

  @Test
  fun anExtensionThatLooksLikeAnEmergencyNumberIsRefusedOnlyWhenTheOsSaysSoAndOtherwisePlacedAsSip() {
    val tm = shadowOf(app.getSystemService(TelecomManager::class.java))
    // 110, 118, 119 are valid extensions (route() sends them to the gateway). Whether the OS calls one an emergency number varies (the OS's own
    // fallback list has them; a SIM's region replaces it), so the rule is: refused if and only if TelephonyManager.isEmergencyNumber says so.
    var placed = 0
    for (n in listOf("110", "118", "119", "205")) {
      if (com.photonind.vox.device.DeviceReader(app).isEmergencyNumber(n)) {
        assertThrows(TelecomController.EmergencyNumberRefused::class.java) { controller.startOutgoing(CallInfo("x$n", n, "")) }
      } else {
        assertTrue(controller.startOutgoing(CallInfo("x$n", n, "")))
        placed++
      }
    }
    assertTrue("an ordinary extension is placed", placed >= 1)
    assertEquals(placed, tm.allOutgoingCalls.size)
    // never as tel:, which Telecom would read as an emergency number
    assertTrue(tm.allOutgoingCalls.filter { it.address.schemeSpecificPart.startsWith("11") }.all { it.address.scheme == "sip" })
  }

  @Test
  fun theRingbackPlaysWhileAnOutgoingCallExistsAndStopsWhenItIsAnsweredOrOver() {
    val sinks = ArrayList<FakeSink>()
    controller.toneFactory = { FakeSink().also { sinks.add(it) } }
    controller.setRingback(true) // no call: nothing to ring back for
    assertTrue(sinks.isEmpty())
    assertTrue(controller.startOutgoing(CallInfo("r1", "202", "")))
    controller.setRingback(true)
    controller.setRingback(true) // idempotent
    assertEquals(1, sinks.size)
    assertTrue(controller.isRingbackOn())
    assertEquals(listOf("start"), sinks[0].log)
    val c = service.onCreateOutgoingConnection(controller.accountHandle(), request(CallInfo("r1", "202", ""))) as PhotonConnection
    controller.setActive("r1") // answered: the far end's own audio takes over
    assertFalse(controller.isRingbackOn())
    assertEquals(listOf("start", "stop", "release"), sinks[0].log)
    assertEquals(Connection.STATE_ACTIVE, c.state)
    // ringing again on another call, then the call ends without an answer (the last call going is the safety net that stops the tone)
    controller.endCall("r1", "local")
    assertTrue(controller.startOutgoing(CallInfo("r2", "203", "")))
    controller.setRingback(true)
    assertEquals(2, sinks.size)
    service.onCreateOutgoingConnection(controller.accountHandle(), request(CallInfo("r2", "203", "")))
    controller.endCall("r2", "local")
    assertFalse(controller.isRingbackOn())
    assertEquals(listOf("start", "stop", "release"), sinks[1].log)
    controller.setRingback(false) // already off: nothing
    assertEquals(2, sinks.size)
  }

  @Test
  fun theRingbackModuleMethodResolves() {
    TestSupport.javaOnlyPayloads()
    controller.toneFactory = { FakeSink() }
    val m = com.photonind.vox.modules.PVTelecomModule(TestSupport.reactContext())
    assertTrue(Recorder().also { m.setRingback(true, it) }.await().resolved)
    assertTrue(Recorder().also { m.setRingback(false, it) }.await().resolved)
  }

  @Test
  fun telecomRefusingTheConnectionTellsJsTheCallIsGone() {
    val info = CallInfo("c10", "210", "Ivy")
    controller.reportIncoming(info, fromPush = false)
    service.onCreateIncomingConnectionFailed(controller.accountHandle(), request(info))
    assertEquals(listOf("PVTelecom.disconnect"), names())
    assertNull(controller.registry.get("c10"))
    assertFalse(controller.registry.isKnown("c10"))
  }

  @Test
  fun aRequestWithoutACallIdIsRefused() {
    val c = service.onCreateIncomingConnection(controller.accountHandle(), ConnectionRequest(controller.accountHandle(), null, Bundle()))
    assertEquals(DisconnectCause.ERROR, c.disconnectCause.code)
    service.onCreateOutgoingConnectionFailed(controller.accountHandle(), null) // no call id: nothing to report
    assertTrue(events.isEmpty())
  }

  @Test
  fun theForegroundServiceStaysUntilTheLastCallAndStayConnectedAreBothOver() {
    ForegroundController.stayConnected(app, "PhotonVox", "Connected for calls")
    val started = shadowOf(app).nextStartedService
    assertEquals(PhotonForegroundService::class.java.name, started.component!!.className)
    assertEquals("Connected for calls", started.getStringExtra(PhotonForegroundService.EXTRA_TEXT))
    val info = CallInfo("f1", "1", "")
    controller.reportIncoming(info, fromPush = false)
    incoming(info)
    controller.endCall("f1", "local")
    assertNull("a call ending does not stop a service that stay-connected wants", shadowOf(app).nextStoppedService)
    ForegroundController.stopStaying(app)
    assertEquals(PhotonForegroundService::class.java.name, shadowOf(app).nextStoppedService.component!!.className)
  }

  @Test
  fun theForegroundServiceStartsForegroundWithTheRightTypes() {
    shadowOf(app).grantPermissions(android.Manifest.permission.RECORD_AUDIO)
    val service = Robolectric.buildService(
      PhotonForegroundService::class.java,
      Intent(app, PhotonForegroundService::class.java).setAction(PhotonForegroundService.ACTION_START)
        .putExtra(PhotonForegroundService.EXTRA_TITLE, "PhotonVox").putExtra(PhotonForegroundService.EXTRA_TEXT, "On a call"),
    ).create().startCommand(0, 1).get()
    assertNotNull(service)
    val n = shadowOf(service).lastForegroundNotification
    assertNotNull(n)
    assertEquals("On a call", n.extras.getCharSequence(android.app.Notification.EXTRA_TEXT).toString())
    assertEquals(4 or 128, service.foregroundServiceType) // phoneCall | microphone
    assertTrue(nm.getNotificationChannel(PhotonForegroundService.CHANNEL) != null)
  }

  @Test
  fun theForegroundServiceFallsBackWithoutTheMicrophoneGrant() {
    val service = Robolectric.buildService(PhotonForegroundService::class.java, Intent(app, PhotonForegroundService::class.java)).create().startCommand(0, 1).get()
    assertEquals(4, service.foregroundServiceType) // phoneCall only
    assertNotNull(shadowOf(service).lastForegroundNotification) // started with no extras: still foreground (the system requires it)
  }
}

/** A tone that only counts what it was asked to do. */
class FakeSink : ToneSink {
  val log = ArrayList<String>()
  override fun start() { log.add("start") }
  override fun stop() { log.add("stop") }
  override fun release() { log.add("release") }
}
