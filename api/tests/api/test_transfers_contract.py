"""The answers of the transfers' routes against contract/transfers/samples.json, which the web app's tests draw their pages from: the same keys and the same kinds of values, nothing more and
nothing less. The situations of the samples are made here with the fake Telnyx."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import update

from app.db import SystemSession
from app.models import PortRequest, utcnow
from tests.api.conftest import auth
from tests.api.transfers import A, B, HOLDER, OTHER_AREA, again, api, begin, look, on, put_paper, signed, submit  # noqa: F401 - fixtures
from tests.fake_telnyx import next_weekday

SAMPLES = json.loads((Path(__file__).resolve().parents[3] / "contract/transfers/samples.json").read_text(encoding="utf-8"))
MOMENTS = {"created_at", "submitted_at", "checked_at", "asked_at", "uploaded_at", "wished", "confirmed", "change_until", "cancel_until", "at", "from", "to"}


def kind(v: Any) -> str:
    return "null" if v is None else type(v).__name__


def shapes(v: Any, at: str = "") -> dict:
    """path -> the kinds of values found there; a list's items are one path."""
    out = {at: {kind(v)}}
    parts = [(f"{at}.{k}", x) for k, x in v.items()] if isinstance(v, dict) else [(f"{at}[]", x) for x in v] if isinstance(v, list) else []
    for path, x in parts:
        for p, kinds in shapes(x, path).items():
            out.setdefault(p, set()).update(kinds)
    return out


def same_shape(got: Any, *samples: Any) -> None:
    """Every path of the answer is in a sample and the other way round, and no kind of value turns up that no sample has."""
    want: dict = {}
    for s in samples:
        for p, kinds in shapes(s).items():
            want.setdefault(p, set()).update(kinds)
    mine = shapes(got)
    assert set(mine) <= set(want), sorted(set(mine) - set(want))
    assert not {p: (k, want[p]) for p, k in mine.items() if not k <= want[p] | ({"null"} if p.rsplit(".", 1)[-1] in MOMENTS | {"day", "ends_on"} else set())}


def keys(v: Any, at: str = "") -> set:
    """Where each object is, with its keys: a key may never be left out."""
    if isinstance(v, dict):
        return {(at, frozenset(v))}.union(*(keys(x, f"{at}.{k}") for k, x in v.items()))
    return set().union(*(keys(x, f"{at}[]") for x in v)) if isinstance(v, list) else set()


def moments(v: Any, name: str = "") -> list:
    if isinstance(v, dict):
        return [m for k, x in v.items() for m in moments(x, k)]
    return [m for x in v for m in moments(x, name)] if isinstance(v, list) else [v] if name in MOMENTS and v not in (None, "photon", "telnyx") else []


def attention(client, world, on):
    """The sample's situation: two orders, one refused for two reasons and the other confirmed, the record there, a word from each side."""
    on.by_area = True
    t = begin(client, world, A, OTHER_AREA)
    assert api(client, "post", f"/{t['id']}/record", json={"customer_agreed": True}).status_code == 202
    [rid] = on.records
    on.record_done(rid, result={"carrier_name": "EXAMPLE TELEPHONE CO", "associated_phone_numbers": [A, "+17245550150"],
                                "admin": {"name": "EXAMPLE BAKERY LLC", "billing_phone_number": A, "account_number": "00001234", "authorized_person_name": "PAT EXAMPLE"},
                                "address": {"administrative_area": "PA", "locality": "WASHINGTON", "postal_code": "15301", "street_address": "1 EXAMPLE STREET"}})
    day = api(client, "get", f"/{t['id']}/days").json()
    api(client, "patch", f"/{t['id']}", json={"holder": HOLDER, "scope": {"type": "partial", "rest": "keep", "new_billing_number": "+17245550150"}, "day": day[0]["from"], "note": "Moves with the phones"})
    put_paper(client, t, "letter", signed_on=signed(), name="letter.pdf")
    put_paper(client, t, "bill", signed_on=signed(15), name="bill.pdf")
    assert submit(client, t).status_code == 200
    on.port_becomes(OTHER_AREA, "foc-date-confirmed", day=next_weekday(9))
    on.port_becomes(A, "exception", [on.detail("ENTITY_NAME_MISMATCH", "The name does not match.", ("end_user.admin.entity_name",)), on.detail("INVALID_OR_MISSING_INVOICE", "No bill.", paper="invoice")])
    on.telnyx_says(on.port(A), "The old provider asks for the name exactly as on the bill.")
    api(client, "post", f"/{t['id']}/comments", json={"text": "We are asking the customer."})
    return again(client, t)


def test_a_transfer_that_needs_attention(client, world, on):
    got, want = attention(client, world, on), SAMPLES["attention"]
    same_shape(got, want, SAMPLES["draft"])
    assert set(shapes(got)) == set(shapes(want)) and keys(got) == keys(want)
    assert (got["state"], [o["state"] for o in got["orders"]].count("attention"), got["can"]) == (want["state"], 1, want["can"])
    # what the sample says about the days is how they are reckoned
    for d in (got, want):
        first = min(datetime.fromisoformat(o["confirmed"]) for o in d["orders"] if o["confirmed"])
        assert d["day"]["confirmed"] is None and datetime.fromisoformat(d["day"]["change_until"]) == first - timedelta(hours=72) and datetime.fromisoformat(d["day"]["cancel_until"]) == first - timedelta(hours=48)
        letter, bill = d["papers"]["letter"], d["papers"]["bill"]
        assert datetime.fromisoformat(letter["too_old_on"]) - datetime.fromisoformat(letter["signed_on"]) == timedelta(days=60)
        assert datetime.fromisoformat(bill["too_old_on"]) - datetime.fromisoformat(bill["signed_on"]) == timedelta(days=30)
        assert {p["ends_on"] for o in d["orders"] for p in o["problems"]} == {d["ends_on"]}
    for m in moments(got) + moments({k: SAMPLES[k] for k in ("attention", "draft", "list", "days", "customer")}):
        assert datetime.fromisoformat(m).utcoffset() == timedelta(0), m                          # every moment is in UTC and says so


def test_a_draft(client, world, on):
    got, want = begin(client, world, A), SAMPLES["draft"]
    got = again(client, got)
    same_shape(got, want, SAMPLES["attention"])
    assert keys(got) == keys(want) and got["holder"] == want["holder"] and got["scope"] == want["scope"] and got["record"] == want["record"] and got["papers"] == want["papers"]
    assert got["day"] == want["day"] and got["can"] == want["can"] and [m for m in got["missing"] if m["what"] == "holder.name"] == want["missing"][:1]
    assert got["checklist"] == [{**c, "text": c["text"].replace("0144", "0142")} for c in want["checklist"]]


def test_the_list_the_check_the_days_the_customers_view_and_me(client, world, on):
    t = attention(client, world, on)
    begin(client, world, B)
    listed = api(client, "get").json()
    same_shape(listed, SAMPLES["list"])
    assert keys(listed) == keys(SAMPLES["list"]) and [(x["code"], x["text"]) for x in listed] == [(None, None), ("ENTITY_NAME_MISMATCH", "The name does not match.")]
    assert [x["day"] for x in listed] == [None, next(o["confirmed"] for o in t["orders"] if o["confirmed"])]          # (of the part that has one)
    checked = api(client, "post", "/check", json={"numbers": ["+17245550145", "+18005550143"]}).json()
    same_shape(checked, SAMPLES["check"])
    assert keys(checked) == keys(SAMPLES["check"]) and checked[1] == SAMPLES["check"][2]
    offered = api(client, "get", f"/{t['id']}/days").json()
    same_shape(offered, SAMPLES["days"])
    mine = client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).json()
    same_shape(mine, SAMPLES["customer"])
    assert keys(mine) == keys(SAMPLES["customer"]) and sorted(x["state"] for x in mine) == ["attention", "confirmed", "draft"] and [x["day"] is None for x in mine if x["state"] == "confirmed"] == [False]
    assert client.get("/me", headers=auth("staff")).json()["features"] == SAMPLES["me_features"]


def test_the_refusals_that_carry_more_than_a_sentence(client, world, on):
    on.unportable = {"+17245550199": "No coverage"}
    r = api(client, "post", json={"tenant_id": world.a, "numbers": ["+17245550199"]})
    assert r.json()["detail"] == SAMPLES["refusals"]["not_portable"]
    t = begin(client, world, A)
    api(client, "patch", f"/{t['id']}", json={"holder": HOLDER, "scope": {"type": "full"}, "day": api(client, "get", f"/{t['id']}/days").json()[0]["from"]})
    put_paper(client, t, "letter", signed_on=signed())
    assert submit(client, t).json()["detail"] == SAMPLES["refusals"]["missing"]
    put_paper(client, t, "bill")
    submit(client, t)
    on.port_becomes(A, "foc-date-confirmed", day=utcnow() + timedelta(hours=47))
    r = api(client, "post", f"/{t['id']}/cancel?confirm=1")
    assert r.status_code == 409 and r.json()["detail"] == SAMPLES["refusals"]["too_late"] and look(client, t)["can"]["why_not_cancel"] == SAMPLES["refusals"]["too_late"]["detail"]


def test_a_transfer_that_is_over_has_the_same_shape(client, world, on):
    t = begin(client, world, A)
    with SystemSession() as s:
        s.execute(update(PortRequest).values(error=""))
        s.commit()
    got = api(client, "post", f"/{t['id']}/cancel?confirm=1").json()
    same_shape(got, SAMPLES["attention"], SAMPLES["draft"])
    assert keys(got) <= keys(SAMPLES["attention"]) | keys(SAMPLES["draft"])
