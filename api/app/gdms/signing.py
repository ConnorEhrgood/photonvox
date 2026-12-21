"""How a GDMS API request is signed (docs/GDMS.md §2, from Grandstream's reference "Signature Method"). CRITICAL module (100% branch coverage).

Every call but the token's carries `access_token`, `timestamp` (milliseconds) and `signature` in its query string. The signature is the lowercase
hex SHA-256 of

    "&" + the query's parameters, with client_id and client_secret added, sorted by name, as name=value joined by "&" + "&"

and, for a request with a body, the body's own lowercase hex SHA-256 and a closing "&" after that:

    sha256("&access_token=…&client_id=…&client_secret=…&timestamp=…&" + sha256(body) + "&")

client_id and client_secret are part of what is hashed and are never sent. The token call sends the password as sha256(md5(password)), both
lowercase hex: PhotonVox stores only that value (sealed), never the password itself.

A request that carries a FORM (a multipart upload, e.g. `device/config/xml`) is signed without the body's hash: every text field of the form is one more
parameter beside the query's, and each file field is one more whose value is the lowercase hex MD5 of the file's bytes (the reference's "Signature Calculation
2"; docs/GDMS.md "Paging speakers"):

    sha256("&access_token=…&client_id=…&client_secret=…&mac=…&orgId=…&timestamp=…&xml=<md5 of the file>&")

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


def file_hash(data: bytes) -> str:
    """What a form's file field counts as in the signature: the lowercase hex MD5 of the file's bytes."""
    return hashlib.md5(data).hexdigest()


def form_params(params: Mapping[str, str], fields: Mapping[str, str], files: Mapping[str, bytes]) -> dict:
    """The query's parameters, the form's text fields and each file's MD5, as one set (the form's names may not repeat the query's: a clash is a bug)."""
    out = {k: str(v) for k, v in params.items()}
    for k, v in {**{k: str(v) for k, v in fields.items()}, **{k: file_hash(v) for k, v in files.items()}}.items():
        if k in out:
            raise ValueError(f"{k} is both a query parameter and a form field")
        out[k] = v
    return out


def sign_form(params: Mapping[str, str], fields: Mapping[str, str], files: Mapping[str, bytes], client_id: str, client_secret: str) -> str:
    return sign(form_params(params, fields, files), client_id, client_secret, None)


def verify_form(params: Mapping[str, str], fields: Mapping[str, str], files: Mapping[str, bytes], client_id: str, client_secret: str) -> bool:
    """`verify` for a request with a form: `params` is the query (with `signature`), `fields` and `files` the form's parts."""
    got = params.get("signature")
    if not got:
        return False
    rest = {k: v for k, v in params.items() if k != "signature"}
    return hmac.compare_digest(sign_form(rest, fields, files, client_id, client_secret), str(got))
