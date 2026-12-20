package com.photonind.vox.telecom

import android.media.AudioManager
import android.media.ToneGenerator

/** A tone that plays until stopped. The real one is [AndroidToneSink]; the JVM tests count starts and stops on a fake. */
interface ToneSink {
  fun start()
  fun stop()
  fun release()
}

/**
 * The ringback an outgoing call plays while the far end rings and sends no early media (PVTelecom.setRingback; the JS hub turns it on
 * and off from the engine's `ringback` tone). Idempotent both ways; a tone that cannot be made (no audio) is silence, never an error.
 */
class Ringback(private val make: () -> ToneSink?) {
  private var sink: ToneSink? = null

  @Synchronized fun set(on: Boolean) {
    if (on) {
      if (sink == null) sink = try { make()?.also { it.start() } } catch (e: RuntimeException) { null }
    } else {
      val s = sink ?: return
      sink = null
      try { s.stop() } catch (e: RuntimeException) { /* already gone */ }
      try { s.release() } catch (e: RuntimeException) { /* already gone */ }
    }
  }

  @Synchronized fun isOn(): Boolean = sink != null
}

/** The country's ringback (TONE_SUP_RINGTONE) on the voice-call stream, so it follows the call's own route (earpiece, speaker, Bluetooth). */
class AndroidToneSink private constructor(private val gen: ToneGenerator) : ToneSink {
  override fun start() {
    gen.startTone(ToneGenerator.TONE_SUP_RINGTONE)
  }

  override fun stop() {
    gen.stopTone()
  }

  override fun release() {
    gen.release()
  }

  companion object {
    const val VOLUME = 70 // 0..100, of the voice-call stream

    fun create(): ToneSink? = try {
      AndroidToneSink(ToneGenerator(AudioManager.STREAM_VOICE_CALL, VOLUME))
    } catch (e: RuntimeException) {
      null // ToneGenerator throws when the audio system cannot make one
    }
  }
}
