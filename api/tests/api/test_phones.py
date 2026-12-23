"""Step 4's demo slice end to end: a published phone system, Photon's GDMS connection (the fake GDMS, tests/fake_gdms.py), a phone added by MAC
and serial for a user, a new user or nobody, its card going added -> online in GDMS -> registered on the engine, GDMS's refusals said plainly,
retries that continue where they stopped, removal, the push receiver, and every route's tenant isolation and site scope."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession
from app.gdms import credentials
from app.gdms.client import GdmsClient
from app.models import AuditLog, EngineSecret, Enrollment, GdmsConnection, Phone, PhoneSystemVersion
from app.phones import enroll
from app.routes import phones as phone_routes
from app.routes import platform
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, FakeAgent, built, eng, ps_row, run   # noqa: F401 - fixtures
from tests.fake_gdms import FakeGdms

MAC, SN = "00:0B:82:ED:16:CF", "20EYZK0JA0ED16CF"
MAC2, SN2 = "000B82A1B2C3", "20EYZK0JA0A1B2C3"
KEY_FILE = "GDMS_HOST=www.gdms.cloud\nGDMS_CLIENT_ID={cid}\nGDMS_CLIENT_SECRET={cs}\nGDMS_USERNAME={u}\nGDMS_PASSWORD=fake password\nGDMS_ORG_ID=196883\n"


class LiveAgent(FakeAgent):
    """vox-agent for these tests: the publish's checks as in test_phone_system, and `live` answers the registrations a test sets."""
    available = True

    def __init__(self, eng):
        super().__init__(eng)
        self.regs, self.live_fails = [], False

    def live(self, domain_name):
        if self.live_fails:
            raise RuntimeError("agent down")
        return {"registrations": list(self.regs)}


@pytest.fixture(autouse=True)
def extension_password_reader(eng):
    """The engine's one function that reads an extension's password (engine/live/gate-ext-password.sql), as the test schema's own: a removal that changes the
    password of an extension that stays reads it (app/phones/retire.py), compares and writes it (app/engine/passwords.py)."""
    with eng.begin() as c:
        c.execute(text("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
                       "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$"))
    yield


@pytest.fixture()
def gdms():
    return FakeGdms()


@pytest.fixture()
def agent(eng):
    return LiveAgent(eng)


@pytest.fixture()
def connect(eng, agent):
    return lambda instance: (eng, agent)


@pytest.fixture()
def factory(gdms):
    return lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=lambda s: None)


def key_file(g):
    return KEY_FILE.format(cid=g.client_id, cs=g.client_secret, u=g.username)


@pytest.fixture()
def published(client, world, built, connect, factory):
    """Cedar Works' phone system published (Ada 100 and Ben 101 at the main office, whose 911 address is validated; the annex has none)."""
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202
    assert run(connect) == 1 and ps_row(world).published_version == 1
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: factory
    client.app.dependency_overrides[platform.get_connect] = lambda: connect          # a removal reads and changes the extension's password on the engine
    return built


@pytest.fixture()
def connected(published, gdms):
    """Photon's GDMS connection stored; returns the push token (shown only here, as `gdms push` would hand it to GDMS)."""
    with SystemSession() as s:
        _row, token = credentials.store(s, credentials.parse_env(key_file(gdms)))
        s.commit()
    return token


def add(client, base, who="tech", mac=MAC, sn=SN, site=None, confirmed=True, **assign):
    return client.post(f"{base}/phones", headers=auth(who), json={"site_id": site, "mac": mac, "serial": sn, "assign": assign or {"kind": "none"},
                                                                  "location_confirmed": confirmed})


def phone_row(pid):
    with SystemSession() as s:
        return s.get(Phone, uuid.UUID(pid))


def due(factory, connect, world=None):
    """Make every live phone due and run the status job, as the worker would."""
    with SystemSession() as s:
        for p in s.execute(select(Phone)).scalars():
            p.status_due_at = enroll.utcnow()
        s.commit()
        return enroll.refresh_status(s, factory, connect)


# ---- the scan screen ----

def test_the_scan_screen_says_which_sites_can_take_phones_and_why_not_before_any_scan(client, world, built, connect, factory, gdms):
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: factory
    got = client.get(f"{built}/phones/setup", params={"site_id": world.a1}, headers=auth("tech")).json()
    assert {s["id"]: s["code"] for s in got["sites"]}[world.a1] == "not_published" and got["site"] == world.a1 and got["users"] == []
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    sites = {s["id"]: s for s in client.get(f"{built}/phones/setup", headers=auth("tech")).json()["sites"]}
    assert sites[world.a1]["code"] == "no_gdms" and sites[world.a2]["code"] == "no_emergency_address" and "911" in sites[world.a2]["reason"]
    with SystemSession() as s:
        credentials.store(s, credentials.parse_env(key_file(gdms)))
        s.commit()
    got = client.get(f"{built}/phones/setup", params={"site_id": world.a1}, headers=auth("tech")).json()
    assert {s["id"]: s["ready"] for s in got["sites"]} == {world.a1: True, world.a2: False}
    assert got["site"] == world.a1 and [u["extension"] for u in got["users"]] == ["100", "101"] and got["next_extension"] == "102"
    assert client.get(f"{built}/phones/setup", params={"site_id": str(uuid.uuid4())}, headers=auth("tech")).json()["site"] is None


def test_a_site_without_a_validated_911_address_gets_no_phone(client, world, connected):
    r = add(client, f"/tenants/{world.a}", site=world.a2)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_emergency_address"


# ---- adding ----

def test_a_phone_for_a_user_is_added_online_and_registered(client, world, connected, gdms, factory, connect, agent):
    base = f"/tenants/{world.a}"
    r = add(client, base, site=world.a1, kind="user", user="u-ada-front")
    assert r.status_code == 202, r.text
    pid = r.json()["id"]
    got = client.get(f"{base}/phones/{pid}", headers=auth("tech")).json()     # the background task ran after the answer
    assert got["state"] == "ready" and got["steps"] == {"added": True, "online": False, "registered": False}
    assert got["user"] == {"key": "u-ada-front", "name": "Ada Front", "extension": "100"} and got["mac"] == MAC and got["warnings"] == []
    assert got["enrollment"]["steps"] == ["published", "site", "server", "account", "device", "line"]
    # What GDMS now holds: Cedar Works > Main office, the SIP server (the domain), Ada's account with the extension's own password, line 1.
    ps = ps_row(world)
    names = {i: (s["siteName"], s["parent"]) for i, s in gdms.sites.items()}
    org = next(i for i, (n, p) in names.items() if n == "Cedar Works" and p is None)
    assert any(n == "Main office" and p == org for n, p in names.values())
    (server,) = gdms.servers.values()
    assert server["sipServer"] == ps.domain_name
    (acct_id, acct), = gdms.accounts.items()
    with SystemSession() as s:
        pw = crypto.unseal(s.get(EngineSecret, (ps.id, "extension:100")).sealed)
    assert acct["sipUserId"] == "100" and acct["sipAuthenticationPassword"] == pw and acct["displayName"] == "Ada Front"
    assert gdms.devices["000B82ED16CF"]["lines"] == {1: acct_id}
    assert pw not in json.dumps(got) and pw not in json.dumps(client.get(f"{base}/phones", headers=auth("tech")).json())
    # Plugged in: GDMS sees it online, then the engine sees its registration.
    assert due(factory, connect) == 1 and phone_row(pid).gdms["status"] == "offline"
    push = gdms.power_on(MAC)
    r = client.post(f"/integrations/gdms/v1/notify/{connected}", json=push)
    assert r.status_code == 200 and r.json() == {"ok": True, "phones": 1}
    with SystemSession() as s:
        assert enroll.refresh_status(s, factory, connect) == 1
    got = client.get(f"{base}/phones/{pid}", headers=auth("tech")).json()
    assert got["steps"] == {"added": True, "online": True, "registered": False} and got["model"] == "GRP2602"
    agent.regs = [{"extension": "101", "agent": "Grandstream GRP2602G"}, {"extension": "100", "agent": "Zoiper"}]
    due(factory, connect)
    assert client.get(f"{base}/phones/{pid}", headers=auth("tech")).json()["steps"]["registered"] is False   # a softphone is not the desk phone
    agent.regs = [{"extension": "100", "agent": "Grandstream GRP2602G 1.0.5.68"}]
    due(factory, connect)
    got = client.get(f"{base}/phones/{pid}", headers=auth("tech")).json()
    assert got["steps"] == {"added": True, "online": True, "registered": True}
    with SystemSession() as s:
        actions = [a.action for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars()]
    assert "phone.add_requested" in actions and "phone.enrolled" in actions
    # The same phone again is refused; a second phone for Ben joins the same server.
    assert add(client, base, site=world.a1).json()["detail"]["code"] == "mac_taken"
    r = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ben-office")
    assert client.get(f"{base}/phones/{r.json()['id']}", headers=auth("tech")).json()["state"] == "ready" and len(gdms.servers) == 1
    assert len(client.get(f"{base}/phones", params={"site": world.a1}, headers=auth("tech")).json()) == 2


def test_an_engine_that_does_not_answer_leaves_the_registration_as_it_was(client, world, connected, factory, connect, agent):
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    agent.live_fails = True
    due(factory, connect)
    assert phone_row(pid).registered is None


def test_a_phone_for_nobody_yet_is_added_without_a_line(client, world, connected, gdms):
    r = add(client, f"/tenants/{world.a}", site=world.a1, kind="none")
    got = client.get(f"/tenants/{world.a}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "ready" and got["user"] is None and gdms.devices["000B82ED16CF"]["lines"] == {}
    assert gdms.devices["000B82ED16CF"]["deviceName"] == "Unassigned ED16CF" and gdms.accounts == {}


def test_a_new_user_is_published_first_then_the_phone_goes_on_their_extension(client, world, connected, gdms, factory, connect):
    base = f"/tenants/{world.a}"
    r = add(client, base, site=world.a1, kind="new", name="Cy New")
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "enrolling" and r.json()["enrollment"]["waiting_for_publish"] is True
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == 2)).scalar_one()
    assert v.state == "queued" and v.document["users"]["u-cy-new"]["extension"] == "102" and "added with a phone" in v.note
    assert ps_row(world).draft["users"]["u-cy-new"]["name"] == "Cy New"
    with SystemSession() as s:
        assert enroll.run_due(s, factory) == 1                   # still waiting: nothing reaches GDMS before the extension exists
    assert gdms.devices == {}
    assert run(connect) == 1 and ps_row(world).published_version == 2
    with SystemSession() as s:
        s.execute(select(Enrollment)).scalar_one().next_try_at = enroll.utcnow()
        s.commit()
        enroll.run_due(s, factory)
    got = client.get(f"{base}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "ready" and got["user"]["extension"] == "102" and list(gdms.accounts.values())[0]["sipUserId"] == "102"


def test_a_new_users_extension_is_checked_and_one_publish_at_a_time(client, world, connected):
    base = f"/tenants/{world.a}"
    assert add(client, base, site=world.a1, kind="new").json()["detail"]["code"] == "no_name"
    r = add(client, base, site=world.a1, kind="new", name="Cy &#36;{hostname}")          # a name the engine would run (app/document/names.py)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_name"
    assert add(client, base, site=world.a1, kind="new", name="X", extension="911").json()["detail"]["code"] == "bad_extension"
    assert add(client, base, site=world.a1, kind="new", name="X", extension="100").json()["detail"]["code"] == "extension_taken"
    assert add(client, base, site=world.a1, kind="new", name="Dee", extension="150").status_code == 202
    r = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="new", name="Eve")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "busy"


def test_a_new_user_whose_publish_fails_fails_the_phone_plainly(client, world, connected, factory, connect, agent):
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="new", name="Cy New").json()["id"]
    agent.fail_cache_after = agent.calls.count("cache")      # the engine's cache clear fails: version 2 is not published
    run(connect)
    with SystemSession() as s:
        enroll.run_due(s, factory)
    p = phone_row(pid)
    assert p.state == "failed" and p.error_code == "publish_failed" and p.error.startswith("The new user's extension could not be published")


@pytest.mark.parametrize("setup,code,words", [
    (lambda g: None, "gdms_30010", "serial number does not match"),
    (lambda g: g.foreign.add("000B82ED16CF"), "gdms_30011", "another company's GDMS account"),
    (lambda g: g.models.__setitem__("000B82ED16CF", "GXP1000"), "gdms_30012", "does not support this model")])
def test_gdms_refusals_are_said_plainly_and_a_retry_continues(client, world, connected, gdms, setup, code, words):
    setup(gdms)
    sn = "34C04Y06FC" if code == "gdms_30010" else SN
    if code == "gdms_30010":
        gdms.serials["000B82ED16CF"] = SN         # GDMS knows another serial for this MAC
    r = add(client, f"/tenants/{world.a}", sn=sn, site=world.a1, kind="user", user="u-ada-front")
    got = client.get(f"/tenants/{world.a}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "failed" and got["error_code"] == code and words in got["error"]
    if code == "gdms_30010":
        assert got["warnings"] == []      # the serial is not compared with the MAC here: only GDMS knows
        return
    gdms.foreign.clear()
    gdms.models.clear()
    r = client.post(f"/tenants/{world.a}/phones/{got['id']}/retry", headers=auth("tech"))
    assert r.status_code == 202 and client.get(f"/tenants/{world.a}/phones/{got['id']}", headers=auth("tech")).json()["state"] == "ready"
    assert client.post(f"/tenants/{world.a}/phones/{got['id']}/retry", headers=auth("tech")).status_code == 409


def test_an_unreachable_gdms_is_retried_and_the_steps_continue_where_they_stopped(client, world, connected, gdms, factory):
    gdms.fail += [("device/account/configuration", "down")] * 3      # the device is added, then GDMS goes away before line 1
    r = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front")
    got = client.get(f"/tenants/{world.a}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "enrolling" and got["enrollment"]["retrying"] is True and "000B82ED16CF" in gdms.devices
    with SystemSession() as s:
        e = s.execute(select(Enrollment)).scalar_one()
        assert e.attempts == 1 and e.steps[-1] == "device"
        e.next_try_at = enroll.utcnow()
        s.commit()
        enroll.run_due(s, factory)
    got = client.get(f"/tenants/{world.a}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "ready" and len(gdms.accounts) == 1 and len(gdms.sites) == 2      # nothing made twice


def test_records_lost_after_gdms_made_them_are_found_again(client, world, connected, gdms, factory):
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    with SystemSession() as s:                                      # PhotonVox forgets everything but the phone; GDMS keeps it all
        for t in ("gdms_site", "gdms_sip_server", "gdms_sip_account"):
            s.execute(text(f"delete from {t}"))
        p = s.get(Phone, uuid.UUID(pid))
        p.state = "failed"
        s.commit()
    client.post(f"/tenants/{world.a}/phones/{pid}/retry", headers=auth("tech"))
    assert phone_row(pid).state == "ready" and len(gdms.sites) == 2 and len(gdms.servers) == 1 and len(gdms.accounts) == 1


def test_gdms_down_for_good_fails_after_several_tries(client, world, connected, gdms, factory):
    gdms.fail += [("site/add", "down")] * 3 * enroll.MAX_ATTEMPTS
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="none").json()["id"]
    with SystemSession() as s:
        for _ in range(enroll.MAX_ATTEMPTS):
            e = s.execute(select(Enrollment)).scalar_one()
            e.next_try_at = enroll.utcnow()
            s.commit()
            enroll.run_due(s, factory)
    assert phone_row(pid).state == "failed" and phone_row(pid).error_code == "gdms_unreachable"


def test_without_a_connection_the_worker_waits(client, world, connected, gdms, factory):
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="none").json()["id"]
    assert phone_row(pid).state == "ready"
    with SystemSession() as s:
        s.execute(text("delete from gdms_connection"))
        s.commit()
        assert enroll.refresh_status(s, factory, lambda i: (_ for _ in ()).throw(AssertionError("no engine for a phone without a user"))) == 1


def test_bad_input_is_refused(client, world, connected):
    base = f"/tenants/{world.a}"
    assert add(client, base, mac="00:0B:82:ED:16", site=world.a1).json()["detail"]["code"] == "bad_mac"
    assert add(client, base, sn="2!", site=world.a1).json()["detail"]["code"] == "bad_serial"
    assert add(client, base, site=world.a1, kind="user", user="u-nobody").json()["detail"]["code"] == "no_user"
    assert add(client, base, site=world.a1, kind="user").json()["detail"]["code"] == "no_user"
    assert add(client, base, site=world.a1, kind="someone").status_code == 422


# ---- removing ----

def test_removing_a_phone_deletes_it_in_gdms_and_records_it(client, world, connected, gdms):
    base = f"/tenants/{world.a}"
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    r = client.delete(f"{base}/phones/{pid}", headers=auth("tech"))
    assert r.status_code == 202 and phone_row(pid).state == "removed" and gdms.devices == {}
    assert client.get(f"{base}/phones", headers=auth("tech")).json() == []
    assert gdms.accounts == {}                      # the user is dissociated: the account PhotonVox made is deleted (a new phone for them makes a new one)
    assert client.delete(f"{base}/phones/{pid}", headers=auth("tech")).status_code == 409
    # The MAC is free again.
    assert add(client, base, site=world.a1).status_code == 202


def test_a_removal_gdms_refuses_puts_the_phone_back_with_the_reason(client, world, connected, gdms):
    base = f"/tenants/{world.a}"
    pid = add(client, base, site=world.a1).json()["id"]
    orig = gdms.op_device_delete
    gdms.op_device_delete = lambda d, q: {"total": 1, "success": 0, "failure": 1, "errorMacList": [{"mac": "x", "errorMsg": "30021"}]}
    client.delete(f"{base}/phones/{pid}", headers=auth("tech"))
    p = phone_row(pid)
    assert p.state == "ready" and p.error_code == "gdms_30021"
    gdms.op_device_delete = orig
    gdms.devices.clear()
    client.delete(f"{base}/phones/{pid}", headers=auth("tech"))
    assert phone_row(pid).state == "removed"               # GDMS no longer has it: removed all the same


# ---- who may ----

def test_other_organizations_users_and_strangers_see_nothing(client, world, connected):
    base = f"/tenants/{world.a}"
    pid = add(client, base, site=world.a1).json()["id"]
    for who, code in (("b-owner", 404), ("stranger", 404), ("a-user", 403)):
        assert client.get(f"{base}/phones", headers=auth(who)).status_code == code, who
        assert client.get(f"{base}/phones/{pid}", headers=auth(who)).status_code == code, who
        assert client.get(f"{base}/phones/setup", headers=auth(who)).status_code == code, who
        assert add(client, base, who=who, mac=MAC2, sn=SN2, site=world.a1).status_code == code, who
        assert client.delete(f"{base}/phones/{pid}", headers=auth(who)).status_code == code, who
        assert client.post(f"{base}/phones/{pid}/retry", headers=auth(who)).status_code == code, who
    # Birch Co's owner asking under their own organization for Cedar Works' phone: not found.
    b = f"/tenants/{world.b}"
    assert client.get(f"{b}/phones/{pid}", headers=auth("b-owner")).status_code == 404
    assert client.delete(f"{b}/phones/{pid}", headers=auth("b-owner")).status_code == 404
    assert client.get(f"{b}/phones", headers=auth("b-owner")).json() == []
    assert add(client, b, who="b-owner", mac=MAC2, sn=SN2, site=world.a1).json()["detail"]["code"] == "no_site"


def test_a_site_limited_admin_adds_and_sees_only_at_their_site(client, world, connected):
    base = f"/tenants/{world.a}"
    got = client.get(f"{base}/phones/setup", headers=auth("a-admin-s1")).json()
    assert [s["id"] for s in got["sites"]] == [world.a1]
    pid = add(client, base, who="a-admin-s1", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert client.get(f"{base}/phones/{pid}", headers=auth("a-admin-s1")).status_code == 200
    assert add(client, base, who="a-admin-s1", mac=MAC2, sn=SN2, site=world.a2).json()["detail"]["code"] == "no_site"
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(pid)).site_id = uuid.UUID(world.a2)   # as if the phone were at the annex
        s.commit()
    assert client.get(f"{base}/phones/{pid}", headers=auth("a-admin-s1")).status_code == 404
    assert client.get(f"{base}/phones", headers=auth("a-admin-s1")).json() == []
    assert client.get(f"{base}/phones", params={"site": world.a2}, headers=auth("a-admin")).json()[0]["id"] == pid


# ---- GDMS's push ----

def test_the_push_receiver_needs_its_token_and_believes_nothing_but_the_mac(client, world, connected, gdms):
    pid = add(client, f"/tenants/{world.a}", site=world.a1).json()["id"]
    assert client.post("/integrations/gdms/v1/notify/wrong", json={"messages": []}).status_code == 404
    assert client.post(f"/integrations/gdms/v1/notify/{connected}", content=b"{not json").status_code == 400
    assert client.post(f"/integrations/gdms/v1/notify/{connected}", content=b"x" * (phone_routes.MAX_NOTICE_BYTES + 1)).status_code == 413
    odd = {"messages": [{"type": 1, "mac": "zz", "deviceStatus": 1}, "text", {"mac": "00:0B:82:00:00:01"}]}
    assert client.post(f"/integrations/gdms/v1/notify/{connected}", json=odd).json() == {"ok": True, "phones": 0}
    assert client.post(f"/integrations/gdms/v1/notify/{connected}", json=[1, 2]).json() == {"ok": True, "phones": 0}
    r = client.post(f"/integrations/gdms/v1/notify/{connected}", json=gdms.notice(MAC, 1))
    assert r.json()["phones"] == 1 and phone_row(pid).status_due_at is not None
    assert phone_row(pid).gdms.get("status") != "online"       # the notice itself changed nothing but "look sooner"


def test_without_a_connection_the_receiver_is_not_there(client, world, published):
    assert client.post("/integrations/gdms/v1/notify/anything", json={}).status_code == 404


# ---- Photon staff, and the operator's commands ----

def test_platform_shows_the_connection_and_never_a_credential(client, world, published, gdms):
    assert client.get("/platform/gdms", headers=auth("staff")).json() == {"connected": False, "phones": 0}
    out = io.StringIO()
    assert manage.main(["gdms", "set"], stdin=io.StringIO(key_file(gdms)), out=out) == 0
    shown = out.getvalue()
    assert gdms.client_secret not in shown and "fake password" not in shown and "GDMS_CLIENT_SECRET: present" in shown
    r = client.get("/platform/gdms", headers=auth("staff"))
    body = json.dumps(r.json())
    assert r.json()["connected"] is True and r.json()["org_id"] == 196883 and gdms.client_secret not in body and gdms.password_hash not in body
    assert client.get("/platform/gdms", headers=auth("tech")).status_code == 403
    with SystemSession() as s:
        row = s.execute(select(GdmsConnection)).scalar_one()
        assert gdms.client_secret not in row.client_secret_sealed and gdms.password_hash not in row.password_hash_sealed


def test_the_operators_gdms_commands(client, world, published, gdms, factory):
    out = io.StringIO()
    with pytest.raises(SystemExit):
        manage.main(["gdms", "check"], out=out, gdms_client=factory)            # not connected yet
    with pytest.raises(SystemExit) as e:
        manage.main(["gdms", "set"], stdin=io.StringIO("GDMS_HOST=evil.example\n"), out=out)
    assert "not stored" in str(e.value)
    manage.main(["gdms", "set"], stdin=io.StringIO(key_file(gdms)), out=io.StringIO())
    out = io.StringIO()
    assert manage.main(["gdms", "check"], out=out, gdms_client=factory) == 0
    got = json.loads(out.getvalue())
    assert got["organizations"] == [{"id": 196883, "name": "PhotonVox"}] and got["devices"] == 0
    out = io.StringIO()
    manage.main(["gdms", "push", "https://api.vox.example"], out=out, gdms_client=factory)
    token = gdms.callback.rsplit("/", 1)[1]
    assert gdms.callback.startswith("https://api.vox.example/integrations/gdms/v1/notify/") and token not in out.getvalue()
    assert client.post(f"/integrations/gdms/v1/notify/{token}", json={}).status_code == 200
    with pytest.raises(SystemExit):
        manage.main(["gdms", "push", "http://insecure"], out=io.StringIO(), gdms_client=factory)
    manage.main(["gdms", "set"], stdin=io.StringIO(key_file(gdms)), out=io.StringIO())       # replaced: the old push token no longer works
    assert client.post(f"/integrations/gdms/v1/notify/{token}", json={}).status_code == 404
    assert manage.main(["gdms", "off"], out=io.StringIO()) == 0
    assert client.get("/platform/gdms", headers=auth("staff")).json()["connected"] is False


def test_credentials_that_no_longer_unseal_are_reported_without_their_value(published, gdms):
    with SystemSession() as s:
        row, _ = credentials.store(s, credentials.parse_env(key_file(gdms)))
        row.client_secret_sealed = "not-a-fernet-token"
        s.commit()
        with pytest.raises(credentials.CredentialError):
            credentials.load(s)


def test_the_default_client_is_the_real_one():
    from app.gdms.client import Credentials
    assert phone_routes.get_client_factory() is enroll.default_client
    assert isinstance(enroll.default_client(Credentials(host="www.gdms.cloud", client_id="x", client_secret="y")), GdmsClient)


@pytest.mark.parametrize("mac,sn", [("EC:74:D7:6C:E7:0E", "34C04Y06FC"), ("ec74d76ce584", "34c04yf9b4"), ("EC74D74005BC", "34702F8407")])
def test_a_real_phone_whose_serial_has_nothing_to_do_with_its_mac_is_added_without_a_warning(client, world, connected, gdms, mac, sn):
    """The GRP2602G box label (2026-12-17) and two of Hickory's devices in GDMS: ten-character serials that do not end with the MAC's tail."""
    base = f"/tenants/{world.a}"
    r = add(client, base, mac=mac, sn=sn, site=world.a1, kind="user", user="u-ada-front")
    assert r.status_code == 202 and r.json()["warnings"] == []
    got = client.get(f"{base}/phones/{r.json()['id']}", headers=auth("tech")).json()
    assert got["state"] == "ready" and got["warnings"] == []
    assert got["serial"] == sn.upper() and gdms.devices[mac.replace(":", "").upper()]["sn"] == sn.upper()


def test_a_mac_that_is_not_grandstreams_is_taken_with_a_warning(client, world, connected):
    r = add(client, f"/tenants/{world.a}", mac="001565A1B2C3", sn="20EYZK0JA0A1B2C3", site=world.a1)
    assert r.status_code == 202 and r.json()["warnings"] == ["This MAC is not one of Grandstream's. Check it against the label."]
    assert phone_routes._view(phone_row(r.json()["id"]), None)["user"] is None


def test_a_first_try_that_breaks_is_left_for_the_worker(client, world, connected):
    def broken(_creds):
        raise RuntimeError("bug")
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: broken
    pid = add(client, f"/tenants/{world.a}", site=world.a1).json()["id"]
    assert phone_row(pid).state == "enrolling"


def test_a_new_user_the_compiler_refuses_is_said_so(client, world, connected, monkeypatch):
    from app.compiler.compile import CompileError
    def refuse(*_a, **_k):
        raise CompileError([])
    monkeypatch.setattr(phone_routes, "compile_plan", refuse)
    r = add(client, f"/tenants/{world.a}", site=world.a1, kind="new", name="Cy New")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "not_publishable"


def test_a_changed_password_is_sent_to_gdms_again(client, world, connected, gdms):
    base = f"/tenants/{world.a}"
    add(client, base, site=world.a1, kind="user", user="u-ada-front")
    ps = ps_row(world)
    with SystemSession() as s:                      # as a rotation would leave it (decision 13; the rotation itself is deferred)
        s.get(EngineSecret, (ps.id, "extension:100")).sealed = crypto.seal("rotated-password-0123456789")
        s.commit()
    add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front")
    (acct,) = gdms.accounts.values()
    assert acct["sipAuthenticationPassword"] == "rotated-password-0123456789"


def test_an_extension_photonvox_holds_no_password_for_gets_no_phone(client, world, connected, eng):
    ps = ps_row(world)
    with eng.begin() as c:                  # the engine's reader is not installed here (engine/live/gate-ext-password.sh not applied)
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    with SystemSession() as s:
        s.delete(s.get(EngineSecret, (ps.id, "extension:100")))
        s.commit()
    pid = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert phone_row(pid).state == "failed" and phone_row(pid).error_code == "no_credential"


def test_how_devices_reach_the_engine_is_set_by_the_operator_and_used_for_gdms(client, world, connected, gdms):
    out = io.StringIO()
    manage.main(["set-sip-access", "colo-a", "transport=tls", "port=5061", "outbound_proxy=sip-a.photoninfra.xyz:5061"], out=out)
    assert json.loads(out.getvalue())["sip_access"] == {"transport": "tls", "port": 5061, "outbound_proxy": "sip-a.photoninfra.xyz:5061"}
    out = io.StringIO()
    manage.main(["set-sip-access", "colo-a"], out=out)                                   # shows it
    assert json.loads(out.getvalue())["sip_access"]["port"] == 5061
    for bad in ("port=0", "transport=sctp", "outbound_proxy=a b", "colour=blue"):
        with pytest.raises(SystemExit):
            manage.main(["set-sip-access", "colo-a", bad], out=io.StringIO())
    add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front")
    (server,) = gdms.servers.values()
    assert server["outboundProxy"] == "sip-a.photoninfra.xyz:5061" and server["sipTransport"] == "2"
    manage.main(["set-sip-access", "colo-a", "outbound_proxy="], out=io.StringIO())


def test_a_first_publish_can_be_taken_off_the_engine_by_the_operator(client, world, published, connect, eng):
    ps = ps_row(world)
    with pytest.raises(SystemExit):
        manage.main(["unpublish", world.a, "another.domain"], out=io.StringIO(), connect=connect)
    out = io.StringIO()
    assert manage.main(["unpublish", world.a, ps.domain_name], out=out, connect=connect) == 0
    assert json.loads(out.getvalue())["engine_rows_removed"] > 20
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where domain_uuid = :d"), {"d": str(ps.domain_uuid)}).scalar() == 0
    assert ps_row(world).published_version is None and ps_row(world).status == "new"


# ---- adopting phones already in GDMS (HUEPC's, moved by hand into Photon's organization) ----

def _hand_moved(gdms, ps, factory):
    """GDMS as the operator left it: a partner site, the customer's site under it, the domain's SIP server, accounts 100 and 101, and three
    phones: Ada's (line 1 = 100), one whose line 1 is on another server, and one with nothing on line 1."""
    c = factory(credentials.credentials_from_env(credentials.parse_env(key_file(gdms))))
    partner = c.site_add("Photon", None)
    customer = c.site_add("Cedar Works", partner)
    other = c.site_add("Someone else", None)
    server = c.sip_server_add("CW", ps.domain_name, None, 0)
    elsewhere = c.sip_server_add("old", "old.example", None, 0)
    a100 = c.sip_account_add(server, "100", "pw", "Ada")
    old = c.sip_account_add(elsewhere, "101", "pw", "Ben")
    c.device_add(MAC, SN, customer, "Ada")
    c.assign_line(MAC, a100)
    c.device_add(MAC2, SN2, customer, "Ben")
    c.assign_line(MAC2, old)
    c.device_add("C074AD010203", "20EYZK0JA0010203", customer, "Lobby")
    c.device_add("C074AD040506", "20EYZK0JA0040506", other, "not ours")
    calls = len(gdms.calls)
    return partner, customer, calls


def test_phones_already_in_gdms_are_adopted_read_only_and_matched_by_line_one(client, world, connected, gdms, factory, connect, agent):
    ps = ps_row(world)
    partner, customer, before = _hand_moved(gdms, ps, factory)
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(partner), world.a1], out=out, gdms_client=factory) == 0
    report = json.loads(out.getvalue())
    assert report["devices"] == 3 and [m["extension"] for m in report["matched"]] == ["100"]
    assert {u["reason"] for u in report["unmatched"]} == {"line 1 is on another SIP server", "line 1 has no account"}
    writes = [op for _m, op in gdms.calls[before:] if not op.endswith(("list", "status", "token"))]
    assert writes == []                                                   # read only toward GDMS
    base = f"/tenants/{world.a}"
    phones = {p["mac"]: p for p in client.get(f"{base}/phones", headers=auth("tech")).json()}
    ada = phones[MAC]
    assert ada["adopted"] is True and ada["user"]["extension"] == "100" and ada["state"] == "ready" and ada["model"] == "GRP2602"
    assert phones["00:0B:82:A1:B2:C3"]["user"] is None
    # Status is read like any phone's; nothing is pushed.
    gdms.power_on(MAC)
    agent.regs = [{"extension": "100", "agent": "Grandstream GRP2602G"}]
    due(factory, connect)
    assert client.get(f"{base}/phones/{ada['id']}", headers=auth("tech")).json()["steps"] == {"added": True, "online": True, "registered": True}
    # Removing or retrying one is refused; the operator's run again updates and reports what left GDMS.
    r = client.delete(f"{base}/phones/{ada['id']}", headers=auth("tech"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted" and "000B82ED16CF" in gdms.devices
    assert client.post(f"{base}/phones/{ada['id']}/retry", headers=auth("tech")).json()["detail"]["code"] == "adopted"
    del gdms.devices["C074AD010203"]
    out = io.StringIO()
    manage.main(["gdms", "adopt", world.a, str(customer), world.a1], out=out, gdms_client=factory)
    assert json.loads(out.getvalue())["no_longer_in_gdms"] == ["C074AD010203"]
    assert add(client, base, site=world.a1).json()["detail"]["code"] == "mac_taken"
    # Even a queued step is never run for an adopted phone, and the phone is left as it was.
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada["id"]))
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove")
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory) == "failed" and s.get(Phone, p.id).state == "ready"
    assert "000B82ED16CF" in gdms.devices


def test_adopting_is_refused_without_a_published_phone_system_or_a_known_site(client, world, built, gdms, factory):
    with SystemSession() as s:
        credentials.store(s, credentials.parse_env(key_file(gdms)))
        s.commit()
    for args, words in (([world.a, "1", world.a1], "no published version"), ([world.a, "1", world.b1], "not the organization's"),
                        ([world.a, "x", world.a1], "gdms set | check")):
        with pytest.raises(SystemExit) as e:
            manage.main(["gdms", "adopt", *args], out=io.StringIO(), gdms_client=factory)
        assert words in str(e.value)


def test_adopting_a_site_gdms_does_not_have_is_refused(client, world, connected, gdms, factory):
    with pytest.raises(SystemExit) as e:
        manage.main(["gdms", "adopt", world.a, "999999", world.a1], out=io.StringIO(), gdms_client=factory)
    assert "has no site 999999" in str(e.value)


def test_a_phone_photonvox_added_is_not_taken_over_by_adopting(client, world, connected, gdms, factory):
    add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front")
    org = next(i for i, s in gdms.sites.items() if s["siteName"] == "Cedar Works")
    out = io.StringIO()
    manage.main(["gdms", "adopt", world.a, str(org), world.a1], out=out, gdms_client=factory)
    assert json.loads(out.getvalue())["unmatched"][0]["reason"].startswith("already a phone PhotonVox added")


def test_a_user_taken_off_the_users_page_is_not_given_a_phone_before_the_publish_that_removes_them(client, world, published, connected, connect):
    """Remove on the Users page only takes the user out of the draft; their extension is deleted at the next publish. Until then the published phone system still
    lists them, so the Phones page could offer them: a phone added now would be left without its extension, so the request refuses it."""
    from app.routes import platform
    base = published
    d = client.get(f"{base}/phone-system", headers=auth("tech")).json()["draft"]
    d["users"]["u-cy"] = {"name": "Cy New", "extension": "120", "site": world.a1}
    assert client.put(f"{base}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert client.post(f"{base}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    try:
        assert client.delete(f"{base}/phone-system/users/u-cy", headers=auth("tech")).status_code == 200
    finally:
        client.app.dependency_overrides.pop(platform.get_connect, None)
    r = add(client, base, site=world.a1, kind="user", user="u-cy")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "user_removal_pending" and "not published yet" in r.json()["detail"]["detail"]
    assert add(client, base, site=world.a1, kind="user", user="u-ada-front").status_code == 202           # someone who is still there is not affected
