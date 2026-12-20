// The real modules: NativeModules.PV* with typed events. The app builds this once (App.tsx); tests and Storybook-like screens use fakes.ts,
// which returns the same shape.

import { NativeEventEmitter, NativeModules } from 'react-native'
import { CONTRACT } from './contract'
import type { BuildConfigValues, ModuleName, Native, NativeEvents, PVDeviceConstants } from './contract'
import { typedEvents } from './events'
import type { TypedEvents } from './events'

/** What the app is built on: the modules, their events, and the build-time values. */
export interface NativeBundle {
  native: Native
  events: { [M in keyof NativeEvents]: TypedEvents<NativeEvents[M]> }
  buildConfig: BuildConfigValues
}

/** Thrown when a PV* module is missing: the JS bundle is running in a binary that does not have the Kotlin side (a wrong APK, or iOS). */
export class MissingNativeModule extends Error {
  constructor(readonly module: ModuleName) {
    super(`native module ${module} is not linked in this build`)
    this.name = 'MissingNativeModule'
  }
}

function mod<T>(name: ModuleName): T {
  const m = (NativeModules as Record<string, unknown>)[name]
  if (m === undefined || m === null) throw new MissingNativeModule(name)
  return m as T
}

export function realNative(): NativeBundle {
  const device = mod<Native['device'] & PVDeviceConstants>('PVDevice')
  const emitter = (name: ModuleName) => new NativeEventEmitter(mod<never>(name))
  return {
    native: {
      keystore: mod('PVKeystore'),
      secureStore: mod('PVSecureStore'),
      socket: mod('PVSocket'),
      telecom: mod('PVTelecom'),
      foreground: mod('PVForeground'),
      device,
      push: mod('PVPush'),
    },
    events: {
      PVSocket: typedEvents('PVSocket', emitter('PVSocket')),
      PVTelecom: typedEvents('PVTelecom', emitter('PVTelecom')),
      PVPush: typedEvents('PVPush', emitter('PVPush')),
    },
    buildConfig: device.buildConfig,
  }
}

/** The module names, for diagnostics (the App screen lists them). */
export const MODULE_NAMES = Object.keys(CONTRACT) as ModuleName[]
