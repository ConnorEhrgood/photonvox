"""The PhotonVox app's devices: their keys, the proofs they sign, pairing codes, and who may enroll one on which line (docs/A1-PLAN.md §7,
§8.2). Pure: no database. CRITICAL module (100% branch coverage).

A device makes its own ECDSA P-256 key and never exports the private half (D9). vox-api keeps the public key, as the 91-byte uncompressed
SubjectPublicKeyInfo in base64url (the form contract/gateway/v1 carries), and accepts a device only with a proof of possession: a signature over
the enroll or pair string of contract/calling/v1 (README "Signing strings"), IEEE P1363 r‖s in base64url, made within five minutes. The vectors
in contract/calling/v1/vectors.json are reproduced by tests/unit/test_devices.py.

A pairing code (QR, decision 25) is 8 characters of a 32-letter alphabet (40 bits), shown as XXXX-XXXX, good for 15 minutes and one use, and
kept only as an HMAC under every SECRETS_KEY (photonguard's enroll.py), so a code a device is showing survives a key rotation that keeps the
old key in the list. Its first two characters are kept as a hint (HINT_CHARS).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from app.config import settings

MAX_DEVICES_PER_LINE = 10
PAIRING_TTL_S = 900
PENDING_CODES_PER_ORG = 50
PROOF_WINDOW_S = 300

ENROLL_LABEL = "photonvox-enroll.v1"
PAIR_LABEL = "photonvox-pair.v1"
PUSH_LABEL = "photonvox-push.v1"
SIGN_OUT_LABEL = "photonvox-sign-out.v1"
REPORT_LABEL = "photonvox-report.v1"
REPORT_MAX = 8000              # characters of a report's text
REPORT_EVENTS = 20             # events in one report: the rest is not read
NOTICE_VERSION_RE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}"
PAIRING_MAC_LABEL = b"photonvox-pairing.v1"
KEY_ALG = "ES256"
PLATFORMS = ("browser", "desktop", "ios", "android")

# Every P-256 public key in uncompressed SPKI DER starts with these 27 bytes (the algorithm, the curve, the bit string's header and the 0x04
# that says uncompressed); the 64 bytes of the point follow. A compressed point, another curve or private material cannot match.
SPKI_HEADER = base64.b64decode("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE")
SPKI_BYTES = 91
MAX_KEY_CHARS = 200

# The two TEST-ONLY keys of contract/calling/v1/vectors.json: their private halves are published, so a device holding one proves nothing.
TEST_ONLY_KEYS = frozenset({
    "a46aa03aee8f53f09f78f6c0b7a10badd5c75e2fc1555a81c04894654741fad5",
    "82a174c979aa91c4e67a1665be838e2ee41f8e56f8309d1314508b610c36b3f3",
})

# Waking a device by push (A3, D14; contract/calling/v1 README "Push registration"). The kinds, and the platforms each can wake: an FCM data message
# reaches Android only. A kind is also the registry's `wake` value for a device that has one (contract/gateway/v1).
PUSH_KINDS = {"fcm": ("android",)}
PUSH_TOKEN_RE = r"[A-Za-z0-9_:-]{20,1000}"
_PUSH_TOKEN = re.compile(PUSH_TOKEN_RE)

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"          # no I, O, 0 or 1
CODE_LEN = 8
# Admins see a waiting code's hint, and owners and Photon staff its audit rows. Half the code (4 characters) would leave 20 bits: the
# pairing throttles' 9,000 guesses over a code's life would find it about 1 time in 117. Two leave 30 bits: about 1 in 119,000.
HINT_CHARS = 2
_TYPED = re.compile(r"[A-Za-z0-9]{8}")
_B64U = re.compile(r"[A-Za-z0-9_-]*")


# ---- keys and proofs ------------------------------------------------------------------------------------------------------------------------

def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64u_decode(text: str) -> Optional[bytes]:
    """Strict base64url: the 64 characters only (no padding, no whitespace), and canonical (no stray bits in the last character); else None."""
    if not _B64U.fullmatch(text) or len(text) % 4 == 1:
        return None
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    return raw if b64u(raw) == text else None


def parse_public_key(text: str) -> Tuple[ec.EllipticCurvePublicKey, bytes]:
    """A device's public key as sent (base64url SPKI DER): the key and its DER. Only the uncompressed P-256 form is accepted, so nothing but a
    P-256 public key can pass. ValueError otherwise."""
    raw = b64u_decode(text) if len(text) <= MAX_KEY_CHARS else None
    if raw is None or len(raw) != SPKI_BYTES or not raw.startswith(SPKI_HEADER):
        raise ValueError("a P-256 public key: uncompressed SubjectPublicKeyInfo in base64url")
    key = serialization.load_der_public_key(raw)          # raises ValueError for a point that is not on the curve
    return key, raw                                         # type: ignore[return-value]


def key_sha256(spki: bytes) -> str:
    return hashlib.sha256(spki).hexdigest()


def is_test_key(sha: str) -> bool:
    return sha in TEST_ONLY_KEYS


def enroll_string(tenant_id: str, user_key: str, sha: str, t: int) -> str:
    return "\n".join((ENROLL_LABEL, tenant_id, user_key, sha, str(t)))


def pair_string(code: str, sha: str, t: int) -> str:
    return "\n".join((PAIR_LABEL, code, sha, str(t)))


def push_string(device_id: str, kind: str, token_sha: str, t: int) -> str:
    return "\n".join((PUSH_LABEL, device_id, kind, token_sha, str(t)))


def sign_out_string(device_id: str, t: int) -> str:
    return "\n".join((SIGN_OUT_LABEL, device_id, str(t)))


def report_string(device_id: str, report: str, t: int) -> str:
    """Signs every byte of the report's text, which travels as text so that what was signed is what is read. (Half a surrogate pair, which JSON can
    carry and UTF-8 cannot, is hashed as it is: no phone signs one, so it ends as a signature that does not hold.)"""
    return "\n".join((REPORT_LABEL, device_id, hashlib.sha256(report.encode("utf-8", "surrogatepass")).hexdigest(), str(t)))


def token_sha256(token: str) -> str:
    """The lowercase hex SHA-256 of a push token's UTF-8: what the push string carries in place of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def push_refusal(platform: str, kind: str, token: str) -> Optional[str]:
    """None when a device of this platform may be woken by a push of this kind with this token, else why not: `bad_push` (a kind or a token
    outside the contract's forms), `push_platform` (the kind cannot wake that platform: an FCM message reaches Android only)."""
    if kind not in PUSH_KINDS or not _PUSH_TOKEN.fullmatch(token):
        return "bad_push"
    return None if platform in PUSH_KINDS[kind] else "push_platform"


def verify(pub: ec.EllipticCurvePublicKey, message: bytes, sig_b64url: str) -> bool:
    """A P1363 signature (r‖s, 64 bytes, base64url) by `pub` over `message`. DER, short forms and anything else are simply not valid."""
    raw = b64u_decode(sig_b64url)
    if raw is None or len(raw) != 64:
        return False
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    try:
        pub.verify(der, message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True


def fresh(t: int, now: float) -> bool:
    """A proof's time is within five minutes of ours, either way. Compared without turning `t` into a float, so a time of any size is simply
    not fresh (a float overflows above about 10^308)."""
    return now - PROOF_WINDOW_S <= t <= now + PROOF_WINDOW_S


# ---- what a device tells about itself (contract/calling/v1 README "What a device tells vox-api about itself") ----

_EVENT_ID = re.compile(r"[A-Za-z0-9-]{1,40}")
_WORD = re.compile(r"[a-z][a-z0-9_]{0,39}")          # a code word: never digits (a number dialed), never free text
_VERSION = re.compile(NOTICE_VERSION_RE)
_APP_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}")
_DIAL_WORDS = ("number", "route", "reason", "outcome")


class BadReport(ValueError):
    """A report that would never be taken, however often it is sent: not JSON, or not a report."""


@dataclass(frozen=True)
class Event:
    id: str
    type: str                  # emergency_notice | emergency_dial
    at: datetime
    data: Dict[str, Any]


@dataclass(frozen=True)
class Report:
    app_version: Optional[str]                          # None: it does not say, or not in a form we keep
    events: Tuple[Event, ...]                           # those that are kept, oldest first
    ring: Optional[Tuple[datetime, Tuple[str, ...]]]    # the newest ring check: when, and what keeps the phone from ringing


def _word(value: Any) -> bool:
    return isinstance(value, str) and _WORD.fullmatch(value) is not None


def _at(value: Any, now: datetime) -> datetime:
    """The phone's own time; ours when it gives none we can read, or one that is later than ours or over a year old (its clock is wrong)."""
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else now
    except ValueError:
        return now
    return t if t.tzinfo is not None and now - timedelta(days=366) <= t <= now else now


def read_report(text: str, now: datetime) -> Report:
    """What a report says, reduced to what is known and safe to keep. Phones update late and early: an event of a type, or with a word, this build does
    not know is left out, never refused. BadReport only for what is no report at all."""
    try:
        body = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise BadReport("the report is not JSON") from e
    if not isinstance(body, dict) or not isinstance(body.get("events"), list):
        raise BadReport("the report has no list of events")
    version = body.get("app_version")
    events: List[Event] = []
    ring: Optional[Tuple[datetime, Tuple[str, ...]]] = None
    for e in body["events"][:REPORT_EVENTS]:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not _EVENT_ID.fullmatch(e["id"]):
            continue
        kind, at = e.get("type"), _at(e.get("at"), now)
        if kind == "emergency_notice" and isinstance(e.get("version"), str) and _VERSION.fullmatch(e["version"]):
            events.append(Event(e["id"], kind, at, {"version": e["version"]}))
        elif kind == "emergency_dial":
            words = {k: e[k] for k in _DIAL_WORDS if _word(e.get(k))}
            events.append(Event(e["id"], kind, at, {**words, **({"fallback": True} if e.get("fallback") is True else {})}))
        elif kind == "ring_check" and isinstance(e.get("problems"), list) and (ring is None or at >= ring[0]):
            ring = (at, tuple(dict.fromkeys(p for p in e["problems"][:20] if _word(p))))
    return Report(version if isinstance(version, str) and _APP_VERSION.fullmatch(version) else None, tuple(events), ring)


# ---- pairing codes --------------------------------------------------------------------------------------------------------------------------

def normalize_code(typed: str) -> Optional[str]:
    """A code as typed (any case, with or without the dash, with spaces) as its bare 8 characters, or None. Anything but ASCII letters and
    digits is refused before upper-casing (Python upper-cases "ß" to "SS"; contract/calling/v1 README "Signing strings")."""
    bare = typed.replace("-", "").replace(" ", "")
    if not _TYPED.fullmatch(bare):
        return None
    bare = bare.upper()
    return bare if all(c in ALPHABET for c in bare) else None


def show_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def code_hint(code: str) -> str:
    """What admins and the audit trail see of a code, to tell codes apart: its first HINT_CHARS characters, which leave 30 of its 40 bits."""
    return code[:HINT_CHARS]


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def code_mac(code: str, key: str) -> str:
    """The code's HMAC under one SECRETS_KEY entry, through a key made for this use only."""
    mac_key = hmac.new(key.encode(), PAIRING_MAC_LABEL, hashlib.sha256).digest()
    return hmac.new(mac_key, code.encode(), hashlib.sha256).hexdigest()


def code_macs(code: str, secrets_key: Optional[str] = None) -> List[str]:
    """The code's HMAC under every key in SECRETS_KEY, the first (the one new codes are stored under) first."""
    keys = [k.strip() for k in (settings.secrets_key if secrets_key is None else secrets_key).split(",") if k.strip()]
    if not keys:
        raise RuntimeError("SECRETS_KEY is not set")
    return [code_mac(code, k) for k in keys]


# ---- who may enroll a device on a line ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Line:
    """What the published phone system says about a phone user's line."""
    published: bool          # the user is in the published version
    adopted: bool            # the phone system was taken over in place (decision 32): it has no SIP passwords of ours (D11)
    credential: bool         # PhotonVox holds the extension's SIP password (engine_secret "extension:<ext>")
    gateway: bool            # the instance has a vox-gateway


@dataclass(frozen=True)
class Enrollment:
    """Everything an enrollment is decided on. For a pairing code there is no person: `linked` and `site_reached` are the admin's, true."""
    active: bool             # the organization is active (a suspended one keeps its devices, takes no new ones)
    linked: bool             # the line is linked to this person, and they are a direct member (not partner staff: D7)
    line: Line
    site_reached: bool       # the person's grant reaches the user's site
    active_devices: int      # on the line now
    key_in_use: bool         # another device has this key (keys are unique everywhere)
    proof_valid: bool
    proof_fresh: bool


LINE_RULES: Tuple[Tuple[str, Callable[[Line], bool]], ...] = (
    ("not_published", lambda x: not x.published),
    ("adopted", lambda x: x.adopted),
    ("no_credential", lambda x: not x.credential),
    ("no_gateway", lambda x: not x.gateway),
)



def _on_line(rule: Callable[[Line], bool]) -> Callable[[Enrollment], bool]:
    return lambda e: rule(e.line)


ENROLL_RULES: Tuple[Tuple[str, Callable[[Enrollment], bool]], ...] = (
    ("suspended", lambda e: not e.active),
    ("not_linked", lambda e: not e.linked),
    *((code, _on_line(rule)) for code, rule in LINE_RULES),
    ("site_not_reached", lambda e: not e.site_reached),
    ("too_many_devices", lambda e: e.active_devices >= MAX_DEVICES_PER_LINE),
    ("key_in_use", lambda e: e.key_in_use),
    ("bad_proof", lambda e: not e.proof_valid),
    ("stale_proof", lambda e: not e.proof_fresh),
)


@dataclass(frozen=True)
class PushUpdate:
    """Everything a device's own registration of a new push token is decided on (POST /devices/v1/self/push)."""
    active: bool             # there is such a device and it is not signed out
    proof_valid: bool        # the push string, signed by the key the device enrolled with
    proof_fresh: bool        # within five minutes of our clock
    proof_newer: bool        # later than the newest push proof accepted for the device: a captured request is never replayed (README)
    refusal: Optional[str]   # push_refusal(...) for the device's platform, the kind and the token


# In this order. `unknown_device` and `bad_proof` are answered alike (404), so nothing tells a stranger whether a device id exists; `stale_proof`
# and `replayed_proof` come only after the signature held, so they reveal nothing to anyone but the device itself.
PUSH_RULES: Tuple[Tuple[str, Callable[[PushUpdate], bool]], ...] = (
    ("unknown_device", lambda p: not p.active),
    ("bad_proof", lambda p: not p.proof_valid),
    ("stale_proof", lambda p: not p.proof_fresh),
    ("replayed_proof", lambda p: not p.proof_newer),
    ("bad_push", lambda p: p.refusal == "bad_push"),
    ("push_platform", lambda p: p.refusal == "push_platform"),
)


def may_push(p: PushUpdate) -> Optional[str]:
    """None, or the first refusal of PUSH_RULES."""
    return next((code for code, refused in PUSH_RULES if refused(p)), None)


def line_state(line: Line) -> str:
    """`ready`, or why a device cannot use the line: not_published, adopted, no_credential, no_gateway (in that order)."""
    return next((code for code, refused in LINE_RULES if refused(line)), "ready")


def may_enroll(e: Enrollment) -> Optional[str]:
    """None, or the first refusal of ENROLL_RULES: suspended, not_linked, the line's, site_not_reached, too_many_devices, key_in_use, bad_proof,
    stale_proof."""
    return next((code for code, refused in ENROLL_RULES if refused(e)), None)
