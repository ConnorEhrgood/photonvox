"""PhotonVox's Telnyx client (API v2, https://api.telnyx.com/v2; docs/TELNYX.md): the few calls PhotonVox needs to order a number, give it back and
register its 911 address, and to read the account's balance. CRITICAL module (100% branch coverage, the transport apart).

The transport is a function, so the tests and the fake Telnyx (tests/fake_telnyx.py) plug in without a network (the shape of app/gdms/client.py).
Rules that hold for every call:
  - The key is taken by the app only from `carrier_connection.api_key_sealed` (app/carrier/service.py `make_client`). It travels in one header, is held in
    an attribute `repr()` never shows, and is in no message, log line or audit row: a Telnyx failure reaches a person as one of the sentences of `plain`.
  - Only a GET or a DELETE is tried again, and only after a network error, a 429 or a 5xx (0.5 s, then 1.5 s). A POST or a PATCH is never repeated by
    this client: a second order or a second address is money or a record. What a caller does after one that may have been sent is its own decision.
  - A 4xx other than 429 is Telnyx's answer, never retried. Only a 401 (or Telnyx's code 10009) says the KEY is refused; a 403 is an ordinary refusal
    of that one call (a permission the key lacks), with Telnyx's title.
Money is a string as Telnyx sends it and becomes whole cents through `Decimal` (`cents`), never a float.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

logging.getLogger("httpx").setLevel(logging.WARNING)       # their INFO lines print the URL
logging.getLogger("httpcore").setLevel(logging.WARNING)

BASE = "https://api.telnyx.com/v2"
PAGE = 100
# (method, url, query, body bytes or None, timeout s, headers) -> (HTTP status, parsed JSON or None). The headers carry the key.
Transport = Callable[[str, str, Mapping[str, str], Optional[bytes], float, Mapping[str, str]], Tuple[int, Any]]

REFUSED_KEY = "Telnyx refused PhotonVox's key. Photon has been told."
NOT_ANSWERING = "Telnyx is not answering right now. Try again in a minute."
NOT_THERE = "Telnyx does not have that."
BY_HAND = "Telnyx could not check this address for 911 by itself. It must be validated by hand: ask Telnyx support."
LOCKED = "Telnyx will not let this number go (deletion lock). Unlock it in Telnyx first."
OUT_OF_TIME = "The pass ran out of time before Telnyx was asked."
DETAIL_MAX = 200
_LONG_WORD = re.compile(r"\S{24,}")                       # a key, an id, a link: never quoted
_DIGITS = re.compile(r"\+?\d[\d\s().-]{5,}\d")             # a phone number or any long number: never quoted
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class TelnyxError(Exception):
    """A Telnyx call that did not give what was asked. `message` is a plain sentence, safe to show staff and to store; `transient` says whether
    trying again later may pass (the network, a rate limit, Telnyx's own errors)."""

    def __init__(self, status: Optional[int], code: Optional[str], message: str, transient: bool = False) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.transient = status, code, message, transient

    @property
    def key_refused(self) -> bool:
        return self.message == REFUSED_KEY

    @property
    def out_of_time(self) -> bool:
        """A call not made because the caller's deadline had passed (the worker's sweep): nothing was sent."""
        return self.message == OUT_OF_TIME


def shortened(text: str, most: int) -> str:
    """A sentence of at most this many characters: cut between two words, and with "…" where it was cut."""
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0][:most - 1].rstrip(" ,;:") + "…"


def quotable(detail: str) -> str:
    """Telnyx's own sentence (an error's `detail`) as it may be shown: one line, long words and long numbers taken out (a key, an id, a phone
    number), cut to DETAIL_MAX. Empty when nothing readable is left."""
    text = _DIGITS.sub(" ", _LONG_WORD.sub(" ", _CONTROL.sub(" ", detail)))
    text = shortened(" ".join(text.split()), DETAIL_MAX)
    return text if any(c.isalpha() for c in text) else ""


def plain(status: Optional[int], code: Optional[str], title: str = "", detail: str = "") -> Tuple[str, bool]:
    """The sentence for staff and whether to try again later: from Telnyx's HTTP status, its error code and its error's detail (its own sentence,
    when it has one) or title (never its body)."""
    if status == 401 or code == "10009":              # only these say the KEY is refused: a 403 is Telnyx's answer about this one call
        return REFUSED_KEY, False
    if code == "85009":
        return BY_HAND, False
    if status == 404:
        return NOT_THERE, False
    if status is None or status == 429 or status >= 500:
        return NOT_ANSWERING, True
    return f"Telnyx refused it: {quotable(detail) or title.strip()[:160] or 'no reason given'}", False


def httpx_transport(method: str, url: str, query: Mapping[str, str], body: Optional[bytes], timeout: float,
                    headers: Mapping[str, str]) -> Tuple[int, Any]:  # pragma: no cover - the network
    import httpx
    try:
        r = httpx.request(method, url, params=dict(query), content=body, headers=dict(headers), timeout=timeout)
    except httpx.HTTPError:
        raise TelnyxError(None, None, NOT_ANSWERING, transient=True) from None
    if r.headers.get("content-type", "").startswith("application/pdf"):
        return r.status_code, r.content                  # the letter of a transfer (app/carrier/telnyx_ports.py): the one answer that isn't JSON
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


def cents(value: Any) -> int:
    """A price as Telnyx writes it ("1.00", "0.995") in whole cents, halves up. Raises ValueError for anything that is not a plain amount."""
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("not an amount") from None
    if not d.is_finite() or d < 0:
        raise ValueError("not an amount")
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Balance:
    balance: str
    available_credit: str
    currency: str

    def as_dict(self) -> Dict[str, str]:
        return {"balance": self.balance, "available_credit": self.available_credit, "currency": self.currency}


@dataclass(frozen=True)
class Resource:
    id: str
    name: str


@dataclass(frozen=True)
class Address:
    """A US street address as PhotonVox keeps it (EmergencyLocation.address): street, unit, city, state, zip."""
    street: str
    unit: str
    city: str
    state: str
    zip: str


@dataclass(frozen=True)
class AddressCheck:
    valid: bool
    suggested: Optional[Address]
    message: str


@dataclass(frozen=True)
class EmergencyState:
    enabled: bool
    address_id: str
    status: str          # disabled | provisioning | active | deprovisioning | provisioning-failed | unknown (Telnyx did not say: never read as a state)


@dataclass(frozen=True)
class AvailableNumber:
    number: str
    type: str
    city: str
    state: str
    monthly_cents: int
    upfront_cents: int
    currency: str
    features: Tuple[str, ...]
    e911_capable: Optional[bool]       # None: Telnyx does not say (VERIFY: whether `features` lists "emergency")


@dataclass(frozen=True)
class AccountNumber:
    id: str
    number: str
    status: str
    connection_id: str
    emergency: EmergencyState


@dataclass(frozen=True)
class Order:
    id: str
    status: str          # pending | success | failure


@dataclass(frozen=True)
class NumberQuery:
    state: str = ""
    area_code: str = ""
    city: str = ""
    type: str = "local"
    limit: int = 20


def is_registered(state: EmergencyState, address_id: str) -> bool:
    """What "registered for 911" means: Telnyx says emergency is on, its own status is active, and the address on the number is exactly the address
    record PhotonVox made. Nothing less counts (Telnyx's guide: confirm active before relying on it)."""
    return state.enabled and state.status == "active" and state.address_id == address_id


def parse_emergency(data: Mapping[str, Any]) -> EmergencyState:
    """The emergency settings of a number, from a voice-settings object (`emergency` inside it) or from a flat phone-number object. A missing
    `emergency_status` is `unknown`, never a guess: the caller reads the number another way, or leaves what it knows as it was."""
    em = data.get("emergency")
    src = em if isinstance(em, dict) else data
    enabled = bool(src.get("emergency_enabled"))
    return EmergencyState(enabled, str(src.get("emergency_address_id") or ""), str(src.get("emergency_status") or "unknown"))


def _address_out(a: Mapping[str, Any]) -> Address:
    return Address(str(a.get("street_address") or ""), str(a.get("extended_address") or ""), str(a.get("locality") or ""),
                   str(a.get("administrative_area") or ""), str(a.get("postal_code") or ""))


def _region(info: Any, kinds: Tuple[str, ...]) -> str:
    for r in info if isinstance(info, list) else []:
        if isinstance(r, dict) and r.get("region_type") in kinds and r.get("region_name"):
            return str(r["region_name"])
    return ""


def _available(item: Mapping[str, Any]) -> Optional[AvailableNumber]:
    """One search result; None when Telnyx gave no price (a number PhotonVox could not quote is not offered)."""
    cost = item.get("cost_information") or {}
    try:
        monthly, upfront = cents(cost.get("monthly_cost")), cents(cost.get("upfront_cost"))
    except ValueError:
        return None
    features = tuple(str(f.get("name") if isinstance(f, dict) else f) for f in item.get("features") or [])
    info = item.get("region_information")
    return AvailableNumber(str(item.get("phone_number") or ""), str(item.get("phone_number_type") or "local"),
                           _region(info, ("rate_center", "location", "city")), _region(info, ("state", "administrative_area")),
                           monthly, upfront, str(cost.get("currency") or "USD"), features, True if "emergency" in features else None)


class TelnyxClient:
    def __init__(self, api_key: str, transport: Optional[Transport] = None, sleep: Callable[[float], None] = time.sleep, retries: int = 2,
                 timeout_s: float = 15.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._key = api_key
        # No call starts after `deadline` (on `clock`'s scale; the worker's sweep sets it): the call is not made and raises `OUT_OF_TIME`.
        self.clock = clock
        self.deadline: Optional[float] = None
        # What a caller has sent to Telnyx and nobody may read back (a customer's account number and PIN: app/carrier/ports.py), taken out of whatever Telnyx says.
        self.hidden: Tuple[str, ...] = ()
        # Looked up when the client is made, not when this module is read, so the test suite can replace the network function with one that fails.
        self.transport = transport if transport is not None else httpx_transport
        self.sleep, self.retries, self.timeout_s = sleep, retries, timeout_s

    def __repr__(self) -> str:
        return "TelnyxClient(<key hidden>)"

    def without(self, text: str) -> str:
        """Telnyx's words without what is `hidden`. Before anything else is done with them: half a number is a clue too."""
        for secret in filter(None, self.hidden):
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])", "…", text)
        return text

    # ---- one call ----

    def _error(self, status: Optional[int], data: Any) -> TelnyxError:
        first = ((data or {}).get("errors") or [{}])[0] if isinstance(data, dict) else {}
        first = first if isinstance(first, dict) else {}
        code = str(first["code"]) if first.get("code") is not None else None
        detail = self.without(str(first.get("detail") or ""))
        message, transient = plain(status, code, self.without(str(first.get("title") or "")), detail.replace(self._key, " ") if self._key else detail)
        return TelnyxError(status, code, message.replace(self._key, "…") if self._key else message, transient)

    def request(self, method: str, path: str, query: Optional[Mapping[str, str]] = None, body: Optional[Any] = None,
                allow: Tuple[int, ...] = (), accept: str = "application/json", timeout_s: Optional[float] = None) -> Tuple[int, Any]:
        """One call. Returns (status, JSON) for a 2xx and for the statuses in `allow`; anything else raises TelnyxError."""
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self._key}", "Accept": accept, "Content-Type": "application/json"}
        tries = self.retries + 1 if method in ("GET", "DELETE") else 1
        wait = 0.5
        for attempt in range(tries):
            if self.deadline is not None and self.clock() > self.deadline:
                raise TelnyxError(None, None, OUT_OF_TIME)
            try:
                status, data = self.transport(method, BASE + path, dict(query or {}), raw, timeout_s or self.timeout_s, headers)
                if status < 400 or status in allow:
                    return status, data
                err = self._error(status, data)
            except TelnyxError as e:        # the network (raised by the transport)
                err = e
            if not err.transient or attempt == tries - 1:
                raise err
            self.sleep(wait)
            wait *= 3
        raise AssertionError("unreachable")  # pragma: no cover

    def _data(self, method: str, path: str, query: Optional[Mapping[str, str]] = None, body: Optional[Any] = None) -> Dict[str, Any]:
        """The `data` object of a successful answer ({} when there is none)."""
        _status, data = self.request(method, path, query, body)
        d = data.get("data") if isinstance(data, dict) else None
        return d if isinstance(d, dict) else {}

    def _list(self, path: str, query: Mapping[str, str]) -> List[Dict[str, Any]]:
        _status, data = self.request("GET", path, query)
        d = data.get("data") if isinstance(data, dict) else None
        return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []

    # ---- the account ----

    def balance(self) -> Balance:
        d = self._data("GET", "/balance")
        return Balance(str(d.get("balance", "")), str(d.get("available_credit", "")), str(d.get("currency", "USD")))

    def _find_by_name(self, path: str, field: str, name: str) -> Optional[Resource]:
        page = 1
        while True:
            _status, data = self.request("GET", path, {"page[size]": str(PAGE), "page[number]": str(page)})
            data = data if isinstance(data, dict) else {}
            for item in data.get("data") or []:
                if isinstance(item, dict) and item.get(field) == name:
                    return Resource(str(item["id"]), name)
            if page >= int((data.get("meta") or {}).get("total_pages") or 1):
                return None
            page += 1

    def find_connection(self, name: str) -> Optional[Resource]:
        return self._find_by_name("/ip_connections", "connection_name", name)

    def find_profile(self, name: str) -> Optional[Resource]:
        return self._find_by_name("/outbound_voice_profiles", "name", name)

    # ---- numbers ----

    def search(self, q: NumberQuery) -> List[AvailableNumber]:
        query = {"filter[country_code]": "US", "filter[phone_number_type]": "toll_free" if q.type == "toll_free" else "local",
                 "filter[features][]": "voice", "filter[limit]": str(max(1, min(50, q.limit))), "filter[best_effort]": "false"}
        for key, value in (("administrative_area", q.state), ("national_destination_code", q.area_code), ("locality", q.city)):
            if value:
                query[f"filter[{key}]"] = value
        return [n for n in map(_available, self._list("/available_phone_numbers", query)) if n is not None]

    def available(self, number: str) -> Optional[AvailableNumber]:
        """The number as Telnyx would sell it now (its price), or None when it is not for sale."""
        for item in self._list("/available_phone_numbers", {"filter[phone_number][contains]": number[2:], "filter[country_code]": "US",
                                                           "filter[limit]": "5"}):
            if item.get("phone_number") == number:
                return _available(item)
        return None

    def find_number(self, number: str) -> Optional[AccountNumber]:
        """The number on the account, or None when Telnyx answers with an empty list. An answer that is not a list at all (an empty or malformed 200) is
        not "gone": it raises the transient `not answering`, so nobody concludes from it that the number left the account."""
        _status, data = self.request("GET", "/phone_numbers", {"filter[phone_number]": number})
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise TelnyxError(200, None, NOT_ANSWERING, transient=True)
        for item in (x for x in items if isinstance(x, dict)):
            if item.get("phone_number") == number:
                return AccountNumber(str(item["id"]), number, str(item.get("status") or ""), str(item.get("connection_id") or ""), parse_emergency(item))
        return None

    def order(self, number: str, connection_id: str, reference: str) -> Order:
        d = self._data("POST", "/number_orders", body={"phone_numbers": [{"phone_number": number}], "connection_id": connection_id,
                                                       "customer_reference": reference})
        return Order(str(d.get("id") or ""), str(d.get("status") or "pending"))

    def get_order(self, order_id: str) -> Order:
        d = self._data("GET", f"/number_orders/{order_id}")
        return Order(order_id, str(d.get("status") or "pending"))

    def set_connection(self, provider_ref: str, connection_id: str) -> None:
        self._data("PATCH", f"/phone_numbers/{provider_ref}", body={"connection_id": connection_id})

    def release(self, provider_ref: str) -> None:
        """The number given back to Telnyx. One Telnyx no longer has counts as given back."""
        try:
            status, data = self.request("DELETE", f"/phone_numbers/{provider_ref}")
        except TelnyxError as e:
            if e.status == 404:
                return
            if e.status == 422:
                raise TelnyxError(422, e.code, LOCKED) from None
            raise
        d = data.get("data") if isinstance(data, dict) else None
        if isinstance(d, dict) and d.get("deletion_lock_enabled"):
            raise TelnyxError(status, None, LOCKED)

    # ---- 911 ----

    def validate_address(self, a: Address) -> AddressCheck:
        """Whether Telnyx can use the address for 911. An address it finds invalid is an answer, not an error: with its suggestion when it has one."""
        status, data = self.request("POST", "/addresses/actions/validate", body=_address_in(a), allow=(422,))
        d = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else {}
        if status == 200 and d.get("result") == "valid":
            return AddressCheck(True, None, "")
        errors = (d.get("errors") or (data.get("errors") if isinstance(data, dict) else None) or [{}])
        first = errors[0] if isinstance(errors[0], dict) else {}
        suggested = d.get("suggested")
        message = str(first.get("detail") or first.get("title") or "").strip()[:200]
        return AddressCheck(False, _address_out(suggested) if isinstance(suggested, dict) and suggested else None, message)

    def create_address(self, a: Address, business_name: str, reference: str) -> str:
        """An address record (immutable at Telnyx: a changed address is a new record). Telnyx marks the three names required, so all are sent."""
        d = self._data("POST", "/addresses", body={"first_name": "PhotonVox", "last_name": "Emergency", "business_name": business_name or "PhotonVox",
                                                   **_address_in(a), "customer_reference": reference, "address_book": True, "validate_address": True})
        if not d.get("id"):
            raise TelnyxError(None, None, "Telnyx did not make the address record.")
        return str(d["id"])

    def enable_emergency(self, provider_ref: str, address_id: str, enabled: bool = True) -> EmergencyState:
        """Emergency service on or off, with the address record either way (Telnyx's schema requires both fields). 200 answers at once, 202
        asynchronously; both carry the number's settings."""
        body: Dict[str, Any] = {"emergency_enabled": enabled, "emergency_address_id": address_id}
        d = self._data("POST", f"/phone_numbers/{provider_ref}/actions/enable_emergency", body=body)
        if not d:
            return EmergencyState(enabled, address_id if enabled else "", "provisioning" if enabled else "disabled")
        return parse_emergency(d)

    def emergency_state(self, provider_ref: str) -> EmergencyState:
        """The read-back: the number's voice settings as Telnyx has them now. When they carry no status (or nothing), the number's own record is read
        instead; if that has none either, the state is `unknown`."""
        state = parse_emergency(self._data("GET", f"/phone_numbers/{provider_ref}/voice"))
        if state.status != "unknown":
            return state
        return parse_emergency(self._data("GET", f"/phone_numbers/{provider_ref}"))


def _address_in(a: Address) -> Dict[str, str]:
    return {"street_address": a.street, "extended_address": a.unit, "locality": a.city, "administrative_area": a.state, "postal_code": a.zip,
            "country_code": "US"}
