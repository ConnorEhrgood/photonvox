"""A read-only look at the real GDMS from the runner, with the key file Connor keeps (`~/keys/gdms.env`, mode 600), through PhotonVox's own
client (so this also proves its token call and signatures). Calls: the token, org/list, site/list, device/list, sip/server/list. Nothing is
added, changed or deleted. Prints only names, counts and ids, never a credential, and the key file's names with their lengths.

    ~/.venvs/photonvox/bin/python -m scripts.gdms_check ~/keys/gdms.env [--org=<id>] [--lines]      (from api/)
--org: the organization to read (needed when the account sees several and the key file names none).
--lines adds, per device, its line 1 as device/account/status reports it (what `gdms adopt` matches), read only.
"""
from __future__ import annotations

import json
import os
import sys

from app.gdms import credentials
from app.gdms.client import GdmsClient
from app.gdms.errors import GdmsError


def main(path: str) -> int:
    st = os.stat(path)
    if not credentials.file_mode_ok(st.st_mode):
        print("refused: the key file must be readable by its owner only (chmod 600)")
        return 1
    with open(path) as f:
        env = credentials.parse_env(f.read())
    print("\n".join(credentials.describe(env)))
    try:
        creds = credentials.credentials_from_env(env)
    except credentials.CredentialError as e:
        print(f"not usable: {e}")
        return 1
    c = GdmsClient(creds)
    out = {"host": creds.host}
    try:
        orgs = c.org_list()
        out["token"] = "ok"
        out["token_expires_in_s"] = round(c._expires - c.clock())
        out["organizations"] = [{"id": o.get("id"), "name": o.get("organization"), "default": o.get("isDefault")} for o in orgs]
        org = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--org=")), None)
        if org is None and creds.org_id is None and len(orgs) == 1:
            org = str(orgs[0]["id"])
        if org is not None:
            creds = credentials.credentials_from_env({**env, "GDMS_ORG_ID": org})
            c = GdmsClient(creds)
        out["org_used"] = creds.org_id
        sites = c.site_list()
        out["sites"] = [{"id": s.get("id"), "name": s.get("siteName"), "children": len(s.get("children") or [])} for s in sites]
        devices = c.device_list()
        out["devices"] = len(devices)
        out["sip_servers"] = [{"id": x.get("id"), "server": x.get("sipServer"), "accounts": x.get("accountNumber")} for x in c.sip_server_list()]
        if "--lines" in sys.argv:
            # What `gdms adopt` would match: per device, its model, site, status and line 1 (device/account/status; read only). The MAC is
            # shortened to its last six characters.
            from app.phones.adopt import line_one
            rows = []
            for d in devices:
                line = line_one(c.account_status(d.get("mac", ""))) or {}
                rows.append({"mac": "…" + str(d.get("mac", ""))[-8:], "model": d.get("deviceType"), "site": d.get("siteId"), "status": d.get("status"),
                             "line1": {k: line.get(k) for k in ("account", "sipUserId", "sipServer", "accountStatus")} if line else None})
            out["lines"] = rows
    except GdmsError as e:
        out["error"] = {"code": e.code, "message": e.message}
    print(json.dumps(out, indent=1))
    return 0 if "error" not in out else 1


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(os.path.expanduser(paths[0] if paths else "~/keys/gdms.env")))
