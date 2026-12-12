"""Seed a throwaway PhotonVox stack (engine/staging/prove-add-domain.sh) with one test organization whose phone system lives in a domain that
is NOT on the staging engine yet: `manage add-domain` puts it there, `manage publish` publishes it, `manage unpublish` and `manage
remove-domain` take it off again. Runs inside that stack's API container, given URL (the staging engine's adapter login) and SECRET (staging's
vox-agent) on standard input by the caller, never on a command line. Writes nothing to the engine. Never production.

The domain and its numbers are chosen to collide with nothing on CT 610 (A1's a1.vox.test 0700-0702, the demo's 412-555-01xx, the
adapter's 0300-0305, build's 0400-0403, entry's 0500): addtest.vox.test, +1 212 555 0900 and 0901 (fictional 555 numbers)."""
import json
import uuid

from sqlalchemy import select

from app import crypto
from app.db import SystemSession
from app.models import EmergencyLocation, HeldNumber, PbxInstance, PhoneSystem, Site, Tenant, utcnow

ORG = uuid.UUID("ad0d0000-0000-4000-8000-0000000000a1")
SITE = uuid.UUID("ad0d0000-0000-4000-8000-0000000000b1")
INSTANCE = uuid.UUID("7a6b0000-0000-4000-8000-000000000001")      # the staging instance's id, so its gateway rows on CT 610 are the same ones
DOMAIN, DOMAIN_UUID = "addtest.vox.test", uuid.UUID("ad0d0000-0000-4000-8000-0000000000d1")
MAIN, DIRECT = "+12125550900", "+12125550901"
S = str(SITE)
DOC = {
    "version": 1,
    "sites": {S: {"emergency_location": "main", "emergency_number": MAIN, "caller_id": MAIN, "unreachable": "voicemail"}},
    "numbers": {MAIN: {"site": S, "open": {"group": "desk"}},
                DIRECT: {"site": S, "open": {"user": "u-801"}}},
    "users": {"u-801": {"name": "Add Test One", "site": S, "extension": "801", "direct_number": DIRECT, "show": "direct"},
              "u-802": {"name": "Add Test Two", "site": S, "extension": "802"}},
    "groups": {"desk": {"members": ["u-801", "u-802"], "strategy": "simultaneous", "ring_seconds": 20, "then": {"voicemail": "general"}}},
    "boxes": {"general": {"name": "General mailbox"}},
    "calling": {"national": True, "toll_free": True, "international": []},
}

with SystemSession() as s:
    s.merge(Tenant(id=ORG, name="Add-domain test (staging)", slug="addtest-staging", status="active", products=["vox"]))
    s.merge(Site(id=SITE, tenant_id=ORG, slug="addtest-staging-main", name="Main", timezone="America/New_York", status="active"))
    for n in (MAIN, DIRECT):
        s.merge(HeldNumber(number=n, tenant_id=ORG, carrier="htc", note="staging add-domain proof (fictional 555 number)"))
    loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == SITE, EmergencyLocation.key == "main")).scalar_one_or_none()
    if loc is None:
        s.add(EmergencyLocation(tenant_id=ORG, site_id=SITE, key="main", status="validated", validated_by_label="staging proof", validated_at=utcnow(),
                                address={"street": "1 Test St", "city": "Pittsburgh", "state": "PA", "zip": "15222"}))
    i = s.get(PbxInstance, INSTANCE) or PbxInstance(id=INSTANCE, name="staging", hostname="vox-staging")
    i.database_url_sealed, i.agent, i.agent_secret_sealed = crypto.seal(URL), {"kind": "http", "url": "http://10.10.0.60:8780"}, crypto.seal(SECRET)  # noqa: F821
    i.upstreams = [{"key": "sipp-upstream", "proxy": "10.10.0.80:5071", "addresses": ["10.10.0.80/32"]}]
    i.routing, i.emergency_upstream = {"national": ["sipp-upstream"]}, "sipp-upstream"
    s.merge(i)
    s.flush()
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ORG)).scalar_one_or_none()
    if ps is None:
        ps = PhoneSystem(tenant_id=ORG, instance_id=INSTANCE, domain_name=DOMAIN, domain_uuid=DOMAIN_UUID, draft=DOC)
        s.add(ps)
    ps.draft = DOC
    s.commit()
    print(json.dumps({"organization_id": str(ORG), "domain": DOMAIN, "domain_uuid": str(DOMAIN_UUID), "numbers": [MAIN, DIRECT]}))
