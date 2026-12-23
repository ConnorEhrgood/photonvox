// The Kotlin stubs and src/native/contract.ts must say the same thing: module names, @ReactMethod names and event names. A lane that
// renames a method in one place fails here, not on a phone.

import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { CONTRACT } from '../src/native/contract'
import type { ModuleName } from '../src/native/contract'
import { createFakeNative, stubNative } from '../src/native/fakes'

const MODULES_DIR = join(__dirname, '../android/app/src/main/java/com/photonind/vox/modules')
const NAMES = Object.keys(CONTRACT) as ModuleName[]
const kotlin = (name: ModuleName): string => readFileSync(join(MODULES_DIR, `${name}Module.kt`), 'utf8')

const reactMethods = (src: string): string[] =>
  [...src.matchAll(/@ReactMethod\s+fun\s+(\w+)\(/g)].map((m) => m[1]).filter((n) => n !== 'addListener' && n !== 'removeListeners')

describe('the Kotlin modules match contract.ts', () => {
  test.each(NAMES)('%s: its class, its name, its methods, its events', (name) => {
    const src = kotlin(name)
    expect(src).toContain(`class ${name}Module(`)
    expect(src).toMatch(new RegExp(`const val NAME = "${name}"`))
    expect(reactMethods(src)).toEqual([...CONTRACT[name].methods])
    const events = /val EVENTS = listOf\(([^)]*)\)/.exec(src)?.[1] ?? ''
    expect([...events.matchAll(/"(\w+)"/g)].map((m) => m[1])).toEqual([...CONTRACT[name].events])
  })

  test('every method takes a Promise last (a classic module resolves through it)', () => {
    for (const name of NAMES) {
      const sigs = [...kotlin(name).matchAll(/@ReactMethod\s+fun\s+(\w+)\(([^)]*)\)/g)]
      for (const [, method, args] of sigs) {
        if (method === 'addListener' || method === 'removeListeners') continue
        expect(`${name}.${method}(${args})`).toMatch(/promise: Promise\)$/)
      }
    }
  })

  test('PhotonVoxPackage registers exactly these modules', () => {
    const src = readFileSync(join(MODULES_DIR, 'PhotonVoxPackage.kt'), 'utf8')
    const registered = [...src.matchAll(/(\w+)Module\.NAME to \w+Module::class\.java/g)].map((m) => m[1])
    expect(registered).toEqual(NAMES)
    const handled = [...src.matchAll(/(\w+)Module\.NAME -> \w+Module\(reactContext\)/g)].map((m) => m[1])
    expect(handled).toEqual(NAMES)
  })

  test('PVDevice exports buildConfig as its constants', () => {
    const src = kotlin('PVDevice')
    expect(src).toContain('override fun getConstants()')
    for (const key of ['apiOrigin', 'gatewayUrl', 'gatewaySpkiPins', 'firebaseConfigured', 'debug', 'versionName', 'versionCode', 'commit', 'oidcIssuer', 'oidcClientId', 'oidcProject', 'oidcRedirectHost']) {
      expect(src).toContain(`"${key}" to`)
    }
  })

  test('no module is a stub any more: nothing answers not_implemented', () => {
    // M0's stubs rejected every call with 'not_implemented'; the N lane replaced them all (docs/A3-ANDROID.md, "As built: native").
    for (const name of NAMES) expect(kotlin(name)).not.toMatch(/notImplemented\(/)
    // the code itself stays in the contract for the JS stub (fakes.ts stubNative) and for a future module that is not built yet
    expect(readFileSync(join(MODULES_DIR, 'NotImplemented.kt'), 'utf8')).toContain('const val NOT_IMPLEMENTED = "not_implemented"')
  })
})

describe('the JS fakes cover the contract', () => {
  const MODULE_KEY: Record<ModuleName, keyof ReturnType<typeof createFakeNative>['native']> = {
    PVKeystore: 'keystore', PVSecureStore: 'secureStore', PVSocket: 'socket', PVTelecom: 'telecom', PVForeground: 'foreground', PVDevice: 'device',
    PVPush: 'push',
  }
  test.each(NAMES)('%s: the fake and the stub have every method', (name) => {
    for (const bundle of [createFakeNative(), stubNative()]) {
      const impl = bundle.native[MODULE_KEY[name]] as unknown as Record<string, unknown>
      expect(Object.keys(impl).sort()).toEqual([...CONTRACT[name].methods].sort())
    }
  })
})
