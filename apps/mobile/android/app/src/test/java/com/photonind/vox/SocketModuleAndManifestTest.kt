package com.photonind.vox

import android.app.Application
import android.content.ComponentName
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import com.facebook.react.bridge.JavaOnlyArray
import com.facebook.react.bridge.JavaOnlyMap
import com.photonind.vox.modules.EventHub
import com.photonind.vox.modules.PVSocketModule
import com.photonind.vox.modules.PVTelecomModule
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
class SocketModuleAndManifestTest {
  private val app get() = RuntimeEnvironment.getApplication()

  @Before
  fun setUp() {
    TestSupport.javaOnlyPayloads()
    TelecomController.resetForTest()
    ForegroundController.resetForTest()
    EventHub.reset()
  }

  // --- PVSocket's bridge -------------------------------------------------------------------------------------------------------

  @Test
  fun socketRejectionsHaveStableCodes() {
    val m = PVSocketModule(TestSupport.reactContext())
    val none = JavaOnlyArray()
    val noHeaders = JavaOnlyMap()
    assertEquals("bad_url", Recorder().also { m.open("not a url", none, none, noHeaders, it) }.await().code)
    assertEquals("insecure_url", Recorder().also { m.open("ftp://x/y", none, none, noHeaders, it) }.await().code)
    assertEquals("bad_pin", Recorder().also { m.open("wss://x/y", none, JavaOnlyArray.of("nope"), noHeaders, it) }.await().code)
    assertEquals("not_open", Recorder().also { m.send(77.0, "x", it) }.await().code)
    assertTrue(Recorder().also { m.close(77.0, 1000.0, "bye", it) }.await().resolved) // unknown id
  }

  @Test
  fun anOpenResolvesAtOnceWithTheIdBeforeTheHandshake() {
    // nothing listens on port 1: the promise still resolves with the id first, and the failure comes as events
    val events = ArrayList<String>()
    EventHub.attach(this) { n, p -> events.add("$n ${p["socketId"]}") }
    val m = PVSocketModule(TestSupport.reactContext())
    val r = Recorder().also { m.open("ws://127.0.0.1:1/x", JavaOnlyArray.of("photonvox.calling.v1"), JavaOnlyArray(), JavaOnlyMap.of("Origin", "https://x"), it) }.await()
    val id = (r.value as Double).toInt()
    assertTrue(id >= 1)
    val deadline = System.currentTimeMillis() + 10_000
    while (events.none { it.startsWith("PVSocket.close") } && System.currentTimeMillis() < deadline) Thread.sleep(20)
    assertEquals(listOf("PVSocket.error $id", "PVSocket.close $id"), events)
    m.invalidate()
  }

  // --- PVTelecom's bridge ------------------------------------------------------------------------------------------------------

  @Test
  fun telecomRejectionsHaveStableCodes() {
    val m = PVTelecomModule(TestSupport.reactContext())
    assertEquals("bad_call", Recorder().also { m.reportIncomingCall(JavaOnlyMap(), it) }.await().code)
    assertEquals("bad_call", Recorder().also { m.startOutgoingCall(JavaOnlyMap.of("number", "1"), it) }.await().code)
    assertEquals("no_call", Recorder().also { m.setActive("nope", it) }.await().code)
    assertEquals("no_call", Recorder().also { m.setHeld("nope", it) }.await().code)
    assertTrue(Recorder().also { m.endCall("nope", "local", it) }.await().resolved)
    assertEquals("route_unavailable", Recorder().also { m.setAudioRoute("bluetooth", it) }.await().code)
    assertTrue(Recorder().also { m.setAudioRoute("speaker", it) }.await().resolved)
    assertTrue(Recorder().also { m.setMuted(true, it) }.await().resolved)
    assertTrue(Recorder().also { m.registerPhoneAccount(it) }.await().resolved)
    val routes = Recorder().also { m.getAudioRoutes(it) }.await().value as JavaOnlyMap
    assertEquals("speaker", routes.getString("current"))
  }

  @Test
  fun reportingACallAndAskingForPermissions() {
    val m = PVTelecomModule(TestSupport.reactContext())
    assertTrue(Recorder().also { m.reportIncomingCall(JavaOnlyMap.of("callId", "t1", "number", "201", "name", "Ada"), it) }.await().resolved)
    assertEquals(1, shadowOf(app.getSystemService(android.telecom.TelecomManager::class.java)).allIncomingCalls.size)
    // nothing granted and no screen to ask on
    assertEquals("no_activity", Recorder().also { m.requestPermissions(it) }.await().code)
    // everything granted: answers with the states, no screen needed
    shadowOf(app).grantPermissions(
      android.Manifest.permission.RECORD_AUDIO, android.Manifest.permission.POST_NOTIFICATIONS, android.Manifest.permission.READ_PHONE_STATE,
    )
    val r = Recorder().also { m.requestPermissions(it) }.await().value as JavaOnlyMap
    assertEquals("granted", r.getString("microphone"))
    assertEquals("granted", r.getString("phoneState"))
    assertEquals(setOf("microphone", "notifications", "fullScreenIntent", "phoneState"), r.toHashMap().keys)
  }

  // --- the manifest ------------------------------------------------------------------------------------------------------------

  private fun info(): PackageInfo = app.packageManager.getPackageInfo(
    app.packageName,
    PackageManager.PackageInfoFlags.of(
      (PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_ACTIVITIES or PackageManager.GET_PROVIDERS or PackageManager.GET_PERMISSIONS).toLong(),
    ),
  )

  @Test
  fun onlyTheLauncherActivityAndTelecomsServiceAreExported() {
    val i = info()
    val exported = buildList {
      i.activities.orEmpty().filter { it.exported }.forEach { add(it.name) }
      i.services.orEmpty().filter { it.exported }.forEach { add(it.name) }
      i.receivers.orEmpty().filter { it.exported }.forEach { add(it.name) }
      i.providers.orEmpty().filter { it.exported }.forEach { add(it.name) }
    }
    // With google-services.json the Firebase library adds its own receiver, exported by design and guarded by Google's SEND permission.
    val firebase = if (BuildConfig.FIREBASE_CONFIGURED) listOf("com.google.firebase.iid.FirebaseInstanceIdReceiver") else emptyList()
    assertEquals((listOf("com.photonind.vox.MainActivity", "com.photonind.vox.telecom.PhotonConnectionService") + firebase).sorted(), exported.sorted())
    if (firebase.isNotEmpty()) {
      assertEquals("com.google.android.c2dm.permission.SEND", i.receivers!!.single { it.name == firebase[0] }.permission)
    }
  }

  @Test
  fun theServicesAndTheReceiverHaveTheirTypesAndPermissions() {
    val i = info()
    fun service(name: String) = i.services!!.single { it.name == name }
    val conn = service("com.photonind.vox.telecom.PhotonConnectionService")
    assertEquals("android.permission.BIND_TELECOM_CONNECTION_SERVICE", conn.permission)
    val fg = service("com.photonind.vox.telecom.PhotonForegroundService")
    assertFalse(fg.exported)
    assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL, fg.foregroundServiceType)
    assertFalse(service("com.photonind.vox.push.PhotonMessagingService").exported)
    assertFalse(service("com.photonind.vox.push.PhotonHeadlessService").exported)
    assertFalse(i.receivers!!.single { it.name == "com.photonind.vox.telecom.CallActionReceiver" }.exported)
    // the activity does NOT show over the lock screen by itself: MainActivity turns that on only while a call exists (HardeningTest)
    val main = i.activities!!.single { it.name == "com.photonind.vox.MainActivity" }
    assertNotNull(main)
    val manifest = java.io.File("src/main/AndroidManifest.xml").readText() // the module's directory is the test's working directory
    val tag = Regex("<activity[^>]*android:name=\".MainActivity\"[^>]*>").find(manifest)!!.value
    assertFalse(tag, "showWhenLocked" in tag)
    assertFalse(tag, "turnScreenOn" in tag)
  }

  @Test
  fun theRequestedPermissionsAreTheOnesTheModulesNeed() {
    val asked = info().requestedPermissions!!.map { it.removePrefix("android.permission.") }.toSet()
    for (p in listOf(
      "INTERNET", "RECORD_AUDIO", "MODIFY_AUDIO_SETTINGS", "BLUETOOTH_CONNECT", "MANAGE_OWN_CALLS", "POST_NOTIFICATIONS", "USE_FULL_SCREEN_INTENT",
      "READ_PHONE_STATE", "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_MICROPHONE", "FOREGROUND_SERVICE_PHONE_CALL", "WAKE_LOCK", "RECEIVE_BOOT_COMPLETED",
    )) assertTrue("missing $p", p in asked)
    for (p in listOf("CALL_PHONE", "READ_CONTACTS", "ACCESS_FINE_LOCATION", "READ_SMS", "CAMERA", "PROCESS_OUTGOING_CALLS", "SYSTEM_ALERT_WINDOW", "FOREGROUND_SERVICE_MEDIA_PROJECTION")) {
      assertFalse("must not hold $p", p in asked)
    }
    assertEquals("a screen-recording service nothing uses", emptyList<String>(), info().services!!.map { it.name }.filter { "MediaProjection" in it })
  }
}
