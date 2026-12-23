"""A1's engine scripts (docs/A1-PLAN.md §5 P9, §12.1–12.3, 12.6), run against a fake engine (conftest.py: ssh lands in tmp_path, SQL on a
throwaway PostgreSQL with FusionPBX's tables, FreeSWITCH and the system tools played by fake_engine.py). Nothing here reaches a host.

What the plan's done-when asks, and where:
  - bash -n on every script                                                 test_every_script_parses
  - the rendered SQL, staging and production: binds only 127.0.0.1, no
    wss-binding, no apply-inbound/register/proxy-acl, literal codec lists   test_the_render_*
  - the rendered coturn config denies every peer but the media address      test_coturn_config_*
  - (review) the relay reaches the media address on the RTP range only      test_coturn_install_refuses_*, test_firewall_relay_*,
                                                                            test_staging_check_*
  - installers never write a secret to stdout                               test_coturn_install_*, test_no_script_prints_a_secret
"""
from __future__ import annotations

import json
import re
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "engine"))
import apps_profile as ap  # noqa: E402

TEMPLATE = (REPO / "engine/apps-profile.sql.tmpl").read_text()
# Every A1 script: the engine's (P9a; prove-apps.sh and the harness's, P9b), vox-gateway's installer, staging-check.sh and dev-stack.sh (seed-a1).
SCRIPTS = sorted(str(p.relative_to(REPO)) for p in [*(REPO / "engine").rglob("*.sh"), *(REPO / "gateway").glob("*.sh"),
                                                     *(REPO / "gateway/scripts").glob("*.sh"), REPO / "scripts/staging-check.sh",
                                                     REPO / "scripts/dev-stack.sh"])
FORBIDDEN_NAMES = {"wss-binding", "apply-inbound-acl", "apply-register-acl", "apply-proxy-acl", "apply-nat-acl"}


def internal_state(target_like: str = "staging") -> dict:
    """The read answer for staging's internal (conftest.INTERNAL: SPIKES §2e), or a production-like one (CT 600: public external
    addresses, the providers ACL on inbound and register, WSS off, no candidate ACL)."""
    from conftest import INTERNAL
    rows = []
    for line in INTERNAL.splitlines():
        n, v, e = line.split("|")
        if e == "t":
            rows.append([n, "(hidden)" if re.search("pass|secret|key", n, re.I) else ("" if v == "~" else v)])
    if target_like == "production":
        rows = [r for r in rows if r[0] not in ("wss-binding", "apply-candidate-acl")]
        rows = [[n, "203.0.113.20" if n in ("ext-rtp-ip", "ext-sip-ip") else v] for n, v in rows]
        rows += [["apply-register-acl", "providers"], ["apply-proxy-acl", "providers"]]
    rows.sort(key=lambda r: (r[0].encode(), r[1].encode()))
    return {"hostname": "vox-staging" if target_like == "staging" else "fusionpbx-a", "internal_profiles": 1, "internal": rows,
            "fingerprint": "0" * 32, "apps_profiles": [], "apps": [], "apps_domains": [], "port_users": [], "guard": [], "guard_refs": [],
            "guard_global_refs": 0, "chat": [["external", ["false"]], ["internal", ["false"]]], "dtd": [["set", "true"]], "pinged": [], "stay_off": []}


def inserted_settings(sql: str) -> list[tuple[str, str]]:
    """The (name, value) of every setting row the rendered SQL inserts."""
    block = sql.split("insert into v_sip_profile_settings", 1)[1].split(";\n", 1)[0]
    return [(m.group(1).replace("''", "'"), m.group(2).replace("''", "'"))
            for m in re.finditer(r"^  \('[0-9a-f-]{36}', '[0-9a-f-]{36}', '((?:[^']|'')*)', '((?:[^']|'')*)', true, ", block, re.M)]


# ---------------------------------------------------------------------------------------------------------------- the render (pure)

@pytest.mark.parametrize("target", ["staging", "production"])
def test_the_render_binds_only_loopback_drops_every_bypass_and_lists_codecs_literally(target):
    st = internal_state(target)
    sql = ap.render(st, target, TEMPLATE)
    rows = inserted_settings(sql)
    got = {}
    for n, v in rows:
        got.setdefault(n, []).append(v)
    assert len(rows) == int(re.search(r"did not get its (\d+) settings", sql).group(1)) == len(ap.plan(st, target))
    assert got["sip-ip"] == ["127.0.0.1"] and got["sip-port"] == ["5190"] and got["ws-binding"] == ["127.0.0.1:5191"]
    assert not FORBIDDEN_NAMES & set(got) and not [n for n in got if n == "tls" or n.startswith("tls-")]
    assert [n for n in got if n.startswith("apply-")] == ["apply-candidate-acl"]
    assert got["apply-candidate-acl"] == [{"staging": "rfc1918.auto", "production": "wan.auto"}[target]]
    assert got["inbound-codec-prefs"] == got["outbound-codec-prefs"] == ["OPUS,G722,PCMU,PCMA"]
    assert "global_codec_prefs" not in sql and "0.0.0.0" not in sql and "::" not in sql
    for name in FORBIDDEN_NAMES:                                                # not even in a check: the SQL never names them
        assert name not in sql, name
    # Every value that binds SIP is loopback; media (rtp-ip, ext-rtp-ip) stays internal's, so devices reach FreeSWITCH directly.
    bind = {n: v for n, v in rows if n in ("sip-ip", "ws-binding", "wss-binding", "bind-params") or n.endswith("-binding")}
    assert bind and all(v.startswith("127.0.0.1") for v in bind.values())
    internal = dict((n, v) for n, v in st["internal"])
    assert got["rtp-ip"] == [internal["rtp-ip"]] and got["ext-rtp-ip"] == [internal["ext-rtp-ip"]]
    assert got["auth-calls"] == ["true"] and got["accept-blind-reg"] == got["accept-blind-auth"] == ["false"]
    assert got["inbound-reg-force-matching-username"] == ["true"] and got["multiple-registrations"] == ["contact"]
    assert got["dtmf-type"] == ["rfc2833"] and got["rfc2833-pt"] == ["101"]
    assert got["liberal-dtmf"] == ["true"]                                       # the app's SIP INFO digits are accepted (no RTCDTMFSender on Android)
    assert got["confirm-blind-transfer"] == ["true"]                           # P6c: a blind transfer's real outcome, both targets
    assert got["vad"] == ["both", "in"]                                         # a name internal holds twice is cloned twice
    assert "photonvox-local" in sql and "'127.0.0.1/32'" in sql                # the event guard's allow rides along
    assert ap.render(st, target, TEMPLATE) == sql                               # name-based ids: the same render every time


def test_the_render_refuses_what_it_cannot_copy_safely():
    base = internal_state()
    for change, why in [({"internal_profiles": 0}, "wanted exactly 1"), ({"internal_profiles": 2}, "wanted exactly 1"),
                        ({"internal": base["internal"] + [["sip-password", "(hidden)"]]}, "look secret"),
                        ({"internal": base["internal"] + [["user-agent-string", "a\nb"]]}, "line break"),
                        ({"hostname": "vox staging; rm -rf /"}, "plain host name"), ({"internal": []}, "no enabled settings")]:
        with pytest.raises(ap.Stop, match=why):
            ap.render({**base, **change}, "staging", TEMPLATE)
    with pytest.raises(ap.Stop, match="fingerprint"):
        ap.render({**base, "fingerprint": None}, "staging", TEMPLATE)
    with pytest.raises(ap.Stop, match="unknown target"):
        ap.plan(base, "lab")
    with pytest.raises(ap.Stop):
        ap.read_sql("bad'host")
    # tls-passphrase is secret-looking but removed with the rest of TLS, so it never stops a render (and is never copied).
    assert "tls-passphrase" not in dict(ap.plan(base, "staging"))


def test_the_render_never_copies_a_setting_that_opens_or_changes_a_listener():
    """A hand-tuned internal (FusionPBX's internal.xml.noload ships both, disabled) with `alias` (another SIP listener at its URL) and
    `bind-params` (appended to the bind URL) enabled: the apps profile copies neither, and verify-db refuses either, enabled or not."""
    base = internal_state("production")
    tuned = {**base, "internal": sorted(base["internal"] + [["alias", "sip:203.0.113.20:5555"], ["bind-params", "transport=udp"]],
                                        key=lambda r: (r[0].encode(), r[1].encode()))}
    for target in ("staging", "production"):
        sql = ap.render(tuned, target, TEMPLATE)
        names = {n for n, _ in inserted_settings(sql)}
        assert not {"alias", "bind-params"} & names and "5555" not in sql and "transport=udp" not in sql
    out = ap.diff(tuned, "production")
    assert "removed  alias (sip:203.0.113.20:5555)" in out and "removed  bind-params (transport=udp)" in out
    for name in ("alias", "bind-params"):
        assert ap.forbidden(name) and ap.removed(name)
        rows = [[n, v, True] for n, v in ap.plan(base, "staging")] + [[name, "x", False]]
        st = {**base, "apps_profiles": [{"enabled": True, "hostname": base["hostname"]}], "apps": rows,
              "apps_domains": [["all", "false", "false"]], "guard": [[ap.GUARD_LIST, "deny", "allow", ap.GUARD_CIDR]]}
        assert any(not ok and name in what for ok, what in ap.verify_db(st, "staging")), name


@pytest.mark.parametrize("target", ["staging", "production"])
def test_the_render_confirms_blind_transfers_whatever_internal_says(target):
    """P6c (docs/A1-PLAN.md §12.8 item 19): with FreeSWITCH's default a blind transfer is reported done before the dial plan runs, so a
    transfer the transferor's class refuses read as done (L2's proof 13). The apps profile always sets confirm-blind-transfer to true: an
    internal that sets it otherwise is overridden, never copied, and verify-db fails on rows that leave it out or turn it off."""
    base = internal_state(target)
    for internal in (base["internal"], base["internal"] + [["confirm-blind-transfer", "false"]]):
        st = {**base, "internal": sorted(internal, key=lambda r: (r[0].encode(), r[1].encode()))}
        rows = inserted_settings(ap.render(st, target, TEMPLATE))
        assert [v for n, v in rows if n == "confirm-blind-transfer"] == ["true"]
    out = ap.diff({**base, "internal": base["internal"] + [["confirm-blind-transfer", "false"]]}, target)
    assert "changed  confirm-blind-transfer: false  ->  true" in out
    good = [[n, v, True] for n, v in ap.plan(base, target)]
    db = {**base, "apps_profiles": [{"enabled": True, "hostname": base["hostname"]}], "apps_domains": [["all", "false", "false"]],
          "guard": [[ap.GUARD_LIST, "deny", "allow", ap.GUARD_CIDR]]}
    assert all(ok for ok, _ in ap.verify_db({**db, "apps": good}, target))
    for rows in ([r for r in good if r[0] != "confirm-blind-transfer"],
                 [[n, "false" if n == "confirm-blind-transfer" else v, e] for n, v, e in good],
                 [[n, v, n != "confirm-blind-transfer"] for n, v, _ in good]):
        failed = [what for ok, what in ap.verify_db({**db, "apps": rows}, target) if not ok]
        assert len(failed) == 1 and "confirm-blind-transfer" in failed[0], failed
        assert not ap.same({**db, "apps": rows}, target)


def test_the_diff_shows_every_change_against_internal():
    out = ap.diff(internal_state(), "staging")
    for line in ("changed  sip-ip: $${local_ip_v4}  ->  127.0.0.1", "changed  inbound-codec-prefs: $${global_codec_prefs}  ->  OPUS,G722",
                 "removed  wss-binding (:7443)", "removed  apply-inbound-acl (providers)", "removed  apply-nat-acl (nat.auto)",
                 "removed  tls-sip-port (5061)", "added    ws-binding = 127.0.0.1:5191", "added    multiple-registrations = contact",
                 "added    confirm-blind-transfer = true",
                 "adds access control photonvox-local"):
        assert line in out, line
    assert "(hidden)" not in out.split("kept", 1)[1]


def test_verify_fs_reads_freeswitch_and_the_sockets():
    status = ("                     Name\t   Type\tData\tState\n" + "\n".join(
        f"{n:>25}\tprofile\tsip:mod_sofia@{a}\tRUNNING (0)" for n, a in [("internal", "10.10.0.60:5060"), ("apps", "127.0.0.1:5190")]))
    detail = ("Name             \tapps\nURL              \tsip:mod_sofia@127.0.0.1:5190\n"
              "WS-BIND-URL      \tsip:mod_sofia@127.0.0.1:5191;transport=ws\nCODECS IN        \tOPUS,G722,PCMU,PCMA\n"
              "CODECS OUT       \tOPUS,G722,PCMU,PCMA\n")
    ss = ('tcp LISTEN 0 4096 127.0.0.1:5191 0.0.0.0:* users:(("freeswitch",pid=1,fd=2))\n'
          'udp UNCONN 0 0 127.0.0.1:5190 0.0.0.0:* users:(("freeswitch",pid=1,fd=3))\n'
          'tcp LISTEN 0 4096 10.10.0.60:5060 0.0.0.0:* users:(("freeswitch",pid=1,fd=4))\n')
    assert all(ok for ok, _ in ap.verify_fs(status, detail, ss, "true"))
    # mod_sofia prints no WSS-BIND-URL, TLS-URL or TLS-BIND-URL key when those are unset (the detail above has none), and an empty one
    # would mean the same.
    assert "WSS-BIND-URL" not in detail and "TLS-BIND-URL" not in detail
    assert all(ok for ok, _ in ap.verify_fs(status, detail + "WSS-BIND-URL     \t\nTLS-BIND-URL     \t\n", ss, "true"))
    bad = {
        "tls": ap.verify_fs(status, detail + "TLS-URL          \tsips:mod_sofia@127.0.0.1:5061\n", ss, "true"),
        "not running": ap.verify_fs(status.replace("apps", "appz"), detail, ss, "true"),
        "wss": ap.verify_fs(status, detail + "WSS-BIND-URL     \tsips:mod_sofia@127.0.0.1:7443;transport=wss\n", ss, "true"),
        "g722 first": ap.verify_fs(status, detail.replace("IN        \tOPUS,G722", "IN        \tG722,OPUS"), ss, "true"),
        "wildcard": ap.verify_fs(status, detail, ss + 'tcp LISTEN 0 4096 0.0.0.0:5191 0.0.0.0:* users:(("freeswitch",pid=1,fd=5))\n', "true"),
        "ipv6": ap.verify_fs(status, detail, ss + 'udp UNCONN 0 0 [::]:5190 [::]:* users:(("freeswitch",pid=1,fd=6))\n', "true"),
        "ws off loopback": ap.verify_fs(status, detail.replace("127.0.0.1:5191", "10.10.0.60:5191"), ss, "true"),
    }
    for why, results in bad.items():
        assert not all(ok for ok, _ in results), why


# ---------------------------------------------------------------------------------------------------------------- the SQL, on PostgreSQL

def _psql(db, sql: str, check: bool = True) -> subprocess.CompletedProcess:
    import os
    return subprocess.run(["psql", "-d", "fusionpbx", "-qtAX", "-v", "ON_ERROR_STOP=1"], input=sql, text=True, capture_output=True,
                          env={**os.environ, **db.env}, check=check)


def _read(db, hostname: str = "vox-staging") -> dict:
    return json.loads(_psql(db, ap.read_sql(hostname)).stdout)


def test_the_rendered_sql_writes_the_profile_and_the_guard_and_stops_on_any_surprise(db):
    st = _read(db)
    assert st["internal_profiles"] == 1 and st["fingerprint"] and ["tls-passphrase", "(hidden)"] in st["internal"]
    sql = ap.render(st, "staging", TEMPLATE)
    _psql(db, sql)
    after = _read(db)
    assert all(ok for ok, _ in ap.verify_db(after, "staging")), ap.verify_db(after, "staging")
    assert ap.same(after, "staging") and after["internal"] == st["internal"]               # internal untouched
    assert db("select sip_profile_hostname, sip_profile_description from v_sip_profiles where sip_profile_name = 'apps'") == \
        [("vox-staging", "PhotonVox apps profile")]
    # Again: stops (the profile is there), writes nothing.
    r = _psql(db, sql, check=False)
    assert r.returncode != 0 and "already there" in r.stderr
    assert db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(1,)]
    # internal changed between the read and the write: stops.
    db("delete from v_sip_profile_settings where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')")
    db("delete from v_sip_profile_domains where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')")
    db("delete from v_sip_profiles where sip_profile_name = 'apps'")
    db("update v_sip_profile_settings set sip_profile_setting_value = '5062' where sip_profile_setting_name = 'sip-port' and sip_profile_uuid = "
       "(select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal')")
    r = _psql(db, sql, check=False)
    assert r.returncode != 0 and "changed since they were read" in r.stderr
    assert db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(0,)]


def test_the_sql_stops_when_the_guards_list_is_not_what_it_writes_or_a_port_is_taken(db):
    st = _read(db)
    sql = ap.render(st, "staging", TEMPLATE)
    db("insert into v_access_controls values (gen_random_uuid(), 'photonvox-local', 'deny', '', now())")
    db("insert into v_access_control_nodes select gen_random_uuid(), access_control_uuid, 'allow', '0.0.0.0/0', '', now() "
       "from v_access_controls where access_control_name = 'photonvox-local'")
    r = _psql(db, sql, check=False)
    assert r.returncode != 0 and "is not default deny with one allow node" in r.stderr
    # Default allow stops it too, with no node (which no node join would see) or with exactly the node this writes.
    db("delete from v_access_control_nodes where node_cidr = '0.0.0.0/0'")
    db("update v_access_controls set access_control_default = 'allow' where access_control_name = 'photonvox-local'")
    for nodes in ([], ["127.0.0.1/32"]):
        db("delete from v_access_control_nodes where access_control_uuid in (select access_control_uuid from v_access_controls "
           "where access_control_name = 'photonvox-local')")
        for cidr in nodes:
            db("insert into v_access_control_nodes select gen_random_uuid(), access_control_uuid, 'allow', %s, '', now() "
               "from v_access_controls where access_control_name = 'photonvox-local'", (cidr,))
        r = _psql(db, sql, check=False)
        assert r.returncode != 0 and "is not default deny with one allow node" in r.stderr, nodes
        assert db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(0,)]
        assert db("select access_control_default from v_access_controls where access_control_name = 'photonvox-local'") == [("allow",)]
    db("delete from v_access_control_nodes where access_control_uuid in (select access_control_uuid from v_access_controls "
       "where access_control_name = 'photonvox-local')")
    db("update v_access_controls set access_control_default = 'deny' where access_control_name = 'photonvox-local'")
    _psql(db, sql)                       # an empty list of that name is completed, not duplicated
    assert db("select count(*) from v_access_controls where access_control_name = 'photonvox-local'") == [(1,)]
    assert all(ok for ok, _ in ap.verify_db(_read(db), "staging"))
    db("delete from v_sip_profile_settings where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')")
    db("delete from v_sip_profile_domains where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')")
    db("delete from v_sip_profiles where sip_profile_name = 'apps'")
    db("update v_sip_profile_settings set sip_profile_setting_value = '5190' where sip_profile_setting_name = 'sip-port' and sip_profile_uuid = "
       "(select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    with pytest.raises(ap.Stop, match="another enabled profile uses port 5190"):
        ap.render(_read(db), "staging", TEMPLATE)                               # seen in the read, so nothing is written
    r = _psql(db, sql, check=False)                    # and again inside the transaction (a change since the SQL was rendered)
    assert r.returncode != 0 and "another profile uses port" in r.stderr
    db("update v_sip_profile_settings set sip_profile_setting_value = '5080' where sip_profile_setting_value = '5190' and sip_profile_uuid = "
       "(select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    db("update v_sip_profile_settings set sip_profile_setting_value = '10.10.0.60:5191', sip_profile_setting_enabled = true "
       "where sip_profile_setting_name = 'ws-binding' and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal')")
    with pytest.raises(ap.Stop, match="another enabled profile uses port"):
        ap.render(_read(db), "staging", TEMPLATE)


def test_verify_db_fails_on_every_unsafe_setting(db):
    _psql(db, ap.render(_read(db), "staging", TEMPLATE))
    apps = "(select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')"
    for change, why in [
        (f"insert into v_sip_profile_settings values (gen_random_uuid(), {apps}, 'apply-inbound-acl', 'providers', false)", "no wss-binding"),
        (f"insert into v_sip_profile_settings values (gen_random_uuid(), {apps}, 'wss-binding', ':7443', true)", "no wss-binding"),
        (f"update v_sip_profile_settings set sip_profile_setting_value = '0.0.0.0' where sip_profile_setting_name = 'sip-ip' and sip_profile_uuid = {apps}", "sip-ip"),
        (f"update v_sip_profile_settings set sip_profile_setting_value = ':5191' where sip_profile_setting_name = 'ws-binding' and sip_profile_uuid = {apps}", "ws-binding"),
        (f"update v_sip_profile_settings set sip_profile_setting_value = '$${{global_codec_prefs}}' where sip_profile_setting_name = 'inbound-codec-prefs' and sip_profile_uuid = {apps}", "codec"),
        ("update v_sip_profile_settings set sip_profile_setting_value = 'photonvox-local' where sip_profile_setting_name = 'apply-inbound-acl' and "
         "sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')", "applies photonvox-local"),
        ("update v_sofia_global_settings set global_setting_value = 'photonvox-local'", "applies photonvox-local"),
        ("delete from v_access_control_nodes where node_cidr = '127.0.0.1/32'", "event guard"),
        (f"update v_sip_profile_settings set sip_profile_setting_value = 'false' where sip_profile_setting_name = 'auth-calls' and sip_profile_uuid = {apps}", "digest"),
    ]:
        _reset(db)
        assert all(ok for ok, _ in ap.verify_db(_read(db), "staging"))
        db(change)
        res = ap.verify_db(_read(db), "staging")
        assert any(not ok and why in what for ok, what in res), (change, res)


def _reset(db) -> None:
    """Back to the rendered state: the apps rows and the guard's list written afresh, every case's change undone."""
    for sql in ("delete from v_sip_profile_settings where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')",
                "delete from v_sip_profile_domains where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')",
                "delete from v_sip_profiles where sip_profile_name = 'apps'",
                "delete from v_sip_profile_settings where sip_profile_uuid is null",
                "update v_sofia_global_settings set global_setting_value = '0'",
                "update v_sip_profile_settings set sip_profile_setting_value = 'providers' where sip_profile_setting_value = 'photonvox-local'",
                "delete from v_access_control_nodes where access_control_uuid in (select access_control_uuid from v_access_controls where access_control_name = 'photonvox-local')",
                "delete from v_access_controls where access_control_name = 'photonvox-local'"):
        db(sql)
    _psql(db, ap.render(_read(db), "staging", TEMPLATE))


# ---------------------------------------------------------------------------------------------------------------- apps-profile.sh

def test_apps_profile_check_reads_only_and_renders_for_review(engine):
    r = engine.run("engine/staging/apps-profile.sh", "check")
    assert r.returncode == 0, r.stderr
    assert "removed  apply-inbound-acl (providers)" in r.stdout and "ports 5190 and 5191: free" in r.stdout
    assert "EXT-RTP-IP" in r.stdout and "registrations 22, calls 2" in r.stdout
    sql = (engine.tmp / "state-dir/apps-profile.sql").read_text()
    assert inserted_settings(sql) and "vox-staging" in sql
    assert engine.db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(0,)]
    fs = engine.calls("fs_cli")
    assert not [c for c in fs if "start" in c or "reloadxml" in c or "stop" in c or "restart" in c]
    assert (engine.root / "var/cache/fusionpbx/vox-staging.configuration.sofia.conf").exists()      # the cache is left alone


def test_apps_profile_apply_writes_clears_the_cache_starts_without_a_restart_and_verifies(engine):
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "started without a FreeSWITCH restart" in r.stdout and "FAIL" not in r.stdout
    assert "ok    every socket on 5190 and 5191 is on 127.0.0.1" in r.stdout and "ok    registrations not fewer than before (22 -> 22)" in r.stdout
    fs = [c.split(" ", 1)[1] for c in engine.calls("fs_cli")]
    assert fs.index("reloadxml") < fs.index("sofia profile apps start")
    assert not [c for c in fs if "restart" in c or "internal" in c and "status" not in c]           # never a restart, never internal
    assert not [c for c in engine.calls("systemctl") if "restart" in c]
    rm = [c for c in engine.calls("ssh") if c.startswith("ssh rm -f ") and "vox-staging.configuration.sofia.conf" in c]
    assert rm and not (engine.root / "var/cache/fusionpbx/vox-staging.configuration.sofia.conf").exists()
    assert engine.state()["running"]["apps"]["sip"] == ["127.0.0.1", 5190]
    backups = list((engine.root / "root/photonvox-a1").glob("apps-profile.bak-a1-*.json"))
    assert len(backups) == 1 and json.loads(backups[0].read_text())["internal"]
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    # A rerun: nothing written again, nothing started again, verify passes.
    engine.clear_log()
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 0 and "already there, as rendered" in r.stdout and "already running" in r.stdout, r.stdout + r.stderr
    assert not [c for c in engine.calls("fs_cli") if "start" in c]
    assert engine.db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(1,)]
    r = engine.run("engine/staging/apps-profile.sh", "verify")
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout


def test_apps_profile_stops_when_the_profile_does_not_start_and_restarts_only_when_asked(engine):
    engine.change(fail_start=True)
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 1 and "STOP: the apps profile did not start" in r.stderr and "apply --restart" in r.stderr
    assert not [c for c in engine.calls("systemctl") if "restart" in c]
    assert "apps" not in engine.state()["running"]
    r = engine.run("engine/staging/apps-profile.sh", "apply", "--restart")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "already there, as rendered" in r.stdout and "restarting FreeSWITCH (--restart)" in r.stdout and "FAIL" not in r.stdout
    assert [c for c in engine.calls("systemctl") if "restart" in c] == ["systemctl restart freeswitch"]
    assert engine.state()["restarts"] == 1 and "apps" in engine.state()["running"]
    assert not [c for c in engine.calls("fs_cli") if "restart" in c]                                   # never a profile restart
    engine.clear_log()
    for args in (["check", "--restart"], ["verify", "--restart"], ["apply", "--now"], ["apply", "--restart", "x"], ["start"], []):
        assert engine.run("engine/staging/apps-profile.sh", *args).returncode == 2, args
    assert not engine.calls()                                                   # refused before anything reached the engine


def test_apps_profile_apply_stops_on_a_taken_port_or_a_different_profile(engine):
    s = engine.state()
    s["extra_listeners"].append(["tcp", "LISTEN", "0.0.0.0:5191", "node"])
    engine.write_state(s)
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 1 and "listens on 5190 or 5191" in r.stderr
    assert engine.db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(0,)]
    s["extra_listeners"].pop()
    engine.write_state(s)
    assert engine.run("engine/staging/apps-profile.sh", "apply").returncode == 0
    engine.db("update v_sip_profile_settings set sip_profile_setting_value = '0.0.0.0' where sip_profile_setting_name = 'sip-ip' and "
              "sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps')")
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 1 and "differs from the render" in r.stderr
    r = engine.run("engine/staging/apps-profile.sh", "verify")
    assert r.returncode == 1 and "FAIL  sip-ip is 127.0.0.1 only" in r.stdout


def test_apps_profile_apply_never_starts_or_restarts_rows_freeswitch_would_not_load(engine):
    """The profile row switched off or given another host (sofia.conf.lua then leaves it out, so neither a start nor a restart brings it
    up), or the event guard's list gone (a start would leave 127.0.0.1 open to the guard): apply names the difference and stops before
    any start, and apply --restart restarts nothing. undo, then apply, puts it right."""
    assert engine.run("engine/staging/apps-profile.sh", "apply").returncode == 0
    engine.change(running={k: v for k, v in engine.state()["running"].items() if k != "apps"})      # as after a stop, or a restart
    apps = "sip_profile_name = 'apps'"
    for change, undo, why in [
        (f"update v_sip_profiles set sip_profile_enabled = false where {apps}", f"update v_sip_profiles set sip_profile_enabled = true where {apps}",
         "not one enabled apps profile for vox-staging"),
        (f"update v_sip_profiles set sip_profile_hostname = 'old-host' where {apps}",
         f"update v_sip_profiles set sip_profile_hostname = 'vox-staging' where {apps}", "not one enabled apps profile for vox-staging"),
        ("update v_sip_profile_domains set sip_profile_domain_parse = 'true' where sip_profile_uuid = (select sip_profile_uuid from "
         f"v_sip_profiles where {apps})", "update v_sip_profile_domains set sip_profile_domain_parse = 'false'", "domain rows"),
        ("delete from v_access_control_nodes where node_cidr = '127.0.0.1/32'", None, "event guard's photonvox-local"),
    ]:
        engine.db(change)
        for args in (["apply"], ["apply", "--restart"]):
            engine.clear_log()
            r = engine.run("engine/staging/apps-profile.sh", *args)
            assert r.returncode == 1 and "differs from the render" in r.stderr and why in r.stderr, (change, args, r.stdout, r.stderr)
            assert not [c for c in engine.calls("fs_cli") if "start" in c or "reloadxml" in c], (change, args)
            assert not engine.calls("systemctl") and "restarts" not in engine.state(), (change, args)
        assert why in engine.run("engine/staging/apps-profile.sh", "check").stdout
        if undo:
            engine.db(undo)
    # The guard's list is gone: undo, then apply, writes it again with the profile.
    assert engine.run("engine/staging/apps-profile.sh", "undo").returncode == 0
    r = engine.run("engine/staging/apps-profile.sh", "apply")
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout + r.stderr
    assert engine.db("select count(*) from v_access_control_nodes where node_cidr = '127.0.0.1/32'") == [(1,)]


def test_apps_profile_apply_checks_the_rows_again_just_before_the_start(engine):
    """The rows match the render, but a profile applies photonvox-local (which would let 127.0.0.1 skip digest there): verify-db's FAIL
    stops apply before the start."""
    engine.change(fail_start=True)
    assert engine.run("engine/staging/apps-profile.sh", "apply").returncode == 1        # rows written, start failed
    engine.change(fail_start=False)
    engine.db("update v_sip_profile_settings set sip_profile_setting_value = 'photonvox-local' where sip_profile_setting_name = "
              "'apply-inbound-acl' and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    engine.clear_log()
    r = engine.run("engine/staging/apps-profile.sh", "apply", "--restart")
    assert r.returncode == 1 and "nothing started or restarted" in r.stderr and "applies photonvox-local" in r.stderr, r.stdout + r.stderr
    assert not [c for c in engine.calls("fs_cli") if "start" in c] and not engine.calls("systemctl")


def test_same_requires_the_profile_row_domain_and_guard_as_rendered():
    st = internal_state()
    good = {**st, "apps_profiles": [{"enabled": True, "hostname": "vox-staging"}], "apps": [[n, v, True] for n, v in ap.plan(st, "staging")],
            "apps_domains": [["all", "false", "false"]], "guard": [[ap.GUARD_LIST, "deny", "allow", ap.GUARD_CIDR]]}
    assert ap.same(good, "staging") and not ap.differences(good, "staging")
    for change in ({"apps_profiles": [{"enabled": False, "hostname": "vox-staging"}]}, {"apps_profiles": [{"enabled": True, "hostname": None}]},
                   {"apps_profiles": []}, {"apps_domains": []}, {"guard": []}, {"guard": [[ap.GUARD_LIST, "allow", "allow", ap.GUARD_CIDR]]},
                   {"apps": good["apps"][1:]}, {"apps": good["apps"] + [["vad", "out", False]]}):
        assert not ap.same({**good, **change}, "staging"), change


def test_apps_profile_undo_stops_the_profile_then_removes_its_rows_and_the_guard(engine):
    assert engine.run("engine/staging/apps-profile.sh", "apply").returncode == 0
    engine.change(stop_hangs=True)
    r = engine.run("engine/staging/apps-profile.sh", "undo")
    assert r.returncode == 1 and "still running; its rows and the event guard's allow are kept" in r.stderr
    assert engine.db("select count(*) from v_access_controls where access_control_name = 'photonvox-local'") == [(1,)]
    engine.change(stop_hangs=False)
    engine.clear_log()
    r = engine.run("engine/staging/apps-profile.sh", "undo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "removed: apps profiles left 0, photonvox-local rows left 0" in r.stdout
    assert [c for c in engine.calls("fs_cli") if "sofia profile" in c] == ["fs_cli sofia profile apps stop"]
    assert engine.db("select count(*) from v_sip_profile_settings s left join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_uuid is null") == [(0,)]
    assert engine.db("select count(*) from v_access_control_nodes where node_cidr = '127.0.0.1/32'") == [(0,)]
    assert engine.db("select count(*) from v_sip_profiles") == [(4,)]
    assert len(list((engine.root / "root/photonvox-a1").glob("apps-profile.bak-a1-*.json"))) >= 2


# ---------------------------------------------------------------------------------------------------------------- webrtc.sh

def test_webrtc_apply_loads_and_persists_opus_once(engine):
    r = engine.run("engine/staging/webrtc.sh", "check")
    assert r.returncode == 0, r.stderr
    assert "mod_opus: loaded false; v_modules enabled: false" in r.stdout and "does not load it" in r.stdout
    assert "wss-binding = :7443" in r.stdout and "apply-candidate-acl = rfc1918.auto" in r.stdout and "9001-9010: 10 rows" in r.stdout
    r = engine.run("engine/staging/webrtc.sh", "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "v_modules: mod_opus enabled" in r.stdout and "loads mod_opus now" in r.stdout and "mod_opus loaded" in r.stdout
    mods = engine.root / "etc/freeswitch/autoload_configs/modules.conf.xml"
    text = mods.read_text()
    assert text.count('<load module="mod_opus"/>') == 2 and '\t\t<load module="mod_opus"/>\n\t</modules>' in text   # the comment stays
    assert len(list(mods.parent.glob("modules.conf.xml.bak-a1-*"))) == 1
    assert engine.db("select module_enabled from v_modules where module_name = 'mod_opus'") == [(True,)]
    assert engine.state()["opus"] is True
    r = engine.run("engine/staging/webrtc.sh", "apply")
    assert r.returncode == 0 and "already enabled" in r.stdout and "already loads" in r.stdout and "already loaded" in r.stdout
    assert mods.read_text() == text and len(list(mods.parent.glob("modules.conf.xml.bak-a1-*"))) == 1
    assert not [c for c in engine.calls("fs_cli") if "restart" in c] and not engine.calls("systemctl")
    assert engine.run("engine/staging/webrtc.sh", "apply", "now").returncode == 2


def test_webrtc_restore_spike_takes_back_spike_2a_and_never_restarts(engine):
    r = engine.run("engine/staging/webrtc.sh", "restore-spike")
    assert r.returncode == 0, r.stdout + r.stderr
    internal = "(select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal')"
    assert engine.db(f"select count(*) from v_sip_profile_settings where sip_profile_uuid = {internal} and sip_profile_setting_name = 'apply-candidate-acl'") == [(0,)]
    assert engine.db(f"select sip_profile_setting_enabled from v_sip_profile_settings where sip_profile_uuid = {internal} and sip_profile_setting_name = 'wss-binding'") == [(False,)]
    assert engine.db("select extension from v_extensions e join v_domains d using (domain_uuid) order by domain_name, extension") == \
        [("9001",), ("1001",), ("9011",)]                         # adapter.vox.test's 9001 and the spike's others stay
    # What FusionPBX's own extension delete removes went with them, nothing is left dangling, and the three that stay keep all theirs.
    from conftest import DEPENDENTS, KEPT
    rows = {t: engine.db(f"select count(*) from {t}")[0][0] for t in DEPENDENTS + KEPT}
    # 3 extensions are left (the spike's 9011 and 1001, adapter.vox.test's 9001), each with one row per table (two settings); box 1001's
    # copy to 9001 went with 9001's box.
    assert {t: rows[t] for t in DEPENDENTS} == {t: 6 if t == "v_extension_settings" else 3 for t in DEPENDENTS}
    for orphan in ("select count(*) from v_extension_users u left join v_extensions e using (extension_uuid) where e.extension_uuid is null",
                   "select count(*) from v_extension_settings u left join v_extensions e using (extension_uuid) where e.extension_uuid is null",
                   "select count(*) from v_follow_me f left join v_extensions e using (follow_me_uuid) where e.extension_uuid is null",
                   "select count(*) from v_voicemail_options o left join v_voicemails v using (voicemail_uuid) where v.voicemail_uuid is null",
                   "select count(*) from v_voicemail_messages o left join v_voicemails v using (voicemail_uuid) where v.voicemail_uuid is null"):
        assert engine.db(orphan) == [(0,)], orphan
    assert engine.db("select count(*) from v_voicemails where voicemail_id ~ '^90(0[1-9]|10)$'") == [(1,)]
    # Call records and call blocks stay, as FusionPBX leaves them: the spike's calls are still in the history.
    assert {t: rows[t] for t in KEPT} == {t: 13 for t in KEPT}
    assert engine.db("select count(*) from v_domains where domain_name = 'spike.vox.test'") == [(1,)]
    fs = [c.split(" ", 1)[1] for c in engine.calls("fs_cli")]
    assert fs.count("sofia profile internal rescan") == 1 and not [c for c in fs if "restart" in c] and not engine.calls("systemctl")
    # The rescan read the database (not a stale cache) while the row said none: the running profile's candidate list is emptied.
    assert engine.state()["rescans"] == [{"profile": "internal", "stale_cache": False, "candidate_acl": ["none"]}]
    nxt = (engine.root / "root/photonvox-a1/next-restart.txt").read_text()
    assert nxt.count("internal wss-binding (spike 2a") == 1
    backup = next((engine.root / "root/photonvox-a1").glob("webrtc-restore-spike.bak-a1-*.json")).read_text()
    saved = json.loads(backup)
    assert "canary" not in backup and len(saved["extensions"]) == 10                 # SIP passwords, PINs and secret-looking settings left out
    assert {k: len(v) for k, v in saved.items()} == {
        "candidate_acl": 2, "extensions": 10, "extension_users": 10, "extension_settings": 20, "follow_me": 10, "follow_me_destinations": 10,
        "ring_group_destinations": 10, "voicemails": 10, "voicemail_options": 10, "voicemail_messages": 10, "voicemail_destinations": 11,
        "voicemail_greetings": 10}                                                    # every row deleted or changed was saved first
    settings = {x["extension_setting_name"]: x for x in saved["extension_settings"]}
    assert "extension_setting_value" not in settings["record_pin"] and settings["hold_music"]["extension_setting_value"]
    r = engine.run("engine/staging/webrtc.sh", "restore-spike")
    assert r.returncode == 0 and "already off" in r.stdout and "no apply-candidate-acl" in r.stdout
    assert (engine.root / "root/photonvox-a1/next-restart.txt").read_text() == nxt
    assert "waiting for the next FreeSWITCH restart window" in engine.run("engine/staging/webrtc.sh", "check").stdout


# ---------------------------------------------------------------------------------------------------------------- coturn

def _conf(text: str) -> list[tuple[str, str]]:
    return [tuple(ln.split("=", 1)) if "=" in ln else (ln, "") for ln in text.splitlines() if ln and not ln.startswith("#")]


def test_coturn_config_denies_every_peer_but_the_media_address():
    r = subprocess.run(["bash", str(REPO / "engine/coturn/install.sh"), "--print-config", "10.10.0.60", "10.10.0.61"], capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    conf = _conf(r.stdout)
    assert [v for k, v in conf if k == "denied-peer-ip"] == ["0.0.0.0-255.255.255.255", "::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"]
    assert [v for k, v in conf if k == "allowed-peer-ip"] == ["10.10.0.61"]
    keys = dict(conf)
    assert keys["listening-ip"] == keys["relay-ip"] == "10.10.0.60" and "use-auth-secret" in keys and "static-auth-secret" not in keys
    assert {"no-multicast-peers", "no-cli", "no-tlsv1", "no-tlsv1_1", "no-dtls", "fingerprint", "no-tcp-relay"} <= set(keys)
    assert not {"no-auth", "lt-cred-mech", "allow-loopback-peers"} & set(keys)
    lo, hi = int(keys["min-port"]), int(keys["max-port"])
    assert lo <= hi and (hi < 16384 or lo > 32768)                               # outside FreeSWITCH's RTP range
    assert "{{" not in r.stdout
    for bad in (["--print-config", "10.10.0.60"], ["--print-config", "10.10.0.300", "10.10.0.60"], ["--print-config", "x", "y"]):
        assert subprocess.run(["bash", str(REPO / "engine/coturn/install.sh"), *bad], capture_output=True).returncode == 2


def test_coturn_install_holds_the_package_back_writes_the_secret_unseen_and_checks_it(engine):
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    r = engine.run("engine/coturn/install.sh", "root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60", "--test-cert")
    assert r.returncode == 0, r.stdout + r.stderr
    secret_file = engine.home / ".config/photonvox/turn-10.10.0.60.secret"
    secret = secret_file.read_text().strip()
    assert len(secret) == 64 and stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert secret not in r.stdout + r.stderr and secret not in engine.log_file.read_text()        # never printed, never a command line
    s = engine.state()
    assert s["policy_rc_d_at_install"] is True and not (engine.root / "usr/sbin/policy-rc.d").exists()
    assert s["held"] == ["coturn"] and [c for c in engine.calls("apt-get") if "install" in c] == \
        ["apt-get install -y -qq --no-install-recommends -o Dpkg::Options::=--force-confold coturn"]
    conf = engine.root / "etc/turnserver.conf"
    assert stat.S_IMODE(conf.stat().st_mode) == 0o640
    lines = _conf(conf.read_text())
    assert ("static-auth-secret", secret) in lines and [v for k, v in lines if k == "allowed-peer-ip"] == ["10.10.0.60"]
    assert len(list(conf.parent.glob("turnserver.conf.bak-a1-*"))) == 1                  # the package's stock file, kept
    cred = engine.root / "etc/vox-gateway/credentials/turn-secret"
    assert cred.read_text().strip() == secret and stat.S_IMODE(cred.stat().st_mode) == 0o600
    assert stat.S_IMODE(cred.parent.stat().st_mode) == 0o700
    assert (engine.root / "etc/coturn/tls/turn.crt").read_text().startswith("-----BEGIN CERTIFICATE-----")
    assert "ok    coturn listens on 10.10.0.60 only" in r.stdout and "ok    use-auth-secret" in r.stdout and "ok    no DTLS listener" in r.stdout
    assert "MemoryMax=256M" in (engine.root / "etc/systemd/system/coturn.service.d/photonvox.conf").read_text()      # DEP-4
    sysd = engine.calls("systemctl")
    assert sysd.index("systemctl daemon-reload") < sysd.index("systemctl restart coturn")
    assert sysd.index("systemctl disable coturn") < sysd.index("systemctl enable coturn") < sysd.index("systemctl restart coturn")
    # Again: the same secret, the package not installed again, the configuration backed up.
    engine.clear_log()
    r = engine.run("engine/coturn/install.sh", "root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60")
    assert r.returncode == 0, r.stdout + r.stderr
    assert secret_file.read_text().strip() == secret and not [c for c in engine.calls("apt-get") if "install" in c]
    assert secret not in r.stdout + r.stderr + engine.log_file.read_text()
    assert len(list(conf.parent.glob("turnserver.conf.bak-a1-*"))) >= 1


def test_coturn_install_refuses_bad_input_before_touching_the_engine(engine):
    key = str(engine.tmp / "key")
    for args in (["root@10.10.0.60", key, "10.10.0.60"], ["root@10.10.0.60", key, "0.0.0.0", "10.10.0.60"],
                 ["root@10.10.0.60", key, "10.10.0.60", "127.0.0.1"], ["root@10.10.0.60", key, "10.10.0.60", "10.10.0.999"],
                 ["root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--now"], ["10.10.0.60", key, "10.10.0.60", "10.10.0.60"],
                 ["root@10.10.0.60;id", key, "10.10.0.60", "10.10.0.60"]):
        r = engine.run("engine/coturn/install.sh", *args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    folder = engine.home / ".config/photonvox"
    folder.mkdir(parents=True)
    for held in ("short\n", "", "a" * 40 + "\n" + "b" * 40 + "\n", "c" * 30 + " " + "d" * 30 + "\n"):
        (folder / "turn-10.10.0.60.secret").write_text(held)
        r = engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--test-cert")
        assert r.returncode == 2 and "turn-10.10.0.60.secret" in r.stderr, held
        assert (folder / "turn-10.10.0.60.secret").read_text() == held
    assert not engine.calls("ssh") and not (engine.root / "etc/vox-gateway").exists()


def test_coturn_install_refuses_without_the_relay_drop_line(engine):
    """coturn checks a peer's address and never its port: without the firewall line that keeps relayed UDP to FreeSWITCH's RTP range, a
    TURN client could reach every UDP port on the media address over lo. The installer then installs nothing."""
    key = str(engine.tmp / "key")
    r = engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--test-cert")
    assert r.returncode != 0 and "drops UDP from the relay ports 49152-49407 to 10.10.0.60" in r.stderr and "a1-firewall.sh apply" in r.stderr
    assert not engine.state().get("coturn_installed") and not (engine.root / "etc/turnserver.conf").exists()
    assert not (engine.root / "etc/vox-gateway").exists()
    # Live but not saved (a reboot would lose it), or saved but placed after the lo accept: refused too.
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    rules = engine.root / "etc/iptables/rules.v4"
    good = rules.read_text()
    rules.write_text("\n".join(ln for ln in good.splitlines() if "photonvox-a1-turn-relay" not in ln) + "\n")
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--test-cert").returncode != 0
    rules.write_text(good)
    s = engine.state()
    live = s["iptables"]["INPUT"]
    relay = next(ln for ln in live if "photonvox-a1-turn-relay" in ln)
    live.remove(relay)
    live.append(relay)                                           # after "-A INPUT -i lo -j ACCEPT": it would never see a relayed packet
    engine.write_state(s)
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--test-cert").returncode != 0
    assert not engine.state().get("coturn_installed")
    # apply puts an out-of-place line back after the anchors; a relay line for another media address does not count.
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 0 and "out of place, taken out to go back after the anchors: -d 10.10.0.60/32" in r.stdout
    live = engine.state()["iptables"]["INPUT"]
    assert live.count(relay) == 1 and live.index(relay) < live.index("-A INPUT -i lo -j ACCEPT")
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.61", "--test-cert").returncode != 0
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--test-cert").returncode == 0


def test_coturn_install_stops_when_the_relay_range_meets_freeswitchs_rtp_range(engine):
    (engine.root / "etc/freeswitch/autoload_configs/switch.conf.xml").write_text(
        '<settings>\n    <param name="rtp-start-port" value="40000"/>\n    <param name="rtp-end-port" value="60000"/>\n</settings>\n')
    r = engine.run("engine/coturn/install.sh", "root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60", "--test-cert")
    assert r.returncode != 0 and "overlaps FreeSWITCH's RTP range 40000-60000" in r.stderr
    assert not engine.state().get("coturn_installed") and not (engine.root / "etc/vox-gateway").exists()


TURN_LOCAL = ["-A OUTPUT -d 198.51.100.60/32 -p udp -m udp --sport 49152:49407 -m comment --comment photonvox-a1-turn-local -j DNAT "
              "--to-destination 10.10.0.60",
              "-A OUTPUT -d 198.51.100.60/32 -p udp -m udp --sport 16384:32768 --dport 49152:49407 -m comment --comment photonvox-a1-turn-local "
              "-j DNAT --to-destination 10.10.0.60"]


def test_coturn_config_behind_nat_reports_the_public_relay_and_allows_freeswitchs_public_address():
    """CT 600 is behind NAT (FreeSWITCH's autonat; its candidate ACL is wan.auto): with --external-ip the relayed address is reported as
    the public one, and FreeSWITCH's public address (what its SDP names) is the one peer beside the media address (P12, 2026-12-12)."""
    run = lambda *a: subprocess.run(["bash", str(REPO / "engine/coturn/install.sh"), *a], capture_output=True, text=True)   # noqa: E731
    r = run("--print-config", "10.10.0.21", "10.10.0.21", "--external-ip", "198.51.100.21")
    assert r.returncode == 0, r.stderr
    conf = _conf(r.stdout)
    assert [v for k, v in conf if k == "external-ip"] == ["198.51.100.21/10.10.0.21"]
    assert [v for k, v in conf if k == "allowed-peer-ip"] == ["10.10.0.21", "198.51.100.21"]
    assert [v for k, v in conf if k == "denied-peer-ip"] == ["0.0.0.0-255.255.255.255", "::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"]
    assert dict(conf)["relay-ip"] == dict(conf)["listening-ip"] == "10.10.0.21" and "{{" not in r.stdout
    # Without the option the render is staging's, unchanged.
    plain = _conf(run("--print-config", "10.10.0.21", "10.10.0.21").stdout)
    assert "external-ip" not in dict(plain) and [v for k, v in plain if k == "allowed-peer-ip"] == ["10.10.0.21"]
    for bad in ("10.1.2.3", "172.20.0.1", "192.168.1.1", "127.0.0.1", "0.0.0.0", "100.64.0.1", "169.254.1.1", "300.1.1.1", "x"):
        assert run("--print-config", "10.10.0.21", "10.10.0.21", "--external-ip", bad).returncode == 2, bad
    assert run("root@10.10.0.21", "key", "10.10.0.21", "10.10.0.21", "--test-cert", "--external-ip", "198.51.100.21").returncode == 2


def test_coturn_install_behind_nat_needs_the_local_delivery_line(engine):
    """Behind NAT, a packet from coturn to the engine's own public address would leave the host and come back through the colo router's
    hairpin, past the relay drop line (which matches only over lo), to any port the router forwards. The installer refuses --external-ip
    unless a nat OUTPUT line, live and saved, delivers UDP for the public address on the host itself."""
    key = str(engine.tmp / "key")
    (engine.root / "etc/coturn/tls").mkdir(parents=True)
    for f in ("turn.crt", "turn.key"):                                      # a real certificate, put there by hand (no --test-cert)
        (engine.root / "etc/coturn/tls" / f).write_text("-----BEGIN TEST-----\n")
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    args = ["root@10.10.0.60", key, "10.10.0.60", "10.10.0.60", "--external-ip", "198.51.100.60"]
    r = engine.run("engine/coturn/install.sh", *args)
    assert r.returncode != 0 and "photonvox-a1-turn-local" in r.stderr and "Nothing changed" in r.stderr, r.stdout + r.stderr
    assert not engine.state().get("coturn_installed") and not (engine.root / "etc/turnserver.conf").exists()
    s = engine.state()
    s.setdefault("iptables_nat", {"PREROUTING": [], "INPUT": [], "OUTPUT": [], "POSTROUTING": []})["OUTPUT"].append(TURN_LOCAL[0])
    engine.write_state(s)
    rules = engine.root / "etc/iptables/rules.v4"
    plain = rules.read_text()
    rules.write_text(plain + "*nat\n:OUTPUT ACCEPT [0:0]\n" + TURN_LOCAL[0] + "\nCOMMIT\n")
    r = engine.run("engine/coturn/install.sh", *args)                            # one of the two: FreeSWITCH's media to the relay would leave
    assert r.returncode != 0 and "--dport 49152:49407" in r.stderr, r.stdout + r.stderr
    s = engine.state()
    s["iptables_nat"]["OUTPUT"].append(TURN_LOCAL[1])
    engine.write_state(s)
    rules.write_text(plain)
    assert engine.run("engine/coturn/install.sh", *args).returncode != 0          # live but not saved: a reboot would lose them
    rules.write_text(plain + "*nat\n:OUTPUT ACCEPT [0:0]\n" + "\n".join(TURN_LOCAL) + "\nCOMMIT\n")
    r = engine.run("engine/coturn/install.sh", *args)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = _conf((engine.root / "etc/turnserver.conf").read_text())
    assert ("external-ip", "198.51.100.60/10.10.0.60") in lines and [v for k, v in lines if k == "allowed-peer-ip"] == ["10.10.0.60", "198.51.100.60"]
    secret = (engine.home / ".config/photonvox/turn-10.10.0.60.secret").read_text().strip()
    assert secret not in r.stdout + r.stderr + engine.log_file.read_text()


# ---------------------------------------------------------------------------------------------------------------- a1-firewall.sh

A1_LINES = [
    "-A INPUT -s 10.10.0.80/32 -p tcp -m tcp --dport 8782 -m comment --comment photonvox-a1-gateway-admin -j ACCEPT",
    "-A INPUT -s 10.10.0.80/32 -p tcp -m multiport --dports 8443,3478,5349 -m comment --comment photonvox-a1-devices -j ACCEPT",
    "-A INPUT -s 10.10.0.80/32 -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT",
    "-A INPUT -s 10.10.0.11/32 -p tcp -m multiport --dports 8443,3478,5349 -m comment --comment photonvox-a1-devices -j ACCEPT",
    "-A INPUT -s 10.10.0.11/32 -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT",
    "-A INPUT -d 10.10.0.60/32 -i lo -p udp -m udp --sport 49152:49407 ! --dport 16384:32768 -m comment --comment photonvox-a1-turn-relay -j DROP",
]


def test_firewall_apply_inserts_after_the_anchors_live_and_saved_once(engine):
    rules = engine.root / "etc/iptables/rules.v4"
    before = rules.read_text().splitlines()
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    after = rules.read_text().splitlines()
    mgmt = next(i for i, ln in enumerate(before) if "10.2.1.5/32" in ln)
    assert after == before[:mgmt + 1] + A1_LINES + before[mgmt + 1:]
    live = engine.state()["iptables"]["INPUT"]
    m = next(i for i, ln in enumerate(live) if "10.2.1.5/32" in ln)
    assert live[m + 1:m + 7] == A1_LINES and len(live) == len(before) - 7 + 2 + 6     # 2: the event guard's jumps on top
    # The relay drop line sits ahead of FusionPBX's lo accept, live and saved, or it would never see a relayed packet.
    for chain in (live, after):
        assert chain.index(A1_LINES[5]) < chain.index("-A INPUT -i lo -j ACCEPT")
    assert len(list(rules.parent.glob("rules.v4.bak-a1-*"))) == 1
    assert engine.calls("iptables-restore") == ["iptables-restore --test"] and not engine.calls("iptables-save")
    assert r.stdout.count("live, saved:") == 6 and "relay drop line: live, before '-A INPUT -i lo -j ACCEPT'" in r.stdout
    engine.clear_log()
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 0 and "already as wanted" in r.stdout and "live: 0 line(s) inserted" in r.stdout
    assert rules.read_text().splitlines() == after and engine.state()["iptables"]["INPUT"] == live
    assert len(list(rules.parent.glob("rules.v4.bak-a1-*"))) == 1 and not [c for c in engine.calls("iptables") if " -I " in f" {c} "]
    r = engine.run("engine/staging/a1-firewall.sh", "undo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert rules.read_text().splitlines() == before and "live: 6 line(s) removed" in r.stdout
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln]
    assert not engine.calls("iptables-save") and not engine.calls("nft")


def test_firewall_takes_out_every_a1_line_by_its_comment_whatever_runner_ip_was(engine):
    """undo, and apply with another RUNNER_IP, find A1's live lines by comment, so lines written for an earlier runner address never stay
    live while rules.v4 no longer holds them; check names any that do."""
    rules = engine.root / "etc/iptables/rules.v4"
    before = rules.read_text().splitlines()
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    r = engine.run("engine/staging/a1-firewall.sh", "check", env={"RUNNER_IP": "10.10.0.99"})
    assert r.returncode == 0 and r.stdout.count("stale, live: -s 10.10.0.11/32") == 2 and r.stdout.count("not live, not saved") == 2
    r = engine.run("engine/staging/a1-firewall.sh", "undo", env={"RUNNER_IP": "10.10.0.99"})
    assert r.returncode == 0 and "live: 6 line(s) removed" in r.stdout, r.stdout + r.stderr
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln] and rules.read_text().splitlines() == before
    assert "stale" not in r.stdout
    # apply with a new runner address: the old address's lines go, live and saved; only the new ones stay.
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    r = engine.run("engine/staging/a1-firewall.sh", "apply", env={"RUNNER_IP": "10.10.0.99"})
    assert r.returncode == 0 and r.stdout.count("live: stale line removed: -s 10.10.0.11/32") == 2, r.stdout + r.stderr
    new = [ln.replace("10.10.0.11/32", "10.10.0.99/32") for ln in A1_LINES]
    live = [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln]
    assert live == new and [ln for ln in rules.read_text().splitlines() if "photonvox-a1" in ln] == new
    assert r.stdout.count("live, saved:") == 6 and "stale" not in r.stdout.split("live: 2 line(s) inserted", 1)[1]


def test_firewall_undo_keeps_the_relay_line_while_coturn_runs(engine):
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60",
                      "--test-cert").returncode == 0
    r = engine.run("engine/staging/a1-firewall.sh", "undo")
    assert r.returncode == 1 and "coturn runs" in r.stderr
    assert len([ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln]) == 6


def test_firewall_relay_line_follows_coturns_ports_and_freeswitchs_rtp_range(engine):
    fw, coturn = (REPO / "engine/staging/a1-firewall.sh").read_text(), (REPO / "engine/coturn/install.sh").read_text()
    lo, hi = re.search(r"MIN_PORT=(\d+) MAX_PORT=(\d+)", coturn).groups()
    assert re.search(r"RELAY_MIN=(\d+) RELAY_MAX=(\d+)", fw).groups() == (lo, hi)
    (engine.root / "etc/freeswitch/autoload_configs/switch.conf.xml").write_text(
        '<settings>\n    <param name="rtp-start-port" value="20000"/>\n    <param name="rtp-end-port" value="30000"/>\n</settings>\n')
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    relay = [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1-turn-relay" in ln]
    assert relay == [A1_LINES[5].replace("16384:32768", "20000:30000")]
    (engine.root / "etc/freeswitch/autoload_configs/switch.conf.xml").write_text(
        '<settings>\n    <param name="rtp-start-port" value="40000"/>\n    <param name="rtp-end-port" value="60000"/>\n</settings>\n')
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 1 and "overlap FreeSWITCH's RTP range 40000-60000" in r.stderr
    for bad in ("127.0.0.1", "0.0.0.0", "10.10.0.300", "x"):
        assert engine.run("engine/staging/a1-firewall.sh", "check", env={"MEDIA_IP": bad}).returncode == 2, bad


def test_firewall_refuses_without_its_anchors_or_a_good_file(engine):
    rules = engine.root / "etc/iptables/rules.v4"
    good = rules.read_text()
    rules.write_text("\n".join(ln for ln in good.splitlines() if "PhotonVox from LXC 800" not in ln) + "\n")
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 1 and "does not hold exactly one" in r.stderr
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln]
    rules.write_text(good)
    engine.change(restore_refuses=True)
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 1 and "iptables-restore --test refused" in r.stderr
    assert rules.read_text() == good and not list(rules.parent.glob("rules.v4.bak-a1-*"))
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1" in ln]
    s = engine.state()
    s["restore_refuses"] = False
    s["iptables"]["INPUT"] = [ln for ln in s["iptables"]["INPUT"] if "5432,8780" not in ln]
    engine.write_state(s)
    r = engine.run("engine/staging/a1-firewall.sh", "apply")
    assert r.returncode == 1 and "live INPUT chain has no" in r.stderr and rules.read_text() == good
    for bad in (["apply", "now"], ["save"]):
        assert engine.run("engine/staging/a1-firewall.sh", *bad).returncode == 2
    assert engine.run("engine/staging/a1-firewall.sh", "check", env={"RUNNER_IP": "10.10.0.0/16"}).returncode == 2


# ---------------------------------------------------------------------------------------------------------------- staging-check.sh

def _port_free(host: str, port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _check(engine) -> tuple[int, list[str], list[str]]:
    r = engine.run("scripts/staging-check.sh")
    oks = [ln[6:] for ln in r.stdout.splitlines() if ln.startswith("ok    ")]
    fails = [ln[6:] for ln in r.stdout.splitlines() if ln.startswith("FAIL  ")]
    return r.returncode, oks, fails


def test_staging_check_passes_before_and_after_a1_is_installed(engine):
    if not _port_free(engine.host, 8782):
        pytest.skip(f"something on this machine holds {engine.host}:8782")
    rc, oks, fails = _check(engine)
    assert rc == 0 and not fails, fails
    assert "apps profile: not running (nothing to check)" in oks and "coturn: not installed (nothing to check)" in oks
    assert "public SIP ports: 5060,5080,7443 only" in oks
    for script, args in (("engine/staging/a1-firewall.sh", ["apply"]), ("engine/staging/apps-profile.sh", ["apply"]),
                         ("engine/coturn/install.sh", ["root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60", "--test-cert"])):
        r = engine.run(script, *args)
        assert r.returncode == 0, (script, r.stdout, r.stderr)
    rc, oks, fails = _check(engine)
    assert rc == 0 and not fails, fails
    for want in ("apps: every socket on 5190 and 5191 is on 127.0.0.1", "event guard: 127.0.0.1 allowed (photonvox-local) while the apps rows exist",
                 "coturn allows one peer: FreeSWITCH's media address 10.10.0.60", "iptables: TCP 8782 is accepted from 10.10.0.80 only",
                 "coturn takes only the shared secret's credentials", "coturn relays UDP only (no-tcp-relay)", "coturn takes no DTLS (CVE-2026-73214)",
                 "coturn's relay reaches 10.10.0.60 on FreeSWITCH's RTP range 16384:32768 only (UDP from relay ports 49152-49407 to other "
                 "ports dropped, ahead of the lo accept, saved)",
                 "fail2ban ignores 127.0.0.1 in every jail", "no SIP profile or global setting applies photonvox-local",
                 "SIP profiles: apps,external,internal (no new one)"):
        assert want in oks, (want, oks)
    assert not engine.calls("iptables-save")


@pytest.mark.parametrize("breakage, expect", [
    ("blocked", "the event guard blocked 127.0.0.1"),
    ("applied", "photonvox-local is applied"),
    ("no guard", "one wrong gateway password would block localhost"),
    ("wildcard apps", "apps: every socket on 5190 and 5191 is on 127.0.0.1"),
    ("new profile", "a new SIP profile is running: lab"),
    ("new public port", "FreeSWITCH listens for SIP off loopback on a new port: 5070"),
    ("banned", "fail2ban banned 127.0.0.1 in: fusionpbx"),
    ("not ignored", "fail2ban could ban 127.0.0.1"),
    ("wide 8782", "iptables accepts TCP 8782 from others"),
    ("wildcard 8782", "something listens on 8782 on every address"),
    ("coturn peer", "coturn's allowed peers are not exactly 10.10.0.60"),
    ("coturn open", "coturn does not deny every peer by default"),
    ("coturn loopback", "coturn's allowed peers are not exactly 10.10.0.60: allowed-peer-ip=10.10.0.60, and loopback"),
    ("coturn static user", "coturn is not on use-auth-secret alone (no other mechanism; 1 static user"),
    ("coturn lt-cred-mech", "coturn is not on use-auth-secret alone (lt-cred-mech"),
    ("coturn tcp relay", "coturn may relay TCP"),
    ("coturn dtls", "coturn takes DTLS"),
    ("relay line gone", "no relay drop line for coturn"),
    ("relay line after lo", "no relay drop line for coturn"),
    ("relay line not saved", "no relay drop line for coturn"),
])
def test_staging_check_fails_on_each_thing_a1_must_never_open(engine, breakage, expect):
    assert engine.run("engine/staging/a1-firewall.sh", "apply").returncode == 0
    assert engine.run("engine/staging/apps-profile.sh", "apply").returncode == 0
    assert engine.run("engine/coturn/install.sh", "root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60",
                      "--test-cert").returncode == 0
    s = engine.state()
    conf = engine.root / "etc/turnserver.conf"
    if breakage == "blocked":
        s["iptables"]["sip-auth-fail"].append("-A sip-auth-fail -s 127.0.0.1/32 -j DROP")
    elif breakage == "applied":
        engine.db("update v_sip_profile_settings set sip_profile_setting_value = 'photonvox-local' where sip_profile_setting_name = 'apply-inbound-acl' "
                  "and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    elif breakage == "no guard":
        engine.db("delete from v_access_control_nodes where node_cidr = '127.0.0.1/32'")
    elif breakage == "wildcard apps":
        s["extra_listeners"].append(["tcp", "LISTEN", "0.0.0.0:5191", "freeswitch"])
    elif breakage == "new profile":
        s["running"]["lab"] = {"sip": ["10.10.0.60", 5070], "ws": None, "wss": None}
    elif breakage == "new public port":
        s["extra_listeners"].append(["udp", "UNCONN", "10.10.0.60:5070", "freeswitch"])
    elif breakage == "banned":
        s["jails"]["fusionpbx"]["banned"].append("127.0.0.1")
    elif breakage == "not ignored":
        s["jails"]["fusionpbx"]["ignoreself"] = False
    elif breakage == "wide 8782":
        s["iptables"]["INPUT"].insert(3, "-A INPUT -p tcp -m tcp --dport 8000:9000 -j ACCEPT")
    elif breakage == "wildcard 8782":
        s["extra_listeners"].append(["tcp", "LISTEN", "*:8782", "vox-gateway"])
    elif breakage == "coturn peer":
        conf.write_text(conf.read_text() + "allowed-peer-ip=10.10.0.80\n")
    elif breakage == "coturn open":
        conf.write_text(conf.read_text().replace("denied-peer-ip=0.0.0.0-255.255.255.255\n", ""))
    elif breakage == "coturn loopback":
        conf.write_text(conf.read_text() + "allow-loopback-peers\n")
    elif breakage == "coturn static user":
        conf.write_text(conf.read_text() + "user=canary-user:canary-password\n")
    elif breakage == "coturn lt-cred-mech":
        conf.write_text(conf.read_text() + "lt-cred-mech\n")
    elif breakage == "coturn tcp relay":
        conf.write_text(conf.read_text().replace("no-tcp-relay\n", ""))
    elif breakage == "coturn dtls":
        conf.write_text(conf.read_text().replace("no-dtls\n", ""))
    elif breakage == "relay line gone":
        s["iptables"]["INPUT"] = [ln for ln in s["iptables"]["INPUT"] if "photonvox-a1-turn-relay" not in ln]
    elif breakage == "relay line after lo":
        relay = next(ln for ln in s["iptables"]["INPUT"] if "photonvox-a1-turn-relay" in ln)
        s["iptables"]["INPUT"].remove(relay)
        s["iptables"]["INPUT"].append(relay)
    elif breakage == "relay line not saved":
        rules = engine.root / "etc/iptables/rules.v4"
        rules.write_text("\n".join(ln for ln in rules.read_text().splitlines() if "photonvox-a1-turn-relay" not in ln) + "\n")
    engine.write_state(s)
    r = engine.run("scripts/staging-check.sh")
    rc, fails = r.returncode, [ln[6:] for ln in r.stdout.splitlines() if ln.startswith("FAIL  ")]
    assert rc == 1 and any(expect in f for f in fails), (expect, fails)
    assert "canary" not in r.stdout + r.stderr + engine.log_file.read_text()          # a static user's password is counted, never read


def test_staging_check_fails_when_8782_answers_this_runner(engine):
    if not _port_free(engine.host, 8782):
        pytest.skip(f"something on this machine holds {engine.host}:8782")
    with socket.socket() as srv:
        srv.bind((engine.host, 8782))
        srv.listen(1)
        rc, oks, fails = _check(engine)
    assert rc == 1 and f"{engine.host}:8782 answers this runner, which is not 10.10.0.80" in fails


# ---------------------------------------------------------------------------------------------------------------- every script

@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_parses(script):
    r = subprocess.run(["bash", "-n", str(REPO / script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_new_scripts_are_listed_and_executable():
    for s in ("engine/staging/apps-profile.sh", "engine/staging/webrtc.sh", "engine/staging/a1-firewall.sh", "engine/coturn/install.sh",
              "gateway/install.sh", "scripts/dev-stack.sh", "engine/staging/prove-apps.sh"):
        assert s in SCRIPTS and (REPO / s).stat().st_mode & 0o111, s


def test_no_script_prints_a_secret(engine):
    """The SIP passwords and PINs of the spike's extensions (canaries in the database) and the TURN secret never reach a terminal."""
    outs = []
    for script, args in (("engine/staging/webrtc.sh", ["check"]), ("engine/staging/webrtc.sh", ["restore-spike"]),
                         ("engine/staging/apps-profile.sh", ["check"]), ("engine/staging/apps-profile.sh", ["apply"]),
                         ("engine/staging/a1-firewall.sh", ["apply"]),
                         ("engine/coturn/install.sh", ["root@10.10.0.60", str(engine.tmp / "key"), "10.10.0.60", "10.10.0.60", "--test-cert"]),
                         ("scripts/staging-check.sh", [])):
        r = engine.run(script, *args)
        outs.append(r.stdout + r.stderr)
    printed, commands = "\n".join(outs), engine.log_file.read_text()
    secret = (engine.home / ".config/photonvox/turn-10.10.0.60.secret").read_text().strip()
    for where, text in (("printed", printed), ("a command line", commands)):
        assert "canary" not in text, where
        assert secret not in text, where
    assert "static-auth-secret" not in printed


def test_the_apps_ports_stay_out_of_the_staging_guards_sip_range():
    # Staging's guard (table inet vox_guard, Connor's; never touched) drops TCP and UDP to ports 5060-5099 for any address outside
    # 10/8, 172.16/12 and 192.168/16, and 127.0.0.1 is outside them: the gateway's connection to 127.0.0.1:5091 was dropped in L1.
    assert not any(5060 <= p <= 5099 for p in (ap.SIP_PORT, ap.WS_PORT))
