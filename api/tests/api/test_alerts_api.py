"""Alerts in the pane through the API (app/routes/alerts.py; docs/STEP5-PLAN.md §3.7 and §3.12, WP7): the alert settings, the recent
alerts, acknowledging a problem and snoozing a site, the platform's maintenance window, what the Problems list offers each person, and who
may see what: another organization nothing, a person limited to some sites only theirs (and nothing of the whole organization's), a plain
user nothing; every change audited. And migration 0016's row-level security, at the database."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app import alerts
from app.config import settings
from app.db import SystemSession
from app.models import Access, AlertMail, AlertSetting, AuditLog, MonitorProblem, PbxInstance, PhoneSystem, utcnow
from app.routes import alerts as alert_routes
from tests.api.conftest import as_person, auth


class Org:
    """Cedar Works (A: sites a1, a2) and Birch Co (B: b1) with a phone system each on one engine, and problems of A's: a site outage at
    a1, a phone at a2, the engine (no site), and staff's own row."""

    def __init__(self, world):
        self.w = world
        self.instance = uuid.uuid4()
        a, b = uuid.UUID(world.a), uuid.UUID(world.b)
        with SystemSession() as s:
            s.add(PbxInstance(id=self.instance, name="engine-1", hostname="fusionpbx", database_url_sealed="", routing={"national": ["htc"]},
                              emergency_upstream="htc"))
            for t in (a, b):
                s.add(PhoneSystem(id=uuid.uuid4(), tenant_id=t, instance_id=self.instance, domain_name=f"{t}.vox.test", domain_uuid=uuid.uuid4()))
            self.p = {}
            for key, kind, subject, audience, tenant, site in (
                    ("site", "site_offline", f"site:{world.a1}", "customer", a, world.a1), ("phone", "phone_offline", "endpoint:x", "customer", a, world.a2),
                    ("engine", "engine_down", f"engine:{self.instance}:{a}", "customer", a, None),
                    ("staff", "engine_down", f"instance:{self.instance}", "staff", None, None),
                    ("b", "site_offline", f"site:{world.b1}", "customer", b, world.b1)):
                p = MonitorProblem(id=uuid.uuid4(), kind=kind, subject=subject, audience=audience, whose="site", severity="error", words=f"{key} words",
                                   tenant_id=tenant, site_id=uuid.UUID(site) if site else None, instance_id=self.instance, since=utcnow())
                s.add(p)
                self.p[key] = p.id
            s.commit()

    def url(self, path, org=None):
        return f"/tenants/{org or self.w.a}{path}"


@pytest.fixture()
def org(world):
    return Org(world)


def audits(action):
    with SystemSession() as s:
        return s.execute(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id)).scalars().all()


# ---- the settings ----

def test_the_settings_say_the_mode_each_site_and_who_is_told(client, org, monkeypatch):
    monkeypatch.setattr(settings, "monitor_alerts", "staff")
    r = client.get(org.url("/alert-settings"), headers=auth("a-admin"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "staff" and body["mail_me"] is True and body["extra_emails"] == [] and body["can_change_extra"] is True
    assert [(s["name"], s["confirm_min"], s["phone_offline_min"], s["open_hours_only"], s["snoozed_until"], s["can_change"])
            for s in body["sites"]] == [("Annex", 5, None, False, None, True), ("Main office", 5, None, False, None, True)]
    assert body["who"] == {"source": "partner", "people": 1, "extra": 0}        # the partner's technician
    assert body["ranges"] == {"confirm_min": [1, 15], "phone_offline_min": [5, 1440], "extra_emails": 5, "snooze_days": 7}
    limited = client.get(org.url("/alert-settings"), headers=auth("a-admin-s1")).json()
    assert [s["name"] for s in limited["sites"]] == ["Main office"] and limited["extra_emails"] is None and limited["can_change_extra"] is False
    assert client.get(org.url("/alert-settings"), headers=auth("a-user")).status_code == 403
    assert client.get(org.url("/alert-settings"), headers=auth("b-owner")).status_code == 404


def test_changing_the_settings_per_site_and_for_the_whole_organization(client, org):
    w = org.w
    body = {"sites": {w.a1: {"confirm_min": 2}, w.a2: {"confirm_min": 15, "phone_offline_min": 30, "open_hours_only": True}},
            "extra_emails": ["Desk@Example.com", "desk@example.com", "ops@cedar.test"], "mail_me": False}
    r = client.put(org.url("/alert-settings"), json=body, headers=auth("a-admin"))
    assert r.status_code == 200, r.text
    got = r.json()
    assert {s["name"]: (s["confirm_min"], s["phone_offline_min"], s["open_hours_only"]) for s in got["sites"]} == {
        "Main office": (2, None, False), "Annex": (15, 30, True)}
    assert got["extra_emails"] == ["Desk@Example.com", "ops@cedar.test"] and got["mail_me"] is False
    with SystemSession() as s:
        row = s.get(AlertSetting, uuid.UUID(w.a))
        assert row.optouts == [w.people["a-admin"]] and str(row.updated_by) == w.people["a-admin"]
    [a] = audits("alerts.settings_changed")
    assert (str(a.actor_person_id), a.detail["extra_emails"], a.detail["mail_me"]) == (w.people["a-admin"], 2, False)
    # back in: the opt-out goes; another admin's settings keep it
    assert client.put(org.url("/alert-settings"), json={"mail_me": True}, headers=auth("a-admin")).json()["mail_me"] is True
    assert client.put(org.url("/alert-settings"), json={"mail_me": False}, headers=auth("a-owner")).status_code == 200
    with SystemSession() as s:
        assert s.get(AlertSetting, uuid.UUID(w.a)).optouts == [w.people["a-owner"]]


@pytest.mark.parametrize("body, code", [
    ({"sites": {"S": {"confirm_min": 0}}}, 422), ({"sites": {"S": {"confirm_min": 16}}}, 422),
    ({"sites": {"S": {"phone_offline_min": 4}}}, 422), ({"sites": {"S": {"phone_offline_min": 1441}}}, 422),
    ({"extra_emails": ["a@x.io, b@x.io"]}, 422), ({"extra_emails": ["Name <a@x.io>"]}, 422),
    ({"extra_emails": [f"{n}@x.io" for n in range(6)]}, 422),
])
def test_settings_out_of_range_or_not_one_address_are_refused(client, org, body, code):
    body = {k: ({org.w.a1: v["S"]} if k == "sites" else v) for k, v in body.items()}
    assert client.put(org.url("/alert-settings"), json=body, headers=auth("a-admin")).status_code == code


def test_a_person_limited_to_some_sites_changes_only_theirs_and_never_the_whole_organizations(client, org):
    w = org.w
    assert client.put(org.url("/alert-settings"), json={"sites": {w.a1: {"confirm_min": 3}}}, headers=auth("a-admin-s1")).status_code == 200
    r = client.put(org.url("/alert-settings"), json={"sites": {w.a2: {"confirm_min": 3}}}, headers=auth("a-admin-s1"))
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "no_site")                  # another site: not even seen
    r = client.put(org.url("/alert-settings"), json={"extra_emails": ["x@y.io"]}, headers=auth("a-admin-s1"))
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "whole_organization")
    r = client.put(org.url("/alert-settings"), json={"sites": {w.b1: {"confirm_min": 3}}}, headers=auth("a-admin"))
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "no_site")                  # another organization's site
    assert client.put(org.url("/alert-settings"), json={}, headers=auth("a-user")).status_code == 403


# ---- snoozing a site ----

def test_snoozing_a_site_holds_its_alerts_until_a_time_at_most_a_week_away(client, org):
    w = org.w
    until = (utcnow() + timedelta(hours=2)).replace(microsecond=0)
    r = client.post(org.url(f"/sites/{w.a1}/snooze"), json={"until": until.isoformat()}, headers=auth("a-admin"))
    assert r.status_code == 200 and r.json() == {"site": w.a1, "snoozed_until": until.strftime("%Y-%m-%dT%H:%M:%SZ")}
    sites = {s["name"]: s for s in client.get(org.url("/alert-settings"), headers=auth("a-admin")).json()["sites"]}
    assert sites["Main office"]["snoozed_until"] == until.isoformat()
    # changing the settings keeps the snooze
    client.put(org.url("/alert-settings"), json={"sites": {w.a1: {"confirm_min": 4}}}, headers=auth("a-admin"))
    with SystemSession() as s:
        assert alerts.SiteSetting.from_json(s.get(AlertSetting, uuid.UUID(w.a)).sites[w.a1]) == alerts.SiteSetting(4, None, False, until)
    for bad in ((utcnow() - timedelta(minutes=1)).isoformat(), (utcnow() + timedelta(days=8)).isoformat(), "2026-12-14T15:00:00"):
        assert client.post(org.url(f"/sites/{w.a1}/snooze"), json={"until": bad}, headers=auth("a-admin")).status_code == 422
    assert client.post(org.url(f"/sites/{w.a1}/snooze"), json={"until": None}, headers=auth("a-admin")).json()["snoozed_until"] is None
    assert [a.action for a in audits("alerts.snoozed") + audits("alerts.snooze_ended")] == ["alerts.snoozed", "alerts.snooze_ended"]
    assert client.post(org.url(f"/sites/{w.a2}/snooze"), json={"until": None}, headers=auth("a-admin-s1")).status_code == 404   # not theirs
    assert client.post(org.url(f"/sites/{w.b1}/snooze"), json={"until": None}, headers=auth("a-admin")).status_code == 404
    assert client.post(org.url(f"/sites/{w.a1}/snooze"), json={"until": None}, headers=auth("a-user")).status_code == 403


def test_a_mixed_grant_may_see_a_site_but_snooze_only_where_it_is_admin(client, org, fake):
    from tests.api.conftest import pull
    w = org.w
    pid = fake.add_person("a-mixed", name="Mixed")
    fake.grant(pid, w.a, "admin", [w.a1], others=[{"role": "user", "scope": {"type": "all"}, "source": "direct"}])
    assert pull(fake).ok
    assert client.post(org.url(f"/sites/{w.a1}/snooze"), json={"until": None}, headers=auth("a-mixed")).status_code == 200
    assert client.post(org.url(f"/sites/{w.a2}/snooze"), json={"until": None}, headers=auth("a-mixed")).status_code == 404
    r = client.put(org.url("/alert-settings"), json={"sites": {w.a2: {"confirm_min": 3}}}, headers=auth("a-mixed"))
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "not_your_site")              # a site they see as a user only
    assert [s["name"] for s in client.get(org.url("/alert-settings"), headers=auth("a-mixed")).json()["sites"]] == ["Main office"]


# ---- acknowledging a problem ----

def test_acknowledging_a_problem_with_a_note_taking_it_over_and_withdrawing_it(client, org):
    w = org.w
    url = org.url(f"/problems/{org.p['site']}/acknowledge")
    r = client.post(url, json={"note": "ISP ticket 123\n"}, headers=auth("a-admin"))
    assert r.status_code == 200, r.text
    assert (r.json()["acknowledged_by"], r.json()["note"]) == (w.people["a-admin"], "ISP ticket 123")
    badge = client.get(org.url("/problems"), headers=auth("a-owner")).json()["problems"]
    site = next(p for p in badge if p["id"] == str(org.p["site"]))
    assert site["acknowledged"]["by"] == "A Admin" and site["actions"] == ["withdraw", "snooze"]
    assert client.post(url, json={"note": "Spectrum says 2 h"}, headers=auth("a-owner")).status_code == 200      # taken over
    r = client.delete(url, headers=auth("a-admin-s1"))                                                      # withdrawn, by another
    assert r.status_code == 200 and r.json() == {"id": str(org.p["site"]), "acknowledged_at": None, "acknowledged_by": None, "note": None}
    assert client.delete(url, headers=auth("a-admin")).status_code == 409
    acked = audits("problem.acknowledged")
    assert [(a.detail["took_over"], a.detail["note"]) for a in acked] == [(False, "ISP ticket 123"), (True, "Spectrum says 2 h")]
    [gone] = audits("problem.acknowledgement_withdrawn")
    assert (str(gone.actor_person_id), gone.detail["theirs"]) == (w.people["a-admin-s1"], False)
    assert client.post(url, json={"note": "x" * 501}, headers=auth("a-admin")).status_code == 422


def test_who_may_acknowledge_what(client, org):
    def ack(key, who):
        return client.post(org.url(f"/problems/{org.p[key]}/acknowledge"), json={}, headers=auth(who)).status_code
    assert ack("engine", "a-admin-s1") == 403                  # the whole organization's: not a site-limited admin's
    assert ack("phone", "a-admin-s1") == 404                   # another site's: not even seen
    assert ack("site", "a-admin-s1") == 200
    assert ack("staff", "a-admin") == 404 and ack("b", "a-admin") == 404 and ack("site", "a-user") == 403
    assert client.post(org.url(f"/problems/{uuid.uuid4()}/acknowledge"), json={}, headers=auth("a-admin")).status_code == 404
    with SystemSession() as s:
        p = s.get(MonitorProblem, org.p["engine"])
        p.cleared_at = p.closed_at = utcnow()
        s.commit()
    assert ack("engine", "a-admin") == 404                     # a closed problem is history
    # what the Problems list offers: only what the person may do
    rows = {p["kind"]: p for p in client.get(org.url("/problems"), headers=auth("a-admin-s1")).json()["problems"]}
    assert set(rows) == {"site_offline"} and rows["site_offline"]["actions"] == ["withdraw", "snooze"]


def test_the_problems_list_offers_acknowledge_and_snooze_and_says_a_sites_snooze(client, org):
    until = utcnow() + timedelta(hours=1)
    client.post(org.url(f"/sites/{org.w.a2}/snooze"), json={"until": until.isoformat()}, headers=auth("a-admin"))
    rows = {p["kind"]: p for p in client.get(org.url("/problems"), headers=auth("a-admin")).json()["problems"]}
    assert rows["site_offline"]["actions"] == ["acknowledge", "snooze"] and rows["engine_down"]["actions"] == ["acknowledge"]
    assert rows["phone_offline"]["snoozed_until"] == until.strftime("%Y-%m-%dT%H:%M:%SZ") and rows["site_offline"]["snoozed_until"] is None


# ---- the recent alerts ----

def test_the_recent_alerts_say_what_was_emailed_of_each_problem_and_list_the_organizations_email(client, org, monkeypatch):
    w = org.w
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    now = utcnow().replace(microsecond=0)
    with SystemSession() as s:
        site = s.get(MonitorProblem, org.p["site"])
        site.notified_at = now
        s.get(MonitorProblem, org.p["phone"]).notified_at = now - timedelta(minutes=1)
        s.add(AlertMail(tenant_id=uuid.UUID(w.a), audience="partner", event="start", problem_ids=[site.id], to_person_id=w.pid("tech"),
                        to_address="tech@example.com", subject="PhotonVox: Cedar Works: a site's phones are offline", status="sent",
                        created_at=now, sent_at=now))
        s.add(AlertMail(tenant_id=uuid.UUID(w.a), audience="partner", event="start", problem_ids=[site.id], to_address="desk@cedar.test",
                        subject="PhotonVox: Cedar Works: a site's phones are offline", status="skipped", reason=alerts.CEILING_PERSON, created_at=now))
        s.add(AlertMail(tenant_id=None, audience="partner", event="start", problem_ids=[site.id, org.p["b"]], to_person_id=w.pid("a-admin-s1"),
                        to_address="a-admin-s1@example.com", subject="PhotonVox: 2 organizations: …", status="queued", created_at=now))
        s.add(AlertMail(tenant_id=None, audience="staff", event="start", problem_ids=[site.id], to_address="ops@photon.test", status="sent",
                        created_at=now, sent_at=now))
        s.commit()
    body = client.get(org.url("/alerts"), headers=auth("a-admin")).json()
    assert body["mode"] == "on"
    rows = {p["kind"]: p for p in body["problems"]}
    assert set(rows) == {"site_offline", "phone_offline", "engine_down"}                    # customer problems only
    assert rows["site_offline"]["start"]["status"] == "sent" and rows["site_offline"]["start"]["to"] == 2      # the tech, and a-admin-s1 (queued)
    assert rows["phone_offline"]["start"] == {"status": "skipped", "reason": None, "to": 0, "at": rows["phone_offline"]["start"]["at"]}
    assert rows["engine_down"]["start"] is None and rows["site_offline"]["recovery"] is None
    assert sorted((m["to"], m["status"]) for m in body["mails"]) == [("Partner support", "sent"), ("desk@cedar.test", "skipped")]
    # a person limited to some sites: their sites' problems, and only email sent to themselves
    limited = client.get(org.url("/alerts"), headers=auth("a-admin-s1")).json()
    assert {p["kind"] for p in limited["problems"]} == {"site_offline", "engine_down"} and limited["mails"] == []
    assert client.get(org.url("/alerts"), headers=auth("a-user")).status_code == 403
    assert client.get(org.url("/alerts", org=w.b), headers=auth("a-admin")).status_code == 404


def test_the_recent_email_is_the_organizations_own_and_never_names_someone_whose_access_has_gone(client, org):
    """Photon staff's email is never in the organization's list, even a row that names the organization (an older outbox's); a partner's
    technician whose access row the directory removed is not shown by name."""
    w = org.w
    now = utcnow().replace(microsecond=0)
    with SystemSession() as s:
        s.add(AlertMail(tenant_id=uuid.UUID(w.a), audience="partner", event="start", problem_ids=[org.p["site"]], to_person_id=w.pid("tech"),
                        to_address="tech@example.com", subject="PhotonVox: Cedar Works: a site's phones are offline", status="sent", created_at=now))
        s.add(AlertMail(tenant_id=uuid.UUID(w.a), audience="staff", event="recovery", problem_ids=[org.p["engine"]], status="skipped",
                        reason=alerts.NOT_STARTED, created_at=now))
        s.commit()
    assert [(m["to"], m["event"]) for m in client.get(org.url("/alerts"), headers=auth("a-admin")).json()["mails"]] == [
        ("Partner support", "start")]
    with SystemSession() as s:                                            # what the directory's projection does when access ends
        s.execute(delete(Access).where(Access.person_id == w.pid("tech"), Access.tenant_id == uuid.UUID(w.a)))
        s.commit()
    assert [m["to"] for m in client.get(org.url("/alerts"), headers=auth("a-admin")).json()["mails"]] == [alert_routes.FORMER]


# ---- the platform's maintenance window ----

def test_staff_set_a_maintenance_window_on_an_engine(client, org):
    url = f"/platform/instances/{org.instance}/maintenance"
    until = (utcnow() + timedelta(hours=3)).replace(microsecond=0)
    assert client.put(url, json={"until": until.isoformat()}, headers=auth("a-owner")).status_code == 403
    r = client.put(url, json={"until": until.isoformat()}, headers=auth("staff"))
    assert r.status_code == 200 and r.json()["maintenance_until"] == until.strftime("%Y-%m-%dT%H:%M:%SZ")
    for bad in ((utcnow() + timedelta(days=3)).isoformat(), (utcnow() - timedelta(minutes=1)).isoformat(), "2026-12-14T15:00:00"):
        assert client.put(url, json={"until": bad}, headers=auth("staff")).status_code == 422
    assert client.put(url, json={"until": None}, headers=auth("staff")).json()["maintenance_until"] is None
    assert client.put(f"/platform/instances/{uuid.uuid4()}/maintenance", json={"until": None}, headers=auth("staff")).status_code == 404
    assert [a.action for a in audits("instance.maintenance_set") + audits("instance.maintenance_ended")] == ["instance.maintenance_set",
                                                                                                            "instance.maintenance_ended"]


# ---- row-level security (migration 0016) ----

def test_alert_settings_are_their_organizations_admins_and_written_only_in_their_own_name(world, org):
    a = uuid.UUID(world.a)
    with SystemSession() as s:
        s.add(AlertSetting(tenant_id=a, sites={}, extra_emails=["x@y.io"], optouts=[], updated_by=world.pid("a-admin")))
        s.add(AlertSetting(tenant_id=uuid.UUID(world.b), sites={}, extra_emails=[], optouts=[], updated_by=world.pid("b-owner")))
        s.commit()
    for who, seen in (("a-owner", {world.a}), ("a-admin-s1", {world.a}), ("tech", {world.a, world.b}), ("a-user", set()), ("stranger", set())):
        with as_person(world.pid(who)) as s:
            assert {str(r.tenant_id) for r in s.execute(select(AlertSetting)).scalars()} == seen, who
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(DBAPIError):
            s.execute(text("update alert_setting set extra_emails = '[]', updated_by = :p"), {"p": world.pid("a-owner")})     # not as themselves
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(ProgrammingError):
            s.execute(text("update alert_setting set tenant_id = :t"), {"t": uuid.uuid4()})          # only the settings' columns
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(ProgrammingError):
            s.execute(text("delete from alert_setting"))


def test_the_outbox_is_read_by_its_organizations_admins_and_written_only_by_the_system(world, org):
    with SystemSession() as s:
        for tenant, audience in ((uuid.UUID(world.a), "partner"), (uuid.UUID(world.b), "partner"), (None, "partner"), (None, "staff")):
            s.add(AlertMail(tenant_id=tenant, audience=audience, event="start", to_address="x@y.io", status="sent"))
        s.commit()
    for who, seen in (("a-owner", {world.a}), ("tech", {world.a, world.b}), ("a-user", set()), ("b-owner", {world.b})):
        with as_person(world.pid(who)) as s:
            assert {str(m.tenant_id) for m in s.execute(select(AlertMail)).scalars()} == seen, who
    with as_person(world.pid("staff"), platform_admin=True) as s:
        assert len(s.execute(select(AlertMail)).scalars().all()) == 4                # staff: every row, the email to them too
    with as_person(world.pid("a-owner")) as s:
        with pytest.raises(ProgrammingError):
            s.execute(text("insert into alert_mail (id, audience, event, status) values (gen_random_uuid(), 'partner', 'start', 'sent')"))
    with as_person(world.pid("a-owner")) as s:
        with pytest.raises(ProgrammingError):
            s.execute(text("update alert_mail set status = 'sent'"))


def test_the_app_role_cannot_write_a_problems_notices(world, org):
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(ProgrammingError):
            s.execute(text("update problem set notified_at = now(), staff_notified_at = now()"))
