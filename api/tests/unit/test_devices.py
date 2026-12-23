"""app/devices.py (docs/A1-PLAN.md §7, §8.2): device keys, the proofs they sign, pairing codes and the rules for enrolling a device on a line.
The signing strings and every signature vector of contract/calling/v1/vectors.json are reproduced here: what the device signs (packages/calling)
and what the gateway verifies (gateway/internal/devauth) are held to the same file."""
from __future__ import annotations

import base64
import dataclasses
import json
import pathlib
import time
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app import devices

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract" / "calling" / "v1"
VECTORS = json.loads((ROOT / "vectors.json").read_text())
KEYS = VECTORS["keys"]


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def spki(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def sign(key: ec.EllipticCurvePrivateKey, message: str) -> str:
    r, s = decode_dss_signature(key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
    return b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


# ---- the vectors ----

@pytest.mark.parametrize("v", VECTORS["signatures"], ids=lambda v: v["name"])
def test_every_signature_vector_verifies_exactly_as_the_contract_says(v):
    pub, raw = devices.parse_public_key(KEYS[v["key"]]["spki"])
    assert devices.verify(pub, v["string"].encode(), v["sig"]) is v["valid"]


@pytest.mark.parametrize("v", [v for v in VECTORS["signatures"] if v["label"] in ("enroll", "pair")], ids=lambda v: v["name"])
def test_the_enroll_and_pair_strings_are_the_vectors_byte_for_byte(v):
    f = v["fields"]
    made = (devices.enroll_string(f["tenant_id"], f["user_key"], f["key_sha256"], f["t"]) if v["label"] == "enroll"
            else devices.pair_string(f["code"], f["key_sha256"], f["t"]))
    assert made == v["string"]
    assert made.split("\n")[0] == VECTORS["labels"][v["label"]] == {"enroll": devices.ENROLL_LABEL, "pair": devices.PAIR_LABEL}[v["label"]]


def test_the_sign_out_string_is_the_contracts():
    """contract/calling/v1 `sign_out` (December audit APP-4): what the Android app signs when its person signs out."""
    assert devices.sign_out_string("6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", 1765900000) == "photonvox-sign-out.v1\n6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36\n1765900000"


def test_the_report_string_signs_the_sha256_of_the_texts_every_byte():
    """contract/calling/v1 `report`: this text and this hash are the contract's vector (branch audit/vox-app)."""
    text = ('{"v":1,"platform":"android","app_version":"0.1.0","events":[{"id":"e1","at":"2026-12-15T14:03:11.402Z","type":"emergency_dial",'
            '"number":"emergency","route":"handoff","reason":"cellular","outcome":"dialer_opened"}]}')
    assert devices.report_string("6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", text, 1765900000) == (
        "photonvox-report.v1\n6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36\n820644058d6369795b119ec0617b130d5ad46136c6ea371fd41382faaeef0137\n1765900000")
    r = devices.read_report(text, NOW)
    [e] = r.events
    assert (e.id, e.type, e.at.isoformat(), r.app_version, r.ring) == ("e1", "emergency_dial", "2026-12-15T14:03:11.402000+00:00", "0.1.0", None)
    assert e.data == {"number": "emergency", "route": "handoff", "reason": "cellular", "outcome": "dialer_opened"}


def report(*events, **top):
    return devices.read_report(json.dumps({"v": 1, "platform": "android", "app_version": "0.1.0+abc", "events": list(events), **top}), NOW)


def test_a_report_keeps_what_is_known_and_leaves_out_the_rest_without_refusing_it():
    at = "2026-12-20T10:00:00.000Z"
    r = report({"id": "n1", "at": at, "type": "emergency_notice", "version": "draft-2026-12-22", "note": "x"},
               {"id": "d1", "at": at, "type": "emergency_dial", "number": "911", "route": "voip911", "reason": "no_service", "outcome": "call_placed",
                "fallback": True, "location": {"lat": 1}},
               {"id": "d2", "at": at, "type": "emergency_dial", "number": 911, "route": "+1 724 555 0100", "outcome": "Dialer failed!", "fallback": "yes"},
               {"id": "x1", "at": at, "type": "something_newer", "anything": 1}, {"id": "n2", "at": at, "type": "emergency_notice", "version": "a b"},
               {"id": "n3", "at": at, "type": "emergency_notice"}, {"id": "bad id!", "at": at, "type": "emergency_notice", "version": "1"},
               {"at": at, "type": "emergency_notice", "version": "1"}, "not an event", {"id": "y", "type": ["emergency_dial"]})
    assert [(e.id, e.type, e.data) for e in r.events] == [
        ("n1", "emergency_notice", {"version": "draft-2026-12-22"}),
        ("d1", "emergency_dial", {"route": "voip911", "reason": "no_service", "outcome": "call_placed", "fallback": True}),       # digits are never kept
        ("d2", "emergency_dial", {})]
    assert r.app_version == "0.1.0+abc" and r.ring is None
    assert [report(app_version=v).app_version for v in (None, 7, "", "a b", "x" * 41)] == [None] * 5
    many = report(*({"id": f"e{n}", "at": at, "type": "emergency_notice", "version": "1"} for n in range(30)))
    assert [e.id for e in many.events] == [f"e{n}" for n in range(devices.REPORT_EVENTS)]


def test_the_newest_ring_check_of_a_report_counts_and_its_codes_are_words():
    def ring(at, *problems):
        return {"id": f"r{at[:2]}", "at": f"2026-12-20T{at}:00Z", "type": "ring_check", "problems": list(problems)}
    r = report(ring("10:00", "push"), ring("12:00", "notifications", "channel", "notifications", "No Sound", 5, None), ring("11:00"))
    assert r.ring == (datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc), ("notifications", "channel")) and r.events == ()
    assert report(ring("10:00")).ring == (datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc), ())           # nothing keeps it from ringing
    assert report({"id": "r", "type": "ring_check", "problems": "none"}).ring is None


@pytest.mark.parametrize("at", [None, 5, "yesterday", "2026-12-20T10:00:00", "2027-01-01T00:00:00Z", "1970-01-01T00:00:00Z", "0001-01-01T00:00:00+23:59",
                                "9999-12-31T23:59:59-23:59", "2026-13-40T00:00:00Z"])
def test_a_time_that_cannot_be_right_is_the_time_it_arrived(at):
    [e] = report({"id": "n", "at": at, "type": "emergency_notice", "version": "1"}).events
    assert e.at == NOW


@pytest.mark.parametrize("text", ["", "nope", "[]", "7", '{"v": 1}', '{"events": {}}', "[" * 100_000])
def test_what_is_no_report_at_all_is_refused(text):
    with pytest.raises(devices.BadReport):
        devices.read_report(text, NOW)


@pytest.mark.parametrize("v", [v for v in VECTORS["signatures"] if v["label"] == "push"], ids=lambda v: v["name"])
def test_the_push_string_is_the_vector_byte_for_byte_and_the_token_hash_is_its_sha256(v):
    f = v["fields"]
    assert devices.push_string(f["device_id"], f["kind"], f["token_sha256"], f["t"]) == v["string"]
    assert v["string"].split("\n")[0] == VECTORS["labels"]["push"] == devices.PUSH_LABEL
    assert devices.token_sha256("TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001") == next(
        x for x in VECTORS["signatures"] if x["name"] == "push")["fields"]["token_sha256"]


def test_the_vector_keys_parse_and_hash_as_published_and_are_refused_as_test_keys():
    for k in KEYS.values():
        _pub, raw = devices.parse_public_key(k["spki"])
        assert devices.key_sha256(raw) == k["key_sha256"] and devices.is_test_key(k["key_sha256"])
    assert devices.TEST_ONLY_KEYS == {k["key_sha256"] for k in KEYS.values()}
    assert not devices.is_test_key(devices.key_sha256(spki(ec.generate_private_key(ec.SECP256R1()))))


@pytest.mark.parametrize("v", VECTORS["base64url"], ids=lambda v: repr(v["text"]))
def test_base64url_is_strict_and_canonical(v):
    got = devices.b64u_decode(v["text"])
    assert (got.hex() if got is not None else None) == v["hex"]


@pytest.mark.parametrize("v", VECTORS["codes"], ids=lambda v: repr(v["typed"]))
def test_pairing_codes_normalize_as_the_contract_says(v):
    assert devices.normalize_code(v["typed"]) == v["normalized"]


# ---- keys ----

def test_a_fresh_p256_key_parses_and_its_der_comes_back():
    k = ec.generate_private_key(ec.SECP256R1())
    pub, raw = devices.parse_public_key(b64u(spki(k)))
    assert raw == spki(k) and len(raw) == devices.SPKI_BYTES and pub.public_numbers() == k.public_key().public_numbers()


def _refused(text: str) -> None:
    with pytest.raises(ValueError):
        devices.parse_public_key(text)


def test_anything_but_an_uncompressed_p256_public_key_is_refused():
    k = ec.generate_private_key(ec.SECP256R1())
    good = spki(k)
    _refused(KEYS["device"]["pkcs8"])                                                  # private material
    _refused(b64u(k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)[:-1]))
    point = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    compressed = bytes.fromhex("3039301306072a8648ce3d020106082a8648ce3d030107032200") + point      # a valid SPKI, with a compressed point
    assert serialization.load_der_public_key(compressed).public_numbers() == k.public_key().public_numbers()
    _refused(b64u(compressed))
    _refused(b64u(ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(serialization.Encoding.DER,
                                                                                      serialization.PublicFormat.SubjectPublicKeyInfo)))
    _refused(b64u(good[:-1] + bytes([good[-1] ^ 1])))                                 # a point that is not on the curve
    _refused(base64.b64encode(good).decode())                                          # base64 with padding, not base64url
    _refused(b64u(good) + "\n")
    _refused("A" * (devices.MAX_KEY_CHARS + 1))
    _refused("")
    _refused(json.dumps(KEYS["device"]["jwk"]))                                        # a JWK is not the form


# ---- proofs ----

def test_a_proof_is_a_64_byte_p1363_signature_over_exactly_the_string():
    k = ec.generate_private_key(ec.SECP256R1())
    pub, raw = devices.parse_public_key(b64u(spki(k)))
    sha = devices.key_sha256(raw)
    s = devices.enroll_string("0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40", "u-ada", sha, 1765900000)
    sig = sign(k, s)
    assert devices.verify(pub, s.encode(), sig)
    assert not devices.verify(pub, (s + "1").encode(), sig)
    assert not devices.verify(pub, s.encode(), sig[:-2])                              # not 64 bytes
    assert not devices.verify(pub, s.encode(), sig + "=")                             # not base64url
    der = k.sign(s.encode(), ec.ECDSA(hashes.SHA256()))
    assert not devices.verify(pub, s.encode(), b64u(der))                             # DER is refused


def test_a_proof_is_fresh_for_five_minutes_either_way():
    assert devices.fresh(1000, 1000) and devices.fresh(1000, 1300) and devices.fresh(1000, 700)
    assert not devices.fresh(1000, 1301) and not devices.fresh(1000, 699)
    assert devices.fresh(1000, 1300.0) and not devices.fresh(1000, 1300.5)


def test_a_time_of_any_size_is_simply_not_fresh():
    """An integer too large for a float (about 10^308) once raised OverflowError here: a 500 where the answer is stale_proof, or the 404."""
    now = time.time()
    for t in (10**309, 10**400, -(10**400), 2**1024):
        assert devices.fresh(t, now) is False


# ---- waking a device by push ----

TOKEN = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001"


@pytest.mark.parametrize("platform,kind,token,want", [
    ("android", "fcm", TOKEN, None),
    ("android", "fcm", "a" * 20, None), ("android", "fcm", "a" * 1000, None), ("android", "fcm", "A_b-c:" * 5, None),
    ("android", "fcm", "a" * 19, "bad_push"), ("android", "fcm", "a" * 1001, "bad_push"), ("android", "fcm", "", "bad_push"),
    ("android", "fcm", TOKEN + " ", "bad_push"), ("android", "fcm", TOKEN + "\n", "bad_push"), ("android", "fcm", TOKEN[:30] + "é" + TOKEN[31:], "bad_push"),
    ("android", "apns", TOKEN, "bad_push"), ("android", "", TOKEN, "bad_push"),
    ("browser", "fcm", TOKEN, "push_platform"), ("ios", "fcm", TOKEN, "push_platform"), ("desktop", "fcm", TOKEN, "push_platform"),
])
def test_a_push_registration_is_refused_for_its_form_or_its_platform(platform, kind, token, want):
    assert devices.push_refusal(platform, kind, token) == want


def test_the_token_form_is_the_contracts():
    schema = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract/gateway/v1/registry.schema.json").read_text())
    assert f"^{devices.PUSH_TOKEN_RE}$" == schema["$defs"]["push"]["properties"]["token"]["pattern"]
    assert set(devices.PUSH_KINDS) == set(schema["$defs"]["push"]["properties"]["kind"]["enum"])
    assert set(devices.PUSH_KINDS) | {"none"} == set(schema["$defs"]["device"]["properties"]["wake"]["enum"])


PUSHABLE = devices.PushUpdate(active=True, proof_valid=True, proof_fresh=True, proof_newer=True, refusal=None)
PUSH_BREAKS = {"unknown_device": {"active": False}, "bad_proof": {"proof_valid": False}, "stale_proof": {"proof_fresh": False},
               "replayed_proof": {"proof_newer": False}, "bad_push": {"refusal": "bad_push"}, "push_platform": {"refusal": "push_platform"}}


def test_the_push_rules_are_in_the_documented_order():
    assert [code for code, _ in devices.PUSH_RULES] == list(PUSH_BREAKS)
    assert devices.may_push(PUSHABLE) is None


@pytest.mark.parametrize("code", PUSH_BREAKS)
def test_each_push_rule_refuses_with_its_own_code(code):
    assert devices.may_push(dataclasses.replace(PUSHABLE, **PUSH_BREAKS[code])) == code


@pytest.mark.parametrize("i", range(len(PUSH_BREAKS)))
def test_the_first_push_rule_broken_is_the_one_answered(i):
    """An unknown device is never told anything but 'unknown' however the rest looks; a bad signature hides the later ones."""
    codes = list(PUSH_BREAKS)[i:]
    change = {}
    for c in codes:
        change.update(PUSH_BREAKS[c])
    if "bad_push" in codes:
        change["refusal"] = "bad_push"          # one refusal field holds one of the last two: the form comes first
    assert devices.may_push(dataclasses.replace(PUSHABLE, **change)) == codes[0]


def test_a_push_proof_is_checked_with_the_devices_own_key():
    k = ec.generate_private_key(ec.SECP256R1())
    pub, _raw = devices.parse_public_key(b64u(spki(k)))
    s = devices.push_string("6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", "fcm", devices.token_sha256(TOKEN), 1765900000)
    assert devices.verify(pub, s.encode(), sign(k, s))
    other = devices.push_string("6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", "fcm", devices.token_sha256(TOKEN + "x"), 1765900000)
    assert not devices.verify(pub, other.encode(), sign(k, s))              # the signature binds the token
    assert not devices.verify(pub, s.encode().replace(b"push", b"pair"), sign(k, s))


# ---- pairing codes ----

def test_new_codes_are_8_characters_of_the_alphabet_shown_with_a_dash():
    codes = {devices.new_code() for _ in range(200)}
    assert len(codes) == 200 and all(len(c) == 8 and set(c) <= set(devices.ALPHABET) for c in codes)
    assert not set(devices.ALPHABET) & set("IO01")
    c = codes.pop()
    assert devices.show_code(c) == f"{c[:4]}-{c[4:]}" and devices.normalize_code(devices.show_code(c).lower()) == c


def test_a_codes_hint_is_two_characters_and_leaves_30_bits_to_guess():
    assert devices.HINT_CHARS == 2 and devices.code_hint("K7MPQ2XR") == "K7"
    assert (devices.CODE_LEN - devices.HINT_CHARS) * 5 >= 30          # 32 letters: 5 bits each


def test_a_code_is_kept_as_an_hmac_under_every_secrets_key_the_first_first(monkeypatch):
    one, two = "first-key", "second-key"
    macs = devices.code_macs("K7MPQ2XR", f" {one} , {two} ,")
    assert macs == [devices.code_mac("K7MPQ2XR", one), devices.code_mac("K7MPQ2XR", two)]
    assert len(set(macs)) == 2 and all(len(m) == 64 and "K7MP" not in m for m in macs)
    assert devices.code_mac("K7MPQ2XR", one) != devices.code_mac("K7MPQ2XS", one)
    with pytest.raises(RuntimeError):
        devices.code_macs("K7MPQ2XR", " , ")
    monkeypatch.setattr(devices.settings, "secrets_key", two)                       # by default, SECRETS_KEY
    assert devices.code_macs("K7MPQ2XR") == [devices.code_mac("K7MPQ2XR", two)]


# ---- the rules ----

READY = devices.Line(published=True, adopted=False, credential=True, gateway=True)
OK = devices.Enrollment(active=True, linked=True, line=READY, site_reached=True, active_devices=devices.MAX_DEVICES_PER_LINE - 1,
                        key_in_use=False, proof_valid=True, proof_fresh=True)

# Each refusal, with the one change that causes it (to the line or to the enrollment), in the order they are checked.
LINE_BREAKS = [("not_published", {"published": False}), ("adopted", {"adopted": True}), ("no_credential", {"credential": False}),
               ("no_gateway", {"gateway": False})]
CHANGES = {"suspended": ("enrollment", {"active": False}), "not_linked": ("enrollment", {"linked": False}),
           **{code: ("line", change) for code, change in LINE_BREAKS},
           "site_not_reached": ("enrollment", {"site_reached": False}),
           "too_many_devices": ("enrollment", {"active_devices": devices.MAX_DEVICES_PER_LINE}),
           "key_in_use": ("enrollment", {"key_in_use": True}), "bad_proof": ("enrollment", {"proof_valid": False}),
           "stale_proof": ("enrollment", {"proof_fresh": False})}
ORDER = list(CHANGES)


def broken(codes) -> devices.Enrollment:
    """OK with the changes that cause each of these refusals."""
    line = dataclasses.replace(READY, **{k: v for c in codes if CHANGES[c][0] == "line" for k, v in CHANGES[c][1].items()})
    return dataclasses.replace(OK, line=line, **{k: v for c in codes if CHANGES[c][0] == "enrollment" for k, v in CHANGES[c][1].items()})


def test_the_refusal_codes_are_the_plans_in_its_order():
    assert [code for code, _ in devices.ENROLL_RULES] == ORDER == [
        "suspended", "not_linked", "not_published", "adopted", "no_credential", "no_gateway", "site_not_reached", "too_many_devices",
        "key_in_use", "bad_proof", "stale_proof"]
    assert (devices.MAX_DEVICES_PER_LINE, devices.PAIRING_TTL_S, devices.PENDING_CODES_PER_ORG) == (10, 900, 50)


def test_a_line_and_an_enrollment_with_nothing_wrong_pass():
    assert devices.may_enroll(OK) is None and devices.line_state(READY) == "ready"


@pytest.mark.parametrize("code", ORDER)
def test_each_rule_refuses_with_its_own_code(code):
    assert devices.may_enroll(broken({code})) == code


@pytest.mark.parametrize("i", range(len(ORDER)))
def test_the_first_rule_broken_is_the_one_answered(i):
    """With this rule and every later one broken, this rule's code is the answer: an earlier check never hides behind a later one."""
    assert devices.may_enroll(broken(set(ORDER[i:]))) == ORDER[i]


@pytest.mark.parametrize("code,change", LINE_BREAKS, ids=[c for c, _ in LINE_BREAKS])
def test_a_lines_state_is_its_first_problem(code, change):
    assert devices.line_state(dataclasses.replace(READY, **change)) == code
    everything_wrong = devices.Line(published=False, adopted=True, credential=False, gateway=False)
    assert devices.line_state(everything_wrong) == "not_published"


def test_a_pairing_has_no_person_so_only_the_line_the_org_the_key_and_the_proof_count():
    """The routes pass `linked` and `site_reached` as true for a code: the admin who made it was checked then."""
    paired = dataclasses.replace(OK, linked=True, site_reached=True, active_devices=0)
    assert devices.may_enroll(paired) is None
    assert devices.may_enroll(dataclasses.replace(paired, active=False)) == "suspended"
