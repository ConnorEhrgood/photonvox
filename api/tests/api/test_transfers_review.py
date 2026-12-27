"""Moving numbers in (docs/PORTING.md): what the independent review of 2026-12-27 found, each as it could happen at Telnyx, between two people or in the worker."""
from __future__ import annotations

import io
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app import manage
from app.carrier import ports, sweep
from app.db import SystemSession
from app.models import HeldNumber, MonitorProblem, PortNumber, PortOrder, PortRequest, utcnow
from tests.api.conftest import auth
from tests.api.test_alerts_sweep import alerting, flush  # noqa: F401 - fixtures
from tests.api.test_monitor_collector import at, counted, engine_db, office, rig  # noqa: F401 - fixtures
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, run  # noqa: F401 - fixtures
from tests.api.test_publish_carrier import N2, go_telnyx, publish, register
from tests.api.test_transfers_gate import draft, rings, save, shown_by
from tests.api.test_transfers_worker import ported, published, staffs_problems  # noqa: F401 - fixtures
from tests.api.transfers import (A, ACCOUNT, B, PIN, again, api, audits, begin, cancel, held, look, numbers, on, orders, ready, row, sent, submit, work)  # noqa: F401 - fixtures


def answers(on, change):
    """Telnyx's answers as `change(method, path, query, status, answer)` leaves them; it gives (status, answer), or None for the answer as it is."""
    first = on._route

    def route(method, path, q, body):
        status, answer = first(method, path, q, body)
        return change(method, path, q, status, answer) or (status, answer)
    on._route = route


# ---- a number that Telnyx lists though another provider has it ----

@pytest.mark.parametrize("status", ["port-pending", "port-failed"])
def test_check_again_never_makes_a_canceled_number_ours_while_telnyx_only_lists_it(client, world, built, on, status):
    """By its description Telnyx can show a number on the account whose move is under way or has failed. "Check again" in Number stock took that for ours: then the number could be what
    calls show, though the old provider still has it."""
    go_telnyx(world, on)
    register(client, MAIN)
    register(client, N2)
    t = begin(client, world, A)
    save(client, built, rings(draft(client, built), A))
    assert cancel(client, t).json()["state"] == "canceled" and held(A).state == "failed"
    on.put_number(A)["status"] = status
    r = client.post(f"/platform/numbers/{A}/refresh", headers=auth("staff"))
    assert r.status_code == 200 and r.json()["state"] == "failed" and held(A).provider_ref == "" and "The transfer was canceled" in held(A).state_detail
    save(client, built, shown_by(draft(client, built), "caller id of a site"))
    assert publish(client, built).status_code == 422
    on.numbers[A]["status"] = "active"                                                                # it is here after all
    assert client.post(f"/platform/numbers/{A}/refresh", headers=auth("staff")).json()["state"] == "active"


@pytest.mark.parametrize("status", ["port-pending", "port-failed", "ported-out"])
def test_a_number_another_provider_has_is_not_taken_from_the_account_into_the_stock(client, world, on, status):
    on.put_number(A)["status"] = status
    r = client.post("/platform/numbers/order", headers=auth("staff"), json={"number": A, "tenant_id": world.a, "expect_monthly_cents": 100, "expect_upfront_cents": 100, "adopt": True})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_in_service") and held(A) is None
    with pytest.raises(SystemExit, match="another provider has it"):
        manage.main(["carrier-number-adopt", "telnyx", A], out=io.StringIO(), telnyx_client=on.factory())
    assert held(A) is None
