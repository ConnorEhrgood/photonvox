#!/usr/bin/env bash
# PhotonVox: what is installed and set on an engine, as lines that can be compared (December audit 2026-12-22, VOX-B-9). READ-ONLY.
#
# Run INSIDE the FusionPBX container, as root, only with Connor's go-ahead for that run. From the runner, for the live engine:
#     ssh py 'pct exec 600 -- bash -s' < scripts/inventory/setup.sh > ~/live-a.setup.new && scripts/inventory/compare.sh ~/live-a.setup.new
# engine.sh counts what customers have, and its numbers change every day. This one says how the machine is set up, and prints the same lines in the
# same order until somebody changes something: one `<section>.<name>: <value>` a line, saved in the repository after every change
# (engine/live/live-a.setup.txt) and compared with compare.sh. docs/LIVE-A.md says how and when.
#
# It writes nothing (no files, no settings, no packages), reads the database in read-only transactions with a timeout, and runs only FreeSWITCH
# status commands. Never printed: a value whose name says it is a secret (only "(set)"), a credential file's content (only its name), any
# person's name or phone number, a customer's domain (its name's md5, 8 digits), any public IP address ("<public>"). What could not be read is printed as "!not read", never left out: a line
# that is missing would look like a setting somebody took away. The last line says how many lines there are, so a cut report is seen.
set -uo pipefail
umask 077
export LC_ALL=C
R=${SETUP_ROOT:-}            # tests only
# ---- helpers ---------------------------------------------------------------------------------------------------------------------------------
# Public IPv4 addresses are masked, and IPv6 ones but ::, ::1 and link-local; private, loopback, documentation of masks (/24, 0.0.0.0) stay.
mask() {
  awk '{
    out = ""; s = $0
    while (match(s, /[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/)) {
      ip = substr(s, RSTART, RLENGTH); before = substr(s, 1, RSTART - 1); s = substr(s, RSTART + RLENGTH)
      split(ip, o, "."); keep = (o[1] == 10 || o[1] == 127 || o[1] == 0 || o[1] == 255 || (o[1] == 192 && o[2] == 168) || (o[1] == 172 && o[2] >= 16 && o[2] <= 31) || (o[1] == 100 && o[2] >= 64 && o[2] <= 127) || (o[1] == 169 && o[2] == 254) || o[1] >= 224)
      out = out before (keep ? ip : "<public>")
    }
    s = out s; out = ""
    while (match(s, /[0-9a-fA-F]*:[0-9a-fA-F]*:[0-9a-fA-F:]*/)) {
      ip = substr(s, RSTART, RLENGTH); before = substr(s, 1, RSTART - 1); s = substr(s, RSTART + RLENGTH)
      out = out before ((ip ~ /^(::1?|fe80:.*|[0-9]+:[0-9]+:[0-9]+)$/ || length(ip) < 6) ? ip : "<public6>")
    }
    print out s }'
}
N=0
line() { local v; v=$(printf '%s' "$2" | tr '\n\t\r' '   ' | sed 's/  */ /g; s/ $//' | mask); printf '%s: %s\n' "$1" "${v:-(empty)}"; N=$((N + 1)); }
val() { local k=$1 v; shift; if v=$("$@" 2>/dev/null) && [ -n "$v" ]; then line "$k" "$v"; else line "$k" "!not read"; fi; }        # one value of a command
# rows <key prefix> <command>: "name<TAB>value" lines, sorted; none is a fact of its own, and a failure is not "none". A name that comes twice
# (two masked addresses, a setting given twice) gets #2, #3: every line has a name of its own.
rows() {
  local k=$1 out name value last='' i=1; shift
  if ! out=$("$@" 2>/dev/null); then line "$k" "!not read"; return; fi
  [ -n "$out" ] || { line "$k" "(none)"; return; }
  while IFS=$'\t' read -r name value; do
    name=$(tr ' ' '_' <<<"$name" | mask)
    if [ "$name" = "$last" ]; then i=$((i + 1)); else i=1; last=$name; fi
    line "$k.$name$([ $i = 1 ] || echo "#$i")" "$value"
  done < <(sort <<<"$out")
}
secretish() { grep -qiE 'pass|secret|key|token|pin$|pin_|credential|cookie|salt' <<<"$1"; }
# "NAME=value" (or "name value"-less) settings of a file: comments left out, a secret's value replaced.
settings() {
  [ -r "$R$1" ] || return 1
  sed -E 's/^[[:space:]]+//; /^(#|;|$)/d' "$R$1" | while IFS= read -r l; do
    n=${l%%=*}; if [ "$n" = "$l" ]; then printf '%s\t(present)\n' "$l"; elif secretish "$n" || [ "$n" = user ]; then printf '%s\t(set)\n' "$n"
    elif [ "$n" = VOX_AGENT_DOMAINS ]; then printf '%s\t%s\n' "$n" "$(tr ',' '\n' <<<"${l#*=}" | while read -r x; do [ -z "$x" ] || printf %s "$x" | md5sum | cut -c1-8; done | paste -sd, -)"      # customers' names, as in `domain`
    else printf '%s\t%s\n' "$n" "${l#*=}"; fi
  done
}
sums() { ( cd "$R/" 2>/dev/null && for f in "$@"; do [ -f "$f" ] && printf '%s\t%s\n' "/$f" "$(sha256sum "$f" | cut -c1-16)"; done; true ); }
sql() { ( cd / && PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=20000' runuser -u postgres -- psql -d fusionpbx -XqtA -F $'\t' -v ON_ERROR_STOP=1 -c "$1" ); }
fs() { local o; o=$(fs_cli -x "$1") || return 1; [ -n "$o" ] && ! grep -q '^\[ERROR\]' <<<"$o" && printf '%s\n' "$o"; }
SECRET_SQL="(pass(?!thru)|secret|key|token|pin(?!g))"      # not zrtp-passthru, and above all not ping: a profile's pings are what this report is for
[ "${SETUP_FUNCTIONS_ONLY:-}" = 1 ] && return 0 2>/dev/null

[ "$(id -u)" = 0 ] || [ -n "$R" ] || { echo "run as root inside the FusionPBX container" >&2; exit 2; }
printf '# PhotonVox setup.sh, format 1. Read-only; compare with scripts/inventory/compare.sh. Made %s on %s\n' "$(date -u +%FT%TZ)" "$(hostname)"

# ---- versions -------------------------------------------------------------------------------------------------------------------------------
ver() { dpkg-query -W -f='${Version}' "$1"; }
val version.debian cat "$R/etc/debian_version"
val version.freeswitch bash -c "fs_cli -x version | head -n 1"
val version.fusionpbx bash -c "sed -n \"s/.*return '\\([0-9.]*\\)'.*/\\1/p\" '$R/var/www/fusionpbx/core/software/resources/classes/software.php' | head -n 1"
val version.postgresql sql "show server_version"
val version.php ver php8.2-fpm
val version.coturn_package bash -c "dpkg-query -W -f='\${Version}' coturn 2>/dev/null || echo 'not installed'"
val version.vox_agent bash -c "[ -f '$R/opt/vox-agent/vox_agent.py' ] && sed -n 's/^VERSION = \"\\([^\"]*\\)\".*/\\1/p' '$R/opt/vox-agent/vox_agent.py' || echo 'not installed'"
val version.vox_gateway bash -c "[ -x '$R/opt/vox-gateway/vox-gateway' ] && '$R/opt/vox-gateway/vox-gateway' -version || echo 'not installed'"

# ---- services, units, scheduled jobs ----------------------------------------------------------------------------------------------------------
for s in freeswitch postgresql nginx php8.2-fpm fail2ban event_guard cron vox-agent vox-gateway coturn snmpd wg-quick@wg-mgmt photon-fpbx-shim; do
  line "service.$s" "$(systemctl is-active "$s" 2>/dev/null || true) $(systemctl is-enabled "$s" 2>/dev/null || true)"
done
val service.freeswitch_restart systemctl show freeswitch -p Restart --value
rows unit sums $(cd "$R/" 2>/dev/null && ls -d etc/systemd/system/*.d/*.conf etc/systemd/system/{vox-agent,vox-gateway,event_guard,photon-fpbx-shim}.service lib/systemd/system/freeswitch.service 2>/dev/null)
rows cron sums $(cd "$R/" 2>/dev/null && ls -d etc/cron.d/* var/spool/cron/crontabs/* 2>/dev/null)

# ---- our files and their settings ---------------------------------------------------------------------------------------------------------------
rows file sums opt/vox-agent/vox_agent.py opt/vox-agent/vox_agent.py.prev opt/vox-gateway/vox-gateway opt/vox-gateway/vox-gateway.prev etc/iptables/rules.v4 \
  etc/freeswitch/autoload_configs/modules.conf.xml etc/freeswitch/autoload_configs/switch.conf.xml etc/fail2ban/jail.local
rows changes sums $(cd "$R/" 2>/dev/null && ls -d root/photon-changes/*.{sh,py,sql,tmpl,pem} root/photon-changes/chat-off-kit/* 2>/dev/null)
rows vox-agent.env settings /etc/vox-agent.env
rows vox-gateway.env settings /etc/vox-gateway.env
rows coturn.conf settings /etc/turnserver.conf
rows freeswitch.env settings /etc/default/freeswitch
rows vox-gateway.credential bash -c "cd '$R/etc/vox-gateway/credentials' 2>/dev/null || exit 0; for f in *; do [ -e \"\$f\" ] && printf '%s\\t%s\\n' \"\$f\" \"\$(stat -c '%a %U' \"\$f\")\"; done; true"
for c in etc/vox-gateway/credentials/tls.crt etc/coturn/tls/turn.crt; do
  [ -f "$R/$c" ] || { line "certificate./$c" "(none)"; continue; }
  val "certificate./$c" openssl x509 -in "$R/$c" -noout -ext subjectAltName -enddate
done

# ---- FreeSWITCH ---------------------------------------------------------------------------------------------------------------------------------
rows freeswitch.profile bash -c 'o=$(fs_cli -x "sofia status") && grep -q profile <<<"$o" && awk "\$2 == \"profile\" { print \$1 \"\t\" \$(NF - 1) }" <<<"$o" | sort -u'
val freeswitch.xml_disable_dtd bash -c 'fs_cli -x "global_getvar xml_disable_dtd" | head -n 1'
val freeswitch.vars_xml_disable_dtd bash -c "grep -c 'data=\"xml_disable_dtd=true\"' '$R/etc/freeswitch/vars.xml' || true"
rows freeswitch.module bash -c "sed 's/<!--.*-->//' '$R/etc/freeswitch/autoload_configs/modules.conf.xml' | sed -n 's/.*<load module=\"\\([a-z0-9_]*\\)\".*/\\1\\tloaded/p'"
# The stock files' user without a password: with one there, the text-message flaw of 1.11.1 needs no account (VOX-B-1).
val freeswitch.stock_default_user bash -c "grep -rlE '<user id=\"default\"' '$R/etc/freeswitch/directory' 2>/dev/null | sed 's#^$R##' | sort | paste -sd' ' - | grep . || echo none"
rows profile sql "select p.sip_profile_name || '.' || s.sip_profile_setting_name, case when s.sip_profile_setting_name ~* '$SECRET_SQL' then '(set)' else coalesce(s.sip_profile_setting_value, '') end from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where s.sip_profile_setting_enabled is true and p.sip_profile_enabled is true"
rows variable sql "select var_name, case when var_name ~* '$SECRET_SQL' then '(set)' else coalesce(var_value, '') end from v_vars where var_enabled is true"
rows gateway sql "select g.gateway, 'profile=' || coalesce(g.profile, '') || ' enabled=' || g.enabled || ' register=' || g.register || ' ping=' || coalesce(g.ping::text, 'none') || ' domain=' || coalesce(left(md5(d.domain_name), 8), '(global)') || ' ' || coalesce(g.description, '') from v_gateways g left join v_domains d on d.domain_uuid = g.domain_uuid"
# photonvox-sites holds customers' buildings (site-allow.sh): whose, as the md5 only.
rows access_list sql "select a.access_control_name || '.' || coalesce(n.node_cidr, '(empty)'), coalesce(n.node_type, a.access_control_default) || ' ' || case when a.access_control_name = 'photonvox-sites' then left(md5(coalesce(n.node_description, '')), 8) else coalesce(n.node_description, '') end from v_access_controls a left join v_access_control_nodes n using (access_control_uuid)"
rows global_dialplan sql "select coalesce(dialplan_name, '?') || '.' || dialplan_uuid, 'order=' || coalesce(dialplan_order::text, '') || ' context=' || coalesce(dialplan_context, '') from v_dialplans where domain_uuid is null and dialplan_enabled is true"
# By the first 8 digits of the name's md5: reports that name customers' domains stay out of git (docs/ENGINE.md), and this one goes in.
rows domain sql "select left(md5(domain_name), 8), 'enabled=' || domain_enabled from v_domains"
val fax.servers sql "select count(*) from v_fax"
val fax.numbers sql "select count(*) from v_destinations where destination_type ~* 'fax'"

# ---- the database's logins and guards -------------------------------------------------------------------------------------------------------------
rows login sql "select rolname, 'superuser=' || rolsuper || ' bypassrls=' || rolbypassrls || ' limit=' || rolconnlimit || ' memberof=' || coalesce((select string_agg(g.rolname, ',' order by g.rolname) from pg_auth_members m join pg_roles g on g.oid = m.roleid where m.member = r.oid), '-') from pg_roles r where rolcanlogin"
rows grant sql "select grantee || '.' || table_name, string_agg(distinct privilege_type, ',' order by privilege_type) from information_schema.role_table_grants where grantee like 'photon%' or grantee like 'kamailio%' group by grantee, table_name"
rows grant_columns sql "select grantee || '.' || table_name || '.' || privilege_type, count(*) || ' columns' || coalesce(', secrets: ' || string_agg(column_name, ',' order by column_name) filter (where column_name ~* '(password|pin_number|voicemail_password|token|salt)'), '') from information_schema.column_privileges where grantee like 'photon%' or grantee like 'kamailio%' group by grantee, table_name, privilege_type"
rows row_security sql "select relname, 'policies=' || (select count(*) from pg_policies p where p.tablename = c.relname) from pg_class c where relrowsecurity"
rows trigger sql "select tgrelid::regclass || '.' || tgname, tgenabled from pg_trigger where not tgisinternal"
rows pg_hba bash -c "sed -E 's/^[[:space:]]+//; /^(#|\$)/d' '$R'/etc/postgresql/*/main/pg_hba.conf | awk '{ k = \$1; for (i = 2; i <= NF; i++) k = k \"_\" \$i; print k \"\\tpresent\" }'"

# ---- the network edge -----------------------------------------------------------------------------------------------------------------------------
# The rules in their order (the order matters), but not the chains fail2ban and the event guard fill and empty by themselves.
chain() { iptables ${2:+-t "$2"} -S "$1" | awk '{ printf "%03d\t%s\n", NR, $0 }'; }
rows firewall.input chain INPUT; rows firewall.forward chain FORWARD; rows firewall.nat_output chain OUTPUT nat; rows firewall.nat_prerouting chain PREROUTING nat
rows firewall.nft_table bash -c 'o=$(nft -s list tables 2> /dev/null) || { command -v nft > /dev/null && exit 1; exit 0; }; sed "s/^table //; s/\$/\tpresent/" <<<"$o" | grep . || true'
# What listens. A call's audio opens UDP ports for as long as it lasts, so of UDP only the ports below FreeSWITCH's audio range count.
listening() { local o; o=$(ss -H -lntup) || return 1; awk '{ split($7, q, "\""); p = $5; sub(/.*:/, "", p); if ($1 == "tcp" || p < 16384) print $1 "_" $5 "\t" q[2] }' <<<"$o" | sort -u; }
rows listen listening
rows fail2ban bash -c 'o=$(fail2ban-client status) && sed -n "s/.*Jail list:[[:space:]]*//p" <<<"$o" | tr "," "\n" | sed "s/^ *//; /^\$/d; s/\$/\tjail/"'
printf 'end: %s lines\n' "$N"
