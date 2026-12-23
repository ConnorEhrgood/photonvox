package com.photonind.vox

import android.app.ActivityManager
import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Intent
import android.provider.Settings
import com.facebook.react.bridge.JavaOnlyMap
import com.photonind.vox.modules.PVTelecomModule
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.IncomingCallNotifier
import com.photonind.vox.telecom.RingState
import com.photonind.vox.telecom.TelecomController
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** Whether this phone can ring (December audit, APP-5), read from the phone's own settings. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class RingStateTest {
  private val app get() = RuntimeEnvironment.getApplication()
  private val nm get() = app.getSystemService(NotificationManager::class.java)

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
  }

  private fun read(): Map<String, Any?> = (Recorder().also { PVTelecomModule(TestSupport.reactContext()).getRingState(it) }.await().value as JavaOnlyMap).toHashMap()

  @Test
  fun aPhoneWithEverythingOnCanRing() {
    shadowOf(nm).setNotificationsEnabled(true)
    val s = read()
    assertEquals(setOf("notifications", "channel", "fullScreenIntent", "background", "stayConnected", "pauseIfUnused"), s.keys)
    assertEquals("granted", s["notifications"])
    assertEquals("ok", s["channel"])
    assertEquals("ok", s["background"])
    assertEquals(false, s["stayConnected"])
    // the channel exists before the first call, so the phone's settings have a page for it
    assertNotNull(nm.getNotificationChannel(IncomingCallNotifier.CHANNEL))
  }

  @Test
  fun notificationsOffAndABackgroundRestrictionAreSeen() {
    shadowOf(nm).setNotificationsEnabled(false)
    shadowOf(app.getSystemService(ActivityManager::class.java)).setBackgroundRestricted(true)
    val s = read()
    assertEquals("denied", s["notifications"])
    assertEquals("restricted", s["background"])
  }

  @Test
  fun theCallChannelAsThePersonLeftIt() {
    // a channel the person blocked or turned down keeps its state: making it again changes nothing
    nm.createNotificationChannel(NotificationChannel(IncomingCallNotifier.CHANNEL, "Incoming calls", NotificationManager.IMPORTANCE_NONE))
    assertEquals("off", read()["channel"])
    assertEquals("off", RingState.channel(NotificationManager.IMPORTANCE_NONE, true))
    assertEquals("silent", RingState.channel(NotificationManager.IMPORTANCE_LOW, true))
    assertEquals("silent", RingState.channel(NotificationManager.IMPORTANCE_HIGH, false))
    assertEquals("ok", RingState.channel(NotificationManager.IMPORTANCE_DEFAULT, true))
    assertEquals("ok", RingState.channel(NotificationManager.IMPORTANCE_HIGH, true))
  }

  @Test
  fun stayConnectedIsWhatTheServiceSaysNotWhatWasAsked() {
    ForegroundController.stayConnected(app, "PhotonVox", "x")
    assertEquals(true, read()["stayConnected"])
    ForegroundController.serviceRefused()
    assertEquals(false, read()["stayConnected"])
  }

  /** Android pauses an app nobody used for months: no push, so no call. Only the person can switch that off, app by app. */
  @Test
  fun thePauseOfUnusedAppsIsSeenUntilThePersonSwitchesItOff() {
    shadowOf(app.packageManager).setAutoRevokeWhitelisted(false)
    assertEquals("on", read()["pauseIfUnused"])
    shadowOf(app.packageManager).setAutoRevokeWhitelisted(true)
    assertEquals("off", read()["pauseIfUnused"])
  }

  @Test
  @Config(sdk = [29])
  fun beforeAndroid11ThereIsNoSuchPause() {
    assertEquals("off", read()["pauseIfUnused"])
  }

  @Test
  fun eachSettingOpensItsPageAndFallsBackToTheAppsOwn() {
    val actions = mapOf(
      "notifications" to Settings.ACTION_APP_NOTIFICATION_SETTINGS, "channel" to Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS,
      "full_screen" to Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, "background" to Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
      "unused" to Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
    )
    val m = PVTelecomModule(TestSupport.reactContext())
    for ((what, action) in actions) {
      assertTrue(what, Recorder().also { m.openRingSettings(what, it) }.await().resolved)
      val i = shadowOf(app).nextStartedActivity
      assertEquals(action, i.action)
      assertTrue(i.flags and Intent.FLAG_ACTIVITY_NEW_TASK != 0)
      assertEquals(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, RingState.settings(app, what)!!.last().action)
      if (what == "channel") assertEquals(IncomingCallNotifier.CHANNEL, i.getStringExtra(Settings.EXTRA_CHANNEL_ID))
    }
    assertEquals("bad_setting", Recorder().also { m.openRingSettings("reboot", it) }.await().code)
    assertNull(shadowOf(app).nextStartedActivity)
    shadowOf(app).checkActivities(true) // a phone with none of the pages
    assertEquals("no_settings", Recorder().also { m.openRingSettings("notifications", it) }.await().code)
  }
}
