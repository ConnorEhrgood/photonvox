"""FusionPBX's standard features added to a domain that lacks them, guarded (app/engine/features.py), against a database shaped like FusionPBX's
(tests/api/fpbx.py): a domain holding a phone system and FusionPBX's own `recordings` (as HUEPC holds), another domain beside it. The rows
the domain lacks, never the EXCLUDED ones; nothing else changed anywhere; the backup first; the conflicts; the undo; the retry. Against the
restored copy of the live engine, with calls: engine/scratch/huepc_proof.py (docs/ENGINE.md)."""
from __future__ import annotations

import io
import json

import pytest
from sqlalchemy import text

from app.engine import defaults, domains, features, fusionpbx, writer
from app.engine.fusionpbx import Target
from tests.api.test_engine_domains import GW, OPS, OTHER, Agent as DomainAgent, eng  # noqa: F401 - eng is a fixture
from tests.api.test_phone_system import built  # noqa: F401 - a fixture
from tests.unit.test_compiler import plan

HUE = "0b5e8c1a-0000-4000-8000-0000000000e1"
NAME = plan()["domain"]                     # the phone system's rows name it in their contexts
PS2 = "0b5e8c1a-0000-4000-8000-000000000002"
RECORDINGS = "430737df-5385-42d1-b933-22600d3fb79e"
FOREIGN_RECORDINGS = "0b5e8c1a-0000-4000-8000-00000000f732"


class Agent(DomainAgent):
    """vox-agent 0.4.0 for this operation: status, backup and the cache. `cache_fails` counts how many cache clears fail from now;
    `meanwhile` runs at the first cache clear (a change by someone else between the commit and the last look)."""

    def __init__(self, ops=("status", "cache/delete", "backup"), version="5.5.12"):
        super().__init__(list(ops), version)
        self.cache_fails, self.meanwhile, self.cleared = 0, None, []

    def clear_cache(self, entries):
        self.calls.append(("cache", list(entries)))
        if self.meanwhile:
            m, self.meanwhile = self.meanwhile, None
            m()
        if self.cache_fails:
            self.cache_fails -= 1
            raise RuntimeError("agent lost")
        self.cleared += list(entries)


@pytest.fixture()
def hue(eng):
    """HUEPC's shape: a phone system's rows (no numbers: the other domain answers the sample's), FusionPBX's recordings under its own id."""
    b = fusionpbx.build(plan(), Target(PS2, HUE, GW))
    b.rows["v_destinations"] = []
    contract = defaults.contract_for("5.5.12")
    rec = next(d for d in contract["dialplans"] if d["row"]["app_uuid"] == RECORDINGS)
    with eng.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": HUE, "n": NAME})
        writer.write(c, b, HUE)
        row = {**{k: (v.replace(defaults.DOMAIN_NAME, NAME).replace(defaults.DIALPLAN_UUID, FOREIGN_RECORDINGS).replace(defaults.PIN, "12345678")
                      if isinstance(v, str) else v) for k, v in rec["row"].items()}, "dialplan_uuid": FOREIGN_RECORDINGS, "domain_uuid": HUE}
        domains._insert(c, "v_dialplans", [row])
    return eng


def own(e, leave_out=()):
    with e.connect() as c:
        return features.own(c, HUE, list(leave_out))


def others(e):
    with e.connect() as c:
        return domains.fingerprint(c, HUE)[0]


def standard(e):
    with e.connect() as c:
        return {r.dialplan_name: r for r in c.execute(text("select dialplan_uuid, dialplan_name, app_uuid, dialplan_enabled from v_dialplans "
                                                           "where domain_uuid = :d and app_uuid is not null"), {"d": HUE})
                if str(r.app_uuid) in {d["row"]["app_uuid"] for d in defaults.contract_for("5.5.12")["dialplans"]}}


def count(e, table, domain=HUE):
    with e.connect() as c:
        return c.execute(text(f"select count(*) from {table} where domain_uuid = :d"), {"d": domain}).scalar()


# ---- adding ----

def test_the_domain_gets_exactly_the_standard_dial_plans_it_lacks_and_nothing_else_changes(hue):
    a, before, mine, dps = Agent(), others(hue), own(hue), count(hue, "v_dialplans")
    r = features.add(hue, a, HUE, NAME)
    assert r.outcome == "added" and r.changed == [] and r.backup["file"].endswith(f"-pre-features-{NAME}.dump")
    assert [s["step"] for s in r.steps] == ["allowed", "backup", "written", "cache cleared"]
    assert a.calls == ["status", ("backup", f"pre-features-{NAME}"), ("cache", [f"dialplan.{NAME}"])]       # the backup before any write
    assert r.steps[2]["dialplans"] == 22 and r.steps[2]["details"] == 178 and "recordings" not in r.steps[2]["names"]
    assert count(hue, "v_dialplans") == dps + 22 and others(hue) == before
    added = {d["dialplan_uuid"] for d in defaults.build(defaults.contract_for("5.5.12"), HUE, NAME).dialplans}
    assert own(hue, sorted(added) + [d["dialplan_detail_uuid"] for d in defaults.build(defaults.contract_for("5.5.12"), HUE, NAME).details]) == mine
    got = standard(hue)
    assert len(got) == 23 and str(got["recordings"].dialplan_uuid) == FOREIGN_RECORDINGS          # FusionPBX's own row left as it was
    assert not {str(x.app_uuid) for x in got.values()} & set(defaults.EXCLUDED)                      # never eavesdrop, intercept, ...
    assert got["valet_park"].dialplan_enabled is True and got["disa"].dialplan_enabled is False      # on and off as FusionPBX adds them
    with hue.connect() as c:                                                                         # read back: the contract's rows exactly
        dps_, dets = domains._rows(c, HUE)
        mine_now = [d for d in dps_ if str(d["dialplan_uuid"]) in added]
        found = defaults.normalize(mine_now, [d for d in dets if str(d["dialplan_uuid"]) in {str(x["dialplan_uuid"]) for x in mine_now}], HUE, NAME)
    want = features.lacking(defaults.contract_for("5.5.12"), [{"app_uuid": RECORDINGS}])
    assert defaults.compare(found, want) == [] and json.loads(json.dumps(r.as_dict()))["outcome"] == "added"


def test_running_it_again_writes_nothing(hue):
    features.add(hue, Agent(), HUE, NAME)
    a, before, mine = Agent(), others(hue), own(hue)
    r = features.add(hue, a, HUE, NAME)
    assert r.outcome == "already added" and a.calls == ["status"] and others(hue) == before and own(hue) == mine


def test_a_domain_with_every_standard_dial_plan_of_its_own_has_nothing_to_add(hue):
    rows = defaults.build(features.lacking(defaults.contract_for("5.5.12"), [{"app_uuid": RECORDINGS}]), HUE, NAME)
    for d in rows.dialplans:            # as FusionPBX's --defaults writes them: ids of its own
        d["dialplan_uuid"] = d["dialplan_uuid"][:-4] + "beef"
    with hue.begin() as c:
        domains._insert(c, "v_dialplans", rows.dialplans)
    a = Agent()
    assert features.add(hue, a, HUE, NAME).outcome == "nothing to add" and a.calls == ["status"]
    assert features.remove(hue, a, HUE, NAME).outcome == "not there"                    # and none of them is PhotonVox's to remove


# ---- refused before anything is written ----

@pytest.mark.parametrize("agent,reason", [
    (Agent(ops=["status", "cache/delete", "check"]), "does not allow changing a domain's standard features (its VOX_AGENT_OPERATIONS lacks backup)"),
    (Agent(ops=["status", "backup"]), "lacks cache/delete"),
    (Agent(version="5.5.13"), "no reviewed new-domain contract for FusionPBX 5.5.13"),
])
def test_an_engine_that_does_not_allow_it_is_refused(hue, agent, reason):
    before, dps = others(hue), count(hue, "v_dialplans")
    for op in (features.add, features.remove, features.preview):
        with pytest.raises(domains.Refused, match=reason.replace("(", r"\(").replace(")", r"\)")):
            op(hue, agent, HUE, NAME)
    assert others(hue) == before and count(hue, "v_dialplans") == dps and not any(isinstance(c, tuple) for c in agent.calls)


def test_a_domain_that_is_not_there_or_not_by_that_name_is_refused(hue):
    for d, n, why in ((OTHER, NAME, "is another domain's"), (HUE, "renamed.example.test", "is '.*' on the engine"),
                      ("0b5e8c1a-0000-4000-8000-0000000000e9", "gone.example.test", "not on this engine")):
        with pytest.raises(domains.Refused, match=why):
            features.add(hue, Agent(), d, n)
        with pytest.raises(domains.Refused, match=why):
            features.remove(hue, Agent(), d, n)


def test_a_code_the_domain_already_answers_is_a_conflict_and_nothing_is_written(hue):
    with hue.begin() as c:
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_number, dialplan_order, "
                       "dialplan_enabled, dialplan_xml) values ('0b5e8c1a-0000-4000-8000-00000000e925', :d, :n, 'wake the pastor', '*925', 300, true, "
                       "'<extension/>')"), {"d": HUE, "n": NAME})
    a, dps = Agent(), count(hue, "v_dialplans")
    with pytest.raises(domains.Refused, match=r"1 conflict\(s\) with what the domain does now, nothing written: wake-up would answer \*925") as e:
        features.add(hue, a, HUE, NAME)
    assert e.value.report.steps[-1] == {"step": "conflicts", "found": ["wake-up would answer *925, which is dial plan wake the pastor's"]}
    assert count(hue, "v_dialplans") == dps and a.calls == ["status"]                  # no backup either
    p = features.preview(hue, Agent(), HUE, NAME)
    assert p["conflicts"] == e.value.report.steps[-1]["found"] and len(p["add"]) == 22 and p["already_there"] == ["recordings"]


def test_a_domain_changed_while_it_was_backed_up_is_refused(hue):
    a, real = Agent(), Agent.backup

    def backup(self, label):                    # someone adds wake-up by hand while the backup runs
        with hue.begin() as c:
            c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, app_uuid, dialplan_name, dialplan_context, dialplan_enabled) "
                           "values ('0b5e8c1a-0000-4000-8000-00000000e926', :d, 'e27abe68-41c0-4188-bb0f-67d93de0c610', 'wake-up', :n, true)"),
                      {"d": HUE, "n": NAME})
        return real(self, label)
    a.backup = backup.__get__(a)
    with pytest.raises(domains.Refused, match=r"rolled back, nothing written: the domain's dial plans changed since they were read"):
        features.add(hue, a, HUE, NAME)
    assert set(standard(hue)) == {"recordings", "wake-up"}


def test_an_agent_that_cannot_back_up_is_refused(hue):
    a = Agent()
    a.fail = {"backup"}
    with pytest.raises(domains.Refused, match=r"the backup failed \(RuntimeError\): nothing was written"):
        features.add(hue, a, HUE, NAME)
    assert len(standard(hue)) == 1


# ---- the guard: rolled back ----

def test_a_write_that_would_touch_another_domain_or_this_ones_other_rows_is_rolled_back(hue, monkeypatch):
    real, before, mine = domains._insert, others(hue), own(hue)
    for where, why in ((OTHER, "would have changed 1 other row group"), (HUE, "would have changed 1 other row group")):
        def leaky(conn, table, rows, where=where):
            real(conn, table, rows)
            if table == "v_dialplans":       # a bug that also writes elsewhere: the second fingerprint sees it
                conn.execute(text("update v_extensions set effective_caller_id_name = 'x' where domain_uuid = :o"), {"o": where})
        monkeypatch.setattr(features, "_insert", leaky)
        with pytest.raises(domains.Refused, match=f"rolled back, nothing written: writing them {why}") as e:
            features.add(hue, Agent(), HUE, NAME)
        assert e.value.report.changed[0]["domain"] == where
    assert others(hue) == before and own(hue) == mine and len(standard(hue)) == 1


def test_rows_that_do_not_read_back_as_the_contract_are_rolled_back(hue, monkeypatch):
    monkeypatch.setattr(defaults, "compare", lambda found, contract: ["wake-up: dialplan_xml differ"])
    with pytest.raises(domains.Refused, match="read back, the rows are not the contract's: wake-up: dialplan_xml differ"):
        features.add(hue, Agent(), HUE, NAME)
    assert len(standard(hue)) == 1


def test_an_engine_that_refuses_the_write_rolls_it_back(hue):
    with hue.begin() as c:
        c.execute(text("alter table v_dialplan_details drop column dialplan_detail_break"))
    with pytest.raises(domains.Refused, match=r"the engine refused the write \(ProgrammingError\)"):
        features.add(hue, Agent(), HUE, NAME)
    assert len(standard(hue)) == 1


def test_a_login_that_cannot_read_what_it_writes_is_refused_and_tables_it_cannot_read_are_left_out(hue, monkeypatch):
    real = domains.readable
    monkeypatch.setattr(features, "readable", lambda conn, t: [] if t == "v_ring_groups" else real(conn, t))
    assert "v_ring_groups" not in own(hue) and "v_dialplans" in own(hue)
    monkeypatch.setattr(features, "fingerprint", lambda conn, d: ({}, ["v_dialplans"]))
    with pytest.raises(domains.Refused, match="cannot read v_dialplans, so the guard cannot see them"):
        features.add(hue, Agent(), HUE, NAME)
    assert len(standard(hue)) == 1


# ---- after the commit: undone ----

def test_a_cache_that_is_not_cleared_after_the_write_gets_it_undone(hue):
    a, before, mine = Agent(), others(hue), own(hue)
    a.cache_fails = 1
    with pytest.raises(domains.Undone, match=r"undone: the step after the write failed \(RuntimeError\)") as e:
        features.add(hue, a, HUE, NAME)
    assert [s["step"] for s in e.value.report.steps][-2:] == ["after the write", "undone"] and e.value.report.outcome == "undone"
    assert others(hue) == before and own(hue) == mine and len(standard(hue)) == 1
    assert features.add(hue, Agent(), HUE, NAME).outcome == "added"                 # and a retry adds them


def test_a_change_meanwhile_gets_it_undone_and_named(hue):
    a = Agent()

    def meanwhile():
        with hue.begin() as c:
            c.execute(text("update v_voicemails set voicemail_description = 'edited' where domain_uuid = :o"), {"o": OTHER})
    a.meanwhile = meanwhile
    with pytest.raises(domains.Undone, match=r"1 row group\(s\) changed while the features were added") as e:
        features.add(hue, a, HUE, NAME)
    assert [(c["table"], c["domain"]) for c in e.value.report.changed] == [("v_voicemails", OTHER)] and len(standard(hue)) == 1
    a = Agent()

    def mine_meanwhile():
        with hue.begin() as c:
            c.execute(text("update v_voicemails set voicemail_description = 'edited' where domain_uuid = :d"), {"d": HUE})
    a.meanwhile = mine_meanwhile
    with pytest.raises(domains.Undone) as e:
        features.add(hue, a, HUE, NAME)
    assert [(c["table"], c["domain"]) for c in e.value.report.changed] == [("v_voicemails", HUE)]


def test_an_undo_whose_cache_is_not_cleared_is_undone_and_names_the_entry(hue):
    """The review of 2026-12-12: the delete commits before the cache is cleared; a cache that fails then (vox-agent away: the likely cause of
    the first failure too) leaves the rows gone, so the outcome is "undone", naming the cache entry, never "stuck" with a database restore."""
    a, before, mine = Agent(), others(hue), own(hue)
    a.cache_fails = 2
    with pytest.raises(domains.Undone, match=f"the rows are deleted, but the dial plan cache was not cleared: clear dialplan.{NAME}") as e:
        features.add(hue, a, HUE, NAME)
    assert e.value.report.outcome == "undone" and [s["step"] for s in e.value.report.steps][-3:] == ["after the write", "undone", "cache not cleared"]
    assert e.value.report.steps[-1]["entry"] == f"dialplan.{NAME}" and others(hue) == before and own(hue) == mine and len(standard(hue)) == 1
    b = Agent()                                                             # the same after a change meanwhile: its undo's cache fails

    def first():
        with hue.begin() as c:
            c.execute(text("update v_voicemails set voicemail_description = 'edited' where domain_uuid = :o"), {"o": OTHER})

        def second():
            b.cache_fails = 1
        b.meanwhile = second
    b.meanwhile = first
    with pytest.raises(domains.Undone, match="changed while the features were added.*cache was not cleared") as e:
        features.add(hue, b, HUE, NAME)
    assert len(standard(hue)) == 1


def test_an_undo_that_cannot_delete_is_stuck_and_never_sends_the_operator_to_the_backup_first(hue, monkeypatch):
    a = Agent()
    a.cache_fails = 1
    monkeypatch.setattr(features, "_delete", lambda *x: (_ for _ in ()).throw(RuntimeError("grant")))
    with pytest.raises(domains.Stuck, match="could not be deleted again: run remove-standard-features") as e:
        features.add(hue, a, HUE, NAME)
    assert e.value.report.outcome == "stuck" and e.value.report.steps[-1]["step"] == "undo failed" and "backup" not in e.value.report.reason
    assert len(standard(hue)) == 23


# ---- the undo (remove-standard-features) ----

def test_removed_again_the_domain_is_as_it_was(hue):
    before, mine, dps = others(hue), own(hue), count(hue, "v_dialplans")
    features.add(hue, Agent(), HUE, NAME)
    a = Agent()
    r = features.remove(hue, a, HUE, NAME)
    assert r.outcome == "removed" and [s["step"] for s in r.steps] == ["backup", "removed", "cache cleared"] and r.steps[1]["dialplans"] == 22
    assert a.calls == ["status", ("backup", f"pre-features-off-{NAME}"), ("cache", [f"dialplan.{NAME}"])]
    assert others(hue) == before and own(hue) == mine and count(hue, "v_dialplans") == dps
    assert features.remove(hue, Agent(), HUE, NAME).outcome == "not there"


def test_an_excluded_dial_plan_under_photonvoxs_id_is_removed_too(hue):
    """A domain add-domain added before 2026-12-12 holds eavesdrop and the rest under PhotonVox's ids."""
    rows = defaults.build(defaults.contract_for("5.5.12"), HUE, NAME)
    eaves = [d for d in rows.dialplans if d["dialplan_name"] == "eavesdrop"]
    with hue.begin() as c:
        domains._insert(c, "v_dialplans", eaves)
        domains._insert(c, "v_dialplan_details", [d for d in rows.details if d["dialplan_uuid"] == eaves[0]["dialplan_uuid"]])
    assert features.remove(hue, Agent(), HUE, NAME).steps[-2]["dialplans"] == 1 and "eavesdrop" not in standard(hue)


def test_a_removal_that_would_take_more_than_photonvoxs_rows_is_rolled_back(hue, monkeypatch):
    features.add(hue, Agent(), HUE, NAME)
    park = str(standard(hue)["valet_park"].dialplan_uuid)
    with hue.begin() as c:            # a detail a person added to one of them
        c.execute(text("insert into v_dialplan_details (dialplan_detail_uuid, dialplan_uuid, domain_uuid, dialplan_detail_tag) "
                       "values ('0b5e8c1a-0000-4000-8000-00000000d001', :p, :d, 'action')"), {"p": park, "d": HUE})
    with pytest.raises(domains.Refused, match="rolled back, nothing removed: removing them would have changed other rows"):
        features.remove(hue, Agent(), HUE, NAME)
    assert len(standard(hue)) == 23
    with hue.begin() as c:
        c.execute(text("delete from v_dialplan_details where dialplan_detail_uuid = '0b5e8c1a-0000-4000-8000-00000000d001'"))
    monkeypatch.setattr(features, "_delete", lambda *a: (_ for _ in ()).throw(RuntimeError("grant")))
    with pytest.raises(domains.Refused, match=r"rolled back, nothing removed: the engine refused \(RuntimeError\)"):
        features.remove(hue, Agent(), HUE, NAME)
    a = Agent()
    a.fail = {"backup"}
    with pytest.raises(domains.Refused, match="the backup failed .RuntimeError.: nothing was removed"):
        features.remove(hue, a, HUE, NAME)
    assert len(standard(hue)) == 23


def test_a_removal_whose_cache_is_not_cleared_is_stuck_with_the_rows_gone(hue):
    features.add(hue, Agent(), HUE, NAME)
    a = Agent()
    a.cache_fails = 1
    with pytest.raises(domains.Stuck, match=r"removed, but the engine's dial plan cache was not cleared \(RuntimeError\)"):
        features.remove(hue, a, HUE, NAME)
    assert len(standard(hue)) == 1


# ---- the dry run and the operator's commands ----

def test_the_dry_run_lists_what_would_be_added_what_never_is_and_why(hue):
    p = features.preview(hue, Agent(), HUE, NAME)
    assert p["fusionpbx"] == "5.5.12" and p["details"] == 178 and p["photonvox_added_before"] == 0 and p["conflicts"] == []
    assert [x["name"] for x in p["add"]][:3] == ["domain-variables", "call-limit", "call_block"] and len(p["add"]) == 22
    assert {x["name"] for x in p["excluded"]} == {n for n, _k, _w in defaults.EXCLUDED.values()}
    assert {x["why"] for x in p["excluded"] if x["name"] in ("eavesdrop", "intercept-ext", "group-intercept")} == {defaults.LISTEN_IN}
    assert any(x.startswith("domain-variables (order 20) runs before") for x in p["before_the_routes"])
    assert len(standard(hue)) == 1                                                      # reads only


def test_the_operator_adds_and_removes_the_standard_features_and_it_is_audited(client, world, built, eng):  # noqa: F811
    from sqlalchemy import select

    from app import manage
    from app.db import SystemSession
    from app.models import AuditLog
    from tests.api.test_phone_system import ps_row

    ps, a = ps_row(world), Agent(ops=OPS)

    def run_(*args, agent=None):
        o = io.StringIO()
        rc = manage.main(list(args), io.StringIO(), o, lambda i: (eng, agent or a))
        return rc, json.loads(o.getvalue())

    assert run_("add-domain", world.a)[1]["outcome"] == "created"                     # a domain PhotonVox added has them already
    rc, out = run_("add-standard-features", world.a)
    assert rc == 0 and out["outcome"] == "already added" and count(eng, "v_dialplans", str(ps.domain_uuid)) == 23
    rc, out = run_("remove-standard-features", world.a)                               # they are add-domain's: never removed this way
    assert rc == 1 and out["outcome"] == "refused" and "made by add-domain" in out["reason"] and count(eng, "v_dialplans", str(ps.domain_uuid)) == 23
    with eng.begin() as c:                                                             # a domain made by hand, then (as HUEPC's)
        c.execute(text("update v_domains set domain_description = 'hand-built' where domain_uuid = :d"), {"d": str(ps.domain_uuid)})
    rc, out = run_("remove-standard-features", world.a)
    assert rc == 0 and out["outcome"] == "removed" and count(eng, "v_dialplans", str(ps.domain_uuid)) == 0
    rc, dry = run_("standard-features", world.a)
    assert rc == 0 and len(dry["add"]) == 23 and dry["conflicts"] == [] and dry["domain"] == ps.domain_name
    rc, out = run_("add-standard-features", world.a)
    assert rc == 0 and out["outcome"] == "added" and count(eng, "v_dialplans", str(ps.domain_uuid)) == 23
    rc, out = run_("remove-standard-features", world.a, agent=Agent(version="9.9.9"))
    assert rc == 1 and out["outcome"] == "refused" and "FusionPBX 9.9.9" in out["reason"]
    stuck = Agent(ops=OPS)
    stuck.cache_fails = 1
    rc, out = run_("remove-standard-features", world.a, agent=stuck)
    assert rc == 3 and out["outcome"] == "stuck"
    rc, out = run_("standard-features", world.a, agent=Agent(ops=["status"]))
    assert rc == 1 and out["outcome"] == "refused"
    with SystemSession() as s:
        events = s.execute(select(AuditLog).where(AuditLog.action.in_(("phone_system.add_standard_features", "phone_system.remove_standard_features")))
                           .order_by(AuditLog.id)).scalars().all()
        assert [(e.action.split(".")[1], e.detail["outcome"]) for e in events] == [
            ("add_standard_features", "already added"), ("remove_standard_features", "refused"), ("remove_standard_features", "removed"),
            ("add_standard_features", "added"),
            ("remove_standard_features", "refused"), ("remove_standard_features", "stuck")]
        assert events[2].detail["backup"].endswith(".dump") and events[0].actor_label == manage.OPERATOR


def test_a_domain_listed_as_made_by_photonvox_keeps_its_standard_dial_plans(hue):
    """remove-standard-features never takes add-domain's rows (the same ids): known by the domain's row or by the scoped role's list."""
    features.add(hue, Agent(), HUE, NAME)
    with hue.begin() as c:
        c.execute(text("create table photonvox_managed_domain (domain_uuid uuid primary key, kind text not null)"))
        c.execute(text("insert into photonvox_managed_domain values (:d, 'adopted')"), {"d": HUE})
    assert features.remove(hue, Agent(), HUE, NAME).outcome == "removed"            # adopted (HUEPC): its features are add-standard-features'
    features.add(hue, Agent(), HUE, NAME)
    with hue.begin() as c:
        c.execute(text("update photonvox_managed_domain set kind = 'created' where domain_uuid = :d"), {"d": HUE})
    with pytest.raises(domains.Refused, match="made by add-domain"):
        features.remove(hue, Agent(), HUE, NAME)
    assert len(standard(hue)) == 23


def test_a_conflict_that_appears_during_the_backup_is_refused_inside_the_write(hue):
    """The review of 2026-12-12: conflicts are read again inside the write's transaction, so a code added during the backup is seen."""
    a, real = Agent(), Agent.backup

    def backup(self, label):                    # someone makes extension *925's dial plan by hand while the backup runs
        with hue.begin() as c:
            c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_number, dialplan_order, "
                           "dialplan_enabled, dialplan_xml) values ('0b5e8c1a-0000-4000-8000-00000000e927', :d, :n, 'wake the pastor', '*925', "
                           "300, true, '<extension/>')"), {"d": HUE, "n": NAME})
        return real(self, label)
    a.backup = backup.__get__(a)
    with pytest.raises(domains.Refused, match=r"rolled back, nothing written: 1 conflict\(s\) appeared since they were read: wake-up would answer \*925") as e:
        features.add(hue, a, HUE, NAME)
    assert e.value.report.steps[-1]["step"] == "conflicts" and len(standard(hue)) == 1


def test_a_global_dial_plan_the_new_ones_would_shadow_is_a_conflict(hue):
    with hue.begin() as c:
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_order, dialplan_enabled, "
                       "dialplan_xml) values (gen_random_uuid(), null, 'global', 'global wake', 900, true, '<extension name=\"w\"><condition "
                       "field=\"destination_number\" expression=\"^\\*925$\"><action application=\"lua\" data=\"w.lua\"/></condition></extension>')"))
    p = features.preview(hue, Agent(), HUE, NAME)
    assert p["conflicts"] == ["wake-up (order 440) would take *925, which the engine's global global wake (order 900) answers"]
