"""The all-customers level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP9): one line per organization a person reaches with
`vox.phone_system.view`, for an integrator's Customers list, and the same lines for every organization on Platform's Organizations tab
(Photon staff). Pure: no I/O and no clock (`now` is given); app/routes/monitor.py reads the rows (as the person, so row-level security is
the second line behind the reach it works out) and calls these. CRITICAL (tests/check_critical.py): this decides what an integrator, a
person limited to some sites and Photon staff are shown of each organization.

What a line says is the customer level's own (app/monitor/pane.py), so the list, the Dashboard, its nav badge and the suite's home line
(/v1/summary) agree:
- `state` and `summary`: pane.org_line, for the sites the person may view the phone system at (a person limited to some sites hears only
  of theirs; problems with no site, the engine's and the carrier's, reach everyone who views the phone system, as on the Dashboard).
- `phones`: the Phones card's counts (pane.phones). `online`, `offline` and `unknown` are null, never 0, while the snapshot can't be shown.
- `calling`: outside calls, as customers are told of them (decision 7): `down` while the organization's `trunk_trouble` is open (all of its
  carrier gateways down, or its last 3 outside calls failed), `ok` while the snapshot can be shown, else `unknown`. One carrier gateway of
  two down is failed over and Photon staff's alone: it never reaches this field.
- `problems`: the open customer problems at those sites and those with no site, the most urgent first (pane.troubles), and `open`, those not
  yet back to normal.
- `last_change`: the latest state change of a phone or a site there (status_event), in words.

The demo organization (`Tenant.demo`) is labeled and left out of `totals` (docs/DEMO.md), as /v1/summary leaves it out across
organizations. The lines are ordered problems first: down, attention, unknown (PhotonVox can't tell yet), then ok, the demo last.

**Staff-only fields** are in a line only when Photon staff ask for every organization (`staff=True`, Platform): the engine the phone system
runs on, its state as the monitor last judged it and how long ago it read the engine (`instance`, with `lag_s`: a stopped monitor leaves the
state it last judged), and the carrier gateways' own state (`carrier`: `up | some_down | down`, the rules' verdict after two reads, with
since). Nothing else in a line is staff's, and no staff problem (an engine's, an upstream's, PhotonVox unable to see) is ever in
one: those are on Platform's Instances tab.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from app.monitor import pane, phone_level
from app.monitor.pane import Stored

LINE_STATES = ("down", "attention", "unknown", "ok")
ORDER = {s: i for i, s in enumerate(LINE_STATES)}           # problems first; ok last (an integrator looks down the list for what needs a look)
CALLING = ("ok", "down", "unknown")
# A site's state change (status_event, subject site), in a few words.
SITE_CHANGE = {"none": "No phones monitored", "unknown": "Being checked", "outage": "Lost its connection",
               "phone_or_site": "A phone went offline", "some_offline": "Some phones offline", "ok": "All phones online"}
A_PHONE = "A phone"


@dataclass(frozen=True)
class Change:
    """The latest status_event of a phone or a site at the person's sites (never an engine's or a gateway's: those have no organization)."""
    at: datetime
    subject_type: str               # endpoint | site
    subject_id: str
    to_state: str
    detail: Optional[str] = None


@dataclass(frozen=True)
class Org:
    """One organization as the route read it for this person."""
    id: str
    name: str
    status: str                                      # the directory's: active | suspended
    slug: Optional[str] = None
    demo: bool = False
    access: Optional[Mapping[str, Any]] = None       # the person's own grant ({role, source, scope}); None: Photon staff with no grant there
    sites: Tuple[Tuple[str, str], ...] = ()          # (id, name): the sites the person may view the phone system at, in order
    base: Tuple[str, str] = ("unknown", "No phone system yet")     # the phone system's own state and words (routes/summary.py `_line`)
    published: bool = False
    phone_system: Optional[Mapping[str, Any]] = None  # {status, version}; None: no phone system yet
    stored: Stored = Stored()
    change: Optional[Change] = None
    # Staff only (Platform): the engine it runs on, and its carrier gateways' state as the rules judged them.
    instance: Optional[Mapping[str, Any]] = None     # {id, name, state, lag_s}
    carrier: Optional[Mapping[str, Any]] = None      # system_status.carrier: {state, since}


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def change_words(c: Change, stored: Stored, sites: Mapping[str, str]) -> str:
    """"Pat Pastor (101): Offline: not answering pings", "Main office: Lost its connection"."""
    if c.subject_type == "site":
        return f"{sites.get(c.subject_id, 'A site')}: {SITE_CHANGE.get(c.to_state, c.to_state)}"
    e = next((e for e in stored.endpoints if e.id == c.subject_id), None)
    who = (f"{e.name} ({e.extension})" if e.name else e.extension) if e is not None else A_PHONE
    return f"{who}: {phone_level.event_words(c.to_state, c.detail)}"


def calling(org: Org, shown: bool) -> Optional[str]:
    """Outside calls as customers are told of them; None before the phone system is published."""
    if not org.published:
        return None
    if any(p.kind == "trunk_trouble" and p.audience == "customer" and p.cleared_at is None for p in org.stored.problems):
        return "down"
    return "ok" if shown else "unknown"


def line(org: Org, now: datetime, staff: bool = False) -> Tuple[pane.Line, Dict[str, Any]]:
    """One organization's line (and the pane's Line it was made from, for the totals). `staff`: with the staff-only fields."""
    st, names = org.stored, dict(org.sites)
    ln = pane.org_line(org.base, org.published, True, st, org.sites, now)
    view = pane.view(st, now).state if org.published else None
    phones = None
    if org.published:
        card = pane.phones(st, org.sites, now)
        shown = view == "ok"
        phones = {"online": card["online"], "offline": len(card["offline"]) if shown else None, "unknown": card["unknown"],
                  "total": card["total"], "no_phone": card["no_phone"]}
    rows = pane.troubles(st, org.sites) if org.published else []
    out: Dict[str, Any] = {
        "id": org.id, "name": org.name, "slug": org.slug, "status": org.status, "demo": org.demo, "access": dict(org.access) if org.access else None,
        "state": ln.state, "summary": ln.summary, "view": view, "phone_system": dict(org.phone_system) if org.phone_system else None,
        "phones": phones, "calling": calling(org, view == "ok"),
        "problems": [{k: t[k] for k in ("id", "kind", "severity", "whose", "words", "since", "site_name", "cleared_at")} for t in rows],
        "open": sum(1 for t in rows if t["cleared_at"] is None),
        "sites": [{"id": sid, "name": names.get(sid, ""), "state": s, "summary": w} for sid, s, w in ln.sites],
        "last_change": {"at": _iso(org.change.at), "words": change_words(org.change, st, names)} if org.change else None,
    }
    if staff:
        out["instance"] = dict(org.instance) if org.instance else None
        out["carrier"] = dict(org.carrier) if org.carrier else None
    return ln, out


def _key(row: Mapping[str, Any]) -> Tuple[Any, ...]:
    return (row["demo"], ORDER[row["state"]], -row["open"], row["name"].casefold(), row["id"])


def answer(orgs: Sequence[Org], now: datetime, staff: bool = False) -> Dict[str, Any]:
    """Every line, problems first, and the totals across them, the demo organization left out (it is labeled `demo` in its line)."""
    made = [(o, *line(o, now, staff)) for o in orgs]
    counted = [(o, ln, row) for o, ln, row in made if not o.demo]
    systems = [ln for o, ln, _row in counted if o.phone_system is not None]
    state, summary = pane.across(systems, len(systems), len(counted))
    known = [row["phones"] for _o, _ln, row in counted if row["phones"] and row["phones"]["online"] is not None]
    rows: List[Dict[str, Any]] = sorted((row for _o, _ln, row in made), key=_key)
    return {
        "as_of": _iso(now),
        "customers": rows,
        "totals": {
            "organizations": len(counted), "phone_systems": len(systems),
            "down": sum(1 for _o, _ln, row in counted if row["state"] == "down"),
            "attention": sum(1 for _o, _ln, row in counted if row["state"] == "attention"),
            "problems": sum(row["open"] for _o, _ln, row in counted),
            "online": sum(p["online"] for p in known) if known else None, "total": sum(p["total"] for p in known) if known else None,
            "demo": len(made) - len(counted), "state": state, "summary": summary,
        },
    }
