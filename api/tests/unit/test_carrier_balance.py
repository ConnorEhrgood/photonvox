"""When Telnyx's prepaid balance is low (app/carrier/balance.py; December audit OPS-10)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.carrier import balance
from app.config import settings

T = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
usd = lambda credit, whole="99": {"balance": whole, "available_credit": credit, "currency": "USD"}  # noqa: E731


def test_what_can_be_spent_is_the_available_credit_else_the_balance():
    assert balance.available(usd("12.34")) == Decimal("12.34") and balance.available(usd("-3.10")) == Decimal("-3.10")
    assert balance.available(usd("")) == Decimal("99") and balance.available(usd("n/a", "0")) == 0
    assert all(balance.available(x) is None for x in (None, {}, usd("", ""), usd("NaN", "Infinity")))


def test_low_is_under_the_setting_never_at_it_and_never_with_the_setting_off(monkeypatch):
    assert settings.carrier_low_balance == 15 and [balance.is_low(usd(x)) for x in ("14.99", "15.00", "20", "0", "-1")] == [True, False, False, True, True]
    assert not balance.is_low(None) and not balance.is_low(usd("", ""))                 # an answer with no amount is no alarm
    monkeypatch.setattr(settings, "carrier_low_balance", 0)
    assert not balance.is_low(usd("-1"))


def test_it_is_told_once_two_reads_some_minutes_apart_say_so():
    first = balance.keep(usd("14"), usd("40"), T)
    assert first == {**usd("14"), "low_since": T.isoformat()} and balance.low_since(first, T) is None
    second = balance.keep(usd("13"), first, T + timedelta(minutes=5))
    assert second["low_since"] == T.isoformat() and balance.low_since(second, T + timedelta(minutes=5)) == T
    refilled = balance.keep(usd("23"), second, T + timedelta(minutes=10))
    assert refilled == usd("23") and balance.low_since(refilled, T + timedelta(minutes=10)) is None
    assert balance.low_since(usd("3"), T) is None and balance.low_since(second, None) is None        # kept by the version before this one: the next read says


@pytest.mark.parametrize("kept", [None, {}])
def test_nothing_read_yet_is_not_low(kept):
    assert balance.low_since(kept, None) is None
