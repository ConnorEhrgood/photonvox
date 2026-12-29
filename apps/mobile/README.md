# apps/mobile: the PhotonVox Android app

React Native 0.88 on top of `@photonvox/calling` (`packages/calling`), with Kotlin modules for what a phone needs: the device key, the socket with pinned certificates, ringing through Android's Telecom,
audio, push. Application id `com.photonind.vox`, Android 8.0 or newer. There is no iOS project.

**State:** built. There is no release key, so no release build exists yet ([ANDROID-RELEASE.md](../../docs/ANDROID-RELEASE.md)).

| Path | What |
|---|---|
| `src/screens/`, `src/ui/` | The screens and their parts |
| `src/calling/` | The hub: it holds the calling engine and drives ringing, network changes and reports |
| `src/pairing/`, `src/auth/` | Adding the phone by pairing code, or with PhotonID |
| `src/emergency/` | The 911 notice. **Its words are a legal text: not to be changed as part of other work** |
| `src/native/` | The contract with the Kotlin modules (`contract.ts`) and fakes for the tests |
| `android/app/src/` | The Kotlin modules and their JVM tests |
| `scripts/` | Building the demo and release APKs |

## Build and test

```bash
npm ci
npm run typecheck
npm test                        # Jest, over the fakes

make test-mobile                # from the repository's root: the above, then the Gradle build and the JVM tests
```

Node 22.13 or newer. Gradle needs JDK 21 and an Android SDK with platform 37, found in `$JAVA_HOME` and `$ANDROID_HOME` or in `~/opt/jdk21` and `~/opt/android-sdk`; without them `make test-mobile` runs the
JavaScript half and says it skipped the rest. Nothing here runs on a device: calls, ringing and push are checked on a real phone by hand.

**A build to try on our own phones:** `scripts/build-demo-apk.sh` writes `dist/photonvox-demo.apk`, a debug build that points at staging unless told otherwise (`--api-origin`, `--gateway-url`, `--pins`).
**A release:** `scripts/build-release-apk.sh`, only as in [ANDROID-RELEASE.md](../../docs/ANDROID-RELEASE.md).

## Worth knowing

- `android/app/debug.keystore` is Android's standard public debug key (password `android`). It is in the repository on purpose, so that every machine's debug build updates the last. It signs no release:
  Gradle refuses it. Real keys and `google-services.json` are never committed.
- Without `android/app/google-services.json` the app builds without push and rings only while it is open.
- A new native method goes into `contract.ts`, the Kotlin module, `fakes.ts` and [A3-ANDROID.md](../../docs/A3-ANDROID.md) together; a test compares them.
- 911 is never delayed or refused by the app: [A3-RINGING-AND-911.md](../../docs/A3-RINGING-AND-911.md).
