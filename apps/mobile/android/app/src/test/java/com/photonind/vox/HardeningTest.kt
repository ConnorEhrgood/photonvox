package com.photonind.vox

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.DisconnectCause
import com.photonind.vox.modules.EventHub
import com.photonind.vox.push.PushHandler
import com.photonind.vox.push.PushPayload
import com.photonind.vox.telecom.CallActionReceiver
import com.photonind.vox.telecom.CallExtras
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.IncomingCallNotifier
import com.photonind.vox.telecom.MissedCalls
import com.photonind.vox.telecom.LockScreenPolicy
import com.photonind.vox.telecom.PhotonConnection
import com.photonind.vox.telecom.PhotonConnectionService
import com.photonind.vox.telecom.PhotonForegroundService
import com.photonind.vox.telecom.TelecomController
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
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

/**
 * Review fixes for lane N: the gateway's real push shapes and the cancel push, an answered call JS never takes, a ringing notification a
 * dead process left, a forged Answer intent, colliding PendingIntents, a foreground service the system refuses, the lock screen.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class HardeningTest {
  private val app get() = RuntimeEnvironment.getApplication()
  private val nm get() = app.getSystemService(NotificationManager::class.java)
  private val events = ArrayList<Pair<String, Map<String, Any?>>>()
  private lateinit var controller: TelecomController
  private lateinit var service: PhotonConnectionService

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    PushHandler.resetForTest()
    EventHub.reset()
    TestSupport.pair(app) // an unpaired phone ignores every push
    controller = TelecomController.get(app)
    service = Robolectric.setupService(PhotonConnectionService::class.java)
  }

  /** JS is running and listening to PVTelecom (push then leaves the call to it, and events are recorded). */
  private fun js() {
    EventHub.attach(this) { name, payload -> events.add(name to payload) }
    for (n in listOf("answer", "reject", "disconnect")) EventHub.listenerAdded("PVTelecom.$n")
  }

  /** What Telecom does after addNewIncomingCall. */
  private fun incoming(info: CallInfo): PhotonConnection {
    val req = ConnectionRequest(controller.accountHandle(), Uri.fromParts("tel", info.number, null), CallExtras.toBundle(info))
    val c = service.onCreateIncomingConnection(controller.accountHandle(), req) as PhotonConnection
    c.onShowIncomingCallUi()
    return c
  }

  private fun actionIntent(n: Notification, what: String): Intent =
    n.actions.map { shadowOf(it.actionIntent).savedIntent }.first { it.getStringExtra(IncomingCallNotifier.EXTRA_ACTION) == what || it.action == what }

  // --- push shapes -------------------------------------------------------------------------------------------------------------

  @Test
  fun theGatewaysCallAndCancelDataAreParsed() {
    // gateway/internal/push: Call.Data() = {t, c, n, name when set}, CancelData() = {t, c}
    val call = mapOf("t" to "call", "c" to "abc", "n" to "+15551234567", "name" to "Ada")
    assertEquals(CallInfo("abc", "+15551234567", "Ada"), PushPayload.parse(call))
    assertEquals(CallInfo("abc", "+15551234567", ""), PushPayload.parse(mapOf("t" to "call", "c" to "abc", "n" to "+15551234567")))
    assertNull("a cancel is not a call", PushPayload.parse(mapOf("t" to "cancel", "c" to "abc")))
    assertEquals("abc", PushPayload.parseCancel(mapOf("t" to "cancel", "c" to "abc")))
    assertNull(PushPayload.parseCancel(call))
    assertNull(PushPayload.parseCancel(mapOf("t" to "cancel")))
    assertNull(PushPayload.parseCancel(mapOf("t" to "cancel", "c" to "bad id")))
  }

  @Test
  fun aGatewayCallPushRingsAndItsCancelPushEndsTheRingingCall() {
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "g1", "n" to "+15550001", "name" to "Ada"))
    assertTrue(controller.registry.isKnown("g1"))
    val c = incoming(CallInfo("g1", "+15550001", "Ada"))
    assertEquals(1, shadowOf(nm).allNotifications.size)

    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g1"))
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.REMOTE, c.disconnectCause.code)
    assertNull(controller.registry.get("g1"))
    assertEquals("nothing rings any more, only the trace of the call is left", listOf(MissedCalls.CHANNEL), shadowOf(nm).allNotifications.map { it.channelId })
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g1")) // again, and for a call nobody knows: nothing
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "nobody"))
  }

  @Test
  fun aCancelPushEndsTheRingingCallEvenWhileJsRuns() {
    js() // the socket may be down although JS is up: that is why a push was sent
    controller.reportIncoming(CallInfo("g5", "1", ""), fromPush = false)
    val c = incoming(CallInfo("g5", "1", ""))
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g5"))
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
  }

  @Test
  fun aCancelPushDoesNotCutOffACallTheUserAlreadyAnswered() {
    controller.reportIncoming(CallInfo("g2", "1", ""), fromPush = true)
    val c = incoming(CallInfo("g2", "1", ""))
    c.onAnswer() // answered on the lock screen; JS has not set it active yet
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g2"))
    assertEquals(Connection.STATE_RINGING, c.state)
    controller.setActive("g2")
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g2"))
    assertEquals("an active call is the engine's to end", Connection.STATE_ACTIVE, c.state)
  }

  @Test
  fun aCancelThatBeatsItsCallPushLeavesNothingRinging() {
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "g3"))
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "g3", "n" to "1"))
    assertFalse(controller.registry.isKnown("g3"))
    // another call is not affected, and the memory expires
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "g4", "n" to "1"))
    assertTrue(controller.registry.isKnown("g4"))
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "g3", "n" to "1"), now = System.currentTimeMillis() + 121_000)
    assertTrue(controller.registry.isKnown("g3"))
  }

  // --- an answered call JS never takes ----------------------------------------------------------------------------------------

  @Test
  fun anAnsweredCallJsNeverTakesIsEndedAsAnError() {
    js()
    controller.reportIncoming(CallInfo("a1", "1", ""), fromPush = true)
    val c = incoming(CallInfo("a1", "1", ""))
    c.onAnswer()
    ShadowLooper.idleMainLooper(TelecomController.UNCLAIMED_MS + 1, TimeUnit.MILLISECONDS) // the unclaimed timer no longer applies
    assertEquals(Connection.STATE_DISCONNECTED, c.state)
    assertEquals(DisconnectCause.ERROR, c.disconnectCause.code)
    assertEquals(listOf("PVTelecom.answer", "PVTelecom.disconnect"), events.map { it.first })
    assertNull(controller.registry.get("a1"))
    assertEquals(0, shadowOf(nm).allNotifications.size)
  }

  @Test
  fun anAnsweredCallJsTakesOrEndsIsLeftAlone() {
    js()
    controller.reportIncoming(CallInfo("a2", "1", ""), fromPush = false)
    val taken = incoming(CallInfo("a2", "1", ""))
    taken.onAnswer()
    ShadowLooper.idleMainLooper(TelecomController.ANSWERED_CLAIM_MS - 1000, TimeUnit.MILLISECONDS)
    assertEquals(Connection.STATE_RINGING, taken.state) // still within the window
    controller.setActive("a2")
    ShadowLooper.idleMainLooper(5000, TimeUnit.MILLISECONDS)
    assertEquals(Connection.STATE_ACTIVE, taken.state)

    controller.reportIncoming(CallInfo("a3", "2", ""), fromPush = false)
    val ended = incoming(CallInfo("a3", "2", ""))
    ended.onAnswer()
    controller.endCall("a3", "local")
    ShadowLooper.idleMainLooper(TelecomController.ANSWERED_CLAIM_MS + 1, TimeUnit.MILLISECONDS)
    assertEquals(listOf("PVTelecom.answer", "PVTelecom.answer"), events.map { it.first })
  }

  // --- the notification --------------------------------------------------------------------------------------------------------

  @Test
  fun aRingingNotificationLeftByADeadProcessIsCancelledAtStartAndByAnyAction() {
    js()
    controller.reportIncoming(CallInfo("s1", "1", ""), fromPush = false)
    incoming(CallInfo("s1", "1", ""))
    assertEquals(1, shadowOf(nm).allNotifications.size)

    // the process dies and starts again: no registry, but the system still shows the notification
    TelecomController.resetForTest()
    val fresh = TelecomController.get(app)
    assertEquals("a new process cancels what it does not know", 0, shadowOf(nm).allNotifications.size)

    // one that slips through (posted by an older instance later) goes with Decline and with Answer
    IncomingCallNotifier(app).show(CallInfo("s2", "1", ""))
    assertEquals(1, shadowOf(nm).allNotifications.size)
    CallActionReceiver().onReceive(app, Intent(app, CallActionReceiver::class.java).setAction(IncomingCallNotifier.ACTION_DECLINE).putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "s2"))
    assertEquals(0, shadowOf(nm).allNotifications.size)
    IncomingCallNotifier(app).show(CallInfo("s3", "1", ""))
    fresh.userAnswer("s3")
    assertEquals(0, shadowOf(nm).allNotifications.size)
    assertTrue("nothing was emitted for calls this process never had", events.isEmpty())
  }

  @Test
  fun theRingingNotificationTimesOutOnItsOwn() {
    controller.reportIncoming(CallInfo("t1", "1", ""), fromPush = false)
    incoming(CallInfo("t1", "1", ""))
    assertEquals(IncomingCallNotifier.TIMEOUT_MS, shadowOf(nm).allNotifications[0].timeoutAfter)
  }

  @Test
  fun anAnswerIntentWithoutTheNotificationsTokenAnswersNothing() {
    js()
    controller.reportIncoming(CallInfo("f1", "1", ""), fromPush = false)
    val c = incoming(CallInfo("f1", "1", ""))
    val forged = Intent().putExtra(IncomingCallNotifier.EXTRA_ACTION, IncomingCallNotifier.ACTION_ANSWER).putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "f1")
    controller.handleIntent(forged)
    controller.handleIntent(IncomingCallNotifier.answerIntent(app, "f1", "guess"))
    controller.handleIntent(IncomingCallNotifier.answerIntent(app, "f1", ""))
    assertTrue(events.isEmpty())
    assertEquals(Connection.STATE_RINGING, c.state)

    val real = actionIntent(shadowOf(nm).allNotifications[0], IncomingCallNotifier.ACTION_ANSWER)
    assertNotNull(real.getStringExtra(IncomingCallNotifier.EXTRA_TOKEN))
    controller.handleIntent(real)
    assertEquals(listOf("PVTelecom.answer"), events.map { it.first })
    controller.handleIntent(real) // consumed
    assertEquals(1, events.size)
  }

  @Test
  fun aTokenBelongsToItsCallAndGoesWhenTheCallDoes() {
    js()
    controller.reportIncoming(CallInfo("k1", "1", ""), fromPush = false)
    incoming(CallInfo("k1", "1", ""))
    controller.reportIncoming(CallInfo("k2", "2", ""), fromPush = false)
    incoming(CallInfo("k2", "2", ""))
    val tokens = shadowOf(nm).allNotifications.map { actionIntent(it, IncomingCallNotifier.ACTION_ANSWER) }
    val t1 = tokens.first { it.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID) == "k1" }
    val t2 = tokens.first { it.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID) == "k2" }
    assertNotEquals(t1.getStringExtra(IncomingCallNotifier.EXTRA_TOKEN), t2.getStringExtra(IncomingCallNotifier.EXTRA_TOKEN))
    // k2's token does not answer k1
    controller.handleIntent(Intent().putExtra(IncomingCallNotifier.EXTRA_ACTION, "answer").putExtra(IncomingCallNotifier.EXTRA_CALL_ID, "k1")
      .putExtra(IncomingCallNotifier.EXTRA_TOKEN, t2.getStringExtra(IncomingCallNotifier.EXTRA_TOKEN)))
    assertTrue(events.isEmpty())
    controller.endCall("k1", "remote")
    controller.handleIntent(t1) // the call is over, its token is too
    assertTrue(events.isEmpty())
  }

  @Test
  fun consecutiveCallIdsDoNotShareOrOverwriteEachOthersPendingIntents() {
    // "c1".hashCode() + 1 == "c2".hashCode(): with hash-based request codes, c2's open intent replaced c1's Answer extras
    assertEquals("c1".hashCode() + 1, "c2".hashCode())
    for (id in listOf("c1", "c2", "call-10", "call-11")) {
      controller.reportIncoming(CallInfo(id, "1", ""), fromPush = false)
      incoming(CallInfo(id, "1", ""))
    }
    val all = shadowOf(nm).allNotifications
    assertEquals(4, all.size)
    for (n in all) {
      val answer = actionIntent(n, IncomingCallNotifier.ACTION_ANSWER)
      val id = answer.getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID)
      assertTrue("each Answer still answers its own call, got $id", id in listOf("c1", "c2", "call-10", "call-11"))
    }
    assertEquals(setOf("c1", "c2", "call-10", "call-11"), all.map { actionIntent(it, IncomingCallNotifier.ACTION_ANSWER).getStringExtra(IncomingCallNotifier.EXTRA_CALL_ID) }.toSet())
    val codes = all.flatMap { n -> n.actions.map { shadowOf(it.actionIntent).requestCode } + shadowOf(n.contentIntent).requestCode }
    assertEquals("no request code is used twice", codes.size, codes.toSet().size)
  }

  // --- the foreground service the system refuses -------------------------------------------------------------------------------

  /** A system that accepts no foreground type at all (or only those in `ok`). */
  class RefusingService : PhotonForegroundService() {
    val tried = ArrayList<Int>()
    override fun enterForeground(types: Int, n: Notification) {
      tried.add(types)
      throw SecurityException("refused $types")
    }
  }

  @Test
  fun aForegroundServiceTheSystemRefusesTriesTheManifestTypesThenGivesUpAndReleasesStayConnected() {
    ForegroundController.stayConnected(app, "PhotonVox", "Connected for calls")
    generateSequence { shadowOf(app).nextStartedService }.toList()
    val svc = Robolectric.buildService(RefusingService::class.java, Intent(app, RefusingService::class.java)).create().startCommand(0, 1).get()
    assertEquals("phoneCall, then the manifest's own types", listOf(4, 0), svc.tried)
    assertTrue("a service that cannot be foreground stops itself", shadowOf(svc).isStoppedBySelf)
    ForegroundController.refresh(app)
    assertNull("stay-connected was released: nothing asks for the service again", shadowOf(app).nextStartedService)
  }

  /** A system that refuses every explicit type but takes the manifest's own. */
  class ManifestOnlyService : PhotonForegroundService() {
    val tried = ArrayList<Int>()
    override fun enterForeground(types: Int, n: Notification) {
      tried.add(types)
      if (types != 0) throw SecurityException("refused $types")
      super.enterForeground(types, n)
    }
  }

  @Test
  fun aSystemThatOnlyAcceptsTheManifestTypesStillGetsAForegroundService() {
    val svc = Robolectric.buildService(ManifestOnlyService::class.java, Intent(app, ManifestOnlyService::class.java)).create().startCommand(0, 1).get()
    assertEquals(listOf(4, 0), svc.tried)
    assertFalse(shadowOf(svc).isStoppedBySelf)
    assertNotNull(shadowOf(svc).lastForegroundNotification)
  }

  // --- the lock screen ---------------------------------------------------------------------------------------------------------

  @Test
  fun theAppShowsOverTheLockScreenOnlyWhileACallExists() {
    js()
    assertFalse(LockScreenPolicy.showOverLockScreen(0))
    assertTrue(LockScreenPolicy.showOverLockScreen(1))
    var changes = 0
    controller.onCallsChanged = { changes++ }
    assertEquals(0, controller.callCount())
    controller.reportIncoming(CallInfo("l1", "1", ""), fromPush = false)
    assertEquals(1, controller.callCount())
    assertEquals(1, changes)
    incoming(CallInfo("l1", "1", ""))
    controller.endCall("l1", "local")
    assertEquals(0, controller.callCount())
    assertEquals(2, changes)
  }
}
