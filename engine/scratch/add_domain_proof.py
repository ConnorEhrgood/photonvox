#!/usr/bin/env python3
"""The guarded add-domain (app/engine/domains.py) against FusionPBX 5.5.12 itself, as the live engine would run it: a scratch engine holding a
copy of a live domain, the live engine's roles with gate-rw-scope.sql applied (engine/scratch/grants-proof.sh), vox-agent 0.4.0 allowing
`backup`, `domain/add` and `domain/remove`, PhotonVox logging in as photonvox_rw. Runs on the runner through an SSH tunnel to LXC 800.

    PYTHONPATH=api ~/.venvs/photonvox/bin/python engine/scratch/add_domain_proof.py <engine> <pg port> <agent port> <managed domain name>

Checks, each printed: a domain added (backup first, the contract's rows, every other row of the engine identical: engine/scratch/snapshot.py
over every table); added again (nothing written); refused for an unknown FusionPBX version and for a name already in use (nothing written);
an add whose agent step fails is undone by photonvox_rw itself (its rows and its domain row gone, the managed list's claim left); the backup
on the engine is the one reported and reads back. Secrets (the role's password, the agent's secret) are read from the engine into memory
and never printed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))
from sqlalchemy import create_engine  # noqa: E402

from app.engine import defaults, domains  # noqa: E402
from app.engine.agent import HttpAgent  # noqa: E402

S = str(ROOT / "engine/scratch/scratch.sh")
passed = failed = 0


def x(engine: str, *cmd: str, stdin: bytes = b"") -> str:
    return subprocess.run([S, "x", engine, *cmd], input=stdin, check=True, capture_output=True).stdout.decode()


def check(what: str, got, want) -> None:
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(f"{'ok  ' if ok else 'FAIL'}  {what}" + ("" if ok else f" (got {got!r}, wanted {want!r})"), flush=True)


def snap(engine: str, name: str) -> None:
    x(engine, "python3", "-", "save", name, stdin=(ROOT / "engine/scratch/snapshot.py").read_bytes())


def diff(engine: str, a: str, b: str, domain: str) -> dict:
    return json.loads(x(engine, "python3", "-", "diff", a, b, domain, stdin=(ROOT / "engine/scratch/snapshot.py").read_bytes()))


class Wrapped:
    """The engine's real agent, with one answer changed: to see a refusal or an undo on the real engine."""

    def __init__(self, real: HttpAgent, version=None, fail_add=False):
        self.real, self.version, self.fail_add = real, version, fail_add

    def status(self):
        s = self.real.status()
        return {**s, "fusionpbx": self.version} if self.version else s

    def domain_add(self, name):
        if self.fail_add:
            raise RuntimeError("the agent went away")
        return self.real.domain_add(name)

    def __getattr__(self, name):
        return getattr(self.real, name)


def main(engine: str, pg_port: str, agent_port: str, managed: str) -> int:
    pw = x(engine, "cat", "/root/photon-changes/photonvox_rw.pass").strip()
    secret = next(line.split("=", 1)[1] for line in x(engine, "cat", "/etc/vox-agent.env").splitlines() if line.startswith("VOX_AGENT_SECRET="))
    eng = create_engine(f"postgresql+psycopg://photonvox_rw:{pw}@127.0.0.1:{pg_port}/fusionpbx",
                        connect_args={"client_encoding": "utf8", "options": "-c lock_timeout=5s"})
    agent = HttpAgent(f"http://127.0.0.1:{agent_port}", secret)
    st = agent.status()
    check("the engine's agent: 0.4.0, FusionPBX 5.5.12, allows adding", (st["agent"], st["fusionpbx"], {"backup", "domain/add", "domain/remove"} <= set(st["operations"])),
          ("0.4.0", "5.5.12", True))

    new, name = str(uuid.uuid4()), f"added-{int(time.time())}.vox.test"
    snap(engine, "proof-before")
    t0 = time.monotonic()
    r = domains.add(eng, agent, new, name)
    took = round(time.monotonic() - t0, 2)
    check("added: created", r.outcome, "created")
    check("  steps: allowed, backup, written, agent told", [s["step"] for s in r.steps], ["allowed", "backup", "written", "agent told"])
    check("  no other row group changed (fingerprints before the write, inside it, and after)", r.changed, [])
    print(f"      took {took} s; backup {r.backup['file']}: {r.backup['bytes']} bytes, {r.backup['tables']} tables with data, {r.backup['seconds']} s")
    snap(engine, "proof-after")
    d = diff(engine, "proof-before", "proof-after", new)
    others = {t: v for t, v in d["summary"].items() if t != "photonvox_managed_domain" and set().union(*[set(c) for c in v.values()]) - {"this domain"}}
    check("  every table, every row of every other domain and of no domain: identical (snapshot diff)", others, {})
    # Since 2026-12-12 without the EXCLUDED dial plans (eavesdrop, intercept and the others of app/engine/defaults.py): 23 and 186 (32 and 335
    # when this proof ran on 2026-12-12, before they were left out).
    w = defaults.wanted(defaults.contract_for("5.5.12"))["counts"]
    check(f"  what was added: the domain, {w['dialplans']} dial plans, {w['details']} details (and the managed list's claim)",
          {t: v for t, v in d["summary"].items()}, {"photonvox_managed_domain": {"added": {"this domain": 1}},
                                                     "v_dialplan_details": {"added": {"this domain": w["details"]}},
                                                     "v_dialplans": {"added": {"this domain": w["dialplans"]}}, "v_domains": {"added": {"this domain": 1}}})
    check("  files: the domain's two recordings folders (0750, as --defaults makes them), nothing else (but the agent's own state)",
          [(f["path"], f.get("mode")) for f in d["files"]["added"] + d["files"]["changed"] + d["files"]["removed"] if not f["path"].startswith("/var/lib/vox-agent")],
          [(f"/var/lib/freeswitch/recordings/{name}", "0o750"), (f"/var/lib/freeswitch/recordings/{name}/archive", "0o750")])
    contract = subprocess.run([sys.executable, str(ROOT / "engine/scratch/defaults_contract.py"), "check", engine, new, name, "--written"],
                              capture_output=True, text=True,
                              env={"PYTHONPATH": str(ROOT / "api"), "PATH": "/usr/bin:/bin"})
    check("  read by FusionPBX's own login: the contract for 5.5.12, nothing missing or different", (contract.returncode, json.loads(contract.stdout)["differences"]), (0, []))
    sha = x(engine, "sha256sum", f"/var/lib/vox-agent/backups/{r.backup['file']}").split()[0]
    check("  the backup on the engine is the one reported", sha, r.backup["sha256"])
    listed = x(engine, "pg_restore", "--list", f"/var/lib/vox-agent/backups/{r.backup['file']}").count(" TABLE DATA ")
    check("  and reads back (pg_restore --list)", listed, r.backup["tables"])
    check("  the agent now manages the domain (a live reading answers)", sorted(agent.live(name)), ["channels", "gateways", "parked", "registrations"])

    again = domains.add(eng, agent, new, name)
    check("again: already added, nothing written", (again.outcome, again.backup), ("already added", None))
    try:
        domains.add(eng, Wrapped(agent, version="5.5.13"), str(uuid.uuid4()), "other-version.vox.test")
        check("an engine at another FusionPBX version: refused", "created", "refused")
    except domains.Refused as e:
        check("an engine at another FusionPBX version: refused", "no reviewed new-domain contract for FusionPBX 5.5.13" in str(e), True)
    try:
        domains.add(eng, agent, str(uuid.uuid4()), managed.upper())
        check("a name another domain has: refused", "created", "refused")
    except domains.Refused as e:
        check("a name another domain has: refused", "is another domain's" in str(e), True)

    third, third_name = str(uuid.uuid4()), f"undone-{int(time.time())}.vox.test"
    snap(engine, "proof-before-undo")
    try:
        domains.add(eng, Wrapped(agent, fail_add=True), third, third_name)
        check("an add whose agent step fails: undone", "created", "undone")
    except domains.Undone as e:
        check("an add whose agent step fails: undone", (e.report.outcome, e.report.steps[-1]["step"], e.report.steps[-1]["domain_row_kept"]),
              ("undone", "undone", False))
    snap(engine, "proof-after-undo")
    d = diff(engine, "proof-before-undo", "proof-after-undo", third)
    check("  undone by photonvox_rw itself: no row of it left anywhere (only the list's claim, harmless, kept)", d["summary"],
          {"photonvox_managed_domain": {"added": {"this domain": 1}}})
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
