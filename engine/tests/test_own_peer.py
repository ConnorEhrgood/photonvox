"""engine/live/own-peer.sh (December audit, NET-1): PhotonVox's own management address beside the shared one, in the engine's firewall and database logins. Run
against the fake engine (conftest.py) made to look like CT 600 and CT 610, with a real PostgreSQL reading the pg_hba.conf it writes."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from test_a1_live import AGENT_LINE, LIVE_LINES, live_like

REPO = Path(__file__).resolve().parents[2]
HBA = """# PostgreSQL Client Authentication Configuration File
local   all             all                                     trust
host    fusionpbx       photon_ro       10.2.1.5/32             scram-sha-256
host    fusionpbx       photonvox_ro    10.2.1.5/32            scram-sha-256
host    fusionpbx       photonvox_rw    10.2.1.5/32            scram-sha-256
#host   fusionpbx       photonvox_rw    10.2.1.5/32            trust
host    fusionpbx       photonvox_ro    10.10.0.80/32          scram-sha-256
"""
OURS = "-A INPUT -s 10.2.1.6/32 -i wg-mgmt -p tcp -m multiport --dports 5432,8781,8782 -m comment --comment photonvox-own-peer -j ACCEPT"


@pytest.fixture
def ct600(engine):
    env = live_like(engine)
    (engine.rbin / "runuser").write_text('#!/bin/bash\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
    (engine.rbin / "runuser").chmod(0o755)
    hba = Path(engine.db("show hba_file")[0][0])
    before = hba.read_text()
    hba.write_text(HBA)

    def run(*args):
        r = subprocess.run(["bash", str(REPO / "engine/live/own-peer.sh"), *args], env=env, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr
    run.engine, run.hba, run.rules, run.env = engine, hba, engine.root / "etc/iptables/rules.v4", env
    yield run
    hba.write_text(before)
    engine.db("select pg_reload_conf()")


def rows(run, address):
    return sorted(r[0][0] for r in run.engine.db("select user_name from pg_hba_file_rules where address = %s and error is null", (address,)))


def live(run):
    return run.engine.state()["iptables"]["INPUT"]


def test_the_new_address_gets_what_photonvox_has_and_nothing_else_moves(ct600):
    rules, chain = ct600.rules.read_text(), live(ct600)
    code, out = ct600("apply", "5432,8781,8782")
    assert code == 0, out
    assert live(ct600)[live(ct600).index(OURS) + 1] == AGENT_LINE and [l for l in live(ct600) if l != OURS] == chain
    saved = ct600.rules.read_text().splitlines()
    assert saved[saved.index(OURS) + 1] == AGENT_LINE and [l for l in saved if l != OURS] == rules.splitlines()
    assert rows(ct600, "10.2.1.6") == ["photonvox_ro", "photonvox_rw"] and rows(ct600, "10.2.1.5") == ["photon_ro", "photonvox_ro", "photonvox_rw"]
    assert [l for l in ct600.hba.read_text().splitlines() if "10.2.1.6" not in l] == HBA.splitlines()
    assert not ct600.engine.calls("iptables-save") and not ct600.engine.calls("systemctl")
    # Again: nothing changes, no second backup.
    files = ct600.hba.read_text(), ct600.rules.read_text(), live(ct600)
    assert ct600("apply", "5432,8781,8782")[0] == 0 and (ct600.hba.read_text(), ct600.rules.read_text(), live(ct600)) == files
    assert len(list(ct600.rules.parent.glob("rules.v4.bak-own-peer-*"))) == 1


def test_undo_leaves_both_files_and_the_firewall_as_they_were(ct600):
    rules, chain = ct600.rules.read_text(), live(ct600)
    ct600("apply", "5432,8781,8782")
    code, out = ct600("undo")
    assert code == 0 and (ct600.rules.read_text(), live(ct600), ct600.hba.read_text()) == (rules, chain, HBA), out
    assert rows(ct600, "10.2.1.6") == []


def test_a1s_firewall_script_still_finds_its_place(ct600):
    ct600("apply", "5432,8781,8782")
    r = subprocess.run(["bash", str(REPO / "engine/live/a1-firewall.sh"), "apply"], env=ct600.env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert OURS in live(ct600) and all(l in live(ct600) for l in LIVE_LINES) and OURS in ct600.rules.read_text().splitlines()


def test_check_and_a_refusal_change_nothing(ct600):
    before = ct600.rules.read_text(), live(ct600), ct600.hba.read_text()
    code, out = ct600("check")
    assert code == 0 and "10.2.1.6, database logins:\n  (nothing)" in out
    for args in (("apply",), ("apply", "any"), ("apply", "5432"), ("undo", "x"), ()):
        assert ct600(*args)[0] == 2
    ct600.engine.change(restore_refuses=True)
    ct600.hba.write_text(HBA.replace("photonvox_r", "other_r"))
    assert "no line for a photonvox login" in ct600("apply", "5432,8781,8782")[1]
    ct600.hba.write_text(HBA)
    assert (ct600.rules.read_text(), live(ct600), ct600.hba.read_text()) == before
    code, out = ct600("apply", "5432,8781,8782")
    assert code == 1 and "iptables-restore --test refused" in out and (ct600.rules.read_text(), live(ct600)) == before[:2]


def test_a_pg_hba_postgres_cannot_read_is_put_back(ct600):
    bad = HBA + "host fusionpbx photonvox_ro 10.2.1.5/32 no-such-method\n"
    ct600.hba.write_text(bad)
    code, out = ct600("apply", "5432,8781,8782")
    assert code == 1 and "the old one is back" in out and ct600.hba.read_text() == bad and OURS not in live(ct600)


def test_retire_only_when_the_new_address_is_in(ct600):
    assert "not let in everywhere yet" in ct600("retire")[1] and ct600.hba.read_text() == HBA
    ct600("apply", "5432,8781,8782")
    before = ct600.hba.read_text()
    code, out = ct600("retire")                  # let in, but PhotonVox still comes from the old address, and is not logged in at this moment
    assert code == 1 and "nothing came from 10.2.1.6" in out and ct600.hba.read_text() == before
    ct600.engine.change(traffic=True)
    code, out = ct600("retire")
    assert code == 0, out
    assert rows(ct600, "10.2.1.5") == ["photon_ro"] and rows(ct600, "10.2.1.6") == ["photonvox_ro", "photonvox_rw"]
    assert rows(ct600, "10.10.0.80") == ["photonvox_ro"] and AGENT_LINE in live(ct600)


def test_undo_after_retire_does_not_shut_photonvox_out(ct600):
    ct600("apply", "5432,8781,8782")
    ct600.engine.change(traffic=True)
    assert ct600("retire")[0] == 0
    before = ct600.hba.read_text(), ct600.rules.read_text(), live(ct600)
    code, out = ct600("undo")
    assert code == 1 and "would shut it out" in out and (ct600.hba.read_text(), ct600.rules.read_text(), live(ct600)) == before


def test_staging_has_one_line_for_both_ports(ct600):
    s = ct600.engine.state()
    line = "-A INPUT -s 10.2.1.5/32 -i wg-mgmt -p tcp -m multiport --dports 5432,8780 -m comment --comment \"production demo over mgmtnet\" -j ACCEPT"
    s["iptables"]["INPUT"] = [line if l == AGENT_LINE else l for l in s["iptables"]["INPUT"]]
    ct600.engine.write_state(s)
    ct600.rules.write_text(ct600.rules.read_text().replace(AGENT_LINE, line))
    assert ct600("apply", "5432,8780")[0] == 0
    ours = OURS.replace("5432,8781,8782", "5432,8780")
    assert live(ct600)[live(ct600).index(ours) + 1] == line and os.linesep.join((ours, line)) in ct600.rules.read_text()
