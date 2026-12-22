# The Android app: 911, ringing, missed calls and signing out

What the app does beyond placing and taking a call, as built for the December 2026 audit (APP-2, APP-4 to APP-7, APP-12). The app itself is in
[A3-ANDROID.md](A3-ANDROID.md); what the phone sends to vox-api is in [the calling contract](../contract/calling/v1/README.md) ("What a device tells vox-api
about itself"). The server's half of those two requests is separate work: until vox-api has them the app keeps its reports and signs out locally as before.

## 1. 911

**What a dial does** is `route()`'s decision, unchanged: with cellular service (or airplane mode) the phone's own dialer opens and the person taps Call;
without it, or on a device with no phone in it, PhotonVox places the call and the site's registered address is sent.

- **The dialer can't be opened** (a tablet that reports a radio and has no phone app, or a system refusal): PhotonVox places the call at once, with no question
  asked first, and the call screen says why. A phone that is not paired can't do that, so it says to use another phone. The next 911 tries the dialer first again.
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
