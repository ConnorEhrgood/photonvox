"""An in-process stand-in for the part of FreeSWITCH that takes a 911 call through its dial plan: which extension takes it, its actions one after the other, the
bridges to two carriers that are only Python functions. Nothing leaves the process, so 911 may be "dialed" here and nowhere else.

What it does with each action is what FreeSWITCH 1.11.1 and 1.11.5 do, read in their source on 2026-12-23 (mod_dptools.c `set`, `export`, `unset`, `privacy`,
`bridge`; switch_ivr_originate.c `check_per_channel_timeouts`; switch_ivr_bridge.c after a bridge that was never answered; switch_channel.c
`switch_channel_handle_cause`, `switch_channel_api_on`; sofia.c `sofia_handle_sip_i_state`; sofia_glue.c `sofia_glue_sip_cause_to_freeswitch`):
- a leg gets the caller's exported variables; `leg_progress_timeout` ends it (PROGRESS_TIMEOUT) while it has not rung, had sound or been answered; "100 Trying" is
  none of these; 180, 182 and 183 are, 183 without a session description too;
- the leg runs `api_on_media` when its sound begins, `uuid_setvar` on the caller's channel among what it may run;
- a leg nobody answers ends after the caller's `call_timeout` (60 seconds without one: NO_ANSWER), one whose request nobody answers at all after 32 (SIP's own);
- a failure's own reason (`Reason: Q.850;cause=47`) counts instead of its status; a cause FreeSWITCH has no name for is UNKNOWN, and goes by its number;
- a bridge that fails before an answer, sound or not, asks `continue_on_fail` (true, false, or causes by name or number) whether the dial plan goes on;
- a caller who hangs up ends it all.
The staging plan (docs/911-SECOND-WAY-OUT.md) proves the same on the real one, with a stand-in for the number."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

CAUSES = {**{c: "CALL_REJECTED" for c in (401, 402, 403, 407, 603, 608)}, 607: "UNWANTED", 404: "UNALLOCATED_NUMBER", 485: "NO_ROUTE_DESTINATION", 604: "NO_ROUTE_DESTINATION",
          408: "RECOVERY_ON_TIMER_EXPIRE", 504: "RECOVERY_ON_TIMER_EXPIRE", 410: "NUMBER_CHANGED", **{c: "INTERWORKING" for c in (413, 414, 416, 420, 421, 423, 505, 513)},
          480: "NO_USER_RESPONSE", 400: "NORMAL_TEMPORARY_FAILURE", 481: "NORMAL_TEMPORARY_FAILURE", 500: "NORMAL_TEMPORARY_FAILURE", 503: "NORMAL_TEMPORARY_FAILURE",
          486: "USER_BUSY", 600: "USER_BUSY", 484: "INVALID_NUMBER_FORMAT", 488: "INCOMPATIBLE_DESTINATION", 606: "INCOMPATIBLE_DESTINATION", 502: "NETWORK_OUT_OF_ORDER",
          405: "SERVICE_UNAVAILABLE", 406: "SERVICE_NOT_IMPLEMENTED", 415: "SERVICE_NOT_IMPLEMENTED", 501: "SERVICE_NOT_IMPLEMENTED", 482: "EXCHANGE_ROUTING_ERROR",
          483: "EXCHANGE_ROUTING_ERROR", 487: "ORIGINATOR_CANCEL"}
NAMED = {1: "UNALLOCATED_NUMBER", 16: "NORMAL_CLEARING", 17: "USER_BUSY", 19: "NO_ANSWER", 21: "CALL_REJECTED", 31: "NORMAL_UNSPECIFIED", 34: "NORMAL_CIRCUIT_CONGESTION", 38: "NETWORK_OUT_OF_ORDER",
         41: "NORMAL_TEMPORARY_FAILURE", 42: "SWITCH_CONGESTION", 57: "BEARERCAPABILITY_NOTAUTH", 96: "MANDATORY_IE_MISSING", 102: "RECOVERY_ON_TIMER_EXPIRE", 127: "INTERWORKING"}
RINGS, SOUND = (180, 182, "183 without sound"), (183,)
ORIGINATE_S = 60                   # SWITCH_DEFAULT_TIMEOUT: a leg nobody answers
INVITE_S = 32                      # SIP's own patience with a carrier that says nothing at all


@dataclass
class Leg:
    gateway: str
    dialed: str
    at: float
    shown: Optional[str]
    header: Optional[str]                       # sip_cid_type
    hidden: bool
    ended: str = ""


@dataclass
class Call:
    legs: List[Leg] = field(default_factory=list)
    log: List[str] = field(default_factory=list)
    answered_by: Optional[str] = None
    cause: str = ""
    seconds: float = 0.0
    last: Tuple[str, str] = ("", "")            # the call record's last_app and last_arg


# A carrier is a list of (seconds after the INVITE, what it says): a status, "183 without sound", (a status, its own Q.850 reason), or a cause that FreeSWITCH
# gives without sending (GATEWAY_DOWN).
Carrier = Sequence[Tuple[float, Any]]
SILENT: Carrier = ()


def cause_of(says: Any) -> Tuple[str, str]:
    """The cause's name, and its number where the carrier gave its own reason."""
    if isinstance(says, str):
        return says, ""
    if isinstance(says, tuple):
        return NAMED.get(says[1], "UNKNOWN"), str(says[1])
    return CAUSES.get(says, "NORMAL_UNSPECIFIED"), ""


def dial(rows: Sequence[Mapping[str, Any]], number: str, user: Mapping[str, str], carriers: Mapping[str, Carrier], hang_up_at: Optional[float] = None,
         channel: Optional[Mapping[str, str]] = None) -> Call:
    """`rows`: v_dialplans rows; `user`: what the engine's directory puts on the caller's channel; `carriers`: gateway id -> what it says."""
    ch: Dict[str, str] = {"uuid": "a-leg", "user_exists": "false", "destination_number": number, **user, **(channel or {})}
    call, todo = Call(), []
    for r in sorted((r for r in rows if r["dialplan_enabled"] and r["dialplan_context"] != "public"), key=lambda r: r["dialplan_order"]):
        steps = _hunt(ET.fromstring(r["dialplan_xml"]), ch)
        if steps is None:
            continue
        todo += steps
        if r["dialplan_continue"]:
            continue                            # (sets something and lets the hunt go on: what it does runs with the rest)
        _run(todo, ch, call, carriers, hang_up_at)
        call.log.append(f"taken by {r['dialplan_name']}")
        return call
    call.cause = "NO_ROUTE_DESTINATION"
    return call


def _value(text: str, ch: Mapping[str, str]) -> str:
    return re.sub(r"\$\{(\w+)\}", lambda m: ch.get(m.group(1), ""), text)


def _hunt(ext: ET.Element, ch: Dict[str, str]) -> Optional[List[Tuple[str, str]]]:
    steps: List[Tuple[str, str]] = []
    for c in ext.findall("condition"):
        name = c.get("field") or ""
        m = re.search(c.get("expression") or "", _value(name, ch) if "{" in name else ch.get(name, ""))
        brk = c.get("break", "on-false")
        for a in c.findall("action" if m else "anti-action"):
            data = re.sub(r"\$(\d)", lambda g: (m.group(int(g.group(1))) or "") if m else "", a.get("data") or "")
            if a.get("inline"):
                ch[data.partition("=")[0]] = data.partition("=")[2]
            else:
                steps.append((a.get("application") or "", data))
        if m and brk == "on-true":
            break
        if not m and brk == "on-false":
            return None
    return steps


def _run(steps: Sequence[Tuple[str, str]], ch: Dict[str, str], call: Call, carriers: Mapping[str, Carrier], hang_up_at: Optional[float]) -> None:
    for app, raw in steps:
        if call.cause:
            return
        data = _value(raw, ch)
        call.last = (app, data)
        if app == "set":
            ch[data.partition("=")[0]] = data.partition("=")[2]
        elif app == "export":
            name = data.partition("=")[0]
            ch[name] = data.partition("=")[2]
            ch["export_vars"] = ",".join(filter(None, [ch.get("export_vars"), name]))
        elif app == "unset":
            ch.pop(data, None)
        elif app == "privacy":
            ch["(hidden)"] = "" if data == "no" else "1"
        elif app == "log":
            call.log.append(data)
        elif app == "hangup":
            call.cause = data
        elif app == "bridge":
            _bridge(data, ch, call, carriers, hang_up_at)
        else:
            raise AssertionError(f"this switch does not know {app}")
    if not call.cause:
        call.cause = "NORMAL_CLEARING"          # nothing left to do


def _bridge(to: str, ch: Dict[str, str], call: Call, carriers: Mapping[str, Carrier], hang_up_at: Optional[float]) -> None:
    _, _, gateway, dialed = to.split("/")
    b = {n.removeprefix("nolocal:"): ch[n] for n in (ch.get("export_vars") or "").split(",") if n in ch}
    leg = Leg(gateway, dialed, call.seconds, ch.get("effective_caller_id_number"), ch.get("sip_cid_type"), bool(ch.get("(hidden)") or ch.get("sip_h_Privacy")))
    call.legs.append(leg)
    limit, heard, sound, start, rings_s = float(b.get("leg_progress_timeout") or 0), False, False, call.seconds, float(ch.get("call_timeout") or ORIGINATE_S)

    def ends(at: float, cause: str, number: str = "") -> None:
        call.seconds, leg.ended, ch["originate_disposition"] = at, cause, cause
        want = ch.get("continue_on_fail", "")
        if cause == "ORIGINATOR_CANCEL" and hang_up_at is not None and at >= hang_up_at:
            call.cause = cause
        elif want != "true" and not {cause, number or cause} & set(want.split(",")):
            call.cause = cause
    for after, says in [*carriers[gateway], (rings_s, "NO_ANSWER") if carriers[gateway] else (INVITE_S, 408)]:
        at = start + after
        if hang_up_at is not None and at >= hang_up_at:
            return ends(hang_up_at, "ORIGINATOR_CANCEL")
        if limit and not heard and after > limit:                       # (whole seconds in FreeSWITCH: up to one more)
            return ends(start + limit, "PROGRESS_TIMEOUT")
        if not sound and after > rings_s:                               # (with sound the two are connected: no limit any more)
            return ends(start + rings_s, "NO_ANSWER")
        if says == 100:
            continue
        if says in RINGS or says in SOUND or says == 200:
            m = re.fullmatch(r"uuid_setvar (\S+) (\S+) (\S+)", b.get("api_on_media", "")) if says not in RINGS else None
            if m:
                assert m.group(1) == ch["uuid"]
                ch[m.group(2)] = m.group(3)
            heard, sound = True, sound or says in SOUND
            if says == 200:
                call.seconds, leg.ended, call.answered_by, call.cause = at, "answered", gateway, "NORMAL_CLEARING"
                return None
            continue
        if sound and says == "NO_ANSWER":
            call.cause = "STILL CONNECTED"
            return None
        return ends(at, *cause_of(says))
    raise AssertionError("unreachable")
