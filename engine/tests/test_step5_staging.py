"""Step 5's staging verification helpers (docs/STEP5-STAGING.md; engine/staging/step5/), on the runner only: nothing here reaches a host
(phones.sh runs with an ssh that refuses and records any call, and only with arguments it refuses before any ssh).
- usage_check.py (S8): each contract sample's usage figures equal the figures worked out from its records; a figure that differs, and a
  usage source that is not ok, are said and fail.
- records.sql (S8): reads the Step 5 test domain only, never network_addr nor a password, and writes nothing.
- phones.sh (S5, S6): its syntax; its groups are the seed's (api/scripts/dev_s5_seed.py GROUPS); it refuses an unknown group, and an
  extension, state or time it would put in SQL, before any ssh.
- monitor.yml (S5-S8): the dev stack's monitor on, alerts on, every email to a file, staff's address fictional."""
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
