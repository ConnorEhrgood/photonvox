package com.photonind.vox

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import com.facebook.react.ReactActivity
import com.facebook.react.ReactActivityDelegate
import com.facebook.react.defaults.DefaultNewArchitectureEntryPoint.fabricEnabled
import com.facebook.react.defaults.DefaultReactActivityDelegate
import com.photonind.vox.telecom.LockScreenPolicy
import com.photonind.vox.telecom.TelecomController

class MainActivity : ReactActivity() {

  // The Answer action of the incoming-call notification opens this activity with the call id: tell PVTelecom (the event waits for JS
  // if the bundle has not loaded yet). The lock screen shows this activity through the notification's full-screen intent, and only
  // while a call exists (LockScreenPolicy): the flags follow the calls, so the app is not reachable over the keyguard otherwise.
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    applyLockScreen()
    TelecomController.get(this).onCallsChanged = { runOnUiThread { applyLockScreen() } }
    if (savedInstanceState == null) TelecomController.get(this).handleIntent(intent)
  }

  override fun onNewIntent(intent: Intent) {
    applyLockScreen() // before the activity comes to the front
    super.onNewIntent(intent)
    setIntent(intent)
    TelecomController.get(this).handleIntent(intent)
  }

  override fun onDestroy() {
    TelecomController.get(this).onCallsChanged = null
    super.onDestroy()
  }

  @Suppress("DEPRECATION")
  private fun applyLockScreen() {
    val on = LockScreenPolicy.showOverLockScreen(TelecomController.get(this).callCount())
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
      setShowWhenLocked(on)
      setTurnScreenOn(on)
    } else {
      val flags = WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
      if (on) window.addFlags(flags) else window.clearFlags(flags)
    }
  }

  /**
   * Returns the name of the main component registered from JavaScript. This is used to schedule
   * rendering of the component.
   */
  override fun getMainComponentName(): String = "PhotonVox"

  /**
   * Returns the instance of the [ReactActivityDelegate]. We use [DefaultReactActivityDelegate]
   * which allows you to enable New Architecture with a single boolean flags [fabricEnabled]
   */
  override fun createReactActivityDelegate(): ReactActivityDelegate =
      DefaultReactActivityDelegate(this, mainComponentName, fabricEnabled)
}
