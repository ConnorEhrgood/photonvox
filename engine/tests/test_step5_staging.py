"""Step 5's staging verification helpers (docs/STEP5-STAGING.md; engine/staging/step5/), on the runner only: nothing here reaches a host
(phones.sh runs with an ssh that refuses and records any call, and only with arguments it refuses before any ssh).
- usage_check.py (S8): each contract sample's usage figures equal the figures worked out from its records; a figure that differs, and a
  usage source that is not ok, are said and fail.
- records.sql (S8): reads the Step 5 test domain only, never network_addr nor a password, and writes nothing.
- phones.sh (S5, S6): its syntax; its groups are the seed's (api/scripts/dev_s5_seed.py GROUPS); it refuses an unknown group, and an
  extension, state or time it would put in SQL, before any ssh.
- monitor.yml (S5-S8): the dev stack's monitor on, alerts on, every email to a file, staff's address fictional.
- calls.sql (S8): written call records (rows, never calls) in the test domain only, read back by records.sql on PostgreSQL, so the usage
  comparison has minutes, a count and peaks to compare; the checklist's way back and S10 name each row.
- the checklist's waits (S5, S6): each email count waits the hold plus the monitor's passes.
- S9: scripts/demo-dashboard.sh shoots the demo or Step 5's test organization only, and dashboard-shots.mjs three sizes."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
STEP5 = REPO / "engine" / "staging" / "step5"
CONTRACT = REPO / "contract" / "console-feed"


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


usage_check = _module(STEP5 / "usage_check.py", "usage_check")


def sample(name: str):
    answer = json.loads((CONTRACT / f"{name}.sample.json").read_text())
    records = json.loads((CONTRACT / f"{name}.records.json").read_text())
    held = records.pop("held_numbers")
    assert records.pop("now") == answer["sources"]["usage"]["collectedAt"]
    records.pop("registrations", None)
    return answer, records, held


@pytest.mark.parametrize("name", ["small-office", "with-door", "two-timezones", "engine-unavailable"])
def test_each_samples_usage_figures_equal_those_from_its_records(name):
    n, diffs = usage_check.compare(*sample(name))
    assert diffs == [] and n >= 14


def test_a_figure_that_differs_is_said_and_fails(tmp_path):
    answer, records, held = sample("small-office")
    system = answer["phoneSystems"][0]
    system["totals"]["cdrCount7d"] += 1
    trunk = system["trunks"][0]
    trunk["minutesMonth"] = trunk["minutesMonth"] + 0.1
    n, diffs = usage_check.compare(answer, records, held)
    assert [d.split(":")[0] for d in diffs] == ["totals.cdrCount7d", f"trunks[{trunk['id']}].minutesMonth"]
    files = []
    for i, body in enumerate((answer, records, held)):
        files.append(tmp_path / f"{i}.json")
        files[-1].write_text(json.dumps(body))
    run = subprocess.run(["python3", str(STEP5 / "usage_check.py"), *map(str, files)], capture_output=True, text=True)
    assert run.returncode == 1 and "totals.cdrCount7d: the feed says" in run.stdout


def test_a_usage_source_that_is_not_ok_is_not_compared():
    answer, records, held = sample("small-office")
    answer["sources"]["usage"]["state"] = "stale"
    n, diffs = usage_check.compare(answer, records, held)
    assert n == 0 and "not ok" in diffs[0]


def test_records_sql_reads_the_step5_domain_only_and_writes_nothing():
    sql = (STEP5 / "records.sql").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    assert set(re.findall(r"domain_name = '([^']+)'", body)) == {"s5.vox.test"}
    assert not re.search(r"\b(insert|update|delete|drop|alter|truncate|create|grant)\b", body, re.I)
    assert "network_addr" not in body and "password" not in body


def test_phones_sh_is_the_seeds_groups_and_refuses_bad_arguments_before_any_ssh(tmp_path):
    script = STEP5 / "phones.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    seed = (REPO / "api" / "scripts" / "dev_s5_seed.py").read_text()
    groups = ast.literal_eval(re.search(r"^GROUPS = (\{.*\})$", seed, re.M).group(1))
    text = script.read_text()
    phones = dict(re.findall(r"\[(\w+)\]=\"([0-9 ]+)\"", re.search(r"declare -A PHONES=\((.*)\)", text).group(1)))
    assert {g: tuple(v.split()) for g, v in phones.items()} == groups
    assert re.search(r"^HOST=lxc800 ENGINE=10\.10\.0\.60 DOMAIN=s5\.vox\.test ", text, re.M)
    calls = tmp_path / "ssh-calls"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ssh").write_text(f"#!/bin/sh\necho \"$@\" >> {calls}\nexit 99\n")
    (fake / "ssh").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    for args in (["pull", "c"], ["plug", ""], ["wait", "301; drop table x", "offline"], ["wait", "301", "Offline"],
                 ["site", "Annex", "outage", "soon"], ["nothing"]):
        run = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=env)
        assert run.returncode == 2, (args, run.stdout, run.stderr)
    assert not calls.exists(), "phones.sh reached for ssh with arguments it should refuse first"


def test_the_dev_stacks_monitor_override_writes_every_email_to_a_file():
    text = (STEP5 / "monitor.yml").read_text()
    assert re.search(r"^  monitor:\n    profiles: !reset \[\]\n    image: photonvox-api:devstack ", text, re.M)
    env = dict(re.findall(r"^      ([A-Z_]+): \"?([^\"\n]+?)\"?(?:\s+#.*)?$", text, re.M))
    assert env == {"ENVIRONMENT": "development", "MONITOR_ALERTS": "on", "MAIL_SINK": "file:/sink",
                   "OPS_ALERT_EMAIL": "photon-staff@s5.example.test"}
    assert "- /root/vox-test/s5-mail:/sink" in text


# ---------------------------------------------------------------------------------------------------------------- S8's written call records

S8_GATEWAY = "895b6ff4-0000-4000-8000-0000000000aa"
FPBX_CDR = """drop table v_xml_cdr;
create table v_xml_cdr (xml_cdr_uuid uuid primary key, domain_uuid uuid, extension_uuid uuid, leg char(1), direction text, caller_id_name text,
  caller_id_number text, caller_destination text, destination_number text, start_epoch numeric, end_epoch numeric, start_stamp timestamptz,
  end_stamp timestamptz, duration numeric, billsec numeric, last_app text, last_arg text, hangup_cause text, network_addr text);
alter table v_extensions add column enabled text default 'true';
insert into v_domains values ('5e500000-0000-4000-8000-0000000000d1', 's5.vox.test', true);
insert into v_extensions (extension_uuid, domain_uuid, extension) select gen_random_uuid(), '5e500000-0000-4000-8000-0000000000d1', x
  from unnest(array['301', '302', '303', '321', '322', '350']) x;
insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, direction, start_stamp, end_stamp, billsec, last_app, last_arg)
  values (gen_random_uuid(), '5b1d0000-0000-4000-8000-000000000001', 'outbound', now(), now(), 60, 'bridge', 'sofia/gateway/{gw}/1');"""


def _psql(db, sql: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["psql", "-d", "fusionpbx", "-qtAX", "-v", "ON_ERROR_STOP=1", *args], input=sql, text=True, capture_output=True,
                          env={**os.environ, **db.env}, check=True)


def _ids(text: str) -> set:
    return set(re.findall(r"'(5e500000-0000-4000-8000-0000000008\w\w)'", text))


def test_s8s_written_calls_make_every_compared_usage_figure_move_and_records_sql_reads_them_back(db):
    """The usage comparison once ran on a domain with no call records, so it compared zeros; calls.sql's rows, read back by records.sql
    (both run here on PostgreSQL, FusionPBX's column types), give figures.py non-zero minutes, count and peaks."""
    from datetime import datetime, timedelta, timezone
    _psql(db, FPBX_CDR.format(gw=S8_GATEWAY))
    _psql(db, (STEP5 / "calls.sql").read_text(), "-v", f"gw={S8_GATEWAY}")
    now = datetime.now(timezone.utc)
    records = json.loads(_psql(db, (STEP5 / "records.sql").read_text()).stdout)
    assert {r["xml_cdr_uuid"] for r in records["v_xml_cdr"]} == _ids((STEP5 / "calls.sql").read_text())    # the spike's row is not read
    assert len(records["v_extensions"]) == 6 and all(x["enabled"] for x in records["v_extensions"])
    seed = (REPO / "api" / "scripts" / "dev_s5_seed.py").read_text()
    held = [{"number": n, "carrier": "htc"} for n in re.findall(r'"(\+1212555060\d)"', re.search(r"^A_NUMBER, B_NUMBER = (.*)$", seed, re.M).group(1))]
    assert len(held) == 2 and re.search(r'HeldNumber\(number=number, tenant_id=ORG, carrier="htc"', seed)
    got = usage_check.figures.figures({**records, "now": now.isoformat(), "held_numbers": held}, "America/New_York",
                                      [{"id": "sipp-upstream", "engineGatewayId": S8_GATEWAY}])
    day, month = got["windows"]["dayStart"], got["windows"]["monthStart"]
    if now - timedelta(minutes=30) < month:
        pytest.skip("New York's month began in the last half hour: the rows straddle it")
    assert got["totals"]["cdrCount7d"] == 6 and got["totals"]["concurrentCallsPeakMonth"] == 3
    trunk = got["trunks"]["sipp-upstream"]
    assert trunk["minutesMonth"] == trunk["minutesMonthOutbound"] == 7.9 and trunk["minutesMonthInbound"] == 0.0
    assert trunk["channelsPeakMonth"] == 3
    if now - timedelta(minutes=30) >= day:
        assert trunk["minutesToday"] == 7.9


def test_s8s_written_calls_only_insert_fictional_rows_in_the_step5_domain_and_the_way_back_deletes_each():
    sql = (STEP5 / "calls.sql").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert re.findall(r"\b(insert into \w+|update|delete|drop|alter|truncate|create|grant)\b", body, re.I) == ["insert into v_xml_cdr"]
    assert set(re.findall(r"domain_name = '([^']+)'", body)) == {"s5.vox.test"} and "network_addr" not in body
    rows = re.findall(r"^\s*\('(5e500000-[^']+)', +'(\w)', +'(\w+)', +'(\d+)', +'(\d+)', +(\d+), +(\d+), +(\d+), ", body, re.M)
    assert len(rows) == 6 and {r[0] for r in rows} == _ids(sql)
    for _, _, _, _, dialed, ago, secs, billsec in rows:
        assert not re.fullmatch(r"1?(911|933)|112|999", dialed)        # never an emergency number, so no 911 problem opens
        assert int(ago) > int(secs) >= int(billsec)                     # ended before now
    staging = (REPO / "docs" / "STEP5-STAGING.md").read_text()
    s8 = staging[staging.index("## S8."):staging.index("## S9.")]
    way_back = s8[s8.index("**Way back:**"):]
    assert _ids(way_back) == _ids(sql) and "5e500000-0000-4000-8000-000000000911" in way_back
    s10 = staging[staging.index("## S10."):]
    assert _ids(s10) == _ids(sql)                                      # S10's count of what S8 wrote covers them too


# ---------------------------------------------------------------------------------------------------------------- the checklist's waits


def test_each_wait_before_an_email_is_counted_leaves_the_hold_and_a_monitor_pass():
    """S5's start email is due at the problem's since + 5 minutes and is recorded at the monitor's next pass (live every 15 s): counting at
    since + 300 s could find none. Every count after a hold waits the hold plus at least one pass and a margin."""
    classify = (REPO / "api" / "app" / "monitor" / "classify.py").read_text()
    live = int(re.search(r"^LIVE_EVERY_S = (\d+)$", classify, re.M).group(1))
    staging = (REPO / "docs" / "STEP5-STAGING.md").read_text()
    s5 = staging[staging.index("**The per-phone alert on (5 minutes):**"):staging.index("## S6.")]
    s6 = staging[staging.index("**The uplink lost:**"):staging.index("## S7.")]
    for block, hold_s in ((s5, 5 * 60), (s6, 60)):
        waits = [int(n) for n in re.findall(r"^sleep (\d+); mail ", block, re.M)]
        assert waits and min(waits) >= hold_s + 2 * live, (waits, hold_s)


# ---------------------------------------------------------------------------------------------------------------- S9's shots

def test_s9s_dashboard_answers_come_from_the_demo_or_step5s_test_org_only_and_are_shot_at_three_sizes(tmp_path):
    """The dev stack has had no demo since 2026-12-10 (DEPLOY.md), so S9 shoots Step 5's test organization: demo-dashboard.sh takes `s5`
    and refuses anything else before any ssh; the container refuses any organization but those two; dashboard-shots.mjs shoots three sizes."""
    script = REPO / "scripts" / "demo-dashboard.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    text = script.read_text()
    seed = (REPO / "api" / "scripts" / "dev_s5_seed.py").read_text()
    org = re.search(r'^ORG = uuid\.UUID\("([^"]+)"\)$', seed, re.M).group(1)
    assert re.search(rf"^  s5\) ORG={org} ;;$", text, re.M) and f'S5 = uuid.UUID("{org}")' in text
    assert 't.demo or (t.id == S5 and t.name == "Step 5 test (dev)")' in text and 'name="Step 5 test (dev)"' in seed
    calls, stdin = tmp_path / "ssh-calls", tmp_path / "ssh-stdin"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ssh").write_text(f"#!/bin/sh\necho \"$@\" >> {calls}\ncat > {stdin}\nexit 0\n")
    (fake / "ssh").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    for bad in ("hickory", "5e500000-0000-4000-8000-0000000000a1", "s5; true"):
        run = subprocess.run(["bash", str(script), bad], capture_output=True, text=True, env=env)
        assert run.returncode == 2, (bad, run.stderr)
    assert not calls.exists()
    for arg, want in (([], "VOX_SHOT_ORG= api"), (["s5"], f"VOX_SHOT_ORG={org} api")):
        assert subprocess.run(["bash", str(script), *arg], env=env).returncode == 0
        assert want in calls.read_text().splitlines()[-1] and "Step 5 test (dev)" in stdin.read_text()
    shots = (REPO / "web" / "scripts" / "dashboard-shots.mjs").read_text()
    sizes = re.findall(r"\{ width: (\d+), height: (\d+) \}", re.search(r"^const SIZES = (.*)$", shots, re.M).group(1))
    assert sizes == [("1440", "900"), ("820", "1180"), ("390", "844")]
    staging = (REPO / "docs" / "STEP5-STAGING.md").read_text()
    s9 = staging[staging.index("## S9."):staging.index("## S10.")]
    assert "scripts/demo-dashboard.sh s5 " in s9
