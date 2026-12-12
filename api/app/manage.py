"""Operator commands, run inside the API container (`docker compose … exec -T api python -m app.manage …`). They do what Photon staff do in
Platform, as the system, each written to the audit log with the operator's name; for steps run by hand from a reviewed file (the takeover,
decision 32), where no browser sign-in is involved. Secrets come on standard input, never on a command line, and are never printed.

    add-instance <name> <hostname> <own gateway key>=<gateway id> [simulated] < database-url
                                                                                    an engine with its own gateways and no vox-agent; "simulated":
                                                                                    its phones and calls are simulated, for the demo only
    set-agent <instance name> <agent url> < agent-secret                            its vox-agent, proved by a signed status call first
    set-agent <instance name> off                                                   no vox-agent (publishes that need one are refused)
    set-monitor <instance name> [pinging=<profiles>] [trunk=<profile>:<trunk key>,...] [app=<profiles>] [required=<profiles>] [live-every=<s>]
                                                                                    how the monitor reads the engine (docs/STEP5-PLAN.md §3.9):
                                                                                    the profiles checked to send OPTIONS pings to registrations,
                                                                                    trunk legs named by their profile (htc:htc), the app's
                                                                                    profiles, those that must run, seconds between reads (10-30).
                                                                                    A setting not given is kept; `pinging=`, `trunk=` and `app=`
                                                                                    empty one. With no setting: shows them
    set-monitor-db <instance name> < database-url                                    the monitor's own login on the engine (photonvox_ro): proved
                                                                                    by a read first, then sealed; never printed
    set-monitor-db <instance name> off                                              the monitor uses the instance's normal login again
    adopt <instance name> <organization id> <site id> <domain>                      read, import, prove a no-op, keep (writes nothing to the engine)
    publish <organization id> <note>                                                queue the draft and publish it now (the worker's own code)
    republish <organization id> <version number> <note>                             an earlier version again (the undo), as the draft too
    drift <organization id>                                                         compare the engine with what is published
    set-format <instance name> <upstream key>=<e164|nanp10>                         how an upstream wants North American numbers
    readopt <organization id>                                                       prove the takeover again with this build's importer (no engine write)
    protect <organization id> <caller extension> [<dial plan to retire> ...]       the protections version as a dry run (reads only)
    protect-apply <organization id> [<dial plan to retire> ...]                     mark it protected (the next publish is the protections version)
    show <organization id>                                                          the phone system's state, versions and last drift check
    busy                                                                            how many versions are queued or being published (deploys wait for 0)
    recover <organization id>                                                       a version left "publishing" by a stopped process: marked failed now
    set-911 <organization id> <site id> <key> <street> <city> <state> <zip> <note>    a site's 911 address, validated (the carrier has it on file:
                                                                                    the note says who confirmed it, and when)
    unpublish <organization id> <its domain, typed again>                          a phone system PhotonVox built, taken off its engine: every row
                                                                                    it wrote removed (the domain's own row and FusionPBX's standard
                                                                                    dial plans stay, empty); PhotonVox keeps its document and versions.
                                                                                    Never a domain taken over in place, never the demo. The rollback
                                                                                    of a first publish (docs/DEPLOY.md, the Step 4 demo)
    demo seed <simulated instance name>                                             the demo organization's phone system (docs/DEMO.md): made if it
                                                                                    is missing, its document put back as written, published. Run
                                                                                    again, it is as written again (scripts/demo-sim.sh reset does the
                                                                                    engine's side: the call history re-made, the voicemails cleared)
    demo remove                                                                     the demo's phone system removed from PhotonVox, and everything
                                                                                    it wrote from the simulated engine
    set-sip-access <instance name> [port=<n>] [transport=udp|tcp|tls] [outbound_proxy=<host[:port]>|outbound_proxy=]
                                                                                    how devices reach the engine over SIP (GDMS's SIP server and
                                                                                    PhotonEntry's intercoms use it); with no setting: shows it
    gdms set < key-file                                                             Photon's GDMS connection from a key file on standard input
                                                                                    (docs/GDMS.md §3): sealed; prints only which names were present.
                                                                                    Without GDMS_ORG_ID, the one organization the account sees
    gdms check                                                                      read only: a token, the organizations, sites and devices (counts)
    gdms push <public API origin>                                                   a new push token, and GDMS told to call
                                                                                    <origin>/integrations/gdms/v1/notify/<token> for device and line
                                                                                    status (a change in GDMS: Connor's go). The token is never printed
    gdms off                                                                        the connection removed (phones stay recorded)
    gdms adopt <organization id> <GDMS site id> <directory site id>                 read only toward GDMS: the devices in that GDMS site (and under
                                                                                    it) recorded as the organization's phones at that site, each on
                                                                                    the user whose extension is on its line 1; nothing is pushed to
                                                                                    them. Run again to update; prints what matched and what did not
"""
from __future__ import annotations

import json
import re
import secrets
import sys
import uuid
from typing import Any, Collection, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import delete, select

from app import audit, crypto, demo
from app.db import SystemSession
from app.engine import service, takeover
from app.engine.agent import HttpAgent
from app.gdms import credentials as gdms_credentials
from app.gdms.client import GdmsClient
from app.models import (CarrierRequest, EmergencyLocation, EmergencyNumber, EngineObject, EngineSecret, HeldNumber, PbxInstance, PhoneSystem,
                        PhoneSystemVersion, Site, Tenant, utcnow)
from app.monitor.classify import LIVE_EVERY_MAX_S, LIVE_EVERY_MIN_S, PROFILE, MonitorSettings

OPERATOR = "operator (app.manage)"
SIP_HOST = re.compile(r"^[A-Za-z0-9.-]{1,200}(:[0-9]{1,5})?$")
# set-monitor's settings -> pbx_instance.monitor's keys (app/monitor/classify.py MonitorSettings)
MONITOR_KEYS = {"pinging": "pinging_profiles", "trunk": "trunk_profiles", "app": "app_profiles", "required": "required_profiles",
                "live-every": "live_every_s"}


def monitor_settings(args: List[str], current: Optional[Mapping[str, Any]], trunk_keys: Collection[str]) -> Tuple[Dict[str, Any], List[str]]:
    """`pbx_instance.monitor` after set-monitor's `key=value` arguments, and the keys given: each replaces its setting whole and the others are
    kept. Strict where MonitorSettings.from_json is lenient (it drops what it cannot use), so a typo is refused, never stored as nothing:
    profile names as vox-agent's pattern, a trunk key the instance routes to (an upstream's key or an own gateway's), live-every within
    10-30 s, at least one required profile, no key given twice. Returns the settings as MonitorSettings stores them."""
    out = MonitorSettings.from_json(current).to_json()
    given: List[str] = []
    for arg in args:
        key, sep, value = arg.partition("=")
        if not sep or key not in MONITOR_KEYS:
            raise SystemExit(f"set-monitor takes {', '.join(k + '=' for k in MONITOR_KEYS)}; not {arg!r}")
        if key in given:
            raise SystemExit(f"{key}= is given twice")
        given.append(key)
        items = [v.strip() for v in value.split(",") if v.strip()]
        if key == "live-every":
            if not (value.isdigit() and LIVE_EVERY_MIN_S <= int(value) <= LIVE_EVERY_MAX_S):
                raise SystemExit(f"live-every= is whole seconds from {LIVE_EVERY_MIN_S} to {LIVE_EVERY_MAX_S} (the rules' stale limit is 60 s)")
            out["live_every_s"] = int(value)
        elif key == "trunk":
            mapping: Dict[str, str] = {}
            for item in items:
                profile, colon, trunk = item.partition(":")
                if not colon or not PROFILE.fullmatch(profile) or profile in mapping:
                    raise SystemExit(f"trunk= is <profile>:<trunk key>, each profile once (e.g. trunk=htc:htc); not {item!r}")
                if trunk not in trunk_keys:
                    raise SystemExit(f"trunk {trunk!r}: not a trunk of this instance (its upstreams and own gateways: "
                                     f"{', '.join(sorted(trunk_keys)) or 'none'})")
                mapping[profile] = trunk
            out["trunk_profiles"] = mapping
        else:
            bad = [p for p in items if not PROFILE.fullmatch(p)]
            if bad:
                raise SystemExit(f"{key}=: not a SIP profile's name: {', '.join(bad)}")
            if key == "required" and not items:
                raise SystemExit("required= needs at least one profile (internal, normally): with none the engine could never read as broken")
            out[MONITOR_KEYS[key]] = sorted(set(items))
    return MonitorSettings.from_json(out).to_json(), given


def _monitor_column(name: str) -> None:
    """The monitor's columns on pbx_instance come with migration 0015 (docs/STEP5-PLAN.md WP4): until then their commands refuse."""
    if name not in PbxInstance.__table__.columns:
        raise SystemExit(f"pbx_instance.{name} comes with migration 0015 (docs/STEP5-PLAN.md WP4), not on this build yet: nothing was changed")


def _secret_line(stdin: Any, prompt: str) -> str:
    """A secret from standard input: its first line, or, typed at a terminal, read without echo (the prompt on the terminal)."""
    if stdin is sys.stdin and stdin.isatty():
        import getpass
        return getpass.getpass(prompt).strip()
    return stdin.readline().strip()


def _ps(s, tenant: str) -> PhoneSystem:
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(tenant))).scalar_one_or_none()
    if ps is None:
        raise SystemExit("this organization has no phone system")
    return ps


def _not_busy(s, ps: PhoneSystem) -> None:
    """The operator waits for a version in flight like everyone else (audit VOX-A-3): two versions written at once would race on the engine."""
    v = service.busy(s, ps)
    if v is not None:
        raise SystemExit(f"version {v.number} is still {v.state}; wait for it (or, if a stopped process left it, `recover <organization id>`)")


def _demo_seed(s, name: str) -> PhoneSystem:
    """The demo organization as docs/DEMO.md has it, ready to publish: its phone system on the simulated instance (made if missing), the sites'
    911 locations (a city only, plainly not an address), its fictional numbers assigned, and the document as written. Where no directory has
    brought the organization (dev), it and its sites are made with the directory's ids. Everything else refuses: an instance that is not
    simulated, an organization the directory does not mark as a demo, a phone system that is somewhere else."""
    i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one_or_none()
    if i is None or not i.simulated or i.role != "active":
        raise SystemExit("the demo goes only on an active simulated instance (docs/DEMO.md)")
    org = uuid.UUID(demo.ORG)
    tenant = s.get(Tenant, org)
    if tenant is None:
        s.add(Tenant(id=org, name="Photon Demo", slug="demo", status="active", products=["vox"], demo=True))
    elif not tenant.demo:
        raise SystemExit("the directory does not mark this organization as a demo")
    for sid, (slug, site_name, city, state) in demo.SITES.items():
        if s.get(Site, uuid.UUID(sid)) is None:
            s.add(Site(id=uuid.UUID(sid), tenant_id=org, slug=slug, name=site_name, address=f"{city}, {state}", timezone="America/New_York"))
    doc = demo.document()
    for number in doc["numbers"]:
        held = s.get(HeldNumber, number)
        if held is None:
            s.add(HeldNumber(number=number, tenant_id=org, carrier="simulated", note="demo: fictional, at no carrier"))
        elif held.tenant_id != org:
            raise SystemExit(f"{number} is held for someone else")
    for sid, address in demo.emergency_locations().items():
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(sid), EmergencyLocation.key == "main")).scalar_one_or_none()
        if loc is None:
            loc = EmergencyLocation(tenant_id=org, site_id=uuid.UUID(sid), key="main")
            s.add(loc)
        loc.address, loc.status, loc.note = address, "validated", "demo: not a real address, never sent to a carrier"
        loc.validated_by_label, loc.validated_at = OPERATOR, utcnow()
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == org)).scalar_one_or_none()
    if ps is None:
        # Fixed ids: every engine row's id derives from them, so the demo seeded again after a removal is the same rows on the engine.
        ps = PhoneSystem(id=uuid.uuid5(org, "phone-system"), tenant_id=org, instance_id=i.id, domain_name=demo.DOMAIN,
                         domain_uuid=uuid.uuid5(org, "domain:" + demo.DOMAIN), draft=doc)
        s.add(ps)
    elif ps.instance_id != i.id or ps.domain_name != demo.DOMAIN:
        raise SystemExit(f"the demo already has a phone system elsewhere ({ps.domain_name}); `demo remove` first")
    s.flush()
    _not_busy(s, ps)
    ps.draft = doc
    return ps


def _demo_remove(s, connect: service.Connect) -> dict:
    """The demo's phone system gone from PhotonVox and everything it wrote gone from the simulated engine. Only ever the demo on a simulated
    instance: a customer's phone system is not removed this way. The organization and its sites stay (they are the directory's)."""
    ps = _ps(s, demo.ORG)
    i, tenant = s.get(PbxInstance, ps.instance_id), s.get(Tenant, ps.tenant_id)
    if not (tenant is not None and tenant.demo and i.simulated):
        raise SystemExit("only the demo organization on a simulated instance is removed this way")
    _not_busy(s, ps)
    removed = service.remove(s, ps, i, connect) if ps.published_version or service.manifest(s, ps) else 0
    for model in (PhoneSystemVersion, EngineObject, EngineSecret):
        s.execute(delete(model).where(model.phone_system_id == ps.id))
    for model in (EmergencyNumber, CarrierRequest, EmergencyLocation, HeldNumber):
        s.execute(delete(model).where(model.tenant_id == ps.tenant_id))
    out = {"removed": str(ps.id), "domain": ps.domain_name, "instance": i.name, "engine_rows_removed": removed}
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.removed", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, domain=ps.domain_name, instance=str(i.id), engine_rows_removed=removed)
    s.delete(ps)
    return out


def _gdms(s, args: List[str], stdin: Any, out: Any, client_factory: Any) -> None:
    """The `gdms` commands. Nothing secret is ever written to `out`."""
    if args == ["set"]:
        env = gdms_credentials.parse_env(stdin.read())
        try:
            if not env.get("GDMS_ORG_ID"):
                # Photon's API user has no default organization, so every call names one (docs/GDMS.md §1): the only one it sees, else say which.
                orgs = client_factory(gdms_credentials.credentials_from_env(env)).org_list()
                if len(orgs) != 1:
                    raise SystemExit(f"not stored: the account sees {len(orgs)} organizations; put GDMS_ORG_ID in the key file")
                env = {**env, "GDMS_ORG_ID": str(orgs[0]["id"])}
            row, _token = gdms_credentials.store(s, env)
        except gdms_credentials.CredentialError as e:
            raise SystemExit(f"not stored: {e}") from None
        s.flush()
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.connected", target_type="gdms_connection",
                     target_id=row.id, host=row.host, org_id=row.org_id)
        s.commit()
        json.dump({"stored": True, "host": row.host, "org_id": row.org_id, "root_site_id": row.root_site_id,
                   "key_file": gdms_credentials.describe(env)}, out, indent=1)
        return
    loaded = gdms_credentials.load(s)
    if loaded is None:
        raise SystemExit("GDMS is not connected (gdms set)")
    row, creds = loaded
    if args == ["check"]:
        c = client_factory(creds)
        orgs = c.org_list()
        json.dump({"host": row.host, "token": "ok", "organizations": [{"id": o.get("id"), "name": o.get("organization")} for o in orgs],
                   "sites": len(c.site_list()), "devices": len(c.device_list())}, out, indent=1)
    elif len(args) == 2 and args[0] == "push" and args[1].startswith("https://"):
        token = secrets.token_urlsafe(32)
        client_factory(creds).set_callback(f"{args[1].rstrip('/')}/integrations/gdms/v1/notify/{token}")
        client_factory(creds).subscribe()
        row.notify_token_hash = gdms_credentials.token_hash(token)
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.push_set", target_type="gdms_connection",
                     target_id=row.id, origin=args[1])
        s.commit()
        json.dump({"push": f"{args[1].rstrip('/')}/integrations/gdms/v1/notify/…", "subscribed": ["deviceStatus", "accountStatus"]}, out)
    elif len(args) == 4 and args[0] == "adopt" and args[2].isdigit():
        from app.phones import adopt
        ps = _ps(s, args[1])
        site = s.execute(select(Site).where(Site.id == uuid.UUID(args[3]), Site.tenant_id == ps.tenant_id)).scalar_one_or_none()
        if site is None:
            raise SystemExit("that site is not the organization's")
        try:
            report = adopt.adopt(s, client_factory(creds), row, ps, int(args[2]), site.id, OPERATOR)
        except adopt.AdoptError as e:
            raise SystemExit(f"not adopted: {e}") from None
        s.commit()
        json.dump(report, out, indent=1)
    elif args == ["off"]:
        s.delete(row)
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.disconnected", target_type="gdms_connection",
                     target_id=row.id)
        s.commit()
        json.dump({"connected": False}, out)
    else:
        raise SystemExit("gdms set | check | push <https://origin> | adopt <organization> <GDMS site> <site> | off")


def main(argv: List[str], stdin=sys.stdin, out=sys.stdout, connect: service.Connect = service.connect, agent=None, probe=None,
         gdms_client=GdmsClient) -> int:
    if not argv:
        out.write(__doc__ or "")
        return 2
    cmd, args = argv[0], argv[1:]
    with SystemSession() as s:
        if cmd == "add-instance":
            name, host, gw = args[:3]
            if args[3:] not in ([], ["simulated"]):
                raise SystemExit("after the gateway: nothing, or `simulated`")
            key, _, gid = gw.partition("=")
            url = stdin.readline().strip()
            if not url.startswith("postgresql+psycopg://"):
                raise SystemExit("the database URL (postgresql+psycopg://…) goes on standard input")
            i = PbxInstance(name=name, hostname=host, region="us-east", role="active", database_url_sealed=crypto.seal(url), agent={"kind": "none"},
                            agent_secret_sealed="", upstreams=[], routing={"national": [key]}, emergency_upstream=key, own_gateways={key: str(uuid.UUID(gid))},
                            simulated=bool(args[3:]))
            s.add(i)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.added", target_type="pbx_instance",
                         target_id=i.id, name=name)
            s.commit()
            json.dump({"instance": str(i.id), "name": name, "own_gateways": i.own_gateways, "simulated": i.simulated}, out)
        elif cmd == "set-agent" and args[1:] == ["off"]:
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            i.agent, i.agent_secret_sealed = {"kind": "none"}, ""
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.agent_off", target_type="pbx_instance",
                         target_id=i.id)
            s.commit()
            json.dump({"instance": args[0], "agent": None}, out)
        elif cmd == "set-agent":
            name, url = args
            secret = stdin.readline().strip()
            if len(secret) < 32 or not url.startswith(("http://", "https://")):
                raise SystemExit("the agent's URL is http(s)://host:port, and its secret (32+ characters) goes on standard input")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            st = (agent or HttpAgent)(url, secret).status()        # reached, and the secret is the agent's: before anything is kept
            i.agent, i.agent_secret_sealed = {"kind": "http", "url": url}, crypto.seal(secret)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.agent_set", target_type="pbx_instance",
                         target_id=i.id, url=url, agent_version=st.get("agent"))
            s.commit()
            json.dump({"instance": name, "agent": url, "agent_version": st.get("agent"), "freeswitch": st.get("freeswitch"),
                       "registrations": st.get("registrations")}, out)
        elif cmd == "set-monitor" and args:
            _monitor_column("monitor")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            keys = {u["key"] for u in i.upstreams or []} | set(i.own_gateways or {})
            monitor, given = monitor_settings(args[1:], i.monitor, keys)
            if given:
                i.monitor = monitor
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.monitor_set",
                             target_type="pbx_instance", target_id=i.id, given=given, monitor=monitor)
                s.commit()
            json.dump({"instance": args[0], "monitor": monitor}, out)
        elif cmd == "set-monitor-db" and len(args) in (1, 2) and args[1:] in ([], ["off"]):
            _monitor_column("monitor_database_url_sealed")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            if args[1:] == ["off"]:
                i.monitor_database_url_sealed, login = "", None
            else:
                url = _secret_line(stdin, "the monitor's database URL on this engine (postgresql+psycopg://…): ")
                if not url.startswith("postgresql+psycopg://"):
                    raise SystemExit("the database URL (postgresql+psycopg://…) goes on standard input")
                try:                                    # proved before it is kept; a failure is told by its kind only (it may hold the URL)
                    (probe or service.probe_monitor_login)(url)
                    from sqlalchemy.engine import make_url
                    login = make_url(url).username
                except Exception as e:  # noqa: BLE001
                    raise SystemExit(f"the monitor's login did not work ({type(e).__name__}); nothing was kept") from None
                i.monitor_database_url_sealed = crypto.seal(url)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.monitor_login",
                         target_type="pbx_instance", target_id=i.id, login=login or "the instance's own")
            s.commit()
            json.dump({"instance": args[0], "monitor_login": login or "the instance's own"}, out)
        elif cmd == "adopt":
            name, tenant, site, domain = args
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            eng, _agent = connect(i)
            try:
                with eng.connect() as conn:
                    res = takeover.adopt(s, i, uuid.UUID(tenant), uuid.UUID(site), domain, conn)
            finally:
                eng.dispose()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.adopted", tenant_id=uuid.UUID(tenant),
                         target_type="phone_system", target_id=res["phone_system_id"], instance=str(i.id), objects=res["objects"], extras=res["extras"])
            s.commit()
            json.dump(res, out, indent=1)
        elif cmd == "publish":
            tenant, note = args
            ps = _ps(s, tenant)
            _not_busy(s, ps)
            v = service.queue(s, ps, ps.draft, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note)
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            json.dump({"version": v.number, "state": state, "error": v.error, "checks": (v.check or {}).get("results", [])}, out)
        elif cmd == "republish":
            tenant, number, note = args
            ps = _ps(s, tenant)
            old = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                             PhoneSystemVersion.number == int(number))).scalar_one_or_none()
            if old is None:
                raise SystemExit(f"this phone system has no version {number}")
            _not_busy(s, ps)
            ps.draft = old.document                 # the draft too: the next publish does not bring back what was undone
            v = service.queue(s, ps, old.document, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note, again=int(number))
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            json.dump({"version": v.number, "as_version": int(number), "state": state, "error": v.error,
                       "checks": (v.check or {}).get("results", [])}, out)
        elif cmd == "set-format":
            name, kv = args
            key, _, fmt = kv.partition("=")
            if fmt not in ("e164", "nanp10"):
                raise SystemExit("the format is e164 or nanp10")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            i.dial_formats = {**(i.dial_formats or {}), key: fmt}
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.dial_format", target_type="pbx_instance",
                         target_id=i.id, upstream=key, format=fmt)
            s.commit()
            json.dump({"instance": name, "dial_formats": i.dial_formats}, out)
        elif cmd in ("readopt", "protect", "protect-apply"):
            ps = _ps(s, args[0])
            i = s.get(PbxInstance, ps.instance_id)
            eng, _agent = connect(i)
            try:
                with eng.connect() as conn:
                    if cmd == "readopt":
                        res = takeover.readopt(s, ps, i, conn)
                    elif cmd == "protect":
                        res = takeover.protect_preview(s, ps, i, conn, list(args[2:]), args[1])
                    else:
                        res = takeover.protect_apply(ps, takeover.read_domain(conn, ps.domain_name), list(args[1:]))
            finally:
                eng.dispose()
            if cmd == "protect":
                s.rollback()                        # a dry run: nothing kept
            else:
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=f"phone_system.{cmd.replace('-', '_')}",
                             tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, **({"retire": args[1:]} if cmd == "protect-apply" else {}))
                s.commit()
            json.dump(res, out, indent=1, default=str)
        elif cmd == "drift":
            ps = _ps(s, args[0])
            json.dump(service.check_drift(s, ps, connect), out, indent=1, default=str)
        elif cmd == "set-911":
            tenant, site, key, street, city, state, zip_, note = args
            tid, sid = uuid.UUID(tenant), uuid.UUID(site)
            if s.execute(select(Site).where(Site.id == sid, Site.tenant_id == tid)).scalar_one_or_none() is None:
                raise SystemExit("that site is not the organization's")
            if len(state) != 2 or not zip_.isdigit() or len(zip_) != 5 or not street.strip() or not city.strip() or not note.strip():
                raise SystemExit("the address is <street> <city> <two-letter state> <five-digit zip>, and the note says who confirmed it")
            loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == sid, EmergencyLocation.key == key)).scalar_one_or_none()
            if loc is None:
                loc = EmergencyLocation(tenant_id=tid, site_id=sid, key=key)
                s.add(loc)
            loc.address = {"street": street.strip(), "city": city.strip(), "state": state.upper(), "zip": zip_}
            loc.status, loc.note, loc.validated_by_label, loc.validated_at = "validated", note.strip(), OPERATOR, utcnow()
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="emergency_location.validated", tenant_id=tid,
                         target_type="emergency_location", target_id=loc.id, site=str(sid), key=key, note=note.strip())
            s.commit()
            json.dump({"id": str(loc.id), "site_id": site, "key": key, "address": loc.address, "status": loc.status}, out)
        elif cmd == "demo" and args[:1] == ["seed"] and len(args) == 2:
            ps = _demo_seed(s, args[1])
            note = "the demo, as written (docs/DEMO.md)"
            v = service.queue(s, ps, ps.draft, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note, demo=True)
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            checks = (v.check or {}).get("results", [])
            json.dump({"organization": demo.ORG, "instance": args[1], "domain": ps.domain_name, "version": v.number, "state": state, "error": v.error,
                       "checks": len(checks), "checks_failed": [f"{c['kind']} {c['number']}" for c in checks if not c["ok"]]}, out)
        elif cmd == "demo" and args == ["remove"]:
            res = _demo_remove(s, connect)
            s.commit()
            json.dump(res, out)
        elif cmd == "set-sip-access" and args:
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            access = dict(i.sip_access or {})
            for kv in args[1:]:
                key, _, value = kv.partition("=")
                if key == "port" and value.isdigit() and 0 < int(value) < 65536:
                    access["port"] = int(value)
                elif key == "transport" and value in ("udp", "tcp", "tls"):
                    access["transport"] = value
                elif key == "outbound_proxy" and (value == "" or SIP_HOST.fullmatch(value)):
                    access["outbound_proxy"] = value or None
                else:
                    raise SystemExit(f"not a setting: {kv!r} (port=<n>, transport=udp|tcp|tls, outbound_proxy=<host[:port]>)")
            if args[1:]:
                i.sip_access = access
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.sip_access", target_type="pbx_instance",
                             target_id=i.id, sip_access=access)
                s.commit()
            json.dump({"instance": args[0], "sip_access": access}, out)
        elif cmd == "unpublish" and len(args) == 2:
            ps = _ps(s, args[0])
            i, tenant = s.get(PbxInstance, ps.instance_id), s.get(Tenant, ps.tenant_id)
            if ps.adoption is not None or (tenant is not None and tenant.demo) or args[1] != ps.domain_name:
                raise SystemExit("only a phone system PhotonVox built (not taken over, not the demo), with its domain typed again")
            _not_busy(s, ps)
            removed = service.remove(s, ps, i, connect)
            ps.published_version, ps.status, ps.drift = None, "new", {}
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.unpublished", tenant_id=ps.tenant_id,
                         target_type="phone_system", target_id=ps.id, domain=ps.domain_name, engine_rows_removed=removed)
            s.commit()
            json.dump({"unpublished": str(ps.id), "domain": ps.domain_name, "instance": i.name, "engine_rows_removed": removed}, out)
        elif cmd == "gdms":
            _gdms(s, args, stdin, out, gdms_client)
        elif cmd == "busy":
            out.write(str(len(s.execute(select(PhoneSystemVersion.id).where(PhoneSystemVersion.state.in_(service.BUSY))).all())))
        elif cmd == "recover":
            ps = _ps(s, args[0])
            json.dump({"recovered": service.recover_interrupted(s, 0, ps.id)}, out)
        elif cmd == "show":
            ps = _ps(s, args[0])
            versions = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id).order_by(PhoneSystemVersion.number)).scalars()
            json.dump({"status": ps.status, "published_version": ps.published_version, "adopted": ps.adoption is not None,
                       "versions": [{"number": v.number, "state": v.state, "error": v.error} for v in versions], "drift": ps.drift}, out, indent=1, default=str)
        else:
            out.write(__doc__ or "")
            return 2
    out.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
