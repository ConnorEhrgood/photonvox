"""A new FusionPBX domain's standard rows, written by PhotonVox for that domain only. CRITICAL module (100% branch coverage).

FusionPBX gives a domain its standard dial plans (voicemail and paging feature codes, valet parking, caller ID and hold music defaults, ...)
from `upgrade.php --defaults`, which runs every application's defaults for **every** domain on the engine (docs/ENGINE.md, "What --defaults
does": on a copy of HUEPC it added 31 dial plans to it, eavesdrop and intercept among them, and changed 38 of its rows). PhotonVox instead
writes exactly what that command writes for a brand-new domain, and nothing else, through the adapter like every other row.

What it writes is a **contract**, recorded from FusionPBX itself on a scratch engine at the engine's version (engine/scratch/
defaults_contract.py `record`) and pinned here by its sha256: `defaults/fusionpbx-<version>.json`. A FusionPBX upgrade changes the version,
for which there is no contract until one is recorded and reviewed, so domains are not added on that engine until then (`contract_for`
refuses); `defaults_contract.py check` shows what the new version writes differently.

The contract holds FusionPBX's rows with what differs per domain replaced by markers: the domain's uuid and name, the dial plan's own uuid
(in its XML), and `pin_number` values, which FusionPBX makes up for each dial plan (8 random digits: its `security/pin_length` default).
`build` puts a domain back in: ids derived from the domain's uuid and the dial plan's FusionPBX app uuid (so a retry addresses the same
rows), a fresh random PIN for each dial plan that has one. `normalize` takes rows read from an engine back to the contract's form, so
`normalize(build(c, d, n)) == c["dialplans"]` and a recorded domain compares with the contract directly.

Not written, on purpose: FusionPBX's change log of its own saves (`v_database_transactions`, one row per dial plan: PhotonVox audits its own
writes) and the `update_date` FusionPBX touches on each domain's `domain-variables` dial plan at every run (bookkeeping). No file is needed:
voicemail makes its folders as it records (FusionPBX's Lua `mkdir -p`), and vox-agent's `sound` makes the recordings folder.

**Never written: the EXCLUDED dial plans** (Connor, 2026-12-12: the standard features without listen-in). Listen-in proper (eavesdrop,
intercept, group intercept), and the ones that let one person hear, join or take another's calls or audio in other ways, or that the review
was not sure of (call recording, an open conference, the conference transfer, mid-call digit bindings that make a joinable conference,
hot-desk login). `wanted(contract)` is the contract without them: what `manage add-domain` writes for a new domain (since 2026-12-12; until
then every new domain got all 32, eavesdrop and intercept switched on until its first publish switched them off) and what `manage
add-standard-features` adds to a domain that lacks them (app/engine/features.py). The list is checked against every contract by the tests:
a dial plan that runs eavesdrop, intercept, a conference, a recording or a digit binding and is not on it fails them.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import string
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent / "defaults"
# FusionPBX version -> sha256 of its contract file. A contract is added here only after it is recorded on a scratch engine at that version
# and reviewed (docs/ENGINE.md, "The new-domain contract").
CONTRACTS: Dict[str, str] = {
    "5.5.12": "cddf49a0d22b7dc86ede3fe472b9aad6dda1e19799baf1f9b0e7d674723f521f",       # recorded 2026-12-12 (32 dial plans, 335 details)
}
DOMAIN_UUID, DOMAIN_NAME, DIALPLAN_UUID, PIN = "@@DOMAIN_UUID@@", "@@DOMAIN_NAME@@", "@@DIALPLAN_UUID@@", "@@PIN@@"
PIN_LENGTH = 8                      # FusionPBX's default when `security/pin_length` is not set (dialplan.php import)
PIN_RE = re.compile(r"pin_number=[0-9]+")
# The columns of each table the contract holds (FusionPBX's bookkeeping columns are left to the writer: insert_date only).
DIALPLAN_COLUMNS = ("app_uuid", "dialplan_context", "dialplan_name", "dialplan_number", "dialplan_destination", "dialplan_continue",
                    "dialplan_xml", "dialplan_order", "dialplan_enabled", "dialplan_description", "hostname")
DETAIL_COLUMNS = ("dialplan_detail_tag", "dialplan_detail_type", "dialplan_detail_data", "dialplan_detail_break", "dialplan_detail_inline",
                  "dialplan_detail_group", "dialplan_detail_order", "dialplan_detail_enabled")


# FusionPBX's standard per-domain dial plans PhotonVox never writes, by FusionPBX's app uuid (the same in every version): name, and why.
LISTEN_IN = "listen-in"
UNSURE = "not sure: excluded until Connor decides"
EXCLUDED: Dict[str, Tuple[str, str, str]] = {
    "e944af7e-8fcc-429b-a32f-0dcdce1585d8": ("eavesdrop", LISTEN_IN, "*33<extension>: listen to another extension's call"),
    "2b7b2f82-edfe-4339-8cc5-7d0cf36e1e68": ("intercept-ext", LISTEN_IN, "**<extension>: pick up another extension's ringing call"),
    "15332e83-12f5-44d3-8472-633736eb4b9b": ("group-intercept", LISTEN_IN, "*8: pick up a ringing call of one's call group"),
    "43539dd3-d555-4498-835a-3245a0b184ca": ("user_record", UNSURE, "records an extension's calls when FusionPBX's per-extension recording "
                                             "is set: the calls can then be heard by others from FusionPBX's call recordings"),
    "d83d8d76-413b-4a2e-aae0-bedf988833f0": ("record_all", UNSURE, "records every call of the domain when switched on (off by default)"),
    "20617852-b069-4ace-9137-3d6a16588f6f": ("nway_conference", UNSURE, "nway…: a conference anyone who dials the same name joins "
                                             "(off by default)"),
    "04e6a380-a27e-4032-bedf-f5b2249ea54d": ("conf-xfer", UNSURE, "a page's conference transfer: brings other extensions into a "
                                             "conference (off by default)"),
    "7e007a4d-886b-4cdf-81f4-da9eb4689f1c": ("bind_digit_action", UNSURE, "*1 / *3 / *4 during a call; *3 moves the call into conference "
                                             "*30<extension>, which anyone may join with the engine's global *30 (off by default)"),
    "d31d267d-7235-4887-a01b-d59f3a1dfcca": ("provision", UNSURE, "*11 / *12: log a phone in to another extension (its calls ring there) "
                                             "(off by default)"),
}

# What lets one person hear, join or take another's call or audio, as a dial plan runs it: these applications, and these scripts
# (intercept.lua also takes any call whose uuid an INVITE's X-intercept_uuid header names: docs/ENGINE.md). Every contract dial plan that
# matches is EXCLUDED (tests/unit/test_engine_defaults.py); the drift check lists any enabled global dial plan that matches (the engine's
# intercept-ext-polycom `*97<ext>` and nb-conference `*30<n>` on live-a: service.engine_listen_in).
REACH_IN = re.compile(r'application="(eavesdrop|intercept|three_way|conference|record_session|userspy|bind_digit_action)"'
                      r'|uuid_record|data="(eavesdrop|intercept|intercept_group|three_way)\.lua|app\.lua provision')


class ContractError(ValueError):
    """No reviewed contract for this FusionPBX version, or a contract file that is not the one pinned."""


@dataclass(frozen=True)
class Rows:
    """A domain's standard rows, ready for the writer: its dial plans and their details, every one carrying the domain's uuid."""
    domain_uuid: str
    domain_name: str
    dialplans: List[Dict[str, Any]] = field(default_factory=list)
    details: List[Dict[str, Any]] = field(default_factory=list)


def contract_file(version: str) -> Path:
    return HERE / f"fusionpbx-{version}.json"


def contract_for(version: Optional[str], read: Callable[[Path], bytes] = lambda p: p.read_bytes()) -> Dict[str, Any]:
    """The reviewed contract for this FusionPBX version, checked against its pinned sha256; ContractError otherwise."""
    if not version or version not in CONTRACTS:
        raise ContractError(f"no reviewed new-domain contract for FusionPBX {version or '(unknown version)'}: record and review one first "
                            "(engine/scratch/defaults_contract.py)")
    try:
        raw = read(contract_file(version))
    except OSError as e:
        raise ContractError(f"the contract for FusionPBX {version} is missing") from e
    if hashlib.sha256(raw).hexdigest() != CONTRACTS[version]:
        raise ContractError(f"the contract file for FusionPBX {version} is not the reviewed one (sha256 differs)")
    c = json.loads(raw)
    if c.get("fusionpbx") != version:
        raise ContractError(f"the contract file for FusionPBX {version} says it is for {c.get('fusionpbx')}")
    return c


def wanted(contract: Mapping[str, Any]) -> Dict[str, Any]:
    """The contract without the EXCLUDED dial plans: what PhotonVox writes (same shape, its counts recounted)."""
    dps = [d for d in contract["dialplans"] if d["row"]["app_uuid"] not in EXCLUDED]
    return {**contract, "dialplans": dps, "counts": {"dialplans": len(dps), "details": sum(len(d["details"]) for d in dps)}}


def new_pin() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(PIN_LENGTH))


def dialplan_uuid(domain_uuid: str, app_uuid: str) -> str:
    return str(uuid.uuid5(uuid.UUID(domain_uuid), f"fusionpbx-default:{app_uuid}"))


def detail_uuid(domain_uuid: str, app_uuid: str, i: int) -> str:
    return str(uuid.uuid5(uuid.UUID(domain_uuid), f"fusionpbx-default:{app_uuid}:{i}"))


def _fill(v: Any, values: Mapping[str, str]) -> Any:
    if not isinstance(v, str):
        return v
    for marker, value in values.items():
        v = v.replace(marker, value)
    return v


def build(contract: Mapping[str, Any], domain_uuid: str, domain_name: str, pin: Callable[[], str] = new_pin) -> Rows:
    """The contract's rows for one domain. One PIN per dial plan, used wherever that dial plan names it (its XML and its details)."""
    out = Rows(domain_uuid, domain_name)
    for dp in contract["dialplans"]:
        app = dp["row"]["app_uuid"]
        values = {DOMAIN_UUID: domain_uuid, DOMAIN_NAME: domain_name, DIALPLAN_UUID: dialplan_uuid(domain_uuid, app)}
        if any(PIN in str(v) for v in [dp["row"]["dialplan_xml"]] + [d["dialplan_detail_data"] for d in dp["details"]]):
            values[PIN] = pin()
        row = {c: _fill(dp["row"][c], values) for c in DIALPLAN_COLUMNS}
        out.dialplans.append({"dialplan_uuid": values[DIALPLAN_UUID], "domain_uuid": domain_uuid, **row})
        for i, d in enumerate(dp["details"]):
            out.details.append({"dialplan_detail_uuid": detail_uuid(domain_uuid, app, i), "dialplan_uuid": values[DIALPLAN_UUID],
                                "domain_uuid": domain_uuid, **{c: _fill(d[c], values) for c in DETAIL_COLUMNS}})
    return out


def _mark(v: Any, values: Mapping[str, str]) -> Any:
    if not isinstance(v, str):
        return v
    v = PIN_RE.sub(f"pin_number={PIN}", v)
    for value, marker in values.items():
        v = v.replace(value, marker)
    return v


def _plain(v: Any) -> Any:
    """Values as JSON has them, however they were read (psql's JSON or a driver's types)."""
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def normalize(dialplans: Sequence[Mapping[str, Any]], details: Sequence[Mapping[str, Any]], domain_uuid: str,
              domain_name: str) -> List[Dict[str, Any]]:
    """Rows read from an engine (one domain's dial plans and their details) in the contract's form: sorted by FusionPBX app uuid, each dial
    plan's details by group, order, tag, type and data, markers for what differs per domain."""
    out = []
    for dp in sorted(dialplans, key=lambda r: (str(r["app_uuid"]), str(r["dialplan_context"]))):
        values = {str(dp["dialplan_uuid"]): DIALPLAN_UUID, domain_uuid: DOMAIN_UUID, domain_name: DOMAIN_NAME}
        mine = [d for d in details if str(d["dialplan_uuid"]) == str(dp["dialplan_uuid"])]
        mine = sorted(mine, key=lambda d: (int(d["dialplan_detail_group"] or 0), int(d["dialplan_detail_order"] or 0),
                                           str(d["dialplan_detail_tag"]), str(d["dialplan_detail_type"]), str(d["dialplan_detail_data"])))
        out.append({"row": {c: _mark(_plain(dp.get(c)), values) for c in DIALPLAN_COLUMNS},
                    "details": [{c: _mark(_plain(d.get(c)), values) for c in DETAIL_COLUMNS} for d in mine]})
    return out


def compare(found: Sequence[Mapping[str, Any]], contract: Mapping[str, Any]) -> List[str]:
    """What differs between normalized rows and the contract, in sentences (empty: the same)."""
    want = {d["row"]["app_uuid"]: d for d in contract["dialplans"]}
    have = {d["row"]["app_uuid"]: d for d in found}
    out = [f"missing: {want[a]['row']['dialplan_name']} ({a})" for a in sorted(set(want) - set(have))]
    out += [f"not in the contract: {have[a]['row']['dialplan_name']} ({a})" for a in sorted(set(have) - set(want))]
    for a in sorted(set(want) & set(have)):
        w, h = want[a], have[a]
        cols = [c for c in DIALPLAN_COLUMNS if w["row"][c] != h["row"][c]]
        if cols:
            out.append(f"{w['row']['dialplan_name']}: {', '.join(cols)} differ")
        if w["details"] != h["details"]:
            out.append(f"{w['row']['dialplan_name']}: details differ ({len(h['details'])} found, {len(w['details'])} in the contract)")
    return out
