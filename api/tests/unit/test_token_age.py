"""What is said of an integration token's age (app/token_age.py, December audit VOX-A-13): CRITICAL, it decides when a token stops working."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.token_age import ended, stage, warnings, words

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
D = timedelta(days=1)


def tok(ends=200 * D, used=-D, made=-300 * D, label="PhotonEntry"):
    return SimpleNamespace(label=label, hint="Zx9q", created_at=NOW + made, last_used_at=None if used is None else NOW + used, expires_at=None if ends is None else NOW + ends)


def test_a_token_ends_at_its_moment_and_one_without_an_end_never_does():
    assert not ended(tok(ends=timedelta(seconds=1)), NOW) and ended(tok(ends=timedelta(0)), NOW) and ended(tok(ends=-D), NOW)
    assert not ended(tok(ends=None), NOW + 9999 * D)


def test_what_the_organizations_page_shows():
    assert warnings(tok(), NOW) == [] and warnings(tok(ends=31 * D, used=-89 * D), NOW) == []
    assert warnings(tok(ends=30 * D), NOW) == ["ending"] and warnings(tok(ends=None), NOW) == ["no_end"]
    assert warnings(tok(ends=30 * D, used=-90 * D), NOW) == ["ending", "unused"] and warnings(tok(ends=None, used=None), NOW) == ["no_end", "unused"]
    assert warnings(tok(used=None, made=-89 * D), NOW) == [] and warnings(tok(ends=-D, used=-90 * D), NOW) == ["ended"]


def test_staff_hear_at_each_step_and_every_90_days_of_an_unused_one():
    assert [stage(tok(ends=n * D), NOW) for n in (31, 30, 8, 7, 1, 0, -29, -30)] == ["", "ending:30", "ending:30", "ending:7", "ending:7", "ended", "ended", ""]
    assert [stage(tok(used=-n * D), NOW) for n in (89, 90, 179, 180, 270)] == ["", "unused:1", "unused:1", "unused:2", "unused:3"]
    assert stage(tok(ends=None, used=None, made=-91 * D), NOW) == "unused:1" and stage(tok(ends=20 * D, used=-91 * D), NOW) == "ending:30"
    assert stage(tok(ends=None), NOW) == ""


def test_the_words_name_the_token_and_what_to_do():
    assert words(tok(ends=12 * D), NOW) == "PhotonEntry …Zx9q: ends on Jan 4, 2027"
    assert words(tok(ends=-D), NOW) == "PhotonEntry …Zx9q ended on Dec 22, 2026: that product is cut off until a new token is made"
    assert words(tok(used=-100 * D), NOW) == "PhotonEntry …Zx9q: not used since Sep 14, 2026: revoke it if nobody needs it"
    assert words(tok(ends=5 * D, used=None, label=""), NOW) == "token …Zx9q: ends on Dec 28, 2026; never used, made on Feb 26, 2026: revoke it if nobody needs it"
