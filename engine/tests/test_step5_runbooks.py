"""Step 5's runbook lines against the code they drive (docs/DEPLOY.md checkpoints A and B, docs/OPERATIONS.md §11), on the runner only:
the files are read, nothing runs.
- Every compose service whose code reads the alert mode (`settings.monitor_alerts`, read once from `.env` when the container starts) is
  recreated wherever a runbook changes MONITOR_ALERTS: the monitor sends by it, the worker checks it, and the API shows it to people
  (Platform → Instances, Settings → Alerts' banners). Recreating only the monitor and the worker left Platform saying `off` and customers
  seeing the trial-week banner while their contacts were emailed.
- Checkpoint A says how production's `demo-sim` instance (which reads staging's agent) gets its pinging recorded, and how to undo it."""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "api" / "app"


def _readers_of_the_mode() -> set:
    """The compose services whose code reads settings.monitor_alerts: the API (its routes) and the monitor (app/monitor/: the collector
    and the outbox that sends); anything else is counted as the worker's. The worker is always recreated too: it refuses to start on a mode
    that cannot work (config.alerts_problem)."""
    services = set()
    for path in APP.rglob("*.py"):
        if "settings.monitor_alerts" not in path.read_text():
            continue
        rel = path.relative_to(APP).as_posix()
        services.add("api" if rel.startswith("routes/") else "monitor" if rel.startswith("monitor/") else "worker")
    return services


def test_the_api_the_worker_and_the_monitor_read_the_alert_mode():
    assert {"api", "monitor"} <= _readers_of_the_mode()
    compose = (REPO / "docker-compose.yml").read_text()
    for service in ("api", "worker", "monitor"):
        block = re.search(rf"^  {service}:\n((?:    .*\n|\n)+)", compose, re.M).group(1)
        assert "env_file: .env" in block, service              # each reads .env itself, so each must be recreated


def test_every_runbook_line_that_switches_the_alert_mode_recreates_each_service_that_reads_it():
    need = _readers_of_the_mode() | {"worker", "monitor"}
    lines = []
    for doc in ("DEPLOY.md", "OPERATIONS.md"):
        text = (REPO / "docs" / doc).read_text()
        flat = " ".join(text.split())
        for m in re.finditer(r"up -d ((?:monitor|worker|api)(?: (?:monitor|worker|api))*)", flat):
            context = flat[max(0, m.start() - 600):m.start()]
            if "MONITOR_ALERTS" in context:
                lines.append((doc, set(m.group(1).split())))
    assert len(lines) >= 4, lines                              # B1, B2, B's way back, OPERATIONS §11's kill switch
    for doc, services in lines:
        assert need <= services, (doc, services)


def test_the_api_reads_the_mode_back_beside_the_monitor_in_checkpoint_b():
    deploy = (REPO / "docs" / "DEPLOY.md").read_text()
    b = deploy[deploy.index("**Checkpoint B: alerts by email.**"):deploy.index("**Checkpoint C:")]
    for service in ("monitor", "api"):
        assert f"exec -T {service} python -c 'from app.config import settings; print(settings.monitor_alerts)'" in b, service


def test_checkpoint_a_records_the_demos_pinging_after_staging_keeps_it_and_says_how_to_undo_it():
    deploy = (REPO / "docs" / "DEPLOY.md").read_text()
    a = " ".join(deploy[deploy.index("**Checkpoint A: the monitor and the pane**"):deploy.index("**Checkpoint B:")].split())
    assert 'manage set-monitor demo-sim pinging=internal"' in a and "set-monitor demo-sim pinging=`" in a
    assert "STEP5-STAGING S10" in a
    staging = (REPO / "docs" / "STEP5-STAGING.md").read_text()
    assert "checkpoint A" in staging[staging.index("## S10."):]
