"""A stand-in for Telnyx's API v2, as the calls PhotonVox makes need it (app/carrier/telnyx.py; docs/TELNYX.md): the balance, the connection and the
outbound voice profile found by name, the number search with prices, orders (pending, then success or failure), the numbers on the account (with their
emergency settings), address validation and records, `enable_emergency` (at once, 200, or asynchronously, 202, then active after some reads), the
voice-settings read-back, a number's connection changed, and a number given back.

It is a transport (the shape of app/gdms/client.py's): no sockets. The key is checked on every call (a wrong one is Telnyx's 401 with code 10009) and is
NEVER in `calls`, so a test can search everything the fake saw for the key. `writes` are the calls that are not GETs: a test that must prove "no
second order" counts the POSTs to /number_orders. `fail_next` makes the next call matching "METHOD /path" (or "METHOD /prefix*") fail as Telnyx would (a status and an error
code), or as the network would (status None); `applied=True` does the work first and then loses the answer (the order was placed, the reply was not
seen). Moving numbers in (docs/PORTING.md) follows Telnyx's API description and what its sandbox answered on 2026-12-27: numbers in an order without the plus, a PATCH that replaces whole
groups, a second order for the same reference when it is asked twice. Not production code. Shapes follow the docs read on 2026-12-21; the ones marked VERIFY there (the `voice` read-back, `features`) are what the
lead checks once against the real API."""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from app.carrier.telnyx import NOT_ANSWERING, TelnyxClient, TelnyxError

DEFAULT_KEY = "KEY0123456789ABCDEF_fake0123456789ABCDEF"
CONNECTION_NAME, CONNECTION_ID = "photonvox-live-a", "3119451161250235727"
PROFILE_NAME, PROFILE_ID = "photonvox-live-a", "3119451117939852620"


HOLDER = ("entity_name", "auth_person_name", "billing_phone_number", "account_number", "pin_passcode", "tax_identifier", "business_identifier")
PLACE = ("street_address", "extended_address", "locality", "administrative_area", "postal_code", "country_code")
PORT_GROUPS = {"documents": ("loa", "invoice"), "misc": ("type", "remaining_numbers_action", "new_billing_phone_number"),
               "phone_number_configuration": ("billing_group_id", "connection_id", "emergency_address_id", "messaging_profile_id")}


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def next_weekday(days: int, hour: int = 15, now: Optional[datetime] = None) -> datetime:
    """A Monday to Friday, that many days from now or a little later, at this hour in UTC (the morning in Pennsylvania)."""
    t = ((now or datetime.now(timezone.utc)) + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
    while t.weekday() > 4:
        t += timedelta(days=1)
    return t


def _regions(city: str, state: str) -> List[Dict[str, str]]:
    return [{"region_type": "rate_center", "region_name": city}, {"region_type": "state", "region_name": state}, {"region_type": "country_code", "region_name": "US"}]


class FakeTelnyx:
    def __init__(self, key: str = DEFAULT_KEY) -> None:
        self.key = key
        self.balance = {"balance": "50.00", "available_credit": "50.00", "currency": "USD"}
        self.connections = [{"id": CONNECTION_ID, "connection_name": CONNECTION_NAME}, {"id": "1111", "connection_name": "another"}]
        self.profiles = [{"id": PROFILE_ID, "name": PROFILE_NAME}]
        self.numbers: Dict[str, Dict[str, Any]] = {}          # +E.164 -> the number on the account
        self.catalog: Dict[str, Dict[str, Any]] = {}          # +E.164 -> what is for sale
        self.orders: Dict[str, Dict[str, Any]] = {}
        self.addresses: Dict[str, Dict[str, Any]] = {}
        self.calls: List[Dict[str, Any]] = []
        self.failures: List[Dict[str, Any]] = []
        self.order_pending_reads = 0          # reads of an order that still say pending
        self.order_outcome = "success"        # or "failure"
        self.instant_orders = False           # an order puts the number on the account at once (the answer to the POST may still be lost)
        self.async_emergency = False          # enable_emergency answers 202 / provisioning ...
        self.emergency_reads_until_active = 2     # ... and the number turns active after this many reads of it
        self.emergency_outcome = "active"     # or "provisioning-failed": what a provisioning ends as
        self.voice_without_status = False     # the voice read-back carries no emergency_status (the number's own record still does)
        self.flat_voice = False               # the voice read-back as a flat object instead of {"emergency": {...}}
        self.invalid_addresses: Dict[str, Dict[str, Any]] = {}     # street -> {"suggested": {...}} or {"errors": [...]}
        self.deletion_locked: set = set()
        self.features: Tuple[str, ...] = ("voice", "sms")
        self.hooks: Dict[str, Callable[[], None]] = {}      # "METHOD /path" -> what happens on Telnyx's side just before that call is answered (a race)
        self._ids = 3119458000000000000
        # Moving numbers in (docs/PORTING.md; app/carrier/telnyx_ports.py), as Telnyx's sandbox answered on 2026-12-27.
        self.port_orders: Dict[str, Dict[str, Any]] = {}
        self.unportable: Dict[str, str] = {}              # number -> Telnyx's reason
        self.unanswered: set = set()                      # numbers the portability check says nothing about
        self.by_area = False                              # one order for each area code, as Telnyx does by old provider and area
        self.left_out: set = set()                        # numbers no order is made for
        self.port_windows: List[Tuple[datetime, datetime]] = [(next_weekday(d), next_weekday(d) + timedelta(hours=8)) for d in (10, 11, 14, 15, 20)]
        self.documents: Dict[str, Dict[str, Any]] = {}
        self.port_comments: List[Dict[str, Any]] = []
        self.filter_ignored = False                       # the list answers with everybody's orders, whatever was asked
        self.requirements: List[Dict[str, Any]] = []
        self.coverage: Dict[str, Any] = {"has_csr_coverage": True, "additional_data_required": []}
        self.records: Dict[str, Dict[str, Any]] = {}

    # ---- helpers for tests ----

    def client(self, key: Optional[str] = None, sleep: Optional[Callable[[float], None]] = None, **kw: Any) -> TelnyxClient:
        return TelnyxClient(key or self.key, transport=self.transport, sleep=sleep or (lambda _s: None), **kw)

    def factory(self) -> Callable[[str], TelnyxClient]:
        """What `app.carrier.service.client_factory` is set to in a test: every client made from the sealed key talks to this fake."""
        return lambda key: self.client(key)

    def offer(self, number: str, monthly: str = "1.00", upfront: str = "1.00", city: str = "Washington", state: str = "PA", kind: str = "local") -> None:
        self.catalog[number] = {"monthly": monthly, "upfront": upfront, "city": city, "state": state, "type": kind}

    def put_number(self, number: str, connection_id: str = CONNECTION_ID) -> Dict[str, Any]:
        """A number already on the account (the +17243504845 Connor ordered by hand)."""
        n = {"id": self._id(), "phone_number": number, "status": "active", "connection_id": connection_id, "emergency_enabled": False,
             "emergency_address_id": "", "emergency_status": "disabled", "reads": 0}
        self.numbers[number] = n
        return n

    def fail_next(self, where: str, status: Optional[int] = None, code: Optional[str] = None, title: Optional[str] = "Refused", applied: bool = False,
                  detail: Optional[str] = None) -> None:
        """`title=None` and `detail=None`: Telnyx's error has no such field (title and detail are Telnyx's own sentences, as in its real 422s)."""
        self.failures.append({"where": where, "status": status, "code": code, "title": title, "detail": detail, "applied": applied})

    @property
    def writes(self) -> List[Dict[str, Any]]:
        return [c for c in self.calls if c["method"] != "GET"]

    def posts(self, path: str) -> List[Dict[str, Any]]:
        return [c for c in self.calls if c["method"] == "POST" and c["path"] == path]

    def by_id(self, number_id: str) -> Dict[str, Any]:
        return next(n for n in self.numbers.values() if n["id"] == number_id)

    def _id(self) -> str:
        self._ids += 1
        return str(self._ids)

    # ---- the transport ----

    def transport(self, method: str, url: str, query: Mapping[str, str], body: Optional[bytes], timeout: float, headers: Mapping[str, str]) -> Tuple[int, Any]:
        path = url.split("/v2", 1)[1]
        parsed = json.loads(body) if body else None
        self.calls.append({"method": method, "path": path, "query": dict(query), "body": parsed})
        if headers.get("Authorization") != f"Bearer {self.key}":
            return 401, {"errors": [{"code": "10009", "title": "Authentication failed"}]}
        if f"{method} {path}" in self.hooks:
            self.hooks.pop(f"{method} {path}")()
        fail = next((f for f in self.failures if f["where"] == f"{method} {path}" or (f["where"].endswith("*") and f"{method} {path}".startswith(f["where"][:-1]))), None)
        if fail is not None:
            self.failures.remove(fail)
            if not fail["applied"]:
                return self._fail(fail)
            self._route(method, path, query, parsed)             # done on Telnyx's side, the answer lost
            return self._fail(fail)
        return self._route(method, path, query, parsed)

    def _fail(self, f: Mapping[str, Any]) -> Tuple[int, Any]:
        if f["status"] is None:
            raise TelnyxError(None, None, NOT_ANSWERING, transient=True)
        err: Dict[str, Any] = {}
        for field in ("title", "detail"):
            if f.get(field) is not None:
                err[field] = f[field]
        if f["code"]:
            err["code"] = f["code"]
        return f["status"], {"errors": [err]}

    def _route(self, method: str, path: str, query: Mapping[str, str], body: Any) -> Tuple[int, Any]:
        if (method, path) == ("GET", "/balance"):
            return 200, {"data": dict(self.balance)}
        if method == "GET" and path in ("/ip_connections", "/outbound_voice_profiles"):
            items = self.connections if path == "/ip_connections" else self.profiles
            size, page = int(query.get("page[size]", 100)), int(query.get("page[number]", 1))
            return 200, {"data": items[(page - 1) * size:page * size], "meta": {"total_pages": max(1, -(-len(items) // size)), "page_number": page}}
        if (method, path) == ("GET", "/available_phone_numbers"):
            return 200, {"data": self._search(query)}
        if (method, path) == ("GET", "/phone_numbers"):
            want = query.get("filter[phone_number]")
            return 200, {"data": [self._flat(n) for n in self.numbers.values() if want is None or n["phone_number"] == want]}
        if (method, path) == ("POST", "/number_orders"):
            return self._order(body)
        m = re.fullmatch(r"/number_orders/(\w+)", path)
        if m and method == "GET":
            return self._read_order(m.group(1))
        m = re.fullmatch(r"/phone_numbers/(\w+)", path)
        if m and method == "GET":
            try:
                return 200, {"data": self._flat(self.by_id(m.group(1)))}
            except StopIteration:
                return 404, {"errors": [{"code": "10005", "title": "Resource not found"}]}
        if m and method == "PATCH":
            n = self.by_id(m.group(1))
            n["connection_id"] = body["connection_id"]
            return 200, {"data": self._flat(n)}
        if m and method == "DELETE":
            n = self.by_id(m.group(1)) if any(x["id"] == m.group(1) for x in self.numbers.values()) else None
            if n is None:
                return 404, {"errors": [{"code": "10005", "title": "Resource not found"}]}
            if n["id"] in self.deletion_locked:
                return 422, {"errors": [{"code": "10015", "title": "Deletion lock is enabled"}]}
            del self.numbers[n["phone_number"]]
            return 200, {"data": {"id": n["id"], "phone_number": n["phone_number"], "status": "deleted"}}
        m = re.fullmatch(r"/phone_numbers/(\w+)/voice", path)
        if m and method == "GET":
            return self._voice(m.group(1))
        m = re.fullmatch(r"/phone_numbers/(\w+)/actions/enable_emergency", path)
        if m and method == "POST":
            return self._enable(m.group(1), body)
        if (method, path) == ("POST", "/addresses/actions/validate"):
            return self._validate(body)
        if (method, path) == ("POST", "/addresses"):
            aid = self._id()
            self.addresses[aid] = dict(body)
            return 200, {"data": {"id": aid, **{k: v for k, v in body.items()}}}
        found = self._porting(method, path, query, body)
        return found if found is not None else (404, {"errors": [{"code": "10005", "title": "Resource not found"}]})

    # ---- moving numbers in ----

    def port(self, number: str) -> Dict[str, Any]:
        """The order a number is in."""
        return next(o for o in self.port_orders.values() if number[1:] in [n["phone_number"] for n in o["phone_numbers"]])

    def port_becomes(self, number: str, status: str, details: Optional[List[Dict[str, Any]]] = None, day: Optional[datetime] = None) -> Dict[str, Any]:
        """The number's order gets this status, as the old provider and Telnyx's porting team would bring about."""
        o = self.port(number)
        o["status"] = {"value": status, "details": details or []}
        if day is not None:
            o["activation_settings"]["foc_datetime_actual"] = iso(day)
        if status != "draft":
            o["support_key"] = o["support_key"] or f"sr_{o['id'][-6:]}"
        return o

    @staticmethod
    def detail(code: str, description: str = "Something does not match.", fields: Tuple[str, ...] = (), paper: Optional[str] = None) -> Dict[str, Any]:
        return {"code": code, "description": description, "remediation": {"action": "update_order_fields", "fields": list(fields), "required_document": paper or "null", "retryable": False}}

    def split(self, number: str) -> Dict[str, Any]:
        """Telnyx moves one number out of its order into a new one."""
        o = self.port(number)
        new = json.loads(json.dumps(o))
        new["id"] = self._uuid()
        new["phone_numbers"] = [n for n in o["phone_numbers"] if n["phone_number"] == number[1:]]
        o["phone_numbers"] = [n for n in o["phone_numbers"] if n["phone_number"] != number[1:]]
        self.port_orders[new["id"]] = new
        return new

    def record_done(self, record_id: str, status: str = "completed", **result: Any) -> None:
        self.records[record_id].update(status=status, **result)

    def _uuid(self) -> str:
        self._ids += 1
        return f"00000000-0000-4000-8000-{self._ids % 10 ** 12:012d}"

    def _new_port(self, numbers: List[str], reference: Optional[str]) -> Dict[str, Any]:
        o = {"id": self._uuid(), "customer_reference": reference, "status": {"value": "draft", "details": []}, "support_key": None,
             "phone_numbers": [{"phone_number": n.lstrip("+"), "activation_status": "New", "porting_order_status": "draft"} for n in numbers],
             "end_user": {"admin": dict.fromkeys(HOLDER), "location": dict.fromkeys(PLACE)}, "activation_settings": {"foc_datetime_requested": None, "foc_datetime_actual": None},
             **{g: dict.fromkeys(fields) for g, fields in PORT_GROUPS.items()}}
        self.port_orders[o["id"]] = o
        return o

    def _porting(self, method: str, path: str, query: Mapping[str, str], body: Any) -> Optional[Tuple[int, Any]]:
        if (method, path) == ("POST", "/portability_checks"):
            return 201, {"data": [{"phone_number": n, "portable": n not in self.unportable, "not_portable_reason": self.unportable.get(n, ""), "fast_portable": True}
                                  for n in body["phone_numbers"] if n not in self.unanswered]}
        if (method, path) == ("POST", "/porting_orders"):
            groups: Dict[str, List[str]] = {}
            for n in body["phone_numbers"]:
                if n not in self.left_out:
                    groups.setdefault(n[2:5] if self.by_area else "", []).append(n)
            return 201, {"data": [json.loads(json.dumps(self._new_port(g, body.get("customer_reference")))) for g in groups.values()]}
        if (method, path) == ("GET", "/porting_orders"):
            found = [o for o in self.port_orders.values() if self.filter_ignored or o["customer_reference"] == query.get("filter[customer_reference]")]
            size, page = int(query.get("page[size]", 20)), int(query.get("page[number]", 1))
            return 200, {"data": json.loads(json.dumps(found[(page - 1) * size:page * size])), "meta": {"total_pages": max(1, -(-len(found) // size)), "page_number": page}}
        if (method, path) == ("POST", "/documents"):
            did = self._uuid()
            self.documents[did] = {"content": base64.b64decode(body["file"]), "filename": body["filename"], "customer_reference": body.get("customer_reference")}
            return 200, {"data": {"id": did, "filename": body["filename"], "status": "pending"}}
        if path.startswith("/porting/customer_service_records"):
            return self._records(method, path, query, body)
        m = re.fullmatch(r"/porting_orders/([\w-]+)(/.*)?", path)
        if not m:
            return None
        o = self.port_orders.get(m.group(1))
        if o is None:
            return None
        return self._port(method, m.group(2) or "", o, body)

    def _port(self, method: str, what: str, o: Dict[str, Any], body: Any) -> Optional[Tuple[int, Any]]:
        value = o["status"]["value"]
        no = lambda why: (422, {"errors": [{"code": "10027", "title": "Unprocessable Entity", "detail": why}]})       # noqa: E731
        if (method, what) == ("PATCH", ""):
            # Telnyx replaces a whole group with what is sent of it: its other fields are empty then.
            for group, sent in body.items():
                if group == "end_user":
                    o["end_user"] = {"admin": {**dict.fromkeys(HOLDER), **sent.get("admin", {})}, "location": {**dict.fromkeys(PLACE), **sent.get("location", {})}}
                elif group == "activation_settings":
                    o[group]["foc_datetime_requested"] = sent["foc_datetime_requested"]
                else:
                    o[group] = {**dict.fromkeys(PORT_GROUPS[group]), **sent}
            return 200, {"data": json.loads(json.dumps(o))}
        if (method, what) == ("GET", ""):
            return 200, {"data": json.loads(json.dumps(o))}
        if (method, what) == ("DELETE", ""):
            if value != "draft":
                return no("the porting order is not in draft state and cannot be deleted")
            del self.port_orders[o["id"]]
            return 204, None
        if (method, what) == ("POST", "/actions/confirm"):
            admin, place = o["end_user"]["admin"], o["end_user"]["location"]
            full = (all(admin[k] for k in HOLDER[:4]) and all(place[k] for k in PLACE if k != "extended_address") and all(o["documents"].values()) and o["misc"]["type"]
                    and o["activation_settings"]["foc_datetime_requested"])
            if value not in ("draft", "exception"):
                return no("the porting order has been submitted already")
            if not full:
                return no("the requirements of the porting order are not met")
            o["status"], o["support_key"] = {"value": "in-process", "details": []}, f"sr_{o['id'][-6:]}"
            return 200, {"data": json.loads(json.dumps(o))}
        if (method, what) == ("POST", "/actions/cancel"):
            if value in ("ported", "cancelled"):
                return no("the porting order can not be cancelled")
            o["status"] = {"value": "cancelled" if value == "draft" else "cancel-pending", "details": []}
            return 200, {"data": json.loads(json.dumps(o))}
        if (method, what) == ("GET", "/allowed_foc_windows"):
            return 200, {"data": [{"started_at": iso(a), "ended_at": iso(b)} for a, b in self.port_windows]}
        if (method, what) == ("GET", "/requirements"):
            return 200, {"data": self.requirements}
        if (method, what) == ("GET", "/loa_template"):
            return 200, b"%PDF-1.4 " + json.dumps([o["end_user"]["admin"]["entity_name"], *(n["phone_number"] for n in o["phone_numbers"])]).encode()
        if (method, what) == ("GET", "/comments"):
            return 200, {"data": [c for c in self.port_comments if c["porting_order_id"] == o["id"]]}
        if (method, what) == ("POST", "/comments"):
            self.telnyx_says(o, body["body"], "user")
            return 201, {"data": self.port_comments[-1]}
        return None

    def telnyx_says(self, o: Mapping[str, Any], text: str, who: str = "admin") -> None:
        self.port_comments.append({"id": self._uuid(), "body": text, "porting_order_id": o["id"], "user_type": who, "created_at": iso(datetime.now(timezone.utc))})

    def _records(self, method: str, path: str, query: Mapping[str, str], body: Any) -> Optional[Tuple[int, Any]]:
        if (method, path) == ("POST", "/porting/customer_service_records/phone_number_coverages"):
            return 201, {"data": [{"phone_number": n, **self.coverage} for n in body["phone_numbers"]]}
        if (method, path) == ("POST", "/porting/customer_service_records"):
            rid = self._uuid()
            self.records[rid] = {"id": rid, "phone_number": body["phone_number"], "status": "pending", "error_message": None, "result": None, "created_at": iso(datetime.now(timezone.utc)),
                                 "asked_with": body.get("additional_data")}
            return 201, {"data": {k: v for k, v in self.records[rid].items() if k != "asked_with"}}
        if (method, path) == ("GET", "/porting/customer_service_records"):
            return 200, {"data": [r for r in reversed(list(self.records.values())) if r["phone_number"] == query.get("filter[phone_number][eq]")]}
        r = self.records.get(path.rsplit("/", 1)[1])
        return (200, {"data": r}) if r is not None else None

    def _flat(self, n: Mapping[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in n.items() if k != "reads"}

    def _search(self, q: Mapping[str, str]) -> List[Dict[str, Any]]:
        out = []
        for number, c in sorted(self.catalog.items()):
            if number in self.numbers:
                continue
            if "filter[phone_number][contains]" in q and q["filter[phone_number][contains]"] not in number:
                continue
            if "filter[national_destination_code]" in q and number[2:5] != q["filter[national_destination_code]"]:
                continue
            if "filter[administrative_area]" in q and c["state"] != q["filter[administrative_area]"]:
                continue
            if "filter[locality]" in q and c["city"].lower() != q["filter[locality]"].lower():
                continue
            if "filter[phone_number_type]" in q and c["type"] != q["filter[phone_number_type]"]:
                continue
            out.append({"phone_number": number, "phone_number_type": c["type"], "region_information": _regions(c["city"], c["state"]),
                        "cost_information": {"monthly_cost": c["monthly"], "upfront_cost": c["upfront"], "currency": "USD"},
                        "features": [{"name": f} for f in self.features]})
        return out[:int(q.get("filter[limit]", 20))]

    def _order(self, body: Mapping[str, Any]) -> Tuple[int, Any]:
        number = body["phone_numbers"][0]["phone_number"]
        oid = self._id()
        self.orders[oid] = {"number": number, "connection_id": body.get("connection_id"), "reads": 0, "status": "pending"}
        if self.instant_orders:
            self.orders[oid]["status"] = "success"
            self.put_number(number, body.get("connection_id") or "")
        return 200, {"data": {"id": oid, "status": "pending", "phone_numbers": [{"phone_number": number}]}}

    def _read_order(self, oid: str) -> Tuple[int, Any]:
        o = self.orders.get(oid)
        if o is None:
            return 404, {"errors": [{"code": "10005", "title": "Resource not found"}]}
        o["reads"] += 1
        if o["status"] == "pending" and o["reads"] > self.order_pending_reads:
            o["status"] = self.order_outcome
            if o["status"] == "success":
                self.put_number(o["number"], o["connection_id"] or "")
        return 200, {"data": {"id": oid, "status": o["status"]}}

    def _tick(self, n: Dict[str, Any]) -> None:
        """A read of a number's voice settings (the read-back) while its emergency is being provisioned moves it along."""
        if n["emergency_status"] == "provisioning":
            n["reads"] += 1
            if n["reads"] >= self.emergency_reads_until_active:
                n["emergency_status"] = self.emergency_outcome
                if self.emergency_outcome != "active":
                    n["emergency_enabled"] = False

    def _voice(self, number_id: str) -> Tuple[int, Any]:
        try:
            n = self.by_id(number_id)
        except StopIteration:
            return 404, {"errors": [{"code": "10005", "title": "Resource not found"}]}
        self._tick(n)
        return 200, {"data": self._emergency(n)}

    def _emergency(self, n: Mapping[str, Any]) -> Dict[str, Any]:
        em = {"emergency_enabled": n["emergency_enabled"], "emergency_address_id": n["emergency_address_id"], "emergency_status": n["emergency_status"]}
        if self.voice_without_status:
            em = {k: v for k, v in em.items() if k != "emergency_status"}
        return {"id": n["id"], **em} if self.flat_voice else {"id": n["id"], "emergency": em}

    def _enable(self, number_id: str, body: Mapping[str, Any]) -> Tuple[int, Any]:
        try:
            n = self.by_id(number_id)
        except StopIteration:
            return 404, {"errors": [{"code": "10005", "title": "Resource not found"}]}
        missing = [f for f in ("emergency_enabled", "emergency_address_id") if f not in (body or {})]
        if missing:       # Telnyx's schema requires both, whether emergency is turned on or off
            return 422, {"errors": [{"code": "10015", "title": f"Missing required field: {missing[0]}"}]}
        if not body.get("emergency_enabled"):
            n.update(emergency_enabled=False, emergency_address_id="", emergency_status="disabled")
            return 200, {"data": self._emergency(n)}
        if body.get("emergency_address_id") not in self.addresses:
            return 422, {"errors": [{"code": "10015", "title": "Emergency address not found"}]}
        n.update(emergency_enabled=True, emergency_address_id=body["emergency_address_id"], reads=0)
        if self.async_emergency:
            n["emergency_status"] = "provisioning"
            return 202, {"data": self._emergency(n)}
        n["emergency_status"] = self.emergency_outcome
        return 200, {"data": self._emergency(n)}

    def _validate(self, body: Mapping[str, Any]) -> Tuple[int, Any]:
        bad = self.invalid_addresses.get(body["street_address"])
        if bad is None:
            return 200, {"data": {"result": "valid", "suggested": {k: body[k] for k in ("street_address", "locality", "administrative_area", "postal_code")}}}
        if "suggested" in bad:
            return 422, {"data": {"result": "invalid", "suggested": bad["suggested"]}}
        return 422, {"errors": bad["errors"]}
