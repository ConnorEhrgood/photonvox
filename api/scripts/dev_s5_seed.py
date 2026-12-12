"""Seed the dev PhotonVox (scripts/dev-stack.sh seed-s5) for Step 5's staging verification (docs/STEP5-PLAN.md §6 S5-S8; the commands are
docs/STEP5-STAGING.md). Never production.

Runs inside the dev API container. The caller gives URL (the staging engine's adapter login) and SECRET (staging's vox-agent) on standard
input, never on a command line, as scripts/dev-stack.sh seed does. It makes the organization "Step 5 test (dev)" on the dev stack's
non-simulated staging instance (dev_entry_seed.py's, CT 610), so its alert email runs (a demo organization or a simulated engine is never
mailed), domain s5.vox.test:
- the main office (site A): users 301 Ana, 302 Ben and 303 Cal, and the door station 350 (which rings Ana);
- the annex (site B): users 321 Dot and 322 Eli;
- a fictional 555 number per site (its 911 call-back and caller ID), each site's 911 address validated;
- an owner, owner@s5.example.test (the one the organization's alert email goes to: it has no partner);
- its alert settings: both sites mailed one minute after an outage (S6), site A's per-phone alert after 5 minutes (S5).
Then it publishes (the worker's own code: the first publish adds the domain to the engine) and prints what it made, never a secret. Run
again, it publishes again and sets the alert settings back to these.

It refuses, before it writes anything: production; the demo organization (or any organization marked demo) and the demo's domain; a phone
system taken over in place, or a domain another organization holds; a number held for another organization; a simulated instance; an
instance named staging that is not the dev stack's staging instance.
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from typing import Any, Callable, Dict, List, Optional

ORG = uuid.UUID("5e500000-0000-4000-8000-0000000000a1")
SITE_A = uuid.UUID("5e500000-0000-4000-8000-0000000000b1")        # the main office: 3 phones and a door (S5's cable pull)
SITE_B = uuid.UUID("5e500000-0000-4000-8000-0000000000b2")        # the annex: 2 phones (S6's site uplink)
INSTANCE = uuid.UUID("7a6b0000-0000-4000-8000-000000000001")      # the dev stack's staging instance (dev_entry_seed.py), CT 610
INSTANCE_NAME = "staging"
DOMAIN, DOMAIN_UUID = "s5.vox.test", uuid.UUID("5e500000-0000-4000-8000-0000000000d1")
NEVER_DOMAINS = ("demo.vox.test", "spike.vox.test")
LABEL = "dev seed (Step 5)"
OWNER = {"id": str(uuid.uuid5(ORG, "person:owner")), "name": "S5 Owner", "email": "owner@s5.example.test"}

# Fictional numbers (555-06xx), one per site: the site's 911 call-back and caller ID, ringing its first user.
A_NUMBER, B_NUMBER = "+12125550600", "+12125550601"
A, B = str(SITE_A), str(SITE_B)
DOC: Dict[str, Any] = {
    "version": 1,
    "sites": {A: {"emergency_location": "main", "emergency_number": A_NUMBER, "caller_id": A_NUMBER, "unreachable": "voicemail"},
              B: {"emergency_location": "main", "emergency_number": B_NUMBER, "caller_id": B_NUMBER, "unreachable": "voicemail"}},
    "numbers": {A_NUMBER: {"site": A, "open": {"user": "u-301"}},
                B_NUMBER: {"site": B, "open": {"user": "u-321"}}},
    "users": {"u-301": {"name": "Ana Ruiz", "site": A, "extension": "301"},
              "u-302": {"name": "Ben Ode", "site": A, "extension": "302"},
              "u-303": {"name": "Cal Fox", "site": A, "extension": "303"},
              "u-321": {"name": "Dot Lin", "site": B, "extension": "321"},
              "u-322": {"name": "Eli Moss", "site": B, "extension": "322"}},
    "doors": {"front": {"name": "Front door", "site": A, "extension": "350", "open": {"user": "u-301"}}},
}
SITES = {A: ("s5-test-main", "Main office"), B: ("s5-test-annex", "Annex")}
# The phones docs/STEP5-STAGING.md registers, by SIPp container (engine/staging/step5/phones.sh): a301 is S5's cable pull, b S6's uplink.
GROUPS = {"a301": ("301",), "a": ("302", "303", "350"), "b": ("321", "322")}
# Mailed one minute after a site's outage (S6), and site A's phones after 5 minutes offline (S5); app/alerts.py SiteSetting.
ALERTS = {A: {"confirm_min": 1, "phone_offline_min": 5}, B: {"confirm_min": 1}}


def static_refusals(org: uuid.UUID, domain: str, environment: str, demo_org: str, demo_domain: str) -> List[str]:
    """What is wrong with the seed's own constants, before the database is read (pure)."""
    out = []
    if environment == "production":
        out.append("this is production: the Step 5 seed runs on the dev stack only")
    if str(org) == demo_org:
        out.append("the organization is the demo's: the Step 5 seed never touches the demo")
    if domain in (demo_domain,) + NEVER_DOMAINS or not re.fullmatch(r"[a-z0-9-]+\.vox\.test", domain):
        out.append(f"the domain {domain} is not the Step 5 test's own (never the demo's, spike.vox.test or a customer's copy)")
    return out


def refusals(s: Any, environment: str) -> List[str]:
    """Every reason not to seed, read from the database without writing (s: a system session)."""
    from sqlalchemy import select
    from app import demo
    from app.models import HeldNumber, PbxInstance, PhoneSystem, Tenant
    out = static_refusals(ORG, DOMAIN, environment, demo.ORG, demo.DOMAIN)
    t = s.get(Tenant, ORG)
    if t is not None and t.demo:
        out.append("the organization is marked demo: a demo organization is never mailed, which S5-S8 count")
    i = s.get(PbxInstance, INSTANCE)
    if i is not None and i.simulated:
        out.append("the staging instance is simulated: a simulated engine is never mailed, which S5-S8 count")
    for number in DOC["numbers"]:
        held = s.get(HeldNumber, number)
        if held is not None and held.tenant_id is not None and held.tenant_id != ORG:
            out.append(f"{number} is held for another organization: the Step 5 test never takes it")
    named = s.execute(select(PbxInstance).where(PbxInstance.name == INSTANCE_NAME)).scalar_one_or_none()
    if named is not None and named.id != INSTANCE:
        out.append(f"the instance named {INSTANCE_NAME} is not the dev stack's staging instance ({INSTANCE})")
    for ps in s.execute(select(PhoneSystem).where((PhoneSystem.tenant_id == ORG) | (PhoneSystem.domain_name == DOMAIN))).scalars():
        if ps.tenant_id != ORG:
            out.append(f"{DOMAIN} is another organization's phone system")
        elif ps.adoption is not None:
            out.append("the Step 5 test's phone system was taken over in place (a customer's copy): never seeded over")
        elif ps.domain_name != DOMAIN or ps.instance_id != INSTANCE:
            out.append(f"the Step 5 test's phone system is {ps.domain_name} on another instance: remove it by hand first")
    return out


def _instance(s: Any, url: str, agent_secret: str) -> None:
    """The staging instance, as dev_entry_seed.py and dev_a1_seed.py keep it (the same values, so any seed leaves it the same); its gateway
    and its monitor settings (manage set-monitor) untouched."""
    from app import crypto
    from app.models import PbxInstance
    i = s.get(PbxInstance, INSTANCE) or PbxInstance(id=INSTANCE, name=INSTANCE_NAME, hostname="vox-staging")
    i.database_url_sealed, i.agent, i.agent_secret_sealed = crypto.seal(url), {"kind": "http", "url": "http://10.10.0.60:8780"}, crypto.seal(agent_secret)
    i.upstreams = [{"key": "sipp-upstream", "proxy": "10.10.0.80:5071", "addresses": ["10.10.0.80/32"]}]
    i.routing, i.emergency_upstream = {"national": ["sipp-upstream"]}, "sipp-upstream"
    i.sip_access = {"port": 5060, "transport": "udp", "outbound_proxy": "10.10.0.60:5060"}
    s.merge(i)
    s.flush()


def _organization(s: Any) -> None:
    """The organization, its sites with validated 911 locations, its numbers, its owner, and its alert settings."""
    from sqlalchemy import select
    from app.models import Access, AlertSetting, EmergencyLocation, HeldNumber, Person, Site, Tenant, utcnow
    s.merge(Tenant(id=ORG, name="Step 5 test (dev)", slug="s5-test", status="active", products=["vox"]))
    for sid, (slug, name) in SITES.items():
        s.merge(Site(id=uuid.UUID(sid), tenant_id=ORG, slug=slug, name=name, timezone="America/New_York", status="active"))
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(sid), EmergencyLocation.key == "main")).scalar_one_or_none()
        if loc is None:
            s.add(EmergencyLocation(tenant_id=ORG, site_id=uuid.UUID(sid), key="main", status="validated", validated_by_label=LABEL,
                                    validated_at=utcnow(), address={"street": "1 Test St", "city": "Pittsburgh", "state": "PA", "zip": "15222"}))
    for number in DOC["numbers"]:
        s.merge(HeldNumber(number=number, tenant_id=ORG, carrier="htc", note="dev: Step 5 staging verification (fictional 555 number)"))
    owner = uuid.UUID(OWNER["id"])
    s.merge(Person(id=owner, sub=None, name=OWNER["name"], email=OWNER["email"], active=True))
    s.merge(Access(person_id=owner, tenant_id=ORG, role="owner", scope_all=True, source="direct"))
    s.merge(AlertSetting(tenant_id=ORG, sites=json.loads(json.dumps(ALERTS)), extra_emails=[], optouts=[], updated_by=owner, updated_at=utcnow()))
    s.flush()


def seed(s: Any, url: str, agent_secret: str, environment: str, connect: Optional[Callable] = None) -> Dict[str, Any]:
    from sqlalchemy import select
    from app import manage
    from app.engine import service
    from app.models import PhoneSystem, PhoneSystemVersion
    problems = refusals(s, environment)
    if problems:
        raise SystemExit("the Step 5 seed refuses: " + "; ".join(problems) + ". Nothing was written.")
    _instance(s, url, agent_secret)
    _organization(s)
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ORG)).scalar_one_or_none()
    if ps is None:
        ps = PhoneSystem(tenant_id=ORG, instance_id=INSTANCE, domain_name=DOMAIN, domain_uuid=DOMAIN_UUID, draft=DOC)
        s.add(ps)
    ps.draft = DOC
    s.flush()
    manage._not_busy(s, ps)
    v = service.queue(s, ps, DOC, None, LABEL, "dev: Step 5 staging verification")
    s.commit()
    state = service.publish_version(s, v.id, connect or service.connect)
    v = s.get(PhoneSystemVersion, v.id)
    return {"organization_id": str(ORG), "phone_system_id": str(ps.id), "domain": DOMAIN, "instance": INSTANCE_NAME,
            "sites": {k: v[1] for k, v in SITES.items()},
            "users": {u["extension"]: (u["name"], SITES[u["site"]][1]) for u in DOC["users"].values()},
            "doors": {d["extension"]: (d["name"], SITES[d["site"]][1]) for d in DOC["doors"].values()},
            "owner": OWNER["email"], "alerts": {SITES[k][1]: x for k, x in ALERTS.items()}, "phones": GROUPS,
            "version": v.number, "state": state, "error": v.error,
            "checks": [(c["kind"], c["number"][-4:], c["ok"]) for c in (v.check or {}).get("results", [])]}


if __name__ == "seed":       # scripts/dev-stack.sh seed-s5: URL and SECRET come with the code
    from app.config import settings as _settings
    from app.db import SystemSession as _SystemSession
    with _SystemSession() as _s:
        json.dump(seed(_s, URL, SECRET, _settings.environment), sys.stdout, indent=1)  # noqa: F821
        sys.stdout.write("\n")
