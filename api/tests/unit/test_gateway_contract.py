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
from typing import Any, Optional

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jsonschema import Draft202012Validator

from app.engine.agent import sign
from tests.unit.test_calling_contract import VECTORS as CALLING, b64u, b64u_strict, fields, walk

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


def test_every_object_refuses_fields_it_does_not_list_except_the_two_maps():
    for name, schema in SCHEMAS.items():
        for path, node in walk(schema):
            assert "patternProperties" not in node and "unevaluatedProperties" not in node, path
            if "properties" in node and not re.search(r"/(if|then|else)$", path):
                assert node.get("type") == "object" and node.get("additionalProperties") is False, f"{name} {path}"
            if node.get("type") == "object" and "properties" not in node:
                # A map: keys are domains or device ids, values revisions or times.
                assert "propertyNames" in node and isinstance(node.get("additionalProperties"), dict), f"{name} {path}"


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
