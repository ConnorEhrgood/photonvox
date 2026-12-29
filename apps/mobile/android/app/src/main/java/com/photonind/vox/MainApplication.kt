package com.photonind.vox

import android.app.Application
import androidx.appcompat.app.AppCompatDelegate
import com.facebook.react.PackageList
import com.facebook.react.ReactApplication
import com.facebook.react.ReactHost
import com.facebook.react.ReactNativeApplicationEntryPoint.loadReactNative
import com.facebook.react.defaults.DefaultReactHost.getDefaultReactHost
import com.photonind.vox.modules.PhotonVoxPackage

class MainApplication : Application(), ReactApplication {

  override val reactHost: ReactHost by lazy {
    getDefaultReactHost(
      context = applicationContext,
      packageList =
        PackageList(this).packages.apply {
          // The PV* native modules (docs/A3-ANDROID.md, apps/mobile/src/native/contract.ts).
          add(PhotonVoxPackage())
        },
      // React Native's default is "on in every debug build", and then the app runs whatever a server on the phone's localhost hands it. A demo
      // APK is a debug build, so this is on only when the build asked for a dev server (-PpvDevServer).
      useDevSupport = BuildConfig.PV_DEV_SERVER,
    )
  }

  override fun onCreate() {
    super.onCreate()
    // The app is dark only (res/values/styles.xml). Night mode stays on whatever the phone's setting, so React Native gives the navigation
    // bar light icons and every system-drawn part (a dialog, a text menu) is dark too.
    AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_YES)
    loadReactNative(this)
  }
}
