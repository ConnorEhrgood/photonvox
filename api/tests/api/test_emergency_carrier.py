"""Numbers' 911 records when two carriers hold numbers (app/emergency.py `sync_numbers`, `sync_provider_numbers`; docs/TELNYX.md): Hickory's numbers are
asked for by request as ever and never Telnyx's; a Telnyx number's record mirrors what Telnyx has (confirmed only when registered at the site's address now)."""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import emergency
from app.carrier.e911 import address_hash
from app.db import SystemSession
from app.models import CarrierRequest, EmergencyLocation, EmergencyNumber, HeldNumber, PhoneSystem, PhoneSystemCarrier

HTC, TEL = "+17245550100", "+17243504845"
ADDR = {"street": "100 Main St", "unit": "", "city": "Pittsburgh", "state": "PA", "zip": "15222"}
REGISTERED_AT = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


@pytest.fixture()
def setup(world):
    with SystemSession() as s:
        ps = PhoneSystem(tenant_id=uuid.UUID(world.a), instance_id=uuid.uuid4(), domain_name="x.sip.test", domain_uuid=uuid.uuid4(), draft={})
        main = EmergencyLocation(tenant_id=ps.tenant_id, site_id=uuid.UUID(world.a1), key="main", address=ADDR, status="validated")
        s.add_all([ps, main, HeldNumber(number=HTC, carrier="htc", tenant_id=ps.tenant_id),
                   PhoneSystemCarrier(tenant_id=ps.tenant_id, provider="telnyx", routing={"national": ["telnyx"]}, emergency_gateway="telnyx")])
        s.add(HeldNumber(number=TEL, carrier="telnyx", tenant_id=ps.tenant_id, provider_ref="1", e911_status="registered", e911_address_ref="a1",
                         e911_address_hash=address_hash(ADDR), e911_at=REGISTERED_AT))
        s.commit()
        return {"ps": ps.id, "main": main.id, "a1": world.a1, "tenant": ps.tenant_id}


def doc(setup, *numbers):
    return {"sites": {setup["a1"]: {"emergency_location": "main"}}, "numbers": {n: {"site": setup["a1"]} for n in numbers}}


def sync(setup, *numbers, provider=True):
    with SystemSession() as s:
        ps, d = s.get(PhoneSystem, setup["ps"]), doc(setup, *numbers)
        req = emergency.sync_numbers(s, ps, d)
        if provider:
            emergency.sync_provider_numbers(s, ps, d)
        s.commit()
        return req and {"id": req.id, "items": req.items}


def numbers():
    with SystemSession() as s:
        return {n.number: (n.carrier, n.status, n.location_id, n.confirmed_location_id, n.confirmed_at) for n in s.execute(select(EmergencyNumber)).scalars()}


def test_hickorys_number_is_asked_for_by_request_and_telnyxs_is_never(setup):
    req = sync(setup, HTC, TEL)
    assert [i["number"] for i in req["items"]] == [HTC] and req["items"][0]["action"] == "add"
    got = numbers()
    assert got[HTC][:2] == ("htc", "unconfirmed") and got[TEL] == ("telnyx", "confirmed", setup["main"], setup["main"], REGISTERED_AT)
    with SystemSession() as s:
        assert [r.items[0]["number"] for r in s.execute(select(CarrierRequest)).scalars()] == [HTC] and len(s.execute(select(CarrierRequest)).scalars().all()) == 1
    assert sync(setup, HTC, TEL) is None                     # nothing is asked twice


def test_a_telnyx_number_alone_makes_no_request_at_all(setup):
    assert sync(setup, TEL) is None
    with SystemSession() as s:
        assert s.execute(select(CarrierRequest)).first() is None
    assert numbers()[TEL][1] == "confirmed"


@pytest.mark.parametrize("change", [dict(e911_status="none"), dict(e911_status="provisioning"), dict(e911_status="failed"),
                                    dict(e911_address_hash="registered-somewhere-else")])
def test_a_telnyx_number_is_confirmed_only_when_registered_at_the_address_its_site_has_now(setup, change):
    with SystemSession() as s:
        n = s.get(HeldNumber, TEL)
        for k, v in change.items():
            setattr(n, k, v)
        s.commit()
    sync(setup, TEL)
    assert numbers()[TEL] == ("telnyx", "unconfirmed", setup["main"], None, None)


def test_a_registration_made_after_the_publish_confirms_it_at_the_next_one(setup):
    with SystemSession() as s:
        s.get(HeldNumber, TEL).e911_status = "none"
        s.commit()
    sync(setup, TEL)
    assert numbers()[TEL][1] == "unconfirmed"
    with SystemSession() as s:
        s.get(HeldNumber, TEL).e911_status = "registered"
        s.commit()
    sync(setup, TEL)
    assert numbers()[TEL][1] == "confirmed"


def test_a_number_the_document_no_longer_holds_is_forgotten_by_its_own_carriers_sync_only(setup):
    sync(setup, HTC, TEL)
    sync(setup, HTC)                                          # Telnyx's number out: its record goes, Hickory's stays
    assert set(numbers()) == {HTC}
    sync(setup, TEL)                                          # Hickory's out (its request never sent: nothing to take back): its record goes, Telnyx's is back
    assert set(numbers()) == {TEL}


def test_a_number_that_moved_between_carriers_starts_again_with_the_new_one(setup):
    sync(setup, HTC, TEL)
    with SystemSession() as s:
        s.get(HeldNumber, HTC).carrier = "telnyx"            # Hickory's number is now Telnyx's (unregistered there)
        s.get(HeldNumber, TEL).carrier = "htc"               # and Telnyx's is Hickory's
        s.commit()
    req = sync(setup, HTC, TEL)
    got = numbers()
    assert got[HTC][:2] == ("telnyx", "unconfirmed") and got[TEL][:2] == ("htc", "unconfirmed")
    assert [i["number"] for i in req["items"]] == [TEL] and req["items"][0]["action"] == "add"


def test_a_number_another_organization_held_starts_again_here(setup, world):
    with SystemSession() as s:
        s.add(EmergencyNumber(number=TEL, tenant_id=uuid.UUID(world.b), carrier="telnyx", status="confirmed", confirmed_at=REGISTERED_AT))
        s.commit()
    sync(setup, TEL)
    with SystemSession() as s:
        n = s.get(EmergencyNumber, TEL)
        assert str(n.tenant_id) == world.a and n.status == "confirmed" and n.location_id == setup["main"]


def test_a_number_with_no_held_record_is_the_default_carriers_as_before(setup):
    with SystemSession() as s:
        s.delete(s.get(HeldNumber, HTC))
        s.commit()
    assert [i["number"] for i in sync(setup, HTC)["items"]] == [HTC]
    assert numbers()[HTC][0] == "htc"


def test_a_telnyx_number_is_never_confirmed_by_a_phone_system_without_the_override(setup):
    """The gate only looks at a phone system that has the override: without it a registered Telnyx number is still unconfirmed in the organization's page."""
    with SystemSession() as s:
        s.delete(s.get(PhoneSystemCarrier, setup["tenant"]))
        s.commit()
    sync(setup, TEL)
    assert numbers()[TEL] == ("telnyx", "unconfirmed", setup["main"], None, None)


def test_a_number_held_with_any_other_carrier_name_takes_the_default_path(setup):
    """Only the carriers PhotonVox orders through an API are skipped: any other carrier string is registered by request, as before."""
    with SystemSession() as s:
        s.get(HeldNumber, HTC).carrier = "hickory-telephone"
        s.commit()
    req = sync(setup, HTC)
    assert [i["number"] for i in req["items"]] == [HTC] and numbers()[HTC][:2] == ("htc", "unconfirmed")
    assert sync(setup, HTC) is None
    sync(setup)                                                 # out of the document: never sent, so its record just goes
    assert HTC not in numbers()


# ---- the mirror follows the carrier between publishes (app/emergency.py `refresh_provider_number`) ----

def moved(setup, **change):
    with SystemSession() as s:
        h = s.get(HeldNumber, TEL)
        for k, v in change.items():
            setattr(h, k, v)
        emergency.refresh_provider_number(s, h)
        s.commit()


def test_a_numbers_mirror_follows_its_911_status_out_of_registered_and_back(setup):
    sync(setup, HTC, TEL)
    assert numbers()[TEL][1] == "confirmed"
    moved(setup, e911_status="failed")
    assert numbers()[TEL] == ("telnyx", "unconfirmed", setup["main"], None, None)             # the page never stays `confirmed` for a registration Telnyx lost
    moved(setup, e911_status="registered")
    assert numbers()[TEL] == ("telnyx", "confirmed", setup["main"], setup["main"], REGISTERED_AT)
    moved(setup, e911_address_hash="of another address")                                    # stale: registered at an address the site no longer has
    assert numbers()[TEL][1] == "unconfirmed"
    moved(setup, e911_address_hash=address_hash(ADDR), state="failed")                      # the number itself is gone
    assert numbers()[TEL][1] == "unconfirmed"
    moved(setup, state="active")
    assert numbers()[TEL][1] == "confirmed"
    with SystemSession() as s:
        s.delete(s.get(PhoneSystemCarrier, setup["tenant"]))
        s.commit()
    moved(setup)                                                                             # the phone system is no longer on Telnyx's routes
    assert numbers()[TEL][1] == "unconfirmed"


def test_a_number_no_publish_has_mirrored_or_that_is_not_a_carriers_is_left_alone(setup, world):
    moved(setup, e911_status="failed")                                                       # nothing mirrored yet: no row is made
    assert TEL not in numbers()
    moved(setup, e911_status="registered")
    sync(setup, HTC, TEL)
    assert numbers()[TEL][1] == "confirmed"
    with SystemSession() as s:
        htc = s.get(HeldNumber, HTC)
        emergency.refresh_provider_number(s, htc)                                           # Hickory's number: asked for by request, never mirrored here
        s.commit()
    assert numbers()[HTC][:2] == ("htc", "unconfirmed")
    with SystemSession() as s:
        s.get(EmergencyNumber, TEL).tenant_id = uuid.UUID(world.b)                                 # the mirror belongs to another organization: not touched
        s.commit()
    moved(setup, e911_status="registered")
    with SystemSession() as s:
        assert s.get(EmergencyNumber, TEL).status == "confirmed"
    with SystemSession() as s:
        s.get(EmergencyNumber, TEL).tenant_id = setup["tenant"]
        s.get(EmergencyNumber, TEL).location_id = None
        s.commit()
    moved(setup, e911_status="registered")                                                   # a record with no location: unconfirmed
    assert numbers()[TEL][1] == "unconfirmed"
