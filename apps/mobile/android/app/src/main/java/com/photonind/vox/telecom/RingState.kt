package com.photonind.vox.telecom

import android.app.ActivityManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings

/**
 * Whether an incoming call can be heard and seen on this phone (December audit, APP-5). The ringtone is the sound of the "Incoming calls" notification
 * channel, so a person who turned notifications or that channel off hears nothing; Android tells the app, and nobody else. Reads only: nothing is asked.
 */
object RingState {
  /** The channel as it is now: `off` (blocked), `silent` (shown without a sound) or `ok`. */
  fun channel(importance: Int, hasSound: Boolean): String = when {
    importance == NotificationManager.IMPORTANCE_NONE -> "off"
    importance < NotificationManager.IMPORTANCE_DEFAULT || !hasSound -> "silent"
    else -> "ok"
  }

  /**
   * Android 11 and later take an app's permissions away when it was not used for some months, and from Android 12 on they also stop it: no push, no
   * notification, so no call (docs/A3-RINGING-AND-911.md section 3). A call that Telecom hands to this app counts as use, a push alone does not.
   * `off`: the person switched that off for this app.
   */
  private fun pauseIfUnused(context: Context): String = when {
    Build.VERSION.SDK_INT < Build.VERSION_CODES.R -> "off"
    try { context.packageManager.isAutoRevokeWhitelisted } catch (e: Exception) { true } -> "off" // a phone that can't say claims nothing
    else -> "on"
  }

  fun read(context: Context, canUseFullScreenIntent: Boolean): Map<String, Any?> {
    val nm = context.getSystemService(NotificationManager::class.java)
    // Made here if no call has rung yet, so that it has a state to read and a page in the phone's settings.
    val ch: NotificationChannel? = IncomingCallNotifier.ensureChannel(nm)
    val am = context.getSystemService(ActivityManager::class.java)
    return mapOf(
      "notifications" to PermissionPlan.state(nm.areNotificationsEnabled()),
      "channel" to if (ch == null) "ok" else channel(ch.importance, ch.sound != null),
      "fullScreenIntent" to PermissionPlan.state(canUseFullScreenIntent),
      "background" to if (Build.VERSION.SDK_INT >= 28 && am.isBackgroundRestricted) "restricted" else "ok",
      "stayConnected" to ForegroundController.isStaying(),
      "pauseIfUnused" to pauseIfUnused(context),
    )
  }

  /** The settings page that turns `what` on again, then the app's own page, which every phone has. Null for something this app has no page for. */
  fun settings(context: Context, what: String): List<Intent>? {
    val pkg = context.packageName
    val app = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", pkg, null))
    val notifications = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, pkg)
    return when (what) {
      "notifications" -> listOf(notifications, app)
      "channel" -> listOf(
        Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, pkg)
          .putExtra(Settings.EXTRA_CHANNEL_ID, IncomingCallNotifier.CHANNEL),
        notifications, app,
      )
      "full_screen" -> if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
        listOf(Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.fromParts("package", pkg, null)), app)
      } else {
        listOf(app)
      }
      "background", "unused" -> listOf(app) // the switch for `unused` is on this page (Android 11: under Permissions)
      else -> null
    }
  }

  /** Opens the first of `pages` this phone has. */
  fun open(context: Context, pages: List<Intent>): Boolean {
    for (page in pages) {
      try {
        context.startActivity(page.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return true
      } catch (e: ActivityNotFoundException) {
        // a ROM without that page: the next one
      } catch (e: SecurityException) {
        // the same
      }
    }
    return false
  }
}
