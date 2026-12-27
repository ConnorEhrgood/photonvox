"""What the transfers' tests share (docs/PORTING.md): made-up numbers, a transfer brought as far as a test needs it, and a look at the rows. Telnyx is tests/fake_telnyx.py."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.carrier import ports, sweep
from app.config import settings
from app.db import SystemSession
from app.models import AuditLog, HeldNumber, PortDocument, PortNumber, PortOrder, PortRequest, utcnow
from tests.api.conftest import auth, pull

A, B, OTHER_AREA = "+17245550142", "+17245550143", "+14125550144"
ACCOUNT, PIN, NAME, SIGNER, STREET = "ACCT-99881234", "4711", "Example Bakery LLC", "Pat Example", "1 Example St"
SECRETS = (ACCOUNT, PIN)
PRIVATE = (NAME, SIGNER, STREET)
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
HOLDER = {"name": NAME, "signer": SIGNER, "billing_number": A, "account_number": ACCOUNT, "pin": PIN,
          "address": {"street": STREET, "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}}
BASE = "/platform/transfers"


@pytest.fixture()
def on(monkeypatch, connected):
    """The feature switched on, with Photon's Telnyx connection."""
    monkeypatch.setattr(settings, "number_transfers", True)
    monkeypatch.setattr(ports, "WAIT_S", 0.0)
    return connected


@pytest.fixture()
def pia(fake, world):
    """Photon staff as a member of partner Photon only: no platform administrator."""
    fake.add_person("pia", name="Pia", partners=[{"partner_id": world.photon, "slug": "photon", "role": "owner"}])
    pull(fake)
    return "pia"


def api(client, method, path="", who="staff", **kw):
    return getattr(client, method)(BASE + path, headers={**auth(who), **kw.pop("headers", {})}, **kw)


def begin(client, world, *numbers, who="staff"):
    r = api(client, "post", who=who, json={"tenant_id": world.a, "numbers": list(numbers or (A, B)), "note": ""})
    assert r.status_code == 201, r.text
    return r.json()


def put_paper(client, t, kind, content=PDF, signed_on=None, name="scan.pdf", who="staff"):
    q = {"name": name, **({"signed_on": signed_on.isoformat()} if signed_on else {})}
    return api(client, "put", f"/{t['id']}/papers/{kind}", who=who, params=q, content=content, headers={"Content-Type": "application/pdf"})


def signed(days_ago=2) -> date:
    return ports.rules.today(utcnow()) - timedelta(days=days_ago)


def ready(client, world, *numbers, who="staff"):
    """A draft with everything that sending needs."""
    t = begin(client, world, *numbers, who=who)
    r = api(client, "patch", f"/{t['id']}", who=who, json={"holder": HOLDER, "scope": {"type": "full"}, "day": api(client, "get", f"/{t['id']}/days", who=who).json()[1]["from"]})
    assert r.status_code == 200 and r.json()["error"] == "", r.text
    assert put_paper(client, t, "letter", signed_on=signed(), who=who).status_code == 200
    r = put_paper(client, t, "bill", who=who)
    assert r.status_code == 200 and r.json()["missing"] == [], r.text
    return r.json()


def submit(client, t, who="staff", confirm=None):
    return api(client, "post", f"/{t['id']}/submit?confirm={len(t['numbers']) if confirm is None else confirm}", who=who)


def cancel(client, t, who="staff", confirm=None):
    return api(client, "post", f"/{t['id']}/cancel?confirm={len(t['numbers']) if confirm is None else confirm}", who=who)


def sent(client, world, *numbers):
    t = ready(client, world, *numbers)
    r = submit(client, t)
    assert r.status_code == 200 and r.json()["state"] == "waiting", r.text
    return r.json()


def look(client, t, who="staff"):
    r = api(client, "get", f"/{t['id']}", who=who)
    assert r.status_code == 200, r.text
    return r.json()


def again(client, t):
    r = api(client, "post", f"/{t['id']}/refresh")
    assert r.status_code == 200, r.text
    return r.json()


def work(now=None):
    """A pass of the worker."""
    with SystemSession() as s:
        return sweep.run(s, now=now)


def held(number):
    with SystemSession() as s:
        return s.get(HeldNumber, number)


def row(t) -> PortRequest:
    with SystemSession() as s:
        return s.get(PortRequest, uuid.UUID(t["id"]))


def rows(model):
    with SystemSession() as s:
        return s.execute(select(model)).scalars().all()


def orders(t):
    with SystemSession() as s:
        return list(s.execute(select(PortOrder).where(PortOrder.request_id == uuid.UUID(t["id"])).order_by(PortOrder.ref)).scalars())


def numbers(t):
    with SystemSession() as s:
        return {n.number: n for n in s.execute(select(PortNumber).where(PortNumber.request_id == uuid.UUID(t["id"]))).scalars()}


def documents(t):
    with SystemSession() as s:
        return list(s.execute(select(PortDocument).where(PortDocument.request_id == uuid.UUID(t["id"])).order_by(PortDocument.uploaded_at)).scalars())


def audits(prefix=""):
    with SystemSession() as s:
        return [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if a.action.startswith(prefix)]


def confirms(telnyx):
    return [c for c in telnyx.calls if c["method"] == "POST" and c["path"].endswith("/actions/confirm")]
