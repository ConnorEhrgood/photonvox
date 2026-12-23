"""A vox-gateway admin API in memory, for tests (docs/A1-PLAN.md P3): an `httpx.MockTransport` that answers as contract/gateway/v1's README
says the gateway does, in its order: the signature (a port of agent/vox_agent.py `plausible`, `verify` and `Replay`, which the gateway ports
too) before the body, the instance, the revision, the seal (opened with the vectors' algorithm, written out here and not taken from
app.gateway.registry), `registry.schema.json`, then the rules across fields. A snapshot vox-api should never make is refused with 400 and
kept in `refused`, so a test can assert that none was.

`FakeGateways` is what tests hand vox-api as its `Make`: (admin URL, secret) -> an HttpGateway whose transport is the fake at that URL, or
an unreachable one."""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import pathlib
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jsonschema import Draft202012Validator

from app.gateway.client import HttpGateway

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract" / "gateway" / "v1"
SCHEMAS = {p.name: json.loads(p.read_text()) for p in ROOT.glob("*.schema.json")}
STATUS = json.loads((ROOT / "samples" / "status.1.json").read_text())
SKEW_S = 300
MAX_BODY = 16 * 1024 * 1024


def _validator(name: str, definition: Optional[str] = None) -> Draft202012Validator:
    s = SCHEMAS[name]
    if definition:
        s = {"$schema": s["$schema"], "$defs": s["$defs"], "$ref": f"#/$defs/{definition}"}
    return Draft202012Validator(s)


REGISTRY, ENVELOPE, DELETE = _validator("registry.schema.json"), _validator("envelope.schema.json"), _validator("envelope.schema.json", "delete_body")


# ---- agent/vox_agent.py's signature check, ported ----

class Replay:
    def __init__(self) -> None:
        self.seen: Dict[str, float] = {}
        self.lock = threading.Lock()

    def first(self, nonce: str, now: float) -> bool:
        with self.lock:
            for k in [k for k, t in self.seen.items() if t < now - 2 * SKEW_S]:
                del self.seen[k]
            if nonce in self.seen:
                return False
            self.seen[nonce] = now
            return True


def _parts(header: str, now: float) -> Optional[Tuple[int, str, str]]:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t, nonce, given = int(parts["t"]), parts["n"], parts["v1"]
    except (ValueError, KeyError):
        return None
    if abs(now - t) > SKEW_S or not re.fullmatch(r"[0-9a-f]{16,64}", nonce):
        return None
    return t, nonce, given


def verify(secret: str, header: str, method: str, path: str, body: bytes, replay: Replay, now: float) -> bool:
    found = _parts(header, now)
    if found is None:
        return False
    t, nonce, given = found
    want = hmac.new(secret.encode(), f"{t}.{nonce}.{method}.{path}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, given) and replay.first(nonce, now)


# ---- the seal, as contract/make_vectors.py makes it ----

def open_seal(secret: str, instance_id: str, domain: str, revision: int, sealed: str) -> Optional[bytes]:
    try:
        raw = base64.urlsafe_b64decode(sealed + "=" * (-len(sealed) % 4))
    except ValueError:
        return None
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"photonvox-gateway", info=b"registry.v1").derive(secret.encode())
    try:
        return AESGCM(key).decrypt(raw[:12], raw[12:], f"photonvox-registry.v1\n{instance_id}\n{domain}\n{revision}".encode())
    except (InvalidTag, ValueError):
        return None


def _repeat(items: List[Dict[str, Any]], key: str) -> bool:
    values = [i[key] for i in items]
    return len(values) != len(set(values))


class FakeGateway:
    def __init__(self, instance_id: str, secret: str) -> None:
        self.instance_id, self.secrets = instance_id, [secret]
        self.held: Dict[str, Dict[str, Any]] = {}            # domain -> {"revision", "snapshot" (None once deleted), "body"}
        self.replay = Replay()
        self.requests: List[Tuple[str, str, int]] = []       # (method, path, status), signed ones only
        self.refused: List[str] = []                         # every 400, with why
        self.unsigned = 0
        self.down = False
        self.fail_next: List[int] = []                       # statuses to answer the next signed requests with
        self.seen: Dict[str, str] = {}
        self.unwakeable: Optional[List[str]] = None          # None: an older gateway, which has no such route
        self.push_enabled: Optional[bool] = True             # whether it has a push credential (its status's `push.enabled`; None: no such block)
        self.answer_for: Optional[str] = None                # the instance id its status names (another one's, to test the check)
        self.lock = threading.Lock()

    # -- what tests look at --

    def snapshot(self, domain: str) -> Optional[Dict[str, Any]]:
        h = self.held.get(domain)
        return h["snapshot"] if h else None

    def active(self, domain: str) -> Dict[str, str]:
        """The active devices it holds for a domain: id -> user."""
        snap = self.snapshot(domain) or {"devices": []}
        return {d["id"]: d["user"] for d in snap["devices"] if d["state"] == "active"}

    def tombstones(self, domain: str) -> Dict[str, str]:
        snap = self.snapshot(domain) or {"devices": []}
        return {d["id"]: d["until"] for d in snap["devices"] if d["state"] == "signed_out"}

    def lines(self, domain: str) -> Dict[str, Dict[str, Any]]:
        snap = self.snapshot(domain) or {"lines": []}
        return {x["user"]: x for x in snap["lines"]}

    def puts(self) -> List[str]:
        return [p for m, p, st in self.requests if m == "PUT" and st == 200]

    # -- the admin API --

    def _json(self, status: int, body: Any) -> httpx.Response:
        return httpx.Response(status, json=body)

    def _refuse(self, status: int, why: str) -> httpx.Response:
        if status == 400:
            self.refused.append(why)
        return self._json(status, {"error": why})

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("the fake gateway is down", request=request)
        method, path, now = request.method, request.url.path, time.time()
        header = request.headers.get("X-PhotonVox-Signature", "")
        if _parts(header, now) is None:                   # judged before the body is read
            self.unsigned += 1
            return self._json(401, {"error": "the request is not signed, or not signed now"})
        body = request.read()
        if len(body) > MAX_BODY:
            return self._json(413, {"error": "the body is larger than 16 MiB"})
        if not any(verify(s, header, method, path, body, self.replay, now) for s in self.secrets):
            self.unsigned += 1
            return self._json(401, {"error": "the request is not signed, or not signed now"})
        with self.lock:
            response = self._route(method, path, body)
        self.requests.append((method, path, response.status_code))
        return response

    def _route(self, method: str, path: str, body: bytes) -> httpx.Response:
        if self.fail_next:
            status = self.fail_next.pop(0)
            return self._json(status, {"error": "the fake gateway was told to fail"})
        if method == "GET" and path == "/v1/status":
            st = copy.deepcopy(STATUS)
            st["instance_id"] = self.answer_for or self.instance_id
            st["registry"]["domains"] = sum(1 for h in self.held.values() if h["snapshot"] is not None)
            st.pop("push", None)
            if self.push_enabled is not None:
                st["push"] = {**STATUS.get("push", {}), "enabled": self.push_enabled}
            return self._json(200, st)
        if method == "GET" and path == "/v1/registry":
            return self._json(200, {"domains": {d: h["revision"] for d, h in self.held.items() if h["snapshot"] is not None}})
        if method == "GET" and path == "/v1/devices/seen":
            return self._json(200, self.seen)
        if method == "GET" and path == "/v1/devices/unwakeable" and self.unwakeable is not None:
            return self._json(200, {"devices": self.unwakeable})
        if method in ("PUT", "DELETE") and path.startswith("/v1/registry/"):
            return (self._put if method == "PUT" else self._delete)(path[len("/v1/registry/"):], body)
        return self._json(404, {"error": "there is no such route"})

    def _put(self, domain: str, body: bytes) -> httpx.Response:
        try:
            env = json.loads(body)
        except ValueError:
            return self._refuse(400, "the body is not JSON")
        if not ENVELOPE.is_valid(env):
            return self._refuse(400, "the envelope fails envelope.schema.json")
        if env["instance_id"] != self.instance_id:
            return self._json(403, {"error": "the instance_id is not this gateway's"})
        held = self.held.get(domain)
        current = held["revision"] if held else 0
        if env["revision"] < current or (env["revision"] == current and (held or {}).get("body") != body):
            return self._json(409, {"current": current})
        if env["revision"] == current:
            return self._json(200, {"revision": current})
        text = next((t for t in (open_seal(s, self.instance_id, domain, env["revision"], env["sealed"]) for s in self.secrets) if t), None)
        if text is None:
            return self._refuse(400, "the seal does not open")
        snap = json.loads(text)
        errors = sorted(e.message for e in REGISTRY.iter_errors(snap))
        if errors:
            return self._refuse(400, f"the snapshot fails registry.schema.json: {errors[0]}")
        why = self._rules(domain, env, snap)
        if why:
            return self._refuse(400, why)
        self.held[domain] = {"revision": env["revision"], "snapshot": snap, "body": body}
        return self._json(200, {"revision": env["revision"]})

    def _rules(self, domain: str, env: Dict[str, Any], snap: Dict[str, Any]) -> Optional[str]:
        """contract/gateway/v1 README "Rules across fields" (tests/unit/test_gateway_contract.py judge() is the reference)."""
        if (snap["instance_id"], snap["domain"], snap["revision"]) != (env["instance_id"], domain, env["revision"]):
            return "the snapshot does not match its request"
        if _repeat(snap["devices"], "id") or _repeat(snap["devices"], "public_key"):
            return "a device id or public key is listed twice"
        if _repeat(snap["lines"], "user") or _repeat(snap["lines"], "extension"):
            return "a line's user or extension is listed twice"
        if {x["user"] for x in snap["lines"]} != {d["user"] for d in snap["devices"] if d["state"] == "active"}:
            return "the lines are not exactly the users with an active device"
        elsewhere = {d["id"] for name, h in self.held.items() if name != domain and h["snapshot"] for d in h["snapshot"]["devices"]}
        if any(d["id"] in elsewhere for d in snap["devices"]):
            return "a device id is held by another domain"
        return None

    def _delete(self, domain: str, body: bytes) -> httpx.Response:
        try:
            got = json.loads(body)
        except ValueError:
            return self._refuse(400, "the body is not JSON")
        if not DELETE.is_valid(got):
            return self._refuse(400, "the body fails delete_body")
        if got["instance_id"] != self.instance_id:
            return self._json(403, {"error": "the instance_id is not this gateway's"})
        current = self.held.get(domain, {}).get("revision", 0)
        if got["revision"] <= current:
            return self._json(409, {"current": current})
        self.held[domain] = {"revision": got["revision"], "snapshot": None, "body": body}
        return self._json(200, {"revision": got["revision"]})


class FakeGateways:
    """vox-api's `Make` in tests: the fake gateway at an admin URL, signing with whatever secret vox-api holds (a wrong one gets 401)."""

    def __init__(self) -> None:
        self.at: Dict[str, FakeGateway] = {}
        self.made: List[str] = []

    def add(self, url: str, instance_id: str, secret: str) -> FakeGateway:
        self.at[url.rstrip("/")] = FakeGateway(instance_id, secret)
        return self.at[url.rstrip("/")]

    def __call__(self, url: str, secret: str) -> HttpGateway:
        self.made.append(url)
        fake = self.at.get(url.rstrip("/"))

        def nobody(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("nothing listens there", request=request)
        return HttpGateway(url, secret, client=httpx.Client(transport=httpx.MockTransport(fake.handle if fake else nobody)))
