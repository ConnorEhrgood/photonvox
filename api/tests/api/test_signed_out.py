"""Signed out everywhere (photonid docs/DIRECTORY.md, 6a): the directory says when, and every token from a sign-in before that is refused, renewed or not. PhotonID goes on
renewing the tokens of a browser or phone that was signed in, whatever is done to the account there."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.db import SystemSession
from app.models import Person, SyncState
from photonid_directory_client.testing import sign_in_claims
from tests.api.conftest import pull, token_for

WHO, OTHER = "a-user", "a-admin-s1"


def now() -> datetime:
    return datetime.now(timezone.utc)


def signed_in(sub: str, at: datetime, renewed: datetime = None) -> dict:
    """A token from a sign-in at `at`, renewed at `renewed`, as PhotonID makes them (never dated ahead of the clock: such a one is not valid yet)."""
    claims = sign_in_claims(at.timestamp(), renewed.timestamp() if renewed else None)
    return {"Authorization": "Bearer " + token_for(sub, **{**claims, "iat": min(claims["iat"], int(now().timestamp()))})}


def held(sub: str):
    with SystemSession() as s:
        return s.execute(select(Person.signed_out_before).where(Person.sub == sub)).scalar_one()


def test_old_and_renewed_tokens_are_refused_everywhere_and_signing_in_again_works(client, world, fake):
    before, paths = now() - timedelta(hours=2), ("/me", f"/v1/summary?organization={world.a}")
    assert [client.get(p, headers=signed_in(WHO, before)).status_code for p in paths] == [200, 200]
    moment = now()
    fake.ref.sign_out(fake.people[world.people[WHO]], moment)
    assert pull(fake).ok
    for token in (signed_in(WHO, before), signed_in(WHO, before, renewed=now())):
        for path in paths:
            got = client.get(path, headers=token)
            assert got.status_code == 401 and got.json()["detail"] == "You were signed out. Sign in again." and got.headers["www-authenticate"] == "Bearer", path
    again = signed_in(WHO, moment + timedelta(milliseconds=20))
    assert [client.get(p, headers=again).status_code for p in paths] == [200, 200]
    assert client.get("/me", headers=signed_in(OTHER, before, renewed=now())).status_code == 200            # nobody else


def test_a_first_sign_in_takes_the_moment_with_it(client, world, fake):
    """The copy does not hold them yet: they are resolved through the directory, and their old sign-ins are over all the same."""
    p = fake.add_person("fresh", "Fresh Face")
    fake.grant(p, world.a, "user")
    fake.ref.sign_out(fake.people[p])
    assert client.get("/me", headers=signed_in("fresh", now() - timedelta(minutes=5))).status_code == 401
    assert client.get("/me", headers=signed_in("fresh", now() + timedelta(milliseconds=20))).status_code == 200


@pytest.mark.parametrize("nothing", [None, "", "soon", "9999-12-31T23:59:59+00:00", 0])
def test_no_moment_signs_nobody_out_and_one_that_is_held_stays(client, world, fake, nothing):
    doc, old = fake.people[world.people[WHO]], signed_in(WHO, now() - timedelta(days=80), renewed=now())
    fake.ref.put("person", doc["id"], {**doc, "signed_out_before": nothing})
    assert pull(fake).ok and held(WHO) is None and client.get("/me", headers=old).status_code == 200
    fake.ref.sign_out(doc)
    assert pull(fake).ok
    moment = held(WHO)
    # An older directory, or one that came back from a backup, sends no moment or an earlier one; and somebody may be removed and come back.
    for d in ({**doc, "signed_out_before": nothing}, doc, {**doc, "signed_out_before": "2026-01-01T00:00:00+00:00"}, None, doc):
        fake.ref.put("person", doc["id"], d) if d else fake.ref.remove("person", doc["id"])
        assert pull(fake).ok and held(WHO) == moment
    assert client.get("/me", headers=old).status_code == 401


def test_whoever_was_also_disabled_reads_that(client, world, fake):
    fake.ref.sign_out(fake.people[world.people[WHO]])
    fake.remove_person(world.people[WHO])
    assert pull(fake).ok
    assert client.get("/me", headers=signed_in(WHO, now() - timedelta(minutes=5))).status_code == 403


def test_a_copy_pulled_by_the_release_before_this_one_gets_the_moments(client, world, fake):
    """The release before this one pulled the person and dropped the moment, and the directory does not send them again: the first pull of this release starts from the
    beginning. Without that, whoever was signed out before a product was updated stayed signed in there."""
    fake.ref.sign_out(fake.people[world.people[WHO]])
    assert pull(fake).ok
    with SystemSession() as s:
        s.execute(update(Person).values(signed_out_before=None))
        s.execute(update(SyncState).values(keeps_sign_outs=False))
        s.commit()
    old, last = signed_in(WHO, now() - timedelta(hours=1), renewed=now()), sync_state()[0]
    assert client.get("/me", headers=old).status_code == 200
    assert pull(fake).ok and held(WHO) is not None and client.get("/me", headers=old).status_code == 401
    assert sync_state() == (last, True) and last > 0                               # once, and from then on only what is new
    with SystemSession() as s:
        s.execute(update(Person).values(signed_out_before=None))
        s.commit()
    assert pull(fake).ok and held(WHO) is None


def sync_state() -> tuple:
    with SystemSession() as s:
        return tuple(s.execute(select(SyncState.cursor, SyncState.keeps_sign_outs)).one())
