"""The Users page's own flow (docs/DEV.md, BUILD-LOG 2026-12-13 "Add, edit and remove one user"): what the draft holds that is not on the phones yet
(`unpublished` in the phone system's summary) and taking one user out of the draft (`GET`/`DELETE /phone-system/users/{key}`), with the rules of
app/phones/rules.py: never a user a phone is on, an extension that was there before PhotonVox, a safety line, a user the draft still names, or a published
user whose voicemail box holds messages. Every route answers only for people who may build at the user's site, in their own organization."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app.db import SystemSession
from app.models import AuditLog, Phone, PhoneSystem
from app.routes import platform
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, run      # noqa: F401 - fixtures


@pytest.fixture()
def through(client, connect):
    """The routes reach the engine (a published user's voicemail box) through the test's fake one."""
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    yield
    client.app.dependency_overrides.pop(platform.get_connect, None)


def summary(client, base, who="tech"):
    return client.get(f"{base}/phone-system", headers=auth(who)).json()


def add(client, base, key, name, ext, site, who="tech", **more):
    d = summary(client, base)["draft"]
    d["users"][key] = {"name": name, "extension": ext, "site": site, **more}
    r = client.put(f"{base}/phone-system/draft", headers=auth(who), json={"document": d})
    assert r.status_code == 200, r.text
    return r.json()


def check(client, base, key, who="tech"):
    return client.get(f"{base}/phone-system/users/{key}/removal", headers=auth(who))


def remove(client, base, key, who="tech"):
    return client.delete(f"{base}/phone-system/users/{key}", headers=auth(who))


def publish(client, base, connect, who="tech"):
    assert client.post(f"{base}/phone-system/publish", headers=auth(who)).status_code == 202
    assert run(connect) == 1


# ---- what is not on the phones yet ----

def test_the_summary_says_what_the_draft_holds_that_the_phones_do_not(client, world, built, connect):
    first = summary(client, built)["unpublished"]
    assert first == {"changed": True, "users": ["u-ada-front", "u-ben-office"], "added": ["u-ada-front", "u-ben-office"], "removed": []}       # nothing is published: all of it is new
    publish(client, built, connect)
    assert summary(client, built)["unpublished"] == {"changed": False, "users": [], "added": [], "removed": []}
    got = add(client, built, "u-cy", "Cy New", "120", world.a1)
    assert got["unpublished"] == {"changed": True, "users": ["u-cy"], "added": ["u-cy"], "removed": []}
    d = got["draft"]
    d["users"]["u-ada-front"]["name"] = "Ada F"
    got = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).json()["unpublished"]
    assert (got["users"], got["added"]) == (["u-ada-front", "u-cy"], ["u-cy"])


def test_a_version_waiting_to_be_published_is_still_not_on_the_phones(client, world, built, connect):
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202
    assert summary(client, built)["unpublished"]["changed"] is True            # queued, not running
    assert run(connect) == 1
    assert summary(client, built)["unpublished"]["changed"] is False


def test_an_empty_draft_that_was_never_published_has_nothing_to_publish(client, world, built):
    d = {"version": 1}
    r = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d})
    assert r.json()["unpublished"] == {"changed": False, "users": [], "added": [], "removed": []}


def test_a_user_taken_out_is_still_on_the_phones_until_the_next_publish(client, world, built, connect, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    got = remove(client, built, "u-cy")
    assert got.status_code == 200 and "u-cy" not in got.json()["draft"]["users"]
    assert got.json()["unpublished"] == {"changed": True, "users": [], "added": [], "removed": [{"key": "u-cy", "name": "Cy New", "extension": "120"}]}
    publish(client, built, connect)
    assert summary(client, built)["unpublished"]["changed"] is False


# ---- removing one user ----

def test_a_user_added_and_not_published_is_removed_with_nothing_else_changed(client, world, built):
    before = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    assert check(client, built, "u-cy").json() == {"ok": True, "code": "", "reason": ""}
    got = remove(client, built, "u-cy")
    assert got.status_code == 200
    expected = {**before, "users": {k: v for k, v in before["users"].items() if k != "u-cy"}}
    assert got.json()["draft"] == expected
    assert summary(client, built)["draft"] == expected
    with SystemSession() as s:
        entry = s.execute(select(AuditLog).where(AuditLog.action == "phone_system.user_removed")).scalar_one()
        assert entry.detail["user"] == "u-cy" and entry.detail["extension"] == "120"
    assert remove(client, built, "u-cy").status_code == 404                  # gone


def test_a_user_the_draft_still_names_is_refused_naming_where(client, world, built):
    c = check(client, built, "u-ada-front").json()
    assert c["ok"] is False and c["code"] == "user_in_use" and "the ring group “everyone”" in c["reason"]
    before = summary(client, built)["draft"]
    r = remove(client, built, "u-ada-front")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_in_use" and "the ring group “everyone”" in r.json()["detail"]["detail"]
    assert summary(client, built)["draft"] == before                         # nothing changed


def test_every_place_that_names_a_user_is_found_and_said_once(client, world, built):
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["second"] = {"members": ["u-cy", "u-ada-front"], "then": {"user": "u-cy"}}
    d["menus"] = {"main": {"greeting": "Hello", "options": {"1": {"user": "u-cy"}, "2": {"voicemail": "u-cy"}}, "timeout": {"user": "u-cy"}}}
    d["numbers"]["+17245550111"] = {"site": world.a1, "open": {"user": "u-cy"}}
    d["pages"] = {"all": {"name": "All", "site": world.a1, "extension": "300", "members": ["u-cy"]}}
    d["doors"] = {"front": {"name": "Front", "site": world.a1, "extension": "310", "open": {"user": "u-cy"}}}
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    reason = check(client, built, "u-cy").json()["reason"]
    for where in ("the ring group “second”", "the menu “main”", "the number “+17245550111”", "the paging group “all”", "the door station “front”"):
        assert where in reason
    assert reason.count("the ring group “second”") == 1


def test_a_problem_the_draft_already_had_does_not_hold_a_user(client, world, built):
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["sites"][world.a1]["emergency_location"] = "floor-2"                   # an unvalidated address: not about Cy
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert check(client, built, "u-cy").json()["ok"] is True
    assert remove(client, built, "u-cy").status_code == 200


def phone_on(world, base, key, model="GRP2602", state="ready", adopted=False):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
        n = s.execute(text("select count(*) from phone")).scalar()
        s.add(Phone(tenant_id=ps.tenant_id, site_id=uuid.UUID(world.a1), phone_system_id=ps.id, mac=f"000B82{n:06d}", serial="20EYZK0JA0ED16CF", model=model,
                    user_key=key, state=state, adopted=adopted))
        s.commit()


def test_a_user_with_a_phone_is_refused_until_the_phone_is_removed(client, world, built):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    phone_on(world, built, "u-cy")
    c = check(client, built, "u-cy").json()
    assert c["code"] == "user_has_phone" and "Remove the phone first" in c["reason"]
    assert remove(client, built, "u-cy").status_code == 409
    with SystemSession() as s:
        s.execute(text("update phone set state = 'removed'"))
        s.commit()
    assert remove(client, built, "u-cy").status_code == 200                  # a removed phone no longer holds them


def test_an_adopted_phone_holds_its_user_too(client, world, built):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    phone_on(world, built, "u-cy", adopted=True)
    assert remove(client, built, "u-cy").json()["detail"]["code"] == "user_has_phone"


def test_a_safety_line_is_never_removed_here(client, world, built):
    add(client, built, "u-elevator", "Elevator", "700", world.a1)
    assert check(client, built, "u-elevator").json()["code"] == "safety_user"              # named for what it is
    add(client, built, "u-fax", "Back Office", "701", world.a1)
    phone_on(world, built, "u-fax", model="HT801")                                        # an analog adapter: a safety line whatever the name
    r = remove(client, built, "u-fax")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "safety_user"
    assert "u-fax" in summary(client, built)["draft"]["users"]


def test_a_published_user_whose_box_holds_messages_is_refused_and_one_it_cannot_read_is_not(client, world, built, connect, eng, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    assert check(client, built, "u-cy").json()["ok"] is True                  # the test engine has no table of messages: not readable, so not a reason
    with eng.begin() as c:
        c.execute(text("create table if not exists v_voicemail_messages (voicemail_message_uuid uuid, voicemail_uuid uuid)"))
        c.execute(text("insert into v_voicemail_messages select gen_random_uuid(), voicemail_uuid from v_voicemails where voicemail_id = '120'"))
    r = remove(client, built, "u-cy")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "voicemail_not_empty" and "1 message" in r.json()["detail"]["detail"]
    with eng.begin() as c:
        c.execute(text("delete from v_voicemail_messages"))
    assert remove(client, built, "u-cy").status_code == 200
    with eng.begin() as c:
        c.execute(text("drop table v_voicemail_messages"))


def test_who_may_ask_and_remove(client, world, built):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    add(client, built, "u-dee", "Dee Annex", "230", world.a2)
    for who, code in (("a-user", 403), ("a-user-s2", 403)):                   # people who may not build
        assert check(client, built, "u-cy", who).status_code == code and remove(client, built, "u-cy", who).status_code == code
    assert check(client, built, "u-cy", "b-owner").status_code == 404 and remove(client, built, "u-cy", "b-owner").status_code == 404     # another organization
    assert check(client, built, "u-cy", "stranger").status_code == 404 and remove(client, built, "u-cy", "stranger").status_code == 404
    # an admin of the main site only: their site's user yes, the Annex's user reads as not there (a site they cannot build at)
    assert check(client, built, "u-dee", "a-admin-s1").status_code == 404 and remove(client, built, "u-dee", "a-admin-s1").status_code == 404
    assert "u-dee" in summary(client, built)["draft"]["users"]
    assert remove(client, built, "u-cy", "a-admin-s1").status_code == 200
    assert remove(client, built, "u-dee", "a-owner").status_code == 200
    assert check(client, built, "u-nobody").status_code == 404


def test_another_organizations_user_is_never_reached_by_key(client, world, built):
    """Birch Co has a phone system of its own with a user of the same key: each route answers for the organization in its address only."""
    assert client.post(f"/tenants/{world.b}/phone-system", headers=auth("b-owner")).status_code == 201
    b = f"/tenants/{world.b}"
    d = {"version": 1, "users": {"u-ada-front": {"name": "Bo", "extension": "100", "site": world.b1}}}
    assert client.put(f"{b}/phone-system/draft", headers=auth("b-owner"), json={"document": d}).status_code == 200
    assert remove(client, b, "u-ada-front", "a-owner").status_code == 404           # Cedar's owner at Birch's address: no access at all
    assert remove(client, built, "u-ada-front", "b-owner").status_code == 404
    assert summary(client, b, "b-owner")["draft"]["users"]["u-ada-front"]["name"] == "Bo"
    assert summary(client, built)["draft"]["users"]["u-ada-front"]["name"] == "Ada Front"


def test_without_a_phone_system_there_is_no_user_to_remove(client, world, built):
    r = client.delete(f"/tenants/{world.b}/phone-system/users/x", headers=auth("b-owner"))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_phone_system"
