"""Seed the dev PhotonVox (scripts/dev-stack.sh seed-a1) for A1's staging proofs (docs/A1-PLAN.md §12.7, §14 L1 and L2). Never production.

Runs inside the dev API container. The caller gives, on standard input and never on a command line: URL (the staging engine's adapter
login), SECRET (staging's vox-agent), GATEWAY_SECRET (staging's vox-gateway: ~/.config/photonvox/gateway-10.10.0.60.secret, which
gateway/install.sh made), SUBJECTS (a JSON object, user key or "admin" -> a PhotonID subject of the dev stack's Zitadel, so that person can
sign in; {} for none) and MODE:
  seed    (the default) the organization "A1 test" on the dev stack's non-simulated staging instance, domain a1.vox.test: two sites, the people
          and their links, users 201 Ada (desk phone and browser), 202 Bob (rings the app only), 203 Cy (browser only), 204 Dee (rings the desk
          phone only) and 205 Eve (the app only, at the annex, whose unreachable calls are hung up), a ring group and a page, a number to Ada
          and one to the group. In this order: the instance's gateway set and proved (manage set-gateway: "app only" and "desk only" are
          refused on an engine without one), the document published (manage publish's code: the worker's own), then the registry pushed to
          the gateway (manage gateway-push). Prints what it made, never a secret. Run again, it republishes and pushes again.
  phones  the desk phones' SIP passwords (201, 202 and 204), as one JSON object for the runner's 0600 file (scripts/dev-stack.sh writes it
          straight there; engine/staging/prove-apps.sh reads it as engine/staging/lib.sh's pw does). Never printed by hand.

It refuses, before it writes anything: production; the demo organization (or any organization marked demo) and the demo's domain; the HUEPC
copy (any phone system taken over in place) and spike.vox.test (or any domain another organization holds); one of its numbers held for
another organization (as manage's demo seed refuses; Photon's stock, held for none, is taken); a simulated instance (it takes the demo only);
an instance named staging that is not the dev stack's staging instance.
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from typing import Any, Callable, Dict, List, Mapping, Optional

ORG = uuid.UUID("a1000000-0000-4000-8000-0000000000a1")
SITE = uuid.UUID("a1000000-0000-4000-8000-0000000000b1")          # the office: unreachable calls go to voicemail
ANNEX = uuid.UUID("a1000000-0000-4000-8000-0000000000b2")         # the annex: unreachable calls are hung up
INSTANCE = uuid.UUID("7a6b0000-0000-4000-8000-000000000001")      # the dev stack's staging instance (dev_entry_seed.py), CT 610
INSTANCE_NAME = "staging"
DOMAIN, DOMAIN_UUID = "a1.vox.test", uuid.UUID("a1000000-0000-4000-8000-0000000000d1")
GATEWAY_ADMIN = "http://10.10.0.60:8782"
GATEWAY_DEVICES = "wss://10.10.0.60:8443/v1/device"
NEVER_DOMAINS = ("demo.vox.test", "spike.vox.test")               # the demo's and spike 2a's; the HUEPC copy is refused as taken over in place
DESK_PHONES = ("201", "202", "204")                               # SIPp desk phones in L2 (203 and 205 have none)
LABEL = "dev seed (A1)"

# Fictional numbers (555-07xx): one rings Ada (the office's 911 call-back and caller ID), one the front group, one Ada again for the annex.
ADA_NUMBER, GROUP_NUMBER, ANNEX_NUMBER = "+12125550700", "+12125550701", "+12125550702"
S, A = str(SITE), str(ANNEX)
DOC: Dict[str, Any] = {
    "version": 1,
    "sites": {S: {"emergency_location": "main", "emergency_number": ADA_NUMBER, "caller_id": ADA_NUMBER, "unreachable": "voicemail"},
              A: {"emergency_location": "main", "emergency_number": ANNEX_NUMBER, "caller_id": ANNEX_NUMBER, "unreachable": "none"}},
    "numbers": {ADA_NUMBER: {"site": S, "open": {"user": "u-ada"}},
                GROUP_NUMBER: {"site": S, "open": {"group": "front"}},
                ANNEX_NUMBER: {"site": A, "open": {"user": "u-ada"}}},
    "users": {"u-ada": {"name": "Ada Park", "site": S, "extension": "201", "email": "ada@a1.example.test"},
              "u-bob": {"name": "Bob Reyes", "site": S, "extension": "202", "email": "bob@a1.example.test", "ring": "app"},
              "u-cy": {"name": "Cy Lam", "site": S, "extension": "203", "email": "cy@a1.example.test"},
              "u-dee": {"name": "Dee Shah", "site": S, "extension": "204", "email": "dee@a1.example.test", "ring": "desk"},
              "u-eve": {"name": "Eve Ito", "site": A, "extension": "205", "email": "eve@a1.example.test", "ring": "app"}},
    "groups": {"front": {"members": ["u-ada", "u-bob", "u-dee"], "strategy": "simultaneous", "ring_seconds": 20}},
    "pages": {"all": {"name": "Everyone", "site": S, "extension": "250", "members": ["u-ada", "u-bob", "u-dee"]}},
}
# People (PhotonID persons; fixed ids) and their links: each user's own person, plus an owner who makes pairing codes in the web app.
PEOPLE: Dict[str, Dict[str, str]] = {
    key: {"id": str(uuid.uuid5(ORG, f"person:{key}")), "name": u["name"], "email": u["email"]} for key, u in DOC["users"].items()}
PEOPLE["admin"] = {"id": str(uuid.uuid5(ORG, "person:admin")), "name": "A1 Admin", "email": "admin@a1.example.test"}
SITES = {S: ("a1-test-office", "Office"), A: ("a1-test-annex", "Annex")}


def static_refusals(org: uuid.UUID, domain: str, environment: str, demo_org: str, demo_domain: str) -> List[str]:
    """What is wrong with the seed's own constants, before the database is read (pure)."""
    out = []
    if environment == "production":
        out.append("this is production: the A1 seed runs on the dev stack only")
    if str(org) == demo_org:
        out.append("the organization is the demo's: the A1 seed never touches the demo")
    if domain in (demo_domain,) + NEVER_DOMAINS or not re.fullmatch(r"[a-z0-9-]+\.vox\.test", domain):
        out.append(f"the domain {domain} is not the A1 test's own (never the demo's, spike.vox.test or a customer's copy)")
    return out


def refusals(s: Any, environment: str) -> List[str]:
    """Every reason not to seed, read from the database without writing (s: a system session)."""
    from sqlalchemy import select
    from app import demo
    from app.models import HeldNumber, PbxInstance, PhoneSystem, Tenant
    out = static_refusals(ORG, DOMAIN, environment, demo.ORG, demo.DOMAIN)
    t = s.get(Tenant, ORG)
    if t is not None and t.demo:
        out.append("the organization is marked demo: the A1 seed never touches the demo")
    i = s.get(PbxInstance, INSTANCE)
    if i is not None and i.simulated:
        out.append("the staging instance is simulated (it takes the demo only): A1 needs the dev stack's non-simulated staging instance")
    for number in DOC["numbers"]:
        held = s.get(HeldNumber, number)
        if held is not None and held.tenant_id is not None and held.tenant_id != ORG:
            out.append(f"{number} is held for another organization: the A1 test never takes it (its next publish would be refused)")
    named = s.execute(select(PbxInstance).where(PbxInstance.name == INSTANCE_NAME)).scalar_one_or_none()
    if named is not None and named.id != INSTANCE:
        out.append(f"the instance named {INSTANCE_NAME} is not the dev stack's staging instance ({INSTANCE})")
    for ps in s.execute(select(PhoneSystem).where((PhoneSystem.tenant_id == ORG) | (PhoneSystem.domain_name == DOMAIN))).scalars():
        if ps.tenant_id != ORG:
            out.append(f"{DOMAIN} is another organization's phone system")
        elif ps.adoption is not None:
            out.append("the A1 test's phone system was taken over in place (a customer's copy): never seeded over")
        elif ps.domain_name != DOMAIN or ps.instance_id != INSTANCE:
            out.append(f"the A1 test's phone system is {ps.domain_name} on another instance: remove it by hand first")
    return out


def _instance(s: Any, url: str, agent_secret: str) -> Any:
    """The staging instance, as dev_entry_seed.py keeps it (the same values, so either seed leaves it the same), its gateway untouched."""
    from app import crypto
    from app.models import PbxInstance
    i = s.get(PbxInstance, INSTANCE) or PbxInstance(id=INSTANCE, name=INSTANCE_NAME, hostname="vox-staging")
    i.database_url_sealed, i.agent, i.agent_secret_sealed = crypto.seal(url), {"kind": "http", "url": "http://10.10.0.60:8780"}, crypto.seal(agent_secret)
    i.upstreams = [{"key": "sipp-upstream", "proxy": "10.10.0.80:5071", "addresses": ["10.10.0.80/32"]}]
    i.routing, i.emergency_upstream = {"national": ["sipp-upstream"]}, "sipp-upstream"
    i.sip_access = {"port": 5060, "transport": "udp", "outbound_proxy": "10.10.0.60:5060"}
    s.merge(i)
    s.flush()
    return s.get(PbxInstance, INSTANCE)


def _organization(s: Any, subjects: Mapping[str, str]) -> None:
    """The organization, its sites with validated 911 locations, its numbers, its people with direct access (the users as users, the admin
    as owner). A subject given for a person makes them able to sign in to the dev web app (an existing person with that subject is used)."""
    from sqlalchemy import select
    from app.models import Access, EmergencyLocation, HeldNumber, Person, Site, Tenant, utcnow
    s.merge(Tenant(id=ORG, name="A1 test (dev)", slug="a1-test", status="active", products=["vox"]))
    for sid, (slug, name) in SITES.items():
        s.merge(Site(id=uuid.UUID(sid), tenant_id=ORG, slug=slug, name=name, timezone="America/New_York", status="active"))
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(sid), EmergencyLocation.key == "main")).scalar_one_or_none()
        if loc is None:
            s.add(EmergencyLocation(tenant_id=ORG, site_id=uuid.UUID(sid), key="main", status="validated", validated_by_label=LABEL,
                                    validated_at=utcnow(), address={"street": "1 Test St", "city": "Pittsburgh", "state": "PA", "zip": "15222"}))
    for number in DOC["numbers"]:
        s.merge(HeldNumber(number=number, tenant_id=ORG, carrier="htc", note="dev: A1 staging proofs (fictional 555 number)"))
    for key, p in PEOPLE.items():
        sub = subjects.get(key) or None
        person = s.execute(select(Person).where(Person.sub == sub)).scalar_one_or_none() if sub else None
        if person is None:
            person = s.merge(Person(id=uuid.UUID(p["id"]), sub=sub, name=p["name"], email=p["email"], active=True))
        p["person_id"] = str(person.id)
        s.merge(Access(person_id=person.id, tenant_id=ORG, role="owner" if key == "admin" else "user", scope_all=True, source="direct"))
    s.flush()


def _links(s: Any, ps: Any) -> Dict[str, str]:
    """Each user linked to their own person (D7: explicit, set by an admin; here by the seed), as the admin's PUT …/link would."""
    from app.models import PhoneUserLink
    admin = uuid.UUID(PEOPLE["admin"]["person_id"])
    for key in DOC["users"]:
        s.merge(PhoneUserLink(phone_system_id=ps.id, user_key=key, tenant_id=ORG, person_id=uuid.UUID(PEOPLE[key]["person_id"]),
                              linked_by=admin, linked_by_label=LABEL))
    s.flush()
    return {key: PEOPLE[key]["person_id"] for key in DOC["users"]}


def seed(s: Any, url: str, agent_secret: str, gateway_secret: str, subjects: Mapping[str, str], environment: str,
         connect: Optional[Callable] = None, make: Optional[Callable] = None) -> Dict[str, Any]:
    from sqlalchemy import select
    from app import manage
    from app.engine import service
    from app.gateway import sync as gateway
    from app.gateway.client import HttpGateway
    from app.models import PhoneSystem, PhoneSystemVersion
    problems = refusals(s, environment)
    if problems:
        raise SystemExit("the A1 seed refuses: " + "; ".join(problems) + ". Nothing was written.")
    make = make or HttpGateway
    _instance(s, url, agent_secret)
    # The gateway first: where calls ring may change only on an engine whose instance has one (validation, docs/A1-PLAN.md §9.6).
    gw = manage._set_gateway(s, INSTANCE_NAME, GATEWAY_ADMIN, GATEWAY_DEVICES, gateway_secret, make)
    _organization(s, subjects)
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ORG)).scalar_one_or_none()
    if ps is None:
        ps = PhoneSystem(tenant_id=ORG, instance_id=INSTANCE, domain_name=DOMAIN, domain_uuid=DOMAIN_UUID, draft=DOC)
        s.add(ps)
    ps.draft = DOC
    s.flush()
    manage._not_busy(s, ps)
    v = service.queue(s, ps, DOC, None, LABEL, "dev: A1 staging proofs")
    s.commit()
    state = service.publish_version(s, v.id, connect or service.connect)
    v = s.get(PhoneSystemVersion, v.id)
    links = _links(s, ps)
    s.commit()
    gateway.bump(s, ps.id)
    s.commit()
    pushed = gateway.push(s, ps.id, make)
    return {"organization_id": str(ORG), "phone_system_id": str(ps.id), "domain": DOMAIN, "instance": INSTANCE_NAME,
            "sites": {k: v[1] for k, v in SITES.items()},
            "users": {k: {"extension": u["extension"], "name": u["name"], "ring": u.get("ring", "everywhere")} for k, u in DOC["users"].items()},
            "numbers": {n: x["open"] for n, x in DOC["numbers"].items()}, "page": "250", "people": links,
            "version": v.number, "state": state, "error": v.error,
            "checks": [(c["kind"], c["number"][-4:], c["ok"]) for c in (v.check or {}).get("results", [])],
            "gateway": {"device_url": gw["device_url"], "version": gw["gateway_version"]},
            "pushed": {"revision": pushed.revision, "ok": pushed.ok, "error": pushed.error},
            "next": f"pairing codes: manage pairing-code {ORG} <user key> | engine/staging/a1/device.mjs <name> pair"}


def phones(s: Any, environment: str) -> Dict[str, str]:
    """The desk phones' SIP passwords, for the runner's 0600 file only (never printed by hand)."""
    from sqlalchemy import select
    from app import crypto
    from app.models import EngineSecret, PhoneSystem
    problems = refusals(s, environment)
    if problems:
        raise SystemExit("the A1 seed refuses: " + "; ".join(problems))
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ORG)).scalar_one_or_none()
    if ps is None or ps.published_version is None:
        raise SystemExit("the A1 test is not published yet: run seed-a1 first")
    out = {}
    for ext in DESK_PHONES:
        row = s.get(EngineSecret, (ps.id, f"extension:{ext}"))
        if row is None:
            raise SystemExit(f"no SIP password for {ext}: publish the A1 test again")
        out[ext] = crypto.unseal(row.sealed)
    return out


if __name__ == "seed":       # scripts/dev-stack.sh seed-a1: URL, SECRET, GATEWAY_SECRET, SUBJECTS and MODE come with the code
    from app.config import settings as _settings
    from app.db import SystemSession as _SystemSession
    with _SystemSession() as _s:
        _subjects = json.loads(SUBJECTS or "{}")  # noqa: F821
        if MODE == "phones":  # noqa: F821
            json.dump(phones(_s, _settings.environment), sys.stdout)
        else:
            json.dump(seed(_s, URL, SECRET, GATEWAY_SECRET, _subjects, _settings.environment), sys.stdout, indent=1)  # noqa: F821
        sys.stdout.write("\n")
