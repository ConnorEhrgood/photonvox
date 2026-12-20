package com.photonind.vox.telecom

/**
 * When MainActivity may show over the lock screen and wake the screen: only while a call exists (ringing, or answered from the lock
 * screen), never for an ordinary launch, so the People list, history and settings are not reachable over the keyguard. Pure, so the
 * JVM tests state the rule; MainActivity applies it.
 */
object LockScreenPolicy {
  fun showOverLockScreen(callCount: Int): Boolean = callCount > 0
}
