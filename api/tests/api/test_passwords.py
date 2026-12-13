"""The adapter's one-extension password reads and writes (app/engine/passwords.py, CRITICAL) against the test engine: the function a managed domain's
password is read through, the compare-and-set that changes it, the directory cache entry to clear, and that no error ever carries a value."""
from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import text

from app.engine import passwords
from tests.api.test_phones_taken_over import eng, reader   # noqa: F401 - fixtures
from tests import takeover_fixture as F


@pytest.fixture()
def domain(eng):
    return F.D


def test_a_password_is_read_one_extension_at_a_time_and_an_unknown_one_is_nothing(eng, domain):
    assert passwords.read(eng, domain, "100") == "sip-secret-100" and passwords.read(eng, domain, "555") is None and passwords.read(eng, F.OTHER, "100") is None


def test_the_cache_entry_is_the_extensions_directory_file(eng, domain):
    assert passwords.cache_entry(eng, domain, "100") == f"directory.100@{F.DOMAIN}"
    with eng.connect() as c:
        assert passwords.user_context(c, domain, "555") is None


def test_a_password_is_changed_only_if_it_is_still_the_one_the_caller_saw(eng, domain):
    assert passwords.change(eng, domain, "100", "new-one", "sip-secret-100") == f"directory.100@{F.DOMAIN}"
    assert passwords.read(eng, domain, "100") == "new-one" and passwords.read(eng, domain, "101") == "sip-secret-101"             # only that row
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change(eng, domain, "100", "third", "sip-secret-100")
    assert e.value.kind == "changed" and passwords.read(eng, domain, "100") == "new-one"
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change(eng, domain, "555", "x", "y")
    assert e.value.kind == "missing"


def test_a_change_made_at_the_same_moment_is_waited_for_and_never_written_over(eng, domain):
    holder = eng.connect()
    tx = holder.begin()
    holder.execute(text("select 1 from v_extensions where extension = '100' for update"))         # someone else's edit of the extension is in progress
    result = {}

    def mine():
        try:
            passwords.change(eng, domain, "100", "mine", "sip-secret-100")
        except passwords.PasswordError as e:
            result["kind"] = e.kind
    t = threading.Thread(target=mine)
    t.start()
    time.sleep(0.5)
    assert t.is_alive()                                  # waiting for their row, not reading past it
    holder.execute(text("update v_extensions set password = 'theirs' where extension = '100'"))
    tx.commit()
    holder.close()
    t.join(10)
    assert result == {"kind": "changed"} and passwords.read(eng, domain, "100") == "theirs"


def test_an_extension_whose_password_the_function_does_not_give_is_missing_and_nothing_is_written(eng, domain):
    with eng.begin() as c:
        c.execute(text("update v_extensions set password = null where extension = '101'"))          # (what the real function answers for a domain PhotonVox does not manage)
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change(eng, domain, "101", "x", "sip-secret-101")
    assert e.value.kind == "missing"
    with eng.connect() as c:
        assert c.execute(text("select password from v_extensions where extension = '101'")).scalar() is None


def test_two_rows_for_one_extension_are_not_written_to_at_all(eng, domain):
    with eng.begin() as c:
        c.execute(text("alter table v_extensions drop constraint v_extensions_pkey"))             # (FusionPBX would refuse a second row: the writer never relies on that)
        c.execute(text("insert into v_extensions select * from v_extensions where extension = '101'"))
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change(eng, domain, "101", "x", "sip-secret-101")
    assert e.value.kind == "missing" and passwords.read(eng, domain, "101") == "sip-secret-101"


class Orig(Exception):
    def __init__(self, sqlstate):
        self.sqlstate = sqlstate


class Failing:
    """An engine whose every statement fails as the database would, with the value it was given inside the error."""
    def __init__(self, error):
        self.error = error

    def connect(self):
        raise self.error

    begin = connect


def test_every_failure_is_cut_to_its_kind_and_never_carries_what_was_given(domain):
    from sqlalchemy.exc import ProgrammingError
    secret = "the-password-that-must-not-be-seen"
    for code, kind in (("42883", "not_installed"), ("42501", "not_allowed"), ("XX000", "ProgrammingError")):
        err = ProgrammingError(f"select ... [parameters: {secret}]", {"p": secret}, Orig(code))
        for call in (lambda: passwords.read(Failing(err), domain, "100"), lambda: passwords.cache_entry(Failing(err), domain, "100"),
                     lambda: passwords.change(Failing(err), domain, "100", secret, "old")):
            with pytest.raises(passwords.PasswordError) as e:
                call()
            assert e.value.kind == kind and secret not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__
    with pytest.raises(passwords.PasswordError) as e:
        passwords.read(Failing(RuntimeError(secret)), domain, "100")
    assert e.value.kind == "RuntimeError" and secret not in str(e.value)
