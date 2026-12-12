#!/usr/bin/env python3
"""The new-domain contract (api/app/engine/defaults.py): record it from FusionPBX itself on a scratch engine, or check an engine against it.
Runs on the runner, reaching a scratch engine through engine/scratch/scratch.sh (LXC 800). Reads only.

    PYTHONPATH=api ~/.venvs/photonvox/bin/python engine/scratch/defaults_contract.py record <engine> <domain uuid> <domain name> <out.json>
        the rows `upgrade.php --defaults` wrote for that domain (engine/scratch/record-defaults.sh), in the contract's form, with the
        engine's FusionPBX version and commit. Review it, then pin its sha256 in defaults.CONTRACTS.
    ... defaults_contract.py check <engine> <domain uuid> <domain name> [<contract.json> | --written]
        the domain's standard dial plans against a contract (default: the reviewed one for the engine's version); exit 1 if they differ.
        --written: against what PhotonVox writes (the contract without defaults.EXCLUDED: a domain add-domain added since 2026-12-12)
    ... defaults_contract.py same <engine> <domain uuid> <domain name> <domain uuid> <domain name>
        two domains of one engine compared in the contract's form (FusionPBX writes every domain alike but for the markers)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))
from app.engine import defaults  # noqa: E402


def sql(engine: str, query: str) -> str:
    return subprocess.run([str(ROOT / "engine/scratch/scratch.sh"), "sql", engine, query], check=True, capture_output=True, text=True).stdout.strip()


def rows(engine: str, domain_uuid: str):
    # Only the dial plans FusionPBX keeps per domain from its templates (an app uuid); the domain's other dial plans are not its defaults.
    dps = json.loads(sql(engine, f"select coalesce(json_agg(t), '[]') from (select * from v_dialplans where domain_uuid = '{domain_uuid}' "
                                 "and app_uuid is not null and dialplan_description is distinct from 'PhotonVox') t"))
    ids = "','".join(d["dialplan_uuid"] for d in dps)
    dets = json.loads(sql(engine, f"select coalesce(json_agg(t), '[]') from (select * from v_dialplan_details where dialplan_uuid in ('{ids}')) t"))
    return dps, dets


def main(argv) -> int:
    cmd, engine = argv[0], argv[1]
    if cmd == "record":
        domain_uuid, domain_name, out = argv[2:5]
        dps, dets = rows(engine, domain_uuid)
        version = sql(engine, "select software_version from v_software where software_name = 'FusionPBX'")
        rev = subprocess.run([str(ROOT / "engine/scratch/scratch.sh"), "x", engine, "cat", "/usr/src/fusionpbx.rev"], check=True,
                             capture_output=True, text=True).stdout.split("\n")
        doc = {"fusionpbx": version, "fusionpbx_commit": rev[0], "apps": [r for r in rev[1:] if r],
               "recorded_from": "upgrade.php --defaults (as www-data) for a brand-new domain on a scratch engine (engine/scratch/record-defaults.sh)",
               "markers": {defaults.DOMAIN_UUID: "the domain's uuid", defaults.DOMAIN_NAME: "the domain's name",
                           defaults.DIALPLAN_UUID: "the dial plan's own uuid", defaults.PIN: "a new random PIN of 8 digits for each dial plan"},
               "not_written": {"v_database_transactions": "FusionPBX's log of its own saves (one row per dial plan)",
                               "domain-variables update_date": "touched on every domain at every run of --defaults"},
               "counts": {"dialplans": len(dps), "details": len(dets)},
               "dialplans": defaults.normalize(dps, dets, domain_uuid, domain_name)}
        Path(out).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        print(f"recorded {len(dps)} dial plans, {len(dets)} details for FusionPBX {version} into {out}")
        return 0
    if cmd == "check":
        domain_uuid, domain_name = argv[2:4]
        version = sql(engine, "select software_version from v_software where software_name = 'FusionPBX'")
        contract = json.loads(Path(argv[4]).read_text()) if len(argv) > 4 and argv[4] != "--written" else defaults.contract_for(version)
        if argv[4:] == ["--written"]:
            contract = defaults.wanted(contract)
        dps, dets = rows(engine, domain_uuid)
        found = defaults.normalize(dps, dets, domain_uuid, domain_name)
        diff = defaults.compare(found, contract)
        print(json.dumps({"fusionpbx": version, "contract": contract["fusionpbx"], "dialplans": len(dps), "details": len(dets),
                          "differences": diff}, indent=1))
        return 1 if diff else 0
    if cmd == "same":
        a, an, b, bn = argv[2:6]
        fa, fb = (defaults.normalize(*rows(engine, u), u, n) for u, n in ((a, an), (b, bn)))
        diff = defaults.compare(fa, {"dialplans": fb})
        print(json.dumps({"a": len(fa), "b": len(fb), "differences": diff}, indent=1))
        return 1 if diff else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
