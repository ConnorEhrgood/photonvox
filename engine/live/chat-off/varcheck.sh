#!/bin/bash
# Names (never values) of variables whose value in vars.xml differs from what the engine has now. Lines that use $${...} are skipped.
sed -nE 's/.*cmd="set" data="([^="]+)=([^"]*)".*/\1\t\2/p' /etc/freeswitch/vars.xml | while IFS=$'\t' read -r n v; do
  case "$v" in *'$${'*) echo "skipped (uses another variable): $n"; continue;; esac
  g=$(fs_cli -x "global_getvar $n" </dev/null); [ "$g" = "$v" ] || { [ -z "$v" ] && [ "$g" = "-ERR no reply" ]; } || echo "DIFFERS: $n"
done; echo "other commands in vars.xml: $(grep -c 'X-PRE-PROCESS' /etc/freeswitch/vars.xml) lines, not 'set': $(grep 'X-PRE-PROCESS' /etc/freeswitch/vars.xml | grep -vc 'cmd="set"')"
