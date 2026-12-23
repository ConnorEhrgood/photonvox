"""The takeover in place, through the API and the worker (decision 32, ARCHITECTURE §17), against a hand-built FusionPBX domain in a database of
its own shape (tests/takeover_fixture.py): adopt, publish (nothing written), hand edits found on adopted and hand-built rows, and the refusals."""
import json
import os
import uuid

import pytest
from sqlalchemy import create_engine, select, text

from app import manage, worker
from app.config import settings
from app.db import SystemSession
from app.engine import service
from app.engine.fusionpbx import KEYS
from app.models import AuditLog, CarrierRequest, EmergencyNumber, EngineObject, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemVersion
from app.routes import platform
from tests import takeover_fixture as F
from tests.api.conftest import auth

SCHEMA = "fpbx_hand"


def _type(col, values):
    if col.endswith("_uuid"):
        return "uuid"
    v = next((x for x in values if x is not None), None)
    return {bool: "boolean", int: "numeric", list: "json", dict: "json"}.get(type(v), "text")


@pytest.fixture()
def eng():
    """The hand-built domain, in tables shaped by its own rows (FusionPBX has more columns than PhotonVox writes)."""
    e = create_engine(os.environ["MIGRATE_DATABASE_URL"], connect_args={"options": f"-c search_path={SCHEMA}"})
    export = F.hand_built()
    with e.begin() as c:
        c.execute(text(f"drop schema if exists {SCHEMA} cascade; create schema {SCHEMA}"))
        c.execute(text("create table v_domains (domain_uuid uuid primary key, domain_name text, domain_enabled boolean)"))
        c.execute(text("insert into v_domains values (:d, :n, true), (:o, 'other.example.test', true)"), {"d": F.D, "n": F.DOMAIN, "o": F.OTHER})
        for t, rows in export["tables"].items():
            cols = {}
            for r in rows:
                for k, v in r.items():
                    cols.setdefault(k, []).append(v)
            cols.setdefault("domain_uuid", [None])
            if t == "v_extensions":
                cols.setdefault("password", ["x"])
            if t == "v_voicemails":
                cols.setdefault("voicemail_password", ["x"])
            if t == "v_ring_groups":
                cols.setdefault("ring_group_extension", [None])        # empty here, but every FusionPBX has the column
            if t == "v_ring_group_destinations":
                cols.setdefault("destination_number", [None])          # the same
            key = KEYS.get(t) or next(k for k in cols if k.endswith("_uuid") and k.startswith(t[2:].rstrip("s").split("_")[0]))
            cols.setdefault(key, [None])
            body = ", ".join(f"{k} {'timestamptz' if k.endswith('_date') else _type(k, v)}" + (" primary key" if k == key else "") for k, v in cols.items())
            c.execute(text(f"create table {t} ({body})"))
            for r in rows:
                names = list(r)
                c.execute(text(f"insert into {t} ({', '.join(names)}) values ({', '.join('cast(:' + n + ' as json)' if isinstance(r[n], (list, dict)) else ':' + n for n in names)})"),
                          {n: json.dumps(v) if isinstance(v, (list, dict)) else v for n, v in r.items()})
        c.execute(text("update v_extensions set password = 'sip-secret-' || extension; update v_voicemails set voicemail_password = '1234'"))
    yield e
    with e.begin() as c:
        c.execute(text(f"drop schema {SCHEMA} cascade"))
    e.dispose()


@pytest.fixture()
def connect(eng):
    return lambda instance: (eng, service.NoAgent())


@pytest.fixture()
def instance(client, connect):
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "live-a", "hostname": "fusionpbx", "database_url": "postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx",
        "upstreams": [], "own_gateways": {"htc": F.GATEWAY}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc"})
    assert r.status_code == 201, r.text
    yield r.json()
    client.app.dependency_overrides.pop(platform.get_connect, None)


def snapshot(eng):
    with eng.connect() as c:
        return {t: sorted(json.dumps(dict(r), sort_keys=True, default=str) for r in c.execute(text(f"select * from {t}")).mappings())
                for t in ("v_extensions", "v_voicemails", "v_destinations", "v_dialplans", "v_dialplan_details", "v_ivr_menus", "v_ivr_menu_options")}


def adopt(client, world, instance, **over):
    body = {"tenant_id": world.a, "site_id": world.a1, "domain": F.DOMAIN, **over}
    return client.post(f"/platform/instances/{instance['id']}/adopt", headers=auth("staff"), json=body)


def run(connect):
    with SystemSession() as s:
        return service.publish_queued(s, connect)


def test_an_engine_with_its_own_gateways_and_no_agent_is_registered_and_never_applied(client, world, instance):
    assert instance["agent_kind"] == "none" and instance["own_gateways"] == {"htc": F.GATEWAY} and instance["upstreams"] == []
    r = client.post(f"/platform/instances/{instance['id']}/apply", headers=auth("staff"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "hand_built"
    base = {"name": "x", "hostname": "h", "database_url": "postgresql+psycopg://a:b@c/d", "routing": {"national": ["htc"]}, "emergency_upstream": "htc"}
    half = client.post("/platform/instances", headers=auth("staff"), json={**base, "agent_url": "http://10.2.1.9:8780", "upstreams": [], "own_gateways": {"htc": F.GATEWAY}})
    assert half.status_code == 422 and half.json()["detail"]["code"] == "bad_agent"
    both = client.post("/platform/instances", headers=auth("staff"), json={**base, "own_gateways": {"htc": F.GATEWAY},
                       "upstreams": [{"key": "htc", "proxy": "198.51.100.5", "addresses": ["198.51.100.0/28"]}]})
    assert both.status_code == 422 and both.json()["detail"]["code"] == "bad_routing"
    with SystemSession() as s:
        from app.models import PbxInstance
        with pytest.raises(ValueError, match="its own"):
            service.apply_instance(s.get(PbxInstance, __import__("uuid").UUID(instance["id"])))


def test_adopting_proves_a_no_op_keeps_the_document_and_assigns_the_numbers(client, world, instance, eng):
    assert client.post(f"/platform/instances/{instance['id']}/adopt", headers=auth("a-owner"), json={"tenant_id": world.a, "site_id": world.a1,
                       "domain": F.DOMAIN}).status_code == 403
    before = snapshot(eng)
    r = adopt(client, world, instance)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["objects"] == 8 and out["extras"] == 4 and len(out["understanding"]) == 2
    assert {i["what"] for i in out["report"] if i["outcome"] == "decide"} == {"extension 102"}
    assert snapshot(eng) == before                                            # adopting reads only
    got = client.get(f"/tenants/{world.a}/phone-system", headers=auth("a-owner")).json()
    assert got["status"] == "new" and got["draft"]["menus"]["main"]["greeting"] == "recording:MainMenu.wav"
    with SystemSession() as s:
        held = {h.number: str(h.tenant_id) for h in s.execute(select(HeldNumber)).scalars()}
        assert held == {"+1" + n: world.a for n in (F.MAIN, F.SECOND, F.DIRECT)}
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert ps.domain_name == F.DOMAIN and str(ps.domain_uuid) == F.D and len(ps.adoption["extras"]) == 4
        assert "password" not in json.dumps(ps.adoption)                      # the secrets were never read
    assert adopt(client, world, instance).json()["detail"]["code"] == "not_adopted"           # once only


def test_adoption_is_refused_with_a_reason(client, world, instance, eng):
    assert adopt(client, world, instance, domain="nowhere.example.test").json()["detail"]["detail"] == "the engine has no domain 'nowhere.example.test'"
    assert adopt(client, world, instance, tenant_id="5c0a0000-0000-4000-8000-00000000dead").status_code == 404
    assert client.put(f"/platform/numbers/+1{F.MAIN}", headers=auth("staff"), json={"tenant_id": world.b}).status_code == 200
    r = adopt(client, world, instance)
    assert r.status_code == 409 and "assigned to another organization" in r.json()["detail"]["detail"]
    client.put(f"/platform/numbers/+1{F.MAIN}", headers=auth("staff"), json={})               # back to Photon's stock: adoption takes it
    assert adopt(client, world, instance).status_code == 201
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        other = PhoneSystem(tenant_id=__import__("uuid").UUID(world.b), instance_id=ps.instance_id, domain_name="x", domain_uuid=ps.domain_uuid)
        s.add(other)
        with pytest.raises(Exception):
            s.flush()                                                          # one phone system per domain (a unique column)
        s.rollback()
    # A site of another organization is refused first (audit VOX-A-10), then the domain that is already taken.
    assert adopt(client, world, instance, tenant_id=world.b).json()["detail"]["detail"] == "that site is not the organization's"
    assert adopt(client, world, instance, tenant_id=world.b, site_id=world.b1).json()["detail"]["detail"] == "this domain already belongs to a phone system"


def test_the_first_publish_writes_nothing_and_registers_no_911_numbers(client, world, instance, eng, connect):
    assert adopt(client, world, instance).status_code == 201
    before = snapshot(eng)
    assert client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner")).status_code == 202
    assert run(connect) == 1
    v = client.get(f"/tenants/{world.a}/phone-system/versions", headers=auth("a-owner")).json()[0]
    assert v["state"] == "ready" and v["checks"]["total"] == 0
    assert snapshot(eng) == before                                            # not one row written, not even a date
    with SystemSession() as s:
        assert len(s.execute(select(EngineObject)).scalars().all()) == 21     # the adopted rows: 4 + 4 phones' rows, 3 + 3 + 2 numbers', 5 the menu's
        assert s.execute(select(EmergencyNumber)).first() is None and s.execute(select(CarrierRequest)).first() is None
    with SystemSession() as s:
        assert service.check_all_drift(s, connect) == 1
    got = client.get(f"/tenants/{world.a}/phone-system", headers=auth("a-owner")).json()
    assert got["status"] == "ready"


def test_where_calls_ring_is_not_offered_on_a_phone_system_taken_over_in_place(client, world, instance, eng, connect, monkeypatch):
    """docs/A1-PLAN.md D11: the summary says the phone system was adopted; a draft may say otherwise (saving never stops on a problem) but
    shows the problem, and it is not published, even on an engine that serves the app."""
    assert adopt(client, world, instance).status_code == 201
    monkeypatch.setattr(service, "serves_apps", lambda instance: True)
    a = f"/tenants/{world.a}"
    got = client.get(f"{a}/phone-system", headers=auth("a-owner")).json()
    assert got["adopted"] is True and got["apps"] is True
    d = got["draft"]
    d["users"]["u-101"]["ring"] = "app"
    r = client.put(f"{a}/phone-system/draft", headers=auth("a-owner"), json={"document": d})
    assert r.status_code == 200 and [(p["path"], p["code"]) for p in r.json()["problems"] if p["code"] != "emergency_location_unvalidated"] == [
        ("users.u-101.ring", "ring_not_available")]                         # (its 911 address is the engine's own until the protections)
    before = snapshot(eng)
    r = client.post(f"{a}/phone-system/publish", headers=auth("a-owner"))
    assert r.status_code == 422 and [p["code"] for p in r.json()["detail"]["problems"]] == ["ring_not_available"]
    assert run(connect) == 0 and snapshot(eng) == before


def test_hand_edits_are_found_on_adopted_and_hand_built_rows(client, world, instance, eng, connect):
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_xml = '<extension name=\"edited\"/>', update_date = now() where dialplan_uuid = :u"), {"u": F._u(36)})
        c.execute(text("delete from v_dialplans where dialplan_uuid = :u"), {"u": F._u(37)})
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        found = service.check_drift(s, ps, connect)
    assert found["changed"] == [] and sorted((x["uuid"], x["kind"]) for x in found["hand_built_changed"]) == [(F._u(36), "changed"), (F._u(37), "removed")]
    assert client.get(f"/tenants/{world.a}/phone-system", headers=auth("a-owner")).json()["status"] == "changed"
    with eng.begin() as c:                                                     # an adopted user renamed in FusionPBX's screens
        c.execute(text("update v_extensions set effective_caller_id_name = 'Hand Edit' where extension = '101'"))
    with SystemSession() as s:
        found = service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)
    assert [(x["table"], x["columns"]) for x in found["changed"]] == [("v_extensions", ["effective_caller_id_name"])]
    # Putting it back needs the engine's cache cleared: without vox-agent the publish fails cleanly and says why.
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    v = client.get(f"/tenants/{world.a}/phone-system/versions", headers=auth("a-owner")).json()[0]
    assert v["state"] == "failed"
    with eng.connect() as c:
        assert c.execute(text("select effective_caller_id_name from v_extensions where extension = '101'")).scalar() == "Hand Edit"


def test_a_put_back_with_an_agent_rewrites_the_row_and_clears_its_cache(client, world, instance, eng):
    cleared = []

    class Agent:
        def clear_cache(self, entries):
            cleared.extend(entries)

    agent = Agent()
    with_agent = lambda i: (eng, agent)     # noqa: E731
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(with_agent)
    assert cleared == []
    with eng.begin() as c:
        c.execute(text("update v_extensions set effective_caller_id_name = 'Hand Edit' where extension = '101'"))
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(with_agent)
    assert cleared == [f"directory.101@{F.DOMAIN}"]
    with eng.connect() as c:
        row = c.execute(text("select effective_caller_id_name, password from v_extensions where extension = '101'")).first()
    assert row.effective_caller_id_name == "Pastor" and row.password == "sip-secret-101"          # the live value back, the secret untouched


def test_what_phone_users_set_survives_a_republish_of_an_adopted_domain(client, world, instance, eng):
    """Audit VOX-B-4: forwarding and do-not-disturb set with feature codes after the takeover were put back to the adoption day's values by
    the next publish of anything. They are not PhotonVox's: neither written nor compared."""
    cleared = []

    class Agent:
        def clear_cache(self, entries):
            cleared.extend(entries)

    with_agent = lambda i: (eng, Agent())     # noqa: E731
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(with_agent)
    with eng.begin() as c:                    # *72 and *78 on extension 101; a hand edit of a column PhotonVox does own on the same row
        c.execute(text("update v_extensions set forward_all_enabled = 'true', do_not_disturb = 'true', effective_caller_id_name = 'Hand Edit' "
                       "where extension = '101'"))
    with SystemSession() as s:
        found = service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), with_agent)
    assert [(x["table"], x["columns"]) for x in found["changed"]] == [("v_extensions", ["effective_caller_id_name"])]     # not the user's
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(with_agent)
    with eng.connect() as c:
        row = c.execute(text("select forward_all_enabled, do_not_disturb, effective_caller_id_name from v_extensions where extension = '101'")).first()
    assert row.forward_all_enabled == "true" and row.do_not_disturb == "true" and row.effective_caller_id_name == "Pastor"


def test_the_operator_commands_do_the_takeover_without_a_browser(client, world, eng):
    import io
    from app import manage
    conn = lambda i: (eng, service.NoAgent())         # noqa: E731
    run_ = lambda *a, stdin="": (lambda o: (manage.main(list(a), io.StringIO(stdin), o, conn), json.loads(o.getvalue() or "null") if o.getvalue().strip().startswith(("{", "[")) else o.getvalue()))(io.StringIO())   # noqa: E731
    with pytest.raises(SystemExit, match="standard input"):
        run_("add-instance", "live-a", "fusionpbx", f"htc={F.GATEWAY}", stdin="nonsense\n")
    rc, added = run_("add-instance", "live-a", "fusionpbx", f"htc={F.GATEWAY}", stdin="postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx\n")
    assert rc == 0 and added["own_gateways"] == {"htc": F.GATEWAY}
    with pytest.raises(SystemExit, match="no phone system"):
        run_("show", world.a)
    before = snapshot(eng)
    rc, adopted = run_("adopt", "live-a", world.a, world.a1, F.DOMAIN)
    assert rc == 0 and adopted["objects"] == 8
    rc, published = run_("publish", world.a, "the takeover, behavior unchanged")
    assert rc == 0 and published["state"] == "ready" and published["checks"] == [] and not published["error"]
    assert snapshot(eng) == before
    rc, drift = run_("drift", world.a)
    assert drift["changed"] == [] and drift["hand_built_changed"] == []
    rc, shown = run_("show", world.a)
    assert shown["status"] == "ready" and shown["adopted"] and [(v["number"], v["state"]) for v in shown["versions"]] == [(1, "ready")]
    assert shown["domain"] == F.DOMAIN
    assert run_("nonsense")[0] == 2 and run_()[0] == 2
    with SystemSession() as s:
        from app.models import AuditLog
        actions = [a.action for a in s.execute(select(AuditLog).where(AuditLog.actor_label == manage.OPERATOR)).scalars()]
    assert actions == ["instance.added", "phone_system.adopted", "phone_system.publish_requested", "phone_system.published"] or \
        set(actions) >= {"instance.added", "phone_system.adopted", "phone_system.publish_requested"}


def test_the_operator_registers_an_engines_agent_only_once_it_answers(client, world):
    import io
    from app import crypto, manage
    from app.engine.agent import AgentError
    from app.models import AuditLog
    seen = []

    class Agent:
        def __init__(self, url, secret):
            seen.append((url, secret))

        def status(self):
            if seen[-1][1] != "s" * 64:
                raise AgentError("vox-agent /v1/status: HTTP 401 bad signature")
            return {"agent": "0.1.0", "freeswitch": "FreeSWITCH 1.10", "registrations": 7}

    def run_(*a, stdin=""):
        o = io.StringIO()
        return manage.main(list(a), io.StringIO(stdin), o, agent=Agent), o.getvalue()
    run_("add-instance", "live-a", "fusionpbx", f"htc={F.GATEWAY}", stdin="postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx\n")
    with pytest.raises(SystemExit, match="standard input"):
        run_("set-agent", "live-a", "http://10.10.0.21:8781", stdin="short\n")
    with pytest.raises(AgentError, match="401"):
        run_("set-agent", "live-a", "http://10.10.0.21:8781", stdin="w" * 64 + "\n")
    with SystemSession() as s:
        i = s.execute(select(PbxInstance).where(PbxInstance.name == "live-a")).scalar_one()
        assert i.agent == {"kind": "none"} and i.agent_secret_sealed == ""        # a secret the agent refused is never kept
    rc, out = run_("set-agent", "live-a", "http://10.10.0.21:8781", stdin="s" * 64 + "\n")
    assert rc == 0 and json.loads(out) == {"instance": "live-a", "agent": "http://10.10.0.21:8781", "agent_version": "0.1.0",
                                           "freeswitch": "FreeSWITCH 1.10", "registrations": 7}
    assert "s" * 32 not in out
    with SystemSession() as s:
        i = s.execute(select(PbxInstance).where(PbxInstance.name == "live-a")).scalar_one()
        assert i.agent == {"kind": "http", "url": "http://10.10.0.21:8781"} and crypto.unseal(i.agent_secret_sealed) == "s" * 64
        _eng, agent = service.connect(i)
        assert getattr(agent, "available", True) and type(agent).__name__ == "HttpAgent"
        assert "instance.agent_set" in [a.action for a in s.execute(select(AuditLog).where(AuditLog.actor_label == manage.OPERATOR)).scalars()]
    rc, out = run_("set-agent", "live-a", "off")
    assert rc == 0 and json.loads(out) == {"instance": "live-a", "agent": None}
    with SystemSession() as s:
        i = s.execute(select(PbxInstance).where(PbxInstance.name == "live-a")).scalar_one()
        assert i.agent == {"kind": "none"} and i.agent_secret_sealed == "" and service.connect(i)[1].available is False


class EngineAgent:
    """Answers the post-publish check from what is on the (test) engine, and records the cache it was asked to clear. Never 911 or 933."""
    available = True

    def __init__(self, eng):
        self.eng, self.cleared = eng, []

    def clear_cache(self, entries):
        self.cleared += list(entries)

    def check(self, kind, number, domain, domain_uuid, token):
        assert "911" not in number and "933" not in number
        with self.eng.connect() as c:
            if kind == "inbound":
                data = c.execute(text("select destination_data from v_destinations where domain_uuid = :d and destination_number = :n"),
                                 {"d": domain_uuid, "n": number[-10:]}).scalar()
                return f"reached {data.split(' ')[0]}" if data else None
            xml = c.execute(text("select dialplan_xml from v_dialplans where domain_uuid = :d and dialplan_name = 'photonvox.block'"), {"d": domain_uuid}).scalar()
            return "blocked premium" if xml and "photonvox_blocked=premium" in xml else None


def test_the_protections_version_dry_run_then_published(client, world, instance, eng):
    import io
    from app import manage
    agent = EngineAgent(eng)
    conn = lambda i: (eng, agent)            # noqa: E731
    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, conn)
        return rc, json.loads(o.getvalue())
    assert adopt(client, world, instance).status_code == 201
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    with SystemSession() as s:
        service.publish_queued(s, lambda i: (eng, service.NoAgent()))
    rc, again = run_("readopt", world.a)
    assert rc == 0 and again["objects"] == 8
    before = snapshot(eng)
    with pytest.raises(SystemExit, match="e164 or nanp10"):
        run_("set-format", "live-a", "htc=10")
    rc, fmt = run_("set-format", "live-a", "htc=nanp10")                # as the hand-built routes send HTC today: ten digits
    assert fmt["dial_formats"] == {"htc": "nanp10"}
    rc, dry = run_("protect", world.a, "101", "Outbound NANP", "Block-premium")
    assert dry["blocking_the_publish"][0]["code"] == "emergency_location_unvalidated"         # the 911 address is not validated yet
    assert dry["changes"] == ["v_dialplans dialplan_enabled", "v_extensions emergency_caller_id_number, toll_allow"] and dry["retired"] == ["Block-premium", "Outbound NANP"]
    assert {"photonvox.emergency", "photonvox.block", "photonvox.national", "photonvox.service", "photonvox.toll_free"} <= set(dry["new_dialplans"])
    calls = dry["calls_out"]
    assert calls["9005550100"]["now"].startswith("Block-premium") and calls["9005550100"]["after"].startswith("photonvox.block")
    assert calls["2125550123"]["now"].startswith("Outbound NANP") and calls["2125550123"]["after"].startswith("photonvox.national")
    assert calls["2125550123"]["after"].endswith("gateway/…/2125550123") and calls["+12125550123"]["after"].endswith("gateway/…/2125550123")
    assert calls["988"]["now"] == "no route (the call fails)" and calls["988"]["after"].startswith("photonvox.service")
    assert calls["911"]["after"].startswith("photonvox.emergency") and "911" not in "".join(dry["checks"])
    assert snapshot(eng) == before                                                             # a dry run writes nothing
    with pytest.raises(SystemExit, match="not a hand-built dial plan"):
        run_("protect", world.a, "101", "photonvox.national")
    loc = client.post(f"/tenants/{world.a}/sites/{world.a1}/emergency-locations", headers=auth("a-owner"),
                      json={"key": "main", "street": "1 Church St", "city": "Hickory", "state": "PA", "zip": "15340"}).json()
    assert client.post(f"/platform/emergency-locations/{loc['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    with pytest.raises(SystemExit, match="not the organization's"):
        run_("set-911", world.a, world.b1, "main", "1 Church St", "Hickory", "PA", "15340", "on file with the carrier")
    with pytest.raises(SystemExit, match="two-letter state"):
        run_("set-911", world.a, world.a1, "main", "1 Church St", "Hickory", "Penn", "15340", "on file with the carrier")
    rc, again = run_("set-911", world.a, world.a1, "main", "210 Main St", "Hickory", "pa", "15340", "on file with the carrier (test)")
    assert rc == 0 and again["id"] == loc["id"] and again["status"] == "validated" and again["address"]["state"] == "PA"   # the same address row
    rc, applied = run_("protect-apply", world.a, "Outbound NANP", "Block-premium")
    assert applied == {"protections": True, "retire": ["Outbound NANP", "Block-premium"]} and snapshot(eng) == before
    rc, published = run_("publish", world.a, "the protections version")
    assert published["state"] == "ready", published
    assert all(c["ok"] for c in published["checks"]) and {c["kind"] for c in published["checks"]} == {"inbound", "route", "emergency, read", "emergency, live read"}
    # Its 911 records with the carrier stay Photon's by hand, protections or not: nothing is asked, and each number is named as not checked
    # with the address PhotonVox has for it (December audit VOX-A-1).
    with SystemSession() as s:
        assert s.execute(select(EmergencyNumber)).first() is None and s.execute(select(CarrierRequest)).first() is None
        held = sorted(s.execute(select(PhoneSystemVersion.document).order_by(PhoneSystemVersion.number.desc())).scalars().first()["numbers"])
    e911 = client.get(f"/tenants/{world.a}/emergency", headers=auth("a-owner")).json()
    assert e911["numbers"] == [] and len(held) > 1
    assert e911["not_checked"] == [{"number": n, "site_id": world.a1, "location_id": loc["id"]} for n in held]
    with SystemSession() as s:
        assert s.execute(select(EmergencyNumber)).first() is None                 # reading it stores nothing
    with pytest.raises(SystemExit, match="taken over in place: its 911 records are kept by hand"):
        run_("confirm-911", world.a, held[0], world.a1, "main", "on file")
    with eng.connect() as c:
        names = set(c.execute(text("select dialplan_name from v_dialplans where domain_uuid = :d and dialplan_enabled"), {"d": F.D}).scalars())
        off = set(c.execute(text("select dialplan_name from v_dialplans where domain_uuid = :d and not dialplan_enabled"), {"d": F.D}).scalars())
        ext = {r.extension: r for r in c.execute(text("select extension, toll_allow, emergency_caller_id_number, hold_music, call_timeout, password "
                                                      "from v_extensions"))}
        details = c.execute(text("select count(*) from v_dialplan_details where dialplan_uuid = :u"), {"u": F._u(36)}).scalar()
    assert {"Outbound NANP", "Block-premium", "old route"} <= off and details == 1          # switched off, never deleted; the rest left as it was
    assert ext["701"].toll_allow == "national:service:toll_free" and ext["701"].emergency_caller_id_number == "+1" + F.SECOND
    assert ext["100"].emergency_caller_id_number == "+1" + F.MAIN and str(ext["701"].call_timeout) == "120"          # what the document doesn't say stays
    assert ext["100"].hold_music == f"/{F.DOMAIN}/Music.wav" and ext["101"].password == "sip-secret-101"
    assert f"dialplan.{F.DOMAIN}" in agent.cleared and f"directory.701@{F.DOMAIN}" in agent.cleared
    # Undo: publish version 1 (the takeover's document) again: the hand-built routes are back on exactly as they were, PhotonVox's routes gone.
    with pytest.raises(SystemExit, match="no version 9"):
        run_("republish", world.a, "9", "undo")
    rc, undone = run_("republish", world.a, "1", "undo: the takeover's version again")
    assert rc == 0 and undone["state"] == "ready" and undone["as_version"] == 1 and undone["checks"] == []
    with SystemSession() as s:
        assert not s.execute(select(PhoneSystem)).scalar_one().draft.get("protections")       # the draft is undone too
    with eng.connect() as c:
        on = set(c.execute(text("select dialplan_name from v_dialplans where domain_uuid = :d and dialplan_enabled"), {"d": F.D}).scalars())
        toll = c.execute(text("select toll_allow from v_extensions where extension = '701'")).scalar()
    assert {"Outbound NANP", "Block-premium"} <= on and not any(n.startswith("photonvox.") for n in on) and toll is None


def test_retiring_one_more_dial_plan_keeps_the_ones_retired_before_and_unretire_undoes_it(client, world, instance, eng, monkeypatch):
    """HUEPC's Emergency-911 decision, option "retire" (the merge review, 2026-12-12): protect-apply on a domain already protected retires the
    new one beside the five retired in November (before, it replaced the list, and the next publish would have deleted those five), and
    protect-unretire is its undo (watched again; the row stays off on the engine until the operator's command switches it on)."""
    import io
    from app import manage
    from app.engine import takeover
    from tests.unit.test_takeover import with_911
    rows = with_911()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])
    agent = EngineAgent(eng)

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, lambda i: (eng, agent))
        return rc, json.loads(o.getvalue())

    def enabled(name):
        with eng.connect() as c:
            return c.execute(text("select dialplan_enabled from v_dialplans where domain_uuid = :d and dialplan_name = :n"), {"d": F.D, "n": name}).scalar()
    assert adopt(client, world, instance).status_code == 201
    run_("publish", world.a, "the takeover")
    run_("set-format", "live-a", "htc=nanp10")
    run_("set-911", world.a, world.a1, "main", "210 Main St", "Hickory", "PA", "15340", "on file with the carrier (test)")
    run_("protect-apply", world.a, "Outbound NANP", "Block-premium")
    read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])        # as November's publish ran: the read of the engine's own dial plans is newer
    assert run_("publish", world.a, "protections")[1]["state"] == "ready" and enabled("Emergency-911") is True
    monkeypatch.setattr(service, "emergency_live", read)
    rc, dry = run_("protect", world.a, "101", "Emergency-911")
    assert dry["retired"] == ["Emergency-911"] and "Emergency-911" not in dry["calls_out"]["911"]["after"]
    assert "on a transfer within the domain: Emergency-911" in dry["calls_out"]["911"]["now"]
    rc, applied = run_("protect-apply", world.a, "Emergency-911")
    assert applied == {"protections": True, "retire": ["Emergency-911"]}
    with SystemSession() as s:
        a = s.execute(select(PhoneSystem)).scalar_one().adoption
        assert len(a["retire"]) == 3 and F._u(39) in a["retire"] and f"v_dialplans:{F._u(39)}" not in a["extras"]
    published = run_("publish", world.a, "Emergency-911 retired")[1]
    assert published["state"] == "ready" and all(c["ok"] for c in published["checks"])
    assert enabled("Emergency-911") is False and enabled("Outbound NANP") is False and enabled("Block-premium") is False   # none deleted
    with pytest.raises(takeover.TakeoverError, match="not a dial plan PhotonVox retires here: Main Menu"):
        run_("protect-unretire", world.a, "Main Menu")
    rc, back = run_("protect-unretire", world.a, "Emergency-911")
    assert rc == 0 and back == {"unretired": ["Emergency-911"], "switch_on": [F._u(39)]}
    assert run_("publish", world.a, "after the unretire")[1]["state"] == "ready"
    assert enabled("Emergency-911") is False and enabled("Outbound NANP") is False                    # left where it was, not deleted
    drift = run_("drift", world.a)[1]
    assert [(x["uuid"], x["kind"]) for x in drift["hand_built_changed"]] == [(F._u(39), "changed")]     # off on the engine: the operator's step
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = true where dialplan_uuid = :u"), {"u": F._u(39)})
    assert run_("drift", world.a)[1]["hand_built_changed"] == []
    with SystemSession() as s:
        s.execute(text("update phone_system set adoption = null"))
        s.commit()
    with pytest.raises(SystemExit, match="only a phone system taken over in place retires"):
        run_("protect-unretire", world.a, "Emergency-911")


def test_911_with_a_nine_dry_run_applied_refused_without_the_retirement_and_undone(client, world, instance, eng, monkeypatch):
    """HUEPC's 911 with a 9 (docs/ENGINE.md): the dry run names every row and every form before and after and writes nothing; applied (twice)
    and published, 9911 and 9933 reach the emergency route and nothing dialed without the 9 routes differently; without retiring Emergency-911
    the post-publish read of the engine's own dial plans refuses the publish; the undo is protect-unretire, the earlier version published again
    and the one command that switches Emergency-911 on."""
    import io
    from app import manage
    from tests.unit.test_takeover import with_911
    rows = with_911()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])
    agent = EngineAgent(eng)

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, lambda i: (eng, agent))
        return json.loads(o.getvalue())

    def enabled(name):
        with eng.connect() as c:
            return c.execute(text("select dialplan_enabled from v_dialplans where domain_uuid = :d and dialplan_name = :n"), {"d": F.D, "n": name}).scalar()

    def undated(e):
        """Every row of every table, but for FusionPBX's dates (a publish writes `update_date`; an undo cannot give back the old one)."""
        return {t: sorted(json.dumps({k: v for k, v in json.loads(r).items() if k not in ("insert_date", "update_date")}, sort_keys=True) for r in rs)
                for t, rs in snapshot(e).items()}
    assert adopt(client, world, instance).status_code == 201
    run_("publish", world.a, "the takeover")
    run_("set-format", "live-a", "htc=nanp10")
    run_("set-911", world.a, world.a1, "main", "210 Main St", "Hickory", "PA", "15340", "on file with the carrier (test)")
    run_("protect-apply", world.a, "Outbound NANP", "Block-premium")
    read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])         # November's publish, before the read of the engine's own dial plans
    protected = run_("publish", world.a, "protections")
    monkeypatch.setattr(service, "emergency_live", read)
    assert protected["state"] == "ready" and enabled("Emergency-911") is True
    before, kept = snapshot(eng), undated(eng)
    # The dry run: every form, one by one; the rows it would write, one by one; 911 as the engine's own dial plans would take it. Written: nothing.
    change = ("--outside-prefix", "9", "Emergency-911")
    dry = run_("protect", world.a, "101", *change)
    assert run_("protect", world.a, "101", *change) == dry and snapshot(eng) == before
    assert dry["outside_prefix"] == {"site": world.a1, "now": None, "after": "9"} and dry["retired"] == ["Emergency-911"]
    forms = dry["forms"]
    assert forms["forms"] == len(forms["changed"]) + len(forms["unchanged"])
    assert set(forms["changed"]) >= {"9911", "92125550123", "9988", "911"} and {"9933", "2125550123"} <= set(forms["unchanged"])
    assert forms["changed"]["9911"]["now"].startswith("photonvox.emergency (order 100): bridge gateway/…/911; on a transfer within the domain: Emergency-911 (order 5)")
    assert forms["changed"]["9911"]["after"] == "photonvox.emergency (order 100): bridge gateway/…/911"      # taken at every site, prefix or not (VOX-B-5)
    assert forms["changed"]["911"]["now"].endswith("on a transfer within the domain: Emergency-911 (order 5): bridge gateway/…/911")      # retired
    assert {"933", "2125550123", "12125550123", "+12125550123", "8005550100", "988", "711", "311", "411", "5550123", "100"} <= set(forms["unchanged"])
    assert all(forms["changed"][n]["what"].startswith("9 ") or n == "911" for n in forms["changed"]), sorted(forms["changed"])
    wrote = {(x["table"], x["what"], x["kind"]) for x in dry["would_write"]}
    assert ("v_dialplans", "Emergency-911", "changed") in wrote and ("v_dialplans", "photonvox.national", "changed") in wrote
    assert not any("photonvox.emergency" in w for _t, w, _k in wrote)                 # 911's own route takes the 9 already
    assert {x["kind"] for x in dry["would_write"]} == {"changed"} and dry["changed_rows"] == len(dry["would_write"]) and dry["new_rows"] == 0
    assert all(e["ok"] for e in dry["emergency"]) and {e["number"] for e in dry["emergency"] if e["kind"] == "emergency, live read"} == {"911", "933", "8911", "8933", "9911", "9933"}
    service_detail = next(x for x in dry["would_write"] if x["what"] == "photonvox.service: condition destination_number")
    assert service_detail["data"]["build"] == service_detail["data"]["live"].replace("^(", "^(?:9)?(")
    # Applied twice (the second changes nothing), published twice (the second writes nothing).
    applied = run_("protect-apply", world.a, *change)
    assert applied == {"protections": True, "retire": ["Emergency-911"], "outside_prefix": {"site": world.a1, "was": None, "now": "9"}}
    assert run_("protect-apply", world.a, *change)["outside_prefix"] == {"site": world.a1, "was": "9", "now": "9"} and snapshot(eng) == before
    version = protected["version"]
    first = run_("publish", world.a, "911 with a 9")
    assert first["state"] == "ready" and all(c["ok"] for c in first["checks"])
    assert {c["number"] for c in first["checks"] if c["kind"] == "emergency, live read"} == {"911", "933", "8911", "8933", "9911", "9933"}
    assert {c["number"] for c in first["checks"] if c["kind"] == "emergency, read"} == {"911", "933", "8911", "8933", "9911", "9933"}
    after = snapshot(eng)
    assert run_("publish", world.a, "the same again")["state"] == "ready" and snapshot(eng) == after
    assert run_("drift", world.a)["changed"] == [] and enabled("Emergency-911") is False
    # The undo: unretire, the earlier version again, the one command.
    assert run_("protect-unretire", world.a, "Emergency-911")["unretired"] == ["Emergency-911"]
    assert run_("republish", world.a, str(version), "undo")["state"] == "ready"
    with eng.begin() as c:
        assert c.execute(text("update v_dialplans set dialplan_enabled = true where dialplan_name = 'Emergency-911' and not dialplan_enabled returning 1")).scalar()
    assert run_("drift", world.a)["hand_built_changed"] == [] and undated(eng) == kept        # every row as before, but for the dates
    # The prefix without the retirement: the dry run shows what is wrong, and the publish is refused (the earlier version put back).
    dry = run_("protect", world.a, "101", "--outside-prefix", "9")
    bad = {e["number"]: e["got"] for e in dry["emergency"] if not e["ok"]}
    assert set(bad) == {"911", "9911"} and all("Emergency-911 (order 5)" in v for v in bad.values())
    run_("protect-apply", world.a, "--outside-prefix", "9")
    refused = run_("publish", world.a, "911 with a 9, Emergency-911 left on")
    assert refused["state"] == "failed" and "checks failed" in refused["error"] and "emergency, live read 911" in refused["error"]
    assert undated(eng) == kept and enabled("Emergency-911") is True


# ---- the review's findings on 911 with a 9 (2026-12-12): a readoption, a refusal before the write, a failed E3, the retirement's order ----

class FlakyAgent(EngineAgent):
    """The engine's agent, whose cache clear fails the first `fail` times it is asked (a hiccup), or always (`fail=None`)."""

    def __init__(self, eng):
        super().__init__(eng)
        self.fail = 0

    def clear_cache(self, entries):
        if self.fail is None or self.fail > 0:
            self.fail = self.fail if self.fail is None else self.fail - 1
            raise RuntimeError("vox-agent did not answer")
        super().clear_cache(entries)


def _protected_world(client, world, instance, eng, monkeypatch, make_agent=EngineAgent):
    """HUEPC as it stands before E3: taken over, five-style retirements published (the protections version, Emergency-911 on), the 911 address
    validated. Returns (the operator's command as a function, whether a dial plan is switched on, the agent)."""
    import io
    from app import manage
    from tests.unit.test_takeover import with_911
    rows = with_911()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])
    agent = make_agent(eng)

    def run_(*a):
        o = io.StringIO()
        manage.main(list(a), io.StringIO(), o, lambda i: (eng, agent))
        return json.loads(o.getvalue())

    def enabled(name):
        with eng.connect() as c:
            return c.execute(text("select dialplan_enabled from v_dialplans where domain_uuid = :d and dialplan_name = :n"), {"d": F.D, "n": name}).scalar()
    assert adopt(client, world, instance).status_code == 201
    run_("publish", world.a, "the takeover")
    run_("set-format", "live-a", "htc=nanp10")
    run_("set-911", world.a, world.a1, "main", "210 Main St", "Hickory", "PA", "15340", "on file with the carrier (test)")
    run_("protect-apply", world.a, "Outbound NANP", "Block-premium")
    read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])         # November's publish, before the read of the engine's own dial plans
    assert run_("publish", world.a, "protections")["state"] == "ready"
    monkeypatch.setattr(service, "emergency_live", read)
    assert enabled("Emergency-911") is True
    return run_, enabled, agent


def _draft_and_adoption():
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        return ps.draft, ps.adoption


def _stamp():
    with SystemSession() as s:
        return s.execute(select(PhoneSystem)).scalar_one().draft_updated_at


def _as_the_release_before_left_it(client, world, instance, eng, monkeypatch):
    """_protected_world, its 911 route published as the release before the December audit wrote it (a 9 in front only, *67 not cancelled)."""
    run_, _enabled, agent = _protected_world(client, world, instance, eng, monkeypatch)
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")
    now, read, live = service.compile_plan, service.fusionpbx.emergency_read, service.emergency_live

    def before_the_audit(doc, ctx):
        plan = now(doc, ctx)
        [e] = [r for r in plan["outbound_routes"] if r["key"] == "emergency"]
        assert e.pop("clear_privacy") is True and e["pattern"] == "^(?:8|9)?(911|933)$"
        e["pattern"] = "^(?:9)?(911|933)$"
        return plan
    monkeypatch.setattr(service, "compile_plan", before_the_audit)
    monkeypatch.setattr(service.fusionpbx, "emergency_read", lambda *a: [])
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])
    assert run_("publish", world.a, "911 with a 9")["state"] == "ready"
    monkeypatch.setattr(service, "compile_plan", now)
    monkeypatch.setattr(service.fusionpbx, "emergency_read", read)
    monkeypatch.setattr(service, "emergency_live", live)
    return run_, agent


def test_what_a_new_release_builds_differently_is_not_a_hand_edit_and_one_beside_it_still_shows(client, world, instance, eng, monkeypatch):
    """Reviewed 2026-12-23. The church's 911 route as the release before the December audit wrote it, read by this one: nobody changed it by hand, the
    page does not say so, and a hand edit of that very route is not hidden by it."""
    run_, _agent = _as_the_release_before_left_it(client, world, instance, eng, monkeypatch)
    page = lambda: client.get(f"/tenants/{world.a}/phone-system", headers=auth("a-admin")).json()       # noqa: E731
    found = run_("drift", world.a)
    assert found["changed"] == [] and found["missing"] == [] and page()["status"] == "ready" and page()["drift"]["changed"] == 0
    with eng.connect() as c:
        [route] = c.execute(text("select dialplan_uuid::text from v_dialplans where dialplan_name = 'photonvox.emergency'")).scalars()
        details = set(c.execute(text("select dialplan_detail_uuid::text from v_dialplan_details where dialplan_uuid = :u"), {"u": route}).scalars())
    waits = {(x["table"], x["uuid"], bool(x.get("columns"))) for x in found["waiting"]}
    assert ("v_dialplans", route, True) in waits and len(waits) == 15                       # the dial plan, ten of its details, four new ones: the release's whole change
    assert {u for t, u, there in waits if t == "v_dialplan_details" and there} <= details and not {u for _t, u, there in waits if not there} & details
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_xml = replace(dialplan_xml, '911', '912') where dialplan_uuid = :u"), {"u": route})
    found = run_("drift", world.a)
    assert [(x["uuid"], x["columns"]) for x in found["changed"]] == [(route, ["dialplan_xml"])] and len(found["waiting"]) == 14 and page()["status"] == "changed"
    published = run_("publish", world.a, "the release's 911 route")
    assert published["state"] == "ready" and all(c["ok"] for c in published["checks"])
    found = run_("drift", world.a)
    assert found["changed"] == [] and "waiting" not in found and page()["status"] == "ready"
    with eng.begin() as c:                                                                  # and a detail PhotonVox did write, deleted by hand, is missing
        c.execute(text("delete from v_dialplan_details where dialplan_uuid = :u and dialplan_detail_data = 'privacy=no'"), {"u": route})
    found = run_("drift", world.a)
    assert len(found["missing"]) == 1 and "waiting" not in found and page()["status"] == "changed"


def test_nothing_reaches_a_held_churchs_engine_until_staff_let_it_through(client, world, instance, eng, monkeypatch):
    """PUBLISH_HOLD after this release: any publish would bring its 911 route (15 rows wait), so nobody publishes, whoever asks: a customer's edit, an undo,
    a version the release before had queued already, the worker by itself, an operator's command. The rows are compared whole."""
    run_, agent = _as_the_release_before_left_it(client, world, instance, eng, monkeypatch)
    monkeypatch.setattr(settings, "publish_hold", f" {str(world.a).upper()}, {uuid.uuid4()}")
    base, before, cleared = f"/tenants/{world.a}/phone-system", snapshot(eng), len(agent.cleared)
    page = lambda: client.get(base, headers=auth("a-owner")).json()       # noqa: E731
    first = page()
    assert first["held"] == service.HELD and first["status"] == "ready"
    [key, *_] = first["draft"]["users"]
    first["draft"]["users"][key]["name"] = "Renamed By The Church"
    assert client.put(f"{base}/draft", headers=auth("a-owner"), json={"document": first["draft"]}).status_code == 200
    r = client.post(f"{base}/publish", headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"] == {"code": "held", "detail": service.HELD}
    r = client.post(f"{base}/versions/1/restore", headers=auth("a-owner"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "held" and "Nothing was changed" in r.json()["detail"]["detail"]
    now = page()
    assert now["draft"]["users"][key]["name"] == "Renamed By The Church" and now["unpublished"]["users"] == [key]      # saved, and the undo left it
    with SystemSession() as s:
        asked = s.execute(select(AuditLog).where(AuditLog.action == "phone_system.publish_held")).scalars().all()
        assert [a.target_id for a in asked] == [first["id"]] * 2
        number = service.queue(s, s.execute(select(PhoneSystem)).scalar_one(), now["draft"], None, "the release before").number
        s.commit()
    worker.engine_jobs({}, 0.0, lambda i: (eng, agent))                                    # a whole pass of the worker's engine jobs
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == number)).scalar_one()
        ps = s.execute(select(PhoneSystem)).scalar_one()
        assert (v.state, v.error) == ("failed", f"not published: {service.HELD}")
        assert ps.status == "ready" and ps.published_version < number and ps.put_back is None
    found = run_("drift", world.a)
    assert found["changed"] == [] and found["missing"] == [] and len(found["waiting"]) == 15 and page()["status"] == "ready"
    commands = {"publish": ("x",), "republish": ("1", "x"), "unpublish": (now["domain"],), "reset-phone-system": (now["domain"],), "add-domain": (),
                "remove-domain": (), "add-standard-features": (), "remove-standard-features": ()}
    assert set(commands) == set(manage.ENGINE_WRITES)
    for command, rest in commands.items():
        with pytest.raises(SystemExit, match="PUBLISH_HOLD"):
            run_(command, world.a, *rest)
    assert run_("protect", world.a, "101")["would_write"]                                  # the dry run only reads
    assert snapshot(eng) == before and len(agent.cleared) == cleared

    monkeypatch.setattr(settings, "publish_hold", "")                                      # the approved evening: what waited goes with the release's route
    assert run_("publish", world.a, "the evening Connor approved")["state"] == "ready"
    found = run_("drift", world.a)
    assert found["changed"] == [] and "waiting" not in found and snapshot(eng) != before and page()["held"] is None


def test_a_readoption_keeps_the_protections_the_prefix_and_what_was_retired(client, world, instance, eng, monkeypatch):
    """Review finding: readopt replaced the draft with the importer's fresh document, which has no protections flag and no prefix, so a publish
    after it was an unprotected adopted publish: Emergency-911 and the earlier retirements back on, 9911 gone, no emergency read at all."""
    run_, enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    change = ("--outside-prefix", "9", "Emergency-911")
    stamp = _stamp()
    run_("protect-apply", world.a, *change)
    assert _stamp() > stamp          # an operator change moves the draft's stamp, so a page's save-then-publish (based_on) sees it
    first = run_("publish", world.a, "911 with a 9")
    assert first["state"] == "ready" and enabled("Emergency-911") is False
    before_draft, before_adoption = _draft_and_adoption()
    site = next(iter(before_draft["sites"]))
    assert before_draft["protections"] is True and before_draft["sites"][site]["outside_prefix"] == "9"
    stamp = _stamp()
    run_("readopt", world.a)
    assert _stamp() > stamp
    draft, adoption = _draft_and_adoption()
    assert draft["protections"] is True and draft["sites"][site]["outside_prefix"] == "9"
    assert adoption["retire"] == before_adoption["retire"] and adoption["retired_rows"] == before_adoption["retired_rows"]
    assert not any(k.split(":", 1)[1] in adoption["retire"] for k in adoption["extras"])      # retired is managed, not a watched hand-built extra
    again = run_("publish", world.a, "after the readoption")
    assert again["state"] == "ready" and {c["kind"] for c in again["checks"]} >= {"emergency, read", "emergency, live read"}
    assert {c["number"] for c in again["checks"] if c["kind"] == "emergency, live read"} == {"911", "933", "8911", "8933", "9911", "9933"}
    assert enabled("Emergency-911") is False and enabled("Outbound NANP") is False
    drift = run_("drift", world.a)
    assert drift["changed"] == [] and drift["hand_built_changed"] == [] and drift["missing"] == []


def test_the_n11_numbers_dry_run_applied_published_kept_by_a_readoption_and_undone(client, world, instance, eng, monkeypatch):
    """211, 511, 611 and 811 on one switch and 411 on another (Connor, 2026-12-12 and 12-13; docs/ENGINE.md, "HUEPC: the N11 numbers"): one more
    route for each, written only when the document says so; the dry run names the rows and the forms and writes nothing; a readoption keeps each
    switch; the earlier version published again takes the route away and every row is as it was before; no extension row is touched; 411 on its
    own switch changes the information route's rows not at all, and the other way round."""
    run_, enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")
    assert run_("publish", world.a, "911 with a 9")["state"] == "ready"
    before, kept = snapshot(eng), None
    version = run_("show", world.a)["published_version"]

    def undated(e):
        return {t: sorted(json.dumps({k: v for k, v in json.loads(r).items() if k not in ("insert_date", "update_date")}, sort_keys=True) for r in rs)
                for t, rs in snapshot(e).items()}
    kept = undated(eng)
    info_forms = {n for d in ("211", "511", "611", "811") for n in (d, "9" + d)}
    dry = run_("protect", world.a, "101", "--information", "on")
    assert run_("protect", world.a, "101", "--information", "on") == dry and snapshot(eng) == before                    # twice the same, nothing written
    assert dry["information"] == {"now": False, "after": True} and dry["blocking_the_publish"] == [] and "directory_assistance" not in dry
    forms = dry["forms"]
    assert set(forms["changed"]) == info_forms
    assert all(v["now"].startswith("no route") and v["after"].startswith("photonvox.information (order 115): bridge gateway/…/") for v in forms["changed"].values())
    assert forms["changed"]["9811"]["after"].endswith("/811") and {"911", "9911", "988", "9988", "411", "9411", "2125550123", "92125550123", "100", "9100"} <= set(forms["unchanged"])
    assert ("v_dialplans", "new row", "photonvox.information") in {(x["table"], x["kind"], x["what"]) for x in dry["would_write"]}
    assert all(x["what"].startswith("photonvox.information") for x in dry["would_write"])                                # nothing else would be written
    assert dry["changed_rows"] == 0 and dry["new_rows"] == len(dry["would_write"]) and dry["new_dialplans"] == ["photonvox.information"]
    assert dry["new"] == ["v_dialplan_details", "v_dialplans"] and all(e["ok"] for e in dry["emergency"])
    applied = run_("protect-apply", world.a, "--information", "on")
    assert applied == {"protections": True, "retire": [], "information": {"was": False, "now": True}} and snapshot(eng) == before
    assert run_("protect-apply", world.a, "--information", "on")["information"] == {"was": True, "now": True}
    run_("readopt", world.a)                                                                                               # keeps it
    assert _draft_and_adoption()[0]["calling"]["information"] is True and not _draft_and_adoption()[0]["calling"].get("directory_assistance")
    first = run_("publish", world.a, "211, 511, 611 and 811")
    assert first["state"] == "ready" and all(c["ok"] for c in first["checks"]) and not [c for c in first["checks"] if any(n in c["number"] for n in ("211", "411", "511"))]
    after = snapshot(eng)
    assert [t for t in after if after[t] != before[t]] == ["v_dialplans", "v_dialplan_details"]            # extensions, voicemails, numbers, menus: untouched
    assert run_("publish", world.a, "the same again")["state"] == "ready" and snapshot(eng) == after
    assert run_("drift", world.a)["changed"] == [] and run_("drift", world.a)["extra"] == []
    after_info = undated(eng)
    # 411 on its own switch, on top: its own route, every row of the information route as it was, 411 and 9411 the only forms that change.
    dry411 = run_("protect", world.a, "101", "--directory-assistance", "on")
    assert run_("protect", world.a, "101", "--directory-assistance", "on") == dry411 and snapshot(eng) == after                # nothing written
    assert dry411["directory_assistance"] == {"now": False, "after": True} and "information" not in dry411 and dry411["blocking_the_publish"] == []
    assert set(dry411["forms"]["changed"]) == {"411", "9411"} and dry411["forms"]["changed"]["9411"]["now"].startswith("no route")
    assert all(v["after"].startswith("photonvox.directory (order 116): bridge gateway/…/") and v["after"].endswith("/411") for v in dry411["forms"]["changed"].values())
    assert info_forms <= set(dry411["forms"]["unchanged"])                                                                  # already routed by the information route
    assert all(x["what"].startswith("photonvox.directory") for x in dry411["would_write"]) and dry411["changed_rows"] == 0
    assert dry411["new_dialplans"] == ["photonvox.directory"] and dry411["new_rows"] == dry["new_rows"] and all(e["ok"] for e in dry411["emergency"])
    assert run_("protect-apply", world.a, "--directory-assistance", "on") == {"protections": True, "retire": [], "directory_assistance": {"was": False, "now": True}}
    assert snapshot(eng) == after
    run_("readopt", world.a)                                                                                               # keeps both
    calling = _draft_and_adoption()[0]["calling"]
    assert calling["information"] is True and calling["directory_assistance"] is True
    both = run_("publish", world.a, "411 on its own switch")
    assert both["state"] == "ready" and all(c["ok"] for c in both["checks"]) and not [c for c in both["checks"] if "411" in c["number"]]
    on411 = snapshot(eng)
    assert [t for t in on411 if on411[t] != after[t]] == ["v_dialplans", "v_dialplan_details"]
    assert run_("drift", world.a)["changed"] == [] and run_("drift", world.a)["extra"] == []
    # 411 off again alone: the information route stays, every row as after_info
    assert run_("protect-apply", world.a, "--directory-assistance", "off")["directory_assistance"] == {"was": True, "now": False}
    assert run_("publish", world.a, "411 off")["state"] == "ready" and undated(eng) == after_info
    # Undo: the version before, published again (its document has them off): the routes are gone, every row as it was.
    assert run_("republish", world.a, str(version), "undo: the N11 numbers")["state"] == "ready"
    assert undated(eng) == kept and _draft_and_adoption()[0]["calling"].get("information") in (None, False)
    assert run_("drift", world.a)["changed"] == []
    # Off in the draft again, with the switches given: the same plan as before it was ever on.
    assert run_("protect-apply", world.a, "--information", "off", "--directory-assistance", "off")["information"] == {"was": False, "now": False}
    assert run_("publish", world.a, "off")["state"] == "ready" and undated(eng) == kept
    # The audit record of each protect-apply names the switches given (who turned 411 on is the costly fact), and a switch given as off is recorded as off.
    assert run_("protect-apply", world.a, "--information", "on", "--directory-assistance", "on")["directory_assistance"] == {"was": False, "now": True}
    with SystemSession() as s:
        details = [a.detail for a in s.execute(select(AuditLog).where(AuditLog.action == "phone_system.protect_apply").order_by(AuditLog.id)).scalars()]
    assert [{k: d[k] for k in ("information", "directory_assistance") if k in d} for d in details[-6:]] == [
        {"information": True}, {"information": True}, {"directory_assistance": True}, {"directory_assistance": False},
        {"information": False, "directory_assistance": False}, {"information": True, "directory_assistance": True}]
    assert all(d["retire"] == [] for d in details[-6:]) and "directory_assistance" not in details[0]
    with pytest.raises(SystemExit, match="on or off"):
        run_("protect", world.a, "101", "--information", "maybe")
    with pytest.raises(SystemExit, match="on or off"):
        run_("protect", world.a, "101", "--directory-assistance", "maybe")


def test_a_readoption_refuses_a_prefix_an_extension_now_starts_with(client, world, instance, eng, monkeypatch):
    run_, _enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = '850' where extension = '100'"))
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.draft = {**ps.draft, "sites": {k: {**v, "outside_prefix": "8"} for k, v in ps.draft["sites"].items()}}
        s.commit()
    with pytest.raises(SystemExit, match="starts an outside call, so no extension may start with it.*nothing changed"):
        run_("readopt", world.a)
    draft, _a = _draft_and_adoption()
    assert next(iter(draft["sites"].values()))["outside_prefix"] == "8"                              # nothing changed


def test_a_version_that_leaves_911_with_emergency_911_is_refused_before_anything_is_written(client, world, instance, eng, monkeypatch):
    """Review finding: the read of the engine's own dial plans ran after the write, so every publish of HUEPC from the deploy until E3 wrote the
    engine, cleared its cache, failed and wrote the version before back. Now it runs on the rows the write would leave, and a refusal leaves
    the engine, its cache and its record exactly as they were."""
    run_, enabled, agent = _protected_world(client, world, instance, eng, monkeypatch)
    before, cleared = snapshot(eng), list(agent.cleared)
    with SystemSession() as s:
        manifest_before = sorted(map(str, service.manifest(s, s.execute(select(PhoneSystem)).scalar_one())))
    refused = run_("publish", world.a, "a harmless change, Emergency-911 still on")
    assert refused["state"] == "failed" and [c["number"] for c in refused["checks"] if not c["ok"]][:1] == ["911"]
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == refused["version"])).scalar_one()
        assert v.state == "failed" and "refused before anything was written to the engine" in v.error and "emergency, live read" in v.error
        assert "restored" not in v.error and "put" not in v.error
        assert [r["number"] for r in v.check["results"] if not r["ok"]][:1] == ["911"]
        assert sorted(map(str, service.manifest(s, ps))) == manifest_before
    assert snapshot(eng) == before and agent.cleared == cleared and enabled("Emergency-911") is True       # no write, no cache clear


def test_a_publish_whose_engine_cannot_be_read_first_fails_with_nothing_written(client, world, instance, eng, monkeypatch):
    run_, _enabled, agent = _protected_world(client, world, instance, eng, monkeypatch)
    before, cleared = snapshot(eng), list(agent.cleared)

    def broken(*a):
        raise RuntimeError("the engine's database did not answer (10.10.0.21, secret-detail)")
    monkeypatch.setattr(service, "emergency_live", broken)
    out = run_("publish", world.a, "the engine is down")
    assert out["state"] == "failed" and out["error"] == "publish failed: the engine did not take the change (contact Photon)"
    assert "secret-detail" not in out["error"] and snapshot(eng) == before and agent.cleared == cleared


def test_a_failed_e3_leaves_the_retirement_staged_and_the_version_before_put_back_with_emergency_911_off(client, world, instance, eng, monkeypatch):
    """Review finding: DEPLOY said that after a failed E3 nothing needs undoing. protect-apply has already put Emergency-911 into the adoption's
    retire list, and the failed publish's own restore writes the version before from that adoption: the old routes (no 9) and Emergency-911
    switched off. This pins what is true, what a restore that cannot clear the cache leaves, and that a retry then publishes."""
    run_, enabled, agent = _protected_world(client, world, instance, eng, monkeypatch, FlakyAgent)
    published = run_("show", world.a)["published_version"]

    def national():
        with eng.connect() as c:
            return c.execute(text("select d.dialplan_detail_data from v_dialplan_details d join v_dialplans p on p.dialplan_uuid = d.dialplan_uuid "
                                  "where p.domain_uuid = :d and p.dialplan_name = 'photonvox.national' and d.dialplan_detail_type = 'destination_number'"),
                             {"d": F.D}).scalar()
    assert "(?:9)?" not in national()
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")
    agent.fail = 1                                                  # the cache clear after E3's write fails once; the restore's works
    failed = run_("publish", world.a, "911 with a 9")
    assert failed["state"] == "failed" and f"version {published} restored" in failed["error"]
    shown = run_("show", world.a)
    assert shown["published_version"] == published and shown["versions"][-1]["state"] == "failed"
    assert "restored" in shown["versions"][-1]["error"] and "failed too" not in shown["versions"][-1]["error"]
    draft, adoption = _draft_and_adoption()
    assert any(r["dialplan_name"] == "Emergency-911" for r in adoption["retired_rows"].values()) and draft["sites"][next(iter(draft["sites"]))]["outside_prefix"] == "9"
    assert enabled("Emergency-911") is False and "(?:9)?" not in national()          # the old routes, and Emergency-911 off: not "before E3"
    retry = run_("publish", world.a, "911 with a 9, again")
    assert retry["state"] == "ready" and "(?:9)?" in national() and enabled("Emergency-911") is False
    # A restore whose cache clear fails too: the version says so; the engine's rows are the version before's, its cache is not cleared.
    run_("protect-unretire", world.a, "Emergency-911")
    assert run_("republish", world.a, str(published), "undo")["state"] == "ready"
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = true where dialplan_name = 'Emergency-911'"))
    assert enabled("Emergency-911") is True and "(?:9)?" not in national()
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")
    agent.fail, cleared = None, list(agent.cleared)
    both = run_("publish", world.a, "911 with a 9, the agent is down")
    assert both["state"] == "failed" and "putting the previous version back failed too" in both["error"]
    assert agent.cleared == cleared and enabled("Emergency-911") is False and "(?:9)?" not in national()
    agent.fail = 0
    assert run_("publish", world.a, "911 with a 9, the agent is back")["state"] == "ready" and "(?:9)?" in national()


def test_protect_apply_after_an_undo_waits_for_the_switch_on(client, world, instance, eng, monkeypatch):
    """Review finding: protect-unretire, then protect-apply before the undo's psql command, kept the switched-off row as the copy a version
    without protections switches back on, so it stayed off for good and the unretire hash was wrong."""
    run_, enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")
    assert run_("publish", world.a, "911 with a 9")["state"] == "ready" and enabled("Emergency-911") is False
    assert run_("protect-unretire", world.a, "Emergency-911")["unretired"] == ["Emergency-911"]
    _d, adoption = _draft_and_adoption()
    assert not any(r["dialplan_name"] == "Emergency-911" for r in adoption["retired_rows"].values())
    # The row is still switched off (the undo's last command not yet run): neither the dry run nor the apply may take it as it is.
    for cmd, args in (("protect-apply", ("Emergency-911",)), ("protect", ("101", "Emergency-911"))):
        with pytest.raises(SystemExit, match="Emergency-911: switched off on the engine and not retired by PhotonVox: switch it on first"):
            run_(cmd, world.a, *args)
    _d2, adoption2 = _draft_and_adoption()
    assert adoption2["retire"] == adoption["retire"] and adoption2["retired_rows"] == adoption["retired_rows"]       # nothing changed
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = true where dialplan_name = 'Emergency-911'"))
    run_("protect-apply", world.a, "Emergency-911")
    _d3, adoption3 = _draft_and_adoption()
    kept = next(r for r in adoption3["retired_rows"].values() if r["dialplan_name"] == "Emergency-911")
    assert kept["dialplan_enabled"] is True                                                         # the copy of the row as it is switched on
    # A version without protections switches it on exactly as it was; run again after, the retirement is the same.
    assert run_("protect-unretire", world.a, "Emergency-911")["switch_on"] == [F._u(39)]


def test_republish_takes_only_a_version_that_was_published(client, world, instance, eng, monkeypatch):
    """Review finding: after a failed or retried E3 a guess of "the version before" can be a failed one; republish put its document in the
    draft before it published it."""
    run_, _enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    published = run_("show", world.a)["published_version"]
    refused = run_("publish", world.a, "refused: Emergency-911 still on")
    assert refused["state"] == "failed"
    draft_before, _a = _draft_and_adoption()
    with pytest.raises(SystemExit, match=f"version {refused['version']} is failed, not one that was published: nothing changed"):
        run_("republish", world.a, str(refused["version"]), "undo")
    assert _draft_and_adoption()[0] == draft_before
    assert run_("show", world.a)["published_version"] == published
    again = run_("republish", world.a, "1", "the takeover's version again")           # superseded: it was published once
    assert again["state"] == "ready" and again["as_version"] == 1


# ---- what a drift check sees of a taken-over domain beyond its rows (2026-12-12; docs/ENGINE.md "HUEPC under PhotonVox") ----

def test_rows_added_by_hand_are_listed_and_the_adopted_rows_are_not(client, world, instance, eng, connect):
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    with SystemSession() as s:
        found = service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)
    assert found["extra"] == [] and found["changed"] == [] and found["missing"] == []          # the hand-built rows are known, not news
    with eng.begin() as c:
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name, dialplan_context, dialplan_enabled) "
                       "values ('0b5e8c1a-0000-4000-8000-00000000ee01', :d, 'route by hand', :n, true)"), {"d": F.D, "n": F.DOMAIN})
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name, app_uuid, dialplan_context) values "
                       "('0b5e8c1a-0000-4000-8000-00000000ee02', :d, 'valet_park', '3cc8363d-5ce3-48aa-8ac1-143cf297c4f7', :n)"),
                  {"d": F.D, "n": F.DOMAIN})          # one of FusionPBX's standard dial plans (its app uuid): not hand-made
        c.execute(text("insert into v_ivr_menu_options (ivr_menu_option_uuid, domain_uuid, ivr_menu_uuid, ivr_menu_option_digits) "
                       "select '0b5e8c1a-0000-4000-8000-00000000ee03', domain_uuid, ivr_menu_uuid, '7' from v_ivr_menus limit 1"))
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        found = service.check_drift(s, ps, connect)
        assert ps.status == "ready"                                                              # listed, left alone: not a change
    assert sorted((x["table"], x["label"]) for x in found["extra"]) == [("v_dialplans", "route by hand"), ("v_ivr_menu_options", "7")]


def test_the_domain_switched_off_or_renamed_is_a_change(client, world, instance, eng, connect):
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    with eng.begin() as c:
        c.execute(text("update v_domains set domain_enabled = false where domain_uuid = :d"), {"d": F.D})
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        found = service.check_drift(s, ps, connect)
        assert ps.status == "changed" and found["changed"] == [{"table": "v_domains", "uuid": F.D, "columns": ["domain_enabled"]}]
    with eng.begin() as c:
        c.execute(text("update v_domains set domain_enabled = true, domain_name = 'renamed.example.test' where domain_uuid = :d"), {"d": F.D})
    with SystemSession() as s:
        assert service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)["changed"][0]["columns"] == ["domain_name"]
    with eng.begin() as c:
        c.execute(text("delete from v_domains where domain_uuid = :d"), {"d": F.D})
    with SystemSession() as s:
        assert service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)["missing"] == [{"table": "v_domains", "uuid": F.D}]


def test_the_engines_global_dial_plans_and_the_domains_recordings_are_watched_from_a_baseline(client, world, eng):
    import io
    from app import manage
    from app.models import AuditLog
    conn = lambda i: (eng, service.NoAgent())         # noqa: E731

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO("postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx\n"), o, conn)
        return rc, json.loads(o.getvalue())
    with eng.begin() as c:            # a greeting the menu names (FusionPBX's recordings), and one of another domain (never watched)
        c.execute(text("drop table if exists v_recordings"))     # the fixture's own (from the export's rows), replaced by one with every column
        c.execute(text("create table v_recordings (recording_uuid uuid primary key, domain_uuid uuid, recording_filename text, recording_name text, "
                       "recording_base64 text, insert_date timestamptz)"))
        c.execute(text("insert into v_recordings values ('0b5e8c1a-0000-4000-8000-00000000ee11', :d, 'Main.wav', 'Main', 'UklGRg==', now()), "
                       "('0b5e8c1a-0000-4000-8000-00000000ee12', :o, 'Other.wav', 'Other', null, now())"), {"d": F.D, "o": F.OTHER})
    run_("add-instance", "live-a", "fusionpbx", f"htc={F.GATEWAY}")
    run_("adopt", "live-a", world.a, world.a1, F.DOMAIN)
    run_("publish", world.a, "the takeover")
    assert "outside_changed" not in run_("drift", world.a)[1]                                   # no baseline yet: nothing compared
    rc, kept = run_("watch-outside", world.a)
    assert rc == 0 and kept == {"rows": 2, "v_dialplans": 1, "v_dialplan_details": 0, "v_recordings": 1}
    assert run_("drift", world.a)[1]["outside_changed"] == []
    with eng.begin() as c:            # someone edits a global dial plan, adds one, and renames the greeting's file; a recording's audio is not read
        c.execute(text("update v_dialplans set dialplan_xml = '<extension name=\"edited\"/>' where dialplan_uuid = :u"), {"u": F._u(38)})
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name, dialplan_context) "
                       "values ('0b5e8c1a-0000-4000-8000-00000000ee09', null, 'new global', 'global')"))
        c.execute(text("update v_recordings set recording_filename = 'Gone.wav', recording_base64 = 'x' where recording_name = 'Main'"))
        c.execute(text("update v_recordings set recording_filename = 'Moved.wav' where recording_name = 'Other'"))
    drift = run_("drift", world.a)[1]
    assert [(x["table"], x["uuid"], x["kind"]) for x in drift["outside_changed"]] == [
        ("v_dialplans", F._u(38), "changed"), ("v_recordings", "0b5e8c1a-0000-4000-8000-00000000ee11", "changed"),
        ("v_dialplans", "0b5e8c1a-0000-4000-8000-00000000ee09", "added")]
    assert run_("show", world.a)[1]["status"] == "changed"
    run_("readopt", world.a)                                                                    # a readoption keeps the baseline
    with SystemSession() as s:
        assert len(s.execute(select(PhoneSystem)).scalar_one().adoption["outside"]) == 2
        assert s.execute(select(AuditLog).where(AuditLog.action == "phone_system.watch_outside")).scalar_one().detail["rows"] == 2
        s.execute(text("update phone_system set adoption = null"))
        s.commit()
    with pytest.raises(SystemExit, match="only a phone system taken over in place"):
        run_("watch-outside", world.a)
    with eng.begin() as c:
        c.execute(text("delete from v_dialplans where dialplan_uuid = :u"), {"u": F._u(38)})
        c.execute(text("revoke all on v_recordings from public"))
    with eng.connect() as c:
        assert [x["kind"] for x in service.watch_outside(c, {f"v_dialplans:{F._u(38)}": "x"}, F.D)][0] == "removed"
        assert "v_recordings:0b5e8c1a-0000-4000-8000-00000000ee11" in service.outside_rows(c, F.D)
        c.execute(text("alter table v_recordings rename column recording_uuid to recording_id"))     # an engine without it: not watched
        assert not any(k.startswith("v_recordings:") for k in service.outside_rows(c, F.D))


# ---- hand-built dial plans kept exactly as they are (import-routes; HUEPC's Emergency-911, 2026-12-12) ----

def _insert_rows(c, table, rows):
    for r in rows:
        c.execute(text(f"insert into {table} ({', '.join(r)}) values ({', '.join(':' + k for k in r)})"), r)


def test_a_hand_built_route_kept_as_it_is_is_put_back_by_a_publish_after_a_removal_or_an_edit(client, world, instance, eng):
    """A hand-built route (a night bell; HUEPC's Emergency-911 itself is refused: the next test) managed exactly as it is."""
    import io
    from app import manage
    from app.engine import takeover
    from tests.unit.test_takeover import with_route
    rows = with_route()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])
    agent = EngineAgent(eng)

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, lambda i: (eng, agent))
        return rc, json.loads(o.getvalue())

    def route():
        with eng.connect() as c:
            dp = c.execute(text("select dialplan_name, dialplan_xml, dialplan_order, dialplan_enabled from v_dialplans where dialplan_uuid = :u"),
                           {"u": F._u(39)}).first()
            dets = c.execute(text("select dialplan_detail_uuid, dialplan_detail_data, dialplan_detail_enabled from v_dialplan_details "
                                  "where dialplan_uuid = :u order by 1"), {"u": F._u(39)}).all()
        return (tuple(dp) if dp else None, [tuple(d) for d in dets])

    assert adopt(client, world, instance).status_code == 201
    run_("publish", world.a, "the takeover")
    as_built, before = route(), snapshot(eng)
    rc, dry = run_("import-routes", world.a, "100", "Night-Bell")
    assert rc == 0 and (dry["dialplans"], dry["details"], dry["kept_rows_the_publish_would_write"]) == (1, 2, [])
    assert dry["new_rows"] == 0 and dry["changed_rows"] == 0 and dry["calls_out_unchanged"] is True
    assert dry["calls_out"]["911"]["now"] == "no route (the call fails)"           # ordered before FusionPBX's user_exists: never taken
    with SystemSession() as s:
        assert "kept" not in s.execute(select(PhoneSystem)).scalar_one().adoption                  # a dry run keeps nothing
    rc, kept = run_("import-routes-apply", world.a, "Night-Bell")
    assert rc == 0 and kept == {"kept": ["Night-Bell"], "rows": 3} and snapshot(eng) == before
    with SystemSession() as s:
        a = s.execute(select(PhoneSystem)).scalar_one().adoption
        assert set(a["kept"]) == {f"v_dialplans:{F._u(39)}", f"v_dialplan_details:{F._u(58)}", f"v_dialplan_details:{F._u(59)}"}
        assert not set(a["kept"]) & set(a["extras"])
    rc, pub = run_("publish", world.a, "the night bell managed")
    assert pub["state"] == "ready" and snapshot(eng) == before                                   # nothing written
    assert run_("drift", world.a)[1]["missing"] == []
    with SystemSession() as s:
        assert {(o.table_name, str(o.object_uuid)) for o in s.execute(select(EngineObject)).scalars()} >= {("v_dialplans", F._u(39))}
    # Removed by hand: the drift check says so, a publish puts it back, every column as it was.
    with eng.begin() as c:
        c.execute(text("delete from v_dialplan_details where dialplan_uuid = :u"), {"u": F._u(39)})
        c.execute(text("delete from v_dialplans where dialplan_uuid = :u"), {"u": F._u(39)})
    drift = run_("drift", world.a)[1]
    assert sorted(x["table"] for x in drift["missing"]) == ["v_dialplan_details", "v_dialplan_details", "v_dialplans"]
    assert run_("show", world.a)[1]["status"] == "changed"
    agent.cleared.clear()
    assert run_("publish", world.a, "put back")[1]["state"] == "ready" and route() == as_built and f"dialplan.{F.DOMAIN}" in agent.cleared
    # Edited by hand: the same.
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = false, dialplan_order = 150 where dialplan_uuid = :u"), {"u": F._u(39)})
        c.execute(text("update v_dialplan_details set dialplan_detail_data = '^911$' where dialplan_detail_uuid = :u"), {"u": F._u(58)})
    assert {x["uuid"] for x in run_("drift", world.a)[1]["changed"]} == {F._u(39), F._u(58)}
    assert run_("publish", world.a, "put back")[1]["state"] == "ready" and route() == as_built
    drift = run_("drift", world.a)[1]
    assert (drift["changed"], drift["missing"], drift["hand_built_changed"]) == ([], [], [])
    # A readoption keeps it kept (not watched again).
    run_("readopt", world.a)
    with SystemSession() as s:
        a = s.execute(select(PhoneSystem)).scalar_one().adoption
        assert len(a["kept"]) == 3 and not set(a["kept"]) & set(a["extras"])
    # Back to watched: nothing written, the records of what was published dropped, so a later publish leaves it where it is.
    with pytest.raises(takeover.TakeoverError, match="not a dial plan PhotonVox keeps here: Outbound NANP"):
        run_("import-routes-undo", world.a, "Outbound NANP")
    rc, back = run_("import-routes-undo", world.a, "Night-Bell")
    assert rc == 0 and back == {"watched_again": ["Night-Bell"], "rows": 3}
    with SystemSession() as s:
        a = s.execute(select(PhoneSystem)).scalar_one().adoption
        assert a["kept"] == {} and f"v_dialplans:{F._u(39)}" in a["extras"]
        assert ("v_dialplans", F._u(39)) not in {(o.table_name, str(o.object_uuid)) for o in s.execute(select(EngineObject)).scalars()}
    assert run_("publish", world.a, "after the undo")[1]["state"] == "ready" and route() == as_built
    assert run_("drift", world.a)[1]["hand_built_changed"] == []


def test_an_undo_of_a_kept_route_and_a_publish_never_interleave(client, world, instance, eng):
    """The review of 2026-12-12: a publish that read the adoption (with the kept route) before import-routes-undo committed would record the
    route in its manifest after the undo dropped it, and the next publish would delete it from the engine. Both take the phone system's
    row (service.lock): the publish waits, then builds from what the undo committed."""
    import io
    import threading
    import time

    from app import manage
    from app.engine import takeover
    from tests.unit.test_takeover import with_route
    rows = with_route()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])
    agent = EngineAgent(eng)

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, lambda i: (eng, agent))
        return rc, json.loads(o.getvalue())
    assert adopt(client, world, instance).status_code == 201
    run_("publish", world.a, "the takeover")
    run_("import-routes-apply", world.a, "Night-Bell")
    assert run_("publish", world.a, "kept")[1]["state"] == "ready"
    done = {}
    with SystemSession() as s:
        ps = service.lock(s, s.execute(select(PhoneSystem)).scalar_one())         # as import-routes-undo takes it
        takeover.import_routes_undo(s, ps, ["Night-Bell"])
        t = threading.Thread(target=lambda: done.update(r=run_("publish", world.a, "meanwhile")))
        t.start()
        time.sleep(1.5)
        assert t.is_alive()                                                          # the publish waits for the undo's transaction
        s.commit()
    t.join(30)
    assert done["r"][1]["state"] == "ready"
    with SystemSession() as s:
        recorded = {(o.table_name, str(o.object_uuid)) for o in s.execute(select(EngineObject)).scalars()}
        assert ("v_dialplans", F._u(39)) not in recorded and "kept" in s.execute(select(PhoneSystem)).scalar_one().adoption
    assert run_("publish", world.a, "after")[1]["state"] == "ready"
    with eng.connect() as c:                                                         # still on the engine: no publish removed it
        assert c.execute(text("select count(*) from v_dialplans where dialplan_uuid = :u"), {"u": F._u(39)}).scalar() == 1


def test_a_hand_built_route_is_kept_only_where_it_can_be(client, world, instance, eng, monkeypatch):
    import io
    from app import manage
    from app.compiler.compile import CompileError
    from app.engine import takeover
    from tests.unit.test_takeover import with_911
    rows = with_911()["tables"]
    with eng.begin() as c:
        _insert_rows(c, "v_dialplans", [r for r in rows["v_dialplans"] if r["dialplan_uuid"] == F._u(39)])
        _insert_rows(c, "v_dialplan_details", [r for r in rows["v_dialplan_details"] if r["dialplan_uuid"] == F._u(39)])

    def run_(*a):
        o = io.StringIO()
        rc = manage.main(list(a), io.StringIO(), o, lambda i: (eng, service.NoAgent()))
        return rc, json.loads(o.getvalue())
    assert adopt(client, world, instance).status_code == 201
    # HUEPC's Emergency-911 (order 5, ^9?911$) carries 911 and 9911 on a transfer within the domain: never kept, Connor decides first.
    for cmd in (("import-routes", world.a, "100", "Emergency-911"), ("import-routes-apply", world.a, "Emergency-911")):
        with pytest.raises(takeover.TakeoverError, match="it takes 911, 9911 at order 5, before PhotonVox's emergency route"):
            run_(*cmd)
    with pytest.raises(takeover.TakeoverError, match="a detail of it carries no domain"):
        run_("import-routes-apply", world.a, "Outbound NANP")
    with pytest.raises(takeover.TakeoverError, match=r"photonvox.emergency \(0 found\)"):
        run_("import-routes", world.a, "100", "photonvox.emergency")

    class Problem:
        path, message = "sites", "no 911 address"
    monkeypatch.setattr(takeover, "compile_plan", lambda *a: (_ for _ in ()).throw(CompileError([Problem()])))
    with pytest.raises(takeover.TakeoverError, match="the draft does not compile: no 911 address"):
        run_("import-routes", world.a, "100", "Block-premium")
    with SystemSession() as s:
        s.execute(text("update phone_system set adoption = null"))
        s.commit()
    with pytest.raises(SystemExit, match="only a phone system taken over in place has hand-built dial plans"):
        run_("import-routes-apply", world.a, "Block-premium")


def test_a_listen_in_dial_plan_in_a_taken_over_domain_is_listed_and_other_standard_ones_are_not(client, world, instance, eng, connect):
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    with eng.begin() as c:            # as FusionPBX's upgrade.php --defaults would add them
        for n, (name, app) in enumerate((("eavesdrop", "e944af7e-8fcc-429b-a32f-0dcdce1585d8"), ("wake-up", "e27abe68-41c0-4188-bb0f-67d93de0c610"),
                                         ("user_record", "43539dd3-d555-4498-835a-3245a0b184ca"),
                                         ("bind_digit_action", "7e007a4d-886b-4cdf-81f4-da9eb4689f1c"))):
            c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name, app_uuid, dialplan_context, dialplan_enabled) "
                           "values (:u, :d, :n, :a, :c, true)"), {"u": F._u(80 + n), "d": F.D, "n": name, "a": app, "c": F.DOMAIN})
    with SystemSession() as s:
        found = service.check_drift(s, s.execute(select(PhoneSystem)).scalar_one(), connect)
    # Every EXCLUDED one is news (listen-in and the six left out until Connor decides: the review of 2026-12-12), never a standard one.
    assert sorted((x["table"], x["label"]) for x in found["extra"]) == [("v_dialplans", "bind_digit_action"), ("v_dialplans", "eavesdrop"),
                                                                        ("v_dialplans", "user_record")]


def test_standard_dial_plans_photonvox_added_are_compared_with_the_contract_and_global_listen_in_is_listed(client, world, instance, eng, connect):
    """The review of 2026-12-12: the standard dial plans add-standard-features (or add-domain) writes are in no build, so nothing compared
    them: call-limit switched on by hand ahead of the emergency route made 911 busy unseen. Now each one under PhotonVox's ids is compared
    with the reviewed contract (not its PIN). And the engine's global dial plans that let a phone reach into another's call are listed."""
    from app.engine import defaults, domains
    adopt(client, world, instance)
    client.post(f"/tenants/{world.a}/phone-system/publish", headers=auth("a-owner"))
    run(connect)
    rows = defaults.build(defaults.wanted(defaults.contract_for("5.5.12")), F.D, F.DOMAIN)
    keep = {d["dialplan_uuid"] for d in rows.dialplans if d["dialplan_name"] in ("call-limit", "domain-variables", "page")}
    with eng.begin() as c:
        domains._insert(c, "v_dialplans", [d for d in rows.dialplans if d["dialplan_uuid"] in keep])
        domains._insert(c, "v_dialplan_details", [d for d in rows.details if d["dialplan_uuid"] in keep])

    def drift():
        with SystemSession() as s:
            ps = s.execute(select(PhoneSystem)).scalar_one()
            return service.check_drift(s, ps, connect), ps.status
    found, status = drift()
    assert found["standard_changed"] == [] and found["engine_listen_in"] == [] and found["extra"] == [] and status == "ready"
    limit = next(d["dialplan_uuid"] for d in rows.dialplans if d["dialplan_name"] == "call-limit")
    variables = next(d["dialplan_uuid"] for d in rows.dialplans if d["dialplan_name"] == "domain-variables")
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = true where dialplan_uuid = :u"), {"u": limit})
        c.execute(text("update v_dialplan_details set dialplan_detail_data = 'emergency_caller_id_number=5550000000' where dialplan_uuid = :u "
                       "and dialplan_detail_type = 'set' and dialplan_detail_group = (select min(dialplan_detail_group) from v_dialplan_details "
                       "where dialplan_uuid = :u) and dialplan_detail_order = (select min(dialplan_detail_order) from v_dialplan_details "
                       "where dialplan_uuid = :u and dialplan_detail_type = 'set')"), {"u": variables})
        c.execute(text("update v_dialplans set dialplan_xml = replace(dialplan_xml, 'pin_number=', 'pin_number=1') where domain_uuid = :d "
                       "and dialplan_name = 'page'"), {"d": F.D})                     # a PIN is the domain's own: never drift
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_order, dialplan_enabled, "
                       "dialplan_xml) values (:u, null, 'global', 'intercept-ext-polycom', 290, true, '<extension name=\"i\"><condition "
                       "field=\"destination_number\" expression=\"^\\*97(\\d+)$\"><action application=\"lua\" data=\"intercept.lua $1\"/>"
                       "</condition></extension>')"), {"u": F._u(90)})
    found, status = drift()
    assert sorted((x["name"], x["columns"]) for x in found["standard_changed"]) == [("call-limit", ["dialplan_enabled"]),
                                                                                    ("domain-variables", ["details"])]
    assert next(x for x in found["standard_changed"] if x["name"] == "call-limit")["order"] == "25" and status == "changed"
    assert found["engine_listen_in"] == [{"table": "v_dialplans", "uuid": F._u(90), "name": "intercept-ext-polycom", "order": "290"}]


def test_a_readoption_is_refused_while_call_rules_are_in_the_draft_or_still_written_on_the_engine(client, world, instance, eng, monkeypatch):
    """Review finding: readopt reads the engine's current ring times and forwards as the adoption day's, and its document has no rules, so a rule
    in force would become permanent (clearing it could no longer undo it). It is refused, whichever way the rule is held, and nothing changes."""
    import copy
    import uuid
    run_, _enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    draft, adoption = _draft_and_adoption()
    original, user = copy.deepcopy(draft), sorted(draft["users"])[0]

    def put(document):
        with SystemSession() as s:
            ps = s.execute(select(PhoneSystem)).scalar_one()
            ps.draft = document
            s.commit()
    for where in ("organization", "site", "person"):
        ruled = copy.deepcopy(original)
        if where == "organization":
            ruled["call_rules"] = {"ring_seconds": 20}
        elif where == "site":
            ruled["sites"][next(iter(ruled["sites"]))]["call_rules"] = {"ring_seconds": 20}
        else:
            ruled["users"][user]["call_rules"] = {"ring_seconds": 20}
        put(ruled)
        with pytest.raises(SystemExit, match="call rules.*clear the rules and publish.*nothing changed"):
            run_("readopt", world.a)
        assert _draft_and_adoption()[0] == ruled and _draft_and_adoption()[1] == adoption
    put(original)
    with SystemSession() as s:                                          # nothing in the draft, but the engine still holds what a rule wrote
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.add(EngineObject(phone_system_id=ps.id, table_name="v_extensions", object_uuid=uuid.uuid4(), tenant_id=ps.tenant_id, hash="0" * 64,
                           managed={"call_timeout": 20}))
        s.commit()
    with pytest.raises(SystemExit, match="call rules.*nothing changed"):
        run_("readopt", world.a)
    with SystemSession() as s:
        s.execute(EngineObject.__table__.delete().where(EngineObject.hash == "0" * 64))
        s.commit()
    run_("readopt", world.a)                                            # nothing held: as before


def test_the_dry_run_shows_the_put_backs_a_publish_would_write(client, world, instance, eng, monkeypatch):
    """Review finding: the manage dry-run built without the previous record, so a cleared rule's forward columns (which an adopted row does not carry) were
    not in its list, and the publish that followed wrote them."""
    import copy
    with eng.begin() as c:                                              # this fixture's table has only the columns its rows have; a real FusionPBX has these
        for col, kind in (("forward_busy_enabled", "boolean"), ("forward_busy_destination", "text"), ("forward_no_answer_enabled", "boolean"),
                          ("forward_no_answer_destination", "text"), ("forward_user_not_registered_enabled", "boolean"),
                          ("forward_user_not_registered_destination", "text")):
            c.execute(text(f"alter table v_extensions add column if not exists {col} {kind}"))
    run_, _enabled, _agent = _protected_world(client, world, instance, eng, monkeypatch)
    run_("protect-apply", world.a, "--outside-prefix", "9", "Emergency-911")                  # as the other 911 tests: the version that can be published
    assert run_("publish", world.a, "911 with a 9")["state"] == "ready"
    draft, _a = _draft_and_adoption()
    ruled, first, other = copy.deepcopy(draft), *sorted(draft["users"])[:2]
    ruled["users"][first]["call_rules"] = {"no_answer": {"user": other}}
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.draft = ruled
        s.commit()
    made = run_("publish", world.a, "a rule")
    assert made["state"] == "ready", made
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.draft = draft                                                # the rule is cleared in the draft, not yet published
        s.commit()
    preview = run_("protect", world.a, "Outbound NANP")
    assert any("forward_no_answer_enabled" in c for c in preview["changes"]), preview["changes"]
