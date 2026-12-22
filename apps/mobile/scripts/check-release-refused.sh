#!/usr/bin/env bash
# Proves with the real Gradle build that a release can't be packaged without the release key (docs/ANDROID-RELEASE.md): once with no key and once with
# Android's public debug key. Builds nothing (Gradle's -m only plans). `make test-mobile` runs it.  usage: apps/mobile/scripts/check-release-refused.sh
set -euo pipefail
cd "$(dirname "$0")/../android"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp app/debug.keystore "$tmp/key"
echo android > "$tmp/pass"
refused() { # $1: what the message must say; the rest: Gradle arguments
  local want=$1 out; shift
  if out=$(./gradlew --offline -q -m "$@" 2>&1); then echo "check-release-refused: 'gradlew $1' was NOT refused" >&2; exit 1; fi
  grep -q "$want" <<< "$out" || { echo "check-release-refused: refused for another reason:" >&2; head -8 <<< "$out" >&2; exit 1; }
}
refused 'releaseKeystore and photonvox.releasePasswordFile are not set' assembleRelease -Pphotonvox.releaseKeystore= -Pphotonvox.releasePasswordFile=
refused "Android's public debug key" bundleRelease "-Pphotonvox.releaseKeystore=$tmp/key" "-Pphotonvox.releasePasswordFile=$tmp/pass" -Pphotonvox.releaseKeyAlias=androiddebugkey
echo "OK: no release build without the release key"
