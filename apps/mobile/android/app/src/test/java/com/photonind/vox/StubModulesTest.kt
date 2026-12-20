package com.photonind.vox

import android.app.Application
import com.facebook.react.bridge.BridgeReactContext
import com.facebook.react.bridge.JavaOnlyArray
import com.facebook.react.bridge.JavaOnlyMap
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.WritableMap
import com.photonind.vox.modules.NOT_IMPLEMENTED
import com.photonind.vox.modules.PVDeviceModule
import com.photonind.vox.modules.PhotonVoxPackage
import java.lang.reflect.Method
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * The M0 contract on the JVM (no device): the package registers the seven modules, every @ReactMethod of every stub rejects with
 * "not_implemented" through its Promise, and PVDevice carries the build-time constants. A lane that replaces a stub replaces that module's
 * part of the reject test with its own tests; the registration and name tests stay. MainApplication is not started (it loads native
 * libraries): the tests run on a plain Application.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class StubModulesTest {

  private val expectedModules = listOf("PVKeystore", "PVSecureStore", "PVSocket", "PVTelecom", "PVForeground", "PVDevice", "PVPush")

  private fun context() = BridgeReactContext(RuntimeEnvironment.getApplication() as Application)

  private class Recorder : Promise {
    var code: String? = null
    var resolved = false

    override fun resolve(value: Any?) { resolved = true }
    override fun reject(code: String?, message: String?) { this.code = code }
    override fun reject(code: String?, throwable: Throwable?) { this.code = code }
    override fun reject(code: String?, message: String?, throwable: Throwable?) { this.code = code }
    override fun reject(throwable: Throwable) { code = "throwable" }
    override fun reject(throwable: Throwable, userInfo: WritableMap) { code = "throwable" }
    override fun reject(code: String?, userInfo: WritableMap) { this.code = code }
    override fun reject(code: String?, throwable: Throwable?, userInfo: WritableMap) { this.code = code }
    override fun reject(code: String?, message: String?, userInfo: WritableMap) { this.code = code }
    override fun reject(code: String?, message: String?, throwable: Throwable?, userInfo: WritableMap?) { this.code = code }
    @Deprecated("Prefer passing a module-specific error code to JS.")
    override fun reject(message: String) { code = "default" }
  }

  private fun argFor(type: Class<*>, promise: Promise): Any? = when (type) {
    String::class.java -> "x"
    java.lang.Double.TYPE, java.lang.Double::class.java -> 1.0
    java.lang.Boolean.TYPE, java.lang.Boolean::class.java -> false
    ReadableMap::class.java -> JavaOnlyMap()
    ReadableArray::class.java -> JavaOnlyArray()
    Promise::class.java -> promise
    else -> throw AssertionError("no test argument for ${type.name}")
  }

  @Test
  fun thePackageRegistersTheSevenModules() {
    assertEquals(expectedModules, PhotonVoxPackage.MODULES.keys.toList())
    val pkg = PhotonVoxPackage()
    val ctx = context()
    for (name in expectedModules) {
      val module = pkg.getModule(name, ctx)
      assertNotNull(name, module)
      assertEquals(name, module!!.name)
    }
    assertEquals(null, pkg.getModule("PVNothing", ctx))
    assertEquals(expectedModules.toSet(), pkg.getReactModuleInfoProvider().getReactModuleInfos().keys)
  }

  @Test
  fun everyReactMethodRejectsNotImplemented() {
    val pkg = PhotonVoxPackage()
    val ctx = context()
    var methods = 0
    for (name in expectedModules) {
      val module = pkg.getModule(name, ctx)!!
      val reactMethods: List<Method> = module.javaClass.methods.filter { it.isAnnotationPresent(ReactMethod::class.java) }
      for (m in reactMethods) {
        if (m.name == "addListener" || m.name == "removeListeners") continue
        val promise = Recorder()
        m.invoke(module, *m.parameterTypes.map { argFor(it, promise) }.toTypedArray())
        assertEquals("$name.${m.name}", NOT_IMPLEMENTED, promise.code)
        assertTrue("$name.${m.name} must not resolve", !promise.resolved)
        methods++
      }
    }
    assertEquals(30, methods)
  }

  @Test
  fun pvDeviceCarriesTheBuildConfigConstants() {
    val constants = PVDeviceModule(context()).constants!!
    @Suppress("UNCHECKED_CAST")
    val build = constants["buildConfig"] as Map<String, Any>
    assertEquals(setOf("apiOrigin", "gatewayUrl", "gatewaySpkiPins", "firebaseConfigured", "debug", "versionName", "versionCode"), build.keys)
    assertEquals(BuildConfig.FIREBASE_CONFIGURED, build["firebaseConfigured"])
    assertEquals("0.1.0", build["versionName"])
  }
}
