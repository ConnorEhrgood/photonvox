# Signing in to the Android app with PhotonID (A3)

**Status:** the server side is built (this file's sections 1-4); the app side is in `apps/mobile/src/auth/`. Production's `.env` had `OIDC_APP_CLIENT_IDS` set on 2026-12-22 (recorded then, not re-read since). A person
taps **Sign in**, signs in with PhotonID in the phone's browser, and the app has their line with no code. The pairing code keeps working.

## 1. How it works

1. The app opens PhotonID's sign-in page in the system browser (Authorization Code with PKCE, redirect `com.photonind.vox:/auth/callback`).
2. The browser hands the code back to the app. The app trades it for an access token (a JWT whose `aud` holds PhotonVox's project id).
3. With that token the app calls vox-api: `GET /me` (which organizations), `GET /tenants/{id}/me/lines` (which lines are theirs), then
   `POST /tenants/{id}/me/devices` with a device key made in the Android Keystore. This is the route the browser softphone uses
   ([A1-PLAN §7](A1-PLAN.md#7-device-identity-and-enrollment)); it is unchanged and answers `201 {device_id, gateway_url, line}`.
4. From then on the device key signs everything, as for a paired phone. The PhotonID token is used once, kept in memory only, and never stored.

The linking rules do not change: only a person with a direct membership whom an admin linked to a phone user gets a line (`/me/lines`,
`devices.may_enroll`, A1-PLAN D7). A phone system that is adopted or has no gateway is never offered to the app.

## 2. What vox-api accepts

`deps._verified` accepts a token only from `OIDC_WEB_CLIENT_ID` (the web app), except `GET /v1/summary` (any app). The Android app has its own
PhotonID client, so `OIDC_APP_CLIENT_IDS` (comma separated, empty by default) names it. A token from one of those clients is accepted on
exactly four routes, `deps.APP_ROUTES`:

| Method | Route | Used for |
|---|---|---|
| GET | `/me` | which organizations the person is in |
| GET | `/tenants/{tenant_id}/me/lines` | their lines |
| POST | `/tenants/{tenant_id}/me/devices` | enroll this phone |
| DELETE | `/me/devices/{device_id}` | undo an enrollment the phone could not keep |

Anywhere else the answer is the usual `401 "This token was issued to another app"`, also for an admin: the app's token never lists people, makes
pairing codes or reads the directory. An unknown client id, an empty `OIDC_APP_CLIENT_IDS` and a request whose route FastAPI did not match are
all refused (the check fails closed). The route is read from `request.scope["route"]` (its full path template), so a renamed route or prefix
cannot open a new one: `tests/api/test_app_client.py` walks every route of the app and requires exactly these four, and that they exist.

No database change, no new route, no change to the enroll answer. The token must be a JWT with PhotonVox's project id in `aud` (the same checks
as the web app: signature, issuer, audience, expiry).

## 3. What the app sends

Scope: `openid urn:zitadel:iam:org:project:id:<project>:aud` (the `:aud` scope puts the project id in `aud`). No `offline_access`: there is no
refresh token. `prompt=login`, so a shared phone never enrolls whoever was last signed in to the browser. Enroll body: the `DeviceIn` fields plus
`user_key`, `platform: "android"`, `key_alg: "ES256"` and the proof from `enrollProof` (A1-PLAN §7.3). The device row gets
`enrolled_via = "photonid"`.

## 4. Settings and tests

| Setting | Where | Meaning |
|---|---|---|
| `OIDC_APP_CLIENT_IDS` | the API's `.env` | the Android app's PhotonID client id(s); empty means code pairing only |

Tests: `api/tests/api/test_app_client.py` (the four routes work and enroll a device the browser then sees; every other route, an unknown client,
and an empty setting are 401; linking rules unchanged; the route walk), `api/tests/unit/test_config.py` (list parsing), and the unchanged
`test_summary.py` (the account app's token still reaches the summary only).

## 5. Registering the app in PhotonID (Connor, about 10 minutes)

Production first. The dev stack (http://10.10.0.80:8085) needs the same steps in its own console to test there.

1. Open https://id.photonind.com/ui/console and sign in as a PhotonID administrator.
2. Projects, then the project **PhotonVox** (id 399485154214543363, the value of `OIDC_AUDIENCE`).
3. In Applications click **New**.
4. Name **PhotonVox Android**. Type **Native** (not Web, not User Agent). Continue.
5. Authentication method **PKCE** (no client secret). Continue.
6. Redirect URIs: exactly `com.photonind.vox:/auth/callback` (one slash after the colon, no host), press Enter so it becomes a chip. Post
   logout URIs: exactly `com.photonind.vox:/auth/signed-out`. Development Mode stays off. Continue, then Create.
7. Copy the **Client ID** (digits only; PKCE has no secret). It is public. Send it to the person building the app.
8. Open the new app, Token Settings: set **Auth Token Type** to **JWT**. The default (Bearer, opaque) makes the API answer 401 "Invalid token".
   Leave "Add user roles to the access token", "User roles inside ID Token" and "User Info inside ID Token" off. Save.
9. Under Grant Types tick **Authorization Code** only (no Refresh Token, Implicit or Device Code).
10. Change nothing else on the PhotonVox project (leave its role and authorization-check switches as they are for the web app).
11. After the API change is deployed: on the Vultr host edit PhotonVox's `.env`, add `OIDC_APP_CLIENT_IDS=<the client id from step 7>`, and recreate
    `api` only ([DEPLOY.md](DEPLOY.md), "Android sign-in with PhotonID").
12. The app is built with the production values (issuer https://id.photonind.com, the client id, project 399485154214543363, API
    https://api.vox.photonind.com) and sideloaded. The build script's defaults are staging, so a production build passes every value (the
    client id is the one registered in production, recorded 2026-12-22; the pin file holds the production gateway's public key pins and is not in
    the repository):

    ```bash
    apps/mobile/scripts/build-demo-apk.sh --api-origin https://api.vox.photonind.com \
      --gateway-url wss://live-a.gw.photonind.com:8443/v1/device --pin-file ~/.config/photonvox/gateway-live-a.pin \
      --oidc-issuer https://id.photonind.com --oidc-client-id 405113507395207171 --oidc-project 399485154214543363
    ```
13. First test on the phone: tap Sign in, enter PhotonID credentials in the browser, confirm the browser returns to the app and the app shows the
    line. If it does not, note exactly what the browser shows (the redirect hand-off is the main risk; the fallback is an Android App Link).

If sign-in answers 401 later: the first thing to check is that the token carries `aud` 399485154214543363 and `client_id` equal to the new client
(a debug build shows both on screen), and that the app type is JWT.

The web client (399485154533310467) and pairing by code are not touched.

## 6. A return address no other app can claim (December audit, APP-16)

The redirect `com.photonind.vox:/auth/callback` is a scheme any app on the phone may declare too. PKCE makes a stolen answer useless, but another app could start
a sign-in of its own as "PhotonVox Android" and be handed the answer. A verified https link (Android App Link) closes that: Android gives it only to the app the
host names. The app side is built and off until a build names the host. To switch it on, in this order:

1. **The release key exists** ([ANDROID-RELEASE.md](ANDROID-RELEASE.md)). The host's file names the key's certificate; a build with the public debug key must never be named there.
2. **The host serves two things** (a Photon host with a public certificate, for example the web app's; server work, not in this repo's app folder):
   - `https://<host>/.well-known/assetlinks.json`, `application/json`, no redirect:
     `[{"relation": ["delegate_permission/common.handle_all_urls"], "target": {"namespace": "android_app", "package_name": "com.photonind.vox", "sha256_cert_fingerprints": ["<the release certificate's SHA-256, AA:BB:...>"]}}]`
   - `https://<host>/android/auth/callback`: a plain page, "Go back to the PhotonVox app", for the phone where the link was not verified. It must not log or forward its query.
3. **PhotonID**: on the client "PhotonVox Android" add the redirect URI `https://<host>/android/auth/callback`. Keep the old one while phones still have an old build.
4. **Build** with `--oidc-redirect-host <host>`. Such a build uses the link only and ignores an answer that comes through the scheme.
5. Check on a phone: `adb shell pm get-app-links com.photonind.vox` says `verified` for the host; then sign in.
6. **When every phone has the new build, remove `com.photonind.vox:/auth/callback` from the client in PhotonID.** Only this step closes the finding.

Way back: build without the option (the old URI must still be registered).
