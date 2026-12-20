"""contract/gateway/v1 (docs/A1-PLAN.md P1, §6.4): vox-api -> vox-gateway. The registry snapshot, the PUT envelope and the admin answers, the
status; the HKDF -> AES-256-GCM seal, the X-PhotonVox-Signature header (made here by app.engine.agent.sign itself, the function P3's client
reuses) and the TURN REST credential, all byte for byte. gateway/internal/protocol's tests hold the Go side to the same files.
test_calling_contract.test_the_vectors_are_what_make_vectors_writes checks this folder's generated files too."""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import pathlib
import re
from typing import Any, Dict, Optional, Tuple

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jsonschema import Draft202012Validator

from app.engine.agent import sign
from tests.unit.test_calling_contract import VECTORS as CALLING, b64u, b64u_strict, fields, loose_places, walk

REPO = pathlib.Path(__file__).resolve().parents[3]
ROOT = REPO / "contract/gateway/v1"
SCHEMAS = {p.name: json.loads(p.read_text()) for p in ROOT.glob("*.schema.json")}
VECTORS = json.loads((ROOT / "vectors.json").read_text())
SAMPLES = sorted((ROOT / "samples").glob("*.json"))
INVALID = sorted((ROOT / "invalid").glob("*.json"))


def load(p: pathlib.Path) -> Any:
    return json.loads(p.read_text())


def validator(schema_file: str, definition: Optional[str] = None) -> Draft202012Validator:
    s = SCHEMAS[schema_file]
    if definition:
        s = {"$schema": s["$schema"], "$defs": s["$defs"], "$ref": f"#/$defs/{definition}"}
    return Draft202012Validator(s)


def test_there_are_exactly_the_three_schemas_and_each_is_2020_12():
    assert set(SCHEMAS) == {"registry.schema.json", "envelope.schema.json", "status.schema.json"}
    for s in SCHEMAS.values():
        Draft202012Validator.check_schema(s)


def test_every_place_is_closed_and_the_only_maps_are_the_two_answers():
    """As the calling contract (loose_places): no object takes a field it does not list, every array has items. The two maps (keys are
    domains or device ids, values revisions or times) are the only objects without a field list."""
    for name, schema in SCHEMAS.items():
        assert loose_places(schema, maps=True) == [], name
    maps = {(name, p) for name, schema in SCHEMAS.items() for p, n in walk(schema) if n.get("type") == "object" and "properties" not in n}
    assert maps == {("envelope.schema.json", "#/$defs/registry_answer/properties/domains"), ("envelope.schema.json", "#/$defs/seen_answer")}


def where(path: pathlib.Path):
    """samples/<schema>[.<def>].<n>.json -> (schema file, def or None)."""
    parts = path.stem.split(".")
    return f"{parts[0]}.schema.json", (parts[1] if len(parts) == 3 else None)


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_every_sample_is_valid(path):
    validator(*where(path)).validate(load(path))


def test_every_answer_and_body_has_a_sample():
    have = {where(p) for p in SAMPLES}
    want = {(f, None) for f in SCHEMAS} | {("envelope.schema.json", d) for d in SCHEMAS["envelope.schema.json"]["$defs"]
                                          if SCHEMAS["envelope.schema.json"]["$defs"][d].get("type") == "object"} | {("status.schema.json", "health")}
    assert want <= have, sorted(want - have)


@pytest.mark.parametrize("path", INVALID, ids=lambda p: p.stem)
def test_every_invalid_document_is_refused_with_its_field_named(path):
    case = load(path)
    assert set(case) <= {"why", "schema", "def", "field", "document"}
    v = validator(case["schema"], case.get("def"))
    found = fields(v.iter_errors(case["document"]), case["document"])
    assert found, "accepted"
    assert case["field"] in found, f"errors name {sorted(found)}"


def test_the_registry_samples_follow_the_plans_rules():
    reg = load(ROOT / "samples/registry.1.json")
    users = {d["user"] for d in reg["devices"] if d["state"] == "active"}
    assert {line["user"] for line in reg["lines"]} == users, "lines are exactly the users with an active device (D5)"
    assert all(d["wake"] == "none" for d in reg["devices"] if d["state"] == "active")
    assert any(line["credential"] is None for line in reg["lines"]) and any(d["state"] == "signed_out" for d in reg["devices"])
    # The devices hold the calling contract's TEST-ONLY keys, so one fixture serves both contracts.
    keys = {d["public_key"] for d in reg["devices"]}
    assert CALLING["keys"]["device"]["spki"] in keys and CALLING["keys"]["other"]["spki"] in keys
    assert reg["devices"][0]["id"] == CALLING["signatures"][0]["fields"]["device_id"]


def test_the_push_sample_wakes_exactly_the_devices_that_carry_a_token_and_no_tombstone():
    """A3 (D14): wake fcm comes with push {kind, token}, wake none never does, a tombstone has neither; the token is a test string; no other
    sample or invalid case holds a token the schema accepts (the invalid cases are what it refuses)."""
    reg = load(ROOT / "samples/registry.3.json")
    active = [d for d in reg["devices"] if d["state"] == "active"]
    assert [d["wake"] for d in active] == ["fcm", "none"]
    assert all(("push" in d) == (d["wake"] == "fcm") for d in active)
    assert all("wake" not in d and "push" not in d for d in reg["devices"] if d["state"] == "signed_out")
    assert active[0]["push"]["token"].startswith("TESTONLY-") and active[0]["platform"] == "android"
    assert {d["wake"] for p in SAMPLES if p.stem.startswith("registry") for d in load(p)["devices"] if d["state"] == "active"} == {"none", "fcm"}
    status = load(ROOT / "samples/status.3.json")
    assert set(status["push"]) == {"enabled", "sent", "canceled", "failed", "retried", "invalid_tokens", "claimed", "unclaimed"}


# ---- rules the schema cannot hold (README "Rules across fields"; semantic/) ----

SEMANTIC = sorted((ROOT / "semantic").glob("*.json"))
CONFIGURED_INSTANCE = load(ROOT / "samples/registry.1.json")["instance_id"]


def first_repeat(items, key) -> Optional[int]:
    seen = set()
    for i, item in enumerate(items):
        if item[key] in seen:
            return i
        seen.add(item[key])
    return None


def judge(held: Dict[str, Any], req: Dict[str, Any]) -> Tuple[int, str, Optional[Dict[str, int]]]:
    """What a gateway configured with the sample's instance answers a request whose envelope and snapshot are schema-valid and whose seal
    opened: (status, the field it refuses, the answer). A reference for P5's internal/registry, in the README's order. An equal revision
    with an identical body (200) needs the held body, which the cases do not carry: none of them has one."""
    current = held.get(req["domain"], {}).get("revision", 0)
    if req["instance_id"] != CONFIGURED_INSTANCE:
        return 403, "/instance_id", None
    if req["revision"] <= current:
        return 409, "/revision", {"current": current}
    if req["method"] == "DELETE":
        return 200, "", {"revision": req["revision"]}
    snap = req["snapshot"]
    for f in ("instance_id", "domain", "revision"):
        if snap[f] != req[f]:
            return 400, f"/snapshot/{f}", None
    for items, key, where in ((snap["devices"], "id", "devices"), (snap["devices"], "public_key", "devices"),
                              (snap["lines"], "user", "lines"), (snap["lines"], "extension", "lines")):
        i = first_repeat(items, key)
        if i is not None:
            return 400, f"/snapshot/{where}/{i}/{key}", None
    line_users = {line["user"] for line in snap["lines"]}
    active_users = {d["user"] for d in snap["devices"] if d["state"] == "active"}
    for i, d in enumerate(snap["devices"]):
        if d["state"] == "active" and d["user"] not in line_users:
            return 400, f"/snapshot/devices/{i}/user", None
    for i, line in enumerate(snap["lines"]):
        if line["user"] not in active_users:
            return 400, f"/snapshot/lines/{i}/user", None
    elsewhere = {d for domain, h in held.items() if domain != req["domain"] and not h.get("deleted") for d in h.get("devices", [])}
    for i, d in enumerate(snap["devices"]):
        if d["id"] in elsewhere:
            return 400, f"/snapshot/devices/{i}/id", None
    return 200, "", {"revision": req["revision"]}


def test_there_are_semantic_cases_of_each_outcome():
    statuses = [load(p)["status"] for p in SEMANTIC]
    assert {200, 400, 403, 409} <= set(statuses) and statuses.count(400) >= 9


@pytest.mark.parametrize("path", SEMANTIC, ids=lambda p: p.stem)
def test_every_semantic_case_is_schema_valid_and_answered_as_it_says(path):
    """Each request passes every schema (so only a rule across fields can refuse it), and the reference judge gives its status, field and
    answer. P5's internal/registry runs the same files."""
    case = load(path)
    assert set(case) <= {"why", "held", "request", "status", "field", "answer"}
    req, held = case["request"], case.get("held", {})
    assert path.stem.split(".")[0] == req["method"].lower()
    body = {"instance_id": req["instance_id"], "revision": req["revision"]}
    if req["method"] == "PUT":
        assert validator("registry.schema.json").is_valid(req["snapshot"]), sorted(e.message for e in validator("registry.schema.json").iter_errors(req["snapshot"]))
        assert validator("envelope.schema.json").is_valid(dict(body, sealed="A" * 38))
    else:
        assert set(req) == {"method", "domain", "instance_id", "revision"}
        assert validator("envelope.schema.json", "delete_body").is_valid(body)
    for domain, h in held.items():
        assert validator("envelope.schema.json", "registry_answer").is_valid({"domains": {domain: h["revision"]}})
        assert set(h) in ({"revision", "devices"}, {"revision", "deleted"}) and h.get("deleted", True) is True
    status, field, answer = judge(held, req)
    assert (status, field) == (case["status"], case.get("field", ""))
    if answer is not None or "answer" in case:
        assert answer == case["answer"]
        validator("envelope.schema.json", "put_answer" if status == 200 else "conflict_answer").validate(answer)


# ---- size (README "Size") ----

PUT_BODY_MAX = 16 * 1024 * 1024
MAX_DEVICES_PER_LINE = 10          # A1-PLAN §8.2: vox-api refuses an 11th active device on a line


def test_every_envelope_the_schema_accepts_fits_the_put_limit():
    longest = {"instance_id": "0" * 36, "revision": 2 ** 53 - 1, "sealed": "A" * SCHEMAS["envelope.schema.json"]["properties"]["sealed"]["maxLength"]}
    assert len(json.dumps(longest, separators=(",", ":"))) <= PUT_BODY_MAX


def test_the_registry_caps_are_what_vox_api_already_allows():
    from app.document.model import PhoneSystem

    props = SCHEMAS["registry.schema.json"]["properties"]
    users = next(m.max_length for m in PhoneSystem.model_fields["users"].metadata if hasattr(m, "max_length"))
    assert props["lines"]["maxItems"] == users
    assert props["devices"]["maxItems"] == users * MAX_DEVICES_PER_LINE


def test_a_snapshot_at_the_schemas_maxima_fits_the_put_limit():
    """A review found 2000 lines with 5000 devices (schema-valid) made a 2.2 MiB PUT, over the old 2 MiB: the gateway would answer 413 and
    keep serving the old snapshot, so revocations stopped reaching it. Here every list is at its cap and every field at its longest, and
    the JSON is escaped as much as Python's default allows (a 4-byte character is 12 bytes, a quote 2)."""
    schema = SCHEMAS["registry.schema.json"]
    n_lines, n_devices = schema["properties"]["lines"]["maxItems"], schema["properties"]["devices"]["maxItems"]
    reg = load(ROOT / "samples/registry.1.json")
    key = reg["devices"][0]["public_key"]
    user = lambda i: f"u{i:039d}"                                               # noqa: E731
    reg.update(domain=("a" * 63 + ".") * 3 + "a" * 61, revision=2 ** 53 - 1)
    reg["lines"] = [{"user": user(i), "extension": str(10000 + i), "name": "\U0001F4DE" * 100, "ring": "everywhere", "credential": '"' * 128}
                    for i in range(n_lines)]
    reg["devices"] = [{"id": f"{i:08x}-0000-4000-8000-000000000000", "user": user(i % n_lines), "platform": "android", "public_key": key}
                      for i in range(n_devices)]
    for i, d in enumerate(reg["devices"]):
        d.update({"wake": "none", "state": "active"} if i < n_lines else {"state": "signed_out", "until": "2027-01-14T00:00:00.000Z"})
    assert validator("registry.schema.json").is_valid(reg), "the maximal snapshot is not schema-valid"
    assert len(reg["domain"]) == 253
    plaintext = json.dumps(reg, separators=(",", ":")).encode()
    nonce = bytes(12)
    aad = f"photonvox-registry.v1\n{reg['instance_id']}\n{reg['domain']}\n{reg['revision']}".encode()
    env = {"instance_id": reg["instance_id"], "revision": reg["revision"],
           "sealed": b64u(nonce + AESGCM(registry_key(secret("current"))).encrypt(nonce, plaintext, aad))}
    assert validator("envelope.schema.json").is_valid(env), f"sealed is {len(env['sealed'])} characters, over the schema's maxLength"
    assert len(json.dumps(env, separators=(",", ":"))) <= PUT_BODY_MAX


# ---- sealing ----

def registry_key(secret: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"photonvox-gateway", info=b"registry.v1").derive(secret.encode())


def secret(name: str) -> str:
    return VECTORS["secrets"][name]


def test_the_secrets_are_public_test_strings_long_enough_for_the_gateway():
    for s in list(VECTORS["secrets"].values()) + [VECTORS["turn"]["secret"]]:
        assert "TEST-ONLY" in s and len(s) >= 32


def test_hkdf_gives_the_registry_key():
    h = VECTORS["hkdf"]
    assert (h["hash"], h["salt"], h["info"], h["length"]) == ("SHA-256", "photonvox-gateway", "registry.v1", 32)
    for name, want in h["keys"].items():
        assert registry_key(secret(name)).hex() == want


def test_sealing_reproduces_byte_for_byte_and_opens():
    s = VECTORS["seal"]
    assert s["aad"] == f"photonvox-registry.v1\n{s['instance_id']}\n{s['domain']}\n{s['revision']}"
    nonce = bytes.fromhex(s["nonce_hex"])
    sealed = b64u(nonce + AESGCM(registry_key(secret(s["secret"]))).encrypt(nonce, s["plaintext"].encode(), s["aad"].encode()))
    assert sealed == s["sealed"]
    raw = b64u_strict(s["sealed"])
    assert AESGCM(registry_key(secret(s["secret"]))).decrypt(raw[:12], raw[12:], s["aad"].encode()).decode() == s["plaintext"]
    # The plaintext is the registry sample, and the envelope sample carries this seal.
    assert json.loads(s["plaintext"]) == load(ROOT / "samples/registry.1.json")
    validator("registry.schema.json").validate(json.loads(s["plaintext"]))
    env = load(ROOT / "samples/envelope.1.json")
    assert env == {"instance_id": s["instance_id"], "revision": s["revision"], "sealed": s["sealed"]}


def open_(case) -> Optional[str]:
    raw = b64u_strict(case["sealed"])
    if raw is None or len(raw) < 28:
        return None
    try:
        return AESGCM(registry_key(secret(case["secret"]))).decrypt(raw[:12], raw[12:], case["aad"].encode()).decode()
    except InvalidTag:
        return None


@pytest.mark.parametrize("case", VECTORS["opens"], ids=lambda c: c["name"])
def test_a_seal_under_the_previous_secret_opens(case):
    assert open_(case) == case["plaintext"]


@pytest.mark.parametrize("case", VECTORS["refused"], ids=lambda c: c["name"])
def test_a_seal_with_anything_changed_does_not_open(case):
    assert open_(case) is None


# ---- the signature header ----

@pytest.mark.parametrize("case", VECTORS["signatures"], ids=lambda c: f"{c['method']} {c['path']}")
def test_vox_apis_own_signer_makes_the_header(case):
    """app.engine.agent.sign is what P3's HttpGateway reuses (A1-PLAN D4): the vector is its output, not a copy of the formula."""
    assert sign(secret(case["secret"]), case["method"], case["path"], case["body"].encode(), case["t"], case["n"]) == case["header"]
    mac = hmac.new(secret(case["secret"]).encode(), f"{case['t']}.{case['n']}.{case['method']}.{case['path']}.".encode() + case["body"].encode(),
                   hashlib.sha256).hexdigest()
    assert case["header"] == f"t={case['t']},n={case['n']},v1={mac}"


def plausible(header: str, now: float) -> bool:
    """A port of agent/vox_agent.py `_parts` (the gateway ports the same): well formed, within ±300 s, a 16-64 lower-case hex nonce."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t, nonce = int(parts["t"]), parts["n"]
        parts["v1"]
    except (ValueError, KeyError):
        return False
    return abs(now - t) <= 300 and re.fullmatch(r"[0-9a-f]{16,64}", nonce) is not None


@pytest.mark.parametrize("case", VECTORS["implausible"] + VECTORS["plausible"], ids=lambda c: c["why"])
def test_a_header_is_judged_before_the_body_is_read(case):
    assert plausible(case["header"], case["now"]) is (case in VECTORS["plausible"])


def vox_agent():
    """agent/vox_agent.py itself, when this checkout has it (the runner; the test container ships only api/ and contract/)."""
    path = REPO / "agent/vox_agent.py"
    if not path.exists():
        pytest.skip("agent/ is not beside api/ here")
    spec = importlib.util.spec_from_file_location("vox_agent_for_vectors", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_vox_agents_own_verify_agrees_with_the_vectors():
    agent = vox_agent()
    for case in VECTORS["signatures"]:
        assert agent.verify(secret(case["secret"]), case["header"], case["method"], case["path"], case["body"].encode(), agent.Replay(), now=case["t"])
        assert not agent.verify(secret("other"), case["header"], case["method"], case["path"], case["body"].encode(), agent.Replay(), now=case["t"])
    for case in VECTORS["implausible"] + VECTORS["plausible"]:
        assert agent.plausible(case["header"], now=case["now"]) is (case in VECTORS["plausible"])


# ---- TURN ----

def test_the_turn_rest_credential():
    t = VECTORS["turn"]
    assert t["username"] == f"{t['now'] + t['ttl_s']}:{t['random_hex']}" and re.fullmatch(r"[0-9a-f]{8}", t["random_hex"])
    assert t["ttl_s"] == 4 * 3600
    assert base64.b64encode(hmac.new(t["secret"].encode(), t["username"].encode(), hashlib.sha1).digest()).decode() == t["credential"]
