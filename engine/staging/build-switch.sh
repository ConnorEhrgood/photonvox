#!/usr/bin/env bash
# Builds the pinned FreeSWITCH for the engines, away from any engine (docs/ENGINE-UPGRADE.md; December audit, VOX-B-1):
#   on a throwaway Debian 12 (a container or a chroot; never an engine: it installs compilers and writes into /usr), as root, with
#   engine/live/switch-files.sh beside this file:
#     bash build-switch.sh <out folder>       about 10 minutes on 8 cores; writes <out>/switch-<version>.tar.gz and its SHA-256
# The compile is the FusionPBX install script's own (debian/resources/switch/source-release.sh at the revision build.sh pins: the same
# options and the same modules on and off, so an engine finds what it had), with newer sources and the three libraries 1.11.4 and 1.11.5 took
# out of FreeSWITCH's tree. mod_say_es_ar is on because the script's own pattern for mod_say_es takes it too, and the engines load it. Each source is a tag that must still name the commit written here.
set -euo pipefail
OUT=${1:?usage: build-switch.sh <out folder>}; mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
[ -f "$HERE/switch-files.sh" ] || { echo "engine/live/switch-files.sh must be beside this script" >&2; exit 2; }
[ "$(id -u)" = 0 ] && grep -q '^12' /etc/debian_version || { echo "run it as root on Debian 12, as the engines are" >&2; exit 2; }
[ ! -e /usr/bin/freeswitch ] && [ ! -e /etc/freeswitch ] || { echo "STOP: this machine has a FreeSWITCH: build on a throwaway one" >&2; exit 1; }
PINS=(   # name, repository, tag, commit (read 2026-12-22)
  "libks      signalwire/libks       v2.1.0    e0d99b6cce169718903753fb183a9e3bff6700b6"
  "sofia-sip  freeswitch/sofia-sip   v1.13.20  32d723dd1877f00ac8fa119b2544a97c460593e2"
  "spandsp    freeswitch/spandsp     v3.1.2    8a1ca58291c9d8bd2f5adf1f86f1e2d56f7b3b0d"
  "freeswitch signalwire/freeswitch  v1.11.5   4bd5e8085484b876ef69813d75bc73bbebf660cb"
)
export DEBIAN_FRONTEND=noninteractive
log() { echo "== $(date -u +%H:%M:%S) $*"; }
quiet() { "$@" >> "$LOG" 2>&1 || { tail -n 40 "$LOG" >&2; echo "STOP: $* failed ($LOG)" >&2; exit 1; }; }
LOG=$OUT/build.log; : > "$LOG"

log "packages"
quiet apt-get update
quiet apt-get install -y --no-install-recommends autoconf automake libtool libtool-bin make cmake g++ git pkg-config yasm nasm gettext uuid-dev \
  libncurses5-dev libjpeg-dev libgdbm-dev libdb-dev libpq-dev liblua5.2-dev libtiff5-dev libperl-dev libcurl4-openssl-dev libsqlite3-dev \
  libpcre2-dev libspeexdsp-dev libspeex-dev libldns-dev libedit-dev libopus-dev libmemcached-dev libshout3-dev libmpg123-dev libmp3lame-dev \
  libsndfile1-dev libuv1-dev libvpx-dev libavformat-dev libswscale-dev libavutil-dev libavcodec-dev libswresample-dev libssl-dev zlib1g-dev \
  libsrtp2-dev libminiupnpc-dev libnatpmp-dev

W=/usr/src/switch-build; rm -rf $W; mkdir -p $W; J=-j$(nproc)
for p in "${PINS[@]}"; do
  read -r name repo tag commit <<<"$p"
  log "$name $tag"
  depth="--depth 1"; [ $name != libks ] || depth=      # libks makes a changelog from its history while it is configured, and fails without one
  quiet git -c advice.detachedHead=false clone -q $depth -b "$tag" "https://github.com/$repo.git" "$W/$name"
  got=$(git -C "$W/$name" rev-parse HEAD)
  [ "$got" = "$commit" ] || { echo "STOP: $repo's $tag is $got, not the pinned $commit: find out why before anything is built" >&2; exit 1; }
  cd "$W/$name"
  case $name in
    libks) quiet cmake . ; quiet make "$J"; quiet make install; quiet ldconfig ;;
    freeswitch)
      quiet ./bootstrap.sh -j
      for m in mod_callcenter mod_cidlookup mod_memcache mod_nibblebill mod_curl mod_translate; do sed -i "s:^#applications/$m\$:applications/$m:" modules.conf; done
      sed -i -e 's:^#formats/mod_shout$:formats/mod_shout:' -e 's:^#say/mod_say_es$:say/mod_say_es:' -e 's:^#say/mod_say_es_ar$:say/mod_say_es_ar:' -e 's:^#say/mod_say_fr$:say/mod_say_fr:' \
        -e 's:^applications/mod_signalwire$:#&:' -e 's:^endpoints/mod_skinny$:#&:' -e 's:^endpoints/mod_verto$:#&:' modules.conf
      cp modules.conf "$OUT/modules.conf"
      quiet ./configure -C --enable-portable-binary --disable-dependency-tracking --enable-debug --prefix=/usr --localstatedir=/var \
        --sysconfdir=/etc --with-openssl --enable-core-pgsql-support
      quiet make "$J"; quiet make install; quiet ldconfig ;;
    *) quiet sh autogen.sh; quiet ./configure --enable-debug; quiet make "$J"; quiet make install; quiet ldconfig ;;
  esac
done

log "packing"
freeswitch -version
bash "$HERE/switch-files.sh" pack "$OUT"
# What the engines need besides: the packages that hold the libraries the new files are linked to.
ldd /usr/bin/freeswitch /usr/lib/freeswitch/mod/*.so /usr/lib/libfreeswitch.so /usr/local/lib/lib{sofia-sip-ua,spandsp}.so | awk '$3 ~ /^\// { print $3 }' | sort -u \
  | while read -r l; do dpkg -S "$l" 2> /dev/null || dpkg -S "/usr$l" 2> /dev/null || true; done | cut -d: -f1 | sort -u > "$OUT/libraries.txt"
echo "packages with the libraries it is linked to: $(paste -sd' ' "$OUT/libraries.txt")"
log "done: $OUT"
