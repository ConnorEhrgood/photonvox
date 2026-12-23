"""The scripts that write trunks on the live engine: gateway-probe.sh (VOX-B-2: whether the carrier answers, asked beside the trunk and never
on it) and telnyx-gateway.sh (VOX-B-11: a way back, the right machine, and no undo under an organization's 911). December audit 2026-12-22.
The SQL runs on conftest.py's PostgreSQL, FreeSWITCH is fake_engine.py's; nothing reaches a host."""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "agent"))
sys.path.insert(0, str(REPO / "engine"))
import vox_agent  # noqa: E402

TRUNK = "0b7c1a52-0000-4000-8000-00000000c0de"
TELNYX = str(uuid.uuid5(uuid.UUID("5b318105-de9f-4019-ad2b-0a7112228d46"), "gateway:telnyx"))
PROBE = vox_agent.probe_id(TRUNK)


@pytest.fixture
def box(engine, tmp_path):
    """run(script, *args) as root on the engine itself: its folders are the fake root's."""
    engine.db("insert into v_gateways (gateway_uuid, gateway, proxy, username, password, register, caller_id_in_from, profile, enabled, description) values "
              "(%s, 'htc', '203.0.113.5', 'trunk', 'canary-trunk', false, true, 'htc', true, 'by hand')", (TRUNK,))
    engine.change(loaded=[{"uuid": TRUNK, "profile": "htc", "ping": 0}])

    def run(script: str, *args: str) -> subprocess.CompletedProcess:
        text = (REPO / "engine/live" / script).read_text()
        for a, b in (("/var/cache/", f"{engine.root}/var/cache/"), ("/root/photon-changes", f"{engine.root}/root/photon-changes")):
            text = text.replace(a, b)
        p = tmp_path / script
        p.write_text(text)
        r = subprocess.run(["bash", str(p), *args], env={**engine.env, "PATH": f"{engine.rbin}:{engine.env['PATH']}", "PROBE_WAIT": "10"},
                           capture_output=True, text=True, timeout=60)
        assert "canary" not in r.stdout + r.stderr + engine.log_file.read_text()
        return r
    engine.box = run
    return engine


def rows(box) -> dict:
    return {str(r[0]): r[1:] for r in box.db("select gateway_uuid, gateway, proxy, ping, register, profile, password from v_gateways")}


def test_the_probe_asks_beside_the_trunk_and_never_touches_it(box):
    before = rows(box)
    r = box.box("gateway-probe.sh", "check", "htc")
    assert r.returncode == 0 and "probe: none" in r.stdout and rows(box) == before and not box.state().get("rescans")
    r = box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "the carrier ANSWERS (12.50 ms)" in r.stdout and "ok    the trunk itself is as it was" in r.stdout
    after = rows(box)
    assert {k: v for k, v in after.items() if k != PROBE} == before                    # the trunk's row: not one field changed, no ping on it
    assert after[PROBE] == ("htc-probe", "203.0.113.5", 30, False, "htc", "canary-trunk")   # the same place, on the same profile
    assert [x["profile"] for x in box.state()["rescans"]] == ["htc"] and not box.state()["rescans"][0]["stale_cache"]
    # vox-agent makes one answer of the two
    xml = subprocess.run([str(box.rbin / "fs_cli"), "-x", "sofia xmlstatus gateway"], env={**box.env}, capture_output=True, text=True).stdout
    import xml.etree.ElementTree as ET
    assert vox_agent._reaches(ET.fromstring(xml)) == {TRUNK: {"registers": False, "pings": False, "checked_by": "probe", "reach": "up"}}
    r = box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging")
    assert r.returncode == 0 and "there already" in r.stdout and rows(box) == after
    # A run cut off between the row and the rescan: the next one finishes it.
    box.change(loaded=[g for g in box.state()["loaded"] if g["uuid"] != PROBE])
    r = box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging")
    assert r.returncode == 0 and "the carrier ANSWERS" in r.stdout and len(box.state()["rescans"]) == 2 and rows(box) == after, r.stdout + r.stderr
    r = box.box("gateway-probe.sh", "undo", "htc", "--target", "vox-staging")
    assert r.returncode == 0 and "removed: 1 row" in r.stdout and "probe: none" in r.stdout and rows(box) == before


def test_a_carrier_that_never_answers_leaves_the_trunk_up(box):
    box.change(answers=False)
    r = box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging")
    assert r.returncode == 0 and "does NOT answer the question" in r.stdout and "trunk htc on htc: NOREG UP 0 0.00" in r.stdout


def test_the_probe_refuses_what_it_should(box):
    before = rows(box)
    for args, want in [(("apply", "htc"), "--target <hostname> is needed"), (("apply", "htc", "--target", "fusionpbx-a"), "this is vox-staging, not fusionpbx-a"),
                       (("apply", "nobody", "--target", "vox-staging"), "0 enabled gateways are named nobody"), (("apply", "x;id", "--target", "vox-staging"), "usage")]:
        r = box.box("gateway-probe.sh", *args)
        assert r.returncode != 0 and want in r.stderr, (args, r.stderr)
    box.change(channels=1)
    assert "1 channel(s) up" in box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging").stderr
    box.change(channels=0)
    box.db("update v_gateways set register = true where gateway = 'htc'")
    assert "registers with its carrier" in box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging").stderr
    box.db("update v_gateways set register = false where gateway = 'htc'")
    assert rows(box) == before and not box.state().get("rescans")
    assert box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging").returncode == 0
    box.db("insert into v_dialplans values (gen_random_uuid(), null, 'x', 'out', %s)", (f"<action application='bridge' data='sofia/gateway/{PROBE}/1'/>",))
    r = box.box("gateway-probe.sh", "undo", "htc", "--target", "vox-staging")
    assert r.returncode == 1 and "1 dial plan rows name the probe" in r.stderr and PROBE in rows(box)


def test_every_check_fails_on_a_trunk_that_is_pinged(box):
    """Measured on staging 2026-12-23: 35 seconds after an unanswered ping FreeSWITCH refuses every call on that trunk. The audit had proposed it."""
    import os
    import shutil
    import apps_profile as ap
    from test_a1_live import changes_folder, live_like
    from test_a1_scripts import _read
    assert box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging").returncode == 0
    d = changes_folder(box)
    shutil.copy(REPO / "engine/live/a1-check.sh", d / "a1-check.sh")
    env = {**os.environ, **live_like(box)}

    def failing() -> tuple:
        live = subprocess.run(["bash", str(d / "a1-check.sh")], env=env, capture_output=True, text=True, timeout=120)
        staging = box.run("scripts/staging-check.sh").stdout
        return ([w for ok, w in ap.verify_engine(_read(box.db)) if not ok], [ln for ln in staging.splitlines() if "FAIL" in ln and ("ping" in ln or "desk phones" in ln)],
                [ln.strip() for ln in live.stdout.splitlines() if "none expected): " in ln and "chat" not in ln], live.returncode)
    db_, st, live, code = failing()                                      # a probe is pinged and no dial plan names it: fine
    assert (db_, st, code) == ([], [], 0) and all(ln.endswith(": none") for ln in live) and len(live) == 2, (db_, st, live)
    for change, back, want in [
        ("update v_gateways set ping = 30 where gateway = 'htc'", "update v_gateways set ping = null where gateway = 'htc'", "htc"),
        (f"insert into v_dialplans values ('{TRUNK}', null, 'x', 'out', 'sofia/gateway/{PROBE}/1')", "delete from v_dialplans", "htc-probe"),
        ("insert into v_vars (var_uuid, var_name, var_value, var_enabled) values (gen_random_uuid(), 'rtp_auto_adjustment_wait_for_advertised_ms', '3000', true)",
         "delete from v_vars where var_name like 'rtp_auto%'", "rtp_auto_adjustment_wait_for_advertised_ms=3000"),
    ]:
        box.db(change)
        db_, st, live, code = failing()
        assert len(db_) == 1 and want in db_[0] and len(st) == 1 and want in st[0] and code == 1 and sum(want in ln for ln in live) == 1, (change, db_, st, live)
        box.db(back)
    # The same condition in the three of them, and nothing of PhotonVox's or ours writes a ping but the probe.
    for f in ("scripts/staging-check.sh", "engine/live/a1-check.sh"):
        assert ap.PINGED in (REPO / f).read_text() and ", ".join(f"'{n}'" for n in ap.STAY_OFF) in (REPO / f).read_text(), f
    import re
    for f in ("api/app/engine/upstreams.py", "engine/live/telnyx-gateway.sh", "engine/staging/load_copy.py"):
        for columns in re.findall(r"insert into v_gateways \((.*?)\)", (REPO / f).read_text(), re.S):
            assert not re.search(r"\bping", columns), f


def test_the_probe_script_refuses_a_pinged_trunk(box):
    box.db("update v_gateways set ping = 30 where gateway = 'htc'")
    r = box.box("gateway-probe.sh", "check", "htc")
    assert r.returncode == 1 and "FAIL  the trunk itself has a ping (30)" in r.stdout
    r = box.box("gateway-probe.sh", "apply", "htc", "--target", "vox-staging")
    assert r.returncode == 1 and "Take that off first" in r.stderr and PROBE not in rows(box)


def test_telnyx_undo_keeps_a_copy_and_refuses_while_calls_go_through_it(box):
    r = box.box("telnyx-gateway.sh", "apply", "--target", "vox-staging")
    assert r.returncode == 0, r.stdout + r.stderr
    assert rows(box)[TELNYX][:3] == ("telnyx", "sip.telnyx.com", None)                 # never a ping on the trunk itself
    made = rows(box)
    for args, want in [(("undo",), "usage"), (("undo", "--target", "fusionpbx-a"), "this is vox-staging, not fusionpbx-a")]:
        r = box.box("telnyx-gateway.sh", *args)
        assert r.returncode != 0 and want in r.stderr and rows(box) == made
    dp = uuid.uuid4()
    for xml, detail in ((f"<action application='bridge' data='sofia/gateway/{TELNYX}/$1'/>", ""), ("", f"sofia/gateway/{TELNYX}/$1")):
        box.db("delete from v_dialplans"), box.db("delete from v_dialplan_details")
        box.db("insert into v_dialplans values (%s, (select domain_uuid from v_domains where domain_name = 'spike.vox.test'), 'c', 'Emergency', %s)", (dp, xml))
        box.db("insert into v_dialplan_details values (gen_random_uuid(), null, %s, 'bridge', %s)", (dp, detail))
        r = box.box("telnyx-gateway.sh", "undo", "--target", "vox-staging")
        assert r.returncode == 1 and "calls go out through this gateway" in r.stderr and "spike.vox.test" in r.stderr and rows(box) == made
    box.db("delete from v_dialplans"), box.db("delete from v_dialplan_details")
    folder = box.root / "root/photon-changes"
    for f in folder.glob("telnyx-gateway.bak-*"):
        f.unlink()
    r = box.box("telnyx-gateway.sh", "undo", "--target", "vox-staging")
    assert r.returncode == 0 and TELNYX not in rows(box), r.stdout + r.stderr
    [bak] = folder.glob("telnyx-gateway.bak-*.json")
    kept = json.loads(bak.read_text())
    assert kept["gateways"][0]["gateway"] == "telnyx" and "password" not in kept["gateways"][0] and len(kept["nodes"]) == 2
    assert bak.stat().st_mode & 0o077 == 0


def test_a_buildings_address_is_listed_for_the_guard_and_for_no_sip_profile(engine, tmp_path):
    """VOX-B-4: one failed sign-in blocks an address, and a building's phones share one. The list the guard reads is never one a profile applies."""
    (engine.rbin / "runuser").write_text('#!/bin/bash\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
    (engine.rbin / "hostname").write_text("#!/bin/bash\necho fusionpbx\n")
    for n in ("runuser", "hostname"):
        (engine.rbin / n).chmod(0o755)
    cache = tmp_path / "cache"
    cache.mkdir()

    def run(*args):
        r = subprocess.run(["bash", str(REPO / "engine/live/site-allow.sh"), *args], capture_output=True, text=True, timeout=30,
                           env={**engine.env, "PATH": f"{engine.rbin}:{engine.env['PATH']}", "CACHE_DIR": str(cache)})
        return r.returncode, r.stdout + r.stderr
    nodes = lambda: engine.db("select a.access_control_name, a.access_control_default, n.node_type, n.node_cidr, n.node_description from v_access_control_nodes n "   # noqa: E731
                              "join v_access_controls a using (access_control_uuid) where a.access_control_name = 'photonvox-sites'")
    for args, want in [(("add", "203.0.113.7", "Church", "--target", "vox-staging"), "this is fusionpbx, not vox-staging"), (("add", "203.0.113.0/24", "Church", "--target", "fusionpbx"), "no range"),
                       (("add", "10.10.0.80", "Church", "--target", "fusionpbx"), "not a public address"), (("add", "0.0.0.0", "x", "--target", "fusionpbx"), "not a public address"),
                       (("add", "203.0.113.7", "x'; drop", "--target", "fusionpbx"), "without quotes"), (("add", "203.0.113.7"), "usage")]:
        code, out = run(*args)
        assert code != 0 and want in out and not nodes(), (args, out)
    before = engine.db("select count(*) from v_access_control_nodes")[0][0]
    for _ in range(2):
        code, out = run("add", "203.0.113.7", "Church, main router", "--target", "fusionpbx")
        assert code == 0 and "ok    203.0.113.7 (Church, main router) is not blocked" in out and "1 building(s)" in out, out
    assert nodes() == [("photonvox-sites", "deny", "allow", "203.0.113.7/32", "Church, main router")]
    assert engine.db("select count(*) from v_access_control_nodes")[0][0] == before + 1 and not engine.calls("fs_cli")        # providers is untouched
    s = engine.state()
    s["iptables"]["sip-auth-fail"].append("-A sip-auth-fail -s 203.0.113.7/32 -j DROP")
    engine.write_state(s)
    code, out = run("check")
    assert code == 1 and "203.0.113.7 (Church, main router) IS BLOCKED" in out and "iptables -D sip-auth-fail -s 203.0.113.7/32 -j DROP" in out
    assert "ok    203.0.113.9 (not listed) is not blocked" in run("check", "203.0.113.9")[1]
    engine.db("update v_sip_profile_settings set sip_profile_setting_value = 'photonvox-sites' where sip_profile_setting_name = 'apply-inbound-acl' "
              "and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    code, out = run("check")
    assert code == 1 and "external (apply-inbound-acl) applies photonvox-sites" in out
    assert run("add", "203.0.113.8", "Another", "--target", "fusionpbx")[0] == 1 and len(nodes()) == 1
    engine.db("update v_sip_profile_settings set sip_profile_setting_value = 'providers' where sip_profile_setting_value = 'photonvox-sites'")
    s["iptables"]["sip-auth-fail"].clear()
    engine.write_state(s)
    (cache / "switch.allowed.203.0.113.7").write_text("true")
    code, out = run("remove", "203.0.113.7", "--target", "fusionpbx")
    assert code == 0 and not nodes() and not list(cache.iterdir()), out


def test_the_hickory_evenings_are_one_phone_first_and_name_what_exists():
    """VOX-B-4: the plan said all six phones in one night, and the event guard was in neither runbook."""
    import re
    deploy = (REPO / "docs/DEPLOY.md").read_text()
    [section] = re.findall(r"^### The Hickory evenings, in order.*?(?=^\*\*Before the first one:\*\*)", deploy, re.M | re.S)
    for want in ("One phone on the first evening", "at least a day later", "the main office (100) last", "Never the elevator (701)", "911 included", "cell phone", "sealed backup",
                 "never\n   `providers`", "is not blocked", "`*97`", "Never 911, 9911, 988"):
        assert want in section, want
    for f in set(re.findall(r"photon-changes/([a-z-]+\.sh)", section)):
        assert (REPO / "engine/live" / f).exists(), f
    for doc in set(re.findall(r"`(docs/[A-Z0-9-]+\.md)`", section)):
        assert (REPO / doc).exists(), doc
    assert "take 100 and the rest on later evenings" not in deploy
