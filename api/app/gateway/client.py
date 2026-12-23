"""vox-api's client for an engine's vox-gateway admin API (contract/gateway/v1; docs/A1-PLAN.md §6.4, §8.4). Every request is signed with
the instance's gateway secret in vox-agent's exact form (`app.engine.agent.sign`: the time, a fresh nonce, the method, the path and the body),
so the gateway checks it as vox-agent does. Reached over the management network: plain http:// only to an inside address (audit VOX-A-10).

Timeouts: 2 s to connect, and 3 s for each read or write on the socket (§8.4). httpx (httpcore) applies these to each socket operation, not
to the whole request: a body that keeps moving is never cut off however slow the link, and no figure here bounds a request's total time.
A registry PUT's read limit is 3 s plus 1 s for each MiB of its body (at most 19 s for the 16 MiB the contract allows), because its first
read waits for the gateway to open, check and store the snapshot (decrypt, schema check, fsync) before it answers, and that grows with the
size. An engine that is down fails in 2 s, and a gateway that stops answering fails at the next read's limit. A gateway that answers a byte
at a time could hold a request longer; it is our own process on an inside address. sync.push_due tries a gateway that did not answer only
once a pass, so a tick waits on at most one such request for each gateway.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlsplit

import httpx

from app.engine.agent import sign
from app.netaddr import inside

SIGNATURE = "X-PhotonVox-Signature"
CONNECT_S = 2.0
ANSWER_S = 3.0
PUT_S_PER_MIB = 1.0
MIB = 1024 * 1024


class GatewayError(Exception):
    """The gateway could not be reached, refused the request, or answered something else. The message is one plain sentence (it is shown to
    operators and kept in gateway_push.error); it never holds a secret or the body."""

    def __init__(self, sentence: str, status: Optional[int] = None) -> None:
        super().__init__(sentence)
        self.status = status


class Unreachable(GatewayError):
    """No answer: the connection failed, or a read or write passed its limit. Another request there now would most likely fare the same."""


class Conflict(GatewayError):
    """409: the gateway holds this revision or a newer one for the domain (a DELETE's kept revision counts)."""

    def __init__(self, current: int) -> None:
        super().__init__(f"the gateway holds a newer revision ({current})", 409)
        self.current = current


def put_timeout(body_bytes: int) -> float:
    return ANSWER_S + PUT_S_PER_MIB * body_bytes / MIB


def admin_url_problem(url: str) -> Optional[str]:
    """Why this cannot be a gateway's admin address, or None: http(s)://<an inside address>:<port>, nothing more. The admin API never listens on
    a public address (§10.2), so a name or a public address is refused whatever the scheme."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "the admin URL is not a URL"
    if parts.scheme not in ("http", "https") or not parts.hostname or port is None:
        return "the admin URL is http(s)://<address>:<port>"
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        return "the admin URL is only http(s)://<address>:<port>, with no path, user or query"
    if not inside(parts.hostname):
        return "the admin URL must be a private, overlay or loopback address: the gateway's admin API is never public"
    return None


class HttpGateway:
    """One gateway's admin API: `put_registry`, `delete_registry`, `revisions`, `status`, `seen`, `unwakeable`."""

    def __init__(self, url: str, secret: str, client: Optional[httpx.Client] = None) -> None:
        problem = admin_url_problem(url)
        if problem:
            raise ValueError(problem)
        self.url, self.secret = url.rstrip("/"), secret
        self.client = client or httpx.Client(timeout=httpx.Timeout(ANSWER_S, connect=CONNECT_S))

    def _call(self, method: str, path: str, body: Optional[Mapping[str, Any]] = None, timeout: Optional[float] = None) -> httpx.Response:
        data = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        headers = {SIGNATURE: sign(self.secret, method, path, data)}
        if body is not None:
            headers["Content-Type"] = "application/json"
        extra = {"timeout": httpx.Timeout(timeout, connect=CONNECT_S)} if timeout is not None else {}
        try:
            r = self.client.request(method, self.url + path, content=data or None, headers=headers, **extra)
        except httpx.TimeoutException as e:
            raise Unreachable("the gateway did not answer in time") from e
        except httpx.HTTPError as e:
            raise Unreachable("the gateway could not be reached") from e
        if r.status_code == 409:
            current = _field(r, "current")
            if isinstance(current, int) and not isinstance(current, bool):
                raise Conflict(current)
        if r.status_code != 200:
            said = _field(r, "error")
            words = f": {said[:200]}" if isinstance(said, str) and said else ""
            raise GatewayError(f"the gateway refused it (HTTP {r.status_code}){words}", r.status_code)
        return r

    def _answer(self, r: httpx.Response, *fields: str) -> Any:
        try:
            got = r.json()
        except ValueError as e:
            raise GatewayError("the gateway's answer was not JSON") from e
        if not isinstance(got, dict) or any(f not in got for f in fields):
            raise GatewayError("the gateway's answer was not understood")
        return got

    def put_registry(self, domain: str, envelope: Mapping[str, Any]) -> int:
        """PUT /v1/registry/{domain}: the revision the gateway now holds. Conflict (409) when it holds this one or newer."""
        size = len(json.dumps(envelope, separators=(",", ":")))
        return _revision(self._answer(self._call("PUT", f"/v1/registry/{domain}", envelope, timeout=put_timeout(size)), "revision"))

    def delete_registry(self, domain: str, instance_id: str, revision: int) -> int:
        """DELETE /v1/registry/{domain}: the domain dropped (its devices told to sign out), its revision kept by the gateway."""
        return _revision(self._answer(self._call("DELETE", f"/v1/registry/{domain}", {"instance_id": instance_id, "revision": revision}), "revision"))

    def revisions(self) -> Dict[str, int]:
        """GET /v1/registry: the domains it holds (not a DELETE's kept revision), each with its revision."""
        domains = self._answer(self._call("GET", "/v1/registry"), "domains")["domains"]
        if not isinstance(domains, dict) or not all(isinstance(k, str) and _is_int(v) for k, v in domains.items()):
            raise GatewayError("the gateway's answer was not understood")
        return dict(domains)

    def status(self) -> Dict[str, Any]:
        """GET /v1/status (contract/gateway/v1 status.schema.json): counters only, never a secret."""
        return self._answer(self._call("GET", "/v1/status"), "instance_id", "version")

    def seen(self) -> Dict[str, str]:
        """GET /v1/devices/seen: each device's last connect (RFC 3339, ms)."""
        seen = self._answer(self._call("GET", "/v1/devices/seen"))
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in seen.items()):
            raise GatewayError("the gateway's answer was not understood")
        return dict(seen)


    def unwakeable(self) -> Optional[List[str]]:
        """GET /v1/devices/unwakeable: the active devices it is to wake by push and cannot. None from an older gateway, which has no such answer."""
        try:
            got = self._answer(self._call("GET", "/v1/devices/unwakeable"), "devices")["devices"]
        except GatewayError as e:
            if e.status == 404:
                return None
            raise
        if not isinstance(got, list) or not all(isinstance(x, str) for x in got):
            raise GatewayError("the gateway's answer was not understood")
        return got


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _revision(answer: Mapping[str, Any]) -> int:
    if not _is_int(answer["revision"]):
        raise GatewayError("the gateway's answer was not understood")
    return answer["revision"]


def _field(r: httpx.Response, name: str) -> Any:
    try:
        got = r.json()
    except ValueError:
        return None
    return got.get(name) if isinstance(got, dict) else None
