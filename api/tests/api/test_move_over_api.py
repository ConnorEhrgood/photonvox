"""Reading a customer's spreadsheet into the draft through the routes (app/routes/move_over.py, docs/MOVE-OVER.md) on the database: off by default, whose it
is, what is saved and what is not, and that nothing is ever published, sent to a carrier or put in GDMS. The checker's own rules: tests/unit/test_move_over.py."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.db import SystemSession
from app.models import AuditLog, CarrierRequest, EmergencyLocation, EmergencyNumber, Enrollment, HeldNumber, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion
from app.routes import move_over
from tests.api.conftest import auth, pull

TEMP, TEMP2, REAL, THEIRS = "+17245550190", "+17245550191", "+17245550100", "+17245550155"
SITES = "site,street,unit,city,state,zip,911 number\nMain office,100 Main St,Suite 2,Pittsburgh,PA,15222,724-555-0190\n"
PEOPLE = "name,extension,email,direct number\nAda Front,101,ada@example.com,\nBen Office,102,,724-555-0100\n"
NUMBERS = "number,rings\n724-555-0190,group Front desk\n"
GROUPS = "group,members,then\nFront desk,101 102,voicemail General\n"
BOXES = "mailbox,email\nGeneral,office@example.com\n"
FILES = {"sites.csv": SITES, "people.csv": PEOPLE, "numbers.csv": NUMBERS, "groups.csv": GROUPS, "mailboxes.csv": BOXES}


def body(files=FILES, **more):
    return {"files": [{"name": n, "text": t} for n, t in files.items()], **more}


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.setattr(settings, "move_over_import", True)
    move_over.read_throttle.hits.clear()


@pytest.fixture()
def a(client, world):
    """Cedar Works with an empty phone system and one temporary number of Photon's; Birch Co holds THEIRS."""
    with SystemSession() as s:
        s.add(PbxInstance(name="colo-a", hostname="vox-a", role="active", database_url_sealed="", upstreams=[{"key": "htc"}], routing={"national": ["htc"]}, emergency_upstream="htc"))
        s.add_all([HeldNumber(number=TEMP, tenant_id=uuid.UUID(world.a)), HeldNumber(number=THEIRS, tenant_id=uuid.UUID(world.b))])
        s.commit()
    path = f"/tenants/{world.a}"
    r = client.post(f"{path}/phone-system", headers=auth("tech"))
    assert r.status_code == 201, r.text
    return path


def check(client, a, files=FILES, who="tech"):
    r = client.post(f"{a}/move-over/check", headers=auth(who), json=body(files))
    assert r.status_code == 200, r.text
    return r.json()


def put_in(client, a, files=FILES, who="tech", based_on=None):
    based_on = based_on or client.get(f"{a}/phone-system", headers=auth(who)).json()["draft_updated_at"]
    return client.post(f"{a}/move-over/draft", headers=auth(who), json=body(files, based_on=based_on))


def count(model):
    with SystemSession() as s:
        return s.execute(select(func.count()).select_from(model)).scalar_one()


def test_off_by_default_and_then_nothing_of_it_is_there(client, world, a, monkeypatch):
    assert type(settings).model_fields["move_over_import"].default is False
    monkeypatch.setattr(settings, "move_over_import", False)
    for r in (client.get(f"{a}/move-over", headers=auth("a-owner")), client.post(f"{a}/move-over/check", headers=auth("a-owner"), json=body()),
              client.post(f"{a}/move-over/draft", headers=auth("a-owner"), json=body(based_on="x"))):
        assert r.status_code == 404 and r.json()["detail"]["code"] == "off"
    assert client.get(f"{a}/phone-system", headers=auth("a-owner")).json()["move_over"] is False
    monkeypatch.setattr(settings, "move_over_import", True)
    assert client.get(f"{a}/phone-system", headers=auth("a-owner")).json()["move_over"] is True
    offered = client.get(f"{a}/move-over", headers=auth("a-owner")).json()
    assert offered["sources"] == [{"key": "template", "title": "PhotonVox's spreadsheet"}] and [t["key"] for t in offered["tables"]][:3] == ["sites", "people", "numbers"]


def test_who_may(client, world, a):
    for sub, status in (("a-user", 403), ("a-admin-s1", 403), ("b-owner", 404), ("stranger", 404), ("a-admin", 200), ("a-owner", 200)):
        assert client.post(f"{a}/move-over/check", headers=auth(sub), json=body()).status_code == status, sub
        assert client.post(f"{a}/move-over/draft", headers=auth(sub), json=body(based_on="old")).status_code == (409 if status == 200 else status), sub
    b = f"/tenants/{world.b}"
    assert client.post(f"{b}/move-over/check", headers=auth("tech"), json=body()).json()["detail"]["code"] == "no_phone_system"


def test_a_check_saves_nothing(client, world, a):
    before = client.get(f"{a}/phone-system", headers=auth("tech")).json()
    r = check(client, a)
    assert r["added"][0] == {"table": "mailboxes", "names": ["General"]} and {"table": "people", "names": ["Ada Front (101)", "Ben Office (102)"]} in r["added"]
    assert r["right"] and r["counts"]["people"] == {"new": 2} and r["found"] == {"error": 0, "gap": 0, "note": 0}
    assert [w["number"] for w in r["waiting"]] == [REAL] and r["addresses"] == [{"site": "Main office", "address": "100 Main St, Suite 2, Pittsburgh, PA 15222"}]
    # What stops a publish, not the draft, and the site by its name:
    assert {p["code"] for p in r["before_publishing"]} == {"emergency_location_unvalidated"} and r["before_publishing"][0]["path"] == "sites.Main office.emergency_location"
    assert client.get(f"{a}/phone-system", headers=auth("tech")).json() == before and count(EmergencyLocation) == 0


def test_what_a_draft_would_do_wrong_is_shown_before_it_is_one(client, world, a):
    """A group that leads to itself stops the publish; a call to a box that is switched off is worth knowing."""
    r = check(client, a, {**FILES, "people.csv": "name,extension,voicemail\nAda Front,101,no\nBen Office,102,\n", "groups.csv": GROUPS.replace("voicemail General", "group Front desk") + "Late,102,voicemail 101\n"})
    assert r["right"] and "loop" in {p["code"] for p in r["before_publishing"]} and [n["code"] for n in r["worth_knowing"]] == ["voicemail_off"]


def test_into_the_draft_and_no_further(client, world, a):
    """The draft, a 911 address waiting for Photon staff, and an audit entry without a name in it. No version, no phone, no carrier's request."""
    r = put_in(client, a)
    assert r.status_code == 200, r.text
    ps = r.json()["phone_system"]
    draft = ps["draft"]
    assert {u["extension"] for u in draft["users"].values()} == {"101", "102"} and list(draft["numbers"]) == [TEMP] and ps["status"] == "new" and ps["published_version"] is None
    assert draft["sites"][world.a1]["emergency_number"] == TEMP and draft["protections"] is None and draft["calling"]["international"] == []
    for model in (PhoneSystemVersion, Phone, Enrollment, CarrierRequest, EmergencyNumber):
        assert count(model) == 0, model
    with SystemSession() as s:
        loc = s.execute(select(EmergencyLocation)).scalar_one()
        assert (loc.status, loc.key, str(loc.site_id), loc.address["zip"]) == ("pending", "main", world.a1, "15222")
        entry = s.execute(select(AuditLog).where(AuditLog.action == "phone_system.files_read_into_draft")).scalar_one()
        assert entry.detail == {"source": "template", "new": {"mailboxes": 1, "people": 2, "groups": 1, "numbers": 1, "sites": 1}, "waiting": 1, "addresses": 1}
        assert s.execute(select(func.count()).select_from(AuditLog).where(AuditLog.action == "emergency_location.added")).scalar_one() == 1
    # And it does not publish while the address waits: the ordinary publish, asked by a person.
    refused = client.post(f"{a}/phone-system/publish", headers=auth("tech"))
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "not_publishable"


def test_the_same_files_on_the_day_the_numbers_move(client, world, a):
    assert put_in(client, a).status_code == 200
    again = put_in(client, a)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "nothing_new"
    assert client.put(f"/platform/numbers/{REAL}", headers=auth("staff"), json={"tenant_id": world.a}).status_code == 200
    r = check(client, a)
    assert r["new"] == 1 and r["waiting"] == [] and r["counts"]["people"] == {"there": 2} and r["addresses"] == []
    draft = put_in(client, a).json()["phone_system"]["draft"]
    ben = next(u for u in draft["users"].values() if u["extension"] == "102")
    assert ben["direct_number"] == REAL and set(draft["numbers"]) == {TEMP, REAL} and draft["sites"][world.a1]["emergency_number"] == TEMP
    assert count(EmergencyLocation) == 1


def test_one_wrong_line_and_nothing_goes_in(client, world, a):
    bad = {**FILES, "people.csv": PEOPLE + "Cy,101,,\n"}
    before = client.get(f"{a}/phone-system", headers=auth("tech")).json()["draft"]
    r = put_in(client, a, bad)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "rows_need_attention"
    review = r.json()["detail"]["review"]
    assert review["found"]["error"] == 1 and review["findings"][0]["file"] == "people.csv" and review["findings"][0]["line"] == 4 and review["before_publishing"] == []
    assert client.get(f"{a}/phone-system", headers=auth("tech")).json()["draft"] == before and count(EmergencyLocation) == 0


def test_only_onto_the_draft_that_was_checked(client, world, a):
    seen = check(client, a)["draft_updated_at"]
    other = {"document": {"version": 1, "boxes": {"mine": {"name": "Mine"}}}}
    assert client.put(f"{a}/phone-system/draft", headers=auth("a-owner"), json=other).status_code == 200
    r = put_in(client, a, based_on=seen)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "draft_changed"
    r = put_in(client, a)
    assert set(r.json()["phone_system"]["draft"]["boxes"]) == {"mine", "general"}               # added to what is there
    boxes = r.json()["phone_system"]["draft"]["boxes"]
    assert (boxes["mine"]["number"], boxes["general"]["number"]) == (9901, 9902)
    assert client.post(f"{a}/move-over/draft", headers=auth("tech"), json=body()).status_code == 422               # which draft was checked must be said


def test_a_911_address_somebody_gives_the_site_at_the_same_moment_is_not_written_over(client, world, a, monkeypatch):
    """The Sites page doesn't hold the phone system while it adds an address, so it can come between what was read here and the save."""
    real = move_over._facts

    def before(db, ctx):
        facts = real(db, ctx)
        with SystemSession() as s:
            s.add(EmergencyLocation(tenant_id=uuid.UUID(world.a), site_id=uuid.UUID(world.a1), key="main", address={"street": "9 Elm St", "city": "Pittsburgh", "state": "PA", "zip": "15222"}))
            s.commit()
        return facts
    monkeypatch.setattr(move_over, "_facts", before)
    r = put_in(client, a)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "draft_changed" and "911 address meanwhile" in r.json()["detail"]["detail"]
    ps = client.get(f"{a}/phone-system", headers=auth("tech")).json()
    assert not ps["draft"].get("users") and count(EmergencyLocation) == 1
    with SystemSession() as s:
        assert s.execute(select(EmergencyLocation)).scalar_one().address["street"] == "9 Elm St"


def test_a_name_the_engine_would_run_never_gets_in(client, world, a):
    """VOX-ATK-2, in each file that has names."""
    for name, text in (("people.csv", PEOPLE.replace("Ada Front", "Ada ${hostname}")), ("mailboxes.csv", BOXES + "&#36;{hostname},x@example.com\n"),
                       ("groups.csv", "group,members,then,kind,extension\nFront desk,101 102,voicemail General,,\nAll ${x},101,,page,300\n")):
        r = put_in(client, a, {**FILES, name: text})
        review = r.json()["detail"]["review"]
        assert r.status_code == 422 and [f["file"] for f in review["findings"] if f["level"] == "error"] == [name], name
        assert "read as a command" in str(review["findings"])


def test_two_saves_at_the_same_moment_lose_nobody(client, world, a):
    """The files and a colleague's change: whichever is second is told, and neither is lost."""
    seen = client.get(f"{a}/phone-system", headers=auth("tech")).json()["draft_updated_at"]
    with ThreadPoolExecutor(2) as pool:
        files = pool.submit(put_in, client, a, FILES, "tech", seen)
        page = pool.submit(client.put, f"{a}/phone-system/draft", headers=auth("a-owner"), json={"document": {"version": 1, "boxes": {"mine": {"name": "Mine"}}}, "based_on": seen})
        codes = sorted((files.result().status_code, page.result().status_code))
    draft = client.get(f"{a}/phone-system", headers=auth("tech")).json()["draft"]
    assert codes == [200, 409] and ("mine" in draft["boxes"]) != bool(draft["users"])


def test_another_organizations_things_are_not_found_and_not_told(client, world, a):
    """Its number reads as one nobody has, its site by name or id as none, and nothing of it is in the answer."""
    def answer(number, site="Main office"):
        sites = SITES.replace("724-555-0190", number).replace("Main office", site)
        return check(client, a, {"sites.csv": sites, "people.csv": PEOPLE.replace("724-555-0100", ""), "numbers.csv": f"number,rings\n{number},101\n"})
    theirs, nobodys = answer("724-555-0155"), answer("724-555-0156")
    assert not theirs["right"] and str(theirs).replace("0155", "x").replace("5550155", "x") == str(nobodys).replace("0156", "x").replace("5550156", "x")
    for site in ("Shop", world.b1, world.a1):
        r = answer("724-555-0190", site)
        assert not r["right"] and "This organization has no site called" in r["findings"][0]["message"] and "Birch" not in str(r)
    with SystemSession() as s:
        assert s.get(HeldNumber, THEIRS).tenant_id == uuid.UUID(world.b)


def test_a_phone_system_taken_over_in_place_is_not_written_over(client, world, a):
    with SystemSession() as s:
        s.execute(select(PhoneSystem)).scalar_one().adoption = {"objects": {}, "rows": {}, "ids": {}, "meanings": {}}
        s.commit()
    for path, more in (("check", {}), ("draft", {"based_on": "x"})):
        r = client.post(f"{a}/move-over/{path}", headers=auth("tech"), json=body(**more))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted"
    assert client.get(f"{a}/phone-system", headers=auth("tech")).json()["move_over"] is False


def test_hostile_files(client, world, a):
    post = lambda j: client.post(f"{a}/move-over/check", headers=auth("tech"), json=j)       # noqa: E731
    assert post({"files": []}).json()["detail"] == {"code": "files", "detail": "Choose at least one file."}
    assert "too big" in post(body({"a.csv": "x" * 1_000_001})).json()["detail"]["detail"]
    assert post({**body(), "source": "metaswitch"}).json()["detail"]["code"] == "no_source"
    assert post({"files": "x"}).status_code == 422 and post({"files": [{"name": 1, "text": {}}]}).status_code == 422
    r = client.post(f"{a}/move-over/check", headers={**auth("tech"), "Content-Type": "application/json"},
                    content=b'{"files": [{"name": "p\\ud800\\u0000.csv", "text": "name,extension\\nA\\ud800\\u0000b,101\\n=1+1,102\\n"}]}')
    assert r.status_code == 200 and r.json()["found"]["error"] >= 2 and r.json()["files"][0]["name"] == "p.csv"
    r = check(client, a, {"p.csv": "name,extension\n" + "=1,101\n" * 1500})
    assert len(r["findings"]) == move_over.SHOWN and r["found"]["error"] >= 1500


def test_files_are_read_thirty_times_a_minute_at_most(client, world, a):
    codes = [client.post(f"{a}/move-over/check", headers=auth("tech"), json=body({"a.csv": "x"})).status_code for _ in range(31)]
    assert codes == [200] * 30 + [429]
    assert client.post(f"{a}/move-over/check", headers=auth("a-owner"), json=body({"a.csv": "x"})).status_code == 200


def test_a_role_without_911_addresses_brings_none(client, fake, world, a, monkeypatch):
    from app import roles
    admin = roles.ROLES["admin"]
    monkeypatch.setitem(roles.ROLES, "admin", roles.RoleDef("admin", "Admin", 2, True, admin.capabilities - {"vox.site.emergency"}))
    r = put_in(client, a, who="a-admin")
    assert r.status_code == 403 and "911 addresses" in r.json()["detail"]["detail"] and count(EmergencyLocation) == 0
    assert pull(fake).ok
