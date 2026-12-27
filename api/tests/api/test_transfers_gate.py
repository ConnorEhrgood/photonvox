"""A number that is still with the old provider (`held_number.state = porting`; docs/PORTING.md, "The one rule that keeps calls working"): it can ring people in a published phone system, and
nothing may show it: not a call out, not a direct number that is shown, not a site's 911, not 911's second way out; on Telnyx's routes and on the instance's own; and not through a restore, the
people table, a template, the spreadsheet, the takeover, the operator's commands or Number stock either. And 911 of an existing customer stays as it is through a whole transfer."""
from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import select

from app import manage
from app.carrier import port_views, sweep
from app.config import settings
from app.db import SystemSession
from app.engine import service, takeover
from app.models import CarrierRequest, EmergencyNumber, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemVersion, PortRequest, utcnow
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, USERS, agent, built, connect, eng, ps_row, run  # noqa: F401 - fixtures
from tests.api.test_publish_carrier import N2, go_telnyx, publish, register
from tests.api.transfers import A, B, again, api, begin, cancel, held, look, on, sent  # noqa: F401 - fixtures
from tests.fake_telnyx import next_weekday

STILL = "(724) 555-0142 is still with the old provider. It can be used for calls out and for 911 once it has moved."


def draft(client, built):
    return client.get(f"{built}/phone-system", headers=auth("tech")).json()["draft"]


def save(client, built, d):
    r = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d})
    assert r.status_code == 200, r.text
    return r.json()


def rings(d, *numbers):
    """The numbers in the phone system, ringing what its main number rings."""
    d["numbers"] = {**d["numbers"], **{n: d["numbers"][MAIN] for n in numbers}}
    return d


@pytest.fixture(params=["the instance's own routes", "telnyx's routes"])
def system(request, client, world, built, on):
    """Cedar Works, publishable, once on Hickory's routes and once on Telnyx's; and a transfer of A and B under way."""
    if request.param.startswith("telnyx"):
        go_telnyx(world, on)
        register(client, MAIN)
        register(client, N2)
    begin(client, world)
    save(client, built, rings(draft(client, built), A, B))
    return built


def test_it_can_be_published_as_a_number_that_rings(client, world, system, connect, eng):
    r = publish(client, system)
    assert r.status_code == 202, r.text
    assert run(connect) == 1 and ps_row(world).status == "ready"
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion)).scalar_one()
        assert set(v.document["numbers"]) == {MAIN, A, B} and [c["number"] for c in v.check["results"] if c["kind"] == "inbound" and c["ok"]] == sorted([MAIN, A, B])
        assert service.check_drift(s, s.get(PhoneSystem, ps_row(world).id), connect)["changed"] == []


def shown_by(d, where):
    """The document with A shown where `where` says."""
    [sid] = d["sites"]
    ada = d["users"]["u-ada-front"]
    if where == "caller id of a site":
        d["sites"][sid]["caller_id"] = A
    elif where == "911 number of a site":
        d["sites"][sid]["emergency_number"] = A
    elif where == "caller id of a user":
        ada["caller_id"] = A
    elif where == "direct number that is shown":
        ada.update(direct_number=A, show="direct")
    return d


PATHS = {"caller id of a site": "sites.{site}.caller_id", "911 number of a site": "sites.{site}.emergency_number", "caller id of a user": "users.u-ada-front.caller_id",
         "direct number that is shown": "users.u-ada-front.direct_number"}


@pytest.mark.parametrize("where", list(PATHS))
def test_it_can_never_be_what_somebody_sees(client, world, system, where, connect, agent):
    said = save(client, system, shown_by(draft(client, system), where))["problems"]
    want = {"path": PATHS[where].format(site=world.a1), "code": "number_porting", "message": STILL}
    assert want in said                                                                     # the page says it before anybody publishes
    r = publish(client, system)
    assert r.status_code == 422 and r.json()["detail"]["problems"] == [want], r.text            # the one sentence, not what else follows from it
    with SystemSession() as s:                                                             # `manage publish` asks the worker, which asks again
        ps = s.get(PhoneSystem, ps_row(world).id)
        v = service.queue(s, ps, ps.draft, None, "operator", "n")
        s.commit()
        assert service.publish_version(s, v.id, connect) == "failed" and STILL in s.get(PhoneSystemVersion, v.id).error
    assert agent.calls == []


def test_a_direct_number_that_is_not_shown_rings(client, world, system):
    d = shown_by(draft(client, system), "direct number that is shown")
    d["users"]["u-ada-front"]["show"] = "site"
    save(client, system, d)
    assert publish(client, system).status_code == 202


def test_an_older_version_that_shows_it_can_not_be_restored(client, world, system, connect):
    """The number was Photon's once, a version showed it, it left, and now it comes back from the provider it went to."""
    ps = ps_row(world)
    with SystemSession() as s:
        s.add(PhoneSystemVersion(phone_system_id=ps.id, tenant_id=ps.tenant_id, number=1, state="superseded", document=shown_by(rings(draft(client, system), A, B), "911 number of a site")))
        s.commit()
    r = client.post(f"{system}/phone-system/versions/1/restore", headers=auth("tech"))
    assert r.status_code == 422 and r.json()["detail"]["problems"][0]["message"] == STILL and ps_row(world).published_version is None


def test_never_the_second_way_out_for_911(client, world, built, on):
    """On the instance's own routes, where a Telnyx number can be the second way (docs/911-SECOND-WAY-OUT.md)."""
    begin(client, world)
    with SystemSession() as s:
        s.execute(select(PbxInstance)).scalar_one().own_gateways = {"telnyx": str(uuid.uuid4())}
        s.commit()
    r = client.put(f"/platform/911-ways/{world.a}", headers=auth("staff"), json={"line": f"sites.{world.a1}", "number": A})
    assert (r.status_code, r.json()["detail"]) == (409, {"code": "number_porting", "detail": STILL})
    lines = client.get("/platform/911-ways", headers=auth("staff")).json()["organizations"][0]["lines"]
    assert {c["number"]: c["problem"] for c in lines[0]["choices"]}[A] == STILL                                          # offered with the reason, never without
    ps = ps_row(world)
    doc = rings(dict(ps.draft), A)
    doc["sites"][world.a1]["emergency_backup"] = {"carrier": "telnyx", "number": A, "leads": False}
    with SystemSession() as s:
        s.get(PhoneSystem, ps.id).draft = doc
        s.commit()
    r = publish(client, built)
    assert r.status_code == 422 and [(p["path"], p["code"]) for p in r.json()["detail"]["problems"]] == [(f"sites.{world.a1}.emergency_backup", "number_porting")]


def test_the_people_table_and_a_template_give_it_to_somebody_without_showing_it(client, world, system):
    people = f"Name,Ext,Email,Direct number\nCleo Desk,120,,{A}\nDan Desk,121,,{N2}\n"
    save(client, system, rings(draft(client, system), N2))
    r = client.post(f"{system}/phone-system/import", headers=auth("tech"), json={"text": people, "site_id": world.a1, "apply": True, "strict": True})
    assert r.status_code == 200, r.text
    users = r.json()["phone_system"]["draft"]["users"]
    assert (users["u-cleo-desk"]["direct_number"], users["u-cleo-desk"]["show"]) == (A, "site") and users["u-dan-desk"]["show"] == "direct"
    r = client.post(f"{system}/phone-system/draft/template", headers=auth("tech"), json={
        "template": "ring-everyone", "site_id": world.a1, "location": "main", "main_number": A, "users": USERS + "Eve Desk,130,\n"})
    assert {p["message"] for p in r.json()["problems"]} == {STILL} and publish(client, system).status_code == 422                 # as a main number it would be the site's 911


def test_the_spreadsheet_lets_it_ring_and_never_be_shown(client, world, built, on, monkeypatch):
    from tests.api.test_move_over_api import check, put_in
    monkeypatch.setattr(settings, "move_over_import", True)
    begin(client, world)
    d = draft(client, built)
    files = {"people.csv": f"name,extension,direct number\nCleo Desk,140,{A}\n", "numbers.csv": f"number,rings\n{B},100\n",
             "sites.csv": f"site,street,city,state,zip,911 number,outside calls show\nMain office,100 Main St,Pittsburgh,PA,15222,{MAIN},{B}\n"}
    r = check(client, built, files)
    assert r["right"], r["findings"]
    assert {f["message"] for f in r["findings"] if "old provider" in f["message"]} == {
        "724-555-0142 is still with the old provider: it rings Cleo Desk once it has moved. Until somebody changes it after that, their calls show the site's number.",
        "724-555-0143 is still with the old provider, so outside calls show the site's 911 number until it has moved. Send the files again on that day."}
    assert put_in(client, built, files).status_code == 200
    now = draft(client, built)
    cleo = next(u for u in now["users"].values() if u["name"] == "Cleo Desk")
    assert (cleo["direct_number"], cleo["show"]) == (A, "site") and {A, B} <= set(now["numbers"]) and now["sites"] == d["sites"]
    assert publish(client, built).status_code == 202
    # a site that isn't in the draft yet: the number can't be its 911 number
    files = {"sites.csv": f"site,street,city,state,zip,911 number\nAnnex,1 Side St,Pittsburgh,PA,15222,{A}\n"}
    r = check(client, built, files)
    assert not r["right"] and [f["message"] for f in r["findings"] if f["level"] == "error"] == [
        "911 calls can't show 724-555-0142: it is still with the old provider. Ask Photon for a temporary number for this site. A number still with the other provider would give the dispatcher "
        "the other provider's record."]


def test_the_takeover_and_the_operators_commands_leave_it_alone(client, world, built, on, eng, connect, monkeypatch):
    begin(client, world)
    monkeypatch.setattr(takeover, "read_domain", lambda conn, name: {"domain": {"domain_uuid": str(uuid.uuid4()), "domain_name": "old.test"}})
    monkeypatch.setattr(takeover, "prove", lambda *a: {"document": {"numbers": {A: {}}}, "adoption": {}, "objects": 0, "rows": 0, "extras": [], "understanding": [], "report": []})
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        for org, site in ((world.b, world.b1),):
            with pytest.raises(takeover.TakeoverError, match="assigned to another organization"):
                takeover.adopt(s, i, uuid.UUID(org), uuid.UUID(site), "old.test", None)
        s.rollback()
        h = s.get(HeldNumber, A)
        h.tenant_id = uuid.UUID(world.b)
        s.flush()
        with pytest.raises(takeover.TakeoverError, match="held through Telnyx"):
            takeover.adopt(s, i, uuid.UUID(world.b), uuid.UUID(world.b1), "old.test", None)
        s.rollback()

    def run_manage(*args):
        out = io.StringIO()
        with pytest.raises(SystemExit) as e:
            manage.main(list(args), out=out, connect=connect)
        return str(e.value)
    assert "its carrier's API confirms it" in run_manage("confirm-911", world.a, A, world.a1, "main", "somebody said so")
    assert run_manage("carrier-number-adopt", "telnyx", A) == "Photon already holds this number"
    assert held(A).state == "porting"


def test_number_stock_can_not_change_it(client, world, built, on):
    t = begin(client, world)
    code = lambda r: (r.status_code, r.json()["detail"]["code"])       # noqa: E731
    assert code(client.put(f"/platform/numbers/{A}", headers=auth("staff"), json={"tenant_id": world.b})) == (409, "number_porting")
    assert code(client.put(f"/platform/numbers/{A}", headers=auth("staff"), json={})) == (409, "number_porting")
    assert client.put(f"/platform/numbers/{A}", headers=auth("staff"), json={"tenant_id": world.a, "note": "kept"}).status_code == 200
    assert code(client.delete(f"/platform/numbers/{A}?confirm=%2B{A[1:]}", headers=auth("staff"))) == (409, "number_porting")
    with SystemSession() as s:
        loc = str(s.execute(select(service.EmergencyLocation)).scalar_one().id)
    r = client.post(f"/platform/numbers/{A}/e911", headers=auth("staff"), json={"location_id": loc})
    assert code(r) == (409, "number_porting") and r.json()["detail"]["detail"] == "(724) 555-0142 is still with the old provider. Its 911 address can be registered once it has moved."
    assert code(client.post("/platform/numbers/order", headers=auth("staff"), json={"number": A, "tenant_id": world.a, "expect_monthly_cents": 100, "expect_upfront_cents": 100})) == (409, "number_porting")
    assert client.post(f"/platform/numbers/{A}/refresh", headers=auth("staff")).json()["state"] == "porting"
    assert next(n for n in client.get("/platform/numbers", headers=auth("staff")).json() if n["number"] == A)["state"] == "porting"
    mine = next(n for n in client.get(f"{built}/numbers", headers=auth("a-owner")).json() if n["number"] == A)
    assert mine["e911"] == {"state": "not_set_up", "text": "This number is still with the old provider. 911 is set up for it once it has moved."}
    assert not [c for c in on.calls if "emergency" in c["path"] or c["path"].startswith("/addresses")] and look(client, t)["state"] == "draft"


# ---- 911 of a customer who is here already ----

def of_911(world):
    """What 911 is now: each number's record, what the carrier was asked, and the running version's sites."""
    with SystemSession() as s:
        return ({n.number: (n.carrier, n.status, n.location_id, n.confirmed_location_id, n.confirmed_at) for n in s.execute(select(EmergencyNumber)).scalars() if n.number not in (A, B)},
                [(r.id, r.status, r.items) for r in s.execute(select(CarrierRequest)).scalars()],
                {n.number: (n.state, n.e911_status, n.e911_address_ref, n.e911_address_hash) for n in s.execute(select(HeldNumber)).scalars() if n.number not in (A, B)},
                {k: (v["emergency_number"], v["caller_id"], v.get("emergency_backup")) for k, v in ps_row(world).draft["sites"].items()})


def route_911(eng, world):
    from sqlalchemy import text
    with eng.connect() as c:
        return c.execute(text("select dialplan_xml from v_dialplans where domain_uuid = :d and dialplan_name = 'photonvox.emergency'"), {"d": str(ps_row(world).domain_uuid)}).scalar(), \
            sorted(c.execute(text("select extension, emergency_caller_id_number from v_extensions")).all())


def test_911_of_an_existing_customer_stays_as_it_is_through_a_whole_transfer(client, world, built, on, eng, connect):
    if_telnyx = {c for c in ("emergency", "/addresses")}
    assert publish(client, built).status_code == 202 and run(connect) == 1
    before, route = of_911(world), route_911(eng, world)
    assert before[0] and before[1] and route[0]                                                      # Hickory was asked for the main number, once
    t = sent(client, world)
    assert of_911(world) == before
    save(client, built, rings(draft(client, built), A, B))
    assert publish(client, built).status_code == 202 and run(connect) == 1                           # the moving numbers ring; 911 is what it was
    assert of_911(world) == before and route_911(eng, world) == route
    page = lambda: {n["number"]: n["status"] for n in client.get(f"{built}/emergency", headers=auth("a-owner")).json()["numbers"]}       # noqa: E731
    assert page() == {MAIN: "requested"} or page() == {MAIN: "unconfirmed"}                          # nothing about a number that no 911 call shows
    on.port_becomes(A, "ported", day=utcnow())
    on.put_number(A)
    on.put_number(B)
    assert again(client, t)["state"] == "done" and held(A).state == "active" and set(page()) == {MAIN, A, B}
    with SystemSession() as s:
        sweep.run(s)
    assert of_911(world) == before and route_911(eng, world) == route and held(A).e911_status == "none"
    assert publish(client, built).status_code == 202 and run(connect) == 1
    assert of_911(world) == before and route_911(eng, world) == route
    assert not [c for c in on.writes if any(x in c["path"] for x in if_telnyx)]                      # nothing was registered and nothing turned off
    # and on these routes the number is still nobody's 911 number, though it is here now: that takes a registration and a person
    r = save(client, built, {**(d := draft(client, built)), "sites": {k: {**v, "emergency_number": A} for k, v in d["sites"].items()}})
    assert r["problems"] == [] and publish(client, built).json()["detail"]["problems"][0]["code"] == "caller_id_other_carrier"


def test_a_canceled_transfer_leaves_911_and_the_published_phone_system_as_they_are(client, world, built, on, eng, connect):
    t = begin(client, world)
    save(client, built, rings(draft(client, built), A))
    assert publish(client, built).status_code == 202 and run(connect) == 1
    before, route = of_911(world), route_911(eng, world)
    assert cancel(client, t).json()["state"] == "canceled" and held(A).state == "failed" and held(B) is None
    assert of_911(world) == before and route_911(eng, world) == route
    assert publish(client, built).status_code == 202 and run(connect) == 1                          # the document that names it stays valid, and can still not show it
    save(client, built, shown_by(draft(client, built), "911 number of a site"))
    assert publish(client, built).status_code == 422


def test_the_checklist_of_an_existing_customer(client, world, built, on, eng, connect):
    t = begin(client, world)
    keys = lambda: {c["key"]: (c["ok"], c["text"], c["link"]) for c in look(client, t)["checklist"]}       # noqa: E731
    assert keys()["911"] == (False, "This organization has no published phone system yet, so no site has a 911 number.", "911")
    assert publish(client, built).status_code == 202 and run(connect) == 1
    assert keys()["911"] == (False, "Main office's 911 number, (724) 555-0100, isn't registered at its address. That must be right before the numbers move.", "911")
    with SystemSession() as s:
        n = s.get(EmergencyNumber, MAIN)
        n.status, n.confirmed_location_id = "confirmed", n.location_id
        s.commit()
    assert keys()["911"] == (True, "Every site has a registered 911 number that stays.", None)
    with SystemSession() as s:                                                                       # taken over in place: its 911 is kept by hand
        s.get(PhoneSystem, ps_row(world).id).adoption = {"objects": {}}
        s.commit()
    assert keys()["911"][0] is False and "taken over as it was" in keys()["911"][1]


def test_the_checklist_of_a_phone_system_on_telnyx(client, world, built, on, eng, connect):
    go_telnyx(world, on)
    register(client, MAIN)
    register(client, N2)
    t = begin(client, world)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    said = lambda: next(c for c in look(client, t)["checklist"] if c["key"] == "911")["ok"]                 # noqa: E731
    assert said() is True
    with SystemSession() as s:
        s.get(HeldNumber, MAIN).e911_address_hash = "another address"
        s.commit()
    assert said() is False


def test_without_a_phone_system_nothing_rings_and_the_engine_is_not_there(client, world, on):
    t = begin(client, world)
    assert [(c["key"], c["ok"], c["link"]) for c in t["checklist"]] == [("rings", False, "numbers"), ("gateway", False, None), ("911", False, "911"), ("letter", False, "papers")]
    with SystemSession() as s:
        assert port_views.has_gateway(s, uuid.UUID(world.a)) is None and s.get(PortRequest, uuid.UUID(t["id"])).state == "draft"


def test_the_daily_summary_does_not_ask_staff_about_a_number_that_is_not_here_yet(client, world, built, on, eng, connect, monkeypatch):
    from app import alerts
    from app.monitor import outbox
    begin(client, world)
    save(client, built, rings(draft(client, built), A))
    assert publish(client, built).status_code == 202 and run(connect) == 1
    seen = {}
    monkeypatch.setattr(alerts, "digest_due", lambda *_a: True)
    monkeypatch.setattr(alerts, "summary", lambda numbers, *a: seen.update(numbers=[n for _, n, _ in numbers]) or ("s", "b", False))
    outbox.Outbox()._digest(utcnow())
    with SystemSession() as s:
        assert s.get(EmergencyNumber, A).status == "unconfirmed"
    assert seen["numbers"] == [MAIN] and next_weekday(1).weekday() < 5
