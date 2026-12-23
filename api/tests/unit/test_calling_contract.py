"""contract/calling/v1 (docs/A1-PLAN.md P1, §6.1-6.3): the device <-> vox-gateway messages. Every sample is valid and every invalid one is refused
with its field named; no device message can carry a SIP credential; the signing-string vectors reproduce here byte for byte. The gateway's
decoder (gateway/internal/protocol) and the device's guard (packages/calling/src/core/protocol/guard.ts) are held to the same files."""
from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import json
import pathlib
import re
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple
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


KNOWN_KEYWORDS = {"$schema", "$id", "title", "description", "$defs", "$ref", "oneOf", "type", "properties", "required", "additionalProperties",
                  "propertyNames", "if", "then", "else", "enum", "const", "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems",
                  "maxItems", "uniqueItems", "items"}
SCALARS = {"string", "integer", "number", "boolean", "null"}
DISPATCHERS = {"#/$defs/result"}


def loose_places(schema: Dict[str, Any], dispatchers: Iterable[str] = (), maps: bool = False) -> List[str]:
    """Every place where a document could carry something no rule names, as "<path>: why"; [] for a closed schema. A closed node is `false`,
    a $ref (the $def it names is walked in its own right), a oneOf of closed nodes, an enum or const of plain values, a scalar type, an array
    with closed `items`, or an object that refuses fields it does not list (`additionalProperties: false`, its properties closed). The two
    exceptions are named: a dispatcher (`dispatchers`, an object told apart by a field, each if/then/else branch a $ref to a $def that closes
    it) and, with `maps`, an object whose keys follow `propertyNames` and whose values follow a closed `additionalProperties`. A keyword
    this walk does not know is a loose place too, so it is taught before it is trusted. if/then/else beside `additionalProperties: false`
    only narrow, so they are not walked."""
    out: List[str] = []

    def dispatcher(n: Dict[str, Any], path: str) -> None:
        while True:
            if set(n) - {"type", "description", "if", "then", "else"} or set(n.get("if", {})) != {"required"} or set(n.get("then", {})) != {"$ref"}:
                out.append(f"{path}: a dispatcher branch that is not `if: {{required}}, then: {{$ref}}`")
                return
            n, path = n.get("else", {}), f"{path}/else"
            if set(n) == {"$ref"}:
                return

    def node(n: Any, path: str) -> None:
        if n is False:
            return
        if not isinstance(n, dict):
            out.append(f"{path}: {n!r} takes anything")
            return
        if set(n) - KNOWN_KEYWORDS:
            out.append(f"{path}: keywords this walk does not know: {sorted(set(n) - KNOWN_KEYWORDS)}")
        for name, d in n.get("$defs", {}).items():
            node(d, f"{path}/$defs/{name}")
        if "$ref" in n:
            return
        if "oneOf" in n:
            for i, v in enumerate(n["oneOf"]):
                node(v, f"{path}/oneOf/{i}")
            return
        if path in dispatchers:
            dispatcher(n, path)
            return
        if "enum" in n or "const" in n:
            if not all(v is None or isinstance(v, (str, int, float, bool)) for v in n.get("enum", [n.get("const")])):
                out.append(f"{path}: an enum or const that is not plain values")
            return
        types = set(n["type"]) if isinstance(n.get("type"), list) else {n.get("type")}
        if types - SCALARS - {"object", "array"}:
            out.append(f"{path}: no type, or one this walk does not know: {n.get('type')!r}")
        if "object" in types:
            if "properties" in n or n.get("additionalProperties") is False:
                if n.get("additionalProperties") is not False:
                    out.append(f"{path}: an object that does not refuse fields it does not list")
                for k, v in n.get("properties", {}).items():
                    node(v, f"{path}/properties/{k}")
            elif maps and "propertyNames" in n and isinstance(n.get("additionalProperties"), dict):
                node(n["propertyNames"], f"{path}/propertyNames")
                node(n["additionalProperties"], f"{path}/additionalProperties")
            else:
                out.append(f"{path}: an object that lists no fields, so it takes any")
        if "array" in types:
            if "items" in n:
                node(n["items"], f"{path}/items")
            else:
                out.append(f"{path}: an array without items, so it takes anything")

    node(schema, "#")
    return out


def test_every_place_in_the_schema_is_closed():
    """No object takes a field it does not list, at any depth: the ground test_no_device_message_can_carry_a_sip_password stands on."""
    assert loose_places(SCHEMA, DISPATCHERS) == []
    assert DISPATCHERS == {p for p, n in walk(SCHEMA) if n.get("type") == "object" and "if" in n and "properties" not in n}


def _open_parked_call(s):
    s["$defs"]["parked_call"] = {"type": "object", "required": ["slot", "since"]}


def _call_body_with(name, value):
    return lambda s: s["$defs"]["call"]["properties"]["body"]["properties"].__setitem__(name, value)


@pytest.mark.parametrize("change, where", [
    (_open_parked_call, "#/$defs/parked_call"),
    (_call_body_with("meta", {"type": "object"}), "#/$defs/call/properties/body/properties/meta"),
    (_call_body_with("tags", {"type": "array"}), "#/$defs/call/properties/body/properties/tags"),
    (_call_body_with("extra", {"description": "no type"}), "#/$defs/call/properties/body/properties/extra"),
    (_call_body_with("extra", True), "#/$defs/call/properties/body/properties/extra"),
    (_call_body_with("extra", {"type": "object", "patternProperties": {".*": {}}, "additionalProperties": False}),
     "#/$defs/call/properties/body/properties/extra"),
    (lambda s: s["$defs"]["result"]["else"].__setitem__("then", {"type": "object"}), "#/$defs/result/else"),
    (lambda s: s["$defs"]["error"].pop("additionalProperties"), "#/$defs/error"),
], ids=["open parked_call", "a map with no rule", "an array with no items", "no type", "true", "an unknown keyword",
        "a dispatcher branch", "additionalProperties dropped"])
def test_the_closed_check_finds_an_open_place(change, where):
    """The check above would fail on each of these (a probe in review: an open parked_call passed the old check and let
    presence.parked[0].sip_password through)."""
    s = copy.deepcopy(SCHEMA)
    change(s)
    found = loose_places(s, DISPATCHERS)
    assert found and all(f.startswith(where) for f in found), found


def test_every_message_type_is_in_the_top_level_one_of_and_each_direction_lists_only_messages():
    messages = {r["$ref"].rsplit("/", 1)[1] for r in SCHEMA["oneOf"]}
    for direction in DIRECTIONS:
        assert {r["$ref"].rsplit("/", 1)[1] for r in SCHEMA["$defs"][direction]["oneOf"]} <= messages
    assert {r["$ref"].rsplit("/", 1)[1] for d in DIRECTIONS for r in SCHEMA["$defs"][d]["oneOf"]} == messages
    # cancel is the only type with a different shape each way; bye, reoffer and ack are the same both ways.
    both = set(defs_by_type("to_gateway")) & set(defs_by_type("to_device"))
    assert both == {"cancel", "bye", "reoffer", "ack"}
    assert defs_by_type("to_gateway")["cancel"] == "cancel_request" and defs_by_type("to_device")["cancel"] == "cancel_notice"


def test_the_lists_of_a_devices_calls_hold_more_than_its_call_cap():
    """Emergency numbers bypass the device's call cap (A1-PLAN §10.7), so a device can hold limits.calls calls and a 911 call beside them.
    connect.resume and ready.calls must list all of them, or a reconnect drops (or cannot even ack) the emergency call."""
    d = SCHEMA["$defs"]
    resume = d["connect"]["properties"]["body"]["properties"]["resume"]["maxItems"]
    assert resume == d["ready"]["properties"]["calls"]["maxItems"] == 16
    assert resume > d["ready"]["properties"]["limits"]["properties"]["calls"]["maximum"]
    held = [c for p in SAMPLES for m in [load(p)] if m["type"] == "ack" and "session" in m["body"].get("result", {})
            for c in [m["body"]["result"]["calls"]] if len(c) > 3]
    assert held, "no sample of a ready listing more calls than the default cap of 3"


FORBIDDEN = ("password", "secret", "authorization", "digest")


def test_no_device_message_can_carry_a_sip_password():
    """Walk every message $def (following $refs) and every property name it allows. None may be a password, secret, Authorization or digest
    field, under any spelling; `credential` appears only inside ice.servers[] (a short-lived TURN credential). Every place in the schema is
    closed (test_every_place_in_the_schema_is_closed: no object takes a field it does not list, there is no map, and every array has items),
    so these names are every field a frame can carry."""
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
    assert VECTORS["labels"] == {"connect": "photonvox-connect.v1", "enroll": "photonvox-enroll.v1", "pair": "photonvox-pair.v1",
                                 "push": "photonvox-push.v1", "sign_out": "photonvox-sign-out.v1", "report": "photonvox-report.v1"}
    assert VECTORS["fields"] == {"connect": ["device_id", "nonce", "host"], "enroll": ["tenant_id", "user_key", "key_sha256", "t"],
                                 "pair": ["code", "key_sha256", "t"], "push": ["device_id", "kind", "token_sha256", "t"],
                                 "sign_out": ["device_id", "t"], "report": ["device_id", "report_sha256", "t"]}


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
    for needle in ("bit flipped", "DER", "another key", "pair label", "another host", "unpadded", "another token", "another device", "enroll label"):
        assert needle in names
    assert not validator("signature").is_valid(next(c["sig"] for c in VECTORS["signatures"] if "DER" in c["name"]))


def test_a_valid_signature_has_a_short_r_or_s_and_its_unpadded_form_is_refused():
    """1 signature in 128 has an r or s below 2^248. An encoder that forgets to left-pad them to 32 bytes passes every other vector."""
    short = [c for c in VECTORS["signatures"] if c["valid"] and (lambda raw: raw[0] == 0 or raw[32] == 0)(b64u_strict(c["sig"]))]
    assert len(short) == 1
    raw = b64u_strict(short[0]["sig"])
    r, s = int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
    naive = r.to_bytes((r.bit_length() + 7) // 8, "big") + s.to_bytes((s.bit_length() + 7) // 8, "big")
    refused = [c for c in VECTORS["signatures"] if not c["valid"] and c["sig"] == b64u(naive)]
    assert len(naive) < 64 and len(refused) == 1 and refused[0]["string"] == short[0]["string"]
    assert not validator("signature").is_valid(refused[0]["sig"])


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


def from_header(number: str, name: Optional[str]) -> Dict[str, str]:
    """README "Caller ID", written again here: %XX decoded once, then only the number's characters kept; control characters become spaces."""
    decoded = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), number)
    out = {"number": re.sub(r"[^0-9A-Za-z+*#._-]", "", decoded)[:64] or "anonymous"}
    shown = re.sub(r"[\x00-\x1f\x7f]", " ", name or "").strip(" ")
    if len(shown) > 80:
        shown = shown[:80].rstrip(" ")
    if shown:
        out["name"] = shown
    return out


@pytest.mark.parametrize("case", VECTORS["callers"], ids=lambda c: repr(c["number"])[:24])
def test_a_caller_id_is_normalized_so_a_ring_is_never_refused(case):
    assert from_header(case["number"], case["name"]) == case["from"]
    ring = load(ROOT / "samples/ring.1.json")
    ring["body"]["from"] = case["from"]
    validator("to_device").validate(ring)


def test_the_caller_vectors_cover_each_rule():
    got = [c["from"] for c in VECTORS["callers"]]
    assert {"number": "anonymous"} in got and any("name" not in f for f in got) and any(len(f["number"]) == 64 for f in got)
    assert any(len(f.get("name", "")) == 80 and ord(f["name"][0]) > 0xFFFF for f in got)        # code points, not UTF-16 units
    assert any("%" in c["number"] and c["from"]["number"].startswith("+") for c in VECTORS["callers"])
    assert any(re.search(r"[\x00-\x1f]", c["name"] or "") and "name" in c["from"] for c in VECTORS["callers"])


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
    assert all(module.normalize_caller(c["number"], c["name"]) == c["from"] for c in VECTORS["callers"])
