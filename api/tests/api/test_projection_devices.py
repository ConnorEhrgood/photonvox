"""Revocation from the directory (docs/A1-PLAN.md §7.2, §8.5; app/directory/projection.py calls app/gateway/hooks.py): a person removed or
made inactive, a person's access to an organization removed (or a role this build does not know), and an organization removed or archived
end their links and sign their devices out in the sync's own transaction, every device of a line whose link ends included (paired ones too),
audited with the directory as actor; the phone system is then due for its gateway. A suspended organization keeps its devices, and its
snapshot says so. The hooks take the line's lock, as enrollments do, and an organization's waiting codes before its lines, as a pairing
does, so the two never deadlock."""
from __future__ import annotations

import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError

from app.db import SystemSession
from app.gateway import hooks, sync
from app.models import AppDevice, PairingCode, PhoneUserLink
from tests.api.conftest import pull
from tests.api.test_devices import Dev, audit_rows, enroll, link, make_code, pair, ready   # noqa: F401 - ready is a fixture
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures
from tests.api.test_signed_out import now, signed_in


def state(device_id):
    with SystemSession() as s:
        d = s.get(AppDevice, uuid.UUID(device_id))
        return d.revoked_reason or "active"


def links():
    with SystemSession() as s:
        return {(x.user_key, str(x.person_id)) for x in s.execute(select(PhoneUserLink)).scalars()}


def push(gateways):
    with SystemSession() as s:
        return sync.push_due(s, gateways)


def three_lines(client, world):
    """a-user on Ada Front's line (100) with a browser, and a device paired on that line; a-admin on Ben Office's (101) with a browser."""
    link(client, world, "u-ada-front", "a-user")
    mine = enroll(client, world, "a-user", Dev()).json()["device_id"]
    paired = pair(client, Dev(), make_code(client, world, "u-ada-front")["code"]).json()["device_id"]
    link(client, world, "u-ben-office", "a-admin")
    bens = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    return mine, paired, bens


def test_a_removed_person_loses_their_links_and_every_device_on_their_lines(client, world, fake, ready, gateways):
    mine, paired, bens = three_lines(client, world)
    fake.remove_person(world.people["a-user"])
    assert pull(fake).ok
    assert (state(mine), state(paired), state(bens)) == ("person_removed", "person_removed", "active")
    assert links() == {("u-ben-office", world.people["a-admin"])}
    revoked = [r for r in audit_rows("device.revoked") if r.target_id in (mine, paired)]
    assert {(r.actor_person_id, r.actor_label, r.actor_source, r.detail["reason"]) for r in revoked} == {(None, "directory", "directory", "person_removed")}
    unlinked = audit_rows("phone_user.unlinked")[-1]
    assert (unlinked.actor_label, unlinked.detail) == ("directory", {"user_key": "u-ada-front", "person_id": world.people["a-user"],
                                                                     "reason": "person_removed"})
    push(gateways)
    assert ready.gw.active(ready.domain) == {bens: "u-ben-office"} and {mine, paired} <= set(ready.gw.tombstones(ready.domain))
    n = len(audit_rows())
    assert pull(fake).ok and len(audit_rows()) == n                                    # applied once: a second pass changes nothing


def test_a_person_made_inactive_is_treated_as_removed_and_their_stray_devices_go_too(client, world, fake, ready):
    mine, paired, bens = three_lines(client, world)
    with SystemSession() as s:                                                         # a device of theirs on a line linked to someone else
        stray = s.get(AppDevice, uuid.UUID(bens))
        stray.person_id = uuid.UUID(world.people["a-user"])
        s.commit()
    fake.add_person("a-user", name="A User", id=world.people["a-user"], status="inactive")
    assert pull(fake).ok
    assert (state(mine), state(paired), state(bens)) == ("person_removed",) * 3
    assert links() == {("u-ben-office", world.people["a-admin"])}                     # only their own device there, never the line's link


def test_access_removed_ends_their_links_and_devices_in_that_organization_only(client, world, fake, ready):
    mine, paired, bens = three_lines(client, world)
    other_ps, b = uuid.uuid4(), uuid.UUID(world.b)
    with SystemSession() as s:                                                         # their link and device in Birch Co stay
        s.add(PhoneUserLink(phone_system_id=other_ps, user_key="u-a", tenant_id=b, person_id=uuid.UUID(world.people["a-user"])))
        s.add(AppDevice(id=uuid.uuid4(), tenant_id=b, phone_system_id=other_ps, user_key="u-a", person_id=uuid.UUID(world.people["a-user"]),
                        enrolled_via="photonid", public_key="k", key_sha256="b" * 64, platform="browser"))
        s.commit()
    fake.revoke(world.people["a-user"], world.a)
    assert pull(fake).ok
    assert (state(mine), state(paired), state(bens)) == ("access_removed", "access_removed", "active")
    assert links() == {("u-ben-office", world.people["a-admin"]), ("u-a", world.people["a-user"])}
    with SystemSession() as s:
        assert s.execute(select(AppDevice.revoked_at).where(AppDevice.tenant_id == b)).scalar_one() is None


def test_a_role_this_build_does_not_know_is_no_access_and_ends_the_links(client, world, fake, ready):
    mine, paired, bens = three_lines(client, world)
    fake.grant(world.people["a-admin"], world.a, "technician")
    assert pull(fake).ok
    assert (state(mine), state(paired), state(bens)) == ("active", "active", "access_removed")
    assert links() == {("u-ada-front", world.people["a-user"])}


@pytest.mark.parametrize("how", ["unentitled", "unentitled with its access rows", "archived"])
def test_a_removed_organization_signs_everything_out_and_cancels_its_codes(client, world, fake, ready, gateways, how):
    """The directory may send the access rows' removals first (then each line ends as access_removed) or only the organization's."""
    mine, paired, bens = three_lines(client, world)
    waiting = make_code(client, world, "u-ben-office")
    if how == "archived":
        fake.add_org("Cedar Works", id=world.a, partner_id=world.partner, status="archived")
    else:
        fake.unentitle(world.a, cascade=how != "unentitled")
    assert pull(fake).ok
    reason = "access_removed" if how == "unentitled with its access rows" else "org_removed"
    assert (state(mine), state(paired), state(bens)) == (reason,) * 3 and links() == set()
    with SystemSession() as s:
        assert s.get(PairingCode, uuid.UUID(waiting["id"])).canceled_at is not None
    canceled = audit_rows("pairing_code.canceled")[-1]
    assert (canceled.actor_label, canceled.detail["reason"]) == ("directory", "org_removed") and waiting["code"] not in str(canceled.detail)
    push(gateways)
    snap = ready.gw.snapshot(ready.domain)
    assert snap["status"] == "suspended" and snap["lines"] == [] and set(ready.gw.tombstones(ready.domain)) == {mine, paired, bens}


def test_the_hooks_take_the_lines_lock_as_an_enrollment_does(client, world, fake, ready):
    """While an enrollment holds a line, a removal waits for it: so it either sees the new device and signs it out, or the enrollment sees
    the link gone."""
    mine, _paired, _bens = three_lines(client, world)
    holding, done = threading.Event(), threading.Event()

    def enrollment():
        with SystemSession() as s:
            hooks.line_lock(s, ready.ps_id, "u-ada-front")
            holding.set()
            done.wait(5)
            s.rollback()
    t = threading.Thread(target=enrollment)
    t.start()
    holding.wait(5)
    try:
        with SystemSession() as s:
            s.execute(text("set local lock_timeout = '200ms'"))
            with pytest.raises(OperationalError, match="lock timeout"):
                hooks.person_removed(s, uuid.UUID(world.people["a-user"]))
            s.rollback()
    finally:
        done.set()
        t.join()
    assert state(mine) == "active"


def test_an_organization_removal_and_a_pairing_on_one_of_its_lines_never_deadlock(client, world, fake, ready):
    """A pairing holds its code's row, then takes its line (routes/devices.py); the removal takes the organization's waiting codes before
    its lines, the same order, so it waits for the pairing instead of deadlocking with it (review finding, 2026-12-12: the directory pull
    was the transaction Postgres rolled back)."""
    link(client, world, "u-ben-office", "a-admin")
    waiting = make_code(client, world, "u-ben-office")
    holding, failures = threading.Event(), []

    def pairing():
        try:
            with SystemSession() as s:
                s.execute(select(PairingCode).where(PairingCode.id == uuid.UUID(waiting["id"])).with_for_update())
                holding.set()
                for _ in range(100):                                                   # until the removal waits on a lock
                    if s.execute(text("select count(*) from pg_stat_activity where wait_event_type = 'Lock' and pid <> pg_backend_pid()")).scalar():
                        break
                    threading.Event().wait(0.05)
                hooks.line_lock(s, ready.ps_id, "u-ben-office")
                s.rollback()
        except Exception as e:  # noqa: BLE001
            failures.append(("pairing", type(e).__name__))

    def removal():
        holding.wait(5)
        try:
            with SystemSession() as s:
                s.execute(text("set local lock_timeout = '10s'"))
                hooks.org_removed(s, uuid.UUID(world.a))
                s.commit()
        except Exception as e:  # noqa: BLE001
            failures.append(("org_removed", type(e).__name__))
    threads = [threading.Thread(target=pairing), threading.Thread(target=removal)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(30)
    assert failures == [] and links() == set()
    with SystemSession() as s:
        assert s.get(PairingCode, uuid.UUID(waiting["id"])).canceled_at is not None


# ---- signed out everywhere ---------------------------------------------------------------------------------------------------------------------

def test_somebody_signed_out_everywhere_loses_their_own_devices_and_nothing_else(client, world, fake, ready, gateways):
    """A lost phone (photonid docs/DIRECTORY.md, 6a): it must stop ringing. Their link stays, so they enroll again as soon as they have signed in; the device an administrator
    paired on that line is no sign-in of theirs."""
    mine, paired, bens = three_lines(client, world)
    push(gateways)
    fake.ref.sign_out(fake.people[world.people["a-user"]])
    assert pull(fake).ok
    assert (state(mine), state(paired), state(bens)) == ("signed_out", "active", "active")
    assert links() == {("u-ada-front", world.people["a-user"]), ("u-ben-office", world.people["a-admin"])}
    [revoked] = [r for r in audit_rows("device.revoked") if r.target_id == mine]
    assert (revoked.actor_person_id, revoked.actor_label, revoked.actor_source, revoked.detail["reason"]) == (None, "directory", "directory", "signed_out")
    assert push(gateways)                                                          # the gateway is told, and hangs up on it
    # With the token of before they can't enroll again; having signed in anew, they can.
    enroll_with = lambda headers: client.post(f"/tenants/{world.a}/me/devices", headers=headers, json=Dev().enroll(world.a, "u-ada-front"))      # noqa: E731
    assert enroll_with(signed_in("a-user", now() - timedelta(hours=1), renewed=now())).status_code == 401
    again = enroll_with(signed_in("a-user", now())).json()["device_id"]
    # The same person's document again (a change of name) does nothing more; the next sign-out does.
    fake.ref.put("person", world.people["a-user"], {**fake.ref.rows[("person", world.people["a-user"])]["data"], "name": "Ada F."})
    assert pull(fake).ok and state(again) == "active"
    fake.ref.sign_out(fake.people[world.people["a-user"]])
    assert pull(fake).ok and state(again) == "signed_out"


def test_a_phone_enrolled_after_signing_in_anew_stays_however_late_we_hear_of_the_sign_out(client, world, fake, ready, gateways):
    """The copy may have stood still, or the release that knows the moments came later: the phone the person has signed in on since then goes on ringing, and can call
    911. One enrolled since then with a sign-in from before it is the thief's."""
    link(client, world, "u-ada-front", "a-user")
    moment = now() - timedelta(hours=3)
    enroll_with = lambda signed: client.post(f"/tenants/{world.a}/me/devices", headers=signed_in("a-user", signed, renewed=now()),      # noqa: E731
                                             json=Dev().enroll(world.a, "u-ada-front")).json()["device_id"]
    thiefs, mine, lost, since = enroll_with(moment - timedelta(days=9)), enroll_with(moment + timedelta(seconds=1)), enroll_with(moment), enroll_with(moment)
    with SystemSession() as s:                       # two from before migration 0035, which do not say which sign-in they came from: the time they were enrolled counts
        for device_id, at in ((lost, moment - timedelta(days=20)), (since, moment + timedelta(hours=1))):
            s.execute(update(AppDevice).where(AppDevice.id == uuid.UUID(device_id)).values(signed_in_at=None, created_at=at))
        s.commit()
    fake.ref.sign_out(fake.people[world.people["a-user"]], moment)
    assert pull(fake).ok
    assert [state(d) for d in (thiefs, mine, lost, since)] == ["signed_out", "active", "signed_out", "active"]
