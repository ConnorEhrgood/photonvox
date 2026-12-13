"""Removing one user from the draft of a phone system taken over in place (Hickory's): an extension that was there before PhotonVox is never removed here,
a user PhotonVox added is (tests/api/test_users_flow.py has the rest of the rules)."""
from __future__ import annotations

from app.routes import platform
from tests.api.conftest import auth
from tests.api.test_phones_taken_over import agent, connect, factory, gdms, reader, taken       # noqa: F401 - fixtures
from tests.api.test_takeover import eng, instance        # noqa: F401 - fixtures


def summary(client, base, who="a-owner"):
    return client.get(f"{base}/phone-system", headers=auth(who)).json()


def check(client, base, key, who="a-owner"):
    return client.get(f"{base}/phone-system/users/{key}/removal", headers=auth(who))


def remove(client, base, key, who="a-owner"):
    return client.delete(f"{base}/phone-system/users/{key}", headers=auth(who))


def keyed(client, base, ext):
    return next(k for k, u in summary(client, base)["draft"]["users"].items() if u["extension"] == ext)


def test_an_extension_that_was_there_before_photonvox_is_never_removed_a_new_one_is(client, world, taken, connect):
    base = taken["base"]
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    try:
        for ext in ("100", "101", "102", "701"):
            key = keyed(client, base, ext)
            c = check(client, base, key).json()
            assert c["ok"] is False and c["code"] == "user_not_removable", ext             # first among the reasons, phone or no phone
            assert remove(client, base, key).status_code == 409
        d = summary(client, base)["draft"]
        d["users"]["u-new"] = {"name": "Visiting Speaker", "extension": "103", "site": world.a1}
        assert client.put(f"{base}/phone-system/draft", headers=auth("a-owner"), json={"document": d}).status_code == 200
        assert check(client, base, "u-new").json()["ok"] is True
        got = remove(client, base, "u-new")
        assert got.status_code == 200 and "u-new" not in got.json()["draft"]["users"] and keyed(client, base, "100")
    finally:
        client.app.dependency_overrides.pop(platform.get_connect, None)
