// Facts about the Android project the demo and the release depend on, read from its files (nothing can run an emulator here).

import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const ANDROID = join(__dirname, '../android')
const read = (p: string): string => readFileSync(join(ANDROID, p), 'utf8')

describe('the Android project', () => {
  test('application id, label and minSdk', () => {
    const gradle = read('app/build.gradle')
    expect(gradle).toContain('applicationId "com.photonind.vox"')
    expect(read('build.gradle')).toContain('minSdkVersion = 26')
    expect(read('app/src/main/res/values/strings.xml')).toContain('<string name="app_name">PhotonVox</string>')
  })

  test('cleartext is allowed in debug builds only', () => {
    expect(read('app/src/main/AndroidManifest.xml')).toContain('android:usesCleartextTraffic="false"')
    expect(read('app/src/main/AndroidManifest.xml')).not.toContain('networkSecurityConfig')
    expect(read('app/src/debug/AndroidManifest.xml')).toContain('android:networkSecurityConfig="@xml/network_security_config_debug"')
    expect(read('app/src/debug/res/xml/network_security_config_debug.xml')).toContain('cleartextTrafficPermitted="true"')
    // no network security config under main or release
    for (const dir of ['main', 'release']) expect(existsSync(join(ANDROID, `app/src/${dir}/res/xml`))).toBe(false)
  })

  test('Firebase is applied only when google-services.json exists', () => {
    const gradle = read('app/build.gradle')
    expect(gradle).toMatch(/def firebaseConfigured = file\("google-services.json"\).exists\(\)\s+if \(firebaseConfigured\) \{\s+apply plugin: "com.google.gms.google-services"/)
    expect(gradle).toMatch(/if \(firebaseConfigured\) \{\s+implementation platform\("com.google.firebase:firebase-bom/)
    expect(readFileSync(join(__dirname, '../.gitignore'), 'utf8')).toContain('android/app/google-services.json')
  })

  test('both push source sets define the same service', () => {
    for (const set of ['firebase', 'nofirebase']) {
      expect(read(`app/src/${set}/java/com/photonind/vox/push/PhotonMessagingService.kt`)).toContain('class PhotonMessagingService')
    }
    expect(read('app/src/main/AndroidManifest.xml')).toContain('android:name=".push.PhotonMessagingService"')
  })

  test('the permissions the modules will need are declared', () => {
    const manifest = read('app/src/main/AndroidManifest.xml')
    for (const p of [
      'RECORD_AUDIO', 'MODIFY_AUDIO_SETTINGS', 'BLUETOOTH_CONNECT', 'MANAGE_OWN_CALLS', 'POST_NOTIFICATIONS', 'USE_FULL_SCREEN_INTENT',
      'READ_PHONE_STATE', 'FOREGROUND_SERVICE', 'FOREGROUND_SERVICE_MICROPHONE', 'FOREGROUND_SERVICE_PHONE_CALL',
    ]) {
      expect(manifest).toContain(`android:name="android.permission.${p}"`)
    }
    expect(manifest).toContain('android:foregroundServiceType="microphone|phoneCall"')
    expect(manifest).toContain('android:permission="android.permission.BIND_TELECOM_CONNECTION_SERVICE"')
    expect(manifest).not.toContain('ACTION_CALL')
    expect(manifest).not.toContain('android.permission.CALL_PHONE')
  })

  test('the pairing link opens MainActivity: one VIEW filter, scheme photonvox, host pair, no wildcard host, no camera permission', () => {
    const manifest = read('app/src/main/AndroidManifest.xml')
    const filters = [...manifest.matchAll(/<intent-filter>([\s\S]*?)<\/intent-filter>/gu)].map((m) => m[1] ?? '')
    const view = filters.filter((f) => f.includes('android.intent.action.VIEW'))
    expect(view).toHaveLength(1)
    const f = view[0] ?? ''
    expect(f).toContain('android.intent.category.BROWSABLE')
    expect(f).toContain('android.intent.category.DEFAULT')
    const data = [...f.matchAll(/<data\s([^>]*)\/>/gu)].map((m) => (m[1] ?? '').replace(/\s+/gu, ' ').trim())
    expect(data).toEqual(['android:scheme="photonvox" android:host="pair"'])
    // it sits inside the MainActivity element
    const activity = manifest.slice(manifest.indexOf('<activity'), manifest.indexOf('</activity>'))
    expect(activity).toContain('android:scheme="photonvox"')
    expect(activity).toContain('android:name=".MainActivity"')
    // no scanner in the app: the link opens from the system camera or a pasted link
    expect(manifest).not.toContain('android.permission.CAMERA')
  })
})
