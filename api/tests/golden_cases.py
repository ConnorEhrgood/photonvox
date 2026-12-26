"""The golden cases (docs/CALL-HANDLING-PLAN.md, phase 0): representative documents, what the compiler makes of each (the plan) and what the FusionPBX
builder makes of that plan (every row, the manifest, the cache entries, the meaning of each object), frozen as files in tests/golden/. Any later change
that alters a plan or a row for a document that says nothing new fails tests/unit/test_golden.py, so a feature can change rows only for the setting that
asks for it. The files are regenerated, and the difference reviewed, with `VOX_UPDATE_GOLDEN=1 pytest tests/unit/test_golden.py`.

The cases: the two contract samples, a document that uses every part of the model (`everything`), and a Hickory-shaped one: the importer's reading of
a hand-built domain (tests/takeover_fixture.py, with values set by hand on some extensions as a live church has them), built as an adopted domain
whose publish must write exactly the rows it has."""
from __future__ import annotations

import copy
import json
import pathlib
from dataclasses import replace
from typing import Any, Dict, Mapping, Optional

from app.compiler.compile import CarrierGate, Context, compile_plan
from app.document.model import PhoneSystem
from app.engine import fusionpbx
from app.engine.fusionpbx import Secret
from tests import takeover_fixture as F

TESTS = pathlib.Path(__file__).resolve().parent
GOLDEN = TESTS / "golden"
CONTRACT = TESTS.parents[1] / "contract/phone-system"

S1, S2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
VALID = {S1: {"loc-main"}, S2: {"loc-annex"}}
PS = "0b5e8c1a-0000-4000-8000-000000000001"
DOMAIN_UUID = "0b5e8c1a-0000-4000-8000-0000000000d0"
GATEWAYS = {"htc": "0b5e8c1a-0000-4000-8000-0000000000a1", "upstream-b": "0b5e8c1a-0000-4000-8000-0000000000a2"}
# The contexts the compiler's own tests use (tests/unit/test_compiler.py: the samples' plans were frozen there first), and one with a second time zone.
CTX = Context(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/New_York"},
              upstreams={"national": ["htc"], "international": ["upstream-b", "htc"]}, emergency_gateway="htc", validated_locations=VALID, apps=True)
CTX_EVERYTHING = Context(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/Chicago"},
                         upstreams={"national": ["htc"], "toll_free": ["upstream-b", "htc"], "international": ["upstream-b", "htc"],
                                    "service": ["htc"]}, emergency_gateway="htc", validated_locations=VALID, apps=True, premium_allowed=False,
                         dial_formats={"upstream-b": "nanp10"})

# A phone system on Telnyx's own routes (docs/TELNYX.md): the small office with no international calling, each site's emergency number held through
# the carrier and registered at its site's address. Telnyx's gateway is the engine's own, hand-built one (engine/live/telnyx-gateway.sh's id).
TELNYX_GATEWAYS = {**GATEWAYS, "telnyx": "30b9acea-fc2f-5621-bef1-a22cd9b70c0a"}
TELNYX_HELD = frozenset({"+17245550100", "+17245550110", "+17245550123"})
TELNYX_CTX = Context(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/New_York"},
                     upstreams={"national": ["telnyx"], "toll_free": ["telnyx"], "service": ["telnyx"]}, emergency_gateway="telnyx", validated_locations=VALID,
                     apps=True, carrier_gate=CarrierGate(provider="telnyx", gateway_keys=frozenset({"telnyx"}), known_gateways=frozenset({"htc", "telnyx"}),
                                                         held=TELNYX_HELD, registered={"+17245550100": "hash-main", "+17245550110": "hash-annex"},
                                                         location_hashes={S1: {"loc-main": "hash-main"}, S2: {"loc-annex": "hash-annex"}}))

# The small office where 911 has a second way out (docs/911-SECOND-WAY-OUT.md): from the main office through Telnyx, showing a Telnyx number registered at
# the same address, and from its elevator, which shows a number of its own, through Telnyx with another. The annex has none.
SECOND, LIFT, SECOND_LIFT = "+17245550190", "+17245550180", "+17245550191"
SECOND_GATE = CarrierGate(provider="telnyx", gateway_keys=frozenset({"telnyx"}), known_gateways=frozenset({"htc", "telnyx"}), held=frozenset({SECOND, SECOND_LIFT}),
                          registered={SECOND: "hash-main", SECOND_LIFT: "hash-main"}, location_hashes={S1: {"loc-main": "hash-main"}, S2: {"loc-annex": "hash-annex"}})
SECOND_CTX = replace(CTX, backup_gates={"telnyx": SECOND_GATE})


def second_way_doc() -> Dict[str, Any]:
    d = copy.deepcopy(_doc("small-office"))
    d["users"]["u-lift"] = {"name": "Elevator", "site": S1, "extension": "701", "caller_id": LIFT, "voicemail": False, "emergency_backup": {"carrier": "telnyx", "number": SECOND_LIFT}}
    d["sites"][S1]["emergency_backup"] = {"carrier": "telnyx", "number": SECOND}
    d["numbers"][SECOND] = copy.deepcopy(d["numbers"][d["sites"][S1]["emergency_number"]])
    d["numbers"][LIFT] = {"site": S1, "open": {"user": "u-lift"}}
    d["numbers"][SECOND_LIFT] = {"site": S1, "open": {"user": "u-lift"}}
    return d


# The Hickory-shaped domain: the takeover fixture's site, phone system id and gateway, and what a live church has by hand on some extensions.
HICKORY_SITE = "5c0a0000-0000-4000-8000-0000000000a1"
HICKORY_PS = "5c0a0000-0000-4000-8000-0000000000c1"


def hickory_export() -> Dict[str, Any]:
    """The takeover fixture's domain with values a person set by hand in FusionPBX's screens on some extensions: a ring time, call forwarding on no
    answer and on busy, Do Not Disturb. None of them is in the document (it has no word for them yet): an adopted publish must leave every one as it is."""
    e = F.hand_built()
    ext = {r["extension"]: r for r in e["tables"]["v_extensions"]}
    ext["100"].update(call_timeout=25, forward_no_answer_enabled=True, forward_no_answer_destination="102", forward_busy_enabled=True,
                      forward_busy_destination="*99102")
    ext["101"].update(call_timeout=45, do_not_disturb="false", forward_no_answer_enabled=False, forward_no_answer_destination=None)
    return e


def hickory_import():
    from app.engine import importer
    return importer.import_domain(hickory_export(), HICKORY_SITE)


def hickory_proof() -> Dict[str, Any]:
    """The takeover's proof for the domain, as `manage adopt` keeps it: the document, and the adoption (the live rows, ids, the meanings and the
    fresh rows of the adoption day) that every later publish builds over."""
    from app.engine import takeover
    return takeover.prove(hickory_export(), HICKORY_PS, HICKORY_SITE, "htc")


def hickory_context(doc: PhoneSystem) -> Context:
    return Context(domain=F.DOMAIN, timezones={HICKORY_SITE: "America/New_York"}, upstreams={"national": ["htc"]}, emergency_gateway="htc",
                   assigned_numbers=set(doc.numbers), adopted=True)


def hickory_build(document: Mapping[str, Any], previous=()) -> fusionpbx.Build:
    """The adopted domain's build of `document`, as the next publish makes it: over the adoption of the takeover's proof, so an object `document`
    changes is rebuilt over its live columns and every other one is emitted exactly as the engine has it."""
    a = hickory_proof()["adoption"]
    adoption = fusionpbx.Adoption(objects={k: [tuple(x) for x in v] for k, v in a["objects"].items()}, rows=a["rows"], ids=a["ids"], meanings=a["meanings"],
                                  fresh=a["fresh"])
    doc = PhoneSystem.model_validate(document)
    from app.engine import publish
    t = publish.with_managed(fusionpbx.Target(HICKORY_PS, F.D, {"htc": F.GATEWAY}, adoption=adoption), previous)
    return fusionpbx.build(compile_plan(doc, hickory_context(doc)), t)


def _doc(name: str) -> Dict[str, Any]:
    for folder in (GOLDEN / "docs", CONTRACT):
        for suffix in (".document.json", ".sample.json"):
            f = folder / (name + suffix)
            if f.exists():
                return json.loads(f.read_text())
    raise KeyError(name)


# case -> (the document's file, how it is compiled and built)
CASES = ("small-office", "app-users", "everything", "hickory-shaped", "telnyx-office", "second-way-office")


def plan_and_build(name: str):
    if name == "hickory-shaped":
        doc = PhoneSystem.model_validate(_doc("hickory-shaped"))
        return compile_plan(doc, hickory_context(doc)), hickory_build(_doc("hickory-shaped"))
    if name == "telnyx-office":
        d = copy.deepcopy(_doc("small-office"))
        d["calling"]["international"] = []                      # the carrier's profile is US only: the gate refuses an international country
        doc = PhoneSystem.model_validate(d)
        plan = compile_plan(doc, TELNYX_CTX)
        return plan, fusionpbx.build(plan, fusionpbx.Target(PS, DOMAIN_UUID, TELNYX_GATEWAYS))
    if name == "second-way-office":
        plan = compile_plan(PhoneSystem.model_validate(second_way_doc()), SECOND_CTX)
        return plan, fusionpbx.build(plan, fusionpbx.Target(PS, DOMAIN_UUID, TELNYX_GATEWAYS))
    sample = {"small-office": "small-office", "app-users": "app-users"}.get(name, name)
    doc = PhoneSystem.model_validate(_doc(sample))
    plan = compile_plan(doc, CTX_EVERYTHING if name == "everything" else CTX)
    return plan, fusionpbx.build(plan, fusionpbx.Target(PS, DOMAIN_UUID, GATEWAYS))


def _plain(x: Any) -> Any:
    """A value as the golden files hold it: secrets by kind (the writer generates them), everything else as JSON."""
    return json.loads(json.dumps(x, sort_keys=True, default=lambda v: f"<secret:{'pin' if v == 'pin' else 'sip'}>" if isinstance(v, Secret) else str(v)))


def rows_of(b: fusionpbx.Build) -> Dict[str, Any]:
    return _plain({"rows": b.rows, "manifest": b.manifest(), "meanings": b.meanings, "adopted": b.adopted, "cache": b.cache,
                   "row_cache": {f"{t}:{u}": v for (t, u), v in sorted(b.row_cache.items())}, "features": b.features})


def render(name: str) -> Dict[str, Any]:
    plan, b = plan_and_build(name)
    return {"plan": _plain(plan), "rows": rows_of(b)}


def path(name: str, kind: str) -> pathlib.Path:
    return GOLDEN / f"{name}.{kind}.json"


def write_all() -> None:
    for name in CASES:
        got = render(name)
        for kind in ("plan", "rows"):
            old = json.loads(path(name, kind).read_text()) if path(name, kind).exists() else None
            if old != got[kind]:          # a file that is already right is left as it is; one that changes keeps its indentation (the samples' plans were frozen by test_compiler first)
                indent = len(path(name, kind).read_text().splitlines()[1]) - len(path(name, kind).read_text().splitlines()[1].lstrip()) if old is not None else 1
                path(name, kind).write_text(json.dumps(got[kind], indent=indent, sort_keys=True) + "\n")


if __name__ == "__main__":
    write_all()
