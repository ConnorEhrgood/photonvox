"""Yealink's redirect service (RPS), through the API of their management cloud (docs/YEALINK.md, section 2.2): a phone that starts for the first time, or
after a factory reset, asks Yealink where its settings are, and is told what was entered here for its MAC address. That is all PhotonVox uses Yealink's cloud
for: the settings themselves, and every password in them, stay on PhotonVox's own server.

Written from Yealink's reference, "Open API for Yealink Management Cloud Service (V4X)" of 2026-12-04, sections 1.2, 1.3 and 5.1; the samples are in
contract/yealink/. **Never run against the real service** (there is no account yet): what is unproven is in docs/YEALINK.md, section 9.

**Adding a phone here can take it away from the provider that has it now**: Yealink's page says that a phone entered with its right serial number "will
automatically be removed from other companies". So nothing calls `add` before somebody confirmed that the phone's owner and that provider agree
(app/phones/yealink.py).

The transport is a function, so tests and the fake (tests/fake_yealink.py) plug in without a network. An answer never reaches a log line or an error: it may
hold what was sent.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from sqlalchemy.orm import Session

from app import crypto
from app.config import settings
from app.models import YealinkConnection
from app.phones.provider import ProviderError

# (method, url, headers, body bytes or None, timeout s) -> (HTTP status, parsed JSON or None)
Transport = Callable[[str, str, Mapping[str, str], Optional[bytes], float], Tuple[int, Any]]
HOSTS = ("us-api.ymcs.yealink.com", "eu-api.ymcs.yealink.com", "au-api.ymcs.yealink.com", "uae-api.ymcs.yealink.com")
NAMES = ("YEALINK_API_HOST", "YEALINK_CLIENT_ID", "YEALINK_CLIENT_SECRET")
RENEW_EARLY_S = 300
EXISTS, ELSEWHERE = ("800003", "800130"), "800004"
KNOWN: Dict[str, str] = {
    "800001": "Yealink does not know this MAC address. Check it against the label.",
    "800002": "The serial number does not match this phone. Check it against the label (Yealink also calls it the Machine ID).",
    ELSEWHERE: "Another company still holds this phone in Yealink's redirect service. Ask the provider it comes from to release it, then try again.",
    "900401": "Yealink refused PhotonVox's account (Photon has been told).",
    "900403": "Yealink refused PhotonVox's account (Photon has been told).",
}
TRANSIENT = ("900408", "900429", "900500", "900502", "900503", "900504", "900511")
GENERIC = "Yealink's redirect service refused the change (Photon has been told)."
UNREACHABLE = "PhotonVox can't reach Yealink's redirect service right now. It will try again."


class RpsError(ProviderError):
    """Yealink refused (its own `code`), or could not be reached (`code` None)."""
    who = "Yealink"

    def __init__(self, code: Optional[str], transient: bool = False) -> None:
        super().__init__(f"Yealink {code}" if code is not None else "Yealink unreachable")
        self.code, self.transient = code, transient

    def tag(self) -> str:
        return f"yealink_{self.code}"

    def sentence(self) -> str:
        return UNREACHABLE if self.code is None else KNOWN.get(self.code, GENERIC).replace("Photon has been told", settings.photon_told)

    def advice(self) -> str:
        """The same where nobody is told by itself: entering a phone is not a change that opens a problem for staff (app/monitor/outbox.py)."""
        return UNREACHABLE if self.code is None else KNOWN.get(self.code, GENERIC).replace("Photon has been told", "contact Photon")

    def gave_up(self) -> Tuple[str, str]:
        return "yealink_unreachable", "PhotonVox could not reach Yealink's redirect service after several tries. Try again in a few minutes."


@dataclass(frozen=True)
class Credentials:
    host: str
    client_id: str
    client_secret: str = field(repr=False)


def httpx_transport(method: str, url: str, headers: Mapping[str, str], body: Optional[bytes], timeout: float) -> Tuple[int, Any]:  # pragma: no cover - the network
    import httpx
    try:
        r = httpx.request(method, url, headers=dict(headers), content=body, timeout=timeout)
    except httpx.HTTPError:
        raise RpsError(None, transient=True) from None
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


class RpsClient:
    def __init__(self, creds: Credentials, transport: Optional[Transport] = None, clock: Callable[[], float] = time.time, timeout_s: float = 15.0) -> None:
        self.creds, self.transport, self.clock, self.timeout_s = creds, transport or httpx_transport, clock, timeout_s
        self._token, self._until = "", 0.0

    def _send(self, method: str, path: str, authorization: str, body: Any) -> Tuple[int, Any]:
        headers = {"Authorization": authorization, "timestamp": str(int(self.clock() * 1000)), "nonce": secrets.token_hex(16), "Content-Type": "application/json"}
        return self.transport(method, f"https://{self.creds.host}/v2/{path}", headers, json.dumps(body, separators=(",", ":")).encode(), self.timeout_s)

    def _bearer(self) -> str:
        if not self._token or self.clock() > self._until:
            basic = base64.b64encode(f"{self.creds.client_id}:{self.creds.client_secret}".encode()).decode()
            status, got = self._send("POST", "token", f"Basic {basic}", {"grant_type": "client_credentials"})
            if status != 200 or not isinstance(got, dict) or not got.get("access_token"):
                raise RpsError(None, transient=True) if status >= 500 or status == 429 else RpsError("900401")
            self._token, self._until = str(got["access_token"]), self.clock() + float(got.get("expires_in") or 3600) - RENEW_EARLY_S
        return f"Bearer {self._token}"

    def _call(self, method: str, path: str, body: Any) -> Any:
        status, got = self._send(method, path, self._bearer(), body)
        if status == 401:                                   # the token ended early: once more with a new one
            self._token = ""
            status, got = self._send(method, path, self._bearer(), body)
        if 200 <= status < 300:
            return got
        code = str(got.get("code") or "") if isinstance(got, dict) else ""
        if status >= 500 or status == 429 or code in TRANSIENT:
            raise RpsError(None, transient=True)
        raise RpsError(code if re.fullmatch(r"[0-9]{3,8}", code) else str(status))

    def check(self) -> int:
        """Read only: how many phones the account holds."""
        got = self._call("POST", "rps/listDevices", {"skip": 0, "limit": 1, "autoCount": True})
        return int((got or {}).get("total") or 0)

    def _find(self, mac: str) -> Optional[str]:
        got = self._call("POST", "rps/listDevices", {"skip": 0, "limit": 20, "autoCount": False, "filter": {"mac": mac.lower()}}) or {}
        return next((str(d["id"]) for d in got.get("data") or [] if str(d.get("mac", "")).replace(":", "").replace("-", "").upper() == mac), None)

    def add(self, mac: str, serial: str, url: str, username: str, password: str, remark: str) -> None:
        """This phone is sent to this address from now on. A phone the account already holds is changed."""
        there = {"uniqueServerUrl": url, "authName": username, "password": password, "remark": remark[:256]}
        try:
            self._call("POST", "rps/devices", {"mac": mac.lower(), "sn": serial, **there})
        except RpsError as err:
            held = self._find(mac) if err.code in EXISTS else None
            if held is None:
                raise
            self._call("PATCH", f"rps/devices/{held}", there)

    def delete(self, mac: str) -> None:
        """The account holds this phone no longer; one it never held counts as done, so what the account says it holds is what decides."""
        refused: Optional[RpsError] = None
        try:
            got = self._call("POST", "rps/delDevices", {"deviceIdType": "mac", "deviceIds": [mac.lower()]})
            if isinstance(got, dict) and got.get("failureCount"):
                refused = RpsError("refused")
        except RpsError as err:
            if err.transient:
                raise
            refused = err
        if refused is not None and self._find(mac) is not None:
            raise refused


# ---- the account, at rest ----

class KeyFileError(ValueError):
    """A key file or a stored account that can't be used. The message never holds a value."""


def store(db: Session, env: Mapping[str, str]) -> YealinkConnection:
    """Photon's account from a key file (`manage yealink set`), its secret sealed. The caller commits."""
    missing = [n for n in NAMES if not env.get(n)]
    if missing:
        raise KeyFileError("missing: " + ", ".join(missing))
    host = env["YEALINK_API_HOST"].strip().lower()
    if host not in HOSTS:
        raise KeyFileError("YEALINK_API_HOST must be one of " + ", ".join(HOSTS))
    row = connection(db)
    row.host, row.client_id, row.client_secret_sealed, row.last_error = host, env["YEALINK_CLIENT_ID"], crypto.seal(env["YEALINK_CLIENT_SECRET"]), ""
    return row


def connection(db: Session) -> YealinkConnection:
    row = db.get(YealinkConnection, "default")
    if row is None:
        row = YealinkConnection(name="default", host="", client_id="", client_secret_sealed="", firmware={}, last_error="")
        db.add(row)
    return row


def make(creds: Credentials) -> RpsClient:
    return RpsClient(creds)


def client(db: Session) -> Optional[RpsClient]:
    """A client for Photon's account, or None when there is none (the phones' files work without it)."""
    row = db.get(YealinkConnection, "default")
    if row is None or not row.host:
        return None
    return make(Credentials(row.host, row.client_id, crypto.unseal(row.client_secret_sealed)))
