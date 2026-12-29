# Releasing the PhotonVox Android app

How a build that customers may install is made, what its version says, and how the gateway's certificate is renewed without cutting phones off. How the
app itself works is in [A3-ANDROID.md](A3-ANDROID.md). Written for the December 2026 audit (APP-1, APP-8, APP-9).

**State (2026-12-22):** the build and its checks are ready. **There is no release key yet**, so no release can be made: making it, and deciding where it
is kept, is Connor's step (section 2). The success path of signing has not been run, only the refusals.

## 1. Two kinds of build

| | Demo (`build-demo-apk.sh`) | Release (`build-release-apk.sh`) |
|---|---|---|
| Signed with | Android's public debug key. Anyone can sign with it, so anyone can make an "update" | Photon's own key, kept outside the repo |
| Debuggable | Yes: whoever holds the unlocked phone and a cable can read the app's data | No |
| Made from | Whatever is in the working copy; the version then says `-dirty` | A commit, with nothing uncommitted |
| Plain http to the server | Allowed | Refused |
| For | A demo on our own test phone | Anyone else's phone, and any phone that carries real calls |

Without the release key, Gradle refuses to package a release at all (`assembleRelease`, `bundleRelease`, `installRelease`). It also refuses the debug key
and a key inside the repo. There is no fallback. `scripts/check-release-refused.sh` proves it and runs with `make test-mobile`.

React Native's developer support, which loads code from a server on the phone's own localhost, is off in every build unless it was built with
`-PpvDevServer`. It used to be on in demo builds.

## 2. The release key (Connor)

One key signs every release for the life of the app. **If it is lost, no phone can be updated again**: every phone has to uninstall, install and pair.
If it is stolen, someone else can make an update that phones accept. So: one key, made once, in at least two safe places, never in the repo.

1. On the machine that will make releases, outside the repo, put a long random password in a file (mode 600, one line).
2. Make the key: `keytool -genkeypair -keystore <keystore file> -storetype PKCS12 -alias photonvox -keyalg RSA -keysize 4096 -validity 10950 -dname "CN=Photon Industries" -storepass:file <password file>`
   (check the company's legal name first; it is shown to anyone who looks at the APK). Mode 600.
3. Copy both files to the two other places, and check that a copy opens: `keytool -list -keystore <copy> -storepass:file <password file>`.
4. Write the certificate's SHA-256 here, so any APK can be checked against it: `<not made yet>`.

Google Play signs the final app itself and takes an "upload key" from us. If the app goes to Play, this key can be the one Play signs with, so that a
phone that got the APK from us can also update from Play. Decide that when the Play account is set up.

## 3. Making a release

```bash
apps/mobile/scripts/build-release-apk.sh \
  --api-origin https://<vox-api> --gateway-url wss://<gateway>/v1/device \
  --pins <the gateway key's pin>,<the spare key's pin> \
  --keystore <keystore file> --password-file <password file> \
  --oidc-issuer https://id.photonind.com --oidc-client-id <id> --oidc-project <id>
```

(`--oidc-redirect-host <host>` once the verified sign-in link is set up: [A3-SIGNIN.md](A3-SIGNIN.md) section 6.)

Add `--dry-run` to check everything without building. The script refuses: uncommitted changes, a missing key, a key or password file inside the repo,
plain http, fewer than two different pins (or `--no-pins`, section 5), a 911 notice that is still a draft (`src/emergency/notice.ts`; `--draft-911-text` is for a
build that stays on our own phones), and a missing `google-services.json` (without it the app rings only while it is
open; `--without-push` says that is meant). When Gradle is done it checks the APK itself: a valid signature by exactly one key that is not the debug key,
not debuggable, the right app id, and the version code of this commit. Only then is it copied to `dist/`. It prints the path, size, SHA-256, version,
commit and the certificate's SHA-256; compare the last one with section 2.

`build-release-apk.sh --check-apk <file>` runs the same checks on an APK made from this commit: it needs a clean tree and refuses an APK with another
commit's version code. A release the script refuses is deleted, so no signed APK is left behind.

**The open-source notices.** Last, the script runs `make-notices.mjs --check --android --release` on the APK. It refuses when the list inside the APK
is not the one this tree makes, when the APK holds a file or a native library the notices do not account for, and while the page's sentence ("Each
component is listed with its license") is not yet true for something: each such thing is in a gap group in `apps/mobile/notices/upstream/manifest.json`.
A refusal prints one line per open group: what it is, why it is not yet true, and what would close it. A group is closed by doing what the line says
(then `node apps/mobile/scripts/make-notices.mjs --android` and a commit), or accepted with a plain mark in the group: `"accepted": true` and
`"covers"`, plus `"under": "policy"` where the listing policy applies. An acceptance holds only for what the group held when it was accepted
(its digest covers everything the page shows of each member, its texts by their words, its manifest entry with the files named "the same as"
it, and the APK files tied to it), and `make-notices.mjs` pins the accepted groups, their digests, policy marks and members, and the open
groups: a change to any of them needs a change to that pin, in a commit a reviewer reads, so the release script needs no test run for it.
The script cannot tell who marked a group or the pin; the review of every change to them is what holds it. The listing policy accepts a
small imperfection in how an item under a permissive license is listed; an item with no known license, or under a license with real
duties, needs the owner's decision before its group is marked accepted. Decisions are not recorded in this repository. How the notices are
made and checked: `apps/mobile/notices/upstream/FETCHING.md`.

**The first time on a phone that has a demo build:** Android refuses to update an app to a different signer. Sign out in the app, uninstall it, install the
release, pair again. That happens once per phone. A new pairing is a new device, so remove the old one in the web app if it is still listed.

## 4. Versions

The version code is the commit's time in UTC, `yyDDDHHMM` (263562221 is day 356 of 2026, 22:21). It always rises, so Android takes a newer build as an
update and refuses to go back. To go back, make a new commit that undoes the change. The commit's short hash is a part of the build. Settings, About
shows both, and the phone reports `0.1.0+<commit>` to vox-api and the gateway as its app version: the web app's device list then says which code a phone runs.
The name (`versionName` in `app/build.gradle`) is raised by hand.

The Gradle download is checked against its published SHA-256 (`gradle-wrapper.properties`). When Gradle is upgraded, take the new value from
`https://services.gradle.org/distributions/<file>.sha256`.

`.github/workflows/softphone.yml` runs the calling engine's tests, the app's tests and the Android build. It starts by hand only (Actions, Softphone, Run
workflow); Connor decides whether it also runs on every push.

## 5. The gateway's certificate and the phones' pins

The app connects only to a gateway that proves it holds a key the app knows. What it knows is the **pin**: a hash of the certificate's public key, public,
44 characters. Pins come from two places and the app takes both together: the build (`--pins`) and the pairing link (vox-api's `GATEWAY_PINS`). When pins
are set, the ordinary certificate check is not used, and an expired certificate is refused too.

**So a renewal is safe only if a phone knows the key of the new certificate.** If not, the phone can't connect: no calls, no ringing, and no internet 911
from it, until it gets a new build or is paired again.

### The normal renewal: the same key

1. Renew with the same private key (certbot: `--reuse-key`). The live gateway's renewal does this already; its certificate is due by 2027-03-20.
2. Before the new certificate goes to the gateway, compare its pin with the one in use:
   `openssl x509 -in <new certificate> -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64`.
   **Different: stop.** Do not install it. Use the steps under "changing the key".
3. Install it the usual way (`gateway/install.sh`), and make a test call from a pinned phone.

### The spare key

A second key, made now and used only if the first is lost or stolen. Phones must know its pin **before** it is needed.

1. Connor or whoever runs the gateway makes it on a machine that is not the gateway and keeps it offline, in two places:
   `openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out <spare key>` (mode 600).
2. Its pin: `openssl pkey -in <spare key> -pubout -outform der | openssl dgst -sha256 -binary | base64`. The pin is public; the key is not.
3. Put the pin into every build from then on (`--pins <current>,<spare>`; for a demo build also as a second line of the pin file), and into vox-api's
   `GATEWAY_PINS` next to the current one: `wss://<gateway>=<current>,<spare>`, for the phones that pair from then on. The app keeps up to four.
4. Check the device list: every phone with a build made after step 3, or paired after it, is covered. A phone that was paired with one pin is covered as soon
   as it has the new build. Until all are, treat the first key as the only one.

### Changing the key

Planned, with every phone covered by the spare's pin: get a certificate for the spare key (certbot: `certonly --csr` with a request made from it), check
its pin, install it, make a test call. Then make a new spare, and put the pair (now current, new spare) into the next build and into `GATEWAY_PINS`. Take
the old pin out one release later; if the old key was stolen, take it out at once.

If the key is gone and phones don't know the spare: they can't be helped from here. Each needs a new build, or a new pairing with a link that has the new
pin. Tell their users at once that the app can't call, 911 included.

### No pins

A gateway with a public host name and a certificate from a public authority also works with the ordinary check, as in a browser: then any new
certificate for that name is accepted, and none of the above is needed. What is lost is the protection against an authority that issues a wrong certificate. A
phone still proves itself with its own key, and that proof names the gateway's host. `build-release-apk.sh --no-pins` makes such a build, and the app then
ignores the pin a phone kept from its pairing. Empty the gateway's entry in `GATEWAY_PINS` too. Pin or no pin is Connor's decision; the script asks for one or the other.
