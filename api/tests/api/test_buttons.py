"""The phone buttons' routes (app/routes/buttons.py, docs/PHONE-BUTTONS.md): off unless switched on, who sees and changes which layout, versions, copies, the organization's two choices, what a
person may do with their own, and that a phone gets nothing nobody confirmed. How buttons reach a phone is tests/api/test_buttons_run.py's."""
from __future__ import annotations

import copy
import json
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError

from app.buttons import rules, service
from app.config import settings
from app.db import SystemSession
from app.main import app
from app.models import AuditLog, ButtonLayout, ButtonSetting, GdmsConnection, Phone, PhoneButtons, PhoneSystem, PhoneSystemVersion, PhoneUserLink
from tests.api.conftest import as_person, auth
from tests.api.test_phone_system import built, eng, ps_row, run   # noqa: F401 - fixtures
from tests.api.test_phones import (MAC, MAC2, SN, SN2, add, agent, connect, connected, due, extension_password_reader, factory, gdms, key_file, published)   # noqa: F401 - fixtures

ADA, BEN = "u-ada-front", "u-ben-office"


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setattr(settings, "phone_buttons", "all")


def url(world, tail="", org=None):
    return f"/tenants/{org or world.a}/buttons{tail}"


def edit(world, fn, draft_only=False):
    """Change Cedar Works' phone system as a publish would leave it: the running version's document and the draft."""
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ps_row(world).id)
        doc = copy.deepcopy(ps.draft)
        fn(doc)
        ps.draft = doc
        if not draft_only:
            v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one()
            v.document = copy.deepcopy(doc)
        s.commit()


def two_sites(world):
    """Somebody at the annex too, and a paging group at each site."""
    def fn(doc):
        first = doc["users"][ADA]
        doc["sites"][world.a2] = dict(doc["sites"][world.a1])
        doc["users"]["u-cleo-annex"] = {**first, "name": "Cleo Annex", "site": world.a2, "extension": "150"}
        doc["pages"] = {"everyone-main": {"name": "Main office", "site": world.a1, "extension": "700", "members": [ADA, BEN]},
                        "annex-page": {"name": "Annex", "site": world.a2, "extension": "701", "members": ["u-cleo-annex"]}}
    edit(world, fn)


def save(client, world, scope, buttons, who="tech", ref="", base=0):
    return client.put(url(world, f"/layouts/{scope}"), params={"ref": ref}, headers=auth(who), json={"base": base, "buttons": buttons})


def layout(client, world, scope, ref="", who="tech"):
    return client.get(url(world, f"/layouts/{scope}"), params={"ref": ref}, headers=auth(who))


@pytest.fixture()
def ada_phone(client, world, connected, gdms, factory, connect, agent, on):
    """Ada's GRP2612, ready and online."""
    gdms.models["000B82ED16CF"] = "GRP2612"
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user=ADA).json()["id"]
    gdms.power_on(MAC)
    due(factory, connect)
    return pid


def phones(client, world, who="tech"):
    return {p["id"]: p for p in client.get(url(world, "/phones"), headers=auth(who)).json()}


def put_on(client, world, *asked, who="tech"):
    return client.post(url(world, "/phones"), headers=auth(who), json={"phones": list(asked)})


def ask(client, world, pid, replace=True, who="tech"):
    return {"id": pid, "digest": phones(client, world, who)[pid]["digest"], "replace": replace}


def actions():
    with SystemSession() as s:
        return [a.action for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if a.action.startswith("buttons.")]


# ---- off ----

def routes():
    from fastapi.routing import APIRoute
    from tests.api.test_site_scope import _routes
    return [(m, r.path) for r in _routes(app.routes) if isinstance(r, APIRoute) and "/buttons" in r.path for m in r.methods]


@pytest.mark.parametrize("setting", ["", "other"])
def test_off_every_route_is_a_404_for_everybody_and_nothing_mentions_it(client, world, published, monkeypatch, setting):
    monkeypatch.setattr(settings, "phone_buttons", world.b if setting else "")
    assert len(routes()) == 13
    for method, path in routes():
        path = path.format(tenant_id=world.a, scope="org", phone_id=uuid.uuid4(), user_key=ADA)
        for who in ("tech", "a-owner", "staff", "a-user"):
            r = client.request(method, path, headers=auth(who))
            assert (r.status_code, r.json()["detail"]["code"]) == (404, "off"), (method, path, who)
        assert client.request(method, path).status_code == 401
    me = {t["id"]: t for t in client.get("/me", headers=auth("tech")).json()["tenants"]}
    assert "features" not in me[world.a] and me[world.b].get("features") == (["phone_buttons"] if setting else None)


def test_it_is_switched_on_for_the_organizations_listed(client, world, published, monkeypatch):
    monkeypatch.setattr(settings, "phone_buttons", f"{world.a}, {uuid.uuid4()}")
    assert client.get(url(world), headers=auth("tech")).status_code == 200
    assert {t["id"]: t.get("features") for t in client.get("/me", headers=auth("tech")).json()["tenants"]} == {world.a: ["phone_buttons"], world.b: None}


def test_an_organization_that_never_opens_the_page_gets_no_change_at_all(client, world, ada_phone, gdms, factory):
    """Switched on, with a phone, and the worker turning: no row, no call to GDMS, no setting."""
    before = len(gdms.calls)
    with SystemSession() as s:
        assert service.run_due(s, factory) == 0
        assert [s.execute(select(func.count()).select_from(t)).scalar() for t in (ButtonLayout, ButtonSetting, PhoneButtons)] == [0, 0, 0]
    assert len(gdms.calls) == before and gdms.config_calls == []


# ---- who ----

def test_the_page_is_for_people_who_see_the_phone_system(client, world, published, on):
    for who, code in (("tech", 200), ("a-owner", 200), ("a-admin", 200), ("a-admin-s1", 200), ("a-user", 403), ("b-owner", 404), ("stranger", 404)):
        for tail in ("", "/phones", "/layouts/org"):
            assert client.get(url(world, tail), headers=auth(who)).status_code == code, (who, tail)
    assert client.get(url(world, org=world.b), headers=auth("b-owner")).json()["detail"]["code"] == "no_phone_system"


def test_what_the_page_is_told(client, world, ada_phone):
    two_sites(world)
    save(client, world, "org", {"2": {"kind": "watch", "person": "u-cleo-annex"}, "3": {"kind": "page", "group": "annex-page"}})
    got = client.get(url(world), headers=auth("a-admin")).json()
    assert [(x["scope"], x["ref"], x["number"], x["by"]) for x in got["layouts"]] == [("org", "", 1, "Tech")]
    assert [(p["name"], p["extension"], p["live"], p["private"], p["own"]) for p in got["people"]] == [("Ada Front", "100", True, False, 0), ("Ben Office", "101", True, False, 0),
                                                                                                    ("Cleo Annex", "150", True, False, 0)]
    assert [g["name"] for g in got["groups"]] == ["Annex", "Main office"] and got["elsewhere"] == {}
    assert got["can_edit_all"] is True and {s["name"]: s["can_edit"] for s in got["sites"]} == {"Main office": True, "Annex": True}
    assert (got["shapes"][0]["model"], got["shapes"][0]["used"], got["shapes"][1]["used"]) == ("GRP2612", True, False) and got["shapes"][0]["main"] == {"left": 2, "right": 2, "pages": 4, "paper": False}
    assert got["can"] == {"pickup": False, "intercom": False, "taken_over": False, "parks": 99, "label": 32} and got["own_buttons"] is False
    # Somebody who looks after one site sees that site's people, and what the layout for everybody does anyway.
    got = client.get(url(world), headers=auth("a-admin-s1")).json()
    assert [p["name"] for p in got["people"]] == ["Ada Front", "Ben Office"] and [g["key"] for g in got["groups"]] == ["everyone-main"] and got["can_edit_all"] is False
    assert got["elsewhere"] == {"u-cleo-annex": {"name": "Cleo Annex", "extension": "150"}, "annex-page": {"name": "Annex", "extension": "701"}}
    assert [s["name"] for s in got["sites"]] == ["Main office"]


def test_people_only_in_the_draft_and_an_extension_112_are_marked(client, world, published, on):
    edit(world, lambda d: d["users"].update({"u-new": {**d["users"][ADA], "name": "New Person", "extension": "152"}, "u-odd": {**d["users"][ADA], "name": "Odd One", "extension": "112"}}), draft_only=True)
    got = {p["key"]: p for p in client.get(url(world), headers=auth("tech")).json()["people"]}
    assert got["u-new"]["live"] is False and got["u-new"]["refused"] == "" and "Odd One has extension 112, and many phones take 112 for an emergency" in got["u-odd"]["refused"]


def test_a_phone_system_that_was_never_published_can_have_its_buttons_prepared(client, world, built, on):
    got = client.get(url(world), headers=auth("tech")).json()
    assert [(p["name"], p["live"]) for p in got["people"]] == [("Ada Front", False), ("Ben Office", False)] and client.get(url(world, "/phones"), headers=auth("tech")).json() == []
    assert save(client, world, "org", {"2": {"kind": "watch", "person": ADA}}).status_code == 200


def test_who_may_change_which_layout(client, world, published, on):
    two_sites(world)
    b = {"2": {"kind": "voicemail"}}
    cleo = "u-cleo-annex"
    for who, scope, ref, code in (
        ("a-admin-s1", "org", "", 403), ("a-admin-s1", "model", "GRP2612", 403), ("a-admin-s1", "site", world.a1, 200), ("a-admin-s1", "site", world.a2, 404), ("a-admin-s1", "person", ADA, 200),
        ("a-admin-s1", "person", cleo, 404), ("a-user", "org", "", 403), ("a-user", "person", ADA, 403), ("b-owner", "org", "", 404), ("b-owner", "person", ADA, 404),
        ("a-admin", "org", "", 200), ("a-admin", "model", "grp2612w", 200), ("a-admin", "model", "HT801", 404), ("a-admin", "site", world.b1, 404), ("a-admin", "site", "nowhere", 404),
        ("a-admin", "person", "u-nobody", 404), ("a-admin", "planet", "", 404), ("tech", "person", cleo, 200),
    ):
        assert save(client, world, scope, b, who, ref).status_code == code, (who, scope, ref)
    with SystemSession() as s:
        assert sorted((r.scope, r.ref) for r in s.execute(select(ButtonLayout)).scalars()) == sorted([("site", world.a1), ("person", ADA), ("org", ""), ("model", "GRP2612"), ("person", cleo)])
    assert layout(client, world, "person", cleo, "a-admin-s1").status_code == 404 and layout(client, world, "org", who="a-admin-s1").json()["number"] == 1
    assert actions().count("buttons.saved") == 5


def test_an_admin_of_one_site_who_is_a_user_everywhere_changes_only_their_site(client, fake, world, published, on):
    from tests.api.test_site_scope import _mixed
    two_sites(world)
    _mixed(fake, world)
    assert save(client, world, "site", {"2": {"kind": "voicemail"}}, "a-mixed", world.a1).status_code == 200
    assert save(client, world, "site", {"2": {"kind": "voicemail"}}, "a-mixed", world.a2).status_code == 404


def test_the_database_shows_and_takes_only_the_organizations_own(client, world, published, on):
    """Row-level security, without the routes: another organization sees nothing, and not even an owner changes or deletes a version."""
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    client.put(url(world, "/choices"), headers=auth("tech"), json={"own_buttons": True})
    for who, sees in (("a-owner", 1), ("tech", 1), ("b-owner", 0), ("a-user", 0), ("stranger", 0)):
        with as_person(world.pid(who)) as s:
            assert [len(s.execute(select(t)).scalars().all()) for t in (ButtonLayout, ButtonSetting)] == [sees, sees], who
    ps = ps_row(world)
    with as_person(world.pid("b-owner")) as s:
        s.add(ButtonLayout(tenant_id=ps.tenant_id, phone_system_id=ps.id, scope="site", ref="x", number=1, buttons={}))
        with pytest.raises(ProgrammingError, match="row-level security"):
            s.flush()
    for sql in ("update button_layout set buttons = '{}'", "delete from button_layout", "delete from button_setting", "delete from phone_buttons"):
        with as_person(world.pid("a-owner")) as s, pytest.raises(ProgrammingError, match="permission denied"):
            s.execute(text(sql))


# ---- layouts and their versions ----

def test_a_layout_is_kept_version_by_version_and_an_earlier_one_can_come_back(client, world, published, on):
    assert layout(client, world, "org").json() == {"scope": "org", "ref": "", "number": 0, "buttons": {}, "at": None, "by": "", "elsewhere": {}, "versions": []}
    first = save(client, world, "org", {"2": {"kind": "dial", "number": "(724) 555-0123"}})
    assert first.status_code == 200 and first.json()["buttons"] == {"2": {"kind": "dial", "number": "+17245550123"}} and first.json()["number"] == 1
    assert save(client, world, "org", {"2": {"kind": "dial", "number": "724-555-0123"}}, base=1).json()["number"] == 1          # the same thing: no new version
    assert save(client, world, "org", {"3": {"kind": "watch", "person": ADA}}, "a-admin", base=1).json()["number"] == 2
    r = save(client, world, "org", {}, "a-owner", base=1)                                                               # started from the first version
    assert r.status_code == 409 and r.json()["detail"]["code"] == "changed" and layout(client, world, "org").json()["number"] == 2
    r = client.post(url(world, "/layouts/org/restore"), headers=auth("tech"), json={"base": 2, "number": 1})
    assert r.json()["number"] == 3 and r.json()["buttons"] == first.json()["buttons"]
    got = layout(client, world, "org").json()
    assert [(v["number"], v["by"], v["note"]) for v in got["versions"]] == [(3, "Tech", "Version 1 again"), (2, "A Admin", ""), (1, "Tech", "")]
    assert client.post(url(world, "/layouts/org/restore"), headers=auth("tech"), json={"base": 3, "number": 9}).status_code == 404
    assert client.post(url(world, "/layouts/org/restore"), headers=auth("tech"), json={"base": 2, "number": 1}).status_code == 409
    assert actions() == ["buttons.saved"] * 3


def test_two_people_saving_at_the_same_moment(client, world, published, on, monkeypatch):
    """Both read version 0; the second one's insert meets the first one's row."""
    real = service.load

    def slow(db, ps):
        got = real(db, ps)
        with SystemSession() as s:
            s.add(ButtonLayout(tenant_id=ps.tenant_id, phone_system_id=ps.id, scope="org", ref="", number=1, buttons={"4": {"kind": "none"}}))
            s.commit()
        return got
    monkeypatch.setattr(service, "load", slow)
    r = save(client, world, "org", {"2": {"kind": "voicemail"}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "changed"


def test_what_is_wrong_is_said_button_by_button_and_nothing_is_saved(client, world, published, on):
    r = save(client, world, "org", {"2": {"kind": "dial", "number": "911"}, "3": {"kind": "watch", "person": "u-nobody"}, "4": {"kind": "voicemail", "label": "9-1-1"}, "5": {"kind": "voicemail"}})
    got = r.json()["detail"]
    assert r.status_code == 422 and got["code"] == "buttons" and got["detail"] == rules.NOT_ON_A_BUTTON
    assert [(p["place"], p["field"], p["code"]) for p in got["problems"]] == [("2", "number", "emergency"), ("3", "person", "unknown"), ("4", "label", "emergency_label")]
    r = save(client, world, "org", {"2": {"kind": "explode", "x": "secret"}, "3": {"kind": "park"}})
    assert r.status_code == 422 and [(p["place"], p["code"]) for p in r.json()["detail"]["problems"]] == [("2", "incomplete"), ("3", "incomplete")] and "secret" not in r.text
    r = save(client, world, "org", {"2": {"kind": "voicemail", "label": "a<b"}})
    assert r.json()["detail"]["problems"] == [{"place": "2", "field": "label", "code": "bad_label", "message": "A label can't have <, > or % in it, and is at most 32 letters long."}]
    assert save(client, world, "model", {"17": {"kind": "voicemail"}}, ref="GRP2612").json()["detail"]["detail"] == "A GRP2612 has no button 17."
    assert layout(client, world, "org").json()["number"] == 0


def test_somebody_at_another_site_can_be_kept_but_not_chosen(client, world, published, on):
    two_sites(world)
    cleo = {"kind": "watch", "person": "u-cleo-annex"}
    assert save(client, world, "site", {"2": cleo}, "a-admin-s1", world.a1).status_code == 422
    assert save(client, world, "site", {"2": cleo}, "tech", world.a1).status_code == 200
    r = save(client, world, "site", {"3": cleo, "4": {"kind": "watch", "person": BEN}}, "a-admin-s1", world.a1, base=1)
    assert r.status_code == 200 and layout(client, world, "site", world.a1, "a-admin-s1").json()["elsewhere"] == {"u-cleo-annex": {"name": "Cleo Annex", "extension": "150"}}


def test_somebody_who_left_is_shown_without_a_name(client, world, published, on):
    edit(world, lambda d: d["users"].update({"u-gone": {**d["users"][ADA], "name": "Gone", "extension": "153"}}))
    save(client, world, "org", {"2": {"kind": "watch", "person": "u-gone"}})
    edit(world, lambda d: d["users"].pop("u-gone"))
    assert client.get(url(world), headers=auth("tech")).json()["elsewhere"] == {"u-gone": {"name": "", "extension": ""}}


# ---- copying ----

def copy_to(client, world, person, *to, who="tech"):
    return client.post(url(world, "/copy"), headers=auth(who), json={"person": person, "to": list(to)})


def test_one_persons_buttons_for_others(client, world, published, on):
    two_sites(world)
    cleo = "u-cleo-annex"
    mine = {"2": {"kind": "watch", "person": BEN}, "3": {"kind": "park", "slot": 1}}
    save(client, world, "person", mine, ref=ADA)
    save(client, world, "person", {"7": {"kind": "voicemail"}}, ref=BEN)
    assert copy_to(client, world, ADA, BEN, cleo, BEN, ADA).json() == {"copied": 2}
    assert [layout(client, world, "person", x).json()["buttons"] for x in (BEN, cleo)] == [mine, mine]
    assert layout(client, world, "person", BEN).json()["versions"][0]["note"] == "Copied from Ada Front"
    assert copy_to(client, world, ADA, BEN).json() == {"copied": 0}                                      # already the same
    for who, person, to, code in (("a-admin-s1", ADA, cleo, 404), ("a-admin-s1", cleo, ADA, 404), ("a-user", ADA, BEN, 403), ("b-owner", ADA, BEN, 404), ("tech", ADA, "u-nobody", 404)):
        assert copy_to(client, world, person, to, who=who).status_code == code, (who, person, to)
    assert client.post(url(world, "/copy"), headers=auth("tech"), json={"person": ADA, "to": []}).status_code == 422


def test_a_copy_is_all_or_none(client, world, published, on):
    save(client, world, "person", {"2": {"kind": "voicemail"}}, ref=ADA)
    assert copy_to(client, world, ADA, BEN, "u-nobody").status_code == 404 and layout(client, world, "person", BEN).json()["number"] == 0


# ---- the organization's two choices ----

def test_the_two_choices_are_the_whole_organizations(client, world, published, on):
    def put(who="a-admin", **body):
        return client.put(url(world, "/choices"), headers=auth(who), json=body)
    assert [put(w, own_buttons=True).status_code for w in ("a-admin-s1", "a-user", "b-owner")] == [403, 403, 404]
    assert put(own_buttons=True).json() == {"own_buttons": True, "private_people": []}
    assert put(private_people=[BEN, BEN]).json() == {"own_buttons": True, "private_people": [BEN]}
    r = save(client, world, "org", {"2": {"kind": "watch", "person": BEN}})
    assert r.status_code == 422 and "Ben Office" in r.json()["detail"]["detail"]
    assert put(private_people=["u-nobody"]).status_code == 422 and put(everything=True).status_code == 422
    assert {p["key"]: p["private"] for p in client.get(url(world), headers=auth("tech")).json()["people"]} == {ADA: False, BEN: True}
    edit(world, lambda d: (d["users"].pop(BEN), d["groups"]["everyone"]["members"].remove(BEN)))
    assert put(private_people=[BEN]).json()["private_people"] == []                                      # somebody who left drops off the list


# ---- putting them on phones ----

def test_a_phone_never_gets_what_nobody_confirmed(client, world, ada_phone, gdms, factory):
    save(client, world, "org", {"2": {"kind": "park", "slot": 1}})
    p = phones(client, world)[ada_phone]
    assert (p["state"], p["known"], p["differs"], p["offer"], p["refused"], p["can_put"]) == ("", False, True, True, None, True) and "doesn't know" in p["words"]
    with SystemSession() as s:
        assert service.run_due(s, factory) == 0
    assert gdms.config_calls == []                                                                       # saving is not sending
    r = put_on(client, world, ask(client, world, ada_phone, replace=False))
    assert r.status_code == 202 and r.json()["phones"] == [{"id": ada_phone, "ok": False, "code": "confirm", "detail": r.json()["phones"][0]["detail"]}] and gdms.config_calls == []
    r = put_on(client, world, {"id": ada_phone, "digest": "0" * 64, "replace": True})
    assert r.json()["phones"][0]["code"] == "changed" and gdms.config_calls == []
    r = put_on(client, world, ask(client, world, ada_phone))
    assert r.json()["phones"] == [{"id": ada_phone, "ok": True, "code": "", "detail": "Waiting to be sent."}] and len(gdms.config_calls) == 1
    assert gdms.settings(MAC)["P1468"] == "park+*5901"
    with SystemSession() as s:
        entry = s.execute(select(AuditLog).where(AuditLog.action == "buttons.put_on")).scalar_one()
        assert entry.detail["replaced_unknown"] is True and entry.detail["buttons"] == 2


def test_only_somebodys_yes_for_a_phone_ever_reaches_it(client, world, ada_phone, gdms, factory, connect, monkeypatch):
    """Everything else there is to do, one after the other, with the worker turning each time: the page, every layout, a copy, an earlier version, the choices, a publish, another
    phone. Not one setting is sent, and nothing looks at a phone."""
    from app import worker
    base = f"/tenants/{world.a}"

    def nothing(what):
        worker.engine_jobs({}, 0.0, connect)
        with SystemSession() as s:
            assert s.execute(select(func.count()).select_from(PhoneButtons)).scalar() == 0, what
        assert gdms.config_calls == [], what
    monkeypatch.setattr(service, "default_writer", lambda *_a: pytest.fail("somebody looked at a phone"))
    monkeypatch.setattr(worker.enroll, "run_due", lambda db, connect: None)
    monkeypatch.setattr(worker.enroll, "refresh_status", lambda db, connect: None)
    for tail in ("", "/phones", f"/phones/{ada_phone}", "/layouts/org"):
        assert client.get(url(world, tail), headers=auth("tech")).status_code == 200
    nothing("the page")
    for scope, ref in (("org", ""), ("site", world.a1), ("model", "GRP2612"), ("person", ADA)):
        assert save(client, world, scope, {"2": {"kind": "watch", "person": BEN}, "3": {"kind": "voicemail"}}, ref=ref).status_code == 200
        nothing(scope)
    assert client.post(url(world, "/copy"), headers=auth("tech"), json={"person": ADA, "to": [BEN]}).json() == {"copied": 1}
    save(client, world, "org", {}, base=1)
    assert client.post(url(world, "/layouts/org/restore"), headers=auth("tech"), json={"base": 2, "number": 1}).status_code == 200
    assert client.put(url(world, "/choices"), headers=auth("tech"), json={"own_buttons": True, "private_people": [BEN]}).status_code == 200
    nothing("a copy, an earlier version, the choices")
    draft = client.get(f"{base}/phone-system", headers=auth("tech")).json()["draft"]
    draft["users"][BEN]["name"] = "Benjamin Office"
    assert client.put(f"{base}/phone-system/draft", headers=auth("tech"), json={"document": draft}).status_code == 200
    assert client.post(f"{base}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    nothing("a publish")
    assert add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user=BEN).status_code in (200, 201, 202)
    nothing("another phone")


def test_a_phone_in_anothers_place_is_a_phone_nobody_knows(client, world, ada_phone, gdms, factory, connect):
    """What PhotonVox knows is of one phone, never of a person, a place or a model: the same person's next phone, and the same phone added again, are asked about anew."""
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    put_on(client, world, ask(client, world, ada_phone))
    with SystemSession() as s:
        s.execute(text("update phone_buttons set next_try_at = now()"))
        s.commit()
        service.run_due(s, factory)
        assert s.get(PhoneButtons, uuid.UUID(ada_phone)).state == "done"
        s.execute(text("update phone set state = 'removed'"))
        s.commit()
    gdms.devices.clear()
    for mac, sn in ((MAC, SN), (MAC2, SN2)):
        gdms.models[mac.replace(":", "").upper()] = "GRP2612"
        pid = add(client, f"/tenants/{world.a}", mac=mac, sn=sn, site=world.a1, kind="user", user=ADA).json()["id"]
        gdms.power_on(mac)
        due(factory, connect)
        got = phones(client, world)[pid]
        assert (got["known"], got["state"], got["offer"]) == (False, "", True)
        assert put_on(client, world, ask(client, world, pid, replace=False)).json()["phones"][0]["code"] == "confirm" and len(gdms.config_calls) == 1


def test_what_a_phone_would_get_can_be_looked_at_first(client, world, ada_phone):
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}, "3": {"kind": "dial", "number": "+442079460000"}, "20": {"kind": "voicemail"}})
    save(client, world, "person", {"4": {"kind": "voicemail", "label": "My messages"}}, ref=ADA)
    got = client.get(url(world, f"/phones/{ada_phone}"), headers=auth("a-admin-s1")).json()
    assert [(k["place"], k["kind"], k["value"], k["label"], k["scope"]) for k in got["keys"][:5]] == [
        ("1", "line", "", "", ""), ("2", "watch", "101", "Ben Office", "org"), ("3", "dial", "011442079460000", "+442079460000", "org"), ("4", "voicemail", "*97", "My messages", "person"), ("5", "none", "", "", "")]
    assert len(got["keys"]) == 16 and got["shape"]["model"] == "GRP2612" and [(p["place"], p["code"]) for p in got["problems"]] == [("3", "blocked"), ("20", "no_room")]
    assert got["user"]["name"] == "Ada Front" and got["online"] is True and "keys" not in phones(client, world)[ada_phone]
    for who, code in (("a-user", 403), ("b-owner", 404)):
        assert client.get(url(world, f"/phones/{ada_phone}"), headers=auth(who)).status_code == code
    assert client.get(url(world, f"/phones/{uuid.uuid4()}"), headers=auth("tech")).status_code == 404


def test_only_people_who_control_phones_at_the_phones_site_put_buttons_on_it(client, world, ada_phone, gdms):
    two_sites(world)
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    asked = ask(client, world, ada_phone)
    assert [put_on(client, world, asked, who=w).status_code for w in ("a-user", "b-owner", "stranger")] == [403, 404, 404]
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(ada_phone)).site_id = uuid.UUID(world.a2)
        s.commit()
    assert put_on(client, world, asked, who="a-admin-s1").json()["phones"][0]["code"] == "no_phone" and ada_phone not in phones(client, world, "a-admin-s1")
    assert client.post(url(world, f"/phones/{ada_phone}/take-back"), headers=auth("a-admin-s1")).status_code == 404 and gdms.config_calls == []


def test_each_phone_is_its_own_yes_and_one_refused_holds_up_no_other(client, world, ada_phone, gdms, factory, connect):
    ben = add(client, f"/tenants/{world.a}", mac=MAC2, sn=SN2, site=world.a1, kind="user", user=BEN).json()["id"]
    gdms.power_on(MAC2)
    due(factory, connect)
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    gone = str(uuid.uuid4())
    r = put_on(client, world, ask(client, world, ada_phone, replace=False), ask(client, world, ben), {"id": gone, "digest": "x", "replace": True}).json()["phones"]
    assert [(x["id"], x["ok"], x["code"]) for x in r] == [(ada_phone, False, "confirm"), (ben, True, ""), (gone, False, "no_phone")]
    assert [c["mac"] for c in gdms.config_calls] == [MAC2]


@pytest.mark.parametrize("change, code", [
    ({"adopted": True}, "adopted"), ({"adopted": True, "model": "HT801"}, "safety"), ({"state": "enrolling"}, "not_ready"), ({"state": "removing"}, "not_ready"), ({"user_key": None}, "no_user"),
    ({"user_key": "u-left"}, "no_line"), ({"model": "GRP2601"}, "unknown_model"), ({"model": "", "gdms": {}}, "unknown_model"), ({"model": "GSC3516"}, "unknown_model")])
def test_phones_that_get_no_buttons_say_why(client, world, ada_phone, gdms, change, code):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada_phone))
        for k, v in change.items():
            setattr(p, k, v)
        s.commit()
    got = phones(client, world)[ada_phone]
    assert got["refused"]["code"] == code and got["refused"]["detail"].endswith(".") and got["digest"] == "" and got["offer"] is False
    assert put_on(client, world, {"id": ada_phone, "digest": "", "replace": True}).json()["phones"][0]["code"] == code and gdms.config_calls == []


def test_without_a_connection_to_gdms_the_buttons_can_be_looked_at_but_not_put_on(client, world, ada_phone, gdms):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    with SystemSession() as s:
        s.execute(GdmsConnection.__table__.delete())
        s.commit()
    got = client.get(url(world, f"/phones/{ada_phone}"), headers=auth("tech")).json()
    assert got["refused"]["code"] == "not_connected" and len(got["keys"]) == 16
    assert put_on(client, world, {"id": ada_phone, "digest": got["digest"], "replace": True}).json()["phones"][0]["code"] == "not_connected"


def test_there_is_nothing_to_put_on_while_nobody_set_a_button(client, world, ada_phone, gdms):
    """An empty layout would wipe a phone: not even somebody who confirms it can."""
    assert phones(client, world)[ada_phone]["offer"] is False
    assert put_on(client, world, ask(client, world, ada_phone)).json()["phones"][0]["code"] == "nothing" and gdms.config_calls == []


def test_a_new_extension_or_name_shows_as_a_difference_and_is_not_sent_by_itself(client, world, ada_phone, gdms, factory):
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}})
    put_on(client, world, ask(client, world, ada_phone))
    assert phones(client, world)[ada_phone]["differs"] is False
    edit(world, lambda d: d["users"][BEN].update({"extension": "119"}))
    assert phones(client, world)[ada_phone]["differs"] is True
    with SystemSession() as s:
        s.execute(text("update phone_buttons set next_try_at = now()"))
        s.commit()
        service.run_due(s, factory)
    assert len(gdms.config_calls) == 1 and gdms.settings(MAC)["P1468"] == "101"


def test_waiting_buttons_can_be_taken_back(client, world, ada_phone, gdms):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    assert client.post(url(world, f"/phones/{ada_phone}/take-back"), headers=auth("tech")).status_code == 409
    gdms.power_off(MAC)
    put_on(client, world, ask(client, world, ada_phone))
    got = phones(client, world)[ada_phone]
    assert (got["state"], got["why"]) == ("waiting", "offline") and "offline" in got["words"]
    r = client.post(url(world, f"/phones/{ada_phone}/take-back"), headers=auth("a-admin-s1"))
    assert r.status_code == 200 and (r.json()["state"], r.json()["differs"], r.json()["known"]) == ("stopped", True, False) and gdms.config_calls == []
    assert actions()[-1] == "buttons.taken_back"


# ---- a person's own ----

def link(world, sub, key):
    with SystemSession() as s:
        s.merge(PhoneUserLink(phone_system_id=ps_row(world).id, user_key=key, tenant_id=uuid.UUID(world.a), person_id=world.pid(sub)))
        s.commit()


def mine(client, world, who="a-user"):
    return client.get(f"/tenants/{world.a}/me/buttons", headers=auth(who))


def save_mine(client, world, buttons, key=ADA, who="a-user", base=0):
    return client.put(f"/tenants/{world.a}/me/buttons/{key}", headers=auth(who), json={"base": base, "buttons": buttons})


def test_a_person_changes_their_own_buttons_only_where_the_admin_allows_it(client, world, ada_phone, gdms):
    link(world, "a-user", ADA)
    b = {"2": {"kind": "watch", "person": BEN}}
    assert mine(client, world).json() == {"allowed": False, "lines": []}                                 # off by default
    assert (save_mine(client, world, b).status_code, save_mine(client, world, b).json()["detail"]["code"]) == (403, "not_allowed")
    client.put(url(world, "/choices"), headers=auth("a-admin"), json={"own_buttons": True})
    save(client, world, "org", {"3": {"kind": "park", "slot": 1}})
    got = mine(client, world).json()
    (line,) = got["lines"]
    assert got["allowed"] and (line["person"], line["name"], line["extension"], line["number"], line["buttons"]) == (ADA, "Ada Front", "100", 0, {})
    assert [(x["scope"], x["buttons"], x["by"]) for x in line["above"]] == [("org", {"3": {"kind": "park", "slot": 1}}, "")] and [p["id"] for p in line["phones"]] == [ada_phone]
    assert [p["name"] for p in got["people"]] == ["Ada Front", "Ben Office"] and "own" not in got["people"][0] and got["shapes"][0]["model"] == "GRP2612"
    assert save_mine(client, world, b).json()["number"] == 1
    assert layout(client, world, "person", ADA).json()["versions"][0]["by"] == "A User"                  # the admin sees who it was
    digest = mine(client, world).json()["lines"][0]["phones"][0]["digest"]
    go = f"/tenants/{world.a}/me/buttons/{ADA}/phones"
    assert client.post(go, headers=auth("a-user"), json={"phones": [{"id": ada_phone, "digest": digest}]}).json()["phones"][0]["code"] == "confirm"
    assert client.post(go, headers=auth("a-user"), json={"phones": [{"id": ada_phone, "digest": digest, "replace": True}]}).json()["phones"][0]["ok"] is True
    assert (gdms.settings(MAC)["P1468"], gdms.settings(MAC)["P1470"]) == ("101", "park+*5901")
    client.put(url(world, "/choices"), headers=auth("a-admin"), json={"own_buttons": False})
    assert client.post(go, headers=auth("a-user"), json={"phones": [{"id": ada_phone, "digest": digest, "replace": True}]}).status_code == 403 and mine(client, world).json()["allowed"] is False


def test_nobody_reaches_another_persons_buttons_or_phone(client, world, ada_phone, gdms, factory, connect):
    two_sites(world)
    client.put(url(world, "/choices"), headers=auth("a-admin"), json={"own_buttons": True})
    link(world, "a-user", BEN)
    link(world, "a-user-s2", ADA)                    # their access covers only the annex; Ada's line is at the main office
    b = {"2": {"kind": "voicemail"}}
    for who, key, code in (("a-user", ADA, 404), ("a-user-s2", ADA, 404), ("a-owner", ADA, 404), ("tech", ADA, 404), ("b-owner", ADA, 404), ("stranger", ADA, 404), ("a-user", "u-nobody", 404), ("a-user", BEN, 200)):
        assert save_mine(client, world, b, key, who).status_code == code, (who, key)
    assert mine(client, world, "a-user-s2").json() == {"allowed": False, "lines": []} and mine(client, world, "tech").json()["lines"] == []
    r = client.post(f"/tenants/{world.a}/me/buttons/{BEN}/phones", headers=auth("a-user"), json={"phones": [{"id": ada_phone, "digest": "x", "replace": True}]})
    assert r.status_code == 404 and gdms.config_calls == []
    # Somebody at another site isn't theirs to choose, and 911 is nobody's.
    assert save_mine(client, world, {"2": {"kind": "watch", "person": "u-cleo-annex"}}, BEN, base=1).status_code == 200             # their access covers every site
    assert save_mine(client, world, {"2": {"kind": "dial", "number": "911"}}, BEN, base=2).json()["detail"]["problems"][0]["code"] == "emergency"
    assert save_mine(client, world, {}, BEN, base=0).status_code == 409


def test_an_organization_without_a_phone_system_has_none_to_change(client, world, on):
    assert mine(client, world).json() == {"allowed": False, "lines": []}
    link_free = client.get(url(world), headers=auth("a-owner"))
    assert link_free.status_code == 404 and link_free.json()["detail"]["code"] == "no_phone_system"


def test_a_suspended_organization_changes_nothing(client, fake, world, ada_phone):
    from app.models import Tenant
    with SystemSession() as s:
        s.get(Tenant, uuid.UUID(world.a)).status = "suspended"
        s.commit()
    assert save(client, world, "org", {"2": {"kind": "voicemail"}}, "a-owner").status_code == 403 and client.get(url(world), headers=auth("a-owner")).status_code == 200


def test_no_answer_names_a_password_or_an_address(client, world, ada_phone):
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}})
    everything = json.dumps([client.get(url(world, t), headers=auth("tech")).json() for t in ("", "/phones", f"/phones/{ada_phone}", "/layouts/org")])
    assert "203.0.113.7" not in everything and "password" not in everything.lower() and "gdms" not in everything.lower()
