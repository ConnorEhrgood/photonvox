"""engine/site_limit.py (VOX-B-8): what the rule refuses, and above all what it never may. The dial plan is read here as FreeSWITCH reads one:
every condition must match for the actions to run. Not proved on a FreeSWITCH yet (docs/PHONE-PLACE.md)."""
from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "engine"))
import site_limit as sl  # noqa: E402

U = "7a6b0000-0000-4000-8000-0000000000b1"
HOME, THIEF = "203.0.113.7", "198.51.100.9"


def refused(xml: str, number: str, addr: str, signed_in: str = "101", internal: bool = False) -> bool:
    fields = {"${user_exists}": "true" if internal else "false", "${sip_auth_username}": signed_in, "network_addr": addr, "destination_number": number}
    for c in ET.fromstring(xml).iter("condition"):
        if not re.search(c.get("expression"), fields[c.get("field")]):
            return False
    return True


def test_only_outside_calls_from_elsewhere_with_a_phones_password_are_refused():
    xml = sl.rule([HOME, "203.0.113.70"], U)
    for number in ("12155550100", "+12155550100", "2155550100", "912155550100", "01144207946000", "411", "9005550100"):
        assert refused(xml, number, THIEF), number
        assert not refused(xml, number, HOME) and not refused(xml, number, "203.0.113.70") and not refused(xml, number, "127.0.0.1"), number     # the building, the app
        assert not refused(xml, number, "192.0.2.1", signed_in=""), number                      # a call the customer forwards outside: the carrier's leg
    assert not refused(xml, "102", THIEF, internal=True)
    assert refused(xml, "2155550100", "203.0.113.71") and refused(xml, "2155550100", "203a0b113c7") and refused(xml, "2155550100", "1203.0.113.7")     # whole addresses only
    assert [a.get("data") for a in ET.fromstring(xml).iter("action")][-1] == "CALL_REJECTED"


@pytest.mark.parametrize("prefix", ["", "9", "8", "+", "+9"])
@pytest.mark.parametrize("number", ["911", "933", "988", "112"])
def test_an_emergency_call_is_never_refused_from_anywhere(number, prefix):
    for addr in (HOME, THIEF, "127.0.0.1", "10.0.0.5"):
        assert not refused(sl.rule([HOME], U), prefix + number, addr)


def test_it_comes_after_the_emergency_route_and_before_every_way_out():
    text = (REPO / "api/app/engine/fusionpbx.py").read_text()
    order = {k: int(v) for k, v in re.findall(r'"(\w+)": (\d+)', text.split("ORDER = {", 1)[1].split("}", 1)[0])}
    assert order["emergency"] < sl.ORDER < order["block"] and sl.ORDER not in order.values()
    assert all(sl.ORDER < order[k] for k in ("service", "information", "directory", "national", "toll_free", "international"))


def test_what_it_refuses_to_write():
    for bad in ([], ["10.0.0.5"], ["203.0.113.0/24"], ["church"], ["0.0.0.0"], ["203.0.113.7' or '1'='1"]):
        with pytest.raises(ValueError):
            sl.rule(bad, U)
    r = subprocess.run([sys.executable, str(REPO / "engine/site_limit.py"), "install", "--domain-uuid", U, "--context", "x.test"], capture_output=True, text=True)
    assert r.returncode == 2 and "every outside call would be refused" in r.stderr and not r.stdout


def test_the_row_goes_in_once_and_comes_out(db):
    db("alter table v_dialplans add column app_uuid uuid, add column dialplan_order numeric, add column dialplan_enabled boolean, add column dialplan_continue boolean, "
       "add column dialplan_description text, add column insert_date timestamptz")
    dom = str(db("select domain_uuid from v_domains where domain_name = 'spike.vox.test'")[0][0])

    def run(*args):
        sql = subprocess.run([sys.executable, str(REPO / "engine/site_limit.py"), *args], capture_output=True, text=True, check=True).stdout
        import os
        return subprocess.run(["psql", "-d", "fusionpbx", "-qtAX", "-v", "ON_ERROR_STOP=1"], input=sql, text=True, capture_output=True, env={**os.environ, **db.env})
    for _ in range(2):
        assert run("install", "--domain-uuid", dom, "--context", "spike.vox.test", "--address", HOME).returncode == 0
    [(ctx, order, on, xml)] = db("select dialplan_context, dialplan_order, dialplan_enabled, dialplan_xml from v_dialplans")
    assert (ctx, order, on) == ("spike.vox.test", 103, True) and refused(xml, "2155550100", THIEF)
    r = run("install", "--domain-uuid", dom, "--context", "adapter.vox.test", "--address", HOME)          # another domain's name: nothing written, the old row stays
    assert r.returncode != 0 and "no such domain" in r.stderr and db("select count(*) from v_dialplans") == [(1,)]
    assert run("undo", "--domain-uuid", dom).returncode == 0 and db("select count(*) from v_dialplans") == [(0,)]
