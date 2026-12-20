package com.photonind.vox.modules

import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider

/** Registers the seven PV* modules (docs/A3-ANDROID.md). A lane replaces a module's class, never this list. */
class PhotonVoxPackage : BaseReactPackage() {

  companion object {
    /** Module name -> its class, in the contract's order. */
    val MODULES: Map<String, Class<out NativeModule>> = linkedMapOf(
      PVKeystoreModule.NAME to PVKeystoreModule::class.java,
      PVSecureStoreModule.NAME to PVSecureStoreModule::class.java,
      PVSocketModule.NAME to PVSocketModule::class.java,
      PVTelecomModule.NAME to PVTelecomModule::class.java,
      PVForegroundModule.NAME to PVForegroundModule::class.java,
      PVDeviceModule.NAME to PVDeviceModule::class.java,
      PVPushModule.NAME to PVPushModule::class.java,
    )
  }

  override fun getModule(name: String, reactContext: ReactApplicationContext): NativeModule? = when (name) {
    PVKeystoreModule.NAME -> PVKeystoreModule(reactContext)
    PVSecureStoreModule.NAME -> PVSecureStoreModule(reactContext)
    PVSocketModule.NAME -> PVSocketModule(reactContext)
    PVTelecomModule.NAME -> PVTelecomModule(reactContext)
    PVForegroundModule.NAME -> PVForegroundModule(reactContext)
    PVDeviceModule.NAME -> PVDeviceModule(reactContext)
    PVPushModule.NAME -> PVPushModule(reactContext)
    else -> null
  }

  override fun getReactModuleInfoProvider(): ReactModuleInfoProvider = ReactModuleInfoProvider {
    MODULES.mapValues { (name, cls) ->
      ReactModuleInfo(name, cls.name, false, false, false, false)
    }
  }
}
