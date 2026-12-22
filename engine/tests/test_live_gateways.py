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
