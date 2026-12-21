"""Hickory fully managed (docs/ENGINE.md, "Hickory fully managed"), proved on a scratch engine holding a copy of the customer's domain: a brand-new
user's phone enrolled and then removed, a second phone for an existing user enrolled and removed, the extension number reused, and (stage 2) one
extension's SIP password taken over by a controlled rotation, undone, and refused to be left half done. The real API routes and operator commands
(app.manage) against the real engine through PhotonVox's own roles (photonvox_rw: gate-1c, gate-rw, gate-rw-scope and gate-ext-password applied),
with the fake GDMS (tests/fake_gdms.py; nothing is ever written to the real GDMS) and the calls and table snapshots taken by engine/scratch/hfm.py in
between. Run only with VOX_HFM_PROOF=1, from a container on the scratch engine's closed network (engine/scratch/hfm.py starts it); the test waits at
each `sync` for that script to place its calls and say go.

History first, as in November and December (the takeover, ten-digit numbers to HTC, the 911 address, the five hand-built routes retired, then the
runbook's one change: a 9 before every number, Emergency-911 retired, 211/511/611/811 on): the engine is then where live-a will be when Hickory's
demo happens. GDMS is then made to look as the operator left HUEPC's: the SIP server, an account for each of the domain's extensions holding the
engine's own password (read through the adapter's one function, as the operator copied them), and four phones adopted read only."""
from __future__ import annotations

import io
import json
import os
import time
import uuid

import pytest
from sqlalchemy import create_engine, select, text

from app import manage
from app.db import SystemSession
from app.engine import passwords, service
from app.engine.agent import HttpAgent
from app.gdms import credentials
from app.gdms.client import GdmsClient
from app.models import Enrollment, Phone, PhoneSystem, PhoneSystemVersion
from app.phones import enroll
from app.routes import phones as phone_routes, platform
from tests.api.conftest import auth
from tests.fake_gdms import FakeGdms

pytestmark = pytest.mark.skipif(os.environ.get("VOX_HFM_PROOF") != "1", reason="needs the scratch engine (engine/scratch/hfm.py)")

SYNC, OUT = os.environ.get("VOX_HFM_SYNC", "/sync"), os.environ.get("VOX_HFM_OUT", "/out")
KEY_FILE = "GDMS_HOST=www.gdms.cloud\nGDMS_CLIENT_ID={cid}\nGDMS_CLIENT_SECRET={cs}\nGDMS_USERNAME={u}\nGDMS_PASSWORD=fake password\nGDMS_ORG_ID=196883\n"
NEW, SECOND = ("00:0B:82:ED:16:CF", "20EYZK0JA0ED16CF"), ("00:0B:82:A1:B2:C3", "20EYZK0JA0A1B2C3")
KEYS = ("changed", "missing", "extra", "hand_built_changed", "standard_changed", "outside_changed")      # the sixth exists once `watch-outside` has taken its baseline (G2)


def sync(name: str) -> None:
    """Tell the script the engine is ready for its calls and snapshots at this point, and wait for it to finish them."""
    open(f"{SYNC}/{name}.ready", "w").write(str(time.time()))
    deadline = time.time() + 3600
    while not os.path.exists(f"{SYNC}/{name}.go"):
        assert time.time() < deadline, f"the script did not answer at {name}"
        time.sleep(1)
    said = open(f"{SYNC}/{name}.go").read().strip()
    assert said == "ok", f"the script refused to go on after {name}: {said}"


def dump(name: str, obj) -> None:
    with open(f"{OUT}/{name}.json", "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True, default=str)


def test_hickory_fully_managed(client, world, monkeypatch):
    eng = create_engine(os.environ["VOX_HFM_ENGINE_URL"], connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(os.environ["VOX_HFM_AGENT_URL"], os.environ["VOX_HFM_AGENT_SECRET"])
    connect = lambda instance: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    domain, retire = os.environ["VOX_HFM_DOMAIN"], os.environ["VOX_HFM_RETIRE"].split("|")
    gdms = FakeGdms()
    factory = lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=lambda s: None)       # noqa: E731
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: factory
    base = f"/tenants/{world.a}"

    def op(*a, rc=0):
        o = io.StringIO()
        assert manage.main(list(a), io.StringIO(), o, connect, gdms_client=factory) == rc
        return json.loads(o.getvalue())

    def clean_drift(name):
        drift = op("drift", world.a)
        dump(name, drift)
        assert all(drift.get(k, []) == [] for k in KEYS), drift

    def publish_ok(note, name):
        published = op("publish", world.a, note)
        assert published["state"] == "ready" and all(c["ok"] for c in published["checks"]), published
        dump(name, published)

    def settle(rounds=6):
        """The worker's passes between a request and the next look: what is queued is published, then the enrollments that are due run."""
        for _ in range(rounds):
            with SystemSession() as s:
                service.publish_queued(s, connect)
            with SystemSession() as s:
                for e in s.execute(select(Enrollment).where(Enrollment.state == "queued")).scalars():
                    e.next_try_at = enroll.utcnow()
                s.commit()
                enroll.run_due(s, factory, connect)

    def card(pid):
        r = client.get(f"{base}/phones/{pid}", headers=auth("a-owner"))
        assert r.status_code == 200, r.text
        return r.json()

    def add(mac_sn, **assign):
        r = client.post(f"{base}/phones", headers=auth("a-owner"), json={"site_id": world.a1, "mac": mac_sn[0], "serial": mac_sn[1], "assign": assign,
                                                                         "location_confirmed": True})
        assert r.status_code == 202, r.text
        return r.json()

    def status_now():
        """The status job, as the worker runs it, with every phone due: GDMS's device list, then the engine's registrations through vox-agent."""
        with SystemSession() as s:
            for p in s.execute(select(Phone)).scalars():
                p.status_due_at = enroll.utcnow()
            s.commit()
            enroll.refresh_status(s, factory, connect)

    def gdms_state():
        return {"sites": sorted((i, s["siteName"], s["parent"]) for i, s in gdms.sites.items()), "servers": sorted(gdms.servers),
                "accounts": sorted((i, a["sipUserId"], a["displayName"]) for i, a in gdms.accounts.items()),
                "devices": sorted((m, d["siteId"], tuple(sorted(d["lines"].items()))) for m, d in gdms.devices.items())}

    # ---- History: the takeover and the protections version, then the runbook's change (test_scratch_n411.py has the same, with its checks) ----
    live_read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "scratch-copy", "hostname": "vox-scratch", "database_url": os.environ["VOX_HFM_ENGINE_URL"], "upstreams": [],
        "own_gateways": {"htc": os.environ["VOX_HFM_GATEWAY"]}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc",
        "agent_url": os.environ["VOX_HFM_AGENT_URL"], "agent_secret": os.environ["VOX_HFM_AGENT_SECRET"]})
    assert r.status_code == 201, r.text
    assert client.post(f"/platform/instances/{r.json()['id']}/adopt", headers=auth("staff"),
                       json={"tenant_id": world.a, "site_id": world.a1, "domain": domain}).status_code == 201
    assert op("publish", world.a, "the takeover")["state"] == "ready"
    op("set-format", "scratch-copy", "htc=nanp10")
    loc = client.post(f"{base}/sites/{world.a1}/emergency-locations", headers=auth("a-owner"),
                      json={"key": "main", "street": "1 Church St", "city": "Hickory", "state": "PA", "zip": "15340"}).json()
    assert client.post(f"/platform/emergency-locations/{loc['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    assert op("protect-apply", world.a, *retire)["retire"] == retire
    published = op("publish", world.a, "the protections version")
    assert published["state"] == "ready" and all(c["ok"] for c in published["checks"]), published
    clean_drift("history-drift")
    monkeypatch.setattr(service, "emergency_live", live_read)
    assert op("watch-outside", world.a)["rows"] > 0                    # G2: the baseline of what is outside HUEPC's rows, as live-a will have it: drift now has its sixth list
    assert op("drift", world.a)["outside_changed"] == []
    change = ("--outside-prefix", "9", "--information", "on", "Emergency-911")           # Hickory as it will be at the demo
    op("protect-apply", world.a, *change)
    publish_ok("911 with a 9; Emergency-911 retired; 211, 511, 611 and 811", "history-change-publish")
    clean_drift("history-change-drift")

    # ---- GDMS as the operator left HUEPC's: the SIP server, an account per extension with the engine's own password, seven phones adopted ----
    with SystemSession() as s:
        credentials.store(s, credentials.parse_env(KEY_FILE.format(cid=gdms.client_id, cs=gdms.client_secret, u=gdms.username)))
        ps = s.execute(select(PhoneSystem)).scalar_one()
        doc = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == ps.published_version)).scalar_one().document
        s.commit()
        domain_uuid = str(ps.domain_uuid)
    users = {u["extension"]: (k, u["name"]) for k, u in doc["users"].items()}
    c = factory(credentials.credentials_from_env(credentials.parse_env(KEY_FILE.format(cid=gdms.client_id, cs=gdms.client_secret, u=gdms.username))))
    partner = c.site_add("Photon", None)
    customer = c.site_add("Hickory United EPC", partner)
    server = c.sip_server_add("HUEPC", domain, None, 0)
    accounts = {}
    for ext, (_key, name) in sorted(users.items()):
        accounts[ext] = c.sip_account_add(server, ext, passwords.read(eng, domain_uuid, ext), name)      # never printed or kept: the engine's own
    desk = [e for e in ("100", "101", "102", "103", "104", "105", "701") if e in users]       # six desk phones and the elevator's HT801: Hickory's seven
    for i, ext in enumerate(desk):
        mac = f"00:0B:82:00:0{i}:0{i}"
        sn = "20EYZK0JA0" + mac.replace(":", "")[-6:]
        if ext == "701":
            gdms.models[mac.replace(":", "")] = "HT801"
        c.device_add(mac, sn, customer, ext)
        c.assign_line(mac, accounts[ext])
        gdms.power_on(mac)
    out = io.StringIO()
    assert manage.main(["gdms", "adopt", world.a, str(customer), world.a1], out=out, gdms_client=factory) == 0
    report = json.loads(out.getvalue())
    assert sorted(m["extension"] for m in report["matched"]) == sorted(desk), report
    dump("gdms-adopt", report)
    gdms_before = gdms_state()
    with SystemSession() as s:
        adoption_before = json.dumps(s.execute(select(PhoneSystem.adoption)).scalar_one(), sort_keys=True)
        adopted_before = sorted((p.mac, p.extension, p.model, p.adopted, p.state, p.site_id) for p in s.execute(select(Phone).where(Phone.adopted.is_(True))).scalars())
    assert len(adopted_before) == 7 and sum(1 for p in adopted_before if p[2] == "HT801") == 1
    gdms.calls.clear()                                              # from here on, what PhotonVox asks GDMS to do is the only thing in the list
    dump("h0-extensions", {"extensions": sorted(users), "desk_phones": desk, "pastor": "101" if "101" in users else desk[0]})
    sync("h0")                                                      # the engine as live-a will be: snapshot, desk phones up, the probe calls

    pastor = "101" if "101" in users else desk[0]

    # ---- A brand-new user: Add phone for "Demo Speaker" ----
    got = add(NEW, kind="new", name="Demo Speaker")
    ext = got["user"]["extension"]
    assert got["state"] == "enrolling" and got["created_user"] is True and ext not in users
    settle()
    c1 = card(got["id"])
    assert c1["state"] == "ready" and c1["error"] == "" and c1["enrollment"]["steps"] == ["published", "site", "server", "account", "device", "line"], c1
    dump("a1-card", c1)
    clean_drift("a1-drift")
    assert len(gdms.servers) == 1 and len(gdms.sites) == 2           # the SIP server and the site HUEPC's phones are in: reused
    new_account = next(a for a in gdms.accounts.values() if a["sipUserId"] == ext)
    assert new_account["sipAuthenticationPassword"] == passwords.read(eng, domain_uuid, ext)
    assert gdms.devices[NEW[0].replace(":", "")]["siteId"] == customer
    writes = [op_ for _m, op_ in gdms.calls if op_ in ("sip/account/edit", "sip/account/delete", "device/delete", "sip/server/add", "site/add")]
    assert writes == [], writes
    sync("a1")                                                      # the script registers the phone (wrong password, then right), calls both ways, 911
    gdms.power_on(NEW[0])
    status_now()
    c1 = card(got["id"])
    assert c1["steps"] == {"added": True, "online": True, "registered": True}, c1                 # added -> online (GDMS) -> registered (the engine)
    dump("a1-card-registered", c1)

    # ---- Remove it: Remove phone and user (the card's second button) ----
    assert c1["user_removable"] == {"ok": True, "reason": ""}
    r = client.delete(f"{base}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert r.status_code == 202, r.text
    settle()
    c2 = card(got["id"])
    assert c2["state"] == "removed" and c2["error"] == "", c2
    dump("a2-card", c2)
    clean_drift("a2-drift")
    assert gdms_state() == gdms_before                               # the device and the account are gone; nothing else was ever different
    with SystemSession() as s:
        assert s.execute(text("select count(*) from engine_secret where label like :l"), {"l": f"%:{ext}"}).scalar() == 0
        assert s.execute(text("select count(*) from gdms_sip_account where extension = :e"), {"e": ext}).scalar() == 0
    sync("a2")                                                      # snapshot: every table as at h0; the extension rejected; the probe calls as at h0

    # ---- A second phone for an existing user (the pastor): the desk phone's own account, untouched ----
    mark = len(gdms.calls)
    second = add(SECOND, kind="user", user=users[pastor][0])
    settle()
    c3 = card(second["id"])
    assert c3["state"] == "ready" and c3["user"]["extension"] == pastor and c3["created_user"] is False, c3
    dump("a3-card", c3)
    clean_drift("a3-drift")
    ops = [o for _m, o in gdms.calls[mark:] if o not in ("oauth/token",)]
    assert "device/add" in ops and not {"sip/account/edit", "sip/account/add/single", "sip/account/delete", "sip/server/add", "site/add"} & set(ops), ops
    assert accounts[pastor] in gdms.accounts and gdms.devices[SECOND[0].replace(":", "")]["lines"] == {1: accounts[pastor]}
    sync("a3")                                                      # snapshot: every table as at h0 (the engine was not touched); the phone registers as the pastor
    gdms.power_on(SECOND[0])
    status_now()
    c3 = card(second["id"])
    assert c3["steps"] == {"added": True, "online": True, "registered": True}, c3                  # told apart from the desk phone by GDMS's own line
    refused = client.delete(f"{base}/phones/{second['id']}", params={"with_user": "true"}, headers=auth("a-owner"))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "user_not_removable"
    assert client.delete(f"{base}/phones/{second['id']}", headers=auth("a-owner")).status_code == 202
    settle()
    assert card(second["id"])["state"] == "removed"
    assert gdms_state() == gdms_before                               # the desk phone's account stays: it was never ours to delete
    clean_drift("a4-drift")
    sync("a4")                                                      # snapshot: every table as at h0

    # ---- The extension number is free again, and a failed removal half way is finished by Remove again ----
    again = add(NEW, kind="new", name="Another Visitor")
    assert again["user"]["extension"] == ext                         # the same number
    settle()
    assert card(again["id"])["state"] == "ready"
    gdms.fail.append(("sip/account/delete", 50005))                 # GDMS refuses the account's deletion once, after the extension has left the engine
    assert client.delete(f"{base}/phones/{again['id']}", params={"with_user": "true"}, headers=auth("a-owner")).status_code == 202
    settle()
    stopped = card(again["id"])
    assert stopped["state"] == "ready" and stopped["error"].startswith("Removal stopped") and stopped["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    dump("a5-stopped-card", stopped)
    sync("a5")                                                      # snapshot: the engine part is done (every table as at h0); the account is what is left
    assert client.delete(f"{base}/phones/{again['id']}", params={"with_user": "true"}, headers=auth("a-owner")).status_code == 202
    settle()
    assert card(again["id"])["state"] == "removed" and gdms_state() == gdms_before
    clean_drift("a6-drift")
    with SystemSession() as s:                                       # HUEPC's adoption and its seven phones are exactly as they were
        assert json.dumps(s.execute(select(PhoneSystem.adoption)).scalar_one(), sort_keys=True) == adoption_before
        assert sorted((p.mac, p.extension, p.model, p.adopted, p.state, p.site_id) for p in s.execute(select(Phone).where(Phone.adopted.is_(True))).scalars()) == adopted_before
    sync("a6")                                                      # snapshot: every table as at h0; the probe calls as at h0

    # ================= Stage 2: one extension's SIP password taken over, by a controlled rotation =================
    # The phone is SIPp, outside this container: it follows GDMS (the script watches the marker each account edit leaves here, and after a short
    # while registers the phone with whatever the engine then holds, as a phone that fetched its new configuration does; `phone-mode` says whether it
    # does, ignores GDMS, or offers a wrong password). The operator's command runs for real, with real time.
    ext2 = "102" if "102" in users else desk[1]
    mac2 = f"00:0B:82:00:0{desk.index(ext2)}:0{desk.index(ext2)}"
    dump("stage2", {"extension": ext2, "mac": mac2})
    edits = []
    real_edit = gdms.op_sip_account_edit

    def marked_edit(d, q):
        edits.append(1)
        open(f"{SYNC}/gdms-edit-{len(edits)}", "w").write(str(time.time()))
        return real_edit(d, q)
    gdms.op_sip_account_edit = marked_edit

    def phone_mode(mode):
        open(f"{SYNC}/phone-mode", "w").write(mode)

    def manage_phones(*args, rc=0):
        o = io.StringIO()
        code = manage.main(["gdms", "manage-phones", world.a, "--extension", ext2, *args], io.StringIO(), o, connect, gdms_client=factory)
        report = json.loads(o.getvalue())
        assert code == rc, report
        return report

    gdms_accounts_before = {i: (a["sipUserId"], a["displayName"], a["accountName"]) for i, a in gdms.accounts.items()}
    # b1: the dry run says what would change and changes nothing
    dry = manage_phones("--dry-run")
    assert dry["refused"] is None and all(c["ok"] for c in dry["checks"]) and len(dry["checks"]) == 13 and len(dry["would"]) == 6, dry
    dump("b1-dry-run", dry)
    clean_drift("b1-drift")
    sync("b1")                                                      # snapshot: every table as at h0; the extension registers with its password, not a wrong one

    # b2: the engine first, then GDMS; the phone follows; verified; done
    phone_mode("takes")
    sync("b2-start")                                                # the script starts the phone following
    refused_alone = manage_phones("--apply", "--wait", "120", rc=1)               # nobody said someone is on site with another line: nothing changes
    assert refused_alone["state"] == "refused" and "--other-line-ready" in refused_alone["refused"]["what"] and refused_alone["changed_nothing"] is True, refused_alone
    applied = manage_phones("--apply", "--other-line-ready", "--wait", "120")
    assert applied["state"] == "done" and applied["steps"] == ["engine_changed", "gdms_changed", "verified"] and applied["verification"]["fresh_registration"] is True, applied
    dump("b2-apply", applied)
    clean_drift("b2-drift")
    assert len(edits) == 1 and gdms_accounts_before == {i: (a["sipUserId"], a["displayName"], a["accountName"]) for i, a in gdms.accounts.items()}      # names kept as found
    with SystemSession() as s:
        assert s.execute(text("select count(*) from engine_secret where label = :l"), {"l": f"extension:{ext2}"}).scalar() == 1
        assert s.execute(text("select origin from gdms_sip_account where extension = :e"), {"e": ext2}).scalar() == "created"
        assert s.execute(text("select adopted from phone where mac = :m"), {"m": mac2.replace(":", "")}).scalar() is False
    sync("b2")                                                      # snapshot: only that extension's password differs; the new password registers, the old is refused; a call to it is answered

    # b3: undo: the old password back, exactly
    phone_mode("takes")
    sync("b3-start")
    undone = manage_phones("--undo", "--wait", "120")
    assert undone["state"] == "restored" and undone["verification"]["back"] is True and undone["steps"][-2:] == ["gdms_restored", "engine_restored"], undone
    dump("b3-undo", undone)
    clean_drift("b3-drift")
    with SystemSession() as s:
        assert s.execute(text("select count(*) from engine_secret where label = :l"), {"l": f"extension:{ext2}"}).scalar() == 0
        assert s.execute(text("select adopted from phone where mac = :m"), {"m": mac2.replace(":", "")}).scalar() is True
    sync("b3")                                                      # snapshot: every table as at h0; the old password registers again, the new is refused

    # b4: a phone that does not come back: the old password is put back by itself
    gdms.push_mode = "delayed"
    phone_mode("ignores")
    sync("b4-start")
    # (the bound is long enough for the script's calls from the extension in the window to finish before the put back: they are the proof of what the window costs)
    restored = manage_phones("--apply", "--other-line-ready", "--wait", "170", rc=1)
    assert restored["state"] == "restored" and restored["verification"]["back"] is False and restored["steps"][-2:] == ["gdms_restored", "engine_restored"], restored
    assert restored["phone_registered"] is True and restored["restore_verification"]["back"] is True, restored
    dump("b4-restore", restored)
    clean_drift("b4-drift")
    gdms.push_mode = "immediate"
    sync("b4")                                                      # snapshot: every table as at h0; the phone never lost its registration; the old password registers

    # b5: someone edits the extension in FusionPBX while the phone is waited for: the put back reads the engine first and writes nothing it cannot account for
    gdms.push_mode = "delayed"
    phone_mode("edited")
    edits_before_b5 = len(edits)
    sync("b5-start")
    stuck = manage_phones("--apply", "--other-line-ready", "--wait", "60", rc=1)
    assert stuck["state"] == "applying" and "neither of the two" in stuck["error"] and "Nothing was put back" in stuck["error"] and "GDMS holds the new password" in stuck["error"], stuck
    assert stuck["steps"] == ["engine_changed", "gdms_changed"] and len(edits) == edits_before_b5 + 1, stuck       # GDMS was edited once (the new password) and never told the old one
    dump("b5-stuck", stuck)
    gdms.push_mode = "immediate"
    sync("b5")                                                      # snapshot: the one row differs (the password the person set); then the person puts it right
    phone_mode("takes")
    undone_b5 = manage_phones("--undo", "--wait", "120")
    assert undone_b5["state"] == "restored" and undone_b5["steps"][-2:] == ["gdms_restored", "engine_restored"], undone_b5
    dump("b5-undo", undone_b5)
    clean_drift("b5-drift")
    sync("b5-undone")                                               # snapshot: every table as at h0

    # c1: refusals that leave everything alone: a call in progress, and the Elevator
    sync("c1-start")                                                # the script puts a call through to the extension and holds it
    busy = manage_phones("--apply", "--other-line-ready", rc=1)
    assert busy["state"] == "refused" and busy["refused"]["what"] == "nobody is on a call on this extension" and busy["changed_nothing"] is True, busy
    dump("c1-busy", busy)
    if "701" in users:
        o = io.StringIO()
        assert manage.main(["gdms", "manage-phones", world.a, "--extension", "701", "--apply", "--other-line-ready"], io.StringIO(), o, connect, gdms_client=factory) == 1
        elevator = json.loads(o.getvalue())
        assert elevator["state"] == "refused" and "safety phone" in elevator["refused"]["what"], elevator
        dump("c1-elevator", elevator)
    sync("c1")                                                      # snapshot: every table as at h0; the call is still up; then it is hung up

    # d1: converted for good, then the normal flow works on it: finalize, remove the phone, add it again
    phone_mode("takes")
    sync("d1-start")
    again = manage_phones("--apply", "--other-line-ready", "--wait", "120")
    assert again["state"] == "done", again
    dump("d1-apply", again)
    assert manage_phones("--finalize")["state"] == "forgotten"
    clean_drift("d1-drift")
    pid = next(p["id"] for p in client.get(f"{base}/phones", headers=auth("a-owner")).json() if p["mac"].replace(":", "") == mac2.replace(":", ""))
    assert client.delete(f"{base}/phones/{pid}", headers=auth("a-owner")).status_code == 202                  # no longer adopted: the normal flow takes it
    settle()
    assert card(pid)["state"] == "removed"
    edits_before = len(edits)
    back = add(SECOND, kind="user", user=users[ext2][0])
    settle()
    c5 = card(back["id"])
    assert c5["state"] == "ready" and c5["user"]["extension"] == ext2 and len(edits) == edits_before, c5      # the account PhotonVox holds is reused: no edit
    dump("d1-card", c5)
    clean_drift("d1-drift-2")
    sync("d1")                                                      # snapshot: only that extension's password differs from h0; the managed password registers on a second phone
    eng.dispose()
