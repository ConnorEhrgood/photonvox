package com.photonind.vox.telecom

import android.content.Context
import android.content.Intent

/**
 * Starts and stops [PhotonForegroundService] for calls and for the demo's "stay connected" mode, following [ForegroundPolicy]. A call
 * keeps the service up from the moment Telecom is told of it until it ends; stay-connected keeps it up until PVForeground.stop.
 */
object ForegroundController {
  private var policy = ForegroundPolicy()
  @Volatile private var stayTitle = "PhotonVox"
  @Volatile private var stayText = "Connected for calls"

  /** Tests only. */
  fun resetForTest() {
    policy = ForegroundPolicy()
  }

  /** Start (or update) for "stay connected". Throws what startForegroundService throws (the app is not allowed to start one now). */
  fun stayConnected(ctx: Context, title: String, text: String) {
    stayTitle = title.ifBlank { "PhotonVox" }
    stayText = text.ifBlank { "Connected for calls" }
    stay(ctx, bootJs = false)
    StayConnected.remember(ctx, stayTitle, stayText)
  }

  /** "Stay connected" again after the process ended, with nobody in front: the service comes back and boots JS. Throws like [stayConnected]. */
  fun restore(ctx: Context) {
    StayConnected.words(ctx).let { (title, text) -> stayTitle = title; stayText = text }
    stay(ctx, bootJs = true)
  }

  private fun stay(ctx: Context, bootJs: Boolean) {
    val already = policy.staying()
    policy.stayConnected(true)
    try {
      start(ctx, bootJs)
    } catch (e: Exception) {
      // Not started, so not staying: a later call or stop sees the truth. A service that already runs is not stopped because it could not be started twice
      // (JS asks again once it is up, which after an update or a killed process happens in the background).
      if (!already && policy.stayConnected(false) == ForegroundPolicy.Step.STOP) runCatching { stop(ctx) }
      throw e
    }
  }

  /** Android started the service again by itself (it had ended the process): it stands for "stay connected", which this new process does not know yet. */
  fun restarted(ctx: Context): Pair<String, String> {
    policy.stayConnected(true)
    return StayConnected.words(ctx).also { (title, text) -> stayTitle = title; stayText = text }
  }

  /** The service ran and the system accepted no foreground type: "stay connected" is not in force (calls still count, they may retry). */
  fun serviceRefused() {
    policy.stayConnected(false)
  }

  /** Whether "stay connected" is in force: false when it is off, and when the system would not run the service. */
  fun isStaying(): Boolean = policy.staying()

  fun stopStaying(ctx: Context) {
    StayConnected.forget(ctx)
    if (policy.stayConnected(false) == ForegroundPolicy.Step.STOP) stop(ctx)
  }

  /** A call began. Never throws: a service Android will not start now only means the process is not pinned. */
  fun callStarted(ctx: Context) {
    policy.callStarted()
    runCatching { start(ctx) }
  }

  /** Keeps the process for `ms` (a push that JS will take over): a call that counts, then ends by itself. */
  fun pin(ctx: Context, ms: Long) {
    callStarted(ctx)
    android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({ callEnded(ctx) }, ms)
  }

  fun callEnded(ctx: Context) {
    if (policy.callEnded() == ForegroundPolicy.Step.STOP) stop(ctx)
  }

  /** Starts the service again so it can take the microphone type now that the app is in front (see [ForegroundTypes]). */
  fun refresh(ctx: Context) {
    if (policy.wanted()) runCatching { start(ctx) }
  }

  private fun start(ctx: Context, bootJs: Boolean = false) {
    val i = Intent(ctx, PhotonForegroundService::class.java).setAction(PhotonForegroundService.ACTION_START)
      .putExtra(PhotonForegroundService.EXTRA_TITLE, stayTitle).putExtra(PhotonForegroundService.EXTRA_TEXT, stayText)
      .putExtra(PhotonForegroundService.EXTRA_BOOT_JS, bootJs)
    ctx.startForegroundService(i)
  }

  private fun stop(ctx: Context) {
    ctx.stopService(Intent(ctx, PhotonForegroundService::class.java))
  }
}
