"""The all-customers level of the monitoring pane (app/monitor/customers.py; STEP5-PLAN §3.12, WP9) line by line: what each organization's
line says (the customer level's own words, so the list and the Dashboard agree), its phones' counts (null while the snapshot can't be shown,
never 0), outside calls as customers are told of them (one carrier gateway of two down never reaches them), its problems worst first, its last
change in words, the order (problems first, the demo last), the totals (the demo left out), and the staff-only fields present only for
staff. The snapshots are the pane tests' own rows (tests/unit/test_monitor_pane.py)."""
from dataclasses import replace

from app.monitor import customers, pane, rules
from app.monitor.customers import Change, Org, answer, line
from app.monitor.pane import Stored
from tests.unit.test_monitor_pane import OFFICE, SITES, T0, A, B, at, ep, problem, stored

READY = ("ok", "Phone system up to date (version 3)")
TECH = {"role": "admin", "source": "partner", "scope": {"all": True}}
STAFF_ONLY = {"instance", "carrier"}


def org(oid="t1", name="Cedar Works", st=None, published=True, **kw):
    return Org(id=oid, name=name, status=kw.pop("status", "active"), slug=kw.pop("slug", oid), access=kw.pop("access", TECH),
               sites=kw.pop("sites", tuple(SITES[:2])), base=kw.pop("base", READY), published=published,
               phone_system=kw.pop("phone_system", {"status": "ready", "version": 3}), stored=st if st is not None else stored(*OFFICE), **kw)


# ---- one line ----

def test_every_phone_working_is_ok_with_its_counts():
    ln, row = line(org(), T0)
    assert (ln.state, ln.online, ln.total) == ("ok", 5, 5)
    assert row == {"id": "t1", "name": "Cedar Works", "slug": "t1", "status": "active", "demo": False, "access": TECH, "state": "ok",
                   "summary": "5 of 5 phones online", "view": "ok", "phone_system": {"status": "ready", "version": 3},
                   "phones": {"online": 5, "offline": 0, "unknown": 0, "total": 5, "no_phone": 0}, "calling": "ok", "problems": [], "open": 0,
                   "sites": [{"id": A, "name": "Main office", "state": "ok", "summary": "3 of 3 phones online"},
                             {"id": B, "name": "Annex", "state": "ok", "summary": "2 of 2 phones online"}],
                   "last_change": None}
    assert not STAFF_ONLY & set(row)                    # staff-only fields are absent for everyone else


def test_a_site_outage_is_down_with_its_one_problem_first():
    words = "Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power."
    eps = [ep("101", state="offline", since=-200), ep("102", state="offline", since=-190), ep("103", state="offline", since=-190)]
    st = stored(*eps, *OFFICE[3:], sites={A: "outage", B: "ok"},
                problems=[problem("site_offline", f"site:{A}", since=-200, site=A, words=words),
                          problem("phone_offline", "endpoint:e200", since=-5000, site=B, cleared=-30)])
    _ln, row = line(org(st=st), T0)
    assert (row["state"], row["summary"]) == ("down", "2 of 5 phones online · Main office lost its connection")
    assert row["phones"] == {"online": 2, "offline": 3, "unknown": 0, "total": 5, "no_phone": 0}
    assert [(p["kind"], p["site_name"], p["words"], p["cleared_at"]) for p in row["problems"]] == [
        ("site_offline", "Main office", words, None), ("phone_offline", "Annex", "phone_offline words", "2026-12-14T14:59:30Z")]
    assert set(row["problems"][0]) == {"id", "kind", "severity", "whose", "words", "since", "site_name", "cleared_at"}
    assert row["open"] == 1                             # the one back to normal waits out its hold, and is not counted
    assert row["calling"] == "ok"


def test_a_person_limited_to_some_sites_hears_only_of_theirs():
    st = stored(ep("101", state="offline", since=-300, reason="unreachable"), *OFFICE[1:], sites={A: "some_offline", B: "ok"},
                problems=[problem("phone_offline", "endpoint:e101", site=A, since=-300),
                          problem("trunk_trouble", "trunk:t1", since=-100)])
    _ln, annex = line(org(st=st, sites=((B, "Annex"),)), T0)
    assert (annex["summary"], annex["phones"]["total"], annex["phones"]["offline"]) == ("2 of 2 phones online · outside calls are not getting "
                                                                                       "through", 2, 0)
    assert [p["kind"] for p in annex["problems"]] == ["trunk_trouble"]       # with no site: everyone who views the phone system is told
    assert [s["id"] for s in annex["sites"]] == [B]
    _ln, whole = line(org(st=st), T0)
    assert [p["kind"] for p in whole["problems"]] == ["trunk_trouble", "phone_offline"] and whole["open"] == 2


def test_outside_calls_down_only_from_the_customers_problem_and_unknown_while_it_cant_be_seen():
    trouble = problem("trunk_trouble", "trunk:t1", since=-100)
    assert line(org(st=stored(*OFFICE, problems=[trouble])), T0)[1]["calling"] == "down"
    assert line(org(st=stored(*OFFICE, problems=[replace(trouble, cleared_at=at(-5))])), T0)[1]["calling"] == "ok"
    staff_row = replace(trouble, audience="staff")      # never read for a line (reads.py reads customer rows), and never told if it were
    assert line(org(st=stored(*OFFICE, problems=[staff_row])), T0)[1]["calling"] == "ok"
    stale = stored(*OFFICE, live_at=at(-200))
    _ln, row = line(org(st=stale), T0)
    assert (row["view"], row["calling"], row["phones"]) == ("stale", "unknown", {"online": None, "offline": None, "unknown": None, "total": 5,
                                                                                  "no_phone": 0})
    assert row["state"] == "unknown"
    _ln, row = line(org(st=stored(*OFFICE, problems=[trouble], live_at=at(-200))), T0)
    assert row["calling"] == "down"                     # still open: said even while the phones can't be seen


def test_before_the_monitor_reads_and_before_the_phone_system_is_published():
    _ln, row = line(org(st=Stored()), T0)
    assert (row["state"], row["summary"], row["view"], row["calling"]) == ("ok", "Phone system up to date (version 3) · phones not monitored yet",
                                                                           "none", "unknown")
    assert row["phones"]["online"] is None and row["phones"]["total"] == 0
    _ln, row = line(org(published=False, base=("unknown", "Being set up"), phone_system={"status": "new", "version": None}), T0)
    assert (row["state"], row["summary"], row["view"], row["phones"], row["calling"], row["problems"]) == (
        "unknown", "Being set up", None, None, None, [])
    _ln, row = line(org(published=False, base=("unknown", "No phone system yet"), phone_system=None, st=Stored()), T0)
    assert (row["phone_system"], row["summary"]) == (None, "No phone system yet")


def test_the_engine_down_and_photonvox_unable_to_see_say_so_without_counts():
    _ln, row = line(org(st=stored(*OFFICE, instance="engine_down", instance_since=at(-60))), T0)
    assert (row["state"], row["summary"], row["view"], row["phones"]["online"]) == ("down", rules.CUSTOMER_ENGINE_WORDS, "engine_down", None)
    _ln, row = line(org(st=stored(*OFFICE, live_ok=False, instance="blind", instance_since=at(-200))), T0)
    assert (row["view"], row["phones"]["offline"], row["calling"]) == ("blind", None, "unknown")


# ---- the last change ----

def test_the_last_change_in_words():
    sites = dict(SITES)
    st = stored(*OFFICE)
    assert customers.change_words(Change(at(-60), "endpoint", "e101", "offline", "unreachable"), st, sites) == \
        "Person 101 (101): Offline: not answering pings"
    assert customers.change_words(Change(at(-60), "endpoint", "e101", "working"), st, sites) == "Person 101 (101): Working"
    nameless = stored(replace(OFFICE[0], name=""))
    assert customers.change_words(Change(at(-60), "endpoint", "e101", "unknown", "engine"), nameless, sites) == \
        "101: Being checked: the phone engine is reconnecting phones"
    assert customers.change_words(Change(at(-60), "endpoint", "gone", "removed"), st, sites) == "A phone: Removed from the phone system"
    assert customers.change_words(Change(at(-60), "site", A, "outage"), st, sites) == "Main office: Lost its connection"
    assert customers.change_words(Change(at(-60), "site", "elsewhere", "ok"), st, sites) == "A site: All phones online"
    assert customers.change_words(Change(at(-60), "site", A, "brand_new"), st, sites) == "Main office: brand_new"
    assert set(customers.SITE_CHANGE) == set(rules.SITE_STATES)         # every state the rules give a site has its words
    _ln, row = line(org(change=Change(at(-60), "site", B, "ok")), T0)
    assert row["last_change"] == {"at": "2026-12-14T14:59:00Z", "words": "Annex: All phones online"}


# ---- the staff-only fields ----

def test_staff_get_the_engine_and_the_carrier_gateways_own_state_and_nobody_else_does():
    o = org(access=None, instance={"id": "i1", "name": "colo-a", "state": "ok"}, carrier={"state": "some_down", "since": "2026-12-14T14:50:00Z"})
    _ln, row = line(o, T0, staff=True)
    assert (row["instance"], row["carrier"]) == ({"id": "i1", "name": "colo-a", "state": "ok"}, {"state": "some_down", "since": "2026-12-14T14:50:00Z"})
    assert row["access"] is None and row["calling"] == "ok"         # one gateway of two down: failed over, staff's alone
    _ln, row = line(o, T0)
    assert not STAFF_ONLY & set(row)
    _ln, row = line(org(), T0, staff=True)
    assert (row["instance"], row["carrier"]) == (None, None)


# ---- every line, and the totals ----

def test_problems_first_the_demo_last_and_left_out_of_the_totals():
    down = stored(*OFFICE, instance="engine_down", instance_since=at(-60))
    some = stored(ep("101", state="offline", since=-300, reason="unreachable"), *OFFICE[1:], sites={A: "some_offline", B: "ok"},
                  problems=[problem("phone_offline", "endpoint:e101", site=A, since=-300)])
    two = stored(ep("101", state="offline", since=-300, reason="unreachable"), *OFFICE[1:], sites={A: "some_offline", B: "ok"},
                 problems=[problem("phone_offline", "endpoint:e101", site=A, since=-300), problem("trunk_trouble", "trunk:t1", since=-60)])
    stale = stored(*OFFICE, live_at=at(-200))
    orgs = [org("t-ok", "Alder Inc"), org("t-demo", "Demo Church", st=down, demo=True), org("t-stale", "Elm Street", st=stale),
            org("t-some", "birch co", st=some), org("t-down", "Zinnia LLC", st=down), org("t-none", "Fir & Co", published=False,
                                                                                         base=("unknown", "No phone system yet"), phone_system=None,
                                                                                         st=Stored()),
            org("t-two", "Cedar Works", st=two)]
    out = answer(orgs, T0)
    assert [r["id"] for r in out["customers"]] == ["t-two", "t-down", "t-some", "t-stale", "t-none", "t-ok", "t-demo"]
    demo = out["customers"][-1]
    assert (demo["demo"], demo["state"]) == (True, "down")
    t = out["totals"]
    assert (t["organizations"], t["phone_systems"], t["demo"], t["down"], t["attention"], t["problems"]) == (6, 5, 1, 2, 1, 3)
    assert (t["online"], t["total"]) == (13, 15)                    # the ones whose phones can be seen: Alder, birch co, Cedar Works
    assert (t["state"], t["summary"]) == ("down", "3 of 5 phone systems need attention · 13 of 15 phones online across 6 organizations")
    assert out["as_of"] == "2026-12-14T15:00:00Z"


def test_the_totals_with_nothing_known_and_with_nothing_at_all():
    out = answer([org(st=Stored())], T0)
    assert (out["totals"]["online"], out["totals"]["total"]) == (None, None)
    assert out["totals"]["summary"] == "1 phone system up to date across 1 organization · phones not monitored yet"
    out = answer([org(demo=True)], T0)
    assert (out["totals"]["organizations"], out["totals"]["demo"], out["totals"]["summary"]) == (0, 1, "No organizations in PhotonVox")
    assert answer([], T0) == {"as_of": "2026-12-14T15:00:00Z", "customers": [], "totals": {
        "organizations": 0, "phone_systems": 0, "down": 0, "attention": 0, "problems": 0, "online": None, "total": None, "demo": 0,
        "state": "unknown", "summary": "No organizations in PhotonVox"}}
    assert customers.LINE_STATES == tuple(pane.RANK)[:2] + ("unknown", "ok") and set(customers.CALLING) == {"ok", "down", "unknown"}
