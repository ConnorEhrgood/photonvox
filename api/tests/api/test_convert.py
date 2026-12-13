"""Taking over a hand-built extension's SIP password (app/phones/convert.py, CRITICAL; `manage gdms manage-phones`): the checks that stop a run before
anything changes, the engine first and then GDMS, a simulated phone that comes back (or does not), the automatic restore, the stops part way and how
each is continued or undone, and the passwords that never appear. On the taken-over phone system of test_phones_taken_over.py: the fake GDMS (push
modes: the phone gets a changed password at once, or only when it is told to reboot) and a small model of a phone (it counts its registration down,
fetches what GDMS holds, and registers on the engine with it)."""
from __future__ import annotations

import io
import json
import os
import signal
import threading
import uuid

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession
from app.engine import passwords, service
from app.gdms.errors import GdmsError
from app.models import AuditLog, EngineSecret, GdmsSipAccount, GdmsSipServer, PasswordRotation, Phone, PhoneSystem
from app.phones import convert, enroll
from tests.api.test_phones_taken_over import (BASE_TABLES, MACS, Agent, agent, connect, eng, factory, gdms, instance, pw, reader, run, snapshot,   # noqa: F401
                                              taken)

EXT = "100"
MAC100 = MACS["100"][0].replace(":", "")


class PhoneSim:
    """A desk phone: it holds a password and registers with it; GDMS's `held` password for its line is what it fetches; a registration counts down
    and is dropped when the engine refuses it. `latency`: seconds from a changed configuration to the phone registering with it."""

    def __init__(self, gdms, eng, agent, ext=EXT, mac=MAC100, latency=10, full=600):
        self.gdms, self.eng, self.agent, self.ext, self.mac, self.latency, self.full = gdms, eng, agent, ext, mac, latency, full
        self.t, self.pw, self.applying_at, self.left = 0.0, pw(ext), None, full
        self.gdms.sync(mac)
        self.registered = True
        self.publish()

    def engine_password(self):
        with self.eng.connect() as c:
            return c.execute(text("select password from v_extensions where extension = :e"), {"e": self.ext}).scalar()

    def publish(self):
        self.agent.regs = [{"extension": self.ext, "agent": "Grandstream GRP2602G 1.0.5.68", "expires_s": int(self.left)}] if self.registered else []
        self.gdms.devices[self.mac]["accountStatus"] = 1 if self.registered else -1

    def clock(self):
        return self.t

    def sleep(self, seconds):
        """Time passes: the registration counts down, a configuration the phone has been told of is applied after its latency, and the phone registers."""
        self.t += seconds
        if self.registered:
            self.left = max(0, self.left - seconds)
        held = self.gdms.held(self.mac)
        if held is not None and held != self.pw and self.applying_at is None:
            self.applying_at = self.t + self.latency
        if self.applying_at is not None and self.t >= self.applying_at:
            self.pw, self.applying_at = held, None
            self.registered = self.pw == self.engine_password()          # the engine refuses a password that is not its own
            self.left = self.full if self.registered else 0
        self.publish()


@pytest.fixture()
def sim(gdms, eng, agent, taken):
    return PhoneSim(gdms, eng, agent)


def run_apply(world, taken, sim, factory, connect, **kw):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        client = factory(credentials_of(s))
        kw.setdefault("other_line", True)
        return convert.apply(s, ps, kw.pop("extension", EXT), client=client, connect=connect, sleep=sim.sleep, clock=sim.clock, **kw)


def credentials_of(s):
    from app.gdms import credentials
    return credentials.load(s)[1]


def run_convert(fn, factory, connect, sim=None, **kw):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        extra = {"sleep": sim.sleep, "clock": sim.clock} if sim is not None else {}
        return fn(s, ps, kw.pop("extension", EXT), client=factory(credentials_of(s)), connect=connect, **extra, **kw)


def engine_row(eng, ext=EXT):
    with eng.connect() as c:
        return dict(c.execute(text("select * from v_extensions where extension = :e"), {"e": ext}).mappings().one())


def others_unchanged(eng, before, ext=EXT):
    """Every row of every table but this extension's password and update date: as it was."""
    after = snapshot(eng)
    for t in BASE_TABLES:
        strip = lambda rows: sorted(json.dumps({k: v for k, v in json.loads(r).items() if k not in ("password", "update_date")}, sort_keys=True) for r in rows)   # noqa: E731
        assert strip(before[t]) == strip(after[t]), t


# ---- the dry run and the checks ----

def test_a_dry_run_says_what_would_change_and_changes_nothing(taken, gdms, factory, connect, eng, sim):
    before, gdms_before = snapshot(eng), (dict(gdms.accounts), dict(gdms.devices))
    out = run_convert(convert.dry_run, factory, connect, elevator=False, wait_s=180, reboot=False)
    assert out["refused"] is None and all(c["ok"] for c in out["checks"]) and len(out["checks"]) == 13 and out["user"] == "Main Office"
    assert out["phones"] == [{"mac": MAC100, "model": "GRP2602", "adopted": True}] and len(out["would"]) == 6 and "ENGINE first" in out["would"][1]
    assert "14 characters" in json.dumps(out) and "sip-secret" not in json.dumps(out)
    assert snapshot(eng) == before and (dict(gdms.accounts), dict(gdms.devices)) == gdms_before
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation)).first() is None


def refuse(factory, connect, what, **kw):
    out = run_convert(convert.apply, factory, connect, **kw)
    assert out["state"] == "refused" and what in out["refused"]["what"], out
    return out


def test_every_check_stops_a_run_before_anything_is_changed(taken, gdms, factory, connect, eng, sim, agent, monkeypatch):
    before = snapshot(eng)
    # a safety phone, and the flag that lets it through
    out = run_convert(convert.apply, factory, connect, extension="701")
    assert out["state"] == "refused" and "safety phone" in out["refused"]["what"] and out["changed_nothing"] is True
    # an extension nobody has: not a user
    refuse(factory, connect, "is a user of the published phone system", extension="555")
    # the phone is not registered on the engine now
    agent.regs = []
    refuse(factory, connect, "registered on the engine now")
    agent.regs = [{"extension": EXT, "agent": "Grandstream GRP2602G", "expires_s": 300}]
    # a call on the extension
    agent.live = lambda domain: {"registrations": agent.regs, "channels": [{"cid_num": "102", "dest": EXT, "callee_num": EXT, "presence": ""}]}
    refuse(factory, connect, "nobody is on a call")
    # vox-agent does not answer
    def broken(domain):
        raise RuntimeError("agent down")
    agent.live = broken
    refuse(factory, connect, "vox-agent answers")
    agent.live = lambda domain: {"registrations": agent.regs, "channels": []}
    # the instance has no agent
    noagent = lambda instance: (eng, service.NoAgent())            # noqa: E731
    assert run_convert(convert.apply, factory, noagent)["refused"]["what"].startswith("vox-agent answers")
    # GDMS has no account for it
    acct = next(i for i, a in gdms.accounts.items() if a["sipUserId"] == EXT)
    held = gdms.accounts.pop(acct)
    refuse(factory, connect, "GDMS has the extension's account")
    gdms.accounts[acct] = held
    gdms.fail.extend([("sip/account/list", "down")] * 3)
    out = refuse(factory, connect, "GDMS has the extension's account")
    assert "did not answer" in out["refused"]["detail"]
    # the phone is offline in GDMS
    gdms.devices[MAC100]["status"] = 0
    refuse(factory, connect, "online in GDMS")
    gdms.devices[MAC100]["status"] = 1
    gdms.fail.extend([("device/list", "down")] * 3)
    refuse(factory, connect, "online in GDMS")
    # the engine's reader is not applied
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    out = refuse(factory, connect, "the engine's password can be read")
    assert "gate-ext-password.sh" in out["refused"]["detail"]
    with eng.begin() as c:
        c.execute(text("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
                       "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$"))
    # a publish is under way, or another extension's rotation
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = service.queue(s, ps, s.execute(text("select document from phone_system_version order by number desc limit 1")).scalar_one(), None, "x")
        s.commit()
    refuse(factory, connect, "no publish is queued")
    with SystemSession() as s:
        s.execute(text("delete from phone_system_version where state = 'queued'"))
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.add(PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension="101", state="applying"))
        s.commit()
    refuse(factory, connect, "no other extension's rotation")
    with SystemSession() as s:
        s.execute(text("delete from password_rotation"))
        s.commit()
    assert snapshot(eng) == before and sim.pw == pw(EXT)
    # two phones on the extension; not adopted; already managed; not taken over
    with SystemSession() as s:
        s.add(Phone(tenant_id=s.execute(select(PhoneSystem.tenant_id)).scalar_one(), site_id=s.execute(select(Phone.site_id)).scalars().first(),
                    phone_system_id=s.execute(select(PhoneSystem.id)).scalar_one(), mac="000B82FFFF01", serial="X", user_key="u", extension=EXT, state="ready"))
        s.commit()
    refuse(factory, connect, "exactly one live phone")
    with SystemSession() as s:
        s.execute(text("delete from phone where mac = '000B82FFFF01'"))
        s.add(EngineSecret(phone_system_id=s.execute(select(PhoneSystem.id)).scalar_one(), label=f"extension:{EXT}", tenant_id=s.execute(select(PhoneSystem.tenant_id)).scalar_one(),
                           sealed=crypto.seal("x")))
        s.commit()
    refuse(factory, connect, "a hand-built one")
    with SystemSession() as s:
        s.execute(text("delete from engine_secret"))
        s.execute(text("update phone_system set adoption = null"))
        s.commit()
    refuse(factory, connect, "taken over in place")


def test_a_safety_phone_needs_the_flag_and_is_found_by_its_model_or_its_users_name():
    ht = Phone(model="HT801")
    assert convert.is_safety("Main Office", [ht]) and convert.is_safety("The Elevator", []) and convert.is_safety("Fire alarm panel", [])
    assert not convert.is_safety("Main Office", [Phone(model="GRP2602")]) and not convert.is_safety("Fireside Room", [])


# ---- the rotation ----

def test_the_engine_changes_first_then_gdms_and_the_phone_comes_back_on_the_new_password(taken, gdms, factory, connect, eng, sim, agent):
    before, old = snapshot(eng), sim.engine_password()
    order = []
    real = agent.clear_cache
    agent.clear_cache = lambda keys: (order.append(("engine cache", list(keys))), real(keys))[1]
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "done" and out["steps"] == ["engine_changed", "gdms_changed", "verified"] and out["verification"]["back"] is True
    assert out["verification"]["fresh_registration"] is True and out["verification"]["seconds"] <= 30
    new = sim.engine_password()
    assert new != old and len(new) == 24 and sim.pw == new and gdms.held(MAC100) == new                      # the engine, GDMS and the phone agree
    assert order == [("engine cache", [f"directory.{EXT}@church.example.test"])]
    assert gdms.calls.index(("POST", "sip/account/edit")) > 0 and [o for _m, o in gdms.calls].count("sip/account/edit") == 1
    others_unchanged(eng, before)
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "done" and crypto.unseal(row.old_sealed) == old and crypto.unseal(row.new_sealed) == new and row.phones == [MAC100]
        assert crypto.unseal(s.get(EngineSecret, (row.phone_system_id, f"extension:{EXT}")).sealed) == new
        acct = s.execute(select(GdmsSipAccount)).scalar_one()
        assert acct.origin == "created" and acct.secret_hash == enroll.secret_hash(new) and acct.extension == EXT
        assert s.execute(select(Phone.adopted).where(Phone.mac == MAC100)).scalar_one() is False
        assert "phones.password_taken_over" in {a.action for a in s.execute(select(AuditLog)).scalars()}
    assert old not in json.dumps(out) and new not in json.dumps(out)
    assert run_apply(None, taken, sim, factory, connect)["note"].startswith("already done")


def test_the_name_and_the_server_of_gdmss_account_are_kept_as_they_were(taken, gdms, factory, connect, sim):
    acct = next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)
    acct["accountName"], acct["displayName"] = "Front desk (hand-made)", "Main Office"
    run_apply(None, taken, sim, factory, connect)
    assert acct["accountName"] == "Front desk (hand-made)" and acct["sipServerId"] == taken["server"]


def test_a_phone_that_does_not_come_back_in_time_gets_the_old_password_back_by_itself(taken, gdms, factory, connect, eng, sim, agent):
    gdms.push_mode = "delayed"                        # GDMS holds the edit until the phone is told; it never is
    before, old = snapshot(eng), sim.engine_password()
    out = run_apply(None, taken, sim, factory, connect, wait_s=60)
    assert out["state"] == "restored" and out["steps"] == ["engine_changed", "gdms_changed", "gdms_restored", "engine_restored"] and out["verification"]["back"] is False
    assert out["verification"]["synchronized"] is False and out["phone_registered"] is True and "not back in time" in out["note"]
    assert out["restore_verification"]["back"] is True and out["restore_verification"]["fresh_registration"] is False and "no new one was seen" in out["note"]
    assert sim.engine_password() == old and next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"] == old
    assert sim.registered is True                      # the phone never lost its registration
    snap = snapshot(eng)
    for t in BASE_TABLES:
        assert snap[t] == before[t] or [r for r in snap[t] if r not in before[t]] and True
    others_unchanged(eng, before)
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "restored" and s.get(EngineSecret, (row.phone_system_id, f"extension:{EXT}")) is None
        assert row.old_sealed == "" and row.new_sealed == ""                      # the live (hand-built) password is held nowhere again, and the dead new one is gone
        assert s.execute(select(GdmsSipAccount)).first() is None and s.execute(select(Phone.adopted).where(Phone.mac == MAC100)).scalar_one() is True
        assert "phones.password_restored" in {a.action for a in s.execute(select(AuditLog)).scalars()}


def test_a_reboot_asked_once_halfway_brings_a_phone_that_waits_for_it(taken, gdms, factory, connect, eng, sim):
    gdms.push_mode = "delayed"
    sim.sleep_real = sim.sleep

    def sleep(seconds):
        sim.sleep(seconds)
    out = run_apply(None, taken, sim, factory, connect, wait_s=60, reboot=True)
    assert out["state"] == "done" and out["verification"]["reboot_asked"] is True and ("POST", "task/add") in gdms.calls and [o for _m, o in gdms.calls].count("task/add") == 1


def test_a_registration_that_only_counts_down_is_never_taken_for_the_phone_coming_back(taken, gdms, factory, connect, eng, sim, agent):
    gdms.push_mode = "delayed"
    gdms.devices[MAC100]["isSynchronized"] = 1                 # GDMS even says it is synchronized and the line is Up: an old registration, counting down
    real = gdms.op_sip_account_edit
    gdms.op_sip_account_edit = lambda d, q: (real(d, q), gdms.devices[MAC100].update({"isSynchronized": 1}))[0]
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)
    assert out["state"] == "restored" and out["verification"]["fresh_registration"] is False and out["verification"]["line_up"] is True


def test_a_phone_that_takes_the_configuration_but_cannot_register_is_put_back(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    real = sim.engine_password
    sim.engine_password = lambda: "something-else-entirely"          # whatever the phone offers, the engine refuses
    out = run_apply(None, taken, sim, factory, connect, wait_s=40)
    sim.engine_password = real
    assert out["state"] == "restored" and out["verification"]["registrations"] == 0 and real() == old
    assert out["phone_registered"] is False and out["restore_verification"]["back"] is False and "NOT seen online" in out["note"]       # said, not assumed


def test_gdms_failing_once_at_the_edit_puts_the_old_password_back_and_a_run_again_succeeds(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    gdms.fail.extend([("sip/account/edit", "down")] * 3)
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "restored" and "did not answer" in out["note"] and sim.engine_password() == old and out["steps"] == ["engine_changed", "gdms_restored", "engine_restored"]
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"


def test_gdms_down_for_the_put_back_too_leaves_the_engine_old_and_says_to_undo_again(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    gdms.fail.extend([("sip/account/edit", "down")] * 6)
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "applying" and "never confirmed to hold the new one" in out["error"] and out["steps"] == ["engine_changed", "engine_restored"]
    assert sim.engine_password() == old
    undone = run_convert(convert.undo, factory, connect, sim)
    assert undone["state"] == "restored" and next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"] == old


def test_gdms_gone_after_it_took_the_edit_leaves_both_on_the_new_password_until_undo(taken, gdms, factory, connect, eng, sim):
    gdms.push_mode = "delayed"
    old = sim.engine_password()
    real = sim.sleep

    def sleep(seconds):
        if not gdms.fail:
            gdms.fail.extend([("sip/account/edit", "down")] * 3)      # GDMS goes away while the phone is being waited for
        real(seconds)
    sim.sleep = sleep
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)
    sim.sleep = real
    assert out["state"] == "applying" and "still agree on the new one" in out["error"] and out["steps"] == ["engine_changed", "gdms_changed"]
    assert sim.engine_password() != old and next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"] == sim.engine_password()
    undone = run_convert(convert.undo, factory, connect, sim, wait_s=30)
    assert undone["state"] == "restored" and sim.engine_password() == old


def test_gdms_not_answering_while_the_phone_is_waited_for_counts_as_not_back_and_the_old_password_returns(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    gdms.push_mode = "delayed"
    real = sim.sleep

    def sleep(seconds):
        gdms.fail.extend([("device/list", "down")] * 3)
        real(seconds)
    sim.sleep = sleep
    out = run_apply(None, taken, sim, factory, connect, wait_s=20)
    sim.sleep = real
    assert out["state"] == "restored" and out["verification"]["back"] is False and sim.engine_password() == old


def test_undo_while_gdms_is_gone_says_so_and_a_second_undo_finishes(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    run_apply(None, taken, sim, factory, connect)
    gdms.fail.extend([("sip/account/edit", "down")] * 3)
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "applying" and "still agree on the new one" in out["error"] and sim.engine_password() != old
    finished = run_convert(convert.undo, factory, connect, sim)
    assert finished["state"] == "restored" and sim.engine_password() == old


def test_a_run_that_is_killed_outright_is_continued_by_apply_again_without_asking_again_for_the_other_line(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    real = sim.sleep

    def crash(seconds):
        raise SystemExit(137)                                          # nothing catches this: the process is gone (SIGKILL cannot be caught either)
    sim.sleep = crash
    with pytest.raises(SystemExit):
        run_apply(None, taken, sim, factory, connect)
    sim.sleep = real
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "applying" and row.steps == ["engine_changed", "gdms_changed"]
    new = sim.engine_password()
    assert new != old
    out = run_apply(None, taken, sim, factory, connect, other_line=False)             # a run already under way has opened its window: it is only finished
    assert out["state"] == "done" and sim.engine_password() == new and sim.pw == new                 # the same new password: it was sealed before the first write
    assert [o for _m, o in gdms.calls].count("sip/account/edit") == 2


def test_a_rotation_is_not_started_unless_someone_is_on_site_with_another_line(taken, gdms, factory, connect, eng, sim):
    before = snapshot(eng)
    out = run_apply(None, taken, sim, factory, connect, other_line=False)
    assert out["state"] == "refused" and out["changed_nothing"] is True and "--other-line-ready" in out["refused"]["what"] and "911" in out["refused"]["what"]
    assert snapshot(eng) == before and ("POST", "sip/account/edit") not in gdms.calls
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation)).first() is None
    dry = run_convert(convert.dry_run, factory, connect, elevator=False, wait_s=60, reboot=False)
    assert any("FROM it" in w and "--other-line-ready" in w for w in dry["would"]) and dry["refused"] is None


def test_a_kill_signal_or_ctrl_c_while_the_phone_is_waited_for_puts_the_old_password_back_before_the_run_ends(taken, gdms, factory, connect, eng, sim):
    old, saved = sim.engine_password(), {n: signal.getsignal(n) for n in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
    gdms.push_mode = "delayed"
    real, hits = sim.sleep, []

    def hung_up(seconds):
        if not hits:
            hits.append("hup")
            os.kill(os.getpid(), signal.SIGHUP)                        # the SSH connection drops
        real(seconds)
    sim.sleep = hung_up
    edit, count = convert._edit, []

    def edit_then_signal_again(client, f, password):
        edit(client, f, password)
        count.append(password)
        if len(count) == 2:                                            # while the old password is being put back, another signal: noted, never raised
            os.kill(os.getpid(), signal.SIGTERM)
    convert._edit = edit_then_signal_again
    try:
        out = run_apply(None, taken, sim, factory, connect, wait_s=60)
    finally:
        convert._edit = edit
        sim.sleep = real
    assert out["state"] == "restored" and out["interrupted"] == "SIGHUP" and out["phone_registered"] is None and "not looked at" in out["note"]
    assert sim.engine_password() == old and next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"] == old
    assert {n: signal.getsignal(n) for n in saved} == saved            # the handlers are the ones the process had
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "restored" and row.old_sealed == "" and row.steps == ["engine_changed", "gdms_changed", "gdms_restored", "engine_restored"]


def test_ctrl_c_is_the_same_and_a_signal_during_the_put_back_that_fails_is_reported(taken, gdms, factory, connect, eng, sim):
    gdms.push_mode = "delayed"
    real = sim.sleep

    def interrupted(seconds):
        raise KeyboardInterrupt()
    sim.sleep = interrupted
    out = run_apply(None, taken, sim, factory, connect, wait_s=60)
    sim.sleep = real
    assert out["state"] == "restored" and out["interrupted"] == "KeyboardInterrupt" and sim.engine_password() == pw(EXT)
    with SystemSession() as s:
        s.execute(text("delete from password_rotation"))
        s.commit()
    edit = convert._edit

    calls = []

    def edit_then_signal(client, f, password):
        calls.append(password)
        try:
            edit(client, f, password)
        finally:
            if len(calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
    convert._edit = edit_then_signal

    def interrupted_after_gdms_goes(seconds):
        gdms.fail.extend([("sip/account/edit", "down")] * 6)           # the edit has been made; now GDMS fails the put back too, and a SIGTERM lands during it
        raise KeyboardInterrupt()
    sim.sleep = interrupted_after_gdms_goes
    try:
        out = run_apply(None, taken, sim, factory, connect, wait_s=60)
    finally:
        convert._edit = edit
        sim.sleep = real
    assert out["state"] == "applying" and out["interrupted"] == "KeyboardInterrupt"


def test_signals_are_only_taken_over_in_the_main_thread():
    seen = {}

    def inside():
        before = signal.getsignal(signal.SIGTERM)
        with convert._interrupts() as guard:
            seen["same"] = signal.getsignal(signal.SIGTERM) is before
            seen["armed"] = guard.armed
    t = threading.Thread(target=inside)
    t.start()
    t.join(5)
    assert seen == {"same": True, "armed": True}


def test_a_look_at_gdms_while_the_phone_is_waited_for_has_no_retries_and_a_short_timeout_and_the_clients_own_are_back_after(taken, gdms, factory, connect, sim, monkeypatch):
    seen, real = [], convert._look

    def look(db, ps, f, client, conn):
        seen.append((client.retries, client.timeout_s))
        return real(db, ps, f, client, conn)
    monkeypatch.setattr(convert, "_look", look)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        client = factory(credentials_of(s))
        out = convert.apply(s, ps, EXT, other_line=True, client=client, connect=connect, sleep=sim.sleep, clock=sim.clock)
        assert (client.retries, client.timeout_s) == (2, 15.0)
    assert out["state"] == "done" and seen and set(seen) == {(0, convert.LOOK_TIMEOUT_S)}


def test_someone_changing_the_password_meanwhile_is_not_written_over(taken, gdms, factory, connect, eng, sim):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        row = PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension=EXT, state="applying", old_sealed=crypto.seal("not-the-old-one"),
                               new_sealed=crypto.seal("not-the-new-one"))
        s.add(row)
        s.commit()
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "restored" and out["changed_nothing"] is True and "neither of the two" in out["error"] and out["steps"] == []      # nothing was ever written: not left live
    assert sim.engine_password() == pw(EXT)
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "restored" and row.old_sealed == "" and row.new_sealed == ""          # never written: and nothing sealed is left behind
        row.state, row.steps, row.old_sealed, row.new_sealed = "applying", ["engine_changed"], crypto.seal("not-the-old-one"), crypto.seal("not-the-new-one")
        s.commit()                                                                                 # a rotation that had written, and now finds someone else's password
    again = run_apply(None, taken, sim, factory, connect)
    assert again["state"] == "applying" and "neither of the two" in again["error"] and sim.engine_password() == pw(EXT)
    with SystemSession() as s:
        s.execute(text("delete from password_rotation"))
        s.commit()
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"


def test_the_engine_refusing_the_write_changes_nothing_and_leaves_no_live_record(taken, gdms, factory, connect, eng, sim, monkeypatch):
    monkeypatch.setattr(passwords, "change", lambda *a, **k: (_ for _ in ()).throw(passwords.PasswordError("changed")))
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "restored" and out["changed_nothing"] is True and "would not change the password" in out["error"] and out["steps"] == []
    assert sim.engine_password() == pw(EXT) and ("POST", "sip/account/edit") not in gdms.calls


def test_the_engine_cache_failing_after_the_write_puts_the_old_password_back(taken, gdms, factory, connect, eng, sim, agent):
    calls = []

    def fail_once(keys):
        calls.append(list(keys))
        if len(calls) == 1:
            raise RuntimeError("agent lost")
    agent.clear_cache = fail_once
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "restored" and "RuntimeError" in out["note"] and sim.engine_password() == pw(EXT) and len(calls) == 2
    assert ("POST", "sip/account/edit") in gdms.calls                  # the put back's own edit: GDMS told the old password it already held


# ---- the put back reads the engine first, and never leaves a state nobody can read ----

def test_a_put_back_whose_engine_step_fails_says_exactly_where_things_stand_and_undo_finishes_it(taken, gdms, factory, connect, eng, sim, monkeypatch):
    old = sim.engine_password()
    gdms.push_mode = "delayed"                                         # the phone never follows GDMS
    real, calls = passwords.change, []

    def change(*a, **k):
        calls.append(1)
        if len(calls) == 2:                                            # the second write (the restore's) fails: an engine hiccup
            raise passwords.PasswordError("OperationalError")
        return real(*a, **k)
    monkeypatch.setattr(passwords, "change", change)
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)     # (no traceback: a report)
    assert out["state"] == "applying" and "GDMS holds the old password but the engine was not put back" in out["error"] and "Run --undo again now" in out["error"]
    assert out["steps"] == ["engine_changed", "gdms_changed", "gdms_restored"]
    assert next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"] == old and sim.engine_password() != old
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "applying" and row.error == out["error"] and row.old_sealed and row.new_sealed       # still held: undo needs them
    monkeypatch.setattr(passwords, "change", real)
    undone = run_convert(convert.undo, factory, connect, sim)
    assert undone["state"] == "restored" and sim.engine_password() == old and undone["steps"][-1] == "engine_restored"


def test_someone_changing_the_engines_password_while_the_phone_is_waited_for_is_never_written_over_and_gdms_is_not_told_the_old_one(taken, gdms, factory, connect, eng, sim):
    old = sim.engine_password()
    gdms.push_mode = "delayed"
    real = sim.sleep

    def edited_in_fusionpbx(seconds):
        with eng.begin() as c:
            c.execute(text("update v_extensions set password = 'set-by-hand-meanwhile' where extension = :e"), {"e": EXT})
        real(seconds)
    sim.sleep = edited_in_fusionpbx
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)
    sim.sleep = real
    assert out["state"] == "applying" and "neither of the two" in out["error"] and "Nothing was put back" in out["error"] and "GDMS holds the new password" in out["error"]
    assert sim.engine_password() == "set-by-hand-meanwhile" and out["steps"] == ["engine_changed", "gdms_changed"]
    held = next(a for a in gdms.accounts.values() if a["sipUserId"] == EXT)["sipAuthenticationPassword"]
    assert held != old and [o for _m, o in gdms.calls].count("sip/account/edit") == 1               # GDMS was not told the old password: the engine would not take it
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation)).scalar_one().state == "applying"


def test_an_engine_that_cannot_be_read_at_the_put_back_is_not_written_and_gdms_is_not_touched(taken, gdms, factory, connect, eng, sim, monkeypatch):
    gdms.push_mode = "delayed"
    monkeypatch.setattr(convert, "_engine_password", lambda *a: None)
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)
    assert out["state"] == "applying" and "could not be read, so nothing was put back" in out["error"] and out["steps"] == ["engine_changed", "gdms_changed"]
    assert [o for _m, o in gdms.calls].count("sip/account/edit") == 1
    monkeypatch.undo()
    assert run_convert(convert.undo, factory, connect, sim)["state"] == "restored" and sim.engine_password() == pw(EXT)


def test_what_the_engine_holds_is_read_without_ever_raising(taken, factory, connect, eng):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert convert._engine_password(s, ps, EXT, connect) == pw(EXT) and convert._engine_password(s, ps, "555", connect) is None
        assert convert._engine_password(s, ps, EXT, lambda i: (_ for _ in ()).throw(RuntimeError("no engine"))) is None
        assert convert._left_now(s, ps, EXT, lambda i: (_ for _ in ()).throw(RuntimeError("no engine"))) == 0


def test_the_engines_cache_clear_failing_at_the_put_back_leaves_the_row_old_and_says_to_run_undo_again(taken, gdms, factory, connect, eng, sim, agent):
    old = sim.engine_password()
    gdms.push_mode = "delayed"
    cleared = []

    def clear(keys):
        cleared.append(list(keys))
        if len(cleared) == 2:
            raise RuntimeError("agent lost")                          # the restore's: the row is old again, the directory cache is not cleared
    agent.clear_cache = clear
    out = run_apply(None, taken, sim, factory, connect, wait_s=30)
    assert out["state"] == "applying" and "RuntimeError" in out["error"] and sim.engine_password() == old and out["steps"] == ["engine_changed", "gdms_changed", "gdms_restored"]
    again = run_convert(convert.undo, factory, connect, sim)
    assert again["state"] == "restored" and len(cleared) == 3 and again["steps"][-1] == "engine_restored"                  # the cache clear is asked again, and now answers


def test_gdms_not_answering_at_the_put_back_and_then_the_engine_failing_says_both(taken, gdms, factory, connect, eng, sim, monkeypatch):
    sim.engine_password()
    real = passwords.change
    calls = []

    def change(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise passwords.PasswordError("OperationalError")
        return real(*a, **k)
    monkeypatch.setattr(passwords, "change", change)
    gdms.fail.extend([("sip/account/edit", "down")] * 6)                # the forward edit fails, and so does the put back's
    out = run_apply(None, taken, sim, factory, connect)
    assert out["state"] == "applying" and "The engine was not put back (ConvertError" not in out["error"] and "did not answer" in out["error"] and "Run --undo again now" in out["error"]


def test_a_restore_that_cannot_look_at_the_phone_says_so_and_does_not_fail_after_the_passwords_are_back(taken, gdms, factory, connect, eng, sim, monkeypatch):
    def look(*a, **k):
        raise RuntimeError("vox-agent gone")
    monkeypatch.setattr(convert, "_look", look)
    out = run_apply(None, taken, sim, factory, connect, wait_s=20)
    assert out["state"] == "restored" and out["phone_registered"] is False and out["restore_verification"] == {"back": False, "error": "RuntimeError"}
    assert sim.engine_password() == pw(EXT) and "NOT seen" in out["note"]


def test_undo_of_a_run_that_never_finished_looks_at_the_phone_instead_of_saying_it_is_back(taken, gdms, factory, connect, eng, sim):
    gdms.push_mode = "delayed"
    real = sim.sleep

    def sleep(seconds):
        if not gdms.fail:
            gdms.fail.extend([("sip/account/edit", "down")] * 3)      # GDMS goes away while the phone is being waited for: stopped part way
        real(seconds)
    sim.sleep = sleep
    assert run_apply(None, taken, sim, factory, connect, wait_s=30)["state"] == "applying"
    sim.sleep = real
    sim.registered, sim.left = False, 0                               # and the phone is not on the engine now
    sim.publish()
    out = run_convert(convert.undo, factory, connect, sim, wait_s=20)
    assert out["state"] == "restored" and out["phone_registered"] is False and out["verification"]["registrations"] == 0 and "NOT seen" in out["note"]
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.state == "restored" and row.old_sealed == "" and row.new_sealed == ""
    assert run_convert(convert.undo, factory, connect, sim)["state"] == "nothing"


def test_an_undo_that_does_not_see_the_phone_registered_exits_1_and_one_that_does_exits_0(taken, gdms, factory, connect, eng, sim, world, monkeypatch):
    import time
    monkeypatch.setattr(time, "sleep", sim.sleep)
    monkeypatch.setattr(convert, "time", type("T", (), {"sleep": staticmethod(sim.sleep), "monotonic": staticmethod(sim.clock)}))
    monkeypatch.setattr(convert.apply, "__kwdefaults__", {**convert.apply.__kwdefaults__, "sleep": sim.sleep, "clock": sim.clock})
    monkeypatch.setattr(convert.undo, "__kwdefaults__", {**convert.undo.__kwdefaults__, "sleep": sim.sleep, "clock": sim.clock})
    assert op(world.a, "--extension", EXT, "--apply", "--other-line-ready", "--wait", "60", connect=connect, factory=factory)["state"] == "done"
    ok = op(world.a, "--extension", EXT, "--undo", "--wait", "60", connect=connect, factory=factory)
    assert ok["state"] == "restored" and ok["phone_registered"] is True
    assert op(world.a, "--extension", EXT, "--apply", "--other-line-ready", "--wait", "60", connect=connect, factory=factory)["state"] == "done"
    real = sim.engine_password
    sim.engine_password = lambda: "something-else-entirely"           # the phone, told the old password, cannot register
    bad = op(world.a, "--extension", EXT, "--undo", "--wait", "20", rc=1, connect=connect, factory=factory)
    sim.engine_password = real
    assert bad["state"] == "restored" and bad["phone_registered"] is False and "NOT seen" in bad["note"]


# ---- undo and finalize ----

def test_undo_puts_the_old_password_back_everywhere_and_the_phone_adopted_again(taken, gdms, factory, connect, eng, sim):
    before, old = snapshot(eng), sim.engine_password()
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "restored" and out["verification"]["back"] is True and out["steps"][-2:] == ["gdms_restored", "engine_restored"]
    assert sim.engine_password() == old and sim.pw == old and gdms.held(MAC100) == old                   # exactly the old one
    others_unchanged(eng, before)
    with SystemSession() as s:
        assert s.get(EngineSecret, (s.execute(select(PhoneSystem.id)).scalar_one(), f"extension:{EXT}")) is None
        a = s.execute(select(GdmsSipAccount)).scalar_one()
        assert a.origin == "existing" and a.secret_hash == "" and s.execute(select(Phone.adopted).where(Phone.mac == MAC100)).scalar_one() is True
    assert run_convert(convert.undo, factory, connect, sim)["state"] == "nothing"
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"                              # and it can be taken over again


def test_undo_says_what_is_missing_and_changes_nothing(taken, gdms, factory, connect, eng, sim):
    run_apply(None, taken, sim, factory, connect)
    gdms.devices[MAC100]["status"] = 0
    new = sim.engine_password()
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "done" and out["changed_nothing"] is True and "online in GDMS" in out["refused"]["what"] and sim.engine_password() == new


def test_finalize_forgets_the_old_password_and_undo_then_has_nothing_to_put_back(taken, gdms, factory, connect, eng, sim):
    with SystemSession() as s:
        assert convert.finalize(s, s.execute(select(PhoneSystem)).scalar_one(), EXT)["state"] == "nothing"
    run_apply(None, taken, sim, factory, connect)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert convert.finalize(s, ps, EXT)["state"] == "forgotten"
        row = s.execute(select(PasswordRotation)).scalar_one()
        assert row.old_sealed == "" and row.state == "forgotten" and crypto.unseal(row.new_sealed) == sim.engine_password()
    assert run_convert(convert.undo, factory, connect, sim)["state"] == "nothing"
    again = run_apply(None, taken, sim, factory, connect)
    assert again["state"] == "refused" and "a hand-built one" in again["refused"]["what"]                # it is PhotonVox's now: never taken over twice
    with SystemSession() as s:                      # a finalize of something not done
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.add(PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension="101", state="applying"))
        s.commit()
        assert convert.finalize(s, ps, "101")["note"].startswith("only a done rotation")
        out = convert.undo(s, ps, "101", client=factory(credentials_of(s)), connect=connect)
        assert out["state"] == "applying" and "forgotten" in out["note"]


def test_a_rotation_left_applying_with_its_old_password_forgotten_cannot_be_undone(taken, gdms, factory, connect, sim):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.add(PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension=EXT, state="done", old_sealed="", new_sealed=crypto.seal("x")))
        s.commit()
    out = run_convert(convert.undo, factory, connect, sim)
    assert out["state"] == "done" and "forgotten" in out["note"]


def test_the_server_is_found_by_its_name_when_the_adoption_did_not_record_it(taken, gdms, factory, connect, sim):
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_server"))
        s.commit()
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_server"))
        s.commit()
    gone = lambda creds: type("NoServers", (), {"__getattr__": lambda self, n: getattr(factory(creds), n), "sip_server_list": lambda self: []})()      # noqa: E731
    out = run_convert(convert.dry_run, gone, connect, elevator=False, wait_s=60, reboot=False)
    assert out["refused"]["what"].startswith("GDMS has the extension's account") and out["rotation"]["state"] == "done"


# ---- the operator's command ----

def op(world, *args, rc=0, connect=None, factory=None, sim=None):
    out = io.StringIO()
    code = manage.main(["gdms", "manage-phones", world, *args], out=out, connect=connect, gdms_client=factory)
    assert code == rc, out.getvalue()
    return json.loads(out.getvalue())


def test_the_operators_command_takes_one_extension_in_one_mode_and_exits_non_zero_unless_it_ended_well(taken, gdms, factory, connect, eng, sim, world, monkeypatch):
    import time
    monkeypatch.setattr(time, "sleep", sim.sleep)
    monkeypatch.setattr(convert, "time", type("T", (), {"sleep": staticmethod(sim.sleep), "monotonic": staticmethod(sim.clock)}))
    monkeypatch.setattr(convert.apply, "__kwdefaults__", {**convert.apply.__kwdefaults__, "sleep": sim.sleep, "clock": sim.clock})
    monkeypatch.setattr(convert.undo, "__kwdefaults__", {**convert.undo.__kwdefaults__, "sleep": sim.sleep, "clock": sim.clock})
    for bad in ((), ("--extension", EXT), ("--dry-run",), ("--extension", "x", "--dry-run"), ("--extension", EXT, "--dry-run", "--apply"), ("--extension", EXT, "--dry-run", "--nope"),
                ("--extension", EXT, "--wait", "5", "--dry-run"), ("--extension", EXT, "--wait", "9999", "--dry-run")):
        with pytest.raises(SystemExit):
            op(world.a, *bad, connect=connect, factory=factory)
    dry = op(world.a, "--extension", EXT, "--dry-run", connect=connect, factory=factory)
    assert dry["refused"] is None and len(dry["would"]) == 6
    refused = op(world.a, "--extension", "701", "--apply", rc=1, connect=connect, factory=factory)
    assert refused["state"] == "refused" and "safety phone" in refused["refused"]["what"]
    no_line = op(world.a, "--extension", EXT, "--apply", "--wait", "60", rc=1, connect=connect, factory=factory)
    assert no_line["state"] == "refused" and "--other-line-ready" in no_line["refused"]["what"]
    done = op(world.a, "--extension", EXT, "--apply", "--other-line-ready", "--wait", "60", connect=connect, factory=factory)
    assert done["state"] == "done"
    assert op(world.a, "--extension", EXT, "--finalize", connect=connect, factory=factory)["state"] == "forgotten"
    assert op(world.a, "--extension", EXT, "--finalize", rc=1, connect=connect, factory=factory)["state"] == "nothing"
    assert op(world.a, "--extension", EXT, "--undo", rc=1, connect=connect, factory=factory)["state"] == "nothing"
    elevator = op(world.a, "--extension", "701", "--apply", "--elevator", "--other-line-ready", "--reboot", "--wait", "30", rc=1, connect=connect, factory=factory)
    assert elevator["state"] == "refused" and "online in GDMS" not in elevator["refused"]["what"]          # past the safety check: refused for another reason (no sim for it)


def test_the_drift_check_does_not_see_the_password_column_change_or_come_back(taken, gdms, factory, connect, eng, sim):
    def drift():
        with SystemSession() as s:
            ps = s.execute(select(PhoneSystem)).scalar_one()
            return service.check_drift(s, ps, connect)
    keys = ("changed", "missing", "extra", "hand_built_changed", "standard_changed")
    assert all(drift()[k] == [] for k in keys)
    assert run_apply(None, taken, sim, factory, connect)["state"] == "done"
    assert all(drift()[k] == [] for k in keys)                                  # the column is no part of any hash PhotonVox compares
    assert run_convert(convert.undo, factory, connect, sim)["state"] == "restored"
    assert all(drift()[k] == [] for k in keys)
