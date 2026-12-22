#!/usr/bin/env python3
"""Registers the PhotonVox Android app as a NATIVE sign-in client in PhotonID (Zitadel), and nothing else (docs/A3-SIGNIN.md section 5).

    scripts/register-android-client.py --issuer https://id.photonind.com --pat-file PATH           what it would do (changes nothing)
    scripts/register-android-client.py --issuer ... --pat-file PATH --apply                       make it (or bring an existing one to these settings)

It finds the PhotonVox project (it never makes one), then finds or makes ONE app in it: type native, no secret (PKCE), authorization code only, JWT
access tokens, no roles or user info added to tokens, Zitadel's dev mode off. It does not touch any other app, the instance's sign-up setting or any
policy (unlike PhotonID's provision.py, which makes browser apps). It prints the app's client id (public, not a secret) and never the token. The
administrator token is read from a file and sent only to the issuer. On the production host the file is /opt/photon/secrets/provisioner.pat
(PhotonID's docs/RUNBOOK.md): run this THERE, never copy the token off the host.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

REDIRECT = "com.photonind.vox:/auth/callback"
POST_LOGOUT = "com.photonind.vox:/auth/signed-out"
WANTED = {
    "redirectUris": [REDIRECT], "postLogoutRedirectUris": [POST_LOGOUT],
    "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"], "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"],
    "appType": "OIDC_APP_TYPE_NATIVE", "authMethodType": "OIDC_AUTH_METHOD_TYPE_NONE",
    "accessTokenType": "OIDC_TOKEN_TYPE_JWT", "accessTokenRoleAssertion": False, "idTokenRoleAssertion": False,
    "idTokenUserinfoAssertion": False, "devMode": False,
}


def call(base: str, token: str, method: str, path: str, body=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:300]}")


def differences(current: dict) -> list:
    out = []
    for key, want in WANTED.items():
        have = current.get(key)
        if key.endswith("Uris") or key == "grantTypes" or key == "responseTypes":
            if sorted(have or []) != sorted(want):
                out.append(f"{key}: {have} -> {want}")
        elif have != want and not (key in ("accessTokenRoleAssertion", "idTokenRoleAssertion", "idTokenUserinfoAssertion", "devMode") and not have and not want):
            out.append(f"{key}: {have} -> {want}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--issuer", required=True)
    ap.add_argument("--pat-file", required=True)
    ap.add_argument("--project", default="PhotonVox")
    ap.add_argument("--app-name", default="PhotonVox Android")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    base = a.issuer.rstrip("/")
    token = open(a.pat_file, encoding="ascii").read().strip()

    found = call(base, token, "POST", "/management/v1/projects/_search",
                 {"queries": [{"nameQuery": {"name": a.project, "method": "TEXT_QUERY_METHOD_EQUALS"}}]}).get("result", [])
    if len(found) != 1:
        sys.exit(f"expected exactly one project named {a.project!r}, found {len(found)}: nothing changed")
    project_id = found[0]["id"]
    apps = call(base, token, "POST", f"/management/v1/projects/{project_id}/apps/_search",
                {"queries": [{"nameQuery": {"name": a.app_name, "method": "TEXT_QUERY_METHOD_EQUALS"}}]}).get("result", [])
    print(f"project {a.project!r}: {project_id}")
    if apps:
        app = apps[0]
        cfg = app.get("oidcConfig") or {}
        diff = differences(cfg)
        print(f"app {a.app_name!r} exists, client id {cfg.get('clientId')}")
        if not diff:
            print("its settings are already as asked")
        elif a.apply:
            call(base, token, "PUT", f"/management/v1/projects/{project_id}/apps/{app['id']}/oidc_config", WANTED)
            print("changed: " + "; ".join(diff))
        else:
            for line in diff:
                print("WOULD change " + line)
            print("nothing changed: run again with --apply")
        return 0
    if not a.apply:
        print(f"app {a.app_name!r} does not exist: it WOULD be made as native, no secret, authorization code only, JWT tokens, redirect {REDIRECT}")
        print("nothing changed: run again with --apply")
        return 0
    made = call(base, token, "POST", f"/management/v1/projects/{project_id}/apps/oidc", {"name": a.app_name, **WANTED})
    print(f"app {a.app_name!r} made, client id {made['clientId']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
