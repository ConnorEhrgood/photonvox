"""What the adapter needs from vox-agent on an instance (ARCHITECTURE §5), and the client that asks it (agent/vox_agent.py is the agent).
Fixed operations only; every request signed with the instance's agent secret (`X-PhotonVox-Signature: t=…,n=…,v1=…`), which vox-agent
checks for age and for a nonce seen before. Reached over the management network.

Two clients: `HttpAgent`, for publishing (a backup before a domain is added may take minutes, so its read waits up to 310 s), and `MonitorAgent`, for the
monitor (docs/STEP5-PLAN.md §3.2): `status` and `live` only, each answered within MONITOR_TIMEOUT_S or failed, whatever the agent or the
network does."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any, Callable, ClassVar, Dict, List, Optional, Protocol, Sequence

import httpx

MONITOR_TIMEOUT_S = 10.0       # a monitoring read, whole: never the 310 s a publish may wait (STEP5-PLAN §3.2)
MONITOR_CONNECT_S = 5.0        # of which reaching the agent
MONITOR_WAITING_MAX = 2        # reads of one agent given up on and still running; at this many, a read fails at once (no thread piles up)


class Agent(Protocol):
    def status(self) -> Dict[str, Any]:
        """The engine as a whole (read only; vox-agent's /v1/status): {"agent", "freeswitch", "uptime_s", "profiles": [{"name", "state"}],
        "gateways": [{"profile", "gateway", "state"}], "registrations"}; from agent 0.3.0 also "operations" (the names this engine allows
        PhotonVox), "domains_limited" (a bool, never the list) and "calls" (`show calls count`); from 0.4.0 "fusionpbx" (its version, or
        None). Older agents leave those out."""

    def backup(self, label: str) -> Dict[str, Any]:
        """A full dump of the engine's FusionPBX database, kept on the engine (agent 0.4.0, opt-in): {"file", "bytes", "sha256", "seconds",
        "tables"}. Before a domain is added (app/engine/domains.py)."""

    def domain_add(self, domain_name: str) -> Dict[str, Any]:
        """A domain PhotonVox has just added to the database: the engine's agent manages it from now on, its dial plan cache cleared
        (agent 0.4.0, opt-in): {"domain", "added", "cleared"}."""

    def domain_remove(self, domain_name: str) -> Dict[str, Any]:
        """The undo of domain_add (agent 0.4.0, opt-in): {"domain", "removed", "cleared"}."""

    def clear_cache(self, keys: Sequence[str]) -> None:
        """Delete these entries from FusionPBX's cache (file names under /var/cache/fusionpbx)."""

    def rescan(self, profiles: Sequence[str], kill: Sequence[str] = ()) -> None:
        """Stop these gateways (removed ones), then rescan these SIP profiles so new and changed gateways start."""

    def reload_acl(self) -> None:
        """Reload FreeSWITCH's access lists (`reloadacl`)."""

    def put_sound(self, domain_name: str, name: str, audio: bytes) -> None:
        """Write a spoken greeting (a WAV file) into the domain's recordings on the engine."""

    def check(self, kind: str, number: str, domain_name: str, domain_uuid: str, token: str) -> Optional[str]:
        """Place one synthetic call (the post-publish check) and say what it found: "reached <destination>" for an inbound number, "<route>
        <gateways> <number sent>" or "blocked <category>" for a dialed one; None if it found nothing. No phone rings and nothing leaves the engine."""

    def door_calls(self, domain_name: str, extension: str, since: int) -> List[Dict[str, Any]]:
        """A door station's calls since then, as its dial plan logged them: {"call", "started", "answered", "callee"} (read only)."""

    def live(self, domain_name: str) -> Dict[str, Any]:
        """The domain right now (read only): {"registrations": [...], "channels": [...], "gateways": [...], "parked": [...]} (vox-agent's
        /v1/live; `parked`, entries {"slot", "lot_key", "since"}, from agent 0.2.0 on; each registration's three-way `ping` (reachable,
        unreachable or other) and each channel's `profile` (its SIP profile, or null) from 0.3.0 on: absent on older agents)."""


class ReadAgent(Protocol):
    """What the monitor may ask an engine's agent (MonitorAgent, or NoAgent where the instance has none): reads only."""

    def status(self) -> Dict[str, Any]: ...

    def live(self, domain_name: str) -> Dict[str, Any]: ...


class AgentError(Exception):
    """vox-agent refused, or did not answer as it should. `code`: its HTTP status when it answered (None otherwise); `reason`: the error it
    gave (`{"error": ...}`: a sentence for a refusal, the failure's kind for a 500, e.g. "ConnectionError" when its event socket failed)."""

    def __init__(self, message: str, code: Optional[int] = None, reason: str = "") -> None:
        super().__init__(message)
        self.code, self.reason = code, reason


class AgentTimeout(AgentError):
    """No answer within the monitor's deadline (MONITOR_TIMEOUT_S), or earlier reads of the same agent are still waiting for theirs."""


class NoAgentError(RuntimeError):
    """The instance has no vox-agent to ask (app.engine.service.NoAgent): Platform says "no agent", not that the engine is down."""


def engine_failure(e: BaseException) -> Optional[str]:
    """What kind of failure the engine reported, when a read's error is vox-agent answering that the engine failed: a 500 with its own
    `{"error": <kind>}` (e.g. "ConnectionError" or "TimeoutError" from its event socket). None for every other error: no answer
    (AgentTimeout, httpx's errors), a refusal (401, 404 for an operation the engine does not allow), NoAgentError, and a 500 that is not
    vox-agent's own (a proxy's page, an empty body), which says nothing about the engine. WP5's `StatusRead` is answered only when this is
    not None (docs/STEP5-PLAN.md WP3 as built)."""
    if isinstance(e, AgentError) and not isinstance(e, AgentTimeout) and e.code == 500 and e.reason:
        return e.reason
    return None


def sign(secret: str, method: str, path: str, body: bytes, t: Optional[int] = None, nonce: Optional[str] = None) -> str:
    """vox-agent's signature: time, a fresh nonce (it refuses one seen before), method, path and body under the instance's secret."""
    t = int(time.time()) if t is None else t
    nonce = nonce or secrets.token_hex(12)
    return f"t={t},n={nonce},v1=" + hmac.new(secret.encode(), f"{t}.{nonce}.{method}.{path}.".encode() + body, hashlib.sha256).hexdigest()


AGENT_WAIT_S, AGENT_LONG_S = 90.0, 310.0
LONG = frozenset({"/v1/backup", "/v1/domain/add", "/v1/domain/remove"})


class HttpAgent:
    """vox-agent over HTTP: `{"kind": "http", "url": "http://10.2.1.21:8780"}` in the instance's agent settings, the secret sealed beside it."""

    def __init__(self, url: str, secret: str, client: Optional[httpx.Client] = None) -> None:
        self.url, self.secret = url.rstrip("/"), secret
        # An agent that cannot be reached fails in seconds (audit VOX-B-12), one that does not answer after AGENT_WAIT_S; only what takes minutes on a
        # busy engine (LONG: a backup, a domain) is waited for longer (December audit VOX-A-5). A client given (the monitor's) keeps its own limits.
        self.long = httpx.Timeout(AGENT_LONG_S, connect=10) if client is None else None
        self.client = client or httpx.Client(timeout=httpx.Timeout(AGENT_WAIT_S, connect=10))

    def call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else b""
        limit = {"timeout": self.long} if self.long is not None and path in LONG else {}
        r = self.client.request(method, self.url + path, content=data or None, **limit,
                                headers={"X-PhotonVox-Signature": sign(self.secret, method, path, data), "Content-Type": "application/json"})
        if r.status_code != 200:
            reason = _reason(r)
            raise AgentError(f"vox-agent {path}: HTTP {r.status_code} {reason}".strip(), r.status_code, reason)
        return r.json()

    def status(self) -> Dict[str, Any]:
        return self.call("GET", "/v1/status")

    def backup(self, label: str) -> Dict[str, Any]:
        return self.call("POST", "/v1/backup", {"label": label})

    def domain_add(self, domain_name: str) -> Dict[str, Any]:
        return self.call("POST", "/v1/domain/add", {"domain_name": domain_name})

    def domain_remove(self, domain_name: str) -> Dict[str, Any]:
        return self.call("POST", "/v1/domain/remove", {"domain_name": domain_name})

    def clear_cache(self, keys: Sequence[str]) -> None:
        if keys:
            self.call("POST", "/v1/cache/delete", {"keys": list(keys)})

    def rescan(self, profiles: Sequence[str], kill: Sequence[str] = ()) -> None:
        if profiles:
            self.call("POST", "/v1/rescan", {"profiles": list(profiles), "kill": list(kill)})

    def reload_acl(self) -> None:
        self.call("POST", "/v1/reloadacl", {})

    def put_sound(self, domain_name: str, name: str, audio: bytes) -> None:
        self.call("POST", "/v1/sound", {"domain_name": domain_name, "name": name, "data": base64.b64encode(audio).decode()})

    def door_calls(self, domain_name: str, extension: str, since: int) -> List[Dict[str, Any]]:
        return self.call("POST", "/v1/door-calls", {"domain_name": domain_name, "extension": extension, "since": since})["calls"]

    def live(self, domain_name: str) -> Dict[str, Any]:
        return self.call("POST", "/v1/live", {"domain_name": domain_name})

    def check(self, kind: str, number: str, domain_name: str, domain_uuid: str, token: str) -> Optional[str]:
        return self.call("POST", "/v1/check", {"kind": kind, "number": number, "domain_name": domain_name, "domain_uuid": domain_uuid,
                                               "token": token})["found"]


def _reason(r: httpx.Response) -> str:
    """The error vox-agent gave (`{"error": "..."}`), or "" when the answer is not its own (a proxy's page, nothing)."""
    try:
        body = r.json() if r.content else {}
    except ValueError:
        return ""
    reason = body.get("error", "") if isinstance(body, dict) else ""
    return reason[:200] if isinstance(reason, str) else ""


class MonitorAgent:
    """vox-agent as the monitor reads it (docs/STEP5-PLAN.md §3.2): `status` and `live` only, nothing that changes the engine. Each read is
    answered within `timeout_s` (MONITOR_TIMEOUT_S, 10 s) or fails with AgentTimeout, whatever the agent or the network does: httpx's own
    timeouts (5 s to connect, 10 s for each read) bound one step of a request, not the whole of it, and an agent that answers byte by byte
    or a transport that never returns would hold the monitor's one thread. So each read runs on a thread of its own and is waited for
    `timeout_s` at most. A read given up on keeps its thread until httpx's timeouts end it; while MONITOR_WAITING_MAX of them are still
    running for this agent, a further read fails at once rather than adding a thread (reads that are within their deadline are not
    limited). A 200 whose body is not JSON, or not a JSON object, is an AgentError with code 200 and no reason."""

    _overdue: ClassVar[Dict[str, int]] = {}        # agent URL -> its reads given up on (past their deadline) and still running
    _lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, url: str, secret: str, client: Optional[httpx.Client] = None, timeout_s: float = MONITOR_TIMEOUT_S,
                 connect_s: float = MONITOR_CONNECT_S) -> None:
        self.http = HttpAgent(url, secret, client or httpx.Client(timeout=httpx.Timeout(timeout_s, connect=connect_s)))
        self.timeout_s = timeout_s

    @property
    def url(self) -> str:
        return self.http.url

    def status(self) -> Dict[str, Any]:
        return self._read("/v1/status", self.http.status)

    def live(self, domain_name: str) -> Dict[str, Any]:
        return self._read("/v1/live", lambda: self.http.live(domain_name))

    def _read(self, path: str, ask: Callable[[], Any]) -> Dict[str, Any]:
        with MonitorAgent._lock:
            if MonitorAgent._overdue.get(self.url, 0) >= MONITOR_WAITING_MAX:
                raise AgentTimeout(f"vox-agent {path}: earlier reads are still running past their deadline")
        box: Dict[str, Any] = {}
        done = threading.Event()

        def run() -> None:
            try:
                box["answer"] = ask()
            except BaseException as e:  # noqa: BLE001 - handed to the caller, if it is still waiting
                box["error"] = e
            finally:
                with MonitorAgent._lock:
                    done.set()
                    if box.get("overdue"):
                        left = MonitorAgent._overdue[self.url] - 1
                        if left:
                            MonitorAgent._overdue[self.url] = left
                        else:
                            del MonitorAgent._overdue[self.url]

        threading.Thread(target=run, name=f"vox-agent {path}", daemon=True).start()
        if not done.wait(self.timeout_s):
            with MonitorAgent._lock:
                if not done.is_set():               # (it may have finished between the wait and the lock: then its answer counts)
                    box["overdue"] = True
                    MonitorAgent._overdue[self.url] = MonitorAgent._overdue.get(self.url, 0) + 1
                    raise AgentTimeout(f"vox-agent {path}: no answer within {self.timeout_s:g} s")
        if "error" in box:
            if isinstance(box["error"], ValueError):     # httpx's r.json() on a 200 that is not JSON (a proxy's page, a cut body)
                raise AgentError(f"vox-agent {path}: the answer is not JSON", 200) from box["error"]
            raise box["error"]
        if not isinstance(box["answer"], dict):
            raise AgentError(f"vox-agent {path}: the answer is not a JSON object", 200)
        return box["answer"]
