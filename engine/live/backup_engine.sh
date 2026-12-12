#!/usr/bin/env bash
# A whole-engine backup of a FusionPBX engine (BUILD-GUIDE Step 2; docs/ENGINE.md "Backup and restore"). Runs ON the engine, as root.
#   backup_engine.sh <out dir> [<certificate.pem>]
# Makes <out dir>/engine-<hostname>-<UTC stamp>/ (mode 700):
#   fusionpbx.dump[.enc]    pg_dump -Fc of the FusionPBX database: every domain, call history, SIP passwords and PINs
#   files.tar.gz[.enc]      FusionPBX's and FreeSWITCH's configuration (/etc/fusionpbx, /etc/freeswitch, /etc/default/freeswitch), voicemail
#                           and faxes (/var/lib/freeswitch/storage, and /voicemail where FusionPBX keeps it there, as on live-a), greetings and recordings (/var/lib/freeswitch/recordings), the Lua scripts
#                           (/usr/share/freeswitch/scripts), and what runs beside FusionPBX when present: vox-agent (/opt/vox-agent,
#                           /etc/vox-agent.env, its unit and drop-ins, /var/lib/vox-agent but its backups), the firewall (/etc/iptables),
#                           fail2ban's local settings, WireGuard (/etc/wireguard), nginx's site and certificates, PhotonConsole's shim
#   MANIFEST                versions (FusionPBX, FreeSWITCH, PostgreSQL, Debian), counts (domains, extensions, voicemail boxes and messages,
#                           gateways, files), each part's size and sha256 (of what is written), and how long each part took
# With a certificate, both parts are sealed as they stream (openssl cms, AES-256-CBC, as the suite's nightly backup: the private key is never
# on the engine); without one, they are mode 600 and must be sealed or moved somewhere private before they leave the engine.
# Reads only: nothing on the engine changes but the new folder. FusionPBX's code (/var/www/fusionpbx) is not copied: a rebuild installs the
# pinned version (engine/staging/build.sh); its commit, if readable, and a sha256 of its tree are in MANIFEST.
set -euo pipefail
OUT=${1:?usage: backup_engine.sh <out dir> [<certificate.pem>]}; CERT=${2:-}
[ -z "$CERT" ] || [ -s "$CERT" ] || { echo "no certificate at $CERT" >&2; exit 1; }
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX "$@" ); }
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
DIR="$OUT/engine-$(hostname -s)-$STAMP"
umask 077
mkdir -p "$DIR"
seal() { if [ -n "$CERT" ]; then openssl cms -encrypt -binary -stream -aes-256-cbc -outform DER -out "$1.enc" "$CERT"; else cat > "$1"; fi; }
t() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(t)" 'BEGIN { printf "%.2f", b - a }'; }
FILES=(etc/fusionpbx etc/freeswitch var/lib/freeswitch/storage var/lib/freeswitch/recordings usr/share/freeswitch/scripts)
# voicemail: FusionPBX's switch/voicemail setting is blank on live-a, so FreeSWITCH writes voicemail audio to /voicemail at the
# container's root, not under var/lib/freeswitch/storage (found by the 2026-12-12 drill: 14 messages had rows but no audio).
for p in voicemail etc/default/freeswitch opt/vox-agent etc/vox-agent.env etc/systemd/system/vox-agent.service etc/systemd/system/vox-agent.service.d var/lib/vox-agent etc/iptables \
         etc/fail2ban/jail.local etc/wireguard etc/nginx/sites-enabled etc/nginx/sites-available etc/dehydrated etc/systemd/system/photon-fpbx-shim.service \
         opt/photon-fpbx-shim; do
  [ -e "/$p" ] && FILES+=("$p")
done

t0=$(t)
( cd / && runuser -u postgres -- pg_dump -Fc fusionpbx ) | seal "$DIR/fusionpbx.dump"
dump_s=$(since "$t0")
t0=$(t)
# tar's exit 1 is "a file changed while it was read" (a voicemail being left): the backup goes on; anything worse stops it.
( tar -C / --exclude=var/lib/vox-agent/backups --warning=no-file-changed -czf - "${FILES[@]}"; rc=$?; [ $rc -le 1 ] ) | seal "$DIR/files.tar.gz"
files_s=$(since "$t0")

{
  echo "engine            $(hostname -f)"
  echo "made              $STAMP (UTC)"
  echo "sealed            $([ -n "$CERT" ] && echo "yes, to $(openssl x509 -noout -subject -in "$CERT" | sed 's/^subject=//')" || echo "no")"
  echo "debian            $(cat /etc/debian_version)"
  echo "fusionpbx         $(sed -n "s/.*return '\([0-9.]*\)'.*/\1/p" /var/www/fusionpbx/core/software/resources/classes/software.php 2>/dev/null | head -1)"
  echo "fusionpbx tree    $(cd /var/www/fusionpbx 2>/dev/null && find . -type f -not -path './.git/*' -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-64)"
  echo "freeswitch        $(freeswitch -version 2>/dev/null | sed 's/^FreeSWITCH version: //' | head -1)"
  echo "postgresql        $(pg -c 'show server_version')"
  echo "domains           $(pg -c 'select count(*) from v_domains')"
  echo "extensions        $(pg -c 'select count(*) from v_extensions')"
  echo "voicemail boxes   $(pg -c 'select count(*) from v_voicemails')"
  echo "voicemail msgs    $(pg -c 'select count(*) from v_voicemail_messages')"
  echo "gateways          $(pg -c 'select count(*) from v_gateways')"
  echo "dial plans        $(pg -c 'select count(*) from v_dialplans')"
  echo "call records      $(pg -c 'select count(*) from v_xml_cdr')"
  echo "database          $(pg -c "select pg_size_pretty(pg_database_size('fusionpbx'))")"
  echo "storage files     $(find /var/lib/freeswitch/storage -type f | wc -l) ($(du -sh /var/lib/freeswitch/storage | cut -f1))"
  echo "recordings files  $(find /var/lib/freeswitch/recordings -type f | wc -l) ($(du -sh /var/lib/freeswitch/recordings | cut -f1))"
  echo "files in the tar  ${FILES[*]}"
  echo "seconds           dump $dump_s, files $files_s"
  for f in "$DIR"/fusionpbx.dump* "$DIR"/files.tar.gz*; do echo "part              $(basename "$f") $(stat -c %s "$f") $(sha256sum "$f" | cut -c1-64)"; done
} > "$DIR/MANIFEST"
chmod 600 "$DIR"/*
cat "$DIR/MANIFEST"
echo "backup: $DIR"
