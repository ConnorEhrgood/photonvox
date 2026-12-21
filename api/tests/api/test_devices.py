"""The PhotonVox app's links, devices and pairing (docs/A1-PLAN.md §7, §8.1-8.3; app/routes/devices.py, app/devices.py): enrolling with
PhotonID and each refusal, pairing with an admin's code (single use under two requests at once, expiry, a new code replacing the old, the
same 404 for every failure, the throttles), admins' devices, links and codes kept to their sites, suspended organizations, isolation between
organizations, row-level security at the database, the audit rows, and a canary: no SIP password in any answer or log line."""
from __future__ import annotations

import copy
import json
import logging
import pathlib
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app import crypto, devices
from app.db import SessionLocal, SystemSession
from app.deps import WHILE_SUSPENDED
from app.main import app
from app.models import (AppDevice, AuditLog, EngineSecret, PairingCode, PbxInstance, PhoneSystem, PhoneSystemVersion, PhoneUserLink)
from app.routes import devices as routes
from app.throttle import Throttle
from tests.api.conftest import as_person, auth, pull
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures
from tests.api.test_site_scope import _deps, _routes
from tests.api.test_tenant_status import _status

VECTORS = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract" / "calling" / "v1" / "vectors.json").read_text())
GATEWAY = {"kind": "http", "admin_url": "http://10.10.0.60:8782", "device_url": "wss://10.10.0.60:8443/v1/device"}
CY_PASSWORD = "cy-annex-sip-password-0123456789"
GATEWAY_SECRET = "photonvox gateway TEST-ONLY secret for the API tests, protects nothing"


def tenant_of(world):
    return f"/tenants/{world.a}"


class Dev:
    """A device: its own P-256 key, and the bodies it sends (with a proof signed as packages/calling signs it)."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        raw = self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.public_key, self.sha = devices.b64u(raw), devices.key_sha256(raw)

    def sign(self, string: str, key=None) -> str:
        r, s = decode_dss_signature((key or self.key).sign(string.encode(), ec.ECDSA(hashes.SHA256())))
        return devices.b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def _body(self, string: str, t: int, key=None, **over):
        return {"public_key": self.public_key, "key_alg": "ES256", "platform": "browser", "model": "Chrome on macOS", "app_version": "1.4.0",
                "label": "Work laptop", "proof": {"t": t, "sig": self.sign(string, key)}, **over}

    def enroll(self, tenant_id: str, user_key: str, t=None, signed_for=None, key=None, **over):
        t = int(time.time()) if t is None else t
        return {"user_key": user_key, **self._body(devices.enroll_string(signed_for or tenant_id, user_key, self.sha, t), t, key, **over)}

    def pair(self, code: str, t=None, key=None, signed_code=None, **over):
        t = int(time.time()) if t is None else t
        bare = devices.normalize_code(signed_code or code) or code
        return {"code": code, **self._body(devices.pair_string(bare, self.sha, t), t, key, **over)}


def _version(s, world):
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.a))).scalar_one()
    return ps, s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                          PhoneSystemVersion.number == ps.published_version)).scalar_one()


def edit_published(world, change):
    """Change the published version's document as the system (what a later publish would have made it)."""
    with SystemSession() as s:
        _ps, v = _version(s, world)
        doc = copy.deepcopy(v.document)
        change(doc)
        v.document = doc
        s.commit()


@pytest.fixture()
def ready(client, world, built, connect, gateways):
    """Cedar Works published on an engine with a gateway: Ada Front (100; her email is a-user's) and Ben Office (101) at the main office, and
    Cy Annex (130) at the annex, with the SIP passwords the publish gave them. The gateway is a fake (`ready.gw`) that every route's push
    reaches."""
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202
    run(connect)
    with SystemSession() as s:
        ps, v = _version(s, world)
        s.get(PbxInstance, ps.instance_id).gateway = dict(GATEWAY)
        s.get(PbxInstance, ps.instance_id).gateway_secret_sealed = crypto.seal(GATEWAY_SECRET)
        s.add(EngineSecret(phone_system_id=ps.id, label="extension:130", tenant_id=ps.tenant_id, sealed=crypto.seal(CY_PASSWORD)))
        doc = copy.deepcopy(v.document)
        doc["users"]["u-cy"] = {"name": "Cy Annex", "site": world.a2, "extension": "130"}
        doc["users"]["u-ada-front"]["email"] = "A-User@example.com"
        v.document = doc
        s.commit()
        ps_id, instance_id, domain = ps.id, ps.instance_id, ps.domain_name
    gw = gateways.add(GATEWAY["admin_url"], str(instance_id), GATEWAY_SECRET)
    return SimpleNamespace(base=built, ps_id=ps_id, instance_id=instance_id, domain=domain, gw=gw)


def link(client, world, user_key, sub, who="a-admin"):
    r = client.put(f"/tenants/{world.a}/phone-system/users/{user_key}/link", headers=auth(who), json={"person_id": world.people[sub]})
    assert r.status_code == 200, r.text
    return r.json()


def enroll(client, world, sub, dev, user_key="u-ada-front", **kw):
    return client.post(f"/tenants/{world.a}/me/devices", headers=auth(sub), json=dev.enroll(world.a, user_key, **kw))


def make_code(client, world, user_key="u-ada-front", who="a-admin"):
    r = client.post(f"/tenants/{world.a}/phone-system/users/{user_key}/pairing-codes", headers=auth(who))
    assert r.status_code == 201, r.text
    return r.json()


def pair(client, dev, code, **kw):
    return client.post("/devices/v1/pair", json=dev.pair(code, **kw))


def code_of(r):
    return r.json()["detail"]["code"]


def audit_rows(prefix=""):
    with SystemSession() as s:
        return s.execute(select(AuditLog).where(AuditLog.action.like(f"{prefix}%")).order_by(AuditLog.id)).scalars().all()


# ---- enrolling with PhotonID ----------------------------------------------------------------------------------------------------------------

def test_a_linked_person_sees_their_line_enrolls_a_device_and_sees_it(client, world, ready):
    assert client.get(f"{tenant_of(world)}/me/lines", headers=auth("a-user")).json() == {"lines": [], "gateway": True}       # nothing linked yet
    link(client, world, "u-ada-front", "a-user")
    lines = client.get(f"{tenant_of(world)}/me/lines", headers=auth("a-user")).json()["lines"]
    assert lines == [{"phone_system_id": str(ready.ps_id), "user": "u-ada-front", "extension": "100", "name": "Ada Front", "site_id": world.a1,
                      "ring": "everywhere", "state": "ready", "device_url": GATEWAY["device_url"]}]
    dev = Dev()
    r = enroll(client, world, "a-user", dev)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["gateway_url"] == GATEWAY["device_url"] and body["line"] == {"user": "u-ada-front", "extension": "100", "name": "Ada Front"}
    mine = client.get("/me/devices", headers=auth("a-user")).json()["devices"]
    assert [(d["id"], d["user"], d["state"], d["organization"], d["enrolled_via"], d["key_hint"]) for d in mine] == [
        (body["device_id"], "u-ada-front", "active", "Cedar Works", "photonid", dev.sha[:8])]
    assert "public_key" not in mine[0] and dev.public_key not in json.dumps(mine)
    listed = client.get(f"{tenant_of(world)}/devices", headers=auth("a-admin")).json()["devices"]
    assert [(d["id"], d["person_name"], d["site_id"]) for d in listed] == [(body["device_id"], "A User", world.a1)]
    with SystemSession() as s:
        d = s.get(AppDevice, uuid.UUID(body["device_id"]))
        assert (d.person_id, d.public_key, d.key_sha256, d.platform, d.label, d.wake) == (world.pid("a-user"), dev.public_key, dev.sha, "browser",
                                                                                         "Work laptop", "none")
    row = audit_rows("device.")[-1]
    assert (row.action, row.actor_person_id, row.actor_source, row.target_type, row.target_id) == (
        "device.enrolled", world.pid("a-user"), "direct", "app_device", body["device_id"])
    assert row.detail == {"user_key": "u-ada-front", "platform": "browser", "label": "Work laptop", "key_hint": dev.sha[:8]}


def test_each_enrollment_refusal_has_its_code(client, world, fake, ready):
    a = tenant_of(world)
    link(client, world, "u-ada-front", "a-user")
    r = enroll(client, world, "a-admin", Dev())                                     # the line is someone else's
    assert r.status_code == 403 and code_of(r) == "not_linked"
    assert code_of(enroll(client, world, "a-user", Dev(), user_key="u-nobody")) == "not_linked"
    r = enroll(client, world, "a-user", Dev(), signed_for=world.b)                  # signed for another organization
    assert r.status_code == 422 and code_of(r) == "bad_proof"
    dev = Dev()
    assert code_of(enroll(client, world, "a-user", dev, key=ec.generate_private_key(ec.SECP256R1()))) == "bad_proof"     # another key
    r = enroll(client, world, "a-user", dev, t=int(time.time()) - 301)
    assert r.status_code == 422 and code_of(r) == "stale_proof"
    assert enroll(client, world, "a-user", dev).status_code == 201
    r = enroll(client, world, "a-user", dev)                                        # keys are unique
    assert r.status_code == 409 and code_of(r) == "key_in_use"
    # The line's state: no SIP password held, no gateway, taken over in place, no longer published.
    with SystemSession() as s:
        s.execute(text("update engine_secret set label = 'extension:100x' where label = 'extension:100'"))
        s.commit()
    assert code_of(enroll(client, world, "a-user", Dev())) == "no_credential"
    with SystemSession() as s:
        s.execute(text("update engine_secret set label = 'extension:100' where label = 'extension:100x'"))
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.commit()
    assert code_of(enroll(client, world, "a-user", Dev())) == "no_gateway"
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = dict(GATEWAY)
        s.get(PhoneSystem, ready.ps_id).adoption = {"objects": {}}
        s.commit()
    assert code_of(enroll(client, world, "a-user", Dev())) == "adopted"
    with SystemSession() as s:
        s.get(PhoneSystem, ready.ps_id).adoption = None
        s.commit()
    edit_published(world, lambda d: d["users"].pop("u-ada-front"))
    r = enroll(client, world, "a-user", Dev())
    assert r.status_code == 409 and code_of(r) == "not_published"
    assert client.get(f"{a}/me/lines", headers=auth("a-user")).json()["lines"] == [
        {"phone_system_id": str(ready.ps_id), "user": "u-ada-front", "extension": None, "name": None, "site_id": None, "ring": "everywhere",
         "state": "not_published"}]


def test_my_lines_says_whether_the_app_is_offered_here_even_for_a_person_with_no_line(client, world, ready):
    """`gateway` (the web's Calls tab): the organization's phone system has a gateway. It is told to a person with no link too, so the page can
    say "not offered yet" apart from "you have no line yet", and it is false while the instance has none (A1 lands dormant)."""
    a = tenant_of(world)
    assert client.get(f"{a}/me/lines", headers=auth("a-user")).json() == {"lines": [], "gateway": True}       # no link, app offered
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.commit()
    try:
        assert client.get(f"{a}/me/lines", headers=auth("a-user")).json() == {"lines": [], "gateway": False}
        link(client, world, "u-ada-front", "a-user")
        r = client.get(f"{a}/me/lines", headers=auth("a-user")).json()
        assert r["gateway"] is False and [x["state"] for x in r["lines"]] == ["no_gateway"]
    finally:
        with SystemSession() as s:
            s.get(PbxInstance, ready.instance_id).gateway = dict(GATEWAY)
            s.commit()
    # An adopted phone system (a live customer taken over in place) never offers the app, whatever its engine has: no Calls tab for its people.
    with SystemSession() as s:
        s.get(PhoneSystem, ready.ps_id).adoption = {"objects": {}}
        s.commit()
    try:
        assert client.get(f"{a}/me/lines", headers=auth("a-user")).json()["gateway"] is False        # with a link
        with SystemSession() as s:
            s.query(PhoneUserLink).delete()
            s.commit()
        assert client.get(f"{a}/me/lines", headers=auth("a-user")).json() == {"lines": [], "gateway": False}       # and with none
    finally:
        with SystemSession() as s:
            s.get(PhoneSystem, ready.ps_id).adoption = None
            s.commit()


def test_a_line_at_a_site_the_person_does_not_reach_is_refused_and_not_listed(client, world, ready):
    link(client, world, "u-ada-front", "a-user-s2")                                # the annex's user, linked to a main-office line
    assert client.get(f"{tenant_of(world)}/me/lines", headers=auth("a-user-s2")).json() == {"lines": [], "gateway": True}
    r = enroll(client, world, "a-user-s2", Dev())
    assert r.status_code == 403 and code_of(r) == "site_not_reached"
    link(client, world, "u-cy", "a-user-s2")
    assert [x["user"] for x in client.get(f"{tenant_of(world)}/me/lines", headers=auth("a-user-s2")).json()["lines"]] == ["u-cy"]
    assert enroll(client, world, "a-user-s2", Dev(), user_key="u-cy").status_code == 201


def test_a_line_takes_at_most_ten_devices(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    for _ in range(devices.MAX_DEVICES_PER_LINE):
        assert enroll(client, world, "a-user", Dev()).status_code == 201
    r = enroll(client, world, "a-user", Dev())
    assert r.status_code == 409 and code_of(r) == "too_many_devices"
    first = client.get("/me/devices", headers=auth("a-user")).json()["devices"][-1]["id"]
    assert client.delete(f"/me/devices/{first}", headers=auth("a-user")).status_code == 200
    assert enroll(client, world, "a-user", Dev()).status_code == 201                # a signed-out device frees its place


def test_a_key_enrolled_elsewhere_at_the_same_moment_is_refused_by_the_database(client, world, ready, monkeypatch):
    """Two lines cannot lock each other, so a key both take at once is caught by its unique index: the second is `key_in_use` (enrolling)
    or the same 404 (pairing), and nothing is written."""
    monkeypatch.setattr(routes, "_line_facts", lambda *a: (0, False))              # both checks ran before the other wrote
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-cy", "a-user-s2")
    dev = Dev()
    assert enroll(client, world, "a-user", dev).status_code == 201
    r = enroll(client, world, "a-user-s2", dev, user_key="u-cy")
    assert r.status_code == 409 and code_of(r) == "key_in_use"
    code = make_code(client, world, "u-ben-office")
    assert pair(client, dev, code["code"]).status_code == 404
    assert pair(client, Dev(), code["code"]).status_code == 201                    # the code was not spent
    assert [x.action for x in audit_rows("device.")] == ["device.enrolled", "device.paired"]


def test_before_anything_is_published_there_is_no_line_to_use(client, world, built):
    a = tenant_of(world)
    assert client.get(f"{a}/phone-system/links", headers=auth("a-admin")).json()["users"] == []
    r = client.post(f"{a}/phone-system/users/u-ada-front/pairing-codes", headers=auth("a-admin"))
    assert r.status_code == 409 and code_of(r) == "not_published"
    r = client.put(f"{a}/phone-system/users/u-ada-front/link", headers=auth("a-admin"), json={"person_id": world.people["a-user"]})
    assert r.status_code == 422 and code_of(r) == "not_published"
    b = f"/tenants/{world.b}"                                                       # no phone system at all
    r = client.post(f"{b}/me/devices", headers=auth("b-owner"), json=Dev().enroll(world.b, "u-ada-front"))
    assert r.status_code == 403 and code_of(r) == "not_linked"
    assert client.get(f"{b}/phone-system/links", headers=auth("b-owner")).json()["detail"]["code"] == "no_phone_system"


def test_someone_invited_without_an_email_can_be_linked_and_is_never_suggested(client, world, fake, ready):
    invited = fake.add_person(None, name="Invited")
    fake.grant(invited, world.a, "user")
    assert pull(fake).ok
    got = client.get(f"{tenant_of(world)}/phone-system/links", headers=auth("a-admin")).json()
    assert {"person_id": invited, "name": "Invited", "email": ""} in got["people"]
    assert all(invited not in json.dumps(u["suggested"]) for u in got["users"])
    assert client.put(f"{tenant_of(world)}/phone-system/users/u-ben-office/link", headers=auth("a-admin"),
                      json={"person_id": invited}).status_code == 200


def test_partner_staff_are_never_linked_and_a_link_row_does_not_make_them_so(client, world, ready):
    r = client.put(f"{tenant_of(world)}/phone-system/users/u-ada-front/link", headers=auth("a-admin"), json={"person_id": world.people["tech"]})
    assert r.status_code == 422 and code_of(r) == "not_a_member"
    with SystemSession() as s:                                                     # even if a row said so (D7)
        s.add(PhoneUserLink(phone_system_id=ready.ps_id, user_key="u-ada-front", tenant_id=uuid.UUID(world.a), person_id=world.pid("tech")))
        s.commit()
    r = enroll(client, world, "tech", Dev())
    assert r.status_code == 403 and code_of(r) == "not_linked"
    assert client.get(f"{tenant_of(world)}/me/lines", headers=auth("tech")).json() == {"lines": [], "gateway": True}
    assert client.get(f"{tenant_of(world)}/me/directory", headers=auth("tech")).json() == {"people": []}


def test_a_published_test_key_or_a_malformed_body_is_refused_before_anything(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    body = dev.enroll(world.a, "u-ada-front", public_key=VECTORS["keys"]["device"]["spki"])     # its private half is published
    assert client.post(f"{tenant_of(world)}/me/devices", headers=auth("a-user"), json=body).status_code == 422
    for over in ({"key_alg": "RS256"}, {"platform": "fax"}, {"label": "<script>"}, {"app_version": ""}, {"public_key": dev.public_key[:-4]},
                 {"proof": {"t": "now", "sig": "x"}}):
        assert client.post(f"{tenant_of(world)}/me/devices", headers=auth("a-user"), json={**dev.enroll(world.a, "u-ada-front"), **over}).status_code == 422, over


def test_enrollment_is_throttled_per_person(client, world, ready, monkeypatch):
    monkeypatch.setitem(routes.THROTTLES, "enroll", Throttle(3, 3600))
    for _ in range(3):
        assert enroll(client, world, "a-user", Dev()).status_code == 403            # not linked: refused, but counted
    assert enroll(client, world, "a-user", Dev()).status_code == 429
    assert enroll(client, world, "a-admin", Dev()).status_code == 403              # another person has their own count


def test_a_suspended_organization_takes_no_new_device_but_signs_devices_out(client, world, fake, ready):
    fake.grant(world.people["staff"], world.a, "admin")                            # Photon staff, with a direct grant here
    assert pull(fake).ok
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-ben-office", "staff")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    other = enroll(client, world, "a-user", Dev()).json()["device_id"]
    code = make_code(client, world, "u-ben-office")
    _status(fake, world, "suspended")
    r = enroll(client, world, "a-user", Dev())
    assert r.status_code == 403 and code_of(r) == "organization_suspended"
    r = enroll(client, world, "staff", Dev(), user_key="u-ben-office")             # staff pass the read-only rule; enrollment still refuses
    assert r.status_code == 403 and code_of(r) == "organization_suspended"
    for who in ("a-admin", "staff"):                                               # no new code, also not by staff (§7.4)
        r = client.post(f"{tenant_of(world)}/phone-system/users/u-ada-front/pairing-codes", headers=auth(who))
        assert r.status_code == 403 and code_of(r) == "organization_suspended", who
    assert pair(client, Dev(), code["code"]).status_code == 404                     # a code waiting from before does nothing
    assert client.put(f"{tenant_of(world)}/phone-system/users/u-cy/link", headers=auth("a-admin"),
                      json={"person_id": world.people["a-user"]}).status_code == 403
    # Staff may still link (tenant_ctx's rule for every change): a link gives no device, and neither enrolling nor a code is possible.
    assert client.put(f"{tenant_of(world)}/phone-system/users/u-cy/link", headers=auth("staff"),
                      json={"person_id": world.people["a-user"]}).status_code == 200
    assert client.delete(f"/me/devices/{mine}", headers=auth("a-user")).status_code == 200
    assert client.delete(f"{tenant_of(world)}/devices/{other}", headers=auth("a-admin")).json()["state"] == "signed_out"
    assert client.delete(f"{tenant_of(world)}/phone-system/pairing-codes/{code['id']}", headers=auth("a-admin")).json()["canceled_at"]
    _status(fake, world, "archived")                                               # removed: 404, as everywhere
    assert client.delete(f"{tenant_of(world)}/devices/{other}", headers=auth("a-admin")).status_code == 404


def test_only_the_two_admin_delete_routes_work_while_suspended():
    found = set()
    for route in _routes(app.routes):
        if any(d.call in WHILE_SUSPENDED for d in _deps(route.dependant)):
            found |= {(m, route.path) for m in route.methods}
    assert found == {("DELETE", "/tenants/{tenant_id}/devices/{device_id}"), ("DELETE", "/tenants/{tenant_id}/phone-system/pairing-codes/{code_id}")}
    assert len(WHILE_SUSPENDED) == 2


# ---- your devices -----------------------------------------------------------------------------------------------------------------------------

def test_a_person_signs_out_only_their_own_devices_from_anywhere(client, world, fake, ready):
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-ben-office", "a-admin")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    theirs = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    assert client.delete(f"/me/devices/{theirs}", headers=auth("a-user")).status_code == 404
    assert client.delete(f"/me/devices/{uuid.uuid4()}", headers=auth("a-user")).status_code == 404
    assert client.delete(f"/me/devices/{mine}", headers=auth("stranger")).status_code == 404
    assert client.delete(f"/me/devices/{mine}").status_code == 401
    with SystemSession() as s:                     # their access ends, as the directory's copy has it, and nothing signed the device out yet
        s.execute(text("delete from access where person_id = :p and tenant_id = :t"), {"p": world.people["a-user"], "t": world.a})
        s.commit()
    r = client.delete(f"/me/devices/{mine}", headers=auth("a-user"))
    assert r.status_code == 200 and r.json()["revoked_at"]
    assert client.delete(f"/me/devices/{mine}", headers=auth("a-user")).json() == r.json()                # once
    shown = client.get("/me/devices", headers=auth("a-user")).json()["devices"]
    assert [(d["state"], d["revoked_reason"], d["organization"]) for d in shown] == [("signed_out", "signed_out", None)]
    with SystemSession() as s:
        assert s.get(AppDevice, uuid.UUID(mine)).revoked_by_label == "A User"
    assert [(x.action, x.actor_person_id, x.target_id) for x in audit_rows("device.signed_out")] == [("device.signed_out", world.pid("a-user"), mine)]
    # From P3 on, the directory's removal of their access signs the device out itself (app/gateway/hooks.py): their own sign-out then
    # finds it signed out and answers it as it is.
    other = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    fake.revoke(world.people["a-admin"], world.a)
    assert pull(fake).ok
    r = client.delete(f"/me/devices/{other}", headers=auth("a-admin"))
    assert r.status_code == 200 and [(d["revoked_reason"]) for d in client.get("/me/devices", headers=auth("a-admin")).json()["devices"]
                                     if d["id"] == other] == ["access_removed"]


def test_the_directory_lists_published_people_at_reached_sites_without_emails(client, world, ready):
    a = tenant_of(world)
    assert client.get(f"{a}/me/directory", headers=auth("a-user")).json() == {"people": []}          # not linked: nothing
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-cy", "a-user-s2")
    people = client.get(f"{a}/me/directory", headers=auth("a-user")).json()["people"]
    assert people == [{"user": "u-ada-front", "name": "Ada Front", "extension": "100", "site_name": "Main office"},
                      {"user": "u-ben-office", "name": "Ben Office", "extension": "101", "site_name": "Main office"},
                      {"user": "u-cy", "name": "Cy Annex", "extension": "130", "site_name": "Annex"}]
    assert "example.com" not in json.dumps(people)
    assert [p["user"] for p in client.get(f"{a}/me/directory", headers=auth("a-user-s2")).json()["people"]] == ["u-cy"]


# ---- pairing ------------------------------------------------------------------------------------------------------------------------------

def test_the_new_code_carries_the_app_link_with_this_api_the_line_s_gateway_and_a_listed_pin(client, world, ready, monkeypatch, caplog):
    from urllib.parse import parse_qs, urlsplit
    from app.config import settings
    pin = "n4bQgYhMfWWaL+qgxVrQFaO/TxsrC4Is0V1sFbDwCgg="
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(settings, "api_url", "")
    monkeypatch.setattr(settings, "gateway_pins", "")
    c = make_code(client, world)
    bare = c["code"].replace("-", "")
    assert c["app_link"] == ("photonvox://pair?c=" + bare + "&a=http%3A%2F%2Ftestserver&g=wss%3A%2F%2F10.10.0.60%3A8443%2Fv1%2Fdevice")
    assert c["payload"] == f"http://localhost:5183/pair#{bare}"                     # the web link is unchanged
    assert 890 <= c["expires_in"] <= 900                                            # the server's own count, for an admin whose clock is off
    monkeypatch.setattr(settings, "api_url", "https://api.vox.example/")
    monkeypatch.setattr(settings, "gateway_pins", f"wss://10.10.0.60:8443={pin}")
    c2 = make_code(client, world)
    q = parse_qs(urlsplit(c2["app_link"]).query, strict_parsing=True)
    assert q == {"c": [c2["code"].replace("-", "")], "a": ["https://api.vox.example"], "g": [GATEWAY["device_url"]], "p": [pin]}
    # the code is in the link and the answer only: not in the audit trail, the code list or a log line
    trail = json.dumps([[r.action, r.detail] for r in audit_rows()], default=str)
    listed = json.dumps(client.get(f"{tenant_of(world)}/phone-system/pairing-codes", headers=auth("a-admin")).json())
    for code in (bare, q["c"][0]):
        assert code not in trail + listed + caplog.text


def test_an_admin_makes_a_code_and_a_device_pairs_with_it_once(client, world, ready):
    c = make_code(client, world)
    bare = c["code"].replace("-", "")
    assert len(c["code"]) == 9 and c["code"][4] == "-" and c["payload"] == f"http://localhost:5183/pair#{bare}"
    listed = client.get(f"{tenant_of(world)}/phone-system/pairing-codes", headers=auth("a-admin")).json()["codes"]
    assert [(x["id"], x["user"], x["hint"], x["created_by"]) for x in listed] == [(c["id"], "u-ada-front", bare[:2], "A Admin")]
    assert bare not in json.dumps(listed)
    dev = Dev()
    r = pair(client, dev, c["code"].lower())                                       # typed in any case
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["tenant_id"] == world.a and body["gateway_url"] == GATEWAY["device_url"] and body["line"] == {
        "user": "u-ada-front", "extension": "100", "name": "Ada Front"}
    r2 = pair(client, Dev(), c["code"])
    assert r2.status_code == 404 and code_of(r2) == "invalid_code"                 # used once
    assert client.get(f"{tenant_of(world)}/phone-system/pairing-codes", headers=auth("a-admin")).json() == {"codes": []}
    d = client.get(f"{tenant_of(world)}/devices", headers=auth("a-admin")).json()["devices"][0]
    assert (d["id"], d["enrolled_via"], d["person_id"], d["person_name"]) == (body["device_id"], "pairing", None, None)
    with SystemSession() as s:
        row = s.get(PairingCode, uuid.UUID(c["id"]))
        assert row.used_by_device_id == uuid.UUID(body["device_id"]) and row.code_mac != bare and len(row.code_mac) == 64
    paired = audit_rows("device.paired")[0]
    assert (paired.actor_person_id, paired.actor_label, paired.actor_source, paired.tenant_id) == (None, "paired device", "device", uuid.UUID(world.a))
    assert paired.detail == {"user_key": "u-ada-front", "platform": "browser", "pairing_code_id": c["id"]}
    made = audit_rows("pairing_code.made")[0]
    assert made.detail["hint"] == bare[:2] and made.detail["user_key"] == "u-ada-front" and bare not in json.dumps(made.detail)
    assert bare[:3] not in json.dumps(listed) + json.dumps(made.detail)             # two characters only: 30 of the 40 bits stay unknown


def test_a_code_is_used_once_under_two_requests_at_once(client, world, ready, monkeypatch):
    c = make_code(client, world)
    real = devices.verify

    def slow(*a):
        time.sleep(0.5)                       # the first holds the code's row lock while the second arrives
        return real(*a)
    monkeypatch.setattr(routes.devices, "verify", slow)
    gate, results = threading.Barrier(2), []

    def attempt():
        body, own = Dev().pair(c["code"]), TestClient(app)          # a client each: two requests in flight at once
        gate.wait()
        results.append(own.post("/devices/v1/pair", json=body).status_code)
    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(results) == [201, 404]
    with SystemSession() as s:
        assert len(s.execute(select(AppDevice)).scalars().all()) == 1


def test_a_code_whose_phone_system_is_gone_or_replaced_is_the_same_404(client, world, ready, caplog):
    """A code waiting for a phone system the organization no longer has: once a 500 (gone) or a device on a phone system that is not there
    (replaced). Each is logged with the code's id."""
    caplog.set_level(logging.INFO, logger="photonvox.devices")
    gone, moved = make_code(client, world, "u-ada-front"), make_code(client, world, "u-ben-office")
    with SystemSession() as s:
        s.execute(text("update pairing_code set phone_system_id = gen_random_uuid() where id = :i"), {"i": moved["id"]})
        s.commit()
    r = pair(client, Dev(), moved["code"])
    assert r.status_code == 404 and code_of(r) == "invalid_code"
    with SystemSession() as s:                      # removed, as `manage demo remove` removes the demo's
        s.execute(text("delete from phone_system"))
        s.commit()
    r = pair(client, Dev(), gone["code"])
    assert r.status_code == 404 and code_of(r) == "invalid_code"
    assert caplog.text.count("refused: no_phone_system") == 2 and gone["id"] in caplog.text and moved["id"] in caplog.text
    with SystemSession() as s:
        assert s.execute(select(AppDevice)).first() is None


def test_a_proof_time_out_of_range_is_a_malformed_body(client, world, ready):
    """A time too large for a float once answered 500 both ways in (OverflowError in devices.fresh). It is now outside the body's range
    (0 to 2^53 - 1): a 422 before anything is looked up, and the code is not spent."""
    link(client, world, "u-ada-front", "a-user")
    c, dev = make_code(client, world, "u-ben-office"), Dev()
    for t in (10**400, 2**53, -1):
        assert enroll(client, world, "a-user", dev, t=t).status_code == 422, t
        assert pair(client, dev, c["code"], t=t).status_code == 422, t
    assert pair(client, dev, c["code"]).status_code == 201


def test_every_pairing_failure_is_the_same_404(client, world, ready, monkeypatch):
    monkeypatch.setitem(routes.THROTTLES, "pair_ip", Throttle(100, 60))             # more tries than one address gets a minute
    dev, answers = Dev(), []
    expired, canceled, kept = make_code(client, world, "u-ada-front"), make_code(client, world, "u-ben-office"), make_code(client, world, "u-cy")
    with SystemSession() as s:
        s.get(PairingCode, uuid.UUID(expired["id"])).expires_at = s.get(PairingCode, uuid.UUID(expired["id"])).created_at
        s.commit()
    assert client.delete(f"{tenant_of(world)}/phone-system/pairing-codes/{canceled['id']}", headers=auth("a-admin")).status_code == 200
    answers.append(pair(client, dev, "ABCD-EFGH"))                                  # no such code
    answers.append(pair(client, dev, "nonsense!"))                                   # not a code at all
    answers.append(pair(client, dev, "K7MP-Q2ß"))
    answers.append(pair(client, dev, expired["code"]))
    answers.append(pair(client, dev, canceled["code"]))
    answers.append(pair(client, dev, kept["code"], key=ec.generate_private_key(ec.SECP256R1())))      # a bad proof
    answers.append(pair(client, dev, kept["code"], t=int(time.time()) - 600))                         # a stale proof
    answers.append(pair(client, dev, kept["code"], signed_code="ABCDEFGH"))                           # signed for another code
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.commit()
    answers.append(pair(client, dev, kept["code"]))                                  # the line is not ready
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = dict(GATEWAY)
        s.commit()
    link(client, world, "u-ada-front", "a-user")
    taken = enroll(client, world, "a-user", dev)
    assert taken.status_code == 201
    answers.append(pair(client, dev, kept["code"]))                                  # the key is in use
    assert len(answers) == 10 and {(r.status_code, json.dumps(r.json(), sort_keys=True)) for r in answers} == {(404, json.dumps(
        {"detail": {"code": "invalid_code", "detail": "That code isn't valid. Ask your admin for a new one."}}, sort_keys=True))}
    assert pair(client, Dev(), kept["code"]).status_code == 201                      # none of that spent the code


def test_a_new_code_for_the_same_user_cancels_the_earlier_one(client, world, ready):
    first, second = make_code(client, world), make_code(client, world)
    assert pair(client, Dev(), first["code"]).status_code == 404
    assert [x["id"] for x in client.get(f"{tenant_of(world)}/phone-system/pairing-codes", headers=auth("a-admin")).json()["codes"]] == [second["id"]]
    assert pair(client, Dev(), second["code"]).status_code == 201
    canceled = audit_rows("pairing_code.canceled")
    assert [(x.target_id, x.detail["reason"]) for x in canceled] == [(first["id"], "replaced")]


def test_codes_are_made_only_for_a_ready_published_line_in_reach_and_at_most_fifty_wait(client, world, ready, monkeypatch):
    a = tenant_of(world)
    r = client.post(f"{a}/phone-system/users/u-nobody/pairing-codes", headers=auth("a-admin"))
    assert r.status_code == 409 and code_of(r) == "not_published"
    assert client.post(f"{a}/phone-system/users/u-cy/pairing-codes", headers=auth("a-admin-s1")).status_code == 404     # the annex's
    assert client.post(f"{a}/phone-system/users/u-ada-front/pairing-codes", headers=auth("a-user")).status_code == 403
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.commit()
    r = client.post(f"{a}/phone-system/users/u-ada-front/pairing-codes", headers=auth("a-admin"))
    assert r.status_code == 409 and code_of(r) == "no_gateway"
    with SystemSession() as s:
        s.get(PbxInstance, ready.instance_id).gateway = dict(GATEWAY)
        s.commit()
    monkeypatch.setattr(devices, "PENDING_CODES_PER_ORG", 2)
    make_code(client, world, "u-ada-front")
    make_code(client, world, "u-ben-office")
    r = client.post(f"{a}/phone-system/users/u-cy/pairing-codes", headers=auth("a-admin"))
    assert r.status_code == 409 and code_of(r) == "too_many_codes"
    make_code(client, world, "u-ada-front")                                         # replacing one is not one more


def test_a_code_clash_asks_to_try_again(client, world, ready, monkeypatch):
    monkeypatch.setattr(devices, "new_code", lambda: "K7MPQ2XR")
    make_code(client, world, "u-ada-front")
    r = client.post(f"{tenant_of(world)}/phone-system/users/u-ben-office/pairing-codes", headers=auth("a-admin"))
    assert r.status_code == 503 and code_of(r) == "try_again"


def test_pairing_and_code_making_are_throttled(client, world, ready, monkeypatch):
    for _ in range(10):
        assert pair(client, Dev(), "ABCD-EFGH").status_code == 404
    r = pair(client, Dev(), "ABCD-EFGH")
    assert r.status_code == 429                                                     # 10 a minute from one address
    assert client.post("/devices/v1/pair", json={"nothing": True}).status_code == 429          # JSON that is no pairing is counted too
    # A body that is not JSON at all is refused before the throttles run (FastAPI parses it first); it cannot try a code.
    assert client.post("/devices/v1/pair", content=b"{not json", headers={"content-type": "application/json"}).status_code == 422
    monkeypatch.setitem(routes.THROTTLES, "pair_ip", Throttle(1000, 60))
    monkeypatch.setitem(routes.THROTTLES, "pair_all", Throttle(2, 60))
    assert [pair(client, Dev(), "ABCD-EFGH").status_code for _ in range(3)] == [404, 404, 429]       # host-wide
    monkeypatch.setitem(routes.THROTTLES, "pairing_make", Throttle(2, 3600))
    make_code(client, world, "u-ada-front")
    make_code(client, world, "u-ben-office")
    assert client.post(f"{tenant_of(world)}/phone-system/users/u-cy/pairing-codes", headers=auth("a-admin")).status_code == 429


def test_canceling_codes_and_who_sees_them(client, world, ready):
    a = tenant_of(world)
    annex = make_code(client, world, "u-cy")
    main = make_code(client, world, "u-ada-front")
    assert [x["user"] for x in client.get(f"{a}/phone-system/pairing-codes", headers=auth("a-admin-s1")).json()["codes"]] == ["u-ada-front"]
    assert client.delete(f"{a}/phone-system/pairing-codes/{annex['id']}", headers=auth("a-admin-s1")).status_code == 404
    assert client.delete(f"{a}/phone-system/pairing-codes/{uuid.uuid4()}", headers=auth("a-admin")).status_code == 404
    assert client.delete(f"/tenants/{world.b}/phone-system/pairing-codes/{main['id']}", headers=auth("b-owner")).status_code == 404
    r = client.delete(f"{a}/phone-system/pairing-codes/{main['id']}", headers=auth("a-admin-s1"))
    assert r.status_code == 200 and r.json()["canceled_at"]
    again = client.delete(f"{a}/phone-system/pairing-codes/{main['id']}", headers=auth("a-admin-s1")).json()
    assert again["canceled_at"] == r.json()["canceled_at"]
    assert len(audit_rows("pairing_code.canceled")) == 1
    edit_published(world, lambda d: d["users"].pop("u-cy"))                          # a code whose user is gone: whole-organization admins only
    assert [x["user"] for x in client.get(f"{a}/phone-system/pairing-codes", headers=auth("a-admin")).json()["codes"]] == ["u-cy"]
    assert client.get(f"{a}/phone-system/pairing-codes", headers=auth("a-admin-s1")).json() == {"codes": []}


# ---- admins: devices and links ----------------------------------------------------------------------------------------------------------------

def test_admins_list_and_sign_out_devices_at_their_sites(client, world, ready):
    a = tenant_of(world)
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-cy", "a-user-s2")
    main = enroll(client, world, "a-user", Dev()).json()["device_id"]
    annex = enroll(client, world, "a-user-s2", Dev(), user_key="u-cy").json()["device_id"]
    ids = lambda who, q="": [d["id"] for d in client.get(f"{a}/devices{q}", headers=auth(who)).json()["devices"]]      # noqa: E731
    assert set(ids("a-admin")) == {main, annex} and set(ids("tech")) == {main, annex}
    assert ids("a-admin-s1") == [main] and ids("a-admin", "?user=u-cy") == [annex]
    assert client.get(f"{a}/devices?user=Not A Key", headers=auth("a-admin")).status_code == 422
    assert client.get(f"{a}/devices", headers=auth("a-user")).status_code == 403
    assert client.delete(f"{a}/devices/{annex}", headers=auth("a-admin-s1")).status_code == 404
    assert client.delete(f"{a}/devices/{annex}", headers=auth("a-user-s2")).status_code == 403
    assert client.delete(f"/tenants/{world.b}/devices/{annex}", headers=auth("b-owner")).status_code == 404
    r = client.delete(f"{a}/devices/{annex}", headers=auth("tech"))
    assert r.status_code == 200 and (r.json()["state"], r.json()["revoked_reason"]) == ("signed_out", "revoked")
    assert client.delete(f"{a}/devices/{annex}", headers=auth("tech")).json()["revoked_at"] == r.json()["revoked_at"]
    assert ids("a-admin") == [main, annex]                                          # active first
    rows = audit_rows("device.revoked")
    assert [(x.actor_person_id, x.actor_source, x.target_id, x.detail) for x in rows] == [
        (world.pid("tech"), "partner", annex, {"user_key": "u-cy", "reason": "revoked"})]


def test_links_with_suggestions_and_the_people_who_can_be_linked(client, world, ready):
    a = tenant_of(world)
    got = client.get(f"{a}/phone-system/links", headers=auth("a-admin")).json()
    assert [(u["user"], u["extension"], u["link"]) for u in got["users"]] == [("u-ada-front", "100", None), ("u-ben-office", "101", None),
                                                                              ("u-cy", "130", None)]
    assert got["users"][0]["suggested"] == [{"person_id": world.people["a-user"], "name": "A User", "email": "a-user@example.com"}]
    assert {p["name"] for p in got["people"]} == {"A Owner", "A Admin", "A Admin S1", "A User", "A User S2"}        # never partner staff
    link(client, world, "u-ada-front", "a-user")
    got = client.get(f"{a}/phone-system/links", headers=auth("a-admin")).json()
    ada = got["users"][0]
    assert ada["link"]["person_id"] == world.people["a-user"] and ada["link"]["name"] == "A User" and ada["link"]["linked_by"] == "A Admin"
    assert ada["suggested"] == []
    mine = client.get(f"{a}/phone-system/links", headers=auth("a-admin-s1")).json()
    assert [u["user"] for u in mine["users"]] == ["u-ada-front", "u-ben-office"]
    assert "A User S2" not in {p["name"] for p in mine["people"]}                   # shares no site with them
    assert client.get(f"{a}/phone-system/links", headers=auth("a-user")).status_code == 403


def test_linking_needs_a_direct_member_and_a_published_user_in_reach(client, world, fake, ready):
    a = tenant_of(world)
    put = lambda user, pid, who="a-admin": client.put(f"{a}/phone-system/users/{user}/link", headers=auth(who), json={"person_id": pid})   # noqa: E731
    assert code_of(put("u-ada-front", world.people["stranger"])) == "not_a_member"
    assert code_of(put("u-ada-front", world.people["b-owner"])) == "not_a_member"
    assert code_of(put("u-ada-front", str(uuid.uuid4()))) == "not_a_member"
    r = put("u-nobody", world.people["a-user"])
    assert r.status_code == 422 and code_of(r) == "not_published"
    assert put("u-cy", world.people["a-user"], who="a-admin-s1").status_code == 404
    assert put("Bad Key", world.people["a-user"]).status_code == 422
    fake.remove_person(world.people["a-user-s2"])                                    # no longer active
    assert pull(fake).ok
    assert code_of(put("u-cy", world.people["a-user-s2"])) == "not_a_member"
    assert put("u-ada-front", world.people["a-user"]).status_code == 200
    assert put("u-ada-front", world.people["a-user"]).status_code == 200              # the same again: nothing changes
    assert [x.action for x in audit_rows("phone_user.")] == ["phone_user.linked"]
    with SystemSession() as s:
        assert s.get(PhoneUserLink, (ready.ps_id, "u-ada-front")).person_id == world.pid("a-user")


def test_moving_or_ending_a_link_signs_the_lines_devices_out(client, world, ready):
    a = tenant_of(world)
    link(client, world, "u-ada-front", "a-user")
    first = enroll(client, world, "a-user", Dev()).json()["device_id"]
    paired = pair(client, Dev(), make_code(client, world)["code"]).json()["device_id"]
    link(client, world, "u-ada-front", "a-owner")                                   # moved to someone else
    def reasons():
        return {d["id"]: d["revoked_reason"] for d in client.get(f"{a}/devices", headers=auth("a-admin")).json()["devices"]}
    assert reasons() == {first: "link_removed", paired: "link_removed"}
    assert client.get(f"{a}/me/lines", headers=auth("a-user")).json() == {"lines": [], "gateway": True}
    third = enroll(client, world, "a-owner", Dev()).json()["device_id"]
    assert client.delete(f"{a}/phone-system/users/u-cy/link", headers=auth("a-admin")).status_code == 404      # no link there
    assert client.delete(f"{a}/phone-system/users/u-ada-front/link", headers=auth("a-admin-s1")).json() == {"user": "u-ada-front", "devices_signed_out": 1}
    assert reasons()[third] == "link_removed"
    assert client.delete(f"{a}/phone-system/users/u-ada-front/link", headers=auth("a-admin")).status_code == 404
    link(client, world, "u-cy", "a-user-s2")
    assert client.delete(f"{a}/phone-system/users/u-cy/link", headers=auth("a-admin-s1")).status_code == 404    # not their site
    edit_published(world, lambda d: d["users"].pop("u-cy"))                          # a link whose user is gone: whole-organization admins only
    assert client.delete(f"{a}/phone-system/users/u-cy/link", headers=auth("a-admin-s1")).status_code == 404
    assert client.delete(f"{a}/phone-system/users/u-cy/link", headers=auth("a-admin")).status_code == 200
    actions = [(x.action, x.detail.get("person_id")) for x in audit_rows("phone_user.")]
    assert actions == [("phone_user.linked", world.people["a-user"]), ("phone_user.unlinked", world.people["a-user"]),
                       ("phone_user.linked", world.people["a-owner"]), ("phone_user.unlinked", world.people["a-owner"]),
                       ("phone_user.linked", world.people["a-user-s2"]), ("phone_user.unlinked", world.people["a-user-s2"])]


def _first_line_lock_waits(monkeypatch):
    """From now on, the first request to take a line's lock waits just before it until the test says go: what another request does meanwhile."""
    real, waiting, go, calls = routes._line_lock, threading.Event(), threading.Event(), []

    def lock(db, *a):
        calls.append(a)
        if len(calls) == 1:
            waiting.set()
            go.wait(30)
        real(db, *a)
    monkeypatch.setattr(routes, "_line_lock", lock)
    return waiting, go


def _in_thread(method, url, who):
    out = []
    t = threading.Thread(target=lambda: out.append(TestClient(app).request(method, url, headers=auth(who))))
    t.start()
    return t, out


def test_an_unlink_removes_the_link_it_finds_once_it_holds_the_line(client, world, ready, monkeypatch):
    """A PUT that relinks the line while a DELETE waits for it: the DELETE removes the new link and audits that one (it once read the link
    before taking the lock, removed the new person's link and audited the earlier person)."""
    url = f"{tenant_of(world)}/phone-system/users/u-ada-front/link"
    link(client, world, "u-ada-front", "a-user")
    waiting, go = _first_line_lock_waits(monkeypatch)
    t, out = _in_thread("DELETE", url, "a-admin")
    assert waiting.wait(30)
    link(client, world, "u-ada-front", "a-owner")
    go.set()
    t.join(30)
    assert out[0].status_code == 200
    with SystemSession() as s:
        assert s.get(PhoneUserLink, (ready.ps_id, "u-ada-front")) is None
    assert [(x.action, x.detail["person_id"]) for x in audit_rows("phone_user.")] == [
        ("phone_user.linked", world.people["a-user"]), ("phone_user.unlinked", world.people["a-user"]),
        ("phone_user.linked", world.people["a-owner"]), ("phone_user.unlinked", world.people["a-owner"])]


def test_two_unlinks_at_once_end_the_link_once(client, world, ready, monkeypatch):
    url = f"{tenant_of(world)}/phone-system/users/u-ada-front/link"
    link(client, world, "u-ada-front", "a-user")
    assert enroll(client, world, "a-user", Dev()).status_code == 201
    waiting, go = _first_line_lock_waits(monkeypatch)
    t, out = _in_thread("DELETE", url, "a-admin")
    assert waiting.wait(30)
    second = client.delete(url, headers=auth("a-owner"))
    go.set()
    t.join(30)
    assert second.json() == {"user": "u-ada-front", "devices_signed_out": 1} and out[0].status_code == 404
    assert [x.action for x in audit_rows("phone_user.")] == ["phone_user.linked", "phone_user.unlinked"]
    assert [x.detail["reason"] for x in audit_rows("device.revoked")] == ["link_removed"]


# ---- isolation, tokens, roles ------------------------------------------------------------------------------------------------------------------

WRITES = [("POST", "/me/devices"), ("DELETE", "/devices/{d}"), ("PUT", "/phone-system/users/u-ada-front/link"),
          ("DELETE", "/phone-system/users/u-ada-front/link"), ("POST", "/phone-system/users/u-ada-front/pairing-codes"),
          ("DELETE", "/phone-system/pairing-codes/{d}")]


@pytest.mark.parametrize("method,path", WRITES)
def test_every_write_is_404_for_another_organization_and_strangers_and_401_without_a_token(client, world, method, path):
    url = tenant_of(world) + path.format(d=uuid.uuid4())
    body = {"person_id": world.people["a-user"]} if method == "PUT" else (Dev().enroll(world.a, "u-ada-front") if path == "/me/devices" else None)
    for who in ("b-owner", "stranger"):
        assert client.request(method, url, headers=auth(who), json=body).status_code == 404, who
    assert client.request(method, url, json=body).status_code == 401


def test_a_plain_user_gets_403_on_every_admin_route(client, world):
    a = tenant_of(world)
    for method, path in [("GET", "/devices"), ("GET", "/phone-system/links"), ("GET", "/phone-system/pairing-codes")] + WRITES[1:]:
        body = {"person_id": world.people["a-user"]} if method == "PUT" else None
        assert client.request(method, a + path.format(d=uuid.uuid4()), headers=auth("a-user"), json=body).status_code == 403, path


def test_the_phone_system_says_it_serves_the_app_once_its_instance_has_a_gateway(client, world, ready):
    assert client.get(f"{tenant_of(world)}/phone-system", headers=auth("a-admin")).json()["apps"] is True


# ---- row-level security --------------------------------------------------------------------------------------------------------------------

def test_at_the_database_each_person_sees_only_their_devices_and_admins_their_organizations(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-cy", "a-user-s2")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    theirs = enroll(client, world, "a-user-s2", Dev(), user_key="u-cy").json()["device_id"]

    def seen(sub, model=AppDevice):
        with as_person(world.pid(sub)) as s:
            return {str(x.id) if model is AppDevice else x.user_key for x in s.execute(select(model)).scalars()}
    assert seen("a-user") == {mine} and seen("a-user-s2") == {theirs} and seen("a-admin") == {mine, theirs}
    assert seen("b-owner") == set() and seen("stranger") == set()
    assert seen("a-user", PhoneUserLink) == {"u-ada-front"} and seen("a-admin", PhoneUserLink) == {"u-ada-front", "u-cy"}
    assert seen("b-owner", PhoneUserLink) == set()
    make_code(client, world)
    assert seen("a-user", PairingCode) == set() and seen("a-admin", PairingCode) == {"u-ada-front"} and seen("b-owner", PairingCode) == set()


def test_at_the_database_a_device_never_changes_hands(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-cy", "a-user-s2")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    theirs = enroll(client, world, "a-user-s2", Dev(), user_key="u-cy").json()["device_id"]
    for sub in ("a-user", "a-admin"):
        for sql in ("update app_device set user_key = 'u-ben-office'", "update app_device set person_id = null",
                    "update app_device set public_key = 'x'", "delete from app_device"):
            with as_person(world.pid(sub)) as s:
                with pytest.raises(ProgrammingError):                                # not allowed at all: the column grant
                    s.execute(text(sql))
    with as_person(world.pid("a-user")) as s:                                      # their own revocation and label only
        assert s.execute(text("update app_device set label = 'Mine' where id = :i"), {"i": mine}).rowcount == 1
        assert s.execute(text("update app_device set label = 'Theirs' where id = :i"), {"i": theirs}).rowcount == 0
        s.commit()
    with as_person(world.pid("a-user")) as s:                                      # never one for someone else, or in another organization
        for pid, tid in ((world.pid("a-user-s2"), world.a), (world.pid("a-user"), world.b)):
            with pytest.raises(DBAPIError):
                s.execute(text("insert into app_device (id, tenant_id, phone_system_id, user_key, person_id, enrolled_via, public_key, key_sha256, "
                               "platform) values (gen_random_uuid(), :t, :p, 'u-ada-front', :who, 'photonid', 'k', :sha, 'browser')"),
                          {"t": tid, "p": ready.ps_id, "who": pid, "sha": uuid.uuid4().hex})
            s.rollback()
    with SessionLocal() as s:
        with pytest.raises(ProgrammingError):                                      # what each gateway was sent is the system's
            s.execute(text("select * from gateway_push"))


def test_at_the_database_a_signed_out_device_stays_signed_out(client, world, ready):
    """The app role reaches a device with an UPDATE only while it is active: not the person (who once could undo an admin's sign-out), not an
    admin, not partner staff."""
    link(client, world, "u-ada-front", "a-user")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    assert client.delete(f"{tenant_of(world)}/devices/{mine}", headers=auth("a-admin")).json()["revoked_reason"] == "revoked"
    for sub in ("a-user", "a-admin", "tech"):
        with as_person(world.pid(sub)) as s:
            for sql in ("update app_device set revoked_at = null, revoked_reason = '', revoked_by_label = '' where id = :i",
                        "update app_device set label = 'Back again' where id = :i"):
                assert s.execute(text(sql), {"i": mine}).rowcount == 0, (sub, sql)
            assert s.execute(select(AppDevice.id).where(AppDevice.id == uuid.UUID(mine)).with_for_update()).first() is None, sub
            s.commit()
    with SystemSession() as s:
        d = s.get(AppDevice, uuid.UUID(mine))
        assert (d.revoked_at is not None, d.revoked_reason, d.label) == (True, "revoked", "Work laptop")
    assert client.delete(f"{tenant_of(world)}/devices/{mine}", headers=auth("a-admin")).json()["revoked_reason"] == "revoked"   # as it is


def test_at_the_database_a_device_is_added_only_on_its_persons_own_line(client, world, ready):
    """`app_device_self_insert` needs the person's link to that line in that organization, and admins add no device at all (pairing is the
    system's): once anyone could add one on any line, or any phone system, of their organization."""
    link(client, world, "u-ada-front", "a-user")
    link(client, world, "u-ben-office", "a-owner")

    def adds(sub, user_key, ps=None, person=None):
        with as_person(world.pid(sub)) as s:
            try:
                s.execute(text("insert into app_device (id, tenant_id, phone_system_id, user_key, person_id, enrolled_via, public_key, key_sha256, "
                               "platform) values (gen_random_uuid(), :t, :p, :u, :who, 'photonid', 'k', :sha, 'browser')"),
                          {"t": world.a, "p": ps or ready.ps_id, "u": user_key, "who": person or world.pid(sub), "sha": uuid.uuid4().hex})
                s.commit()
            except DBAPIError:
                return False
        return True
    assert not adds("a-user", "u-ben-office")                                       # someone else's line
    assert not adds("a-user", "u-cy")                                               # nobody's line
    assert not adds("a-user", "u-ada-front", ps=uuid.uuid4())                       # another phone system
    assert not adds("a-admin", "u-ada-front", person=world.pid("a-user"))           # an admin, for the person linked
    assert not adds("a-owner", "u-ada-front")                                       # an owner, on a line not theirs
    assert adds("a-user", "u-ada-front") and adds("a-owner", "u-ben-office")       # their own lines: what enrolling writes


# ---- audit and the canary --------------------------------------------------------------------------------------------------------------------

def test_no_sip_password_key_or_code_reaches_an_answer_an_audit_row_or_a_log_line(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    a = tenant_of(world)
    with SystemSession() as s:
        passwords = [crypto.unseal(x.sealed) for x in s.execute(select(EngineSecret).where(EngineSecret.label.like("extension:%"))).scalars()]
    assert CY_PASSWORD in passwords and len(passwords) == 3 and all(len(p) >= 8 for p in passwords)
    answers = []
    dev, other = Dev(), Dev()
    answers.append(client.put(f"{a}/phone-system/users/u-ada-front/link", headers=auth("a-admin"), json={"person_id": world.people["a-user"]}))
    answers.append(client.get(f"{a}/me/lines", headers=auth("a-user")))
    answers.append(client.get(f"{a}/me/directory", headers=auth("a-user")))
    answers.append(enroll(client, world, "a-user", dev))
    answers.append(client.get("/me/devices", headers=auth("a-user")))
    code = client.post(f"{a}/phone-system/users/u-cy/pairing-codes", headers=auth("a-admin"))
    answers.append(client.get(f"{a}/phone-system/pairing-codes", headers=auth("a-admin")))
    answers.append(pair(client, other, code.json()["code"]))
    answers.append(pair(client, Dev(), code.json()["code"]))
    for path in ("/devices", "/phone-system/links", "/phone-system"):
        answers.append(client.get(a + path, headers=auth("a-admin")))
    answers.append(client.delete(f"{a}/devices/{answers[3].json()['device_id']}", headers=auth("a-admin")))
    assert all(r.status_code < 500 for r in answers)
    shown = "\n".join(r.text for r in answers + [code]) + "\n" + caplog.text
    for p in passwords:
        assert p not in shown
    bare = code.json()["code"].replace("-", "")
    trail = json.dumps([x.detail for x in audit_rows()]) + json.dumps([x.actor_label for x in audit_rows()])
    for secret in [dev.public_key, other.public_key, dev.sha, other.sha, bare, code.json()["code"]] + passwords:
        assert secret not in trail and secret not in caplog.text
    assert bare not in "\n".join(r.text for r in answers)                            # shown once, in its own answer only
