package com.photonind.vox.modules

import com.facebook.react.bridge.Promise

/**
 * What every M0 stub answers (docs/A3-ANDROID.md, "The Kotlin side"). The JS compiles and runs against these; a lane replaces a stub's
 * bodies and keeps its NAME, its @ReactMethod names and argument lists, and its EVENTS: __tests__/contract-drift.test.ts fails when the
 * Kotlin and src/native/contract.ts drift apart.
 */
const val NOT_IMPLEMENTED = "not_implemented"

fun Promise.notImplemented(module: String, method: String) {
  reject(NOT_IMPLEMENTED, "$module.$method is not implemented yet")
}
