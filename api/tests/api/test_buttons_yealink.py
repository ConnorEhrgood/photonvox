"""Phone buttons on Yealink phones (docs/PHONE-BUTTONS.md section 3, docs/YEALINK.md section 5): the same page, layouts and yes for each phone; the phone fetches them with its settings, nothing is
sent, and no button ever keeps a phone from its line."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import update

from app.buttons import service
from app.config import settings
from app.db import SystemSession
from app.models import Phone, PhoneButtons, utcnow
from tests.api.conftest import auth
from tests.api.test_buttons import BEN, ask, phones, put_on, save, url
from tests.api.test_phones import agent, built, connect, connected, eng, extension_password_reader, factory, gdms, published   # noqa: F401 - fixtures
from tests.api.test_yealink import added, address, fetch, for_ada, on as yealink_on, value, values   # noqa: F401 - fixtures


@pytest.fixture()
def pid(client, world, published, yealink_on, monkeypatch):
    """Ada's T46S, which has fetched its settings once. Photon isn't connected to GDMS at all."""
    monkeypatch.setattr(settings, "phone_buttons", "all")
    p = added(client, world, for_ada())
    values(fetch(client, address(client, world, p)))
    return p


def row(pid):
    with SystemSession() as s:
        return s.get(PhoneButtons, uuid.UUID(pid))


def later(pid, factory, look=True, **changes):
    """A while after somebody confirmed: their yes and the phone's looks before now lie ten minutes back; then the worker's turn."""
    with SystemSession() as s:
        s.execute(update(PhoneButtons).values(approved_at=PhoneButtons.approved_at - timedelta(minutes=10), next_try_at=utcnow(), **changes))
        if not look:
            p = s.get(Phone, uuid.UUID(pid))
            p.provision = {**p.provision, "last_at": (utcnow() - timedelta(hours=1)).isoformat()}
        s.commit()
        service.run_due(s, factory)


def test_nothing_nobody_confirmed_is_ever_in_the_file(client, world, pid):
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}})
    save(client, world, "model", {"3": {"kind": "voicemail"}}, ref="SIP-T46S")
    got = phones(client, world)[pid]
    assert (got["vendor"], got["model"], got["known"], got["offer"], got["refused"]) == ("yealink", "T46S", False, True, None)
    r = fetch(client, address(client, world, pid))
    assert (value(r, "linekey.1.type"), value(r, "linekey.2.type"), value(r, "linekey.3.type")) == ("15", "0", "0")
    assert put_on(client, world, ask(client, world, pid, replace=False)).json()["phones"][0]["code"] == "confirm"


def test_the_phone_fetches_what_was_confirmed_and_the_page_hears_of_it(client, world, pid, gdms, factory):
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}, "3": {"kind": "park", "slot": 1}, "m1.1": {"kind": "dial", "number": "+491234567890123"}})
    assert put_on(client, world, ask(client, world, pid)).json()["phones"][0]["ok"] is True
    assert (row(pid).state, row(pid).why) == ("waiting", "next_look") and "at night" in phones(client, world)[pid]["words"]
    save(client, world, "org", {}, base=1)
    later(pid, factory, look=False)
    assert row(pid).state == "waiting"
    r = fetch(client, address(client, world, pid))                                                    # what was confirmed, not what was saved since
    assert [value(r, f"linekey.{n}.value") for n in (2, 3)] == ["101", "park+*5901"] and value(r, "expansion_module.1.key.1.value") == "011491234567890123"
    later(pid, factory)
    assert row(pid).state == "done" and row(pid).on_phone == row(pid).keys and phones(client, world)[pid]["known"] is True and gdms.calls == []


def test_taken_back_before_the_phone_looked_and_not_afterwards(client, world, pid, factory):
    back = lambda: client.post(url(world, f"/phones/{pid}/take-back"), headers=auth("tech"))         # noqa: E731
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    put_on(client, world, ask(client, world, pid))
    assert back().status_code == 200 and value(fetch(client, address(client, world, pid)), "linekey.2.type") == "0"
    put_on(client, world, ask(client, world, pid))
    later(pid, factory, look=False)
    assert value(fetch(client, address(client, world, pid)), "linekey.2.type") == "12"
    assert back().status_code == 409                                                                  # it has them, though the worker hasn't looked yet
    save(client, world, "org", {"2": {"kind": "park", "slot": 1}}, base=1)
    put_on(client, world, ask(client, world, pid, replace=False))                                     # others confirmed at that moment, and taken back: it keeps the first
    assert row(pid).state == "waiting" and back().status_code == 200
    assert value(fetch(client, address(client, world, pid)), "linekey.2.type") == "12"


def test_switched_off_what_waits_waits_and_what_it_has_stays(client, world, pid, factory, monkeypatch):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    put_on(client, world, ask(client, world, pid))
    monkeypatch.setattr(settings, "phone_buttons", "")
    assert value(fetch(client, address(client, world, pid)), "linekey.2.type") == "0"
    monkeypatch.setattr(settings, "phone_buttons", "all")
    later(pid, factory, look=False)
    values(fetch(client, address(client, world, pid)))
    later(pid, factory)
    assert row(pid).state == "done"
    monkeypatch.setattr(settings, "phone_buttons", "")
    assert value(fetch(client, address(client, world, pid)), "linekey.2.type") == "12"


@pytest.mark.parametrize("bad", [{"kind": "dial", "value": "911"}, {"kind": "intercom", "value": "101"}, {"kind": "voicemail", "value": "*97", "n": 40}])
def test_no_button_keeps_a_phone_from_its_line(client, world, pid, bad):
    """Something confirmed that the file can't hold any more: the phone gets its line, 911 with it, and no buttons; the page says so."""
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    put_on(client, world, ask(client, world, pid))
    with SystemSession() as s:
        s.execute(update(PhoneButtons).values(keys=[{"area": "main", "module": 0, "n": 1, "kind": "line"}, {"area": "main", "module": 0, "n": 2, **bad}]))
        s.commit()
    r = fetch(client, address(client, world, pid))
    assert (value(r, "account.1.enable"), value(r, "linekey.1.type"), value(r, "linekey.2.type")) == ("1", "15", "0")
    assert row(pid).state == "failed" and "can't be on a phone any more" in phones(client, world)[pid]["words"]


def test_a_button_yealinks_file_has_no_form_for_is_not_confirmed(client, world, pid, monkeypatch):
    monkeypatch.setattr(settings, "phone_buttons_engine", "intercom")
    save(client, world, "org", {"2": {"kind": "intercom", "person": BEN}})
    assert put_on(client, world, ask(client, world, pid)).json()["phones"][0]["code"] == "unwritable" and row(pid) is None


def test_each_make_needs_only_its_own_service(client, world, pid, monkeypatch):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    assert phones(client, world)[pid]["refused"] is None                                              # no GDMS here
    assert {s["vendor"] for s in client.get(url(world), headers=auth("tech")).json()["shapes"]} == {"grandstream", "yealink"}
    monkeypatch.setattr(settings, "yealink_phones", "")
    assert phones(client, world)[pid]["refused"]["detail"] == "Yealink phones are not switched on here yet. Ask Photon."
    assert [s["model"] for s in client.get(url(world), headers=auth("tech")).json()["shapes"] if s["vendor"] == "yealink"] == ["T46S"]
