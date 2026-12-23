#!/usr/bin/env python3
"""vox-agent: PhotonVox's agent on a FusionPBX engine (ARCHITECTURE §5). Fixed operations only, each request signed; the event socket never
leaves the host. Python 3 standard library only (Debian 12's), run by systemd as www-data, the user that owns FusionPBX's cache and logs.

Operations (JSON over HTTP, on the management network only):
    GET  /v1/status          FreeSWITCH's version and uptime, its SIP profiles and gateways, the registration and call counts, FusionPBX's
                             version (`fusionpbx`, from its code: which new-domain contract applies), and this agent's own settings as far
                             as a monitor needs them: the operations it allows, and whether its domains are limited (never which)
    POST /v1/cache/delete    {"keys": [file names under the cache directory]}
    POST /v1/rescan          {"profiles": [...], "kill": [gateway uuids]}: stop removed gateways, rescan the profiles
    POST /v1/reloadacl       {}
    POST /v1/backup          {"label"}: a full dump of FusionPBX's database (pg_dump, custom format) into this agent's backups folder, before
                             PhotonVox adds a domain: {"file", "bytes", "sha256", "seconds", "tables"}; the newest VOX_AGENT_BACKUPS_KEEP kept
    POST /v1/domain/add      {"domain_name"}: a domain PhotonVox has just added to the database (docs/DEPLOY.md, "Adding a domain"): from now
                             on one this engine lets PhotonVox manage (beside VOX_AGENT_DOMAINS), its recordings folders made as FusionPBX's
                             --defaults makes them (<recordings>/<domain> and its archive, mode 0750), its dial plan cache entries cleared
    POST /v1/domain/remove   {"domain_name"}: the undo of domain/add (never a domain the operator listed in VOX_AGENT_DOMAINS)
    POST /v1/sound           {"domain_name", "name": "photonvox-<hash>.wav", "data": base64 WAV}: a spoken greeting into the domain's recordings
    POST /v1/door-calls      {"domain_name", "extension", "since": unix seconds}: what a door station's calls logged since then (read only):
                             {"calls": [{"call", "started", "answered", "callee"}]} (PhotonEntry's door-calls, through PhotonVox)
    POST /v1/live            {"domain_name"}: right now, read only: the domain's registrations (extension, the phone's name for itself, seconds
                             until it must register again, whether it answers FreeSWITCH's pings; never its address), its calls' channels
                             (each with its SIP profile, and whether its presence is the domain's), every gateway's health (PhotonVox's dashboard and monitor), and its parked
                             calls, `parked: [{"slot", "lot_key", "since", "number"?, "name"?}]` from the domain's valet lot (vox-gateway's park and
                             presence, A1-PLAN §12.4)
    POST /v1/check           {"kind": "inbound"|"route", "number", "domain_name", "domain_uuid", "token"}: one synthetic call of the
                             post-publish check; answers {"found": "reached 301" | "<route> <gateways> <number sent>" | "blocked <category>" | null}

Every request carries `X-PhotonVox-Signature: t=<unix seconds>,n=<random hex nonce>,v1=<hex HMAC-SHA256(secret,
"<t>.<n>.<METHOD>.<path>.<body>")>`. A signature older or newer than five minutes, or whose nonce was seen before, is refused. Nothing the caller sends reaches a shell: values are checked against fixed patterns and
passed to FreeSWITCH or to programs as arguments.

Two clients may sign. PhotonVox's API signs with VOX_AGENT_SECRET and may call every operation this engine allows. vox-gateway, on the same
engine, may hold its own secret, VOX_AGENT_GATEWAY_SECRET, which reaches only `live` (A1-PLAN D19): any other operation signed with it is
refused as if it did not exist. The main secret is tried first, then the gateway's.

Configuration (environment, from /etc/vox-agent.env): VOX_AGENT_SECRET (required, 32+ characters), VOX_AGENT_BIND (default 127.0.0.1:8780),
and optionally VOX_AGENT_ESL (host:port), VOX_AGENT_ESL_PASSWORD (default: read from FreeSWITCH's event_socket.conf.xml; when neither gives
one, every operation that needs the event socket fails rather than trying FreeSWITCH's well-known default), VOX_AGENT_CACHE, VOX_AGENT_LOG,
VOX_AGENT_FUSIONPBX, VOX_AGENT_OPERATIONS: the operations this engine allows, comma-separated (default all but OPT_IN, below), and
VOX_AGENT_DOMAINS: the domains PhotonVox manages here, comma-separated (default any); `check`, `sound`, `live` and `door-calls` refuse any
other, except those `domain/add` has added since (kept in VOX_AGENT_STATE/domains). An engine PhotonVox only adopted (decision 32) allows
"status,cache/delete,check": it never rescans profiles, reloads the ACL or takes a greeting; anything else is refused as if it did not exist.
**`backup`, `domain/add` and `domain/remove` are never allowed by default** (OPT_IN): an engine allows PhotonVox to add domains only when its
VOX_AGENT_OPERATIONS names them (the per-instance switch, off by default). For them: VOX_AGENT_STATE (default /var/lib/vox-agent, the
unit's StateDirectory), VOX_AGENT_FUSIONPBX_CONF (default /etc/fusionpbx/config.conf: FusionPBX's own database login, which `backup` uses
and never returns), VOX_AGENT_PG_DUMP and VOX_AGENT_PG_RESTORE (default /usr/bin/pg_dump, /usr/bin/pg_restore), VOX_AGENT_BACKUPS_KEEP
(default 10). FusionPBX's `upgrade.php --defaults` is no longer an operation (0.4.0): it changes every domain on the engine.
For vox-gateway (A1): VOX_AGENT_GATEWAY_SECRET (optional, 32+ characters, not the main secret) and VOX_AGENT_GATEWAY_OPERATIONS (default
and only allowed value: `live`; anything else refuses to start).
The gateway's operations are also limited by VOX_AGENT_OPERATIONS and its requests by VOX_AGENT_DOMAINS, as the API's are.

Whatever the caller asks, a synthetic call is never placed to an emergency or service number (911, 933, 988, N11, with or without a leading
1 or an outside-line digit): the operator's rule, kept here too so a mistake in the caller cannot place one (audit VOX-B-3).
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import socket
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

VERSION = "0.7.0"                 # raised with every change, in merge order; agent/CHANGES says what each one changed
SKEW_S = 300
MAX_BODY = 8 * 1024 * 1024        # a greeting's audio (POST /v1/sound only)
MAX_SMALL = 256 * 1024            # every other operation: a few hundred bytes, a cache delete's 500 keys at most
MAX_CONNECTIONS = 16              # requests served at once; more are dropped (each may hold a thread and its body)
MAX_SOUND = 6 * 1024 * 1024
SAFE = re.compile(r"^[A-Za-z0-9@.+_:-]{1,200}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PROFILE = re.compile(r"^[a-z0-9_-]{1,40}$")
NUMBER = re.compile(r"^\+?[0-9*#]{1,20}$")
DOMAIN = re.compile(r"^(?=.{1,200}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")   # dotted labels; never ".."
TOKEN = re.compile(r"^[0-9a-f]{16,64}$")
SOUND = re.compile(r"^photonvox-[0-9a-f]{32}\.wav$")
# The digits of a number no synthetic call may go to: 911, 933 (emergency), 988 (crisis line), N11 service codes, each also after a 1 or an
# outside-line digit (9911, 1911, 8933...). The same list as engine/live/test_calls.sh.
NEVER_DIALED = re.compile(r"1?[0-9]?(?:911|933|988|[2-8]11)")
GATEWAY_OPERATIONS = frozenset({"live"})        # all that vox-gateway's own secret may ever call (A1-PLAN D19); read only
OPT_IN = frozenset({"backup", "domain/add", "domain/remove"})   # never allowed unless VOX_AGENT_OPERATIONS names them (adding domains, 0.4.0)
LABEL = re.compile(r"^[a-z0-9][a-z0-9.-]{0,79}$")
BACKUP = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[a-z0-9][a-z0-9.-]{0,79}\.dump$")
SOFTWARE = re.compile(r"return '([0-9]+\.[0-9]+\.[0-9]+)'")
FOUND = re.compile(r"PhotonVox-synthetic token=(\w+) (?:reached=([^\s)]+)|route=([^\s)]+) gateways=([^\s)]+) dial=([^\s)]*))"
                   r"|PhotonVox blocked (\w+) .* token=(\w+)")


class Refused(Exception):
    """A request the agent will not act on (bad input): 400, with the reason."""


# ---- configuration ----

class Config:
    def __init__(self, env: Optional[Dict[str, str]] = None) -> None:
        e = os.environ if env is None else env
        self.secret = e.get("VOX_AGENT_SECRET", "")
        if len(self.secret) < 32:
            raise SystemExit("VOX_AGENT_SECRET must be set (32 characters or more)")
        host, _, port = e.get("VOX_AGENT_BIND", "127.0.0.1:8780").rpartition(":")
        self.bind = (host, int(port))
        esl_host, _, esl_port = e.get("VOX_AGENT_ESL", "127.0.0.1:8021").rpartition(":")
        self.esl = (esl_host, int(esl_port))
        self.esl_password = e.get("VOX_AGENT_ESL_PASSWORD") or esl_password(e.get("VOX_AGENT_ESL_CONF", "/etc/freeswitch/autoload_configs/event_socket.conf.xml"))
        self.cache = e.get("VOX_AGENT_CACHE", "/var/cache/fusionpbx")
        self.log = e.get("VOX_AGENT_LOG", "/var/log/freeswitch/freeswitch.log")
        self.fusionpbx = e.get("VOX_AGENT_FUSIONPBX", "/var/www/fusionpbx")
        self.recordings = e.get("VOX_AGENT_RECORDINGS", "/var/lib/freeswitch/recordings")
        self.fusionpbx_conf = e.get("VOX_AGENT_FUSIONPBX_CONF", "/etc/fusionpbx/config.conf")
        self.pg_dump = e.get("VOX_AGENT_PG_DUMP", "/usr/bin/pg_dump")
        self.pg_restore = e.get("VOX_AGENT_PG_RESTORE", "/usr/bin/pg_restore")
        self.state = e.get("VOX_AGENT_STATE", "/var/lib/vox-agent")
        keep = e.get("VOX_AGENT_BACKUPS_KEEP", "10")
        if not keep.isdigit() or not 1 <= int(keep) <= 100:
            raise SystemExit("VOX_AGENT_BACKUPS_KEEP must be a whole number from 1 to 100")
        self.backups_keep = int(keep)
        self.domains = frozenset(d.strip() for d in e.get("VOX_AGENT_DOMAINS", "").split(",") if d.strip())
        bad = [d for d in self.domains if not DOMAIN.fullmatch(d)]
        if bad:
            raise SystemExit(f"VOX_AGENT_DOMAINS: not a domain name: {', '.join(sorted(bad))}")
        names = {path[len("/v1/"):]: key for key in ROUTES for _m, path in [key]}
        wanted = [w.strip() for w in e.get("VOX_AGENT_OPERATIONS", ",".join(n for n in names if n not in OPT_IN)).split(",") if w.strip()]
        unknown = [w for w in wanted if w not in names]
        if unknown or not wanted:
            raise SystemExit(f"VOX_AGENT_OPERATIONS: unknown operation {', '.join(unknown) or '(none listed)'}; known: {', '.join(sorted(names))}")
        self.operations = frozenset(names[w] for w in wanted)
        # A second, optional client: vox-gateway on this engine (docs/A1-PLAN.md D19, §12.4), with its own secret, which may call only the
        # operations in GATEWAY_OPERATIONS (`live`: presence and park slots), and only those this engine allows at all.
        self.gateway_secret = e.get("VOX_AGENT_GATEWAY_SECRET", "")
        if self.gateway_secret and len(self.gateway_secret) < 32:
            raise SystemExit("VOX_AGENT_GATEWAY_SECRET must be 32 characters or more when it is set")
        if self.gateway_secret and hmac.compare_digest(self.gateway_secret.encode(), self.secret.encode()):
            raise SystemExit("VOX_AGENT_GATEWAY_SECRET must differ from VOX_AGENT_SECRET")
        gateway = {w.strip() for w in e.get("VOX_AGENT_GATEWAY_OPERATIONS", ",".join(GATEWAY_OPERATIONS)).split(",") if w.strip()}
        if not gateway or not gateway <= GATEWAY_OPERATIONS:
            raise SystemExit(f"VOX_AGENT_GATEWAY_OPERATIONS: only {', '.join(sorted(GATEWAY_OPERATIONS))} may be given to vox-gateway")
        self.gateway_operations = frozenset(names[w] for w in gateway)


def esl_password(path: str) -> str:
    """The event socket's password from FreeSWITCH's configuration, or "" when it cannot be read: then nothing is tried (never the
    well-known default, audit VOX-B-11) and every operation that needs the event socket fails."""
    try:
        for p in ET.parse(path).getroot().iter("param"):
            if p.get("name") == "password":
                return p.get("value", "")
    except (OSError, ET.ParseError):
        pass
    return ""


# ---- FreeSWITCH's event socket (inbound mode, localhost) ----

ESL_WAIT_S = 30.0       # the wait for each of FreeSWITCH's answers in publishing's operations (rescan, reloadacl, check)
READ_WITHIN_S = 7.0     # `status` and `live`, whole: under PhotonVox's monitor's 10 s read (api/app/engine/agent.py MONITOR_TIMEOUT_S, 5 s of it
                        # to connect), so a hung engine answers 500 TimeoutError, the engine's own failure, and never silence (STEP5-PLAN WP3)


@contextlib.contextmanager
def esl_session(cfg: Config, timeout: float = ESL_WAIT_S, within: Optional[float] = None) -> Iterator[Callable[[str], str]]:
    """One authenticated event socket connection, as a function that runs one `api` command on it and returns its body. FreeSWITCH answers
    each command in turn, so an operation that needs many (`live`, one per parked call) opens one connection, not one each. `timeout` bounds
    each wait for FreeSWITCH; `within`, when given, the whole session from its connect on: each wait is cut to what is left of it, and once
    nothing is left the next one fails at once. Either way a FreeSWITCH that does not answer is a TimeoutError."""
    if not cfg.esl_password:
        raise ConnectionError("no event socket password configured")
    end = None if within is None else time.monotonic() + within

    def wait() -> float:
        if end is None:
            return timeout
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"event socket: no answer within {within:g} s")
        return min(timeout, left)

    with socket.create_connection(cfg.esl, timeout=wait()) as s:
        f = s.makefile("rb")

        def read() -> Tuple[Dict[str, str], bytes]:
            headers: Dict[str, str] = {}
            while True:
                s.settimeout(wait())
                line = f.readline()
                if not line:
                    raise ConnectionError("event socket closed")
                line = line.decode("utf-8", "replace").rstrip("\n")
                if not line:
                    if headers:
                        break
                    continue
                k, _, v = line.partition(":")
                headers[k.strip()] = v.strip()
            if "Content-Length" not in headers:
                return headers, b""
            s.settimeout(wait())
            return headers, f.read(int(headers["Content-Length"]))

        read()                                           # auth/request
        s.sendall(f"auth {cfg.esl_password}\n\n".encode())
        h, _ = read()
        if not h.get("Reply-Text", "").startswith("+OK"):
            raise ConnectionError("event socket refused the password")

        def api(command: str) -> str:
            s.sendall(f"api {command}\n\n".encode())
            h, body = read()
            if h.get("Content-Type") != "api/response":   # e.g. text/disconnect-notice as FreeSWITCH stops: never taken for an answer
                raise ConnectionError("event socket: not an api reply")
            return body.decode("utf-8", "replace")

        yield api


def esl_api(cfg: Config, command: str, timeout: float = ESL_WAIT_S) -> str:
    """Run one `api` command on a connection of its own and return its body."""
    with esl_session(cfg, timeout) as api:
        return api(command)


# ---- the operations ----

def _list(body: Dict[str, Any], key: str, pattern: re.Pattern, limit: int = 500) -> List[str]:
    values = body.get(key, [])
    if not isinstance(values, list) or len(values) > limit or not all(isinstance(v, str) and pattern.fullmatch(v) for v in values):
        raise Refused(f"{key}: a list of up to {limit} values matching {pattern.pattern}")
    return values


def _str(body: Dict[str, Any], key: str, pattern: re.Pattern) -> str:
    v = body.get(key)
    if not isinstance(v, str) or not pattern.fullmatch(v):      # fullmatch: `$` alone lets a trailing newline through (VOX-B-17)
        raise Refused(f"{key}: must match {pattern.pattern}")
    return v


_domains_lock = threading.Lock()


def _added(cfg: Config) -> frozenset:
    """The domains `domain/add` has added on this engine (VOX_AGENT_STATE/domains, one per line; none when there is no such file)."""
    try:
        with open(os.path.join(cfg.state, "domains")) as f:
            return frozenset(x.strip() for x in f if DOMAIN.fullmatch(x.strip()))
    except FileNotFoundError:
        return frozenset()


def _domain(cfg: Config, body: Dict[str, Any]) -> str:
    """The request's domain, which must be one this engine lets PhotonVox manage: VOX_AGENT_DOMAINS and those `domain/add` added since (any
    domain when VOX_AGENT_DOMAINS is empty)."""
    domain = _str(body, "domain_name", DOMAIN)
    if cfg.domains and domain not in cfg.domains and domain not in _added(cfg):
        raise Refused("domain_name: not a domain PhotonVox manages on this engine")
    return domain


def status(cfg: Config, _body: Dict[str, Any]) -> Dict[str, Any]:
    """The engine as a whole, read only, over one event socket connection: FreeSWITCH's version and uptime, each SIP profile's state,
    each gateway's state and whether its carrier answers (0.7.0, `_reaches`), the engine-wide registration and call counts (`calls`: `show calls count`, the engine's load), and what this
    agent allows: `operations` (the names PhotonVox's API may call here) and `domains_limited` (whether VOX_AGENT_DOMAINS is set; never
    the list). Names only, never an address: a profile's or a gateway's address in FreeSWITCH's listing is not read. The whole read takes
    READ_WITHIN_S at most: a FreeSWITCH that stops answering is a 500 TimeoutError within the monitor's own wait."""
    with esl_session(cfg, within=READ_WITHIN_S) as api:
        version = api("version").strip()
        uptime = api("uptime s").strip()
        profiles, gateways = [], []
        for line in api("sofia status").splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1] == "profile":
                profiles.append({"name": parts[0], "state": parts[-2]})
        for line in api("sofia status gateway").splitlines():
            parts = line.split()
            if len(parts) >= 3 and "::" in parts[0] and parts[0] != "Profile::Gateway-Name":
                profile, _, gw = parts[0].partition("::")
                gateways.append({"profile": profile, "gateway": gw, "state": parts[2]})
        reaches = _reaches(_gateways_xml(api))
        probes = {probe_id(g["gateway"]) for g in gateways}
        gateways = [{**g, **reaches.get(g["gateway"], NOT_READ)} for g in gateways if g["gateway"] not in probes]
        regs = _count(api("show registrations count"))
        calls = _count(api("show calls count"))
    return {"agent": VERSION, "freeswitch": version, "fusionpbx": fusionpbx_version(cfg), "uptime_s": int(uptime) if uptime.isdigit() else None,
            "profiles": profiles, "gateways": gateways, "registrations": regs, "calls": calls,
            "operations": sorted(path[len("/v1/"):] for _method, path in cfg.operations), "domains_limited": bool(cfg.domains)}


def fusionpbx_version(cfg: Config) -> Optional[str]:
    """FusionPBX's version as its code says it (core/software/resources/classes/software.php), or None when that cannot be read."""
    try:
        with open(os.path.join(cfg.fusionpbx, "core/software/resources/classes/software.php")) as f:
            m = SOFTWARE.search(f.read())
    except OSError:
        return None
    return m.group(1) if m else None


def _count(text: str) -> Optional[int]:
    """FreeSWITCH's `show ... count` ("7 total."), or None when it says something else."""
    words = text.strip().split()
    return int(words[0]) if words and words[0].isdigit() else None


def cache_delete(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    deleted = 0
    for k in _list(body, "keys", SAFE):
        try:
            os.remove(os.path.join(cfg.cache, k))
            deleted += 1
        except FileNotFoundError:
            pass
    return {"deleted": deleted}


def rescan(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    profiles, kill = _list(body, "profiles", PROFILE, 10), _list(body, "kill", UUID, 100)
    for p in profiles:
        for g in kill:
            esl_api(cfg, f"sofia profile {p} killgw {g}")
        esl_api(cfg, f"sofia profile {p} rescan")
    return {"profiles": profiles, "killed": len(kill)}


def reloadacl(cfg: Config, _body: Dict[str, Any]) -> Dict[str, Any]:
    return {"result": esl_api(cfg, "reloadacl").strip()}


def fusionpbx_login(path: str) -> Dict[str, str]:
    """FusionPBX's own database login from its config.conf (`database.0.host = ...`): host, port, name, username, password."""
    out: Dict[str, str] = {}
    with open(path) as f:
        for line in f:
            key, sep, value = line.partition("=")
            if sep and key.strip().startswith("database.0."):
                out[key.strip()[len("database.0."):]] = value.strip()
    if not all(out.get(k) for k in ("host", "name", "username", "password")):
        raise RuntimeError("FusionPBX's config.conf has no complete database.0 login")
    return out


def backup(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """A full dump of FusionPBX's database, made with FusionPBX's own login (never returned or logged; given to pg_dump in its environment,
    never on a command line), written whole or not at all, mode 600, and read back (`pg_restore --list`: the tables with data). The newest
    VOX_AGENT_BACKUPS_KEEP of this agent's dumps are kept; nothing else in the folder is touched."""
    label = body.get("label", "photonvox")
    if not isinstance(label, str) or not LABEL.fullmatch(label):
        raise Refused(f"label: must match {LABEL.pattern}")
    login = fusionpbx_login(cfg.fusionpbx_conf)
    folder = os.path.join(cfg.state, "backups")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{label}.dump"
    path = os.path.join(folder, name)
    tmp = path + ".part"
    env = {"PATH": "/usr/bin:/bin", "PGPASSWORD": login["password"], "PGCONNECT_TIMEOUT": "10"}
    started = time.monotonic()
    try:
        r = subprocess.run([cfg.pg_dump, "-Fc", "-h", login["host"], "-p", login.get("port") or "5432", "-U", login["username"], "-d", login["name"],
                            "-f", tmp], env=env, capture_output=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"pg_dump exited {r.returncode}")
        os.chmod(tmp, 0o600)
        listing = subprocess.run([cfg.pg_restore, "--list", tmp], capture_output=True, text=True, timeout=120)
        tables = sum(1 for line in listing.stdout.splitlines() if " TABLE DATA " in line)
        if listing.returncode != 0 or not tables:
            raise RuntimeError("the dump does not read back")
        digest = hashlib.sha256()
        with open(tmp, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)
    seconds = round(time.monotonic() - started, 2)
    for old in sorted(n for n in os.listdir(folder) if BACKUP.fullmatch(n))[:-cfg.backups_keep]:
        os.remove(os.path.join(folder, old))
    return {"file": name, "bytes": os.path.getsize(path), "sha256": digest.hexdigest(), "seconds": seconds, "tables": tables}


def _write_added(cfg: Config, domains: frozenset) -> None:
    os.makedirs(cfg.state, mode=0o700, exist_ok=True)
    path = os.path.join(cfg.state, "domains")
    with open(path + ".part", "w") as f:
        f.write("".join(d + "\n" for d in sorted(domains)))
    os.replace(path + ".part", path)


def _domain_cache(cfg: Config, domain: str) -> int:
    """A domain's dial plan cache entries (its own context and its conference-transfer one), deleted."""
    return cache_delete(cfg, {"keys": [f"dialplan.{domain}", f"dialplan.conf-xfer@{domain}"]})["deleted"]


def _folders(cfg: Config, domain: str) -> List[str]:
    """The domain's folders FusionPBX's --defaults makes (its recordings app): <recordings>/<domain> and <recordings>/<domain>/archive."""
    top = os.path.join(cfg.recordings, domain)
    return [top, os.path.join(top, "archive")]


def domain_add(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """PhotonVox has written a new domain to the database (its rows only, docs/DEPLOY.md "Adding a domain"): this engine now lets PhotonVox
    manage it (its checks, readings and greetings), its recordings folders are made as FusionPBX makes them, and its dial plan cache is
    cleared. Again for the same domain: the same answer."""
    domain = _str(body, "domain_name", DOMAIN)
    with _domains_lock:
        added = _added(cfg)
        new = domain not in cfg.domains and domain not in added
        if new:
            _write_added(cfg, added | {domain})
    made = 0
    for folder in _folders(cfg, domain):
        if not os.path.isdir(folder):
            os.mkdir(folder, 0o750)
            os.chmod(folder, 0o750)                 # as FusionPBX makes them, whatever the umask
            made += 1
    return {"domain": domain, "added": new, "folders": made, "cleared": _domain_cache(cfg, domain)}


def domain_remove(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """The undo of domain/add: never a domain the operator listed in VOX_AGENT_DOMAINS."""
    domain = _str(body, "domain_name", DOMAIN)
    if domain in cfg.domains:
        raise Refused("domain_name: listed in VOX_AGENT_DOMAINS by the operator; not removed")
    with _domains_lock:
        added = _added(cfg)
        if domain in added:
            _write_added(cfg, added - {domain})
    for folder in reversed(_folders(cfg, domain)):    # only while empty: a recording made meanwhile is never deleted
        with contextlib.suppress(OSError):
            os.rmdir(folder)
    return {"domain": domain, "removed": domain in added, "cleared": _domain_cache(cfg, domain)}


def sound(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """A greeting spoken at publish (PhotonVox's text-to-speech), written whole or not at all into the domain's recordings."""
    domain, name = _domain(cfg, body), _str(body, "name", SOUND)
    data = body.get("data")
    try:
        audio = base64.b64decode(data, validate=True) if isinstance(data, str) else b""
    except ValueError:
        audio = b""
    if not (0 < len(audio) <= MAX_SOUND) or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise Refused("data: a base64 WAV file of up to 6 MB")
    folder = os.path.join(cfg.recordings, domain)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(audio)
    os.replace(tmp, path)
    return {"written": name, "bytes": len(audio)}


def parse(log: str, token: str) -> Optional[str]:
    for m in FOUND.finditer(log):
        if m.group(1) == token:
            return f"reached {m.group(2)}" if m.group(2) else f"{m.group(3)} {m.group(4)} {m.group(5)}"
        if m.group(7) == token:
            return f"blocked {m.group(6)}"
    return None


DOOR_LINE = re.compile(r"\[NOTICE\] \S+ PhotonVox-door domain=(\S+) door=([0-9]+) call=([0-9a-f-]{36}) (?:started=([0-9]+)|answered=([0-9]+) callee=(\S*))")
EXTENSION = re.compile(r"^[1-8][0-9]{1,4}$")


def door_calls(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """The door station's calls since `since`, from the lines its dial plan logs (FreeSWITCH's log; the newest 32 MB, minutes on a busy
    engine; only NOTICE lines, not FreeSWITCH's echo of the dial plan): when each started, and when it was answered and by whom (the
    extension it was bridged to, or the number sent out). Read only."""
    domain, ext = _domain(cfg, body), _str(body, "extension", EXTENSION)
    since = body.get("since")
    if not isinstance(since, int) or isinstance(since, bool) or since < 0:
        raise Refused("since: unix seconds")
    calls: Dict[str, Dict[str, Any]] = {}
    for m in DOOR_LINE.finditer(_tail(cfg.log, 32 * 1024 * 1024)):
        if m.group(1) != domain or m.group(2) != ext:
            continue
        c = calls.setdefault(m.group(3), {"call": m.group(3), "started": None, "answered": None, "callee": None})
        if m.group(4):
            c["started"] = int(m.group(4))
        elif c["answered"] is None:
            c["answered"], c["callee"] = int(m.group(5)), m.group(6) or None
    return {"calls": [c for c in calls.values() if max(c["started"] or 0, c["answered"] or 0) >= since]}


EXPSECS = re.compile(r"expsecs\((\d+)\)")
# FreeSWITCH's ping-status for a registration, as `ping` (three-way): what its OPTIONS pings found. "Reachable" is also what a registration
# reads where the profile does not ping at all, so only PhotonVox, which knows which profiles ping, can tell what it means.
PING = {"Reachable": "reachable", "Unreachable": "unreachable"}
GATEWAY_FIELDS = {"state": str, "status": str, "pingtime": float, "calls-in": int, "calls-out": int, "failed-calls-in": int, "failed-calls-out": int,
                  "uptime-usec": int}


# What `_reaches` would say of a gateway the second listing left out: nothing is known, which is never "up".
NOT_READ = {"registers": None, "pings": None, "checked_by": None, "reach": "not_checked"}
# States of a gateway that registers, in which no call goes out through it (PhotonVox's monitor has had the first three since Step 5).
GATEWAY_DOWN = frozenset({"FAIL_WAIT", "FAILED", "UNREGED", "DOWN", "TIMEOUT"})


def probe_id(gateway: str) -> str:
    """The id of a gateway's probe (engine/live/gateway-probe.sh): a second gateway to the same place that only pings and that no call uses."""
    try:
        return str(uuid.uuid5(uuid.UUID(gateway), "photonvox-probe"))
    except ValueError:
        return ""


def _reaches(root: "ET.Element") -> Dict[str, Dict[str, Any]]:
    """Whether each gateway's carrier answers, as far as FreeSWITCH can know (0.7.0; December audit, VOX-B-2). Its `state` and `status` alone say
    UP for a trunk that signs in by address, whether the carrier answers or not: FreeSWITCH has asked nobody. So, by gateway id:
      registers   it signs in to the carrier (its state is not NOREG); pings  FreeSWITCH asks the carrier regularly (SIP OPTIONS)
      checked_by  "registration", "ping", "probe" (its probe gateway pings the same place), or None: nothing asks the carrier anything
      reach       "up", "down", or "not_checked": never "up" when nothing was asked, or nothing has answered yet: for the first minute after
                  FreeSWITCH started or read the gateway, a pinged one is UP with no answer behind it (`pingcount` 0; sofia.c). A gateway
                  FreeSWITCH holds DOWN is down whatever checks it: FreeSWITCH then refuses every call through it by itself (mod_sofia.c,
                  GATEWAY_DOWN)
    Probes themselves are left out."""
    seen: Dict[str, Tuple[bool, bool, bool]] = {}
    unanswered = set()
    for g in root.iter("gateway"):
        name, state, up = g.findtext("name") or "", (g.findtext("state") or "").upper(), (g.findtext("status") or "").upper() != "DOWN"
        seen[name] = (state != "NOREG", (_num(int, g.findtext("pingfreq")) or 0) > 0, up and state not in GATEWAY_DOWN)
        if _num(int, g.findtext("pingcount")) == 0:
            unanswered.add(name)
    probes = {probe_id(name) for name in seen if name} & set(seen) - {""}
    out: Dict[str, Dict[str, Any]] = {}
    for name, (registers, pings, up) in seen.items():
        if name in probes:
            continue
        by = "registration" if registers else "ping" if pings else "probe" if probe_id(name) in probes else None
        if by == "probe":
            up = up and seen[probe_id(name)][2]
        open_question = by is None or by != "registration" and (probe_id(name) if by == "probe" else name) in unanswered
        out[name] = {"registers": registers, "pings": pings, "checked_by": by, "reach": "down" if not up else "not_checked" if open_question else "up"}
    return out


def _gateways_xml(api: Callable[[str], str]) -> "ET.Element":
    try:
        return ET.fromstring(api("sofia xmlstatus gateway").strip() or "<gateways/>")
    except ET.ParseError:
        return ET.Element("gateways")


def _num(kind: Callable[[str], Any], text: Optional[str]) -> Any:
    try:
        return kind(text) if kind is not str else (text or "")
    except (TypeError, ValueError):
        return None


def live(cfg: Config, body: Dict[str, Any]) -> Dict[str, Any]:
    """One domain right now, read only. Registrations from every running SIP profile, the domain's users only: the extension, the phone's
    name for itself (its User-Agent, cut to 80 characters, passed on as the phone sent it), seconds until it must register again, its
    profile, and whether it answers FreeSWITCH's pings: `ping` reachable, unreachable or other (FreeSWITCH's ping-status; 0.3.0), and
    `reachable`, true for "Reachable" only (kept for older clients). Never its network address; `place` (0.7.0) is a name for it that only says
    whether two phones, or one phone on two days, are in the same place (docs/PHONE-PLACE.md). Channels whose call is in the domain (its
    context, first or now, its account code or its presence): each leg's direction, whether it is on a gateway, its SIP profile (0.3.0,
    `_channel_profile`), its numbers, state and start, and its presence: the user part of its presence_id (`presence`) and whether that
    id's host is the domain (`presence_in_domain`, 0.5.0; never the host itself, which on a carrier's leg is the carrier's address).
    Every gateway's state, status and call counts since FreeSWITCH started (no names, logins or addresses besides the gateway's id), and
    whether its carrier answers (`reach`, `checked_by`, `registers`, `pings`; 0.7.0, `_reaches`). The
    domain's parked calls: slot, lot key and since (`_parked`). Every command goes over one event socket connection: vox-gateway reads
    this every few seconds while presence is watched. The whole read takes READ_WITHIN_S at most, as `status` does."""
    domain = _domain(cfg, body)
    with esl_session(cfg, within=READ_WITHIN_S) as api:
        return _live(api, domain, _place_key(cfg))


def _place_key(cfg: Config) -> bytes:
    """This engine's own key for `place`, made once in its state folder (place.key, mode 600); empty when it can neither be read nor made."""
    path = os.path.join(cfg.state, "place.key")
    for _ in range(2):
        try:
            with open(path, "rb") as f:
                key = f.read()
            return key if len(key) == 32 else b""
        except FileNotFoundError:
            try:
                os.makedirs(cfg.state, mode=0o700, exist_ok=True)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue                                   # another request made it meanwhile: read that one
            except OSError:
                return b""
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32))
        except OSError:
            return b""
    return b""


def _place(key: bytes, address: str) -> Optional[str]:
    """The same 16 digits for the same address, and no way back to the address without this engine's key; None when nothing can be said."""
    return hmac.new(key, address.encode(), hashlib.sha256).hexdigest()[:16] if key and address else None


def _live(api: Callable[[str], str], domain: str, place_key: bytes = b"") -> Dict[str, Any]:
    profiles = [line.split()[0] for line in api("sofia status").splitlines()
                if len(line.split()) >= 4 and line.split()[1] == "profile" and "RUNNING" in line and PROFILE.match(line.split()[0])]
    registrations = []
    for p in profiles:
        try:
            root = ET.fromstring(api(f"sofia xmlstatus profile {p} reg").strip() or "<profile/>")
        except ET.ParseError:
            continue
        for r in root.iter("registration"):
            user, _, realm = (r.findtext("user") or "").partition("@")
            if realm != domain or not user:
                continue
            m = EXPSECS.search(r.findtext("status") or "")
            ping = (r.findtext("ping-status") or "").strip()
            registrations.append({"extension": user, "agent": (r.findtext("agent") or "")[:80], "expires_s": int(m.group(1)) if m else None,
                                  "reachable": ping == "Reachable", "ping": PING.get(ping, "other"), "profile": p,
                                  "place": _place(place_key, (r.findtext("network-ip") or "").strip())})
    try:
        rows = json.loads(api("show channels as json") or "{}").get("rows") or []
    except ValueError:
        rows = []
    channels = []
    for c in rows:
        if not (domain in (c.get("context"), c.get("initial_context"), c.get("accountcode")) or (c.get("presence_id") or "").endswith("@" + domain)):
            continue
        name = c.get("name") or ""
        user, _, host = (c.get("presence_id") or "").partition("@")
        channels.append({"uuid": c.get("uuid"), "call": c.get("call_uuid") or c.get("uuid"), "direction": c.get("direction"),
                         "gateway": name.startswith(("sofia/gateway/", "sofia/external/")), "profile": _channel_profile(name),
                         "cid_num": c.get("cid_num") or "",
                         "dest": c.get("dest") or "", "callee_num": c.get("callee_num") or "", "callstate": c.get("callstate") or "",
                         "presence": user, "presence_in_domain": host.lower() == domain.lower(),
                         "created": _num(int, c.get("created_epoch"))})
    parked = _parked(api, domain, {c.get("uuid"): _num(int, c.get("created_epoch")) for c in rows if isinstance(c.get("uuid"), str)},
                     {c["uuid"]: _party(c) for c in rows if isinstance(c.get("uuid"), str)})
    gateways, root = [], _gateways_xml(api)
    reaches = _reaches(root)
    for g in root.iter("gateway"):
        gw = {"gateway": g.findtext("name") or "", "profile": g.findtext("profile") or ""}
        if gw["gateway"] not in reaches:
            continue                                  # a probe: no trunk of anybody's
        gw.update({k.replace("-", "_"): _num(kind, g.findtext(k)) for k, kind in GATEWAY_FIELDS.items()})
        gw.update(reaches[gw["gateway"]])
        gateways.append(gw)
    return {"registrations": registrations, "channels": channels, "gateways": gateways, "parked": parked}


def _channel_profile(name: str) -> Optional[str]:
    """The SIP profile a channel is on: the second part of its name, `sofia/<profile>/<who>` (`sofia/internal/101@x.test`, and a trunk leg
    on its own profile, `sofia/htc/...`), when that part is shaped like a profile's name (PROFILE: never an address, which has dots or
    colons). Null for every other channel: `loopback/...`, FreeSWITCH's dial form `sofia/gateway/...`, a name not so shaped. Which
    profiles are trunks is PhotonVox's own setting (STEP5-PLAN decision 11), not the engine's."""
    tech, _, rest = name.partition("/")
    profile, sep, _who = rest.partition("/")
    return profile if tech == "sofia" and sep and profile != "gateway" and PROFILE.fullmatch(profile) else None


SLOT = re.compile(r"\*?[0-9]{1,10}")
MAX_PARKED = 100                                  # a lot holds 99 slots (*5901-*5999, SPIKES §2e)
TRANSFERRED = re.compile(r"([0-9]{9,11}):")       # transfer_source: "<unix seconds>:<uuid>:bl_xfer:<destination>/<context>/<dialplan>"


PARTY_NUMBER = re.compile(r"[0-9A-Za-z+*#._-]{1,64}")      # the contract's caller number (calling/v1 parked_call.from.number)


def _party(row: Dict[str, Any]) -> Dict[str, str]:
    """Who is on the other side of a leg, as `{"number", "name"?}`, from the channel row: an inbound leg's caller ID (an outside caller, or the
    phone that called in), an outbound leg's callee (what FreeSWITCH dialed for the phone that parked it: its own caller ID there is the
    phone's, not the party's). Only what fits vox-gateway's contract: a number of ^[0-9A-Za-z+*#._-]{1,64}$ (else nothing at all) and, with
    it, a name of 1-80 characters without control characters (else the number alone). {} when the row says nothing usable."""
    outbound = row.get("direction") == "outbound"
    number = str((row.get("callee_num") or row.get("dest") or "") if outbound else (row.get("cid_num") or ""))
    if not PARTY_NUMBER.fullmatch(number):
        return {}
    name = "".join(ch for ch in str((row.get("callee_name") if outbound else row.get("cid_name")) or "") if ch >= " " and ch != "\x7f").strip()
    return {"number": number, "name": name} if 1 <= len(name) <= 80 else {"number": number}


def _parked(api: Callable[[str], str], domain: str, started: Dict[str, Optional[int]],
            parties: Optional[Dict[str, Dict[str, str]]] = None) -> List[Dict[str, Any]]:
    """The domain's parked calls (A1-PLAN §12.4). FusionPBX parks a domain's calls in the valet lot `park@<domain>` (*5900 the next free
    slot, *5901-*5999 the slots: SPIKES §2e), which `valet_info park@<domain>` lists as
    `<lots><lot name="park@<domain>"><extension uuid="<channel>">*5901</extension></lot></lots>`. Only that lot is read: valet_info is asked
    for it, and any other lot in the answer is left out. Each `<extension>` is one call: `lot_key` is the lot's own key for it, as printed
    (`*5901` or `5901`: a direct park and valet's `auto in` may key the same position both ways, §12.8 item 10, and both are listed);
    `slot` is that key without its leading `*`, so two calls may share a `slot`. `since` is when the call was parked, in unix seconds: the
    time of its channel's last transfer (a park is a transfer into the lot, from a phone's park key or from vox-gateway), else the channel's
    start, else null. An entry never carries the channel's id or an address; since 0.6.0 it carries who is parked, `number` and `name` (the
    parked leg's other party, `_party`), where the row says it and it fits the contract (the same number is in the channel's `cid_num` in
    `live`'s `channels`, as every channel in the domain is). Sorted by slot, then key."""
    lot = f"park@{domain}"
    try:
        root = ET.fromstring(api(f"valet_info {lot}").strip() or "<lots/>")
    except ET.ParseError:                         # mod_valet_parking not loaded: "-ERR valet_info Command not found!"
        return []
    found: Dict[str, str] = {}                    # the lot's key (unique in the lot) -> the channel's id
    for held in root.iter("lot"):
        if (held.get("name") or "").lower() != lot:
            continue
        for x in held.iter("extension"):
            key = (x.text or "").strip()
            if SLOT.fullmatch(key):
                found.setdefault(key, x.get("uuid") or "")
    parked = []
    for key in sorted(found, key=lambda k: (int(k.lstrip("*")), k))[:MAX_PARKED]:
        uuid, since = found[key], None
        if UUID.fullmatch(uuid):                  # only a well-formed channel id is ever put in a command
            m = TRANSFERRED.match(api(f"uuid_getvar {uuid} transfer_source").strip())
            since = int(m.group(1)) if m else None
        parked.append({"slot": key.lstrip("*"), "lot_key": key, "since": since if since is not None else started.get(uuid),
                       **(parties or {}).get(uuid, {})})
    return parked


def _tail(path: str, size: int = 512 * 1024) -> str:
    """The newest `size` bytes of FreeSWITCH's log, across a rotation: when the current file is shorter, the end of the one rotated before it
    (`<path>.1`) comes first, so a line written just before the rotation is still read (a check once missed its line that way)."""
    out = b""
    for p in (path, path + ".1"):
        try:
            with open(p, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - (size - len(out))))
                out = f.read() + out
        except FileNotFoundError:
            pass
        if len(out) >= size:
            break
    return out.decode("utf-8", "replace")


def check(cfg: Config, body: Dict[str, Any], wait_s: float = 3.0) -> Dict[str, Any]:
    kind = _str(body, "kind", re.compile(r"^(inbound|route)$"))
    number, domain = _str(body, "number", NUMBER), _domain(cfg, body)
    if NEVER_DIALED.fullmatch(re.sub(r"[^0-9]", "", number)):
        raise Refused("number: an emergency or service number is never dialed, not even by a synthetic call")
    domain_uuid, token = _str(body, "domain_uuid", UUID), _str(body, "token", TOKEN)
    context = "public" if kind == "inbound" else domain
    synthetic = "inbound" if kind == "inbound" else "route"
    variables = (f"photonvox_synthetic={synthetic},photonvox_token={token},domain_name={domain},domain_uuid={domain_uuid},"
                 "origination_caller_id_number=2125550000,originate_timeout=10,ignore_early_media=true,process_cdr=false")    # not a call: no record
    esl_api(cfg, f"originate {{{variables}}}loopback/{number}/{context} &park()")
    deadline = time.monotonic() + wait_s
    while True:
        found = parse(_tail(cfg.log), token)
        if found or time.monotonic() >= deadline:
            return {"found": found}
        time.sleep(0.2)


ROUTES: Dict[Tuple[str, str], Callable[[Config, Dict[str, Any]], Dict[str, Any]]] = {
    ("GET", "/v1/status"): status, ("POST", "/v1/cache/delete"): cache_delete, ("POST", "/v1/rescan"): rescan,
    ("POST", "/v1/reloadacl"): reloadacl, ("POST", "/v1/check"): check, ("POST", "/v1/door-calls"): door_calls, ("POST", "/v1/sound"): sound,
    ("POST", "/v1/live"): live, ("POST", "/v1/backup"): backup, ("POST", "/v1/domain/add"): domain_add, ("POST", "/v1/domain/remove"): domain_remove,
}


# ---- signatures ----

def sign(secret: str, method: str, path: str, body: bytes, t: Optional[int] = None, nonce: Optional[str] = None) -> str:
    """A fresh nonce in every signature: two identical requests in the same second (a republish's cache deletes) are not a replay."""
    t = int(time.time()) if t is None else t
    nonce = nonce or os.urandom(12).hex()
    mac = hmac.new(secret.encode(), f"{t}.{nonce}.{method}.{path}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},n={nonce},v1={mac}"


class Replay:
    """Signatures seen in the last window: a captured request cannot be sent again. The list is in memory, so what was signed before this process
    started (`since`) is refused as well: the process before may have taken it already."""

    def __init__(self, since: float = 0) -> None:
        self.since = int(since)
        self.seen: Dict[str, float] = {}
        self.lock = threading.Lock()

    def first(self, sig: str, now: float) -> bool:
        with self.lock:
            for k in [k for k, t in self.seen.items() if t < now - 2 * SKEW_S]:
                del self.seen[k]
            if sig in self.seen:
                return False
            self.seen[sig] = now
            return True


def _parts(header: str, now: float) -> Optional[Tuple[int, str, str]]:
    """The signature header's time, nonce and MAC, provided it is well formed and within the window; None otherwise."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t, nonce, given = int(parts["t"]), parts["n"], parts["v1"]
    except (ValueError, KeyError):
        return None
    if abs(now - t) > SKEW_S or not re.fullmatch(r"[0-9a-f]{16,64}", nonce):
        return None
    return t, nonce, given


def plausible(header: str, now: Optional[float] = None) -> bool:
    """Checked before a body is read (VOX-B-11): a request without a well-formed, current signature header is refused unread."""
    return _parts(header, time.time() if now is None else now) is not None


def verify(secret: str, header: str, method: str, path: str, body: bytes, replay: Replay, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    found = _parts(header, now)
    if found is None:
        return False
    t, nonce, given = found
    want = sign(secret, method, path, body, t, nonce).split("v1=", 1)[1]
    return hmac.compare_digest(want, given) and t >= replay.since and replay.first(nonce, now)


def client(cfg: Config, header: str, method: str, path: str, body: bytes, replay: Replay, now: Optional[float] = None) -> Optional[str]:
    """Who signed the request: "api" (VOX_AGENT_SECRET, PhotonVox's API), "gateway" (VOX_AGENT_GATEWAY_SECRET, vox-gateway on this
    engine), or None. The main secret is tried first. A nonce is spent only by the secret that signed it, so one replay set serves both."""
    now = time.time() if now is None else now
    if verify(cfg.secret, header, method, path, body, replay, now):
        return "api"
    if cfg.gateway_secret and verify(cfg.gateway_secret, header, method, path, body, replay, now):
        return "gateway"
    return None


# ---- the HTTP side ----

def make_handler(cfg: Config, replay: Replay):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"vox-agent/{VERSION}"
        sys_version = ""
        timeout = 30          # a client that stops sending is dropped

        def log_message(self, fmt: str, *args: Any) -> None:     # one line per request, never bodies; vox-gateway's are marked
            who = " client=gateway" if getattr(self, "who", None) == "gateway" else ""
            print(f"{self.address_string()} {self.command} {self.path} {args[1] if len(args) > 1 else ''}{who}", flush=True)

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self) -> None:
            self.who: Optional[str] = None
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0:
                return self._send(400, {"error": "bad length"})
            if length > (MAX_BODY if self.path == "/v1/sound" else MAX_SMALL):
                return self._send(413, {"error": "too large"})
            signature = self.headers.get("X-PhotonVox-Signature", "")
            if not plausible(signature):          # nothing is read for a request that cannot be signed (VOX-B-11)
                return self._send(401, {"error": "bad signature"})
            body = self.rfile.read(length) if length else b""
            self.who = client(cfg, signature, self.command, self.path, body, replay)
            if self.who is None:
                return self._send(401, {"error": "bad signature"})
            # vox-gateway's secret reaches only its own operations, and only those this engine allows at all; anything else does not exist
            allowed = cfg.operations if self.who == "api" else cfg.operations & cfg.gateway_operations
            op = ROUTES.get((self.command, self.path)) if (self.command, self.path) in allowed else None
            if op is None:
                return self._send(404, {"error": "no such operation"})
            try:
                payload = json.loads(body) if body else {}
                if not isinstance(payload, dict):
                    raise Refused("the body must be a JSON object")
                return self._send(200, op(cfg, payload))
            except (Refused, json.JSONDecodeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 - the engine failed: say what kind, never details that could leak
                return self._send(500, {"error": type(e).__name__})

        do_GET = _handle
        do_POST = _handle

    return Handler


class Server(ThreadingHTTPServer):
    """At most MAX_CONNECTIONS requests at once (VOX-B-11): a connection beyond that is closed unanswered, so nobody can hold every
    thread and its memory."""
    daemon_threads = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def serve(cfg: Config) -> ThreadingHTTPServer:
    return Server(cfg.bind, make_handler(cfg, Replay(time.time())))


if __name__ == "__main__":  # pragma: no cover
    config = Config()
    print(f"vox-agent {VERSION} listening on {config.bind[0]}:{config.bind[1]}", flush=True)
    serve(config).serve_forever()
