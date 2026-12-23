"""Who may make which change to a phone system's draft (security review H1, 2026-11-13). CRITICAL module (100% branch coverage).

`vox.phone_system.build` lets someone build; on top of it:
- a change that widens what may be dialed (an international country, a blocked category or number let through, a block removed, national or
  toll-free switched back on, 211/511/611/811 or 411 switched on, a higher spend limit) or switches on eavesdrop or intercept needs `vox.calling.policy` (owners);
- a change to the organization's numbers needs `vox.number.manage`;
- someone limited to some sites may change only those sites' people, numbers, doors and site settings, nothing organization-wide (hours, menus,
  groups, mailboxes, calling, features, voice, the organization's call rules; a person's own rules and a site's ride with their site);
- nobody changes a second way out for 911 on these routes (`emergency_backup` of a site or a line): Photon staff set it (app/routes/backup911.py), and
  the routes keep the stored one (`keep_backups`), so this refusal is the second line;
- nobody changes `protections` on these routes (audit VOX-A-1): it is Photon staff's cutover step (the operator's protect-apply and republish), and
  the routes keep the stored value, so this refusal is the second line.
"""
from __future__ import annotations

from typing import Any, List, Set

from app.document.model import PhoneSystem
from app.document.validate import emergency_lines

ORG_WIDE = ("hours", "menus", "groups", "boxes", "calling", "features", "voice", "call_rules")


def widened(old: PhoneSystem, new: PhoneSystem) -> List[str]:
    """What the change opens up, in words; empty when it opens nothing."""
    o, n = old.calling, new.calling
    out = []
    if set(n.international) - set(o.international):
        out.append("international countries switched on: " + ", ".join(sorted(set(n.international) - set(o.international))))
    if n.national and not o.national:
        out.append("national calls switched on")
    if n.toll_free and not o.toll_free:
        out.append("toll-free calls switched on")
    if n.information and not o.information:
        out.append("211, 511, 611 and 811 switched on")
    if n.directory_assistance and not o.directory_assistance:
        out.append("411 (directory assistance) switched on (it can cost per call and connect onward)")
    if set(n.blocking.allow) - set(o.blocking.allow):
        out.append("blocked categories let through: " + ", ".join(sorted(set(n.blocking.allow) - set(o.blocking.allow))))
    if set(n.blocking.allow_numbers) - set(o.blocking.allow_numbers):
        out.append("blocked numbers let through")
    if set(o.blocking.block) - set(n.blocking.block):
        out.append("numbers no longer blocked")
    if n.spend_limit_usd > o.spend_limit_usd:
        out.append(f"daily spend limit raised to ${n.spend_limit_usd}")
    for f in ("eavesdrop", "intercept"):
        if getattr(new.features, f) and not getattr(old.features, f):
            out.append(f"{f} switched on")
    return out


def numbers_changed(old: PhoneSystem, new: PhoneSystem) -> bool:
    return old.numbers != new.numbers


def backups_changed(old: PhoneSystem, new: PhoneSystem) -> bool:
    """A second way out for 911 set, changed or taken out, on a site or a line that is still there (one that goes takes its own along)."""
    return any(x.emergency_backup != (was[k].emergency_backup if k in was else None)
               for now, was in ((new.sites, old.sites), (new.users, old.users)) for k, x in now.items())


def keep_backups(new: PhoneSystem, stored: PhoneSystem) -> PhoneSystem:
    """The document somebody saves, with every second way out for 911 as Photon staff left it (docs/911-SECOND-WAY-OUT.md): a site or line that is still
    there keeps its own, whatever the page sent or left out, and no other gets one. A line that no longer has a 911 number of its own has its site's
    from then on. And the number a second way out shows rings what the first 911 number rings: when somebody changes where that one goes, a call
    back over the second carrier follows by itself. A document without any comes back as it is."""
    if not any(x.emergency_backup for d in (new, stored) for part in (d.sites, d.users) for x in part.values()):
        return new
    sites = {k: s.model_copy(update={"emergency_backup": stored.sites[k].emergency_backup if k in stored.sites else None}) for k, s in new.sites.items()}
    own = {ln.path for ln in emergency_lines(new)}
    users = {k: u.model_copy(update={"emergency_backup": stored.users[k].emergency_backup if k in stored.users and f"users.{k}" in own else None})
             for k, u in new.users.items()}
    kept = new.model_copy(update={"sites": sites, "users": users})
    follow = {ln.backup.number: new.numbers[ln.number] for ln in emergency_lines(kept) if ln.backup and ln.number in new.numbers}
    return kept.model_copy(update={"numbers": {**new.numbers, **follow}})


def touched_sites(old: PhoneSystem, new: PhoneSystem) -> Set[str]:
    """The sites a change touches (their people, numbers, settings); "*" when it touches something organization-wide."""
    out: Set[str] = set()
    if any(getattr(old, part) != getattr(new, part) for part in ORG_WIDE):
        out.add("*")
    for part, site_of in (("users", lambda x: x.site), ("numbers", lambda x: x.site), ("doors", lambda x: x.site), ("pages", lambda x: x.site)):
        a, b = getattr(old, part), getattr(new, part)
        for key in set(a) | set(b):
            if a.get(key) != b.get(key):
                out |= {site_of(x) for x in (a.get(key), b.get(key)) if x is not None}
    for key in set(old.sites) | set(new.sites):
        if old.sites.get(key) != new.sites.get(key):
            out.add(key)
    return out


def refusal(old: PhoneSystem, new: PhoneSystem, can: Any, reach_all: bool, reach_sites: Set[str]) -> str:
    """Why this person may not make this change, in a sentence; empty when they may. `can(capability)` is their role's check."""
    if old.protections != new.protections:
        return "Only Photon staff can switch the phone system's protections on or off."
    if backups_changed(old, new):
        return "Only Photon staff can set or change the second way out for 911."
    opened = widened(old, new)
    if opened and not can("vox.calling.policy"):
        return "Only an owner can open up calling: " + "; ".join(opened) + "."
    if numbers_changed(old, new) and not can("vox.number.manage"):
        return "Your role does not include changing the organization's numbers."
    if not reach_all:
        touched = touched_sites(old, new)
        if "*" in touched:
            return "Your access is limited to some sites: hours, menus, groups, mailboxes and calling are the whole organization's."
        if not touched <= reach_sites:
            return "Your access is limited to some sites: this changes another site."
    return ""
