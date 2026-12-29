"""vox-agent end to end: its HTTP server on a free port, a fake FreeSWITCH event socket, a temporary cache directory and log. Signatures,
replay and skew, every operation, and that nothing outside the fixed patterns reaches FreeSWITCH."""
import json
import os
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vox_agent as va  # noqa: E402

SECRET = "s" * 40
GATEWAY = "g" * 40                  # vox-gateway's own secret (VOX_AGENT_GATEWAY_SECRET): `live` only
UUID1 = "6f3212f7-3e30-496b-96b6-2d6b083a4d87"
PARKED = "7d0c5a10-0000-4000-8000-000000000001"          # a call parked in x.test's lot, by a transfer at 1794674300
REPLIES = {
    "version": "FreeSWITCH Version 1.11.1-release+git~20260526T204126Z~c2c59645f6~64bit\n",
    "uptime s": "3600\n",
    "sofia status": "  Name  Type  Data  State\n  external  profile  sip:mod_sofia@10.10.0.60:5080  RUNNING (0)\n  internal  profile  sip:mod_sofia@10.10.0.60:5060  RUNNING (0)\n",
    "sofia status gateway": f"Profile::Gateway-Name\tData\tState\n external::{UUID1}\tsip:x@10.10.0.80:5071\tNOREG\t0.00\n",
    "show registrations count": "2 total.\n",
    "show calls count": "1 total.\n",
    "reloadacl": "+OK acl reloaded\n",
    "sofia xmlstatus profile internal reg": """<?xml version="1.0"?><profile><registrations>
<registration><user>100@x.test</user><contact>&lt;sip:100@192.0.2.7:5101&gt;</contact><agent>Grandstream GRP2614 1.0.11.7</agent>
<status>Registered(UDP)(unknown) exp(2026-11-14 16:48:35) expsecs(648)</status><ping-status>Reachable</ping-status>
<network-ip>192.0.2.7</network-ip><network-port>5101</network-port></registration>
<registration><user>100@y.test</user><agent>other</agent><status>Registered(UDP) expsecs(9)</status><network-ip>192.0.2.8</network-ip></registration>
</registrations></profile>""",
    "sofia xmlstatus profile external reg": "<profile><registrations></registrations></profile>",
    "show channels as json": json.dumps({"row_count": 5, "rows": [
        {"uuid": "a1", "call_uuid": "a1", "direction": "inbound", "name": "sofia/internal/100@x.test", "context": "x.test", "initial_context": "x.test",
         "cid_num": "100", "dest": "2125550123", "callee_num": "", "callstate": "ACTIVE", "presence_id": "100@x.test", "accountcode": "x.test",
         "created_epoch": "1794674261", "ip_addr": "192.0.2.7"},
        {"uuid": "a2", "call_uuid": "a1", "direction": "outbound", "name": "sofia/external/+12125550123", "context": "x.test", "cid_num": "+12125550400",
         "dest": "+12125550123", "callee_num": "+12125550123", "callstate": "ACTIVE", "presence_id": "", "created_epoch": "1794674262"},
        {"uuid": "b1", "call_uuid": "b1", "direction": "inbound", "name": "sofia/external/3105550199@10.0.0.1", "context": "x.test",
         "initial_context": "public", "cid_num": "3105550199", "dest": "2125550400", "callstate": "RINGING", "created_epoch": "1794674263"},
        {"uuid": "c1", "call_uuid": "c1", "direction": "inbound", "name": "sofia/internal/100@y.test", "context": "y.test", "presence_id": "100@y.test",
         "cid_num": "100", "dest": "101", "callstate": "ACTIVE", "created_epoch": "1794674264"},
        # the parked call's own leg: an outside caller that 100 parked on *5901 (a transfer into the lot), so its context is the domain's
        {"uuid": PARKED, "call_uuid": PARKED, "direction": "inbound", "name": "sofia/external/3105550123@10.0.0.1", "context": "x.test",
         "initial_context": "public", "cid_num": "3105550123", "cid_name": "Ada Park", "dest": "*5901", "callstate": "ACTIVE", "created_epoch": "1794674250"}]}),
    # FreeSWITCH's valet lots as `valet_info` prints them (mod_valet_parking): asked for one lot, it answers that lot. The y.test lot is here
    # as if it had not filtered, to show the agent reads only the asked domain's lot either way.
    "valet_info park@x.test": f"""<lots>
  <lot name="park@x.test">
    <extension uuid="{PARKED}">*5901</extension>
  </lot>
  <lot name="park@y.test">
    <extension uuid="7d0c5a10-0000-4000-8000-0000000000f1">5907</extension>
  </lot>
</lots>
""",
    f"uuid_getvar {PARKED} transfer_source": f"1794674300:{PARKED}:bl_xfer:*5900/x.test/XML\n",
    "sofia xmlstatus gateway": f"""<gateways><gateway><name>{UUID1}</name><profile>external</profile><username>secretuser</username>
<password>yes</password><state>NOREG</state><status>UP</status><pingtime>0.00</pingtime><uptime-usec>79396114739</uptime-usec><calls-in>4</calls-in>
<calls-out>155</calls-out><failed-calls-in>0</failed-calls-in><failed-calls-out>2</failed-calls-out></gateway></gateways>""",
}


class FakeESL(socketserver.StreamRequestHandler):
    """FreeSWITCH's event socket in inbound mode: auth, then any number of `api` commands on the one connection, each answered in turn."""
    commands: list = []
    connections = 0
    password = "ClueCon"
    delay = 0.0                 # seconds before each api answer (a slow engine)
    hang = False                # after the password, read commands and never answer them (a hung engine) until the agent hangs up

    def handle(self):
        FakeESL.connections += 1
        self.wfile.write(b"Content-Type: auth/request\n\n")
        line = self.rfile.readline().decode().strip()
        self.rfile.readline()
        ok = line == f"auth {self.password}"
        self.wfile.write(f"Content-Type: command/reply\nReply-Text: {'+OK accepted' if ok else '-ERR invalid'}\n\n".encode())
        if not ok:
            return
        while True:
            line = self.rfile.readline().decode()
            if not line:
                return                                   # the agent hung up
            self.rfile.readline()
            assert line.startswith("api "), line
            cmd = line.strip()[4:]
            FakeESL.commands.append(cmd)
            if FakeESL.hang:
                continue
            time.sleep(FakeESL.delay)
            if cmd.startswith("originate"):
                token = cmd.split("photonvox_token=")[1].split(",")[0]
                with open(os.environ["FAKE_LOG"], "a") as f:
                    f.write(f"x log(NOTICE PhotonVox-synthetic token={token} reached=301)\n")
            body = REPLIES.get(cmd, "+OK\n").encode()
            self.wfile.write(f"Content-Type: api/response\nContent-Length: {len(body)}\n\n".encode() + body)


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    FakeESL.commands, FakeESL.connections, FakeESL.delay, FakeESL.hang = [], 0, 0.0, False
    esl = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeESL)
    threading.Thread(target=esl.serve_forever, daemon=True).start()
    log = tmp_path / "freeswitch.log"
    log.write_text("")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "dialplan.x.test").write_text("cached")
    # FusionPBX's database login (config.conf) and stand-ins for pg_dump and pg_restore (`backup`, 0.4.0): the dump records its arguments
    # and whether it was given a password in its environment (never the value); a file named fail-dump or fail-list beside them fails them.
    (tmp_path / "config.conf").write_text("#database system settings\ndatabase.0.type = pgsql\ndatabase.0.host = 127.0.0.1\n"
                                          "database.0.port = 5432\ndatabase.0.name = fusionpbx\ndatabase.0.username = fusionpbx\n"
                                          "database.0.password = Db5ecret\ndatabase.1.type = sqlite\n")
    dump = tmp_path / "pg_dump"
    dump.write_text("#!/bin/sh\nd=$(dirname \"$0\")\n[ ! -e \"$d/fail-dump\" ] || exit 1\n"
                    "echo \"$@ password=${PGPASSWORD:+given}\" > \"$d/pg_dump.ran\"\n"
                    "while [ $# -gt 0 ]; do [ \"$1\" = -f ] && printf 'PGDMP fake' > \"$2\"; shift; done\n")
    restore = tmp_path / "pg_restore"
    restore.write_text("#!/bin/sh\nd=$(dirname \"$0\")\n[ ! -e \"$d/fail-list\" ] || exit 1\n[ -e \"$d/empty-list\" ] && exit 0\n"
                       "echo '; Archive created'\necho '3801; 0 16390 TABLE DATA public v_domains fusionpbx'\n"
                       "echo '3802; 0 16391 TABLE DATA public v_dialplans fusionpbx'\n")
    for f in (dump, restore):
        f.chmod(0o755)
    monkeypatch.setenv("FAKE_LOG", str(log))
    conf = tmp_path / "event_socket.conf.xml"
    conf.write_text('<configuration><settings><param name="password" value="ClueCon"/></settings></configuration>')
    cfg = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_GATEWAY_SECRET": GATEWAY, "VOX_AGENT_BIND": "127.0.0.1:0",
                     "VOX_AGENT_ESL": f"127.0.0.1:{esl.server_address[1]}",
                     "VOX_AGENT_ESL_CONF": str(conf), "VOX_AGENT_CACHE": str(cache), "VOX_AGENT_LOG": str(log),
                     "VOX_AGENT_FUSIONPBX": str(tmp_path), "VOX_AGENT_FUSIONPBX_CONF": str(tmp_path / "config.conf"),
                     "VOX_AGENT_PG_DUMP": str(dump), "VOX_AGENT_PG_RESTORE": str(restore), "VOX_AGENT_STATE": str(tmp_path / "state"),
                     "VOX_AGENT_RECORDINGS": str(tmp_path / "recordings")})
    (tmp_path / "recordings").mkdir()
    srv = va.serve(cfg)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{srv.server_address[1]}", "cache": cache, "tmp": tmp_path, "cfg": cfg}
    srv.shutdown()
    esl.shutdown()


def call(a, method, path, body=None, secret=SECRET, t=None, sig=None):
    data = json.dumps(body).encode() if body is not None else b""
    req = urllib.request.Request(a["url"] + path, data=data or None, method=method)
    req.add_header("X-PhotonVox-Signature", sig or va.sign(secret, method, path, data, t))
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_status_reports_freeswitch_profiles_gateways_and_registrations(agent):
    FakeESL.connections = 0
    code, s = call(agent, "GET", "/v1/status")
    assert code == 200 and s["agent"] == va.VERSION and "1.11.1" in s["freeswitch"] and s["uptime_s"] == 3600
    assert s["profiles"] == [{"name": "external", "state": "RUNNING"}, {"name": "internal", "state": "RUNNING"}]
    assert s["gateways"] == [{"profile": "external", "gateway": UUID1, "state": "NOREG", "registers": False, "pings": False, "checked_by": None,
                              "reach": "not_checked"}] and s["registrations"] == 2
    # 0.3.0 (STEP5-PLAN §3.10): the engine's load, and what this agent allows (every operation here; domains not limited)
    assert s["calls"] == 1 and s["domains_limited"] is False
    # 0.4.0: everything but adding domains, which an engine allows only when its operations list names it (off by default)
    assert s["operations"] == sorted(path[4:] for _m, path in va.ROUTES if path[4:] not in va.OPT_IN) and s["fusionpbx"] is None
    assert FakeESL.connections == 1                                     # every command over one event socket connection


def test_cache_entries_are_deleted_by_name_only(agent):
    assert call(agent, "POST", "/v1/cache/delete", {"keys": ["dialplan.x.test", "directory.100@x.test"]}) == (200, {"deleted": 1})
    assert not (agent["cache"] / "dialplan.x.test").exists()
    for bad in (["../etc/passwd"], ["a b"], ["x;rm -rf /"], "dialplan.x.test", [1]):
        code, r = call(agent, "POST", "/v1/cache/delete", {"keys": bad})
        assert code == 400 and "keys" in r["error"]


def test_rescan_kills_removed_gateways_then_rescans(agent):
    assert call(agent, "POST", "/v1/rescan", {"profiles": ["external"], "kill": [UUID1]})[0] == 200
    assert FakeESL.commands == [f"sofia profile external killgw {UUID1}", "sofia profile external rescan"]
    assert call(agent, "POST", "/v1/rescan", {"profiles": ["external; status"]})[0] == 400
    assert call(agent, "POST", "/v1/rescan", {"profiles": ["external"], "kill": ["not-a-uuid"]})[0] == 400


def test_reloadacl_runs_its_fixed_command_and_seeding_is_gone(agent):
    assert call(agent, "POST", "/v1/reloadacl", {}) == (200, {"result": "+OK acl reloaded"})
    # 0.4.0: FusionPBX's upgrade.php --defaults changes every domain on the engine; PhotonVox writes a new domain's rows itself instead
    assert call(agent, "POST", "/v1/seed-domain", {}) == (404, {"error": "no such operation"})


# ---- adding a domain (0.4.0; docs/DEPLOY.md "Adding a domain") ----

def allow_adding(agent, ops="status,cache/delete,check,live,backup,domain/add,domain/remove"):
    agent["cfg"].operations = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_OPERATIONS": ops}).operations


def test_adding_domains_is_off_unless_the_engine_names_it(agent):
    for path, body in (("/v1/backup", {}), ("/v1/domain/add", {"domain_name": "new.test"}), ("/v1/domain/remove", {"domain_name": "new.test"})):
        assert call(agent, "POST", path, body) == (404, {"error": "no such operation"})
    assert not (agent["tmp"] / "pg_dump.ran").exists() and not (agent["tmp"] / "state").exists()
    allow_adding(agent)
    assert sorted(call(agent, "GET", "/v1/status")[1]["operations"]) == ["backup", "cache/delete", "check", "domain/add", "domain/remove", "live",
                                                                         "status"]
    for path, body in (("/v1/backup", {}), ("/v1/domain/add", {"domain_name": "new.test"})):     # never to vox-gateway's secret
        assert call(agent, "POST", path, body, secret=GATEWAY) == (404, {"error": "no such operation"})


def test_a_backup_is_a_full_dump_made_with_fusionpbxs_login_and_read_back(agent):
    allow_adding(agent)
    code, r = call(agent, "POST", "/v1/backup", {"label": "pre-add-new.test"})
    assert code == 200 and r["file"].endswith("-pre-add-new.test.dump") and va.BACKUP.fullmatch(r["file"]) and r["tables"] == 2
    path = agent["tmp"] / "state" / "backups" / r["file"]
    assert r["bytes"] == path.stat().st_size == 10 and r["sha256"] == __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    assert oct(path.stat().st_mode & 0o777) == "0o600" and oct((agent["tmp"] / "state" / "backups").stat().st_mode & 0o777) == "0o700"
    ran = (agent["tmp"] / "pg_dump.ran").read_text()
    assert ran.startswith("-Fc -h 127.0.0.1 -p 5432 -U fusionpbx -d fusionpbx -f ") and ran.strip().endswith("password=given")
    assert "Db5ecret" not in ran and "Db5ecret" not in json.dumps(r)           # the login is given in pg_dump's environment, never returned
    assert not list((agent["tmp"] / "state" / "backups").glob("*.part"))
    assert call(agent, "POST", "/v1/backup", {})[1]["file"].endswith("-photonvox.dump")
    for bad in ("../x", "Upper", "", 7, "a" * 81):
        code, r = call(agent, "POST", "/v1/backup", {"label": bad})
        assert code == 400 and "label" in r["error"]


def test_a_backup_that_fails_or_does_not_read_back_leaves_nothing(agent):
    allow_adding(agent)
    folder = agent["tmp"] / "state" / "backups"
    for flag in ("fail-dump", "fail-list", "empty-list"):
        (agent["tmp"] / flag).write_text("")
        assert call(agent, "POST", "/v1/backup", {}) == (500, {"error": "RuntimeError"})
        (agent["tmp"] / flag).unlink()
        assert not list(folder.iterdir())                                 # no dump and no partial file
    (agent["tmp"] / "config.conf").write_text("database.0.host = 127.0.0.1\ndatabase.0.username = fusionpbx\n")
    assert call(agent, "POST", "/v1/backup", {}) == (500, {"error": "RuntimeError"})          # no complete login
    with pytest.raises(RuntimeError, match="no complete database.0 login"):
        va.fusionpbx_login(str(agent["tmp"] / "config.conf"))


def test_only_the_newest_backups_are_kept_and_nothing_else_is_touched(agent):
    allow_adding(agent)
    agent["cfg"].backups_keep = 2
    folder = agent["tmp"] / "state" / "backups"
    folder.mkdir(parents=True)
    for n in ("20261101T000000Z-photonvox.dump", "20261102T000000Z-photonvox.dump", "notes.txt", "fusionpbx-by-hand.dump"):
        (folder / n).write_text("x")
    newest = call(agent, "POST", "/v1/backup", {})[1]["file"]
    assert sorted(p.name for p in folder.iterdir()) == sorted(["20261102T000000Z-photonvox.dump", newest, "notes.txt", "fusionpbx-by-hand.dump"])
    for bad in ("0", "101", "x"):
        with pytest.raises(SystemExit, match="VOX_AGENT_BACKUPS_KEEP"):
            va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_BACKUPS_KEEP": bad})


def test_an_added_domain_is_then_one_this_engine_manages_and_its_cache_is_cleared(agent):
    allow_adding(agent)
    agent["cfg"].domains = frozenset({"x.test"})                        # the operator's list (VOX_AGENT_DOMAINS)
    body = {"domain_name": "new.test"}
    code, r = call(agent, "POST", "/v1/live", body)
    assert code == 400 and "not a domain PhotonVox manages" in r["error"]
    (agent["cache"] / "dialplan.new.test").write_text("stale")
    (agent["cache"] / "dialplan.conf-xfer@new.test").write_text("stale")
    assert call(agent, "POST", "/v1/domain/add", body) == (200, {"domain": "new.test", "added": True, "folders": 2, "cleared": 2})
    assert call(agent, "POST", "/v1/domain/add", body) == (200, {"domain": "new.test", "added": False, "folders": 0, "cleared": 0})   # again
    rec = agent["tmp"] / "recordings" / "new.test"                      # its recordings folders, as FusionPBX's --defaults makes them
    assert (rec / "archive").is_dir() and oct(rec.stat().st_mode & 0o777) == oct((rec / "archive").stat().st_mode & 0o777) == "0o750"
    assert (agent["tmp"] / "state" / "domains").read_text() == "new.test\n" and call(agent, "POST", "/v1/live", body)[0] == 200
    assert call(agent, "POST", "/v1/domain/add", {"domain_name": "x.test"})[1]["added"] is False     # already the operator's
    assert call(agent, "POST", "/v1/domain/add", {"domain_name": "b.test"})[1]["added"] is True
    assert (agent["tmp"] / "state" / "domains").read_text() == "b.test\nnew.test\n"
    for bad in ("X Y", "../x", "a..b", 5):
        assert call(agent, "POST", "/v1/domain/add", {"domain_name": bad})[0] == 400
    # the undo: gone from the list (and its cache), never a domain the operator listed
    (agent["tmp"] / "recordings" / "b.test" / "archive" / "kept.wav").write_bytes(b"RIFF")      # a recording is never deleted by an undo
    assert call(agent, "POST", "/v1/domain/remove", body) == (200, {"domain": "new.test", "removed": True, "cleared": 0})
    assert not rec.exists()
    assert call(agent, "POST", "/v1/domain/remove", body) == (200, {"domain": "new.test", "removed": False, "cleared": 0})
    assert call(agent, "POST", "/v1/live", body)[0] == 400 and (agent["tmp"] / "state" / "domains").read_text() == "b.test\n"
    code, r = call(agent, "POST", "/v1/domain/remove", {"domain_name": "x.test"})
    assert code == 400 and "VOX_AGENT_DOMAINS" in r["error"]
    assert call(agent, "POST", "/v1/domain/remove", {"domain_name": "b.test"})[1]["removed"] is True
    assert (agent["tmp"] / "recordings" / "b.test" / "archive" / "kept.wav").exists()
    (agent["tmp"] / "state" / "domains").write_text("b.test\nnot a domain\n\n")      # a line that is not a domain is never taken for one
    assert va._added(agent["cfg"]) == {"b.test"}


def test_the_fusionpbx_version_is_read_from_its_code(agent):
    sw = agent["tmp"] / "core/software/resources/classes"
    sw.mkdir(parents=True)
    (sw / "software.php").write_text("<?php\nclass software {\n\tpublic static function version() {\n\t\treturn '5.5.12';\n\t}\n}\n")
    assert call(agent, "GET", "/v1/status")[1]["fusionpbx"] == "5.5.12"
    (sw / "software.php").write_text("<?php // no version here\n")
    assert va.fusionpbx_version(agent["cfg"]) is None


def test_a_synthetic_call_reports_what_it_found(agent):
    body = {"kind": "inbound", "number": "+17245550100", "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    assert call(agent, "POST", "/v1/check", body) == (200, {"found": "reached 301"})
    assert FakeESL.commands[-1].startswith("originate {photonvox_synthetic=inbound,photonvox_token=0123456789abcdef,")
    assert FakeESL.commands[-1].endswith(",process_cdr=false}loopback/+17245550100/public &park()")       # a check is not a call: no call record
    code, r = call(agent, "POST", "/v1/check", {**body, "kind": "route", "number": "+12125550123"})
    assert code == 200 and FakeESL.commands[-1].endswith("}loopback/+12125550123/x.sip.test &park()")
    for field, bad in (("kind", "shell"), ("number", "911;status"), ("domain_name", "X Y"), ("domain_uuid", "x"), ("token", "zz")):
        assert call(agent, "POST", "/v1/check", {**body, field: bad})[0] == 400


def test_a_synthetic_call_that_finds_nothing_says_so(agent, monkeypatch):
    monkeypatch.setattr(va, "esl_api", lambda cfg, cmd, timeout=30.0: "+OK\n")
    body = {"kind": "inbound", "number": "+17245550100", "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    assert va.check(agent["cfg"], body, wait_s=0.3) == {"found": None}


@pytest.mark.parametrize("log,found", [
    ("PhotonVox-synthetic token=abc route=emergency gateways=g1 dial=911)", "emergency g1 911"),
    ("PhotonVox blocked premium call to 1 from 2 token=abc", "blocked premium"),
    ("PhotonVox-synthetic token=other reached=1", None),
])
def test_log_lines_are_read_for_the_calls_own_token(log, found):
    assert va.parse(log, "abc") == found


def test_unsigned_wrongly_signed_stale_future_and_replayed_requests_are_refused(agent):
    assert call(agent, "GET", "/v1/status", sig="nonsense")[0] == 401
    assert call(agent, "GET", "/v1/status", secret="x" * 40)[0] == 401
    assert call(agent, "GET", "/v1/status", t=int(time.time()) - 400)[0] == 401
    assert call(agent, "GET", "/v1/status", t=int(time.time()) + 400)[0] == 401
    sig = va.sign(SECRET, "GET", "/v1/status", b"")
    assert call(agent, "GET", "/v1/status", sig=sig)[0] == 200
    assert call(agent, "GET", "/v1/status", sig=sig)[0] == 401                      # the same signature twice
    assert call(agent, "POST", "/v1/status", {}, sig=va.sign(SECRET, "GET", "/v1/status", b"{}"))[0] == 401   # signed for another method
    assert call(agent, "GET", "/v1/status", sig=sig.replace(",n=", ",x="))[0] == 401                         # no nonce
    t = int(time.time())
    bad = va.sign(SECRET, "GET", "/v1/status", b"", t, "zz")                                                  # a nonce that is not hex
    assert call(agent, "GET", "/v1/status", sig=bad)[0] == 401


def test_two_identical_requests_in_the_same_second_are_both_accepted(agent):
    t = int(time.time())
    for _ in range(2):          # a publish's cache delete and its republish's, the same keys in the same second: not a replay
        assert call(agent, "POST", "/v1/cache/delete", {"keys": ["dialplan.x.test"]}, t=t)[0] == 200


def test_unknown_operations_bad_bodies_and_large_bodies(agent):
    assert call(agent, "GET", "/v1/nothing")[0] == 404
    assert call(agent, "POST", "/v1/reloadacl", [1])[0] == 400
    import http.client       # a body declared over the 8 MB a greeting may take is refused before it is read
    host, port = agent["url"][7:].split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    conn.putrequest("POST", "/v1/cache/delete")
    conn.putheader("Content-Length", str(9 * 1024 * 1024))
    conn.endheaders()
    assert conn.getresponse().status == 413


def test_the_replay_window_forgets_old_signatures():
    r = va.Replay()
    assert r.first("a", 1000) and not r.first("a", 1000)
    assert r.first("b", 1000 + 2 * va.SKEW_S + 1) and r.first("a", 1000 + 2 * va.SKEW_S + 1)


def test_a_request_from_before_a_restart_is_refused_by_the_new_process():
    """The list of used requests is in memory: without this a captured request worked again after a restart (November audit VOX-B-11)."""
    now = 1_800_000_000.9
    sig = va.sign(SECRET, "POST", "/v1/live", b"{}", int(now))
    check = lambda replay, s: va.verify(SECRET, s, "POST", "/v1/live", b"{}", replay, now + 3)  # noqa: E731
    before = va.Replay(now - 100)
    assert check(before, sig) and not check(before, sig)
    after = va.Replay(now + 2)
    assert not check(after, sig)
    assert check(after, va.sign(SECRET, "POST", "/v1/live", b"{}", int(now + 2)))        # the second it started in: a fresh request passes


def test_the_server_starts_with_the_time_it_started(monkeypatch):
    made = []
    monkeypatch.setattr(va, "Replay", lambda *a: made.append(a) or "replay")
    monkeypatch.setattr(va, "Server", lambda bind, handler: "server")
    t = time.time()
    assert va.serve(va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw"})) == "server"
    assert len(made) == 1 and t <= made[0][0] <= time.time()


def test_configuration(tmp_path):
    with pytest.raises(SystemExit):
        va.Config({"VOX_AGENT_SECRET": "short"})
    assert va.esl_password(str(tmp_path / "missing.xml")) == ""          # never FreeSWITCH's well-known default (VOX-B-11)
    cfg = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw"})
    assert cfg.bind == ("127.0.0.1", 8780) and cfg.esl_password == "pw" and cfg.cache == "/var/cache/fusionpbx"


def test_an_adopted_engine_allows_only_status_the_cache_and_checks(agent):
    agent["cfg"].operations = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw",
                                         "VOX_AGENT_OPERATIONS": "status, cache/delete,check"}).operations
    assert call(agent, "GET", "/v1/status")[0] == 200
    assert call(agent, "POST", "/v1/cache/delete", {"keys": ["dialplan.x.test"]})[0] == 200
    for path, body in (("/v1/rescan", {"profiles": ["external"], "kill": []}), ("/v1/reloadacl", {}), ("/v1/backup", {}),
                       ("/v1/sound", {"domain_name": "x.test", "name": "a.wav", "data": ""}), ("/v1/domain/add", {"domain_name": "n.test"})):
        assert call(agent, "POST", path, body) == (404, {"error": "no such operation"})
    assert not (agent["tmp"] / "pg_dump.ran").exists()
    for bad in ("status,reboot", " , "):
        with pytest.raises(SystemExit, match="VOX_AGENT_OPERATIONS"):
            va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_OPERATIONS": bad})
    assert len(va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw"}).operations) == len(va.ROUTES) - len(va.OPT_IN)


def test_a_door_stations_calls_are_read_from_its_own_log_lines(agent, tmp_path):
    log = agent["cfg"].log
    A, B = "0b5e8c1a-0000-4000-8000-00000000c001", "0b5e8c1a-0000-4000-8000-00000000c002"
    N = "2026-11-14 02:57:24.422119 81.03% [NOTICE] mod_commands.c:7227"
    with open(log, "a") as f:
        f.write(f"{A} {N} PhotonVox-door domain=x.test door=701 call={A} started=1000\n"
                f"{A} Dialplan: sofia/internal/701@x.test Action log(NOTICE PhotonVox-door domain=x.test door=701 call={A} started=999)\n"
                f"{N} PhotonVox-door domain=x.test door=701 call={A} answered=1005 callee=101\n"
                f"{N} PhotonVox-door domain=x.test door=701 call={A} answered=1006 callee=102\n"
                f"{B} {N} PhotonVox-door domain=x.test door=701 call={B} started=2000\n"
                f"{N} PhotonVox-door domain=y.test door=701 call={B} answered=2001 callee=2125550123\n"
                f"{N} PhotonVox-door domain=x.test door=702 call={B} answered=2002 callee=2125550123\n")
    code, r = call(agent, "POST", "/v1/door-calls", {"domain_name": "x.test", "extension": "701", "since": 0})
    assert code == 200 and r["calls"] == [{"call": A, "started": 1000, "answered": 1005, "callee": "101"},
                                          {"call": B, "started": 2000, "answered": None, "callee": None}]
    assert call(agent, "POST", "/v1/door-calls", {"domain_name": "x.test", "extension": "701", "since": 1500})[1]["calls"][0]["call"] == B
    for bad in ({"domain_name": "x.test", "extension": "701", "since": "1"}, {"domain_name": "x.test", "extension": "701", "since": True},
                {"domain_name": "x.test", "extension": "9; x", "since": 0}, {"domain_name": "x.test", "extension": "701", "since": -1}):
        assert call(agent, "POST", "/v1/door-calls", bad)[0] == 400


def test_live_reads_one_domains_phones_and_calls_and_every_gateways_health_without_addresses(agent):
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
    assert code == 200
    assert r["registrations"] == [{"extension": "100", "agent": "Grandstream GRP2614 1.0.11.7", "expires_s": 648, "reachable": True,
                                   "ping": "reachable", "profile": "internal", "place": r["registrations"][0]["place"]}]
    assert [(c["uuid"], c["call"], c["direction"], c["gateway"], c["profile"], c["callstate"], c["presence"], c["created"])
            for c in r["channels"]] == [
        ("a1", "a1", "inbound", False, "internal", "ACTIVE", "100", 1794674261),
        ("a2", "a1", "outbound", True, "external", "ACTIVE", "", 1794674262),
        ("b1", "b1", "inbound", True, "external", "RINGING", "", 1794674263),
        (PARKED, PARKED, "inbound", True, "external", "ACTIVE", "", 1794674250)]
    assert r["gateways"] == [{"gateway": UUID1, "profile": "external", "state": "NOREG", "status": "UP", "pingtime": 0.0, "calls_in": 4,
                              "calls_out": 155, "failed_calls_in": 0, "failed_calls_out": 2, "uptime_usec": 79396114739,
                              "registers": False, "pings": False, "checked_by": None, "reach": "not_checked"}]
    # x.test's lot only, with who is parked (0.6.0): the parked leg's caller ID, which its channel in `channels` shows too
    assert r["parked"] == [{"slot": "5901", "lot_key": "*5901", "since": 1794674300, "number": "3105550123", "name": "Ada Park"}]
    # A parked call's entry carries no channel id or address. Its channel is still in `channels`, as every channel in the domain is.
    assert PARKED not in json.dumps(r["parked"]) and "10.0.0.1" not in json.dumps(r["parked"])
    text = json.dumps(r)
    assert "192.0.2" not in text and "10.0.0.1" not in text and "secretuser" not in text and "y.test" not in text and "5907" not in text
    assert {"sofia xmlstatus profile internal reg", "sofia xmlstatus profile external reg", "show channels as json",
            "valet_info park@x.test", f"uuid_getvar {PARKED} transfer_source"} <= set(FakeESL.commands)
    for bad in ({}, {"domain_name": "x.test; hupall"}, {"domain_name": "*"}):
        assert call(agent, "POST", "/v1/live", bad)[0] == 400


def _gw(name, state="NOREG", status="UP", freq=0, count=None):
    count = count if count is not None else 1 if freq and status == "UP" else 0
    return (f"<gateway><name>{name}</name><profile>htc</profile><password>canary</password><proxy>sip:203.0.113.5</proxy>"
            f"<pingfreq>{freq}</pingfreq><pingcount>{count}</pingcount><state>{state}</state><status>{status}</status></gateway>")


def test_a_phones_place_is_the_same_until_it_moves_and_never_its_address(agent, monkeypatch):
    """0.7.0 (December audit, VOX-B-8): a desk phone taken home still sends the office's address to 911. PhotonVox can only notice a move if
    the engine says so, and the engine never says where."""
    import re

    def phones(**at):
        monkeypatch.setitem(REPLIES, "sofia xmlstatus profile internal reg", _registrations(*(
            f"<registration><user>{u[1:]}@x.test</user><status>Registered(UDP) expsecs(9)</status>{f'<network-ip>{ip}</network-ip>' if ip else ''}</registration>"
            for u, ip in at.items())))
        code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
        assert code == 200 and not [ip for ip in at.values() if ip and ip in json.dumps(r)]
        return {g["extension"]: g["place"] for g in r["registrations"]}
    first = phones(u100="192.0.2.7", u101="192.0.2.7", u102="198.51.100.4", u103=None)
    assert first["100"] == first["101"] != first["102"] and first["103"] is None and re.fullmatch("[0-9a-f]{16}", first["100"])
    key = agent["tmp"] / "state" / "place.key"
    assert key.stat().st_mode & 0o777 == 0o600 and len(key.read_bytes()) == 32
    moved = phones(u100="192.0.2.7", u101="198.51.100.4")
    assert moved["100"] == first["100"] and moved["101"] == first["102"]                 # 101 is where 102 was; 100 has not moved
    import hashlib
    import hmac as h
    assert first["100"] not in (hashlib.sha256(b"192.0.2.7").hexdigest()[:16], h.new(SECRET.encode(), b"192.0.2.7", "sha256").hexdigest()[:16])
    key.write_bytes(b"cut")                                                              # no key, no answer: never a guessable one
    assert phones(u100="192.0.2.7") == {"100": None}
    agent["cfg"].state = "/proc/nowhere"
    assert phones(u100="192.0.2.7") == {"100": None}


def test_a_trunk_nobody_asks_is_not_checked_never_up(agent, monkeypatch):
    """0.7.0 (December audit, VOX-B-2): Hickory's trunk signs in by address, so FreeSWITCH says NOREG and UP whether HTC answers or not."""
    probe = va.probe_id(UUID1)
    for rows, want in [
        ([_gw(UUID1)], (None, "not_checked")),
        ([_gw(UUID1, status="DOWN")], (None, "down")),                           # FreeSWITCH refuses calls through a gateway it holds DOWN
        ([_gw(UUID1, "REGED")], ("registration", "up")),
        ([_gw(UUID1, "FAIL_WAIT")], ("registration", "down")),
        ([_gw(UUID1, "REGED", "DOWN", 30)], ("registration", "down")),           # registered, and its ping fails
        ([_gw(UUID1, freq=30)], ("ping", "up")),
        ([_gw(UUID1, status="DOWN", freq=30)], ("ping", "down")),
        ([_gw(UUID1), _gw(probe, freq=30)], ("probe", "up")),
        ([_gw(UUID1), _gw(probe, status="DOWN", freq=30)], ("probe", "down")),
        ([_gw(probe, status="DOWN", freq=30), _gw(UUID1)], ("probe", "down")),
        # FreeSWITCH has just started: a pinged gateway is UP until its first question has gone unanswered, about a minute later
        ([_gw(UUID1), _gw(probe, freq=30, count=0)], ("probe", "not_checked")),
        ([_gw(UUID1, freq=30, count=0)], ("ping", "not_checked")),
        ([_gw(UUID1, "REGED", freq=30, count=0)], ("registration", "up")),
    ]:
        monkeypatch.setitem(REPLIES, "sofia xmlstatus gateway", "<gateways>" + "".join(rows) + "</gateways>")
        listing = "Profile::Gateway-Name\tData\tState\n" + "".join(f"htc::{g}\tsip:x\tNOREG\n" for g in ([UUID1, probe] if len(rows) == 2 else [UUID1]))
        monkeypatch.setitem(REPLIES, "sofia status gateway", listing)
        for answer in (call(agent, "POST", "/v1/live", {"domain_name": "x.test"}), call(agent, "GET", "/v1/status")):
            assert answer[0] == 200 and "canary" not in json.dumps(answer) and "203.0.113" not in json.dumps(answer)
            [g] = answer[1]["gateways"]                                          # the probe is nobody's trunk: an older PhotonVox never sees it
            assert g["gateway"] == UUID1 and (g["checked_by"], g["reach"]) == want, (rows, g)
    monkeypatch.setitem(REPLIES, "sofia xmlstatus gateway", "not xml")            # the second listing could not be read: not known, never up
    monkeypatch.setitem(REPLIES, "sofia status gateway", f"htc::{UUID1}\tsip:x\tNOREG\n")
    [g] = call(agent, "GET", "/v1/status")[1]["gateways"]
    assert g == {"profile": "htc", "gateway": UUID1, "state": "NOREG", **va.NOT_READ}
    assert va.probe_id("not a uuid") == "" and va.probe_id(UUID1) == va.probe_id(UUID1.upper())


def test_live_with_nothing_registered_and_no_calls(agent, monkeypatch):
    monkeypatch.setitem(REPLIES, "show channels as json", '{"row_count": 0}')
    monkeypatch.setitem(REPLIES, "sofia xmlstatus profile internal reg", "")
    monkeypatch.setitem(REPLIES, "sofia xmlstatus gateway", "not xml")
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "<lots>\n</lots>\n")
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}) == (200, {"registrations": [], "channels": [], "gateways": [],
                                                                            "parked": []})


# ---- 0.3.0: what PhotonVox's monitor reads (STEP5-PLAN §3.10). Read only; every field an older client reads is still sent ----

def _registrations(*rows):
    return "<profile><registrations>" + "".join(rows) + "</registrations></profile>"


def test_each_registration_says_whether_it_answers_pings_three_ways(agent, monkeypatch):
    """`ping` from FreeSWITCH's raw ping-status: reachable, unreachable, or other for anything else or nothing. A profile that does not ping
    still reads "Reachable": PhotonVox reads `ping` with its own `pinging_profiles`. `reachable` is kept as 0.1.0 and 0.2.0 sent it."""
    found = [("101", "Reachable"), ("102", "Unreachable"), ("103", None), ("104", ""), ("105", "Pinging"), ("106", " Unreachable\n"),
             ("107", "reachable")]
    monkeypatch.setitem(REPLIES, "sofia xmlstatus profile internal reg", _registrations(*(
        f"<registration><user>{e}@x.test</user><agent>Yealink SIP-T54W 96.86.0.100</agent><status>Registered(UDP) expsecs(300)</status>"
        + ("" if p is None else f"<ping-status>{p}</ping-status>") + "</registration>" for e, p in found)))
    r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]
    assert [(x["extension"], x["ping"], x["reachable"]) for x in r["registrations"]] == [
        ("101", "reachable", True), ("102", "unreachable", False), ("103", "other", False), ("104", "other", False),
        ("105", "other", False), ("106", "unreachable", False), ("107", "other", False)]


def test_registrations_on_every_running_profile_carry_their_profile(agent, monkeypatch):
    """The app's profile (`apps`, SPIKES §2b) and a trunk's own profile are read like `internal`; a stopped profile is not read."""
    monkeypatch.setitem(REPLIES, "sofia status", REPLIES["sofia status"] + "  apps  profile  sip:mod_sofia@127.0.0.1:5190  RUNNING (0)\n"
                        "  htc  profile  sip:mod_sofia@10.10.0.60:5082  DOWN (0)\n")
    monkeypatch.setitem(REPLIES, "sofia xmlstatus profile apps reg", _registrations(
        "<registration><user>101@x.test</user><agent>PhotonVox-Gateway/0.1.0 device=4b1c</agent><status>Registered(TCP) expsecs(60)</status>"
        "<ping-status>Reachable</ping-status></registration>"))
    r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]
    assert [(x["extension"], x["profile"], x["ping"]) for x in r["registrations"]] == [("100", "internal", "reachable"),
                                                                                       ("101", "apps", "reachable")]
    assert "sofia xmlstatus profile htc reg" not in FakeESL.commands


@pytest.mark.parametrize("name,profile,gateway", [
    ("sofia/internal/101@x.test", "internal", False),
    ("sofia/htc/+17245550100", "htc", False),             # CT 600 takes HTC on its own profile: PhotonVox maps it (trunk_profiles)
    ("sofia/external/+12125550123", "external", True),
    (f"sofia/gateway/{UUID1}/+12125550123", None, True),  # FreeSWITCH's dial form, not a profile
    ("loopback/101-a", None, False),
    ("loopback/101-b", None, False),
    ("sofia/192.0.2.7/101", None, False),                 # never an address, whatever a name holds
    ("sofia/[2001:db8::7]/101", None, False),
    ("sofia/Internal/101@x.test", None, False),           # not shaped like a profile's name
    ("sofia/internal", None, False),
    ("sofia//101", None, False),
    ("", None, False),
    (None, None, False),
])
def test_each_channel_names_its_sip_profile_never_an_address(agent, monkeypatch, name, profile, gateway):
    row = {"uuid": "z1", "call_uuid": "z1", "direction": "inbound", "name": name, "context": "x.test", "cid_num": "101", "dest": "102",
           "callstate": "ACTIVE", "created_epoch": "1794674261"}
    monkeypatch.setitem(REPLIES, "show channels as json", json.dumps({"row_count": 1, "rows": [row]}))
    channels = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]["channels"]
    assert [(c["profile"], c["gateway"]) for c in channels] == [(profile, gateway)]


def test_status_says_which_operations_are_allowed_and_whether_domains_are_limited_never_which(agent, monkeypatch):
    limited = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_OPERATIONS": "status,cache/delete,check,live",
                         "VOX_AGENT_DOMAINS": "huepc.pbx-pa.example.test"})
    agent["cfg"].operations, agent["cfg"].domains = limited.operations, limited.domains       # CT 600's settings (engine/live/vox-agent-live.env)
    code, s = call(agent, "GET", "/v1/status")
    assert code == 200 and s["operations"] == ["cache/delete", "check", "live", "status"] and s["domains_limited"] is True
    assert "huepc" not in json.dumps(s)
    monkeypatch.setitem(REPLIES, "show calls count", "-ERR no reply\n")
    monkeypatch.setitem(REPLIES, "show registrations count", "")
    s = call(agent, "GET", "/v1/status")[1]
    assert s["calls"] is None and s["registrations"] is None


def test_every_field_an_older_client_reads_is_still_sent(agent):
    """Backward compatible (STEP5-PLAN §3.10): 0.3.0, 0.4.0, 0.5.0 and 0.7.0 only add. These are the fields 0.1.0 and 0.2.0 sent, and the API's
    dashboard, the operator's `set-agent` and vox-gateway read."""
    s = call(agent, "GET", "/v1/status")[1]
    assert {"agent", "freeswitch", "uptime_s", "profiles", "gateways", "registrations"} <= set(s)
    assert set(s) - {"agent", "freeswitch", "uptime_s", "profiles", "gateways", "registrations"} == {"operations", "domains_limited", "calls",
                                                                                                    "fusionpbx"}
    r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]
    assert set(r) == {"registrations", "channels", "gateways", "parked"}
    assert set(r["registrations"][0]) == {"extension", "agent", "expires_s", "reachable", "profile", "ping", "place"}
    assert {frozenset(c) for c in r["channels"]} == {frozenset({"uuid", "call", "direction", "gateway", "cid_num", "dest", "callee_num",
                                                                "callstate", "presence", "created", "profile", "presence_in_domain"})}


ADDRESSES = ("192.0.2.7", "192.0.2.8", "198.51.100.9", "203.0.113.5", "10.10.0.60", "10.0.0.1", "2001:db8::7", "2001:db8:0:1::5", "fe80::1")


def _addresses(answer):
    """Every piece of text in an answer that reads as an IPv4 or IPv6 address, with where it is, the phones' own User-Agents left out (each
    is passed on as the phone sent it; what PhotonVox stores of one is scrubbed by api/app/monitor/classify.scrub)."""
    import ipaddress
    import re
    found = []

    def walk(v, where):
        if isinstance(v, dict):
            for k, x in v.items():
                if not (k == "agent" and where.startswith(".registrations[")):
                    walk(x, f"{where}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{where}[{i}]")
        elif isinstance(v, str):
            for token in re.split(r"[^0-9A-Fa-f.:]+", v):
                for t in {token, token.strip(".:")}:
                    try:
                        ipaddress.ip_address(t)
                        found.append((where, t))
                    except ValueError:
                        pass
    walk(answer, "")
    return found


def test_no_answer_carries_an_ip_shaped_string(agent, monkeypatch):
    """The engine's listings are full of addresses (a profile's, a gateway's proxy and contact, a phone's contact, network address and
    Call-ID, a channel's name and address). None reaches an answer: `status`, `live` (`profile` included), `door-calls`, a refusal, an
    engine failure. The fixtures hold IPv4 and IPv6 both."""
    monkeypatch.setitem(REPLIES, "sofia status", "  Name  Type  Data  State\n"
                        "  external  profile  sip:mod_sofia@10.10.0.60:5080  RUNNING (0)\n"
                        "  internal  profile  sip:mod_sofia@[2001:db8:0:1::5]:5060  RUNNING (0)\n"
                        "  10.10.0.60  alias  internal  ALIASED\n  2001:db8:0:1::5  alias  internal  ALIASED\n"
                        "  htc  profile  sip:mod_sofia@203.0.113.5:5082  RUNNING (2)\n")
    monkeypatch.setitem(REPLIES, "sofia status gateway", f"Profile::Gateway-Name\tData\tState\n external::{UUID1}\tsip:x@198.51.100.9:5071\tREGED\t0.01\n"
                        f" htc::{UUID1[:-1]}2\tsip:y@[fe80::1]:5060\tNOREG\t0.00\n")
    reg = ("<registration><call-id>8f1@{ip}</call-id><user>{ext}@x.test</user><contact>&lt;sip:{ext}@{host}:5060;transport=udp&gt;</contact>"
           "<agent>Grandstream GRP2614 1.0.11.7</agent><status>Registered(UDP)(unknown) exp(2026-12-11 16:48:35) expsecs(600)</status>"
           "<ping-status>Reachable</ping-status><ping-time>12.30</ping-time><host>staging-engine</host><network-ip>{ip}</network-ip>"
           "<network-port>5061</network-port><sip-auth-user>{ext}</sip-auth-user><sip-auth-realm>x.test</sip-auth-realm></registration>")
    monkeypatch.setitem(REPLIES, "sofia xmlstatus profile internal reg", _registrations(
        reg.format(ip="192.0.2.7", host="192.0.2.7", ext="101"), reg.format(ip="2001:db8::7", host="[2001:db8::7]", ext="102")))
    monkeypatch.setitem(REPLIES, "sofia xmlstatus profile htc reg", _registrations())
    monkeypatch.setitem(REPLIES, "show channels as json", json.dumps({"row_count": 3, "rows": [
        {"uuid": "c1", "call_uuid": "c1", "direction": "inbound", "name": "sofia/internal/101@192.0.2.7:5060", "context": "x.test",
         "cid_num": "101", "dest": "4125550190", "callstate": "ACTIVE", "presence_id": "101@x.test", "ip_addr": "192.0.2.7",
         "created_epoch": "1794674261", "hostname": "staging-engine"},
        {"uuid": "c2", "call_uuid": "c1", "direction": "outbound", "name": "sofia/htc/+14125550190@203.0.113.5", "context": "x.test",
         "cid_num": "+14125550100", "dest": "+14125550190", "callstate": "ACTIVE", "ip_addr": "203.0.113.5", "created_epoch": "1794674262"},
        {"uuid": "c3", "call_uuid": "c3", "direction": "inbound", "name": "sofia/internal/102@[2001:db8::7]:5060", "context": "x.test",
         "cid_num": "102", "dest": "101", "callstate": "RINGING", "presence_id": "102@x.test", "ip_addr": "2001:db8::7",
         "created_epoch": "1794674263"}]}))
    monkeypatch.setitem(REPLIES, "sofia xmlstatus gateway", f"""<gateways><gateway><name>{UUID1}</name><profile>external</profile>
<scheme>Digest</scheme><realm>198.51.100.9</realm><username>secretuser</username><password>yes</password><from>&lt;sip:x@198.51.100.9&gt;</from>
<contact>&lt;sip:gw+{UUID1}@10.10.0.60:5080;transport=udp;gw={UUID1}&gt;</contact><exten>x</exten><to>sip:x@198.51.100.9</to>
<proxy>sip:198.51.100.9:5071</proxy><context>public</context><expires>3600</expires><freq>3600</freq><ping>0</ping><pingfreq>0</pingfreq>
<state>REGED</state><status>UP</status><pingtime>0.00</pingtime><uptime-usec>1</uptime-usec><calls-in>0</calls-in><calls-out>1</calls-out>
<failed-calls-in>0</failed-calls-in><failed-calls-out>0</failed-calls-out></gateway></gateways>""")
    answers = {"status": call(agent, "GET", "/v1/status"), "live": call(agent, "POST", "/v1/live", {"domain_name": "x.test"}),
               "door-calls": call(agent, "POST", "/v1/door-calls", {"domain_name": "x.test", "extension": "701", "since": 0}),
               "refused": call(agent, "POST", "/v1/live", {"domain_name": "x.test@192.0.2.7"})}
    assert answers["status"][1]["profiles"] == [{"name": "external", "state": "RUNNING"}, {"name": "internal", "state": "RUNNING"},
                                                {"name": "htc", "state": "RUNNING"}]
    live = answers["live"][1]
    assert [c["profile"] for c in live["channels"]] == ["internal", "htc", "internal"] and len(live["registrations"]) == 2
    agent["cfg"].esl = ("127.0.0.1", 1)                    # the event socket down: the engine failed, said by its kind only
    answers["failed"] = call(agent, "GET", "/v1/status")
    assert answers["failed"] == (500, {"error": "ConnectionRefusedError"}) and answers["refused"][0] == 400
    for what, (_code, answer) in answers.items():
        assert _addresses(answer) == [], what
        assert not [a for a in ADDRESSES if a in json.dumps(answer)], what
        assert "secretuser" not in json.dumps(answer) and "staging-engine" not in json.dumps(answer), what


def test_parked_calls_are_the_domains_lot_only_with_when_each_was_parked(agent, monkeypatch):
    """A1-PLAN §12.4, SPIKES §2e: the lot is park@<domain>. `since` is the channel's last transfer (a park is one), else the channel's start
    from the channel list, else null. Positions that are not digits are left out; a channel id that is not a UUID is never put in a command."""
    P2, P3 = "7d0c5a10-0000-4000-8000-000000000002", "7d0c5a10-0000-4000-8000-000000000003"
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", f"""<lots>
  <lot name="park@other.test"><extension uuid="{P2}">5950</extension></lot>
  <lot name="PARK@X.TEST">
    <extension uuid="{P3}">5910</extension>
    <extension uuid="{PARKED}">*5903</extension>
    <extension uuid="{P2}">5901</extension>
    <extension uuid="not-a-uuid; hupall">5920</extension>
    <extension uuid="{P3}">59 01</extension>
    <extension uuid="{P3}">*</extension>
    <extension>5930</extension>
  </lot>
</lots>""")
    monkeypatch.setitem(REPLIES, f"uuid_getvar {P2} transfer_source", "_undef_")       # parked without a transfer: the channel's start
    monkeypatch.setitem(REPLIES, f"uuid_getvar {P3} transfer_source", "-ERR No such channel!\n")   # gone between the two reads
    rows = json.loads(REPLIES["show channels as json"])["rows"] + [
        {"uuid": P2, "call_uuid": P2, "direction": "inbound", "name": "sofia/internal/101@x.test", "context": "x.test", "cid_num": "101",
         "dest": "*5901", "callstate": "ACTIVE", "presence_id": "101@x.test", "created_epoch": "1794674290"}]
    monkeypatch.setitem(REPLIES, "show channels as json", json.dumps({"row_count": len(rows), "rows": rows}))
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
    assert code == 200 and r["parked"] == [{"slot": "5901", "lot_key": "5901", "since": 1794674290, "number": "101"},
                                           {"slot": "5903", "lot_key": "*5903", "since": 1794674300, "number": "3105550123", "name": "Ada Park"},
                                           {"slot": "5910", "lot_key": "5910", "since": None}, {"slot": "5920", "lot_key": "5920", "since": None},
                                           {"slot": "5930", "lot_key": "5930", "since": None}]
    getvars = [c for c in FakeESL.commands if c.startswith("uuid_getvar")]
    assert sorted(getvars) == sorted(f"uuid_getvar {u} transfer_source" for u in (P2, PARKED, P3))
    assert not any("hupall" in c for c in FakeESL.commands)


def test_who_is_parked_is_the_legs_other_party_and_only_what_fits_the_contract(agent, monkeypatch):
    """0.6.0: an inbound leg's caller ID; an outbound leg's callee (its own caller ID is the phone's); a number outside the contract's form
    sends neither field; a name outside it (control characters stripped, then empty or over 80 characters) sends the number alone."""
    ids = [f"7d0c5a10-0000-4000-8000-0000000001{n:02d}" for n in range(8)]
    keys = ["5901", "5902", "5903", "5904", "5905", "5906", "5907", "5908"]
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "<lots><lot name='park@x.test'>" +
                        "".join(f"<extension uuid='{u}'>{k}</extension>" for u, k in zip(ids, keys)) + "</lot></lots>")
    base = {"name": "sofia/external/x@10.0.0.1", "context": "x.test", "callstate": "ACTIVE", "created_epoch": "1794674290"}
    legs = [
        {"direction": "inbound", "cid_num": "+15551234", "cid_name": "Ada Park"},                              # 5901
        {"direction": "outbound", "cid_num": "+12125550400", "cid_name": "Front Desk", "callee_num": "+15557777", "callee_name": "Bea Ortiz"},
        {"direction": "outbound", "cid_num": "101", "dest": "2125550123"},                                          # no callee_num: the dialed number
        {"direction": "inbound", "cid_num": "<script>", "cid_name": "Nobody"},                                      # a number that is not one
        {"direction": "inbound", "cid_num": "202", "cid_name": "Bea\x07\n Ortiz "},                                # control characters go
        {"direction": "inbound", "cid_num": "203", "cid_name": "\x07\n"},                                          # nothing left of the name
        {"direction": "inbound", "cid_num": "204", "cid_name": "n" * 81},                                           # too long
        {"direction": "inbound", "cid_num": "", "cid_name": "Only a name"},                                         # no number, no party
    ]
    rows = [{**base, "uuid": u, "call_uuid": u, **leg} for u, leg in zip(ids, legs)]
    monkeypatch.setitem(REPLIES, "show channels as json", json.dumps({"row_count": len(rows), "rows": rows}))
    for u in ids:
        monkeypatch.setitem(REPLIES, f"uuid_getvar {u} transfer_source", "_undef_")
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
    assert code == 200
    got = {p["slot"]: {k: v for k, v in p.items() if k in ("number", "name")} for p in r["parked"]}
    assert got == {"5901": {"number": "+15551234", "name": "Ada Park"}, "5902": {"number": "+15557777", "name": "Bea Ortiz"},
                   "5903": {"number": "2125550123"}, "5904": {}, "5905": {"number": "202", "name": "Bea Ortiz"}, "5906": {"number": "203"},
                   "5907": {"number": "204"}, "5908": {}}


def test_without_valet_parking_nothing_is_parked(agent, monkeypatch):
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "-ERR valet_info Command not found!\n")
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
    assert code == 200 and r["parked"] == [] and r["registrations"]
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "")
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]["parked"] == []


def test_at_most_a_lots_worth_of_parked_calls_is_read(agent, monkeypatch):
    monkeypatch.setattr(va, "MAX_PARKED", 2)
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "<lots><lot name='park@x.test'>" +
                        "".join(f"<extension uuid='{PARKED}'>{n}</extension>" for n in (5903, 5901, 5902)) + "</lot></lots>")
    assert [p["slot"] for p in call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]["parked"]] == ["5901", "5902"]


def test_a_call_keyed_with_a_star_and_one_keyed_without_are_both_listed(agent, monkeypatch):
    """5.5.12 may key a direct park as `*5901` and an auto park (valet's `auto in 5901 5999`) as `5901` in the same lot (§12.8 item 10). They
    are two calls: both are listed, each with the lot's own key, so the gateway can build the exact pickup."""
    P2 = "7d0c5a10-0000-4000-8000-000000000002"
    monkeypatch.setitem(REPLIES, "valet_info park@x.test",
                        f"<lots><lot name='park@x.test'><extension uuid='{P2}'>5901</extension><extension uuid='{PARKED}'>*5901</extension>"
                        "</lot></lots>")
    monkeypatch.setitem(REPLIES, f"uuid_getvar {P2} transfer_source", f"1794674310:{P2}:bl_xfer:*5900/x.test/XML\n")
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[1]["parked"] == [
        {"slot": "5901", "lot_key": "*5901", "since": 1794674300, "number": "3105550123", "name": "Ada Park"},
        {"slot": "5901", "lot_key": "5901", "since": 1794674310}]      # P2 has no channel row here: no party


def test_live_uses_one_event_socket_connection_however_many_calls_are_parked(agent, monkeypatch):
    """vox-gateway polls `live` every few seconds while someone watches presence (§10.1): a full lot must not cost a connection per call."""
    uuids = [f"7d0c5a10-0000-4000-8000-{n:012d}" for n in range(5901, 6000)]
    monkeypatch.setitem(REPLIES, "valet_info park@x.test", "<lots><lot name='park@x.test'>" +
                        "".join(f"<extension uuid='{u}'>*{n}</extension>" for n, u in zip(range(5901, 6000), uuids)) + "</lot></lots>")
    for n, u in zip(range(5901, 6000), uuids):
        monkeypatch.setitem(REPLIES, f"uuid_getvar {u} transfer_source", f"{1794670000 + n}:{u}:bl_xfer:*5900/x.test/XML\n")
    FakeESL.connections, FakeESL.commands = 0, []
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY)
    assert code == 200 and len(r["parked"]) == 99 and r["parked"][-1] == {"slot": "5999", "lot_key": "*5999", "since": 1794675999}
    assert FakeESL.connections == 1 and len([c for c in FakeESL.commands if c.startswith("uuid_getvar")]) == 99


# ---- vox-gateway's own secret (A1-PLAN D19, §12.4) ----

def test_the_gateways_secret_reads_live_and_nothing_else(agent):
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY)
    assert code == 200 and r["parked"] == [{"slot": "5901", "lot_key": "*5901", "since": 1794674300, "number": "3105550123", "name": "Ada Park"}] and r["registrations"]
    before = list(FakeESL.commands)
    check = {"kind": "route", "number": "19005550100", "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    for method, path, body in (("GET", "/v1/status", None), ("POST", "/v1/cache/delete", {"keys": ["dialplan.x.test"]}),
                               ("POST", "/v1/rescan", {"profiles": ["external"], "kill": [UUID1]}), ("POST", "/v1/reloadacl", {}),
                               ("POST", "/v1/backup", {}), ("POST", "/v1/check", check),
                               ("POST", "/v1/door-calls", {"domain_name": "x.test", "extension": "701", "since": 0}),
                               ("POST", "/v1/sound", {"domain_name": "x.test", "name": "photonvox-" + "e" * 32 + ".wav", "data": ""})):
        assert call(agent, method, path, body, secret=GATEWAY) == (404, {"error": "no such operation"}), path
    assert FakeESL.commands == before                                  # nothing reached FreeSWITCH
    assert (agent["cache"] / "dialplan.x.test").exists() and not (agent["tmp"] / "pg_dump.ran").exists()
    assert call(agent, "GET", "/v1/status")[0] == 200                  # the API's secret still reaches everything


def test_live_holds_what_vox_gateways_presence_reads(agent):
    """A1 P11 (A1-PLAN D19): vox-gateway's presence polls `live` with its own secret and reads these keys: each registration's extension
    and profile; each channel's direction, callstate, presence, gateway and created; each parked call's slot, lot_key and since. The Go side
    reads the same names (gateway/internal/agentclient, TestLiveReadsRegistrationsAndChannels): a rename here is a change there."""
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY)
    assert code == 200 and r["registrations"] and r["channels"] and r["parked"]
    assert all({"extension", "profile"} <= set(x) and isinstance(x["extension"], str) for x in r["registrations"])
    assert all({"direction", "callstate", "presence", "presence_in_domain", "gateway", "created"} <= set(c) and isinstance(c["gateway"], bool)
               and isinstance(c["presence_in_domain"], bool) for c in r["channels"])
    assert all({"slot", "lot_key", "since"} <= set(p) for p in r["parked"])


def test_a_carriers_leg_never_names_an_extension(agent, monkeypatch):
    """0.5.0 (A1-PLAN P11): with manage-presence on, FreeSWITCH gives an inbound leg with no presence_id one of `<From user>@<From host>`.
    A carrier's leg on a profile of its own (CT 600's `htc`: `gateway: false`), sent into the domain's context, with a short caller ID
    therefore reads as presence "4410". `presence_in_domain` says its host is not the domain, so vox-gateway does not take it for the
    domain's extension 4410; the host itself (the carrier's address) is never sent. Hosts are compared without case."""
    monkeypatch.setitem(REPLIES, "show channels as json", json.dumps({"row_count": 3, "rows": [
        {"uuid": "h1", "call_uuid": "h1", "direction": "inbound", "name": "sofia/htc/4410@203.0.113.9", "context": "x.test",
         "initial_context": "public", "cid_num": "4410", "dest": "2125550400", "callstate": "RINGING", "presence_id": "4410@203.0.113.9",
         "created_epoch": "1794674270"},
        {"uuid": "h2", "call_uuid": "h1", "direction": "outbound", "name": "sofia/internal/100@192.0.2.7:5101", "context": "x.test",
         "cid_num": "4410", "dest": "100", "callstate": "RINGING", "presence_id": "100@X.Test", "created_epoch": "1794674271"},
        {"uuid": "h3", "call_uuid": "h3", "direction": "inbound", "name": "loopback/100-a", "context": "x.test", "callstate": "ACTIVE",
         "created_epoch": "1794674272"}]}))
    r = call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY)[1]
    assert [(c["profile"], c["gateway"], c["presence"], c["presence_in_domain"]) for c in r["channels"]] == [
        ("htc", False, "4410", False), ("internal", False, "100", True), (None, False, "", False)]
    assert "203.0.113.9" not in json.dumps(r)


def test_a_wrong_secret_is_refused_and_the_gateways_only_where_it_is_configured(agent):
    for secret in ("x" * 40, GATEWAY[:-1] + "h", SECRET + GATEWAY):
        assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=secret) == (401, {"error": "bad signature"})
    agent["cfg"].gateway_secret = ""                                   # an engine without the gateway's line
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY) == (401, {"error": "bad signature"})
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[0] == 200


def test_a_gateway_signature_cannot_be_replayed_or_moved(agent):
    data = json.dumps({"domain_name": "x.test"}).encode()
    sig = va.sign(GATEWAY, "POST", "/v1/live", data)
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, sig=sig)[0] == 200
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, sig=sig)[0] == 401          # the same signature twice
    assert call(agent, "POST", "/v1/live", {"domain_name": "y.test"}, sig=va.sign(GATEWAY, "POST", "/v1/live", data))[0] == 401
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, t=int(time.time()) - 400, secret=GATEWAY)[0] == 401
    # one replay set for both clients: a nonce the API spent cannot be spent again under the gateway's secret
    t, nonce = int(time.time()), "ab" * 12
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, sig=va.sign(SECRET, "POST", "/v1/live", data, t, nonce))[0] == 200
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, sig=va.sign(GATEWAY, "POST", "/v1/live", data, t, nonce))[0] == 401


def test_who_signed(agent):
    cfg, replay, body = agent["cfg"], va.Replay(), b"{}"
    assert va.client(cfg, va.sign(SECRET, "POST", "/v1/live", body), "POST", "/v1/live", body, replay) == "api"
    assert va.client(cfg, va.sign(GATEWAY, "POST", "/v1/live", body), "POST", "/v1/live", body, replay) == "gateway"
    assert va.client(cfg, va.sign("z" * 40, "POST", "/v1/live", body), "POST", "/v1/live", body, replay) is None
    assert va.client(cfg, "nonsense", "POST", "/v1/live", body, replay) is None


def test_the_gateway_is_held_to_the_engines_operations_and_domains(agent):
    cfg = agent["cfg"]
    cfg.domains = frozenset({"x.test"})
    code, r = call(agent, "POST", "/v1/live", {"domain_name": "other.test"}, secret=GATEWAY)
    assert code == 400 and "not a domain PhotonVox manages" in r["error"]
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test; hupall"}, secret=GATEWAY)[0] == 400
    cfg.operations = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_OPERATIONS": "status,check"}).operations
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY) == (404, {"error": "no such operation"})
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"}) == (404, {"error": "no such operation"})


def test_the_gateways_requests_are_marked_in_the_log_and_the_secret_never_is(agent, capsys):
    call(agent, "POST", "/v1/live", {"domain_name": "x.test"}, secret=GATEWAY)
    call(agent, "POST", "/v1/reloadacl", {}, secret=GATEWAY)
    call(agent, "POST", "/v1/live", {"domain_name": "x.test"})
    lines = [x for x in capsys.readouterr().out.splitlines() if "/v1/" in x]
    assert [x.split(" ", 1)[1] for x in lines] == ["POST /v1/live 200 client=gateway", "POST /v1/reloadacl 404 client=gateway",
                                                   "POST /v1/live 200"]
    assert GATEWAY not in "\n".join(lines) and SECRET not in "\n".join(lines)


@pytest.mark.parametrize("env,refusal", [
    ({"VOX_AGENT_GATEWAY_SECRET": "g" * 31}, "VOX_AGENT_GATEWAY_SECRET must be 32"),
    ({"VOX_AGENT_GATEWAY_SECRET": SECRET}, "must differ from VOX_AGENT_SECRET"),
    ({"VOX_AGENT_GATEWAY_SECRET": GATEWAY, "VOX_AGENT_GATEWAY_OPERATIONS": "status"}, "VOX_AGENT_GATEWAY_OPERATIONS"),
    ({"VOX_AGENT_GATEWAY_SECRET": GATEWAY, "VOX_AGENT_GATEWAY_OPERATIONS": "live,check"}, "VOX_AGENT_GATEWAY_OPERATIONS"),
    ({"VOX_AGENT_GATEWAY_SECRET": GATEWAY, "VOX_AGENT_GATEWAY_OPERATIONS": ""}, "VOX_AGENT_GATEWAY_OPERATIONS"),
    ({"VOX_AGENT_GATEWAY_SECRET": GATEWAY, "VOX_AGENT_GATEWAY_OPERATIONS": " , "}, "VOX_AGENT_GATEWAY_OPERATIONS"),
    ({"VOX_AGENT_GATEWAY_OPERATIONS": "sound"}, "VOX_AGENT_GATEWAY_OPERATIONS"),           # refused even before a secret is set
])
def test_the_gateways_settings_that_refuse_to_start(env, refusal):
    with pytest.raises(SystemExit, match=refusal):
        va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", **env})


def test_the_gateways_settings_that_start():
    base = {"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw"}
    cfg = va.Config(base)
    assert cfg.gateway_secret == "" and cfg.gateway_operations == {("POST", "/v1/live")}       # no second client unless a secret is set
    for ops in (None, "live", " live ", "live,live"):
        cfg = va.Config({**base, "VOX_AGENT_GATEWAY_SECRET": GATEWAY, **({} if ops is None else {"VOX_AGENT_GATEWAY_OPERATIONS": ops})})
        assert cfg.gateway_secret == GATEWAY and cfg.gateway_operations == {("POST", "/v1/live")}
    assert va.GATEWAY_OPERATIONS == {"live"}


def test_the_changes_file_names_this_version():
    """Agent versions are raised in merge order and agent/CHANGES records each (STEP5-PLAN, "vox-agent"; A1-PLAN §12.4)."""
    import re
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "CHANGES")
    versions = re.findall(r"^(\d+\.\d+\.\d+) \(", open(path).read(), re.M)
    assert versions and versions[0] == va.VERSION and len(set(versions)) == len(versions)


def test_a_line_written_just_before_the_log_rotated_is_still_read(tmp_path):
    log = tmp_path / "freeswitch.log"
    (tmp_path / "freeswitch.log.1").write_text("old " * 10 + "PhotonVox-synthetic token=abc reached=100\n")
    log.write_text("new line\n")
    assert "token=abc reached=100" in va._tail(str(log), 4096) and va._tail(str(log), 4096).endswith("new line\n")
    assert va._tail(str(log), 9) == "new line\n"                          # the current file alone when it is long enough
    (tmp_path / "freeswitch.log.1").unlink()
    assert va._tail(str(log), 4096) == "new line\n"


def test_a_hung_engine_answers_the_monitors_reads_with_its_own_failure_within_the_monitors_wait(agent):
    """STEP5-PLAN WP3 (round 2): FreeSWITCH takes the password, then answers nothing. `status` and `live` answer 500 TimeoutError, the
    engine's own failure, within READ_WITHIN_S, under the monitor's 10 s: through the monitor's own client it is an answer, never the
    monitor's AgentTimeout (silence). Before, the event socket was waited on for 30 s and the monitor gave up first."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "api"))
    from app.engine.agent import MONITOR_TIMEOUT_S, AgentError, AgentTimeout, MonitorAgent, engine_failure
    assert va.READ_WITHIN_S <= MONITOR_TIMEOUT_S - 2 and va.ESL_WAIT_S == 30          # publishing's waits stay as they were
    FakeESL.hang = True
    m = MonitorAgent(agent["url"], SECRET)
    for read in (m.status, lambda: m.live("x.test")):
        started = time.monotonic()
        with pytest.raises(AgentError) as e:
            read()
        took = time.monotonic() - started
        assert not isinstance(e.value, AgentTimeout) and (e.value.code, e.value.reason) == (500, "TimeoutError")
        assert engine_failure(e.value) == "TimeoutError" and va.READ_WITHIN_S - 0.5 <= took < MONITOR_TIMEOUT_S, took


def test_the_monitors_reads_are_bounded_whole_and_publishings_waits_are_not(agent, monkeypatch):
    """READ_WITHIN_S bounds `status` and `live` from the event socket's connect to their last answer, not each wait: an engine that
    answers every command slowly fails them once the whole is spent. Publishing's operations keep their 30 s for each answer."""
    monkeypatch.setattr(va, "READ_WITHIN_S", 0.5)
    FakeESL.delay = 0.2                                                  # status asks 6 commands: 1.2 s in all, each well within its wait
    for method, path, body in (("GET", "/v1/status", None), ("POST", "/v1/live", {"domain_name": "x.test"})):
        started = time.monotonic()
        assert call(agent, method, path, body) == (500, {"error": "TimeoutError"})
        assert time.monotonic() - started < 1.0
    monkeypatch.setattr(va, "READ_WITHIN_S", 0.1)
    assert call(agent, "POST", "/v1/reloadacl", {}) == (200, {"result": "+OK acl reloaded"})       # 0.2 s for its one answer: fine
    FakeESL.delay = 0.0
    monkeypatch.setattr(va, "READ_WITHIN_S", 7.0)
    assert call(agent, "GET", "/v1/status")[0] == 200


def test_a_wrong_event_socket_password_is_an_error(agent):
    agent["cfg"].esl_password = "wrong"
    assert call(agent, "POST", "/v1/reloadacl", {}) == (500, {"error": "ConnectionError"})


def test_an_event_socket_that_closes_is_an_error_and_blank_lines_between_messages_are_skipped(tmp_path):
    class Closing(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"\nContent-Type: auth/request\n\n")       # a stray blank line first, then it hangs up

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Closing)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL": f"127.0.0.1:{srv.server_address[1]}", "VOX_AGENT_ESL_PASSWORD": "pw"})
    with pytest.raises(ConnectionError):
        va.esl_api(cfg, "status")
    srv.shutdown()


def test_a_message_that_is_not_an_api_reply_is_an_error(tmp_path):
    """One connection carries several commands (`live`), so whatever FreeSWITCH sends that is not an api reply (its disconnect notice as it
    stops) must fail the operation, never be read as the next command's answer."""
    class Stopping(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"Content-Type: auth/request\n\n")
            self.rfile.readline(), self.rfile.readline()
            self.wfile.write(b"Content-Type: command/reply\nReply-Text: +OK accepted\n\n")
            self.rfile.readline(), self.rfile.readline()
            body = b"Disconnected, goodbye.\nSee you at ClueCon! http://www.cluecon.com/\n"
            self.wfile.write(b"Content-Type: text/disconnect-notice\nContent-Length: %d\n\n" % len(body) + body)

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Stopping)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL": f"127.0.0.1:{srv.server_address[1]}", "VOX_AGENT_ESL_PASSWORD": "pw"})
    with pytest.raises(ConnectionError, match="not an api reply"):
        va.esl_api(cfg, "valet_info park@x.test")
    with pytest.raises(ConnectionError):
        va.live(cfg, {"domain_name": "x.test"})
    srv.shutdown()


def test_the_password_is_read_from_the_event_socket_configuration(tmp_path):
    conf = tmp_path / "c.xml"
    conf.write_text('<c><settings><param name="listen-ip" value="127.0.0.1"/><param name="password" value="Secret1"/></settings></c>')
    assert va.esl_password(str(conf)) == "Secret1"
    conf.write_text('<c><settings><param name="listen-ip" value="127.0.0.1"/></settings></c>')
    assert va.esl_password(str(conf)) == ""


def test_photonvoxs_own_client_speaks_to_this_agent(agent):
    """The API's HttpAgent (api/app/engine/agent.py) against the real agent: the two sign the same way and agree on every operation."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "api"))
    from app.engine.agent import AgentError, HttpAgent
    a = HttpAgent(agent["url"], SECRET)
    a.clear_cache(["dialplan.x.test"])
    a.rescan(["external"], [UUID1])
    a.reload_acl()
    allow_adding(agent, ",".join(path[4:] for _m, path in va.ROUTES))
    assert a.status()["fusionpbx"] is None and a.backup("pre-add-new.test")["tables"] == 2
    assert a.domain_add("new.test") == {"domain": "new.test", "added": True, "folders": 2, "cleared": 0}
    assert a.domain_remove("new.test")["removed"] is True
    assert a.check("route", "19005550100", "x.sip.test", UUID1, "fedcba9876543210") == "reached 301" and a.status()["registrations"] == 2
    with pytest.raises(AgentError, match="400"):
        a.check("route", "911", "x.sip.test", UUID1, "fedcba9876543211")
    with pytest.raises(AgentError, match="401"):
        HttpAgent(agent["url"], "x" * 40).reload_acl()


def test_the_gateways_secret_through_photonvoxs_client_reads_live_only(agent):
    """The same HttpAgent (api/app/engine/agent.py) holding the gateway's secret, as vox-gateway's Go client will sign: `live` answers,
    with `parked`; every other operation is refused as absent, and a wrong secret is refused."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "api"))
    from app.engine.agent import AgentError, HttpAgent
    a = HttpAgent(agent["url"], GATEWAY)
    r = a.live("x.test")
    assert r["parked"] == [{"slot": "5901", "lot_key": "*5901", "since": 1794674300, "number": "3105550123", "name": "Ada Park"}] and [x["extension"] for x in r["registrations"]] == ["100"]
    for refused in (a.status, a.reload_acl, lambda: a.backup("x"), lambda: a.clear_cache(["dialplan.x.test"]),
                    lambda: a.check("route", "19005550100", "x.sip.test", UUID1, "fedcba9876543212"),
                    lambda: a.door_calls("x.test", "701", 0)):
        with pytest.raises(AgentError, match="404"):
            refused()
    assert not any(c.startswith("originate") for c in FakeESL.commands)
    with pytest.raises(AgentError, match="401"):
        HttpAgent(agent["url"], "x" * 40).live("x.test")
    assert HttpAgent(agent["url"], SECRET).live("x.test")["parked"] == r["parked"]        # the API's own secret reads the same


def test_the_monitors_client_reads_this_agent(agent):
    """The monitor's MonitorAgent (api/app/engine/agent.py; STEP5-PLAN §3.2) against the real agent: status and live, with 0.3.0's fields,
    within its deadline; a wrong secret is the agent's refusal, with its code."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "api"))
    from app.engine.agent import AgentError, MonitorAgent
    m = MonitorAgent(agent["url"], SECRET)
    s = m.status()
    assert s["agent"] == va.VERSION and s["calls"] == 1 and "live" in s["operations"] and s["domains_limited"] is False
    r = m.live("x.test")
    assert [(x["extension"], x["ping"], x["profile"]) for x in r["registrations"]] == [("100", "reachable", "internal")]
    assert [c["profile"] for c in r["channels"]] == ["internal", "external", "external", "external"]
    with pytest.raises(AgentError, match="401") as e:
        MonitorAgent(agent["url"], "x" * 40).status()
    assert e.value.code == 401 and e.value.reason == "bad signature"
    with pytest.raises(AgentError, match="404") as e:
        MonitorAgent(agent["url"], GATEWAY).status()                 # the gateway's secret reaches live only
    assert MonitorAgent(agent["url"], GATEWAY).live("x.test")["registrations"]


def test_a_spoken_greeting_is_written_whole_into_the_domains_recordings(agent, tmp_path):
    import base64
    agent["cfg"].recordings = str(tmp_path / "recordings")
    wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28
    name = "photonvox-" + "a" * 32 + ".wav"
    body = {"domain_name": "x.sip.test", "name": name, "data": base64.b64encode(wav).decode()}
    assert call(agent, "POST", "/v1/sound", body) == (200, {"written": name, "bytes": len(wav)})
    assert (tmp_path / "recordings" / "x.sip.test" / name).read_bytes() == wav
    assert not list((tmp_path / "recordings" / "x.sip.test").glob("*.part"))
    for bad in ({"name": "../../etc/passwd"}, {"name": "photonvox-x.wav"}, {"domain_name": "../x"}, {"data": "not base64!"},
                {"data": base64.b64encode(b"ID3 an mp3").decode()}, {"data": 7}):
        assert call(agent, "POST", "/v1/sound", {**body, **bad})[0] == 400


def test_a_greeting_over_the_size_limit_is_refused(agent, monkeypatch):
    import base64
    monkeypatch.setattr(va, "MAX_SOUND", 100)
    wav = b"RIFF\x24\x00\x00\x00WAVE" + b"\x00" * 200
    assert call(agent, "POST", "/v1/sound", {"domain_name": "x.sip.test", "name": "photonvox-" + "b" * 32 + ".wav",
                                             "data": base64.b64encode(wav).decode()})[0] == 400


def test_a_negative_or_unreadable_length_is_refused_before_anything_is_read(agent):
    import http.client
    host, port = agent["url"][7:].split(":")
    for value in ("-5", "lots"):
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.putrequest("POST", "/v1/reloadacl")
        conn.putheader("Content-Length", value)
        conn.endheaders()
        assert conn.getresponse().status == 400


@pytest.mark.parametrize("domain", ["..", "x..y", ".x", "x.", "x", "-x.test", "x_y.test"])
def test_a_domain_that_is_not_a_dotted_name_is_refused(agent, domain):
    import base64
    body = {"domain_name": domain, "name": "photonvox-" + "c" * 32 + ".wav", "data": base64.b64encode(b"RIFF\x00\x00\x00\x00WAVE").decode()}
    assert call(agent, "POST", "/v1/sound", body)[0] == 400


@pytest.mark.parametrize("number", ["911", "+911", "9911", "1911", "*911", "933", "8933", "988", "+1988", "211", "311", "711", "811", "9711"])
def test_an_emergency_or_service_number_is_never_dialed_whatever_the_caller_asks(agent, number):
    """Audit VOX-B-3: the agent itself refuses, so a mistake in the control plane (or a holder of the secret) cannot place such a call."""
    before = list(FakeESL.commands)
    for kind in ("route", "inbound"):
        body = {"kind": kind, "number": number, "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
        code, r = call(agent, "POST", "/v1/check", body)
        assert code == 400 and "never dialed" in r["error"]
    assert FakeESL.commands == before


@pytest.mark.parametrize("number", ["19005550100", "+17245550100", "7245550100", "100", "9112", "4111"])
def test_ordinary_numbers_are_still_checked(agent, number):
    body = {"kind": "route", "number": number, "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    assert call(agent, "POST", "/v1/check", body)[0] == 200


def test_with_a_domain_list_only_those_domains_are_served(agent):
    """VOX_AGENT_DOMAINS (audit VOX-B-3): checks, live reads, door calls and greetings for other domains are refused."""
    agent["cfg"].domains = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_DOMAINS": "x.test, x.sip.test"}).domains
    check = {"kind": "route", "number": "19005550100", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    assert call(agent, "POST", "/v1/check", {**check, "domain_name": "x.sip.test"})[0] == 200
    for path, body in (("/v1/check", check), ("/v1/live", {}), ("/v1/door-calls", {"extension": "150", "since": 0}),
                       ("/v1/sound", {"name": "photonvox-" + "d" * 32 + ".wav", "data": ""})):
        code, r = call(agent, "POST", path, {**body, "domain_name": "other.test"})
        assert code == 400 and "not a domain PhotonVox manages" in r["error"]
    assert call(agent, "POST", "/v1/live", {"domain_name": "x.test"})[0] == 200
    with pytest.raises(SystemExit, match="VOX_AGENT_DOMAINS"):
        va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_DOMAINS": "x.test,bad domain"})


@pytest.mark.parametrize("field,value", [("domain_name", "x.sip.test\n"), ("number", "100\n"), ("token", "0123456789abcdef\n"),
                                         ("domain_uuid", UUID1 + "\n")])
def test_a_trailing_newline_is_refused(agent, field, value):
    """Audit VOX-B-17: Python's `$` matches before a final newline; the agent's patterns are matched whole."""
    body = {"kind": "route", "number": "19005550100", "domain_name": "x.sip.test", "domain_uuid": UUID1, "token": "0123456789abcdef"}
    assert call(agent, "POST", "/v1/check", {**body, field: value})[0] == 400
    assert call(agent, "POST", "/v1/cache/delete", {"keys": ["dialplan.x.test\n"]})[0] == 400


def test_without_an_event_socket_password_nothing_is_tried(agent):
    agent["cfg"].esl_password = ""
    n = len(FakeESL.commands)
    assert call(agent, "POST", "/v1/reloadacl", {}) == (500, {"error": "ConnectionError"})
    assert len(FakeESL.commands) == n


def test_a_body_is_read_only_with_a_current_signature_header_and_small_except_for_a_greeting(agent):
    """Audit VOX-B-11: an unsigned or stale request is refused before its body is read; only a greeting may be large."""
    import http.client
    host, port = agent["url"][7:].split(":")

    def send(path, length, sig=None):
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.putrequest("POST", path)
        conn.putheader("Content-Length", str(length))
        if sig is not None:
            conn.putheader("X-PhotonVox-Signature", sig)
        conn.endheaders()          # the body is never sent: an answer proves it was not waited for
        return conn.getresponse().status

    assert send("/v1/cache/delete", 1000) == 401
    assert send("/v1/cache/delete", 1000, va.sign(SECRET, "POST", "/v1/cache/delete", b"", int(time.time()) - 400)) == 401
    assert send("/v1/cache/delete", va.MAX_SMALL + 1, va.sign(SECRET, "POST", "/v1/cache/delete", b"")) == 413
    assert send("/v1/sound", va.MAX_BODY + 1, va.sign(SECRET, "POST", "/v1/sound", b"")) == 413
    assert va.plausible(va.sign(SECRET, "GET", "/v1/status", b"")) and not va.plausible("t=1,n=zz,v1=x")


def test_connections_beyond_the_limit_are_closed(agent, monkeypatch):
    import socket
    srv = va.serve(agent["cfg"])
    srv.slots = threading.BoundedSemaphore(1)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    held = socket.create_connection(srv.server_address)          # takes the one slot and sends nothing
    time.sleep(0.2)
    extra = socket.create_connection(srv.server_address)
    extra.settimeout(5)
    assert extra.recv(10) == b""                                  # closed unanswered
    held.close()
    time.sleep(0.2)
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    assert call({"url": url}, "GET", "/v1/status")[0] == 200      # the slot is free again
    srv.shutdown()


def _installer(tmp_path):
    """agent/install.sh with ssh, scp, chown and systemctl played locally: the engine's /etc and /opt are folders under tmp_path."""
    import subprocess
    root, bin_ = tmp_path / "engine", tmp_path / "bin"
    (root / "etc" / "systemd" / "system").mkdir(parents=True)
    bin_.mkdir()
    (bin_ / "ssh").write_text(f'#!/bin/bash\ncmd="${{@: -1}}"\ncmd="${{cmd//\\/etc\\//{root}/etc/}}"\ncmd="${{cmd//\\/opt\\//{root}/opt/}}"\nexec bash -c "$cmd"\n')
    (bin_ / "scp").write_text(f'#!/bin/bash\nsrc="${{@: -2:1}}"; dst="${{@: -1}}"; cp "$src" "{root}${{dst#*:}}"\n[ ! -e "{root}/damage" ] || echo "cut sh" >> "{root}${{dst#*:}}"\n')
    (bin_ / "chown").write_text("#!/bin/bash\nexit 0\n")
    (bin_ / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (bin_ / "hostname").write_text('#!/bin/bash\n[ "$1" = -I ] && echo "10.10.0.60 fd00::1" || echo vox-staging\n')
    # vox-agent runs while the file in place is one that starts (a line "# broken" never does), and then listens where its settings say.
    running = f'! grep -q "^# broken" "{root}/opt/vox-agent/vox_agent.py"'
    (bin_ / "systemctl").write_text(f'#!/bin/bash\necho "$1" >> "{tmp_path}/systemctl"\n[ "$1" = is-active ] || exit 0\n{running} && echo active || {{ echo failed; exit 3; }}\n')
    (bin_ / "ss").write_text(f'#!/bin/bash\n{running} && echo "LISTEN 0 5 $(sed -n "s/^VOX_AGENT_BIND=//p" "{root}/etc/vox-agent.env" | tail -n 1 | grep . || echo 127.0.0.1:8780) 0.0.0.0:*"\nexit 0\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path / "home")}
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.sh")

    def run(*args, host="root@engine", script=script):
        return subprocess.run(["bash", script, host, "key", *args], env=env, capture_output=True, text=True, timeout=60)
    return root / "etc" / "vox-agent.env", run


def test_an_update_keeps_the_engines_settings_and_changes_only_what_it_is_given(tmp_path):
    """Audit VOX-B-7: re-running the installer on the live engine must not switch every operation back on (nor move its address or secret)."""
    envfile, run = _installer(tmp_path)
    live = "VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_BIND=10.10.0.21:8781\nVOX_AGENT_OPERATIONS=status,cache/delete,check\nVOX_AGENT_DOMAINS=x.test\n"
    envfile.write_text(live)
    r = run()
    assert r.returncode == 0, r.stderr
    assert envfile.read_text() == live and "is kept" in r.stdout
    assert not (tmp_path / "home" / ".config").exists()                        # no local secret needed or made for an update
    r = run("", "status,cache/delete,check,door-calls")
    assert r.returncode == 0, r.stderr
    assert envfile.read_text() == live.replace("VOX_AGENT_OPERATIONS=status,cache/delete,check\n", "") + \
        "VOX_AGENT_OPERATIONS=status,cache/delete,check,door-calls\n"
    assert run("", "status,reboot").returncode != 0                             # an unknown operation is refused before anything is touched
    assert "door-calls" in envfile.read_text()
    envfile.write_text("VOX_AGENT_BIND=1.2.3.4:1\n")
    assert run().returncode != 0                                                 # a file without a secret is not "repaired"


def test_an_update_keeps_the_version_before_and_puts_it_back(tmp_path):
    """December audit VOX-B-11: a bad file used to replace the running agent, and publishing stopped until someone repaired it by hand."""
    import shutil
    envfile, run = _installer(tmp_path)
    live = "VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_BIND=10.10.0.60:8780\nVOX_AGENT_ESL_PASSWORD=x\n"
    envfile.write_text(live)
    d, unit = tmp_path / "engine/opt/vox-agent", tmp_path / "engine/etc/systemd/system/vox-agent.service"
    mine = tmp_path / "agent"                                                    # an installer with a vox_agent.py of its own beside it
    shutil.copytree(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), mine, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    good = (mine / "vox_agent.py").read_text()

    def install(text, *args, **kw):
        (mine / "vox_agent.py").write_text(text)
        (tmp_path / "systemctl").unlink(missing_ok=True)
        r = run(*args, script=str(mine / "install.sh"), **kw)
        return r, (tmp_path / "systemctl").read_text().split() if (tmp_path / "systemctl").exists() else []

    def version(text, v):
        return text.replace(f'VERSION = "{va.VERSION}"', f'VERSION = "{v}"')
    r, _ = install(version(good, "0.0.1"))
    assert r.returncode == 0 and "active: vox-agent 0.0.1" in r.stdout, r.stdout + r.stderr
    r, _ = install(version(good, "0.0.2"))
    assert r.returncode == 0 and "active: vox-agent 0.0.2; before it: 0.0.1 (--rollback)" in r.stdout
    r, _ = install(version(good, "0.0.2"))                                        # the same again: the way back is not lost
    assert r.returncode == 0 and "before it: 0.0.1" in r.stdout
    # A file that Python cannot read, or that refuses this engine's settings, never replaces the running one.
    now = (d / "vox_agent.py").read_text()
    r, calls = install(good + "\ndef (:\n")
    assert r.returncode == 1 and "SyntaxError" in r.stderr and not calls and (d / "vox_agent.py").read_text() == now
    envfile.write_text(live + "VOX_AGENT_OPERATIONS=status,an-operation-the-new-version-dropped\n")
    r, calls = install(version(good, "0.0.5"))
    assert r.returncode == 1 and "refuses this engine's settings" in r.stderr and "restart" not in calls and (d / "vox_agent.py").read_text() == now
    assert "kkkk" not in r.stdout + r.stderr
    envfile.write_text(live)
    (tmp_path / "engine/damage").touch()                                          # the copy arrives damaged
    r, calls = install(version(good, "0.0.4"))
    assert r.returncode == 1 and "did not arrive whole" in r.stderr and "restart" not in calls and (d / "vox_agent.py").read_text() == now
    (tmp_path / "engine/damage").unlink()
    # One that starts and dies: the version before runs again, and the run fails.
    r, _ = install(version(good, "0.0.3") + "\n# broken\n")
    assert r.returncode == 1 and "0.0.3 did not come up" in r.stderr and "ran before, 0.0.2, runs again" in r.stderr
    assert (d / "vox_agent.py").read_text() == now and '"0.0.1"' in (d / "vox_agent.py.prev").read_text()
    # The settings a failed run changed go back too: the old version may refuse them (an operation only the new one knows) and stay down.
    r, _ = install(version(good, "0.0.3") + "\n# broken\n", "10.10.0.60:8799", "status,check")
    assert r.returncode == 1 and "ran before, 0.0.2, runs again" in r.stderr and envfile.read_text() == live
    dropped = live + "VOX_AGENT_OPERATIONS=status,an-operation-the-new-version-dropped\n"
    envfile.write_text(dropped)
    r, calls = install(version(good, "0.0.5"), "10.10.0.60:8799")                 # refused before the swap
    assert r.returncode == 1 and "refuses this engine's settings" in r.stderr and "restart" not in calls and envfile.read_text() == dropped
    assert not envfile.with_name("vox-agent.env.before").exists()                 # it holds the secret: no copy is left
    envfile.write_text(live)
    # --rollback goes back, and again forward; it touches no setting and takes no other argument.
    unit_now = unit.read_text()
    for want in ("0.0.1; before it: 0.0.2", "0.0.2; before it: 0.0.1"):
        r, _ = install(good, "--rollback")
        assert r.returncode == 0 and "active: vox-agent " + want in r.stdout, r.stdout + r.stderr
    assert unit.read_text() == unit_now and envfile.read_text() == live
    assert install(good, "10.10.0.60:8780", "--rollback")[0].returncode == 2
    # The wrong machine: 10.10.0.21 is not an address of the one that answers.
    r, calls = install(good, host="root@10.10.0.21")
    assert r.returncode == 1 and "vox-staging and does not have that address" in r.stderr and not calls and (d / "vox_agent.py").read_text() == now
    assert install(good, host="root@10.10.0.60")[0].returncode == 0


def test_a_first_install_writes_the_secret_bind_and_operations(tmp_path):
    envfile, run = _installer(tmp_path)
    r = run("10.10.0.60:8780", "status,check")
    assert r.returncode == 0, r.stderr
    lines = envfile.read_text().splitlines()
    secret = (tmp_path / "home" / ".config" / "photonvox" / "agent-engine.secret").read_text().strip()
    assert lines == [f"VOX_AGENT_SECRET={secret}", "VOX_AGENT_BIND=10.10.0.60:8780", "VOX_AGENT_OPERATIONS=status,check"]
    assert (envfile.parent.parent / "opt" / "vox-agent" / "vox_agent.py").exists()


def test_a_first_install_with_the_gateway_writes_its_secret_and_operations(tmp_path):
    """A1-PLAN §12.4: on staging, agent/install.sh gains the two lines. The gateway's secret is made on the runner (0600) and never printed."""
    envfile, run = _installer(tmp_path)
    r = run("10.10.0.60:8780", "status,check,live", "--gateway")
    assert r.returncode == 0, r.stderr
    folder = tmp_path / "home" / ".config" / "photonvox"
    secret, gw = (folder / "agent-engine.secret").read_text().strip(), (folder / "agent-gateway-engine.secret").read_text().strip()
    assert len(gw) == 64 and gw != secret and (folder / "agent-gateway-engine.secret").stat().st_mode & 0o777 == 0o600
    lines = envfile.read_text().splitlines()
    assert lines == [f"VOX_AGENT_SECRET={secret}", "VOX_AGENT_BIND=10.10.0.60:8780", "VOX_AGENT_OPERATIONS=status,check,live",
                     f"VOX_AGENT_GATEWAY_SECRET={gw}", "VOX_AGENT_GATEWAY_OPERATIONS=live"]
    assert secret not in r.stdout + r.stderr and gw not in r.stdout + r.stderr and "live only" in r.stdout
    cfg = va.Config({**dict(x.split("=", 1) for x in lines), "VOX_AGENT_ESL_PASSWORD": "pw"})      # the agent starts with that file
    assert cfg.gateway_secret == gw and cfg.gateway_operations == {("POST", "/v1/live")}


def test_an_update_adds_the_gateway_once_keeps_it_and_takes_it_away(tmp_path):
    envfile, run = _installer(tmp_path)
    live = "VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_BIND=10.10.0.21:8781\nVOX_AGENT_OPERATIONS=status,cache/delete,check,live\nVOX_AGENT_DOMAINS=x.test\n"
    envfile.write_text(live)
    r = run("--gateway")
    assert r.returncode == 0, r.stderr
    gw_file = tmp_path / "home" / ".config" / "photonvox" / "agent-gateway-engine.secret"
    gw = gw_file.read_text().strip()
    with_gateway = live + f"VOX_AGENT_GATEWAY_SECRET={gw}\nVOX_AGENT_GATEWAY_OPERATIONS=live\n"
    assert envfile.read_text() == with_gateway and gw not in r.stdout + r.stderr
    assert not (tmp_path / "home" / ".config" / "photonvox" / "agent-engine.secret").exists()     # an update needs no main secret here
    assert run("--gateway").returncode == 0 and envfile.read_text() == with_gateway                 # a rerun repeats nothing, same secret
    envfile.write_text(live + "VOX_AGENT_GATEWAY_SECRET=" + "o" * 64 + "\nVOX_AGENT_GATEWAY_OPERATIONS=live\n")
    assert run("--gateway").returncode == 0 and envfile.read_text() == with_gateway                 # the runner's copy is the one set
    r = run("", "status,check,live")                                                                 # an update without the flag keeps them
    assert r.returncode == 0, r.stderr
    kept = envfile.read_text()
    assert f"VOX_AGENT_GATEWAY_SECRET={gw}\n" in kept and "VOX_AGENT_GATEWAY_OPERATIONS=live\n" in kept
    assert "VOX_AGENT_OPERATIONS=status,check,live\n" in kept and gw not in r.stdout + r.stderr
    r = run("--gateway-off")
    assert r.returncode == 0, r.stderr
    assert "GATEWAY" not in envfile.read_text() and envfile.read_text() == kept.replace(
        f"VOX_AGENT_GATEWAY_SECRET={gw}\nVOX_AGENT_GATEWAY_OPERATIONS=live\n", "")
    assert gw_file.read_text().strip() == gw                                                         # the local copy is kept


@pytest.mark.parametrize("held", ["", "short", "\n", "g" * 31, "g" * 40 + " " + "g" * 23, "g" * 32 + "\n" + "g" * 32, "k" * 64, "m" * 64])
def test_the_installer_refuses_a_gateway_secret_the_agent_would_refuse_before_anything_is_touched(tmp_path, held):
    """The runner's file is checked before any ssh with the agent's own Config (empty, short, not one line of letters and digits), and on the
    engine against VOX_AGENT_SECRET (`k` * 64 here). `m` * 64 is the runner's own copy of the main secret. A restart with a secret the agent
    refuses would leave the engine without an agent until someone fixed the file by hand; an empty one would turn the gateway off."""
    envfile, run = _installer(tmp_path)
    engine = "VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_OPERATIONS=status,check,live\n"
    envfile.write_text(engine)
    folder = tmp_path / "home" / ".config" / "photonvox"
    folder.mkdir(parents=True)
    (folder / "agent-engine.secret").write_text("m" * 64 + "\n")
    (folder / "agent-gateway-engine.secret").write_text(held)
    r = run("--gateway", "", "status,check,live,door-calls")
    assert r.returncode != 0 and "agent-gateway-engine.secret" in r.stderr, r.stdout + r.stderr
    assert envfile.read_text() == engine and not (tmp_path / "engine" / "opt").exists()          # nothing written (not even the list)
    assert "secret set" not in r.stdout and not any(part in r.stdout + r.stderr for part in held.split() if len(part) >= 32)   # never printed
    assert (folder / "agent-gateway-engine.secret").read_text() == held                         # the runner's file is never replaced


def test_the_installer_says_when_the_engine_does_not_allow_live(tmp_path):
    """The gateway may call only what both lists allow (VOX_AGENT_OPERATIONS and VOX_AGENT_GATEWAY_OPERATIONS): without `live` on the engine
    it is refused everything, and the installer says so instead of "it may read live only"."""
    envfile, run = _installer(tmp_path)
    envfile.write_text("VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_OPERATIONS=status,check\n")
    r = run("--gateway")
    assert r.returncode == 0, r.stderr
    assert "live only" not in r.stdout and "leaves out live" in r.stderr and "VOX_AGENT_GATEWAY_OPERATIONS=live" in envfile.read_text()
    r = run("--gateway", "", "status,check,live")                                  # the operations given on the same run count
    assert r.returncode == 0 and "live only" in r.stdout and "leaves out live" not in r.stderr, r.stdout + r.stderr
    envfile.write_text("VOX_AGENT_SECRET=" + "k" * 64 + "\nVOX_AGENT_OPERATIONS=live,status\nVOX_AGENT_OPERATIONS= status , check\n")
    r = run("--gateway")                                                           # the last line counts, as it does for systemd
    assert r.returncode == 0 and "leaves out live" in r.stderr, r.stdout + r.stderr
    envfile.write_text("VOX_AGENT_SECRET=" + "k" * 64 + "\n")                    # no list: every operation
    r = run("--gateway")
    assert r.returncode == 0 and "live only" in r.stdout and "leaves out live" not in r.stderr, r.stdout + r.stderr


def test_the_installers_gateway_options_are_checked_before_anything_is_touched(tmp_path):
    envfile, run = _installer(tmp_path)
    envfile.write_text("VOX_AGENT_SECRET=" + "k" * 64 + "\n")
    for args in (("--gateway", "--gateway-off"), ("--gatway",), ("--gateway", "", "status,reboot"), ("--gateway-off", "nonsense")):
        r = run(*args)
        assert r.returncode != 0, args
    assert envfile.read_text() == "VOX_AGENT_SECRET=" + "k" * 64 + "\n"
    assert not (tmp_path / "home" / ".config").exists()
    assert not (tmp_path / "engine" / "opt").exists()


# ---- the last few branches (every line of the agent is covered: docs/DEV.md, "Testing rules") ----

def test_a_session_with_no_time_left_fails_before_connecting():
    cfg = va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw", "VOX_AGENT_ESL": "127.0.0.1:9"})
    with pytest.raises(TimeoutError, match="no answer within"):
        with va.esl_session(cfg, within=-1):
            pass


def test_unreadable_answers_in_live_are_left_out():
    replies = {"sofia status": "  internal  profile  sip:mod_sofia@10.10.0.60:5060  RUNNING (0)\n",
               "sofia xmlstatus profile internal reg": "<profile><registrations", "show channels as json": "not json",
               "valet_info park@x.test": "", "sofia xmlstatus gateway": "<gateways><gateway><name>g</name><pingtime>x</pingtime></gateway></gateways>"}
    r = va._live(lambda cmd: replies[cmd], "x.test")
    assert r["registrations"] == [] and r["channels"] == [] and r["parked"] == [] and r["gateways"][0]["pingtime"] is None
    assert va._num(int, "seven") is None and va._num(str, None) == ""


def test_a_request_the_server_cannot_hand_to_a_thread_gives_its_slot_back(monkeypatch):
    srv = va.Server(("127.0.0.1", 0), va.make_handler(va.Config({"VOX_AGENT_SECRET": SECRET, "VOX_AGENT_ESL_PASSWORD": "pw"}), va.Replay()))
    try:
        def boom(self, request, client_address):
            raise RuntimeError("no thread")
        monkeypatch.setattr(va.ThreadingHTTPServer, "process_request", boom)
        before = srv.slots._value
        with pytest.raises(RuntimeError, match="no thread"):
            srv.process_request(None, ("127.0.0.1", 1))
        assert srv.slots._value == before
    finally:
        srv.server_close()
