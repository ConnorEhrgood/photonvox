"""A paging speaker's allow list through the routes (app/routes/phones.py `/phones/{id}/paging`, app/phones/paging.py, docs/GDMS.md "Paging speakers"), with the
fake GDMS (tests/fake_gdms.py): what is saved and sent, that everyone not on the list is always blocked (P22209 = 0), the refusals, a send that fails, and who may."""
from __future__ import annotations

import json
import uuid
from xml.etree import ElementTree

import pytest
from sqlalchemy import select

from app.db import SystemSession
from app.gdms import credentials
from app.models import AuditLog, Phone
from app.phones import paging
from app.routes import phones as phone_routes
from tests.api.conftest import auth
from tests.api.test_phone_system import built, eng, ps_row, run   # noqa: F401 - fixtures
from tests.api.test_phones import (agent, connect, connected, extension_password_reader, factory, gdms, key_file, published)   # noqa: F401 - fixtures

SPEAKER, SPEAKER_SN = "EC74D7C1B728", "20EYZK0JA0ED16CF"


def speaker(world, gdms, mac=SPEAKER, model="GSC3516", state="ready", adopted=False, site=None, in_gdms=True):
    """A paging speaker (or another phone): a phone row of Cedar Works, and its device in the fake GDMS. Returns the phone's id."""
    if in_gdms:
        sid = gdms.op_site_add({"siteName": f"S{mac[-4:]}", "orgId": gdms.org_id}, {})["id"]
        gdms.models[mac] = model
        gdms.op_device_add([{"mac": mac, "sn": SPEAKER_SN, "siteId": sid, "deviceName": "speaker", "orgId": gdms.org_id}], {})
    with SystemSession() as s:
        p = Phone(tenant_id=uuid.UUID(world.a), site_id=uuid.UUID(site or world.a1), phone_system_id=ps_row(world).id, mac=mac, serial=SPEAKER_SN, model=model, state=state,
                  adopted=adopted)
        s.add(p)
        s.commit()
        return str(p.id)


def url(world, pid, tail=""):
    return f"/tenants/{world.a}/phones/{pid}/paging{tail}"


def row(pid):
    with SystemSession() as s:
        s.expire_on_commit = False
        return s.get(Phone, uuid.UUID(pid))


def put(client, world, pid, allow, who="tech", **extra):
    return client.put(url(world, pid), headers=auth(who), json={"allow": allow, **extra})


def p_values(gdms):
    """The P-values of every file GDMS accepted, in order."""
    return [c["values"] for c in gdms.config_calls]


def people(*numbers):
    return [{"number": n} for n in numbers]


@pytest.fixture()
def spk(client, world, connected, gdms):
    return speaker(world, gdms)


# ---- reading ----

def test_a_new_speaker_has_an_empty_list_that_blocks_everyone_and_the_people_to_pick_from(client, world, spk):
    got = client.get(url(world, spk), headers=auth("tech")).json()
    assert got["supported"] is True and got["allow"] == [] and got["others"] == "block" and got["max"] == 150
    assert (got["state"], got["detail"], got["pushed_at"], got["can_edit"], got["unavailable"], got["adopted"]) == ("", "", None, True, None, False)
    assert got["model"] == "GSC3516" and got["mac"] == "EC:74:D7:C1:B7:28" and got["phone_id"] == spk and got["phone_state"] == "ready"
    assert [(x["name"], x["extension"], x["draft_only"]) for x in got["people"]] == [("Ada Front", "100", False), ("Ben Office", "101", False)]
    assert got["suggest"] == []


def test_another_phone_is_not_a_speaker_and_reads_as_such(client, world, connected, gdms):
    pid = speaker(world, gdms, mac="000B82ED16CF", model="GRP2602")
    got = client.get(url(world, pid), headers=auth("tech")).json()
    assert got["supported"] is False and got["allow"] == [] and got["people"] == [] and got["can_edit"] is False and got["unavailable"]["code"] == "not_a_speaker"


def test_the_people_are_the_users_the_person_reaches_with_drafts_marked_and_doors_suggested(client, world, spk):
    with SystemSession() as s:
        ps = ps_row(world)
        ps = s.merge(ps)
        draft = json.loads(json.dumps(ps.draft))
        users = draft["users"]
        first = next(iter(users.values()))
        users["u-zed"] = {**first, "name": "Zed Annex", "site": world.a2, "extension": "150"}
        users["u-new"] = {**first, "name": "New Person", "site": world.a1, "extension": "151"}
        draft["doors"] = {"d-front": {"name": "Front door", "site": world.a1, "extension": "160", "open": {"user": next(iter(users))}},
                          "d-annex": {"name": "Annex door", "site": world.a2, "extension": "161", "open": {"user": next(iter(users))}}}
        ps.draft = draft
        s.commit()
    everyone = client.get(url(world, spk), headers=auth("a-admin")).json()
    assert {x["extension"]: x["draft_only"] for x in everyone["people"]} == {"100": False, "101": False, "150": True, "151": True}
    assert [(x["number"], x["name"], x["kind"]) for x in everyone["suggest"]] == [("160", "Front door", "door"), ("161", "Annex door", "door")]
    limited = client.get(url(world, spk), headers=auth("a-admin-s1")).json()               # only the main office
    assert {x["extension"] for x in limited["people"]} == {"100", "101", "151"} and [x["number"] for x in limited["suggest"]] == ["160"]
    assert [x["name"] for x in everyone["people"]] == sorted((x["name"] for x in everyone["people"]), key=str.lower)


def test_a_long_name_is_cut_to_what_the_list_holds_so_adding_the_person_is_accepted(client, world, spk):
    with SystemSession() as s:
        ps = s.merge(ps_row(world))
        draft = json.loads(json.dumps(ps.draft))
        first = next(iter(draft["users"].values()))
        draft["users"]["u-long"] = {**first, "name": "L" * 100, "site": world.a1, "extension": "152"}
        draft["doors"] = {"d-long": {"name": "D" * 90 + " ", "site": world.a1, "extension": "162", "open": {"user": next(iter(draft["users"]))}}}
        ps.draft = draft
        s.commit()
    got = client.get(url(world, spk), headers=auth("tech")).json()
    long = next(x for x in got["people"] if x["extension"] == "152")
    assert long["name"] == "L" * paging.MAX_NAME == "L" * 64
    assert [x["name"] for x in got["suggest"]] == ["D" * 64]
    r = put(client, world, spk, [{"number": x["extension"], "name": x["name"]} for x in got["people"]] + [{"number": "162", "name": got["suggest"][0]["name"]}])
    assert r.status_code == 200, r.text


# ---- saving and sending ----

def test_saving_a_list_sends_it_whole_and_blocks_every_number_not_on_it(client, world, spk, gdms):
    r = put(client, world, spk, [{"number": " 101 ", "name": " Ada Front "}, {"number": "+17245550100"}, {"number": "*72", "name": "Star"}])
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["state"] == "pushed" and got["detail"] == "" and got["pushed_at"] and got["others"] == "block"
    assert got["allow"] == [{"number": "101", "name": "Ada Front"}, {"number": "+17245550100", "name": ""}, {"number": "*72", "name": "Star"}]
    assert p_values(gdms) == [{"P22313": '[["101","Ada Front"],["+17245550100",""],["*72","Star"]]', "P22209": "0"}]
    assert gdms.config_calls[0]["apply"] is True and gdms.config_calls[0]["mac"] == SPEAKER
    assert gdms.settings(SPEAKER)["P22209"] == "0"
    p = row(spk)
    assert p.paging_allow == got["allow"] and p.paging_push_state == "pushed" and p.paging_pushed_at is not None and p.paging_push_detail == ""
    assert client.get(url(world, spk), headers=auth("tech")).json()["allow"] == got["allow"]


def test_the_list_is_replaced_not_merged_and_an_empty_list_clears_it(client, world, spk, gdms):
    put(client, world, spk, people("101", "102"))
    put(client, world, spk, people("103"))
    assert gdms.settings(SPEAKER)["P22313"] == '[["103",""]]' and [a["number"] for a in row(spk).paging_allow] == ["103"]
    r = put(client, world, spk, [])
    assert r.status_code == 200 and r.json()["allow"] == [] and r.json()["state"] == "pushed"
    assert gdms.settings(SPEAKER) == {"P22313": "[]", "P22209": "0"}                    # nobody on the list, and everyone blocked


def test_every_push_carries_action_zero_and_no_request_can_change_it(client, world, spk, gdms):
    put(client, world, spk, people("101"))
    assert client.post(url(world, spk, "/push"), headers=auth("tech")).status_code == 200
    put(client, world, spk, [])
    assert [v["P22209"] for v in p_values(gdms)] == ["0", "0", "0"] and len(gdms.config_calls) == 3
    for extra in ({"action": 2}, {"P22209": "2"}, {"others": "answer"}, {"greylist": 2}):
        r = put(client, world, spk, people("101"), **extra)
        assert r.status_code == 422, extra                   # no field for it: refused, nothing sent
    assert r.status_code == 422 and put(client, world, spk, [{"number": "101", "action": 2}]).status_code == 422
    assert len(gdms.config_calls) == 3 and gdms.settings(SPEAKER)["P22209"] == "0"
    r = client.post(url(world, spk, "/push"), headers=auth("tech"), json={"action": 2})
    assert r.status_code == 200 and p_values(gdms)[-1]["P22209"] == "0"          # a body on push is not read at all


def test_the_file_sent_is_well_formed_and_names_with_quotes_ampersands_and_brackets_survive(client, world, spk, gdms):
    names = ['Ada "Boss" & Co', "<script>x</script>", "José ñ", "]]></P22313>", "it's"]
    assert put(client, world, spk, [{"number": str(100 + i), "name": n} for i, n in enumerate(names)]).status_code == 200
    root = ElementTree.fromstring(gdms.config_calls[0]["xml"])
    assert root.findtext("mac") == SPEAKER and [c.tag for c in root.find("config")] == ["P22313", "P22209"]
    assert json.loads(root.find("config").findtext("P22313")) == [[str(100 + i), n] for i, n in enumerate(names)]
    assert [a["name"] for a in row(spk).paging_allow] == names


@pytest.mark.parametrize("allow,code,index", [
    ([{"number": "x1"}], "bad_number", 0), ([{"number": "101"}, {"number": "1"}], "bad_number", 1), ([{"number": ""}], "bad_number", 0),
    ([{"number": "1234567890123456"}], "bad_number", 0), ([{"number": "10 1"}], "bad_number", 0), ([{"number": "101"}, {"number": "101"}], "duplicate", 1),
    ([{"number": "101", "name": "x" * 65}], "name_too_long", 0), ([{"number": "101", "name": "bad\x07"}], "bad_name", 0)])
def test_a_list_that_is_not_acceptable_is_refused_in_words_and_nothing_is_saved_or_sent(client, world, spk, gdms, allow, code, index):
    assert put(client, world, spk, people("500")).status_code == 200
    before = len(gdms.config_calls)
    r = put(client, world, spk, allow)
    assert r.status_code == 422 and r.json()["detail"]["code"] == code and r.json()["detail"]["index"] == index and r.json()["detail"]["detail"]
    assert len(gdms.config_calls) == before and [a["number"] for a in row(spk).paging_allow] == ["500"]


def test_up_to_150_numbers_and_no_more(client, world, spk, gdms):
    assert put(client, world, spk, people(*[str(1000 + i) for i in range(150)])).status_code == 200
    r = put(client, world, spk, people(*[str(1000 + i) for i in range(151)]))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "too_many" and r.json()["detail"]["index"] is None
    assert len(row(spk).paging_allow) == 150 and len(gdms.config_calls) == 1
    assert put(client, world, spk, people(*[str(1000 + i) for i in range(1001)])).status_code == 422      # too many to even read
    assert client.put(url(world, spk), headers=auth("tech"), json={}).status_code == 422
    assert client.put(url(world, spk), headers=auth("tech"), json={"allow": [{"name": "x"}]}).status_code == 422


# ---- what is refused ----

def test_a_phone_that_is_not_a_paging_speaker_is_never_pushed_to(client, world, connected, gdms):
    for model, mac in (("GRP2602", "000B82ED16CF"), ("", "000B82A1B2C3"), ("HT801", "C074AD010203"), ("GSC3610", "C074AD040506")):
        pid = speaker(world, gdms, mac=mac, model=model)
        r = put(client, world, pid, people("101"))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "not_a_speaker", model
        assert client.post(url(world, pid, "/push"), headers=auth("tech")).json()["detail"]["code"] == "not_a_speaker"
        assert row(pid).paging_allow == [] and row(pid).paging_push_state == ""
    assert gdms.config_calls == [] and not any(op == "device/config/xml" for _m, op in gdms.calls)


def test_an_adopted_speaker_is_allowed_and_an_adopted_phone_of_any_other_model_is_not(client, world, connected, gdms):
    pid = speaker(world, gdms, adopted=True)
    r = put(client, world, pid, people("101"))
    assert r.status_code == 200 and r.json()["state"] == "pushed" and r.json()["adopted"] is True and r.json()["can_edit"] is True
    assert gdms.settings(SPEAKER) == {"P22313": '[["101",""]]', "P22209": "0"}
    assert [c.tag for c in ElementTree.fromstring(gdms.config_calls[0]["xml"]).find("config")] == ["P22313", "P22209"]      # only these two settings
    other = speaker(world, gdms, mac="000B82ED16CF", model="GRP2602", adopted=True)
    r = put(client, world, other, people("101"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_a_speaker"
    assert client.post(url(world, other, "/push"), headers=auth("tech")).status_code == 409 and len(gdms.config_calls) == 1
    # the rules for adopted phones are untouched: it is still read-only everywhere else
    assert client.delete(f"/tenants/{world.a}/phones/{pid}", headers=auth("tech")).json()["detail"]["code"] == "adopted"


@pytest.mark.parametrize("state", ["enrolling", "failed", "removing", "removed"])
def test_a_speaker_that_is_not_ready_or_is_removed_is_refused(client, world, connected, gdms, state):
    pid = speaker(world, gdms, state=state)
    for r in (put(client, world, pid, people("101")), client.post(url(world, pid, "/push"), headers=auth("tech"))):
        assert r.status_code == 409 and r.json()["detail"]["code"] == "not_ready"
    got = client.get(url(world, pid), headers=auth("tech")).json()
    assert got["can_edit"] is False and got["unavailable"]["code"] == "not_ready" and got["supported"] is True and gdms.config_calls == []


def test_without_a_gdms_connection_nothing_is_saved(client, world, published, gdms):
    pid = speaker(world, gdms)
    r = put(client, world, pid, people("101"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_gdms" and "Ask Photon" in r.json()["detail"]["detail"]
    assert client.post(url(world, pid, "/push"), headers=auth("tech")).json()["detail"]["code"] == "no_gdms"
    assert row(pid).paging_allow == [] and client.get(url(world, pid), headers=auth("tech")).json()["unavailable"]["code"] == "no_gdms"


def test_another_organizations_people_and_unknown_phones_read_as_not_found(client, world, spk, gdms):
    for method, tail, body in (("get", "", None), ("put", "", {"allow": []}), ("post", "/push", None)):
        for who, tenant in (("b-owner", world.a), ("b-owner", world.b), ("stranger", world.a)):
            r = getattr(client, method)(f"/tenants/{tenant}/phones/{spk}/paging{tail}", headers=auth(who), **({"json": body} if body is not None else {}))
            assert r.status_code in (403, 404), (method, who, tenant, r.status_code)
            if tenant == world.b:
                assert r.json()["detail"]["code"] == "no_phone"            # their own organization, someone else's phone: the same answer as no phone at all
        r = getattr(client, method)(f"/tenants/{world.a}/phones/{uuid.uuid4()}/paging{tail}", headers=auth("tech"), **({"json": body} if body is not None else {}))
        assert r.status_code == 404 and r.json()["detail"]["code"] == "no_phone"
    assert gdms.config_calls == [] and row(spk).paging_allow == []


def test_who_may_change_the_list_and_who_may_only_look(client, world, spk, gdms):
    for who in ("a-user", "a-user-s2"):
        assert client.get(url(world, spk), headers=auth(who)).status_code in (403, 404)
        assert put(client, world, spk, people("101"), who=who).status_code in (403, 404)
        assert client.post(url(world, spk, "/push"), headers=auth(who)).status_code in (403, 404)
    for who in ("a-owner", "a-admin", "a-admin-s1", "tech"):
        assert put(client, world, spk, people("101"), who=who).status_code == 200, who
    far = speaker(world, gdms, mac="000B82A1B2C3", site=world.a2)            # a speaker at the annex: the main office's admin does not reach it
    assert client.get(url(world, far), headers=auth("a-admin-s1")).status_code == 404
    assert put(client, world, far, people("101"), who="a-admin-s1").status_code == 404 and client.post(url(world, far, "/push"), headers=auth("a-admin-s1")).status_code == 404
    assert put(client, world, far, people("101"), who="a-admin").status_code == 200
    assert len(gdms.config_calls) == 5


# ---- a send that does not go through ----

@pytest.mark.parametrize("how,why", [(30014, "GDMS does not have this device"), (30050, "This device is not in Photon's GDMS account"),
                                     (80002, "GDMS could not read the settings PhotonVox sent"), (31000, "GDMS refused the change")])
def test_a_refused_send_keeps_the_list_and_says_so_and_push_sends_it_again(client, world, spk, gdms, how, why):
    gdms.fail.append(("device/config/xml", how))
    r = put(client, world, spk, [{"number": "101", "name": "Ada"}])
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["state"] == "failed" and got["pushed_at"] is None and got["allow"] == [{"number": "101", "name": "Ada"}]
    assert got["detail"].startswith("Saved, but the speaker was not updated: ") and why in got["detail"] and got["detail"].endswith(". Try again.")
    assert gdms.config_calls == [] and row(spk).paging_allow == got["allow"] and row(spk).paging_push_state == "failed"
    assert client.get(url(world, spk), headers=auth("tech")).json()["detail"] == got["detail"]
    r = client.post(url(world, spk, "/push"), headers=auth("tech"))                   # the switch fired once: this one goes through
    assert r.status_code == 200 and r.json()["state"] == "pushed" and r.json()["detail"] == "" and r.json()["pushed_at"]
    assert p_values(gdms) == [{"P22313": '[["101","Ada"]]', "P22209": "0"}] and row(spk).paging_allow == got["allow"]


@pytest.mark.parametrize("how", ["down", 500])
def test_gdms_not_answering_is_said_without_a_code_and_the_list_is_kept(client, world, spk, gdms, how):
    gdms.fail.extend([("device/config/xml", how)] * 3)          # the client tries 3 times
    r = put(client, world, spk, people("101"))
    assert r.status_code == 200 and r.json()["state"] == "failed" and r.json()["detail"] == "Saved, but the speaker was not updated: GDMS did not answer just now. Try again."
    assert [a["number"] for a in row(spk).paging_allow] == ["101"]


def test_a_later_failed_send_does_not_lose_the_list_a_first_one_saved_and_a_new_save_replaces_it(client, world, spk, gdms):
    put(client, world, spk, people("101"))
    gdms.fail.append(("device/config/xml", 30014))
    assert put(client, world, spk, people("102")).json()["state"] == "failed"
    assert [a["number"] for a in row(spk).paging_allow] == ["102"] and gdms.settings(SPEAKER)["P22313"] == '[["101",""]]'       # the speaker still has the old one
    assert client.post(url(world, spk, "/push"), headers=auth("tech")).json()["state"] == "pushed" and gdms.settings(SPEAKER)["P22313"] == '[["102",""]]'


def test_credentials_that_cannot_be_used_fail_the_send_not_the_save(client, world, spk, gdms, monkeypatch):
    def broken(_db, name="default"):
        raise credentials.CredentialError("the stored GDMS credentials cannot be unsealed with SECRETS_KEY")
    monkeypatch.setattr(phone_routes.credentials, "load", broken)
    got = put(client, world, spk, people("101")).json()
    assert got["state"] == "failed" and "cannot use its GDMS connection" in got["detail"] and "SECRETS_KEY" not in got["detail"] and gdms.config_calls == []
    monkeypatch.setattr(phone_routes.credentials, "load", lambda _db, name="default": None)       # the connection went away between the check and the send
    got = client.post(url(world, spk, "/push"), headers=auth("tech")).json()
    assert got["state"] == "failed" and "did not answer" in got["detail"] and [a["number"] for a in row(spk).paging_allow] == ["101"]


def test_a_device_gdms_does_not_have_fails_the_send_with_its_own_sentence(client, world, connected, gdms):
    pid = speaker(world, gdms, in_gdms=False)
    got = put(client, world, pid, people("101")).json()
    assert got["state"] == "failed" and "does not have this device" in got["detail"] and [a["number"] for a in row(pid).paging_allow] == ["101"]


# ---- the record ----

def test_the_audit_says_who_and_how_many_and_never_the_numbers_or_names(client, world, spk, gdms):
    put(client, world, spk, [{"number": "7245550142", "name": "Secret Name"}, {"number": "102"}])
    gdms.fail.append(("device/config/xml", 30014))
    client.post(url(world, spk, "/push"), headers=auth("a-admin"))
    with SystemSession() as s:
        rows = [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if a.action.startswith("phone.paging")]
    assert [a.action for a in rows] == ["phone.paging_allow_set", "phone.paging_pushed"]
    assert rows[0].actor_label and rows[1].actor_label and rows[0].actor_label != rows[1].actor_label and rows[0].target_type == "phone" and rows[0].target_id == spk
    assert rows[0].detail["numbers"] == 2 and rows[0].detail["push"] == "pushed" and rows[0].detail["gdms_code"] is None
    assert rows[1].detail["push"] == "failed" and rows[1].detail["gdms_code"] == 30014
    assert "7245550142" not in json.dumps([a.detail for a in rows]) and "Secret Name" not in json.dumps([a.detail for a in rows])
    assert rows[0].tenant_id == uuid.UUID(world.a)
