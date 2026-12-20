package com.photonind.vox.modules

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.photonind.vox.keystore.AndroidDeviceKeys
import com.photonind.vox.keystore.DeviceKeys
import com.photonind.vox.keystore.SignatureCodec
import com.photonind.vox.util.B64Url
import com.photonind.vox.util.Background
import java.util.concurrent.ExecutorService

/**
 * PVKeystore (docs/A3-ANDROID.md, src/native/contract.ts): the device's P-256 key in the Android Keystore. The private half never leaves
 * it. The module is glue: DeviceKeys makes and signs, SignatureCodec converts DER to P1363. Nothing here logs a key, a signature or data.
 */
class PVKeystoreModule(
  context: ReactApplicationContext,
  private val keys: DeviceKeys = AndroidDeviceKeys(),
  private val executor: ExecutorService = Background.single("pv-keystore"),
) : ReactContextBaseJavaModule(context) {
  companion object {
    const val NAME = "PVKeystore"
    /** Emitted as "PVKeystore.<event>" through PVEvents. */
    val EVENTS = emptyList<String>()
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
          promise.reject("keystore_error", "$what failed: ${e.javaClass.simpleName}")
        }
      }
    } catch (e: java.util.concurrent.RejectedExecutionException) {
      promise.reject("keystore_error", "$what failed: module closed")
    }
  }

  @ReactMethod
  fun ensureKey(alias: String, promise: Promise) {
    if (alias.isEmpty()) return promise.reject("bad_alias", "alias is empty")
    run(promise, "ensureKey") {
      val spki = keys.ensure(alias)
      promise.resolve(Payloads.map("publicKeySpki" to B64Url.encode(spki)))
    }
  }

  @ReactMethod
  fun sign(alias: String, dataBase64Url: String, promise: Promise) {
    val data = B64Url.decode(dataBase64Url) ?: return promise.reject("bad_data", "data is not base64url")
    run(promise, "sign") {
      val der = keys.signDer(alias, data)
      if (der == null) {
        promise.reject("no_key", "no key for this alias")
        return@run
      }
      val p1363 = SignatureCodec.derToP1363(der)
      if (p1363 == null) promise.reject("sign_failed", "the Keystore returned a signature that is not P-256 DER")
      else promise.resolve(B64Url.encode(p1363))
    }
  }

  @ReactMethod
  fun hasKey(alias: String, promise: Promise) {
    run(promise, "hasKey") { promise.resolve(keys.has(alias)) }
  }

  @ReactMethod
  fun deleteKey(alias: String, promise: Promise) {
    run(promise, "deleteKey") {
      keys.delete(alias)
      promise.resolve(null)
    }
  }

  // NativeEventEmitter calls these on a module it wraps; events themselves go through PVEvents.
  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}
