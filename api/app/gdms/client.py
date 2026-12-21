"""PhotonVox's GDMS client (docs/GDMS.md): the token (OAuth2 password grant, refreshed before it ends), signed requests (app/gdms/signing.py),
retries with backoff for what may pass, and the few calls enrollment needs. Nothing here is logged with its query string: the access token rides
in it (GDMS's design), so httpx's own request log is turned down to warnings.

The transport is a function, so tests and the fake GDMS (tests/fake_gdms.py) plug in without a network. Shapes as the reference shows them are
pinned in contract/gdms/ (tests/unit/test_gdms_contract.py); what was confirmed against the real API is recorded in docs/GDMS.md.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from app.gdms import signing
from app.gdms.errors import GdmsError, transient

logging.getLogger("httpx").setLevel(logging.WARNING)       # its INFO line would print the URL, access token included
logging.getLogger("httpcore").setLevel(logging.WARNING)

# (method, url, query, body bytes or None, timeout s) -> (HTTP status, parsed JSON or None)
Transport = Callable[[str, str, Mapping[str, str], Optional[bytes], float], Tuple[int, Any]]
PAGE = 50
TASK_REBOOT, TASK_FACTORY_RESET = 1, 2      # task/add's taskType (reference: 1 reboot, 2 factory reset, 3 upgrade)
TASK_FINISHED = 3                           # task/list's status for a finished task (seen for a reboot; 2 and 4 were seen for a reset; the others are undocumented)
TASK_PAGES = 10                             # a task is looked for in the first 10 pages (500 tasks); one not found reads as "not known", never as finished
UNREADABLE_REFUSAL = 0                      # sip_account_delete's answer for a refusal whose message is not a number: not None (deleted), not a code GDMS has (none is 0)
REFRESH_EARLY_S = 120          # a token is renewed this long before GDMS says it ends
VOICEMAIL_ACCESS_NUMBER = "*97"
"""What a SIP account PhotonVox creates dials to reach voicemail (GDMS's `voiceMailAccessNumber`, which the phone's voicemail key and its "configure
voicemail" prompt use). On the FusionPBX engine `*97` is the caller's own box with its PIN (dial plan vmain_user); `*98` is the main voicemail menu.
Without it a new phone asks to be set up for voicemail. Only accounts PhotonVox creates carry it: an account GDMS already had is left as it is."""


class Multipart(bytes):
    """A multipart/form-data body, with the Content-Type (the boundary) it must be sent under. A bytes value, so a transport that does not know it still
    carries it as the body; `fields` and `files` are what it was built from (the signature is made from them, never from the framing)."""
    content_type: str
    fields: Dict[str, str]
    files: Dict[str, bytes]


def multipart(fields: Mapping[str, str], files: Mapping[str, Tuple[str, str, bytes]]) -> Multipart:
    """`fields`: name -> text. `files`: field name -> (file name, media type, bytes). The names are ours (letters), never a caller's text."""
    boundary = "photonvox" + uuid.uuid4().hex
    out = b""
    for name, value in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode() + str(value).encode() + b"\r\n"
    for name, (filename, media, data) in files.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {media}\r\n\r\n'.encode()
                + data + b"\r\n")
    body = Multipart(out + f"--{boundary}--\r\n".encode())
    body.content_type = f"multipart/form-data; boundary={boundary}"
    body.fields, body.files = {k: str(v) for k, v in fields.items()}, {k: v[2] for k, v in files.items()}
    return body


@dataclass(frozen=True)
class Credentials:
    """One GDMS account's API access. `password_hash` is sha256(md5(password)) (what the token call sends); the password itself is never
    kept. repr() never shows a secret."""
    host: str
    client_id: str
    client_secret: str = field(repr=False)
    username: str = ""
    password_hash: str = field(default="", repr=False)
    org_id: Optional[int] = None
    api_version: str = "v1.0.0"


def httpx_transport(method: str, url: str, query: Mapping[str, str], body: Optional[bytes], timeout: float) -> Tuple[int, Any]:  # pragma: no cover - the network
    import httpx
    headers = ({"Content-Type": body.content_type if isinstance(body, Multipart) else "application/json"} if body is not None else {})
    try:
        r = httpx.request(method, url, params=dict(query), content=body, headers=headers, timeout=timeout)
    except httpx.HTTPError as e:
        raise GdmsError(None, type(e).__name__, transient=True) from None
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


class GdmsClient:
    def __init__(self, creds: Credentials, transport: Transport = httpx_transport, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, retries: int = 2, timeout_s: float = 15.0) -> None:
        self.creds, self.transport, self.clock, self.sleep, self.retries, self.timeout_s = creds, transport, clock, sleep, retries, timeout_s
        self._token: Optional[str] = None
        self._refresh: Optional[str] = None
        self._expires = 0.0

    # ---- the token ----

    def _base(self) -> str:
        return f"https://{self.creds.host}/oapi"

    def _token_call(self, query: Dict[str, str]) -> None:
        status, data = self.transport("GET", f"{self._base()}/oauth/token", query, None, self.timeout_s)
        if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            # {"error": "invalid_client", "error_description": ...} or worse: the reason's kind only, never the answer (it may echo a secret)
            reason = str(data.get("error", "")) if isinstance(data, dict) else ""
            raise GdmsError(None if status >= 500 else 401, f"token refused ({status} {reason})".strip(), transient=status >= 500)
        self._token, self._refresh = str(data["access_token"]), data.get("refresh_token")
        self._expires = self.clock() + float(data.get("expires_in") or 3600)

    def token(self) -> str:
        now = self.clock()
        if self._token and now < self._expires - REFRESH_EARLY_S:
            return self._token
        c = self.creds
        if self._token and self._refresh:
            try:
                self._token_call({"grant_type": "refresh_token", "refresh_token": self._refresh, "client_id": c.client_id,
                                  "client_secret": c.client_secret})
                return self._token  # type: ignore[return-value]
            except GdmsError:
                self._token = self._refresh = None          # fall back to a fresh login
        self._token_call({"grant_type": "password", "username": c.username, "password": c.password_hash, "client_id": c.client_id,
                          "client_secret": c.client_secret})
        return self._token  # type: ignore[return-value]

    # ---- one signed call ----

    def _once(self, method: str, path: str, query: Mapping[str, Any], body: Optional[Any], version: Optional[str], form: Optional[Multipart] = None) -> Any:
        raw = form if form is not None else (json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode() if body is not None else None)
        params = {k: str(v) for k, v in query.items()}
        params.update({"access_token": self.token(), "timestamp": str(int(self.clock() * 1000))})
        if form is not None:        # a form's fields and its file's MD5 are signed; the body's own hash is not (docs/GDMS.md section 2)
            params["signature"] = signing.sign_form(params, form.fields, form.files, self.creds.client_id, self.creds.client_secret)
        else:
            params["signature"] = signing.sign(params, self.creds.client_id, self.creds.client_secret, raw)
        url = f"{self._base()}/{version or self.creds.api_version}/{path}"
        status, data = self.transport(method, url, params, raw, self.timeout_s)
        if status == 401:
            self._token = self._refresh = None              # GDMS ended the token early: one fresh login, then the call again
            raise GdmsError(401, "token not accepted", transient=True)
        if status >= 500 or not isinstance(data, dict):
            raise GdmsError(None, f"HTTP {status}", transient=True)
        code = int(data.get("retCode", -1))
        if code != 0:
            raise GdmsError(code, str(data.get("msg", ""))[:200], transient=transient(code))
        return data.get("data")

    def call(self, method: str, path: str, body: Optional[Any] = None, query: Optional[Mapping[str, Any]] = None,
             version: Optional[str] = None, form: Optional[Multipart] = None) -> Any:
        """One API call, tried again after a short wait (0.5 s, then 1.5 s) when what failed may pass (the network, GDMS's own errors)."""
        wait = 0.5
        for attempt in range(self.retries + 1):
            try:
                return self._once(method, path, query or {}, body, version, form)
            except GdmsError as e:
                if not e.transient or attempt == self.retries:
                    raise
                self.sleep(wait)
                wait *= 3
        raise AssertionError("unreachable")  # pragma: no cover

    def _org(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """orgId in the body of every organization's call: Photon's API user has no default organization, so without it GDMS answers 14007
        (verified 2026-12-12). Only a connection with no organization recorded (an account with a default one) leaves it out."""
        return {**body, "orgId": self.creds.org_id} if self.creds.org_id is not None else body

    def _pages(self, path: str, body: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        page = 1
        while True:
            data = self.call("POST", path, self._org({**body, "pageNum": page, "pageSize": PAGE})) or {}
            out.extend(data.get("result") or [])
            if page >= int(data.get("pages") or 1):
                return out
            page += 1

    # ---- what PhotonVox uses (read only) ----

    def org_list(self) -> List[Dict[str, Any]]:
        # GET with a JSON body (verified 2026-12-12; docs/GDMS.md §1). Account-wide: no orgId.
        data = self.call("GET", "org/list", {"pageNum": 1, "pageSize": 30}) or {}
        return list(data.get("result") or [])

    def site_list(self) -> List[Dict[str, Any]]:
        # GET with orgId in the JSON body: as a query parameter GDMS answers 14007 for an API user without a default organization (verified).
        data = self.call("GET", "site/list", self._org({})) or {}
        return list(data.get("result") or [])

    def device_list(self, mac: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._pages("device/list", {"mac": colon(mac)} if mac else {})

    def sip_server_list(self) -> List[Dict[str, Any]]:
        return self._pages("sip/server/list", {})

    def sip_account_list(self) -> List[Dict[str, Any]]:
        return self._pages("sip/account/list", {})

    def account_status(self, mac: str) -> Dict[str, Any]:
        return self.call("POST", "device/account/status", self._org({"mac": colon(mac)})) or {}

    # ---- what PhotonVox changes ----

    def site_add(self, name: str, parent_id: Optional[int], description: str = "") -> int:
        data = self.call("POST", "site/add", self._org({"siteName": name[:64], "parentId": parent_id, "applyParentSiteConfig": False,
                                                       "siteDesc": description[:120]}))
        return int(data["id"])

    def sip_server_add(self, name: str, server: str, proxy: Optional[str], transport: int) -> int:
        data = self.call("POST", "sip/server/add", self._org({"serverName": name[:64], "sipServer": server, "outboundProxy": proxy or None,
                                                              "sipTransport": str(transport), "source": 1}))
        return int(data["id"])

    def sip_account_add(self, server_id: int, user_id: str, password: str, display: str, voicemail: str = VOICEMAIL_ACCESS_NUMBER) -> int:
        """Create one SIP account (reference: `sip/account/add/single`, v1.0.0, which takes `voiceMailAccessNumber`, a string). `voicemail` is the
        number the phone dials for voicemail (VOICEMAIL_ACCESS_NUMBER)."""
        data = self.call("POST", "sip/account/add/single", self._org({
            "sipServerId": server_id, "sipUserId": user_id, "sipAuthenticationId": user_id, "sipAuthenticationPassword": password,
            "displayName": display[:64], "accountName": f"{user_id} {display}"[:64], "voiceMailAccessNumber": voicemail}))
        return int(data["id"])

    def sip_account_edit(self, account_id: int, server_id: int, user_id: str, password: str, display: str, account_name: Optional[str] = None) -> None:
        """Edit an account. `account_name`: keep the account's own name as it is (an account that was in GDMS before PhotonVox may be named otherwise)."""
        self.call("POST", "sip/account/edit", self._org({
            "id": account_id, "sipServerId": server_id, "sipUserId": user_id, "sipAuthenticationId": user_id, "sipAuthenticationPassword": password,
            "displayName": display[:64], "accountName": (account_name if account_name is not None else f"{user_id} {display}")[:64], "source": 1}))

    def sip_account_delete(self, account_id: int) -> Optional[int]:
        """Delete one SIP account (reference: `sip/account/delete`, `idList`); returns the account's own error code if GDMS refused it (None when
        deleted). 50025 and 31000 mean there is no such account. A refusal whose `errorMsg` is not a number (the reference does not rule that out) is answered as
        UNREADABLE_REFUSAL: a refusal all the same, never the None that means deleted."""
        data = self.call("POST", "sip/account/delete", self._org({"idList": [account_id]})) or {}
        for bad in data.get("errorIdList") or []:
            code = _int(bad.get("errorMsg"))
            return UNREADABLE_REFUSAL if code is None else code
        return None

    def reboot(self, mac: str, name: str = "PhotonVox") -> None:
        """An immediate reboot task for one device (reference: `task/add`, type 1, now). Only the operator's explicit `--reboot` asks for it."""
        self.call("POST", "task/add", self._org({"taskName": name[:64], "taskType": TASK_REBOOT, "macList": [colon(mac)], "execType": 1}))

    def factory_reset(self, mac: str, name: str = "PhotonVox reset") -> Optional[int]:
        """An immediate factory reset task for one device (reference: `task/add`, type 2, execType 1: now). Returns the task's id (the reference names it
        `taskId`; None when the answer carries none, in which case the task cannot be followed). The reference does not say when a phone that is offline
        applies it, or whether it ever does: docs/GDMS.md section 9. A refusal (30050: the device is not in Photon's organization) is the call's own error."""
        data = self.call("POST", "task/add", self._org({"taskName": name[:64], "taskType": TASK_FACTORY_RESET, "macList": [colon(mac)], "execType": 1})) or {}
        return _int(data.get("taskId", data.get("id"))) if isinstance(data, dict) else None

    def task_row(self, task_id: int) -> Optional[Dict[str, Any]]:
        """One task's whole row from `task/list` (`{id, taskType, status, startTime, endTime, orgId, name, creator}`, read on the real API 2026-12-17; the times are
        milliseconds), or None when the list does not hold it (gone, or older than the pages looked at)."""
        for page in range(1, TASK_PAGES + 1):
            data = self.call("POST", "task/list", self._org({"pageNum": page, "pageSize": PAGE})) or {}
            for row in data.get("result") or []:
                if _int(row.get("id")) == task_id:
                    return dict(row)
            if page >= int(data.get("pages") or 1):
                break
        return None

    def task_status(self, task_id: int) -> Optional[int]:
        """The `status` of one task, or None when the list does not hold it. **Read on the real API so far: 2 under way (a factory reset, inside its window), 3 finished
        (a reboot), 4 (the same reset after its window, its device deleted meanwhile)**; every other value is undocumented, so a caller treats 3 as "finished", 0, 1 and
        2 as "not over yet" and anything else as "over, not confirmed", never as a failure (app/phones/retire.py)."""
        row = self.task_row(task_id)
        return _int(row.get("status")) if row else None

    def device_add(self, mac: str, serial: str, site_id: int, name: str) -> None:
        """Add one device. A refusal for the device itself comes inside a successful answer (`errorDeviceList`): raised as its code."""
        data = self.call("POST", "device/add", [self._org({"mac": colon(mac), "sn": serial, "siteId": site_id, "deviceName": name[:64]})]) or {}
        for bad in data.get("errorDeviceList") or []:
            code = _int(bad.get("errorMsg"))
            raise GdmsError(code, "device refused", transient=transient(code))

    def device_delete(self, mac: str) -> Optional[int]:
        """Delete one device; returns the device's own error code if GDMS refused it (None when deleted)."""
        data = self.call("POST", "device/delete", self._org({"macList": [colon(mac)]})) or {}
        for bad in data.get("errorMacList") or []:
            return _int(bad.get("errorMsg"))
        return None

    def assign_line(self, mac: str, account_id: int, index: int = 1) -> None:
        self.call("POST", "device/account/configuration", self._org({"mac": colon(mac), "sipAccountDeviceList": [
            {"sipAccountId": account_id, "accountIndex": index}]}))

    def unassign_line(self, mac: str, index: int = 1) -> None:
        """Take the account off one line of one device (`device/account/configuration`, with `"sipAccountId": null` for that line). **Proven on the real GDMS and a real phone,
        2026-12-21** (Connor's GRP2602G, organization 196883; docs/GDMS.md section 9): the call is accepted (retCode 0), `device/account/status` then shows `sipAccountInfoList: []`,
        and the account itself is NOT deleted (it only detaches from this device; every other device's line and the account stay as they are). An empty `sipAccountDeviceList`
        is refused (50005 "Param invalid"): it must name the line with a null id. A phone that is running keeps showing the account until it reloads its settings or reboots,
        and one that is factory reset after this comes back with no account on that line. A refusal is the call's own GdmsError (30000/30014/50025: GDMS has no such device;
        a code PhotonVox has not seen for a line with nothing on it is a refusal like any other). Other shapes (an id of 0, no id at all) were not tried after null worked."""
        self.call("POST", "device/account/configuration", self._org({"mac": colon(mac), "sipAccountDeviceList": [{"sipAccountId": None, "accountIndex": index}]}))

    def config_xml(self, mac: str, xml: bytes, apply: bool = True) -> None:
        """Set parameters on one device from an XML file (reference: `device/config/xml`, v1.0.0; a multipart form, not JSON). The form: `mac` (colon form), `orgId`,
        `applyConfig` (true: merged into the device's settings now, so the phone fetches them) and the file as the field `xml`. **Proven by hand on the real GDMS and a GSC3516,
        2026-12-21** (docs/GDMS.md "Paging speakers"): answer `{"data":"","msg":"","retCode":0}`. GDMS accepting the file does not say the device has it yet (a minute or two).
        A refusal is the call's own GdmsError (30014 no such device, 30050 not in this organization, 80002 the XML is not what GDMS reads)."""
        fields = {"mac": colon(mac), "applyConfig": "true" if apply else "false"}
        if self.creds.org_id is not None:
            fields["orgId"] = str(self.creds.org_id)
        self.call("POST", "device/config/xml", form=multipart(fields, {"xml": ("config.xml", "application/xml", xml)}))

    def set_callback(self, url: str) -> None:
        self.call("POST", "callback/set_url", {"callbackUrl": url})

    def subscribe(self) -> None:
        """Device status and SIP account status for PhotonVox's organization (the push is a notice: PhotonVox confirms with device/list)."""
        voip: Dict[str, Any] = ({"orgType": 1, "subscrList": [{"orgId": self.creds.org_id, "contents": ["deviceStatus", "accountStatus"]}]}
                                if self.creds.org_id is not None else {"orgType": 0, "contents": ["deviceStatus", "accountStatus"]})
        self.call("POST", "subscribe/save", {"device": {"voip": voip}})


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def colon(mac: str) -> str:
    """12 hex digits as GDMS's examples write a MAC: upper case, colon separated."""
    m = mac.replace(":", "").replace("-", "").upper()
    return ":".join(m[i:i + 2] for i in range(0, 12, 2))


def bare(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").upper()

