#!/usr/bin/env bash
# Proves with the real Gradle build and the real debug APK that the open-source notices check (make-notices.mjs --check --android) notices
# drift and refuses it: an APK with a native library nobody looked into, an APK missing a library both releases carry, and a library whose
# version moved from the one the code-inside manifest (notices/upstream/manifest.json) was made for. Then that the committed list passes,
# for the APK without push and for one with push's own library (the release with push, the default); that a file the notices do not
# account for (a font, a license file) is refused, and an APK whose list is not this tree's is refused by --release; and that --release
# (what build-release-apk.sh runs) refuses exactly while a gap group is neither closed nor accepted. Builds nothing; writes only to a
# temp folder.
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
# 2. An APK that lacks a library both releases carry (a packaging rule that leaves one out): it is neither release.
python3 -I -c 'import sys, zipfile
src, dst = zipfile.ZipFile(sys.argv[1]), zipfile.ZipFile(sys.argv[2], "w")
for i in src.infolist():
    if not i.filename.endswith("/libjsi.so"): dst.writestr(i, src.read(i))
dst.close()' "$apk" "$tmp/short.apk"
refused 'is neither release' --apk "$tmp/short.apk"
# 3. A manifest made for another version of WebRTC than the one Gradle resolves now.
# (The copy keeps the texts beside it: the manifest names them by their path next to it.)
cp -r notices/upstream/. "$tmp/"
node -e 'const fs = require("fs"); const m = JSON.parse(fs.readFileSync(process.argv[1], "utf8")); m.hosts["maven:org.jitsi:webrtc"] = "154.0.0"; fs.writeFileSync(process.argv[1], JSON.stringify(m))' "$tmp/manifest.json"
refused 'maven:org.jitsi:webrtc is now 155.0.1; notices/upstream/manifest.json was made for 154.0.0' --apk "$apk" --manifest "$tmp/manifest.json"
# 4. The committed list, against Gradle and the APK as they are (no push: this machine's debug build).
node scripts/make-notices.mjs --check --android --apk "$apk" > "$tmp/ok.log" 2>&1 || { tail -20 "$tmp/ok.log" >&2; echo "check-notices-refused: the committed notices do not pass" >&2; exit 1; }
# 5. ... and against an APK with push's own native library in every ABI (what the release with push holds): the same list passes.
cp "$apk" "$tmp/push.apk"
python3 -I -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1], "a")
abis = sorted({n.split("/")[1] for n in z.namelist() if n.startswith("lib/") and n.endswith(".so")})
for abi in abis: z.writestr("lib/%s/libdatastore_shared_counter.so" % abi, b"\x7fELF push")
z.close()' "$tmp/push.apk"
node scripts/make-notices.mjs --check --android --apk "$tmp/push.apk" > "$tmp/push.log" 2>&1 || { tail -20 "$tmp/push.log" >&2; echo "check-notices-refused: the committed notices do not pass for the release with push" >&2; exit 1; }
# 5b. ... and with every other file the push-only modules bring (their jars' resources, an AAR's res/raw and assets), named from the
#     modules themselves in Gradle's cache (review 3, adversary 2): the release with push is not refused for them.
node --input-type=module -e '
import * as m from "./scripts/make-notices.mjs"
import { readFileSync, readdirSync, existsSync } from "node:fs"
import { join } from "node:path"
import { homedir } from "node:os"
const cache = join(process.env.GRADLE_USER_HOME ?? join(homedir(), ".gradle"), "caches/modules-2/files-2.1")
const skip = (n) => n.endsWith("/") || n.endsWith(".class") || /^META-INF\/(MANIFEST\.MF|maven\/|proguard\/|com\.android\.tools\/|versions\/|[^/]*\.(SF|RSA|DSA|EC)$)/.test(n) || n.endsWith(".kotlin_module")
const names = new Set()
for (const a of JSON.parse(readFileSync(m.ANDROID_JSON, "utf8")).artifacts.filter((x) => x.builds.join() === "push")) {
  const [g, n] = a.id.split(":")
  const d = join(cache, g, n, a.version)
  if (!existsSync(d)) throw new Error(`${a.id} ${a.version} is not in the Gradle cache`)
  for (const f of readdirSync(d).flatMap((h) => readdirSync(join(d, h)).map((x) => join(d, h, x))).filter((x) => /\.(aar|jar)$/.test(x) && !/-(sources|javadoc)\.jar$/.test(x))) {
    const buf = readFileSync(f)
    const jars = f.endsWith(".jar") ? [buf] : []
    for (const e of m.zipEntries(buf, f)) {
      if (!f.endsWith(".aar")) break
      if (/^(classes\.jar|libs\/[^/]+\.jar)$/.test(e.name)) jars.push(m.zipRead(buf, e))
      else if (/^(res\/raw\/|assets\/)./.test(e.name)) names.add(e.name)
    }
    for (const j of jars) for (const e of m.zipEntries(j, "jar")) if (!skip(e.name)) names.add(e.name)
  }
}
process.stdout.write([...names].sort().join("\n"))' > "$tmp/push-files.txt"
[ -s "$tmp/push-files.txt" ] || { echo "check-notices-refused: no file names read from the push modules" >&2; exit 1; }
cp "$tmp/push.apk" "$tmp/push-full.apk"
python3 -I -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1], "a")
have = set(z.namelist())
for n in open(sys.argv[2]).read().split("\n"):
    if n and n not in have: z.writestr(n, b"push")
z.close()' "$tmp/push-full.apk" "$tmp/push-files.txt"
node scripts/make-notices.mjs --check --android --apk "$tmp/push-full.apk" > "$tmp/push-full.log" 2>&1 || { tail -20 "$tmp/push-full.log" >&2; echo "check-notices-refused: the committed notices refuse a file the push modules bring" >&2; exit 1; }
# 6. A file of the APK that nothing accounts for: a font, and a third party's license file (review 3, L1).
cp "$apk" "$tmp/font.apk"
python3 -I -c 'import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], "a"); z.writestr("assets/fonts/Planted.ttf", b"font"); z.close()' "$tmp/font.apk"
refused 'the APK holds assets/fonts/Planted.ttf (fonts)' --apk "$tmp/font.apk"
cp "$apk" "$tmp/license.apk"
python3 -I -c 'import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], "a"); z.writestr("META-INF/LICENSE-planted.txt", b"Copyright (c) 2020 Someone"); z.close()' "$tmp/license.apk"
refused 'the APK holds META-INF/LICENSE-planted.txt (notices)' --apk "$tmp/license.apk"
# 7. An APK whose own list is not this tree's (an older build): --release refuses it (review 3, M1). The bundle keeps its size; one
#    character of the list's digest in it is changed.
python3 -I -c '
import sys, zipfile, json
digest = json.load(open("src/notices/notices.json"))["digest"]
src, dst = zipfile.ZipFile(sys.argv[1]), zipfile.ZipFile(sys.argv[2], "w")
for i in src.infolist():
    data = src.read(i)
    if i.filename == "assets/index.android.bundle":
        assert digest.encode() in data, "the debug APK is older than this tree: build it again first"
        data = data.replace(digest.encode(), ("0" if digest[0] != "0" else "1").encode() + digest[1:].encode())
    dst.writestr(i, data)
dst.close()' "$apk" "$tmp/old-list.apk"
refused 'is not the one this tree makes' --release --apk "$tmp/old-list.apk"
# 8. --release refuses while a gap group is neither closed nor accepted (and only then).
waiting=$(node -e 'const m = JSON.parse(require("fs").readFileSync("notices/upstream/manifest.json", "utf8")); console.log((m.gaps ?? []).filter((g) => g.accepted === undefined).length)')
if [ "$waiting" -gt 0 ]; then
  refused "that is not yet true for $waiting thing(s)" --release --apk "$apk"
else
  node scripts/make-notices.mjs --check --android --release --apk "$apk" > "$tmp/release.log" 2>&1 || { tail -20 "$tmp/release.log" >&2; echo "check-notices-refused: --release refuses the committed list" >&2; exit 1; }
fi
echo "OK: the notices check refuses an unknown library, a missing one, a moved version, a font and a license file nothing accounts for, and an APK with another list; it passes the committed list with and without push; --release refuses $waiting gap group(s) not accepted"
