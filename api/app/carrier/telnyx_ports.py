"""Telnyx's calls for moving numbers in from another provider (docs/PORTING.md): the check, the orders, their papers, days, comments, and the old provider's record.
CRITICAL module (100% branch coverage). Names and shapes are from Telnyx's API description (read 2026-12-27) and what its sandbox answered on that day.

Each function is one thing asked, through the same client as every other call (app/carrier/telnyx.py: a POST or a PATCH is never repeated by it). What PhotonVox does
with the answers, and what it does after one that was lost, is app/carrier/ports.py's.

What the answers taught, and the code holds to:
  - **An order names its numbers without the plus** ("17245550142"); the rest of Telnyx's API, and PhotonVox, write them with it (`e164`).
  - **A PATCH replaces a whole group**: `end_user`, `documents` or `phone_number_configuration` with one field in it empties the group's other fields, though the
    description says that what is left out stays. So `change` is only ever given whole groups.
  - **An answer is believed only when it is about ours**: the sandbox answers for an order it doesn't have with somebody else's, so orders are read by the
    `customer_reference` PhotonVox gave them, and one that carries another is dropped.
  - `required_document` can be the word "null"."""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from app.carrier.telnyx import NOT_ANSWERING, PAGE, TelnyxClient, TelnyxError, quotable

UPLOAD_TIMEOUT_S = 60.0
# Telnyx's word for an order -> PhotonVox's (docs/PORTING.md, "States"). One that isn't here needs somebody to look: `attention`.
STATUSES: Dict[str, str] = {
    "draft": "draft", "in-process": "waiting", "submitted": "waiting", "exception": "attention", "foc-date-confirmed": "confirmed",
    "activation-in-progress": "moving", "ported": "done", "cancelled": "canceled", "cancel-pending": "canceling",
}
# Only while the order says so is its `foc_datetime_actual` a day that somebody promised.
CONFIRMED_WHILE = frozenset({"foc-date-confirmed", "activation-in-progress", "ported", "cancel-pending"})
CODES = frozenset("""
ACCOUNT_NUMBER_MISMATCH ACCOUNT_NUMBER_MISMATCH_OR_MISSING ACCOUNT_NUMBER_REQUIRED ALL_DATA_MISMATCH AUTH_PERSON_MISMATCH BTN_ATN_MISMATCH DOCUMENT_BLOCKED
ENTITY_NAME_MISMATCH FOC_EXPIRED FOC_REJECTED INCORRECT_LOA_TEMPLATE INCORRECT_LOSING_COMMUNICATION_PROVIDER INCORRECT_PORT_TYPE INVALID_OR_MISSING_INVOICE
INVALID_OR_MISSING_LOA INVALID_SIGNATURE_ON_THE_LOA J2_PASSCODE_PIN_INVALID LOA_ILLEGIBLE LOCATION_MISMATCH LOSING_CARRIER_OUTAGE LSR_PENDING MAIN_BTN_PORTING
MISSING_MANDATORY_REQUIREMENT MISSING_NUMBER_DETAILS NUMBER_HAS_ASSOCIATED_SERVICES ORDER_REFLOW OSP_IRRESPONSIVE OTHER PASSCODE_PIN_INVALID
PHONE_NUMBER_HAS_SPECIAL_FEATURE PHONE_NUMBER_MISMATCH PHONE_NUMBER_NOT_PORTABLE PORTING_ORDER_SPLIT_REQUIRED PORT_TYPE_INCORRECT POSTAL_CODE_MISMATCH
RATE_CENTER_NOT_PORTABLE RESELLER_INVALID STRANDED_SERVICES_NEED_NEW_BTN SV_CONFLICT SV_UNKNOWN_FAILURE TNS_ON_MULTIPLE_ACCOUNTS TN_BUILD_CONFLICT TN_DISCONNECTED
UNAUTHORIZED_PERSON_SIGNATURE
""".split())
# Telnyx's path of a field to correct (`remediation.fields`) -> our name of it, the longest that fits. The whole `end_user` has none: the sentence alone.
FIELDS: Tuple[Tuple[str, str], ...] = (
    ("end_user.admin.entity_name", "holder.name"), ("end_user.admin.auth_person_name", "holder.signer"), ("end_user.admin.billing_phone_number", "holder.billing_number"),
    ("end_user.admin.account_number", "holder.account_number"), ("end_user.admin.pin_passcode", "holder.pin"), ("end_user.location", "holder.address"),
    ("misc", "scope"), ("activation_settings.foc_datetime_requested", "day"),
)
PAPERS = {"loa": "letter", "invoice": "bill"}


@dataclass(frozen=True)
class Seen:
    """An order as Telnyx shows it."""
    ref: str
    status: str                                 # Telnyx's own word
    problems: Tuple[Dict[str, Any], ...]        # {code, text, fixes: [our field names], paper: letter | bill | None}
    numbers: Tuple[str, ...]
    wished: Optional[datetime]
    confirmed: Optional[datetime]               # None unless the status says that the day is confirmed
    support_key: str
    letter_ref: str
    bill_ref: str


@dataclass(frozen=True)
class Record:
    """What Telnyx has of the old provider's record. `repr` shows nothing of it: it holds a name, an address and an account number."""
    ref: str
    status: str                                 # pending | completed | failed
    detail: str
    found: Optional[Dict[str, Any]]             # {provider, numbers, name, signer, billing_number, account_number, address}

    def __repr__(self) -> str:
        return f"Record({self.status})"


def e164(raw: Any) -> str:
    """A number as Telnyx writes it, with or without its plus, in our form; "" for anything that isn't one of ten digits with or without the 1."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return "+1" + digits[-10:] if len(digits) == 10 or (len(digits) == 11 and digits[0] == "1") else ""


def moment(raw: Any) -> Optional[datetime]:
    """Telnyx's date and time (UTC), or None."""
    try:
        t = datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def _dict(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _items(v: Any) -> List[Dict[str, Any]]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _text(v: Any) -> str:
    return str(v or "").strip()


def _fix(path: str) -> Optional[str]:
    return next((ours for theirs, ours in FIELDS if path == theirs or path.startswith(theirs + ".")), None)


def problem(c: TelnyxClient, detail: Mapping[str, Any]) -> Dict[str, Any]:
    """One of an order's details: Telnyx's code and sentence, and what to correct. A code or a field nobody knows is kept as it came, never dropped."""
    remedy = _dict(detail.get("remediation"))
    code = _text(detail.get("code"))[:60] or "UNKNOWN"
    fields = remedy.get("fields") if isinstance(remedy.get("fields"), list) else []
    fixes = [f for f in (_fix(str(p)) for p in fields) if f]
    return {"code": code, "text": quotable(c.without(_text(detail.get("description")))) or code, "fixes": list(dict.fromkeys(fixes)),
            "paper": PAPERS.get(str(remedy.get("required_document")))}


def _order(c: TelnyxClient, d: Mapping[str, Any]) -> Seen:
    status, days, papers = _dict(d.get("status")), _dict(d.get("activation_settings")), _dict(d.get("documents"))
    word = _text(status.get("value"))[:40] or "unknown"
    return Seen(_text(d.get("id")), word, tuple(problem(c, x) for x in _items(status.get("details"))),
                tuple(n for n in (e164(x.get("phone_number")) for x in _items(d.get("phone_numbers"))) if n),
                moment(days.get("foc_datetime_requested")), moment(days.get("foc_datetime_actual")) if word in CONFIRMED_WHILE else None,
                _text(d.get("support_key"))[:60], _text(papers.get("loa"))[:40], _text(papers.get("invoice"))[:40])


def _ours(c: TelnyxClient, answer: Any, reference: str) -> List[Seen]:
    """The orders in an answer that carry our reference. An answer that is no list says nothing: that is "not answering", never "there are none"."""
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, list):
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return [_order(c, d) for d in _items(data) if d.get("customer_reference") == reference and d.get("id")]


# ---- the check and the orders ----

def portable(c: TelnyxClient, numbers: Sequence[str]) -> Dict[str, Tuple[bool, str]]:
    """Whether Telnyx could move each number, with its reason when not. (A POST that changes nothing.) A number it says nothing of isn't in the answer."""
    _status, answer = c.request("POST", "/portability_checks", body={"phone_numbers": list(numbers)})
    out = {}
    for d in _items(_dict(answer).get("data")):
        out[e164(d.get("phone_number"))] = (d.get("portable") is True, quotable(_text(d.get("not_portable_reason"))))
    return out


def create(c: TelnyxClient, numbers: Sequence[str], reference: str) -> List[Seen]:
    """A draft at Telnyx for these numbers: one order or several (by old provider and area). Costs nothing and moves nothing until it is sent (`confirm`)."""
    _status, answer = c.request("POST", "/porting_orders", body={"phone_numbers": list(numbers), "customer_reference": reference})
    made = _ours(c, answer, reference)
    if not made:                                # a 2xx without an order of ours: whether there is one is for `orders` to say
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return made


def orders(c: TelnyxClient, reference: str) -> List[Seen]:
    """Every order with this reference: how an answer that was lost is found again, and one that Telnyx split later."""
    out: List[Seen] = []
    page = 1
    while True:
        _status, answer = c.request("GET", "/porting_orders", {"filter[customer_reference]": reference, "include_phone_numbers": "true",
                                                               "page[size]": str(PAGE), "page[number]": str(page)})
        out += _ours(c, answer, reference)
        if page >= int(_dict(answer.get("meta")).get("total_pages") or 1):
            return out
        page += 1


def order(c: TelnyxClient, ref: str, reference: str) -> Optional[Seen]:
    """One order by its id, when the list left it out; None when Telnyx has none, or answers with one that isn't ours."""
    status, answer = c.request("GET", f"/porting_orders/{ref}", {"include_phone_numbers": "true"}, allow=(404,))
    d = _dict(_dict(answer).get("data"))
    if status != 404 and not d.get("id"):
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return _order(c, d) if status != 404 and d["id"] == ref and d.get("customer_reference") == reference else None


def change(c: TelnyxClient, ref: str, body: Mapping[str, Any]) -> Optional[Seen]:
    """Edit an order. Every group in `body` must be whole: Telnyx empties what a group leaves out. The order as it is afterward, when the answer is about it."""
    _status, answer = c.request("PATCH", f"/porting_orders/{ref}", body=dict(body))
    d = _dict(_dict(answer).get("data"))
    return _order(c, d) if d.get("id") == ref else None


def confirm(c: TelnyxClient, ref: str) -> None:
    """Send it: from here the old provider is asked to let the numbers go."""
    c.request("POST", f"/porting_orders/{ref}/actions/confirm")


def cancel(c: TelnyxClient, ref: str) -> None:
    c.request("POST", f"/porting_orders/{ref}/actions/cancel")


def delete(c: TelnyxClient, ref: str) -> None:
    """A draft, gone. One Telnyx no longer has counts as gone."""
    c.request("DELETE", f"/porting_orders/{ref}", allow=(404,))


def windows(c: TelnyxClient, ref: str) -> List[Tuple[datetime, datetime]]:
    """The times Telnyx offers for the move."""
    _status, answer = c.request("GET", f"/porting_orders/{ref}/allowed_foc_windows")
    found = [(moment(d.get("started_at")), moment(d.get("ended_at"))) for d in _items(_dict(answer).get("data"))]
    return sorted((a, b) for a, b in found if a is not None and b is not None and a < b)


def wants(c: TelnyxClient, ref: str) -> List[str]:
    """What Telnyx still misses before an order can be sent, by its own names for it."""
    _status, answer = c.request("GET", f"/porting_orders/{ref}/requirements", {"page[size]": str(PAGE)})
    return [quotable(_text(_dict(d.get("requirement_type")).get("name"))) or "something it doesn't name" for d in _items(_dict(answer).get("data")) if d.get("missing") is True]


# ---- papers and comments ----

def letter(c: TelnyxClient, ref: str) -> bytes:
    """The letter of authorization for this order, filled in with what the order holds."""
    _status, pdf = c.request("GET", f"/porting_orders/{ref}/loa_template", accept="application/pdf")
    if not isinstance(pdf, bytes) or not pdf.startswith(b"%PDF"):
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return pdf


def upload(c: TelnyxClient, content: bytes, filename: str, reference: str) -> str:
    """A file at Telnyx. It deletes one that isn't linked to an order within 30 minutes, so the link follows at once (app/carrier/ports.py)."""
    _status, answer = c.request("POST", "/documents", body={"file": base64.b64encode(content).decode(), "filename": filename, "customer_reference": reference},
                                timeout_s=UPLOAD_TIMEOUT_S)
    ref = _text(_dict(_dict(answer).get("data")).get("id"))
    if not ref:
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return ref


def comments(c: TelnyxClient, ref: str) -> List[Dict[str, str]]:
    """The conversation with Telnyx's porting team on an order: {at, from: photon | telnyx, text}."""
    _status, answer = c.request("GET", f"/porting_orders/{ref}/comments", {"page[size]": str(PAGE)})
    return [{"at": at.isoformat() if (at := moment(d.get("created_at"))) is not None else "", "from": "photon" if d.get("user_type") == "user" else "telnyx", "text": c.without(_text(d.get("body")))}
            for d in _items(_dict(answer).get("data"))]


def comment(c: TelnyxClient, ref: str, text: str) -> None:
    c.request("POST", f"/porting_orders/{ref}/comments", body={"body": text})


# ---- the old provider's record ----

def _record(c: TelnyxClient, d: Mapping[str, Any]) -> Record:
    result, status = _dict(d.get("result")), _text(d.get("status"))
    admin, address = _dict(result.get("admin")), _dict(result.get("address"))
    others = result.get("associated_phone_numbers")
    found = {"provider": _text(result.get("carrier_name")), "numbers": [n for n in map(e164, others if isinstance(others, list) else []) if n],
             "name": _text(admin.get("name")), "signer": _text(admin.get("authorized_person_name")), "billing_number": e164(admin.get("billing_phone_number")),
             "account_number": _text(admin.get("account_number")),
             "address": {"street": _text(address.get("street_address")), "unit": "", "city": _text(address.get("locality")), "state": _text(address.get("administrative_area")).upper(),
                         "zip": _text(address.get("postal_code"))}} if status == "completed" and result else None
    return Record(_text(d.get("id")), status, quotable(c.without(_text(d.get("error_message")))), found)


def coverage(c: TelnyxClient, number: str) -> Tuple[bool, str, List[str]]:
    """Whether the number's old provider can be asked for its record, why not, and what it wants to know first (Telnyx's names)."""
    _status, answer = c.request("POST", "/porting/customer_service_records/phone_number_coverages", body={"phone_numbers": [number]})
    for d in _items(_dict(answer).get("data")):
        if e164(d.get("phone_number")) == number:
            needs = d.get("additional_data_required")
            return d.get("has_csr_coverage") is True, quotable(_text(d.get("reason"))), [str(x) for x in needs] if isinstance(needs, list) else []
    return False, "", []


def ask_record(c: TelnyxClient, number: str, extra: Mapping[str, str]) -> Record:
    _status, answer = c.request("POST", "/porting/customer_service_records", body={"phone_number": number, **({"additional_data": dict(extra)} if extra else {})})
    r = _record(c, _dict(_dict(answer).get("data")))
    if not r.ref:
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
    return r


def record(c: TelnyxClient, ref: str) -> Record:
    _status, answer = c.request("GET", f"/porting/customer_service_records/{ref}")
    return _record(c, _dict(_dict(answer).get("data")))


def find_record(c: TelnyxClient, number: str, since: datetime) -> Optional[Record]:
    """The newest record asked for this number since then: how an answer that was lost is found again."""
    _status, answer = c.request("GET", "/porting/customer_service_records", {"filter[phone_number][eq]": number, "sort[value]": "-created_at"})
    for d in _items(_dict(answer).get("data")):
        at = moment(d.get("created_at"))
        if e164(d.get("phone_number")) == number and at is not None and at >= since:
            return _record(c, d)
    return None
