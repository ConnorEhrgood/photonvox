"""How a GDMS API request is signed (docs/GDMS.md §2, from Grandstream's reference "Signature Method"). CRITICAL module (100% branch coverage).

Every call but the token's carries `access_token`, `timestamp` (milliseconds) and `signature` in its query string. The signature is the lowercase
hex SHA-256 of

    "&" + the query's parameters, with client_id and client_secret added, sorted by name, as name=value joined by "&" + "&"

and, for a request with a body, the body's own lowercase hex SHA-256 and a closing "&" after that:

    sha256("&access_token=…&client_id=…&client_secret=…&timestamp=…&" + sha256(body) + "&")

client_id and client_secret are part of what is hashed and are never sent. The token call sends the password as sha256(md5(password)), both
lowercase hex: PhotonVox stores only that value (sealed), never the password itself.

Pure: no clock and no network; `verify` is what the fake GDMS (tests/fake_gdms.py) checks, so both sides share one definition.
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Mapping, Optional

# The parameters a request carries for the signature, never the secret ones.
SENT = ("access_token", "timestamp", "signature")


def password_hash(password: str) -> str:
    """What the token call sends as `password`: sha256 of the lowercase hex md5 of the password, lowercase hex."""
    return hashlib.sha256(hashlib.md5(password.encode()).hexdigest().encode()).hexdigest()


def body_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def canonical(params: Mapping[str, str], client_id: str, client_secret: str, body: Optional[bytes]) -> str:
    """The string that is hashed. `params`: the query's parameters as sent (access_token, timestamp and any others), without `signature`.
    Sorted by plain code-point order (the reference: ascending, upper and lower case kept apart)."""
    if "signature" in params:
        raise ValueError("the signature is not part of what is signed")
    every = {**{k: str(v) for k, v in params.items()}, "client_id": client_id, "client_secret": client_secret}
    text = "&" + "&".join(f"{k}={every[k]}" for k in sorted(every)) + "&"
    if body:
        text += body_hash(body) + "&"
    return text


def sign(params: Mapping[str, str], client_id: str, client_secret: str, body: Optional[bytes]) -> str:
    return hashlib.sha256(canonical(params, client_id, client_secret, body).encode()).hexdigest()


def verify(params: Mapping[str, str], client_id: str, client_secret: str, body: Optional[bytes]) -> bool:
    """Whether a request's `signature` is right for its other parameters and body (constant-time compare)."""
    got = params.get("signature")
    if not got:
        return False
    rest = {k: v for k, v in params.items() if k != "signature"}
    return hmac.compare_digest(sign(rest, client_id, client_secret, body), str(got))
