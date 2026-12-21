"""A native app's PhotonID token (the Android app, OIDC_APP_CLIENT_IDS): accepted on the app's own enrollment routes (deps.APP_ROUTES) and refused
everywhere else, with the same 401 as any other app's token (docs/A3-SIGNIN.md). The enroll route itself is unchanged: the app enrolls the way
the browser does."""
from __future__ import annotations

import pytest
from fastapi import Request

from app import deps
from app.config import settings
from app.deps import APP_ROUTES, _app_may_call
from app.main import app
from tests.api.conftest import token_for
from tests.api.test_devices import GATEWAY, Dev, link, ready, tenant_of   # noqa: F401 - ready is a fixture
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures ready needs
from tests.api.test_site_scope import _routes

WEB, APP = "vox-web", "vox-android"


def bearer(sub, client_id=APP, form="client_id"):
    return {"Authorization": f"Bearer {token_for(sub, **{form: client_id})}"}


@pytest.fixture()
def native(monkeypatch):
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)


def enroll_body(world, user_key="u-ada-front"):
    return Dev().enroll(world.a, user_key, platform="android", model="Pixel 8", app_version="0.9.0", label="")


def test_the_app_walks_the_whole_sign_in_and_can_undo_it(client, world, ready, monkeypatch):
    link(client, world, "u-ada-front", "a-user")
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)
    base = tenant_of(world)
    for form in ("client_id", "azp"):                                    # Zitadel's access tokens carry either
        h = bearer("a-user", form=form)
        me = client.get("/me", headers=h)
        assert me.status_code == 200, me.text
        assert [t["id"] for t in me.json()["tenants"]] == [world.a]
        lines = client.get(f"{base}/me/lines", headers=h)
        assert lines.status_code == 200 and [(l["user"], l["state"], l["device_url"]) for l in lines.json()["lines"]] == [
            ("u-ada-front", "ready", GATEWAY["device_url"])]
    h = bearer("a-user")
    r = client.post(f"{base}/me/devices", headers=h, json=enroll_body(world))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["gateway_url"] == GATEWAY["device_url"] and body["line"]["user"] == "u-ada-front"
    # it is the same device row the browser makes: the web client sees it and may list it
    mine = client.get("/me/devices", headers=bearer("a-user", WEB)).json()["devices"]
    assert [(d["id"], d["enrolled_via"], d["state"]) for d in mine] == [(body["device_id"], "photonid", "active")]
    r = client.delete(f"/me/devices/{body['device_id']}", headers=h)
    assert r.status_code == 200 and r.json()["revoked_at"]


def test_the_app_token_is_refused_on_every_other_route(client, world, ready, monkeypatch):
    link(client, world, "u-ada-front", "a-user")
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)
    base = tenant_of(world)
    for who in ("a-user", "a-admin"):                                    # an admin's token gets no more
        h = bearer(who)
        for method, path in (("GET", base), ("GET", "/me/devices"), ("GET", f"{base}/me/directory"), ("GET", f"{base}/devices"),
                             ("GET", f"{base}/phone-system/links"), ("POST", f"{base}/phone-system/users/u-ada-front/pairing-codes"),
                             ("PUT", f"{base}/phone-system/users/u-ada-front/link"), ("PUT", f"{base}/phone-system/draft"),
                             ("DELETE", f"{base}/devices/00000000-0000-0000-0000-000000000000")):
            r = client.request(method, path, headers=h, json={} if method in ("PUT", "POST") else None)
            assert r.status_code == 401, (who, method, path, r.status_code)
            assert r.headers["WWW-Authenticate"] == "Bearer" and r.json()["detail"] == "This token was issued to another app"
    # and the web client is unaffected everywhere
    assert client.get("/me/devices", headers=bearer("a-user", WEB)).status_code == 200
    assert client.get(f"{base}/me/directory", headers=bearer("a-user", WEB)).status_code == 200
    assert client.get(f"{base}/devices", headers=bearer("a-admin", WEB)).status_code == 200


def test_an_unregistered_client_is_refused_on_the_app_routes_too(client, world, ready, monkeypatch):
    link(client, world, "u-ada-front", "a-user")
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)
    base = tenant_of(world)
    h = bearer("a-user", "other")
    assert client.get("/me", headers=h).status_code == 401
    assert client.get(f"{base}/me/lines", headers=h).status_code == 401
    assert client.post(f"{base}/me/devices", headers=h, json=enroll_body(world)).status_code == 401
    assert client.delete("/me/devices/00000000-0000-0000-0000-000000000000", headers=h).status_code == 401
    assert client.get("/me", headers={"Authorization": f"Bearer {token_for('a-user')}"}).status_code == 401      # no client claim at all


def test_with_no_app_client_registered_the_app_token_is_refused(client, world, ready, monkeypatch):
    link(client, world, "u-ada-front", "a-user")
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", "")
    base = tenant_of(world)
    h = bearer("a-user")
    assert client.get("/me", headers=h).status_code == 401
    assert client.get(f"{base}/me/lines", headers=h).status_code == 401
    assert client.post(f"{base}/me/devices", headers=h, json=enroll_body(world)).status_code == 401
    assert client.delete("/me/devices/00000000-0000-0000-0000-000000000000", headers=h).status_code == 401
    monkeypatch.setattr(settings, "oidc_app_client_ids", " , ")                    # only separators: still none (an empty client id never matches)
    assert settings.app_client_ids == [] and client.get("/me", headers=h).status_code == 401


def test_the_rules_for_who_has_a_line_do_not_change(client, fake, world, ready, monkeypatch):
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)
    base = tenant_of(world)
    assert client.get(f"{base}/me/lines", headers=bearer("a-user")).json() == {"lines": [], "gateway": True}      # not linked: no lines
    r = client.post(f"{base}/me/devices", headers=bearer("a-user"), json=enroll_body(world))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_linked"
    assert client.get(f"{base}/me/lines", headers=bearer("tech")).json()["lines"] == []                         # partner staff hold no line (D7)
    assert client.get(f"{base}/me/lines", headers=bearer("stranger")).status_code == 404                        # no access to the organization
    assert client.get(f"{base}/me/lines", headers=bearer("b-owner")).status_code == 404


def test_only_four_routes_are_open_to_the_app_and_all_four_exist():
    assert APP_ROUTES == {("GET", "/me"), ("GET", "/tenants/{tenant_id}/me/lines"), ("POST", "/tenants/{tenant_id}/me/devices"),
                          ("DELETE", "/me/devices/{device_id}")}
    existing = {(m, r.path) for r in _routes(app.routes) for m in r.methods}
    assert APP_ROUTES <= existing, APP_ROUTES - existing
    allowed, seen = set(), 0
    for r in _routes(app.routes):
        for m in r.methods:
            seen += 1
            req = Request({"type": "http", "method": m, "path": r.path, "headers": [], "route": r})
            if _app_may_call(req):
                allowed.add((m, r.path))
    assert allowed == set(APP_ROUTES) and seen > 100
    assert not _app_may_call(None) and not _app_may_call(Request({"type": "http", "method": "GET", "path": "/me", "headers": []}))


def test_the_account_apps_token_still_reaches_the_summary_only(client, world, monkeypatch):
    monkeypatch.setattr(settings, "oidc_web_client_id", WEB)
    monkeypatch.setattr(settings, "oidc_app_client_ids", APP)
    assert client.get("/me", headers=bearer("a-user", "account-app")).status_code == 401
    assert client.get(f"/v1/summary?organization={world.a}", headers=bearer("a-user", "account-app")).status_code == 200
