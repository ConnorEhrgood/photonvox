# The Android app: 911, ringing, missed calls and signing out

What the app does beyond placing and taking a call, as built for the December 2026 audit (APP-2, APP-4 to APP-7, APP-12). The app itself is in
[A3-ANDROID.md](A3-ANDROID.md); what the phone sends to vox-api is in [the calling contract](../contract/calling/v1/README.md) ("What a device tells vox-api
about itself"). The server's half of those two requests is separate work: until vox-api has them the app keeps its reports and signs out locally as before.

## 1. 911

**What a dial does** is `route()`'s decision, unchanged: with cellular service (or airplane mode) the phone's own dialer opens and the person taps Call;
without it, or on a device with no phone in it, PhotonVox places the call and the site's registered address is sent.

- **The dialer can't be opened** (a system refusal, or no phone app): PhotonVox places the call at once, with no question
  asked first, and the call screen says why. A phone that is not paired can't do that, so it says to use another phone. The next 911 tries the dialer first again.
- **A tablet with a SIM card for data only** has a radio and service, and maybe an app that opens for a dial, but no phone. The app asks Android whether the
  device can make calls (`isVoiceCapable`) and treats such a tablet like one with Wi-Fi only.
- **PhotonVox can't get the call through.** While it is not answered, a device with a phone in it shows "Open this phone's dialer" on the call screen: a phone
  without a SIM card shows no service, and can still call 911 on any network in reach. The PhotonVox call goes on trying. If it ends before anyone
  answered (the phone system's engine is down, the carrier refuses it), the app opens the phone's dialer by itself, once, and a red line over every tab says that the call did
  not go through, with the ways left. A device with no phone in it gets the line and "Call 911 again".
- **Recents never calls an emergency number**, whatever the phone's service. A colleague at extension 112 is an emergency number to Android until the phone system's list
  has come after a start: call back then says to use the dialer.
- **Not paired, no service, but a radio:** the phone's dialer is opened anyway. PhotonVox can't carry the call, and the network may be back.
- **The notice before first use.** After pairing or signing in, one screen says what 911 does on this phone, which address is sent and that it may not be where the
  person is. It is confirmed once per person and per version of the text. It never stands in the way: 911 can be called from it, and a call that rings shows as
  always. Settings has the same text.
- **The lines above the keypad and on the call screen** come from `emergencyPath` (the same `route()` over the cellular state, read again when the app comes to
  the front, on a new network, when the line drops, and every 20 seconds while the dialer shows). `dialer`, `photonvox` or `none`: no text promises a dialer that would not open.

**The wording is a draft for the attorney.** All of it is in `apps/mobile/src/emergency/notice.ts`, with its version. While the version starts with `draft`, the
app says "Draft text" under it and `build-release-apk.sh` refuses a release (unless told that the build stays on our own phones). Putting the reviewed text in:
change the sentences, give the version a new value such as a date, build. Everyone is then asked to confirm the new text.

**What is recorded:** the phone keeps its confirmation (version, time) and reports it. Every 911 or 933 dialed in the app is reported too: handed to the dialer,
dialer failed, placed over PhotonVox. Never the digits, never a location. "The dialer opened" is all the app knows; whether the call was then made it can't see.
Reports wait on the phone while there is no network or no server that takes them, and nothing waits for a report.

## 2. Signing out

Sign out on the phone does this, in order, and takes a few seconds at most: it ends the calls, sends what is left to report, tells vox-api (`POST
/devices/v1/self/sign-out`, signed with the device key), drops the push address at Firebase (`PVPush.deleteToken`), and erases the key and every stored value.
It is refused while an emergency call is up, also one dialed while signing out.

If vox-api could not be told (no network, or a server without that route), the phone is erased all the same and the Pair screen says that it may still be listed
for the line and where to remove it. Either way it does not ring any more: the native side ignores every push while no pairing is stored (`secure/Pairing.kt`), so a
call that still arrives shows nobody's name or number.

## 3. Can this phone ring?

An incoming call's ringtone is the sound of an Android notification, so the phone's own settings can silence it without the app doing anything wrong. The app reads
them (`PVTelecom.getRingState`) when it starts, each time it comes to the front, and after anything that may have changed them. For each thing in the way it shows a
line and a button, above the keypad and in Settings (`src/calling/ring.ts`, `src/ui/RingCheck.tsx`):

| Problem | What it means | The button |
|---|---|---|
| `notifications` | Off for the app: calls are silent and invisible | The phone's notification settings for PhotonVox |
| `channel` | "Incoming calls" is off or silent: calls are silent | That channel's settings |
| `background` | The battery setting forbids the app to run in the background: no call while it is closed | The app's settings page |
| `full_screen` | No full-screen notifications: on a locked phone a call is a small notification | That permission's page (Android 14 and later) |
| `stay_connected` | The switch is on, but Android isn't running the service | Starts it again |
| `push` | vox-api has no push address for this phone, so only an open connection can ring it | With Firebase: makes and registers a new address. Without: turns on Stay connected |
| `unused` | Android's pause of unused apps is on for this app, as it is for every new app: not a fault today (below) | The app's settings page |

**The pause of unused apps.** Android 11 and later take the permissions of an app away when it was not used for some months. From Android 12 on the app is also
stopped: no push reaches it, so no call rings. What counts as use (Android's documentation and source, December 2026): opening the app, tapping its notification,
answering, and every call the app hands to Telecom, because the system then starts a part of the app, answered or not. A push alone does not count, and neither does
"Stay connected". So a phone that gets a call now and then is safe, and one that nobody calls or opens for about three months is not, and its next call does not ring. Android 16
spares calling apps by itself only when they may also read the call log, which this app does not ask for. The line above the keypad can be put off with "Not now";
Settings shows it until the switch is off. It is not reported to vox-api.

The first three (red) mean silence. The result is reported to vox-api when it changes and once a day, so that an admin can see that a phone can't ring. If vox-api
answers that it holds no push address (Firebase dropped it), the app makes a new one by itself.

What it can't see: Do Not Disturb, the ring volume at zero, and whether the gateway has the credential it needs to send a push.

## 4. After an update, a killed process or a restart

"Stay connected" is remembered by the native side too (`telecom/StayConnected.kt`), so that it can come back without the app's screen:

| What happened | What the app does |
|---|---|
| The app was updated | The service starts again and boots JS (the headless task `PhotonVoxStayConnected`), which connects |
| Android ended the process for memory | The same: Android restarts the service (`START_STICKY`) |
| The phone restarted, Android 14 or older | The same |
| The phone restarted, Android 15 or newer | Android forbids this kind of service to start then. A notification says "PhotonVox isn't connected. Open it so that calls ring on this phone" |
| Android refuses the service in any of these | The same notification |
| The person stops the app in the phone's settings ("Force stop") | Nothing, and no push arrives either, until the app is opened: Android's rule |

A phone updated from a build before this one learns it once the app has been opened. **Not proven on a phone:** all of it is tested with Android's part played by the
tests. To check on a real one: turn on Stay connected, update the app, lock the phone, call it; then restart it, look for the notification, and call again.

## 5. Missed calls

A call that rang here and ended without an answer leaves a quiet notification, "Missed call from ...", one per call; opening Recents takes them away. It is posted by the
native side, so it also comes when the app was not running, and for a call that never got to an app that was (its line rests in the background: nothing rings until it is up, and
the caller may have given up by then). A call that stops ringing by a cancel push may have been answered on another phone. The push says which
with `r` (`gone` or `answered`); from a gateway that doesn't send it, the notification says only "Call from ... It is no longer ringing."

Recents keeps the last 100 calls on the phone, encrypted with everything else in PVSecureStore, and signing out erases them. A pushed call the app never got to take over is listed
too. A call to a phone that was off or without a network leaves no trace here: the push has expired by then.
