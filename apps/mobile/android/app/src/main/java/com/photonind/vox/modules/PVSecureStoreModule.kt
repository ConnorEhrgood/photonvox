package com.photonind.vox.modules

import android.content.Context
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.secure.KeystoreKeyProvider
import com.photonind.vox.secure.Pairing
import com.photonind.vox.secure.SecureStore
import com.photonind.vox.util.Background
import java.util.concurrent.ExecutorService
import java.util.concurrent.RejectedExecutionException

/**
 * PVSecureStore (docs/A3-ANDROID.md, src/native/contract.ts): small strings encrypted at rest with an AES-GCM key held in the Android
 * Keystore, kept in app-private SharedPreferences. Values and key names are never logged.
 */
class PVSecureStoreModule(
  context: ReactApplicationContext,
  private val store: SecureStore = defaultStore(context),
  private val executor: ExecutorService = Background.single("pv-secure-store"),
) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVSecureStore"
    /** Emitted as "PVSecureStore.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()

    internal fun defaultStore(context: Context): SecureStore =
      SecureStore(context.getSharedPreferences(Pairing.PREFS, Context.MODE_PRIVATE), KeystoreKeyProvider())
  }

  override fun getName(): String = NAME

  override fun invalidate() {
    executor.shutdown()
    super.invalidate()
  }

  private fun run(promise: Promise, what: String, body: () -> Unit) {
    try {
      executor.execute {
        try {
          body()
        } catch (e: Exception) {
          promise.reject("store_error", "$what failed: ${e.javaClass.simpleName}")
        }
      }
    } catch (e: RejectedExecutionException) {
      promise.reject("store_error", "$what failed: module closed")
    }
  }

  @ReactMethod
  fun get(key: String, promise: Promise) {
    run(promise, "get") { promise.resolve(store.get(key)) }
  }

  @ReactMethod
  fun set(key: String, value: String, promise: Promise) {
    run(promise, "set") {
      store.set(key, value)
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun remove(key: String, promise: Promise) {
    run(promise, "remove") {
      store.remove(key)
      promise.resolve(null)
    }
  }

  @ReactMethod
  fun clear(promise: Promise) {
    run(promise, "clear") {
      store.clear()
      promise.resolve(null)
    }
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
