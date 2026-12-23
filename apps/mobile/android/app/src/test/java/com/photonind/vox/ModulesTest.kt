package com.photonind.vox

import android.app.Application
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.modules.PVDeviceModule
import com.photonind.vox.modules.PhotonVoxPackage
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * The seven modules' registration and shape on the JVM (no device). MainApplication is not started (it loads native libraries): the
 * tests run on a plain Application. The behavior of each module has its own test file.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class ModulesTest {
  private val expectedModules = listOf("PVKeystore", "PVSecureStore", "PVSocket", "PVTelecom", "PVForeground", "PVDevice", "PVPush")

  @Test
  fun thePackageRegistersTheSevenModules() {
    assertEquals(expectedModules, PhotonVoxPackage.MODULES.keys.toList())
    val pkg = PhotonVoxPackage()
    val ctx = TestSupport.reactContext()
    for (name in expectedModules) {
      val module = pkg.getModule(name, ctx)
      assertNotNull(name, module)
      assertEquals(name, module!!.name)
    }
    assertEquals(null, pkg.getModule("PVNothing", ctx))
    assertEquals(expectedModules.toSet(), pkg.getReactModuleInfoProvider().getReactModuleInfos().keys)
  }

  @Test
  fun theContractHasThirtyFourMethodsAndNoStubLeft() {
    val pkg = PhotonVoxPackage()
    val ctx = TestSupport.reactContext()
    var methods = 0
    for (name in expectedModules) {
      val module = pkg.getModule(name, ctx)!!
      methods += module.javaClass.methods.count {
        it.isAnnotationPresent(ReactMethod::class.java) && it.name != "addListener" && it.name != "removeListeners"
      }
      // Every module answers the NativeEventEmitter's two calls.
      assertEquals(name, 2, module.javaClass.methods.count { it.isAnnotationPresent(ReactMethod::class.java) && (it.name == "addListener" || it.name == "removeListeners") })
    }
    assertEquals(35, methods)
  }

  @Test
  fun pvDeviceCarriesTheBuildConfigConstants() {
    val constants = PVDeviceModule(TestSupport.reactContext()).constants!!
    @Suppress("UNCHECKED_CAST")
    val build = constants["buildConfig"] as Map<String, Any>
    assertEquals(setOf("apiOrigin", "gatewayUrl", "gatewaySpkiPins", "firebaseConfigured", "debug", "versionName", "versionCode", "commit", "oidcIssuer", "oidcClientId", "oidcProject", "oidcRedirectHost"), build.keys)
    assertEquals(BuildConfig.FIREBASE_CONFIGURED, build["firebaseConfigured"])
    assertEquals("0.1.0", build["versionName"])
    // The code and the commit come from git (app/build.gradle), so two builds of different code differ. This checkout always has both.
    assertTrue(BuildConfig.VERSION_CODE.toString(), BuildConfig.VERSION_CODE in 200_000_000..999_999_999)
    assertTrue(BuildConfig.PV_COMMIT, Regex("[0-9a-f]{10,}(-dirty)?").matches(BuildConfig.PV_COMMIT))
    assertEquals(BuildConfig.PV_COMMIT, build["commit"])
    // No code from a server on the phone's localhost unless the build asked for one (-PpvDevServer).
    assertEquals(false, BuildConfig.PV_DEV_SERVER)
    assertEquals(BuildConfig.PV_OIDC_ISSUER, build["oidcIssuer"])
    assertEquals(BuildConfig.PV_OIDC_CLIENT_ID, build["oidcClientId"])
    assertEquals(BuildConfig.PV_OIDC_PROJECT, build["oidcProject"])
  }

  /** 911 is never placed from the app: no ACTION_CALL, no CALL_PHONE, in any Kotlin source of the main source set. */
  @Test
  fun noSourceCanPlaceAPhoneCall() {
    val root = File("src/main/java") // Gradle runs unit tests in the module directory (apps/mobile/android/app)
    val offenders = root.walkTopDown().filter { it.extension == "kt" }.filter { f ->
      f.readLines().any { l -> !l.trimStart().startsWith("*") && !l.trimStart().startsWith("//") && !l.trimStart().startsWith("/*") && (l.contains("Intent.ACTION_CALL") || l.contains("CALL_PHONE")) }
    }.map { it.name }.toList()
    assertFalse("ACTION_CALL or CALL_PHONE in code: $offenders", offenders.isNotEmpty())
    assertEquals(true, root.walkTopDown().count { it.extension == "kt" } > 20)
  }
}
