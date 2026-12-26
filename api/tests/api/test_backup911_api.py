"""The second way out for 911 from end to end (docs/911-SECOND-WAY-OUT.md, part 2), on the FusionPBX-shaped test engine and the fake Telnyx: staff set it on
Platform > 911, a publish proves and writes it, customers' own changes never touch it, a lost registration stops the next publish and is told, and the pages
say both ways. Never a real engine or carrier, never a call (the fake agent refuses any to 911 or 933)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app import emergency, manage
from app.carrier import operate
from app.db import SystemSession
from app.engine import service, upstreams
from app.models import (AuditLog, CarrierRequest, EmergencyLocation, EmergencyNumber, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemVersion, Tenant)
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, ps_row, run  # noqa: F401 - fixtures

SECOND, OTHER = "+17245550190", "+17245550191"
WAYS = "/platform/911-ways"


def staff(client, method, path, **kw):
    return getattr(client, method)(path, headers=auth("staff"), **kw)


def location():
    with SystemSession() as s:
        return s.execute(select(EmergencyLocation)).scalar_one()


@pytest.fixture()
def ready(client, world, built, connected):
    """Cedar Works goes out through HTC; the engine has Telnyx's gateway too; two Telnyx numbers are the organization's, SECOND registered at its address."""
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.own_gateways = {"telnyx": upstreams.gateway_uuid(str(i.id), "telnyx")}
        for n in (SECOND, OTHER):
            s.add(HeldNumber(number=n, tenant_id=uuid.UUID(world.a), carrier="telnyx", state="active", provider_ref=connected.put_number(n)["id"]))
        s.commit()
    r = staff(client, "post", f"/platform/numbers/{SECOND}/e911", json={"location_id": str(location().id)})
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered", r.text
    return built


def put(client, world, number=SECOND, line=None, who="staff", **kw):
    return client.put(f"{WAYS}/{world.a}", headers=auth(who), json={"line": line or f"sites.{world.a1}", "number": number, **kw})


def publish(client, base):
    return client.post(f"{base}/phone-system/publish", headers=auth("tech"))


def draft(client, base):
    return client.get(f"{base}/phone-system", headers=auth("tech")).json()["draft"]


def live(client, base, connect):
    r = publish(client, base)
    assert r.status_code == 202, r.text
    assert run(connect) == 1
    v = client.get(f"{base}/phone-system/versions", headers=auth("tech")).json()[0]
    assert v["state"] == "ready", v
    return v


def codes(r):
    return [p["code"] for p in r.json()["detail"]["problems"]]


# ---- staff set it ----

def test_only_staff_see_and_set_it(client, world, ready):
    for who in ("tech", "a-owner", "stranger"):
        assert client.get(WAYS, headers=auth(who)).status_code == 403 and put(client, world, who=who).status_code == 403


def test_the_page_shows_each_line_its_one_way_and_the_numbers_it_could_take(client, world, ready):
    page = staff(client, "get", WAYS).json()
    assert {c["key"]: (c["test"], c["why_not"] is None) for c in page["carriers"]} == {"htc": (None, False), "telnyx": ("933", True)}
    [org] = page["organizations"]
    assert (org["organization"], org["first"], org["after_s"], org["published"], org["held"]) == ("Cedar Works", {"carrier": "htc", "carrier_label": "Hickory Telephone"}, 6, False, False)
    [line] = org["lines"]
    assert (line["path"], line["site"], line["name"], line["number"], line["address"]) == (f"sites.{world.a1}", "Main office", "", MAIN, "100 Main St, Pittsburgh, PA 15222")
    assert line["second"] is None and line["live"] is None and not line["waiting"] and line["problems"] == []
    assert [(c["number"], c["carrier_label"], c["problem"] is None) for c in line["choices"]] == [(SECOND, "Telnyx", True), (OTHER, "Telnyx", False)]
    assert OTHER in line["choices"][1]["problem"] and "is not registered for 911 at the site's 911 address" in line["choices"][1]["problem"]


def test_setting_it_saves_the_draft_with_the_number_ringing_what_the_first_rings_and_is_audited(client, world, ready):
    r = put(client, world)
    assert r.status_code == 200, r.text
    [line] = r.json()["lines"]
    assert line["second"] == {"carrier": "telnyx", "carrier_label": "Telnyx", "number": SECOND, "leads": False} and line["waiting"] and line["live"] is None and line["problems"] == []
    d = draft(client, ready)
    assert d["sites"][world.a1]["emergency_backup"] == {"carrier": "telnyx", "number": SECOND, "leads": False} and d["numbers"][SECOND] == d["numbers"][MAIN]
    assert put(client, world).status_code == 200                                                # the same again: nothing new
    with SystemSession() as s:
        rows = s.execute(select(AuditLog).where(AuditLog.action == "phone_system.second_911_way_set")).scalars().all()
        assert [(a.detail["line"], a.detail["first"], a.detail["before"], a.detail["after"]["number"], str(a.tenant_id)) for a in rows] == [
            (f"sites.{world.a1}", MAIN, None, SECOND, world.a)]


@pytest.mark.parametrize("number,code,words", [
    (OTHER, "backup_not_registered", "is not registered for 911 at the site's 911 address"),
    ("+17245550199", "number_not_assigned", "not assigned to the organization"),
    ("+17245550111", "backup_carrier", "Hickory Telephone may only reach the 911 center of its own area"),          # an HTC number: nobody's second way
    (MAIN, "backup_is_first", "already show over the first carrier"),
])
def test_what_a_publish_would_refuse_is_refused_here(client, world, ready, number, code, words):
    r = put(client, world, number)
    assert r.status_code == 409 and r.json()["detail"]["code"] == code and words in r.json()["detail"]["detail"]
    assert "emergency_backup" not in str(draft(client, ready))


def test_a_number_that_rings_something_else_is_never_taken_from_it(client, world, ready):
    d = draft(client, ready)
    d["numbers"][SECOND] = {"site": world.a1, "open": {"user": "u-ada-front"}}
    assert client.put(f"{ready}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    r = put(client, world)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "number_in_use"
    assert [c["number"] for c in staff(client, "get", WAYS).json()["organizations"][0]["lines"][0]["choices"]] == [OTHER]


def test_no_such_line_organization_or_demo(client, world, ready):
    assert put(client, world, line=f"sites.{world.a2}").status_code == 404 and put(client, world, line="users.u-ada-front").status_code == 404
    assert client.put(f"{WAYS}/{world.b}", headers=auth("staff"), json={"line": f"sites.{world.b1}", "number": SECOND}).status_code == 404
    assert put(client, world, line="numbers.x").status_code == 422 and put(client, world, "911").status_code == 422
    with SystemSession() as s:
        s.get(Tenant, uuid.UUID(world.a)).demo = True
        s.commit()
    assert put(client, world).status_code == 404 and staff(client, "get", WAYS).json()["organizations"] == []


# ---- the publish ----

def test_published_it_is_one_more_route_with_both_carriers_and_the_number_rings_the_site(client, world, ready, connect, eng):
    live(client, ready, connect)
    with eng.connect() as c:
        before = {r.dialplan_name: r.dialplan_xml for r in c.execute(text("select dialplan_name, dialplan_xml from v_dialplans"))}
    put(client, world)
    v = live(client, ready, connect)
    assert v["checks"]["failed"] == []
    ps = ps_row(world)
    with eng.connect() as c:
        rows = {r.dialplan_name: r.dialplan_xml for r in c.execute(text("select dialplan_name, dialplan_xml from v_dialplans"))}
        rings = dict(c.execute(text("select destination_number, destination_data from v_destinations")).all())
    name = "photonvox.emergency-17245550100"
    assert set(rows) - set(before) == {name, SECOND, "photonvox.hours.number-17245550190"} and all(rows[k] == x for k, x in before.items())                    # nothing that was there changed
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        htc, telnyx = (service.gateways(i)[k] for k in ("htc", "telnyx"))
    assert rows[name].index(f"sofia/gateway/{htc}/") < rows[name].index(SECOND) < rows[name].index(f"sofia/gateway/{telnyx}/")
    assert (rings[MAIN[2:]].split()[0], rings[SECOND[2:]].split()[0]) == ("hours-number-17245550100", "hours-number-17245550190")
    [a, b] = [rows[f"photonvox.hours.number-{n[1:]}"] for n in (MAIN, SECOND)]
    assert a.split("<condition", 1)[1].replace(MAIN[1:], SECOND[1:]) == b.split("<condition", 1)[1]                      # the same hours to the same places
    with SystemSession() as s:
        check = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one().check
        assert {r["kind"] for r in check["results"]} >= {"emergency, second way read"} and "live_911" not in check
        assert {n.number: (n.carrier, n.status) for n in s.execute(select(EmergencyNumber)).scalars()} == {MAIN: ("htc", "unconfirmed"), SECOND: ("telnyx", "confirmed")}
        [req] = s.execute(select(CarrierRequest)).scalars()
        assert [i["number"] for i in req.items] == [MAIN]                                                                # Hickory is never asked about Telnyx's number
        assert service.check_drift(s, s.get(PhoneSystem, ps.id), connect)["changed"] == [] and service.check_911(s, s.get(PhoneSystem, ps.id), connect)["differs"] == []
    [line] = staff(client, "get", WAYS).json()["organizations"][0]["lines"]
    assert line["live"] == line["second"] and not line["waiting"]


def test_a_registration_lost_or_an_address_changed_stops_the_next_publish_not_what_runs(client, world, ready, connect):
    put(client, world)
    live(client, ready, connect)
    with SystemSession() as s:
        s.get(HeldNumber, SECOND).e911_status = "failed"
        s.commit()
    r = publish(client, ready)
    assert r.status_code == 422 and codes(r) == ["backup_not_registered"]
    shown = client.get(f"{ready}/phone-system", headers=auth("tech")).json()["problems"]
    assert [(p["path"], p["code"]) for p in shown] == [(f"sites.{world.a1}.emergency_backup", "backup_not_registered")]          # and the draft's page says so before
    assert staff(client, "get", WAYS).json()["organizations"][0]["lines"][0]["problems"] == [shown[0]["message"]]
    with SystemSession() as s:
        s.get(HeldNumber, SECOND).e911_status = "registered"
        s.execute(select(EmergencyLocation)).scalar_one().address = {"street": "200 Other St", "unit": "", "city": "Pittsburgh", "state": "PA", "zip": "15222"}
        s.commit()
        assert service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)["changed"] == []                       # what runs is left alone
    assert "address changed after" in str(publish(client, ready).json())
    assert put(client, world, None).status_code == 200                                                                          # taken out: the way to publish at once
    assert publish(client, ready).status_code == 202


def test_an_engine_without_the_gateway_is_refused_and_the_gateway_a_second_way_uses_is_not_forgotten(client, world, ready, connect):
    put(client, world)
    with SystemSession() as s:
        with pytest.raises(SystemExit, match="911's second way out"):
            operate.set_own_gateway(s, "colo-a", "telnyx", None, True, True, connect)                                           # already in the draft
        s.rollback()
        s.execute(select(PbxInstance)).scalar_one().own_gateways = {}
        s.commit()
    r = publish(client, ready)
    assert r.status_code == 422 and codes(r) == ["backup_gateway_missing"]


def test_the_number_can_not_be_taken_away_while_it_is_the_second_way(client, world, ready, connect):
    put(client, world)
    live(client, ready, connect)
    d = draft(client, ready)
    assert staff(client, "put", f"/platform/numbers/{SECOND}", json={"tenant_id": None}).status_code == 409
    assert staff(client, "delete", f"/platform/numbers/{SECOND}/e911?confirm=%2B{SECOND[1:]}").status_code == 409
    from app.carrier.service import _document_names
    assert _document_names({"sites": {"s": {"emergency_backup": {"carrier": "telnyx", "number": SECOND}}}}, SECOND) and SECOND in d["numbers"]


def test_the_order_can_be_turned_around_for_the_days_a_number_moves(client, world, ready, connect, eng):
    r = put(client, world, leads=True)
    assert r.status_code == 200 and r.json()["lines"][0]["second"]["leads"] is True
    live(client, ready, connect)
    with eng.connect() as c:
        xml = c.execute(text("select dialplan_xml from v_dialplans where dialplan_name like 'photonvox.emergency-%'")).scalar()
    with SystemSession() as s:
        ids = service.gateways(s.execute(select(PbxInstance)).scalar_one())
    assert xml.index(f"sofia/gateway/{ids['telnyx']}/") < xml.index(f"sofia/gateway/{ids['htc']}/")
    assert client.get(f"{ready}/emergency", headers=auth("a-admin")).json()["ways"][0]["ways"] == [
        {"carrier": "Telnyx", "number": SECOND}, {"carrier": "Hickory Telephone", "number": MAIN}]


def test_after_the_main_number_moved_to_the_same_carrier_the_publish_says_what_to_do(client, world, ready, connect):
    """The end of a port (docs, "When a number moves"): the phone system now goes out through Telnyx, which was its second way."""
    from app.models import PhoneSystemCarrier
    put(client, world)
    live(client, ready, connect)
    with SystemSession() as s:
        s.add(PhoneSystemCarrier(tenant_id=uuid.UUID(world.a), provider="telnyx", routing={"national": ["telnyx"], "toll_free": ["telnyx"], "service": ["telnyx"]},
                                 emergency_gateway="telnyx"))
        s.commit()
    r = publish(client, ready)
    assert r.status_code == 422 and "backup_same_carrier" in codes(r) and "The second way out must be another carrier" in str(r.json())
    [org] = staff(client, "get", WAYS).json()["organizations"]
    assert org["first"]["carrier"] == "telnyx" and org["lines"][0]["choices"] == []
    with SystemSession() as s:                                                 # until then the running version is read with the way it was published
        assert service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)["changed"] == []
    assert client.get(f"{ready}/emergency", headers=auth("a-admin")).json()["ways"][0]["ways"][0]["carrier"] == "Hickory Telephone"


# ---- customers ----

def test_no_change_of_a_customers_touches_it_and_the_number_follows_what_the_first_rings(client, world, ready, connect):
    put(client, world)
    want = {"carrier": "telnyx", "number": SECOND, "leads": False}
    d = draft(client, ready)
    d["sites"][world.a1].pop("emergency_backup")                               # a page that rebuilds the site, or an older one
    d["numbers"].pop(SECOND)
    d["numbers"][MAIN] = {"site": world.a1, "open": {"user": "u-ada-front"}}
    r = client.put(f"{ready}/phone-system/draft", headers=auth("tech"), json={"document": d})
    assert r.status_code == 200 and r.json()["problems"] == []
    got = r.json()["draft"]
    assert got["sites"][world.a1]["emergency_backup"] == want and got["numbers"][SECOND] == got["numbers"][MAIN] and got["numbers"][SECOND]["open"] == {"user": "u-ada-front"}
    got["sites"][world.a1]["emergency_backup"] = {"carrier": "telnyx", "number": OTHER, "leads": True}
    assert client.put(f"{ready}/phone-system/draft", headers=auth("tech"), json={"document": got}).json()["draft"]["sites"][world.a1]["emergency_backup"] == want
    r = client.post(f"{ready}/phone-system/draft/template", headers=auth("tech"), json={
        "template": "ring-everyone", "site_id": world.a1, "location": "main", "main_number": MAIN, "users": "Name,Ext\nAda Front,100\n"})
    assert r.json()["draft"]["sites"][world.a1]["emergency_backup"] == want and r.json()["draft"]["numbers"][SECOND]["open"] == {"group": "everyone"}
    live(client, ready, connect)


def test_an_undo_brings_back_the_phone_system_and_leaves_911_as_staff_have_it(client, world, ready, connect, eng):
    live(client, ready, connect)                                               # version 1: one way
    put(client, world)
    live(client, ready, connect)                                               # version 2: two
    assert client.post(f"{ready}/phone-system/versions/1/restore", headers=auth("tech")).status_code == 202 and run(connect) == 1
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_dialplans where dialplan_name = 'photonvox.emergency-17245550100'")).scalar() == 1
    put(client, world, leads=True)                                             # set, and waiting for a publish
    assert client.post(f"{ready}/phone-system/versions/1/restore", headers=auth("tech")).status_code == 202 and run(connect) == 1
    [line] = staff(client, "get", WAYS).json()["organizations"][0]["lines"]
    assert line["live"]["leads"] is False and line["second"]["leads"] is True and line["waiting"]


def test_an_undo_is_never_refused_for_an_old_name_and_keeps_the_second_way(client, world, ready, connect):
    """Two rules meet in the undo: an old version's names always go back (app/document/names.py), and 911's second way out stays as staff have it."""
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
        ps.draft = {**ps.draft, "users": {**ps.draft["users"], "u-ben-office": {**ps.draft["users"]["u-ben-office"], "name": "Ben &#36;{hostname}"}}}
        s.commit()
    live(client, ready, connect)                                               # version 1: a name stored before such names were refused
    d = draft(client, ready)
    d["users"]["u-ben-office"]["name"] = "Ben Office"
    assert client.put(f"{ready}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    put(client, world)
    live(client, ready, connect)
    r = client.post(f"{ready}/phone-system/versions/1/restore", headers=auth("tech"))
    assert r.status_code == 202 and run(connect) == 1, r.text
    got = draft(client, ready)
    assert got["users"]["u-ben-office"]["name"] == "Ben &#36;{hostname}" and got["sites"][world.a1]["emergency_backup"]["number"] == SECOND


def test_the_runbooks_way_back_leaves_documents_the_version_before_can_read(client, world, ready, connect):
    import json
    import re
    from pathlib import Path
    runbook = Path(__file__).resolve().parents[3] / "docs/DEPLOY.md"
    if not runbook.exists():
        pytest.skip("the documents are not beside the tests here")
    put(client, world)
    live(client, ready, connect)
    with SystemSession() as s:
        before = {str(v.id): v.document for v in s.execute(select(PhoneSystemVersion)).scalars()}
        [block] = re.findall(r"\*\*If this version can't publish any more\*\*.*?```sql\n(.*?)```", runbook.read_text(), re.S)
        for statement in filter(str.strip, block.split(";")):
            s.execute(text(statement))
        s.commit()
        s.expire_all()
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
        after = {str(v.id): v.document for v in s.execute(select(PhoneSystemVersion)).scalars()}
        assert "emergency_backup" not in json.dumps([ps.draft, *after.values()])

        def without(d):
            return {k: {i: {a: b for a, b in x.items() if a != "emergency_backup"} for i, x in v.items()} if k in ("sites", "users") else v for k, v in d.items()}
        assert after == {k: without(d) for k, d in before.items()}             # nothing else changed: the number stays, and rings as it did


def test_a_document_without_one_is_restored_as_it_was_stored(client, world, ready, connect):
    live(client, ready, connect)
    d = draft(client, ready)
    d["users"]["u-ben-office"]["name"] = "Ben Renamed"
    client.put(f"{ready}/phone-system/draft", headers=auth("tech"), json={"document": d})
    live(client, ready, connect)
    assert client.post(f"{ready}/phone-system/versions/1/restore", headers=auth("tech")).status_code == 202
    with SystemSession() as s:
        one, three = (s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == n)).scalar_one().document for n in (1, 3))
        assert three == {**one, "protections": None} and "emergency_backup" not in str(three)


def test_the_sites_page_shows_both_ways_to_those_who_may_see_the_site(client, world, ready, connect):
    live(client, ready, connect)
    assert "ways" not in client.get(f"{ready}/emergency", headers=auth("a-admin")).json()                # nobody has a second way: nothing new is said
    put(client, world)
    assert "ways" not in client.get(f"{ready}/emergency", headers=auth("a-admin")).json()                # not on the phones yet
    live(client, ready, connect)
    got = client.get(f"{ready}/emergency", headers=auth("a-admin")).json()
    assert got["ways"] == [{"site_id": world.a1, "name": "", "ways": [{"carrier": "Hickory Telephone", "number": MAIN}, {"carrier": "Telnyx", "number": SECOND}], "after_s": 6}]
    with SystemSession() as s:
        assert emergency.not_checked(s, uuid.UUID(world.a)) == []
        s.execute(text("delete from emergency_number"))                          # as on a phone system taken over in place, which has no 911 rows
        s.commit()
        assert [n["number"] for n in emergency.not_checked(s, uuid.UUID(world.a))] == [MAIN]                # the second's carrier is asked every hour


def test_the_carriers_word_reaches_the_organizations_page_at_once(client, world, ready, connect, connected):
    put(client, world)
    live(client, ready, connect)

    def status():
        return {n["number"]: n["status"] for n in client.get(f"{ready}/emergency", headers=auth("a-admin")).json()["numbers"]}[SECOND]
    assert status() == "confirmed"
    with SystemSession() as s:
        h = s.get(HeldNumber, SECOND)
        h.e911_status = "failed"
        emergency.refresh_provider_number(s, h)
        s.commit()
    assert status() == "unconfirmed"


def test_the_operators_own_command_shows_what_stops_it(client, world, ready, connect):
    import io
    import json
    put(client, world)
    with SystemSession() as s:
        s.get(HeldNumber, SECOND).e911_status = "failed"
        s.commit()
    out = io.StringIO()
    assert manage.main(["show-routing", world.a], io.StringIO(""), out) == 0
    assert [p["code"] for p in json.loads(out.getvalue())["problems"]] == ["backup_not_registered"]
