package com.photonind.vox

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.net.Uri
import android.telecom.ConnectionRequest
import com.photonind.vox.modules.EventHub
import com.photonind.vox.modules.PVTelecomModule
import com.photonind.vox.push.PushHandler
import com.photonind.vox.telecom.CallExtras
import com.photonind.vox.telecom.CallInfo
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.MissedCalls
import com.photonind.vox.telecom.PhotonConnection
import com.photonind.vox.telecom.PhotonConnectionService
import com.photonind.vox.telecom.TelecomController
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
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

/** What a call nobody took leaves on the phone (December audit, APP-12). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class MissedCallsTest {
  private val app get() = RuntimeEnvironment.getApplication()
  private val nm get() = app.getSystemService(NotificationManager::class.java)
  private lateinit var controller: TelecomController
  private lateinit var service: PhotonConnectionService
  private val ada = CallInfo("m1", "201", "Ada Park")

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    PushHandler.resetForTest()
    EventHub.reset()
    TestSupport.pair(app)
    controller = TelecomController.get(app)
    service = Robolectric.setupService(PhotonConnectionService::class.java)
  }

  private fun rings(info: CallInfo): PhotonConnection {
    controller.reportIncoming(info, fromPush = false)
    return telecom(info)
  }

  private fun telecom(info: CallInfo): PhotonConnection {
    val request = ConnectionRequest(controller.accountHandle(), Uri.fromParts("tel", info.number, null), CallExtras.toBundle(info))
    return (service.onCreateIncomingConnection(controller.accountHandle(), request) as PhotonConnection).also { it.onShowIncomingCallUi() }
  }

  private fun trace(id: String): Notification? = shadowOf(nm).getNotification(id, MissedCalls.ID)
  private fun Notification.title() = extras.getCharSequence(Notification.EXTRA_TITLE).toString()
  private fun Notification.words() = extras.getCharSequence(Notification.EXTRA_TEXT).toString()

  @Test
  fun aMissedCallLeavesAQuietNotificationThatOpensTheApp() {
    rings(ada)
    controller.endCall("m1", "missed")
    val n = trace("m1")!!
    assertEquals("Missed call from Ada Park", n.title())
    assertEquals("201", n.words())
    assertEquals(Notification.VISIBILITY_PRIVATE, n.visibility)
    assertNull(nm.getNotificationChannel(MissedCalls.CHANNEL).sound)
    assertEquals("com.photonind.vox.MainActivity", shadowOf(n.contentIntent).savedIntent.component!!.className)
    // a number without a name is said once
    rings(CallInfo("m2", "+15551234567", ""))
    controller.endCall("m2", "missed")
    assertEquals("Missed call from +15551234567", trace("m2")!!.title())
    assertEquals("PhotonVox", trace("m2")!!.words())
  }

  @Test
  fun onlyACallThatWasStillRingingHereIsMissed() {
    for (reason in listOf("local", "remote", "rejected", "answered_elsewhere", "error")) {
      rings(CallInfo(reason, "201", "Ada"))
      controller.endCall(reason, reason)
      assertNull(reason, trace(reason))
    }
    rings(CallInfo("up", "201", "Ada"))
    controller.setActive("up")
    controller.endCall("up", "missed") // a call that was answered is never missed, whatever the word
    assertNull(trace("up"))
    controller.endCall("nobody", "missed")
    assertNull(trace("nobody"))
  }

  @Test
  fun aCancelPushSaysWhatItKnows() {
    fun pushed(id: String, vararg cancel: Pair<String, String>) {
      PushHandler.onMessage(app, mapOf("t" to "call", "c" to id, "n" to "201", "name" to "Ada Park"))
      telecom(CallInfo(id, "201", "Ada Park"))
      PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to id, *cancel))
      assertEquals(0, controller.registry.size())
    }
    pushed("gone", "r" to "gone")
    assertEquals("Missed call from Ada Park", trace("gone")!!.title())
    pushed("answered", "r" to "answered")
    assertNull(trace("answered"))
    pushed("older") // an older gateway does not say: perhaps the desk phone took it
    assertEquals("Call from Ada Park", trace("older")!!.title())
    assertEquals("It is no longer ringing.", trace("older")!!.words())
    controller.endCall("older", "answered_elsewhere") // JS has heard from the gateway since
    assertNull(trace("older"))
    pushed("late")
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "late", "r" to "answered"))
    assertNull(trace("late"))
  }

  @Test
  fun aCancelThatBeatsItsCallLeavesTheTraceWithoutRinging() {
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "x1", "r" to "gone"))
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "x1", "n" to "201", "name" to "Ada"))
    PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "x2", "r" to "answered"))
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "x2", "n" to "201", "name" to "Ada"))
    assertEquals(0, controller.registry.size())
    assertEquals("Missed call from Ada", trace("x1")!!.title())
    assertNull(trace("x2"))
  }

  /** The app is up but its line rests (no "Stay connected"): JS connects for the push, and nothing rings before it has the call. */
  @Test
  fun aCallThatNeverGotToAnAppThatWasRunningLeavesATraceToo() {
    val js = Any()
    EventHub.attach(js) { _, _ -> }
    fun pushed(id: String) = PushHandler.onMessage(app, mapOf("t" to "call", "c" to id, "n" to "201", "name" to "Ada Park"))
    fun cancelled(id: String, vararg why: Pair<String, String>) = PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to id, *why))
    pushed("early") // the caller gave up while JS was connecting
    assertEquals(0, controller.registry.size())
    assertNull(trace("early"))
    cancelled("early", "r" to "gone")
    assertEquals("Missed call from Ada Park", trace("early")!!.title())
    controller.missedCalls.clear("early")
    controller.endCall("early", "missed") // JS gives up too, a little later: said once
    assertNull(trace("early"))
    pushed("offline") // JS never got a connection, and no cancel came
    controller.endCall("offline", "missed")
    assertEquals("Call from Ada Park", trace("offline")!!.title()) // perhaps the desk phone took it
    pushed("desk")
    cancelled("desk", "r" to "answered")
    controller.endCall("desk", "answered_elsewhere")
    assertNull(trace("desk"))
    pushed("rang") // JS got it and reported it: from here on the call's own rules
    rings(CallInfo("rang", "201", "Ada Park"))
    controller.endCall("rang", "rejected")
    controller.endCall("rang", "missed")
    assertNull(trace("rang"))
    EventHub.detach(js)
  }

  @Test
  fun aPushedCallNobodyClaimsIsMissedToo() {
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "u1", "n" to "201", "name" to "Ada"))
    telecom(CallInfo("u1", "201", "Ada"))
    ShadowLooper.idleMainLooper(TelecomController.UNCLAIMED_MS, TimeUnit.MILLISECONDS)
    assertEquals("Missed call from Ada", trace("u1")!!.title())
  }

  @Test
  fun lookingAtRecentsTakesThemAwayAndLeavesARingingCallAlone() {
    rings(ada)
    controller.endCall("m1", "missed")
    rings(CallInfo("m3", "202", "Ben"))
    assertTrue(Recorder().also { PVTelecomModule(TestSupport.reactContext()).clearMissedCalls(it) }.await().resolved)
    assertNull(trace("m1"))
    assertEquals(1, nm.activeNotifications.count { it.tag == "m3" })
  }
}
