#!/usr/bin/env python3
"""What of a taken-over domain PhotonVox reproduces, watches, or does not see (docs/ENGINE.md, "HUEPC under PhotonVox"). Offline: an export
(engine/live/export_domain.py) and the domain's adoption as PhotonVox keeps it (`phone_system.adoption`, or the takeover's adoption.json).

    PYTHONPATH=api python3 engine/live/coverage.py <export.json> <adoption.json>

Per table of the export, each of the domain's rows is one of:
  managed      an adopted object's row: a publish writes it (or keeps it exactly), and the drift check compares PhotonVox's columns
  retired      a hand-built dial plan the protections manage (switched off, kept)
  watched      a hand-built row, kept as it is: the drift check compares its hash; a publish never puts it back if it is lost
  unseen       neither: a publish does not reproduce it and the drift check does not look at it
and the global and public dial plans every call of the domain passes through, and its recordings (watched only once `manage watch-outside`
keeps a baseline).
Also: which of FusionPBX 5.5.12's 32 standard per-domain dial plans the domain has (by FusionPBX's app uuid), and what the export does not
read at all. Reads files only.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "api"))
from app.engine import defaults, fusionpbx  # noqa: E402

NOT_READ = ["v_domain_settings (the domain's own settings: time zone, language, hold music...)", "v_default_settings (engine-wide)",
            "v_voicemail_greetings, v_voicemail_options, v_voicemail_messages (people's greetings and messages: engine data)",
            "v_follow_me, v_follow_me_destinations (users' follow-me: their own state, left alone on purpose)",
            "v_devices, v_device_lines, v_device_keys (FusionPBX's phone provisioning)", "v_call_block (FusionPBX's own call block list)",
            "v_music_on_hold, v_sip_profiles, v_sip_profile_settings, v_access_controls, v_vars (engine-wide)",
            "the files: greetings and recordings (/var/lib/freeswitch/recordings), voicemail (/var/lib/freeswitch/storage)"]


def main(export_path: str, adoption_path: str) -> None:
    e = json.loads(Path(export_path).read_text())
    a = json.loads(Path(adoption_path).read_text())
    a = a.get("adoption", a)
    D = e["domain"]["domain_uuid"]
    managed = {k for k in a.get("rows", {})} | {f"{t}:{u}" for rows in a.get("objects", {}).values() for t, u in rows}
    retired = {f"v_dialplans:{u}" for u in a.get("retire") or []}
    extras = a.get("extras") or {}
    watched = set(extras) if isinstance(extras, dict) else {f"{t}:{u}" for t, u in extras}      # PhotonVox's form, or the takeover script's
    dialplans_of_domain = {r["dialplan_uuid"] for r in e["tables"].get("v_dialplans") or [] if r.get("domain_uuid") == D}
    out = {}
    unseen = []
    for table, rows in sorted(e["tables"].items()):
        if rows is None or table == "v_gateways":
            continue
        key = fusionpbx.KEYS.get(table) or next((c for c in (rows[0] if rows else {}) if c.endswith("_uuid") and c != "domain_uuid"), None)
        c = Counter()
        for r in rows:
            mine = r.get("domain_uuid") == D or (table == "v_dialplan_details" and r.get("dialplan_uuid") in dialplans_of_domain)
            if not mine:
                c["global or public (not the domain's)"] += 1
                continue
            k = f"{table}:{r.get(key)}"
            kind = "managed" if k in managed else "retired" if k in retired else "watched" if k in watched else "unseen"
            c[kind] += 1
            if kind == "unseen":
                unseen.append(f"{table} {r.get('dialplan_name') or r.get('extension') or r.get('recording_name') or r.get('username') or r.get(key)}")
        out[table] = dict(c)
    std = {d["row"]["app_uuid"]: d["row"]["dialplan_name"] for d in defaults.contract_for("5.5.12")["dialplans"]}
    have = {r.get("app_uuid") for r in e["tables"].get("v_dialplans") or [] if r.get("domain_uuid") == D}
    print(json.dumps({"exported_at": e.get("exported_at"), "domain": e["domain"]["domain_name"], "per_table": out, "unseen": sorted(unseen),
                      "standard_dial_plans": {"has": sorted(n for u, n in std.items() if u in have),
                                              "lacks": sorted(n for u, n in std.items() if u not in have)},
                      "outside_baseline_kept": bool(a.get("outside")), "not_read_by_the_export": NOT_READ}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:3])
