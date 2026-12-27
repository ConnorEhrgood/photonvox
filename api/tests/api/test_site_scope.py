"""Audit 2026-11-17 §3.1: a capability asked with no site must not let a person limited to some sites act on the whole organization. Every
route that checks a capability is walked with a mixed grant (admin of one site, user of the whole organization): an organization-wide route
refuses them, and a route that keeps to sites itself must say how here. A new route fails this test until it is one or the other."""
from __future__ import annotations

import uuid

from fastapi.routing import APIRoute

from app.config import settings
from app.deps import REQUIRED
from app.main import app
from tests.api.conftest import auth, pull

T = "/tenants/{tenant_id}"
# Routes that let a site-limited person in, and how each keeps to their sites.
SITE_AWARE = {
    ("GET", T + "/sites"): "only the sites their grant reaches, with addresses: for people who may view the phone system, never a plain user",
    ("GET", T + "/phone-system"): "the document, read whole (the builder needs it); every change is checked per site",
    ("PUT", T + "/phone-system/draft"): "policy.refusal with the sites where the person may build",
    ("GET", T + "/phone-system/call-rules"): "the people at the sites where the person may view (the organization's default and each site's, as the document has them)",
    ("POST", T + "/phone-system/call-rules/preview"): "builders only, and a person or a site only where the caller may build (404 otherwise); nothing is saved, so the organization's default may be previewed by anyone who builds",
    ("PUT", T + "/phone-system/call-rules"): "policy.refusal: the organization's default is organization-wide, so only a person who may build everywhere changes it",
    ("POST", T + "/phone-system/publish"): "refused unless the version changes only their sites against the live one",
    ("GET", T + "/phone-system/versions"): "the version list (numbers, states, check counts)",
    ("POST", T + "/phone-system/versions/{number}/restore"): "policy.refusal, then the same live comparison as publishing",
    ("GET", T + "/phone-system/templates"): "the template catalog (no organization data)",
    ("POST", T + "/phone-system/draft/template"): "a site where they may build, then policy.refusal",
    ("POST", T + "/phone-system/draft/clone"): "policy.refusal",
    ("POST", T + "/phone-system/import"): "a site where they may build, then policy.refusal",
    ("GET", T + "/phone-system/users/{key}/removal"): "404 for a user at a site where they may not build",
    ("DELETE", T + "/phone-system/users/{key}"): "404 for a user at a site where they may not build, then policy.refusal",
    ("POST", T + "/sites/{site_id}/emergency-locations"): "the capability at the named site",
    ("GET", T + "/emergency"): "only the sites where they may view",
    ("GET", T + "/numbers"): "the organization's assigned numbers (needed to give one to their site)",
    ("GET", T + "/transfers"): "the organization's numbers that are on their way here, as in /numbers: they belong to no site yet; how they stand and the day, nothing else",
    ("GET", T + "/members"): "only people who share a site where they may see members",
    ("GET", T + "/dashboard"): "only the sites where they may view",
    ("GET", T + "/dashboard/phones"): "the Dashboard's Phones card and problems alone: only the sites where they may view",
    ("GET", T + "/problems"): "only problems at the sites where they may view (and those with no site); row-level security too",
    # Alerts (STEP5-PLAN §3.7, WP7)
    ("GET", T + "/alert-settings"): "only the sites where they may view; the extra addresses only for the whole organization's",
    ("PUT", T + "/alert-settings"): "403 for a site where they may not change alerts, and for the extra addresses unless whole-organization",
    ("GET", T + "/alerts"): "only problems at their sites (and those with no site); only email to themselves when site-limited",
    ("POST", T + "/sites/{site_id}/snooze"): "404 for a site they may not view, 403 where they may not change alerts",
    ("POST", T + "/problems/{problem_id}/acknowledge"): "404 for a problem at another site (row-level security too); 403 for one with no "
                                                        "site unless whole-organization",
    ("DELETE", T + "/problems/{problem_id}/acknowledge"): "as acknowledging",
    # The PhotonVox app (docs/A1-PLAN.md §8.3): your own lines, and admins' devices, links and codes, each kept to the user's site.
    ("GET", T + "/me/lines"): "only your linked users at sites your access reaches",
    ("GET", T + "/me/directory"): "only the published users at sites your access reaches",
    ("POST", T + "/me/devices"): "your grant must reach the line's site (site_not_reached)",
    ("GET", T + "/devices"): "only devices of users at sites where they may enroll phones",
    ("DELETE", T + "/devices/{device_id}"): "404 for a device at a site where they may not enroll phones",
    ("GET", T + "/phone-system/links"): "only published users at sites where they may enroll phones",
    ("PUT", T + "/phone-system/users/{user_key}/link"): "404 for a user at a site where they may not enroll phones",
    ("DELETE", T + "/phone-system/users/{user_key}/link"): "404 for a user at a site where they may not enroll phones",
    ("POST", T + "/phone-system/users/{user_key}/pairing-codes"): "404 for a user at a site where they may not enroll phones",
    ("GET", T + "/phone-system/pairing-codes"): "only codes for users at sites where they may enroll phones",
    ("DELETE", T + "/phone-system/pairing-codes/{code_id}"): "404 for a code for a user at a site where they may not enroll phones",
    ("GET", T + "/phones/setup"): "only the sites where they may enroll (app/phones/rules.py)",
    ("GET", T + "/phones"): "only phones at sites where they may view",
    ("GET", T + "/phones/removed"): "only phones removed at sites where they may view",
    ("GET", T + "/phones/{phone_id}"): "not found unless the phone's site is one where they may view",
    ("POST", T + "/phones"): "the capability at the named site (rules.site_refusal), and build there for a new user",
    ("POST", T + "/phones/{phone_id}/retry"): "not found unless the phone's site is one where they may enroll",
    ("DELETE", T + "/phones/{phone_id}"): "not found unless the phone's site is one where they may enroll",
    # A paging speaker's allow list (docs/GDMS.md section 10): reading needs view at the phone's site, changing or resending needs control there.
    ("GET", T + "/phones/{phone_id}/paging"): "not found unless the phone's site is one where they may view; people are only users at sites they may view",
    ("PUT", T + "/phones/{phone_id}/paging"): "not found unless the phone's site is one where they may control phones",
    ("POST", T + "/phones/{phone_id}/paging/push"): "not found unless the phone's site is one where they may control phones",
    # Yealink phones (docs/YEALINK.md): the same capability as adding any phone.
    ("POST", T + "/yealink/phones"): "the capability at the named site (rules.site_refusal), and build there for a new user",
    ("PUT", T + "/yealink/phones/{phone_id}/user"): "not found unless the phone's site is one where they may enroll",
    ("POST", T + "/yealink/phones/{phone_id}/address"): "not found unless the phone's site is one where they may enroll",
    ("POST", T + "/yealink/phones/{phone_id}/redirect"): "not found unless the phone's site is one where they may enroll",
    ("GET", T + "/yealink/move"): "not found unless the site is one where they may enroll",
    ("POST", T + "/yealink/move"): "not found unless the site is one where they may enroll",
    ("DELETE", T + "/yealink/move"): "not found unless the site is one where they may enroll",
    # Phone buttons (docs/PHONE-BUTTONS.md; off unless PHONE_BUTTONS names the organization: tests/api/test_buttons.py walks who may what).
    ("GET", T + "/buttons"): "the layouts for everybody and for a model, and only the sites, people and groups where they may view",
    ("GET", T + "/buttons/layouts/{scope}"): "a site's or a person's: not found unless at a site where they may view",
    ("PUT", T + "/buttons/layouts/{scope}"): "a site's or a person's: only at a site where they may build; everybody's and a model's: 403 without the whole organization",
    ("POST", T + "/buttons/layouts/{scope}/restore"): "as saving that layout",
    ("POST", T + "/buttons/copy"): "from somebody at a site where they may view, to people at sites where they may build",
    ("GET", T + "/buttons/phones"): "only phones at sites where they may view",
    ("GET", T + "/buttons/phones/{phone_id}"): "not found unless the phone's site is one where they may view",
    ("POST", T + "/buttons/phones"): "each phone: not found unless its site is one where they may control phones",
    ("POST", T + "/buttons/phones/{phone_id}/take-back"): "not found unless the phone's site is one where they may control phones",
    ("GET", T + "/me/buttons"): "only the person's own lines, at sites they reach",
    ("PUT", T + "/me/buttons/{user_key}"): "not found unless it is the person's own line, at a site they reach",
    ("POST", T + "/me/buttons/{user_key}/phones"): "not found unless it is the person's own line, at a site they reach",
    # The extension and phone level (STEP5-PLAN §3.12, WP8): each extension is at its site in the published document.
    ("GET", T + "/phones/ext"): "only extensions at the sites where they may view (row-level security too); ?site= 404 unless theirs",
    ("GET", T + "/phones/ext/{extension}"): "not found unless the extension's site is one where they may view",
    ("POST", T + "/phones/ext/{extension}/check"): "not found unless the extension's site is one where they may view",
    ("PUT", T + "/phones/ext/{extension}/expect"): "not found unless the extension's site is one where they may build (row-level "
                                                   "security: only an endpoint the monitor listed at their sites)",
}


def _routes(routes):
    """Every API route of the app, also those inside included routers (FastAPI keeps those as their own router)."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif getattr(r, "original_router", None) is not None:
            yield from _routes(r.original_router.routes)


def _deps(dependant):
    for d in dependant.dependencies:
        yield d
        yield from _deps(d)


def _mixed(fake, world, sub="a-mixed"):
    pid = fake.add_person(sub, name="Mixed")
    fake.grant(pid, world.a, "admin", [world.a1], others=[{"role": "user", "scope": {"type": "all"}, "source": "direct"}])
    assert pull(fake).ok


def test_every_route_is_organization_wide_or_says_how_it_keeps_to_sites(client, fake, world, monkeypatch):
    monkeypatch.setattr(settings, "phone_buttons", "all")       # switched off its routes are 404s for everybody, and nothing here would be checked
    _mixed(fake, world)
    walked, org_wide = set(), 0
    for route in _routes(app.routes):
        asks = {REQUIRED[d.call] for d in _deps(route.dependant) if d.call in REQUIRED}
        if not asks:
            continue
        assert len(asks) == 1, route.path
        _capability, sites = asks.pop()
        for method in route.methods:
            key = (method, route.path)
            walked.add(key)
            if sites:
                assert key in SITE_AWARE, f"{key} lets site-limited people in: say how it keeps to their sites in SITE_AWARE"
                continue
            assert key not in SITE_AWARE, f"{key} is organization-wide now: take it out of SITE_AWARE"
            path = route.path.format(tenant_id=world.a, site_id=world.a1, token_id=uuid.uuid4(), number=1)
            for sub in ("a-mixed", "a-admin-s1"):
                assert client.request(method, path, headers=auth(sub)).status_code == 403, (sub, key)
            assert client.request(method, path, headers=auth("a-admin")).status_code != 403, key     # the whole organization's admin passes
            org_wide += 1
    assert set(SITE_AWARE) <= walked, set(SITE_AWARE) - walked
    assert org_wide >= 4          # creating the phone system and the PhotonEntry tokens at least


def test_a_plain_user_cannot_list_the_organizations_sites_and_street_addresses(client, fake, world):
    """A user (softphone and their own phone) has no use for the organization's street addresses: the site list is for people who may view
    the phone system. Their own line carries its site's id, and the directory its name."""
    assert client.get(f"/tenants/{world.a}/sites", headers=auth("a-user")).status_code == 403
    assert client.get(f"/tenants/{world.a}/sites", headers=auth("a-user-s2")).status_code == 403
    assert {s["id"] for s in client.get(f"/tenants/{world.a}/sites", headers=auth("a-admin")).json()} == {world.a1, world.a2}


def test_a_mixed_grant_sees_and_builds_only_where_its_site_limited_role_reaches(client, fake, world):
    """A site-limited admin who is a whole-organization user: their reach is every site, but they may see the phone system's sites and members
    only where they are admin."""
    _mixed(fake, world)
    sites = {s["id"] for s in client.get(f"/tenants/{world.a}/sites", headers=auth("a-mixed")).json()}
    assert sites == {world.a1, world.a2}                       # they reach every site (as an admin at one, a user at the other) ...
    members = {m["name"] for m in client.get(f"/tenants/{world.a}/members", headers=auth("a-mixed")).json()}
    assert "A User S2" not in members and "A Admin S1" in members     # ... but see members only where they may (a1)
