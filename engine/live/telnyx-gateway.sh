#!/usr/bin/env bash
# Telnyx as an upstream on the live engine (CT 600), written by hand because live-a is hand-built: api/app/engine/upstreams.py (the writer
# PhotonVox uses for engines it builds itself) is refused for it, and its write role cannot touch gateways or access lists. The rows are the
# ones that writer makes, so a later PhotonVox-managed upstream finds them as its own (the MARK in the description):
#   - one gateway (`telnyx`, no registration, IP-authenticated, on the `external` profile), instance-wide (domain_uuid null); the caller's number is
#     the From user and travels in P-Asserted-Identity (caller_id_in_from, sip_cid_type pid): Telnyx identifies a number, and its 911, from them;
#   - the two US signaling addresses Telnyx calls from, as /32 `allow` nodes in FusionPBX's `providers` list, which the `external` profile
#     applies to inbound calls (apply-inbound-acl = providers). SPIKES §1c: FusionPBX applies `providers` on the internal profile too, so
#     these addresses must never host phones (they are Telnyx's proxies; they never will).
# Run ON the engine, as root:   telnyx-gateway.sh check | apply --target <hostname> | undo --target <hostname>
# (this machine's own name, as FreeSWITCH has it: the rows are live-a's and belong on no other engine)
#   check   read only: the rows, the profile's inbound ACL, whether FreeSWITCH knows the gateway and the ACL entries
#   apply   backs the rows up (/root/photon-changes/telnyx-gateway.bak-<ts>.json), writes them in ONE transaction, clears the two cache
#           files FusionPBX keeps, `reloadacl`, `sofia profile external rescan` (never a profile or FreeSWITCH restart)
#   undo    backs the rows up as apply does, then takes exactly these away again (and `killgw` for the gateway), reloadacl. It refuses while a
#           dial plan names the gateway: an organization's calls, 911 among them, go out through it (`manage show-routing`), and without it they
#           go nowhere. Take the routing away and publish first. Back again: apply
# Never set a ping on this gateway: when it goes unanswered FreeSWITCH refuses every call through it. gateway-probe.sh asks beside it.
# Telnyx's addresses: https://sip.telnyx.com/voice.json (US: 192.76.120.10 and 64.16.250.10; media is not an ACL matter).
set -euo pipefail
export LC_ALL=C LANG=C
CMD=${1:-}
[[ "$CMD" =~ ^(check|apply|undo)$ ]] && { [ "$CMD" = check ] || { [ $# = 3 ] && [ "$2" = --target ]; }; } \
  || { echo "usage: telnyx-gateway.sh check | apply --target <hostname> | undo --target <hostname>" >&2; exit 2; }
INSTANCE=5b318105-de9f-4019-ad2b-0a7112228d46          # live-a's pbx_instance id in PhotonVox (the gateway's id is uuid5 of it, as upstreams.py makes it)
KEY=telnyx
PROXY=sip.telnyx.com
SIGNALING=(192.76.120.10/32 64.16.250.10/32)
MARK="PhotonVox upstream "
B=/root/photon-changes
q() { ( cd / && sudo -u postgres psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
GID=$(python3 -c "import uuid; print(uuid.uuid5(uuid.UUID('$INSTANCE'), 'gateway:$KEY'))")
H=$(fs_cli -x hostname | tr -d '\r' | head -n 1)
[[ "$H" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || { echo "STOP: FreeSWITCH's hostname is not a plain host name" >&2; exit 1; }
[ "$CMD" = check ] || [ "$3" = "$H" ] || { echo "STOP: this is $H, not $3; nothing was done" >&2; exit 1; }
CACHE1=/var/cache/fusionpbx/$H.configuration.sofia.conf
CACHE2=/var/cache/fusionpbx/configuration.acl.conf
TS=$(date -u +%Y%m%dT%H%M%SZ)

backup() {   # the rows as they are, without the password; made whole or not at all
  mkdir -p -m 700 "$B"
  ( umask 077; q -c "select json_build_object('gateways', (select coalesce(json_agg(to_jsonb(g) - 'password'), '[]') from v_gateways g where gateway_uuid = '$GID'),
                                   'nodes', (select coalesce(json_agg(n), '[]') from v_access_control_nodes n where node_description = '${MARK}${KEY}'))" \
      > "$B/telnyx-gateway.bak-$TS.json" )
  [ -s "$B/telnyx-gateway.bak-$TS.json" ] || { echo "STOP: no backup was written; nothing was changed" >&2; exit 1; }
  echo "backup: $B/telnyx-gateway.bak-$TS.json"
}
show() {
  echo "gateway $GID:"
  q -c "select '  ' || gateway || ' | proxy ' || coalesce(proxy,'') || ' | profile ' || profile || ' | register ' || register || ' | enabled ' || enabled || ' | domain ' || coalesce(domain_uuid::text,'-') from v_gateways where gateway_uuid = '$GID'" | sed '/^$/d' || true
  echo "providers entries marked '${MARK}${KEY}':"
  q -c "select '  ' || n.node_type || ' ' || n.node_cidr from v_access_control_nodes n join v_access_controls a using (access_control_uuid) where a.access_control_name = 'providers' and n.node_description = '${MARK}${KEY}' order by 1" | sed '/^$/d'
  echo "FreeSWITCH:"
  fs_cli -x 'sofia status gateway' | grep -i "$GID" | sed 's/^/  /' || echo "  gateway not loaded"
}

case "$CMD" in
  check)
    show
    echo "external profile applies: $(q -c "select sip_profile_setting_value from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'external' and s.sip_profile_setting_name = 'apply-inbound-acl' and s.sip_profile_setting_enabled")"
    ;;
  apply)
    backup
    PROVIDERS=$(q -c "select access_control_uuid from v_access_controls where access_control_name = 'providers'")
    [ -n "$PROVIDERS" ] || { echo "STOP: this engine has no providers access list" >&2; exit 1; }
    sql="begin;
insert into v_gateways (gateway_uuid, domain_uuid, gateway, username, password, proxy, register, expire_seconds, retry_seconds, distinct_to,
  caller_id_in_from, sip_cid_type, supress_cng, contact_in_ping, channels, context, profile, enabled, description, insert_date)
values ('$GID', null, '$KEY', 'photonvox', 'ip-authenticated', '$PROXY', false, 800, 30, false, true, 'pid', false, false, 0, 'public', 'external',
  true, '${MARK}${KEY}', now())
on conflict (gateway_uuid) do update set gateway = excluded.gateway, proxy = excluded.proxy, profile = excluded.profile, enabled = true,
  caller_id_in_from = excluded.caller_id_in_from, sip_cid_type = excluded.sip_cid_type, description = excluded.description, update_date = now();
delete from v_access_control_nodes where access_control_uuid = '$PROVIDERS' and node_description = '${MARK}${KEY}';"
    for cidr in "${SIGNALING[@]}"; do
      nid=$(python3 -c "import uuid; print(uuid.uuid5(uuid.UUID('$INSTANCE'), 'acl:$KEY:$cidr'))")
      sql="$sql
insert into v_access_control_nodes (access_control_node_uuid, access_control_uuid, node_type, node_cidr, node_description, insert_date)
values ('$nid', '$PROVIDERS', 'allow', '$cidr', '${MARK}${KEY}', now());"
    done
    sql="$sql
commit;"
    printf '%s\n' "$sql" | q > /dev/null
    echo "rows written (one transaction)"
    rm -f "$CACHE1" "$CACHE2"
    fs_cli -x 'reloadacl' | tr -d '\r' | head -n 1
    fs_cli -x "sofia profile external killgw $GID" | tr -d '\r' | head -n 1 || true     # a changed gateway setting is read only when the gateway is made again
    fs_cli -x 'sofia profile external rescan' | tr -d '\r' | head -n 2
    sleep 2
    show
    ;;
  undo)
    # Who would lose their calls: the dial plans that name the gateway, by domain. The xml is what FreeSWITCH runs; the details are what it is made from.
    used=$(q -c "select string_agg(distinct coalesce(d.domain_name, p.dialplan_context), ', ') from v_dialplans p left join v_domains d using (domain_uuid)
                 where p.dialplan_xml like '%$GID%' or exists (select 1 from v_dialplan_details x where x.dialplan_uuid = p.dialplan_uuid and x.dialplan_detail_data like '%$GID%')")
    [ -z "$used" ] || { echo "STOP: calls go out through this gateway (911 too, where it is in the emergency route): $used." \
      "Give them another way out and publish, then undo; nothing was changed" >&2; exit 1; }
    backup
    q -c "begin; delete from v_access_control_nodes where node_description = '${MARK}${KEY}'; delete from v_gateways where gateway_uuid = '$GID' and domain_uuid is null; commit;" > /dev/null
    rm -f "$CACHE1" "$CACHE2"
    fs_cli -x "sofia profile external killgw $GID" | tr -d '\r' | head -n 1 || true
    fs_cli -x 'reloadacl' | tr -d '\r' | head -n 1
    fs_cli -x 'sofia profile external rescan' | tr -d '\r' | head -n 2
    show
    ;;
esac
