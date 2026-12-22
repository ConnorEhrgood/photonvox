"""Write the A1 contracts' vectors (docs/A1-PLAN.md P1, §6.3–6.4). Run from the repo root:  ~/.venvs/photonvox/bin/python contract/make_vectors.py

Writes calling/v1/vectors.json, gateway/v1/vectors.json and the two gateway samples they are built from (gateway/v1/samples/registry.1.json and
envelope.1.json). Everything here is deterministic: ECDSA signatures are RFC 6979 (cryptography's deterministic_signing; Go's Sign with a nil
random source gives the same bytes), the seal's nonce is fixed, and the rest is HMAC. So a change shows in git, and
api/tests/unit/test_calling_contract.py and test_gateway_contract.py fail until this script has been run again.

TEST VECTORS ONLY. The keys are derived from the public labels below and every secret is a public string: they protect nothing. vox-api and
vox-gateway may refuse them outright (README "Vectors").
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import pathlib
import re
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = pathlib.Path(__file__).resolve().parent
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

DEVICE_LABEL = "photonvox calling v1 TEST-ONLY device key"
OTHER_LABEL = "photonvox calling v1 TEST-ONLY other key"
GATEWAY_SECRET = "photonvox gateway v1 TEST-ONLY secret, protects nothing"
PREVIOUS_SECRET = "photonvox gateway v1 TEST-ONLY previous secret, protects nothing"
OTHER_SECRET = "photonvox gateway v1 TEST-ONLY other secret, protects nothing"
TURN_SECRET = "photonvox gateway v1 TEST-ONLY turn secret, protects nothing"

TENANT = "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40"
OTHER_TENANT = "5b0e8f1c-2d74-4a39-9c6e-8f3a1b7d0e52"
INSTANCE = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48"
PHONE_SYSTEM = "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93"
DEVICE_ID = "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"
TOMBSTONE_ID = "b1c7d3e9-5f2a-4b86-8e14-7a3d9c0f2b65"
CY_DEVICE_ID = "d4e8a2c6-0b9f-4e13-a7d5-2c6e8b0f4a19"
DOMAIN = "a1.vox.test"
REVISION = 1765483200123
HOST = "10.10.0.60:8443"
T = 1765900000                                         # 2025-12-16T15:46:40Z


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


NONCE = b64u(hashlib.sha256(b"photonvox calling v1 TEST-ONLY hello nonce").digest())     # a hello's nonce: 32 bytes, base64url


def b64u_strict(text: str) -> Optional[bytes]:
    """base64url without padding, canonical (no stray bits), nothing but the 64 characters: the only form either contract accepts."""
    if not re.fullmatch(r"[A-Za-z0-9_-]*", text) or len(text) % 4 == 1:
        return None
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    return raw if b64u(raw) == text else None


def host_of(url: str) -> str:
    """The connect string's host (§6.3): the URL's host in lower case, with :port unless the port is 443."""
    u = urlsplit(url)
    name = u.hostname or ""
    if ":" in name:
        name = f"[{name}]"
    return name if u.port in (None, 443) else f"{name}:{u.port}"


ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(typed: str) -> Optional[str]:
    """A pairing code as typed, as its bare 8 characters, or None. Only ASCII letters and digits count: anything else is refused before
    upper-casing (Python and JavaScript upper-case "ß" to "SS" and "ﬀ" to "FF"; Go does not)."""
    bare = typed.replace("-", "").replace(" ", "")
    if not re.fullmatch(r"[A-Za-z0-9]{8}", bare):
        return None
    bare = bare.upper()
    return bare if all(c in ALPHABET for c in bare) else None


CALLER_KEEPS = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz+*#._-")
HEX = "0123456789abcdefABCDEF"


def normalize_caller(number: str, name: Optional[str]) -> Dict[str, str]:
    """A ring's `from`, from the caller ID a SIP From header gave (README "Caller ID"; gateway/internal/protocol NormalizeCaller). The number:
    %XX escapes decoded, every character but 0-9 A-Z a-z + * # . _ - dropped, cut to 64, "anonymous" when nothing is left. The name: control
    characters become spaces, spaces trimmed at both ends, cut to 80 code points and trimmed again, left out when nothing is left."""
    kept, i = [], 0
    while i < len(number):
        c, step = number[i], 1
        if c == "%" and i + 2 < len(number) and number[i + 1] in HEX and number[i + 2] in HEX:
            c, step = chr(int(number[i + 1:i + 3], 16)), 3
        if c in CALLER_KEEPS:
            kept.append(c)
        i += step
    caller = {"number": "".join(kept)[:64] or "anonymous"}
    shown = "".join(" " if ord(c) < 0x20 or ord(c) == 0x7F else c for c in name or "").strip(" ")
    shown = shown[:80].rstrip(" ") if len(shown) > 80 else shown
    if shown:
        caller["name"] = shown
    return caller


CALLERS = [
    ("201", "Ada Park"), ("+15551234567", None), ("", ""), ("555 1234", "Ada\tPark"), ("%2B15551234567", "  Ada  "), ("%2b1555%zz%4", None),
    ("(555) 123-4567", "\u0000\u001f\u007f"), ("%41%42%25", None), ("%", "\"Ada Park\" <x>"), ("５５５１２３４", "Zoë Ångström 📞"),
    ("anonymous", "Anonymous"), ("1" * 70, "a" * 81), ("+" + "2" * 63 + "%33", "a" * 79 + " b"),
    ("201", "📞" * 80 + "x"), ("201", " " * 90),
]


def key(label: str) -> ec.EllipticCurvePrivateKey:
    d = int.from_bytes(hashlib.sha256(label.encode()).digest(), "big")
    assert 0 < d < P256_ORDER, "pick another label"
    return ec.derive_private_key(d, ec.SECP256R1())


def spki(k: ec.EllipticCurvePrivateKey) -> bytes:
    return k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def describe(label: str, k: ec.EllipticCurvePrivateKey) -> Dict[str, Any]:
    nums = k.private_numbers()
    pkcs8 = k.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return {"label": label, "d_hex": f"{nums.private_value:064x}", "pkcs8": b64u(pkcs8), "spki": b64u(spki(k)),
            "key_sha256": hashlib.sha256(spki(k)).hexdigest(),
            "jwk": {"kty": "EC", "crv": "P-256", "x": b64u(nums.public_numbers.x.to_bytes(32, "big")),
                    "y": b64u(nums.public_numbers.y.to_bytes(32, "big"))}}


def p1363(k: ec.EllipticCurvePrivateKey, message: str) -> bytes:
    r, s = decode_dss_signature(k.sign(message.encode(), ec.ECDSA(hashes.SHA256(), deterministic_signing=True)))
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def der(sig: bytes) -> bytes:
    return encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))


def unpadded(sig: bytes) -> bytes:
    """r and s in as few bytes as they need, as a P1363 encoder that forgets to left-pad writes them (1 signature in 128 is then short)."""
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    return r.to_bytes((r.bit_length() + 7) // 8, "big") + s.to_bytes((s.bit_length() + 7) // 8, "big")


LABELS = {"connect": "photonvox-connect.v1", "enroll": "photonvox-enroll.v1", "pair": "photonvox-pair.v1", "push": "photonvox-push.v1",
          "sign_out": "photonvox-sign-out.v1", "report": "photonvox-report.v1"}
ORDER = {"connect": ("device_id", "nonce", "host"), "enroll": ("tenant_id", "user_key", "key_sha256", "t"), "pair": ("code", "key_sha256", "t"),
         "push": ("device_id", "kind", "token_sha256", "t"), "sign_out": ("device_id", "t"), "report": ("device_id", "report_sha256", "t")}
# A3 (D14): the device's own proof that it holds its key when it registers a new FCM token (POST /devices/v1/self/push). token_sha256 is the
# lowercase hex SHA-256 of the token's UTF-8, so the signature binds the token without the string carrying it.
PUSH_TOKEN = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001"
# December audit (APP-2, APP-4): what a device tells vox-api about itself, signed with its key alone: that it signs out (POST
# /devices/v1/self/sign-out) and its reports (POST /devices/v1/self/report; report_sha256 is over the report's exact text).
REPORT = ('{"v":1,"platform":"android","app_version":"0.1.0","events":[{"id":"e1","at":"2026-12-15T14:03:11.402Z","type":"emergency_dial",'
          '"number":"emergency","route":"handoff","reason":"cellular","outcome":"dialer_opened"}]}')
OTHER_PUSH_TOKEN = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0002"


def signing_string(label: str, fields: Dict[str, Any], prefix: Optional[str] = None) -> str:
    return "\n".join([prefix or LABELS[label]] + [str(fields[f]) for f in ORDER[label]])


def short_connect(device: ec.EllipticCurvePrivateKey) -> Dict[str, Any]:
    """The first connect, over the numbered test nonces, whose RFC 6979 signature has an r or s below 2^248: a P1363 encoder must left-pad
    it to 32 bytes. Deterministic, so the same nonce is found on every run."""
    for i in range(1, 10000):
        fields = {"device_id": DEVICE_ID, "nonce": b64u(hashlib.sha256(f"photonvox calling v1 TEST-ONLY hello nonce {i}".encode()).digest()),
                  "host": HOST}
        sig = p1363(device, signing_string("connect", fields))
        if sig[0] == 0 or sig[32] == 0:
            return fields
    raise AssertionError("no short r or s in 10000 nonces")


def calling_vectors() -> Dict[str, Any]:
    device, other = key(DEVICE_LABEL), key(OTHER_LABEL)
    dk = describe(DEVICE_LABEL, device)
    sha = dk["key_sha256"]
    connect = {"device_id": DEVICE_ID, "nonce": NONCE, "host": HOST}
    connect443 = {"device_id": DEVICE_ID, "nonce": NONCE, "host": "gw1.vox.example"}
    enroll = {"tenant_id": TENANT, "user_key": "u-ada", "key_sha256": sha, "t": T}
    pair = {"code": "K7MPQ2XR", "key_sha256": sha, "t": T}
    push = {"device_id": DEVICE_ID, "kind": "fcm", "token_sha256": hashlib.sha256(PUSH_TOKEN.encode()).hexdigest(), "t": T}
    leaving = {"device_id": DEVICE_ID, "t": T}
    report = {"device_id": DEVICE_ID, "report_sha256": hashlib.sha256(REPORT.encode()).hexdigest(), "t": T}

    def good(name: str, label: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        s = signing_string(label, fields)
        return {"name": name, "label": label, "fields": fields, "string": s, "key": "device", "sig": b64u(p1363(device, s)), "valid": True}

    def bad(name: str, label: str, fields: Dict[str, Any], sig: bytes) -> Dict[str, Any]:
        return {"name": name, "label": label, "fields": fields, "string": signing_string(label, fields), "key": "device", "sig": b64u(sig),
                "valid": False}

    s_connect = signing_string("connect", connect)
    sig = p1363(device, s_connect)
    flipped = sig[:63] + bytes([sig[63] ^ 0x01])
    elsewhere = dict(connect, host="10.10.0.61:8443")
    short = short_connect(device)
    signatures = [
        good("connect", "connect", connect),
        good("connect to a gateway on port 443 (no port in the host)", "connect", connect443),
        good("connect whose r or s is shorter than 32 bytes (left-padded with zero bytes)", "connect", short),
        good("enroll", "enroll", enroll),
        good("pair", "pair", pair),
        good("push", "push", push),
        good("sign_out", "sign_out", leaving),
        good("report", "report", report),
        bad("connect: one bit flipped in s", "connect", connect, flipped),
        bad("connect: the same signature DER-encoded", "connect", connect, der(sig)),
        bad("connect: signed by another key", "connect", connect, p1363(other, s_connect)),
        bad("connect: signed under the pair label", "connect", connect, p1363(device, signing_string("connect", connect, LABELS["pair"]))),
        bad("connect: signed for another host", "connect", connect, p1363(device, signing_string("connect", elsewhere))),
        bad("connect: r and s zero", "connect", connect, bytes(64)),
        bad("connect: 63 bytes", "connect", connect, sig[:63]),
        bad("connect: the short r or s left unpadded (63 bytes)", "connect", short, unpadded(p1363(device, signing_string("connect", short)))),
        bad("enroll: signed for another organization", "enroll", enroll,
            p1363(device, signing_string("enroll", dict(enroll, tenant_id=OTHER_TENANT)))),
        bad("pair: signed for another code", "pair", pair, p1363(device, signing_string("pair", dict(pair, code="K7MPQ2XS")))),
        bad("push: signed for another token", "push", push,
            p1363(device, signing_string("push", dict(push, token_sha256=hashlib.sha256(OTHER_PUSH_TOKEN.encode()).hexdigest())))),
        bad("push: signed for another device", "push", push, p1363(device, signing_string("push", dict(push, device_id=CY_DEVICE_ID)))),
        bad("push: signed at another time", "push", push, p1363(device, signing_string("push", dict(push, t=T + 1)))),
        bad("push: signed under the enroll label", "push", push, p1363(device, signing_string("push", push, LABELS["enroll"]))),
        bad("sign_out: signed for another device", "sign_out", leaving, p1363(device, signing_string("sign_out", dict(leaving, device_id=CY_DEVICE_ID)))),
        bad("sign_out: signed at another time", "sign_out", leaving, p1363(device, signing_string("sign_out", dict(leaving, t=T + 1)))),
        bad("report: signed for another report", "report", report,
            p1363(device, signing_string("report", dict(report, report_sha256=hashlib.sha256((REPORT + " ").encode()).hexdigest())))),
        bad("report: signed for another device", "report", report, p1363(device, signing_string("report", dict(report, device_id=CY_DEVICE_ID)))),
    ]
    b64 = ["", "AQID", "AQI", "AQ", "-_8", "A", "AQ==", "AQI=", "AQ+/", "AR", " AQID", "AQ\nID", "AQ.D"]
    hosts = ["wss://10.10.0.60:8443/v1/device", "wss://GW1.Vox.Example/v1/device", "wss://gw1.vox.example:443/v1/device",
             "wss://gw1.vox.example:8443/v1/device", "wss://[fd00::60]:8443/v1/device"]
    codes = ["K7MP-Q2XR", "k7mp-q2xr", " k7mp q2xr ", "K7MPQ2XR", "K7MP-Q2X0", "K7MP-Q2XI", "K7MP-Q2X", "K7MP-Q2XRS", "K7MP-Q2ß",
             "K7MP-Q2ﬀ", "K7MP_Q2XR"]
    return {
        "note": "TEST VECTORS ONLY (docs/A1-PLAN.md P1, §6.3). Both keys are derived from the public labels below (d = SHA-256 of the label): "
                "they protect nothing and must never sign anything real. Regenerate with contract/make_vectors.py. Valid signatures are "
                "RFC 6979 (deterministic), so Python and Go reproduce them byte for byte; WebCrypto signs at random and checks them instead.",
        "keys": {"device": dk, "other": describe(OTHER_LABEL, other)},
        "labels": LABELS,
        "fields": {k: list(v) for k, v in ORDER.items()},
        "report": REPORT,
        "signatures": signatures,
        "base64url": [{"text": t, "hex": None if b64u_strict(t) is None else b64u_strict(t).hex()} for t in b64],
        "hosts": [{"url": u, "host": host_of(u)} for u in hosts],
        "codes": [{"typed": c, "normalized": normalize_code(c)} for c in codes],
        "callers": [{"number": n, "name": m, "from": normalize_caller(n, m)} for n, m in CALLERS],
    }


# ---- contract/gateway/v1 ----

REGISTRY: Dict[str, Any] = {
    "schema": "photonvox-registry.v1",
    "instance_id": INSTANCE, "phone_system_id": PHONE_SYSTEM, "tenant_id": TENANT, "domain": DOMAIN,
    "revision": REVISION, "issued_at": "2026-12-15T14:03:11.402Z",
    "status": "active",
    "lines": [
        {"user": "u-ada", "extension": "201", "name": "Ada Park", "ring": "everywhere", "credential": "TESTONLYnotApassword0001"},
        {"user": "u-cy", "extension": "203", "name": "Cy Ortiz", "ring": "app", "credential": None},
    ],
    "devices": [
        {"id": DEVICE_ID, "user": "u-ada", "platform": "browser", "public_key": "", "wake": "none", "state": "active"},
        {"id": CY_DEVICE_ID, "user": "u-cy", "platform": "browser", "public_key": "", "wake": "none", "state": "active"},
        {"id": TOMBSTONE_ID, "user": "u-ada", "platform": "browser", "public_key": "", "state": "signed_out", "until": "2027-01-14T00:00:00.000Z"},
    ],
}


def registry() -> Dict[str, Any]:
    reg = json.loads(json.dumps(REGISTRY))
    reg["devices"][0]["public_key"] = b64u(spki(key(DEVICE_LABEL)))
    reg["devices"][1]["public_key"] = b64u(spki(key("photonvox calling v1 TEST-ONLY third key")))
    reg["devices"][2]["public_key"] = b64u(spki(key(OTHER_LABEL)))
    return reg


def compact(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def registry_key(secret: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"photonvox-gateway", info=b"registry.v1").derive(secret.encode())


def aad(instance_id: str, domain: str, revision: int) -> str:
    return f"photonvox-registry.v1\n{instance_id}\n{domain}\n{revision}"


def seal(secret: str, nonce: bytes, plaintext: str, ad: str) -> str:
    return b64u(nonce + AESGCM(registry_key(secret)).encrypt(nonce, plaintext.encode(), ad.encode()))


def sign(secret: str, method: str, path: str, body: bytes, t: int, nonce: str) -> str:
    """vox-agent's form (app/engine/agent.sign, agent/vox_agent.py), written out again so this script needs nothing from api/."""
    return f"t={t},n={nonce},v1=" + hmac.new(secret.encode(), f"{t}.{nonce}.{method}.{path}.".encode() + body, hashlib.sha256).hexdigest()


def gateway_vectors(reg: Dict[str, Any], envelope: Dict[str, Any]) -> Dict[str, Any]:
    nonce = bytes.fromhex("000102030405060708090a0b")
    plaintext = compact(reg)
    ad = aad(INSTANCE, DOMAIN, REVISION)
    sealed = seal(GATEWAY_SECRET, nonce, plaintext, ad)
    raw = b64u_strict(sealed)
    assert raw is not None
    tampered = b64u(raw[:20] + bytes([raw[20] ^ 0x80]) + raw[21:])
    previous = seal(PREVIOUS_SECRET, bytes.fromhex("0b0a09080706050403020100"), plaintext, ad)
    body = compact(envelope)
    n1, n2 = "00112233445566778899aabb", "8f1e2d3c4b5a69788796a5b4"
    expiry = T + 14400
    username = f"{expiry}:0a1b2c3d"
    return {
        "note": "TEST VECTORS ONLY (docs/A1-PLAN.md P1, §6.4). Every secret here is a public string: it protects nothing and must never be "
                "configured anywhere. Regenerate with contract/make_vectors.py.",
        "secrets": {"current": GATEWAY_SECRET, "previous": PREVIOUS_SECRET, "other": OTHER_SECRET},
        "hkdf": {"hash": "SHA-256", "salt": "photonvox-gateway", "info": "registry.v1", "length": 32,
                 "keys": {name: registry_key(s).hex() for name, s in (("current", GATEWAY_SECRET), ("previous", PREVIOUS_SECRET))}},
        "seal": {"secret": "current", "instance_id": INSTANCE, "domain": DOMAIN, "revision": REVISION, "aad": ad, "nonce_hex": nonce.hex(),
                 "plaintext": plaintext, "sealed": sealed},
        "opens": [
            {"name": "sealed under the previous secret (a rotation)", "secret": "previous", "aad": ad, "sealed": previous, "plaintext": plaintext},
        ],
        "refused": [
            {"name": "another domain in the AAD", "secret": "current", "aad": aad(INSTANCE, "b2.vox.test", REVISION), "sealed": sealed},
            {"name": "another revision in the AAD", "secret": "current", "aad": aad(INSTANCE, DOMAIN, REVISION + 1), "sealed": sealed},
            {"name": "another instance in the AAD", "secret": "current", "aad": aad("00000000-0000-4000-8000-000000000000", DOMAIN, REVISION),
             "sealed": sealed},
            {"name": "one bit flipped in the ciphertext", "secret": "current", "aad": ad, "sealed": tampered},
            {"name": "another secret", "secret": "other", "aad": ad, "sealed": sealed},
        ],
        "signatures": [
            {"secret": "current", "method": "PUT", "path": f"/v1/registry/{DOMAIN}", "body": body, "t": T, "n": n1,
             "header": sign(GATEWAY_SECRET, "PUT", f"/v1/registry/{DOMAIN}", body.encode(), T, n1)},
            {"secret": "current", "method": "GET", "path": "/v1/status", "body": "", "t": T, "n": n2,
             "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T, n2)},
        ],
        # Each is refused before the body is read (vox_agent.plausible): the time is outside ±300 s of `now`, or the nonce or the form is wrong.
        "implausible": [
            {"why": "301 s old", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T - 301, n2)},
            {"why": "301 s ahead", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T + 301, n2)},
            {"why": "a nonce of 15 hex digits", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T, "0123456789abcde")},
            {"why": "a nonce in upper case", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T, n2.upper())},
            {"why": "no v1", "now": T, "header": f"t={T},n={n2}"},
            {"why": "a time that is not a number", "now": T, "header": f"t=soon,n={n2},v1=00"},
            {"why": "empty", "now": T, "header": ""},
        ],
        "plausible": [
            {"why": "300 s old", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T - 300, n2)},
            {"why": "300 s ahead", "now": T, "header": sign(GATEWAY_SECRET, "GET", "/v1/status", b"", T + 300, n2)},
        ],
        "turn": {"secret": TURN_SECRET, "now": T, "ttl_s": 14400, "random_hex": "0a1b2c3d", "username": username,
                 "credential": base64.b64encode(hmac.new(TURN_SECRET.encode(), username.encode(), hashlib.sha1).digest()).decode()},
    }


def build() -> Dict[str, str]:
    """Every file this script writes, relative to contract/, as the exact text it writes."""
    reg = registry()
    nonce = bytes.fromhex("000102030405060708090a0b")
    envelope = {"instance_id": INSTANCE, "revision": REVISION, "sealed": seal(GATEWAY_SECRET, nonce, compact(reg), aad(INSTANCE, DOMAIN, REVISION))}

    def text(obj: Any) -> str:
        return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"

    return {
        "calling/v1/vectors.json": text(calling_vectors()),
        "gateway/v1/vectors.json": text(gateway_vectors(reg, envelope)),
        "gateway/v1/samples/registry.1.json": text(reg),
        "gateway/v1/samples/envelope.1.json": text(envelope),
    }


def main() -> None:
    for rel, body in build().items():
        (HERE / rel).parent.mkdir(parents=True, exist_ok=True)
        (HERE / rel).write_text(body, encoding="utf-8")
        print(f"wrote contract/{rel}")


if __name__ == "__main__":
    main()

