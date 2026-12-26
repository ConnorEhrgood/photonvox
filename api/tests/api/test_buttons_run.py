"""How confirmed buttons reach a phone (app/buttons/service.py `run_one`, `run_due`), against the fake GDMS: never while the phone is offline or on a call, exactly what was confirmed, what happens
when GDMS refuses or doesn't answer, and what somebody does meanwhile."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from app import worker
from app.buttons import service
from app.config import settings
from app.db import SystemSession
from app.gdms import credentials
from app.models import Phone, PhoneButtons, utcnow
from tests.api.conftest import auth
from tests.api.test_buttons import ADA, BEN, ada_phone, ask, edit, on, phones, put_on, save, url   # noqa: F401 - fixtures
from tests.api.test_phone_system import built, eng, ps_row, run   # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN2, add, agent, connect, due, connected, extension_password_reader, factory, gdms, key_file, published   # noqa: F401 - fixtures

BARE = "000B82ED16CF"


def row(pid):
    with SystemSession() as s:
        return s.get(PhoneButtons, uuid.UUID(pid))


def tick(factory, **changes):
    """Its time has come: the worker's turn."""
    with SystemSession() as s:
        s.execute(update(PhoneButtons).where(PhoneButtons.next_try_at.is_not(None)).values(next_try_at=utcnow() - timedelta(seconds=1), **changes))
        s.commit()
        return service.run_due(s, factory)


@pytest.fixture()
def asked(client, world, ada_phone, gdms):
    """Buttons confirmed for Ada's phone while it was offline: waiting."""
    save(client, world, "org", {"2": {"kind": "watch", "person": BEN}})
    gdms.power_off(MAC)
    put_on(client, world, ask(client, world, ada_phone))
    assert (row(ada_phone).state, row(ada_phone).why) == ("waiting", "offline") and gdms.config_calls == []
    return ada_phone


def test_from_waiting_to_on_the_phone(client, world, asked, gdms, factory):
    assert tick(factory) == 1 and row(asked).state == "waiting" and gdms.config_calls == []        # still offline
    gdms.power_on(MAC)
    assert tick(factory) == 1 and row(asked).state == "sent" and len(gdms.config_calls) == 1
    assert row(asked).on_phone is None and phones(client, world)[asked]["known"] is False           # GDMS took them; nobody said yet that the phone has them
    assert tick(factory) == 1 and tick(factory) == 0
    r = row(asked)
    assert (r.state, r.why, r.next_try_at, r.on_phone, r.on_phone_digest) == ("done", "", None, r.keys, r.digest) and r.done_at is not None
    got = phones(client, world)[asked]
    assert (got["state"], got["words"], got["known"], got["differs"], got["by"]) == ("done", "On the phone.", True, False, "Tech") and got["at"] == r.done_at.isoformat()
    assert len(gdms.config_calls) == 1


def test_a_phone_that_has_ours_needs_no_second_confirmation_but_still_a_person(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    tick(factory), tick(factory)
    save(client, world, "org", {"2": {"kind": "voicemail"}}, base=1)
    assert phones(client, world)[asked]["differs"] is True and tick(factory) == 0 and len(gdms.config_calls) == 1
    assert put_on(client, world, ask(client, world, asked, replace=False)).json()["phones"][0]["ok"] is True
    assert gdms.settings(MAC)["P1365"] == "6" and row(asked).replaced_unknown is False


def test_never_while_the_phone_is_on_a_call(client, world, ada_phone, gdms, factory):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    gdms.call_status[BARE] = "InCall"
    put_on(client, world, ask(client, world, ada_phone))
    assert (row(ada_phone).state, row(ada_phone).why) == ("waiting", "on_call") and gdms.config_calls == [] and "on a call" in phones(client, world)[ada_phone]["words"]
    gdms.call_status[BARE] = "Idle"
    tick(factory)
    assert row(ada_phone).state == "sent"


def test_what_is_sent_is_what_was_confirmed_whatever_was_saved_or_published_since(client, world, asked, gdms, factory):
    save(client, world, "org", {"2": {"kind": "park", "slot": 1}}, base=1)
    edit(world, lambda d: d["users"][BEN].update({"extension": "119", "name": "Benjamin"}))
    gdms.power_on(MAC)
    tick(factory)
    assert (gdms.settings(MAC)["P1365"], gdms.settings(MAC)["P1467"], gdms.settings(MAC)["P1468"]) == ("1", "Ben Office", "101")
    assert phones(client, world)[asked]["differs"] is True


def test_grandstream_never_says_that_the_phone_has_them(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    gdms.config_reaches = False
    tick(factory)
    assert sum(tick(factory) for _ in range(20)) == len(service.LOOKS)                              # it stops asking after a while
    got = phones(client, world)[asked]
    assert (got["state"], got["why"], got["known"]) == ("sent", "not_confirmed", False) and "Look at the phone" in got["words"] and len(gdms.config_calls) == 1


def test_grandstream_does_not_answer_for_a_while(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    gdms.fail = [("device/list", "down")] * 3
    tick(factory)
    assert (row(asked).state, row(asked).why, row(asked).tries) == ("waiting", "service", 1) and "tries again" in phones(client, world)[asked]["words"]
    tick(factory)
    assert (row(asked).state, row(asked).tries) == ("sent", 0)
    gdms.fail = [("device/list", 500)] * 3
    tick(factory)
    assert (row(asked).state, row(asked).why, row(asked).tries) == ("sent", "", 1)
    tick(factory)
    assert row(asked).state == "done"


def test_grandstream_never_answers(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    gdms.fail = [("device/list", "down")] * 200
    for _ in range(service.MAX_TRIES + 2):
        tick(factory)
    got = phones(client, world)[asked]
    assert (got["state"], got["differs"], got["known"]) == ("failed", True, False) and "didn't take them" in got["words"] and gdms.config_calls == []
    gdms.fail = []
    assert put_on(client, world, ask(client, world, asked)).json()["phones"][0]["ok"] is True and row(asked).state == "sent"
    gdms.fail = [("device/list", "down")] * 200
    for _ in range(service.MAX_TRIES + 2):
        tick(factory)
    assert (row(asked).state, row(asked).why) == ("sent", "not_confirmed")                          # it was sent; whether it arrived nobody knows


@pytest.mark.parametrize("path, code, says", [("device/config/xml", 80002, "could not read"), ("device/list", 40003, "signature")])
def test_grandstream_refuses(client, world, asked, gdms, factory, path, code, says):
    gdms.power_on(MAC)
    gdms.fail = [(path, code)]
    tick(factory)
    assert row(asked).state == "failed" and says in phones(client, world)[asked]["words"] and tick(factory) == 0


def test_the_phone_is_not_in_gdms_any_more(client, world, asked, gdms, factory):
    del gdms.devices[BARE]
    tick(factory)
    assert row(asked).state == "failed" and "does not have this device" in phones(client, world)[asked]["words"]


def test_photon_is_disconnected_or_its_key_unreadable_meanwhile(client, world, asked, gdms, factory, monkeypatch):
    gdms.power_on(MAC)
    with SystemSession() as s:
        s.execute(text("delete from gdms_connection"))
        s.commit()
    tick(factory)
    assert (row(asked).state, row(asked).why, row(asked).tries) == ("waiting", "service", 1)

    def broken(_db):
        raise credentials.CredentialError("cannot be read")
    monkeypatch.setattr(credentials, "load", broken)
    tick(factory)
    assert (row(asked).state, row(asked).tries) == ("waiting", 2) and gdms.config_calls == []


def test_a_week_away(client, world, asked, gdms, factory):
    tick(factory, approved_at=utcnow() - timedelta(days=8))
    assert row(asked).state == "failed" and "week" in phones(client, world)[asked]["words"]
    gdms.power_on(MAC)
    assert tick(factory) == 0 and gdms.config_calls == []


@pytest.mark.parametrize("change", [{"adopted": True}, {"state": "removing"}, {"user_key": None}])
def test_the_phone_changed_meanwhile_and_gets_nothing(client, world, asked, gdms, factory, change):
    gdms.power_on(MAC)
    with SystemSession() as s:
        s.execute(update(Phone).where(Phone.id == uuid.UUID(asked)).values(**change))
        s.commit()
    tick(factory)
    assert row(asked).state == "failed" and gdms.config_calls == []


def test_switched_off_meanwhile_nothing_is_sent_and_nothing_is_lost(client, world, asked, gdms, factory, monkeypatch):
    gdms.power_on(MAC)
    monkeypatch.setattr(settings, "phone_buttons", "")
    assert tick(factory) == 0                                                                       # for nobody: the worker doesn't even look
    monkeypatch.setattr(settings, "phone_buttons", world.b)
    assert tick(factory) == 1 and row(asked).state == "waiting" and gdms.config_calls == []         # for somebody else only
    monkeypatch.setattr(settings, "phone_buttons", world.a)
    tick(factory)
    assert row(asked).state == "sent"


def test_two_runs_at_once_send_once(world, asked, gdms, factory):
    gdms.power_on(MAC)
    with SystemSession() as s:
        s.execute(update(PhoneButtons).values(next_try_at=utcnow()))
        s.commit()
    with SystemSession() as a, SystemSession() as b:
        assert service.run_one(a, uuid.UUID(asked), factory) == "sent"
        assert service.run_one(b, uuid.UUID(asked), factory) == "sent" and len(gdms.config_calls) == 1       # the second found it taken
        assert service.run_one(b, uuid.uuid4(), factory) == ""


class Meddling:
    """A client factory whose GDMS lets somebody do something at the moment a call is answered."""

    def __init__(self, factory, path, what):
        self.factory, self.path, self.what = factory, path, what

    def __call__(self, creds):
        client = self.factory(creds)
        real = client.transport

        def transport(method, url, query, body, timeout):
            answer = real(method, url, query, body, timeout)
            if url.endswith(self.path) and self.what:
                self.what, what = None, self.what
                what()
            return answer
        client.transport = transport
        return client


def test_two_people_who_confirm_the_same_send_it_once(client, world, asked, gdms, factory):
    """The second one's page was open since before: their yes finds the very same buttons on their way. Sent twice, the phone might restart twice."""
    second = ask(client, world, asked)
    assert put_on(client, world, second, who="a-admin").json()["phones"][0]["ok"] is True and row(asked).approved_by_label == "Tech"
    gdms.power_on(MAC)
    tick(factory)
    put_on(client, world, second, who="a-admin")
    assert row(asked).state == "sent" and len(gdms.config_calls) == 1
    tick(factory)
    put_on(client, world, {**second, "replace": False}, who="a-admin")                               # on the phone: again, because somebody may have changed one on the phone itself
    assert row(asked).state == "sent" and row(asked).approved_by_label == "A Admin" and len(gdms.config_calls) == 2


def test_what_was_confirmed_may_not_be_on_a_button_any_more(client, world, asked, gdms, factory):
    """Rules that got stricter while a phone was away: nothing is sent, and it says so. The others go on."""
    gdms.power_on(MAC)
    with SystemSession() as s:
        s.execute(update(PhoneButtons).values(keys=[{"area": "main", "module": 0, "n": 1, "kind": "line"}, {"area": "main", "module": 0, "n": 2, "kind": "dial", "value": "911"}]))
        s.commit()
    tick(factory)
    assert row(asked).state == "failed" and "can't be on a phone any more" in phones(client, world)[asked]["words"] and gdms.config_calls == []


def test_a_phone_that_breaks_holds_up_no_other(client, world, asked, gdms, factory, monkeypatch):
    ps = ps_row(world)
    broken = uuid.uuid4()                       # a row whose phone is gone
    with SystemSession() as s:
        s.add(PhoneButtons(phone_id=broken, tenant_id=ps.tenant_id, phone_system_id=ps.id, keys=[], digest="x", state="waiting", next_try_at=utcnow() - timedelta(hours=1)))
        s.commit()
    gdms.power_on(MAC)
    assert tick(factory) == 2 and row(asked).state == "sent" and row(str(broken)).state == "waiting"


def test_one_silence_ends_the_turn_and_one_sign_in_serves_it(client, world, asked, gdms, factory, connect):
    """The worker's one thread publishes for everybody too: five hundred phones don't each wait for a service that doesn't answer, and don't each sign in to it."""
    ben = add(client, f"/tenants/{world.a}", mac=MAC2, sn=SN2, site=world.a1, kind="user", user=BEN).json()["id"]
    gdms.power_on(MAC), gdms.power_on(MAC2)
    gdms.models[MAC2] = "GRP2612"
    due(factory, connect)
    with SystemSession() as s:
        first = s.get(PhoneButtons, uuid.UUID(asked))
        s.add(PhoneButtons(phone_id=uuid.UUID(ben), tenant_id=first.tenant_id, phone_system_id=first.phone_system_id, keys=first.keys, digest=first.digest, state="waiting", next_try_at=utcnow()))
        s.commit()
    gdms.fail = [("device/list", "down")] * 3
    assert tick(factory) == 1 and sorted(row(p).why for p in (asked, ben)) == ["", "service"]
    made = []

    def counted(creds):
        made.append(1)
        return factory(creds)
    with SystemSession() as s:
        s.execute(update(PhoneButtons).values(next_try_at=utcnow()))
        s.commit()
        assert service.run_due(s, counted) == 2
    assert [row(p).state for p in (asked, ben)] == ["sent", "sent"] and made == [1]


def test_too_many_files_at_once_are_tried_again(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    gdms.fail = [("device/config/xml", 50023)]
    tick(factory)
    assert (row(asked).state, row(asked).why, row(asked).tries) == ("waiting", "service", 1)
    tick(factory)
    assert row(asked).state == "sent"


def test_taken_back_at_the_last_moment(client, world, asked, gdms, factory):
    gdms.power_on(MAC)
    back = lambda: client.post(url(world, f"/phones/{asked}/take-back"), headers=auth("tech"))      # noqa: E731
    tick(Meddling(factory, "device/account/status", back))
    assert row(asked).state == "stopped" and gdms.config_calls == [] and phones(client, world)[asked]["words"].startswith("Taken back")
    with SystemSession() as s:
        assert service.keys_for(s, s.get(Phone, uuid.UUID(asked))) == []                            # it never had any of ours


def test_others_confirmed_while_the_first_were_on_their_way(client, world, asked, gdms, factory):
    """The answer to the older ones writes nothing over the newer ones."""
    gdms.power_on(MAC)
    tick(factory)
    assert row(asked).state == "sent"
    save(client, world, "org", {"2": {"kind": "voicemail"}}, base=1)

    def confirm():
        with SystemSession() as s:
            p = s.get(Phone, uuid.UUID(asked))
            sys = service.load(s, s.merge(ps_row(world)))
            plan = service.plan(p, sys, sys.directory())
            service.approve(s, p, plan, plan.digest, True, {"actor_id": None, "actor_label": "Somebody"})
            s.commit()
    tick(Meddling(factory, "device/list", confirm))
    assert (row(asked).state, row(asked).on_phone) == ("waiting", None)
    tick(factory)
    assert row(asked).state == "sent" and gdms.settings(MAC)["P1365"] == "6"


def test_a_side_module_that_had_buttons_is_emptied(client, world, ada_phone, gdms, factory, connect):
    with SystemSession() as s:
        s.execute(update(Phone).values(model="GRP2650"))
        s.commit()
    save(client, world, "person", {"m1.1": {"kind": "voicemail"}}, ref=ADA)
    put_on(client, world, ask(client, world, ada_phone))
    tick(factory)
    assert row(ada_phone).state == "done" and gdms.settings(MAC)["P23000"] == "6"
    save(client, world, "person", {}, ref=ADA, base=1)
    assert phones(client, world)[ada_phone]["offer"] is True                                        # nothing set any more, but the phone still has them
    put_on(client, world, ask(client, world, ada_phone, replace=False))
    assert gdms.settings(MAC)["P23000"] == "-1"


def test_a_side_module_is_emptied_also_when_nobody_ever_said_that_the_phone_had_it(client, world, ada_phone, gdms, factory):
    with SystemSession() as s:
        s.execute(update(Phone).values(model="GRP2650"))
        s.commit()
    gdms.config_reaches = False                                                                      # GDMS takes it, and never says that the phone has it
    save(client, world, "person", {"2": {"kind": "voicemail"}, "m2.1": {"kind": "voicemail"}}, ref=ADA)
    put_on(client, world, ask(client, world, ada_phone))
    for _ in range(8):
        tick(factory)
    assert (row(ada_phone).why, row(ada_phone).on_phone) == ("not_confirmed", None) and gdms.settings(MAC)["P23200"] == "6"
    save(client, world, "person", {"2": {"kind": "voicemail"}}, ref=ADA, base=1)
    put_on(client, world, ask(client, world, ada_phone))
    assert gdms.settings(MAC)["P23200"] == "-1"


def test_a_make_that_fetches_its_settings_gets_what_was_confirmed(client, world, asked, gdms, factory):
    """keys_for: feature/yealink's files ask this. Nothing before somebody confirmed, and what a phone has when something newer was taken back."""
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(asked))
        assert service.keys_for(s, Phone(id=uuid.uuid4())) == [] and [k.kind for k in service.keys_for(s, p)][:3] == ["line", "watch", "none"]
    gdms.power_on(MAC)
    tick(factory), tick(factory)
    save(client, world, "org", {"2": {"kind": "voicemail"}}, base=1)
    gdms.power_off(MAC)
    put_on(client, world, ask(client, world, asked))
    with SystemSession() as s:
        assert service.keys_for(s, s.get(Phone, uuid.UUID(asked)))[1].kind == "voicemail"
    client.post(url(world, f"/phones/{asked}/take-back"), headers=auth("tech"))
    with SystemSession() as s:
        assert service.keys_for(s, s.get(Phone, uuid.UUID(asked)))[1].kind == "watch" and service.default_writer(s, "yealink", factory) is None


def test_the_worker_stops_after_its_slice_and_goes_on_at_the_next_tick(world, asked, gdms, factory):
    ps = ps_row(world)
    with SystemSession() as s:
        for _ in range(3):
            s.add(PhoneButtons(phone_id=uuid.uuid4(), tenant_id=ps.tenant_id, phone_system_id=ps.id, keys=[], digest="x", state="stopped"))
        s.commit()
        s.execute(update(PhoneButtons).values(next_try_at=utcnow() - timedelta(seconds=1)))
        s.commit()
        times = iter([0.0, 30.0])
        assert service.run_due(s, factory, slice_s=20, clock=lambda: next(times)) == 0              # (the stopped ones aren't due at all)
        assert service.run_due(s, factory) == 1


def test_the_worker_runs_it(monkeypatch):
    seen = []
    monkeypatch.setattr(worker.buttons, "run_due", lambda db: seen.append("buttons"))
    for name in ("recover_interrupted", "publish_queued", "retry_put_backs", "check_all_drift"):
        monkeypatch.setattr(worker.service, name, lambda *a, **k: 0)
    monkeypatch.setattr(worker.emergency, "send_open", lambda db: None)
    monkeypatch.setattr(worker.enroll, "run_due", lambda db, connect: seen.append("enroll"))
    monkeypatch.setattr(worker.enroll, "refresh_status", lambda db, connect: seen.append("status"))
    monkeypatch.setattr(worker.carrier_sweep, "run", lambda db: None)
    worker.engine_jobs({}, 0.0)
    assert seen == ["enroll", "status", "buttons"]


def test_a_first_try_that_breaks_is_the_workers(client, world, ada_phone, gdms, monkeypatch, factory):
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    real = service.run_one

    def boom(*_a, **_k):
        raise RuntimeError("broken")
    monkeypatch.setattr(service, "run_one", boom)
    assert put_on(client, world, ask(client, world, ada_phone)).json()["phones"][0]["ok"] is True and gdms.config_calls == []
    monkeypatch.setattr(service, "run_one", real)
    with SystemSession() as s:
        assert service.run_due(s, factory) == 1 and len(gdms.config_calls) == 1


def test_only_a_few_are_sent_at_once_the_worker_takes_the_rest(client, world, ada_phone, gdms, monkeypatch):
    from app.routes import buttons as routes
    ran = []
    monkeypatch.setattr(service, "AT_ONCE", 0)
    monkeypatch.setattr(routes, "_run_now", lambda ids, factory: ran.append(ids))
    save(client, world, "org", {"2": {"kind": "voicemail"}})
    put_on(client, world, ask(client, world, ada_phone))
    assert ran == [[]]
    with SystemSession() as s:
        assert s.execute(select(PhoneButtons.state)).scalar_one() == "waiting"
