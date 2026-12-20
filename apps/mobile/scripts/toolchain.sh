#!/usr/bin/env bash
# Finds the Android toolchain for `make test-mobile` and prints `export` lines for it, or says why not (docs/A3-ANDROID.md, section 5).
#   JDK 21:       $JAVA_HOME, else ~/opt/jdk21 (the default java on the runner is 17, which AGP 9 refuses)
#   Android SDK:  $ANDROID_HOME, else ~/opt/android-sdk, whichever has platform 37 (the runner's /opt/android-sdk has 30 and 34 only,
#                 and is read-only: Gradle could not install the NDK there)
#   usage:  eval "$(apps/mobile/scripts/toolchain.sh)"     exit 0 and exports, or exit 1 and a message on stderr
set -u
jdk=""
for c in "${JAVA_HOME:-}" "$HOME/opt/jdk21"; do
  if [ -n "$c" ] && [ -x "$c/bin/java" ] && "$c/bin/java" -version 2>&1 | grep -q 'version "21'; then jdk="$c"; break; fi
done
sdk=""
for c in "${ANDROID_HOME:-}" "$HOME/opt/android-sdk"; do
  if [ -n "$c" ] && ls -d "$c"/platforms/android-37* >/dev/null 2>&1; then sdk="$c"; break; fi
done
if [ -z "$jdk" ] || [ -z "$sdk" ]; then
  echo "need JDK 21 (\$JAVA_HOME or ~/opt/jdk21; found: ${jdk:-none}) and an Android SDK with platform 37 (\$ANDROID_HOME or ~/opt/android-sdk; found: ${sdk:-none})" >&2
  exit 1
fi
printf 'export JAVA_HOME=%q ANDROID_HOME=%q\n' "$jdk" "$sdk"
