package com.photonind.vox

import android.app.Application
import android.content.Intent
import android.telephony.TelephonyManager
import com.facebook.react.bridge.JavaOnlyArray
import com.facebook.react.bridge.JavaOnlyMap
import com.photonind.vox.device.BrowserUrl
import com.photonind.vox.device.CellularMapper
import com.photonind.vox.device.DeviceNames
import com.photonind.vox.device.DialerNumber
import com.photonind.vox.modules.EventHub
import com.photonind.vox.modules.PVDeviceModule
import com.photonind.vox.modules.PVPushModule
import com.photonind.vox.push.PhotonHeadlessService
import com.photonind.vox.push.PushEvents
import com.photonind.vox.push.PushHandler
import com.photonind.vox.push.PushPayload
import com.photonind.vox.secure.Pairing
import com.photonind.vox.telecom.SignedOutNotice
import com.photonind.vox.telecom.ForegroundController
import com.photonind.vox.telecom.TelecomController
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class DeviceAndPushTest {
  private val app get() = RuntimeEnvironment.getApplication()

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    EventHub.reset()
    PushHandler.resetForTest()
    TestSupport.pair(app) // a phone that is signed in; the pushes of one that is not are ignored (below)
  }

  // --- cellular mapping --------------------------------------------------------------------------------------------------------

  @Test
  fun cellularStateMapsTheOsIntegers() {
    val c = CellularMapper.build(true, false, 5, 0)
    assertEquals(com.photonind.vox.device.Cellular(true, "in_service", false, "ready"), c)
    assertEquals("out_of_service", CellularMapper.build(true, false, 5, 1).serviceState)
    assertEquals("emergency_only", CellularMapper.build(true, false, 1, 2).serviceState)
    assertEquals("power_off", CellularMapper.build(true, true, 5, 3).serviceState)
    assertEquals("absent", CellularMapper.simState(1))
    assertEquals("locked", CellularMapper.simState(2))
    assertEquals("locked", CellularMapper.simState(3))
    assertEquals("network_locked", CellularMapper.simState(4))
    assertEquals("ready", CellularMapper.simState(5))
    for (unknown in listOf(0, 6, 7, 8, 9, 99)) assertEquals("unknown", CellularMapper.simState(unknown))
  }

  @Test
  fun aTabletWithoutTelephonyIsOutOfServiceWithNoSim() {
    val c = CellularMapper.build(false, false, 5, 0)
    assertEquals(com.photonind.vox.device.Cellular(false, "out_of_service", false, "absent"), c)
  }

  @Test
  fun whenTheOsWillNotSayTheStateLeansTowardTheDialer() {
    assertEquals("in_service", CellularMapper.build(true, false, 5, null).serviceState)
    assertEquals("in_service", CellularMapper.build(true, false, 0, null).serviceState) // sim unknown, not airplane
    assertEquals("emergency_only", CellularMapper.build(true, false, 1, null).serviceState) // no SIM: emergency calls still work
    assertEquals("power_off", CellularMapper.build(true, true, 5, null).serviceState)
    assertEquals("in_service", CellularMapper.build(true, false, 5, 42).serviceState) // an unknown ServiceState value
  }

  @Test
  fun dialerNumbersAreDigitsOnly() {
    assertEquals("911", DialerNumber.sanitize("911"))
    assertEquals("+15551234567", DialerNumber.sanitize("+1 (555) 123-4567"))
    assertEquals("*67", DialerNumber.sanitize("*67"))
    assertEquals("#31#", DialerNumber.sanitize("#31#"))
    for (bad in listOf("", "   ", "911; rm", "tel:911", "9 1 1 abc", "javascript:1", "1".repeat(33), "911\n", "+9\u0000")) assertNull(bad, DialerNumber.sanitize(bad))
  }

  @Test
  fun deviceNamesAreShortAndNotRepeated() {
    assertEquals("Google Pixel 8", DeviceNames.model("Google", "Pixel 8"))
    assertEquals("samsung SM-S911U", DeviceNames.model("samsung", "SM-S911U"))
    assertEquals("OnePlus 12", DeviceNames.model("OnePlus", "OnePlus 12"))
    assertEquals("Android", DeviceNames.model("", ""))
    assertEquals(80, DeviceNames.model("M", "x".repeat(200)).length)
    assertEquals("Android 15 (API 35)", DeviceNames.osVersion("15", 35))
    assertEquals("Android ? (API 35)", DeviceNames.osVersion(null, 35))
  }

  // --- PVDevice ----------------------------------------------------------------------------------------------------------------

  @Test
  fun getCellularStateReadsThePhone() {
    shadowOf(app.packageManager).setSystemFeature("android.hardware.telephony", true)
    val tm = shadowOf(app.getSystemService(TelephonyManager::class.java))
    tm.setSimState(TelephonyManager.SIM_STATE_READY)
    val m = PVDeviceModule(TestSupport.reactContext())
    val r = Recorder().also { m.getCellularState(it) }.await()
    val v = r.value as JavaOnlyMap
    assertEquals(true, v.getBoolean("hasTelephony"))
    assertEquals(false, v.getBoolean("airplaneMode"))
    assertEquals("ready", v.getString("simState"))
    assertNotNull(v.getString("serviceState"))
  }

  @Test
  fun getCellularStateOnATabletHasNoTelephony() {
    shadowOf(app.packageManager).setSystemFeature("android.hardware.telephony", false)
    val v = Recorder().also { PVDeviceModule(TestSupport.reactContext()).getCellularState(it) }.await().value as JavaOnlyMap
    assertEquals(false, v.getBoolean("hasTelephony"))
    assertEquals("out_of_service", v.getString("serviceState"))
    assertEquals("absent", v.getString("simState"))
  }

  /** December audit, APP-7: a data-only tablet has the radio and service, and perhaps an app that opens for a dial intent, but no phone to call 911 with. */
  @Test
  fun aTabletWithARadioForDataOnlyIsADeviceWithoutAPhone() {
    shadowOf(app.packageManager).setSystemFeature("android.hardware.telephony", true)
    val tm = shadowOf(app.getSystemService(TelephonyManager::class.java))
    fun has() = (Recorder().also { PVDeviceModule(TestSupport.reactContext()).getCellularState(it) }.await().value as JavaOnlyMap)
    assertEquals(true, has().getBoolean("hasTelephony"))
    tm.setVoiceCapable(false)
    assertEquals(false, has().getBoolean("hasTelephony"))
    assertEquals("out_of_service", has().getString("serviceState"))
  }

  @Test
  fun aDialerThatFailsInAnyWayIsSaidSoThatPhotonVoxPlacesTheCall() {
    for ((error, code) in listOf(
      android.content.ActivityNotFoundException() to "no_dialer", SecurityException() to "dialer_blocked", IllegalStateException() to "dialer_failed",
    )) {
      val context = object : com.facebook.react.bridge.BridgeReactContext(app) {
        override fun startActivity(intent: Intent) = throw error
      }
      assertEquals(code, Recorder().also { PVDeviceModule(context).openDialer("911", it) }.await().code)
    }
  }

  @Test
  fun airplaneModeIsRead() {
    android.provider.Settings.Global.putInt(app.contentResolver, android.provider.Settings.Global.AIRPLANE_MODE_ON, 1)
    shadowOf(app.packageManager).setSystemFeature("android.hardware.telephony", true)
    val v = Recorder().also { PVDeviceModule(TestSupport.reactContext()).getCellularState(it) }.await().value as JavaOnlyMap
    assertEquals(true, v.getBoolean("airplaneMode"))
  }

  @Test
  fun requestUnlockIsTrueWhenThePhoneIsNotLockedAndFalseWhenItIsLockedWithNoScreenToAskOn() {
    val m = PVDeviceModule(TestSupport.reactContext())
    val km = shadowOf(app.getSystemService(android.app.KeyguardManager::class.java))
    km.setKeyguardLocked(false)
    assertEquals(true, Recorder().also { m.requestUnlock(it) }.await().value)
    km.setKeyguardLocked(true)
    // locked, and no activity to ask on (a call answered with no screen): never unlocked, never an error
    val r = Recorder().also { m.requestUnlock(it) }.await()
    assertTrue(r.resolved)
    assertEquals(false, r.value)
  }

  @Test
  fun openDialerOpensTheDialerWithActionDialNeverActionCall() {
    val m = PVDeviceModule(TestSupport.reactContext())
    val r = Recorder().also { m.openDialer("911", it) }.await()
    assertTrue(r.resolved)
    val started = shadowOf(app).nextStartedActivity
    assertEquals(Intent.ACTION_DIAL, started.action)
    assertEquals("tel:911", started.data.toString())
    assertTrue(started.flags and Intent.FLAG_ACTIVITY_NEW_TASK != 0)
    // a number with formatting and the # character
    Recorder().also { m.openDialer("+1 (555) 123-4567", it) }.await()
    assertEquals("+15551234567", shadowOf(app).nextStartedActivity.data!!.schemeSpecificPart)
    Recorder().also { m.openDialer("*#06#", it) }.await()
    assertEquals("*#06#", shadowOf(app).nextStartedActivity.data!!.schemeSpecificPart)
    // nothing else becomes a URI
    assertEquals("invalid_number", Recorder().also { m.openDialer("911,abc", it) }.await().code)
    assertEquals("invalid_number", Recorder().also { m.openDialer("", it) }.await().code)
    assertNull(shadowOf(app).nextStartedActivity)
  }

  // --- PhotonID sign-in: random bytes and the browser ------------------------------------------------------------------------

  @Test
  fun randomBytesAreBase64urlOfTheAskedLengthAndDifferEachTime() {
    val m = PVDeviceModule(TestSupport.reactContext())
    val a = Recorder().also { m.randomBytes(48, it) }.await().value as String
    val b = Recorder().also { m.randomBytes(48, it) }.await().value as String
    assertEquals(64, a.length) // 48 bytes -> 64 characters, no padding
    assertTrue(Regex("^[A-Za-z0-9_-]+$").matches(a))
    assertTrue(a != b)
    assertEquals(48, com.photonind.vox.util.B64Url.decode(a)!!.size)
    assertEquals(22, (Recorder().also { m.randomBytes(16, it) }.await().value as String).length)
    assertEquals(86, (Recorder().also { m.randomBytes(64, it) }.await().value as String).length)
    assertEquals("invalid_count", Recorder().also { m.randomBytes(15, it) }.await().code)
    assertEquals("invalid_count", Recorder().also { m.randomBytes(65, it) }.await().code)
    assertEquals("invalid_count", Recorder().also { m.randomBytes(-1, it) }.await().code)
  }

  @Test
  fun openBrowserOpensOnlyTheIssuersPageWithActionViewBrowsable() {
    val m = PVDeviceModule(TestSupport.reactContext(), "https://id.example", false)
    val url = "https://id.example/oauth/v2/authorize?client_id=1&state=abc"
    assertTrue(Recorder().also { m.openBrowser(url, it) }.await().resolved)
    val started = shadowOf(app).nextStartedActivity
    assertEquals(Intent.ACTION_VIEW, started.action)
    assertEquals(url, started.data.toString())
    assertTrue(started.categories.contains(Intent.CATEGORY_BROWSABLE))
    assertTrue(started.flags and Intent.FLAG_ACTIVITY_NEW_TASK != 0)
    for (bad in listOf(
      "https://evil.example/oauth/v2/authorize", "https://id.example.evil.example/x", "http://id.example/x", "javascript:alert(1)", "",
      "https://user:pw@id.example/x", "https://id.example@evil.example/x", "https://id.example/a b", "intent://id.example#Intent;end", "tel:911",
    )) {
      assertEquals(bad, "invalid_url", Recorder().also { m.openBrowser(bad, it) }.await().code)
    }
    assertNull(shadowOf(app).nextStartedActivity)
  }

  @Test
  fun openBrowserAnswersWhenThereIsNoBrowser() {
    val m = PVDeviceModule(TestSupport.reactContext(), "https://id.example", false)
    shadowOf(app).checkActivities(true) // Robolectric then throws ActivityNotFoundException for an intent no activity handles
    assertEquals("no_browser", Recorder().also { m.openBrowser("https://id.example/x", it) }.await().code)
  }

  @Test
  fun browserUrlAllowsPlainHttpOnlyWhenTold() {
    assertEquals("http://10.10.0.80:8085/x", BrowserUrl.check("http://10.10.0.80:8085/x", "http://10.10.0.80:8085", true))
    assertNull(BrowserUrl.check("http://10.10.0.80:8085/x", "http://10.10.0.80:8085", false))
    assertEquals("https://ID.Example/x", BrowserUrl.check("https://ID.Example/x", "https://id.example", false)) // host names are not case-sensitive
    assertNull(BrowserUrl.check("https://id.example/x", "", false)) // a build with no issuer opens nothing
    assertNull(BrowserUrl.check("https://id.example/x", "not a url", false))
    assertNull(BrowserUrl.check("https://id.example/" + "a".repeat(5000), "https://id.example", false))
    assertNull(BrowserUrl.check("https://id.example/x\ny", "https://id.example", false))
  }

  @Test
  fun deviceStringsResolve() {
    val m = PVDeviceModule(TestSupport.reactContext())
    // What the servers are told: the version and the commit, in vox-api's form for app_version.
    val version = Recorder().also { m.getAppVersion(it) }.await().value as String
    assertEquals("0.1.0+${BuildConfig.PV_COMMIT}", version)
    assertTrue(version, Regex("^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$").matches(version))
    assertEquals("0.1.0", DeviceNames.appVersion("0.1.0", ""))
    assertTrue((Recorder().also { m.getModel(it) }.await().value as String).isNotEmpty())
    assertTrue((Recorder().also { m.getOsVersion(it) }.await().value as String).startsWith("Android "))
    assertEquals(false, Recorder().also { m.isEmergencyNumber("911; x", it) }.await().value)
  }

  @Test
  fun theOsDecidesWhichNumbersAreEmergencyNumbers() {
    val m = PVDeviceModule(TestSupport.reactContext())
    // Robolectric's TelephonyManager knows 911 as an emergency number and nothing else here: the module relays the OS's answer.
    assertEquals(true, Recorder().also { m.isEmergencyNumber("911", it) }.await().value)
    assertEquals(false, Recorder().also { m.isEmergencyNumber("5551234", it) }.await().value)
  }

  // --- push --------------------------------------------------------------------------------------------------------------------

  @Test
  fun aCallPushIsParsedFromTheLikelyKeyNames() {
    assertEquals(com.photonind.vox.telecom.CallInfo("k7f2", "201", "Ada Park"), PushPayload.parse(mapOf("call" to "k7f2", "name" to "Ada Park", "number" to "201")))
    assertEquals(com.photonind.vox.telecom.CallInfo("k7f2", "201", "Ada"), PushPayload.parse(mapOf("call_id" to "k7f2", "caller_name" to "Ada", "caller_number" to "201", "type" to "call")))
    assertEquals(com.photonind.vox.telecom.CallInfo("c", "", ""), PushPayload.parse(mapOf("callId" to "c")))
    assertEquals("x", PushPayload.parse(mapOf("id" to "x", "from" to "+1555"))!!.callId)
    assertEquals("+1555", PushPayload.parse(mapOf("id" to "x", "from" to "+1555"))!!.number)
  }

  @Test
  fun aPushThatIsNotACallIsNotParsed() {
    assertNull(PushPayload.parse(emptyMap()))
    assertNull(PushPayload.parse(mapOf("name" to "Ada")))
    assertNull(PushPayload.parse(mapOf("call" to "")))
    assertNull(PushPayload.parse(mapOf("call" to "has space")))
    assertNull(PushPayload.parse(mapOf("call" to "a".repeat(65))))
    assertNull(PushPayload.parse(mapOf("call" to "c", "type" to "voicemail")))
    assertNull(PushPayload.parse(mapOf("call" to "bad/id")))
  }

  @Test
  fun theCallersTextIsCleanedBeforeItReachesTheLockScreen() {
    val info = PushPayload.parse(mapOf("call" to "c", "name" to "Ada\u0000\nPark‮".padEnd(300, 'x'), "number" to "+1\r\n555"))!!
    assertFalse(info.name.any { it.isISOControl() })
    assertEquals(80, info.name.length)
    assertEquals("+1555", info.number)
  }

  @Test
  fun getTokenIsNullWhenFirebaseIsNotConfigured() {
    org.junit.Assume.assumeFalse("built with google-services.json", BuildConfig.FIREBASE_CONFIGURED)
    val m = PVPushModule(TestSupport.reactContext())
    val r = Recorder().also { m.getToken(it) }.await()
    assertTrue(r.resolved)
    assertNull(r.value)
  }

  @Test
  fun aPushWhileJsIsRunningGoesToJsAndPinsTheProcessWithoutTouchingTelecom() {
    val got = ArrayList<Pair<String, Map<String, Any?>>>()
    EventHub.attach(this) { n, p -> got.add(n to p) }
    EventHub.listenerAdded("PVPush.message")
    PushHandler.onMessage(app, mapOf("call" to "p1", "name" to "Ada", "number" to "201"))
    assertEquals(1, got.size)
    assertEquals("PVPush.message", got[0].first)
    assertEquals(mapOf("call" to "p1", "name" to "Ada", "number" to "201"), got[0].second["data"])
    assertEquals(0, TelecomController.get(app).registry.size()) // JS reports the call itself
    assertEquals("com.photonind.vox.telecom.PhotonForegroundService", shadowOf(app).nextStartedService.component!!.className)
    assertNull(shadowOf(app).nextStartedService) // and it did not start the headless task
  }

  @Test
  fun aCallPushWithoutJsReportsToTelecomAndBootsTheHeadlessTask() {
    PushHandler.onMessage(app, mapOf("call" to "p2", "name" to "Ben", "number" to "202"))
    val telecom = TelecomController.get(app)
    assertTrue(telecom.registry.isKnown("p2"))
    assertEquals(1, shadowOf(app.getSystemService(android.telecom.TelecomManager::class.java)).allIncomingCalls.size)
    val services = generateSequence { shadowOf(app).nextStartedService }.toList()
    val headless = services.first { it.component!!.className == PhotonHeadlessService::class.java.name }
    assertEquals("p2", headless.getStringExtra("callId"))
    assertEquals("Ben", headless.getStringExtra("name"))
    assertEquals("202", headless.getStringExtra("number"))
    assertTrue(services.any { it.component!!.className.endsWith("PhotonForegroundService") })
    // the message itself waits for JS
    val got = ArrayList<String>()
    EventHub.attach(this) { n, _ -> got.add(n) }
    EventHub.listenerAdded("PVPush.message")
    assertEquals(listOf("PVPush.message"), got)
  }

  /** December audit, APP-4: signed out, the phone neither rings nor shows who calls, whatever still arrives and whether or not JS runs. */
  @Test
  fun aPhoneThatIsNotPairedIgnoresEveryPush() {
    val prefs = app.getSharedPreferences(Pairing.PREFS, android.content.Context.MODE_PRIVATE)
    assertTrue(Pairing.stored(app))
    prefs.edit().clear().commit() // what PVSecureStore.clear() does at sign-out
    assertFalse(Pairing.stored(app))
    val got = ArrayList<String>()
    for (js in listOf(false, true)) {
      if (js) {
        EventHub.attach(this) { n, _ -> got.add(n) }
        EventHub.listenerAdded("PVPush.message")
      }
      PushHandler.onMessage(app, mapOf("t" to "call", "c" to "p9", "name" to "Ada", "n" to "201"))
      PushHandler.onMessage(app, mapOf("t" to "cancel", "c" to "p9"))
    }
    assertEquals(0, TelecomController.get(app).registry.size())
    assertEquals(0, shadowOf(app.getSystemService(android.telecom.TelecomManager::class.java)).allIncomingCalls.size)
    assertNull(shadowOf(app).nextStartedService)
    assertEquals(emptyList<String>(), got)
    // paired again: the same push rings
    TestSupport.pair(app)
    PushHandler.onMessage(app, mapOf("t" to "call", "c" to "p10", "name" to "Ada", "n" to "201"))
    assertEquals(listOf("PVPush.message"), got)
  }

  /** The check reads the entry the app really writes: the slot of contract.ts's `device_id` in PVSecureStore's own file. */
  @Test
  fun thePairingCheckFollowsTheSecureStore() {
    val store = com.photonind.vox.secure.SecureStore(app.getSharedPreferences(Pairing.PREFS, android.content.Context.MODE_PRIVATE), SoftKeys())
    store.clear()
    assertFalse(Pairing.stored(app))
    store.set("line", "x")
    assertFalse(Pairing.stored(app))
    store.set("device_id", "d-1")
    assertTrue(Pairing.stored(app))
    store.clear()
    assertFalse(Pairing.stored(app))
  }

  @Test
  fun deleteTokenResolvesWithoutFirebase() {
    org.junit.Assume.assumeFalse("built with google-services.json", BuildConfig.FIREBASE_CONFIGURED)
    val m = PVPushModule(TestSupport.reactContext())
    assertTrue(Recorder().also { m.deleteToken(it) }.await().resolved)
  }

  /** Signed out while the app was closed: it used to go quiet without a word, 911 included. */
  @Test
  fun aSignedOutPushSaysThatThisPhoneNoLongerRingsOrCalls911() {
    val nm = app.getSystemService(android.app.NotificationManager::class.java)
    PushHandler.onMessage(app, mapOf("t" to "signed_out"))
    val n = shadowOf(nm).getNotification(SignedOutNotice.ID)!!
    assertEquals(SignedOutNotice.TITLE, n.extras.getCharSequence(android.app.Notification.EXTRA_TITLE).toString())
    assertEquals(SignedOutNotice.TEXT, n.extras.getCharSequence(android.app.Notification.EXTRA_BIG_TEXT).toString())
    assertTrue(SignedOutNotice.TEXT.contains("911 included"))
    assertEquals(android.app.NotificationManager.IMPORTANCE_HIGH, nm.getNotificationChannel(SignedOutNotice.CHANNEL).importance)
    assertEquals("com.photonind.vox.MainActivity", shadowOf(n.contentIntent).savedIntent.component!!.className)
    assertEquals(0, TelecomController.get(app).registry.size()) // it is no call
    assertNull(shadowOf(app).nextStartedService)
    // JS shows it too, for a phone that was connected out of sight, and takes it away once the phone is paired again
    val m = PVPushModule(TestSupport.reactContext())
    assertTrue(Recorder().also { m.setSignedOutNotice(false, it) }.await().resolved)
    assertNull(shadowOf(nm).getNotification(SignedOutNotice.ID))
    assertTrue(Recorder().also { m.setSignedOutNotice(true, it) }.await().resolved)
    assertEquals(SignedOutNotice.TITLE, shadowOf(nm).getNotification(SignedOutNotice.ID).extras.getCharSequence(android.app.Notification.EXTRA_TITLE).toString())
  }

  /** The person signed out on the phone itself, and the push came after: they know. */
  @Test
  fun aSignedOutPushOnAPhoneThatIsNotPairedSaysNothing() {
    app.getSharedPreferences(Pairing.PREFS, android.content.Context.MODE_PRIVATE).edit().clear().commit()
    PushHandler.onMessage(app, mapOf("t" to "signed_out"))
    assertNull(shadowOf(app.getSystemService(android.app.NotificationManager::class.java)).getNotification(SignedOutNotice.ID))
  }

  @Test
  fun aPushThatIsNotACallOnlyReachesJs() {
    PushHandler.onMessage(app, mapOf("kind" to "ping"))
    assertEquals(0, TelecomController.get(app).registry.size())
    assertNull(shadowOf(app).nextStartedService)
  }

  @Test
  fun aTokenIsHeldUntilJsListens() {
    PushHandler.onToken("tok-123")
    val got = ArrayList<Map<String, Any?>>()
    EventHub.attach(this) { _, p -> got.add(p) }
    EventHub.listenerAdded("PVPush.token")
    assertEquals(listOf(mapOf<String, Any?>("token" to "tok-123")), got)
    assertFalse(PushEvents.jsRunning().not())
  }

  @Test
  fun theHeadlessTaskCarriesTheCall() {
    val svc = org.robolectric.Robolectric.setupService(PhotonHeadlessService::class.java)
    val intent = Intent().putExtra("callId", "p3").putExtra("name", "Cy")
    val cfg = svc.javaClass.getDeclaredMethod("getTaskConfig", Intent::class.java).also { it.isAccessible = true }
    // Arguments.fromBundle needs React's native map: the config is checked for its task name only
    try {
      val c = cfg.invoke(svc, intent) as com.facebook.react.jstasks.HeadlessJsTaskConfig
      assertEquals(PushHandler.HEADLESS_TASK, c.taskKey)
    } catch (e: java.lang.reflect.InvocationTargetException) {
      assertTrue(e.cause is UnsatisfiedLinkError || e.cause is NoClassDefFoundError || e.cause is ExceptionInInitializerError)
    }
    assertNull(cfg.invoke(svc, null as Intent?))
  }

  @Test
  fun javaOnlyHelpersExist() {
    assertNotNull(JavaOnlyArray())
  }
}
