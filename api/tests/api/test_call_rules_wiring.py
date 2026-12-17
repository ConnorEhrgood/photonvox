"""Where calls go while a phone is off, said in the three places that say it (docs/CALL-HANDLING-PLAN.md): the Dashboard's problem ("meanwhile"), the
extension page ("offline_calls") and the alert email's "meanwhile", each with a real organization default in the published document. A call site that
dropped the rule's words would still type-check (the parameters are optional), so each is read here from the route or the sweep itself."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select

from app import alerts
from app.db import SystemSession
from app.models import PhoneSystemVersion
from app.monitor import outbox as outbox_mod
from app.monitor import pane, phone_level
from tests.api.conftest import auth
from tests.api.test_monitor_collector import at, everyone_a, live, office, reg, rig, engine_db, counted  # noqa: F401 - fixtures
from tests.api.test_monitor_pane_api import board, pane_rig  # noqa: F401 - fixtures
from tests.api.test_monitor_phones_api import page

RING_YAN = "ring Yan Youth"


def rule_the_published_document(o, rules):
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id, PhoneSystemVersion.number == 1)).scalar_one()
        v.document = {**v.document, "call_rules": rules}
        s.commit()


def pull_the_cable(o):
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})), *([reg("101", ping="unreachable")] if s == 60 else []))
    o.run(0, 75, script)


def test_the_dashboard_the_extension_page_and_the_alert_email_say_where_calls_go_while_a_phone_is_off(pane_rig):
    o = pane_rig
    pull_the_cable(o)
    [t] = board(o)["problems"]
    assert t["kind"] == "phone_offline" and t["meanwhile"] == pane.PHONE_VOICEMAIL                 # no rule: as it always said
    assert page(o, "101")["offline_calls"]["words"] == phone_level.CALLS_VOICEMAIL

    rule_the_published_document(o, {"no_answer": {"user": "youth"}})                               # everyone's calls go to Yan
    [t] = board(o)["problems"]
    assert t["meanwhile"] == pane.routed_words(RING_YAN, False) == "Meanwhile, calls to this phone ring Yan Youth."
    assert page(o, "101")["offline_calls"]["words"] == f"While this phone is offline, calls to it {RING_YAN}."
    assert page(o, "103")["offline_calls"]["words"] != f"While this phone is offline, calls to it {RING_YAN}."      # Yan's own calls are not sent back to Yan

    with SystemSession() as s:
        item = alerts.Item(id=str(uuid.uuid4()), kind="phone_offline", subject="phone:101", audience="customer", whose="phone",
                           words="x", opened_at=at(60), tenant_id=o.world.a, site_id=o.world.a1, data={"extension": "101"})
        said = outbox_mod.Outbox(clock=o.clock)._meanwhile(s, o.world.a, [item])
    assert list(said.values()) == [pane.routed_words(RING_YAN, False)]
