package com.photonind.vox

import android.app.Application
import android.os.Bundle
import android.telecom.CallAudioState
import android.telecom.DisconnectCause
import android.telecom.TelecomManager
import com.photonind.vox.modules.EventHub
import com.photonind.vox.telecom.AudioRoutes
import com.photonind.vox.telecom.CallAddress
import com.photonind.vox.telecom.CallDisplay
import com.photonind.vox.telecom.CallExtras
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.CallRegistry
import com.photonind.vox.telecom.EndReasons
import com.photonind.vox.telecom.ForegroundPolicy
import com.photonind.vox.telecom.ForegroundTypes
import com.photonind.vox.telecom.PermissionPlan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The pure logic of PVTelecom, PVForeground and the event hub. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class TelecomLogicTest {
  @Test
  fun endReasonsMapToTelecomCauses() {
    assertEquals(DisconnectCause.LOCAL, EndReasons.cause("local"))
    assertEquals(DisconnectCause.REMOTE, EndReasons.cause("remote"))
    assertEquals(DisconnectCause.REJECTED, EndReasons.cause("rejected"))
    assertEquals(DisconnectCause.MISSED, EndReasons.cause("missed"))
    assertEquals(DisconnectCause.ANSWERED_ELSEWHERE, EndReasons.cause("answered_elsewhere"))
    assertEquals(DisconnectCause.ERROR, EndReasons.cause("error"))
    assertEquals(DisconnectCause.LOCAL, EndReasons.cause("something new"))
  }

  @Test
  fun audioRoutesMapBothWays() {
    assertEquals("earpiece", AudioRoutes.name(CallAudioState.ROUTE_EARPIECE))
    assertEquals("earpiece", AudioRoutes.name(CallAudioState.ROUTE_WIRED_HEADSET))
    assertEquals("speaker", AudioRoutes.name(CallAudioState.ROUTE_SPEAKER))
    assertEquals("bluetooth", AudioRoutes.name(CallAudioState.ROUTE_BLUETOOTH))
    assertEquals(CallAudioState.ROUTE_SPEAKER, AudioRoutes.mask("speaker"))
    assertEquals(CallAudioState.ROUTE_BLUETOOTH, AudioRoutes.mask("bluetooth"))
    assertEquals(CallAudioState.ROUTE_WIRED_OR_EARPIECE, AudioRoutes.mask("earpiece"))
    assertNull(AudioRoutes.mask("tin can"))
    val all = CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER or CallAudioState.ROUTE_BLUETOOTH
    assertEquals(listOf("earpiece", "speaker", "bluetooth"), AudioRoutes.available(all))
    assertEquals(listOf("earpiece", "speaker"), AudioRoutes.available(CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER))
    assertEquals(listOf("earpiece"), AudioRoutes.available(CallAudioState.ROUTE_WIRED_HEADSET)) // a wired headset is the earpiece
    assertTrue(AudioRoutes.isAvailable("speaker", all))
    assertFalse(AudioRoutes.isAvailable("bluetooth", CallAudioState.ROUTE_SPEAKER))
    assertEquals(mapOf("current" to "speaker", "available" to listOf("earpiece", "speaker")), AudioRoutes.payload(CallAudioState.ROUTE_SPEAKER, CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER))
  }

  @Test
  fun addressesNeverLetTelecomSeeAnEmergencyNumber() {
    assertEquals("tel" to "201", CallAddress.of("201"))
    assertEquals("tel" to "+15551234567", CallAddress.of(" +15551234567 "))
    assertEquals("sip" to "911@photonvox.invalid", CallAddress.of("911"))
    assertEquals("sip" to "933@photonvox.invalid", CallAddress.of("933"))
    assertEquals("sip" to "+112@photonvox.invalid", CallAddress.of("+112"))
    assertEquals("sip" to "5551234@photonvox.invalid", CallAddress.of("5551234", osSaysEmergency = true))
    assertEquals("sip" to "anonymous@photonvox.invalid", CallAddress.of(""))
    assertEquals("sip" to "Ada_Park@photonvox.invalid", CallAddress.of("Ada Park"))
    assertEquals("sip" to "x_y@photonvox.invalid", CallAddress.of("x/y"))
    assertEquals(64 + "@photonvox.invalid".length, CallAddress.of("1".repeat(200), osSaysEmergency = true).second.length)
  }

  @Test
  fun onlyWhatTheOsSaysAndNineOneOneNineThreeThreeAreRefusedNotExtensionsThatLookLikeEmergencyNumbers() {
    for (n in listOf("911", " 911 ", "+911", "933")) assertTrue(n, CallAddress.refusesPlaceCall(n, osSaysEmergency = false))
    for (n in listOf("110", "118", "119", "08", "999", "000", "112", "201")) assertFalse(n, CallAddress.refusesPlaceCall(n, osSaysEmergency = false))
    for (n in listOf("112", "110", "999")) assertTrue(n, CallAddress.refusesPlaceCall(n, osSaysEmergency = true))
    assertFalse(CallAddress.refusesPlaceCall(CallAddress.EMERGENCY_LABEL, osSaysEmergency = true))
  }

  @Test
  fun aCallToAnExtensionThatTheOsAlsoCallsAnEmergencyNumberIsGivenTelecomALabelWithNoDigit() {
    // The app's route() decided (the extension is in the user's directory, docs/A1-PLAN.md section 11.6); Telecom is told the label, not 112.
    val (scheme, part) = CallAddress.of(CallAddress.EXTENSION_LABEL)
    assertEquals("sip", scheme)
    assertEquals("extension@photonvox.invalid", part)
    assertTrue("no digit for Telecom to read as an emergency number", part.none { it.isDigit() })
    assertEquals(part, CallAddress.of(" extension ", osSaysEmergency = true).second)
    // the label is never refused, whatever the OS says about it; the digits are, wherever the OS says they are an emergency number
    assertFalse(CallAddress.refusesPlaceCall(CallAddress.EXTENSION_LABEL, osSaysEmergency = true))
    assertFalse(CallAddress.refusesPlaceCall(" extension ", osSaysEmergency = false))
    for (n in listOf("112", "110", "999", "000", "08")) assertTrue(n, CallAddress.refusesPlaceCall(n, osSaysEmergency = true))
    // and 911 and 933 are never relabelled: no spelling of them gets the label's pass
    for (n in listOf("911", "933", "+911", " 933 ")) assertTrue(n, CallAddress.refusesPlaceCall(n, osSaysEmergency = false))
    assertEquals("sip" to "911@photonvox.invalid", CallAddress.of("911"))
  }

  @Test
  fun displayTextFallsBackFromNameToNumberToUnknown() {
    assertEquals("Ada Park", CallDisplay.title(CallInfo("c", "201", "Ada Park")))
    assertEquals("201", CallDisplay.title(CallInfo("c", "201", " ")))
    assertEquals("Unknown caller", CallDisplay.title(CallInfo("c", "", "")))
    assertEquals("201, incoming PhotonVox call", CallDisplay.text(CallInfo("c", "201", "Ada Park")))
    assertEquals("Incoming PhotonVox call", CallDisplay.text(CallInfo("c", "201", "")))
  }

  @Test
  fun foregroundTypesFallBackFromMicrophoneToPhoneCall() {
    assertEquals(listOf(0), ForegroundTypes.attempts(26, true))
    assertEquals(listOf(0), ForegroundTypes.attempts(28, true))
    assertEquals(listOf(4), ForegroundTypes.attempts(29, true))
    assertEquals(listOf(4 or 128, 4), ForegroundTypes.attempts(34, true))
    assertEquals(listOf(4), ForegroundTypes.attempts(34, false)) // no RECORD_AUDIO: Android 14 would throw for the microphone type
    assertEquals(listOf(4 or 128, 4), ForegroundTypes.attempts(36, true))
  }

  @Test
  fun foregroundPolicyKeepsTheServiceWhileACallOrStayConnectedWantsIt() {
    val p = ForegroundPolicy()
    assertFalse(p.wanted())
    assertEquals(ForegroundPolicy.Step.START, p.callStarted())
    assertEquals(ForegroundPolicy.Step.START, p.callStarted())
    assertEquals(ForegroundPolicy.Step.NONE, p.callEnded())
    assertEquals(ForegroundPolicy.Step.STOP, p.callEnded())
    p.callEnded() // an extra end never takes the count below zero
    assertEquals(ForegroundPolicy.Step.START, p.stayConnected(true))
    p.callStarted()
    assertEquals(ForegroundPolicy.Step.NONE, p.callEnded()) // stay-connected still wants it
    assertEquals(ForegroundPolicy.Step.STOP, p.stayConnected(false))
    p.callStarted()
    assertEquals(ForegroundPolicy.Step.NONE, p.stayConnected(false)) // a call is still up
    assertEquals(ForegroundPolicy.Step.STOP, p.callEnded())
    assertFalse(p.wanted())
  }

  @Test
  fun permissionPlanAsksOnlyForWhatIsMissingAndForNotificationsOnlyOn33Plus() {
    assertEquals(emptyList<String>(), PermissionPlan.toRequest(35, true, true, true))
    assertEquals(listOf(PermissionPlan.RECORD_AUDIO, PermissionPlan.POST_NOTIFICATIONS, PermissionPlan.READ_PHONE_STATE), PermissionPlan.toRequest(35, false, false, false))
    assertEquals(listOf(PermissionPlan.RECORD_AUDIO, PermissionPlan.READ_PHONE_STATE), PermissionPlan.toRequest(31, false, false, false))
    assertEquals(listOf(PermissionPlan.POST_NOTIFICATIONS), PermissionPlan.toRequest(33, true, false, true))
    assertEquals("granted", PermissionPlan.state(true))
    assertEquals("denied", PermissionPlan.state(false))
  }

  @Test
  fun theRegistryHoldsOperationsUntilTheConnectionExists() {
    val reg = CallRegistry<StringBuilder>()
    val info = CallInfo("c1", "201", "Ada")
    assertFalse(reg.withCall("c1") { })
    assertTrue(reg.markPending(info))
    assertFalse(reg.markPending(info)) // the same call reported twice is one call
    assertTrue(reg.isKnown("c1"))
    val sb = StringBuilder()
    assertTrue(reg.withCall("c1") { it.append("a") })
    assertTrue(reg.withCall("c1") { it.append("b") })
    assertNull(reg.get("c1"))
    reg.attach("c1", sb)
    assertEquals("ab", sb.toString()) // ran in order, at attach
    assertTrue(reg.withCall("c1") { it.append("c") })
    assertEquals("abc", sb.toString())
    assertFalse(reg.markPending(info))
    assertEquals(sb, reg.primary())
    assertEquals(listOf("c1"), reg.ids())
    assertTrue(reg.remove("c1"))
    assertFalse(reg.remove("c1"))
    assertEquals(0, reg.size())
    assertNull(reg.primary())
  }

  @Test
  fun callExtrasRoundTripThroughTelecomsBundles() {
    val info = CallInfo("c9", "+15551234567", "Ada Park")
    assertEquals(info, CallExtras.read(CallExtras.toBundle(info)))
    val nestedIn = Bundle().apply { putBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS, CallExtras.toBundle(info)) }
    assertEquals(info, CallExtras.read(nestedIn))
    val nestedOut = Bundle().apply { putBundle(TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS, CallExtras.toBundle(info)) }
    assertEquals(info, CallExtras.read(nestedOut))
    assertNull(CallExtras.read(Bundle()))
    assertNull(CallExtras.read(null))
    assertNull(CallExtras.read(Bundle().apply { putString("pv.callId", "") }))
  }

  // --- the event hub -----------------------------------------------------------------------------------------------------------

  private class Capture : EventHub.Sink {
    val got = ArrayList<Pair<String, Map<String, Any?>>>()
    override fun deliver(name: String, payload: Map<String, Any?>) { got.add(name to payload) }
  }

  @Test
  fun theHubHoldsEventsUntilJsSubscribesToThatName() {
    EventHub.reset()
    var now = 1_000L
    EventHub.clock = { now }
    EventHub.emit("PVTelecom.answer", mapOf("callId" to "c1")) // no JS at all
    assertFalse(EventHub.hasJs())
    val owner = Any()
    val sink = Capture()
    EventHub.attach(owner, sink)
    assertTrue(EventHub.hasJs())
    EventHub.emit("PVTelecom.reject", mapOf("callId" to "c2")) // JS is up but has not subscribed to reject
    assertEquals(0, sink.got.size)
    EventHub.listenerAdded("PVTelecom.answer")
    assertEquals(listOf("PVTelecom.answer" to mapOf<String, Any?>("callId" to "c1")), sink.got)
    EventHub.emit("PVTelecom.answer", mapOf("callId" to "c3")) // live now
    assertEquals(2, sink.got.size)
    EventHub.listenerAdded("PVTelecom.reject")
    assertEquals(3, sink.got.size)
    assertEquals("c2", sink.got[2].second["callId"])
    EventHub.detach(owner)
    assertFalse(EventHub.hasJs())
    EventHub.reset()
    EventHub.clock = System::currentTimeMillis
  }

  @Test
  fun heldEventsExpireAndTheQueueIsBounded() {
    EventHub.reset()
    var now = 0L
    EventHub.clock = { now }
    EventHub.emit("PVPush.message", mapOf("n" to 0))
    now = EventHub.MAX_AGE_MS + 1
    for (i in 1..(EventHub.MAX_HELD + 10)) EventHub.emit("PVPush.message", mapOf("n" to i))
    val sink = Capture()
    EventHub.attach(Any(), sink)
    EventHub.listenerAdded("PVPush.message")
    assertEquals(EventHub.MAX_HELD, sink.got.size) // the stale one is gone and only the newest 32 remain
    assertEquals(10 + 1, sink.got.first().second["n"])
    assertEquals(EventHub.MAX_HELD + 10, sink.got.last().second["n"])
    EventHub.reset()
    EventHub.clock = System::currentTimeMillis
  }

  @Test
  fun socketEventsAreNeverHeld() {
    EventHub.reset()
    EventHub.emit("PVSocket.open", mapOf("socketId" to 1), hold = false) // nobody there: dropped
    val sink = Capture()
    EventHub.attach(Any(), sink)
    EventHub.listenerAdded("PVSocket.open")
    assertEquals(0, sink.got.size)
    EventHub.emit("PVSocket.message", mapOf("socketId" to 1), hold = false) // delivered at once, subscribed or not
    assertEquals(1, sink.got.size)
    EventHub.reset()
  }

  @Test
  fun aNewOwnerStartsWithNoSubscriptionsAndOnlyTheOwnerCanDetach() {
    EventHub.reset()
    val a = Any()
    val b = Any()
    EventHub.attach(a, Capture())
    EventHub.listenerAdded("X.y")
    val sinkB = Capture()
    EventHub.attach(b, sinkB) // JS reloaded: the new instance has not subscribed yet
    EventHub.emit("X.y", mapOf("v" to 1))
    assertEquals(0, sinkB.got.size)
    EventHub.detach(a) // the old instance's late invalidate must not unplug the new one
    assertTrue(EventHub.hasJs())
    EventHub.listenerAdded("X.y")
    assertEquals(1, sinkB.got.size)
    EventHub.reset()
  }
}
