"""The enrollment steps' own paths (app/phones/enroll.py, CRITICAL: it holds and sends SIP passwords): every refusal, race and half-way state of
adding and removing a phone, on the taken-over phone system of test_phones_taken_over.py. One test per way a step can stop."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db import SystemSession
from app.engine import service
from app.gdms.errors import GdmsError
from app.models import EngineSecret, Enrollment, GdmsConnection, GdmsSipAccount, Phone, PhoneSystem, PhoneSystemVersion
from app.phones import enroll
from tests.api.conftest import auth
from tests.api.test_phones_taken_over import (MACS, NEW, NEW2, Agent, agent, card, connect, eng, factory, gdms, instance, pw, post, reader, remove,   # noqa: F401
                                              run, settle, snapshot, start_new, taken, worker)


def test_a_site_is_found_anywhere_in_gdmss_tree_or_not_at_all():
    tree = [{"id": 1, "siteName": "Photon", "children": [{"id": 2, "siteName": "Hickory", "children": []}]}, {"id": 3, "siteName": "Hickory", "children": []}]
    assert enroll._find_site(tree, "Hickory", 1) == 2 and enroll._find_site(tree, "Hickory", None) == 3 and enroll._find_site(tree, "Nope", 1) is None


def test_a_site_gdms_says_exists_but_will_not_show_is_said_plainly(client, world, taken, gdms, factory, connect):
    with SystemSession() as s:
        s.execute(text("delete from gdms_site where site_id is not null"))
        s.commit()
    gdms.fail.append(("site/add", 20008))
    with SystemSession() as s:
        s.execute(text("update phone set adopted = false where adopted"))     # no adopted phone at the site: no node to join, a new site is made
        s.commit()
    got = post(client, world, taken, kind="none")
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and c["error_code"] == "gdms_site"


def test_a_second_phone_for_the_same_existing_user_finds_the_account_already_recorded(client, world, taken, gdms, factory, connect):
    first = post(client, world, taken, kind="user", user="u-101")
    settle(connect, factory)
    second = post(client, world, taken, NEW2, kind="user", user="u-101")
    settle(connect, factory)
    assert card(client, taken, first["id"])["state"] == card(client, taken, second["id"])["state"] == "ready"
    assert "sip/account/list" in [op for _m, op in gdms.calls] and len(gdms.accounts) == 4
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount.origin)).scalars().all() == ["existing"]


def test_an_account_made_between_the_list_and_the_add_is_found_and_brought_to_the_extensions_password(client, world, taken, gdms, factory, connect, monkeypatch):
    del gdms.accounts[taken["accounts"]["102"]]
    real = enroll._find_account
    seen = []

    def late(client_, ps, ext):
        seen.append(ext)
        if len(seen) == 1:
            return None                     # the list had none ...
        return {"id": gdms_account_for(gdms, "102"), "sipUserId": "102"}
    gdms.accounts[taken["accounts"]["102"] + 500] = {"sipServerId": taken["server"], "sipUserId": "102", "sipAuthenticationId": "102",
                                                     "sipAuthenticationPassword": "stale", "displayName": "Office Direct", "accountName": "102"}
    monkeypatch.setattr(enroll, "_find_account", late)
    got = post(client, world, taken, kind="user", user="u-102")
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "ready" and gdms.accounts[taken["accounts"]["102"] + 500]["sipAuthenticationPassword"] == pw("102")
    monkeypatch.setattr(enroll, "_find_account", real)


def gdms_account_for(g, ext):
    return next(i for i, a in g.accounts.items() if a["sipUserId"] == ext)


def test_an_account_gdms_refuses_for_another_reason_is_said_plainly(client, world, taken, gdms, factory, connect):
    del gdms.accounts[taken["accounts"]["102"]]
    gdms.fail.append(("sip/account/add/single", 31031))             # "authentication password length error"
    got = post(client, world, taken, kind="user", user="u-102")
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and c["error_code"] == "gdms_31031"


def test_an_account_gdms_says_exists_and_cannot_show_is_said_plainly(client, world, taken, gdms, factory, connect, monkeypatch):
    del gdms.accounts[taken["accounts"]["102"]]
    gdms.fail.append(("sip/account/add/single", 31004))
    got = post(client, world, taken, kind="user", user="u-102")
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and c["error_code"] == "gdms_account"


def test_a_lost_record_of_an_account_photonvox_made_is_found_again_and_brought_up_to_date(client, world, taken, gdms, factory, connect):
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    settle(connect, factory)
    with SystemSession() as s:                                       # the record was lost after GDMS made the account
        s.execute(text("delete from gdms_sip_account"))
        s.commit()
    remove_phone_only = client.delete(f"{taken['base']}/phones/{got['id']}", headers=auth("a-owner"))
    assert remove_phone_only.status_code == 202
    settle(connect, factory)
    again = post(client, world, taken, NEW2, kind="user", user="u-visiting-speaker")
    settle(connect, factory)
    assert card(client, taken, again["id"])["state"] == "ready"
    acct = next(a for a in gdms.accounts.values() if a["sipUserId"] == "103")
    from app import crypto
    with SystemSession() as s:
        assert acct["sipAuthenticationPassword"] == crypto.unseal(s.get(EngineSecret, (s.execute(select(PhoneSystem.id)).scalar_one(), "extension:103")).sealed)


@pytest.mark.parametrize("op_name,code", [("device/add", 50004), ("device/account/configuration", 50004)])
def test_a_passing_gdms_fault_on_the_device_or_the_line_is_retried(client, world, taken, gdms, factory, connect, op_name, code):
    gdms.fail.extend([(op_name, code)] * 3)
    got = post(client, world, taken, kind="user", user="u-102")
    c = card(client, taken, got["id"])
    assert c["state"] == "enrolling" and c["enrollment"]["retrying"] is True
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "ready"


def test_a_line_that_already_holds_another_account_is_said_plainly(client, world, taken, gdms, factory, connect):
    gdms.fail.append(("device/account/configuration", 31019))       # GDMS: line 1 of this phone already has another account (a refusal, not a passing fault)
    got = post(client, world, taken, kind="user", user="u-102")
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and c["error_code"] == "gdms_31019" and "Line 1" in c["error"]


def test_a_phone_whose_user_left_the_published_phone_system_is_not_added(client, world, taken, gdms, factory, connect):
    got = post(client, world, taken, kind="user", user="u-102")
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(got["id"]))
    # (the first try already ran: put it back to be run again with the user gone)
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(got["id"]))
        p.user_key, p.state = "u-nobody", "enrolling"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="add")
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and s.get(Phone, p.id).error_code == "no_user"


def test_an_enrollment_that_is_not_there_or_not_queued_is_left_alone(client, world, taken, factory, connect):
    with SystemSession() as s:
        assert enroll.run_one(s, uuid.uuid4(), factory, connect) == "missing"


def test_without_a_gdms_connection_a_removal_waits_for_it(client, world, taken, gdms, factory, connect):
    pid = start_new(client, world, taken, connect, factory)
    with SystemSession() as s:
        s.delete(s.execute(select(GdmsConnection)).scalar_one())
        s.commit()
    remove(client, taken, pid)
    c = card(client, taken, pid)
    assert c["state"] == "removing" and c["enrollment"]["retrying"] is True


def test_a_user_a_group_names_by_the_time_the_step_runs_is_not_removed(client, world, taken, gdms, factory, connect, eng):
    pid = start_new(client, world, taken, connect, factory)
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(pid))
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = json.loads(json.dumps(v.document))
        doc["groups"]["visitors"] = {"members": ["u-visiting-speaker"], "strategy": "simultaneous", "ring_seconds": 25}
        v.document = doc
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", with_user=True)
        s.add(e)
        p.state = "removing"
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and e.error_code == "user_in_use"


def test_two_removals_racing_to_queue_the_users_version_do_not_both_queue_it(client, world, taken, gdms, factory, connect, monkeypatch):
    pid = start_new(client, world, taken, connect, factory)
    monkeypatch.setattr(service, "queue", lambda *a, **k: (_ for _ in ()).throw(IntegrityError("x", {}, Exception("duplicate"))))
    remove(client, taken, pid)
    c = card(client, taken, pid)
    assert c["state"] == "removing" and c["enrollment"]["steps"] == ["line_cleared", "reset_requested"]


def test_an_account_that_was_in_gdms_before_photonvox_is_never_deleted_with_a_user(client, world, taken, gdms, factory, connect):
    pid = start_new(client, world, taken, connect, factory)
    with SystemSession() as s:
        s.execute(text("update gdms_sip_account set origin = 'existing'"))
        s.commit()
    remove(client, taken, pid)
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "ready" and "before PhotonVox" in c["error"] and any(a["sipUserId"] == "103" for a in gdms.accounts.values())


def test_gdms_refusing_the_accounts_deletion_in_its_own_answer_stops_the_removal_and_a_missing_record_is_nothing_to_delete(client, world, taken, gdms, factory, connect, monkeypatch):
    pid = start_new(client, world, taken, connect, factory)
    from app.gdms.client import GdmsClient
    real = GdmsClient.sip_account_delete
    monkeypatch.setattr(GdmsClient, "sip_account_delete", lambda self, i: 31001)
    remove(client, taken, pid)
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "ready" and card(client, taken, pid)["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    monkeypatch.setattr(GdmsClient, "sip_account_delete", real)
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_account"))                       # no record of an account: nothing to delete
        for secret in s.execute(select(EngineSecret).where(EngineSecret.label == "voicemail:103")).scalars():
            s.delete(secret)                                                  # and a PIN already dropped
        s.commit()
    remove(client, taken, pid)
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed"


def test_a_removal_publish_that_ends_failed_says_which_it_was(client, world, taken, gdms, factory, connect, agent):
    pid = start_new(client, world, taken, connect, factory)
    agent.fail_cache_after = agent.calls.count("cache")
    remove(client, taken, pid)
    settle(connect, factory)
    assert "The removal of the user's extension could not be published" in card(client, taken, pid)["error"]


def due_all(factory, connect):
    with SystemSession() as s:
        for p in s.execute(select(Phone)).scalars():
            p.status_due_at = enroll.utcnow()
        s.commit()
        return enroll.refresh_status(s, factory, connect)


def test_status_of_a_second_phone_for_a_user_is_told_apart_from_the_desk_phone_by_gdmss_own_line(client, world, taken, gdms, factory, connect, agent):
    got = post(client, world, taken, kind="user", user="u-101")
    settle(connect, factory)
    agent.regs = [{"extension": "101", "agent": "Grandstream GRP2602G"}]            # the desk phone's registration is the engine's only
    gdms.power_on(NEW[0], registered=False)                                          # the new phone is online but its line is not up
    assert due_all(factory, connect) >= 1
    assert card(client, taken, got["id"])["steps"] == {"added": True, "online": True, "registered": False}
    gdms.power_on(NEW[0], registered=True)
    due_all(factory, connect)
    assert card(client, taken, got["id"])["steps"]["registered"] is True


def test_nothing_is_read_when_no_phone_is_due_and_a_gdms_that_does_not_answer_leaves_what_was_known(client, world, taken, gdms, factory, connect, agent):
    with SystemSession() as s:
        assert enroll.refresh_status(s, factory, connect) == 0           # Hickory's adopted phones were looked at when adopted: none is due
    got = post(client, world, taken, kind="none")
    gdms.fail.extend([("device/list", "down")] * 3)
    assert due_all(factory, connect) >= 1
    assert card(client, taken, got["id"])["gdms"]["status"] == "unknown"


def test_a_phone_never_looked_at_is_due(client, world, taken, gdms, factory, connect):
    got = post(client, world, taken, kind="none")
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(got["id"]))
        p.status_due_at, p.gdms_checked_at = None, None
        assert enroll._due(p, enroll.utcnow()) is True


def test_what_is_recorded_of_an_accounts_password_is_a_keyed_hash_and_the_first_versions_plain_one_is_still_recognized():
    import hashlib
    h = enroll.secret_hash("a-password-chosen-by-hand")
    assert len(h) == 64 and h == enroll.secret_hash("a-password-chosen-by-hand") and h != hashlib.sha256(b"a-password-chosen-by-hand").hexdigest()
    assert h != enroll.secret_hash("another") and "a-password-chosen-by-hand" not in h
    assert enroll.same_secret(h, "a-password-chosen-by-hand") and enroll.same_secret(hashlib.sha256(b"a-password-chosen-by-hand").hexdigest(), "a-password-chosen-by-hand")
    assert not enroll.same_secret(h, "another") and not enroll.same_secret("", "a-password-chosen-by-hand")


def test_a_removal_is_the_requesters_and_one_queued_before_that_was_recorded_falls_back_to_the_phones_adder():
    adder, asker = uuid.uuid4(), uuid.uuid4()
    phone = Phone(created_by=adder, created_by_label="Pat Adder")
    assert enroll._requester(Enrollment(requested_by=asker, requested_by_label="Sam Asker"), phone) == (asker, "Sam Asker", "direct")
    assert enroll._requester(Enrollment(requested_by=None, requested_by_label="operator (app.manage)"), phone) == (None, "operator (app.manage)", "platform")
    assert enroll._requester(Enrollment(), phone) == (adder, "Pat Adder", "direct")
    assert enroll._requester(Enrollment(), Phone(created_by=None, created_by_label="")) == (None, "PhotonVox", "direct")


def test_a_draft_user_is_dropped_only_when_it_is_the_one_this_phone_added():
    ps = PhoneSystem(draft={"version": 1, "users": {"u-a": {"extension": "103"}, "u-b": {"extension": "104"}}})
    enroll._drop_from_draft(ps, Phone(user_key="u-a", extension="999"))              # same key, another extension: not the one this phone added
    assert sorted(ps.draft["users"]) == ["u-a", "u-b"]
    enroll._drop_from_draft(ps, Phone(user_key="u-c", extension="103"))              # not in the draft
    assert sorted(ps.draft["users"]) == ["u-a", "u-b"]
    enroll._drop_from_draft(ps, Phone(user_key="u-a", extension="103"))
    assert sorted(ps.draft["users"]) == ["u-b"]
    enroll._drop_from_draft(PhoneSystem(draft=None), Phone(user_key="u-a", extension="103"))        # nothing drafted: nothing to do
