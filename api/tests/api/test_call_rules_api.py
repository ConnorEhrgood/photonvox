"""Call handling through the API (docs/CALL-HANDLING-PLAN.md): the organization's default read and written, every person's resolved settings with their
sentence, who may change what (the whole organization's default is an owner's or admin's; a person's rides with their site), the notes that never stop a
publish, and a rule published to the engine and cleared again."""
from __future__ import annotations

import copy
import types

from sqlalchemy import text

from tests.api.conftest import auth
from tests.api.test_phone_system import agent, built, connect, eng, run  # noqa: F401  (the fixtures of the phone system's own tests)

GENERAL = {"voicemail": "general"}


def get(client, a, who="a-admin"):
    r = client.get(f"{a}/phone-system/call-rules", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def put_org(client, a, rules, who="a-admin", **extra):
    return client.put(f"{a}/phone-system/call-rules", headers=auth(who), json={"call_rules": rules, **extra})


def row(eng, ext):
    with eng.connect() as c:
        return dict(c.execute(text("select call_timeout, forward_no_answer_enabled, forward_no_answer_destination, forward_busy_destination from v_extensions "
                                   "where extension = :x"), {"x": ext}).mappings().one())


def test_with_nothing_set_everyone_has_the_built_in_behavior_and_says_so(client, world, built):
    got = get(client, built)
    assert got["organization"] is None and got["can_edit_organization"] is True and got["changes"] == []
    ada = got["users"]["u-ada-front"]
    assert (ada["ring_seconds"], ada["ring_source"], ada["no_answer"], ada["own"], ada["engine_ring_seconds"]) == (30, None, None, None, None)
    assert ada["sentence"] == {"text": "Calls ring here for 30 seconds, then go to voicemail.", "seconds": 30, "warning": ""}
    summary = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()
    assert summary["notes"] == [] and summary["problems"] == []


def test_who_may_read_and_who_may_change_the_organizations_default(client, world, built):
    assert client.get(f"{built}/phone-system/call-rules", headers=auth("a-user")).status_code == 403
    assert client.get(f"{built}/phone-system/call-rules", headers=auth("b-owner")).status_code == 404
    assert put_org(client, built, {"ring_seconds": 25}, "a-user").status_code == 403
    narrow = put_org(client, built, {"ring_seconds": 25}, "a-admin-s1")                       # a site-limited admin: the whole organization's setting is not theirs
    assert narrow.status_code == 403 and narrow.json()["detail"]["code"] == "not_allowed_change"
    assert get(client, built, "a-admin-s1")["can_edit_organization"] is False
    ok = put_org(client, built, {"ring_seconds": 25, "no_answer": GENERAL}, "a-owner")
    assert ok.status_code == 200 and ok.json()["draft"]["call_rules"]["no_answer"] == GENERAL and ok.json()["problems"] == []
    assert put_org(client, built, None, "a-admin").json()["draft"]["call_rules"] is None


def test_the_default_is_resolved_for_every_person_and_a_persons_own_rule_rides_with_their_site(client, world, built):
    assert put_org(client, built, {"ring_seconds": 25, "no_answer": GENERAL}).status_code == 200
    ben = get(client, built)["users"]["u-ben-office"]
    assert (ben["ring_seconds"], ben["ring_source"], ben["no_answer"]["source"], ben["own"]) == (25, "organization", "organization", None)
    assert ben["sentence"]["text"] == "Calls ring here for 25 seconds, then go to the General mailbox."
    draft = client.get(f"{built}/phone-system", headers=auth("a-admin-s1")).json()["draft"]
    draft["users"]["u-ben-office"]["call_rules"] = {"ring_seconds": 15, "no_answer": {"user": "u-ada-front"}}
    saved = client.put(f"{built}/phone-system/draft", headers=auth("a-admin-s1"), json={"document": draft})       # the site's admin, on their own person: allowed
    assert saved.status_code == 200 and saved.json()["problems"] == []
    ben = get(client, built, "a-admin-s1")["users"]["u-ben-office"]
    assert ben["own"] == {"ring_seconds": 15, "no_answer": {"user": "u-ada-front"}} and ben["no_answer"]["source"] == "user"
    draft["call_rules"] = {"ring_seconds": 99}                                                                      # ...but not the organization's default through the back door
    assert client.put(f"{built}/phone-system/draft", headers=auth("a-admin-s1"), json={"document": draft}).status_code == 403


def test_a_site_limited_viewer_sees_only_the_people_and_sites_they_may_see(client, world, built):
    """Review finding: the site filter of GET /phone-system/call-rules was untested. Another site's people (names, extensions, rules, sentences) and
    its own rules stay out of a site-limited administrator's answer."""
    draft = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft"]
    draft["sites"][world.a2] = copy.deepcopy(next(iter(draft["sites"].values())))
    draft["sites"][world.a2]["call_rules"] = {"ring_seconds": 40}
    draft["users"]["u-cy-annex"] = {"name": "Cy Annex", "site": world.a2, "extension": "200", "call_rules": {"ring_seconds": 20}}
    assert client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": draft}).status_code == 200
    whole = get(client, built, "a-admin")
    assert whole["users"]["u-cy-annex"]["own"] == {"ring_seconds": 20} and set(whole["sites"]) == {world.a1, world.a2}
    narrow = get(client, built, "a-admin-s1")
    assert "u-cy-annex" not in narrow["users"] and "u-ada-front" in narrow["users"] and "u-ben-office" in narrow["users"]
    assert set(narrow["sites"]) == {world.a1}
    assert "Cy Annex" not in str(narrow)


def test_a_rule_with_a_problem_saves_and_says_so_and_a_malformed_one_is_refused(client, world, built):
    r = put_org(client, built, {"no_answer": {"voicemail": "nobody"}})
    assert r.status_code == 200 and [(p["path"], p["code"]) for p in r.json()["problems"]] == [("call_rules.no_answer", "unknown_voicemail")]
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 422
    bad = put_org(client, built, {"ring_seconds": 3})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_document"
    stale = put_org(client, built, {"ring_seconds": 25}, based_on="2000-01-01T00:00:00+00:00")
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "draft_changed"


def test_an_existing_target_at_a_switched_off_box_is_a_note_and_never_stops_a_publish(client, world, built, connect):
    d = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft"]
    d["users"]["u-ben-office"]["voicemail"] = False
    d["numbers"]["+17245550100"]["closed"] = {"voicemail": "u-ben-office"}
    r = client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": d})
    assert r.json()["problems"] == [] and [(n["path"], n["code"]) for n in r.json()["notes"]] == [("numbers.+17245550100.closed", "voicemail_off")]
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202
    assert run(connect) == 1
    # a new rule to the same box is an error, not a note
    r = put_org(client, built, {"no_answer": {"voicemail": "u-ben-office"}})
    assert [p["code"] for p in r.json()["problems"]] == ["rule_voicemail_off"]


def test_a_rule_is_published_to_the_engine_and_cleared_again(client, world, built, connect, eng):
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    assert row(eng, "101") == {"call_timeout": 30, "forward_no_answer_enabled": None, "forward_no_answer_destination": None, "forward_busy_destination": None}
    put_org(client, built, {"ring_seconds": 25, "no_answer": GENERAL})
    changes = get(client, built)["changes"]
    assert [c["extension"] for c in changes] == ["100", "101"] and changes[0]["before"].endswith("then go to voicemail.")
    assert changes[0]["after"] == "Calls ring here for 25 seconds, then go to the General mailbox."
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    assert row(eng, "101") == {"call_timeout": 25, "forward_no_answer_enabled": True, "forward_no_answer_destination": "*999901", "forward_busy_destination": "*999901"}
    assert get(client, built)["changes"] == []                                                                       # now it is what is running
    put_org(client, built, None)
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    assert row(eng, "101") == {"call_timeout": 30, "forward_no_answer_enabled": None, "forward_no_answer_destination": None, "forward_busy_destination": None}


def test_the_engine_ring_time_of_a_phone_system_taken_over_in_place_is_shown_as_not_set_here():
    from app.routes.phone_system import _engine_ring
    ps = types.SimpleNamespace(adoption={"ids": {"extension:701": "x701", "extension:100": "x100", "extension:102": "x102"},
                                         "rows": {"v_extensions:x701": {"call_timeout": "120"}, "v_extensions:x100": {"call_timeout": 30},
                                                  "v_extensions:x102": {"call_timeout": None}}})
    assert (_engine_ring(ps, "701"), _engine_ring(ps, "100"), _engine_ring(ps, "102"), _engine_ring(ps, "999")) == (120, None, None, None)
    assert _engine_ring(types.SimpleNamespace(adoption=None), "701") is None
