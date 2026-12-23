#!/bin/bash
# render.sh <backup folder>: renders sofia.conf again from the database (nothing is loaded into a profile yet) and compares it with render-before.xml.
# Prints only added enable-chat lines and a count of every other difference: the file holds trunk passwords, so other lines are never printed.
set -eu; B=$1; N=${2:-after}; umask 077
rm -f "/var/cache/fusionpbx/$(fs_cli -x hostname).configuration.sofia.conf"
fs_cli -x 'xml_locate configuration configuration name sofia.conf' > "$B/render-$N.xml"
echo "params: before $(grep -c '<param' "$B/render-before.xml"), now $(grep -c '<param' "$B/render-$N.xml")"
D=$(diff <(sort "$B/render-before.xml") <(sort "$B/render-$N.xml") | grep -E '^[<>] .*[^[:space:]]' || true)
echo "enable-chat lines added:"; grep -E '^> .*name="enable-chat"' <<<"$D" | sed 's/^> *//' | sort | uniq -c | tr -s '[:space:]' ' ' || true; echo
echo "other differences: $(grep -v 'name="enable-chat"' <<<"$D" | grep -c . || true)"
