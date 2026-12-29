#!/usr/bin/env bash
# Builds the demo APK: a debug build with the staging gateway and the dev vox-api baked in as defaults (docs/A3-ANDROID.md, section 6), copied to
# apps/mobile/dist/photonvox-demo.apk (git-ignored). Prints the APK's path, size and sha256 and nothing else: no pin, key or token (the gateway's pin is
# public, and is still not printed).
#
#   usage:  apps/mobile/scripts/build-demo-apk.sh [--api-origin URL] [--gateway-url URL] [--pin-file FILE | --pins PIN[,PIN]] [--target-sdk N] [--out FILE]
#                                                  [--oidc-issuer URL --oidc-client-id ID --oidc-project ID [--oidc-redirect-host HOST]] [--look] [--dry-run]
#   defaults:  --api-origin http://10.10.0.80:8113   --gateway-url wss://10.10.0.60:8443/v1/device   --pin-file ~/.config/photonvox/gateway-10.10.0.60.pin
#            --target-sdk 36 (the repo's fallback, -PpvTargetSdk): a demo phone on Android 17 would make an app that targets 37 hold the local-network
#            permission (ACCESS_LOCAL_NETWORK) to reach vox-api and the gateway on the LAN, and nothing in the app asks for it; targeting 36 avoids that.
# PhotonID sign-in (docs/A3-SIGNIN.md): all three of --oidc-issuer, --oidc-client-id and --oidc-project, or none (the default: no Sign in button, the
#   pairing code only). They are public values. Production: --oidc-issuer https://id.photonind.com --oidc-project 399485154214543363, and the client id
#   Zitadel shows for the "PhotonVox Android" app (digits; not a secret).
# --look builds the look build instead (-PpvLook, assembleLook; apps/mobile/dist/photonvox-look.apk): the same app under its own id,
#   com.photonind.vox.look, named "Vox look", so it installs BESIDE an installed PhotonVox and replaces nothing; it takes neither the pairing
#   link nor the sign-in redirect (android/app/src/look). Not with the --oidc options: the look build has no sign-in.
# --dry-run checks everything and says what it would build (the values are public), without building.
# A debug build allows the plain-http API origin (src/debug); a release build never does. The JS bundle is embedded: nothing runs Metro on the phone.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mobile=$(dirname "$here")
api=http://10.10.0.80:8113
gateway=wss://10.10.0.60:8443/v1/device
pin_file="${HOME}/.config/photonvox/gateway-10.10.0.60.pin"
pins=""
out="$mobile/dist/photonvox-demo.apk"
target=36
dry=0
look=0
oidc_issuer=""
oidc_client=""
oidc_project=""
oidc_redirect=""
die() { echo "build-demo-apk: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --api-origin) api=${2:?}; shift 2;;
    --gateway-url) gateway=${2:?}; shift 2;;
    --pin-file) pin_file=${2:?}; pins=""; shift 2;;
    --pins) pins=${2:?}; shift 2;;
    --target-sdk) target=${2:?}; shift 2;;
    --out) out=${2:?}; shift 2;;
    --oidc-issuer) oidc_issuer=${2:?}; shift 2;;
    --oidc-client-id) oidc_client=${2:?}; shift 2;;
    --oidc-project) oidc_project=${2:?}; shift 2;;
    --oidc-redirect-host) oidc_redirect=${2:?}; shift 2;;
    --look) look=1; shift;;
    --dry-run) dry=1; shift;;
    -h|--help) sed -n 2,18p "$0" | sed 's/^# \{0,1\}//'; exit 0;;
    *) die "unknown option: $1";;
  esac
done
[[ $api =~ ^https?://[^/?#[:space:]]+$ ]] || die "--api-origin must be http(s)://host[:port] with no path"
[[ $target =~ ^(3[6-7])$ ]] || die "--target-sdk must be 36 or 37"
[[ $gateway =~ ^wss://[^[:space:]]+$ ]] || die "--gateway-url must be a wss:// URL"
if [ -n "$oidc_issuer$oidc_client$oidc_project" ]; then
  [ -n "$oidc_issuer" ] && [ -n "$oidc_client" ] && [ -n "$oidc_project" ] || die "--oidc-issuer, --oidc-client-id and --oidc-project go together: give all three or none"
  [[ $oidc_issuer =~ ^https?://[^/?#[:space:]]+$ ]] || die "--oidc-issuer must be http(s)://host[:port] with no path"
  [[ $oidc_client =~ ^[0-9]{10,24}$ ]] || die "--oidc-client-id must be the digits Zitadel shows (10 to 24)"
  [[ $oidc_project =~ ^[0-9]{10,24}$ ]] || die "--oidc-project must be the project's digits (10 to 24)"
fi
[ -z "$oidc_redirect" ] || { [ -n "$oidc_issuer" ] && [[ $oidc_redirect =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]]; } || die "--oidc-redirect-host must be a host name in lower case, together with the other --oidc options"
task=assembleDebug
variant=debug
lookdesc=""
if [ "$look" = 1 ]; then
  [ -z "$oidc_issuer" ] || die "--look has no sign-in: leave out the --oidc options"
  task=assembleLook
  variant=look
  lookdesc="assembleLook -PpvLook (com.photonind.vox.look, beside the installed app) "
  [ "$out" = "$mobile/dist/photonvox-demo.apk" ] && out="$mobile/dist/photonvox-look.apk"
fi
if [ -z "$pins" ]; then
  [ -r "$pin_file" ] || die "no pin: $pin_file is not readable (make one with the openssl command in docs/A3-ANDROID.md section 6, or pass --pins)"
  pins=$(tr -s ' ,\r\n\t' ',' < "$pin_file") # one pin, or several (one per line)
  pins=${pins#,}; pins=${pins%,}
fi
pins=${pins//sha256\//}
IFS=',' read -r -a list <<< "$pins"
[ ${#list[@]} -gt 0 ] || die "no pin"
for p in "${list[@]}"; do
  [[ $p =~ ^[A-Za-z0-9+/]{43}=$ ]] || die "a pin is not the base64 of a SHA-256 (44 characters ending in =)"
done
if [ "$(printf '%s\n' "${list[@]}" | sort -u | wc -l)" = 1 ]; then
  echo "note: only one pin. When the gateway's certificate gets a new key, a phone with this build can't connect; add the spare key's pin (docs/ANDROID-RELEASE.md)" >&2
fi
signin="no PhotonID sign-in"
[ -n "$oidc_issuer" ] && signin="PhotonID sign-in via ${oidc_issuer#*://}"
echo "building for API ${api#*://} and gateway ${gateway#*://} with ${#list[@]} pin(s), targetSdk $target, $signin" >&2
if [ "$dry" = 1 ]; then
  echo "dry run: ${lookdesc}-Pphotonvox.apiOrigin=$api -Pphotonvox.gatewayUrl=$gateway -Pphotonvox.gatewayPins=<${#list[@]} pin(s)> -PpvTargetSdk=$target${oidc_issuer:+ -Pphotonvox.oidcIssuer=$oidc_issuer -Pphotonvox.oidcClientId=$oidc_client -Pphotonvox.oidcProject=$oidc_project}${oidc_redirect:+ -Pphotonvox.oidcRedirectHost=$oidc_redirect} -> $out"
  exit 0
fi
tc=$("$here/toolchain.sh") || die "no toolchain (JDK 21 and an Android SDK with platform 37; see docs/A3-ANDROID.md section 5)"
eval "$tc"
[ -d "$HOME/opt/node24/bin" ] && export PATH="$HOME/opt/node24/bin:$PATH"
cd "$mobile"
[ -d node_modules ] || npm ci --no-audit --no-fund >&2
log=$(mktemp)
trap 'rm -f "$log"' EXIT
cd android
args=(-q "$task" "-Pphotonvox.apiOrigin=$api" "-Pphotonvox.gatewayUrl=$gateway" "-Pphotonvox.gatewayPins=$pins" "-PpvTargetSdk=$target")
[ "$look" = 0 ] || args+=(-PpvLook)
[ -z "$oidc_issuer" ] || args+=("-Pphotonvox.oidcIssuer=$oidc_issuer" "-Pphotonvox.oidcClientId=$oidc_client" "-Pphotonvox.oidcProject=$oidc_project")
[ -z "$oidc_redirect" ] || args+=("-Pphotonvox.oidcRedirectHost=$oidc_redirect")
if ! { ./gradlew --offline "${args[@]}" > "$log" 2>&1 || ./gradlew "${args[@]}" > "$log" 2>&1; }; then
  tail -40 "$log" >&2
  die "the Gradle build failed"
fi
apk="$mobile/android/app/build/outputs/apk/$variant/app-$variant.apk"
[ -f "$apk" ] || die "no APK at $apk"
mkdir -p "$(dirname "$out")"
cp "$apk" "$out"
echo "apk:    $out"
echo "size:   $(stat -c %s "$out") bytes"
echo "sha256: $(sha256sum "$out" | cut -d' ' -f1)"
