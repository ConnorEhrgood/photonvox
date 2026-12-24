"""Who may fetch which Yealink phone's files (docs/YEALINK.md, section 3). CRITICAL module (100% branch coverage): these files hold SIP passwords.

- **Every phone has an address of its own**: `<files' origin>/provision/yealink/v1/<40 random letters and digits>/`, and there a user name and a password of
  its own. The address can't be guessed (about 238 bits) and isn't enough by itself, because an address ends up in logs. It is found by its SHA-256, so the
  database doesn't hold one that works; what the phone has to be told again in every file is sealed (app/crypto.py).
- **A site's move address** (`YealinkMove`) is the same, shared by one site's phones and open for a few days. It never answers with a line or a password for
  one: only with a phone's own address and credentials, once, and only for a phone added at that site that hasn't been here yet (app/yealink/deliver.py). It is
  known to many (the previous provider, and whoever can read a file of its), so it also answers one place only: the site's own internet address (`from_the_site`).
- **A closed address stays closed.** Nothing here opens one again; a phone that is added again gets a new one.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import re
import secrets
import string
import uuid
from datetime import datetime, timedelta
from typing import List, Optional, Sequence, Tuple, Union

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import crypto
from app.config import settings
from app.models import Phone, YealinkDevice, YealinkMove, utcnow
from app.throttle import near
from app.yealink.files import Home

PATH = "/provision/yealink/v1"
ALPHABET = string.ascii_letters + string.digits         # a phone reads no escapes in an address, and takes no colon in a password
TOKEN, NAME, PASSWORD, ADMIN = 40, 16, 32, 16           # how many characters of each (the phone takes 32 at most in a name or a password)
REALM = 'Basic realm="PhotonVox phones"'
MOVE_DAYS_MAX = 14
NETWORKS_MAX = 8
WIDEST = {4: 24, 6: 48}                                 # the widest network that can still be one site's
# Addresses that only mean something inside a building: what a phone's own screen shows, never what a request from it comes from.
INSIDE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "fc00::/7", "fe80::/10")]
Door = Union[YealinkDevice, YealinkMove]


def on() -> bool:
    return settings.yealink_phones == "on" and settings.yealink_problem() is None


def _random(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def address(token: str) -> str:
    return f"{settings.yealink_files_origin}{PATH}/{token}/"


def home(row: YealinkDevice) -> Home:
    """What the phone is told: where its files are, and which name and password to show there."""
    return Home(address(crypto.unseal(row.token_sealed)), row.username, crypto.unseal(row.password_sealed))


def make_device(db: Session, phone: Phone) -> YealinkDevice:
    """The phone's own address and passwords. One per phone: called again, it gives the one that is there. The caller commits."""
    row = db.get(YealinkDevice, phone.id)
    if row is None:
        token = _random(TOKEN)
        row = YealinkDevice(phone_id=phone.id, tenant_id=phone.tenant_id, token_hash=_hash(token), token_sealed=crypto.seal(token), username=_random(NAME),
                            password_sealed=crypto.seal(_random(PASSWORD)), admin_password_sealed=crypto.seal(_random(ADMIN)))
        db.add(row)
        db.flush()
    return row


def close_device(row: YealinkDevice) -> None:
    """From now on this address answers with nothing but the file that clears the phone. Never undone."""
    row.closed_at = row.closed_at or utcnow()


def read_networks(text: str) -> List[str]:
    """The internet addresses somebody typed for a site (one or some, with spaces or commas), as networks; [] for none. ValueError, for the person, for one that
    can't be a site's."""
    out: List[str] = []
    for raw in re.split(r"[\s,;]+", text.strip()):
        if not raw:
            continue
        try:
            net = ipaddress.ip_network(near(raw), strict=False)
        except ValueError:
            raise ValueError(f"“{raw[:50]}” is not an internet address. It looks like 203.0.113.7.") from None
        if any(net.version == x.version and net.subnet_of(x) for x in INSIDE):          # type: ignore[arg-type]
            raise ValueError(f"{raw} is an address inside a building. The site's internet address is what a “what is my IP” page says there.")
        if net.prefixlen < WIDEST[net.version]:
            raise ValueError(f"{raw} is too wide for one site.")
        out.append(str(net))
    if len(out) > NETWORKS_MAX:
        raise ValueError(f"At most {NETWORKS_MAX} addresses.")
    return out


def from_the_site(move: YealinkMove, address: str) -> bool:
    """Whether this request comes from the site, as far as its addresses are known: while none is, from anywhere (`place` makes the first one the site's)."""
    def within(net: str) -> bool:
        try:
            return ipaddress.ip_address(address.split("%")[0]) in ipaddress.ip_network(net)
        except ValueError:                              # (not an address at all: the tests' client)
            return net == address
    return not move.networks or any(within(n) for n in move.networks)


def place(move: YealinkMove, address: str) -> None:
    """The first phone that is told its address says where the site is, when nobody did: from now on the move address answers nobody anywhere else."""
    if not move.networks:
        move.networks = [near(address)]


def open_move(db: Session, tenant_id: uuid.UUID, site_id: uuid.UUID, days: int, by: uuid.UUID, label: str,
              networks: Sequence[str] = ()) -> Tuple[YealinkMove, Home]:
    """A new move address for the site, and what the previous provider is told: shown this once, since only its hashes are kept. The one that was open
    closes. The caller commits."""
    close_move(db, tenant_id, site_id)
    token, password = _random(TOKEN), _random(PASSWORD)
    row = YealinkMove(tenant_id=tenant_id, site_id=site_id, token_hash=_hash(token), username=_random(NAME), password_hash=_hash(password),
                      networks=list(networks), expires_at=utcnow() + timedelta(days=days), created_by=by, created_by_label=label[:320])
    db.add(row)
    db.flush()
    return row, Home(address(token), row.username, password)


def close_move(db: Session, tenant_id: uuid.UUID, site_id: uuid.UUID) -> bool:
    return db.execute(update(YealinkMove).where(YealinkMove.tenant_id == tenant_id, YealinkMove.site_id == site_id, YealinkMove.closed_at.is_(None))
                      .values(closed_at=utcnow())).rowcount > 0


def current_move(db: Session, tenant_id: uuid.UUID, site_id: uuid.UUID, now: datetime) -> Optional[YealinkMove]:
    return db.execute(select(YealinkMove).where(YealinkMove.tenant_id == tenant_id, YealinkMove.site_id == site_id, YealinkMove.closed_at.is_(None),
                                                YealinkMove.expires_at > now)).scalar_one_or_none()


def find(db: Session, token: str, now: datetime) -> Optional[Door]:
    """The phone's or the site's address with this token; None when there is none, or a move address that is closed or over."""
    if len(token) != TOKEN:
        return None
    h = _hash(token)
    device = db.execute(select(YealinkDevice).where(YealinkDevice.token_hash == h)).scalar_one_or_none()
    if device is not None:
        return device
    return db.execute(select(YealinkMove).where(YealinkMove.token_hash == h, YealinkMove.closed_at.is_(None), YealinkMove.expires_at > now)).scalar_one_or_none()


def presented(authorization: str) -> Optional[Tuple[str, str]]:
    """The name and password of a Basic `Authorization` header, or None."""
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        name, colon, password = base64.b64decode(value.strip(), validate=True).decode().partition(":")
    except (binascii.Error, ValueError):
        return None
    return (name, password) if colon else None


def allowed(row: Door, shown: Optional[Tuple[str, str]]) -> bool:
    """Whether the name and password are this address's own (compared in constant time, both always)."""
    if shown is None:
        return False
    kept = row.password_hash if isinstance(row, YealinkMove) else _hash(crypto.unseal(row.password_sealed))
    name = hmac.compare_digest(shown[0].encode(), row.username.encode())
    return hmac.compare_digest(_hash(shown[1]), kept) and name
