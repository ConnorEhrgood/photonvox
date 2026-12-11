"""contract/calling/v1 (docs/A1-PLAN.md P1, §6.1-6.3): the device <-> vox-gateway messages. Every sample is valid and every invalid one is refused
with its field named; no device message can carry a SIP credential; the signing-string vectors reproduce here byte for byte. The gateway's
decoder (gateway/internal/protocol) and the device's guard (packages/calling/src/core/protocol/guard.ts) are held to the same files."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import pathlib
import re
from typing import Any, Dict, Iterable, Iterator, Optional, Set, Tuple
from urllib.parse import urlsplit

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from jsonschema import Draft202012Validator

CONTRACT = pathlib.Path(__file__).resolve().parents[3] / "contract"
ROOT = CONTRACT / "calling/v1"
SCHEMA = json.loads((ROOT / "calling.schema.json").read_text())
VECTORS = json.loads((ROOT / "vectors.json").read_text())
SAMPLES = sorted((ROOT / "samples").glob("*.json"))
INVALID = sorted((ROOT / "invalid").glob("*.json"))
DIRECTIONS = ("to_gateway", "to_device")


def load(p: pathlib.Path) -> Any:
    return json.loads(p.read_text())


def validator(name: Optional[str] = None) -> Draft202012Validator:
    """The whole schema, or one of its $defs with the rest beside it (so its $refs resolve)."""
    schema = SCHEMA if name is None else {"$schema": SCHEMA["$schema"], "$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{name}"}
    return Draft202012Validator(schema)


def defs_by_type(direction: str) -> Dict[str, str]:
    """type -> the $def that message is, among those this side may receive."""
    out = {}
    for ref in SCHEMA["$defs"][direction]["oneOf"]:
        name = ref["$ref"].rsplit("/", 1)[1]
        out[SCHEMA["$defs"][name]["properties"]["type"]["const"]] = name
    return out


def pointer(base: str, key: Any) -> str:
    return f"{base}/" + str(key).replace("~", "~0").replace("/", "~1")


def fields(errors: Iterable[Any], root: Any) -> Set[str]:
    """Every field the errors name, as JSON pointers: a missing or unknown property names the property itself, not its object. A property
    refused by a `false` schema also names itself (jsonschema reports it at its object, so it is found there by identity)."""
    out: Set[str] = set()
    for e in errors:
        base = "".join(pointer("", p) for p in e.absolute_path)
        if e.validator == "required" and isinstance(e.instance, dict):
            out |= {pointer(base, p) for p in e.validator_value if p not in e.instance}
        elif e.validator == "additionalProperties" and isinstance(e.instance, dict):
            out |= {pointer(base, k) for k in e.instance if k not in e.schema.get("properties", {})}
        elif e.validator is None and e.schema is False:
            parent = root
            for p in e.absolute_path:
                parent = parent[p]
            out |= {pointer(base, k) for k, v in parent.items() if v is e.instance}
        else:
            out.add(base)
        out |= fields(e.context or [], root)
    return out


# ---- the schema itself ----

def test_the_schema_is_a_2020_12_schema():
    Draft202012Validator.check_schema(SCHEMA)


def walk(node: Any, path: str = "#") -> Iterator[Tuple[str, Dict[str, Any]]]:
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}/{i}")


def test_every_object_refuses_fields_it_does_not_list():
    for path, node in walk(SCHEMA):
        assert "patternProperties" not in node and "unevaluatedProperties" not in node, path
        if "properties" in node and not re.search(r"/(if|then|else)$", path):
            assert node.get("type") == "object" and node.get("additionalProperties") is False, path


def test_every_message_type_is_in_the_top_level_one_of_and_each_direction_lists_only_messages():
    messages = {r["$ref"].rsplit("/", 1)[1] for r in SCHEMA["oneOf"]}
    for direction in DIRECTIONS:
        assert {r["$ref"].rsplit("/", 1)[1] for r in SCHEMA["$defs"][direction]["oneOf"]} <= messages
    assert {r["$ref"].rsplit("/", 1)[1] for d in DIRECTIONS for r in SCHEMA["$defs"][d]["oneOf"]} == messages
    # cancel is the only type with a different shape each way; bye, reoffer and ack are the same both ways.
    both = set(defs_by_type("to_gateway")) & set(defs_by_type("to_device"))
    assert both == {"cancel", "bye", "reoffer", "ack"}
    assert defs_by_type("to_gateway")["cancel"] == "cancel_request" and defs_by_type("to_device")["cancel"] == "cancel_notice"


FORBIDDEN = ("password", "secret", "authorization", "digest")


def test_no_device_message_can_carry_a_sip_password():
    """Walk every message $def (following $refs) and every property name it allows. None may be a password, secret, Authorization or digest
    field, under any spelling; `credential` appears only inside ice.servers[] (a short-lived TURN credential). Objects allow nothing they do
    not list (test above), so this is everything a frame can carry."""
    defs = SCHEMA["$defs"]
    seen_credential = []

    def visit(node: Any, where: str, stack: Tuple[str, ...]) -> None:
        if isinstance(node, list):
            for v in node:
                visit(v, where, stack)
            return
        if not isinstance(node, dict):
            return
        ref = node.get("$ref")
        if ref:
            name = ref.rsplit("/", 1)[1]
            if name not in stack:
                visit(defs[name], name, stack + (name,))
        for prop in node.get("properties", {}):
            low = prop.lower()
            assert not any(f in low for f in FORBIDDEN) and low != "sip_password", f"{'/'.join(stack)} allows {prop!r}"
            if low == "credential":
                assert where == "ice_server", f"{'/'.join(stack)} allows a credential outside ice.servers[]"
                seen_credential.append(stack)
        for k, v in node.items():
            if k not in ("$ref",):
                visit(v, where, stack)

    for ref in SCHEMA["oneOf"]:
        name = ref["$ref"].rsplit("/", 1)[1]
        visit(defs[name], name, (name,))
    assert seen_credential, "the walk never reached ice.servers[] (so it proves nothing)"
    # ice_server is reached only as an item of ice_config.servers.
    holders = [p for p, n in walk(SCHEMA) if n.get("$ref") == "#/$defs/ice_server"]
    assert holders == ["#/$defs/ice_config/properties/servers/items"]


# ---- samples ----

def test_there_are_samples_of_every_message_each_way():
    have = {(m["type"], d) for p in SAMPLES for m in [load(p)] for d in DIRECTIONS if not list(validator(d).iter_errors(m))}
    want = {(t, d) for d in DIRECTIONS for t in defs_by_type(d)}
    assert want <= have, f"no sample of {sorted(want - have)}"


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_every_sample_is_valid(path):
    msg = load(path)
    assert path.stem.split(".")[0] == msg["type"]
    validator().validate(msg)
    assert any(not list(validator(d).iter_errors(msg)) for d in DIRECTIONS)


@pytest.mark.parametrize("path", INVALID, ids=lambda p: p.stem)
def test_every_invalid_sample_is_refused_with_its_field_named(path):
    case = load(path)
    assert set(case) == {"why", "direction", "field", "message"} and case["direction"] in DIRECTIONS
    msg = case["message"]
    assert list(validator(case["direction"]).iter_errors(msg)), "the side receiving it would accept it"
    name = defs_by_type(case["direction"]).get(msg.get("type")) if isinstance(msg, dict) and isinstance(msg.get("type"), str) else None
    if name is None:
        # Not a message this side receives: the frame, or its type, is the field.
        assert case["field"] in ("", "/type")
        return
    found = fields(validator(name).iter_errors(msg), msg)
    assert case["field"] in found, f"errors name {sorted(found)}"


# ---- vectors (§6.3) ----

def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64u_strict(text: str) -> Optional[bytes]:
    if not re.fullmatch(r"[A-Za-z0-9_-]*", text) or len(text) % 4 == 1:
        return None
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    return raw if b64u(raw) == text else None


def public(spki_b64u: str) -> ec.EllipticCurvePublicKey:
    raw = b64u_strict(spki_b64u)
    assert raw is not None
    k = serialization.load_der_public_key(raw)
    assert isinstance(k, ec.EllipticCurvePublicKey) and isinstance(k.curve, ec.SECP256R1)
    return k


def verify(k: ec.EllipticCurvePublicKey, message: str, sig_b64u: str) -> bool:
    """P1363 only: 64 bytes, r||s. Anything else (DER, short) is refused before cryptography sees it."""
    sig = b64u_strict(sig_b64u)
    if sig is None or len(sig) != 64:
        return False
    try:
        k.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), message.encode(),
                 ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def signing_string(label: str, fields_: Dict[str, Any]) -> str:
    return "\n".join([VECTORS["labels"][label]] + [str(fields_[f]) for f in VECTORS["fields"][label]])


def test_the_labels_and_field_orders_are_the_specs():
    assert VECTORS["labels"] == {"connect": "photonvox-connect.v1", "enroll": "photonvox-enroll.v1", "pair": "photonvox-pair.v1"}
    assert VECTORS["fields"] == {"connect": ["device_id", "nonce", "host"], "enroll": ["tenant_id", "user_key", "key_sha256", "t"],
                                 "pair": ["code", "key_sha256", "t"]}


@pytest.mark.parametrize("name", ["device", "other"])
def test_the_test_only_keys_follow_from_their_labels(name):
    k = VECTORS["keys"][name]
    assert "TEST-ONLY" in k["label"]
    priv = ec.derive_private_key(int.from_bytes(hashlib.sha256(k["label"].encode()).digest(), "big"), ec.SECP256R1())
    assert f"{priv.private_numbers().private_value:064x}" == k["d_hex"]
    loaded = serialization.load_der_private_key(b64u_strict(k["pkcs8"]), None)
    assert loaded.private_numbers() == priv.private_numbers()
    spki = priv.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert b64u(spki) == k["spki"] and len(spki) == 91 and re.fullmatch(r"MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE[A-Za-z0-9_-]{85}[AQgw]", k["spki"])
    assert hashlib.sha256(spki).hexdigest() == k["key_sha256"]
    nums = priv.public_key().public_numbers()
    assert k["jwk"] == {"kty": "EC", "crv": "P-256", "x": b64u(nums.x.to_bytes(32, "big")), "y": b64u(nums.y.to_bytes(32, "big"))}


@pytest.mark.parametrize("case", VECTORS["signatures"], ids=lambda c: c["name"])
def test_every_signature_vector_reproduces(case):
    assert case["string"] == signing_string(case["label"], case["fields"])
    assert case["string"].encode() == case["string"].encode("ascii")      # every field is ASCII: no normalization question
    if case["label"] in ("enroll", "pair"):
        assert case["fields"]["key_sha256"] == VECTORS["keys"]["device"]["key_sha256"] and isinstance(case["fields"]["t"], int)
    k = public(VECTORS["keys"][case["key"]]["spki"])
    assert verify(k, case["string"], case["sig"]) is case["valid"]
    if case["valid"]:
        # RFC 6979: the signer reproduces the signature byte for byte (Go's Sign with a nil random source does too).
        priv = serialization.load_der_private_key(b64u_strict(VECTORS["keys"][case["key"]]["pkcs8"]), None)
        r, s = decode_dss_signature(priv.sign(case["string"].encode(), ec.ECDSA(hashes.SHA256(), deterministic_signing=True)))
        assert b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big")) == case["sig"]
        assert validator("signature").is_valid(case["sig"])
    if case["label"] == "connect":
        assert validator("uuid").is_valid(case["fields"]["device_id"]) and validator("nonce").is_valid(case["fields"]["nonce"])


def test_the_negative_cases_cover_the_plan():
    names = " ".join(c["name"] for c in VECTORS["signatures"] if not c["valid"])
    for needle in ("bit flipped", "DER", "another key", "pair label", "another host"):
        assert needle in names
    assert not validator("signature").is_valid(next(c["sig"] for c in VECTORS["signatures"] if "DER" in c["name"]))


@pytest.mark.parametrize("case", VECTORS["base64url"], ids=lambda c: repr(c["text"]))
def test_base64url_is_strict(case):
    got = b64u_strict(case["text"])
    assert (None if got is None else got.hex()) == case["hex"]


def host_of(url: str) -> str:
    u = urlsplit(url)
    name = u.hostname or ""
    if ":" in name:
        name = f"[{name}]"
    return name if u.port in (None, 443) else f"{name}:{u.port}"


@pytest.mark.parametrize("case", VECTORS["hosts"], ids=lambda c: c["url"])
def test_the_connect_host_comes_from_the_devices_own_url(case):
    assert host_of(case["url"]) == case["host"]


ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(typed: str) -> Optional[str]:
    bare = typed.replace("-", "").replace(" ", "")
    if not re.fullmatch(r"[A-Za-z0-9]{8}", bare):
        return None
    bare = bare.upper()
    return bare if all(c in ALPHABET for c in bare) else None


@pytest.mark.parametrize("case", VECTORS["codes"], ids=lambda c: repr(c["typed"]))
def test_pairing_codes_normalize_the_same_everywhere(case):
    assert normalize_code(case["typed"]) == case["normalized"]


def test_the_vectors_are_what_make_vectors_writes():
    spec = importlib.util.spec_from_file_location("make_vectors", CONTRACT / "make_vectors.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for rel, text in module.build().items():
        assert (CONTRACT / rel).read_text(encoding="utf-8") == text, f"contract/{rel} is stale: run contract/make_vectors.py"
    # The generator's helpers are the ones tested above.
    for case in VECTORS["base64url"]:
        assert (module.b64u_strict(case["text"]) or b"").hex() == (case["hex"] or "")
    assert all(module.host_of(c["url"]) == c["host"] for c in VECTORS["hosts"])
    assert all(module.normalize_code(c["typed"]) == c["normalized"] for c in VECTORS["codes"])
