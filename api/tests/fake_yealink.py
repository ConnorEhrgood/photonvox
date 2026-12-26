"""A fake of Yealink's management cloud, the redirect service part (docs/YEALINK.md section 2.2), as their reference describes it: the token, and the calls
of app/yealink/rps.py. What the reference doesn't say is marked UNKNOWN: the real service may do otherwise there."""
from __future__ import annotations

import base64
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from app.yealink.rps import RpsError


class FakeYealink:
    """One enterprise account. `elsewhere`: MACs other companies hold. `down`: answers nothing; `forbidden`: takes the token and allows no call;
    `refuse`: the next answers, one each, as (status, body)."""

    def __init__(self) -> None:
        self.client_id, self.client_secret = "yl-client", "yl-secret-0123456789"
        self.now = 1_800_000_000.0
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.elsewhere: set = set()
        self.serials: Dict[str, str] = {}               # MAC -> its real serial, where a test cares
        self.calls: List[Tuple[str, str, Any]] = []
        self.nonces: set = set()
        self.down = self.forbidden = False
        self.refuse: List[Tuple[int, Any]] = []
        self.tokens: Dict[str, float] = {}

    def clock(self) -> float:
        return self.now

    @staticmethod
    def error(status: int, code: str, message: str = "") -> Tuple[int, Any]:
        return status, {"code": code, "requestId": "255d1aef", "message": message, "details": []}

    def __call__(self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes], timeout: float) -> Tuple[int, Any]:
        if self.down:
            raise RpsError(None, transient=True)
        path = re.fullmatch(r"https://us-api\.ymcs\.yealink\.com/v2/(.+)", url)
        assert path, url
        assert re.fullmatch(r"\d{13}", headers["timestamp"]) and re.fullmatch(r"[0-9a-f]{32}", headers["nonce"]) and headers["nonce"] not in self.nonces
        self.nonces.add(headers["nonce"])
        data = json.loads(body) if body else None
        self.calls.append((method, path[1], data))
        if self.refuse:
            return self.refuse.pop(0)
        if path[1] == "token":
            basic = base64.b64decode(headers["Authorization"].removeprefix("Basic ")).decode()
            if basic != f"{self.client_id}:{self.client_secret}" or data != {"grant_type": "client_credentials"}:
                return 401, {"error": "invalid_client", "code": "900401", "message": "no"}
            token = f"jwt-{len(self.tokens)}"
            self.tokens[token] = self.now + 86400
            return 200, {"access_token": token, "token_type": "bearer", "expires_in": 86400}
        if self.tokens.get(headers["Authorization"].removeprefix("Bearer "), 0) < self.now:
            return self.error(401, "900401")
        return self._call(method, path[1], data)

    def _call(self, method: str, path: str, data: Any) -> Tuple[int, Any]:
        if self.forbidden:
            return self.error(403, "900403")
        if (method, path) == ("POST", "rps/devices"):
            mac = data["mac"]
            if not re.fullmatch(r"[0-9a-f]{12}", mac):
                return self.error(400, "800001", "Invalid MAC")
            if self.serials.get(mac, data["sn"]) != data["sn"]:
                return self.error(400, "800002", "SN is invalid")
            if mac in self.elsewhere:                   # UNKNOWN: whether the API takes it over with the right serial, as the page says it does
                return self.error(400, "800004", "MAC has been added by another enterprise/organization")
            if mac in self.devices:
                return self.error(400, "800003", "Resource already exists")
            self.devices[mac] = {"id": f"{len(self.devices):032x}", **data}
            return 201, {k: v for k, v in self.devices[mac].items() if k != "password"}
        if (method, path) == ("POST", "rps/listDevices"):
            wanted = (data.get("filter") or {}).get("mac")
            rows = [d for m, d in self.devices.items() if wanted is None or m == wanted]
            return 200, {"skip": data["skip"], "limit": data["limit"], "total": len(rows), "data": rows[:data["limit"]]}
        if (method, path) == ("POST", "rps/delDevices"):
            bad = [m for m in data["deviceIds"] if self.devices.pop(m, None) is None]
            return 200, {"total": len(data["deviceIds"]), "successCount": len(data["deviceIds"]) - len(bad), "failureCount": len(bad),
                         "errors": [{"field": m, "msg": "Resource does not exist"} for m in bad]}
        m = re.fullmatch(r"rps/devices/([0-9a-f]{32})", path)
        if method == "PATCH" and m:
            row = next((d for d in self.devices.values() if d["id"] == m[1]), None)
            if row is None:
                return self.error(404, "900404")
            row.update(data)
            return 204, None
        raise AssertionError(f"not a call of the reference: {method} {path}")
