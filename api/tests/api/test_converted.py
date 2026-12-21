"""A converted phone is a normal phone (branch hickory/normal-tenant; app/phones/convert.py, retire.py, rules.py, routes/phones.py): on Hickory's shape (a phone system
taken over in place, test_phones_taken_over.py) the operator's `manage gdms manage-phones --apply` takes over one extension's password and marks the phone converted
(`Phone.converted_at`, nothing else sets it). From then on it is PhotonVox's own phone: Remove resets it and re-keys the extension, its GDMS account goes, the extension
is no longer "original", and the user may be removed. What is NOT converted behaves exactly as before (adopted, refused, 409), and a safety line stays Photon's
to change, converted or not."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select

from app import manage
from app.db import SystemSession
from app.models import AuditLog, EngineSecret, Enrollment, GdmsSipAccount, PasswordRotation, Phone, PhoneSystem, utcnow
from app.phones import convert, enroll, retire, rules
from app.routes import phones as phone_routes, platform
from tests.api.conftest import auth
from tests.api.test_convert import MAC100, PhoneSim, run_apply, run_convert, others_unchanged
from tests.api.test_phones_taken_over import (MACS, NEW, agent, card, connect, eng, gdms, instance, post, pw, reader, run, settle, snapshot, taken)   # noqa: F401
from tests.api.test_retire_taken import engine_password, factory, writes     # noqa: F401 - factory: the client's sleep passes the fake GDMS's time
from tests.api.test_users_flow_taken import check, keyed, remove as remove_user

MAC701 = MACS["701"][0].replace(":", "")
MAC101 = MACS["101"][0].replace(":", "")


def phone_id(client, taken, mac):
    return next(p["id"] for p in client.get(f"{taken['base']}/phones", headers=auth("a-owner")).json() if p["mac"].replace(":", "") == mac)


def listed(client, taken, mac):
    return next(p for p in client.get(f"{taken['base']}/phones", headers=auth("a-owner")).json() if p["mac"].replace(":", "") == mac)


def convert_100(world, taken, gdms, eng, agent, factory, connect):
    sim = PhoneSim(gdms, eng, agent)
    out = run_apply(world, taken, sim, factory, connect)
    assert out["state"] == "done", out
    return sim


# ---- what the person sees ----

def test_an_adopted_phone_is_refused_in_plain_words_and_a_converted_one_is_a_normal_phone(client, world, taken, gdms, factory, connect, eng, agent):
    before = listed(client, taken, MAC100)
    assert before["adopted"] is True and before["converted"] is False and before["locked"] == "adopted" and before["removal"] is None
    r = client.delete(f"{taken['base']}/phones/{before['id']}", headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"] == {"code": "adopted", "detail": rules.ADOPTED_SENTENCE}
    assert "set up before PhotonVox took over" in rules.ADOPTED_SENTENCE and "take it over once" in rules.ADOPTED_SENTENCE
    r = client.post(f"{taken['base']}/phones/{before['id']}/retry", headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"] == {"code": "adopted", "detail": rules.ADOPTED_SENTENCE}
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    after = listed(client, taken, MAC100)
    assert after["id"] == before["id"] and after["adopted"] is False and after["converted"] is True and after["locked"] == ""
    assert after["removal"] == {"reset": True, "password": "rotate", "others": 0, "account": "delete"}                  # said before it is asked for
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(after["id"]))
        assert p.adopted is False and p.converted_at is not None and retire.enrolled(s, p) is True
        assert any(a.action == "phones.password_taken_over" for a in s.execute(select(AuditLog)).scalars())
    # The phone that was not converted is exactly what it was: adopted, locked, refused, and enrolled() says no.
    other = listed(client, taken, MAC101)
    assert other["adopted"] is True and other["converted"] is False and other["locked"] == "adopted" and other["removal"] is None
    assert client.delete(f"{taken['base']}/phones/{other['id']}", headers=auth("a-owner")).status_code == 409
    with SystemSession() as s:
        q = s.get(Phone, uuid.UUID(other["id"]))
        assert q.converted_at is None and retire.enrolled(s, q) is False


def test_nothing_converts_by_itself_the_mark_is_set_by_the_conversion_alone(client, world, taken, gdms, factory, connect, eng, agent):
    """A dry run, a refused run and a restored one leave every phone adopted and unmarked; so does re-running `gdms adopt`."""
    run_convert(convert.dry_run, factory, connect, elevator=False, wait_s=180, reboot=False)
    sim = PhoneSim(gdms, eng, agent)
    refused = run_apply(world, taken, sim, factory, connect, other_line=False)
    assert refused["state"] == "refused"
    sim.latency = 10_000                                            # the phone never applies the new password: the run puts the old one back
    assert run_apply(world, taken, sim, factory, connect, wait_s=20)["state"] == "restored"
    with SystemSession() as s:
        assert [(p.adopted, p.converted_at) for p in s.execute(select(Phone)).scalars()] == [(True, None)] * 3
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(taken["customer"]), world.a1], out=out, gdms_client=factory) == 0
    assert len(json.loads(out.getvalue())["matched"]) == 3
    with SystemSession() as s:
        assert [(p.adopted, p.converted_at) for p in s.execute(select(Phone)).scalars()] == [(True, None)] * 3


def test_adopting_again_says_a_converted_phone_is_photonvoxs_own_and_leaves_it_alone(client, world, taken, gdms, factory, connect, eng, agent):
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(taken["customer"]), world.a1], out=out, gdms_client=factory) == 0
    report = json.loads(out.getvalue())
    assert [m["extension"] for m in report["matched"]] == ["101", "701"]
    said = next(u for u in report["unmatched"] if u["mac"] == MAC100)
    assert "converted" in said["reason"] and "PhotonVox's own" in said["reason"]
    with SystemSession() as s:
        p = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        assert p.adopted is False and p.converted_at is not None


def adopt_reason(world, taken, factory):
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(taken["customer"]), world.a1], out=out, gdms_client=factory) == 0
    return next(u for u in json.loads(out.getvalue())["unmatched"] if u["mac"] == MAC100)["reason"]


def test_adopting_says_only_what_is_true_of_a_phone_that_is_not_adopted_and_not_this_organizations_converted_one(client, world, taken, gdms, factory, connect, eng, agent):
    """The converted wording is for this organization's converted phone alone: another organization's converted phone, and a phone PhotonVox added (never converted),
    keep the words they always had."""
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    assert "PhotonVox's own" in adopt_reason(world, taken, factory)
    with SystemSession() as s:
        p = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        mine = p.tenant_id
        p.tenant_id = uuid.UUID(world.b)                  # converted, but another organization's
        s.commit()
    assert adopt_reason(world, taken, factory) == "already a phone PhotonVox added, or another organization's"
    with SystemSession() as s:
        p = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        p.tenant_id, p.converted_at = mine, None          # this organization's, not converted (one PhotonVox added)
        s.commit()
    assert adopt_reason(world, taken, factory) == "already a phone PhotonVox added, or another organization's"


# ---- removing a converted phone ----

def test_removing_a_converted_phone_resets_it_changes_the_extensions_password_and_deletes_its_account(client, world, taken, gdms, factory, connect, eng, agent):
    sim = convert_100(world, taken, gdms, eng, agent, factory, connect)
    pid = phone_id(client, taken, MAC100)
    taken_over = engine_password(eng, "100")
    engine_before = snapshot(eng)
    gdms.calls.clear()
    assert client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    done = card(client, taken, pid)
    assert done["state"] == "removed" and done["enrollment"]["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    r = done["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and r["credential"]["code"] == "rotated" and r["credential"]["text"].startswith("Its password no longer works.")
    assert "account was deleted" in r["credential"]["text"]
    seen = [op for _m, op in gdms.calls]
    assert seen.index("task/add") < seen.index("device/delete") < seen.index("sip/account/delete") and "sip/account/edit" not in seen
    assert gdms.was_reset(MAC100) and MAC100 not in gdms.devices and not any(a["sipUserId"] == "100" for a in gdms.accounts.values())
    now = engine_password(eng, "100")
    assert now not in (taken_over, pw("100")) and len(now) == 24                                          # a new random password, in the engine only
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        from app import crypto
        assert crypto.unseal(s.get(EngineSecret, (ps.id, "extension:100")).sealed) == now                  # and it is the extension's own, sealed
        assert s.execute(select(GdmsSipAccount).where(GdmsSipAccount.extension == "100")).first() is None
        row = s.execute(select(PasswordRotation).where(PasswordRotation.purpose == "removal")).scalar_one()
        assert row.state == "forgotten" and row.old_sealed == "" and row.new_sealed == ""
        assert any(a.action == "phone.password_changed" for a in s.execute(select(AuditLog)).scalars())
    others_unchanged(eng, engine_before)
    assert sim.engine_password() == now
    assert now not in json.dumps(done) and taken_over not in json.dumps(done)                               # never a password in anything the page reads


def test_the_dialog_for_a_converted_phones_removal_is_the_rotation_a_phone_added_here_has(client, world, taken, gdms, factory, connect, eng, agent):
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    c = listed(client, taken, MAC100)
    assert c["removal"]["password"] == "rotate" and c["removal"]["reset"] is True and c["removal"]["account"] == "delete"
    with SystemSession() as s:                                      # a second phone on the extension makes it shared, as for any phone
        ps = s.execute(select(PhoneSystem)).scalar_one()
        p = s.get(Phone, uuid.UUID(c["id"]))
        s.add(Phone(tenant_id=p.tenant_id, site_id=p.site_id, phone_system_id=ps.id, mac="000B82ED16CF", serial="20EYZK0JA0ED16CF", model="GRP2602", user_key=p.user_key,
                    extension="100", state="ready"))
        s.commit()
    assert listed(client, taken, MAC100)["removal"] == {"reset": True, "password": "shared", "others": 1, "account": ""}


def test_a_converted_extension_is_not_original_and_undo_makes_it_original_again(client, world, taken, gdms, factory, connect, eng, agent):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert enroll.hand_built(ps, "100") and enroll.original_extension(ps, "100") and enroll.original_extension(ps, "101")
    sim = convert_100(world, taken, gdms, eng, agent, factory, connect)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert enroll.hand_built(ps, "100") and not enroll.original_extension(ps, "100") and enroll.original_extension(ps, "101")      # only 100 changed
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "restored"
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        p = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        assert enroll.original_extension(ps, "100") and p.adopted is True and p.converted_at is None and retire.enrolled(s, p) is False
    assert listed(client, taken, MAC100)["locked"] == "adopted"


def test_an_undo_after_the_phone_was_removed_changes_nothing_and_the_phone_stays_removed(client, world, taken, gdms, factory, connect, eng, agent):
    sim = convert_100(world, taken, gdms, eng, agent, factory, connect)
    pid = phone_id(client, taken, MAC100)
    assert client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed"
    rotated = engine_password(eng, "100")
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "nothing"                                         # the removal closed the conversion (its old password forgotten): there is nothing to put back
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation.state).where(PasswordRotation.purpose == "takeover")).scalar_one() == "forgotten"
        assert any(a.action == "phones.password_old_forgotten" and a.detail.get("why") == "removal" for a in s.execute(select(AuditLog)).scalars())
    assert engine_password(eng, "100") == rotated
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(pid))
        assert p.state == "removed" and p.adopted is False and p.converted_at is not None


def test_an_undo_never_makes_a_later_phone_on_the_same_mac_adopted(client, world, taken, gdms, factory, connect, eng, agent):
    """Only the phones this conversion marked and that are still live go back to adopted: a removed phone stays removed, and a phone enrolled afterwards is not touched."""
    sim = convert_100(world, taken, gdms, eng, agent, factory, connect)
    with SystemSession() as s:
        old = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        old.state = "removed"                                      # removed, then the same MAC is added again by an enrollment of PhotonVox's own
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.flush()
        s.add(Phone(tenant_id=old.tenant_id, site_id=old.site_id, phone_system_id=ps.id, mac=MAC100, serial=old.serial, model="GRP2602", state="ready",
                    user_key=old.user_key, extension="100"))
        s.commit()
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "restored", out
    with SystemSession() as s:
        rows = s.execute(select(Phone).where(Phone.mac == MAC100).order_by(Phone.created_at)).scalars().all()
        assert [(p.state, p.adopted, p.converted_at is None) for p in rows] == [("removed", False, False), ("ready", False, True)]


# ---- the user ----

def test_a_converted_users_extension_may_be_removed_once_the_phone_is_gone_and_nothing_names_them_and_says_it_was_hand_built(client, world, taken, gdms, factory, connect, eng, agent):
    from app.routes.phone_system import HAND_BUILT_NOTE
    base = taken["base"]
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    try:
        key = keyed(client, base, "100")
        assert check(client, base, key).json()["code"] == "user_not_removable"
        convert_100(world, taken, gdms, eng, agent, factory, connect)
        got = check(client, base, key).json()
        assert got["ok"] is False and got["code"] == "user_has_phone" and "note" not in got              # the first thing in the way is the phone, as for any user
        pid = phone_id(client, taken, MAC100)
        assert client.delete(f"{base}/phones/{pid}", headers=auth("a-owner")).status_code == 202
        settle(connect, factory)
        got = check(client, base, key).json()
        assert got["ok"] is False and got["code"] == "user_in_use" and "menu" in got["reason"]            # the guards that protect something real stay: the menu still names them
        d = client.get(f"{base}/phone-system", headers=auth("a-owner")).json()["draft"]
        for menu in d["menus"].values():
            menu["options"] = {k: v for k, v in menu["options"].items() if v.get("user") != key}
        assert client.put(f"{base}/phone-system/draft", headers=auth("a-owner"), json={"document": d}).status_code == 200
        got = check(client, base, key).json()
        assert got == {"ok": True, "code": "", "reason": "", "note": HAND_BUILT_NOTE} and "set up by hand" in got["note"]
        assert remove_user(client, base, key).status_code == 200
        # Another hand-built user that was not converted is still refused, and says what is needed.
        other = check(client, base, keyed(client, base, "101")).json()
        assert other["ok"] is False and other["code"] == "user_not_removable" and "until Photon has taken it over" in other["reason"] and "note" not in other
    finally:
        client.app.dependency_overrides.pop(platform.get_connect, None)


def test_removing_the_phone_with_the_user_stays_for_users_the_phone_added(client, world, taken, gdms, factory, connect, eng, agent):
    """A converted phone's user was not added with the phone: the second button is not offered, and says to use the Users page."""
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    c = listed(client, taken, MAC100)
    assert c["created_user"] is False and c["user_removable"] == {"ok": False, "reason": ""}
    r = client.delete(f"{taken['base']}/phones/{c['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_not_removable" and "remove the user from the phone system's users" in r.json()["detail"]["detail"]


# ---- the safety line ----

def convert_elevator(world, taken, gdms, eng, agent, factory, connect):
    sim = PhoneSim(gdms, eng, agent, ext="701", mac=MAC701)
    out = run_apply(world, taken, sim, factory, connect, extension="701", elevator=True)
    assert out["state"] == "done", out
    return sim


def test_the_elevator_adapter_is_a_safety_line_before_and_after_it_is_converted_and_church_staff_never_remove_or_reset_it(client, world, taken, gdms, factory, connect, eng, agent):
    before = listed(client, taken, MAC701)
    assert before["adopted"] is True and before["locked"] == "safety" and before["removal"] is None            # adopted safety phone: the safety words win on the page
    r = client.delete(f"{taken['base']}/phones/{before['id']}", headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted"                                  # and the code it always had
    convert_elevator(world, taken, gdms, eng, agent, factory, connect)
    after = listed(client, taken, MAC701)
    assert after["adopted"] is False and after["converted"] is True and after["locked"] == "safety" and after["removal"] is None
    gdms.calls.clear()
    held, engine_pw = gdms.held(MAC701), engine_password(eng, "701")
    for flag in ("true", "false"):
        r = client.delete(f"{taken['base']}/phones/{after['id']}", params={"with_user": flag}, headers=auth("a-owner"))
        assert r.status_code == 409 and r.json()["detail"] == {"code": "safety_line", "detail": rules.SAFETY_LINE_SENTENCE}
    assert "emergency line" in rules.SAFETY_LINE_SENTENCE and "only by Photon staff" in rules.SAFETY_LINE_SENTENCE
    with SystemSession() as s:                                      # something queues a removal of it anyway: the steps themselves never reset it or change its password
        p = s.get(Phone, uuid.UUID(after["id"]))
        assert retire.enrolled(s, p) is True
        ps = s.get(PhoneSystem, p.phone_system_id)
        leave = retire.leaving(s, ps, p, False, phone_routes._published(s, ps))
        assert leave.safety is True and rules.leaving_refusal(leave)[1] == "safety_user" and rules.credential_plan(leave) == "safety_user"
    assert gdms.calls == [] and not gdms.reset_log and gdms.held(MAC701) == held and engine_password(eng, "701") == engine_pw
    # The user: a safety line is not removed from the Users page either.
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    try:
        c = check(client, taken["base"], keyed(client, taken["base"], "701")).json()
        assert c["ok"] is False and c["code"] in ("user_has_phone", "safety_user")
    finally:
        client.app.dependency_overrides.pop(platform.get_connect, None)


def test_a_safety_phone_staff_enrolled_through_the_add_screen_is_still_theirs_to_remove(client, world, taken, gdms, factory, connect, eng):
    got = post(client, world, taken, kind="new", name="Gate Phone")
    settle(connect, factory)
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(got["id"])).model = "HT801V2"
        s.commit()
    c = card(client, taken, got["id"])
    assert c["locked"] == "" and c["converted"] is False and c["adopted"] is False


def remove_cmd(world, connect, factory, *args):
    out = io.StringIO()
    rc = manage.main(["gdms", "remove-phone", world.a, *args], out=out, connect=connect, gdms_client=factory)
    return rc, json.loads(out.getvalue())


def test_the_operator_removes_a_converted_safety_phone_only_with_elevator_and_it_is_not_reset_or_re_keyed(client, world, taken, gdms, factory, connect, eng, agent, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    convert_elevator(world, taken, gdms, eng, agent, factory, connect)
    held, engine_pw = gdms.held(MAC701), engine_password(eng, "701")
    gdms.calls.clear()
    # No flag: the plan and the real run both refuse, in words, and nothing is asked of GDMS or changed (the web refuses the same phone, 409 safety_line).
    for extra in (["--dry-run"], []):
        rc, refused = remove_cmd(world, connect, factory, MACS["701"][0], *extra)
        assert rc == 0 and refused["refused"]["code"] == "safety_line" and "--elevator" in refused["refused"]["detail"] and "would" not in refused
        assert refused["converted"] is True and refused["adopted"] is False and refused["state"] == "ready"
    assert gdms.calls == [] and gdms.held(MAC701) == held and listed(client, taken, MAC701)["state"] == "ready"
    # With --elevator: the plan names no reset and no new password, and the removal deletes the device in GDMS only.
    rc, plan = remove_cmd(world, connect, factory, MACS["701"][0], "--elevator", "--dry-run")
    assert rc == 0 and plan["refused"] is None and plan["converted"] is True and plan["credential"]["plan"] == "safety_user" and plan["would"][0].startswith("NOT reset, password NOT changed")
    assert gdms.calls == []
    rc, done = remove_cmd(world, connect, factory, MACS["701"][0], "--elevator")
    assert rc == 0 and done["refused"] is None and done["phone_state"] == "removed" and done["credential"]["plan"] == "safety_user"
    assert not gdms.reset_log and engine_password(eng, "701") == engine_pw and ("POST", "device/delete") in gdms.calls and all(c[1] in ("oauth/token", "device/delete") for c in gdms.calls)


def test_an_adopted_safety_phone_is_still_refused_as_adopted_even_with_elevator(client, world, taken, gdms, factory, connect):
    rc, out = remove_cmd(world, connect, factory, MACS["701"][0], "--elevator", "--dry-run")
    assert rc == 0 and out["refused"]["code"] == "adopted" and out["adopted"] is True


def test_the_operators_plan_for_a_converted_phone_asks_for_the_reset_and_rotates(client, world, taken, gdms, factory, connect, eng, agent):
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    out = io.StringIO()
    assert manage.main(["gdms", "remove-phone", world.a, MACS["100"][0], "--dry-run"], out=out, connect=connect, gdms_client=factory) == 0
    plan = json.loads(out.getvalue())
    assert plan["refused"] is None and plan["converted"] is True and plan["credential"] == {"plan": "rotate", "others": 0}
    assert "factory reset" in plan["would"][0] and any("delete the GDMS SIP account PhotonVox made for 100" in w for w in plan["would"])


def test_a_safety_phone_is_known_by_its_model_alone_when_its_user_has_an_ordinary_name(client, world, taken, gdms, factory, connect, eng, agent):
    """The Elevator's fixtures hide the model path behind the user's name: an HT adapter on a user named for nothing in particular is a safety line all the same,
    adopted or converted, and a desk phone on that user is not (retire.safety_line passes the model into rules.kept_safety_line)."""
    for converted in (False, True):
        with SystemSession() as s:
            p = s.execute(select(Phone).where(Phone.mac == MAC101)).scalar_one()
            p.model, p.adopted, p.converted_at = "HT802", not converted, utcnow() if converted else None
            s.commit()
        row = listed(client, taken, MAC101)
        assert not rules.is_safety(row["user"]["name"], []) and row["locked"] == "safety" and row["removal"] is None
        r = client.delete(f"{taken['base']}/phones/{row['id']}", headers=auth("a-owner"))
        assert r.status_code == 409 and r.json()["detail"]["code"] == ("adopted" if not converted else "safety_line")
    with SystemSession() as s:
        s.execute(select(Phone).where(Phone.mac == MAC101)).scalar_one().model = "GRP2602G"
        s.commit()
    row = listed(client, taken, MAC101)
    assert row["locked"] == "" and row["converted"] is True


# ---- starting again from a template ----

def test_a_phone_system_taken_over_in_place_cannot_be_replaced_by_a_template(client, world, taken):
    body = {"template": "church", "site_id": world.a1, "location": "main", "main_number": "+17245550100", "users": "Ada Front, 100"}
    before = client.get(f"{taken['base']}/phone-system", headers=auth("a-owner")).json()["draft"]
    r = client.post(f"{taken['base']}/phone-system/draft/template", headers=auth("a-owner"), json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted" and "everything set up so far" in r.json()["detail"]["detail"]
    assert client.get(f"{taken['base']}/phone-system", headers=auth("a-owner")).json()["draft"] == before


# ---- a conversion that has not finished ----

def test_a_removal_stops_with_its_reason_while_a_conversion_of_the_extension_is_still_under_way(client, world, taken, gdms, factory, connect, eng, agent):
    """Cannot happen to a phone that is no longer adopted, but if it did the removal must not fail on the table's one-live-rotation rule: it stops, says why, and changes
    no password (the reset has been asked for and the device deleted by then, as for any step that fails later; Remove again finishes it)."""
    convert_100(world, taken, gdms, eng, agent, factory, connect)
    pid = phone_id(client, taken, MAC100)
    with SystemSession() as s:
        s.execute(select(PasswordRotation).where(PasswordRotation.purpose == "takeover")).scalar_one().state = "applying"
        s.commit()
    before = engine_password(eng, "100")
    assert client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "ready" and c["error_code"] == "rotation_pending" and "has not finished" in c["error"]
    assert engine_password(eng, "100") == before
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation).where(PasswordRotation.purpose == "removal")).first() is None
