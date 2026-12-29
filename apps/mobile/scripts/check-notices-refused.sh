#!/usr/bin/env bash
# Proves with the real Gradle build and the real debug APK that the open-source notices check (make-notices.mjs --check --android) notices
# drift and refuses it: an APK with a native library nobody looked into, and a library whose version moved from the one the code-inside
# manifest (notices/upstream/manifest.json) was made for. Then that the committed list passes. Builds nothing; writes only to a temp folder.
# `make test-mobile` runs it after the debug build.  usage: apps/mobile/scripts/check-notices-refused.sh
set -euo pipefail
cd "$(dirname "$0")/.."
apk=android/app/build/outputs/apk/debug/app-debug.apk
[ -f "$apk" ] || { echo "check-notices-refused: no debug APK at $apk (build it first)" >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
refused() { # $1: what the message must say; the rest: make-notices arguments
  local want=$1 out; shift
  if out=$(node scripts/make-notices.mjs --check --android "$@" 2>&1); then echo "check-notices-refused: 'make-notices $*' was NOT refused" >&2; exit 1; fi
  grep -qF "$want" <<< "$out" || { echo "check-notices-refused: refused for another reason:" >&2; grep -E '^!!!|out of step' <<< "$out" | head -8 >&2; exit 1; }
}
# 1. An APK with one more native library than the manifest accounts for.
cp "$apk" "$tmp/planted.apk"
python3 -I -c 'import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], "a"); z.writestr("lib/arm64-v8a/libplanted.so", b"\x7fELF planted"); z.close()' "$tmp/planted.apk"
refused 'the APK has libplanted.so, which notices/upstream/manifest.json does not account for' --apk "$tmp/planted.apk"
# 2. A manifest made for another version of WebRTC than the one Gradle resolves now.
# (The copy keeps the texts beside it: the manifest names them by their path next to it.)
cp -r notices/upstream/. "$tmp/"
node -e 'const fs = require("fs"); const m = JSON.parse(fs.readFileSync(process.argv[1], "utf8")); m.hosts["maven:org.jitsi:webrtc"] = "154.0.0"; fs.writeFileSync(process.argv[1], JSON.stringify(m))' "$tmp/manifest.json"
refused 'maven:org.jitsi:webrtc is now 155.0.1; notices/upstream/manifest.json was made for 154.0.0' --apk "$apk" --manifest "$tmp/manifest.json"
# 3. The committed list, against Gradle and the APK as they are.
node scripts/make-notices.mjs --check --android --apk "$apk" > "$tmp/ok.log" 2>&1 || { tail -20 "$tmp/ok.log" >&2; echo "check-notices-refused: the committed notices do not pass" >&2; exit 1; }
echo "OK: the notices check refuses an unknown library and a moved version, and passes the committed list"
