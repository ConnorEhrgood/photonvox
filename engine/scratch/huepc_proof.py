#!/usr/bin/env python3
"""HUEPC's two changes of 2026-12-12 (the 911 route managed; FusionPBX's standard features without listen-in) proved against a restored
copy of the live engine, with PhotonVox's own code: the importer, the builder, the writer, the drift check and app/engine/features.py.
Runs on the runner from a PhotonVox checkout, through two relays to the restored engine on its closed network (a PostgreSQL relay and one to
a vox-agent 0.4.0 started there for the proof; docs/ENGINE.md, "HUEPC: the 911 route and the standard features").

PhotonVox's own record of HUEPC (its adoption and published document) lives in production's database, which is not read here. It is made
again from the engine with the code that made it on 2026-11-13/14: the takeover's import of the domain (takeover.prove), the protections'
retired dial plans (takeover._retiring), `protections: true`, the instance's settings (HTC's gateway, ten-digit numbers, the validated 911
address); `state` refuses unless that build is exactly what the engine holds (no row to write). The identifiers (the phone system's id,
its site, the gateway) are in a private parameters file, never in git.

    huepc_proof.py <params.json> state                     rebuild PhotonVox's record of HUEPC, prove a publish would write nothing, keep it
    huepc_proof.py <params.json> routes-preview <name>...  import-routes as a dry run: the rows kept, the publish's writes (0), calls out
    huepc_proof.py <params.json> routes-apply <name>...    import-routes-apply on the kept record
    huepc_proof.py <params.json> routes-compare            the kept 911 route against the route PhotonVox generates (photonvox.emergency)
    huepc_proof.py <params.json> publish                   the publish (writer.write through publish.publish, the agent clears the cache)
    huepc_proof.py <params.json> drift                     the drift check (service.compare + watch_extras), as `manage drift` reports it
    huepc_proof.py <params.json> checks                    the post-publish check: synthetic calls through the agent, 911/933 read only
    huepc_proof.py <params.json> features-preview|features-add|features-remove      app/engine/features.py, as the manage commands run it
    huepc_proof.py <params.json> retire <name>...          protect-apply of more dial plans on the protected record (beside those retired)
    huepc_proof.py <params.json> unretire <name>...        protect-unretire (its records of what was published dropped, as the command does)
    huepc_proof.py <params.json> reach-in <ext> <other ext>  which enabled dial plan (the domain's or the engine's global ones) takes each
                                                           listen-in code (*97<ext>, *30<n>, *33<ext>, **<ext>, *8) from the dial plans
                                                           (read; the calls themselves: the call scripts), and service.engine_listen_in
The password of photonvox_rw comes on standard input (first line); the agent's secret from the file the parameters name."""
from __future__ import annotations

import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from urllib.parse import quote

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.compiler.compile import Context, compile_plan
from app.document.model import PhoneSystem as Document
from app.engine import compare, features, fusionpbx, publish, service, takeover
from app.engine.agent import HttpAgent


class PS:
    """What takeover's functions read of a phone system."""

    def __init__(self, adoption, draft=None):
        self.adoption, self.draft = adoption, draft


def main(argv):
    P = json.load(open(argv[1]))
    cmd, args = argv[2], argv[3:]
    state_file = P["state_file"]
    pw = sys.stdin.readline().strip()
    eng = create_engine(f"postgresql+psycopg://photonvox_rw:{quote(pw, safe='')}@127.0.0.1:{P['bridge_port']}/fusionpbx", poolclass=NullPool,
                        connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(f"http://127.0.0.1:{P['agent_port']}", open(os.path.expanduser(P["agent_secret_file"])).read().strip())
    D, domain = P["domain_uuid"], P["domain"]

    def plan_of(doc):
        ctx = Context(domain=domain, timezones={P["site_id"]: "America/New_York"}, upstreams={"national": [P["gateway_key"]]},
                      emergency_gateway=P["gateway_key"], validated_locations={P["site_id"]: {P["emergency_location"]}},
                      assigned_numbers=set(Document.model_validate(doc).numbers), adopted=True, dial_formats=P["dial_formats"], apps=False)
        return compile_plan(Document.model_validate(doc), ctx)

    def target(adoption):
        return fusionpbx.Target(P["phone_system_id"], D, {P["gateway_key"]: P["gateway_uuid"]}, False, service.adoption(PS(adoption)))

    def out(x):
        print(json.dumps(x, indent=1, default=str, sort_keys=True))

    if cmd == "state":
        with eng.connect() as c:
            export = takeover.read_domain(c, domain)
        proof = takeover.prove(export, P["phone_system_id"], P["site_id"], P["gateway_key"])
        ours = {r["dialplan_uuid"] for r in export["tables"]["v_dialplans"] if r.get("domain_uuid") == D and r.get("dialplan_description") == "PhotonVox"}
        dets = {r["dialplan_detail_uuid"] for r in export["tables"]["v_dialplan_details"] if r["dialplan_uuid"] in ours}
        adoption = dict(proof["adoption"])
        # The protections' own rows are PhotonVox's (built by the protections version), not hand-built extras as a fresh import sees them.
        adoption["extras"] = {k: v for k, v in adoption["extras"].items() if k.split(":", 1)[1] not in ours | dets}
        adoption = takeover._retiring(adoption, export, takeover.retire_ids(PS(adoption), export, P["retire"]))
        doc = {**proof["document"], "protections": True}
        b = fusionpbx.build(plan_of(doc), target(adoption))
        diff = compare.rows_diff(b, compare.live_rows(export))
        if diff:
            raise SystemExit(f"refused: the rebuilt record would write {len(diff)} row(s): it is not what production published")
        json.dump({"adoption": adoption, "document": doc, "manifest": b.manifest()}, open(state_file, "w"), default=str)
        os.chmod(state_file, 0o600)
        out({"objects": proof["objects"], "adopted_rows": proof["rows"], "watched_extras": len(adoption["extras"]), "retired": len(adoption["retire"]),
             "rows_built": sum(len(b.rows[t]) for t in fusionpbx.TABLES), "rows_a_publish_would_write": len(diff)})
        return 0

    st = json.load(open(state_file))
    adoption, doc = st["adoption"], st["document"]
    if cmd in ("routes-preview", "routes-apply"):
        with eng.connect() as c:
            export = takeover.read_domain(c, domain)
        rows = takeover.kept_rows(PS(adoption, doc), export, args)
        new = takeover._keeping(adoption, rows)
        b = fusionpbx.build(plan_of(doc), target(new))
        live = compare.live_rows(export)
        diff = compare.rows_diff(b, live)
        caller = P["caller"]
        now, after = compare.outbound(live, D, domain, caller), compare.outbound({**live, **compare.as_rows(b)}, D, domain, caller)
        res = {"kept": args, "dialplans": sum(k.startswith("v_dialplans:") for k in rows), "details": sum(k.startswith("v_dialplan_details:") for k in rows),
               "kept_rows_the_publish_would_write": [d for d in diff if f"{d['table']}:{d['id']}" in rows], "rows_the_publish_would_write": len(diff),
               "watched_before": len(adoption["extras"]), "watched_after": len(new["extras"]), "calls_out_unchanged": now == after,
               "calls_out": {n: now[n] for n in ("911", "9911", "933", "988", "2125550123", "9005550100")}}
        if cmd == "routes-apply":
            json.dump({**st, "adoption": new}, open(state_file, "w"), default=str)
        out(res)
        return 0
    if cmd == "retire":
        with eng.connect() as c:
            export = takeover.read_domain(c, domain)
        new = takeover._retiring(adoption, export, takeover.retire_ids(PS(adoption), export, args))
        json.dump({**st, "adoption": new}, open(state_file, "w"), default=str)
        out({"retire": len(new["retire"]), "names": sorted(r["dialplan_name"] for r in new["retired_rows"].values())})
        return 0
    if cmd == "unretire":
        rows = adoption.get("retired_rows") or {}
        ids = {r["dialplan_uuid"] for r in rows.values() if r["dialplan_name"] in args}
        back = {k: r for k, r in rows.items() if r["dialplan_uuid"] in ids}
        new = {**adoption, "retire": [u for u in adoption["retire"] if u not in ids], "retired_rows": {k: r for k, r in rows.items() if k not in back},
               "extras": {**adoption["extras"], **{k: service.extra_hash(r) for k, r in back.items()}}}
        prev = [m for m in (st.get("previous") or st.get("manifest") or []) if m["uuid"] not in ids]
        json.dump({**st, "adoption": new, "previous": prev}, open(state_file, "w"), default=str)
        out({"retire": len(new["retire"]), "unretired": sorted(r["dialplan_name"] for r in back.values())})
        return 0
    if cmd == "routes-compare":
        kept = {k: r for k, r in adoption.get("kept", {}).items() if k.startswith("v_dialplans:")}
        b = fusionpbx.build(plan_of(doc), target(adoption))
        gen = next(r for r in b.rows["v_dialplans"] if r["dialplan_name"] == "photonvox.emergency")
        res = {}
        for r in kept.values():
            res[r["dialplan_name"]] = {"hand_built": _summary(r), "generated": _summary(gen)}
        out(res)
        return 0
    if cmd == "publish":
        b_prev = st.get("previous") or st["manifest"]
        res = publish.publish(eng, agent, plan_of(doc), target(adoption), b_prev)
        json.dump({**st, "previous": res.manifest}, open(state_file, "w"), default=str)
        out({"inserted": res.inserted, "updated": res.updated, "unchanged": res.unchanged, "removed": res.removed, "cache_cleared": res.cache,
             "new_secrets": len(res.new_secrets)})
        return 0
    if cmd == "drift":
        b = fusionpbx.build(plan_of(doc), target(adoption))
        with eng.connect() as c:
            found = service.compare(c, b, D, service.known_rows(adoption), domain)
            found["hand_built_changed"] = service.watch_extras(c, adoption["extras"], D)
            found["standard_changed"] = service.standard_drift(c, D, domain, b.features)
            found["engine_listen_in"] = service.engine_listen_in(c)
        names = {r["dialplan_uuid"]: r["dialplan_name"] for r in b.rows["v_dialplans"]}
        for k in ("changed", "missing"):
            for x in found[k]:
                x.setdefault("name", names.get(x["uuid"], ""))
        out({**{k: len(v) for k, v in found.items()}, "detail": {k: v for k, v in found.items() if v}})
        return 0
    if cmd == "checks":
        t = target(adoption)
        plan = plan_of(doc)
        res = service.run_checks(agent, plan, t) + fusionpbx.emergency_read(plan, t)
        out({"ok": all(r["ok"] for r in res), "results": [{k: r[k] for k in ("kind", "number", "expect", "got", "ok")} for r in res]})
        return 0
    if cmd == "features-preview":
        out(features.preview(eng, agent, D, domain))
        return 0
    if cmd in ("features-add", "features-remove"):
        try:
            r = (features.add if cmd == "features-add" else features.remove)(eng, agent, D, domain).as_dict()
        except features.Refused as e:
            r = e.report.as_dict()
        out(r)
        return 0 if r["outcome"] in ("added", "already added", "nothing to add", "removed", "not there") else 1
    if cmd == "reach-in":
        ext, other = args
        with eng.connect() as c:
            rows = [dict(r) for r in c.execute(text(
                "select dialplan_name, dialplan_context, dialplan_order, dialplan_xml, domain_uuid from v_dialplans where dialplan_enabled = true "
                "and ((domain_uuid = cast(:d as uuid) and dialplan_context = :n) or dialplan_context in ('global', '${domain_name}')) "
                "order by dialplan_order, dialplan_name"), {"d": D, "n": domain}).mappings()]
            listen = service.engine_listen_in(c)
        def takes(xml, code):
            """Every condition that must hold does, as FreeSWITCH would see a phone's call: the number dialed, ${user_exists} false (not a
            user), every other variable empty; a dial plan that continues takes nothing."""
            try:
                x = ET.fromstring(xml)
            except ET.ParseError:
                return False
            if x.get("continue") in ("true", "1") or not x.findall("condition"):
                return False
            last = False
            for cnd in x.findall("condition"):
                value = {"destination_number": code, "${user_exists}": "false"}.get(cnd.get("field") or "", "")
                try:
                    ok = cnd.get("field") is None or re.search(cnd.get("expression") or "", value) is not None
                except re.error:                    # PCRE Python cannot read (\Q…\E): FreeSWITCH's log says what it does
                    ok = False
                brk = cnd.get("break", "on-false")
                if ok and brk == "on-true":
                    return True
                if not ok and brk == "on-false":
                    return False
                last = ok
            return last
        res = {}
        for code in (f"*97{other}", "*3012", f"*33{other}", f"**{other}", "*8", "*97"):
            took = next((f"{r['dialplan_name']} ({'global' if r['domain_uuid'] is None or r['dialplan_context'] != domain else 'domain'}, "
                         f"order {r['dialplan_order']})" for r in rows if takes(r["dialplan_xml"] or "", code)), "no dial plan")
            res[code] = took
        out({"caller": ext, "codes": res, "engine_listen_in": [f"{x['name']} (order {x['order']})" for x in listen]})
        return 0
    raise SystemExit(__doc__)


def _summary(r):
    """A dial plan in words: its row and, in order, its conditions and actions."""
    x = ET.fromstring(r["dialplan_xml"])
    steps = []
    for c in x.findall("condition"):
        steps.append(f"if {c.get('field')} ~ {c.get('expression')}" + (f" (break {c.get('break')})" if c.get("break") else ""))
        steps += [f"  {a.tag} {a.get('application')} {a.get('data')}" + (" inline" if a.get("inline") else "") for a in c]
    return {"name": r["dialplan_name"], "order": str(r["dialplan_order"]), "continue": x.get("continue"), "enabled": r["dialplan_enabled"],
            "steps": [re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<gateway>", s) for s in steps]}


if __name__ == "__main__":
    sys.exit(main(sys.argv))
