"""The operator's carrier commands (app/manage.py → app/carrier/operate.py; docs/TELNYX.md) on the database, against the fake Telnyx: the key read from
standard input and proved first, kept sealed and never printed, the numbers adopted without an order, an engine's own gateway recorded, and one
organization's phone system switched to the carrier's routes (and back)."""
import io
import json
import uuid

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession
from app.models import AuditLog, CarrierConnection, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemCarrier, Tenant
from tests.api import fpbx
from tests.api.test_phone_system import agent, built, connect, eng, ps_row  # noqa: F401 - fixtures
from tests.fake_telnyx import CONNECTION_ID, DEFAULT_KEY, PROFILE_ID, FakeTelnyx

LIVE_A = "5b318105-de9f-4019-ad2b-0a7112228d46"
TELNYX_GATEWAY = "30b9acea-fc2f-5621-bef1-a22cd9b70c0a"          # uuid5(live-a's id, "gateway:telnyx"): what engine/live/telnyx-gateway.sh makes


def run(*argv, stdin="", tfake=None, connect=None):
    out = io.StringIO()
    kw = {"telnyx_client": tfake.factory()} if tfake is not None else {}
    rc = manage.main(list(argv), io.StringIO(stdin), out, **({"connect": connect} if connect else {}), **kw)
    text_ = out.getvalue().strip()
    return rc, (json.loads(text_) if text_.startswith(("{", "[")) else text_)


def refused(*argv, stdin="", tfake=None, connect=None):
    with pytest.raises(SystemExit) as e:
        run(*argv, stdin=stdin, tfake=tfake, connect=connect)
    return str(e.value)


def connection():
    with SystemSession() as s:
        return s.execute(select(CarrierConnection)).scalar_one_or_none()


def audits(*actions):
    with SystemSession() as s:
        return [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if a.action in actions]


@pytest.fixture()
def tfake():
    return FakeTelnyx()


# ---- carrier-set ----

def test_the_key_is_proved_then_sealed_and_never_printed(tfake):
    rc, out = run("carrier-set", "telnyx", "--engine", "192.234.34.66:5080", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert rc == 0 and out == {"provider": "telnyx", "connection_id": CONNECTION_ID, "profile_id": PROFILE_ID, "balance": "50.00", "currency": "USD"}
    c = connection()
    assert crypto.unseal(c.api_key_sealed) == DEFAULT_KEY and DEFAULT_KEY not in c.api_key_sealed
    assert (c.gateway_key, c.connection_name, c.profile_name, c.engine_address, c.engine_port) == ("telnyx", "photonvox-live-a", "photonvox-live-a", "192.234.34.66", 5080)
    assert c.last_balance["balance"] == "50.00" and c.last_ok_at is not None and c.last_error == ""
    got = audits("carrier.connected")
    assert len(got) == 1 and got[0].detail == {"provider": "telnyx", "connection_id": CONNECTION_ID, "profile_id": PROFILE_ID} and got[0].actor_label == "operator (app.manage)"
    assert DEFAULT_KEY not in json.dumps([a.detail for a in audits("carrier.connected")]) and all(c_["method"] == "GET" for c_ in tfake.calls)


def test_a_new_key_is_a_rotation_of_the_same_row(tfake):
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    tfake.key = "KEY_the_new_key_0123456789abcdef"
    rc, _out = run("carrier-set", "telnyx", "--connection", "photonvox-live-a", stdin=tfake.key + "\n", tfake=tfake)
    assert rc == 0
    with SystemSession() as s:
        rows = s.execute(select(CarrierConnection)).scalars().all()
    assert len(rows) == 1 and crypto.unseal(rows[0].api_key_sealed) == tfake.key and len(audits("carrier.connected")) == 2


@pytest.mark.parametrize("stdin,words", [("\n", "starts with KEY"), ("hunter2\n", "starts with KEY"), ("KEY123\n", "starts with KEY"),
                                         ("KEY" + "a b" * 10 + "\n", "starts with KEY")])
def test_a_key_of_the_wrong_shape_is_refused_before_anything_is_asked(tfake, stdin, words):
    assert words in refused("carrier-set", "telnyx", stdin=stdin, tfake=tfake) and tfake.calls == [] and connection() is None


def test_a_key_telnyx_refuses_keeps_nothing(tfake):
    tfake.key = "KEY_what_telnyx_accepts_0123456789"
    msg = refused("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert msg == "Telnyx refused PhotonVox's key. Photon has been told. Nothing was kept." and connection() is None and DEFAULT_KEY not in msg


def test_telnyx_not_answering_keeps_nothing(tfake):
    for _ in range(3):
        tfake.fail_next("GET /balance", status=500)
    assert "Nothing was kept" in refused("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake) and connection() is None


def test_a_missing_connection_or_profile_keeps_nothing_and_points_to_the_setup_script(tfake):
    tfake.connections = []
    assert "run engine/telnyx/telnyx_setup.py apply first; nothing was kept" in refused("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert "no connection" in refused("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    fake2 = FakeTelnyx()
    fake2.profiles = []
    assert "no outbound profile" in refused("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=fake2)
    assert refused("carrier-set", "telnyx", "--connection", "nope", stdin=DEFAULT_KEY + "\n", tfake=FakeTelnyx()).startswith("Telnyx has no connection")
    assert connection() is None


@pytest.mark.parametrize("args", [["--engine", "192.234.34.66"], ["--engine", "host:5080"], ["--engine", "1.2.3.4:99999"], ["--other", "x"], ["--engine"]])
def test_the_options_are_checked(tfake, args):
    refused("carrier-set", "telnyx", *args, stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert connection() is None


# ---- carrier-show and carrier-clear ----

def test_carrier_show_has_no_secret_and_makes_no_call(tfake):
    assert run("carrier-show")[1]["connected"] is False
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    calls = len(tfake.calls)
    rc, out = run("carrier-show", "telnyx")
    assert rc == 0 and out["connected"] and out["connection_id"] == CONNECTION_ID and len(tfake.calls) == calls and DEFAULT_KEY not in json.dumps(out)
    assert "api_key" not in json.dumps(out)


def test_clearing_the_connection_needs_yes_and_no_number_or_phone_system_still_using_it(tfake, world):
    assert refused("carrier-clear", "telnyx", "--yes") == "Telnyx is not connected"
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert run("carrier-clear", "telnyx")[0] == 2 and connection() is not None                      # no --yes: usage
    with SystemSession() as s:
        s.add(HeldNumber(number="+17243504845", carrier="telnyx"))
        s.commit()
    assert "release the numbers" in refused("carrier-clear", "telnyx", "--yes")
    with SystemSession() as s:
        s.delete(s.get(HeldNumber, "+17243504845"))
        s.add(PhoneSystemCarrier(tenant_id=uuid.UUID(world.a), provider="telnyx", routing={}, emergency_gateway="telnyx"))
        s.commit()
    assert "release the numbers" in refused("carrier-clear", "telnyx", "--yes")
    with SystemSession() as s:
        s.query(PhoneSystemCarrier).delete()
        s.commit()
    assert run("carrier-clear", "telnyx", "--yes")[1] == {"provider": "telnyx", "connected": False} and connection() is None
    assert len(audits("carrier.cleared")) == 1


# ---- carrier-number-adopt ----

def test_a_number_the_account_has_becomes_stock_without_an_order(tfake):
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    tfake.put_number("+17243504845")
    rc, out = run("carrier-number-adopt", "telnyx", "+17243504845", tfake=tfake)
    assert rc == 0 and out == {"number": "+17243504845", "state": "active", "provider_ref_set": True, "adopted": True}
    with SystemSession() as s:
        n = s.get(HeldNumber, "+17243504845")
    assert (n.carrier, n.state, n.tenant_id, n.provider_ref) == ("telnyx", "active", None, tfake.numbers["+17243504845"]["id"])
    assert tfake.writes == [] and audits("number.ordered")[0].detail == {"provider": "telnyx", "adopted": True}
    assert refused("carrier-number-adopt", "telnyx", "+17243504845", tfake=tfake) == "Photon already holds this number"


def test_a_number_not_on_the_account_or_on_another_connection_is_refused(tfake):
    assert "not connected" in refused("carrier-number-adopt", "telnyx", "+17243504845", tfake=tfake)
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert "not on Photon's Telnyx account" in refused("carrier-number-adopt", "telnyx", "+17243504845", tfake=tfake)
    tfake.put_number("+17243504846", "1111")
    assert "another Telnyx connection" in refused("carrier-number-adopt", "telnyx", "+17243504846", tfake=tfake)
    assert refused("carrier-number-adopt", "telnyx", "7243504845", tfake=tfake) == "a North American number in +1 form"
    for _ in range(3):
        tfake.fail_next("GET /phone_numbers", status=500)
    assert "not answering" in refused("carrier-number-adopt", "telnyx", "+17243504847", tfake=tfake)
    with SystemSession() as s:
        assert s.execute(select(HeldNumber)).first() is None and tfake.writes == []


# ---- set-own-gateway ----

@pytest.fixture()
def live_a():
    with SystemSession() as s:
        s.add(PbxInstance(id=uuid.UUID(LIVE_A), name="live-a", hostname="h", database_url_sealed=crypto.seal("postgresql+psycopg://x"),
                          own_gateways={"htc": "0b5e8c1a-0000-4000-8000-0000000000a1"}, routing={"national": ["htc"]}, emergency_upstream="htc"))
        s.commit()


@pytest.fixture()
def engine():
    e = fpbx.create()
    yield e
    fpbx.drop(e)


def with_gateway(engine, enabled=True, gid=TELNYX_GATEWAY):
    with engine.begin() as c:
        c.execute(text("insert into v_gateways (gateway_uuid, domain_uuid, gateway, enabled) values (:g, null, 'telnyx', :e)"), {"g": gid, "e": enabled})


def own(name="live-a"):
    with SystemSession() as s:
        return s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one().own_gateways


def test_the_default_gateway_id_is_the_one_the_live_script_makes_and_the_engine_is_read_to_prove_it(live_a, engine):
    with_gateway(engine)
    rc, out = run("set-own-gateway", "live-a", "telnyx", connect=lambda i: (engine, None))
    assert rc == 0 and out["own_gateways"]["telnyx"] == TELNYX_GATEWAY and out["changed"] is True and own()["telnyx"] == TELNYX_GATEWAY
    assert own()["htc"] == "0b5e8c1a-0000-4000-8000-0000000000a1"
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        assert (i.routing, i.emergency_upstream) == ({"national": ["htc"]}, "htc")                    # live-a keeps HTC for everything else
    assert audits("instance.own_gateway_set")[0].detail == {"instance": "live-a", "key": "telnyx", "gateway": TELNYX_GATEWAY}
    again = run("set-own-gateway", "live-a", "telnyx", connect=lambda i: (engine, None))[1]
    assert again["changed"] is False and len(audits("instance.own_gateway_set")) == 1


def test_the_engine_must_have_the_gateway_enabled_unless_the_check_is_waived(live_a, engine):
    c = lambda i: (engine, None)  # noqa: E731
    assert "no enabled gateway" in refused("set-own-gateway", "live-a", "telnyx", connect=c) and "telnyx" not in own()
    with_gateway(engine, enabled=False)
    assert "no enabled gateway" in refused("set-own-gateway", "live-a", "telnyx", connect=c)
    assert run("set-own-gateway", "live-a", "telnyx", "--skip-engine-check", connect=c)[0] == 0 and own()["telnyx"] == TELNYX_GATEWAY


def test_an_explicit_id_is_used_and_a_conflicting_one_refused(live_a, engine):
    gid = str(uuid.uuid4())
    with_gateway(engine, gid=gid)
    assert run("set-own-gateway", "live-a", "telnyx", gid, connect=lambda i: (engine, None))[1]["own_gateways"]["telnyx"] == gid
    assert "already maps to another gateway id" in refused("set-own-gateway", "live-a", "telnyx", "--skip-engine-check")
    assert "UUID" in refused("set-own-gateway", "live-a", "other", "nope", "--skip-engine-check")


@pytest.mark.parametrize("args,words", [
    (["live-a", "htc", "--skip-engine-check"], "never changed here"), (["live-a", "Bad_Key", "--skip-engine-check"], "never changed here"),
    (["nobody", "telnyx", "--skip-engine-check"], "no instance named"), (["live-a", "telnyx", "a", "b"], "set-own-gateway <instance>"),
    (["live-a", "telnyx", "--other"], "set-own-gateway <instance>"), (["live-a", "telnyx", "--remove", "--skip-engine-check"], "set-own-gateway <instance>"),
    (["live-a", "telnyx", "--remove", "x"], "set-own-gateway <instance>"), (["live-a", "telnyx", "--remove"], "has no own gateway")])
def test_set_own_gateway_refuses_what_it_should(live_a, args, words):
    assert words in refused("set-own-gateway", *args)


def test_an_own_gateway_is_removed_only_when_nothing_names_it(live_a, world):
    run("set-own-gateway", "live-a", "telnyx", "--skip-engine-check")
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.routing = {"national": ["htc"], "service": ["telnyx"]}
        s.commit()
    assert "still named" in refused("set-own-gateway", "live-a", "telnyx", "--remove")
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.routing, i.emergency_upstream = {"national": ["htc"]}, "telnyx"
        s.commit()
    assert "still named" in refused("set-own-gateway", "live-a", "telnyx", "--remove")
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.emergency_upstream = "htc"
        s.add(PhoneSystemCarrier(tenant_id=uuid.UUID(world.a), provider="telnyx", routing={"national": ["telnyx"]},
                                 emergency_gateway="telnyx"))
        s.commit()
    assert "still named" in refused("set-own-gateway", "live-a", "telnyx", "--remove")
    with SystemSession() as s:
        s.query(PhoneSystemCarrier).delete()
        s.commit()
    rc, out = run("set-own-gateway", "live-a", "telnyx", "--remove")
    assert rc == 0 and "telnyx" not in out["own_gateways"] and "telnyx" not in own() and len(audits("instance.own_gateway_removed")) == 1


# ---- set-routing ----

@pytest.fixture()
def telnyx_ready(tfake, built):
    """Cedar Works' phone system on colo-a (which has its own htc upstream), Telnyx connected, and the engine's own telnyx gateway recorded."""
    run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    assert run("set-own-gateway", "colo-a", "telnyx", "--skip-engine-check")[0] == 0
    return built


def routing(world):
    with SystemSession() as s:
        return s.get(PhoneSystemCarrier, ps_row(world).tenant_id)


def test_set_routing_writes_the_override_and_says_what_still_stops_a_publish(world, telnyx_ready):
    rc, out = run("set-routing", world.a, "telnyx", "--dry-run")
    assert rc == 0 and out["set"] is False and out["dry_run"] is True and out["publishable"] is False and routing(world) is None
    codes = {p["code"] for p in out["problems"]}
    assert {"caller_id_not_carrier", "e911_not_registered", "carrier_international"} >= codes and "caller_id_not_carrier" in codes      # the draft's 911 numbers are Hickory's: not the carrier's at all, before any registration is looked at
    rc, out = run("set-routing", world.a, "telnyx")
    assert rc == 0 and out["set"] is True and out["publishable"] is False and "manage publish" in out["next"] and out["problems"]
    r = routing(world)
    assert r.routing == {"national": ["telnyx"], "toll_free": ["telnyx"], "service": ["telnyx"]} and r.emergency_gateway == "telnyx" and r.set_by_label == "operator (app.manage)"
    assert audits("phone_system.carrier_set")[0].detail == {"provider": "telnyx", "routing": r.routing}
    assert run("set-routing", world.a, "telnyx")[1]["set"] is True and len(audits("phone_system.carrier_set")) == 2      # again: the same row
    with SystemSession() as s:
        assert len(s.execute(select(PhoneSystemCarrier)).scalars().all()) == 1
    show = run("show-routing", world.a)[1]
    assert show["override"]["provider"] == "telnyx" and show["instance_default"] == {"routing": {"national": ["htc"]}, "emergency_upstream": "htc"}
    assert show["problems"] == out["problems"]
    rc, out = run("set-routing", world.a, "clear")
    assert rc == 0 and out["cleared"] is True and routing(world) is None and len(audits("phone_system.carrier_cleared")) == 1
    assert run("show-routing", world.a)[1]["override"] is None
    assert "no carrier override" in refused("set-routing", world.a, "clear")


def test_the_draft_that_a_carrier_would_publish_has_no_problem_once_every_number_is_the_carriers_and_registered(world, telnyx_ready, tfake, client):
    from app.carrier.e911 import address_hash
    from app.models import EmergencyLocation
    with SystemSession() as s:
        loc = s.execute(select(EmergencyLocation)).scalar_one()
        for number in ("+17245550100", "+17245550111"):
            n = s.get(HeldNumber, number)
            n.carrier, n.provider_ref, n.e911_status, n.e911_address_ref, n.e911_address_hash, n.e911_location_id = "telnyx", "1", "registered", "a1", address_hash(loc.address), loc.id
        s.commit()
    rc, out = run("set-routing", world.a, "telnyx")
    assert out["publishable"] is True and out["problems"] == []


@pytest.mark.parametrize("which,words", [("adopted", "taken over in place"), ("demo", "demo organization is never"), ("simulated", "simulated engine"),
                                         ("nogateway", "has no gateway 'telnyx'"), ("noconnection", "not connected")])
def test_set_routing_refuses_what_it_must(world, built, tfake, which, words):
    if which != "noconnection":
        run("carrier-set", "telnyx", stdin=DEFAULT_KEY + "\n", tfake=tfake)
    if which != "nogateway":
        run("set-own-gateway", "colo-a", "telnyx", "--skip-engine-check")
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        if which == "adopted":
            ps.adoption = {"objects": {}}
        if which == "demo":
            s.get(Tenant, ps.tenant_id).demo = True
        if which == "simulated":
            s.get(PbxInstance, ps.instance_id).simulated = True
        s.commit()
    assert words in refused("set-routing", world.a, "telnyx")
    assert routing(world) is None


def test_set_routing_waits_for_a_version_in_flight_and_needs_a_phone_system(world, telnyx_ready):
    from app.engine import service as engine_service
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        engine_service.queue(s, ps, ps.draft, None, "x", "n")
        s.commit()
    assert "still queued" in refused("set-routing", world.a, "telnyx")
    assert "no phone system" in refused("set-routing", str(uuid.uuid4()), "telnyx")


def test_an_invalid_draft_is_reported_not_crashed_on(world, telnyx_ready):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.draft = {"users": {"x": {"name": "X"}}}
        s.commit()
    rc, out = run("set-routing", world.a, "telnyx")
    assert rc == 0 and out["problems"][0]["code"] == "invalid_document"


def test_the_usage_is_shown_for_what_is_not_a_command(tfake):
    assert run("set-routing", "x")[0] == 2 and run("carrier-set", "other")[0] == 2 and run("show-routing")[0] == 2
