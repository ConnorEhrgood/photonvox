"""A stand-in for Grandstream's GDMS API, as its reference describes it (docs/GDMS.md; samples in contract/gdms/): the OAuth2 password grant
and refresh, the signature check (app/gdms/signing.py's `verify`: one definition on both sides), a time window on `timestamp`, and the calls
enrollment uses, with GDMS's refusals: 30010 (a serial that is not the one GDMS knows for the MAC, or is not 8-24 letters and digits), 30011 (a device in another company's account), 30012 (a
model GDMS does not support), 30007, 31004, 31018, 31019, 40000-40003. Push notices are produced the way GDMS sends them ({"messages": [...]},
unsigned) for a test to post to PhotonVox's receiver.

Tasks (task/add types 1 and 2, task/list): a reboot is applied at once; a factory reset has a lifecycle, with the statuses as the real API showed them (2 under
way inside its window; 3 finished; 4 after the window with the device deleted meanwhile, 2026-12-17) and the three things the reference does not say (docs/GDMS.md
section 9), each a switch, so PhotonVox is proven correct under every combination:
  1 waiting          the task is made and the phone is offline (or online but the task will not be applied): the fake's own, the real API's 1 is not known
  2 running          handed to an online phone, not finished yet (reset_latency_s)
  3 finished         the phone applied it: it is wiped (and restarts: offline) and `reset_log` holds it
  4 ended            not finished: the window ended (5 minutes after the task was made), the device was deleted while it waited (`delete_cancels_pending`), or `fail_reset`
  apply_pending_on_connect   (Connor's hypothesis) a reset asked for while the phone was offline is applied when the phone next connects, within the task's
                             window; off: it is never applied (the task ends at the window's end, status 4)
  delete_cancels_pending     deleting the device from GDMS ends a task still waiting for it (status 4: what the real task read); off: the task survives the
                             delete and, with the switch above, still reaches the phone when it connects
  finish_after_window        a finished task reads 2 until its window has closed and only then 3 (what the finished reboot's endTime suggests could be so):
                             the phone is wiped at its time, GDMS says so late
  reset_latency_s            how long an online phone takes to apply a reset task
  fail_reset                 the task ends with status 4 and the phone is untouched
Taking an account off a device's line (`device/account/configuration` with `sipAccountId: null`, proven on the real GDMS and a real phone 2026-12-21): the line is empty afterwards
(`device/account/status` lists nothing for it), the ACCOUNT stays (and every other device's line), and the phone keeps showing what it holds until it reloads (`held` is not
touched; a reset wipes it). The empty-list form `sipAccountDeviceList: []` is refused 50005 "Param invalid", as the real one was. `unassigned` lists the clears made, in order.
A phone that restarts blank after a reset fetches its configuration from GDMS **if GDMS still has its device**, and so comes back with whatever line GDMS holds for it: the switch
`returns_after_reset_s` (default None: the phone stays offline until a test plugs it in, as before) makes it come back that many seconds after it was wiped, with the lines GDMS
holds at that moment (a phone whose device was deleted meanwhile comes back blank). The real one was seen to finish a reset task after about 108 s (status 3).
Deleting a SIP account (`sip/account/delete`, the only way PhotonVox has to dissociate a user from an extension: no "unassign" form of
device/account/configuration is known) removes it from every device's lines at once, and a device's line is then empty (its status no longer lists it); an account
GDMS does not have is 50025 in the batch's errorIdList, an empty list 31000, and `account_delete_refusals` makes one account's deletion refused (it stays).
A deleted device's hardware is kept in `graveyard` (a test's view of the phone in the drawer): what it still holds for its lines, and whether it was reset.
task/list rows are as the real API answered (2026-12-17): {id, taskType, status, startTime, endTime, orgId, name, creator}, the times in milliseconds.

Configuring a device by XML (`device/config/xml`, a multipart form: `mac`, `orgId`, `applyConfig` and the file `xml`; proven on the real GDMS 2026-12-21): the form is
parsed from the bytes the client sent and its signature checked as the reference writes it (every text field a parameter, the file as its MD5, no body hash:
`signing.verify_form`). `config_calls` records each call (bare MAC, the P-values in the file, `applyConfig`, the file as sent); with `applyConfig` true the values are merged into the
device's settings (`settings(mac)`), otherwise they are only recorded. Refused as the real one does: 50007 a MAC that is not 12 hex digits, 32008 no file, 80002 a file that is not
`gs_provision` XML, 30014 a device GDMS does not have, 14007 no orgId; and any switch of `fail` (`("device/config/xml", code)`).

It is a transport (app/gdms/client.py `Transport`): no sockets. Not production code.
"""
from __future__ import annotations

import json
import re
import uuid
from email import policy
from email.parser import BytesParser
from xml.etree import ElementTree
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from app.gdms import signing
from app.gdms.client import Multipart

WINDOW_MS = 5 * 60 * 1000
HARDWARE = ("lines", "held", "connected_at")        # what the phone has, not what GDMS answers
ACCOUNT_WIDE = {"org/list", "callback/set_url", "subscribe/save"}       # calls that name no organization
TASK_WINDOW_MS = 5 * 60 * 1000          # an instant task's start and end were 5 minutes apart on the real API (a reboot, 2026-12-12)


class FakeGdms:
    def __init__(self, client_id: str = "100000", client_secret: str = "fake-client-secret-0123456789abcdef", username: str = "photonvox-api",
                 password: str = "fake password", org_id: int = 196883, now_ms: int = 1_765_500_000_000) -> None:
        self.client_id, self.client_secret, self.username = client_id, client_secret, username
        self.password_hash = signing.password_hash(password)
        self.org_id, self.now_ms = org_id, now_ms
        self.tokens: Dict[str, int] = {}            # access token -> expiry (ms)
        self.refresh: Dict[str, str] = {}
        self.sites: Dict[int, Dict[str, Any]] = {}  # id -> {siteName, parent}
        self.servers: Dict[int, Dict[str, Any]] = {}
        self.accounts: Dict[int, Dict[str, Any]] = {}
        self.devices: Dict[str, Dict[str, Any]] = {}  # bare MAC -> device
        self.foreign: set = set()                   # MACs held by another company's account (30011)
        self.models: Dict[str, str] = {}            # bare MAC -> model; GRP2602 when not set (what GDMS reported for the GRP2602G, 2026-12-12)
        self.unsupported = {"GXP1000"}
        # bare MAC -> the serial GDMS knows for it. Real serials have nothing to do with the MAC (34C04Y06FC / EC74D76CE70E), so a MAC with an entry here refuses any other
        # serial (30010); a MAC without one takes any serial of 8-24 letters and digits.
        self.serials: Dict[str, str] = {}
        self.calls: List[Tuple[str, str]] = []      # (method, path) in order
        self.fail: List[Tuple[str, Any]] = []       # (path, retCode | "down" | 500): the next call to that path fails so
        self.callback: Optional[str] = None
        self.subscription: Optional[Dict[str, Any]] = None
        self._ids = 1000
        self.token_expires_in = 86399          # what the real token call answered (verified 2026-12-12)
        # What GDMS does when an account's password is edited: "immediate" pushes it to every phone holding the account at once; "delayed" leaves
        # them unsynchronized (isSynchronized 0) until `sync` or a reboot task. The reference does not say which (docs/GDMS.md): both are modeled.
        self.push_mode = "immediate"
        self.tasks: Dict[int, Dict[str, Any]] = {}
        self.graveyard: Dict[str, Dict[str, Any]] = {}      # bare MAC -> the hardware of a device deleted from GDMS (what the phone still holds)
        self.reset_log: List[str] = []                      # bare MACs of phones that were factory reset (in order)
        self.apply_pending_on_connect = False
        self.delete_cancels_pending = True
        self.finish_after_window = False
        self.reset_latency_s = 5
        self.fail_reset = False
        self.returns_after_reset_s: Optional[float] = None  # a wiped phone comes back online this long after the wipe (None: it stays offline until a test plugs it in)
        self.unassigned: List[Tuple[str, int]] = []         # (bare MAC, line) of every successful clear of a device's line (device/account/configuration with a null account id)
        self.config_calls: List[Dict[str, Any]] = []        # every device/config/xml that was accepted: {mac, values, apply, xml}
        self.device_settings: Dict[str, Dict[str, str]] = {}  # bare MAC -> the P-values GDMS merged into the device (applyConfig true), by name ("P22313")
        self.config_reaches = True                          # an online phone takes changed settings at once; off: GDMS keeps them and never says that the phone has them
        self.call_status: Dict[str, str] = {}               # bare MAC -> what its line is doing (device/account/status `callStatus`); Idle when not set
        self.account_delete_refusals: Dict[int, Any] = {}   # account id -> what GDMS answers for it in the batch's errorIdList, a code or words (the account stays)

    # ---- helpers for tests ----

    def clock(self) -> float:
        return self.now_ms / 1000

    def _id(self) -> int:
        self._ids += 1
        return self._ids

    def _hw(self, mac: str) -> Dict[str, Any]:
        """The phone's hardware as a test sees it: its device in GDMS, or what is left of it after GDMS deleted it."""
        m = _bare(mac)
        return self.devices[m] if m in self.devices else self.graveyard[m]

    def power_on(self, mac: str, registered: bool = True) -> Dict[str, Any]:
        """The phone was plugged in: GDMS sees it online (and its line registered); returns the push GDMS would send. A phone GDMS still has fetches its
        configuration (its lines' passwords); one that was deleted from GDMS gets nothing. A reset task waiting for it is looked at (`_tick`)."""
        d = self._hw(mac)
        d["status"], d["accountStatus"] = 1, 1 if registered else -1
        d["firmwareVersion"], d["publicIp"], d["lastTime"] = "1.0.5.68", "203.0.113.7", "2026-12-12 10:00:00"
        d["connected_at"] = self.now_ms
        if _bare(mac) in self.devices and d["lines"]:
            self.sync(mac)
        self._tick()
        return self.notice(mac, 1)

    def power_off(self, mac: str) -> None:
        """The phone was unplugged: GDMS sees it offline."""
        d = self._hw(mac)
        d["status"], d["accountStatus"] = 0, 0

    def sync(self, mac: str) -> None:
        """The phone fetched its configuration: it now holds its accounts' current passwords (what a reboot or GDMS's own sync does)."""
        dev = self.devices[_bare(mac)]
        dev["held"] = {idx: self.accounts[aid]["sipAuthenticationPassword"] for idx, aid in dev["lines"].items()}
        dev["isSynchronized"] = 1

    def settings(self, mac: str) -> Dict[str, str]:
        """What GDMS has merged into a device's own settings by XML (a test's view of the speaker's configuration)."""
        return dict(self.device_settings.get(_bare(mac), {}))

    def held(self, mac: str, line: int = 1) -> Optional[str]:
        """The password the phone holds for a line (a test's view of the phone; never in any answer GDMS gives)."""
        return self._hw(mac)["held"].get(line)

    def was_reset(self, mac: str) -> bool:
        return _bare(mac) in self.reset_log

    def advance(self, seconds: float) -> None:
        self.now_ms += int(seconds * 1000)
        self._tick()

    def _hw_or_none(self, mac: str) -> Optional[Dict[str, Any]]:
        m = _bare(mac)
        return self.devices.get(m) or self.graveyard.get(m)

    def _tick(self) -> None:
        """Time passed or a phone connected: a reset waiting for its phone is handed to it once the phone is online (and, if it was offline when the task was
        made, only under `apply_pending_on_connect`) and applied after `reset_latency_s`; any task not finished ends when its window does."""
        for t in self.tasks.values():
            if t["status"] in (3, 4):
                continue
            if not t.get("applied"):
                for mac in t["macs"]:
                    hw = self._hw_or_none(mac)
                    if hw is None or hw["status"] != 1 or not (t["online_at_add"] or self.apply_pending_on_connect):
                        continue
                    if self.now_ms >= max(t["start"], hw.get("connected_at", 0)) + self.reset_latency_s * 1000:
                        if self.fail_reset:
                            t["status"] = 4                              # the phone could not do it: untouched
                        else:
                            t["applied"] = True
                            self._wipe(mac, hw)
                    else:
                        t["status"] = 2                                  # running: the phone has it, not done yet
            if t.get("applied"):
                t["status"] = 3 if (not self.finish_after_window or self.now_ms >= t["end"]) else 2
            elif t["status"] in (1, 2) and self.now_ms >= t["end"]:
                t["status"] = 4                                          # the window ended without the phone taking it
        self._returns()

    def _wipe(self, mac: str, hw: Dict[str, Any]) -> None:
        """A factory reset reached the phone: it forgets every account (its memory is blank) and restarts (offline until it is plugged in or reconnects)."""
        hw["held"], hw["status"], hw["accountStatus"], hw["isSynchronized"] = {}, 0, 0, 0
        hw["wiped_at"], hw["returned"] = self.now_ms, False
        self.reset_log.append(mac)

    def _returns(self) -> None:
        """A wiped phone restarts (`returns_after_reset_s`): online again, and if GDMS still has its device it fetches the lines GDMS holds for it (blank where the line was cleared)."""
        if self.returns_after_reset_s is None:
            return
        for mac, hw in [*self.devices.items(), *self.graveyard.items()]:
            at = hw.get("wiped_at")
            if at is None or hw.get("returned") or self.now_ms < at + self.returns_after_reset_s * 1000:
                continue
            hw["returned"], hw["status"] = True, 1
            if mac in self.devices and hw["lines"]:
                hw["accountStatus"] = 1
                self.sync(mac)

    def notice(self, mac: str, status: int) -> Dict[str, Any]:
        return {"messages": [{"type": 1, "enterpriseId": 48, "projectId": 1, "orgId": self.org_id, "mac": _colon(mac), "statusType": 0,
                              "deviceStatus": status}]}

    # ---- the transport ----

    def __call__(self, method: str, url: str, query: Mapping[str, str], body: Optional[bytes], timeout: float) -> Tuple[int, Any]:
        path = urlparse(url).path
        assert path.startswith("/oapi/"), path
        rest = path[len("/oapi/"):]
        if rest == "oauth/token":
            self.calls.append((method, "oauth/token"))
            return self._token(query)
        version, _, op = rest.partition("/")
        assert version in ("v1.0.0", "v1.1.0"), version
        self.calls.append((method, op))
        for i, (p, how) in enumerate(self.fail):
            if p == op:
                del self.fail[i]
                if how == "down":
                    from app.gdms.errors import GdmsError
                    raise GdmsError(None, "ConnectError", transient=True)
                if how == 500:
                    return 500, None
                if how == 401:
                    return 401, None
                return 200, {"data": "", "msg": "injected", "retCode": how}
        form = _form(body) if isinstance(body, Multipart) else None
        refused = self._check(query, body, form)
        if refused:
            return 200, {"data": "", "msg": "refused", "retCode": refused}
        data = json.loads(body) if (body and form is None) else ({**form[0], **form[1]} if form else {})
        if form is not None and str(data.get("orgId", "")).isdigit():
            data["orgId"] = int(data["orgId"])
        if op not in ACCOUNT_WIDE:
            # Photon's API user has no default organization (verified 2026-12-12): an organization's call without orgId in its body is 14007.
            items = data if isinstance(data, list) else [data]
            if not items or any(x.get("orgId") != self.org_id for x in items):
                return 200, {"data": "", "msg": "account not bind default organization", "retCode": 14007}
        handler = getattr(self, "op_" + op.replace("/", "_"))
        try:
            return 200, {"data": handler(data, query), "msg": "", "retCode": 0}
        except _Refuse as r:
            return 200, {"data": "", "msg": r.msg, "retCode": r.code}

    def _token(self, q: Mapping[str, str]) -> Tuple[int, Any]:
        if q.get("client_id") != self.client_id or q.get("client_secret") != self.client_secret:
            return 401, {"error": "invalid_client", "error_description": "Bad client credentials"}
        if q.get("grant_type") == "password":
            if q.get("username") != self.username or q.get("password") != self.password_hash:
                return 400, {"error": "invalid_grant", "error_description": "Bad credentials"}
        elif q.get("grant_type") == "refresh_token":
            if q.get("refresh_token") not in self.refresh:
                return 400, {"error": "invalid_grant", "error_description": "Invalid refresh token"}
            self.tokens.pop(self.refresh.pop(q["refresh_token"]), None)
        else:
            return 400, {"error": "unsupported_grant_type"}
        tok, ref = str(uuid.uuid4()), str(uuid.uuid4())
        self.tokens[tok] = self.now_ms + self.token_expires_in * 1000
        self.refresh[ref] = tok
        return 200, {"access_token": tok, "token_type": "bearer", "refresh_token": ref, "expires_in": self.token_expires_in, "scope": "read write"}

    def _check(self, q: Mapping[str, str], body: Optional[bytes], form: Optional[Tuple[Dict[str, str], Dict[str, bytes]]] = None) -> Optional[int]:
        if not q.get("signature"):
            return 40000
        if not q.get("timestamp"):
            return 40001
        if abs(int(q["timestamp"]) - self.now_ms) > WINDOW_MS:
            return 40002
        if form is not None:
            if not signing.verify_form(q, form[0], form[1], self.client_id, self.client_secret):
                return 40003
        elif not signing.verify(q, self.client_id, self.client_secret, body):
            return 40003
        if self.tokens.get(q.get("access_token", ""), 0) <= self.now_ms:
            return 403
        return None

    # ---- the operations ----

    def op_org_list(self, _d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        return {"result": [{"id": self.org_id, "organization": "PhotonVox", "description": "", "isDefault": 0, "createTime": 1}],
                "total": 1, "pages": 1, "pageSize": 50, "pageNum": 1}

    def _tree(self, parent: Optional[int]) -> List[Dict[str, Any]]:
        return [{"id": i, "isDefault": 0, "description": s["desc"], "siteName": s["siteName"], "children": self._tree(i)}
                for i, s in sorted(self.sites.items()) if s["parent"] == parent]

    def op_site_list(self, _d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        return {"result": self._tree(None)}

    def op_site_add(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        if not d.get("siteName"):
            raise _Refuse(30017)
        if d.get("parentId") is not None and d["parentId"] not in self.sites:
            raise _Refuse(20005)
        if any(s["siteName"] == d["siteName"] and s["parent"] == d.get("parentId") for s in self.sites.values()):
            raise _Refuse(20008)
        i = self._id()
        self.sites[i] = {"siteName": d["siteName"], "parent": d.get("parentId"), "desc": d.get("siteDesc", "")}
        return {"id": i}

    def _page(self, rows: List[Dict[str, Any]], d: Dict[str, Any]) -> Any:
        size, num = int(d.get("pageSize") or 10), int(d.get("pageNum") or 1)
        pages = max(1, -(-len(rows) // size))
        return {"result": rows[(num - 1) * size:num * size], "total": len(rows), "pages": pages, "pageSize": size, "pageNum": num}

    def op_sip_server_list(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        rows = [{"id": i, "orgId": self.org_id, "serverName": s["serverName"], "sipServer": s["sipServer"],
                 "accountNumber": sum(1 for a in self.accounts.values() if a["sipServerId"] == i), "source": 1} for i, s in sorted(self.servers.items())]
        return self._page(rows, d)

    def op_sip_server_add(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        if not d.get("sipServer"):
            raise _Refuse(31001)
        if not d.get("serverName"):
            raise _Refuse(31053)
        i = self._id()
        self.servers[i] = {"serverName": d["serverName"], "sipServer": d["sipServer"], "outboundProxy": d.get("outboundProxy"),
                           "sipTransport": d.get("sipTransport")}
        return {"id": i, "orgId": self.org_id, "serverName": d["serverName"], "sipServer": d["sipServer"], "accountNumber": 0, "source": 1}

    def op_sip_account_list(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        rows = [{"id": i, "orgId": self.org_id, "sipUserId": a["sipUserId"], "accountName": a["accountName"], "displayName": a["displayName"],
                 "serverName": self.servers[a["sipServerId"]]["serverName"], "sipServer": self.servers[a["sipServerId"]]["sipServer"],
                 "status": 0, "modifyTime": "2026-12-12 10:00", "source": 1} for i, a in sorted(self.accounts.items())]
        return self._page(rows, d)

    def op_sip_account_add_single(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        if d.get("sipServerId") not in self.servers:
            raise _Refuse(31001)
        if not d.get("sipUserId"):
            raise _Refuse(31005)
        if any(a["sipUserId"] == d["sipUserId"] and a["sipServerId"] == d["sipServerId"] for a in self.accounts.values()):
            raise _Refuse(31004)
        i = self._id()
        self.accounts[i] = {k: d.get(k, "") for k in ("sipServerId", "sipUserId", "sipAuthenticationId", "sipAuthenticationPassword",
                                                       "displayName", "accountName", "voiceMailAccessNumber")}
        return {"id": i, **{k: v for k, v in self.accounts[i].items()}}

    def op_sip_account_edit(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        if d.get("id") not in self.accounts:
            raise _Refuse(50025)
        self.accounts[d["id"]].update({k: d[k] for k in ("sipServerId", "sipUserId", "sipAuthenticationId", "sipAuthenticationPassword",
                                                          "displayName", "accountName", "voiceMailAccessNumber") if k in d})
        for mac, dev in self.devices.items():
            if d["id"] in dev["lines"].values():
                if self.push_mode == "immediate":
                    self.sync(mac)
                else:
                    dev["isSynchronized"] = 0
        return {"id": d["id"]}

    def op_sip_account_delete(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        ids = d.get("idList") or []
        if not ids:
            raise _Refuse(31000)
        errors = []
        for i in ids:
            if i in self.account_delete_refusals:
                errors.append({"id": i, "errorMsg": str(self.account_delete_refusals[i])})
                continue
            if self.accounts.pop(i, None) is None:
                errors.append({"id": i, "errorMsg": "50025"})
                continue
            for dev in self.devices.values():
                dev["lines"] = {k: v for k, v in dev["lines"].items() if v != i}
                dev["held"] = {k: v for k, v in dev["held"].items() if k in dev["lines"]}
        return {"total": len(ids), "success": len(ids) - len(errors), "failure": len(errors), "errorIdList": errors}

    def op_task_add(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        kind = d.get("taskType")
        if kind not in (1, 2):
            raise _Refuse(80013)
        if d.get("execType") != 1:
            raise _Refuse(80022)
        macs = [_bare(m) for m in d.get("macList") or []]
        if not macs:
            raise _Refuse(80016)
        for m in macs:
            if m not in self.devices:
                raise _Refuse(30050)
        task_id = self._id()
        task = {"id": task_id, "type": kind, "macs": macs, "name": d.get("taskName", ""), "start": self.now_ms, "end": self.now_ms + TASK_WINDOW_MS,
                "status": 1, "online_at_add": all(self.devices[m]["status"] == 1 for m in macs)}
        self.tasks[task_id] = task
        if kind == 1:
            for m in macs:
                self.sync(m)
            task["status"] = 3
        else:
            self._tick()
        return {"taskId": task_id, "orgId": self.org_id, "taskName": d.get("taskName"), "taskType": kind, "macList": d.get("macList"), "execType": 1}

    def op_task_list(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        self._tick()
        rows = [{"id": t["id"], "taskType": t["type"], "status": t["status"], "startTime": t["start"], "endTime": t["end"], "orgId": self.org_id,
                 "name": t["name"], "creator": "API"} for t in sorted(self.tasks.values(), key=lambda x: x["id"])]
        return self._page(rows, d)

    def _serial_ok(self, mac: str, sn: str) -> bool:
        return bool(re.fullmatch(r"[0-9A-Za-z]{8,24}", sn)) and sn.upper() == self.serials.get(mac, sn).upper()

    def op_device_add(self, d: Any, _q: Mapping[str, str]) -> Any:
        assert isinstance(d, list) and 0 < len(d) <= 100
        errors = []
        for x in d:
            mac = _bare(x.get("mac", ""))
            model = self.models.get(mac, "GRP2602")
            code = None
            if len(mac) != 12:
                code = 50007
            elif mac in self.foreign:
                code = 30011
            elif not self._serial_ok(mac, str(x.get("sn") or "")):
                code = 30010
            elif model in self.unsupported:
                code = 30012
            elif mac in self.devices:
                code = 30007
            elif x.get("siteId") not in self.sites:
                code = 20002
            if code:
                errors.append({**x, "mac": mac, "errorMsg": str(code)})
                continue
            self.devices[mac] = {"orgId": self.org_id, "deviceName": x.get("deviceName", ""), "deviceType": model, "mac": _colon(mac),
                                 "sn": x["sn"], "publicIp": "", "privateip": None, "firmwareVersion": None, "lastTime": None, "status": 0,
                                 "accountStatus": 0, "dnd": 0, "siteId": x["siteId"], "siteName": self.sites[x["siteId"]]["siteName"],
                                 "isSynchronized": 1, "syncFailureMsg": None, "scheduledTask": 0, "lines": {}, "held": {}}
        return {"total": len(d), "success": len(d) - len(errors), "failure": len(errors), "errorDeviceList": errors}

    def op_device_list(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        self._tick()
        want = _bare(d["mac"]) if d.get("mac") else None
        rows = [{k: v for k, v in dev.items() if k not in HARDWARE} for m, dev in sorted(self.devices.items()) if want in (None, m)]
        return self._page(rows, d)

    def op_device_delete(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        errors = []
        for m in d.get("macList") or []:
            dev = self.devices.pop(_bare(m), None)
            if dev is None:
                errors.append({"mac": _bare(m), "errorMsg": "30000"})
                continue
            self.graveyard[_bare(m)] = dev                  # the phone itself is still in its owner's hands, holding what it held
            if self.delete_cancels_pending:
                for t in self.tasks.values():
                    if t["status"] in (1, 2) and not t.get("applied") and _bare(m) in t["macs"]:
                        t["status"] = 4                                 # the task is orphaned: GDMS never hears the phone finish (the real task read 4 after its device was deleted)
        return {"total": len(d.get("macList") or []), "success": len(d.get("macList") or []) - len(errors), "failure": len(errors),
                "errorMacList": errors}

    def op_device_account_configuration(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        dev = self.devices.get(_bare(d.get("mac", "")))
        if dev is None:
            raise _Refuse(30000)
        if not d.get("sipAccountDeviceList"):
            raise _Refuse(50005, "Param invalid")                # the empty list: refused on the real GDMS (2026-12-21)
        assigned = False
        for x in d["sipAccountDeviceList"]:
            if x.get("sipAccountId") is None and "sipAccountId" in x:
                dev["lines"].pop(x["accountIndex"], None)        # the null id: the line is emptied, the account stays, the phone keeps what it holds until it reloads
                self.unassigned.append((_bare(d["mac"]), x["accountIndex"]))
                continue
            if x.get("sipAccountId") not in self.accounts:
                raise _Refuse(31000)
            held = dev["lines"].get(x["accountIndex"])
            if held == x["sipAccountId"]:
                raise _Refuse(31018)
            if held is not None:
                raise _Refuse(31019)
            dev["lines"][x["accountIndex"]] = x["sipAccountId"]
            assigned = True
        if assigned:
            self.sync(d["mac"])                  # a newly assigned line is part of the phone's next configuration, fetched at once (a cleared one is not: the phone reloads later)
        return ""

    def op_device_account_status(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        dev = self.devices.get(_bare(d.get("mac", "")))
        if dev is None:
            raise _Refuse(30000)
        return {"accountStatus": dev["accountStatus"], "sipAccountInfoList": [
            {"account": idx, "sipUserId": self.accounts[aid]["sipUserId"], "serverName": self.servers[self.accounts[aid]["sipServerId"]]["serverName"],
             "sipServer": self.servers[self.accounts[aid]["sipServerId"]]["sipServer"],
             "accountStatus": "Up" if dev["accountStatus"] == 1 else "Disabled", "callStatus": self.call_status.get(_bare(d["mac"]), "Idle"), "dnd": 0}
            for idx, aid in sorted(dev["lines"].items())]}

    def op_device_config_xml(self, d: Dict[str, Any], q: Mapping[str, str]) -> Any:
        mac = _bare(str(d.get("mac", "")))
        if not re.fullmatch(r"[0-9A-F]{12}", mac):
            raise _Refuse(50007, "invalid mac")
        raw = d.get("xml")
        if not isinstance(raw, bytes) or not raw:
            raise _Refuse(32008, "The file not found")
        try:
            root = ElementTree.fromstring(raw)
            if root.tag != "gs_provision" or _bare(root.findtext("mac") or "") != mac:
                raise ValueError("not for this device")
            config = root.find("config")
            values = {c.tag: (c.text or "") for c in (list(config) if config is not None else [])}
        except (ElementTree.ParseError, ValueError):
            raise _Refuse(80002, "xml config format error")
        if mac not in self.devices:
            raise _Refuse(30014, "device mac not exists")
        apply = str(d.get("applyConfig", "false")).lower() == "true"
        self.config_calls.append({"mac": mac, "values": values, "apply": apply, "xml": raw})
        if apply:
            self.device_settings.setdefault(mac, {}).update(values)
            self._configure(mac)
        return ""

    def _configure(self, mac: str) -> None:
        """A device whose settings changed: an online phone takes them at once (`config_reaches`), and GDMS then says so (`isSynchronized`, and the time of its last configuration); any other has
        them waiting. Not known of the real one (docs/PHONE-BUTTONS.md, section 7)."""
        dev = self.devices[mac]
        if dev["status"] == 1 and self.config_reaches:
            dev["isSynchronized"], dev["lastTime"] = 1, f"config {self._id()}"
        else:
            dev["isSynchronized"] = 0

    def op_callback_set_url(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        self.callback = d.get("callbackUrl")
        return ""

    def op_subscribe_save(self, d: Dict[str, Any], _q: Mapping[str, str]) -> Any:
        self.subscription = d
        return ""


class _Refuse(Exception):
    def __init__(self, code: int, msg: str = "refused") -> None:
        self.code, self.msg = code, msg


def _form(body: Multipart) -> Tuple[Dict[str, str], Dict[str, bytes]]:
    """A multipart body's text fields and files, read from the bytes as a server would (the framing the client built, not what it kept in memory)."""
    msg = BytesParser(policy=policy.default).parsebytes(b"MIME-Version: 1.0\r\nContent-Type: " + body.content_type.encode() + b"\r\n\r\n" + bytes(body))
    fields: Dict[str, str] = {}
    files: Dict[str, bytes] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if part.get_filename() is not None:
            files[name] = part.get_payload(decode=True)
        else:
            fields[name] = part.get_content()
    return fields, files


def _bare(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").upper()


def _colon(mac: str) -> str:
    m = _bare(mac)
    return ":".join(m[i:i + 2] for i in range(0, 12, 2))
