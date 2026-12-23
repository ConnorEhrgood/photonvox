"""What a product implements: its read-only local copy of the part of the directory that concerns it.

The directory sends four kinds of thing, each keyed by a string:

  organization   key = organization id.   {id, name, slug, former_slugs, partner_id, home_region, status, plan_key, products, demo}
                 `slug`: the organization's address in every product, /org/<slug>/ (the suite's URL convention; only the directory gives it).
                 `former_slugs`: every slug it had before: a link with one of them redirects to /org/<slug>/ (never to another organization).
                 `products`: the keys of ALL the products the organization has switched on (sorted; always includes the product you are, because you are
                 only told about organizations that have you), e.g. ["board", "guard"]. Keys only: no plans, counts or other products' data. Switching any product
                 on or off sends the organization again to every product it still has. `plan_key` is YOUR plan only.
                 `demo`: true only for Photon's demo organization (simulated devices, shown to prospects; photon-suite DEMO.md): leave it out of billing,
                 usage counts and platform alerts. Added 2026-11-14: treat a document without it (a copy pulled before) as false.
  site           key = site id.           {id, organization_id, slug, name, address, timezone, latitude, longitude, status}
  person         key = person id.         {id, sub, email, name, status, platform_admin, partners}
                 `sub` is the OIDC subject; null until the person has an account.
                 `platform_admin`: Photon platform staff. `partners`: [{partner_id, slug, role: "owner" | "admin" | "staff"}], the person's partner
                 memberships, sorted by partner id, limited to partners with a customer that has you switched on (partner "photon" always listed).
                 Use these instead of a local list of staff: Photon's staff are the platform administrators (`platform_admin`) and the members, in any
                 role, of the partner with slug "photon".
                 They say who someone is, never what they may do in an organization: that is the access rows alone (a staff member who is also a direct
                 owner arrives with `source: "direct"`; read `partners`, not `source`, to tell staff).
                 You are told about a person while they have access with you somewhere, AND about Photon staff while you are switched on for any
                 organization, even with no access row: such a person signs in with no organization (decide what your platform pages give them).
                 Both fields were added on 2026-11-13: treat a document without them (a copy pulled before) as false / [] until the next pull.
                 `signed_out_before`: only there when somebody has signed the person out everywhere (a lost phone, a stolen account): the moment, as an ISO
                 time. Store what `signed_out_before(doc, <what you hold>)` returns, and answer 401 to every access token for which
                 `is_signed_out(claims, <what you hold>)` is true. PhotonID goes on renewing the tokens of a browser or phone that was signed in, for up to
                 90 days, so without this check nobody is signed out. Added 2026-12-23 (client 1.3.0). No such field, or an empty one: nothing to refuse.
  access         key = "<person id>:<organization id>"
                 {person_id, organization_id, role, scope: {"type": "all"} | {"type": "sites", "site_ids": [...]}, source: "direct" | "partner", expires_at,
                  others: [{role, scope, source}, ...]}

Rules for implementers:
  * Do NOT enforce foreign keys between the four kinds. They arrive in the order the changes were made, page by page; an access row can arrive before the
    site it names. The copy is eventually consistent, and always consistent once a pull is complete.
  * A person's role at a site is the STRONGEST role whose scope includes that site, among the row's own (`role`, `scope`) and its `others`. Usually `others`
    is empty. A site-limited admin who is also a whole-organization viewer arrives as role admin / scope sites [A] / others [viewer / all]: admin on A, viewer
    everywhere else. A product that reads only `role` and `scope` under-grants (never over-grants).
  * `expires_at` on an access row is the moment it stops being true. Treat the access as gone after it, even before the directory's next change arrives
    (the directory works out the replacement and sends it within about a minute).
  * Authorization reads this copy only. A directory outage stops only changes to it, never anyone's access.
  * `home_region` is stored with the organization from the first migration, even while every organization is in `us-east`.
  * Every method must be idempotent: the same document may be applied twice.
  * `signed_out_before` never goes back: keep the later of what you hold and what comes, also when a document comes without it (an older directory, or one
    restored from a backup), when the person is removed and comes back, and after a snapshot.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Iterator, Mapping, Optional

KINDS = ("organization", "site", "person", "access")
Doc = Dict[str, Any]

# PhotonID (Zitadel 4.23.2) names a sign-in in the `jti` of its access tokens: "V2_<sign-in>-at_<token>". The first number stays the same however often the
# token is renewed, and holds the time it was made: 10 ms steps since 2019-04-29 above 24 other bits. (photonid tests/real checks it before every upgrade.)
_SIGN_IN = re.compile(r"V2_([0-9]{12,19})-at_[0-9]+")
_SIGN_IN_EPOCH = 1_556_496_000
_LONGEST_S = 400 * 86_400       # no sign-in is renewed for longer than this: a number that says so is not one of these
_CLOCK_S = 60                   # the sign-in may seem this much later than the token (whole seconds, and PhotonID's machines among themselves)
_AHEAD = timedelta(hours=1)     # a moment further ahead than this is a mistake: believed, it would lock the person out until then


def signed_out_before(doc: Mapping[str, Any], held: Optional[datetime] = None, now: Optional[datetime] = None) -> Optional[datetime]:
    """What to store for this person: the later of the document's `signed_out_before` and what you hold. A document without one (or with an empty, unreadable or
    impossible one) changes nothing: a person is signed out by a real moment only, never by a missing or broken one."""
    held = held.replace(tzinfo=timezone.utc) if held is not None and held.tzinfo is None else held
    try:
        said = datetime.fromisoformat(str(doc.get("signed_out_before") or "").replace("Z", "+00:00"))
    except ValueError:
        return held
    said = said.replace(tzinfo=timezone.utc) if said.tzinfo is None else said
    if said > (now or datetime.now(timezone.utc)) + _AHEAD:
        return held
    return said if held is None or said > held else held


def signed_in_at(claims: Mapping[str, Any]) -> Optional[float]:
    """When the sign-in behind this access token was made (seconds since 1970), or None when the token does not say.

    Not `iat`: a renewed token has a new one, and whoever holds a stolen refresh token renews for months. The token's `jti` names the sign-in itself (above).
    One that does not look like that, or does not fit the token's own time (another version of PhotonID), counts from `iat` instead: then tokens from before
    the moment are still refused, and only those renewed afterward are not."""
    iat = claims.get("iat")
    if isinstance(iat, bool) or not isinstance(iat, (int, float)):
        return None
    found = _SIGN_IN.fullmatch(str(claims.get("jti") or ""))
    if found:
        made = _SIGN_IN_EPOCH + (int(found.group(1)) >> 24) / 100
        if iat - _LONGEST_S < made <= iat + _CLOCK_S:
            return made
    return float(iat)


def is_signed_out(claims: Mapping[str, Any], before: Optional[datetime]) -> bool:
    """Whether this (verified) access token is from a sign-in that was ended by "Sign out everywhere": answer 401, as for a token that ran out. `before`: what you
    hold for the person; None: nobody signed them out, so never. A token that does not say when it was made is refused once there is a moment to compare."""
    if before is None:
        return False
    if before.tzinfo is None:
        before = before.replace(tzinfo=timezone.utc)
    made = signed_in_at(claims)
    return made is None or made < before.timestamp()


class Projection(ABC):
    @abstractmethod
    def get_cursor(self) -> int:
        """How far this copy has been brought: 0 for a copy that has never been synced."""

    @abstractmethod
    def set_cursor(self, cursor: int) -> None: ...

    @abstractmethod
    def upsert_organization(self, doc: Doc) -> None: ...

    @abstractmethod
    def upsert_site(self, doc: Doc) -> None: ...

    @abstractmethod
    def upsert_person(self, doc: Doc) -> None: ...

    @abstractmethod
    def upsert_access(self, doc: Doc) -> None: ...

    @abstractmethod
    def remove(self, kind: str, key: str) -> None:
        """Forget this entity. Removing something that is not there is not an error."""

    @abstractmethod
    def known_keys(self, kind: str) -> Iterable[str]:
        """Every key of this kind the copy holds now (used after a snapshot, to drop what the directory no longer has)."""

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Everything applied inside one `with` (a page of changes and the cursor that goes with it) must commit together or not at all.
        The default does nothing: override it with your database transaction."""
        yield
