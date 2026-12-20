"""app/gateway/registry.py (docs/A1-PLAN.md D3-D5, §6.4, §8.4; CRITICAL): the snapshot a gateway gets. It reproduces the contract's samples
and seal vector byte for byte, always passes registry.schema.json and the rules across fields (the contract test's reference judge), carries
only devices that may call, credentials only for lines a device uses, tombstones for 30 days (the newest first within the cap), and a
content hash that ignores the revision and time and nothing else."""
from __future__ import annotations

import base64
import dataclasses
import itertools
import json
import pathlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jsonschema import Draft202012Validator

from app.document.model import PhoneSystem as Document
from app.gateway import registry
from app.gateway.registry import Device, Head
from tests.unit.test_gateway_contract import judge

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract" / "gateway" / "v1"
VECTORS = json.loads((ROOT / "vectors.json").read_text())
SAMPLE = json.loads((ROOT / "samples" / "registry.1.json").read_text())
SAMPLE_2 = json.loads((ROOT / "samples" / "registry.2.json").read_text())
ENVELOPE = json.loads((ROOT / "samples" / "envelope.1.json").read_text())
SCHEMA = Draft202012Validator(json.loads((ROOT / "registry.schema.json").read_text()))
SECRET = VECTORS["secrets"]["current"]
UTC = timezone.utc
NOW = datetime(2026, 12, 15, 14, 3, 11, 402000, tzinfo=UTC)
HEAD = Head(instance_id=SAMPLE["instance_id"], phone_system_id=SAMPLE["phone_system_id"], tenant_id=SAMPLE["tenant_id"], domain=SAMPLE["domain"],
            status="active")
ADA, CY, TOMB = (uuid.UUID(d["id"]) for d in SAMPLE["devices"])
KEYS = {d["id"]: d["public_key"] for d in SAMPLE["devices"]}
PERSON = uuid.UUID("5e0c7a1d-2b4f-4c86-9d3e-1f7a6b8c2d40")
SITE = "1b2c3d4e-0000-4000-8000-000000000001"


def user(name, ext, ring="everywhere"):
    return SimpleNamespace(name=name, extension=ext, ring=ring)


USERS = {"u-ada": user("Ada Park", "201"), "u-cy": user("Cy Ortiz", "203", "app")}
PASSWORDS = {"extension:201": "TESTONLYnotApassword0001"}


def dev(id_, user_key="u-ada", person=None, revoked=None, platform="browser", key=None):
    return Device(id=id_, user_key=user_key, person_id=person, platform=platform, public_key=key or KEYS.get(str(id_), KEYS[str(ADA)]),
                  wake="none", revoked_at=revoked)


SAMPLE_DEVICES = [dev(ADA, person=PERSON), dev(CY, "u-cy"), dev(TOMB, revoked=datetime(2026, 12, 15, tzinfo=UTC))]


def build(users=USERS, devices=SAMPLE_DEVICES, links=None, secrets=PASSWORDS, head=HEAD, now=NOW, key=SECRET):
    return registry.build(head, users, devices, {"u-ada": PERSON} if links is None else links, secrets.get, key, now)


def valid(snapshot):
    """registry.schema.json, and the rules across fields as the contract's reference judge answers them (a gateway holding nothing)."""
    errors = sorted(e.message for e in SCHEMA.iter_errors(snapshot))
    assert not errors, errors
    req = {"method": "PUT", "domain": snapshot["domain"], "instance_id": snapshot["instance_id"], "revision": snapshot["revision"], "snapshot": snapshot}
    assert judge({}, req) == (200, "", {"revision": snapshot["revision"]})


# ---- the contract's samples and vectors ----

def test_the_build_makes_the_contract_sample_and_the_seal_its_vector_byte_for_byte():
    body, _hash = build()
    snap = registry.stamp(body, SAMPLE["revision"], NOW)
    assert snap == SAMPLE and list(snap) == list(SAMPLE)
    s = VECTORS["seal"]
    text = registry.plaintext(snap)
    assert text.decode() == s["plaintext"]
    env = registry.seal(SECRET, s["instance_id"], s["domain"], s["revision"], text, bytes.fromhex(s["nonce_hex"]))
    assert env == ENVELOPE == {"instance_id": s["instance_id"], "revision": s["revision"], "sealed": s["sealed"]}
    assert registry.aad(s["instance_id"], s["domain"], s["revision"]).decode() == s["aad"]
    assert registry.registry_key(SECRET).hex() == VECTORS["hkdf"]["keys"]["current"]
    valid(snap)


def test_a_device_woken_by_push_carries_its_token_in_the_sample_form_and_only_when_it_has_a_usable_one():
    sample = json.loads((ROOT / "samples" / "registry.3.json").read_text())
    pushed = sample["devices"][0]
    assert pushed["wake"] == "fcm" and set(pushed["push"]) == {"kind", "token"} and list(pushed) == ["id", "user", "platform", "public_key", "wake", "push", "state"]
    token = pushed["push"]["token"]
    ada = Device(id=ADA, user_key="u-ada", person_id=PERSON, platform="android", public_key=KEYS[str(ADA)], wake="fcm", revoked_at=None, push_token=token)
    body, h = build(devices=[ada, dev(CY, "u-cy"), dev(TOMB, revoked=datetime(2026, 12, 15, tzinfo=UTC))])
    snap = registry.stamp(body, sample["revision"], NOW)
    assert snap == sample and list(snap["devices"][0]) == list(pushed)
    valid(snap)
    assert build(devices=[dataclasses.replace(ada, push_token=token + "x"), dev(CY, "u-cy"), dev(TOMB, revoked=datetime(2026, 12, 15, tzinfo=UTC))])[1] != h
    # No usable token (none, one that did not open, one outside the form): the device is listed as waking nothing, and the snapshot stays valid.
    for bad in (None, "", "short", "has a space in it 0123456789", "x" * 1025):
        body, _h = build(devices=[dataclasses.replace(ada, push_token=bad)])
        assert body["devices"][0]["wake"] == "none" and "push" not in body["devices"][0]
        valid(registry.stamp(body, 1, NOW))
    # A token the device is not woken by (wake none) is never sent, and a signed-out device carries neither.
    body, _h = build(devices=[dataclasses.replace(ada, wake="none", push_token=token)])
    assert "push" not in body["devices"][0]
    body, _h = build(devices=[dataclasses.replace(ada, revoked_at=NOW, push_token=token)])
    assert set(body["devices"][0]) == {"id", "user", "platform", "public_key", "state", "until"}
    assert token not in json.dumps(body)


def test_a_suspended_organization_with_only_a_tombstone_is_the_second_sample():
    head = Head(**{**HEAD.__dict__, "status": "suspended"})
    tomb = dev(TOMB, revoked=datetime(2026, 12, 15, tzinfo=UTC), key=SAMPLE_2["devices"][0]["public_key"])
    body, _h = build(devices=[tomb], head=head)
    assert registry.stamp(body, SAMPLE_2["revision"], NOW) == SAMPLE_2


def open_(env, domain, secret=SECRET):
    raw = base64.urlsafe_b64decode(env["sealed"] + "=" * (-len(env["sealed"]) % 4))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"photonvox-gateway", info=b"registry.v1").derive(secret.encode())
    return AESGCM(key).decrypt(raw[:12], raw[12:], f"photonvox-registry.v1\n{env['instance_id']}\n{domain}\n{env['revision']}".encode())


def test_a_seal_takes_a_fresh_nonce_each_time_and_opens_with_the_vectors_algorithm():
    text = registry.plaintext(registry.stamp(build()[0], 7, NOW))
    a, b = (registry.seal(SECRET, HEAD.instance_id, HEAD.domain, 7, text) for _ in range(2))
    assert a["sealed"] != b["sealed"] and open_(a, HEAD.domain) == open_(b, HEAD.domain) == text
    assert len(base64.urlsafe_b64decode(a["sealed"] + "==")) == registry.NONCE_BYTES + len(text) + 16


def test_the_plaintext_is_compact_utf8_and_the_canonical_form_sorted():
    body = {"b": "Zoë", "a": [1, 2]}
    assert registry.plaintext(body) == '{"b":"Zoë","a":[1,2]}'.encode()
    assert registry.canonical(body) == '{"a":[1,2],"b":"Zoë"}'.encode()


# ---- who is carried ----

def ids(body, state="active"):
    return [d["id"] for d in body["devices"] if d["state"] == state]


def test_lines_are_exactly_the_published_users_with_an_active_device():
    body, _h = build(users={**USERS, "u-ben": user("Ben Office", "202")})
    assert [x["user"] for x in body["lines"]] == ["u-ada", "u-cy"]                 # Ben has no device: no line, no credential (D5)
    asked = []
    registry.build(HEAD, {**USERS, "u-ben": user("Ben Office", "202")}, SAMPLE_DEVICES, {"u-ada": PERSON},
                   lambda label: asked.append(label) or PASSWORDS.get(label), SECRET, NOW)
    assert asked == ["extension:201", "extension:203"]


def test_a_device_of_a_user_no_longer_published_is_not_carried_and_has_no_line():
    body, _h = build(users={"u-cy": USERS["u-cy"]})
    assert ids(body) == [str(CY)] and [x["user"] for x in body["lines"]] == ["u-cy"]
    valid(registry.stamp(body, 1, NOW))


def test_a_photonid_device_counts_only_while_its_person_is_linked_to_its_line():
    other = uuid.uuid4()
    assert ids(build(links={"u-ada": other})[0]) == [str(CY)]                       # the link moved to someone else
    assert ids(build(links={})[0]) == [str(CY)]                                     # no link at all
    assert ids(build(links={"u-ada": PERSON})[0]) == [str(ADA), str(CY)]


def test_a_paired_device_needs_no_link():
    body, _h = build(devices=[dev(CY, "u-cy")], links={})
    assert ids(body) == [str(CY)]


def test_a_signed_out_device_is_a_tombstone_for_30_days_then_gone():
    revoked = NOW - timedelta(days=29, hours=23)
    body, _h = build(devices=[dev(ADA, person=PERSON, revoked=revoked)])
    assert body["lines"] == [] and body["devices"] == [{"id": str(ADA), "user": "u-ada", "platform": "browser", "public_key": KEYS[str(ADA)],
                                                         "state": "signed_out", "until": registry.iso_ms(revoked + timedelta(days=30))}]
    valid(registry.stamp(body, 1, NOW))
    assert build(devices=[dev(ADA, person=PERSON, revoked=NOW - timedelta(days=30))])[0]["devices"] == []     # exactly 30 days: gone
    # A revoked device is a tombstone whoever its user is, published or not, linked or not.
    assert ids(build(users={}, links={}, devices=[dev(ADA, person=PERSON, revoked=NOW)])[0], "signed_out") == [str(ADA)]


def test_where_calls_ring_is_carried_for_the_gateway_to_act_on():
    body, _h = build(users={"u-ada": user("Ada Park", "201", "desk"), "u-cy": user("Cy Ortiz", "203", "app")})
    assert {x["user"]: x["ring"] for x in body["lines"]} == {"u-ada": "desk", "u-cy": "app"}   # desk: the gateway registers none (D10)


@pytest.mark.parametrize("password", [None, "short7!", "has a space in it", "x" * 129, "tab\tinside1", "é-accented-pw"])
def test_a_missing_or_malformed_credential_is_null_and_the_line_unavailable(password):
    body, _h = build(secrets={"extension:201": password} if password else {})
    assert body["lines"][0]["credential"] is None
    valid(registry.stamp(body, 1, NOW))


def test_a_credential_of_any_printable_ascii_within_8_to_128_is_sent():
    for password in ("x" * 8, "x" * 128, "!~\"\\<>%&'" + "a" * 10):
        body, _h = build(secrets={"extension:201": password})
        assert body["lines"][0]["credential"] == password
        valid(registry.stamp(body, 1, NOW))


def test_order_is_stable_lines_by_user_active_devices_then_tombstones_each_by_id():
    devices = [dev(uuid.UUID(f"{i:08x}-0000-4000-8000-000000000000"), f"u-{i % 3}", revoked=NOW - timedelta(days=1) if i % 2 else None,
                   key=_key(i)) for i in range(9, 0, -1)]
    users = {f"u-{i}": user(f"User {i}", str(200 + i)) for i in range(3)}
    body, h = build(users=users, devices=devices, links={})
    states = [d["state"] for d in body["devices"]]
    assert states == sorted(states)                                                   # active < signed_out
    assert ids(body) == sorted(ids(body)) and ids(body, "signed_out") == sorted(ids(body, "signed_out"))
    assert [x["user"] for x in body["lines"]] == sorted(x["user"] for x in body["lines"])
    assert build(users=users, devices=list(reversed(devices)), links={})[1] == h      # input order changes nothing


def _key(i):
    """A distinct, well-formed public key per index (the schema checks the form only)."""
    tail = base64.urlsafe_b64encode(bytes([i]) * 64).rstrip(b"=").decode()
    return "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE" + tail[:-1] + "A"


def test_within_the_cap_the_newest_tombstones_are_kept(monkeypatch):
    monkeypatch.setattr(registry, "MAX_DEVICES", 3)
    gone = [dev(uuid.UUID(f"0000000{i}-0000-4000-8000-000000000000"), revoked=NOW - timedelta(days=i), key=_key(i)) for i in range(1, 5)]
    body, _h = build(devices=[dev(ADA, person=PERSON)] + gone)
    assert ids(body) == [str(ADA)] and ids(body, "signed_out") == [str(gone[0].id), str(gone[1].id)]      # 1 and 2 days old; 3 and 4 left out
    monkeypatch.setattr(registry, "MAX_DEVICES", 1)
    assert ids(build(devices=[dev(ADA, person=PERSON)] + gone)[0], "signed_out") == []                      # active devices fill it: none


def test_every_mix_of_users_devices_links_and_states_is_schema_valid_and_passes_the_rules():
    users = {"u-a": user("A", "201"), "u-b": user("B Name", "202", "desk"), "u-c": user("C", "203", "app")}
    people = [None, PERSON, uuid.uuid4()]
    when = [None, NOW - timedelta(days=2), NOW - timedelta(days=40)]
    devices = [dev(uuid.UUID(f"{i:08x}-1111-4000-8000-000000000000"), u, p, r, key=_key(i))
               for i, (u, p, r) in enumerate(itertools.product(["u-a", "u-b", "u-c", "u-gone"], people, when))]
    assert len(devices) == 36
    checked = 0
    for links in ({}, {"u-a": PERSON}, {"u-a": PERSON, "u-b": PERSON, "u-c": people[2]}):
        for status in ("active", "suspended"):
            for subset in (devices, devices[::2], devices[1::3], []):
                body, _h = build(users=users, devices=subset, links=links, secrets={"extension:201": "a" * 24, "extension:203": "b" * 24},
                                 head=Head(**{**HEAD.__dict__, "status": status}))
                valid(registry.stamp(body, 1765483200123, NOW))
                checked += 1
    assert checked == 24


def test_a_document_users_mapping_works_as_the_published_document_gives_it():
    doc = Document.model_validate({"version": 1, "users": {"u-ada": {"name": "Ada Park", "site": SITE, "extension": "201"},
                                                           "u-cy": {"name": "Cy Ortiz", "site": SITE, "extension": "203", "ring": "app"}}})
    body, _h = build(users=doc.users)
    assert registry.stamp(body, SAMPLE["revision"], NOW) == SAMPLE


# ---- the hash, the revision, the times ----

def test_the_content_hash_ignores_the_revision_and_time_and_nothing_else():
    body, h = build()
    assert registry.content_hash(SECRET, registry.stamp(body, 99, NOW + timedelta(hours=1))) == h
    assert build(now=NOW + timedelta(days=1))[1] == h                                  # time alone changes nothing (until a tombstone ends)
    assert build(secrets={"extension:201": "another-password-1"})[1] != h             # a credential changed
    assert build(head=Head(**{**HEAD.__dict__, "status": "suspended"}))[1] != h
    assert build(devices=SAMPLE_DEVICES[:2])[1] != h
    assert build(key="another gateway secret, also long enough")[1] != h               # keyed: nobody without the secret can test a guess


def test_the_revision_is_one_more_and_never_behind_the_clock():
    ms = registry.unix_ms(NOW)
    assert registry.next_revision(0, NOW) == ms
    assert registry.next_revision(ms + 5, NOW) == ms + 6                               # after a push in the same millisecond, or a clock behind
    with pytest.raises(ValueError):
        registry.next_revision(registry.MAX_REVISION, NOW)


def test_times_are_utc_with_milliseconds():
    t = datetime(2026, 12, 15, 9, 3, 11, 402999, tzinfo=timezone(timedelta(hours=-5)))
    assert registry.iso_ms(t) == "2026-12-15T14:03:11.402Z"
    assert registry.iso_ms(datetime(2027, 1, 14, tzinfo=UTC)) == "2027-01-14T00:00:00.000Z"


@pytest.mark.parametrize("domain,ok", [("a1.vox.test", True), ("abc123.sip.photoninfra.xyz", True), ("A1.vox.test", False), ("nodot", False),
                                       ("-a.vox.test", False), ("a-.vox.test", False), ("a..test", False), (("a" * 63 + ".") * 3 + "a" * 61, True),
                                       (("a" * 63 + ".") * 3 + "a" * 62, False), ("a" * 64 + ".test", False)])
def test_the_domain_form_is_the_contracts(domain, ok):
    assert bool(registry.DOMAIN.fullmatch(domain)) is ok
    envelope_schema = json.loads((ROOT / "registry.schema.json").read_text())["$defs"]["domain"]
    assert Draft202012Validator(envelope_schema).is_valid(domain) is ok
