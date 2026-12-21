"""911 addresses at a carrier (app/carrier/e911.py): the same address however it is typed, the staff's and the customer's view of a number's state."""
import uuid
from datetime import datetime, timezone

from app.carrier import e911
from app.carrier.telnyx import Address
from app.models import HeldNumber

A = {"street": "57 East Chestnut Street", "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}
LOC = uuid.uuid4()


def row(status="registered", digest=None, **kw):
    return HeldNumber(number="+17243504845", carrier="telnyx", e911_status=status, e911_address_hash=e911.address_hash(A) if digest is None else digest,
                      e911_location_id=kw.pop("location", LOC), e911_detail=kw.pop("detail", ""), e911_at=kw.pop("at", None), **kw)


def test_an_address_is_read_as_the_carriers_client_takes_it():
    assert e911.address_from_location({"street": " 57 East Chestnut Street ", "city": "Washington", "state": "pa", "zip": "15301"}) == \
        Address("57 East Chestnut Street", "", "Washington", "PA", "15301")
    assert e911.address_from_location({}) == Address("", "", "", "", "")


def test_the_same_address_has_the_same_hash_however_it_is_typed():
    base = e911.address_hash(A)
    assert len(base) == 64
    assert e911.address_hash({"zip": "15301", "state": "pa", "city": "WASHINGTON ", "unit": None, "street": "57  east chestnut   street"}) == base
    for change in ({"street": "58 East Chestnut Street"}, {"unit": "Suite 2"}, {"city": "Canonsburg"}, {"state": "OH"}, {"zip": "15302"}):
        assert e911.address_hash({**A, **change}) != base


def test_registered_at_the_address_it_has_now_is_registered_and_at_another_it_is_stale():
    assert e911.state_for_staff(row(), e911.address_hash(A)) == "registered"
    assert e911.state_for_staff(row(), e911.address_hash({**A, "unit": "Floor 2"})) == "stale"
    assert e911.state_for_staff(row(), None) == "stale"                                  # the location is gone
    for status in ("none", "provisioning", "failed"):
        assert e911.state_for_staff(row(status), None) == status                        # only a registered number can be stale


def test_staff_see_the_state_the_detail_the_location_and_the_address():
    at = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    v = e911.staff_view(row(at=at), A)
    assert v == {"status": "registered", "detail": "", "location_id": str(LOC), "address_line": "57 East Chestnut Street, Washington, PA 15301",
                 "at": at.isoformat()}
    v = e911.staff_view(row("failed", detail="Telnyx shows 911 turned off for this number.", location=None), None)
    assert v == {"status": "failed", "detail": "Telnyx shows 911 turned off for this number.", "location_id": None, "address_line": None, "at": None}


def test_customers_read_each_state_in_plain_words_and_never_an_id():
    assert e911.customer_view(row(), A) == {"state": "registered", "text": "911 is set up for this number at 57 East Chestnut Street, Washington, PA 15301."}
    assert e911.customer_view(row("provisioning"), A)["state"] == "in_progress"
    assert e911.customer_view(row("failed"), A) == {"state": "needs_attention", "text": "911 for this number needs attention. Photon has been told."}
    assert e911.customer_view(row(), {**A, "zip": "15302"})["state"] == "needs_attention"      # stale
    none = e911.customer_view(row("none"), None)
    assert none["state"] == "not_set_up" and "Photon staff do this" in none["text"]
    assert e911.customer_view(row(), None)["state"] == "needs_attention"
