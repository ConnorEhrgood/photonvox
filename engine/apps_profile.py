#!/usr/bin/env python3
"""The `apps` sofia profile (docs/A1-PLAN.md §12.1): the read query, the render, the review diff and the checks behind
engine/staging/apps-profile.sh. Pure and stdlib only: the shell script runs SQL and fs_cli on the engine and hands the answers here.

  apps_profile.py read-sql --hostname H                     the read query; psql on the engine answers one line of JSON
  apps_profile.py render --target staging|production        the SQL that apply runs, from that JSON on stdin
  apps_profile.py diff   --target …                         the rendered settings against internal's, for review
  apps_profile.py same   --target …                         exit 0 when the engine's apps rows are the render's, 1 (and what differs) when not
  apps_profile.py verify-db --target …                      ok/FAIL lines from the JSON (exit 1 on a FAIL)
  apps_profile.py verify-fs                                 ok/FAIL lines from `sofia status`, `sofia status profile apps`, `ss` and
                                                            `global_getvar xml_disable_dtd`

What the profile is: internal's enabled settings, minus every apply-* ACL, every setting that opens or changes a listener (the WS and WSS
bindings, TLS, alias, bind-params), plus fixed overrides (overrides()). One of them, confirm-blind-transfer (P6c), makes FreeSWITCH report
what came of a device's blind transfer (its target answered, or the dial plan refused it) instead of 200 before its dial plan runs.
Another, enable-chat=false, turns SIP text messages (MESSAGE) off, as on every profile of the engine (GHSA-mg63-h38w-8p9p).
It binds SIP and WS on 127.0.0.1 only (5190, 5191: free on staging; not 5090/5091, which staging's guard table inet vox_guard drops
because it counts 127.0.0.1 among the public addresses SIP ports 5060-5099 may not reach, found in L1 2026-12-12), and lists codecs literally with Opus first. The candidate
ACL is the only difference between the targets: rfc1918.auto on staging (all private addresses), wan.auto in production (SPIKES §2a).

The event guard's loopback allow (SPIKES §2e "FusionPBX's event guard") is in the same render: an access control `photonvox-local` with one
allow node 127.0.0.1/32. FusionPBX's event guard blocks an address after one register failure unless an allow node of ANY access control
covers it, so this stops a gateway's first wrong password from blocking localhost. No profile may ever apply the list: verify-db fails if
any profile setting or global setting names it.

Some checks are about the whole engine, not only this profile (docs/ENGINE-CHAT-OFF.md): verify-db wants enable-chat=false on every enabled
SIP profile and the xml_disable_dtd row, no ping on a trunk (PINGED) and none of STAY_OFF, verify-fs wants xml_disable_dtd=true in the running engine. FreeSWITCH has both the other way by
default, so an engine that lost them (a new build, a restore, a profile added by hand) has to show up here.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import uuid

SIP_PORT, WS_PORT = 5190, 5191
LOOPBACK = "127.0.0.1"
CODECS = "OPUS,G722,PCMU,PCMA"
TARGETS = {"staging": "rfc1918.auto", "production": "wan.auto"}
GUARD_LIST, GUARD_CIDR = "photonvox-local", "127.0.0.1/32"
NS = uuid.uuid5(uuid.NAMESPACE_DNS, "apps-profile.a1.photonvox")
SECRETISH = re.compile(r"pass|secret|key", re.I)
HOSTNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$")


def overrides(target: str) -> list[tuple[str, str]]:
    """What the apps profile sets whatever internal holds (A1-PLAN §12.1's table)."""
    return [
        ("sip-ip", LOOPBACK), ("sip-port", str(SIP_PORT)), ("ws-binding", f"{LOOPBACK}:{WS_PORT}"),
        # internal's ext-sip-ip ($${external_sip_ip}) would make FreeSWITCH advertise its LAN address in the profile's URL, Contact and
        # Via towards the gateway on 127.0.0.1 (seen in L1 on CT 610: sip:mod_sofia@10.10.0.60:5090, before the ports moved). Media keeps ext-rtp-ip.
        ("ext-sip-ip", LOOPBACK),
        ("inbound-codec-prefs", CODECS), ("outbound-codec-prefs", CODECS),
        ("apply-candidate-acl", TARGETS[target]),
        ("auth-calls", "true"), ("accept-blind-reg", "false"), ("accept-blind-auth", "false"),
        ("inbound-reg-force-matching-username", "true"),
        ("multiple-registrations", "contact"), ("dtmf-type", "rfc2833"), ("rfc2833-pt", "101"),
        # The Android app has no RTCDTMFSender (react-native-webrtc), so its digits go to the gateway, which sends them as SIP INFO
        # (application/dtmf-relay). Without this FreeSWITCH drops them ("IGNORE INFO DTMF ... not configured to use INFO DTMF", found on a
        # Pixel 8 Pro 2026-12-20). liberal-dtmf accepts any method on the channel and changes nothing in the SDP: RFC 4733 still works.
        ("liberal-dtmf", "true"),
        # A blind transfer's REFER is answered with the transfer's real outcome (docs/A1-PLAN.md P6c, §12.8 item 19): FreeSWITCH reports 200
        # once the target answers and 403 (or the target's failure) when the dial plan refuses it, where by default it says 200 as soon as it
        # hands the call to the dial plan, so a transfer to a number the transferor's class refuses read as done (L2's proof 13). It also
        # parks the transferor instead of hanging it up; vox-gateway hangs it up (a transfer's 200, a park's 202).
        ("confirm-blind-transfer", "true"),
        # SIP MESSAGE off: up to 1.11.2 a text message can make FreeSWITCH run commands (GHSA-mg63-h38w-8p9p). Nothing here sends one. It is
        # set here, not only copied from internal, so a render never depends on internal's row. FreeSWITCH reads it at `sofia profile apps
        # rescan`; without the row a running profile keeps what it had, and a started one has chat ON.
        ("enable-chat", "false"),
    ]


# Settings that open a listener of their own or change how one binds (mod_sofia's sofia.c): `alias` opens another SIP listener at its URL,
# `bind-params` is appended to the bind URL (transports, maddr). FusionPBX's internal.xml.noload ships both, disabled. The apps profile
# binds only sip-ip:sip-port and ws-binding, so it never holds these.
LISTENERS = ("alias", "bind-params")


def removed(name: str) -> bool:
    """internal's settings the clone leaves out: every ACL a request could use to skip digest (the SPIKES §1c providers trap), the WSS
    and WS bindings (apps has its own WS on 127.0.0.1 only), TLS, and the other listener settings (LISTENERS). apply-candidate-acl is set
    again by the overrides."""
    return (name.startswith("apply-") or name in ("ws-binding", "wss-binding") or name == "tls" or name.startswith("tls-")
            or name in LISTENERS)


def forbidden(name: str) -> bool:
    """A setting the apps profile must never hold, enabled or not (verify-db)."""
    return ((name.startswith("apply-") and name != "apply-candidate-acl") or name == "wss-binding" or name == "tls" or name.startswith("tls-")
            or name in LISTENERS)


INTERNAL_FROM = ("v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'internal' "
                 "and p.sip_profile_enabled is true and (p.sip_profile_hostname = '{h}' or coalesce(p.sip_profile_hostname, '') = '') "
                 "and s.sip_profile_setting_enabled is true")
# One expression, in the read query and in the rendered SQL's guard: apply stops if internal changed between the read and the write.
FINGERPRINT = ("(select md5(coalesce(string_agg(s.sip_profile_setting_name || '=' || coalesce(s.sip_profile_setting_value, ''), E'\\n' "
               "order by s.sip_profile_setting_name collate \"C\", s.sip_profile_setting_value collate \"C\"), '')) from " + INTERNAL_FROM + ")")


# A trunk that FreeSWITCH pings: when the ping goes unanswered it refuses every call on it, 911 included (mod_sofia.c "is down!"; measured on
# staging 2026-12-23, 35 seconds). A probe (engine/live/gateway-probe.sh) may be pinged, as long as no dial plan names it. The same condition is in
# scripts/staging-check.sh and engine/live/a1-check.sh; the engine tests compare the three.
PINGED = ("g.enabled is true and coalesce(g.ping::text, '') ~ '^[1-9]' and (coalesce(g.description, '') not like 'PhotonVox probe: %' "
          "or exists (select 1 from v_dialplans d where d.dialplan_xml like '%' || g.gateway_uuid || '%'))")
# FreeSWITCH variables no engine may set (docs/ENGINE-UPGRADE.md, 1c; measured on staging): the first loses about 3 seconds of what a phone behind
# a router says, the second closes nothing without it, the third refuses desk phones that offer encrypted sound only.
STAY_OFF = ("rtp_auto_adjustment_wait_for_advertised_ms", "rtp_packet_not_advertised_reject_threshold", "rtp_secure_media_inbound")


def read_sql(hostname: str) -> str:
    h = check_hostname(hostname)
    apps = "v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'apps'"
    return f"""select json_build_object(
  'hostname', '{h}',
  'internal_profiles', (select count(*) from v_sip_profiles p where p.sip_profile_name = 'internal' and p.sip_profile_enabled is true
                        and (p.sip_profile_hostname = '{h}' or coalesce(p.sip_profile_hostname, '') = '')),
  'internal', (select coalesce(json_agg(json_build_array(n, v) order by n collate "C", v collate "C"), '[]') from (
                 select s.sip_profile_setting_name n,
                        case when s.sip_profile_setting_name ~* '(pass|secret|key)' then '(hidden)' else coalesce(s.sip_profile_setting_value, '') end v
                   from {INTERNAL_FROM.format(h=h)}) x),
  'fingerprint', {FINGERPRINT.format(h=h)},
  'apps_profiles', (select coalesce(json_agg(json_build_object('uuid', sip_profile_uuid, 'hostname', sip_profile_hostname,
                    'enabled', sip_profile_enabled, 'description', sip_profile_description) order by sip_profile_uuid), '[]')
                    from v_sip_profiles where sip_profile_name = 'apps'),
  'apps', (select coalesce(json_agg(json_build_array(n, v, e) order by n collate "C", v collate "C"), '[]') from (
             select s.sip_profile_setting_name n, coalesce(s.sip_profile_setting_value, '') v, coalesce(s.sip_profile_setting_enabled, false) e
               from {apps}) x),
  'apps_domains', (select coalesce(json_agg(json_build_array(d.sip_profile_domain_name, d.sip_profile_domain_alias, d.sip_profile_domain_parse)), '[]')
                   from v_sip_profile_domains d join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'apps'),
  'port_users', (select coalesce(json_agg(json_build_array(p.sip_profile_name, s.sip_profile_setting_name, s.sip_profile_setting_value)), '[]')
                 from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid)
                 where p.sip_profile_name <> 'apps' and p.sip_profile_enabled is true and s.sip_profile_setting_enabled is true
                   and ((s.sip_profile_setting_name like '%port' and s.sip_profile_setting_value in ('{SIP_PORT}', '{WS_PORT}'))
                     or s.sip_profile_setting_value ~ ':({SIP_PORT}|{WS_PORT})$')),
  'chat', (select coalesce(json_agg(json_build_array(p.sip_profile_name, (
             select coalesce(json_agg(coalesce(s.sip_profile_setting_value, '')), '[]') from v_sip_profile_settings s
              where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat' and s.sip_profile_setting_enabled is true))
             order by p.sip_profile_name), '[]') from v_sip_profiles p where p.sip_profile_enabled is true),
  'dtd', (select coalesce(json_agg(json_build_array(var_command, var_value)), '[]') from v_vars where var_name = 'xml_disable_dtd' and var_enabled is true),
  'pinged', (select coalesce(json_agg(g.gateway order by g.gateway), '[]') from v_gateways g where {PINGED}),
  'stay_off', (select coalesce(json_agg(var_name || '=' || coalesce(var_value, '') order by var_name), '[]') from v_vars
                where var_enabled is true and var_name in ({", ".join(f"'{n}'" for n in STAY_OFF)})),
  'guard', (select coalesce(json_agg(json_build_array(c.access_control_name, c.access_control_default, n.node_type, n.node_cidr)
                                     order by n.node_cidr), '[]')
              from v_access_controls c left join v_access_control_nodes n using (access_control_uuid) where c.access_control_name = '{GUARD_LIST}'),
  'guard_refs', (select coalesce(json_agg(json_build_array(p.sip_profile_name, s.sip_profile_setting_name, s.sip_profile_setting_enabled)), '[]')
                 from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where s.sip_profile_setting_value ~* '{GUARD_LIST}'),
  'guard_global_refs', (select count(*) from v_sofia_global_settings where global_setting_value ~* '{GUARD_LIST}')
);
"""


def check_hostname(h: str) -> str:
    if not HOSTNAME.match(h or ""):
        raise Stop(f"FreeSWITCH's hostname {h!r} is not a plain host name")
    return h


class Stop(Exception):
    """A refusal: nothing is written."""


def plan(state: dict, target: str) -> list[tuple[str, str]]:
    """The apps profile's settings, in order: internal's enabled ones the clone keeps, then the overrides."""
    if target not in TARGETS:
        raise Stop(f"unknown target {target!r} (staging or production)")
    if state.get("port_users"):
        raise Stop(f"another enabled profile uses port {SIP_PORT} or {WS_PORT}: {state['port_users']}")
    if state.get("internal_profiles") != 1:
        raise Stop(f"{state.get('internal_profiles')} enabled internal profiles for this host, wanted exactly 1")
    internal = [(n, v) for n, v in state["internal"]]
    if not internal:
        raise Stop("internal has no enabled settings")
    over = overrides(target)
    names = {n for n, _ in over}
    hidden = sorted({n for n, v in internal if SECRETISH.search(n) and not removed(n)})
    if hidden:
        raise Stop(f"internal holds settings whose names look secret ({', '.join(hidden)}): the apps profile does not copy them blind; "
                   "decide by hand")
    keep = [(n, v) for n, v in internal if not removed(n) and n not in names]
    rows = keep + over
    for n, v in rows:
        if "\n" in v or "\r" in v or "\0" in v or "\n" in n:
            raise Stop(f"setting {n!r} holds a line break or NUL: refused")
    _invariants(rows, target)
    return rows


def _invariants(rows: list[tuple[str, str]], target: str) -> None:
    """The render itself refuses anything that would bind SIP off the host or let a request skip digest (belt and braces with verify-db)."""
    got = {}
    for n, v in rows:
        got.setdefault(n, []).append(v)
    bad = [n for n in got if forbidden(n)]
    assert not bad, f"forbidden settings in the render: {bad}"
    assert got.get("sip-ip") == [LOOPBACK] and got.get("ws-binding") == [f"{LOOPBACK}:{WS_PORT}"], "SIP binds off loopback"
    assert got.get("sip-port") == [str(SIP_PORT)]
    assert got.get("inbound-codec-prefs") == [CODECS] and got.get("outbound-codec-prefs") == [CODECS]
    assert got.get("apply-candidate-acl") == [TARGETS[target]]
    assert got.get("auth-calls") == ["true"] and got.get("accept-blind-reg") == ["false"] and got.get("accept-blind-auth") == ["false"]
    assert got.get("confirm-blind-transfer") == ["true"], "a blind transfer would be reported done before its dial plan runs"
    assert got.get("enable-chat") == ["false"], "SIP text messages would be on (GHSA-mg63-h38w-8p9p)"


def _q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def ids(hostname: str, rows: list[tuple[str, str]]) -> dict:
    """Name-based uuid5s (fixed namespace): a rerun of the same render writes the same ids."""
    return {
        "profile": str(uuid.uuid5(NS, f"profile:{hostname}")),
        "domain": str(uuid.uuid5(NS, f"domain:{hostname}:all")),
        "settings": [str(uuid.uuid5(NS, f"setting:{hostname}:{i}:{n}")) for i, (n, _) in enumerate(rows)],
        "guard": str(uuid.uuid5(NS, f"access-control:{GUARD_LIST}")),
        "guard_node": str(uuid.uuid5(NS, f"access-control-node:{GUARD_LIST}:{GUARD_CIDR}")),
    }


def render(state: dict, target: str, template: str) -> str:
    h = check_hostname(state.get("hostname", ""))
    rows = plan(state, target)
    i = ids(h, rows)
    why = {n for n, _ in overrides(target)}
    values = ",\n".join(
        f"  ({_q(u)}, {_q(i['profile'])}, {_q(n)}, {_q(v)}, true, {_q('PhotonVox A1' if n in why else 'as internal')}, now())"
        for u, (n, v) in zip(i["settings"], rows))
    fill = {
        "HOSTNAME": h, "TARGET": target, "PROFILE_UUID": i["profile"], "DOMAIN_UUID": i["domain"], "SETTINGS": values,
        "SETTING_COUNT": str(len(rows)), "FINGERPRINT_EXPR": FINGERPRINT.format(h=h), "FINGERPRINT": state["fingerprint"],
        "GUARD_UUID": i["guard"], "GUARD_NODE_UUID": i["guard_node"], "GUARD_LIST": GUARD_LIST, "GUARD_CIDR": GUARD_CIDR,
        "SIP_PORT": str(SIP_PORT), "WS_PORT": str(WS_PORT),
    }
    if not re.fullmatch(r"[0-9a-f]{32}", fill["FINGERPRINT"] or ""):
        raise Stop("the read answer has no fingerprint of internal's settings")
    out = template
    for k, v in fill.items():
        out = out.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z_]+\}\}", out)
    assert not left, f"template placeholders left: {left}"
    return out


def diff(state: dict, target: str) -> str:
    rows = plan(state, target)
    internal = [(n, v) for n, v in state["internal"]]
    over = dict(overrides(target))
    inter: dict[str, list[str]] = {}
    for n, v in internal:
        inter.setdefault(n, []).append(v)
    lines = [f"apps profile for FreeSWITCH host {state['hostname']} ({target}), from internal's {len(internal)} enabled settings:"]
    kept = [f"{n}={v}" for n, v in rows if n not in over]
    for n in sorted(over):
        if inter.get(n) == [over[n]]:
            lines.append(f"  set      {n} = {over[n]} (internal's value too)")
        elif n in inter:
            lines.append(f"  changed  {n}: {' | '.join(inter[n])}  ->  {over[n]}")
        else:
            lines.append(f"  added    {n} = {over[n]}")
    for n in sorted({n for n, _ in internal if removed(n) and n not in over}):
        lines.append(f"  removed  {n} ({' | '.join(inter[n])})")
    lines.append(f"  kept     {len(kept)} as internal: " + ", ".join(kept))
    lines.append("  domains  all (alias false, parse false)")
    lines.append(f"  in all   {len(rows)} settings; SIP {LOOPBACK}:{SIP_PORT}, WS {LOOPBACK}:{WS_PORT}, no WSS, no TLS, codecs {CODECS}")
    g = state.get("guard") or []
    if g == [[GUARD_LIST, "deny", "allow", GUARD_CIDR]]:
        lines.append(f"event guard: access control {GUARD_LIST} already allows {GUARD_CIDR} (kept)")
    elif not g:
        lines.append(f"event guard: adds access control {GUARD_LIST} (default deny) with one allow node {GUARD_CIDR}; no profile applies it")
    else:
        lines.append(f"event guard: access control {GUARD_LIST} exists but is not exactly one allow node {GUARD_CIDR}: apply will stop")
    return "\n".join(lines)


def differences(state: dict, target: str) -> list[str]:
    """What keeps the engine's apps rows from being exactly the render's: the settings (enabled, in any order; none disabled), the profile
    row (one, enabled, FreeSWITCH's hostname: else sofia.conf.lua leaves it out and no start or restart brings it up), its domain row, and
    the event guard's list. Empty when apply may treat the rows as its own."""
    out = []
    want = sorted(plan(state, target))
    have = sorted((n, v) for n, v, e in state.get("apps", []) if e)
    if want != have:
        extra, missing = sorted(set(have) - set(want)), sorted(set(want) - set(have))
        out.append("settings differ" + (f" (not in the render: {', '.join(n for n, _ in extra)})" if extra else "")
                   + (f" (missing or changed: {', '.join(n for n, _ in missing)})" if missing else ""))
    off = sorted({n for n, v, e in state.get("apps", []) if not e})
    if off:
        out.append(f"disabled settings: {', '.join(off)}")
    profiles = state.get("apps_profiles", [])
    if [(p.get("enabled"), p.get("hostname")) for p in profiles] != [(True, state.get("hostname"))]:
        out.append(f"the profile row is not one enabled apps profile for {state.get('hostname')} "
                   f"(found {[(p.get('enabled'), p.get('hostname')) for p in profiles]})")
    if state.get("apps_domains") != [["all", "false", "false"]]:
        out.append(f"its domain rows are not one row all (found {state.get('apps_domains')})")
    if (state.get("guard") or []) != [[GUARD_LIST, "deny", "allow", GUARD_CIDR]]:
        out.append(f"the event guard's {GUARD_LIST} is not default deny with one allow node {GUARD_CIDR} (found {state.get('guard')})")
    return out


def same(state: dict, target: str) -> bool:
    """The engine's apps rows are exactly the render's (differences() is empty)."""
    return not differences(state, target)


def verify_db(state: dict, target: str) -> list[tuple[bool, str]]:
    out: list[tuple[bool, str]] = []
    ok = lambda cond, what: out.append((bool(cond), what))   # noqa: E731
    profiles = state.get("apps_profiles", [])
    ok(len(profiles) == 1 and profiles[0].get("enabled") is True, f"one enabled apps profile in the database (found {len(profiles)})")
    ok(all(p.get("hostname") == state.get("hostname") for p in profiles), f"its hostname is FreeSWITCH's ({state.get('hostname')})")
    rows = state.get("apps", [])
    on: dict[str, list[str]] = {}
    for n, v, e in rows:
        if e:
            on.setdefault(n, []).append(v)
    ok(on.get("sip-ip") == [LOOPBACK], f"sip-ip is {LOOPBACK} only (found {on.get('sip-ip')})")
    ok(on.get("sip-port") == [str(SIP_PORT)], f"sip-port is {SIP_PORT} (found {on.get('sip-port')})")
    ok(on.get("ws-binding") == [f"{LOOPBACK}:{WS_PORT}"], f"ws-binding is {LOOPBACK}:{WS_PORT} only (found {on.get('ws-binding')})")
    bad = sorted({n for n, _, _ in rows if forbidden(n)})
    ok(not bad, "no wss-binding, TLS or ACL but the candidate ACL, enabled or not" + (f" (found {', '.join(bad)})" if bad else ""))
    ok(on.get("inbound-codec-prefs") == [CODECS] and on.get("outbound-codec-prefs") == [CODECS], f"codec lists are literally {CODECS}")
    ok(on.get("apply-candidate-acl") == [TARGETS.get(target)], f"candidate ACL is {TARGETS.get(target)} (found {on.get('apply-candidate-acl')})")
    ok(on.get("auth-calls") == ["true"] and on.get("accept-blind-reg") == ["false"] and on.get("accept-blind-auth") == ["false"]
       and on.get("inbound-reg-force-matching-username") == ["true"], "digest on every call and registration, no blind registration")
    ok(on.get("confirm-blind-transfer") == ["true"],
       f"confirm-blind-transfer is true: a blind transfer's real outcome is reported (found {on.get('confirm-blind-transfer')})")
    ok(on.get("enable-chat") == ["false"], f"enable-chat is false: SIP text messages are off (found {on.get('enable-chat')})")
    out += verify_engine(state)
    ok(state.get("apps_domains") == [["all", "false", "false"]], f"one domain row, all (found {state.get('apps_domains')})")
    g = state.get("guard") or []
    ok(g == [[GUARD_LIST, "deny", "allow", GUARD_CIDR]], f"event guard: {GUARD_LIST} holds exactly one allow node {GUARD_CIDR} (found {g})")
    refs = state.get("guard_refs") or []
    ok(not refs and not state.get("guard_global_refs"),
       f"no profile or global setting applies {GUARD_LIST}" + (f" (found {refs}, {state.get('guard_global_refs')} global)" if refs or
                                                                state.get("guard_global_refs") else ""))
    return out


def verify_engine(state: dict) -> list[tuple[bool, str]]:
    """What every engine must have, whatever `apps` holds: text messages and DTDs off (docs/ENGINE-CHAT-OFF.md), no trunk pinged
    (docs/911-SECOND-WAY-OUT.md) and none of STAY_OFF set."""
    chat = state.get("chat") or []
    on = [name for name, values in chat if values != ["false"]]
    dtd = state.get("dtd") or []
    return [(chat and not on, "SIP text messages are off (enable-chat=false) on every enabled SIP profile"
             + (f" (not on {', '.join(on)})" if on else "" if chat else " (no profile was read)")),
            (dtd == [["set", "true"]], f"XML DTDs are off: one Variables row sets xml_disable_dtd=true (found {dtd})"),
            (state.get("pinged") == [], "FreeSWITCH pings no trunk that carries calls" + (
                f" (it pings {', '.join(state['pinged'])}: one unanswered ping, and every call on it is refused, 911 too; take the ping off)" if state.get("pinged")
                else "" if "pinged" in state else " (the trunks were not read)")),
            (state.get("stay_off") == [], f"none of the settings that harm desk phones is on (found {state.get('stay_off')})")]


def _ss_local(line: str) -> tuple[str, str, str, int] | None:
    """(netid, address, process, port) from one `ss -H -lntup` line."""
    f = line.split()
    if len(f) < 5:
        return None
    addr, _, port = f[4].rpartition(":")
    addr = re.sub(r"%[^\]]*$", "", addr.strip("[]")).rstrip("]").lstrip("[")
    proc = re.search(r'users:\(\("([^"]+)"', line)
    try:
        return f[0], addr, proc.group(1) if proc else "", int(port)
    except ValueError:
        return None


def sofia_profiles(status: str) -> dict[str, list[tuple[str, str]]]:
    """`sofia status`: profile name -> [(data, state)] (a profile may print more than one row)."""
    out: dict[str, list[tuple[str, str]]] = {}
    for line in status.splitlines():
        f = line.split()
        if len(f) >= 4 and f[1] == "profile":
            out.setdefault(f[0], []).append((f[2], " ".join(f[3:])))
    return out


def profile_detail(text: str) -> dict[str, str]:
    """`sofia status profile <name>`: key -> value (empty when the profile is not running). mod_sofia leaves out the keys of bindings and
    addresses that are not set (WS-BIND-URL, WSS-BIND-URL, TLS-URL, TLS-BIND-URL, Ext-RTP-IP, Ext-SIP-IP)."""
    out = {}
    for line in text.splitlines():
        if "\t" in line:
            k, _, v = line.partition("\t")
            out[k.strip()] = v.strip()
    return out


def _host_port(url: str) -> tuple[str, int] | None:
    m = re.search(r"@\[?([0-9A-Za-z.:]+?)\]?:(\d+)", url or "")
    return (m.group(1), int(m.group(2))) if m else None


def verify_fs(status: str, detail: str, ss: str, dtd: str) -> list[tuple[bool, str]]:
    out: list[tuple[bool, str]] = []
    ok = lambda cond, what: out.append((bool(cond), what))   # noqa: E731
    profiles = sofia_profiles(status)
    rows = profiles.get("apps", [])
    ok(rows and all(s.startswith("RUNNING") for _, s in rows), f"FreeSWITCH runs the apps profile ({rows or 'not listed'})")
    ok(all(_host_port(d) == (LOOPBACK, SIP_PORT) for d, _ in rows), f"its SIP URL is {LOOPBACK}:{SIP_PORT}")
    d = profile_detail(detail)
    ok(_host_port(d.get("WS-BIND-URL")) == (LOOPBACK, WS_PORT), f"WS bound on {LOOPBACK}:{WS_PORT} (found {d.get('WS-BIND-URL')})")
    # mod_sofia prints WS-BIND-URL, WSS-BIND-URL, TLS-URL and TLS-BIND-URL only when the binding is set, so an unset one is simply absent.
    ok(not d.get("WSS-BIND-URL") and not d.get("TLS-BIND-URL") and not d.get("TLS-URL"), "no WSS and no TLS binding")
    ok((d.get("CODECS IN", "").split(",") or [""])[0].upper() == "OPUS" and (d.get("CODECS OUT", "").split(",") or [""])[0].upper() == "OPUS",
       f"Opus first both ways (in {d.get('CODECS IN')}, out {d.get('CODECS OUT')})")
    ok(any(s.startswith("RUNNING") for _, s in profiles.get("internal", [])), "internal still runs")
    ok(dtd.strip() == "true", f"XML DTDs are off in the running engine: xml_disable_dtd is true (found {dtd.strip() or 'nothing'})")
    socks = [x for x in map(_ss_local, ss.splitlines()) if x and x[3] in (SIP_PORT, WS_PORT)]
    off = [f"{n} {a}:{p} ({pr})" for n, a, pr, p in socks if a != LOOPBACK]
    ok(socks and not off, f"every socket on {SIP_PORT} and {WS_PORT} is on {LOOPBACK}" + (f" (off loopback: {', '.join(off)})" if off else
                                                                                          "" if socks else " (none listening)"))
    return out


def _print(results: list[tuple[bool, str]]) -> int:
    for good, what in results:
        print(("ok    " if good else "FAIL  ") + what)
    return 0 if all(g for g, _ in results) else 1


def _sections(text: str) -> dict[str, str]:
    out, key = {}, None
    for line in text.splitlines():
        if line.startswith("== "):
            key = line[3:].strip()
            out[key] = ""
        elif key is not None:
            out[key] += line + "\n"
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["read-sql", "render", "diff", "same", "verify-db", "verify-fs"])
    ap.add_argument("--hostname", default="")
    ap.add_argument("--target", default="staging", choices=sorted(TARGETS))
    ap.add_argument("--template", default=None)
    a = ap.parse_args(argv)
    try:
        if a.command == "read-sql":
            sys.stdout.write(read_sql(a.hostname))
            return 0
        if a.command == "verify-fs":
            s = _sections(sys.stdin.read())
            return _print(verify_fs(s.get("sofia status", ""), s.get("sofia status profile apps", ""), s.get("ss", ""),
                                    s.get("global_getvar xml_disable_dtd", "")))
        state = json.loads(sys.stdin.read())
        if a.command == "render":
            import os
            path = a.template or os.path.join(os.path.dirname(os.path.abspath(__file__)), "apps-profile.sql.tmpl")
            with open(path) as f:
                sys.stdout.write(render(state, a.target, f.read()))
            return 0
        if a.command == "diff":
            print(diff(state, a.target))
            return 0
        if a.command == "same":
            diffs = differences(state, a.target)
            for d in diffs:
                print(f"  differs: {d}")
            return 1 if diffs else 0
        return _print(verify_db(state, a.target))
    except Stop as e:
        print(f"STOP: {e}; nothing was written", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
