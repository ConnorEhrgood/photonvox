package com.photonind.vox

import com.photonind.vox.telecom.Ringback
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The ringback's own rules, on the JVM: idempotent, and a tone that cannot be made or throws is silence, never an error. */
class RingbackTest {
  @Test
  fun startsOnceStopsOnceAndCanStartAgain() {
    val sinks = ArrayList<FakeSink>()
    val r = Ringback { FakeSink().also { sinks.add(it) } }
    assertFalse(r.isOn())
    r.set(false) // nothing playing
    r.set(true)
    r.set(true)
    assertTrue(r.isOn())
    assertEquals(1, sinks.size)
    r.set(false)
    r.set(false)
    assertFalse(r.isOn())
    assertEquals(listOf("start", "stop", "release"), sinks[0].log)
    r.set(true)
    assertEquals(2, sinks.size)
  }

  @Test
  fun aToneThatCannotBeMadeOrThrowsIsSilence() {
    val none = Ringback { null }
    none.set(true)
    assertFalse(none.isOn())
    none.set(false)
    val throwingStart = Ringback { object : com.photonind.vox.telecom.ToneSink {
      override fun start() = throw IllegalStateException("no audio")
      override fun stop() {}
      override fun release() {}
    } }
    throwingStart.set(true)
    assertFalse(throwingStart.isOn())
    val throwingStop = Ringback { object : com.photonind.vox.telecom.ToneSink {
      override fun start() {}
      override fun stop() = throw IllegalStateException("gone")
      override fun release() = throw IllegalStateException("gone")
    } }
    throwingStop.set(true)
    assertTrue(throwingStop.isOn())
    throwingStop.set(false)
    assertFalse(throwingStop.isOn())
  }
}
