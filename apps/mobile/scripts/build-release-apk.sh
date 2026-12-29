#!/usr/bin/env bash
# Builds the release APK: signed with Photon's own key, from committed code only (docs/ANDROID-RELEASE.md). There is no fallback key: without the release
# key it stops, and it checks the finished APK before it says where it is. Prints the APK's path, size, sha256, version, commit and the signing
# certificate's SHA-256 (public). Never a password, a pin or a token.
#
#   usage:  apps/mobile/scripts/build-release-apk.sh --api-origin https://HOST --gateway-url wss://HOST/v1/device (--pins PIN,PIN[,PIN] | --no-pins)
#                    --keystore FILE --password-file FILE [--key-alias NAME] [--oidc-issuer URL --oidc-client-id ID --oidc-project ID [--oidc-redirect-host HOST]]
#                    [--without-push] [--draft-911-text] [--target-sdk N] [--out FILE] [--dry-run]
#           apps/mobile/scripts/build-release-apk.sh --check-apk FILE       checks a finished APK against this commit (a clean tree, its version code)
#   Both end with the open-source notices: `make-notices.mjs --check --android --release --apk <the APK>` must pass: the list inside the APK is
#   the one this tree makes, every file of the APK is accounted for, and every group the page's sentence is not yet true for is closed or accepted.
#   --pins       the gateway certificate's key AND a spare key's pin (two or more): with one pin, a certificate with a new key cuts off every phone
#   --no-pins    the ordinary certificate check (a public certificate authority and the host name) instead of pins
#   --keystore, --password-file     absolute paths outside this repo; --key-alias is "photonvox" unless you say otherwise
#   --without-push                  builds without Firebase (android/app/google-services.json is missing): the app then rings only while it is open
#   --draft-911-text                releases although the app's 911 notice is still a draft (src/emergency/notice.ts): only for our own phones
#   --target-sdk 36 is the default, as in build-demo-apk.sh
# --dry-run checks everything and says what it would build, without building.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mobile=$(dirname "$here")
api="" gateway="" pins="" no_pins=0 keystore="" password_file="" alias_name=photonvox push=1 draft=0 out="" target=36 dry=0 check=""
oidc_issuer="" oidc_client="" oidc_project="" oidc_redirect=""
# A refused release leaves no signed APK behind: refuse_rm names the APK Gradle makes from the moment Gradle starts until the release is
# handed out, and the exit trap removes it on any other way out (a refusal, a failed Gradle run, an interrupt). Nothing else is removed.
die() { echo "build-release-apk: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --api-origin) api=${2:?}; shift 2;;
    --gateway-url) gateway=${2:?}; shift 2;;
    --pins) pins=${2:?}; shift 2;;
    --no-pins) no_pins=1; shift;;
    --keystore) keystore=${2:?}; shift 2;;
    --password-file) password_file=${2:?}; shift 2;;
    --key-alias) alias_name=${2:?}; shift 2;;
    --oidc-issuer) oidc_issuer=${2:?}; shift 2;;
    --oidc-client-id) oidc_client=${2:?}; shift 2;;
    --oidc-project) oidc_project=${2:?}; shift 2;;
    --oidc-redirect-host) oidc_redirect=${2:?}; shift 2;;
    --without-push) push=0; shift;;
    --draft-911-text) draft=1; shift;;
    --target-sdk) target=${2:?}; shift 2;;
    --out) out=${2:?}; shift 2;;
    --check-apk) check=${2:?}; shift 2;;
    --dry-run) dry=1; shift;;
    -h|--help) sed -n 2,18p "$0" | sed 's/^# \{0,1\}//'; exit 0;;
    *) die "unknown option: $1";;
  esac
done

toolchain() {
  local tc
  tc=$("$here/toolchain.sh") || die "no toolchain (JDK 21 and an Android SDK with platform 37; see docs/A3-ANDROID.md section 5)"
  eval "$tc"
  tools=$(ls -d "$ANDROID_HOME"/build-tools/*/ 2>/dev/null | sort -V | tail -1)
  [ -x "${tools}apksigner" ] && [ -x "${tools}aapt2" ] || die "no apksigner and aapt2 in $ANDROID_HOME/build-tools"
}

# What must be true of any APK that leaves this machine as a release. Sets cert, code, version. $2: the version code it must have (optional).
check_apk() {
  local signer badging
  signer=$("${tools}apksigner" verify --print-certs "$1" 2>/dev/null) || die "the APK's signature is not valid"
  badging=$("${tools}aapt2" dump badging "$1" 2>/dev/null) || die "the APK can't be read"
  if grep -q 'CN=Android Debug' <<< "$signer"; then die "the APK is signed with Android's public debug key: it is not a release"; fi
  cert=$(sed -n 's/.*certificate SHA-256 digest: *\([0-9a-f]\{64\}\).*/\1/p' <<< "$signer" | sort -u)
  [[ $cert =~ ^[0-9a-f]{64}$ ]] || die "the APK must have exactly one signer"
  if grep -q '^application-debuggable' <<< "$badging"; then die "the APK is debuggable: it is not a release"; fi
  grep -q "^package: name='com.photonind.vox' " <<< "$badging" || die "the APK is not com.photonind.vox"
  code=$(sed -n "s/^package: .* versionCode='\([0-9]*\)'.*/\1/p" <<< "$badging")
  version=$(sed -n "s/^package: .* versionName='\([^']*\)'.*/\1/p" <<< "$badging")
  [ "${code:-0}" -gt 1 ] || die "the APK has no real version code"
  [ -z "${2:-}" ] || [ "$code" = "$2" ] || die "the APK has version code $code, not $2"
}

# The app's open-source notices must list what this APK ships. Fails closed: a check that cannot run is a refusal too.
check_notices() {
  node "$here/make-notices.mjs" --check --android --release --apk "$1" >&2 \
    || die "the app's open-source notices are out of step with what this APK ships, or an item is still open (see above): run node apps/mobile/scripts/make-notices.mjs --android, commit, and build again"
}

if [ -n "$check" ]; then
  [ -f "$check" ] || die "no APK at $check"
  # Checked against this commit: a clean tree and its version code, so the list it compares with is the one this commit makes.
  repo=$(git -C "$mobile" rev-parse --show-toplevel 2>/dev/null) || die "not a git checkout: an APK is checked against a commit"
  [ -z "$(git -C "$repo" status --porcelain)" ] || die "there are changes that are not committed: an APK is checked against a commit, not a working copy"
  want=$(TZ=UTC git -C "$repo" log -1 --date=format-local:%y%j%H%M --format=%cd)
  toolchain
  check_apk "$check" "$want"
  check_notices "$check"
  echo "version: $version ($code)"
  echo "signing certificate SHA-256: $cert"
  exit 0
fi

[[ $api =~ ^https://[^/?#[:space:]]+$ ]] || die "--api-origin must be https://host[:port] with no path"
[[ $gateway =~ ^wss://[^[:space:]]+$ ]] || die "--gateway-url must be a wss:// URL"
[[ $target =~ ^(3[6-7])$ ]] || die "--target-sdk must be 36 or 37"
if [ -n "$oidc_issuer$oidc_client$oidc_project" ]; then
  [ -n "$oidc_issuer" ] && [ -n "$oidc_client" ] && [ -n "$oidc_project" ] || die "--oidc-issuer, --oidc-client-id and --oidc-project go together: give all three or none"
  [[ $oidc_issuer =~ ^https://[^/?#[:space:]]+$ ]] || die "--oidc-issuer must be https://host[:port] with no path"
  [[ $oidc_client =~ ^[0-9]{10,24}$ ]] || die "--oidc-client-id must be the digits Zitadel shows (10 to 24)"
  [[ $oidc_project =~ ^[0-9]{10,24}$ ]] || die "--oidc-project must be the project's digits (10 to 24)"
fi
[ -z "$oidc_redirect" ] || { [ -n "$oidc_issuer" ] && [[ $oidc_redirect =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]]; } || die "--oidc-redirect-host must be a host name in lower case, together with the other --oidc options"
pins=${pins//sha256\//}
if [ "$no_pins" = 1 ]; then
  [ -z "$pins" ] || die "--pins and --no-pins exclude each other"
  pins=none # the app then also ignores the pin a phone kept from its pairing
  pin_text="no pins (the ordinary certificate check)"
else
  [ -n "$pins" ] || die "say --pins with the current key's pin and the spare key's, or --no-pins (docs/ANDROID-RELEASE.md)"
  IFS=',' read -r -a list <<< "$pins"
  for p in "${list[@]}"; do
    [[ $p =~ ^[A-Za-z0-9+/]{43}=$ ]] || die "a pin is not the base64 of a SHA-256 (44 characters ending in =)"
  done
  different=$(printf '%s\n' "${list[@]}" | sort -u | wc -l)
  [ "$different" -ge 2 ] || die "a release needs a second pin, of a spare key: with only one, a certificate with a new key cuts off every phone (docs/ANDROID-RELEASE.md)"
  [ "${#list[@]}" -le 4 ] || die "the app keeps at most 4 pins"
  pin_text="$different pins"
fi
[ "$push" = 0 ] || [ -f "$mobile/android/app/google-services.json" ] || die "android/app/google-services.json is missing, so the app would never ring while it is closed; put it there or say --without-push"
notice=$(sed -n "s/^export const EMERGENCY_NOTICE_VERSION = '\([^']*\)'$/\1/p" "$mobile/src/emergency/notice.ts")
[ -n "$notice" ] || die "the 911 notice's version can't be read from src/emergency/notice.ts"
[[ $draft = 1 || $notice != draft* ]] || die "the app's 911 notice is still a draft ($notice): the attorney's text goes in first, or say --draft-911-text for a build that stays on our own phones"
[ -n "$keystore" ] && [ -n "$password_file" ] || die "say --keystore and --password-file: a release is signed with Photon's own key, and nothing else will do (docs/ANDROID-RELEASE.md)"
repo=$(git -C "$mobile" rev-parse --show-toplevel 2>/dev/null) || die "not a git checkout: a release is made from committed code"
for f in "$keystore" "$password_file"; do
  [[ $f == /* ]] || die "$f must be an absolute path"
  [ -r "$f" ] || die "$f is not readable"
  case "$(realpath "$f")" in "$(realpath "$repo")"/*) die "$f is inside the repo: keep the key and its password outside it";; esac
done
[ -z "$(git -C "$repo" status --porcelain)" ] || die "there are changes that are not committed: a release must be a commit anyone can look up"
commit=$(git -C "$repo" rev-parse --short=10 HEAD)
want=$(TZ=UTC git -C "$repo" log -1 --date=format-local:%y%j%H%M --format=%cd)
[ -n "$out" ] || out="$mobile/dist/photonvox-$want.apk"
echo "release of commit $commit (version code $want) for API ${api#*://} and gateway ${gateway#*://}, $pin_text, targetSdk $target" >&2
if [ "$dry" = 1 ]; then
  echo "dry run: assembleRelease -Pphotonvox.apiOrigin=$api -Pphotonvox.gatewayUrl=$gateway -PpvTargetSdk=$target${oidc_issuer:+ -Pphotonvox.oidcIssuer=$oidc_issuer -Pphotonvox.oidcClientId=$oidc_client -Pphotonvox.oidcProject=$oidc_project}${oidc_redirect:+ -Pphotonvox.oidcRedirectHost=$oidc_redirect} -> $out"
  exit 0
fi
toolchain
[ -d "$HOME/opt/node24/bin" ] && export PATH="$HOME/opt/node24/bin:$PATH"
cd "$mobile"
npm ci --no-audit --no-fund >&2 # always: a release is built from the lockfile, not from what a working copy happens to have installed
log=$(mktemp)
trap 'rm -f "$log"; [ -z "${refuse_rm:-}" ] || rm -f "$refuse_rm"' EXIT
trap 'exit 130' INT TERM
cd android
apk="$mobile/android/app/build/outputs/apk/release/app-release.apk"
rm -rf "$mobile/android/app/build" # nothing left over from a demo build
refuse_rm=$apk
args=(-q assembleRelease "-Pphotonvox.apiOrigin=$api" "-Pphotonvox.gatewayUrl=$gateway" "-Pphotonvox.gatewayPins=$pins" "-PpvTargetSdk=$target"
  "-Pphotonvox.releaseKeystore=$keystore" "-Pphotonvox.releasePasswordFile=$password_file" "-Pphotonvox.releaseKeyAlias=$alias_name")
[ -z "$oidc_issuer" ] || args+=("-Pphotonvox.oidcIssuer=$oidc_issuer" "-Pphotonvox.oidcClientId=$oidc_client" "-Pphotonvox.oidcProject=$oidc_project")
[ -z "$oidc_redirect" ] || args+=("-Pphotonvox.oidcRedirectHost=$oidc_redirect")
if ! { ./gradlew --offline "${args[@]}" > "$log" 2>&1 || ./gradlew "${args[@]}" > "$log" 2>&1; }; then
  tail -40 "$log" >&2
  die "the Gradle build failed"
fi
[ -f "$apk" ] || die "no APK at $apk"
check_apk "$apk" "$want"
check_notices "$apk"
mkdir -p "$(dirname "$out")"
cp "$apk" "$out"
refuse_rm="" # handed out: the checked APK stays
echo "apk:     $out"
echo "size:    $(stat -c %s "$out") bytes"
echo "sha256:  $(sha256sum "$out" | cut -d' ' -f1)"
echo "version: $version ($code), commit $commit"
echo "signing certificate SHA-256: $cert"
