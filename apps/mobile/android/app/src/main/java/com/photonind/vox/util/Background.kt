package com.photonind.vox.util

import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * A named single-thread executor. Keystore and disk work never runs on the main thread or on the React native-modules queue: StrongBox
 * operations take hundreds of milliseconds. One thread per module keeps a module's calls in the order JS made them.
 */
object Background {
  fun single(name: String): ExecutorService = Executors.newSingleThreadExecutor { r -> Thread(r, name).apply { isDaemon = true } }
}
