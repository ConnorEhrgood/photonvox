package com.photonind.vox

import android.app.Application
import android.content.Context
import com.facebook.react.bridge.BridgeReactContext
import com.facebook.react.bridge.JavaOnlyArray
import com.facebook.react.bridge.JavaOnlyMap
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.WritableMap
import com.photonind.vox.modules.Payloads
import com.photonind.vox.secure.Pairing
import com.photonind.vox.secure.SecureStore
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.robolectric.RuntimeEnvironment

/** A Promise that records how it ended and lets a test wait for work done on another thread. */
class Recorder : Promise {
  private val latch = CountDownLatch(1)
  @Volatile var code: String? = null
  @Volatile var message: String? = null
  @Volatile var resolved = false
  @Volatile var value: Any? = null

  fun await(): Recorder {
    check(latch.await(10, TimeUnit.SECONDS)) { "the promise never settled" }
    return this
  }

  private fun fail(code: String?, message: String?) {
    this.code = code
    this.message = message
    latch.countDown()
  }

  override fun resolve(value: Any?) {
    resolved = true
    this.value = value
    latch.countDown()
  }

  override fun reject(code: String?, message: String?) = fail(code, message)
  override fun reject(code: String?, throwable: Throwable?) = fail(code, throwable?.message)
  override fun reject(code: String?, message: String?, throwable: Throwable?) = fail(code, message)
  override fun reject(throwable: Throwable) = fail("throwable", throwable.message)
  override fun reject(throwable: Throwable, userInfo: WritableMap) = fail("throwable", throwable.message)
  override fun reject(code: String?, userInfo: WritableMap) = fail(code, null)
  override fun reject(code: String?, throwable: Throwable?, userInfo: WritableMap) = fail(code, throwable?.message)
  override fun reject(code: String?, message: String?, userInfo: WritableMap) = fail(code, message)
  override fun reject(code: String?, message: String?, throwable: Throwable?, userInfo: WritableMap?) = fail(code, message)
  @Deprecated("Prefer passing a module-specific error code to JS.")
  override fun reject(message: String) = fail("default", message)
}

object TestSupport {
  /** React's maps are native; the tests swap in the pure-Java ones. */
  fun javaOnlyPayloads() {
    Payloads.newMap = { JavaOnlyMap() }
    Payloads.newArray = { JavaOnlyArray() }
  }

  /** Marks the phone as paired, the way a real pairing does: the entry PVSecureStore writes for the device id (native code only looks whether it is there). */
  fun pair(app: Application) {
    app.getSharedPreferences(Pairing.PREFS, Context.MODE_PRIVATE).edit().putString(SecureStore.slot("device_id"), "sealed").commit()
  }

  fun reactContext(): ReactApplicationContext = BridgeReactContext(RuntimeEnvironment.getApplication() as Application)

  /** The contract's test vectors (contract/calling/v1/vectors.json), from the repository root. */
  fun vectors(): JSONObject {
    var dir: File? = File("").absoluteFile
    while (dir != null && !File(dir, "contract/calling/v1/vectors.json").exists()) dir = dir.parentFile
    requireNotNull(dir) { "contract/calling/v1/vectors.json not found above ${File("").absolutePath}" }
    return JSONObject(File(dir, "contract/calling/v1/vectors.json").readText())
  }
}
