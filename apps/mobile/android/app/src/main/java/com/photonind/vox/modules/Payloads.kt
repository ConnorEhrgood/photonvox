package com.photonind.vox.modules

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.WritableArray
import com.facebook.react.bridge.WritableMap

/**
 * Plain Kotlin values -> the bridge's maps and arrays. The factories exist so JVM tests, which cannot load React's native library, can
 * swap in JavaOnlyMap and JavaOnlyArray (they implement the same interfaces).
 */
object Payloads {
  @JvmField @Volatile var newMap: () -> WritableMap = { Arguments.createMap() }
  @JvmField @Volatile var newArray: () -> WritableArray = { Arguments.createArray() }

  fun map(vararg pairs: Pair<String, Any?>): WritableMap = fromMap(mapOf(*pairs))

  fun fromMap(values: Map<String, Any?>): WritableMap {
    val out = newMap()
    for ((k, v) in values) {
      when (v) {
        null -> out.putNull(k)
        is String -> out.putString(k, v)
        is Boolean -> out.putBoolean(k, v)
        is Int -> out.putInt(k, v)
        is Long -> out.putDouble(k, v.toDouble())
        is Double -> out.putDouble(k, v)
        is Map<*, *> -> out.putMap(k, fromMap(v.entries.associate { it.key.toString() to it.value }))
        is List<*> -> out.putArray(k, fromList(v))
        else -> out.putString(k, v.toString())
      }
    }
    return out
  }

  fun fromList(values: List<Any?>): WritableArray {
    val out = newArray()
    for (v in values) {
      when (v) {
        null -> out.pushNull()
        is String -> out.pushString(v)
        is Boolean -> out.pushBoolean(v)
        is Int -> out.pushInt(v)
        is Long -> out.pushDouble(v.toDouble())
        is Double -> out.pushDouble(v)
        is Map<*, *> -> out.pushMap(fromMap(v.entries.associate { it.key.toString() to it.value }))
        is List<*> -> out.pushArray(fromList(v))
        else -> out.pushString(v.toString())
      }
    }
    return out
  }
}
