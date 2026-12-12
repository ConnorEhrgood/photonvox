"""Adding a domain to an engine, guarded (app/engine/domains.py), against a database shaped like FusionPBX's (tests/api/fpbx.py): the
contract's rows for that domain only, in one transaction that proves no other domain changed; the backup first; the undo; the retry.
The same code against FusionPBX 5.5.12 itself, with the live engine's grants: engine/scratch/add-domain-proof.sh."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.engine import defaults, domains, fusionpbx, writer
from app.engine.fusionpbx import Target
from tests.api import fpbx
from tests.api.test_phone_system import built  # noqa: F401 - a fixture (an instance and a phone system on it)
from tests.unit.test_compiler import plan

NEW, NAME = "0b5e8c1a-0000-4000-8000-0000000000d0", "new.example.test"
OTHER, OTHER_NAME = "0b5e8c1a-0000-4000-8000-0000000000d9", "other.example.test"
PS = "0b5e8c1a-0000-4000-8000-000000000001"
GW = {"htc": "0b5e8c1a-0000-4000-8000-0000000000a1", "upstream-b": "0b5e8c1a-0000-4000-8000-0000000000a2"}
OPS = ["status", "cache/delete", "check", "live", "backup", "domain/add", "domain/remove"]


class Agent:
    """Plays vox-agent 0.4.0 for adding a domain; `fail` names an operation that fails, `then` runs after domain/add (a change elsewhere)."""

    def __init__(self, ops=OPS, version="5.5.12"):
        self.ops, self.version, self.calls, self.fail, self.then = ops, version, [], set(), None

    def status(self):
        self.calls.append("status")
        if "status" in self.fail:
            raise RuntimeError("down")
        return {"agent": "0.4.0", "fusionpbx": self.version, "operations": self.ops}

    def backup(self, label):
        self.calls.append(("backup", label))
        if "backup" in self.fail:
            raise RuntimeError("pg_dump failed")
        return {"file": f"20261212T000000Z-{label}.dump", "bytes": 4200000, "sha256": "ab" * 32, "seconds": 1.2, "tables": 119}

    def domain_add(self, name):
        self.calls.append(("add", name))
        if "add" in self.fail:
            raise RuntimeError("agent lost")
        if self.then:
            self.then()
        return {"domain": name, "added": True, "cleared": 0}

    def domain_remove(self, name):
        self.calls.append(("remove", name))
        if "remove" in self.fail:
            raise RuntimeError("agent lost")
        return {"domain": name, "removed": True, "cleared": 0}


def other_plan():
    """The sample phone system, in the other domain's name (its dial plans in that domain's context, as the writer requires)."""
    return {**plan(), "domain": OTHER_NAME}


@pytest.fixture()
def eng():
    e = fpbx.create()
    # Another phone system already on the engine (published by PhotonVox: every table has its rows), and a dial plan of no domain.
    with e.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": OTHER, "n": OTHER_NAME})
        writer.write(c, fusionpbx.build(other_plan(), Target(PS, OTHER, GW)), OTHER)
        c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_xml) "
                       "values (gen_random_uuid(), null, 'global', 'local_extension', '<extension/>')"))
    yield e
    fpbx.drop(e)


def count(e, table, domain=NEW):
    with e.connect() as c:
        return c.execute(text(f"select count(*) from {table} where domain_uuid = :d"), {"d": domain}).scalar()


def fp(e):
    with e.connect() as c:
        return domains.fingerprint(c, NEW)[0]


# ---- adding ----

def test_a_new_domain_gets_exactly_the_contracts_rows_after_a_backup_and_nothing_else_changes(eng):
    a, before = Agent(), fp(eng)
    r = domains.add(eng, a, NEW, NAME)
    assert r.outcome == "created" and r.changed == [] and r.backup["file"].endswith("-pre-add-new.example.test.dump")
    assert [s["step"] for s in r.steps] == ["allowed", "backup", "written", "agent told"]
    assert a.calls == ["status", ("backup", "pre-add-new.example.test"), ("add", NAME)]           # the backup before any write
    # FusionPBX's 32 standard dial plans but the 9 EXCLUDED (listen-in and the like: app/engine/defaults.py): 23 and their 186 details
    assert (count(eng, "v_domains"), count(eng, "v_dialplans"), count(eng, "v_dialplan_details")) == (1, 23, 186)
    with eng.connect() as c:
        apps = {str(a) for a in c.execute(text("select app_uuid from v_dialplans where domain_uuid = :d"), {"d": NEW}).scalars()}
    assert not apps & set(defaults.EXCLUDED) and len(apps) == 23
    assert sum(count(eng, t) for t in fusionpbx.TABLES if t not in ("v_dialplans", "v_dialplan_details")) == 0
    assert fp(eng) == before                                                    # every other domain, and the global rows, as they were
    with eng.connect() as c:
        row = c.execute(text("select domain_name, domain_enabled, domain_description from v_domains where domain_uuid = :d"), {"d": NEW}).one()
        assert tuple(row) == (NAME, True, "PhotonVox")
        w = defaults.wanted(defaults.contract_for("5.5.12"))
        assert domains.matches(c, defaults.build(w, NEW, NAME), w) == []
        assert c.execute(text("select count(*) from v_dialplans where domain_uuid = :d and insert_date is null"), {"d": NEW}).scalar() == 0
    assert json.loads(json.dumps(r.as_dict()))["outcome"] == "created"


def test_running_it_again_writes_nothing_and_tells_the_agent_again(eng):
    domains.add(eng, Agent(), NEW, NAME)
    # a person since switched wake-up off in the domain: still the domain this command added
    with eng.begin() as c:
        c.execute(text("update v_dialplans set dialplan_enabled = false where domain_uuid = :d and dialplan_name = 'wake-up'"), {"d": NEW})
    a, before = Agent(), fp(eng)
    r = domains.add(eng, a, NEW, NAME)
    assert r.outcome == "already added" and a.calls == ["status", ("add", NAME)] and fp(eng) == before and count(eng, "v_dialplans") == 23
    a.fail = {"add"}
    with pytest.raises(domains.Refused, match="telling its vox-agent failed"):
        domains.add(eng, a, NEW, NAME)


def test_the_first_publish_of_a_phone_system_adds_its_domain_the_guarded_way(eng):
    from app.engine import publish
    with eng.begin() as c:            # the other phone system was written from the same document: its numbers are not this one's to take
        c.execute(text("delete from v_destinations where domain_uuid = :o"), {"o": OTHER})
    a = Agent()
    a.clear_cache = lambda keys: a.calls.append(("cache", len(keys)))
    mine = Target("0b5e8c1a-0000-4000-8000-000000000002", NEW, GW)          # another phone system: its own row ids
    first = publish.publish(eng, a, plan(), mine)
    name = plan()["domain"]
    assert a.calls[:3] == ["status", ("backup", f"pre-add-{name}"), ("add", name)] and a.calls[3] == ("cache", len(first.cache))
    assert count(eng, "v_extensions") > 0 and count(eng, "v_dialplans") > 23
    with eng.connect() as c:          # the reach-in features are not there at all (EXCLUDED): the publish's switch finds nothing to switch
        assert c.execute(text("select count(*) from v_dialplans where domain_uuid = :d and dialplan_name in ('eavesdrop', 'intercept-ext', "
                              "'group-intercept')"), {"d": NEW}).scalar() == 0
    a.calls.clear()
    publish.publish(eng, a, plan(), mine, first.manifest)
    assert a.calls == [("cache", len(first.cache))]                                 # present: never added again


def test_a_first_publish_where_the_engine_does_not_allow_adding_writes_nothing(eng):
    from app.engine import publish
    with eng.begin() as c:
        c.execute(text("delete from v_destinations where domain_uuid = :o"), {"o": OTHER})
    with pytest.raises(domains.Refused, match="does not allow adding domains"):
        publish.publish(eng, Agent(ops=OPS[:4]), plan(), Target("0b5e8c1a-0000-4000-8000-000000000002", NEW, GW))
    assert count(eng, "v_domains") == 0 and count(eng, "v_extensions") == 0


# ---- refused before anything is written ----

@pytest.mark.parametrize("agent,reason", [
    (Agent(ops=["status", "cache/delete", "check"]), "does not allow adding domains (its VOX_AGENT_OPERATIONS lacks backup, domain/add, domain/remove)"),
    (Agent(ops=None), "does not allow adding domains"),
    (Agent(version="5.5.13"), "no reviewed new-domain contract for FusionPBX 5.5.13"),
    (Agent(version=None), "no reviewed new-domain contract for FusionPBX (unknown version)"),
])
def test_an_engine_that_does_not_allow_it_is_refused(eng, agent, reason):
    before = fp(eng)
    with pytest.raises(domains.Refused, match=reason.replace("(", r"\(").replace(")", r"\)")) as e:
        domains.add(eng, agent, NEW, NAME)
    assert e.value.report.outcome == "refused" and fp(eng) == before and count(eng, "v_domains") == 0
    assert not any(isinstance(c, tuple) for c in agent.calls)                   # no backup, nothing told


def test_an_agent_that_does_not_answer_or_cannot_back_up_is_refused(eng):
    a = Agent()
    a.fail = {"status"}
    with pytest.raises(domains.Refused, match="did not answer"):
        domains.add(eng, a, NEW, NAME)
    a.fail = {"backup"}
    with pytest.raises(domains.Refused, match="the backup failed .RuntimeError.: nothing was written"):
        domains.add(eng, a, NEW, NAME)
    assert count(eng, "v_domains") == 0 and ("add", NAME) not in a.calls


def test_a_name_or_id_already_used_otherwise_is_refused(eng):
    with pytest.raises(domains.Refused, match="is another domain's"):
        domains.add(eng, Agent(), NEW, OTHER_NAME.upper())
    with pytest.raises(domains.Refused, match="is 'other.example.test' on the engine"):
        domains.add(eng, Agent(), OTHER, NAME)
    with pytest.raises(domains.Refused, match="not as this command adds it .0 of the 23"):        # a domain that has rows of its own
        domains.add(eng, Agent(), OTHER, OTHER_NAME)


def test_an_empty_domain_row_is_filled_like_a_new_domain(eng):
    """Left by the old seeding when it failed, or by an undo whose login could not delete domains."""
    with eng.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": NEW, "n": NAME})
        assert domains.state(c, NEW, NAME) == "empty"
    r = domains.add(eng, Agent(), NEW, NAME)
    assert r.outcome == "created" and count(eng, "v_domains") == 1 and count(eng, "v_dialplans") == 23


# ---- the guard: rolled back ----

def test_a_write_that_would_touch_another_domain_is_rolled_back(eng, monkeypatch):
    real, before = domains._insert, fp(eng)

    def leaky(conn, table, rows):
        real(conn, table, rows)
        if table == "v_dialplans":       # a bug that also writes elsewhere: the second fingerprint sees it
            conn.execute(text("update v_extensions set effective_caller_id_name = 'x' where domain_uuid = :o"), {"o": OTHER})
    monkeypatch.setattr(domains, "_insert", leaky)
    with pytest.raises(domains.Refused, match="rolled back, nothing written: writing it would have changed 1 other") as e:
        domains.add(eng, Agent(), NEW, NAME)
    assert e.value.report.changed[0]["table"] == "v_extensions" and e.value.report.changed[0]["domain"] == OTHER
    assert fp(eng) == before and count(eng, "v_domains") == 0 and count(eng, "v_dialplans") == 0


def test_rows_that_do_not_read_back_as_the_contract_are_rolled_back(eng, monkeypatch):
    monkeypatch.setattr(domains, "matches", lambda conn, rows, contract: ["eavesdrop: dialplan_xml differ"])
    with pytest.raises(domains.Refused, match="read back, its rows are not the contract's: eavesdrop: dialplan_xml differ"):
        domains.add(eng, Agent(), NEW, NAME)
    assert count(eng, "v_domains") == 0


def test_an_engine_that_refuses_the_write_rolls_it_back(eng):
    with eng.begin() as c:
        c.execute(text("alter table v_dialplan_details drop column dialplan_detail_break"))
    with pytest.raises(domains.Refused, match=r"the engine refused the write \(ProgrammingError\)"):
        domains.add(eng, Agent(), NEW, NAME)
    assert count(eng, "v_domains") == 0 and count(eng, "v_dialplans") == 0


def test_a_login_that_cannot_read_what_it_writes_is_refused(eng, monkeypatch):
    real = domains.readable
    monkeypatch.setattr(domains, "readable", lambda conn, t: [] if t in ("v_dialplans", "v_ring_groups") else real(conn, t))
    with pytest.raises(domains.Refused, match="cannot read v_dialplans, so the guard cannot see them"):
        domains.add(eng, Agent(), NEW, NAME)
    with eng.connect() as c:
        assert domains.fingerprint(c, NEW)[1] == ["v_ring_groups", "v_dialplans"]


# ---- after the commit: undone ----

def test_an_agent_that_fails_after_the_write_gets_the_domain_undone(eng):
    a, before = Agent(), fp(eng)
    a.fail = {"add"}
    with pytest.raises(domains.Undone, match=r"undone: the step after the write failed \(RuntimeError\)") as e:
        domains.add(eng, a, NEW, NAME)
    assert e.value.report.outcome == "undone" and [s["step"] for s in e.value.report.steps][-2:] == ["after the write", "undone"]
    assert e.value.report.steps[-1] == {"step": "undone", "domain_row_kept": False, "still_changed": 0}
    assert fp(eng) == before and count(eng, "v_domains") == 0 and count(eng, "v_dialplans") == 0 and ("remove", NAME) in a.calls
    assert domains.add(eng, Agent(), NEW, NAME).outcome == "created"                 # and a retry adds it


def test_a_change_elsewhere_while_adding_gets_the_domain_undone_and_named(eng):
    a = Agent()

    def meanwhile():                          # someone (or the engine) changes another domain between the commit and the last look
        with eng.begin() as c:
            c.execute(text("update v_voicemails set voicemail_description = 'edited' where domain_uuid = :o"), {"o": OTHER})
    a.then = meanwhile
    with pytest.raises(domains.Undone, match="other row group.s. changed while the domain was added .not by this write") as e:
        domains.add(eng, a, NEW, NAME)
    assert [(c["table"], c["domain"]) for c in e.value.report.changed] == [("v_voicemails", OTHER)]
    assert count(eng, "v_domains") == 0 and e.value.report.steps[-1]["still_changed"] == 1


def test_an_undo_keeps_a_domain_row_that_was_there_before_or_that_it_may_not_delete(eng):
    with eng.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": NEW, "n": NAME})
    a = Agent()
    a.fail = {"add"}
    with pytest.raises(domains.Undone) as e:
        domains.add(eng, a, NEW, NAME)
    assert e.value.report.steps[-1]["domain_row_kept"] is True and count(eng, "v_domains") == 1 and count(eng, "v_dialplans") == 0
    with eng.begin() as c:            # a login that may not delete domains (staging's adapter role): the empty row stays, the rest goes
        c.execute(text("delete from v_domains where domain_uuid = :d"), {"d": NEW})
        c.execute(text("create function no_domain_delete() returns trigger language plpgsql as "
                       "$$ begin raise exception 'permission denied for table v_domains'; end $$"))
        c.execute(text("create trigger no_domain_delete before delete on v_domains for each row execute function no_domain_delete()"))
    with pytest.raises(domains.Undone) as e:
        domains.add(eng, a, NEW, NAME)
    assert e.value.report.steps[-1]["domain_row_kept"] is True and count(eng, "v_domains") == 1 and count(eng, "v_dialplans") == 0
    assert count(eng, "v_dialplan_details") == 0


def test_an_undo_whose_agent_does_not_answer_is_undone_and_says_the_agent_was_not_told(eng):
    """The rows are deleted (committed) before the agent is told: an agent that does not answer then is not "stuck" (the review of
    2026-12-12: the runbook sent the operator to the whole-database backup for it)."""
    a = Agent()
    a.fail = {"add", "remove"}
    with pytest.raises(domains.Undone, match="the rows are deleted, but vox-agent was not told") as e:
        domains.add(eng, a, NEW, NAME)
    assert e.value.report.outcome == "undone" and [s["step"] for s in e.value.report.steps][-2:] == ["agent not told", "undone"]
    assert count(eng, "v_dialplans") == 0 and count(eng, "v_domains") == 0


def test_an_undo_that_cannot_delete_is_stuck_and_says_so(eng):
    a = Agent()
    a.domain_add = lambda name: _add_extension_then_fail(eng)     # the domain holds a row PhotonVox did not add with it: never deleted under it
    with pytest.raises(domains.Stuck, match="its rows could not be deleted again: look at what else the domain holds") as e:
        domains.add(eng, a, NEW, NAME)
    assert "1 row(s) PhotonVox did not add" in e.value.report.steps[-1]["error"] and count(eng, "v_dialplans") == 23
    assert e.value.report.outcome == "stuck" and e.value.report.backup["file"]


def _add_extension_then_fail(eng):
    with eng.begin() as c:
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension) values (gen_random_uuid(), :d, '999')"), {"d": NEW})
    raise RuntimeError("agent lost")


# ---- the live engine's list of managed domains (engine/live/gate-rw-scope.sql) ----

def test_where_the_engine_lists_its_managed_domains_the_new_one_is_claimed_first(eng):
    with eng.begin() as c:
        c.execute(text("create table photonvox_managed_domain (domain_uuid uuid primary key, note text not null default '', "
                       "kind text not null default 'adopted', added_at timestamptz not null default now())"))
        c.execute(text("insert into photonvox_managed_domain (domain_uuid, kind) values (:o, 'adopted')"), {"o": OTHER})
    assert domains.add(eng, Agent(), NEW, NAME).outcome == "created"
    with eng.connect() as c:
        assert c.execute(text("select kind, note from photonvox_managed_domain where domain_uuid = :d"), {"d": NEW}).one() == \
            ("created", "added by PhotonVox: new.example.test")
    # claimed already (an earlier try undone after its commit): used as it is
    with eng.begin() as c:
        for t in ("v_dialplan_details", "v_dialplans", "v_domains"):
            c.execute(text(f"delete from {t} where domain_uuid = :d"), {"d": NEW})
    assert domains.add(eng, Agent(), NEW, NAME).outcome == "created"
    # listed as adopted: never claimed as new (and nothing written)
    third = "0b5e8c1a-0000-4000-8000-0000000000d2"
    with eng.begin() as c:
        c.execute(text("insert into photonvox_managed_domain (domain_uuid, kind) values (:d, 'adopted')"), {"d": third})
    with pytest.raises(domains.Refused, match="listed as adopted on this engine"):
        domains.add(eng, Agent(), third, "third.example.test")
    assert count(eng, "v_domains", third) == 0


def test_fingerprints_and_their_differences():
    a = {"v_extensions": {OTHER: "3:aa", "global": "1:bb"}, "v_dialplans": {OTHER: "2:cc"}}
    b = {"v_extensions": {OTHER: "3:ab"}, "v_dialplans": {OTHER: "2:cc", NEW: "1:dd"}}
    assert domains.differences(a, b) == [{"table": "v_dialplans", "domain": NEW, "before": None, "after": "1:dd"},
                                         {"table": "v_extensions", "domain": OTHER, "before": "3:aa", "after": "3:ab"},
                                         {"table": "v_extensions", "domain": "global", "before": "1:bb", "after": None}]
    assert domains.differences(a, a) == []


def test_a_dial_plan_detail_without_a_domain_counts_as_its_dial_plans(eng):
    before = fp(eng)
    with eng.begin() as c:
        dp = c.execute(text("select dialplan_uuid from v_dialplans where domain_uuid = :o limit 1"), {"o": OTHER}).scalar()
        c.execute(text("insert into v_dialplan_details (dialplan_detail_uuid, dialplan_uuid, domain_uuid, dialplan_detail_tag) "
                       "values (gen_random_uuid(), :p, null, 'action')"), {"p": dp})
    assert [(d["table"], d["domain"]) for d in domains.differences(before, fp(eng))] == [("v_dialplan_details", OTHER)]


# ---- the operator's command (app.manage add-domain) ----

def test_the_operator_adds_a_phone_systems_domain_and_it_is_audited(client, world, built, eng):
    import io
    import uuid

    from sqlalchemy import select

    from app import manage
    from app.db import SystemSession
    from app.models import AuditLog, PhoneSystem
    from tests.api.test_phone_system import ps_row

    ps, a = ps_row(world), Agent()

    def run_(*args, agent=None):
        o = io.StringIO()
        rc = manage.main(list(args), io.StringIO(), o, lambda i: (eng, agent or a))
        return rc, json.loads(o.getvalue())

    rc, out = run_("add-domain", world.a)
    assert rc == 0 and out["outcome"] == "created" and out["domain"] == ps.domain_name and out["domain_uuid"] == str(ps.domain_uuid)
    assert count(eng, "v_dialplans", str(ps.domain_uuid)) == 23 and out["backup"]["file"].endswith(".dump") and "-pre-add-" in out["backup"]["file"]
    assert run_("add-domain", world.a)[1]["outcome"] == "already added"
    rc, out = run_("add-domain", world.a, agent=Agent(version="9.9.9"))
    assert rc == 1 and out["outcome"] == "refused" and "FusionPBX 9.9.9" in out["reason"]
    with eng.begin() as c:
        for t in ("v_dialplan_details", "v_dialplans", "v_domains"):
            c.execute(text(f"delete from {t} where domain_uuid = :d"), {"d": str(ps.domain_uuid)})
    stuck = Agent()
    stuck.fail = {"add", "remove"}
    rc, out = run_("add-domain", world.a, agent=stuck)
    assert rc == 1 and out["outcome"] == "undone" and out["backup"]["file"] and "vox-agent was not told" in out["reason"]
    with SystemSession() as s:
        events = s.execute(select(AuditLog).where(AuditLog.action == "phone_system.add_domain").order_by(AuditLog.id)).scalars().all()
        assert [e.detail["outcome"] for e in events] == ["created", "already added", "refused", "undone"]
        assert events[0].detail["backup"].endswith(".dump") and events[0].actor_label == manage.OPERATOR
        row = s.get(PhoneSystem, ps.id)
        row.adoption = {"objects": {}, "rows": {}, "ids": {}, "meanings": {}}
        s.commit()
    with pytest.raises(SystemExit, match="taken over in place"):
        run_("add-domain", world.a)
    with pytest.raises(SystemExit, match="no phone system"):
        run_("add-domain", str(uuid.uuid4()))


def test_the_contracts_rows_under_other_ids_are_not_this_commands(eng):
    contract = defaults.contract_for("5.5.12")
    rows = defaults.build(contract, NEW, NAME)
    with eng.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": NEW, "n": NAME})
        domains._insert(c, "v_dialplans", rows.dialplans)
        domains._insert(c, "v_dialplan_details", rows.details)
        domains._insert(c, "v_dialplans", [])                                 # nothing to write: nothing written
        assert domains.matches(c, rows, contract) == []
        first = rows.dialplans[0]["dialplan_uuid"]                           # as FusionPBX's --defaults writes them: ids of its own
        c.execute(text("update v_dialplan_details set dialplan_uuid = '0b5e8c1a-0000-4000-8000-00000000ff01' where dialplan_uuid = :u"), {"u": first})
        c.execute(text("update v_dialplans set dialplan_uuid = '0b5e8c1a-0000-4000-8000-00000000ff01', "
                       "dialplan_xml = replace(dialplan_xml, cast(:u as text), '0b5e8c1a-0000-4000-8000-00000000ff01') where dialplan_uuid = :u"), {"u": first})
        assert domains.matches(c, rows, contract) == ["the dial plans are not under PhotonVox's ids"]
        assert domains.added_before(c, rows) == 31


def test_a_drift_compare_without_the_domains_name_does_not_look_at_the_domain_row(eng):
    from app.engine import service
    with eng.begin() as c:
        c.execute(text("update v_domains set domain_enabled = false where domain_uuid = :o"), {"o": OTHER})
    with eng.connect() as c:
        b = fusionpbx.build(other_plan(), Target(PS, OTHER, GW))
        assert service.compare(c, b, OTHER)["changed"] == []                                     # the staging harness's call
        assert service.compare(c, b, OTHER, domain_name=OTHER_NAME)["changed"] == [{"table": "v_domains", "uuid": OTHER, "columns": ["domain_enabled"]}]


# ---- the undo of add-domain (manage remove-domain) ----

def test_a_domain_added_is_removed_again_once_nothing_of_a_phone_system_is_on_it(eng):
    a, before = Agent(), fp(eng)
    domains.add(eng, a, NEW, NAME)
    with eng.begin() as c:            # a phone system's row in it: refused, nothing removed
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension) values (gen_random_uuid(), :d, '100')"), {"d": NEW})
    with pytest.raises(domains.Refused, match="still holds 1 row.s. of a phone system: take it off first"):
        domains.remove(eng, a, NEW, NAME)
    with eng.begin() as c:
        c.execute(text("delete from v_extensions where domain_uuid = :d"), {"d": NEW})
    r = domains.remove(eng, a, NEW, NAME)
    assert r.outcome == "removed" and r.steps[-1] == {"step": "removed", "domain_row_kept": False, "still_changed": 0} and ("remove", NAME) in a.calls
    assert count(eng, "v_domains") == 0 and count(eng, "v_dialplans") == 0 and fp(eng) == before and r.reason == ""
    assert domains.remove(eng, a, NEW, NAME).outcome == "not there"
    domains.add(eng, a, NEW, NAME)
    deaf = Agent()
    deaf.fail = {"remove"}                                                     # removed all the same; the agent's list says so
    r = domains.remove(eng, deaf, NEW, NAME)
    assert r.outcome == "removed" and "vox-agent was not told" in r.reason and count(eng, "v_domains") == 0


def test_a_domain_added_before_the_exclusions_is_removed_whole_and_counts_as_added(eng):
    """Domains added before 2026-12-12 hold all 32 standard dial plans under PhotonVox's ids, the EXCLUDED ones too (eavesdrop and the rest):
    add-domain finds them "already added", and remove-domain takes every one of them off."""
    rows, before = defaults.build(defaults.contract_for("5.5.12"), NEW, NAME), fp(eng)
    with eng.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": NEW, "n": NAME})
        domains._insert(c, "v_dialplans", rows.dialplans)
        domains._insert(c, "v_dialplan_details", rows.details)
    assert domains.add(eng, Agent(), NEW, NAME).outcome == "already added" and count(eng, "v_dialplans") == 32
    assert domains.remove(eng, Agent(), NEW, NAME).outcome == "removed"
    assert count(eng, "v_domains") == 0 and count(eng, "v_dialplans") == 0 and count(eng, "v_dialplan_details") == 0 and fp(eng) == before


def test_only_a_domain_add_domain_added_is_ever_removed(eng):
    with pytest.raises(domains.Refused, match="was not added by PhotonVox's add-domain"):
        domains.remove(eng, Agent(), OTHER, OTHER_NAME)
    with pytest.raises(domains.Refused, match="is another domain's"):
        domains.remove(eng, Agent(), NEW, OTHER_NAME)
    with pytest.raises(domains.Refused, match="does not allow adding domains"):
        domains.remove(eng, Agent(ops=OPS[:4]), NEW, NAME)
    assert count(eng, "v_domains", OTHER) == 1


def test_the_operator_removes_a_domain_it_added(client, world, built, eng):
    import io

    from app import manage
    from tests.api.test_phone_system import ps_row
    ps, a = ps_row(world), Agent()

    def run_(*args):
        o = io.StringIO()
        rc = manage.main(list(args), io.StringIO(), o, lambda i: (eng, a))
        return rc, json.loads(o.getvalue())
    assert run_("add-domain", world.a)[1]["outcome"] == "created"
    rc, out = run_("remove-domain", world.a)
    assert rc == 0 and out["outcome"] == "removed" and count(eng, "v_domains", str(ps.domain_uuid)) == 0
    assert run_("remove-domain", world.a)[1]["outcome"] == "not there"
