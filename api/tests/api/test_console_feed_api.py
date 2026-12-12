"""PhotonConsole's connection (app/routes/console.py, app/tokens.py; STEP5-PLAN §3.11, WP10, deploy checkpoint C): the organization's
`vox:read` token, made in Settings, and the feed it reads, driven by the real monitor (the rig of tests/api/test_monitor_collector.py: a
scripted vox-agent, a fake clock and FusionPBX's tables) and read back through the route. Every answer is validated against
contract/console-feed/schema.json and check.py's rules, and mapped by points.py, PhotonConsole's reference mapper. WP10's done-when:
401 for a missing, unknown or revoked token or a removed organization; 403 for a `vox:entry` token here and a `vox:read` token on
PhotonEntry's routes; organization A's token never sees B; consoleTenantId is the organization's id; stale readings give nulls, never false
or 0; 429 past the throttle; the first use each day audited; the engine never read."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import uuid
from datetime import timedelta

import jsonschema
import pytest
from sqlalchemy import select, text, update

from app.db import SystemSession
from app.engine import service
from app.engine.agent import AgentTimeout
from app.models import AuditLog, IntegrationToken, PbxInstance, PhoneSystem, Site, Tenant
from app.monitor import reads, rules
from app.routes import console, platform
from app.throttle import Throttle
from tests.api.conftest import auth
from tests.api.test_monitor_collector import (HTC, at, counted, doc_b, engine_db, epoch, everyone_a, everyone_b, live, office, reg,  # noqa: F401
                                              rig)

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract/console-feed"
FEED = "/integrations/console/v1/phone-systems"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"console_feed_{name}_api", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


points, check = _load("points"), _load("check")
VALIDATOR = jsonschema.Draft202012Validator(json.loads((ROOT / "schema.json").read_text()),
                                            format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    console._cache.clear()
    monkeypatch.setattr(console, "feed_throttle", Throttle(limit=console.PER_MINUTE, window_s=60))


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def make(client, tenant, who="a-admin", path="console-tokens"):
    r = client.post(f"/tenants/{tenant}/integrations/{path}", headers=auth(who), json={})
    assert r.status_code == 201, r.text
    return r.json()


def valid(body):
    errors = ["/" + "/".join(str(p) for p in e.absolute_path) + ": " + e.message for e in VALIDATOR.iter_errors(body)]
    assert errors == [] and check.invariants(body) == [], (errors, check.invariants(body))
    points.check_linked(body, body["organization"]["id"])
    return body


def values(body, **config):
    config = {**config, "trunk_keys": points.trunk_keys_for(body, config)}
    return {r["key"]: r["value"] for r in points.readings_for(body, config)}


def ask(client, token, tz=None):
    console._cache.clear()
    r = client.get(FEED, headers=bearer(token), params={"timezone": tz} if tz else {})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return valid(r.json())


@pytest.fixture()
def wired(office, client, monkeypatch, engine_db):
    """Cedar Works on the monitored engine with its v_extensions and a call record, the route reading the monitor's clock, a token."""
    o = office
    owner, _ = engine_db
    monkeypatch.setattr(reads, "clock", o.clock)
    with owner.begin() as c:
        for ext, on in (("101", True), ("102", True), ("103", True), ("200", True), ("150", True), ("199", False)):
            c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, enabled) values (gen_random_uuid(), :d, :e, :on)"),
                      {"d": str(o.a.domain_uuid), "e": ext, "on": on})
        c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, leg, direction, start_stamp, end_stamp, start_epoch, end_epoch, billsec, "
                       "last_app, last_arg) values (gen_random_uuid(), :d, 'a', 'outbound', :s, :e, :se, :ee, 1215, 'bridge', :arg)"),
                  {"d": str(o.a.domain_uuid), "s": at(-3600), "e": at(-3600 + 1215), "se": epoch(-3600), "ee": epoch(-3600 + 1215),
                   "arg": f"sofia/gateway/{HTC}/14125551234"})
    with SystemSession() as s:          # channels on the `htc` profile are HTC's (decision 11: vox-agent 0.3.0's profile on each channel)
        s.execute(update(PbxInstance).where(PbxInstance.id == o.i1.id).values(monitor={"pinging_profiles": ["internal"],
                                                                                          "trunk_profiles": {"htc": "htc"}}))
        s.commit()
    o.client = client
    o.token = make(client, o.world.a)["token"]
    return o


# ---- the token ----

def test_admins_make_list_and_revoke_console_tokens_shown_once(client, world):
    for who in ("a-user", "b-owner", "stranger", "a-admin-s1"):
        assert client.post(f"/tenants/{world.a}/integrations/console-tokens", headers=auth(who), json={}).status_code in (403, 404), who
    t = make(client, world.a)
    assert t["token"].startswith("pvx_console_") and len(t["token"]) > 40 and t["hint"] == t["token"][-4:]
    assert (t["scope"], t["label"]) == ("vox:read", "PhotonConsole")
    listed = client.get(f"/tenants/{world.a}/integrations/console-tokens", headers=auth("a-owner")).json()
    assert [x["id"] for x in listed] == [t["id"]] and "token" not in listed[0]
    with SystemSession() as s:
        assert s.get(IntegrationToken, uuid.UUID(t["id"])).token_hash != t["token"]
    # Each product's tokens are its own: PhotonEntry's list and revoke never reach this one, and the other way round.
    entry = make(client, world.a, path="entry-tokens")
    assert [x["id"] for x in client.get(f"/tenants/{world.a}/integrations/entry-tokens", headers=auth("a-admin")).json()] == [entry["id"]]
    assert client.delete(f"/tenants/{world.a}/integrations/entry-tokens/{t['id']}", headers=auth("a-admin")).status_code == 404
    assert client.delete(f"/tenants/{world.a}/integrations/console-tokens/{entry['id']}", headers=auth("a-admin")).status_code == 404
    assert client.get(f"/tenants/{world.b}/integrations/console-tokens", headers=auth("b-owner")).json() == []
    assert client.delete(f"/tenants/{world.b}/integrations/console-tokens/{t['id']}", headers=auth("b-owner")).status_code == 404
    named = client.post(f"/tenants/{world.a}/integrations/console-tokens", headers=auth("a-admin"), json={"label": "Console (HQ)"}).json()
    assert named["label"] == "Console (HQ)"
    assert client.post(f"/tenants/{world.a}/integrations/console-tokens", headers=auth("a-admin"), json={"label": "<b>"}).status_code == 422
    assert client.get(FEED, headers=bearer(t["token"])).status_code == 200
    r = client.delete(f"/tenants/{world.a}/integrations/console-tokens/{t['id']}", headers=auth("a-admin"))
    assert r.status_code == 200 and r.json()["revoked_at"]
    assert client.delete(f"/tenants/{world.a}/integrations/console-tokens/{t['id']}", headers=auth("a-admin")).json()["revoked_at"] == r.json()["revoked_at"]
    assert client.get(FEED, headers=bearer(t["token"])).status_code == 401
    with SystemSession() as s:
        rows = s.execute(select(AuditLog).where(AuditLog.action.like("integration.%"), AuditLog.target_id == t["id"]).order_by(AuditLog.id)).scalars().all()
    assert [(a.action, a.detail.get("scope")) for a in rows] == [("integration.token_made", "vox:read"), ("integration.token_used", None),
                                                                 ("integration.token_revoked", None)]


def test_a_token_opens_only_its_own_products_routes(client, world):
    for h in ({}, {"Authorization": "Basic x"}, {"Authorization": "Bearer "}, bearer("pvx_console_nope")):
        r = client.get(FEED, headers=h)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert client.get(FEED, headers=auth("a-owner")).status_code == 401           # a person's sign-in is not a token
    entry, read = make(client, world.a, path="entry-tokens")["token"], make(client, world.a)["token"]
    r = client.get(FEED, headers=bearer(entry))
    assert r.status_code == 403 and r.json()["detail"] == "This token is not for PhotonConsole"
    for path in ("/integrations/entry/v1/door-stations", "/integrations/entry/v1/door-calls?station=front&at=2026-12-14T15:00:00Z"):
        r = client.get(path, headers=bearer(read))
        assert r.status_code == 403 and r.json()["detail"] == "This token is not for PhotonEntry", path
    assert client.get(FEED, headers=bearer(read)).status_code == 200


def test_an_organization_the_directory_removed_reads_nothing(client, world):
    token = make(client, world.a)["token"]
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(status="removed"))
        s.commit()
    assert client.get(FEED, headers=bearer(token)).status_code == 401


def test_a_tokens_first_use_each_day_is_audited(client, world):
    t = make(client, world.a)
    for _ in range(3):
        assert client.get(FEED, headers=bearer(t["token"])).status_code == 200
    with SystemSession() as s:
        used = s.execute(select(AuditLog).where(AuditLog.action == "integration.token_used")).scalars().all()
        assert [(u.actor_label, u.actor_source, str(u.tenant_id)) for u in used] == [(f"PhotonConsole token …{t['hint']}", "token", world.a)]
        row = s.get(IntegrationToken, uuid.UUID(t["id"]))
        row.last_used_at = row.last_used_at - timedelta(days=1)
        s.commit()
    client.get(FEED, headers=bearer(t["token"]))
    with SystemSession() as s:
        assert len(s.execute(select(AuditLog).where(AuditLog.action == "integration.token_used")).scalars().all()) == 2


def test_past_the_throttle_a_token_waits_and_another_does_not(client, world, monkeypatch):
    monkeypatch.setattr(console, "feed_throttle", Throttle(limit=2, window_s=60))
    one, two = make(client, world.a)["token"], make(client, world.a)["token"]
    codes = [client.get(FEED, headers=bearer(one)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]          # the cached answer counts too: the limit is the token's
    r = client.get(FEED, headers=bearer(one))
    assert r.status_code == 429 and r.headers["retry-after"] == "30" and r.headers["cache-control"] == "no-store"
    assert client.get(FEED, headers=bearer(two)).status_code == 200
    assert console.PER_MINUTE == 30 and console.CACHE_S == 15


# ---- the feed ----

def test_the_feed_through_the_real_monitor_validates_and_keeps_photonconsoles_keys(wired):
    o = wired
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})), reg("102", ua="Zoiper rv2.10.20.3"),
                                                 channels=[{"call": "c1", "uuid": "u1", "profile": "htc", "gateway": False},
                                                           {"call": "c1", "uuid": "u2", "profile": "internal", "gateway": False}])
    o.run(0, 45, script)
    body = ask(o.client, o.token)
    assert body["organization"] == {"id": o.world.a, "name": "Cedar Works", "consoleTenantId": o.world.a}
    assert body["generatedAt"] == "2026-12-14T15:00:45Z" and body["sources"] == {
        "engine": {"state": "ok", "collectedAt": "2026-12-14T15:00:45Z"}, "usage": {"state": "ok", "collectedAt": "2026-12-14T15:00:00Z"},
        "gdms": {"state": "not_connected", "collectedAt": None}}
    [ps] = body["phoneSystems"]
    assert (ps["id"], ps["name"], ps["status"]) == (str(o.a.id), "Cedar Works", "ready")
    assert ps["windows"] == {"timezone": "America/New_York", "dayStart": "2026-12-14T05:00:00Z", "monthStart": "2026-12-01T05:00:00Z"}
    assert ps["totals"] == {"cdrCount7d": 1, "enabledExtensions": 5, "totalExtensions": 6, "registeredExtensions": 5, "activeCalls": 1,
                            "concurrentCallsPeakMonth": 1}
    rows = {x["extension"]: (x["kind"], x["enabled"], x["registered"], x["registrations"], x["verdict"]) for x in ps["extensions"]}
    assert rows == {
        "101": ("user", True, True, {"fixed": 1, "soft": 0, "app": 0}, "working"),
        "102": ("user", True, True, {"fixed": 1, "soft": 1, "app": 0}, "working"),
        "103": ("user", True, True, {"fixed": 1, "soft": 0, "app": 0}, "working"),
        "150": ("door", True, True, {"fixed": 1, "soft": 0, "app": 0}, "working"),
        "199": ("other", False, False, {"fixed": 0, "soft": 0, "app": 0}, None),
        "200": ("user", True, True, {"fixed": 1, "soft": 0, "app": 0}, "working")}
    [door] = ps["phones"]
    assert (door["id"], door["kind"], door["name"], door["siteId"], door["extension"], door["registered"], door["online"]) == (
        uuid.UUID(rules.endpoint_id(str(o.a.id), "door", "gate")).hex, "door", "Side gate", o.world.a2, "150", True, None)
    assert ps["trunks"] == [{"id": "htc", "engineGatewayId": HTC, "name": "PhotonVox Trunking", "minutesToday": 20.2, "minutesMonth": 20.2,
                             "minutesMonthInbound": 0.0, "minutesMonthOutbound": 20.2, "inboundAttribution": "dialed_number_carrier",
                             "channelsInUse": 1, "channelsPeakMonth": 1}]
    assert sorted((s["name"], s["phonesTotal"], s["phonesOffline"], s["outage"]) for s in ps["sites"]) == [("Annex", 2, 0, False),
                                                                                                          ("Main office", 3, 0, False)]
    assert ps["problems"] == []
    v = values(body)
    assert {k for k in v if k.startswith("ext_")} == {"ext_101_registered", "ext_102_registered", "ext_103_registered", "ext_150_registered",
                                                     "ext_200_registered"}, "legacy: only an extension with a registration, as today"
    assert (v["registered_extension_count"], v["enabled_extension_count"], v["total_extension_count"], v["cdr_count_7d"]) == (5.0, 5.0, 6.0, 1.0)
    assert (v["trunk_sip_minutes_month"], v["trunk_sip_channels_in_use"], v["active_call_count"]) == (20.2, 1.0, 1.0)
    assert v[f"phone_{door['id']}_registered"] is True and f"phone_{door['id']}_online" not in v
    assert "ext_199_registered" not in values(body, ext_mode="new"), "not monitored and nothing registered: unwritten in both modes"

    # The pastor's phone is pulled: its extension reads false at once, its problem follows, and the counts agree.
    o.run(60, 75, script)
    body = ask(o.client, o.token)
    [ps] = body["phoneSystems"]
    pastor = next(x for x in ps["extensions"] if x["extension"] == "101")
    assert (pastor["registered"], pastor["registrations"], pastor["verdict"], pastor["since"]) == (False, {"fixed": 0, "soft": 0, "app": 0},
                                                                                                    "offline", "2026-12-14T15:01:00Z")
    assert [(p["code"], p["severity"], p["siteId"], p["since"]) for p in ps["problems"]] == [("phone_offline", "warning", o.world.a1,
                                                                                             "2026-12-14T15:01:00Z")]
    main = next(s for s in ps["sites"] if s["id"] == o.world.a1)
    assert (main["phonesOffline"], main["outage"]) == (1, False)
    v = values(body, proposed_points=True)
    assert "ext_101_registered" not in v and v["registered_extension_count"] == 4.0, "legacy: an extension with no registration is unwritten"
    assert values(body, ext_mode="new")["ext_101_registered"] is False, "new mode: false for a monitored extension with none"
    assert (v["alert_count"], v["alert_worst"], v[f"site_{o.world.a1.replace('-', '')}_phones_offline"]) == (1.0, "warning", 1.0)


def test_a_site_outage_is_one_problem_and_the_site_says_so(wired):
    o = wired
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if s >= 60 else everyone_a()))
    o.run(0, 120, script)
    [ps] = ask(o.client, o.token)["phoneSystems"]
    main = next(s for s in ps["sites"] if s["id"] == o.world.a1)
    assert (main["phonesTotal"], main["phonesOffline"], main["outage"]) == (3, 3, True)
    assert [p["code"] for p in ps["problems"]] == ["site_offline"]
    assert {x["verdict"] for x in ps["extensions"] if x["extension"] in ("101", "102", "103")} == {"site_offline"}


def test_stale_readings_give_nulls_never_false_or_zero(wired):
    o = wired
    o.run(0, 45)
    o.clock.t = at(45 + 61)                 # the monitor stopped: nothing read for 61 s
    body = ask(o.client, o.token)
    assert body["sources"]["engine"] == {"state": "stale", "collectedAt": "2026-12-14T15:00:45Z"}
    [ps] = body["phoneSystems"]
    assert {(x["registered"], x["registrations"]) for x in ps["extensions"]} == {(None, None)}
    assert {x["verdict"] for x in ps["extensions"] if x["kind"] != "other"} == {"unknown"}
    assert (ps["totals"]["registeredExtensions"], ps["totals"]["activeCalls"]) == (None, None)
    assert {(s["phonesOffline"], s["outage"]) for s in ps["sites"]} == {(None, None)} and ps["phones"][0]["registered"] is None
    assert not [k for k in values(body, ext_mode="new", proposed_points=True) if k.startswith(("ext_", "phone_", "site_", "alert_"))]
    assert "cdr_count_7d" in values(body), "the usage figures are still fresh"
    o.clock.t = at(601)
    body = ask(o.client, o.token)
    assert body["sources"]["usage"] == {"state": "stale", "collectedAt": "2026-12-14T15:00:00Z"}
    assert values(body, ext_mode="new", proposed_points=True) == {}


def test_a_silent_agent_reads_unavailable_and_the_customer_is_not_told_their_phones_are_down(wired):
    o = wired
    o.run(0, 45)
    o.i1.fake.answer = AgentTimeout("vox-agent /v1/status: no answer within 10 s")
    o.i1.fake.lives["cedar.vox.test"] = AgentTimeout("vox-agent /v1/live: no answer within 10 s")
    o.run(60, 240)
    body = ask(o.client, o.token)
    assert body["sources"]["engine"] == {"state": "unavailable", "collectedAt": "2026-12-14T15:00:45Z"}
    [ps] = body["phoneSystems"]
    assert ps["problems"] == [] and {x["verdict"] for x in ps["extensions"] if x["kind"] != "other"} == {"unknown"}
    assert not [k for k in values(body, ext_mode="new") if k.startswith(("ext_", "phone_"))]


def test_organization_a_token_never_sees_b(wired):
    o = wired
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    o.i1.fake.lives["birch.vox.test"] = live(*everyone_b())
    o.run(0, 45)
    a_body = ask(o.client, o.token)
    b_body = ask(o.client, make(o.client, o.world.b, who="b-owner")["token"])
    assert (a_body["organization"]["id"], a_body["phoneSystems"][0]["id"]) == (o.world.a, str(o.a.id))
    assert (b_body["organization"]["consoleTenantId"], b_body["phoneSystems"][0]["id"]) == (o.world.b, str(b.id))
    assert {x["extension"] for x in b_body["phoneSystems"][0]["extensions"]} == {"301", "302"}
    assert {x["extension"] for x in a_body["phoneSystems"][0]["extensions"]}.isdisjoint({"301", "302"})
    assert o.world.b not in json.dumps(a_body) and o.world.a not in json.dumps(b_body)


def test_the_timezone_is_one_of_the_organizations_sites_and_sets_the_windows(wired):
    o = wired
    with SystemSession() as s:
        s.execute(update(Site).where(Site.id == uuid.UUID(o.world.a2)).values(timezone="America/Chicago"))
        s.commit()
    o.run(0, 15)
    main = ask(o.client, o.token)["phoneSystems"][0]["windows"]
    assert main == {"timezone": "America/New_York", "dayStart": "2026-12-14T05:00:00Z", "monthStart": "2026-12-01T05:00:00Z"}
    chicago = ask(o.client, o.token, "America/Chicago")["phoneSystems"][0]["windows"]
    assert chicago == {"timezone": "America/Chicago", "dayStart": "2026-12-14T06:00:00Z", "monthStart": "2026-12-01T06:00:00Z"}
    for tz in ("Europe/Paris", "Mars/Olympus", "not a zone"):
        r = o.client.get(FEED, headers=bearer(o.token), params={"timezone": tz})
        assert r.status_code == 400 and r.headers["cache-control"] == "no-store", tz
        assert "America/Chicago, America/New_York" in r.json()["detail"]
    # The main site is where most of the published document's phones are (the main office: 101-103), whatever order the two random
    # site ids sort in (the document comes back from JSONB with its sites by id): its timezone moves, the default follows it.
    with SystemSession() as s:
        s.execute(update(Site).where(Site.id == uuid.UUID(o.world.a1)).values(timezone="America/Chicago"))
        s.execute(update(Site).where(Site.id == uuid.UUID(o.world.a2)).values(timezone="America/New_York"))
        s.commit()
    assert ask(o.client, o.token)["phoneSystems"][0]["windows"]["timezone"] == "America/Chicago"


def test_an_answer_is_cached_fifteen_seconds_per_organization_and_timezone(wired):
    o = wired
    o.run(0, 15)
    first = o.client.get(FEED, headers=bearer(o.token)).json()
    o.run(30, 30)
    assert o.client.get(FEED, headers=bearer(o.token)).json() == first          # within 15 s: the same answer
    console._cache[(uuid.uuid4(), "")] = (0.0, {})                              # an old answer of another organization is dropped
    console._cache.pop((uuid.UUID(o.world.a), ""))
    later = o.client.get(FEED, headers=bearer(o.token)).json()
    assert later["generatedAt"] == "2026-12-14T15:00:30Z" and len(console._cache) == 1


def test_the_feed_never_reads_the_engine(wired, monkeypatch):
    o = wired
    o.run(0, 45)

    def refuse(*_a, **_k):
        raise AssertionError("the feed read the engine")
    monkeypatch.setattr(service, "connect", refuse)
    monkeypatch.setattr(service, "connect_monitor", refuse)
    o.client.app.dependency_overrides[platform.get_connect] = lambda: refuse
    assert ask(o.client, o.token)["sources"]["engine"]["state"] == "ok"


def test_before_publishing_and_without_a_phone_system(client, world, rig, monkeypatch):
    monkeypatch.setattr(reads, "clock", rig.clock)
    token = make(client, world.a)["token"]
    body = ask(client, token)
    assert body["phoneSystems"] == [] and body["sources"]["engine"] == {"state": "unavailable", "collectedAt": None}
    i = rig.instance("engine-1")
    with SystemSession() as s:
        s.add(PhoneSystem(id=uuid.uuid4(), tenant_id=uuid.UUID(world.a), instance_id=i.id, domain_name="cedar.vox.test", domain_uuid=uuid.uuid4(),
                          draft={}, status="new"))
        # Sites the feed cannot name a timezone for: removed, not IANA's shape, unknown to the zone database
        s.execute(update(Site).where(Site.id == uuid.UUID(world.a1)).values(timezone="EST5EDT"))
        s.execute(update(Site).where(Site.id == uuid.UUID(world.a2)).values(status="removed"))
        s.commit()
    [ps] = ask(client, token)["phoneSystems"]
    assert (ps["status"], ps["extensions"], ps["phones"], ps["sites"], ps["windows"]["timezone"]) == ("new", [], [], [], "UTC")
    assert [(t["id"], t["minutesMonth"]) for t in ps["trunks"]] == [("htc", None)]
    with SystemSession() as s:
        s.execute(update(Site).where(Site.id == uuid.UUID(world.a1)).values(timezone="Mars/Olympus"))
        s.commit()
    assert ask(client, token)["phoneSystems"][0]["windows"]["timezone"] == "UTC"
    assert client.get(FEED, headers=bearer(token), params={"timezone": "America/New_York"}).json()["detail"].endswith("(it has none)")
