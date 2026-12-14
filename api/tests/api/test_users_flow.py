"""The Users page's own flow (docs/DEV.md, BUILD-LOG 2026-12-13 "Add, edit and remove one user"): what the draft holds that is not on the phones yet
(`unpublished` in the phone system's summary) and taking one user out of the draft (`GET`/`DELETE /phone-system/users/{key}`), with the rules of
app/phones/rules.py: never a user a phone is on, an extension that was there before PhotonVox, a safety line, a user the draft still names, or a published
user whose voicemail box holds messages. Every route answers only for people who may build at the user's site, in their own organization."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app.db import SystemSession
from app.engine import service
from app.models import AuditLog, Phone, PhoneSystem, PhoneSystemVersion
from app.routes import platform
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, _set_protections, agent, built, connect, eng, run      # noqa: F401 - fixtures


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
    assert first["users"] == ["u-ada-front", "u-ben-office"] and first["added"] == ["u-ada-front", "u-ben-office"] and first["removed"] == []       # nothing is published: all of it is new
    assert first["changed"] is True and "groups" in first["other"] and "numbers" in first["other"] and "users" not in first["other"]
    publish(client, built, connect)
    assert summary(client, built)["unpublished"] == {"changed": False, "other": [], "users": [], "added": [], "removed": []}
    got = add(client, built, "u-cy", "Cy New", "120", world.a1)
    assert got["unpublished"] == {"changed": True, "other": [], "users": ["u-cy"], "added": ["u-cy"], "removed": []}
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
    assert r.json()["unpublished"] == {"changed": False, "other": [], "users": [], "added": [], "removed": []}


def test_a_user_taken_out_is_still_on_the_phones_until_the_next_publish(client, world, built, connect, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    got = remove(client, built, "u-cy")
    assert got.status_code == 200 and "u-cy" not in got.json()["draft"]["users"]
    assert got.json()["unpublished"] == {"changed": True, "other": [], "users": [], "added": [], "removed": [{"key": "u-cy", "name": "Cy New", "extension": "120"}]}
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


def test_a_user_the_draft_still_names_is_refused_naming_where(client, world, built, connect, through):
    publish(client, built, connect)                                           # a published user stays named by the group: they must leave it first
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


def test_a_problem_the_draft_already_had_does_not_hold_a_user(client, world, built, connect, through):
    """The check is the compiler's own, of the draft without the user, minus what the draft already had: a stale reference to someone who is not there
    (saving a draft with problems is allowed) is not Cy's doing and does not hold Cy."""
    publish(client, built, connect)
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["everyone"]["members"].append("u-ghost")
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert [p["code"] for p in summary(client, built)["problems"]] == ["unknown_user"]          # the draft already has this one
    assert check(client, built, "u-cy").json() == {"ok": True, "code": "", "reason": ""}
    assert remove(client, built, "u-cy").status_code == 200
    again = check(client, built, "u-ada-front").json()          # but a reference the removal itself would leave is still found
    assert again["code"] == "user_in_use"


def test_a_problem_that_is_not_about_a_user_does_not_hold_one_either(client, world, built):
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


# ---- what a removal on this page leaves to the publish ----

def test_protections_are_never_a_customers_unpublished_change(client, world, built, connect):
    """Photon staff's protections (a takeover's) are in the draft and not the customer's to publish: they never make the page say something waits."""
    publish(client, built, connect)
    _set_protections(world, True)
    got = summary(client, built)["unpublished"]
    assert got["changed"] is False and got["other"] == []
    _set_protections(world, False)
    assert summary(client, built)["unpublished"]["changed"] is False


def test_the_other_parts_of_the_phone_system_that_wait_are_named(client, world, built, connect):
    """A publish sends the whole draft: the page says which parts besides users differ, so no one publishes someone's unfinished call flow unknowingly."""
    publish(client, built, connect)
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["everyone"]["members"].append("u-cy")
    got = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).json()["unpublished"]
    assert got["other"] == [] and got["added"] == ["u-cy"]                           # a new user's place in a ring group is their own change
    d["menus"] = {"main": {"greeting": "Hello", "options": {"1": {"user": "u-cy"}}}}
    d["groups"]["everyone"]["strategy"] = "sequence"
    got = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).json()["unpublished"]
    assert got["other"] == ["groups", "menus"] and got["users"] == ["u-cy"] and got["changed"] is True


def test_a_save_from_a_page_that_is_out_of_date_is_refused_and_one_that_is_current_is_not(client, world, built):
    """A page sends the draft it was shown; if the draft changed meanwhile (a removal, another admin) its copy would put the old one back."""
    a = summary(client, built)
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]            # someone else's change
    stale = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": a["draft"], "based_on": a["draft_updated_at"]})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "draft_changed" and "someone else" in stale.json()["detail"]["detail"]
    assert "u-cy" in summary(client, built)["draft"]["users"]                        # nothing was put back
    fresh = summary(client, built)
    d = fresh["draft"]
    d["users"]["u-cy"]["name"] = "Cy N"
    ok = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d, "based_on": fresh["draft_updated_at"]})
    assert ok.status_code == 200 and ok.json()["draft"]["users"]["u-cy"]["name"] == "Cy N"
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200      # without it: as before


def test_a_publish_that_names_the_draft_it_was_shown_is_refused_when_the_draft_changed_since(client, world, built, connect):
    """The Users page saves a user and publishes in one go: a change someone else saved between the two must not go to the phones unseen."""
    mine = add(client, built, "u-cy", "Cy New", "120", world.a1)
    add(client, built, "u-dee", "Dee Two", "121", world.a1)                      # someone else's change, after the page's save
    late = client.post(f"{built}/phone-system/publish", headers=auth("tech"), json={"based_on": mine["draft_updated_at"]})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "draft_changed" and "Nothing was published" in late.json()["detail"]["detail"]
    assert client.get(f"{built}/phone-system/versions", headers=auth("tech")).json() == []                  # nothing was queued
    fresh = summary(client, built)
    ok = client.post(f"{built}/phone-system/publish", headers=auth("tech"), json={"based_on": fresh["draft_updated_at"]})
    assert ok.status_code == 202 and run(connect) == 1
    assert {"u-cy", "u-dee"} <= set(summary(client, built)["draft"]["users"]) and summary(client, built)["unpublished"]["changed"] is False
    again = add(client, built, "u-eve", "Eve Three", "122", world.a1)
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech"), json={"based_on": None}).status_code == 202       # none named: as it always was
    assert again["unpublished"]["added"] == ["u-eve"]


def test_a_publish_naming_a_draft_is_for_people_who_may_build_in_their_own_organization(client, world, built):
    stamp = summary(client, built)["draft_updated_at"]
    body = {"based_on": stamp}
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-user"), json=body).status_code == 403            # not a builder
    assert client.post(f"{built}/phone-system/publish", headers=auth("b-owner"), json=body).status_code in (403, 404)      # another organization
    assert client.post(f"{built}/phone-system/publish", headers=auth("stranger"), json=body).status_code in (403, 404)
    assert client.get(f"{built}/phone-system/versions", headers=auth("tech")).json() == []
    limited = client.post(f"{built}/phone-system/publish", headers=auth("a-admin-s1"), json=body)           # limited to one site: the draft also holds the whole organization's parts
    assert limited.status_code == 403 and limited.json()["detail"]["code"] == "not_allowed_change"


def test_a_stale_page_cannot_bring_back_a_user_removed_elsewhere(client, world, built, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    page = summary(client, built)
    assert remove(client, built, "u-cy").status_code == 200
    r = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": page["draft"], "based_on": page["draft_updated_at"]})
    assert r.status_code == 409 and "u-cy" not in summary(client, built)["draft"]["users"]


def test_an_unpublished_user_is_taken_out_of_their_ring_groups_with_them(client, world, built, through):
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["everyone"]["members"].append("u-cy")
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert check(client, built, "u-cy").json()["ok"] is True                          # only in the draft: nothing on the phones names them
    got = remove(client, built, "u-cy").json()["draft"]
    assert "u-cy" not in got["users"] and got["groups"]["everyone"]["members"] == ["u-ada-front", "u-ben-office"]
    d = summary(client, built)["draft"]                                               # but a menu naming them still holds them
    d = add(client, built, "u-dee", "Dee Two", "121", world.a1)["draft"]
    d["menus"] = {"main": {"greeting": "Hi", "options": {"1": {"user": "u-dee"}}}}
    d["groups"]["everyone"]["members"].append("u-dee")
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert check(client, built, "u-dee").json()["code"] == "user_in_use"


def test_a_published_user_in_a_ring_group_still_has_to_leave_it_first(client, world, built, connect, through):
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["everyone"]["members"].append("u-cy")
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    publish(client, built, connect)
    c = check(client, built, "u-cy").json()
    assert c["code"] == "user_in_use" and "the ring group “everyone”" in c["reason"]


def test_a_person_who_may_not_change_ring_groups_is_told_so_before_the_button(client, world, built, through):
    """A site-limited admin may not change a ring group (the whole organization's): removing a new user who is in one is refused with the policy's sentence."""
    d = add(client, built, "u-cy", "Cy New", "120", world.a1)["draft"]
    d["groups"]["everyone"]["members"].append("u-cy")
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    c = check(client, built, "u-cy", "a-admin-s1").json()
    assert c["ok"] is False and c["code"] == "not_allowed_change" and "limited to some sites" in c["reason"]
    assert remove(client, built, "u-cy", "a-admin-s1").status_code == 403


def test_a_user_removed_from_the_draft_who_then_gets_a_phone_is_not_published_away(client, world, built, connect, through):
    """Remove only edits the draft; the extension is deleted at the next publish. A phone put on them in between (it is allowed to be offered: the user is
    still published) must stop that publish, whoever presses it: the request, and the worker when a version was already queued."""
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    assert remove(client, built, "u-cy").status_code == 200
    phone_on(world, built, "u-cy")
    r = client.post(f"{built}/phone-system/publish", headers=auth("tech"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_has_phone" and "Cy New has a phone" in r.json()["detail"]["detail"]
    with SystemSession() as s:
        assert s.execute(text("select count(*) from phone_system_version where state = 'queued'")).scalar() == 0
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
        queued = service.queue(s, ps, {k: v for k, v in ps.draft.items()}, None, "someone", "queued before the phone")     # already queued (as by the operator's tools)
        s.commit()
        number = queued.number
    assert run(connect) == 1
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == number)).scalar_one()
        assert v.state == "failed" and "Cy New has a phone" in v.error
    assert eng_has_extension(connect, "120")                                         # the extension is still on the engine


def eng_has_extension(connect, ext):
    eng, _agent = connect(None)
    with eng.connect() as c:
        return c.execute(text("select count(*) from v_extensions where extension = :e"), {"e": ext}).scalar() == 1


def test_a_phone_that_is_being_removed_does_not_hold_its_user(client, world, built, connect, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    assert remove(client, built, "u-cy").status_code == 200
    phone_on(world, built, "u-cy", state="removing")
    publish(client, built, connect)                                                  # the phone's removal with its user queues exactly this
    assert eng_has_extension(connect, "120") is False


def test_messages_that_arrive_after_remove_stop_the_publish_that_would_delete_the_box(client, world, built, connect, eng, through):
    add(client, built, "u-cy", "Cy New", "120", world.a1)
    publish(client, built, connect)
    assert remove(client, built, "u-cy").status_code == 200                           # empty when Remove was pressed
    with eng.begin() as c:
        c.execute(text("create table if not exists v_voicemail_messages (voicemail_message_uuid uuid, voicemail_uuid uuid)"))
        c.execute(text("insert into v_voicemail_messages select gen_random_uuid(), voicemail_uuid from v_voicemails where voicemail_id = '120'"))
    try:
        r = client.post(f"{built}/phone-system/publish", headers=auth("tech"))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "voicemail_not_empty"
        assert "still has 1 message." in r.json()["detail"]["detail"] and "adapter" not in r.json()["detail"]["detail"]
        with SystemSession() as s:
            ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
            number = service.queue(s, ps, dict(ps.draft), None, "someone", "").number
            s.commit()
        assert run(connect) == 1
        with SystemSession() as s:
            v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == number)).scalar_one()
            assert v.state == "failed" and "voicemail box still has 1 message" in v.error
        assert eng_has_extension(connect, "120")
        with eng.begin() as c:
            c.execute(text("delete from v_voicemail_messages"))
        publish(client, built, connect)                                              # emptied: it goes
        assert eng_has_extension(connect, "120") is False
    finally:
        with eng.begin() as c:
            c.execute(text("drop table if exists v_voicemail_messages"))
