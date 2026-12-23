package com.photonind.vox

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import com.photonind.vox.push.PhotonHeadlessService
import com.photonind.vox.secure.Pairing
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.PhotonForegroundService
import com.photonind.vox.telecom.RestartReceiver
import com.photonind.vox.telecom.StayConnected
import com.photonind.vox.telecom.TelecomController
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

/** "Stay connected" after the process ended (December audit, APP-6), with Android's part played by the test. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class StayConnectedTest {
  private val app get() = RuntimeEnvironment.getApplication()
  private val nm get() = app.getSystemService(NotificationManager::class.java)
  private val reminder get() = shadowOf(nm).getNotification(StayConnected.NOTIFICATION_ID)

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    TestSupport.pair(app)
  }

  /** The person turned it on in the app; then the process ended. */
  private fun wasOnThenKilled() {
    ForegroundController.stayConnected(app, "PhotonVox is connected", "Calls to your line ring on this phone.")
    services()
    ForegroundController.resetForTest()
  }

  private fun services(): List<Intent> = generateSequence { shadowOf(app).nextStartedService }.toList()
  private fun names(): List<String> = services().map { it.component!!.className.substringAfterLast('.') }
  private fun receive(action: String) = RestartReceiver().onReceive(app, Intent(action))

  @Test
  fun anUpdateOfTheAppStartsTheServiceAgainAndTheServiceBootsJs() {
    wasOnThenKilled()
    receive(Intent.ACTION_MY_PACKAGE_REPLACED)
    val i = services().single()
    assertEquals(PhotonForegroundService::class.java.name, i.component!!.className)
    assertEquals("Calls to your line ring on this phone.", i.getStringExtra(PhotonForegroundService.EXTRA_TEXT))
    assertTrue(ForegroundController.isStaying())
    val result = Robolectric.buildService(PhotonForegroundService::class.java, i).create().get().onStartCommand(i, 0, 1)
    assertEquals(Service.START_STICKY, result)
    val js = services().single()
    assertEquals(PhotonHeadlessService::class.java.name, js.component!!.className)
    assertEquals(PhotonHeadlessService.ACTION_STAY, js.action)
    assertNull(reminder)
  }

  /** Android 15 lets no phoneCall service start from BOOT_COMPLETED: the person is asked instead of being left to believe that the phone rings. */
  @Test
  fun aRestartOfThePhoneAsksThePersonToOpenTheAppWhereAndroidWontLetItStart() {
    wasOnThenKilled()
    receive(Intent.ACTION_BOOT_COMPLETED)
    assertEquals(emptyList<String>(), names())
    assertNotNull(reminder)
    assertEquals("PhotonVox isn't connected", reminder.extras.getCharSequence(Notification.EXTRA_TITLE).toString())
    // opening the app starts the service (the hub does), and the reminder goes
    ForegroundController.stayConnected(app, "t", "x")
    assertNull(reminder)
  }

  @Test
  fun beforeAndroid15ARestartOfThePhoneStartsItAgain() {
    wasOnThenKilled()
    StayConnected.afterRestart(app, Intent.ACTION_BOOT_COMPLETED, 34)
    assertEquals(listOf("PhotonForegroundService"), names())
    assertNull(reminder)
    assertTrue(StayConnected.mayStartAfter(Intent.ACTION_MY_PACKAGE_REPLACED, 37))
    assertFalse(StayConnected.mayStartAfter(Intent.ACTION_BOOT_COMPLETED, 35))
  }

  @Test
  fun nothingHappensWhenItIsOffOrThePhoneIsSignedOut() {
    for (action in listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)) receive(action)
    assertEquals(emptyList<String>(), names())
    wasOnThenKilled()
    ForegroundController.stopStaying(app) // switched off, or signed out
    services()
    for (action in listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED, "android.intent.action.VIEW")) receive(action)
    assertEquals(emptyList<String>(), names())
    wasOnThenKilled()
    app.getSharedPreferences(Pairing.PREFS, Context.MODE_PRIVATE).edit().clear().commit()
    receive(Intent.ACTION_MY_PACKAGE_REPLACED)
    assertEquals(emptyList<String>(), names())
    assertNull(reminder)
  }

  /** Android ended the process for memory and starts the sticky service again, with no intent. */
  @Test
  fun aServiceAndroidStartsAgainBootsJsAndKeepsItsWords() {
    wasOnThenKilled()
    val service = Robolectric.buildService(PhotonForegroundService::class.java).create().get()
    assertEquals(Service.START_STICKY, service.onStartCommand(null, 0, 1))
    assertTrue(ForegroundController.isStaying())
    assertEquals("Calls to your line ring on this phone.", shadowOf(service).lastForegroundNotification.extras.getCharSequence(Notification.EXTRA_TEXT).toString())
    assertEquals(listOf("PhotonHeadlessService"), names())
  }

  /** JS asks for the service once more when it is up. In the background Android may refuse that, which must not end the one that runs. */
  @Test
  fun aRefusedSecondStartLeavesTheRunningServiceAlone() {
    wasOnThenKilled()
    receive(Intent.ACTION_MY_PACKAGE_REPLACED)
    services()
    var stopped = false
    val refuses = object : android.content.ContextWrapper(app) {
      override fun startForegroundService(service: Intent) = throw IllegalStateException("ForegroundServiceStartNotAllowedException")
      override fun stopService(name: Intent): Boolean { stopped = true; return true }
    }
    assertTrue(runCatching { ForegroundController.stayConnected(refuses, "t", "x") }.isFailure)
    assertTrue(ForegroundController.isStaying())
    assertFalse(stopped)
    ForegroundController.resetForTest() // and one that never ran is not said to run
    assertTrue(runCatching { ForegroundController.stayConnected(refuses, "t", "x") }.isFailure)
    assertFalse(ForegroundController.isStaying())
  }

  @Test
  fun aServiceNobodyWantsAnyMoreStopsAtOnce() {
    val service = Robolectric.buildService(PhotonForegroundService::class.java).create().get()
    assertEquals(Service.START_NOT_STICKY, service.onStartCommand(null, 0, 1))
    assertTrue(shadowOf(service).isStoppedBySelf)
    assertNull(shadowOf(service).lastForegroundNotification)
    assertEquals(emptyList<String>(), names())
  }

  class RefusedService : PhotonForegroundService() {
    override fun enterForeground(types: Int, n: Notification) = throw IllegalStateException("ForegroundServiceStartNotAllowedException")
  }

  @Test
  fun aServiceTheSystemRefusesSaysSo() {
    wasOnThenKilled()
    val service = Robolectric.buildService(RefusedService::class.java).create().get()
    assertEquals(Service.START_NOT_STICKY, service.onStartCommand(null, 0, 1))
    assertFalse(ForegroundController.isStaying())
    assertNotNull(reminder)
    assertEquals(emptyList<String>(), names()) // no JS that would show "connected"
  }

  /** A call keeps the service up too, but a call is over when its process is: nothing to start again. */
  @Test
  fun aServiceOnlyACallWantedIsNotSticky() {
    ForegroundController.callStarted(app)
    val i = services().single()
    val service = Robolectric.buildService(PhotonForegroundService::class.java, i).create().get()
    assertEquals(Service.START_NOT_STICKY, service.onStartCommand(i, 0, 1))
    assertEquals(emptyList<String>(), names())
  }
}
