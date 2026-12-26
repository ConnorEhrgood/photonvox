"""Compare a build with what is live on the engine (the takeover's "compile and compare until identical", ARCHITECTURE §17.3).

- `rows_diff`: row by row, column by column: every row the build would write against the live row with the same id. Empty means the publish
  changes nothing. FusionPBX's bookkeeping columns (dates, users) and secrets (which the build never carries) are not compared.
- `behavior`: what a domain's rows do, independent of how they are written: what each number rings, each menu key, each extension's name and
  caller IDs, each voicemail box. Comparing it for the live rows and for a freshly generated build shows whether PhotonVox understood the
  domain (where it differs, regenerating that object would change behavior: the report says so).
Pure: no database.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import re
import uuid
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.engine.fusionpbx import AUDIT, HEARD, HEARD_DATA, KEYS, LAST_SILENT_S, NO_DETOUR, RING_S, TABLES, Build, Secret, emergency_numbers

Rows = Mapping[str, Mapping[str, Any]]          # "table:id" -> row


def stored_norm(v: Any) -> Any:
    """The form a value takes inside a STORED fingerprint (service.extra_hash: the extras and outside baselines in `adoption`). Frozen: a change
    here changes every stored hash and reports every hand-built row as edited. Dates as ISO text, ids as text, JSON text parsed, booleans kept;
    FusionPBX's text switches ("true") stay text."""
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, (uuid.UUID, decimal.Decimal)):
        return str(v)
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return v


def norm(v: Any) -> Any:
    """One form for a value read from PostgreSQL, from JSON, or built, for COMPARING two values now (never stored; see stored_norm): as
    stored_norm, and FusionPBX's text switches read as booleans ("true" is the True PhotonVox builds)."""
    if isinstance(v, str) and v in ("true", "false", "t", "f"):
        return v in ("true", "t")
    return stored_norm(v)


def rows_diff(b: Build, live: Rows) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for table in TABLES:
        for r in b.rows[table]:
            uid = r[KEYS[table]]
            have = live.get(f"{table}:{uid}")
            if have is None:
                out.append({"table": table, "id": uid, "kind": "new row"})
                continue
            cols = sorted(c for c, v in r.items() if c not in AUDIT and not isinstance(v, Secret))
            changed = [c for c in cols if norm(r[c]) != norm(have.get(c))]
            if changed:
                out.append({"table": table, "id": uid, "kind": "changed", "columns": changed,
                            "values": {c: {"live": have.get(c), "build": r[c]} for c in changed}})
    return out


def _resolve(app: Optional[str], data: Optional[str], ext_of: Mapping[str, str], menu_of: Mapping[str, str]) -> str:
    """Where a FusionPBX action sends a call, by identity (an extension's number, a menu's id), not by how it is written."""
    if app == "ivr":
        return f"menu {data}"
    if app != "transfer" or not data:
        return f"{app} {data}"
    dest = data.split(" ")[0]
    if dest in ext_of:
        return f"extension {dest}"
    if dest in menu_of:
        return f"menu {menu_of[dest]}"
    m = re.fullmatch(r"\*99(\d+)", dest)
    if m:
        return f"voicemail {m.group(1)}"
    return f"transfer {dest}"


def behavior(rows: Rows, domain_uuid: str) -> Dict[str, Any]:
    by: Dict[str, List[Mapping[str, Any]]] = {}
    for k, r in rows.items():
        if r.get("domain_uuid") == domain_uuid:
            by.setdefault(k.split(":", 1)[0], []).append(r)
    ext_of = {x["extension"]: x["extension_uuid"] for x in by.get("v_extensions", [])}
    menu_of = {m["ivr_menu_extension"]: m["ivr_menu_uuid"] for m in by.get("v_ivr_menus", [])}
    digits = lambda s: re.sub(r"\D", "", s or "")[-10:]        # noqa: E731
    out: Dict[str, Any] = {"numbers": {}, "extensions": {}, "menus": {}, "voicemail": {}}
    for d in by.get("v_destinations", []):
        out["numbers"][digits((d.get("destination_prefix") or "") + d["destination_number"])] = (
            _resolve(d.get("destination_app"), d.get("destination_data"), ext_of, menu_of) if d.get("destination_enabled") else "disabled")
    for x in by.get("v_extensions", []):
        # 911 shows the emergency caller ID, or the outbound one when none is set (FusionPBX's emergency route)
        out["extensions"][x["extension"]] = {"name": x.get("effective_caller_id_name"), "outbound": digits(x.get("outbound_caller_id_number")),
                                             "911": digits(x.get("emergency_caller_id_number") or x.get("outbound_caller_id_number")),
                                             "enabled": bool(x.get("enabled"))}
    for v in by.get("v_voicemails", []):
        out["voicemail"][v["voicemail_id"]] = {"enabled": bool(v.get("voicemail_enabled")), "email": v.get("voicemail_mail_to") or None}
    opts = by.get("v_ivr_menu_options", [])
    for m in by.get("v_ivr_menus", []):
        keys = {}
        for o in opts:
            if o["ivr_menu_uuid"] == m["ivr_menu_uuid"] and o.get("ivr_menu_option_enabled"):
                app, _, data = (o.get("ivr_menu_option_param") or o.get("ivr_menu_option_action") or "").partition(" ")
                keys[o["ivr_menu_option_digits"]] = _resolve(app, data, ext_of, menu_of)
        out["menus"][m["ivr_menu_uuid"]] = {"keys": keys, "greeting": m.get("ivr_menu_greet_long"),
                                            "exit": _resolve(m.get("ivr_menu_exit_app"), m.get("ivr_menu_exit_data"), ext_of, menu_of)
                                            if m.get("ivr_menu_exit_app") not in (None, "", "hangup") else None}
    return out


def behavior_diff(live: Mapping[str, Any], built: Mapping[str, Any]) -> List[str]:
    """What a freshly generated build would do differently, in words."""
    out: List[str] = []
    for part in ("numbers", "extensions", "voicemail", "menus"):
        a, b = live.get(part, {}), built.get(part, {})
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                label = k[-4:] if part == "numbers" else (k if part != "menus" else "the menu")
                out.append(f"{part} {label}: live {_short(a.get(k))}, regenerated {_short(b.get(k))}")
    return out


def _short(v: Any) -> str:
    s = json.dumps(v, sort_keys=True, default=str)
    return re.sub(r"\d{10}", lambda m: "…" + m.group(0)[-4:], s)


def live_rows(export: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The export's rows of the managed tables, keyed "table:id"."""
    out: Dict[str, Dict[str, Any]] = {}
    for table in TABLES:
        for r in export["tables"].get(table) or []:
            out[f"{table}:{r[KEYS[table]]}"] = r
    return out


def as_rows(b: Build) -> Dict[str, Dict[str, Any]]:
    return {f"{t}:{r[KEYS[t]]}": r for t in TABLES for r in b.rows[t]}


def summary(diff: List[Dict[str, Any]]) -> Tuple[int, int]:
    return sum(1 for d in diff if d["kind"] == "new row"), sum(1 for d in diff if d["kind"] == "changed")


# ---- calls out, evaluated by reading the dial plans (never by calling) -----------------------------------------------------------------------

PROBES = ("2125550123", "12125550123", "+12125550123", "8005550100", "18005550100", "9005550100", "7249765100", "8765550100", "2425550100",
          "8095550100", "3405550100", "7875550100", "211", "411", "511", "611", "711", "811", "988", "311", "011442079460000", "911", "933", "9911")

# What a phone system's people may dial, and what each form should do: the forms the outside-line prefix touches (docs/ENGINE.md, "HUEPC: 911
# with a 9"). Each is (digits, what it is). `forms_diff` reports a change by these, so a change to the prefix is read form by form.
FORMS = (
    ("911", "911"), ("933", "933 address read-back"), ("9911", "9 + 911"), ("9933", "9 + 933"), ("8911", "8 + 911"), ("8933", "8 + 933"),
    ("99911", "9 9 + 911 (not a form)"), ("91911", "9 1 + 911 (not a form)"),
    ("2125550123", "ten digits"), ("12125550123", "1 + ten digits"), ("+12125550123", "+1 + ten digits"), ("5550123", "seven digits"),
    ("92125550123", "9 + ten digits"), ("912125550123", "9 + 1 + ten digits"),
    ("95550123", "9 + seven digits"), ("82125550123", "8 + ten digits"),
    ("8005550100", "toll-free"), ("18005550100", "1 + toll-free"), ("98005550100", "9 + toll-free"),
    ("9005550100", "premium 900"), ("99005550100", "9 + premium 900"), ("7249765100", "premium NXX-976"), ("97249765100", "9 + premium NXX-976"),
    ("8765550100", "Caribbean (Jamaica)"), ("98765550100", "9 + Caribbean"), ("3405550100", "USVI (national)"), ("7875550100", "Puerto Rico (national)"),
    ("988", "988"), ("9988", "9 + 988"), ("711", "711"), ("9711", "9 + 711"), ("311", "311"), ("9311", "9 + 311"),
    ("411", "411"), ("9411", "9 + 411"), ("211", "211"), ("9211", "9 + 211"), ("511", "511"), ("9511", "9 + 511"), ("611", "611"), ("9611", "9 + 611"),
    ("811", "811"), ("9811", "9 + 811"),
    ("011442079460000", "international (UK)"), ("9011442079460000", "9 + international"), ("+442079460000", "+ international"),
    ("100", "extension 100"), ("102", "extension 102"), ("701", "extension 701 (elevator)"), ("900", "the main menu"),
    ("9100", "9 + extension 100"), ("9900", "9 + the main menu"), ("*97", "voicemail"), ("*732", "recordings"), ("*9195", "echo test"),
    ("*870", "redial"), ("*9411", "recent calls"), ("*67911", "hide caller ID, 911"), ("*679911", "hide caller ID, 9 + 911"),
)


# FusionPBX's global `user_exists` dial plan (order 10) sets ${user_exists}; a dial plan FreeSWITCH reaches before it sees it empty on a call's
# first hunt (found 2026-12-12 on the restored copy of the live engine: HUEPC's hand-built Emergency-911, order 5, tests it). On a transfer
# within the context (redial *870, *67, is_transfer, speed dial *0, a blind transfer) the channel keeps the value of the hunt before, so such a
# dial plan does take the call then ("false" after a number that is no user): `outbound` reports both.
USER_EXISTS_ORDER = 10
# FusionPBX runs a domain's calls through these contexts too, whatever domain a row carries (dialplan.lua).
GLOBAL_CONTEXTS = ("global", "${domain_name}")


# FusionPBX's global `call_direction` dial plan (order 22) sets ${call_direction}; a dial plan ordered after it sees "outbound" or "inbound"
# there, which this model has no value for.
CALL_DIRECTION_ORDER = 22


def _cond_value(field: str, number: str, caller: str, toll_allow: str, known: bool = True, emergency_id: str = "") -> str:
    return {"destination_number": number, "caller_id_number": caller, "${user_exists}": "false" if known else "", "${call_direction}": "",
            "${toll_allow}": toll_allow, "${photonvox_synthetic}": "", "${loopback_leg}": "", "${emergency_caller_id_number}": emergency_id}.get(field, "")


# Digits no emergency number looks like: a condition on destination_number that also holds for one of these is about every number, not about
# this one (FusionPBX's standard dial plans match `^(\d+)$` and the like).
GENERIC_PROBES = ("2125550123", "7245550100")


def _names(ext: Any, number: str) -> bool:
    """Whether this dial plan is about this number: one of its destination_number conditions holds for it and not for the numbers in
    GENERIC_PROBES. Only such a dial plan is read as taking the call on a condition the model cannot value (`_modeled`): a dial plan about
    every number (FusionPBX's call-forward, follow-me and the like gate on what was set for the called user, and a number that is no user
    leaves that empty) would otherwise be read as carrying every call, and no engine would ever pass."""
    for cond in ext.findall("condition"):
        if cond.get("field") != "destination_number":
            continue
        try:
            if re.search(cond.get("expression") or "", number) and not any(re.search(cond.get("expression") or "", g) for g in GENERIC_PROBES):
                return True
        except re.error:
            continue
    return False


def _modeled(field: str, order: int) -> bool:
    """Whether `_cond_value` knows what FreeSWITCH holds in this field when a dial plan of this order is reached: the fields it names, and
    ${call_direction} for a dial plan ordered before the one that sets it. Any other field (a SIP header, a variable some earlier dial plan or
    the carrier's leg set) it reads as empty, which for an `outbound` reading is a guess."""
    return field in ("destination_number", "caller_id_number", "${user_exists}", "${toll_allow}", "${photonvox_synthetic}", "${loopback_leg}",
                     "${emergency_caller_id_number}") or (
        field == "${call_direction}" and order <= CALL_DIRECTION_ORDER)


def _evaluate(xml: str, number: str, caller: str, toll_allow: str, known: bool = True, raw: bool = False,
              assumed: Optional[List[str]] = None, order: int = 0, emergency_id: str = "", steps: Optional[List[str]] = None) -> Optional[str]:
    """What one FusionPBX dial plan (extension XML) does with a call out, or None when it does not take it: conditions in order, a failing one
    ends the extension unless break="never"; break="on-true" ends it at the first that holds (the block route's categories). A bridge reads
    "bridge gateway/…/<number sent>", or with `raw` the gateway as the row names it.
    With `assumed` (a list, for the emergency read) the reading errs toward taking the call, as fusionpbx.answers() does, for a dial plan that
    is about this number (`_names`): a condition on a field this model cannot value (`_modeled`) holds, its field appended to `assumed`, and
    a dial plan that continues is read like any other (it carries the call when it has a bridge, a transfer, a hangup or a respond). A dial
    plan about no number in particular is read as before. `steps`: a list that gets everything the dial plan does with the call, in order."""
    import xml.etree.ElementTree as ET
    try:
        ext = ET.fromstring(xml)
    except ET.ParseError:
        return None
    if assumed is not None and not _names(ext, number):
        assumed = None                              # about every number, or another: read as `outbound` reads it
    if ext.get("continue") == "true" and assumed is None:
        return None                                 # sets variables and lets the call go on (call_direction)
    done: List[str] = []
    variables: Dict[str, str] = {}
    for cond in ext.findall("condition"):
        field, expr, brk = cond.get("field"), cond.get("expression"), cond.get("break", "on-false")
        m = None
        if field is None and expr is None:
            ok = True
        elif assumed is not None and not _modeled(field or "", order):
            ok = True
            assumed.append(field or "")
        else:
            try:
                m = re.search(expr or "", _cond_value(field or "", number, caller, toll_allow, known, emergency_id))
            except re.error:
                m = None
            ok = m is not None
        if ok:
            for a in cond.findall("action"):
                # As FreeSWITCH does: $1… are this condition's captures; ${name} a variable an earlier action set.
                data = re.sub(r"\$(\d)", lambda g: (m.group(int(g.group(1))) or "") if m and int(g.group(1)) <= (m.re.groups or 0) else "", a.get("data") or "")
                data = re.sub(r"\$\{(\w+)\}", lambda g: variables.get(g.group(1), g.group(0)), data)
                if a.get("application") in ("set", "export") and "=" in data:
                    k, _, v = data.partition("=")
                    variables[k] = v
                done.append(f"{a.get('application')} {data}".strip())
            if brk == "on-true":
                break
        elif brk == "on-false":
            return None
    effect = [d for d in done if d.split(" ")[0] in ("bridge", "hangup", "transfer", "respond")]
    if not effect:
        return None
    e = effect[0]
    if steps is not None:
        steps.extend(done)
    if e.startswith("bridge") and not raw:
        return "bridge " + re.sub(r"sofia/gateway/[0-9a-f-]{36}/", "gateway/…/", e.split(" ", 1)[1])
    return e


def _plans(rows: Rows, domain_uuid: str, domain_name: str) -> List[Mapping[str, Any]]:
    """The enabled dial plans a call of the domain meets, in the order FreeSWITCH tries them: the domain's own, public-less, and the engine's
    global ones."""
    return sorted((r for k, r in rows.items() if k.startswith("v_dialplans:") and r.get("dialplan_enabled") in (True, "true", "t")
                   and ((r.get("domain_uuid") == domain_uuid and r.get("dialplan_context") == domain_name)
                        or r.get("dialplan_context") in GLOBAL_CONTEXTS)),
                  key=lambda r: (int(r.get("dialplan_order") or 0), r.get("dialplan_name") or ""))


def _caller(rows: Rows, domain_uuid: str, caller: str) -> Tuple[str, str]:
    """What the engine's directory puts on a call of this extension, as far as a dial plan of PhotonVox's asks: its call classes, its 911 number."""
    ext = next((r for k, r in rows.items() if k.startswith("v_extensions:") and r.get("extension") == caller and r.get("domain_uuid") == domain_uuid), {})
    return ext.get("toll_allow") or "", ext.get("emergency_caller_id_number") or ""


def takes(plans: List[Mapping[str, Any]], number: str, caller: str, toll_allow: str, transfer: bool, raw: bool = False,
          assumed: Optional[List[str]] = None, emergency_id: str = "", steps: Optional[List[str]] = None) -> Optional[Tuple[str, Any, str]]:
    """The first of these dial plans that takes a call out to `number`: (its name, its order, what it does); None when none does. One ordered
    before FusionPBX's global user_exists sees ${user_exists} empty, as FreeSWITCH does on a call's first hunt; on a `transfer` within the
    domain it holds the last number's value (USER_EXISTS_ORDER). With `assumed` the reading errs toward taking (`_evaluate`), and the
    conditions the taking dial plan was read as holding without knowing are appended there, as "<name> (order N): <field>"."""
    for p in plans:
        order = int(p.get("dialplan_order") or 0)
        mine: Optional[List[str]] = None if assumed is None else []
        got = _evaluate(p.get("dialplan_xml") or "", number, caller, toll_allow, transfer or order > USER_EXISTS_ORDER, raw, mine, order, emergency_id, steps)
        if got:
            if assumed is not None and mine:
                assumed.extend(f"{p.get('dialplan_name')} (order {p.get('dialplan_order')}): {f}" for f in dict.fromkeys(mine))
            return str(p.get("dialplan_name")), p.get("dialplan_order"), got
    return None


def outbound(rows: Rows, domain_uuid: str, domain_name: str, caller: str, numbers: Tuple[str, ...] = PROBES) -> Dict[str, str]:
    """For each number, the dial plan that takes a call to it from extension `caller` (with that extension's call classes) and what it does,
    from the domain's enabled dial plans and the engine's global ones among `rows`, in their order (one ordered before FusionPBX's global
    user_exists sees ${user_exists} empty, as FreeSWITCH does on the call's first hunt). Where a transfer within the domain would land the
    same number elsewhere (${user_exists} then "false": see USER_EXISTS_ORDER), that is said too. Read only."""
    plans, (toll, shows) = _plans(rows, domain_uuid, domain_name), _caller(rows, domain_uuid, caller)

    def first(n: str, transfer: bool) -> str:
        got = takes(plans, n, caller, toll, transfer, emergency_id=shows)
        return f"{got[0]} (order {got[1]}): {got[2]}" if got else "no route (the call fails)"

    out: Dict[str, str] = {}
    for n in numbers:
        hunt, again = first(n, False), first(n, True)
        out[n] = hunt if hunt == again else f"{hunt}; on a transfer within the domain: {again}"
    return out


def forms_diff(before: Mapping[str, str], after: Mapping[str, str]) -> Dict[str, Any]:
    """Two readings of `outbound` over the same forms, form by form: those that changed (what each was, now and after) and those that did not
    (where each goes), by the words of FORMS."""
    what = dict(FORMS)
    changed = {n: {"what": what.get(n, n), "now": before[n], "after": after.get(n)} for n in before if before[n] != after.get(n)}
    return {"forms": len(before), "changed": changed, "unchanged": {n: before[n] for n in before if n not in changed}}


def _both_ways(steps: List[str], r: Mapping[str, Any], gateways: Mapping[str, str], code: str) -> bool:
    """Whether a dial plan does with a 911 call what the plan's second way out says: the two bridges, in order, and at each what the call then shows, may
    go on after and is held to; the caller's number hidden at neither. Whatever else was set in between counts as it stands at the bridge."""
    now: Dict[str, str] = {}
    ways = []
    for step in steps:
        app, _, data = step.partition(" ")
        if app in ("set", "export"):
            now[data.partition("=")[0]] = data.partition("=")[2]
        elif app == "unset":
            now[data] = ""
        elif app == "privacy":
            now["(privacy)"] = data
        elif app == "bridge":
            ways.append((data, now.get("effective_caller_id_number"), now.get("continue_on_fail"), now.get("nolocal:leg_progress_timeout"), now.get("call_timeout"),
                         now.get(f"nolocal:{HEARD}") or "", now.get(f"nolocal:{NO_DETOUR}") or "", now.get("sip_h_Privacy"), now.get("(privacy)")))
    want = [(f"sofia/gateway/{gateways.get(leg['gateway'])}/{code}", leg["caller_id"], "false" if i else "true", str(LAST_SILENT_S if i else r["answer_within_s"]), str(RING_S),
             "" if i else HEARD_DATA, "" if i else "true", "", "no") for i, leg in enumerate(r["legs"])]
    return ways == want


def emergency_live(rows: Rows, domain_uuid: str, domain_name: str, plan: Mapping[str, Any], gateways: Mapping[str, str]) -> List[Dict[str, Any]]:
    """911 and 933 as the engine's own dial plans would take them, from every extension of the domain, on a call's first hunt and on any
    transfer within the domain: every form people dial (the number alone, or behind an 8 or a 9, at every site) must be taken by
    photonvox.emergency, and by nothing before it, sending exactly the emergency number; for an extension whose 911 number has a second way out, by that
    number's own route, whose two ways must be the plan's (`_both_ways`). Read only, never called. One result per number, in
    the checks' shape (kind "emergency, live read").
    What `fusionpbx.emergency_read` cannot see: a hand-built dial plan ordered before the emergency route (docs/ENGINE.md, "What actually
    carries 911 on HUEPC"). It errs toward finding a dial plan that takes the call (`takes` with `assumed`): a condition on a field this model
    cannot value counts as holding, and the failure says so; and a domain with no enabled extension fails every form, since no caller was
    read."""
    emergency = next(r for r in plan["outbound_routes"] if r["key"] == "emergency")
    backups = {r["for"]: r for r in plan.get("emergency_backups", [])}
    gw = gateways.get(emergency["gateways"][0])
    plans = _plans(rows, domain_uuid, domain_name)
    callers = sorted(((r["extension"], r.get("toll_allow") or "", r.get("emergency_caller_id_number") or "") for k, r in rows.items() if k.startswith("v_extensions:")
                      and r.get("domain_uuid") == domain_uuid and r.get("enabled") in (True, "true", "t") and r.get("extension")))
    out: List[Dict[str, Any]] = []
    for n in emergency_numbers(plan):
        problem = "" if callers else "no enabled extension in the domain: no caller was read"
        for caller, toll, shows in callers:
            backup = backups.get(shows)
            for transfer in (False, True):
                notes: List[str] = []
                steps: List[str] = []
                got = takes(plans, n, caller, toll, transfer, raw=True, assumed=notes, emergency_id=shows, steps=steps)
                if backup is None:
                    right = got is not None and got[0] == "photonvox.emergency" and got[2] == f"bridge sofia/gateway/{gw}/{n[-3:]}"
                else:
                    right = got is not None and got[0] == f"photonvox.{backup['key']}" and _both_ways(steps, backup, gateways, n[-3:])
                if not right and not problem:
                    problem = (f"extension {caller}{', on a transfer' if transfer else ''}: "
                               + (f"{got[0]} (order {got[1]}): {re.sub(r'sofia/gateway/[0-9a-f-]{36}/', 'gateway/…/', got[2])}" if got else "no dial plan")
                               + (", without the second way out the plan gives it" if backup is not None else "")
                               + (f" (read as taking the call, on conditions this read cannot value: {'; '.join(notes)})" if notes else ""))
        out.append({"kind": "emergency, live read", "number": n, "expect": ["only the emergency route (photonvox.emergency)"],
                    "got": problem or "only the emergency route (photonvox.emergency)", "ok": not problem})
    return out
