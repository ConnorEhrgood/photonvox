"""Call handling through the API (docs/CALL-HANDLING-PLAN.md): the organization's default read and written, every person's resolved settings with their
sentence, who may change what (the whole organization's default is an owner's or admin's; a person's rides with their site), the notes that never stop a
publish, and a rule published to the engine and cleared again."""
from __future__ import annotations

import copy
import types

from sqlalchemy import text

from app.db import SystemSession
from app.models import PhoneSystem
from tests.api.conftest import auth
from tests.api.test_phone_system import agent, built, connect, eng, ps_row, run  # noqa: F401  (the fixtures of the phone system's own tests)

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
    # The organization's and the sites' defaults say who follows them: no name or key of a person or a site the caller may not see (review finding).
    assert whole["organization_view"]["own"] == ["u-cy-annex"] and whole["organization_view"]["sites"] == [world.a2]
    assert "u-cy-annex" not in str(narrow["organization_view"]) and narrow["organization_view"]["own"] == [] and narrow["organization_view"]["sites"] == []
    assert set(narrow["site_views"]) == {world.a1} and "u-cy-annex" not in str(narrow["site_views"])
    asked = preview(client, built, "a-admin-s1", scope="organization", call_rules={"ring_seconds": 20}).json()["layer"]
    assert asked["own"] == [] and "u-cy-annex" not in str(asked) and asked["sites"] == []
    # ...and a person or site at another site is no more theirs to preview than to read.
    assert preview(client, built, "a-admin-s1", scope="user", key="u-cy-annex", call_rules=None).status_code == 404
    assert preview(client, built, "a-admin-s1", scope="site", key=world.a2, call_rules=None).status_code == 404
    assert preview(client, built, "a-admin-s1", scope="site", key=world.a1, call_rules={"ring_seconds": 20}).status_code == 200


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


# ---- the preview and the sentences of the screens (wave 2) ----

def preview(client, a, who="a-admin", **body):
    return client.post(f"{a}/phone-system/call-rules/preview", headers=auth(who), json=body)


def test_get_also_says_what_each_person_has_with_nothing_of_their_own_and_the_defaults_sentences(client, world, built):
    assert put_org(client, built, {"ring_seconds": 25, "no_answer": GENERAL}).status_code == 200
    got = get(client, built)
    ada = got["users"]["u-ada-front"]
    assert ada["safety"] is False and ada["inherited"]["ring_seconds"] == 25 and ada["inherited"]["ring_source"] == "organization"
    assert ada["inherited"]["no_answer"]["outcome"] == GENERAL
    org = got["organization_view"]
    assert org["sentence"]["text"] == "Calls ring for 25 seconds, then go to the General mailbox." and sorted(org["follow"]) == ["u-ada-front", "u-ben-office"]
    assert org["own"] == [] and org["keep"] == [] and got["site_views"][world.a1]["sentence"]["text"] == org["sentence"]["text"]
    assert org["inherited"]["ring_source"] is None and got["site_views"][world.a1]["inherited"]["ring_seconds"] == 25


def test_a_preview_says_what_a_setting_would_do_and_saves_nothing(client, world, built):
    put_org(client, built, {"ring_seconds": 25, "no_answer": GENERAL})
    stamp = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft_updated_at"]
    r = preview(client, built, scope="user", key="u-ben-office", call_rules={"ring_seconds": 20, "no_answer": {"user": "u-ada-front"}})
    assert r.status_code == 200, r.text
    v = r.json()["view"]
    assert v["sentence"]["text"] == "Calls ring here for 20 seconds, then ring Ada Front for up to 25 seconds, then go to the General mailbox." and v["sentence"]["seconds"] == 45
    assert (v["ring_source"], v["no_answer"]["source"], v["inherited"]["ring_seconds"]) == ("user", "user", 25)
    assert r.json()["problems"] == [] and "layer" not in r.json()
    after = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()
    assert after["draft_updated_at"] == stamp and after["draft"]["users"]["u-ben-office"].get("call_rules") is None          # nothing was saved
    clear = preview(client, built, scope="user", key="u-ben-office", call_rules=None).json()["view"]
    assert clear["own"] is None and clear["ring_source"] == "organization"


def test_a_preview_uses_the_voicemail_switch_the_form_holds(client, world, built):
    off = preview(client, built, scope="user", key="u-ben-office", call_rules=None, voicemail=False).json()
    assert off["view"]["sentence"]["text"] == "No voicemail. Calls end after 30 seconds."
    refused = preview(client, built, scope="user", key="u-ben-office", call_rules={"no_answer": {"voicemail": "u-ben-office"}}, voicemail=False).json()
    assert [(p["path"], p["code"]) for p in refused["problems"]] == [("users.u-ben-office.call_rules.no_answer", "rule_voicemail_off")]
    assert refused["problems"][0]["message"] == "Ben Office’s voicemail is switched off, so a call can't go there."
    again = preview(client, built, scope="user", key="u-ben-office", call_rules={"no_answer": {"voicemail": "u-ben-office"}}).json()
    assert again["problems"] == [] and again["view"]["sentence"]["text"] == "Calls ring here for 30 seconds, then go to Ben Office’s voicemail."


def test_a_preview_names_only_the_problems_and_notes_this_change_would_add(client, world, built):
    assert put_org(client, built, {"no_answer": {"voicemail": "nobody"}}).json()["problems"]                           # a problem the draft has already
    quiet = preview(client, built, scope="user", key="u-ben-office", call_rules={"ring_seconds": 20}).json()
    assert quiet["problems"] == []
    loop = preview(client, built, scope="user", key="u-ben-office", call_rules={"no_answer": {"user": "u-ben-office"}}).json()
    assert [p["code"] for p in loop["problems"]] == ["rule_loops_back"] and loop["problems"][0]["message"].startswith("Ben Office sends calls to their own extension")
    put_org(client, built, None)
    note = preview(client, built, scope="user", key="u-ben-office", call_rules={"no_answer": GENERAL}).json()
    assert [n["code"] for n in note["notes"]] == ["box_no_email"] and note["problems"] == []                          # the template's General mailbox emails nobody


def test_a_preview_of_the_organizations_and_a_sites_default_says_it_for_someone_with_nothing_of_their_own(client, world, built):
    org = preview(client, built, scope="organization", call_rules={"ring_seconds": 15, "no_answer": GENERAL}).json()
    assert org["layer"]["sentence"]["text"] == "Calls ring for 15 seconds, then go to the General mailbox." and "view" not in org
    assert sorted(org["layer"]["follow"]) == ["u-ada-front", "u-ben-office"]
    site = preview(client, built, scope="site", key=world.a1, call_rules={"ring_seconds": 40}).json()
    assert site["layer"]["sentence"]["text"] == "Calls ring for 40 seconds, then go to their own voicemail." and site["layer"]["ring_source"] == "site"
    bad = preview(client, built, scope="organization", call_rules={"no_answer": {"user": "u-nobody"}}).json()
    assert [p["code"] for p in bad["problems"]] == ["unknown_user"]


def test_who_may_preview_what(client, world, built):
    assert preview(client, built, "a-user", scope="organization", call_rules=None).status_code == 403
    assert preview(client, built, "b-owner", scope="organization", call_rules=None).status_code == 404
    assert preview(client, built, scope="user", key="u-nobody", call_rules=None).status_code == 404
    assert preview(client, built, scope="site", key="nope", call_rules=None).status_code == 404
    assert preview(client, built, scope="site", call_rules=None).status_code == 404
    assert preview(client, built, scope="user", key="u-ben-office", call_rules={"ring_seconds": 3}).status_code == 422
    assert preview(client, built, scope="somewhere", call_rules=None).status_code == 422
    assert preview(client, built, "a-admin-s1", scope="user", key="u-ben-office", call_rules={"ring_seconds": 20}).status_code == 200


def test_a_change_to_a_default_is_named_as_that_part_and_not_as_a_change_to_site_settings(client, world, built, connect):
    """The Users page asks before sending other waiting changes along; the unanswered-call settings have parts of their own so that a change to one is not
    reported as "changes to site settings", and its own change is not counted as another."""
    def other():
        return client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["unpublished"]["other"]
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    assert other() == []
    base = other()
    put_org(client, built, {"ring_seconds": 25})
    assert sorted(set(other()) - set(base)) == ["call_rules"]
    d = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft"]
    d["sites"][world.a1]["call_rules"] = {"ring_seconds": 40}
    assert client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": d}).status_code == 200
    assert sorted(set(other()) - set(base)) == ["call_rules", "site_call_rules"] and "sites" not in set(other()) - set(base)
    d["sites"][world.a1]["hours"] = None
    d["sites"][world.a1]["unreachable"] = "none"
    assert client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": d}).status_code == 200
    assert "sites" in other()                                                                                    # a change to the site's other settings still is one


def test_a_saved_rule_that_rings_a_person_who_is_not_there_is_a_problem_the_page_shows_and_never_a_500(client, world, built, connect):
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    r = put_org(client, built, {"no_answer": {"user": "u-nobody"}})
    assert r.status_code == 200 and [p["code"] for p in r.json()["problems"]] == ["unknown_user"]
    got = client.get(f"{built}/phone-system/call-rules", headers=auth("a-admin"))
    assert got.status_code == 200, got.text
    assert "ring someone who is not there" in got.json()["users"]["u-ben-office"]["sentence"]["text"] and got.json()["changes"]


def test_a_preview_leaves_out_the_notes_the_draft_already_has(client, world, built):
    d = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft"]
    d["users"]["u-ben-office"]["voicemail"] = False
    d["numbers"]["+17245550100"]["closed"] = {"voicemail": "u-ben-office"}
    assert [n["code"] for n in client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": d}).json()["notes"]] == ["voicemail_off"]
    got = preview(client, built, scope="user", key="u-ada-front", call_rules={"ring_seconds": 20}).json()
    assert got["notes"] == [] and got["problems"] == []                                       # the note was there before this change


def adopt(world, rows):
    """The phone system taken over in place, with these live rows on the adoption day (ring times and forwards someone set by hand)."""
    with SystemSession() as s:
        s.get(PhoneSystem, ps_row(world).id).adoption = {"ids": {f"extension:{x}": f"x{x}" for x in rows}, "rows": {f"v_extensions:x{x}": r for x, r in rows.items()}}
        s.commit()


HAND = {"100": {"call_timeout": 25, "forward_no_answer_enabled": True, "forward_no_answer_destination": "102", "forward_busy_enabled": True, "forward_busy_destination": "*99102"},
        "101": {"call_timeout": 45}}


def test_the_phones_ring_time_is_not_set_here_only_while_nothing_above_sets_one(client, world, built):
    adopt(world, HAND)
    ben = get(client, built)["users"]["u-ben-office"]
    assert ben["engine_ring_seconds"] == 45 and ben["ring_seconds"] == 45                          # nothing sets it: the phone's own stays
    put_org(client, built, {"ring_seconds": 20})
    ben = get(client, built)["users"]["u-ben-office"]
    assert ben["engine_ring_seconds"] is None and ben["ring_seconds"] == 20 and ben["ring_source"] == "organization"      # the next publish writes 20
    draft = client.get(f"{built}/phone-system", headers=auth("a-admin")).json()["draft"]
    draft["users"]["u-ben-office"]["call_rules"] = {"ring_seconds": 45}                              # "Keep 45 seconds"
    assert client.put(f"{built}/phone-system/draft", headers=auth("a-admin"), json={"document": draft}).status_code == 200
    kept = get(client, built)["users"]["u-ben-office"]
    assert kept["engine_ring_seconds"] is None and kept["ring_seconds"] == 45 and kept["ring_source"] == "user"
    assert preview(client, built, scope="user", key="u-ada-front", call_rules=None).json()["view"]["engine_ring_seconds"] is None      # 25 is the organization's now


def test_a_default_that_would_write_over_hand_set_values_says_which_phones_and_what_they_have(client, world, built):
    adopt(world, HAND)
    got = preview(client, built, scope="organization", call_rules={"ring_seconds": 20, "no_answer": GENERAL}).json()
    assert got["replaces"] == [
        {"user": "u-ada-front", "name": "Ada Front", "extension": "100", "was": "rings 25 seconds, unanswered calls go to 102, calls to a busy line go to *99102"},
        {"user": "u-ben-office", "name": "Ben Office", "extension": "101", "was": "rings 45 seconds"}]
    only_ring = preview(client, built, scope="site", key=world.a1, call_rules={"ring_seconds": 25}).json()["replaces"]
    assert [r["extension"] for r in only_ring] == ["101"]                                          # 100 already rings 25: nothing of its own is replaced
    assert preview(client, built, scope="organization", call_rules=None).json()["replaces"] == []
    adopt(world, {"100": {"call_timeout": 30}, "101": {"call_timeout": 30}})                       # nothing set by hand: nothing to ask about
    assert preview(client, built, scope="organization", call_rules={"ring_seconds": 20}).json()["replaces"] == []


def test_what_the_publish_would_change_names_what_was_set_by_hand(client, world, built, connect):
    assert client.post(f"{built}/phone-system/publish", headers=auth("a-admin")).status_code == 202 and run(connect) == 1
    adopt(world, HAND)
    put_org(client, built, {"ring_seconds": 20, "no_answer": GENERAL})
    by = {c["extension"]: c for c in get(client, built)["changes"]}
    assert by["100"]["set_by_hand"] == ["rings 25 seconds", "unanswered calls go to 102", "calls to a busy line go to *99102"] and by["101"]["set_by_hand"] == ["rings 45 seconds"]
