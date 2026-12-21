"""Taking a hand-built domain over in place (decision 32, ARCHITECTURE §17): read it, import it, prove the first publish changes nothing, keep the
adoption. Photon staff only (Platform → Instances). The publish that follows is an ordinary one (app/engine/service.py), which for an adopted
domain writes nothing that is already there, runs no synthetic check and leaves 911 registrations alone.

`read_domain` is the same read as engine/live/export_domain.py (which runs on its own where the app is not installed): every column the login may
read of the domain's rows, the dial plans of its own, public and global contexts, the gateways, never a secret (a deny list on top of the grants).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import re
import uuid
from typing import Any, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.compiler.compile import CompileError, Context, compile_plan
from app.document.model import PhoneSystem as Document
from app.engine import compare, fusionpbx, importer, publish
from app.carrier import PROVIDER_CARRIERS
from app.models import EngineObject, HeldNumber, PbxInstance, PhoneSystem, Site, utcnow

DENY = {
    "v_extensions": {"password"}, "v_voicemails": {"voicemail_password"}, "v_ivr_menus": {"ivr_menu_pin_number"},
    "v_gateways": {"username", "password", "auth_username"}, "v_recordings": {"recording_base64"},
    "v_users": {"password", "salt", "api_key", "user_totp_secret", "contact_uuid", "user_email"},
}
DOMAIN_TABLES = ("v_extensions", "v_extension_users", "v_voicemails", "v_destinations", "v_ivr_menus", "v_ivr_menu_options", "v_ring_groups",
                 "v_ring_group_destinations", "v_recordings", "v_users")


class TakeoverError(ValueError):
    pass


def _plain(v: Any) -> Any:
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, (uuid.UUID, decimal.Decimal)):
        return str(v)
    return v


def _select(conn: Any, table: str, where: str, args: Mapping[str, Any]) -> Optional[List[Dict[str, Any]]]:
    cols = [r[0] for r in conn.execute(text("select column_name from information_schema.columns where table_schema = current_schema() and table_name = :t "
                                            "and has_column_privilege(current_user, quote_ident(table_schema) || '.' || table_name, column_name, 'select') "
                                            "order by ordinal_position"), {"t": table})]
    cols = [c for c in cols if c not in DENY.get(table, set())]
    if not cols:
        return None
    rows = conn.execute(text(f"select {', '.join(chr(34) + c + chr(34) for c in cols)} from {table} where {where}"), dict(args)).mappings()
    return [{k: _plain(v) for k, v in r.items()} for r in rows]


def read_domain(conn: Any, domain_name: str) -> Dict[str, Any]:
    found = conn.execute(text("select domain_uuid, domain_name, domain_enabled from v_domains where domain_name = :n"), {"n": domain_name}).first()
    if found is None:
        raise TakeoverError(f"the engine has no domain {domain_name!r}")
    d = str(found.domain_uuid)
    out: Dict[str, Any] = {"domain": {"domain_uuid": d, "domain_name": found.domain_name, "domain_enabled": found.domain_enabled}, "tables": {}}
    for t in DOMAIN_TABLES:
        out["tables"][t] = _select(conn, t, "domain_uuid = cast(:d as uuid)", {"d": d})
    out["tables"]["v_dialplans"] = _select(conn, "v_dialplans", "domain_uuid = cast(:d as uuid) or domain_uuid is null or dialplan_context in ('public', 'global')", {"d": d})
    ids = [r["dialplan_uuid"] for r in out["tables"]["v_dialplans"] or []]
    out["tables"]["v_dialplan_details"] = _select(conn, "v_dialplan_details", "dialplan_uuid = any(cast(:ids as uuid[]))", {"ids": ids})
    out["tables"]["v_gateways"] = _select(conn, "v_gateways", "true", {})
    return out


def prove(export: Mapping[str, Any], ps_id: str, site_id: str, upstream: str, timezone: str = "America/New_York") -> Dict[str, Any]:
    """Import, compile, and compare: the adoption to keep, the document, and the proof. Raises when the first publish would change anything."""
    imp = importer.import_domain(export, site_id)
    doc = Document.model_validate(imp.document)
    D = export["domain"]["domain_uuid"]
    ctx = Context(domain=export["domain"]["domain_name"], timezones={site_id: timezone}, upstreams={"national": [upstream]},
                  emergency_gateway=upstream, assigned_numbers=set(doc.numbers), adopted=True)
    plan = compile_plan(doc, ctx)
    regenerated = fusionpbx.build(plan, fusionpbx.Target(ps_id, D, {}, adoption=fusionpbx.Adoption(imp.objects, imp.rows, imp.ids, {})))
    adoption = fusionpbx.Adoption(imp.objects, imp.rows, imp.ids, regenerated.meanings)
    first = fusionpbx.build(plan, fusionpbx.Target(ps_id, D, {}, adoption=adoption))
    live = compare.live_rows(export)
    diff = compare.rows_diff(first, live)
    if diff:
        new, changed = compare.summary(diff)
        raise TakeoverError(f"the first publish would not be a no-op ({new} new rows, {changed} changed): nothing adopted")
    understanding = compare.behavior_diff(compare.behavior(live, D), compare.behavior(compare.as_rows(regenerated), D))
    by_key = {f"{t}:{r[fusionpbx.KEYS[t]]}": r for t in fusionpbx.TABLES for r in (export["tables"].get(t) or [])}
    from app.engine.service import extra_hash
    extras = {f"{t}:{u}": extra_hash(by_key[f"{t}:{u}"]) for t, u in imp.extras if f"{t}:{u}" in by_key}
    return {"document": doc.model_dump(mode="json"),
            "adoption": {"objects": {k: [list(x) for x in v] for k, v in imp.objects.items()}, "rows": imp.rows, "ids": imp.ids,
                         "meanings": regenerated.meanings, "extras": extras,
                         # the regenerated rows, without the secret columns (the build only names their kind; nothing secret is kept)
                         "fresh": {k: {c: v for c, v in r.items() if not isinstance(v, fusionpbx.Secret)} for k, r in compare.as_rows(regenerated).items()}},
            "objects": len(first.adopted), "rows": sum(len(first.rows[t]) for t in fusionpbx.TABLES), "extras": len(extras),
            "understanding": understanding,
            "report": [{"what": i.what, "outcome": i.outcome, "detail": i.detail} for i in imp.report]}


def adopt(db: Session, instance: PbxInstance, tenant_id: uuid.UUID, site_id: uuid.UUID, domain_name: str, conn: Any) -> Dict[str, Any]:
    """Read the domain through `conn` (the instance's login), prove the takeover, and keep it: a phone system for the organization, its draft the
    imported document, its numbers assigned to the organization. Nothing is written to the engine here."""
    if db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalars().first():
        raise TakeoverError("this organization already has a phone system")
    if db.execute(select(Site).where(Site.id == site_id, Site.tenant_id == tenant_id)).scalar_one_or_none() is None:
        raise TakeoverError("that site is not the organization's")         # (audit VOX-A-10; the CLI's set-911 checks the same)
    export = read_domain(conn, domain_name)
    if db.execute(select(PhoneSystem).where(PhoneSystem.domain_uuid == uuid.UUID(export["domain"]["domain_uuid"]))).scalars().first():
        raise TakeoverError("this domain already belongs to a phone system")
    upstream = (instance.emergency_upstream or (instance.routing or {}).get("national", [None])[0])
    if not upstream:
        raise TakeoverError("the instance names no upstream (routing.national and emergency_upstream): set them before adopting")
    ps = PhoneSystem(id=uuid.uuid4(), tenant_id=tenant_id, instance_id=instance.id, domain_name=export["domain"]["domain_name"],
                     domain_uuid=uuid.UUID(export["domain"]["domain_uuid"]), status="new")
    proof = prove(export, str(ps.id), str(site_id), upstream)
    for number in proof["document"]["numbers"]:
        held = db.get(HeldNumber, number)
        if held is not None and held.tenant_id not in (None, tenant_id):
            raise TakeoverError(f"number …{number[-4:]} is assigned to another organization")
        if held is not None and held.carrier in PROVIDER_CARRIERS:
            raise TakeoverError(f"number …{number[-4:]} is held through Telnyx, and a phone system taken over in place keeps its own routes: take it out of the domain, or use a phone system built here")
        if held is None:
            db.add(HeldNumber(number=number, tenant_id=tenant_id, carrier="htc", note="adopted with its domain (decision 32)"))
        else:
            held.tenant_id = tenant_id
    ps.draft, ps.adoption = proof["document"], proof["adoption"]
    db.add(ps)
    db.flush()
    return {"phone_system_id": str(ps.id), "objects": proof["objects"], "rows": proof["rows"], "extras": proof["extras"],
            "understanding": proof["understanding"], "report": proof["report"]}


def readopt(db: Session, ps: PhoneSystem, instance: PbxInstance, conn: Any) -> Dict[str, Any]:
    """Prove the takeover again with this build's importer (the engine read again; nothing written there) and keep the new adoption and document:
    still a no-op, or nothing changes. For a domain adopted by an earlier importer (one without the regenerated rows, or a document field
    it lacked). Its protections, if any were set, stay set. Refused while call rules are in the draft or still written on the engine: the importer reads
    none, and the engine's rows already hold what they wrote (clear them and publish first, then readopt)."""
    export = read_domain(conn, ps.domain_name)
    site = next(iter((ps.draft or {}).get("sites") or {}), None)
    upstream = instance.emergency_upstream or (instance.routing or {}).get("national", [None])[0]
    if not site or not upstream:
        raise TakeoverError("the phone system has no site, or the instance no upstream")
    d = ps.draft or {}
    ruled = bool(d.get("call_rules")) or any(x.get("call_rules") for k in ("sites", "users") for x in (d.get(k) or {}).values())
    written = any(db.execute(select(EngineObject.managed).where(EngineObject.phone_system_id == ps.id)).scalars())      # (a JSON null is not a record)
    if ruled or written:
        raise TakeoverError("the phone system has call rules (ring times or what happens when nobody answers), and a readoption would read the engine's "
                            "current values as the original ones: clear the rules and publish, then readopt; nothing changed")
    proof = prove(export, str(ps.id), site, upstream)
    kept = {k: v for k, v in (ps.adoption or {}).items() if k in ("retire", "retired_rows", "outside", "kept")}
    # A hand-built dial plan PhotonVox keeps (import-routes-apply) is managed, not a watched extra, whatever the importer finds; one it
    # retired (protect-apply) is managed too, off while protected and on again by a version without protections.
    managed = set(kept.get("kept") or {}) | {f"v_dialplans:{u}" for u in kept.get("retire") or []}
    extras = {k: v for k, v in proof["adoption"]["extras"].items() if k not in managed}
    document = with_draft_settings(ps.draft, proof["document"])
    ps.adoption, ps.draft, ps.draft_updated_at = {**proof["adoption"], "extras": extras, **kept}, document, utcnow()     # a publish in flight for the page sees the stamp move
    db.flush()
    return {"objects": proof["objects"], "rows": proof["rows"], "extras": proof["extras"], "understanding": proof["understanding"],
            "report": proof["report"]}


def with_draft_settings(old: Optional[Mapping[str, Any]], fresh: Mapping[str, Any]) -> Dict[str, Any]:
    """The importer's fresh document with what the operator set on the draft that the engine cannot show it: the protections flag, each
    site's outside-line prefix, and whether 211/511/611/811 and 411 are on (`calling.information`, `calling.directory_assistance`). Without them a readoption would quietly turn
    a protected draft back into an unprotected one: the retired dial plans go back to the state stored for them, the routes PhotonVox
    generates are no longer generated, and 9-911 is gone, while the next publish still ends `ready` (an unprotected adopted publish runs no
    emergency read); and the N11 numbers would quietly stop at the next publish. Each switch is kept when the draft has it on and never made
    up (what the importer finds is off). Refused when a prefix would now start an extension (the engine has one since)."""
    old = old or {}
    out: Dict[str, Any] = dict(fresh)
    if old.get("protections"):
        out["protections"] = True
    for switch in CALLING_SWITCHES:
        if (old.get("calling") or {}).get(switch):
            out["calling"] = {**(out.get("calling") or {}), switch: True}
    sites = {k: dict(v) for k, v in (out.get("sites") or {}).items()}
    for key, was in (old.get("sites") or {}).items():
        if not was.get("outside_prefix"):
            continue
        if key not in sites:
            raise TakeoverError(f"the draft's site {key!r} sets the outside-line prefix {was['outside_prefix']!r}, and the engine's domain no longer "
                                "gives a site of that name: nothing changed")
        sites[key]["outside_prefix"] = was["outside_prefix"]
    out["sites"] = sites
    clash = [p for p in document_problems(Document.model_validate(out)) if p.code == "extension_prefix"]
    if clash:
        raise TakeoverError(f"{clash[0].message} ({clash[0].path}); nothing changed")
    return out


def retire_ids(ps: PhoneSystem, export: Mapping[str, Any], names: List[str]) -> List[str]:
    """The ids of the hand-built dial plans named (each must be one of the adoption's extras: PhotonVox never retires its own or another domain's;
    or already retired by it, which makes naming it again, as a repeated command does, no change)."""
    extras = {k.split(":", 1)[1] for k in (ps.adoption or {}).get("extras", {}) if k.startswith("v_dialplans:")}
    by_name = {r["dialplan_name"]: r["dialplan_uuid"] for r in export["tables"].get("v_dialplans") or []
               if r.get("domain_uuid") == export["domain"]["domain_uuid"] and r["dialplan_uuid"] in extras}
    for row in ((ps.adoption or {}).get("retired_rows") or {}).values():
        by_name.setdefault(row["dialplan_name"], row["dialplan_uuid"])
    missing = [n for n in names if n not in by_name]
    if missing:
        raise TakeoverError(f"not a hand-built dial plan of this domain: {', '.join(missing)}")
    return [by_name[n] for n in names]


OUTSIDE_PREFIXES = ("8", "9", "none")


def with_outside_prefix(draft: Optional[Mapping[str, Any]], prefix: str, site: Optional[str] = None) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """The document with one site's outside-line prefix set ("8" or "9") or cleared ("none"): (the document, the site's key, what it was). The
    prefix is optional on every outbound route the compiler writes (app/compiler/compile.py `_prefixed`: "^(?:9)?…"), never required: a
    number dialed without it routes as before, and with it the same, which is also how 9911 and 9933 reach the emergency route. The site
    is named when the document has more than one."""
    if prefix not in OUTSIDE_PREFIXES:
        raise TakeoverError("the outside-line prefix is 8, 9 or none")
    sites = (draft or {}).get("sites") or {}
    if site is None:
        if len(sites) != 1:
            raise TakeoverError(f"the document has {len(sites)} sites: name the one with --site <key> ({', '.join(sorted(sites)) or 'none'})")
        site = next(iter(sites))
    if site not in sites:
        raise TakeoverError(f"the document has no site {site!r}")
    was = sites[site].get("outside_prefix")
    return {**(draft or {}), "sites": {**sites, site: {**sites[site], "outside_prefix": None if prefix == "none" else prefix}}}, site, was


# The document's two switches for the N11 numbers, each its own route: 211/511/611/811 and 411 (compiler/classes.py).
CALLING_SWITCHES = ("information", "directory_assistance")


def _with_calling_switch(draft: Optional[Mapping[str, Any]], switch: str, on: bool) -> Dict[str, Any]:
    d = dict(draft or {})
    d["calling"] = {**(d.get("calling") or {}), switch: on}
    return d


def with_information(draft: Optional[Mapping[str, Any]], on: bool) -> Dict[str, Any]:
    """The document with 211, 511, 611 and 811 switched on or off (`calling.information`, compiler/classes.INFORMATION). Nothing else in
    the document changes (411 is not touched: `with_directory_assistance`); the route they take is written by the next publish, and the version
    before has them off (an undo takes them away)."""
    return _with_calling_switch(draft, "information", on)


def with_directory_assistance(draft: Optional[Mapping[str, Any]], on: bool) -> Dict[str, Any]:
    """The document with 411 switched on or off (`calling.directory_assistance`, compiler/classes.DIRECTORY_ASSISTANCE). Nothing else in the
    document changes (211, 511, 611 and 811 are not touched); the route is written by the next publish, and the version before has it off."""
    return _with_calling_switch(draft, "directory_assistance", on)


def _switch_was(draft: Optional[Mapping[str, Any]], switch: str) -> bool:
    return bool(((draft or {}).get("calling") or {}).get(switch))


def _would_write(b: fusionpbx.Build, diff: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows a publish would write, one line each, in words: the table, new or changed, the dial plan's name (a detail by its dial plan),
    the columns that change and, for a dial plan detail's data, the value now and as built."""
    by_id = {(t, r[fusionpbx.KEYS[t]]): r for t in fusionpbx.TABLES for r in b.rows[t]}
    names = {r["dialplan_uuid"]: r["dialplan_name"] for r in b.rows["v_dialplans"]}
    out = []
    for d in diff:
        row = by_id[(d["table"], d["id"])]
        if d["table"] == "v_dialplans":
            what = row["dialplan_name"]
        elif d["table"] == "v_dialplan_details":
            what = f"{names.get(row['dialplan_uuid'], '?')}: {row['dialplan_detail_tag']} {row['dialplan_detail_type']}"
        else:
            what = d["id"]
        line: Dict[str, Any] = {"table": d["table"], "kind": d["kind"], "what": what, "columns": d.get("columns", [])}
        data = (d.get("values") or {}).get("dialplan_detail_data")
        if data:
            line["data"] = {"live": data["live"], "build": data["build"]}
        out.append(line)
    return sorted(out, key=lambda x: (x["table"], x["what"], x["kind"]))


def protect_preview(db: Session, ps: PhoneSystem, instance: PbxInstance, conn: Any, names: List[str], caller: str,
                    outside_prefix: Optional[str] = None, site: Optional[str] = None, information: Optional[bool] = None,
                    directory_assistance: Optional[bool] = None) -> Dict[str, Any]:
    """The protections version, as a dry run against the engine as it is now (read): every row it would add or change, the hand-built dial plans
    it would retire, the site's outside-line prefix if one is given (with_outside_prefix), 211/511/611/811 and 411 switched on or off if those are
    given (with_information, with_directory_assistance), and where a call out to each test number goes now and after (read from the dial plans, never called): each form people dial in `forms`, one by one, and 911 and 933 as the engine's dial
    plans would take them after the publish (`emergency`, the read the publish itself ends with). Nothing is written, here or on the engine."""
    from app.engine import service
    export = read_domain(conn, ps.domain_name)
    ids = retire_ids(ps, export, names)
    real, real_draft = ps.adoption, ps.draft
    draft, changed_site, was = (ps.draft or {}), None, None
    if outside_prefix is not None:
        draft, changed_site, was = with_outside_prefix(draft, outside_prefix, site)
    info_was, dir_was = _switch_was(draft, "information"), _switch_was(draft, "directory_assistance")
    if information is not None:
        draft = with_information(draft, information)
    if directory_assistance is not None:
        draft = with_directory_assistance(draft, directory_assistance)
    ps.adoption, ps.draft = _retiring(real or {}, export, ids), {**draft, "protections": True}   # for this build only; restored below
    blocking: List[Dict[str, str]] = []
    try:
        ctx = service.context(db, ps, instance)
        try:
            plan = compile_plan(Document.model_validate(ps.draft), ctx)
        except CompileError as e:
            # The dry run still shows what would change; what stops the real publish is listed (a 911 address not yet validated, typically).
            blocking = [{"path": p.path, "code": p.code, "message": p.message} for p in e.problems]
            if any(p.code != "emergency_location_unvalidated" for p in e.problems):
                raise TakeoverError(f"the document does not compile: {blocking[0]['message']}")
            doc = Document.model_validate(ps.draft)
            assumed = {sid: {st.emergency_location} for sid, st in doc.sites.items()}       # as if the 911 address were validated
            ctx = dataclasses.replace(ctx, validated_locations=assumed)
            plan = compile_plan(doc, ctx)
        target = publish.with_managed(service.target(ps, instance), service.manifest(db, ps))       # as a publish builds it: put-backs included
        b = fusionpbx.build(plan, target)
    finally:
        ps.adoption, ps.draft = real, real_draft
    live = compare.live_rows(export)
    diff = compare.rows_diff(b, live)
    after = {k: v for k, v in live.items()}
    for t in fusionpbx.TABLES:
        for r in b.rows[t]:
            after[f"{t}:{r[fusionpbx.KEYS[t]]}"] = {**after.get(f"{t}:{r[fusionpbx.KEYS[t]]}", {}), **r}

    D, name = export["domain"]["domain_uuid"], export["domain"]["domain_name"]
    before_calls, after_calls = compare.outbound(live, D, name, caller), compare.outbound(after, D, name, caller)
    forms = tuple(n for n, _ in compare.FORMS)
    new, changed = compare.summary(diff)
    return {"blocking_the_publish": blocking, "new_rows": new, "changed_rows": changed,
            "changes": sorted({f"{d['table']} {', '.join(d.get('columns') or [])}".strip() for d in diff if d["kind"] == "changed"}),
            "new": sorted({f"{d['table']}" for d in diff if d["kind"] == "new row"}),
            "new_dialplans": sorted(r["dialplan_name"] for r in b.rows["v_dialplans"] if f"v_dialplans:{r['dialplan_uuid']}" not in live),
            "retired": sorted(n for n in names),
            **({"outside_prefix": {"site": changed_site, "now": was, "after": None if outside_prefix == "none" else outside_prefix}}
               if outside_prefix is not None else {}),
            **({"information": {"now": info_was, "after": information}} if information is not None else {}),
            **({"directory_assistance": {"now": dir_was, "after": directory_assistance}} if directory_assistance is not None else {}),
            "would_write": _would_write(b, diff),
            "calls_out": {n: {"now": before_calls[n], "after": after_calls[n]} for n in before_calls},
            "forms": compare.forms_diff(compare.outbound(live, D, name, caller, forms), compare.outbound(after, D, name, caller, forms)),
            "emergency": compare.emergency_live(after, D, name, plan, target.gateways) + fusionpbx.emergency_read(plan, target),
            "checks": [c["number"] for c in fusionpbx.checks(plan, target)]}


def _retiring(adoption: Mapping[str, Any], export: Mapping[str, Any], ids: List[str]) -> Dict[str, Any]:
    """The adoption with these hand-built dial plans managed from now on (their rows as they are now; no longer watched as hand-built extras),
    beside the ones retired before (since 2026-12-12: retiring one more, HUEPC's Emergency-911 say, never drops the earlier ones, which a
    publish would then delete)."""
    already = set(adoption.get("retire") or [])          # kept as they were when retired (switched on): the row on the engine now is switched off
    rows = {f"v_dialplans:{r['dialplan_uuid']}": r for r in export["tables"].get("v_dialplans") or []
            if r["dialplan_uuid"] in ids and r["dialplan_uuid"] not in already}
    off = sorted(r["dialplan_name"] for r in rows.values() if r.get("dialplan_enabled") not in (True, "true", "t"))
    if off:
        # The copy kept here is what a version without protections switches back on: a row read while switched off (the undo's first two
        # commands done, its switch-on not yet) would be kept as off, and stay off for good, with a wrong hash for the drift check.
        raise TakeoverError(f"{', '.join(off)}: switched off on the engine and not retired by PhotonVox: switch it on first (docs/DEPLOY.md, the "
                            "undo's last command), then retire it; nothing changed")
    extras = {k: v for k, v in (adoption.get("extras") or {}).items() if k.split(":", 1)[1] not in ids}
    retire = list(dict.fromkeys(list(adoption.get("retire") or []) + list(ids)))
    return {**adoption, "retire": retire, "retired_rows": {**(adoption.get("retired_rows") or {}), **rows}, "extras": extras}


def unretire(db: Session, ps: PhoneSystem, names: List[str]) -> Dict[str, Any]:
    """The undo of retiring these dial plans (protect-apply): no longer PhotonVox's, watched again by the hash of the row as it was when
    retired (switched on), and their records of what was published dropped, so no later publish removes them. Nothing is written to the
    engine: the row stays switched off there until the operator switches it on (docs/DEPLOY.md gives the command); until then the drift
    check reports it changed."""
    from app.engine.service import extra_hash
    from app.models import EngineObject
    a = dict(ps.adoption or {})
    rows = dict(a.get("retired_rows") or {})
    by_name = {r.get("dialplan_name"): r["dialplan_uuid"] for r in rows.values()}
    missing = [n for n in names if n not in by_name]
    if not names or missing:
        raise TakeoverError(f"not a dial plan PhotonVox retires here: {', '.join(missing) or '(none named)'}")
    ids = {by_name[n] for n in names}
    back = {k: r for k, r in rows.items() if r["dialplan_uuid"] in ids}
    ps.adoption = {**a, "retire": [u for u in a.get("retire") or [] if u not in ids],
                   "retired_rows": {k: r for k, r in rows.items() if k not in back},
                   "extras": {**(a.get("extras") or {}), **{k: extra_hash(r) for k, r in back.items()}}}
    for u in ids:
        db.execute(delete(EngineObject).where(EngineObject.phone_system_id == ps.id, EngineObject.table_name == "v_dialplans",
                                              EngineObject.object_uuid == uuid.UUID(u)))
    return {"unretired": sorted(names), "switch_on": sorted(ids)}


def protect_apply(ps: PhoneSystem, export: Mapping[str, Any], names: List[str], outside_prefix: Optional[str] = None,
                  site: Optional[str] = None, information: Optional[bool] = None, directory_assistance: Optional[bool] = None) -> Dict[str, Any]:
    """The draft becomes the protections version (`protections: true`), with these hand-built dial plans switched off by it (and back on by any
    version without protections, an undo included), and, when given, the site's outside-line prefix set or cleared (with_outside_prefix) and
    211/511/611/811 and 411 switched on or off (with_information, with_directory_assistance). The next publish publishes it. Nothing is written to the engine here. Run again, it is the same draft."""
    ids = retire_ids(ps, export, names)
    draft, changed_site, was = (ps.draft or {}), None, None
    if outside_prefix is not None:
        draft, changed_site, was = with_outside_prefix(draft, outside_prefix, site)
        doc = Document.model_validate({**draft, "protections": True})
        clash = [p for p in document_problems(doc) if p.code == "extension_prefix"]
        if clash:
            raise TakeoverError(f"{clash[0].message} ({clash[0].path}); nothing changed")
    info_was, dir_was = _switch_was(draft, "information"), _switch_was(draft, "directory_assistance")
    if information is not None:
        draft = with_information(draft, information)
    if directory_assistance is not None:
        draft = with_directory_assistance(draft, directory_assistance)
    ps.adoption = _retiring(ps.adoption or {}, export, ids)
    ps.draft, ps.draft_updated_at = {**draft, "protections": True}, utcnow()
    return {"protections": True, "retire": names,
            **({"outside_prefix": {"site": changed_site, "was": was, "now": None if outside_prefix == "none" else outside_prefix}}
               if outside_prefix is not None else {}),
            **({"information": {"was": info_was, "now": information}} if information is not None else {}),
            **({"directory_assistance": {"was": dir_was, "now": directory_assistance}} if directory_assistance is not None else {})}


def document_problems(doc: Document) -> List[Any]:
    """The document's own problems apart from the outside world's (numbers, validated addresses): for a change that must not break it."""
    from app.document.validate import problems
    return problems(doc, {sid: {st.emergency_location} for sid, st in doc.sites.items()}, None, adopted=True)


# ---- hand-built dial plans managed exactly as they are (HUEPC's Emergency-911: docs/DEPLOY.md, "HUEPC: the 911 route managed") ----

# A secret a dial plan may carry in its XML or a detail (a PIN for paging, DISA, recordings; a password): kept rows never hold one, since the
# adoption is stored in PhotonVox's database in the clear (takeover keeps hand-built rows only as hashes otherwise).
SECRET_RE = re.compile(r"(pin_number|pin|password|passwd|secret)\s*=", re.IGNORECASE)


def kept_rows(ps: PhoneSystem, export: Mapping[str, Any], names: List[str]) -> Dict[str, Dict[str, Any]]:
    """The rows ("table:id" -> row) of the hand-built dial plans named and of their details, as read now. Each must be one of the
    adoption's watched extras of this domain (never a dial plan PhotonVox builds, retires or keeps already, never another domain's), named
    once, in the domain's own context or the public one (a row in `global`, `${domain_name}` or another domain's context runs in other
    domains' calls), and unchanged since it was adopted (its hash and its details' hashes as the adoption watches them: a hand edit since
    is not made PhotonVox's). Every detail must carry this domain (the writer touches nothing of another domain or of none). None may
    carry a secret (SECRET_RE: kept rows are stored as they are), and none may take an emergency number (911 or 933, with 9 or a site's
    outside-line prefix) ahead of the emergency route (fusionpbx.kept_before_emergency: it would carry that call on a transfer, with its
    own caller ID; emergency_read would fail every publish after)."""
    from app.engine.service import extra_hash
    if not names:
        raise TakeoverError("name at least one hand-built dial plan")
    D, own = export["domain"]["domain_uuid"], export["domain"]["domain_name"]
    watched = (ps.adoption or {}).get("extras", {})
    extras = {k.split(":", 1)[1] for k in watched if k.startswith("v_dialplans:")}
    dps = [r for r in export["tables"].get("v_dialplans") or [] if r.get("domain_uuid") == D and r["dialplan_uuid"] in extras]
    prefixes = sorted({str(x.get("outside_prefix")) for x in ((ps.draft or {}).get("sites") or {}).values() if x.get("outside_prefix")})
    emergency = fusionpbx.emergency_numbers({"outside_prefixes": prefixes})
    out: Dict[str, Dict[str, Any]] = {}
    for name in names:
        found = [r for r in dps if r["dialplan_name"] == name]
        if len(found) != 1:
            raise TakeoverError(f"not one hand-built dial plan of this domain: {name} ({len(found)} found)")
        dp = found[0]
        if dp.get("dialplan_context") not in (own, "public"):
            raise TakeoverError(f"{name}: its context is {dp.get('dialplan_context')!r}, not the domain's own or public: it runs in other "
                                "domains' calls, so PhotonVox does not keep it")
        rows = {f"v_dialplans:{dp['dialplan_uuid']}": dict(dp)}
        for det in export["tables"].get("v_dialplan_details") or []:
            if det["dialplan_uuid"] != dp["dialplan_uuid"]:
                continue
            if det.get("domain_uuid") != D:
                raise TakeoverError(f"{name}: a detail of it carries no domain or another one (as FusionPBX's screens sometimes leave them): "
                                    "PhotonVox writes only rows of the domain, so it cannot keep this dial plan")
            rows[f"v_dialplan_details:{det['dialplan_detail_uuid']}"] = dict(det)
        edited = sorted(k for k, r in rows.items() if watched.get(k) != extra_hash(r))
        if edited:
            raise TakeoverError(f"{name}: changed since the takeover ({len(edited)} of its rows differ from what the drift check watches): "
                                "look at the drift check first (hand_built_changed), then readopt if the change is meant; nothing kept")
        if any(SECRET_RE.search(str(v)) for r in rows.values() for v in r.values() if isinstance(v, str)):
            raise TakeoverError(f"{name}: it carries a PIN or a password, and kept rows are stored as they are: PhotonVox does not keep it")
        took = fusionpbx.kept_before_emergency(rows, emergency)
        if took:
            raise TakeoverError(f"{name}: it takes {', '.join(sorted({n for _n, _o, n in took}))} at order {took[0][1]}, before PhotonVox's "
                                "emergency route; it carries such a call on a transfer within the domain (redial *870, *67, a speed dial), "
                                "with its own caller ID. Connor decides first (docs/ENGINE.md, \"What actually carries 911 on HUEPC\"): "
                                "retire it, or leave it watched as it is")
        out.update(rows)
    return out


def _keeping(adoption: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """The adoption with these rows kept (managed as they are) and no longer watched as hand-built extras."""
    extras = {k: v for k, v in (adoption.get("extras") or {}).items() if k not in rows}
    return {**adoption, "kept": {**(adoption.get("kept") or {}), **rows}, "extras": extras}


def import_routes_preview(db: Session, ps: PhoneSystem, instance: PbxInstance, conn: Any, names: List[str], caller: str) -> Dict[str, Any]:
    """The hand-built dial plans named, kept, as a dry run against the engine as it is now (read): the rows PhotonVox would manage, what the
    next publish of the draft would write with them (for a domain whose engine holds what is published: nothing at all), and where a call
    out to each test number goes now and after (read from the dial plans, never called). Nothing is written, here or on the engine."""
    from app.engine import service
    export = read_domain(conn, ps.domain_name)
    rows = kept_rows(ps, export, names)
    real = ps.adoption
    ps.adoption = _keeping(real or {}, rows)                    # for this build only; restored below
    try:
        try:
            plan = compile_plan(Document.model_validate(ps.draft), service.context(db, ps, instance))
        except CompileError as e:
            raise TakeoverError(f"the draft does not compile: {e.problems[0].message}") from None
        b = fusionpbx.build(plan, publish.with_managed(service.target(ps, instance), service.manifest(db, ps)))
    finally:
        ps.adoption = real
    live = compare.live_rows(export)
    diff = compare.rows_diff(b, live)
    D, name = export["domain"]["domain_uuid"], export["domain"]["domain_name"]
    now, after = compare.outbound(live, D, name, caller), compare.outbound({**live, **compare.as_rows(b)}, D, name, caller)
    new, changed = compare.summary(diff)
    return {"kept": sorted(names), "dialplans": sum(k.startswith("v_dialplans:") for k in rows),
            "details": sum(k.startswith("v_dialplan_details:") for k in rows),
            "kept_rows_the_publish_would_write": sorted(d["table"] + ":" + d["id"] for d in diff if f"{d['table']}:{d['id']}" in rows),
            "new_rows": new, "changed_rows": changed,
            "calls_out": {n: {"now": now[n], "after": after[n]} for n in now}, "calls_out_unchanged": now == after}


def import_routes_apply(ps: PhoneSystem, export: Mapping[str, Any], names: List[str]) -> Dict[str, Any]:
    """Keep the hand-built dial plans named, as they are now (managed from now on; no longer watched). Nothing is written to the engine."""
    rows = kept_rows(ps, export, names)
    ps.adoption = _keeping(ps.adoption or {}, rows)
    return {"kept": sorted(names), "rows": len(rows)}


def import_routes_undo(db: Session, ps: PhoneSystem, names: List[str]) -> Dict[str, Any]:
    """Back to watched: the kept dial plans named, and their details, become hand-built extras again (hashed as PhotonVox kept them), and
    their records of what the last publish wrote are dropped, so no later publish removes them from the engine. Nothing is written there."""
    from app.engine.service import extra_hash
    from app.models import EngineObject
    kept = dict((ps.adoption or {}).get("kept") or {})
    ids = {r["dialplan_uuid"] for k, r in kept.items() if k.startswith("v_dialplans:") and r.get("dialplan_name") in names}
    found = {kept[f"v_dialplans:{u}"]["dialplan_name"] for u in ids}
    if not names or set(names) - found:
        raise TakeoverError(f"not a dial plan PhotonVox keeps here: {', '.join(sorted(set(names) - found)) or '(none named)'}")
    back = {k: r for k, r in kept.items() if r.get("dialplan_uuid") in ids}
    ps.adoption = {**ps.adoption, "kept": {k: r for k, r in kept.items() if k not in back},
                   "extras": {**(ps.adoption.get("extras") or {}), **{k: extra_hash(r) for k, r in back.items()}}}
    for k in back:
        table, uid = k.split(":", 1)
        db.execute(delete(EngineObject).where(EngineObject.phone_system_id == ps.id, EngineObject.table_name == table,
                                              EngineObject.object_uuid == uuid.UUID(uid)))
    return {"watched_again": sorted(names), "rows": len(back)}
