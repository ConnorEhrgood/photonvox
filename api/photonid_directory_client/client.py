"""The reference client every product vendors: pull the directory's changes into your Projection, verify a notice, resolve a person at first sign-in.

    client = DirectoryClient("https://api.account.photonind.com", credential, MyProjection(), notice_secrets=[...])
    client.sync_once()                         # on start, every few minutes, and when a notice arrives
    client.handle_notice(request.headers["X-PhotonID-Signature"], raw_body)     # in POST /directory/v1/notify
    client.notify("guard", org_id, event_id, [person_id], "Front door", "Person · Main plant", "/org/acme/camera/1")   # a push to the Photon app

Pure Python plus httpx. Nothing here talks to your database: that is the Projection."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

import httpx

from .notice import NoticeError, verify_notice
from .projection import KINDS, Doc, Projection

__all__ = ["DirectoryClient", "DirectoryError", "AuthError", "RateLimited", "NotificationRefused", "Change", "SyncResult", "Resolved", "NoticeError"]
_ORDER = {k: i for i, k in enumerate(KINDS)}      # organizations first, access last (the copy must tolerate any order; this is only tidy)


class DirectoryError(Exception):
    """The directory answered with something unexpected, or could not be reached."""


class AuthError(DirectoryError):
    """The credential was refused (401): it was revoked, expired after a rotation, or is wrong."""


class RateLimited(DirectoryError):
    """`notify`: above the directory's rate limit for this organization (429). Try again after `retry_after` seconds, with the same idempotency key."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"rate limited: retry after {retry_after} s")
        self.retry_after = retry_after


class NotificationRefused(DirectoryError):
    """`notify`: the directory refused the notification itself (404: the organization does not exist or does not have the product; 422: the request
    is malformed). Sending it again will not help."""


@dataclass(frozen=True)
class Change:
    seq: int
    kind: str
    key: str
    op: str                                  # "upsert" or "remove"
    data: Optional[Doc] = None

    @staticmethod
    def parse(raw: Dict[str, Any]) -> "Change":
        if raw["kind"] not in KINDS or raw["op"] not in ("upsert", "remove"):
            raise DirectoryError(f"unknown change {raw.get('kind')!r}/{raw.get('op')!r}")
        return Change(int(raw["seq"]), raw["kind"], str(raw["key"]), raw["op"], raw.get("data"))


@dataclass
class SyncResult:
    changes: int = 0                         # entities upserted or removed
    pages: int = 0
    snapshot: bool = False                   # a full snapshot was taken (first sync, or the directory asked for a restart)
    cursor: int = 0
    removed_stale: int = 0                   # snapshot only: entities the copy held that the directory no longer has


@dataclass(frozen=True)
class Resolved:
    person: Doc
    access: List[Doc]
    organizations: List[Doc]
    sites: List[Doc]
    as_of: int


@dataclass
class DirectoryClient:
    base_url: str
    credential: str                          # "<client id>.<secret>"
    projection: Projection
    notice_secrets: Sequence[str] = ()
    http: Optional[httpx.Client] = None      # inject one to test (an httpx.MockTransport, or a TestClient)
    page_size: int = 500
    timeout_s: float = 15.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # -- plumbing ------------------------------------------------------------------------------------------------------------------------------

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> httpx.Response:
        client = self.http or httpx.Client(timeout=self.timeout_s)
        try:
            r = client.get(self.base_url.rstrip("/") + path if self.http is None else path, params=params, headers={"Authorization": f"Bearer {self.credential}"})
        except httpx.HTTPError as e:
            raise DirectoryError(f"directory unreachable: {type(e).__name__}") from e
        finally:
            if self.http is None:
                client.close()
        if r.status_code == 401:
            raise AuthError("the directory refused this credential")
        return r

    # -- pulling -------------------------------------------------------------------------------------------------------------------------------

    def sync_once(self) -> SyncResult:
        """Bring the copy up to date: pull until there is nothing more. Safe to call from several places; calls are serialized.

        A first sync (cursor 0) is a snapshot. If the directory says the cursor cannot be continued (409 reset: removals this copy never saw were
        purged, or the directory was restored from an older backup) a new snapshot is taken and what it does not contain is dropped."""
        with self._lock:
            cursor = self.projection.get_cursor()
            if cursor == 0:
                return self._snapshot()
            result = SyncResult(cursor=cursor)
            while True:
                r = self._get("/v1/sync", {"cursor": cursor, "limit": self.page_size})
                if r.status_code == 409 and r.json().get("reset"):
                    return self._snapshot()
                page = self._page(r)
                changes = [Change.parse(c) for c in page["changes"]]
                with self.projection.transaction():
                    self._apply(changes)
                    if page["cursor"] != cursor:
                        self.projection.set_cursor(page["cursor"])
                cursor = page["cursor"]
                result.pages, result.changes, result.cursor = result.pages + 1, result.changes + len(changes), cursor
                if not page["has_more"]:
                    return result

    def _snapshot(self) -> SyncResult:
        """Read everything from the beginning. The stored cursor is not moved until the whole snapshot is in and the stale entities are gone, so a
        crash half-way leaves the copy where it was and the next attempt starts the snapshot again."""
        seen: Dict[str, Set[str]] = {k: set() for k in KINDS}
        result = SyncResult(snapshot=True)
        cursor = 0
        while True:
            # `snapshot=true`: these pages continue one snapshot, so they are not refused when the cursor lies below the forgotten-removals floor.
            r = self._get("/v1/sync", {"cursor": cursor, "limit": self.page_size, "snapshot": "true"})
            page = self._page(r)
            changes = [Change.parse(c) for c in page["changes"]]
            with self.projection.transaction():
                self._apply(changes)
            for c in changes:
                if c.op == "upsert":
                    seen[c.kind].add(c.key)
                else:
                    seen[c.kind].discard(c.key)
            cursor = page["cursor"]
            result.pages, result.changes = result.pages + 1, result.changes + len(changes)
            if not page["has_more"]:
                break
        with self.projection.transaction():
            for kind in KINDS:
                for key in set(self.projection.known_keys(kind)) - seen[kind]:
                    self.projection.remove(kind, key)
                    result.removed_stale += 1
            self.projection.set_cursor(cursor)
        result.cursor = cursor
        return result

    @staticmethod
    def _page(r: httpx.Response) -> Dict[str, Any]:
        if r.status_code != 200:
            raise DirectoryError(f"directory answered {r.status_code}")
        page = r.json()
        for field_ in ("cursor", "has_more", "changes"):
            if field_ not in page:
                raise DirectoryError(f"sync answer without {field_!r}")
        return page

    def _apply(self, changes: Iterable[Change]) -> None:
        p = self.projection
        upserts = {"organization": p.upsert_organization, "site": p.upsert_site, "person": p.upsert_person, "access": p.upsert_access}
        changes = list(changes)
        for c in (c for c in changes if c.op == "remove"):
            p.remove(c.kind, c.key)
        for c in sorted((c for c in changes if c.op == "upsert"), key=lambda c: _ORDER[c.kind]):
            upserts[c.kind](c.data or {})

    # -- notices -------------------------------------------------------------------------------------------------------------------------------

    def verify_notice(self, header: str, body: bytes, now: Optional[int] = None) -> Dict[str, Any]:
        return verify_notice(header, body, self.notice_secrets, now)

    def handle_notice(self, header: str, body: bytes, now: Optional[int] = None) -> Optional[SyncResult]:
        """Verify a notice and pull. Raises NoticeError for one that is not genuine (answer 401 and do nothing). Returns None when the notice is
        about changes this copy already has (a late or repeated notice), otherwise the result of the pull. A notice is a hint: its content is never
        trusted for anything but "hurry"."""
        notice = self.verify_notice(header, body, now)
        seq = notice.get("seq")
        if isinstance(seq, int) and seq <= self.projection.get_cursor():
            return None
        return self.sync_once()

    # -- first sign-in -------------------------------------------------------------------------------------------------------------------------

    def resolve(self, sub: str) -> Optional[Resolved]:
        """What the directory knows of the person with this sign-in identity, for the first sign-in after an invitation (before your copy has caught
        up). None: nothing yet, so say "your access is being set up". Use `sync_once()` afterwards to bring the copy up to date; do not write the
        resolved documents into the copy yourself (they may be older than what a pull has already applied)."""
        r = self._get("/v1/resolve", {"sub": sub})
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise DirectoryError(f"directory answered {r.status_code}")
        b = r.json()
        return Resolved(b["person"], b["access"], b["organizations"], b["sites"], b["as_of"])

    # -- still in the organization? ------------------------------------------------------------------------------------------------------------

    def standing(self, person_ids: Sequence[Any]) -> Dict[str, Dict[str, Any]]:
        """Whether these people still belong to the organizations that have your product (contract/standing.schema.json), by person id:
        `{"person_id", "status": "active" | "disabled" | "unknown", "organizations": [ids]}`. The feed speaks of access only: `remove("person", ...)` means "no access
        to this product any more" and not "has left". Ask here, 100 ids at a time, before you act on more than access. Raises DirectoryError when there is no
        answer: then nothing is known, so change nothing (a directory older than 1.2.0 answers 404)."""
        out: Dict[str, Dict[str, Any]] = {}
        ids = [str(p) for p in person_ids]
        for i in range(0, len(ids), 100):
            r = self._get("/v1/standing", {"person_id": ids[i:i + 100]})
            if r.status_code != 200:
                raise DirectoryError(f"directory answered {r.status_code}")
            out.update({p["person_id"]: p for p in r.json()["people"]})
        return out

    # -- signing somebody out everywhere -------------------------------------------------------------------------------------------------------

    def sign_out(self, product_key: str, sub: str, by: str = "") -> Dict[str, Any]:
        """Sign the person with this sign-in identity out of PhotonID and every product, on every browser and phone (contract/sign-out.schema.json). For a
        product whose staff reset people's sign-ins (PhotonBoard); any other is refused (AuthError). `by`: who asked for it, for the directory's audit trail.
        Returns `{"known", "signed_out_before", "sessions_ended", "phones"}`. `known` false: the directory knows nobody with this identity, so no other product
        does either. `sessions_ended` null: PhotonID has not confirmed yet; the directory goes on trying. Safe to repeat. Raises RateLimited, or DirectoryError
        when it was not done (a directory older than 1.3.0 answers 404)."""
        route = f"/v1/products/{product_key}/sign-out"
        client = self.http or httpx.Client(timeout=max(self.timeout_s, 30.0))        # (it ends the person's sessions at PhotonID before it answers)
        try:
            r = client.post(self.base_url.rstrip("/") + route if self.http is None else route, json={"sub": sub, "by": by[:320]}, headers={"Authorization": f"Bearer {self.credential}"})
        except httpx.HTTPError as e:
            raise DirectoryError(f"directory unreachable: {type(e).__name__}") from e
        finally:
            if self.http is None:
                client.close()
        if r.status_code in (401, 403):
            raise AuthError(f"the directory refused this credential ({r.status_code})")
        if r.status_code == 429:
            raise RateLimited(60)
        if r.status_code != 200:
            raise DirectoryError(f"directory answered {r.status_code}")
        return r.json()

    # -- publishing your catalogue -------------------------------------------------------------------------------------------------------------

    def publish_roles(self, product_key: str, roles: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Publish this product's full role catalogue (see the directory's contract). Roles not listed are retired."""
        client = self.http or httpx.Client(timeout=self.timeout_s)
        try:
            r = client.put(self.base_url.rstrip("/") + f"/v1/products/{product_key}/roles" if self.http is None else f"/v1/products/{product_key}/roles",
                           json={"roles": roles}, headers={"Authorization": f"Bearer {self.credential}"})
        except httpx.HTTPError as e:
            raise DirectoryError(f"directory unreachable: {type(e).__name__}") from e
        finally:
            if self.http is None:
                client.close()
        if r.status_code == 401:
            raise AuthError("the directory refused this credential")
        if r.status_code != 200:
            raise DirectoryError(f"directory answered {r.status_code}: {r.text[:200]}")
        return r.json()

    # -- push notifications to the Photon app --------------------------------------------------------------------------------------------------------

    def notify(self, product_key: str, organization_id: Any, idempotency_key: str, person_ids: Sequence[Any], title: str, body: str, path: str,
               urgent: bool = False, collapse_key: Optional[str] = None, ttl_s: int = 1800) -> Dict[str, Any]:
        """Hand a notification to the directory, which delivers it to the Photon app on every device of each person who still has access to this product
        in this organization and has not switched it off (contract/notifications.schema.json). Returns the answer:
        `{"devices": n, "accepted": [person ids], "skipped": [{"person_id", "reason": "no_access" | "no_device" | "muted"}]}`.

        Idempotent: the same `idempotency_key` (your own id for this notification, 1-80 characters) gets the first answer and sends nothing again, so
        retry until you get an answer. `path` is an address inside your product starting with one "/"; the app puts "/<product_key>" in front.
        Raises DirectoryError on a network error or a 5xx (retry), RateLimited on 429 (retry after `retry_after`), NotificationRefused on 404 or 422 (do
        not retry), AuthError on 401 or 403."""
        payload: Dict[str, Any] = {"organization_id": str(organization_id), "idempotency_key": idempotency_key, "person_ids": [str(p) for p in person_ids],
                                   "title": title, "body": body, "path": path, "urgent": urgent, "ttl_s": ttl_s}
        if collapse_key is not None:
            payload["collapse_key"] = collapse_key
        route = f"/v1/products/{product_key}/notifications"
        client = self.http or httpx.Client(timeout=self.timeout_s)
        try:
            r = client.post(self.base_url.rstrip("/") + route if self.http is None else route, json=payload, headers={"Authorization": f"Bearer {self.credential}"})
        except httpx.HTTPError as e:
            raise DirectoryError(f"directory unreachable: {type(e).__name__}") from e
        finally:
            if self.http is None:
                client.close()
        if r.status_code in (401, 403):
            raise AuthError(f"the directory refused this credential ({r.status_code})")
        if r.status_code in (200, 202):
            return r.json()
        if r.status_code == 429:
            try:
                wait = max(1, int(r.headers.get("Retry-After", "60")))
            except ValueError:
                wait = 60
            raise RateLimited(wait)
        if 400 <= r.status_code < 500:
            raise NotificationRefused(f"directory answered {r.status_code}: {r.text[:200]}")
        raise DirectoryError(f"directory answered {r.status_code}")

    def undelivered(self, product_key: str) -> List[Dict[str, Any]]:
        """Your urgent notifications that somebody has not got (contract/undelivered.schema.json), newest first; empty is good news. `notify`'s "accepted"
        means only that the directory has taken the notification over, so ask here every minute or so and act on what comes back:
        `{"idempotency_key", "organization_id", "created_at", "expires_at", "waiting": [person ids], "not_reached": [person ids]}`. `waiting`: still being
        tried after a minute. `not_reached`: given up in the last hour. The same notification comes back at every call for as long as that is so: remember
        by `idempotency_key` what you have acted on. Raises AuthError on 401 or 403, else DirectoryError (a directory older than 1.2.0 answers 404)."""
        r = self._get(f"/v1/products/{product_key}/notifications/undelivered")
        if r.status_code == 403:
            raise AuthError("the directory refused this credential (403)")
        if r.status_code != 200:
            raise DirectoryError(f"directory answered {r.status_code}")
        return r.json()["notifications"]
