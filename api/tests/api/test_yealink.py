"""Yealink phones end to end (docs/YEALINK.md): added by MAC address, alone or as a list; their files and who gets them; a site's phones moved by the provider
they come from; the redirect service (tests/fake_yealink.py); removal; and that with the setting off, and for every Grandstream phone, nothing is different."""
from __future__ import annotations

import base64
import io
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.config import settings
from app.db import SystemSession
from app.models import AuditLog, EngineSecret, Enrollment, Phone, PbxInstance, Site, Tenant, YealinkConnection, YealinkDevice, YealinkMove, utcnow
from app.phones import enroll, yealink as steps
from app.routes import yealink as routes
from app.yealink import deliver, files, rps
from app.yealink.buttons import Button
from tests.api.conftest import auth
from tests.api.test_phone_system import ps_row, run
from tests.api.test_phones import (MAC as GS_MAC, SN as GS_SN, add as add_grandstream, agent, connect, connected, eng, extension_password_reader,  # noqa: F401 - fixtures
                                   factory, gdms, built, phone_row, published)
from tests.fake_yealink import FakeYealink

MAC, MAC2, MAC3 = "00:15:65:AB:CD:EF", "805EC0A1B2C3", "805EC0A1B2C4"
SN = "1106312113402006"
UA = "Yealink SIP-T46S 66.86.0.15 00:15:65:ab:cd:ef"
ORIGIN = "https://phones.example"


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setattr(settings, "yealink_phones", "on")
    monkeypatch.setattr(settings, "yealink_files_url", ORIGIN + "/")
    routes.unknown.hits.clear()


@pytest.fixture()
def cloud(monkeypatch):
    """Photon's account at Yealink, on the fake."""
    fake = FakeYealink()
    monkeypatch.setattr(rps, "make", lambda creds: rps.RpsClient(creds, transport=fake, clock=fake.clock))
    out = io.StringIO()
    key = f"YEALINK_API_HOST=us-api.ymcs.yealink.com\nYEALINK_CLIENT_ID={fake.client_id}\nYEALINK_CLIENT_SECRET={fake.client_secret}\n"
    assert manage.main(["yealink", "set"], stdin=io.StringIO(key), out=out) == 0
    assert fake.client_secret not in out.getvalue() and json.loads(out.getvalue())["phones_in_the_account"] == 0
    fake.calls.clear()
    return fake


def add(client, world, *phones, who="tech", site=None, confirmed=True, base=None, **over):
    body = {"site_id": site or world.a1, "location_confirmed": confirmed, "phones": [p if isinstance(p, dict) else {"mac": p} for p in phones], **over}
    return client.post(f"{base or '/tenants/' + world.a}/yealink/phones", headers=auth(who), json=body)


def for_ada(mac=MAC, **over):
    return {"mac": mac, "serial": SN, "extension": "100", **over}


def added(client, world, *phones, **over):
    r = add(client, world, *(phones or (for_ada(),)), **over)
    assert r.status_code == 202, r.text
    ids = [p["id"] for p in r.json()["phones"]]
    return ids[0] if len(ids) == 1 else ids


def card(client, world, pid, who="tech"):
    return client.get(f"/tenants/{world.a}/phones/{pid}", headers=auth(who)).json()


def address(client, world, pid):
    r = client.post(f"/tenants/{world.a}/yealink/phones/{pid}/address", headers=auth("tech"))
    assert r.status_code == 200, r.text
    return r.json()


def fetch(client, home, name="001565abcdef.cfg", ua=UA, password=None, sign=True, url=None):
    """What a phone does: the file at its address, with its name and password."""
    path = (url or home["url"]).removeprefix(ORIGIN) + name
    headers = {"User-Agent": ua}
    if sign:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{home['username']}:{password or home['password']}".encode()).decode()
    return client.get(path, headers=headers)


def values(r):
    assert r.status_code == 200, (r.status_code, r.text)
    return dict(line.partition(" =")[::2] for line in r.text.splitlines()[1:])


def value(r, name):
    return values(r)[name].strip()


def sip_password_of(world, extension="100"):
    with SystemSession() as s:
        return crypto.unseal(s.get(EngineSecret, (ps_row(world).id, f"extension:{extension}")).sealed)


def actions():
    with SystemSession() as s:
        return [a.action for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars()]


def device(pid):
    with SystemSession() as s:
        return s.get(YealinkDevice, uuid.UUID(pid))


def change(table, pid, **over):
    with SystemSession() as s:
        row = s.get(table, uuid.UUID(pid))
        for k, v in over.items():
            setattr(row, k, v)
        s.commit()


def work(connect):
    with SystemSession() as s:
        for e in s.execute(select(Enrollment).where(Enrollment.state == "queued")).scalars():
            e.next_try_at = utcnow()
        s.commit()
        enroll.run_due(s, connect=connect)


def look(connect):
    with SystemSession() as s:
        for p in s.execute(select(Phone)).scalars():
            p.status_due_at = utcnow()
        s.commit()
        return enroll.refresh_status(s, connect=connect)


# ---- the setting is off: nothing of it exists ----

def test_with_the_setting_off_nothing_of_it_exists(client, world, published, monkeypatch):
    t = f"/tenants/{world.a}"
    assert "vendors" not in client.get(f"{t}/phones/setup", headers=auth("tech")).json()
    for method, path, body in (("post", "/phones", {"site_id": world.a1, "phones": [{"mac": MAC}]}), ("get", f"/move?site_id={world.a1}", None),
                               ("post", "/move", {"site_id": world.a1}), ("delete", f"/move?site_id={world.a1}", None), ("put", f"/phones/{uuid.uuid4()}/user", {"user": "x"}),
                               ("post", f"/phones/{uuid.uuid4()}/address", None), ("post", f"/phones/{uuid.uuid4()}/redirect", {})):
        r = client.request(method, f"{t}/yealink{path}", headers=auth("tech"), json=body)
        assert (r.status_code, r.json()["detail"]["code"]) == (404, "yealink_off"), path
    assert client.get(f"/provision/yealink/v1/{'a' * 40}/001565abcdef.cfg").status_code == 404
    monkeypatch.setattr(settings, "yealink_phones", "on")           # on, but it doesn't say where the phones reach it: still off
    assert client.post(f"{t}/yealink/phones", headers=auth("tech"), json={"site_id": world.a1, "phones": [{"mac": MAC}]}).status_code == 404


def test_a_grandstream_phone_is_as_it_was(client, world, connected, gdms, on):
    """Its card, its steps and what GDMS is asked, with Yealink phones switched on: exactly what they are without."""
    base = f"/tenants/{world.a}"
    r = add_grandstream(client, base, site=world.a1, kind="user", user="u-ada-front")
    got = card(client, world, r.json()["id"])
    assert set(got) == {"id", "mac", "serial", "model", "site_id", "user", "state", "adopted", "converted", "locked", "created_user", "user_removable", "removal", "steps", "gdms",
                        "error_code", "error", "created_at", "warnings", "enrollment"}
    assert got["enrollment"]["steps"] == ["published", "site", "server", "account", "device", "line"] and list(gdms.devices) == ["000B82ED16CF"]
    with SystemSession() as s:
        p = s.execute(select(Phone)).scalar_one()
        assert (p.vendor, p.provision) == ("grandstream", {}) and s.execute(select(YealinkDevice)).first() is None
    # A Yealink route never touches it, and its MAC can't be taken by one.
    for r in (client.post(f"{base}/yealink/phones/{got['id']}/address", headers=auth("tech")), client.post(f"{base}/yealink/phones/{got['id']}/redirect", headers=auth("tech"), json={}),
              client.put(f"{base}/yealink/phones/{got['id']}/user", headers=auth("tech"), json={"user": "u-ben-office"})):
        assert r.status_code == 404
    assert add(client, world, {"mac": GS_MAC}).json()["detail"]["code"] == "mac_taken"
    assert "Grandstream" in add_grandstream(client, base, mac=MAC2, sn=GS_SN, site=world.a1).json()["warnings"][0]


# ---- adding ----

def test_a_phone_is_added_fetches_its_settings_and_works(client, world, published, on, connect, agent):
    setup = client.get(f"/tenants/{world.a}/phones/setup", params={"site_id": world.a1, "vendor": "yealink"}, headers=auth("tech")).json()
    assert setup["vendors"] == ["grandstream", "yealink"] and {s["id"]: s["ready"] for s in setup["sites"]} == {world.a1: True, world.a2: False}     # no GDMS needed
    pid = added(client, world)
    got = card(client, world, pid)
    assert got["state"] == "ready" and got["vendor"] == "yealink" and got["user"]["extension"] == "100" and got["warnings"] == []
    assert got["steps"] == {"added": True, "online": False, "registered": False} and got["enrollment"]["steps"] == ["published", "account", "device"]
    assert got["yealink"] == {"last_at": None, "firmware": "", "redirect": "no_account", "redirect_words": steps.RPS_WORDS["no_account"], "note": ""}
    home = address(client, world, pid)
    assert home["url"].startswith(ORIGIN + "/provision/yealink/v1/") and home["url"].endswith("/") and len(home["url"].split("/")[-2]) == 40
    # The phone asks for its boot file, then for what that names.
    r = fetch(client, home, "001565abcdef.boot")
    assert r.status_code == 200 and 'include:config "001565abcdef.cfg"' in r.text and "overwrite_mode = 1" in r.text
    r = fetch(client, home)
    ps, pw = ps_row(world), sip_password_of(world)
    assert (value(r, "account.1.user_name"), value(r, "account.1.password"), value(r, "account.1.sip_server.1.address")) == ("100", pw, ps.domain_name)
    assert value(r, "account.1.label") == "100 Ada Front" and value(r, "static.auto_provision.server.url") == home["url"] and value(r, "linekey.27.type") == "0"
    assert r.headers["cache-control"] == "no-store" and r.headers["content-type"].startswith("text/plain")
    got = card(client, world, pid)
    assert got["steps"] == {"added": True, "online": True, "registered": False} and got["model"] == "T46S" and got["yealink"]["firmware"] == "66.86.0.15"
    # On the line: the engine's word, and only a Yealink's.
    agent.regs = [{"extension": "100", "agent": "Grandstream GRP2602G 1.0.5.68"}, {"extension": "101", "agent": "Yealink SIP-T46S 66.86.0.15"}]
    look(connect)
    assert card(client, world, pid)["steps"]["registered"] is False
    agent.regs = [{"extension": "100", "agent": "Yealink SIP-T46S 66.86.0.15"}]
    look(connect)
    assert card(client, world, pid)["steps"]["registered"] is True
    # No password, address or name of it is in any answer but the one that shows them.
    everything = json.dumps([got, client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json()])
    assert all(x not in everything for x in (pw, home["password"], home["username"], home["url"].split("/")[-2], home["admin_password"]))
    assert [a for a in actions() if a.startswith("phone.")] == ["phone.add_requested", "phone.enrolled", "phone.address_shown", "phone.files_first"]


def test_what_the_phone_reaches_the_engine_by_follows_the_engine(client, world, published, on):
    home = address(client, world, added(client, world))
    manage.main(["set-sip-access", "colo-a", "transport=tls", "port=5061", "outbound_proxy=sip-a.example.net:5061"], out=io.StringIO())
    r = fetch(client, home)
    assert (value(r, "account.1.sip_server.1.transport_type"), value(r, "account.1.outbound_proxy.1.address"), value(r, "account.1.srtp_encryption")) == ("2", "sip-a.example.net", "1")


def test_a_new_person_is_published_first_and_the_phone_waits(client, world, published, on, connect):
    pid = added(client, world, {"mac": MAC, "assign": {"kind": "new", "name": "Cy New"}})
    assert card(client, world, pid)["enrollment"]["waiting_for_publish"] is True
    assert client.post(f"/tenants/{world.a}/yealink/phones/{pid}/address", headers=auth("tech")).status_code == 409
    work(connect)
    assert phone_row(pid).state == "enrolling" and device(pid) is None
    run(connect)
    work(connect)
    home = address(client, world, pid)
    assert value(fetch(client, home), "account.1.user_name") == "102"


def test_a_phone_that_is_still_being_added_is_told_to_come_back(client, world, published, on):
    pid = added(client, world)
    home = address(client, world, pid)
    change(Phone, pid, state="enrolling")
    r = fetch(client, home)
    assert r.status_code == 503 and r.headers["retry-after"] == "60" and sip_password_of(world) not in r.text


def test_the_911_rule_comes_first_for_every_phone(client, world, published, on):
    r = add(client, world, for_ada(), site=world.a2)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_emergency_address")
    r = add(client, world, for_ada(), confirmed=False)
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "confirm_location")
    r = add(client, world, for_ada(MAC), {"mac": MAC2}, confirmed=False)
    assert r.status_code == 422 and [x["code"] for x in r.json()["detail"]["rows"]] == ["confirm_location"] * 2
    assert client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json() == []


@pytest.mark.parametrize("phone, status, code", [
    ({"mac": "00:15:65"}, 422, "bad_mac"), ({"mac": MAC, "serial": "x!"}, 422, "bad_serial"), ({"mac": MAC, "extension": "199"}, 404, "no_user"),
    ({"mac": MAC, "model": "W70B"}, 422, "cordless"), ({"mac": MAC, "assign": {"kind": "user", "user": "nobody"}}, 404, "no_user"),
    ({"mac": MAC, "assign": {"kind": "new"}}, 422, "no_name")])
def test_one_phone_is_refused_with_its_reason(client, world, published, on, phone, status, code):
    r = add(client, world, phone)
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code)


def test_who_may_add_and_where(client, world, published, on):
    assert add(client, world, for_ada(), who="a-user").status_code == 403
    assert add(client, world, for_ada(), who="b-owner").status_code == 404
    assert add(client, world, for_ada(), site=world.b1).json()["detail"]["code"] == "no_site"
    assert add(client, world, for_ada(), who="a-admin-s1").status_code == 202
    pid = client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json()[0]["id"]
    for who, want in (("a-user", 403), ("a-user-s2", 403), ("b-owner", 404), ("stranger", 404)):
        assert client.post(f"/tenants/{world.a}/yealink/phones/{pid}/address", headers=auth(who)).status_code == want
    assert client.post(f"/tenants/{world.b}/yealink/phones/{pid}/address", headers=auth("b-owner")).status_code == 404      # another organization's
    assert client.get(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a2}, headers=auth("a-admin-s1")).status_code == 404


# ---- a list ----

def test_a_list_is_checked_then_added_whole(client, world, published, on, connect):
    phones = [for_ada(), {"mac": MAC2, "serial": "803050E072200145", "model": "SIP-T48S", "extension": "101"}, {"mac": MAC3, "model": "CP960"}]
    r = add(client, world, *phones, check=True, confirmed=False)
    assert r.status_code == 202 and r.json()["ok"] is True and r.json()["phones"] == [] and r.json()["address"].startswith("100 Main St")
    assert [(x["name"], x["extension"], x["model"], x["ok"]) for x in r.json()["rows"]] == [("Ada Front", "100", "", True), ("Ben Office", "101", "T48S", True), ("", "", "CP960", True)]
    assert client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json() == []                  # checking adds nothing
    ids = added(client, world, *phones)
    assert [card(client, world, i)["state"] for i in ids] == ["ready"] * 3 and card(client, world, ids[2])["user"] is None


def test_a_list_with_one_wrong_row_adds_nothing_and_says_which(client, world, published, on):
    r = add(client, world, for_ada(), {"mac": "0015 65AB CDEF"}, {"mac": "nonsense"}, {"mac": MAC2, "extension": "199"}, {"mac": MAC3, "assign": {"kind": "new", "name": "X"}},
            {"mac": "000B82000001"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "rows"
    rows = r.json()["detail"]["rows"]
    assert [x["code"] for x in rows] == ["", "twice", "bad_mac", "no_user", "new_in_list", ""] and rows[2]["mac"] == "nonsense"
    assert rows[5]["warnings"] == ["This MAC is not one of Yealink's. Check it against the label."]
    assert client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json() == []


def test_somebody_whose_911_address_is_another_is_added_alone(client, world, published, on, monkeypatch):
    from app.routes import phones as shared
    monkeypatch.setattr(shared, "_user_emergency", lambda db, f, u: ("9 Other Road", "+17245550111") if u.extension == "100" else (f.address, ""))
    r = add(client, world, for_ada(), {"mac": MAC2, "extension": "101"}, check=True)
    assert [x["code"] for x in r.json()["rows"]] == ["own_address", ""] and "9 Other Road" in r.json()["rows"][0]["detail"]
    assert add(client, world, for_ada(), check=True).json()["rows"][0]["address"] == "9 Other Road"      # what is confirmed for one phone is this
    assert add(client, world, for_ada()).status_code == 202


def test_an_orders_list_is_entered_before_the_phones_arrive_and_gets_its_people_later(client, world, published, on, connect):
    """A distributor's list: MAC addresses and serial numbers, nobody's yet."""
    first, _second = added(client, world, {"mac": MAC, "serial": SN, "model": "T46S"}, {"mac": MAC2, "serial": "803050E072200145"})
    home = address(client, world, first)
    assert value(fetch(client, home), "account.1.enable") == "0"                                      # plugged in early, it has no line and keeps its address
    put = lambda who="tech", **body: client.put(f"/tenants/{world.a}/yealink/phones/{first}/user", headers=auth(who), json=body)      # noqa: E731
    assert put(user="u-ada-front").json()["detail"]["code"] == "confirm_location"
    assert put(user="nobody", location_confirmed=True).status_code == 404 and put("a-user", user="u-ada-front", location_confirmed=True).status_code == 403
    r = put(user="u-ada-front", location_confirmed=True)
    assert r.status_code == 200 and r.json()["user"]["name"] == "Ada Front"
    assert value(fetch(client, home), "account.1.user_name") == "100" and "phone.user_set" in actions()
    assert put(user="u-ben-office", location_confirmed=True).json()["detail"]["code"] == "has_user"


def test_a_phone_gets_no_person_it_could_not_get_a_line_for(client, world, published, on, monkeypatch):
    """Said now, while somebody is looking: in the night the phone would only be told "later", and nobody would know why it has no line."""
    pid = added(client, world, {"mac": MAC})
    put = lambda: client.put(f"/tenants/{world.a}/yealink/phones/{pid}/user", headers=auth("tech"), json={"user": "u-ada-front", "location_confirmed": True})      # noqa: E731
    why = "PhotonVox cannot read it, so it cannot set up a GDMS account for it. Ask Photon."
    with monkeypatch.context() as m:
        m.setattr(enroll, "sip_password", lambda *a: (_ for _ in ()).throw(enroll.StepFailed("no_credential", why)))
        r = put()
        assert (r.status_code, r.json()["detail"]) == (409, {"code": "no_credential", "detail": "PhotonVox cannot read it, so it cannot set up a phone on it. Ask Photon."})
    change(YealinkDevice, pid, closed_at=utcnow())                  # its removal stopped halfway: it will never be given a line again
    assert put().json()["detail"]["code"] == "no_address" and phone_row(pid).user_key is None
    r = client.post(f"/tenants/{world.a}/yealink/phones/{pid}/redirect", headers=auth("tech"), json={"confirmed": True, "serial": SN})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_address")


# ---- the files, and who gets them ----

def test_only_the_phones_own_name_and_password_open_its_address(client, world, published, on):
    pid = added(client, world)
    home = address(client, world, pid)
    r = fetch(client, home, sign=False)
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic") and "phone.files_refused" not in actions()      # a phone always asks once without them
    for bad in ({"password": "wrong"}, {"password": home["password"][:-1]}):
        assert fetch(client, home, **bad).status_code == 401
    assert fetch(client, {**home, "username": "admin"}).status_code == 401
    for header in ("Bearer x", "Basic !!!", "Basic " + base64.b64encode(b"no colon").decode(), "Basic " + base64.b64encode(b"\xff\xfe:x").decode()):
        assert client.get(home["url"].removeprefix(ORIGIN) + "001565abcdef.cfg", headers={"Authorization": header}).status_code == 401
    assert actions().count("phone.files_refused") == 1              # once an hour at most, however often it is tried
    assert fetch(client, home).status_code == 200                   # and nobody can lock the phone out by trying


def test_a_guessed_address_is_nobodys(client, world, published, on):
    home = address(client, world, added(client, world))
    token = home["url"].split("/")[-2]
    flipped = token[:-1] + ("a" if token[-1] != "a" else "b")
    for t in (flipped, "a" * 40, token[:-1], token + "x", device_hash(token)):
        r = fetch(client, home, url=f"{ORIGIN}/provision/yealink/v1/{t}/")
        assert (r.status_code, r.text) == (404, "Not found"), t
    for path in ("/provision/yealink/v1/", f"/provision/yealink/v1/{token}", f"/provision/yealink/v1/{token}/", "/provision/yealink/"):         # nothing is listed
        assert client.get(path, headers={"Authorization": basic(home)}).status_code == 404, path


def basic(home):
    return "Basic " + base64.b64encode(f"{home['username']}:{home['password']}".encode()).decode()


def device_hash(token):
    import hashlib
    return hashlib.sha256(token.encode()).hexdigest()


def test_trying_addresses_is_slowed_down_and_a_real_phone_is_not(client, world, published, on, monkeypatch):
    home = address(client, world, added(client, world))
    monkeypatch.setattr(routes.unknown, "limit", 3)
    got = [client.get(f"/provision/yealink/v1/{'x' * 40}/001565abcdef.cfg").status_code for _ in range(5)]
    assert got == [404, 404, 404, 429, 429]
    assert fetch(client, home).status_code == 200                   # from the same address: a phone's own address is looked up first


def test_a_phone_never_gets_another_phones_file(client, world, published, on):
    one, two = added(client, world, for_ada(), {"mac": MAC2, "extension": "101"})
    mine, theirs = address(client, world, one), address(client, world, two)
    assert fetch(client, mine, "805ec0a1b2c3.cfg").status_code == 404                            # another's file at one's own address
    assert fetch(client, mine, url=theirs["url"], name="805ec0a1b2c3.cfg").status_code == 401    # one's own name at another's address
    assert fetch(client, mine, ua="Yealink SIP-T46S 66.86.0.15 80:5e:c0:a1:b2:c3").status_code == 404   # another phone, that says so itself
    assert actions().count("phone.files_refused") == 2
    for name in ("y000000000000.boot", "y000000000066.cfg", "001565abcdef-local.cfg", "..%2f001565abcdef.cfg", "001565abcdef.xml"):
        assert fetch(client, mine, name).status_code == 404
    assert client.put(mine["url"].removeprefix(ORIGIN) + "001565abcdef-local.cfg", content=b"x", headers={"Authorization": basic(mine)}).status_code == 405


def test_another_organization_reaches_nothing_of_it(client, world, published, on):
    """Birch's owner, with Cedar's phone: not the card, not its address, not its MAC; and Birch's phones can't be fetched with Cedar's name."""
    pid = added(client, world)
    b = f"/tenants/{world.b}"
    assert client.get(f"{b}/phones/{pid}", headers=auth("b-owner")).status_code == 404
    assert client.delete(f"{b}/phones/{pid}", headers=auth("b-owner")).status_code == 404
    assert client.post(f"{b}/yealink/move", headers=auth("b-owner"), json={"site_id": world.a1}).status_code == 404
    assert client.post(f"{b}/yealink/phones/{pid}/redirect", headers=auth("b-owner"), json={"confirmed": True}).status_code == 404
    from tests.api.conftest import as_person
    with as_person(world.pid("a-owner")) as s:                      # and no person's own database session reads the addresses at all
        for t in ("yealink_device", "yealink_move", "yealink_connection"):
            with pytest.raises(Exception, match="permission denied"):
                s.execute(text(f"select * from {t}")).all()
            s.rollback()


def test_an_organization_that_is_gone_is_served_nothing_and_a_suspended_one_goes_on(client, world, published, on):
    home = address(client, world, added(client, world))
    change(Tenant, world.a, status="suspended")
    assert fetch(client, home).status_code == 200
    change(Tenant, world.a, status="removed")
    assert fetch(client, home).status_code == 404


def test_the_file_is_what_the_phone_system_says_now(client, world, published, on, connect):
    """A new password, a new name, a person who left: the next look has it, since no copy is kept."""
    pid = added(client, world)
    home = address(client, world, pid)
    with SystemSession() as s:
        s.get(EngineSecret, (ps_row(world).id, "extension:100")).sealed = crypto.seal("a-new-password-0123")
        s.commit()
    assert value(fetch(client, home), "account.1.password") == "a-new-password-0123"
    with SystemSession() as s:                                      # their extension left the published phone system
        s.execute(text("update phone_system_version set document = jsonb_set(document, '{users}', (document->'users') - 'u-ada-front')"))
        s.commit()
    r = fetch(client, home)
    assert (value(r, "account.1.enable"), value(r, "account.1.password")) == ("0", "")
    with SystemSession() as s:
        s.get(PbxInstance, ps_row(world).instance_id).sip_access = {"outbound_proxy": "not a name"}
        s.commit()
    assert fetch(client, home).status_code == 200                   # (without a line nothing of the engine's is written)


def test_a_changed_extension_reaches_the_phone_and_its_removal(client, world, published, on, connect, agent, eng):
    pid = added(client, world)
    home = address(client, world, pid)
    fetch(client, home)
    draft = client.get(f"/tenants/{world.a}/phone-system", headers=auth("tech")).json()["draft"]
    draft["users"]["u-ada-front"]["extension"] = "150"
    assert client.put(f"/tenants/{world.a}/phone-system/draft", headers=auth("tech"), json={"document": draft}).status_code == 200
    assert client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    r = fetch(client, home)
    assert (value(r, "account.1.user_name"), value(r, "account.1.password")) == ("150", sip_password_of(world, "150")) and phone_row(pid).extension == "150"
    change(Phone, pid, extension="100")                             # a phone that hasn't looked since: its removal still ends the right password
    before = sip_password_of(world, "150")
    remove(client, world, pid)
    assert phone_row(pid).state == "removed" and sip_password_of(world, "150") != before


def test_what_can_not_be_written_now_leaves_the_phone_as_it_is(client, world, published, on, monkeypatch):
    home = address(client, world, added(client, world))
    monkeypatch.setattr(enroll, "sip_password", lambda *a: (_ for _ in ()).throw(enroll.StepFailed("no_credential", "the engine is away")))
    assert fetch(client, home).status_code == 503
    monkeypatch.undo()
    monkeypatch.setattr(settings, "yealink_phones", "on")
    monkeypatch.setattr(settings, "yealink_files_url", ORIGIN)
    monkeypatch.setattr(steps, "buttons_of", lambda db, p, model: (Button("dial", "911"),))
    assert fetch(client, home).status_code == 503
    monkeypatch.setattr(steps, "buttons_of", lambda db, p, model: ())
    with SystemSession() as s:
        s.get(PbxInstance, ps_row(world).instance_id).sip_access = {"outbound_proxy": "not a name"}
        s.commit()
    assert fetch(client, home).status_code == 503


def test_what_is_written_down_of_a_fetch(client, world, published, on, monkeypatch):
    pid = added(client, world)
    home = address(client, world, pid)
    fetch(client, home)
    first = device(pid)
    assert first.first_fetch_at is not None and first.last_address == "testclient"
    ask = lambda where: deliver.Asked(home["url"].split("/")[-2], "001565abcdef.cfg", basic(home), "curl", where)      # noqa: E731
    with SystemSession() as s:
        assert deliver.answer(s, ask("203.0.113.9"), utcnow()).status == 200
        assert deliver.answer(s, ask("203.0.113.9"), utcnow()).status == 200
    assert actions().count("phone.files_new_address") == 1 and device(pid).last_address == "203.0.113.9" and device(pid).first_fetch_at == first.first_fetch_at
    assert phone_row(pid).model == "T46S" and phone_row(pid).provision["firmware"] == "66.86.0.15"      # a fetch that names no phone changes neither
    with SystemSession() as s:
        assert "203.0.113.9" not in json.dumps([a.detail for a in s.execute(select(AuditLog)).scalars()])   # an address is staff's to see, not the customer's log


def test_the_access_log_does_not_name_an_address():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", f"/provision/yealink/v1/{'S' * 40}/001565abcdef.cfg", "1.1", 200), None)
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    assert record.getMessage() == '1.2.3.4:5 - "GET /provision/yealink/v1/SSSS…/001565abcdef.cfg HTTP/1.1" 200'
    record.args = None
    assert routes.WithoutTokens().filter(record)


def test_a_phone_whose_row_is_gone_gets_nothing(client, world, published, on):
    pid = added(client, world)
    home = address(client, world, pid)
    with SystemSession() as s:
        s.execute(text("delete from enrollment"))
        s.execute(text("delete from phone"))
        s.commit()
    assert fetch(client, home).status_code == 404


# ---- removing ----

def remove(client, world, pid, **params):
    return client.delete(f"/tenants/{world.a}/phones/{pid}", headers=auth("tech"), params=params)


def test_a_removed_phones_password_dies_and_its_address_only_clears_it(client, world, published, on, connect, eng):
    pid = added(client, world)
    home = address(client, world, pid)
    before = value(fetch(client, home), "account.1.password")
    assert card(client, world, pid)["removal"] == {"reset": True, "password": "rotate", "others": 0, "account": ""}
    assert remove(client, world, pid).status_code == 202
    p = phone_row(pid)
    assert p.state == "removed" and sip_password_of(world) != before
    with eng.connect() as c:
        assert c.execute(text("select password from v_extensions where extension = '100'")).scalar() == sip_password_of(world)
    got = card(client, world, pid)["enrollment"]
    assert got["steps"] == ["files_closed", "credential_done", "redirect_removed"]
    assert got["result"]["credential"]["text"] == "Its password no longer works." and "clears its line the next time" in got["result"]["reset"]["text"]
    # What the phone gets from now on: the file that clears it, once (and again within minutes, had it not arrived), and no password in it, old or new.
    assert "overwrite_mode = 1" in fetch(client, home, "001565abcdef.boot").text
    for _ in range(2):
        r = fetch(client, home)
        assert r.text == files.cleared() and before not in r.text and sip_password_of(world) not in r.text
    assert actions().count("phone.files_cleared") == 1
    change(YealinkDevice, pid, cleared_at=utcnow() - timedelta(minutes=11))
    assert fetch(client, home).status_code == 404 and fetch(client, home, "001565abcdef.boot").status_code == 404
    assert client.post(f"/tenants/{world.a}/yealink/phones/{pid}/address", headers=auth("tech")).status_code == 409


def test_a_removed_phone_that_never_comes_back_is_forgotten_after_a_month(client, world, published, on):
    pid = added(client, world)
    home = address(client, world, pid)
    remove(client, world, pid)
    assert card(client, world, pid)["enrollment"]["result"]["reset"]["code"] == "never_here"
    change(YealinkDevice, pid, closed_at=utcnow() - timedelta(days=31))
    assert fetch(client, home).status_code == 404


def here_before(client, world, mac=MAC, **over):
    return add(client, world, for_ada(mac), check=True, **over).json()["rows"][0]["was_here"]


def test_a_phone_added_again_is_sent_on_from_its_old_address_when_somebody_says_so(client, world, published, on):
    old = added(client, world)
    was = address(client, world, old)
    fetch(client, was)
    remove(client, world, old)
    assert here_before(client, world) is True and here_before(client, world, MAC2) is False
    new = added(client, world, for_ada(extension="101"), follow_confirmed=True)
    now_at = address(client, world, new)
    assert now_at["url"] != was["url"]
    assert "overwrite_mode = 0" in fetch(client, was, "001565abcdef.boot").text
    r = fetch(client, was)
    assert value(r, "static.auto_provision.server.url") == now_at["url"] and "account.1" not in r.text and "phone.files_sent_on" in actions()
    with SystemSession() as s:                                      # only one is told, as at a move address
        asked = deliver.Asked(was["url"].split("/")[-2], "001565abcdef.cfg", basic(was), UA, "198.51.100.77")
        assert deliver._leaving(s, s.get(YealinkDevice, uuid.UUID(old)), s.get(Phone, uuid.UUID(old)), "cfg", asked.address, utcnow()).body == files.cleared()
        s.rollback()
        for column, other in (("tenant_id", world.b), ("site_id", world.a2)):                            # and only at the same site: elsewhere its 911 address is another
            s.execute(text(f"update phone set {column} = :b where id = :i"), {"b": other, "i": new})
            assert deliver._home_again(s, s.get(Phone, uuid.UUID(old)), "testclient") is None, column
            s.rollback()
        assert deliver._home_again(s, s.get(Phone, uuid.UUID(old)), "testclient") is not None
        s.rollback()
    assert value(fetch(client, now_at), "account.1.user_name") == "101"
    assert fetch(client, was).text == files.cleared()               # it has moved: whoever asks there now is told nothing


def test_removing_a_phone_and_adding_it_again_shuts_out_whoever_knows_its_address(client, world, published, on):
    """Somebody got hold of a phone's address, by asking first at a move address, say. Its removal ends the password, and adding it again must not lead them to the new one."""
    old = added(client, world)
    was = address(client, world, old)
    fetch(client, was)
    remove(client, world, old)
    new = added(client, world)                                      # nobody said that it may come over by itself
    assert "overwrite_mode = 1" in fetch(client, was, "001565abcdef.boot").text
    r = fetch(client, was)
    assert r.text == files.cleared() and address(client, world, new)["url"] not in r.text and "phone.files_sent_on" not in actions()
    assert phone_row(new).provision["follows"] is False


def test_a_phone_that_cleared_itself_or_was_never_here_can_not_come_over(client, world, published, on):
    first = added(client, world)
    remove(client, world, first)
    assert here_before(client, world) is False                      # it never was
    second = added(client, world)
    home = address(client, world, second)
    fetch(client, home)
    remove(client, world, second)
    assert here_before(client, world) is True
    change(Phone, second, site_id=uuid.UUID(world.a2))              # it was at another site: it comes over when somebody has carried it here, not before
    assert here_before(client, world) is False
    change(Phone, second, site_id=uuid.UUID(world.a1))
    fetch(client, home)
    change(YealinkDevice, second, cleared_at=utcnow() - timedelta(minutes=11))
    assert here_before(client, world) is False
    new = added(client, world, follow_confirmed=True)
    assert phone_row(new).provision["follows"] is False


def test_a_file_that_was_being_written_when_the_removal_began_is_not_given(client, world, published, on, monkeypatch):
    """The engine can take seconds to say a password: what it says then may be the new one, which the phone that is leaving must never have."""
    pid = added(client, world)
    home = address(client, world, pid)
    real = steps.facts

    def slow(*a):
        out = real(*a)
        change(YealinkDevice, pid, closed_at=utcnow())
        return out
    monkeypatch.setattr(steps, "facts", slow)
    r = fetch(client, home)
    assert r.status_code == 503 and sip_password_of(world) not in r.text and device(pid).first_fetch_at is None


def test_a_shared_extension_keeps_its_password_and_the_answer_says_so(client, world, published, on):
    one, _two = added(client, world, for_ada(), for_ada(MAC2, serial=""))
    before = sip_password_of(world)
    assert card(client, world, one)["removal"]["password"] == "shared"
    remove(client, world, one)
    assert sip_password_of(world) == before and "shared with 1 other phone" in card(client, world, one)["enrollment"]["result"]["credential"]["text"]


def test_a_yealink_and_a_grandstream_on_one_extension(client, world, connected, on, gdms, connect, agent, factory):
    """Each is the engine's word for its own make, and removing one leaves the other's password alone."""
    gs = add_grandstream(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    yl = added(client, world)
    agent.regs = [{"extension": "100", "agent": "Yealink SIP-T46S 66.86.0.15"}]
    with SystemSession() as s:
        for p in s.execute(select(Phone)).scalars():
            p.status_due_at = utcnow()
        s.commit()
        assert enroll.refresh_status(s, factory, connect) == 2
    assert (phone_row(yl).registered, phone_row(gs).registered) == (False, False)       # it never fetched its settings: not this one
    fetch(client, address(client, world, yl))
    with SystemSession() as s:
        enroll.refresh_status(s, factory, connect)
    assert phone_row(yl).registered is True
    before = sip_password_of(world)
    remove(client, world, yl)
    assert phone_row(yl).state == "removed" and sip_password_of(world) == before and "000B82ED16CF" in gdms.devices


def test_removing_a_phone_with_the_person_it_brought(client, world, published, on, connect, eng):
    pid = added(client, world, {"mac": MAC, "assign": {"kind": "new", "name": "Cy New"}})
    run(connect)
    work(connect)
    home = address(client, world, pid)
    pw = value(fetch(client, home), "account.1.password")
    assert remove(client, world, pid, with_user=True).status_code == 202
    assert phone_row(pid).state == "removing" and fetch(client, home).text == files.cleared()          # already, while the publish is on its way
    run(connect)
    work(connect)
    assert phone_row(pid).state == "removed" and ps_row(world).published_version == 3
    with SystemSession() as s:
        assert s.get(EngineSecret, (ps_row(world).id, "extension:102")) is None
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where extension = '102' or password = :p"), {"p": pw}).scalar() == 0
    assert "phone.user_removed" in actions()


def test_a_removal_the_engine_stopped_gives_nothing_away_and_is_finished_by_pressing_again(client, world, published, on, connect, agent, eng, monkeypatch):
    pid = added(client, world)
    home = address(client, world, pid)
    fetch(client, home)
    from app.engine import passwords
    real = passwords.set_password
    monkeypatch.setattr(passwords, "set_password", lambda *a, **k: (_ for _ in ()).throw(passwords.PasswordError("OperationalError")))
    remove(client, world, pid)
    p = phone_row(pid)
    assert p.state == "ready" and p.error.startswith("Removal stopped") and "Remove it again" in p.error
    assert fetch(client, home).text == files.cleared()              # the phone is back on the list, its address is not
    monkeypatch.setattr(passwords, "set_password", real)
    remove(client, world, pid)
    assert phone_row(pid).state == "removed"
    assert card(client, world, pid)["enrollment"]["result"]["reset"]["code"] == "clears_itself"


def test_a_password_changed_by_a_removal_that_stopped_is_not_changed_twice(client, world, published, on, cloud, connect):
    pid = added(client, world, redirect_confirmed=True)
    assert phone_row(pid).provision["rps"] == "registered"
    cloud.forbidden = True                                          # Yealink's service refuses the delete (and to say what it holds)
    remove(client, world, pid)
    p, after = phone_row(pid), sip_password_of(world)
    assert p.state == "ready" and p.error_code == "yealink_900403"
    cloud.forbidden = False
    second = added(client, world, for_ada(MAC2, serial=""))         # somebody gives Ada another phone meanwhile
    remove(client, world, pid)
    assert phone_row(pid).state == "removed" and sip_password_of(world) == after and cloud.devices == {}
    got = card(client, world, pid)["enrollment"]
    assert got["result"]["credential"]["code"] == "rotated" and got["steps"] == ["files_closed", "credential_done", "redirect_removed"]
    assert phone_row(second).state == "ready"


def test_a_phone_that_was_never_given_an_address_is_removed_all_the_same(client, world, published, on, monkeypatch):
    monkeypatch.setattr(enroll, "sip_password", lambda *a: (_ for _ in ()).throw(enroll.StepFailed("no_credential", "PhotonVox cannot read it.")))
    pid = added(client, world)
    got = card(client, world, pid)
    assert (got["state"], got["error_code"]) == ("failed", "no_credential") and device(pid) is None
    remove(client, world, pid)
    got = card(client, world, pid)["enrollment"]["result"]
    assert phone_row(pid).state == "removed" and got["reset"]["code"] == "never_here"
    assert got["credential"]["code"] == "not_enrolled"              # PhotonVox set nothing up, so there is no password of this phone's to kill


def test_switched_off_later_phones_can_still_be_removed_but_not_added(client, world, published, on, monkeypatch, connect):
    pid = added(client, world)
    home = address(client, world, pid)
    waiting = added(client, world, {"mac": MAC2, "assign": {"kind": "new", "name": "Cy New"}})
    monkeypatch.setattr(settings, "yealink_phones", "off")
    assert fetch(client, home).status_code == 404 and card(client, world, pid)["vendor"] == "yealink"
    run(connect)
    work(connect)
    assert (phone_row(waiting).state, phone_row(waiting).error) == ("failed", steps.OFF)
    remove(client, world, pid)
    assert phone_row(pid).state == "removed"


# ---- the redirect service ----

def test_a_confirmed_phone_is_entered_at_yealinks_redirect_service(client, world, published, on, cloud):
    pid = added(client, world, redirect_confirmed=True)
    home = address(client, world, pid)
    row = cloud.devices["001565abcdef"]
    assert (row["sn"], row["uniqueServerUrl"], row["authName"], row["password"]) == (SN, home["url"], home["username"], home["password"])
    got = card(client, world, pid)
    assert got["yealink"]["redirect"] == "registered" and got["state"] == "ready"
    pw = sip_password_of(world)
    assert pw not in json.dumps(cloud.calls)                        # Yealink never sees a line's password
    remove(client, world, pid)
    assert cloud.devices == {} and phone_row(pid).state == "removed"
    st = client.get("/platform/yealink", headers=auth("staff")).json()
    assert st["on"] and st["redirect"] and st["last_ok_at"] and cloud.client_secret not in json.dumps(st) and client.get("/platform/yealink", headers=auth("tech")).status_code == 403


def test_nothing_is_entered_there_until_somebody_confirms_that_it_may_be(client, world, published, on, cloud):
    """Entering a phone there takes it away from the provider that has it: never by itself."""
    pid = added(client, world)
    assert cloud.calls == [] and card(client, world, pid)["yealink"]["redirect"] == "not_confirmed"
    ask = lambda **b: client.post(f"/tenants/{world.a}/yealink/phones/{pid}/redirect", headers=auth("tech"), json=b)      # noqa: E731
    assert ask().json()["detail"]["code"] == "confirm_redirect" and cloud.calls == []
    assert ask(confirmed=True).status_code == 202 and "001565abcdef" in cloud.devices and "phone.redirect_confirmed" in actions()


def test_without_a_serial_number_it_can_not_be_entered(client, world, published, on, cloud):
    pid = added(client, world, {"mac": MAC, "extension": "100"}, redirect_confirmed=True)
    assert card(client, world, pid)["yealink"]["redirect"] == "no_serial"
    ask = lambda **b: client.post(f"/tenants/{world.a}/yealink/phones/{pid}/redirect", headers=auth("tech"), json={"confirmed": True, **b})      # noqa: E731
    assert ask().json()["detail"]["code"] == "bad_serial"
    assert ask(serial="1106 3121 1340 2006").status_code == 202 and cloud.devices["001565abcdef"]["sn"] == SN and card(client, world, pid)["serial"] == SN
    change(Phone, pid, state="removing")
    assert ask().json()["detail"]["code"] == "busy"


def test_a_phone_another_company_holds_is_ready_all_the_same_and_says_what_to_do(client, world, published, on, cloud):
    cloud.elsewhere.add("001565abcdef")
    pid = added(client, world, redirect_confirmed=True)
    got = card(client, world, pid)
    assert got["state"] == "ready" and got["yealink"]["redirect"] == "refused" and "release it" in got["yealink"]["redirect_words"]
    remove(client, world, pid)
    assert phone_row(pid).state == "removed" and not any(p == "rps/delDevices" for _m, p, _d in cloud.calls)      # not ours to delete


def test_a_service_that_does_not_answer_is_asked_again_by_itself(client, world, published, on, cloud, connect):
    cloud.down = True
    pid = added(client, world, redirect_confirmed=True)
    assert card(client, world, pid)["yealink"]["redirect"] == "waiting" and phone_row(pid).state == "ready"
    assert "can't reach" in client.get("/platform/yealink", headers=auth("staff")).json()["last_error"]
    look(connect)
    assert card(client, world, pid)["yealink"]["redirect"] == "waiting"
    remove(client, world, pid)                                      # nothing that matters waits for it: the password is dead, the removal is tried again
    with SystemSession() as s:
        e = s.execute(select(Enrollment).where(Enrollment.kind == "remove")).scalar_one()
        assert e.state == "queued" and "credential_done" in e.steps and e.error == rps.UNREACHABLE
    cloud.down = False
    work(connect)
    assert phone_row(pid).state == "removed"


def test_a_silent_service_costs_one_wait_and_not_one_for_every_phone(client, world, published, on, cloud, connect):
    """The worker has one thread, and every customer's phones are looked after on it."""
    cloud.down = True
    asked = []
    real = rps.RpsClient._send
    rps_send = lambda self, *a: (asked.append(a[1]), real(self, *a))[1]      # noqa: E731
    import unittest.mock
    with unittest.mock.patch.object(rps.RpsClient, "_send", rps_send):
        added(client, world, for_ada(), for_ada(MAC2, serial="803050E072200145", extension="101"), {"mac": MAC3, "serial": SN}, redirect_confirmed=True)
        look(connect)
        assert asked == ["token"]
        cloud.down, steps._silent["until"] = False, 0.0             # two minutes later
        look(connect)
    assert len(cloud.devices) == 3


def test_an_answer_nobody_expected_stops_nothing(client, world, published, on, cloud, connect, monkeypatch):
    """The client is written from a document. Whatever the real service says, the round that looks at everybody's phones goes on."""
    monkeypatch.setattr(rps.RpsClient, "add", lambda *a: [][0])
    pid = added(client, world, redirect_confirmed=True)
    got = card(client, world, pid)
    assert got["state"] == "ready" and got["yealink"]["redirect"] == "waiting"
    steps._silent["until"] = 0.0
    assert look(connect) == 1 and "can't read" in client.get("/platform/yealink", headers=auth("staff")).json()["last_error"]


def test_nothing_is_entered_for_a_phone_without_an_address(client, world, published, on, cloud, connect, monkeypatch):
    cloud.down = True
    pid = added(client, world, redirect_confirmed=True)
    cloud.down, steps._silent["until"] = False, 0.0
    monkeypatch.setattr(settings, "yealink_phones", "off")          # the files' name may be gone too
    look(connect)
    monkeypatch.setattr(settings, "yealink_phones", "on")
    change(YealinkDevice, pid, closed_at=utcnow())                  # its removal stopped halfway
    look(connect)
    assert cloud.devices == {}


def test_what_was_entered_once_is_taken_out_whatever_a_later_try_came_to(client, world, published, on, cloud):
    pid = added(client, world, redirect_confirmed=True)
    cloud.forbidden = True
    r = client.post(f"/tenants/{world.a}/yealink/phones/{pid}/redirect", headers=auth("tech"), json={"confirmed": True})
    assert r.status_code == 202 and card(client, world, pid)["yealink"]["redirect"] == "refused"
    assert "contact Photon" in card(client, world, pid)["yealink"]["redirect_words"]      # nobody is told of this by itself, so it doesn't say so
    cloud.forbidden = False
    remove(client, world, pid)
    assert phone_row(pid).state == "removed" and cloud.devices == {}


def test_yealink_down_for_good_stops_a_removal_with_its_reason(client, world, published, on, cloud, connect):
    pid = added(client, world, redirect_confirmed=True)
    cloud.down = True
    remove(client, world, pid)
    for _ in range(enroll.MAX_ATTEMPTS):
        work(connect)
    assert (phone_row(pid).state, phone_row(pid).error_code) == ("ready", "yealink_unreachable")


def test_a_refused_account_is_told_to_staff(client, world, published, on, cloud):
    cloud.client_secret = "changed"
    pid = added(client, world, redirect_confirmed=True)
    assert card(client, world, pid)["yealink"]["redirect"] == "refused"
    assert "refused PhotonVox's account" in client.get("/platform/yealink", headers=auth("staff")).json()["last_error"]


# ---- a site's phones, moved by the provider they come from ----

@pytest.fixture()
def move(client, world, published, on):
    r = client.post(f"/tenants/{world.a}/yealink/move", headers=auth("tech"), json={"site_id": world.a1, "days": 3})
    assert r.status_code == 201, r.text
    return r.json()


def progress(client, world):
    r = client.get(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a1}, headers=auth("tech")).json()
    return r["open"], {p["mac"]: p["state"] for p in r["phones"]}


def test_a_sites_phones_find_their_own_address_through_one(client, world, move, connect, agent):
    pid = added(client, world)
    assert move["open"] and move["url"].startswith(ORIGIN) and progress(client, world) == (True, {MAC: "waiting"})
    # The old provider's change is loaded: the phone asks at the site's address. It keeps its old settings until it has ours.
    assert fetch(client, move, sign=False).status_code == 401
    assert "overwrite_mode = 0" in fetch(client, move, "001565abcdef.boot").text
    r = fetch(client, move)
    assert "account.1" not in r.text and sip_password_of(world) not in r.text and value(r, "static.auto_provision.reboot_force.enable") == "1"
    home = {"url": value(r, "static.auto_provision.server.url"), "username": value(r, "static.auto_provision.server.username"), "password": value(r, "static.auto_provision.server.password")}
    assert home["url"] == address(client, world, pid)["url"] and progress(client, world)[1] == {MAC: "told"}
    assert fetch(client, move).text == r.text                       # it may ask again until it has moved
    assert value(fetch(client, home), "account.1.user_name") == "100" and progress(client, world)[1] == {MAC: "here"}
    assert fetch(client, move).status_code == 404                   # once is all: the address it was told is its own now
    agent.regs = [{"extension": "100", "agent": "Yealink SIP-T46S 66.86.0.15"}]
    look(connect)
    assert progress(client, world)[1] == {MAC: "working"}
    assert {"yealink.move_opened", "phone.files_handed_over"} <= set(actions())


def test_a_move_address_gives_nothing_to_anybody_else(client, world, move):
    added(client, world)
    for name in ("805ec0a1b2c3.cfg", "y000000000000.boot", "001565abcdef.xml"):         # a phone that was not added here, and names that are no phone's
        assert fetch(client, move, name).status_code == 404
    assert fetch(client, move, ua="Yealink SIP-T46S 66.86.0.15 80:5e:c0:a1:b2:c3").status_code == 404
    assert fetch(client, move, password="wrong").status_code == 401
    # Only for a phone of the same site and organization that is ready.
    pid = client.get(f"/tenants/{world.a}/phones", headers=auth("tech")).json()[0]["id"]
    for field, other in (("site_id", uuid.UUID(world.a2)), ("tenant_id", uuid.UUID(world.b)), ("state", "failed")):
        was = getattr(phone_row(pid), field)
        change(Phone, pid, **{field: other})
        assert fetch(client, move).status_code == 404, field
        change(Phone, pid, **{field: was})
    assert fetch(client, move).status_code == 200


def test_the_first_to_ask_is_the_only_one_it_tells(client, world, move):
    """Somebody else who has the site's address and asks for the same phone, from another place, is refused; and the log says so."""
    pid = added(client, world)
    fetch(client, move)
    asked = deliver.Asked(move["url"].split("/")[-2], "001565abcdef.cfg", basic(move), UA, "198.51.100.77")
    with SystemSession() as s:
        assert deliver.answer(s, asked, utcnow()).status == 404
    assert "phone.files_refused" in actions() and device(pid).handed_address == "testclient"


def ask_from(where, home, name="001565abcdef.cfg", ua=UA):
    with SystemSession() as s:
        return deliver.answer(s, deliver.Asked(home["url"].split("/")[-2], name, basic(home), ua, where), utcnow())


def open_move(client, world, **body):
    return client.post(f"/tenants/{world.a}/yealink/move", headers=auth("tech"), json={"site_id": world.a1, **body})


def test_a_move_address_answers_the_site_only(client, world, move):
    """The previous provider's files may be read by anybody who knows a MAC address, so the move address may be too. The first phone that is told its address says
    where the site is; whoever asks from anywhere else after it gets no other phone's."""
    added(client, world, for_ada(), {"mac": MAC2, "extension": "101"})
    assert client.get(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a1}, headers=auth("tech")).json()["networks"] == []
    assert ask_from("203.0.113.7", move, "001565abcdef.boot").status == 200 and move_row(world).networks == []        # asking for the first file says nothing yet
    assert ask_from("203.0.113.7", move).status == 200
    for name in ("805ec0a1b2c3.boot", "805ec0a1b2c3.cfg"):
        assert ask_from("198.51.100.77", move, name, "curl").status == 404
    assert actions().count("phone.files_refused") == 1
    assert ask_from("203.0.113.7", move, "805ec0a1b2c3.cfg", "").status == 200
    assert client.get(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a1}, headers=auth("tech")).json()["networks"] == ["203.0.113.7"]


def move_row(world):
    with SystemSession() as s:
        return s.execute(select(YealinkMove).where(YealinkMove.closed_at.is_(None))).scalar_one()


def test_the_sites_internet_addresses_can_be_named_first(client, world, published, on):
    added(client, world, for_ada(), {"mac": MAC2, "extension": "101"})
    r = open_move(client, world, networks="203.0.113.7, 198.51.100.0/29 2001:db8:1:2::5")
    assert r.status_code == 201 and r.json()["networks"] == ["203.0.113.7", "198.51.100.0/29", "2001:db8:1:2::/64"]
    home = r.json()
    assert ask_from("198.51.100.77", home).status == 404 and "phone.files_refused" in actions()       # not even the first
    assert ask_from("2001:db8:1:2:aaaa::1", home).status == 200
    assert ask_from("198.51.100.3", home, "805ec0a1b2c3.cfg", "").status == 200 and len(move_row(world).networks) == 3
    for bad, say in (("nonsense", "not an internet address"), ("192.168.1.20", "inside a building"), ("100.64.1.1", "inside a building"), ("fe80::1", "inside a building"),
                     ("203.0.0.0/8", "too wide"), ("2001:db8::/32", "too wide"), (" ".join(f"203.0.113.{n}" for n in range(9)), "At most 8")):
        got = open_move(client, world, networks=bad)
        assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_network" and say in got.json()["detail"]["detail"], bad
    assert ask_from("203.0.113.7", home, "805ec0a1b2c3.boot", "").status == 404                        # (told already, elsewhere); and the address that works stayed open


def test_a_phone_for_nobody_stays_with_the_provider_that_gives_it_a_line(client, world, move):
    """Our file for it has no line in it, so it would lose the one it has, and 911 with it."""
    pid = added(client, world, {"mac": MAC, "serial": SN})
    assert fetch(client, move, "001565abcdef.boot").status_code == 404 and fetch(client, move).status_code == 404 and device(pid).handed_at is None
    r = client.put(f"/tenants/{world.a}/yealink/phones/{pid}/user", headers=auth("tech"), json={"user": "u-ada-front", "location_confirmed": True})
    assert r.status_code == 200 and fetch(client, move).status_code == 200


def test_mac_addresses_can_not_be_counted_through_at_a_move_address(client, world, move, monkeypatch):
    added(client, world)
    monkeypatch.setattr(deliver.guesses, "limit", 3)
    for n in range(3):
        assert ask_from("198.51.100.77", move, f"00156500000{n}.cfg", "").status == 404
    assert ask_from("198.51.100.77", move, ua="").status == 404 and device_of(MAC).handed_at is None   # right this time, and still nothing
    assert ask_from("203.0.113.7", move).status == 200                                                 # the site is another place


def device_of(mac):
    with SystemSession() as s:
        return s.execute(select(YealinkDevice).join(Phone, Phone.id == YealinkDevice.phone_id).where(Phone.mac == mac.replace(":", ""))).scalar_one()


def test_an_organization_that_left_moves_no_phones(client, world, move):
    added(client, world)
    with SystemSession() as s:
        s.get(Tenant, uuid.UUID(world.a)).status = "removed"
        s.commit()
    assert fetch(client, move).status_code == 404


def test_a_move_address_ends(client, world, move):
    added(client, world)
    with SystemSession() as s:
        assert deliver.answer(s, deliver.Asked(move["url"].split("/")[-2], "001565abcdef.cfg", basic(move)), utcnow() + timedelta(days=3, minutes=1)).status == 404
    again = client.post(f"/tenants/{world.a}/yealink/move", headers=auth("tech"), json={"site_id": world.a1}).json()
    assert again["url"] != move["url"] and fetch(client, move).status_code == 404 and fetch(client, again, "001565abcdef.boot").status_code == 200
    r = client.delete(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a1}, headers=auth("tech"))
    assert r.json()["open"] is False and fetch(client, again).status_code == 404 and actions().count("yealink.move_closed") == 1
    client.delete(f"/tenants/{world.a}/yealink/move", params={"site_id": world.a1}, headers=auth("tech"))
    assert actions().count("yealink.move_closed") == 1
    assert client.post(f"/tenants/{world.a}/yealink/move", headers=auth("tech"), json={"site_id": world.a1, "days": 15}).status_code == 422
    with SystemSession() as s:                                      # what is kept of it opens nothing
        for m in s.execute(select(YealinkMove)).scalars():
            assert move["password"] not in (m.password_hash, m.username, m.token_hash) and len(m.password_hash) == 64


# ---- firmware ----

def at(world, hour):
    """`hour` o'clock in the night of 2026-12-24 at the main office."""
    with SystemSession() as s:
        zone = s.get(Site, uuid.UUID(world.a1)).timezone
    from zoneinfo import ZoneInfo
    return datetime(2026, 12, 24, hour, 30, tzinfo=ZoneInfo(zone)).astimezone(timezone.utc)


def test_firmware_is_loaded_only_when_chosen_newer_and_at_night(client, world, published, on):
    home = address(client, world, added(client, world))
    url, out = "https://files.example/T46S-66.86.0.165.rom", io.StringIO()
    assert manage.main(["yealink", "firmware", "66.86.0.165", url], out=out) == 0 and json.loads(out.getvalue()) == {"firmware": {"66": {"version": "66.86.0.165", "url": url}}}

    def told(hour, ua=UA):
        asked = deliver.Asked(home["url"].split("/")[-2], "001565abcdef.cfg", basic(home), ua, "testclient")
        with SystemSession() as s:
            body = deliver.answer(s, asked, at(world, hour)).body
        return next(x for x in body.splitlines() if x.startswith("static.firmware.url")).partition("=")[2].strip()
    assert told(3) == url and told(10) == "" and told(3, "Yealink SIP-T46S 66.86.0.165") == "" and told(3, "Yealink SIP-T46U 108.86.0.90") == "" and told(3, "curl") == ""
    assert manage.main(["yealink", "firmware", "66", "off"], out=io.StringIO()) == 0
    assert told(3) == ""


# ---- the operator ----

def test_the_operators_commands_print_no_secret_and_refuse_nonsense(client, world, cloud):
    out = io.StringIO()
    assert manage.main(["yealink", "check"], out=out) == 0 and json.loads(out.getvalue()) == {"host": "us-api.ymcs.yealink.com", "phones_in_the_account": 0}
    bad = {"yealink nonsense": ["yealink", "nonsense"], "firmware": ["yealink", "firmware", "latest", "https://x.example/a.rom"], "http": ["yealink", "firmware", "66.86.0.165", "http://x.example/a"]}
    for argv in bad.values():
        with pytest.raises(SystemExit, match="yealink set"):
            manage.main(argv, out=io.StringIO())
    for key, say in (("", "missing: YEALINK_API_HOST"), ("YEALINK_API_HOST=evil.example\nYEALINK_CLIENT_ID=a\nYEALINK_CLIENT_SECRET=b", "must be one of"),
                     ("YEALINK_API_HOST=us-api.ymcs.yealink.com\nYEALINK_CLIENT_ID=a\nYEALINK_CLIENT_SECRET=topsecret", "refused PhotonVox's account")):
        with pytest.raises(SystemExit, match=say) as e:
            manage.main(["yealink", "set"], stdin=io.StringIO(key), out=io.StringIO())
        assert "topsecret" not in str(e.value)
    with SystemSession() as s:                                      # the account that worked is still there
        row = s.get(YealinkConnection, "default")
        assert row.client_id == cloud.client_id and cloud.client_secret not in row.client_secret_sealed
    out = io.StringIO()
    assert manage.main(["yealink", "firmware"], out=out) == 0 and json.loads(out.getvalue()) == {"firmware": {}}
    assert manage.main(["yealink", "off"], out=io.StringIO()) == 0
    with pytest.raises(SystemExit, match="not connected"):
        manage.main(["yealink", "check"], out=io.StringIO())


def test_gdms_commands_leave_a_yealink_alone(client, world, connected, on, factory):
    added(client, world)
    with pytest.raises(SystemExit, match="not one of GDMS's phones"):
        manage.main(["gdms", "remove-phone", world.a, MAC, "--dry-run"], out=io.StringIO(), gdms_client=factory)


# ---- the pane ----

def test_the_page_of_an_extension_says_what_is_known_of_its_yealink(client, world, published, on):
    pid = added(client, world)
    row = lambda: next(r for r in client.get(f"/tenants/{world.a}/phones/ext", headers=auth("tech")).json()["rows"] if r["extension"] == "100")      # noqa: E731
    assert row()["gdms"] == {"state": "waiting", "tone": "info", "words": "Waiting for the phone", "since": None, "phones": 1, "vendor": "yealink"}
    fetch(client, address(client, world, pid))
    got = row()["gdms"]
    assert got["words"] == "Set up" and got["since"] is not None
    phone, = client.get(f"/tenants/{world.a}/phones/ext/100", headers=auth("tech")).json()["phones"]
    assert (phone["vendor"], phone["model"], phone["firmware"], phone["words"]) == ("yealink", "T46S", "66.86.0.15", "Set up")
    other = next(r for r in client.get(f"/tenants/{world.a}/phones/ext", headers=auth("tech")).json()["rows"] if r["extension"] == "101")
    assert other["gdms"]["state"] == "not_connected" and "vendor" not in other["gdms"]                     # everybody else's column is as it was
