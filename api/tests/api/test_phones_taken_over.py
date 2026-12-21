"""Enrolling phones on a phone system taken over in place (HUEPC, Hickory Church), and removing what an enrollment added (docs/GDMS.md section 4b,
ARCHITECTURE decision 35). The hand-built domain of tests/takeover_fixture.py (extensions 100, 101, 102 and 701, their SIP passwords on the engine and
nowhere in PhotonVox), the fake GDMS as the operator left HUEPC's phones (a server, accounts holding the engine's passwords, three phones adopted
read only), and the real steps: a brand-new user, a second phone for an existing user, and the removal of both, with every table of the engine
compared before and after."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select, text

from app import manage
from app.db import SystemSession
from app.engine import service
from app.gdms import credentials
from app.gdms.client import GdmsClient
from app.models import (AuditLog, EngineSecret, Enrollment, GdmsSipAccount, GdmsSite, Phone, PhoneSystem, PhoneSystemVersion)
from app.phones import enroll
from app.routes import phones as phone_routes, platform
from tests import takeover_fixture as F
from tests.api.conftest import auth
from tests.api.test_phone_system import FakeAgent
from tests.api.test_takeover import adopt, eng, instance, run, snapshot     # noqa: F401 - fixtures
from tests.fake_gdms import FakeGdms

KEY_FILE = "GDMS_HOST=www.gdms.cloud\nGDMS_CLIENT_ID={cid}\nGDMS_CLIENT_SECRET={cs}\nGDMS_USERNAME={u}\nGDMS_PASSWORD=fake password\nGDMS_ORG_ID=196883\n"
MACS = {"100": ("00:0B:82:00:01:00", "20EYZK0JA0000100"), "101": ("00:0B:82:00:01:01", "20EYZK0JA0000101"), "701": ("00:0B:82:00:07:01", "20EYZK0JA0000701")}
NEW = ("00:0B:82:ED:16:CF", "20EYZK0JA0ED16CF")
NEW2 = ("00:0B:82:A1:B2:C3", "20EYZK0JA0A1B2C3")
BASE_TABLES = ("v_extensions", "v_voicemails", "v_destinations", "v_dialplans", "v_dialplan_details", "v_ivr_menus", "v_ivr_menu_options")


class Agent(FakeAgent):
    available = True

    def __init__(self, eng):
        super().__init__(eng)
        self.regs, self.cleared = [], []

    def live(self, domain_name):
        return {"registrations": list(self.regs), "channels": []}

    def clear_cache(self, keys):
        self.cleared += list(keys)
        super().clear_cache(keys)


@pytest.fixture(autouse=True)
def reader(eng):
    """The engine's one function that reads an extension's password (engine/live/gate-ext-password.sql), as the test schema's own: the managed-domain check
    is the scratch engine's proof (engine/scratch/hfm.py), the test schema has no managed list."""
    with eng.begin() as c:
        # Columns the builder writes on a NEW extension and its box that the takeover fixture's rows (an export) never had.
        c.execute(text("alter table v_voicemails add column if not exists voicemail_recording_instructions boolean, "
                       "add column if not exists voicemail_recording_options boolean"))
        c.execute(text("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
                       "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$"))
    yield


@pytest.fixture()
def gdms():
    return FakeGdms()


@pytest.fixture()
def agent(eng):
    return Agent(eng)


@pytest.fixture()
def connect(eng, agent):
    return lambda i: (eng, agent)


@pytest.fixture()
def factory(gdms):
    return lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=lambda s: None)


def pw(ext):
    return f"sip-secret-{ext}"


@pytest.fixture()
def taken(client, world, instance, eng, connect, gdms, factory):
    """Hickory's shape: the domain adopted, its 911 address validated, published (nothing written), and GDMS as the operator left it: partner and
    customer sites, the SIP server, an account for each of 100, 101, 102 and 701 (the engine's own passwords), phones for 100, 101 and 701
    adopted read only."""
    assert adopt(client, world, instance).status_code == 201
    a = f"/tenants/{world.a}"
    loc = client.post(f"{a}/sites/{world.a1}/emergency-locations", headers=auth("a-owner"),
                      json={"key": "main", "street": "1 Church St", "city": "Hickory", "state": "PA", "zip": "15340"})
    assert loc.status_code == 201, loc.text
    assert client.post(f"/platform/emergency-locations/{loc.json()['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    assert client.post(f"{a}/phone-system/publish", headers=auth("a-owner")).status_code == 202 and run(connect) == 1
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: factory
    with SystemSession() as s:
        credentials.store(s, credentials.parse_env(KEY_FILE.format(cid=gdms.client_id, cs=gdms.client_secret, u=gdms.username)))
        s.commit()
    c = factory(credentials.credentials_from_env(credentials.parse_env(KEY_FILE.format(cid=gdms.client_id, cs=gdms.client_secret, u=gdms.username))))
    partner = c.site_add("Photon", None)
    customer = c.site_add("Hickory United EPC", partner)
    server = c.sip_server_add("HUEPC", F.DOMAIN, None, 0)
    accounts = {ext: c.sip_account_add(server, ext, pw(ext), name, voicemail="") for ext, name in (("100", "Main Office"), ("101", "Pastor"), ("102", "Office Direct"),
                                                                                    ("701", "Elevator"))}
    for ext, (mac, sn) in MACS.items():
        c.device_add(mac, sn, customer, ext)
        c.assign_line(mac, accounts[ext])
        gdms.power_on(mac)
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(customer), world.a1], out=out, gdms_client=factory) == 0
    assert [m["extension"] for m in json.loads(out.getvalue())["matched"]] == ["100", "101", "701"]
    gdms.calls.clear()
    return {"base": a, "customer": customer, "server": server, "accounts": accounts, "before": snapshot(eng)}


def add(client, base, mac_sn=NEW, confirmed=True, who="a-owner", **assign):
    return client.post(f"{base}/phones", headers=auth(who), json={"site_id": None, "mac": mac_sn[0], "serial": mac_sn[1], "assign": assign or {"kind": "none"},
                                                                  "location_confirmed": confirmed})


def post(client, world, taken, mac_sn=NEW, **assign):
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": mac_sn[0], "serial": mac_sn[1],
                                                                              "assign": assign, "location_confirmed": True})
    assert r.status_code == 202, r.text
    return r.json()


def card(client, taken, pid):
    return client.get(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).json()


def worker(connect, factory, force=True):
    """What the worker does between the request and the next look: publish what is queued, then run the enrollments that are due (with `force`,
    every queued one, as if its wait were over)."""
    with SystemSession() as s:
        service.publish_queued(s, connect)
    with SystemSession() as s:
        if force:
            for e in s.execute(select(Enrollment).where(Enrollment.state == "queued")).scalars():
                e.next_try_at = enroll.utcnow()
            s.commit()
        return enroll.run_due(s, factory, connect)


def settle(connect, factory, n=4):
    for _ in range(n):
        worker(connect, factory)


# ---- a brand-new user ----

def test_a_new_user_gets_a_phone_on_a_taken_over_phone_system_and_nothing_existing_is_touched(client, world, taken, gdms, factory, connect, eng, agent):
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    assert got["state"] == "enrolling" and got["user"]["extension"] == "103" and got["created_user"] is True
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["state"] == "ready" and c["error"] == "" and c["enrollment"]["steps"] == ["published", "site", "server", "account", "device", "line"]
    # The engine: one new extension and its voicemail box with a password and a PIN made by the adapter; every other row exactly as it was.
    with eng.connect() as conn:
        row = conn.execute(text("select extension, password, enabled, toll_allow, emergency_caller_id_number from v_extensions where extension = '103'")).mappings().one()
    assert len(row["password"]) == 24 and row["enabled"] is True and row["emergency_caller_id_number"] == "+17245550100"
    after = snapshot(eng)
    for t in BASE_TABLES:
        assert set(taken["before"][t]) <= set(after[t]), t                         # nothing that was there changed
    assert len(after["v_extensions"]) == 5 and len(after["v_voicemails"]) == 5
    assert f"directory.103@{F.DOMAIN}" in agent.cleared
    # GDMS: the one SIP server and the site HUEPC's phones are in; an account and a device added; no existing account or phone written to.
    assert len(gdms.servers) == 1 and len(gdms.sites) == 2
    writes = [op for _m, op in gdms.calls if op in ("sip/account/edit", "sip/account/delete", "device/delete", "sip/server/add", "site/add")]
    assert writes == []
    acct = next(a for a in gdms.accounts.values() if a["sipUserId"] == "103")
    with SystemSession() as s:
        secret = s.get(EngineSecret, (uuid.UUID(s.execute(select(PhoneSystem.id)).scalar_one().hex), "extension:103"))
        from app import crypto
        assert acct["sipAuthenticationPassword"] == crypto.unseal(secret.sealed) == row["password"]
        assert acct["voiceMailAccessNumber"] == "*97"                            # the phone's voicemail key works from the first power-up (docs/GDMS.md)
        dev = gdms.devices["000B82ED16CF"]
        assert dev["siteId"] == taken["customer"] and dev["lines"] == {1: next(i for i, a in gdms.accounts.items() if a["sipUserId"] == "103")}
        assert s.execute(select(GdmsSite).where(GdmsSite.site_id == uuid.UUID(world.a1))).scalar_one().gdms_site_id == taken["customer"]
        assert s.execute(select(GdmsSipAccount.origin).where(GdmsSipAccount.extension == "103")).scalar_one() == "created"
    # Status: online in GDMS, then registered on the engine.
    gdms.power_on(NEW[0])
    agent.regs = [{"extension": "103", "agent": "Grandstream GRP2602G"}]
    with SystemSession() as s:
        for p in s.execute(select(Phone)).scalars():
            p.status_due_at = enroll.utcnow()
        s.commit()
        enroll.refresh_status(s, factory, connect)
    assert card(client, taken, got["id"])["steps"] == {"added": True, "online": True, "registered": True}


def engine_state(eng):
    return snapshot(eng)


def gdms_state(g):
    """Everything GDMS holds, as plain data (no password in it: only whether one is set, by the account)."""
    return {"sites": {i: (s["siteName"], s["parent"]) for i, s in g.sites.items()}, "servers": sorted(g.servers),
            "accounts": {i: (a["sipUserId"], a["displayName"]) for i, a in g.accounts.items()},
            "devices": {m: (d["siteId"], dict(d["lines"])) for m, d in g.devices.items()}}


# ---- the add screen: where the phone must sit ----

def test_the_scan_screen_says_where_the_phone_must_sit_and_that_the_system_was_taken_over(client, world, taken):
    got = client.get(f"{taken['base']}/phones/setup", params={"site_id": world.a1}, headers=auth("a-owner")).json()
    assert {s["id"]: s["ready"] for s in got["sites"]}[world.a1] is True and got["address"] == "1 Church St, Hickory, PA 15340" and got["taken_over"] is True
    assert sorted(u["extension"] for u in got["users"]) == ["100", "101", "102", "701"] and got["next_extension"] == "103"


def test_a_phone_is_refused_until_the_person_confirms_it_will_sit_at_the_sites_address(client, world, taken, gdms):
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW[0], "serial": NEW[1], "assign": {"kind": "none"}})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "confirm_location" and "address" in r.json()["detail"]["detail"]
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW[0], "serial": NEW[1], "assign": {"kind": "none"},
                                                                              "location_confirmed": False})
    assert r.status_code == 422 and gdms.calls == []
    pid = post(client, world, taken, kind="none")["id"]
    with SystemSession() as s:
        assert s.get(Phone, uuid.UUID(pid)).location_confirmed is True
        a = s.execute(select(AuditLog).where(AuditLog.action == "phone.add_requested")).scalars().one()
        assert a.detail["location_confirmed"] is True and a.detail["address"] == "1 Church St, Hickory, PA 15340" and a.detail["taken_over"] is True


# ---- an existing user: a second phone on the account GDMS already has ----

def test_a_second_phone_for_an_existing_user_reuses_the_account_and_never_reads_the_password(client, world, taken, gdms, factory, connect, eng, monkeypatch):
    from app.engine import passwords
    monkeypatch.setattr(passwords, "read", lambda *a, **k: pytest.fail("the engine's password was read although GDMS already had the account"))
    got = post(client, world, taken, kind="user", user="u-101")
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["state"] == "ready" and c["user"]["extension"] == "101" and c["created_user"] is False
    assert c["enrollment"]["steps"] == ["published", "site", "server", "account", "device", "line"]
    ops = [op for _m, op in gdms.calls if op not in ("oauth/token",)]
    assert "sip/account/edit" not in ops and "sip/account/add/single" not in ops and "sip/server/add" not in ops and "site/add" not in ops
    assert gdms.devices["000B82ED16CF"]["lines"] == {1: taken["accounts"]["101"]} and gdms.devices[MACS["101"][0].replace(":", "")]["lines"] == {1: taken["accounts"]["101"]}
    assert len(gdms.accounts) == 4 and gdms.accounts[taken["accounts"]["101"]]["sipAuthenticationPassword"] == pw("101")
    assert gdms.accounts[taken["accounts"]["101"]]["voiceMailAccessNumber"] == ""   # the account GDMS already had is left exactly as it was
    assert snapshot(eng) == taken["before"]                                       # the engine is not touched at all
    with SystemSession() as s:
        row = s.execute(select(GdmsSipAccount).where(GdmsSipAccount.extension == "101")).scalar_one()
        assert row.origin == "existing" and row.secret_hash == "" and row.gdms_account_id == taken["accounts"]["101"]
        assert s.execute(select(EngineSecret)).first() is None                   # no password is kept for a hand-built extension


def test_an_existing_user_whose_account_gdms_lacks_gets_one_with_the_engines_password_which_is_kept_nowhere(client, world, taken, gdms, factory, connect, eng):
    del gdms.accounts[taken["accounts"]["102"]]
    got = post(client, world, taken, kind="user", user="u-102")
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "ready"
    acct = next(a for a in gdms.accounts.values() if a["sipUserId"] == "102")
    assert acct["sipAuthenticationPassword"] == pw("102")                        # the engine's own, as read through the one function
    assert acct["voiceMailAccessNumber"] == "*97"                                # made by PhotonVox, so it carries the voicemail code
    assert snapshot(eng) == taken["before"]
    with SystemSession() as s:
        row = s.execute(select(GdmsSipAccount).where(GdmsSipAccount.extension == "102")).scalar_one()
        assert row.origin == "created" and row.secret_hash == enroll.secret_hash(pw("102"))
        assert s.execute(select(EngineSecret)).first() is None


def test_without_the_engines_reader_an_account_gdms_lacks_cannot_be_made_and_the_phone_says_so_plainly(client, world, taken, gdms, factory, connect, eng, caplog):
    del gdms.accounts[taken["accounts"]["102"]]
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    got = post(client, world, taken, kind="user", user="u-102")
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and c["error_code"] == "no_credential" and "needs a one-time setup by Photon" in c["error"] and "Photon has been told" not in c["error"]
    assert pw("102") not in caplog.text and pw("102") not in json.dumps(c)


# ---- removal ----

def test_a_new_user_and_their_phone_are_removed_and_hickory_is_exactly_as_before(client, world, taken, gdms, factory, connect, eng):
    before_gdms = gdms_state(gdms)
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "ready" and card(client, taken, got["id"])["user_removable"] == {"ok": True, "reason": ""}
    assert snapshot(eng) != taken["before"] and gdms_state(gdms) != before_gdms
    r = client.delete(f"{taken['base']}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 202, r.text
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["state"] == "removed" and c["error"] == ""
    assert snapshot(eng) == taken["before"]                                       # every row of every table the adapter writes: as before
    assert gdms_state(gdms) == before_gdms                                        # the device, the account: gone; the rest untouched
    with SystemSession() as s:
        assert s.execute(select(EngineSecret)).first() is None and s.execute(select(GdmsSipAccount)).first() is None
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert "u-visiting-speaker" not in (ps.draft or {}).get("users", {})
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one()
        assert sorted(v.document["users"]) == ["u-100", "u-101", "u-102", "u-701"]
        e = s.execute(select(Enrollment).where(Enrollment.kind == "remove")).scalar_one()
        assert e.state == "done" and e.with_user is True and e.steps == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted", "account_deleted", "records"]
        assert {a.action for a in s.execute(select(AuditLog)).scalars()} >= {"phone.removed_in_gdms", "phone.user_removed"}
    # The extension number is free again: the next new user gets it, and it enrolls like the first.
    again = post(client, world, taken, NEW2, kind="new", name="Another Visitor")
    assert again["user"]["extension"] == "103"
    settle(connect, factory)
    assert card(client, taken, again["id"])["state"] == "ready"


def test_removing_a_second_phone_deletes_only_the_device_and_the_desk_phones_account_stays(client, world, taken, gdms, factory, connect, eng):
    got = post(client, world, taken, kind="user", user="u-101")
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["user_removable"]["ok"] is False
    r = client.delete(f"{taken['base']}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_not_removable"
    assert client.delete(f"{taken['base']}/phones/{got['id']}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "removed"
    assert "000B82ED16CF" not in gdms.devices and gdms.devices[MACS["101"][0].replace(":", "")]["lines"] == {1: taken["accounts"]["101"]}
    assert taken["accounts"]["101"] in gdms.accounts and snapshot(eng) == taken["before"]
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount.origin)).scalar_one() == "existing"      # still recorded: the desk phone's account is never deleted by us


def test_a_removal_never_takes_a_user_who_was_there_before_or_whom_another_phone_uses(client, world, taken, gdms, factory, connect, eng):
    base = taken["base"]
    adopted = next(p for p in client.get(f"{base}/phones", headers=auth("a-owner")).json() if p["adopted"])
    for flag in ("true", "false"):
        r = client.delete(f"{base}/phones/{adopted['id']}", params={"with_user": flag}, headers=auth("a-owner"))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted"
    # A phone added "for a user" never owns that user, even for an original extension, and the check is made again when the step runs.
    got = post(client, world, taken, kind="user", user="u-100")
    settle(connect, factory)
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(got["id"])).created_user = True            # as if a bug or a hand edit said so
        s.commit()
    r = client.delete(f"{base}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_not_removable"
    with SystemSession() as s:
        e = Enrollment(tenant_id=s.get(Phone, uuid.UUID(got["id"])).tenant_id, phone_id=uuid.UUID(got["id"]), kind="remove", with_user=True)
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and e.error_code == "user_not_removable"
    assert "000B82ED16CF" in gdms.devices and snapshot(eng) == taken["before"]        # nothing was touched, not even the device
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert enroll.hand_built(ps, "100") and enroll.original_extension(ps, "100") and not enroll.original_extension(ps, "103") and not enroll.hand_built(ps, "103")


def test_a_user_a_ring_group_names_is_not_removed_with_their_phone(client, world, taken, gdms, factory, connect, eng):
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    settle(connect, factory)
    with SystemSession() as s:                                                 # someone added them to a group after: the published document names them
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = json.loads(json.dumps(v.document))
        doc["groups"]["visitors"] = {"members": ["u-visiting-speaker"], "strategy": "simultaneous", "ring_seconds": 25}
        v.document = doc
        s.commit()
    r = client.delete(f"{taken['base']}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_in_use"
    removable = card(client, taken, got["id"])["user_removable"]
    assert removable["ok"] is False and removable["reason"].startswith("The user cannot be removed")


def start_new(client, world, taken, connect, factory):
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "ready"
    return got["id"]


def remove(client, taken, pid):
    r = client.delete(f"{taken['base']}/phones/{pid}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 202, r.text


def test_a_removal_that_stops_part_way_says_where_and_removing_again_finishes_it(client, world, taken, gdms, factory, connect, eng):
    before = gdms_state(gdms)
    pid = start_new(client, world, taken, connect, factory)
    gdms.fail.append(("sip/account/delete", 50005))                           # GDMS refuses the account's deletion (not a passing fault)
    remove(client, taken, pid)
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "ready" and c["error"].startswith("Removal stopped: ") and c["error"].endswith("Remove it again to finish.")
    assert c["enrollment"]["removal_stopped"] is True and c["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    assert snapshot(eng) == taken["before"]                                    # the engine part had finished: the extension is gone already
    assert "000B82ED16CF" not in gdms.devices and any(a["sipUserId"] == "103" for a in gdms.accounts.values())       # the account is what is left
    remove(client, taken, pid)                                                 # again: each step looks at what is there and does what is left
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "removed" and c["error"] == "" and snapshot(eng) == taken["before"] and gdms_state(gdms) == before


def test_a_gdms_that_does_not_answer_is_retried_by_the_worker_and_the_removal_continues_where_it_stopped(client, world, taken, gdms, factory, connect, eng):
    before = gdms_state(gdms)
    pid = start_new(client, world, taken, connect, factory)
    gdms.fail.extend([("sip/account/delete", "down")] * 3)
    remove(client, taken, pid)                                                  # (the request's own first try: the device, then the user's publish queued)
    worker(connect, factory)                                                    # the publish ran; GDMS does not answer the account's deletion: backs off
    c = card(client, taken, pid)
    assert c["state"] == "removing" and c["enrollment"]["retrying"] is True and c["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed" and gdms_state(gdms) == before and snapshot(eng) == taken["before"]


def test_a_removal_publish_the_engine_does_not_finish_leaves_the_user_and_can_be_done_again(client, world, taken, gdms, factory, connect, eng, agent):
    pid = start_new(client, world, taken, connect, factory)
    agent.fail_cache_after = agent.calls.count("cache")                       # the engine's cache clear fails: the publish fails and puts the last version back
    remove(client, taken, pid)
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "ready" and "could not be published" in c["error"] and c["enrollment"]["steps"] == ["line_cleared", "reset_requested"]
    with eng.connect() as conn:
        assert conn.execute(text("select count(*) from v_extensions where extension = '103'")).scalar() == 1     # the extension is still there
    agent.fail_cache_after = None
    remove(client, taken, pid)
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed" and snapshot(eng) == taken["before"]


def test_a_removal_waits_for_a_publish_in_progress_and_never_queues_two(client, world, taken, gdms, factory, connect):
    pid = start_new(client, world, taken, connect, factory)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = service.queue(s, ps, s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one().document, None, "x")
        s.commit()
        busy_number = v.number
    remove(client, taken, pid)
    with SystemSession() as s:                                                 # the worker's first look: a version is queued, so the removal waits
        e = s.execute(select(Enrollment).where(Enrollment.kind == "remove")).scalar_one()
        e.next_try_at = enroll.utcnow()
        s.commit()
        enroll.run_due(s, factory, connect)
        assert s.get(Enrollment, e.id).wait_version is None and s.get(Enrollment, e.id).state == "queued"
    settle(connect, factory, 6)
    with SystemSession() as s:
        numbers = sorted(n for (n,) in s.execute(select(PhoneSystemVersion.number)))
        assert numbers[-1] == busy_number + 1 and card(client, taken, pid)["state"] == "removed"


def test_other_organizations_and_site_limited_people_cannot_remove_what_is_not_theirs(client, world, taken, gdms, factory, connect):
    pid = start_new(client, world, taken, connect, factory)
    for who in ("b-owner", "stranger"):
        r = client.delete(f"{taken['base']}/phones/{pid}", params={"with_user": "true"}, headers=auth(who))
        assert r.status_code in (403, 404)
    assert card(client, taken, pid)["state"] == "ready" and any(a["sipUserId"] == "103" for a in gdms.accounts.values())


# ---- the operator's removal (python -m app.manage gdms remove-phone) ----

def op(world, *args, rc=0, connect=None, factory=None):
    out = io.StringIO()
    code = manage.main(["gdms", "remove-phone", world.a, *args], out=out, connect=connect, gdms_client=factory)
    assert code == rc
    return json.loads(out.getvalue())


def test_the_operators_dry_run_says_what_removal_would_do_and_changes_nothing(client, world, taken, gdms, factory, connect, eng, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    pid = start_new(client, world, taken, connect, factory)
    mid_engine, mid_gdms = snapshot(eng), gdms_state(gdms)
    plan = op(world, NEW[0], "--with-user", "--dry-run", connect=connect, factory=factory)
    assert plan["refused"] is None and plan["dry_run"] is True and plan["user"] == {"name": "Visiting Speaker", "extension": "103"}
    assert len(plan["would"]) == 7 and plan["voicemail_messages"] == "not readable with this login" and "extension 103" in plan["would"][1]
    assert "factory reset" in plan["would"][0] and plan["credential"] == {"plan": "user_removed", "others": 0}
    assert "password" not in json.dumps(plan).lower().replace("the stored password and pin", "")
    assert snapshot(eng) == mid_engine and gdms_state(gdms) == mid_gdms and card(client, taken, pid)["state"] == "ready"
    # A user the phone was not added with is refused in the plan, with the reason, and nothing is queued.
    other = post(client, world, taken, NEW2, kind="user", user="u-101")
    settle(connect, factory)
    plan = op(world, NEW2[0], "--with-user", "--dry-run", connect=connect, factory=factory)
    assert plan["refused"]["code"] == "user_not_removable" and "would" not in plan
    assert op(world, NEW2[0], "--with-user", connect=connect, factory=factory)["refused"]["code"] == "user_not_removable"
    assert card(client, taken, other["id"])["state"] == "ready"
    with pytest.raises(SystemExit):
        op(world, "000B82FFFFFF", "--dry-run", connect=connect, factory=factory)


def test_the_operator_removes_a_phone_and_its_user_and_hickory_is_as_before(client, world, taken, gdms, factory, connect, eng, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    before_gdms = gdms_state(gdms)
    start_new(client, world, taken, connect, factory)
    done = op(world, NEW[0].replace(":", "").lower(), "--with-user", connect=connect, factory=factory)
    assert done["state"] == "done" and done["phone_state"] == "removed" and done["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted", "account_deleted", "records"]
    assert snapshot(eng) == taken["before"] and gdms_state(gdms) == before_gdms
    with SystemSession() as s:
        assert "phone.remove_requested" in {a.action for a in s.execute(select(AuditLog)).scalars()}
    # Run again: the phone is gone, and the operator is told so.
    with pytest.raises(SystemExit):
        op(world, NEW[0], "--with-user", connect=connect, factory=factory)


def fill_box(eng, extension="103"):
    with eng.begin() as c:                                                      # the box has a message (the test schema's own table)
        c.execute(text("create table if not exists v_voicemail_messages (voicemail_message_uuid uuid, voicemail_uuid uuid)"))
        c.execute(text("insert into v_voicemail_messages select gen_random_uuid(), voicemail_uuid from v_voicemails where voicemail_id = :e"), {"e": extension})


def test_a_voicemail_box_with_messages_is_refused_at_the_request_before_anything_is_deleted(client, world, taken, gdms, factory, connect, eng):
    pid = start_new(client, world, taken, connect, factory)
    mid_gdms, mid_engine = gdms_state(gdms), snapshot(eng)
    fill_box(eng)
    r = client.delete(f"{taken['base']}/phones/{pid}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "voicemail_not_empty" and "1 message" in r.json()["detail"]["detail"]
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["state"] == "ready" and c["error"] == "" and "000B82ED16CF" in gdms.devices              # nothing was queued, nothing deleted
    with SystemSession() as s:
        assert s.execute(select(Enrollment).where(Enrollment.kind == "remove")).first() is None
    assert gdms_state(gdms) == mid_gdms and len(snapshot(eng)["v_voicemails"]) == len(mid_engine["v_voicemails"])
    plan = op(world, NEW[0], "--with-user", "--dry-run", connect=connect, factory=factory)
    assert plan["voicemail_messages"] == 1 and plan["refused"]["code"] == "voicemail_not_empty"
    with eng.begin() as conn:
        conn.execute(text("delete from v_voicemail_messages"))
    remove(client, taken, pid)
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed"
    with eng.begin() as conn:
        conn.execute(text("drop table v_voicemail_messages"))


def test_a_message_that_arrives_after_the_request_stops_the_removal_before_the_phone_is_deleted(client, world, taken, gdms, factory, connect, eng):
    pid = start_new(client, world, taken, connect, factory)
    fill_box(eng)                                                               # (after the request: the step looks again)
    with SystemSession() as s:
        e = Enrollment(tenant_id=s.get(Phone, uuid.UUID(pid)).tenant_id, phone_id=uuid.UUID(pid), kind="remove", with_user=True)
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and e.error_code == "voicemail_not_empty" and e.steps == []
    assert "000B82ED16CF" in gdms.devices and card(client, taken, pid)["state"] == "ready"        # the phone is still in GDMS: nothing irreversible happened
    with eng.begin() as conn:
        conn.execute(text("drop table v_voicemail_messages"))


def test_plain_remove_after_a_removal_with_the_user_stopped_still_finishes_the_user(client, world, taken, gdms, factory, connect, eng):
    before = gdms_state(gdms)
    pid = start_new(client, world, taken, connect, factory)
    gdms.fail.append(("sip/account/delete", 50005))
    remove(client, taken, pid)
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["enrollment"]["removal_stopped"] is True and c["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    r = client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner"))                    # the plain button: still the user's removal that is finished
    assert r.status_code == 202, r.text
    settle(connect, factory)
    assert card(client, taken, pid)["state"] == "removed"
    assert gdms_state(gdms) == before and snapshot(eng) == taken["before"]                         # no orphan GDMS account
    with SystemSession() as s:
        assert s.execute(select(EngineSecret)).first() is None and s.execute(select(GdmsSipAccount)).first() is None
        last = s.execute(select(Enrollment).where(Enrollment.kind == "remove").order_by(Enrollment.created_at.desc())).scalars().first()
        assert last.with_user is True and last.steps[-3:] == ["credential_done", "account_deleted", "records"]
    # A removal of the phone alone that stopped is not turned into one with the user.
    again = post(client, world, taken, NEW2, kind="user", user="u-101")
    settle(connect, factory)
    gdms.fail.append(("device/delete", 50005))
    assert client.delete(f"{taken['base']}/phones/{again['id']}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    with SystemSession() as s:
        assert enroll.stopped_with_user(s, s.get(Phone, uuid.UUID(again["id"]))) is False


def test_a_failed_add_then_remove_with_the_user_leaves_the_user_out_of_the_builders_draft_too(client, world, taken, gdms, factory, connect, eng, agent):
    got = post(client, world, taken, kind="new", name="Visiting Speaker")
    agent.fail_cache_after = agent.calls.count("cache")                         # the add's publish fails (the engine's cache clear), and the last version is put back
    settle(connect, factory)
    c = card(client, taken, got["id"])
    assert c["state"] == "failed" and "could not be published" in c["error"] and c["user_removable"]["ok"] is True
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert "u-visiting-speaker" in ps.draft["users"]                          # the add put them in the draft; the publish never took them
    agent.fail_cache_after = None
    remove(client, taken, got["id"])
    settle(connect, factory)
    assert card(client, taken, got["id"])["state"] == "removed"
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert "u-visiting-speaker" not in ps.draft["users"]                      # the next publish of the draft would have made extension 103 on Hickory's engine
    assert snapshot(eng) == taken["before"]
    again = post(client, world, taken, NEW2, kind="new", name="Another Visitor")
    assert again["user"]["extension"] == "103"                                    # the number is free


def test_no_second_phone_goes_on_a_safety_user_or_a_user_who_is_being_removed(client, world, taken, gdms, factory, connect, eng):
    users = {u["extension"]: u for u in client.get(f"{taken['base']}/phones/setup", params={"site_id": world.a1}, headers=auth("a-owner")).json()["users"]}
    assert users["701"]["restricted"] == "safety" and users["100"]["restricted"] == "" and users["100"]["own_number"] == ""
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW[0], "serial": NEW[1],
                                                                            "assign": {"kind": "user", "user": "u-701"}, "location_confirmed": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "safety_user"
    with SystemSession() as s:
        assert s.execute(select(Phone).where(Phone.mac == "000B82ED16CF")).first() is None
    # A user whose removal (with their phone) is stopped: no phone is added for them until it is finished.
    pid = start_new(client, world, taken, connect, factory)
    gdms.fail.append(("sip/account/delete", 50005))
    remove(client, taken, pid)
    settle(connect, factory)
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW2[0], "serial": NEW2[1],
                                                                            "assign": {"kind": "user", "user": "u-visiting-speaker"}, "location_confirmed": True})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_user"            # already out of the published phone system
    with SystemSession() as s:                                                   # (the user has already left the published document: put them back to see the rule itself)
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = json.loads(json.dumps(v.document))
        doc["users"]["u-visiting-speaker"] = {"name": "Visiting Speaker", "site": world.a1, "extension": "103"}
        v.document = doc
        s.commit()
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW2[0], "serial": NEW2[1],
                                                                            "assign": {"kind": "user", "user": "u-visiting-speaker"}, "location_confirmed": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_leaving"
    got = client.get(f"{taken['base']}/phones/setup", params={"site_id": world.a1}, headers=auth("a-owner")).json()
    assert {u["extension"]: u["restricted"] for u in got["users"]}["103"] == "leaving"


def test_the_address_a_911_call_shows_is_the_users_own_numbers_when_they_have_one(client, world, taken, gdms, factory, connect, eng):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = json.loads(json.dumps(v.document))
        doc["numbers"]["+17245550777"] = {"site": world.a1, "open": {"user": "u-100"}}
        doc["users"]["u-line"] = {"name": "Annex line", "site": world.a1, "extension": "300", "caller_id": "+17245550777"}          # a number the phone system holds, at this site
        doc["users"]["u-odd"] = {"name": "Odd line", "site": world.a1, "extension": "301", "caller_id": "+17245550888"}              # a number it does not hold
        doc["users"]["u-elsewhere"] = {"name": "Other site", "site": world.a2, "extension": "400"}                                   # at another site: not offered here
        v.document = doc
        ps.draft = doc                                                     # the draft has them too: a user only in the published version is one a Remove took off the page
        s.commit()
    got = client.get(f"{taken['base']}/phones/setup", params={"site_id": world.a1}, headers=auth("a-owner")).json()
    users = {u["extension"]: u for u in got["users"]}
    assert users["300"]["own_number"] == "+17245550777" and users["300"]["address"] == "1 Church St, Hickory, PA 15340" and users["300"]["restricted"] == ""
    assert users["301"]["own_number"] == "+17245550888" and users["301"]["address"] == "" and users["301"]["restricted"] == "address_unknown"
    assert users["100"]["address"] == "1 Church St, Hickory, PA 15340" and "400" not in users
    r = client.post(f"{taken['base']}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": NEW[0], "serial": NEW[1],
                                                                            "assign": {"kind": "user", "user": "u-odd"}, "location_confirmed": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "address_unknown"
    ok = post(client, world, taken, NEW2, kind="user", user="u-line")
    with SystemSession() as s:
        rec = next(a for a in s.execute(select(AuditLog)).scalars() if a.action == "phone.add_requested" and a.target_id == ok["id"])
        assert rec.detail["address"] == "1 Church St, Hickory, PA 15340" and rec.detail["own_number"] == "+17245550777"


def test_who_asked_for_a_removal_is_named_by_its_publish_and_its_audit_records(client, world, taken, gdms, factory, connect, eng):
    pid = start_new(client, world, taken, connect, factory)
    remove(client, taken, pid)
    settle(connect, factory)
    with SystemSession() as s:
        e = s.execute(select(Enrollment).where(Enrollment.kind == "remove")).scalar_one()
        assert e.requested_by is not None and e.requested_by_label
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.note.like("user Visiting Speaker removed%"))).scalar_one()
        assert v.created_by == e.requested_by and v.created_by_label == e.requested_by_label
        rows = [a for a in s.execute(select(AuditLog)).scalars() if a.action in ("phone.removed_in_gdms", "phone.user_removed")]
        assert len(rows) == 2 and all(a.actor_person_id == e.requested_by and a.actor_label == e.requested_by_label and a.actor_source == "direct" for a in rows)
    # The operator's removal is the operator's, not the adder's.
    start_new_2 = post(client, world, taken, NEW2, kind="new", name="Another Visitor")
    settle(connect, factory)
    done = op(world, NEW2[0], "--with-user", connect=connect, factory=factory)
    assert done["state"] == "done"
    with SystemSession() as s:
        e = s.execute(select(Enrollment).where(Enrollment.phone_id == uuid.UUID(start_new_2["id"]), Enrollment.kind == "remove")).scalar_one()
        assert e.requested_by is None and e.requested_by_label == "operator (app.manage)"
        rows = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "phone.user_removed" and a.target_id == start_new_2["id"]]
        assert rows[0].actor_label == "operator (app.manage)" and rows[0].actor_source == "platform" and rows[0].actor_person_id is None
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.note.like("user Another Visitor removed%"))).scalar_one()
        assert v.created_by is None and v.created_by_label == "operator (app.manage)"


def test_the_operator_finishes_a_removal_with_the_user_that_stopped_after_the_user_left_even_without_the_flag(client, world, taken, gdms, factory, connect, eng, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    before = gdms_state(gdms)
    pid = start_new(client, world, taken, connect, factory)
    gdms.fail.append(("sip/account/delete", 50005))
    remove(client, taken, pid)
    settle(connect, factory)
    assert card(client, taken, pid)["enrollment"]["removal_stopped"] is True
    plan = op(world, NEW[0], "--dry-run", connect=connect, factory=factory)                  # no --with-user: it is the stopped removal's, and the plan says so
    assert plan["with_user"] is True and plan["refused"] is None and plan["user"] is None and len(plan["would"]) == 1
    done = op(world, NEW[0], connect=connect, factory=factory)
    assert done["state"] == "done" and done["phone_state"] == "removed" and done["steps"][-3:] == ["credential_done", "account_deleted", "records"]
    assert gdms_state(gdms) == before and snapshot(eng) == taken["before"]
