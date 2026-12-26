"""Operator commands, run inside the API container (`docker compose … exec -T api python -m app.manage …`). They do what Photon staff do in
Platform, as the system, each written to the audit log with the operator's name; for steps run by hand from a reviewed file (the takeover,
decision 32), where no browser sign-in is involved. Secrets come on standard input, never on a command line, and are never printed.

    add-instance <name> <hostname> <own gateway key>=<gateway id> [simulated] < database-url
                                                                                    an engine with its own gateways and no vox-agent; "simulated":
                                                                                    its phones and calls are simulated, for the demo only
    set-agent <instance name> <agent url> < agent-secret                            its vox-agent, proved by a signed status call first
    set-agent <instance name> off                                                   no vox-agent (publishes that need one are refused)
    set-monitor <instance name> [pinging=<profiles>] [trunk=<profile>:<trunk key>,...] [app=<profiles>] [required=<profiles>] [live-every=<s>]
                                                                                    how the monitor reads the engine (docs/STEP5-PLAN.md §3.9):
                                                                                    the profiles checked to send OPTIONS pings to registrations,
                                                                                    trunk legs named by their profile (htc:htc), the app's
                                                                                    profiles, those that must run, seconds between reads (10-30).
                                                                                    A setting not given is kept; `pinging=`, `trunk=` and `app=`
                                                                                    empty one. With no setting: shows them
    set-monitor-db <instance name> < database-url                                    the monitor's own login on the engine (photonvox_ro): proved
                                                                                    by a read first, then sealed; never printed
    set-monitor-db <instance name> off                                              the monitor uses the instance's normal login again
    adopt <instance name> <organization id> <site id> <domain>                      read, import, prove a no-op, keep (writes nothing to the engine)
    add-domain <organization id>                                                    the phone system's FusionPBX domain put on its engine, guarded
                                                                                    (app/engine/domains.py; docs/DEPLOY.md "Adding a domain"): a
                                                                                    backup, the domain with FusionPBX's standard rows for it only,
                                                                                    proved to change no other domain, undone if anything fails.
                                                                                    Again: "already added". Exit 0 added, 1 refused or undone,
                                                                                    3 stuck (a person must look). A first publish does the same
    remove-domain <organization id>                                                 the undo of add-domain, once nothing of the phone system is on
                                                                                    the engine any more (its rows taken off first): the domain and
                                                                                    its standard rows deleted, its agent told. Never a domain taken
                                                                                    over in place or one add-domain did not add
    publish <organization id> <note>                                                queue the draft and publish it now (the worker's own code)
    republish <organization id> <version number> <note>                             an earlier version again (the undo), as the draft too
    publish-hold                                                                    whose phone systems PUBLISH_HOLD holds (docs/DEPLOY.md, "Holding an
                                                                                    organization's changes"); exit 1 when an entry is not an
                                                                                    organization's id or names one without a phone system.
                                                                                    Held: nobody publishes, and the commands here that write to
                                                                                    that phone system's engine are refused. For one command
                                                                                    on the approved evening: `exec -T -e PUBLISH_HOLD= api …`
    retention                                                                       how long records of 911 and alert email are kept, how many are
                                                                                    past it, the oldest of those, and whether they are deleted
                                                                                    (RETENTION_DELETE; docs/OPERATIONS.md §12). Reads only
    check-911 [<organization id>]                                                   911 and 933 in every form people dial, as the engine's own dial
                                                                                    plans take them now, for one phone system or all (reads only,
                                                                                    never a call). Exit 1 when one would not go through PhotonVox's
                                                                                    emergency route, or could not be read (docs/OPERATIONS.md §13)
    drift <organization id>                                                         compare the engine with what is published
    set-format <instance name> <upstream key>=<e164|nanp10>                         how an upstream wants North American numbers
    readopt <organization id>                                                       prove the takeover again with this build's importer (no engine write)
    watch-outside <organization id>                                                 a taken-over domain: the engine's global dial plans and the domain's
                                                                                    recordings as they are now (read), kept as the baseline its drift
                                                                                    check compares them with
    protect <organization id> <caller extension> [--outside-prefix <8|9|none> [--site <key>]] [--information <on|off>] [--directory-assistance <on|off>]
                                                                                    [<dial plan to retire> ...]
                                                                                    the protections version as a dry run (reads only): the rows it
                                                                                    would write, each form people dial before and after, and 911/933
                                                                                    as the engine's dial plans would take them after it
    protect-apply <organization id> [--outside-prefix <8|9|none> [--site <key>]] [--information <on|off>] [--directory-assistance <on|off>]
                                                                                    [<dial plan to retire> ...]
                                                                                    mark it protected (the next publish is the protections version);
                                                                                    the dial plans named are retired beside those retired before;
                                                                                    with --outside-prefix the site's outside-line digit is set (9: a
                                                                                    leading 9 is accepted everywhere, never required, and 9911 and
                                                                                    9933 reach the emergency route) or cleared (none), in the draft;
                                                                                    with --information 211, 511, 611 and 811 are switched on, and
                                                                                    with --directory-assistance 411 (each its own switch; off: not
                                                                                    routed; a 9 first works for them as for every route)
    protect-unretire <organization id> <dial plan> ...                              the undo of retiring them: watched again, no publish touches them
                                                                                    (they stay switched off on the engine: docs/DEPLOY.md)
    import-routes <organization id> <caller extension> <dial plan> ...             hand-built dial plans (and their details) managed exactly as
                                                                                    they are, as a dry run (reads only): the rows, what the next
                                                                                    publish would write with them (0 when the engine holds what
                                                                                    is published), calls out now and after (read, never dialed)
    import-routes-apply <organization id> <dial plan> ...                           keep them: every version's publish writes them as they were
                                                                                    read now (a change or a removal is put back) and the drift
                                                                                    check compares them; no longer watched. No engine write
    import-routes-undo <organization id> <dial plan> ...                            back to watched (nothing written; no publish removes them)
    standard-features <organization id>                                             FusionPBX's standard dial plans the domain lacks, without
                                                                                    listen-in (app/engine/defaults.py EXCLUDED), as a dry run:
                                                                                    what would be added, what never is and why, the conflicts
    add-standard-features <organization id>                                         add them, guarded (app/engine/features.py): a backup, one
                                                                                    transaction proved to change no other row, undone if anything
                                                                                    fails. Again: "already added". Exit 0 added, 1 refused or
                                                                                    undone, 3 stuck (a person must look)
    remove-standard-features <organization id>                                      the undo: every standard dial plan PhotonVox added there
                                                                                    removed, guarded; "not there" when none is
    show <organization id>                                                          the phone system's state, domain, versions and last drift check
    busy                                                                            how many versions are queued or being published (deploys wait for 0)
    recover <organization id>                                                       a version left "publishing" by a stopped process: marked failed now
    set-911 <organization id> <site id> <key> <street> <city> <state> <zip> <note>    a site's 911 address, validated (the carrier has it on file:
                                                                                    the note says who confirmed it, and when)
    confirm-911 <organization id> <number> <site id> <key> <note>                   the carrier (one without an API: HTC) confirmed this number's 911
                                                                                    address, the site's address <key>: needed once before a number is
                                                                                    first used for 911; the note says who confirmed it and when
    unpublish <organization id> <its domain, typed again>                          a phone system PhotonVox built, taken off its engine: every row
                                                                                    it wrote removed (the domain's own row and FusionPBX's standard
                                                                                    dial plans stay, empty); PhotonVox keeps its document and versions.
                                                                                    On an engine with a gateway its domain leaves the gateway too; the
                                                                                    app's links, devices and pairing codes end (a republish needs them again).
                                                                                    Never a domain taken over in place, never the demo. The rollback
                                                                                    of a first publish (docs/DEPLOY.md, the Step 4 demo)
    reset-phone-system <organization id> <its domain, typed again>                  a phone system PhotonVox built, taken off its engine as `unpublish`
                                                                                    does, and then removed from PhotonVox: its versions, document, app
                                                                                    links, devices, pairing codes and the phone system itself. The
                                                                                    organization then has no phone system and Start makes a new one (a
                                                                                    new domain). Kept: the organization, its sites and 911 addresses,
                                                                                    every number it holds (Telnyx's too, with their 911 registration),
                                                                                    its carrier override, Photon's carrier connection, and HTC's 911
                                                                                    records and requests. Refused: a phone system taken over in place,
                                                                                    the demo, a simulated engine, a version being published, a phone
                                                                                    still added (remove its phones first), a gateway that could not be
                                                                                    told. Again: "no phone system". The domain on the engine is not
                                                                                    removed (`remove-domain` first, docs/DEPLOY.md "Starting over")
    demo seed <simulated instance name>                                             the demo organization's phone system (docs/DEMO.md): made if it
                                                                                    is missing, its document put back as written, published. Run
                                                                                    again, it is as written again (scripts/demo-sim.sh reset does the
                                                                                    engine's side: the call history re-made, the voicemails cleared)
    demo remove                                                                     the demo's phone system removed from PhotonVox, and everything
                                                                                    it wrote from the simulated engine (and its domain from the
                                                                                    instance's gateway, when it has one)
    set-gateway <instance name> <admin url> <device url> < gateway-secret          its vox-gateway (docs/A1-PLAN.md §8.6): proved by a signed status
                                                                                    whose instance id must be this instance's, then sealed. The
                                                                                    admin URL is http(s)://<inside address>:<port>; the device URL
                                                                                    wss://<host>[:port]/v1/device (a private address is refused in
                                                                                    production). Every phone system there is then due for a push
    set-gateway <instance name> off [reset-ring]                                    the instance's kill switch: every app device there signed out,
                                                                                    the gateway forgotten, then every domain deleted from it.
                                                                                    Refused while a published user rings "app only" or "desk only"
                                                                                    (their calls would reach nothing); with reset-ring, each such
                                                                                    phone system is first published with them ringing everywhere.
                                                                                    Refused while any phone system there has a version queued or
                                                                                    being published
    gateway-push <organization id>                                                  push the phone system's registry now (the dev stack has no worker)
    gateway-sweep                                                                   the worker's gateway sweep, once
    gateway-status <instance name>                                                  the gateway's status (signed; no secrets) and what each phone
                                                                                    system was last sent
    pairing-code <organization id> <user key>                                       a pairing code for the harness to read from a pipe (refused on a
                                                                                    terminal: a code is never shown by hand)
    set-sip-access <instance name> [port=<n>] [transport=udp|tcp|tls] [outbound_proxy=<host[:port]>|outbound_proxy=]
                                                                                    how devices reach the engine over SIP (GDMS's SIP server and
                                                                                    PhotonEntry's intercoms use it); with no setting: shows it
    carrier-set telnyx [--connection <name>] [--profile <name>] [--engine <ip>:<port>] < key
                                                                                    Photon's Telnyx connection (docs/TELNYX.md): the API key on
                                                                                    standard input, proved by reading the balance first, and the ids
                                                                                    of Telnyx's IP connection and outbound profile found by name
                                                                                    (default photonvox-live-a, made by engine/telnyx/telnyx_setup.py);
                                                                                    then sealed. Again with a new key: the key rotated. Never printed
    carrier-show [telnyx]                                                           the carrier as Platform shows it (no Telnyx call, no key)
    carrier-clear telnyx --yes                                                      the connection removed; refused while a Telnyx number or a
                                                                                    phone system's carrier override exists
    carrier-number-adopt telnyx <+E.164>                                            a number already on the Telnyx account (and on our connection)
                                                                                    recorded as Photon's stock: no order, nothing spent
    carrier-register-911 telnyx <+E.164> <911 location id>                          the staff button's registration: the number's 911 address made
                                                                                    at Telnyx from the organization's validated location, 911 turned
                                                                                    on; "registered" only when Telnyx says active there. No call is made
    set-own-gateway <instance name> <key> [<gateway id>] [--skip-engine-check]      the engine's own gateway (hand-built; PhotonVox never writes it)
                                                                                    recorded under that key; the id defaults to the one
                                                                                    engine/live/telnyx-gateway.sh makes; the engine is read once to
                                                                                    prove it is there and enabled. Never changes the instance's routing
    set-own-gateway <instance name> <key> --remove                                  the record removed, refused while any routing names the key
    set-routing <organization id> telnyx [--dry-run]                                the phone system's outside calls and 911 through Telnyx, from
                                                                                    the next publish; prints what still stops a publish (numbers,
                                                                                    911 registrations). Never an adopted phone system or a demo
    set-routing <organization id> clear                                             back to the instance's routes (from the next publish)
    show-routing <organization id>                                                  the override (or the instance default) and what compiling finds
    gdms set < key-file                                                             Photon's GDMS connection from a key file on standard input
                                                                                    (docs/GDMS.md §3): sealed; prints only which names were present.
                                                                                    Without GDMS_ORG_ID, the one organization the account sees
    gdms check                                                                      read only: a token, the organizations, sites and devices (counts)
    gdms push <public API origin>                                                   a new push token, and GDMS told to call
                                                                                    <origin>/integrations/gdms/v1/notify/<token> for device and line
                                                                                    status (a change in GDMS: Connor's go). The token is never printed
    gdms off                                                                        the connection removed (phones stay recorded)
    gdms manage-phones <organization id> --extension <N> --dry-run|--apply|--undo|--finalize [--wait <seconds>] [--reboot] [--elevator]
                                                                                    take over ONE hand-built extension's SIP password (Hickory's phones are
                                                                                    "adopted": read only): --dry-run prints the checks and exactly what would
                                                                                    change; --apply changes the engine's password, then GDMS's, waits for the
                                                                                    phone to come back (default 180 s), and puts the old password back by
                                                                                    itself if it does not (exit 1); --undo puts the old password back from
                                                                                    where it stopped or was done; --finalize forgets the old password. One
                                                                                    extension per run; never while a call is in progress on it; the Elevator
                                                                                    (an HT adapter, or a user named for what it is) only with --elevator.
                                                                                    Needs engine/live/gate-ext-password.sh applied. docs/DEPLOY.md, stage 2
    gdms remove-phone <organization id> <MAC> [--with-user] [--dry-run] [--reset-timeout <seconds>] [--no-reset] [--no-wait] [--elevator]
                                                                                    the phone removed as the Remove button does it: a phone PhotonVox
                                                                                    enrolled is asked to factory reset first, the password it held stops
                                                                                    working AT ONCE (a new one for the extension, or the extension goes with
                                                                                    --with-user: only for a user that phone's enrollment added and nobody
                                                                                    else uses; the user's published version, GDMS account and stored password
                                                                                    go with it), then the reset is WAITED for (up to 330 s, --reset-timeout
                                                                                    5 to 330: until GDMS says the task finished, or it ends, or its 5-minute
                                                                                    window has passed; an offline phone too, unless --no-wait), and only then
                                                                                    the device is deleted in GDMS. The result says "(GDMS confirmed)" only
                                                                                    for a finished task. The answer's reset_log holds every status seen with the
                                                                                    seconds since the request (also kept in the database: result.reset.statuses).
                                                                                    An extension another phone shares, or that was there before PhotonVox,
                                                                                    keeps its password and the result says so. An adopted phone is never
                                                                                    reset or re-keyed. --no-reset (an operator's escape for an emergency,
                                                                                    not in the web app) skips the reset only; --no-wait does not wait for
                                                                                    a phone that is offline (one look, then on). A safety line that was there
                                                                                    before PhotonVox (the Elevator's adapter, converted) is refused unless
                                                                                    --elevator says it is meant. --dry-run prints the plan and
                                                                                    changes nothing. Each step is safe to run again
    gdms reset-probe <organization id> <MAC> [--dry-run] [--reset-timeout <seconds>] [--no-wait]
                                                                                    the rehearsal's control: asks for a factory reset of ONE phone PhotonVox
                                                                                    enrolled and KEEPS the device in GDMS; waits like a removal and prints every
                                                                                    status seen with the seconds since the request. Removes nothing, changes
                                                                                    no password. Never an adopted phone, one PhotonVox did not add (a
                                                                                    converted one included), or a safety line, or one with a run queued. The phone restarts: use a spare one (docs/GDMS.md section 9)
    gdms adopt <organization id> <GDMS site id> <directory site id>                 read only toward GDMS: the devices in that GDMS site (and under
                                                                                    it) recorded as the organization's phones at that site, each on
                                                                                    the user whose extension is on its line 1; nothing is pushed to
                                                                                    them. Run again to update; prints what matched and what did not
    yealink set < key-file                                                          Photon's account at Yealink's redirect service (docs/YEALINK.md §8):
                                                                                    YEALINK_API_HOST, YEALINK_CLIENT_ID, YEALINK_CLIENT_SECRET; proved by a
                                                                                    read-only call, then sealed. Never printed
    yealink check | off                                                             read only: how many phones the account holds; or the account removed
                                                                                    (the phones keep getting their settings from PhotonVox)
    yealink firmware [<version> <https url of the .rom> | <family> off]             the version Yealink phones of one family (66: the T4 S) load at night
"""
from __future__ import annotations

import copy
import ipaddress
import json
import re
import secrets
import sys
import uuid
from typing import Any, Collection, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import delete, select

from app import audit, crypto, demo, devices, retention
from app.carrier import PROVIDER_CARRIERS, operate as carrier_operate, service as carrier_service
from app.carrier.telnyx import TelnyxClient
from app.config import settings
from app.db import SystemSession
from app.engine import domains, features, service, takeover
from app.engine.agent import HttpAgent
from app.gateway import hooks, registry, sync as gateway
from app.gateway.client import GatewayError, HttpGateway, admin_url_problem
from app.gdms import credentials as gdms_credentials
from app.gdms.client import GdmsClient
from app.models import (AppDevice, AppDeviceEvent, Base, CarrierRequest, EmergencyLocation, EmergencyNumber, Enrollment, EngineObject, EngineSecret, GatewayPush,
                        HeldNumber, PairingCode, PbxInstance, Phone, PhoneSystem, PhoneSystemCarrier, PhoneSystemVersion, PhoneUserLink, Site, Tenant,
                        utcnow)
from app.monitor.classify import LIVE_EVERY_MAX_S, LIVE_EVERY_MIN_S, PROFILE, MonitorSettings

OPERATOR = "operator (app.manage)"
# The commands whose first argument is an organization and that write to its phone system's engine: refused while PUBLISH_HOLD holds it.
# (`gdms manage-phones --apply` asks by itself; its --undo puts a password back and is never held; `gdms remove-phone` works as the Remove button does.)
ENGINE_WRITES = ("publish", "republish", "unpublish", "reset-phone-system", "add-domain", "remove-domain", "add-standard-features", "remove-standard-features")
SIP_HOST = re.compile(r"^[A-Za-z0-9.-]{1,200}(:[0-9]{1,5})?$")
# set-monitor's settings -> pbx_instance.monitor's keys (app/monitor/classify.py MonitorSettings)
MONITOR_KEYS = {"pinging": "pinging_profiles", "trunk": "trunk_profiles", "app": "app_profiles", "required": "required_profiles",
                "live-every": "live_every_s"}


def monitor_settings(args: List[str], current: Optional[Mapping[str, Any]], trunk_keys: Collection[str]) -> Tuple[Dict[str, Any], List[str]]:
    """`pbx_instance.monitor` after set-monitor's `key=value` arguments, and the keys given: each replaces its setting whole and the others are
    kept. Strict where MonitorSettings.from_json is lenient (it drops what it cannot use), so a typo is refused, never stored as nothing:
    profile names as vox-agent's pattern, a trunk key the instance routes to (an upstream's key or an own gateway's), live-every within
    10-30 s, at least one required profile, no key given twice. Returns the settings as MonitorSettings stores them."""
    out = MonitorSettings.from_json(current).to_json()
    given: List[str] = []
    for arg in args:
        key, sep, value = arg.partition("=")
        if not sep or key not in MONITOR_KEYS:
            raise SystemExit(f"set-monitor takes {', '.join(k + '=' for k in MONITOR_KEYS)}; not {arg!r}")
        if key in given:
            raise SystemExit(f"{key}= is given twice")
        given.append(key)
        items = [v.strip() for v in value.split(",") if v.strip()]
        if key == "live-every":
            if not (value.isdigit() and LIVE_EVERY_MIN_S <= int(value) <= LIVE_EVERY_MAX_S):
                raise SystemExit(f"live-every= is whole seconds from {LIVE_EVERY_MIN_S} to {LIVE_EVERY_MAX_S} (the rules' stale limit is 60 s)")
            out["live_every_s"] = int(value)
        elif key == "trunk":
            mapping: Dict[str, str] = {}
            for item in items:
                profile, colon, trunk = item.partition(":")
                if not colon or not PROFILE.fullmatch(profile) or profile in mapping:
                    raise SystemExit(f"trunk= is <profile>:<trunk key>, each profile once (e.g. trunk=htc:htc); not {item!r}")
                if trunk not in trunk_keys:
                    raise SystemExit(f"trunk {trunk!r}: not a trunk of this instance (its upstreams and own gateways: "
                                     f"{', '.join(sorted(trunk_keys)) or 'none'})")
                mapping[profile] = trunk
            out["trunk_profiles"] = mapping
        else:
            bad = [p for p in items if not PROFILE.fullmatch(p)]
            if bad:
                raise SystemExit(f"{key}=: not a SIP profile's name: {', '.join(bad)}")
            if key == "required" and not items:
                raise SystemExit("required= needs at least one profile (internal, normally): with none the engine could never read as broken")
            out[MONITOR_KEYS[key]] = sorted(set(items))
    return MonitorSettings.from_json(out).to_json(), given


def protect_options(args: List[str]) -> Tuple[List[str], Optional[str], Optional[str], Optional[bool], Optional[bool]]:
    """`protect` and `protect-apply`'s words after the fixed ones: the dial plans to retire, and `--outside-prefix <8|9|none>`, `--site <key>` and
    `--information <on|off>` and `--directory-assistance <on|off>` (also `--outside-prefix=9`) wherever they stand. Returns (the dial plans, the
    prefix or None, the site key or None, 211/511/611/811 on or off or None, 411 on or off or None); anything else that starts with -- is refused, a repeated option too, and --site without a prefix."""
    names: List[str] = []
    given: Dict[str, str] = {}
    it = iter(args)
    for a in it:
        if a.startswith("--"):
            key, eq, value = a.partition("=")
            if key not in ("--outside-prefix", "--site", "--information", "--directory-assistance") or key in given:
                raise SystemExit(f"not an option here (or given twice): {key}")
            value = value if eq else next(it, "")
            if not value:
                raise SystemExit(f"{key} needs a value")
            given[key] = value
        else:
            names.append(a)
    prefix, site = given.get("--outside-prefix"), given.get("--site")
    if prefix is not None and prefix not in takeover.OUTSIDE_PREFIXES:
        raise SystemExit("--outside-prefix is 8, 9 or none")
    if site is not None and prefix is None:
        raise SystemExit("--site goes with --outside-prefix")
    switches: List[Optional[bool]] = []
    for option in ("--information", "--directory-assistance"):
        value = given.get(option)
        if value not in (None, "on", "off"):
            raise SystemExit(f"{option} is on or off")
        switches.append(None if value is None else value == "on")
    return names, prefix, site, switches[0], switches[1]


def _secret_line(stdin: Any, prompt: str) -> str:
    """A secret from standard input: its first line, or, typed at a terminal, read without echo (the prompt on the terminal)."""
    if stdin is sys.stdin and stdin.isatty():
        import getpass
        return getpass.getpass(prompt).strip()
    return stdin.readline().strip()


def _options(args: List[str], defaults: Mapping[str, Optional[str]]) -> Dict[str, Optional[str]]:
    """`--name value` pairs, each from `defaults` (its value when not given); anything else is refused."""
    out = dict(defaults)
    it = iter(args)
    for flag in it:
        value = next(it, None)
        if flag not in defaults or value is None:
            raise SystemExit(f"not an option: {flag!r} (allowed: {', '.join(defaults)}, each with a value)")
        out[flag] = value
    return out


def _ps(s, tenant: str) -> PhoneSystem:
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(tenant))).scalar_one_or_none()
    if ps is None:
        raise SystemExit("this organization has no phone system")
    return ps


def _not_held(ps: PhoneSystem) -> None:
    if service.held(ps):
        raise SystemExit("refused: PUBLISH_HOLD holds this organization's phone system, so nothing was written to its engine. On the approved evening, let "
                         "this one command through: docker compose … exec -T -e PUBLISH_HOLD= api python -m app.manage …")


def _publish_hold(s) -> Tuple[Dict[str, Any], int]:
    """Who is held. Columns by name, never the whole row: scripts/deploy.sh asks before the migrations of the version it brings have run."""
    wanted = sorted(settings.held_organizations, key=str)
    found = {r.tenant_id: {"organization": str(r.tenant_id), "name": r.name, "domain": r.domain_name, "running_version": r.published_version}
             for r in s.execute(select(PhoneSystem.tenant_id, Tenant.name, PhoneSystem.domain_name, PhoneSystem.published_version)
                                .join(Tenant, Tenant.id == PhoneSystem.tenant_id).where(PhoneSystem.tenant_id.in_(wanted)))}
    problem, missing = settings.publish_hold_problem(), [str(t) for t in wanted if t not in found]
    return {"held": [found[t] for t in wanted if t in found], "no_phone_system": missing, "problem": problem}, 1 if missing or problem else 0


def _not_busy(s, ps: PhoneSystem) -> None:
    """The operator waits for a version in flight like everyone else (audit VOX-A-3): two versions written at once would race on the engine."""
    v = service.busy(s, ps)
    if v is not None:
        raise SystemExit(f"version {v.number} is still {v.state}; wait for it (or, if a stopped process left it, `recover <organization id>`)")


def _demo_seed(s, name: str) -> PhoneSystem:
    """The demo organization as docs/DEMO.md has it, ready to publish: its phone system on the simulated instance (made if missing), the sites'
    911 locations (a city only, plainly not an address), its fictional numbers assigned, and the document as written. Where no directory has
    brought the organization (dev), it and its sites are made with the directory's ids. Everything else refuses: an instance that is not
    simulated, an organization the directory does not mark as a demo, a phone system that is somewhere else."""
    i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one_or_none()
    if i is None or not i.simulated or i.role != "active":
        raise SystemExit("the demo goes only on an active simulated instance (docs/DEMO.md)")
    org = uuid.UUID(demo.ORG)
    tenant = s.get(Tenant, org)
    if tenant is None:
        s.add(Tenant(id=org, name="Photon Demo", slug="demo", status="active", products=["vox"], demo=True))
    elif not tenant.demo:
        raise SystemExit("the directory does not mark this organization as a demo")
    for sid, (slug, site_name, city, state) in demo.SITES.items():
        if s.get(Site, uuid.UUID(sid)) is None:
            s.add(Site(id=uuid.UUID(sid), tenant_id=org, slug=slug, name=site_name, address=f"{city}, {state}", timezone="America/New_York"))
    doc = demo.document()
    for number in doc["numbers"]:
        held = s.get(HeldNumber, number)
        if held is None:
            s.add(HeldNumber(number=number, tenant_id=org, carrier="simulated", note="demo: fictional, at no carrier"))
        elif held.tenant_id != org:
            raise SystemExit(f"{number} is held for someone else")
    for sid, address in demo.emergency_locations().items():
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(sid), EmergencyLocation.key == "main")).scalar_one_or_none()
        if loc is None:
            loc = EmergencyLocation(tenant_id=org, site_id=uuid.UUID(sid), key="main")
            s.add(loc)
        loc.address, loc.status, loc.note = address, "validated", "demo: not a real address, never sent to a carrier"
        loc.validated_by_label, loc.validated_at = OPERATOR, utcnow()
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == org)).scalar_one_or_none()
    if ps is None:
        # Fixed ids: every engine row's id derives from them, so the demo seeded again after a removal is the same rows on the engine.
        ps = PhoneSystem(id=uuid.uuid5(org, "phone-system"), tenant_id=org, instance_id=i.id, domain_name=demo.DOMAIN,
                         domain_uuid=uuid.uuid5(org, "domain:" + demo.DOMAIN), draft=doc)
        s.add(ps)
    elif ps.instance_id != i.id or ps.domain_name != demo.DOMAIN:
        raise SystemExit(f"the demo already has a phone system elsewhere ({ps.domain_name}); `demo remove` first")
    s.flush()
    _not_busy(s, ps)
    ps.draft, ps.draft_updated_at = doc, utcnow()
    return ps


def _demo_remove(s, connect: service.Connect, make: gateway.Make = HttpGateway) -> dict:
    """The demo's phone system gone from PhotonVox and everything it wrote gone from the simulated engine. Only ever the demo on a simulated
    instance: a customer's phone system is not removed this way. The organization and its sites stay (they are the directory's)."""
    ps = _ps(s, demo.ORG)
    i, tenant = s.get(PbxInstance, ps.instance_id), s.get(Tenant, ps.tenant_id)
    if not (tenant is not None and tenant.demo and i.simulated):
        raise SystemExit("only the demo organization on a simulated instance is removed this way")
    _not_busy(s, ps)
    on_gateway = None
    if service.serves_apps(i):                  # its domain gone from the gateway too (its devices told to sign out), before its rows go
        try:
            on_gateway = gateway.delete_phone_system(s, ps, i, gateway.client_for(i, make)) or "deleted"
        except GatewayError as e:
            on_gateway = str(e)
    removed = service.remove(s, ps, i, connect) if ps.published_version or service.manifest(s, ps) else 0
    # The app's links, devices, pairing codes and gateway pushes go too: seeded again, the demo gets the same phone system id (_demo_seed),
    # and they must not come back with it.
    for model in (PhoneSystemVersion, EngineObject, EngineSecret, PhoneUserLink, AppDevice, PairingCode, GatewayPush):
        s.execute(delete(model).where(model.phone_system_id == ps.id))
    for model in (EmergencyNumber, CarrierRequest, EmergencyLocation, AppDeviceEvent):
        s.execute(delete(model).where(model.tenant_id == ps.tenant_id))
    # The organization's numbers go, except those held through a carrier with an API (Telnyx): they cost money and are registered there. The carrier
    # override (`phone_system_carrier`, keyed by the organization) is not touched either: the phone system built again for the organization uses it.
    s.execute(delete(HeldNumber).where(HeldNumber.tenant_id == ps.tenant_id, HeldNumber.carrier.notin_(PROVIDER_CARRIERS)))
    out = {"removed": str(ps.id), "domain": ps.domain_name, "instance": i.name, "engine_rows_removed": removed, "gateway": on_gateway}
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.removed", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, domain=ps.domain_name, instance=str(i.id), engine_rows_removed=removed)
    s.delete(ps)
    return out


# What a reset forgets of a phone system, and what it keeps (`reset-phone-system`). Everything keyed by the phone system's id is derived from
# its document or from what it wrote, and a new Start gets a new id; the organization's own things (sites, 911 addresses, numbers, the carrier
# override: all keyed by the organization) are not touched.
def _reset_phone_system(s, tenant: str, domain: str, connect: service.Connect, make: gateway.Make = HttpGateway) -> dict:
    ps = _ps(s, tenant)
    i, org = s.get(PbxInstance, ps.instance_id), s.get(Tenant, ps.tenant_id)
    if ps.adoption is not None or org is None or org.demo or i.simulated or domain != ps.domain_name:
        raise SystemExit("only a phone system PhotonVox built (not taken over, not the demo, not on a simulated engine), with its domain typed again")
    _not_busy(s, ps)
    phones = s.execute(select(Phone.id, Phone.state).where(Phone.phone_system_id == ps.id)).all()
    # A failed enrollment of a phone that is already removed is history, not work in progress: a removal that failed once (GDMS's rate limit) and was
    # pressed again leaves its first record behind. Anything still waiting or running blocks, and so does any enrollment of a phone not yet removed.
    pending = {p: state for p, state in phones}
    waiting = [e for e, ph, st in s.execute(select(Enrollment.id, Enrollment.phone_id, Enrollment.state).where(
        Enrollment.phone_id.in_(list(pending)))).all() if st != "done" and not (st == "failed" and pending[ph] == "removed")] if pending else []
    if waiting or any(state != "removed" for state in pending.values()):
        raise SystemExit("this phone system still has phones (or a phone being added or removed): remove its phones first")
    on_gateway = None
    if service.serves_apps(i):                  # the domain off the gateway first (its devices told to sign out). The phone system is forgotten
        try:                                    # below, so nothing could take the domain off later: a gateway that cannot be told stops the reset
            on_gateway = gateway.delete_phone_system(s, ps, i, gateway.client_for(i, make)) or "deleted"
        except GatewayError as e:
            raise SystemExit(f"the gateway could not be told ({e}); nothing was changed: try again when it answers") from None
        if on_gateway != "deleted":
            raise SystemExit(f"the gateway could not be told ({on_gateway}); nothing was changed: try again when it answers")
    removed = service.remove(s, ps, i, connect) if ps.published_version or service.manifest(s, ps) else 0
    ps.published_version, ps.status, ps.drift, ps.put_back = None, "new", {}, None
    hooks.unpublished(s, ps)                    # links end, devices are signed out, waiting codes are canceled
    gone: Dict[str, int] = {}
    # Every table that has a phone system id (versions, engine rows and secrets, app links, devices, codes, gateway pushes, monitor readings,
    # password rotations, finished phone rows and their enrollments, GDMS records): read from the models, so one added later is not forgotten.
    ids = [p for p, _ in phones]
    if ids:
        gone["enrollment"] = s.execute(delete(Enrollment).where(Enrollment.phone_id.in_(ids))).rowcount
    for table in Base.metadata.sorted_tables:
        if "phone_system_id" in table.c:
            n = s.execute(delete(table).where(table.c.phone_system_id == ps.id)).rowcount
            if n:
                gone[table.name] = n
    # 911 records. A number held through Telnyx has a mirror row (`EmergencyNumber`, carrier "telnyx") that every publish rebuilds from the
    # number's own registration (`emergency.sync_provider_numbers`) and whose "confirmed" also depends on the phone system's carrier override:
    # with no phone system it would claim a state nothing backs (and PhotonVox's alert mail reads unconfirmed rows), so those rows go; the number's
    # registration itself (HeldNumber) stays and the next publish makes the mirror again. The rows of a carrier that is told by email (HTC) and the
    # requests to it are NOT derived: they are what that carrier has on file (or was asked for), and `sync_numbers` compares the next publish
    # with them; deleting them would make a new phone system ask the carrier to add numbers it already has and lose a request in flight.
    gone["emergency_number"] = s.execute(delete(EmergencyNumber).where(EmergencyNumber.tenant_id == ps.tenant_id,
                                                                       EmergencyNumber.carrier.in_(PROVIDER_CARRIERS))).rowcount
    out = {"reset": str(ps.id), "domain": ps.domain_name, "instance": i.name, "engine_rows_removed": removed, "gateway": on_gateway,
           "removed": {k: v for k, v in sorted(gone.items()) if v},
           "kept": {"held_numbers": len(s.execute(select(HeldNumber.number).where(HeldNumber.tenant_id == ps.tenant_id)).all()),
                    "emergency_locations": len(s.execute(select(EmergencyLocation.id).where(EmergencyLocation.tenant_id == ps.tenant_id)).all()),
                    "carrier_override": s.get(PhoneSystemCarrier, ps.tenant_id) is not None}}
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.reset", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, domain=ps.domain_name, instance=str(i.id), engine_rows_removed=removed,
                 gateway=on_gateway, rows_removed=out["removed"])
    s.delete(ps)
    return out


def _instance(s, name: str) -> PbxInstance:
    i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one_or_none()
    if i is None:
        raise SystemExit(f"there is no instance named {name!r}")
    return i


def device_url_problem(url: str, production: bool) -> Optional[str]:
    """Why devices could not be sent to this URL, or None: wss://<host>[:port]/v1/device (calling contract §6.1). Its host is a name or an
    IPv4 address, never an IPv6 one: the browser softphone may reach only the gateways its Content-Security-Policy lists, and a CSP source
    cannot hold an IPv6 address (no brackets in its grammar; web/Dockerfile and web/src/config.ts refuse one, docs/A1-PLAN.md §13.4), so
    no browser could ever call through it. In production a private, loopback or link-local address is refused: Chrome's Local Network
    Access would block a public web page from it (SPIKES §2a)."""
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return "the device URL is not a URL"
    if parts.scheme != "wss" or not parts.hostname or parts.path != "/v1/device" or parts.query or parts.fragment or parts.username or parts.password:
        return "the device URL is wss://<host>[:port]/v1/device"
    if ":" in parts.hostname:            # an IPv6 literal (urlsplit gives it without its brackets)
        return ("the device URL's host must be a name or an IPv4 address: a browser's Content-Security-Policy cannot list an IPv6 address, "
                "so the browser softphone could never reach it")
    if production:
        host = parts.hostname
        try:
            private = not ipaddress.ip_address(host).is_global
        except ValueError:
            private = host == "localhost" or host.endswith(".localhost")
        if private:
            return "in production the device URL must be a public name or address (Chrome's Local Network Access blocks a private one)"
    return None


def _set_gateway(s, name: str, admin_url: str, device_url: str, secret: str, make: gateway.Make) -> Dict[str, Any]:
    """Docs/A1-PLAN.md §8.6: the gateway proved (its signed status, for this instance) before anything is kept; then every phone system there
    is due. The secret is never printed."""
    i = _instance(s, name)
    if len(secret) < 32 or not secret.isprintable():
        raise SystemExit("the gateway's secret (one line of 32 or more characters, no control characters) goes on standard input")
    problem = admin_url_problem(admin_url) or device_url_problem(device_url, settings.environment == "production")
    if problem:
        raise SystemExit(problem)
    try:
        st = make(admin_url, secret).status()
    except GatewayError as e:
        raise SystemExit(f"the gateway did not prove the secret ({e}); nothing was kept") from None
    if st.get("instance_id") != str(i.id):
        raise SystemExit("the gateway at that address serves another instance (its VOX_GATEWAY_INSTANCE_ID is not this instance's id); "
                         "nothing was kept")
    i.gateway = {"kind": "http", "admin_url": admin_url.rstrip("/"), "device_url": device_url}
    i.gateway_secret_sealed = crypto.seal(secret)
    i.gateway_status = {"read_at": registry.iso_ms(utcnow()), "status": st}
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.gateway_set", target_type="pbx_instance",
                 target_id=i.id, admin_url=i.gateway["admin_url"], device_url=device_url, gateway_version=st.get("version"))
    s.flush()
    due = gateway.bump_instance(s, i.id)
    s.commit()
    return {"instance": name, "admin_url": i.gateway["admin_url"], "device_url": device_url, "gateway_version": st.get("version"),
            "phone_systems_due": due}


def _rings(s, ps: PhoneSystem) -> List[Tuple[str, str]]:
    """The published users who ring anything but everywhere: (user key, ring)."""
    return sorted((k, u.ring) for k, u in gateway.published_users(s, ps).items() if u.ring != "everywhere")


def _ring_reset(s, systems: List[Tuple[PhoneSystem, List[Tuple[str, str]]]], connect: service.Connect) -> List[Dict[str, Any]]:
    """Each phone system published again with those users ringing everywhere (the published document with only their `ring` removed; the
    draft patched the same way), while the gateway is still on, so no call goes nowhere in between. Stops at the first that does not publish.
    The caller has checked that none of them is busy (_quiet)."""
    done = []
    for ps, users in systems:
        published = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                              PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = copy.deepcopy(published.document)
        for key, _ring in users:
            doc["users"][key].pop("ring", None)
        draft = copy.deepcopy(ps.draft or {})
        for u in (draft.get("users") or {}).values():
            if u.get("ring", "everywhere") != "everywhere":
                u.pop("ring")
        ps.draft, ps.draft_updated_at = draft, utcnow()
        note = "where calls ring set back to everywhere: the app's gateway is being turned off"
        v = service.queue(s, ps, doc, None, OPERATOR, note)
        s.flush()
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested", tenant_id=ps.tenant_id,
                     target_type="phone_system", target_id=ps.id, version=v.number, note=note, ring_reset=[k for k, _r in users])
        s.commit()
        state = service.publish_version(s, v.id, connect)
        if state != "ready":
            v = s.get(PhoneSystemVersion, v.id)
            raise SystemExit(f"version {v.number} of {ps.domain_name} did not publish ({v.error}); the gateway is still on. Done before it: "
                             f"{json.dumps(done)}")
        done.append({"organization": str(ps.tenant_id), "domain": ps.domain_name, "version": v.number, "users": [k for k, _r in users]})
    return done


def _ringing(s, systems: List[PhoneSystem]) -> List[Tuple[PhoneSystem, List[Tuple[str, str]]]]:
    return [(ps, users) for ps in systems for users in [_rings(s, ps)] if users]


def _quiet(s, systems: List[PhoneSystem], done: List[Dict[str, Any]]) -> None:
    """No version of any phone system on the instance queued or being published: one compiled while the gateway was on could finish after it
    is off, leaving a user who rings only the app with calls that reach nothing (P4's open point; every phone system, not only the ringing)."""
    for ps in systems:
        v = service.busy(s, ps)
        if v is not None:
            raise SystemExit(f"refused: version {v.number} of {ps.domain_name} is still {v.state}; wait for it (or, if a stopped process left "
                             f"it, `recover <organization id>`), then run this again. The gateway is still on"
                             + (f". Done before it: {json.dumps(done)}" if done else ""))


def _gateway_off(s, name: str, reset: bool, connect: service.Connect, make: gateway.Make) -> Tuple[Dict[str, Any], int]:
    """The instance's kill switch (docs/A1-PLAN.md §8.6, §16). A user who rings "app only" keeps a dial string that reaches only the `apps`
    profile, so with the gateway gone their calls would reach nothing, and a phone system with any non-default ring could not be published
    again (`ring_not_available`): refused while one exists, unless `reset-ring` first publishes them ringing everywhere (§9.6, P4's open
    point), and refused while any phone system there has a version queued or being published. Then, in one transaction that holds the
    instance's row (a publish that rings anyone elsewhere checks the gateway under that row's lock as it completes: engine/service.py), the
    checks are made again, every active app device on the instance is signed out (the DELETE below tells each to wipe its key) and the
    gateway's settings are cleared, so nothing pushes to it again; then every domain is deleted from it. A domain the gateway could not be
    reached for is listed: stop the gateway itself then (`systemctl disable --now vox-gateway`). The settings are cleared before the DELETEs
    (§8.6 has them after) so that no push can put a domain back after its DELETE; the cost is that `off` cannot be run again to retry them."""
    i = _instance(s, name)
    if not service.serves_apps(i):
        raise SystemExit("this instance has no gateway")
    systems = s.execute(select(PhoneSystem).where(PhoneSystem.instance_id == i.id).order_by(PhoneSystem.domain_name)).scalars().all()
    _quiet(s, systems, [])
    ringing = _ringing(s, systems)
    if ringing and not reset:
        listed = "; ".join(f"{ps.domain_name} (organization {ps.tenant_id}): " + ", ".join(f"{k} {r}" for k, r in users) for ps, users in ringing)
        raise SystemExit(f"refused: published users ring somewhere other than everywhere, and without the gateway an app-only user's calls reach "
                         f"nothing: {listed}. `set-gateway {name} off reset-ring` publishes each of these phone systems with them ringing "
                         f"everywhere first; to stop app calling at once instead, stop the gateway (systemctl disable --now vox-gateway)")
    reset_done = _ring_reset(s, ringing, connect) if ringing else []
    # The final transaction: the instance's row first, then everything read again (a publish or a reset may have committed since).
    i = s.execute(select(PbxInstance).where(PbxInstance.id == i.id).with_for_update().execution_options(populate_existing=True)).scalar_one()
    if not service.serves_apps(i):
        raise SystemExit("this instance has no gateway (it was turned off meanwhile)")
    systems = s.execute(select(PhoneSystem).where(PhoneSystem.instance_id == i.id).order_by(PhoneSystem.domain_name)
                        .execution_options(populate_existing=True)).scalars().all()
    _quiet(s, systems, reset_done)
    late = _ringing(s, systems)
    if late:
        listed = "; ".join(f"{ps.domain_name}: " + ", ".join(f"{k} {r}" for k, r in users) for ps, users in late)
        raise SystemExit(f"refused: published users ring somewhere other than everywhere again ({listed}); run this again. The gateway is "
                         f"still on" + (f". Done before it: {json.dumps(reset_done)}" if reset_done else ""))
    try:
        client: Any = gateway.client_for(i, make)
    except GatewayError:
        client = None
    was = dict(i.gateway)
    ids = [ps.id for ps in systems]
    signed_out = s.execute(select(AppDevice).where(AppDevice.phone_system_id.in_(ids), AppDevice.revoked_at.is_(None))
                           .order_by(AppDevice.id).with_for_update()).scalars().all()
    gateway.revoke(s, signed_out, "revoked", OPERATOR, "platform")
    i.gateway, i.gateway_secret_sealed, i.gateway_status = {}, "", {}
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.gateway_off", target_type="pbx_instance",
                 target_id=i.id, admin_url=was.get("admin_url"), device_url=was.get("device_url"), devices_signed_out=len(signed_out),
                 ring_reset=[r["domain"] for r in reset_done])
    s.commit()
    deleted: List[str] = []
    not_reached: List[str] = []
    ours = [ps for ps in systems if ps.adoption is None and registry.DOMAIN.fullmatch(ps.domain_name)]
    held: Dict[str, int] = {}
    if client is not None:
        try:
            held = client.revisions()
        except GatewayError:
            held = {}
    for ps in ours:
        failed = gateway.delete_phone_system(s, ps, i, client) if client is not None else "the gateway's settings could not be used"
        (not_reached if failed else deleted).append(ps.domain_name)
    for domain in sorted(set(held) - {ps.domain_name for ps in ours}):     # a domain vox-api does not place there: emptied too
        try:
            client.delete_registry(domain, str(i.id), registry.next_revision(held[domain], utcnow()))
            deleted.append(domain)
        except GatewayError:
            not_reached.append(domain)
    out: Dict[str, Any] = {"instance": name, "devices_signed_out": len(signed_out), "ring_reset": reset_done, "deleted": deleted,
                           "not_reached": not_reached}
    if not_reached:
        out["next"] = "the gateway still holds these domains: stop it on the engine (systemctl disable --now vox-gateway)"
    return out, 1 if not_reached else 0


def _pairing_code(s, out, tenant: str, user_key: str) -> Dict[str, Any]:
    """A code for the harness (docs/A1-PLAN.md §8.6, §12.7), under the route's rules: an active organization, a published user whose line a
    device can use. Refused on a terminal: the code goes to the program reading the pipe, never to someone's screen."""
    from app.routes import devices as device_routes
    if out.isatty():
        raise SystemExit("pairing-code writes a code for a program to read: pipe it; it is never shown on a terminal")
    tid = uuid.UUID(tenant)
    t = s.get(Tenant, tid)
    if t is None or t.status != "active":
        raise SystemExit("the organization is not active: no new pairing codes")
    pub = device_routes._published(s, tid)
    user, line = device_routes._line(pub, user_key)
    if user is None:
        raise SystemExit("that user is not on the published phone system")
    state = devices.line_state(line)
    if state != "ready":
        raise SystemExit(f"a device cannot use that line now: {state}")
    try:
        row, code = device_routes.issue_code(s, pub.ps, user_key, None, OPERATOR,
                                             {"actor_id": None, "actor_label": OPERATOR, "actor_source": "platform", "tenant_id": tid})
    except HTTPException as e:
        raise SystemExit(e.detail["detail"]) from None
    out: Dict[str, Any] = {"id": str(row.id), "user": user_key, "code": devices.show_code(code), "payload": device_routes.pairing_link(code),
                           "expires_at": registry.iso_ms(row.expires_at)}
    api_origin = settings.api_url.strip().rstrip("/")       # no request here to take the origin from: without API_URL the app link is left out
    if api_origin:
        out["app_link"] = device_routes.app_link(code, api_origin, device_routes._device_url(pub) or "")
    return out


def _manage_phones(s, args: List[str], out: Any, client: Any, connect: service.Connect) -> int:
    """`gdms manage-phones <organization> --extension N --dry-run|--apply|--undo|--finalize [--wait S] [--reboot] [--elevator] [--other-line-ready]`: one
    extension, one mode. `--other-line-ready` (an `--apply` that starts a rotation): someone is on site with another line to call 911 with."""
    from app.phones import convert
    usage = ("gdms manage-phones <organization> --extension <N> --dry-run|--apply|--undo|--finalize [--wait <seconds>] [--reboot] [--elevator] "
             "[--other-line-ready]")
    rest, ext, wait, modes, flags = args[1:], None, convert.WAIT_S, [], set()
    while rest:
        a = rest.pop(0)
        if a == "--extension" and rest and rest[0].isdigit():
            ext = rest.pop(0)
        elif a == "--wait" and rest and rest[0].isdigit() and 10 <= int(rest[0]) <= 1800:
            wait = int(rest.pop(0))
        elif a in ("--dry-run", "--apply", "--undo", "--finalize"):
            modes.append(a)
        elif a in ("--reboot", "--elevator", "--other-line-ready"):
            flags.add(a)
        else:
            raise SystemExit(usage)
    if ext is None or len(modes) != 1:
        raise SystemExit(usage)
    ps, mode = _ps(s, args[0]), modes[0]
    kw: Dict[str, Any] = {"client": client, "connect": connect}
    if mode == "--dry-run":
        report, ok = convert.dry_run(s, ps, ext, elevator="--elevator" in flags, wait_s=wait, reboot="--reboot" in flags, **kw), True
    elif mode == "--apply":
        _not_held(ps)
        report = convert.apply(s, ps, ext, elevator="--elevator" in flags, wait_s=wait, reboot="--reboot" in flags, other_line="--other-line-ready" in flags,
                               operator=OPERATOR, **kw)
        ok = report["state"] == "done"
    elif mode == "--undo":
        report = convert.undo(s, ps, ext, wait_s=wait, operator=OPERATOR, **kw)
        ok = report["state"] == "restored" and bool(report.get("phone_registered"))       # exit 1 when the phone was not seen registered again
    else:
        report = convert.finalize(s, ps, ext, OPERATOR)
        ok = report["state"] == "forgotten"
    json.dump(report, out, indent=1, default=str)
    return 0 if ok else 1


def _gdms(s, args: List[str], stdin: Any, out: Any, client_factory: Any, connect: service.Connect = service.connect) -> int:
    """The `gdms` commands. Nothing secret is ever written to `out`."""
    if args == ["set"]:
        env = gdms_credentials.parse_env(stdin.read())
        try:
            if not env.get("GDMS_ORG_ID"):
                # Photon's API user has no default organization, so every call names one (docs/GDMS.md §1): the only one it sees, else say which.
                orgs = client_factory(gdms_credentials.credentials_from_env(env)).org_list()
                if len(orgs) != 1:
                    raise SystemExit(f"not stored: the account sees {len(orgs)} organizations; put GDMS_ORG_ID in the key file")
                env = {**env, "GDMS_ORG_ID": str(orgs[0]["id"])}
            row, _token = gdms_credentials.store(s, env)
        except gdms_credentials.CredentialError as e:
            raise SystemExit(f"not stored: {e}") from None
        s.flush()
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.connected", target_type="gdms_connection",
                     target_id=row.id, host=row.host, org_id=row.org_id)
        s.commit()
        json.dump({"stored": True, "host": row.host, "org_id": row.org_id, "root_site_id": row.root_site_id,
                   "key_file": gdms_credentials.describe(env)}, out, indent=1)
        return 0
    loaded = gdms_credentials.load(s)
    if loaded is None:
        raise SystemExit("GDMS is not connected (gdms set)")
    row, creds = loaded
    if args == ["check"]:
        c = client_factory(creds)
        orgs = c.org_list()
        json.dump({"host": row.host, "token": "ok", "organizations": [{"id": o.get("id"), "name": o.get("organization")} for o in orgs],
                   "sites": len(c.site_list()), "devices": len(c.device_list())}, out, indent=1)
    elif len(args) == 2 and args[0] == "push" and args[1].startswith("https://"):
        token = secrets.token_urlsafe(32)
        client_factory(creds).set_callback(f"{args[1].rstrip('/')}/integrations/gdms/v1/notify/{token}")
        client_factory(creds).subscribe()
        row.notify_token_hash = gdms_credentials.token_hash(token)
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.push_set", target_type="gdms_connection",
                     target_id=row.id, origin=args[1])
        s.commit()
        json.dump({"push": f"{args[1].rstrip('/')}/integrations/gdms/v1/notify/…", "subscribed": ["deviceStatus", "accountStatus"]}, out)
    elif len(args) == 4 and args[0] == "adopt" and args[2].isdigit():
        from app.phones import adopt
        ps = _ps(s, args[1])
        site = s.execute(select(Site).where(Site.id == uuid.UUID(args[3]), Site.tenant_id == ps.tenant_id)).scalar_one_or_none()
        if site is None:
            raise SystemExit("that site is not the organization's")
        try:
            report = adopt.adopt(s, client_factory(creds), row, ps, int(args[2]), site.id, OPERATOR)
        except adopt.AdoptError as e:
            raise SystemExit(f"not adopted: {e}") from None
        s.commit()
        json.dump(report, out, indent=1)
    elif args and args[0] == "manage-phones" and len(args) >= 2:
        return _manage_phones(s, args[1:], out, client_factory(creds), connect)
    elif args and args[0] in ("remove-phone", "reset-probe") and len(args) >= 3:
        from app.phones import operator, retire
        rest, wait = list(args[3:]), retire.RESET_WAIT_S
        if "--reset-timeout" in rest:
            at = rest.index("--reset-timeout")
            try:
                wait = int(rest[at + 1])
            except (IndexError, ValueError):
                raise SystemExit("--reset-timeout takes a number of seconds") from None
            if not retire.RESET_WAIT_MIN <= wait <= retire.RESET_WAIT_MAX:
                raise SystemExit(f"--reset-timeout is {retire.RESET_WAIT_MIN} to {retire.RESET_WAIT_MAX} seconds")
            del rest[at:at + 2]
        if args[0] == "reset-probe":
            if not set(rest) <= {"--dry-run", "--no-wait"}:
                raise SystemExit("gdms reset-probe <organization id> <MAC> [--dry-run] [--reset-timeout <seconds>] [--no-wait]")
            report = operator.reset_probe(s, _ps(s, args[1]), args[2], "--dry-run" in rest, client_factory, wait, "--no-wait" in rest)
        else:
            if not set(rest) <= {"--with-user", "--dry-run", "--no-reset", "--elevator", "--no-wait"}:
                raise SystemExit("gdms remove-phone <organization id> <MAC> [--with-user] [--dry-run] [--reset-timeout <seconds>] [--no-reset] [--no-wait] [--elevator]")
            report = operator.remove_phone(s, _ps(s, args[1]), args[2], "--with-user" in rest, "--dry-run" in rest, client_factory, connect,
                                           no_reset="--no-reset" in rest, reset_wait_s=wait, elevator="--elevator" in rest, no_wait="--no-wait" in rest)
        json.dump(report, out, indent=1, default=str)
    elif args == ["off"]:
        s.delete(row)
        audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="gdms.disconnected", target_type="gdms_connection",
                     target_id=row.id)
        s.commit()
        json.dump({"connected": False}, out)
    else:
        raise SystemExit("gdms set | check | push <https://origin> | adopt <organization> <GDMS site> <site> | remove-phone <organization> <MAC> [--with-user] [--dry-run] [--reset-timeout <s>] [--no-reset] [--no-wait] [--elevator] "
                         "| reset-probe <organization> <MAC> [--dry-run] [--reset-timeout <s>] [--no-wait] | manage-phones <organization> --extension <N> --dry-run|--apply|--undo|--finalize [--other-line-ready] | off")
    return 0


def main(argv: List[str], stdin=sys.stdin, out=sys.stdout, connect: service.Connect = service.connect, agent=None, probe=None,
         make: Optional[gateway.Make] = None, gdms_client=GdmsClient, telnyx_client=TelnyxClient) -> int:
    if not argv:
        out.write(__doc__ or "")
        return 2
    cmd, args = argv[0], argv[1:]
    make = make or HttpGateway
    rc = 0
    with SystemSession() as s:
        if cmd in ENGINE_WRITES and args:
            _not_held(_ps(s, args[0]))
        if cmd == "add-instance":
            name, host, gw = args[:3]
            if args[3:] not in ([], ["simulated"]):
                raise SystemExit("after the gateway: nothing, or `simulated`")
            key, _, gid = gw.partition("=")
            url = stdin.readline().strip()
            if not url.startswith("postgresql+psycopg://"):
                raise SystemExit("the database URL (postgresql+psycopg://…) goes on standard input")
            i = PbxInstance(name=name, hostname=host, region="us-east", role="active", database_url_sealed=crypto.seal(url), agent={"kind": "none"},
                            agent_secret_sealed="", upstreams=[], routing={"national": [key]}, emergency_upstream=key, own_gateways={key: str(uuid.UUID(gid))},
                            simulated=bool(args[3:]))
            s.add(i)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.added", target_type="pbx_instance",
                         target_id=i.id, name=name)
            s.commit()
            json.dump({"instance": str(i.id), "name": name, "own_gateways": i.own_gateways, "simulated": i.simulated}, out)
        elif cmd == "set-agent" and args[1:] == ["off"]:
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            i.agent, i.agent_secret_sealed = {"kind": "none"}, ""
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.agent_off", target_type="pbx_instance",
                         target_id=i.id)
            s.commit()
            json.dump({"instance": args[0], "agent": None}, out)
        elif cmd == "set-agent":
            name, url = args
            secret = stdin.readline().strip()
            if len(secret) < 32 or not url.startswith(("http://", "https://")):
                raise SystemExit("the agent's URL is http(s)://host:port, and its secret (32+ characters) goes on standard input")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            st = (agent or HttpAgent)(url, secret).status()        # reached, and the secret is the agent's: before anything is kept
            i.agent, i.agent_secret_sealed = {"kind": "http", "url": url}, crypto.seal(secret)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.agent_set", target_type="pbx_instance",
                         target_id=i.id, url=url, agent_version=st.get("agent"))
            s.commit()
            json.dump({"instance": name, "agent": url, "agent_version": st.get("agent"), "freeswitch": st.get("freeswitch"),
                       "registrations": st.get("registrations")}, out)
        elif cmd == "set-monitor" and args:
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            keys = {u["key"] for u in i.upstreams or []} | set(i.own_gateways or {})
            monitor, given = monitor_settings(args[1:], i.monitor, keys)
            if given:
                i.monitor = monitor
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.monitor_set",
                             target_type="pbx_instance", target_id=i.id, given=given, monitor=monitor)
                s.commit()
            json.dump({"instance": args[0], "monitor": monitor}, out)
        elif cmd == "set-monitor-db" and len(args) in (1, 2) and args[1:] in ([], ["off"]):
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            if args[1:] == ["off"]:
                i.monitor_database_url_sealed, login = "", None
            else:
                url = _secret_line(stdin, "the monitor's database URL on this engine (postgresql+psycopg://…): ")
                if not url.startswith("postgresql+psycopg://"):
                    raise SystemExit("the database URL (postgresql+psycopg://…) goes on standard input")
                try:                                    # proved before it is kept; a failure is told by its kind only (it may hold the URL)
                    (probe or service.probe_monitor_login)(url)
                    from sqlalchemy.engine import make_url
                    login = make_url(url).username
                except Exception as e:  # noqa: BLE001
                    raise SystemExit(f"the monitor's login did not work ({type(e).__name__}); nothing was kept") from None
                i.monitor_database_url_sealed = crypto.seal(url)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.monitor_login",
                         target_type="pbx_instance", target_id=i.id, login=login or "the instance's own")
            s.commit()
            json.dump({"instance": args[0], "monitor_login": login or "the instance's own"}, out)
        elif cmd == "adopt":
            name, tenant, site, domain = args
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            eng, _agent = connect(i)
            try:
                with eng.connect() as conn:
                    res = takeover.adopt(s, i, uuid.UUID(tenant), uuid.UUID(site), domain, conn)
            finally:
                eng.dispose()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.adopted", tenant_id=uuid.UUID(tenant),
                         target_type="phone_system", target_id=res["phone_system_id"], instance=str(i.id), objects=res["objects"], extras=res["extras"])
            s.commit()
            json.dump(res, out, indent=1)
        elif cmd in ("add-domain", "remove-domain") and len(args) == 1:
            ps = _ps(s, args[0])
            if ps.adoption is not None:
                raise SystemExit("this phone system was taken over in place: its domain is the engine's own, never added or removed")
            _not_busy(s, ps)
            i = s.get(PbxInstance, ps.instance_id)
            eng, agent_ = connect(i)
            try:
                res = (domains.add if cmd == "add-domain" else domains.remove)(eng, agent_, str(ps.domain_uuid), ps.domain_name).as_dict()
            except domains.AddError as e:
                res, rc = e.report.as_dict(), 3 if isinstance(e, domains.Stuck) else 1
            finally:
                eng.dispose()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=f"phone_system.{cmd.replace('-', '_')}", tenant_id=ps.tenant_id,
                         target_type="phone_system", target_id=ps.id, instance=i.name, domain=ps.domain_name, outcome=res["outcome"],
                         reason=res["reason"][:300], backup=(res["backup"] or {}).get("file"), changed_elsewhere=len(res["changed_elsewhere"]))
            s.commit()
            json.dump(res, out, indent=1, default=str)
        elif cmd == "publish":
            tenant, note = args
            ps = _ps(s, tenant)
            _not_busy(s, ps)
            v = service.queue(s, ps, ps.draft, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note)
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            json.dump({"version": v.number, "state": state, "error": v.error, "checks": (v.check or {}).get("results", [])}, out)
        elif cmd == "republish":
            tenant, number, note = args
            ps = _ps(s, tenant)
            old = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                             PhoneSystemVersion.number == int(number))).scalar_one_or_none()
            if old is None:
                raise SystemExit(f"this phone system has no version {number}")
            if old.state not in ("ready", "superseded"):
                # As the API's restore route: only a version that was published and went live is an undo's target (a failed one never did).
                raise SystemExit(f"version {number} is {old.state}, not one that was published: nothing changed")
            _not_busy(s, ps)
            ps.draft, ps.draft_updated_at = old.document, utcnow()                 # the draft too: the next publish does not bring back what was undone
            v = service.queue(s, ps, old.document, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note, again=int(number))
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            json.dump({"version": v.number, "as_version": int(number), "state": state, "error": v.error,
                       "checks": (v.check or {}).get("results", [])}, out)
        elif cmd == "set-format":
            name, kv = args
            key, _, fmt = kv.partition("=")
            if fmt not in ("e164", "nanp10"):
                raise SystemExit("the format is e164 or nanp10")
            i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one()
            i.dial_formats = {**(i.dial_formats or {}), key: fmt}
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.dial_format", target_type="pbx_instance",
                         target_id=i.id, upstream=key, format=fmt)
            s.commit()
            json.dump({"instance": name, "dial_formats": i.dial_formats}, out)
        elif cmd == "protect-unretire" and len(args) >= 2:
            ps = service.lock(s, _ps(s, args[0]))                 # a publish waits for this, or this for it (service.lock)
            if ps.adoption is None:
                raise SystemExit("only a phone system taken over in place retires hand-built dial plans")
            _not_busy(s, ps)
            res = takeover.unretire(s, ps, list(args[1:]))
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.protect_unretire",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, dial_plans=list(args[1:]))
            s.commit()
            json.dump(res, out, indent=1)
        elif cmd in ("readopt", "protect", "protect-apply"):
            ps = service.lock(s, _ps(s, args[0]))                 # a publish waits for this, or this for it (service.lock)
            if cmd != "protect":
                _not_busy(s, ps)
            i = s.get(PbxInstance, ps.instance_id)
            rest, prefix, site, info, directory = [], None, None, None, None
            if cmd != "readopt":
                rest, prefix, site, info, directory = protect_options(list(args[2:] if cmd == "protect" else args[1:]))
            eng, _agent = connect(i)
            try:
                with eng.connect() as conn:
                    if cmd == "readopt":
                        res = takeover.readopt(s, ps, i, conn)
                    elif cmd == "protect":
                        res = takeover.protect_preview(s, ps, i, conn, rest, args[1], prefix, site, info, directory)
                    else:
                        res = takeover.protect_apply(ps, takeover.read_domain(conn, ps.domain_name), rest, prefix, site, info, directory)
            except takeover.TakeoverError as e:
                raise SystemExit(str(e)) from None
            finally:
                eng.dispose()
            if cmd == "protect":
                s.rollback()                        # a dry run: nothing kept
            else:
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=f"phone_system.{cmd.replace('-', '_')}",
                             tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id,
                             **({"retire": rest, **({"outside_prefix": prefix, "site": res["outside_prefix"]["site"]} if prefix else {}),
                                   **({"information": info} if info is not None else {}),
                                   **({"directory_assistance": directory} if directory is not None else {})}
                                if cmd == "protect-apply" else {}))
                s.commit()
            json.dump(res, out, indent=1, default=str)
        elif cmd in ("import-routes", "import-routes-apply", "import-routes-undo") and len(args) >= 2:
            ps = service.lock(s, _ps(s, args[0]))                 # a publish waits for this, or this for it (service.lock)
            if ps.adoption is None:
                raise SystemExit("only a phone system taken over in place has hand-built dial plans to keep")
            _not_busy(s, ps)
            i = s.get(PbxInstance, ps.instance_id)
            if cmd == "import-routes-undo":
                res = takeover.import_routes_undo(s, ps, list(args[1:]))
            else:
                eng, _agent = connect(i)
                try:
                    with eng.connect() as conn:
                        if cmd == "import-routes":
                            res = takeover.import_routes_preview(s, ps, i, conn, list(args[2:]), args[1])
                        else:
                            res = takeover.import_routes_apply(ps, takeover.read_domain(conn, ps.domain_name), list(args[1:]))
                finally:
                    eng.dispose()
            if cmd == "import-routes":
                s.rollback()                        # a dry run: nothing kept
            else:
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=f"phone_system.{cmd.replace('-', '_')}",
                             tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, dial_plans=list(args[1:]))
                s.commit()
            json.dump(res, out, indent=1, default=str)
        elif cmd in ("standard-features", "add-standard-features", "remove-standard-features") and len(args) == 1:
            ps = _ps(s, args[0])
            _not_busy(s, ps)
            i = s.get(PbxInstance, ps.instance_id)
            eng, agent_ = connect(i)
            try:
                if cmd == "standard-features":
                    res = features.preview(eng, agent_, str(ps.domain_uuid), ps.domain_name)
                else:
                    res = (features.add if cmd == "add-standard-features" else features.remove)(eng, agent_, str(ps.domain_uuid),
                                                                                                ps.domain_name).as_dict()
            except domains.AddError as e:
                res, rc = e.report.as_dict(), 3 if isinstance(e, domains.Stuck) else 1
            finally:
                eng.dispose()
            if cmd != "standard-features":
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=f"phone_system.{cmd.replace('-', '_')}",
                             tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, instance=i.name, domain=ps.domain_name,
                             outcome=res["outcome"], reason=res["reason"][:300], backup=(res["backup"] or {}).get("file"),
                             changed_elsewhere=len(res["changed_elsewhere"]))
                s.commit()
            json.dump(res, out, indent=1, default=str)
        elif cmd == "watch-outside" and len(args) == 1:
            ps = service.lock(s, _ps(s, args[0]))                 # it changes the adoption, as import-routes does
            if ps.adoption is None:
                raise SystemExit("only a phone system taken over in place keeps a baseline of what is outside its rows")
            i = s.get(PbxInstance, ps.instance_id)
            eng, _agent = connect(i)
            try:
                with eng.connect() as conn:
                    baseline = service.outside_rows(conn, str(ps.domain_uuid))
            finally:
                eng.dispose()
            ps.adoption = {**ps.adoption, "outside": baseline}
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.watch_outside",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, rows=len(baseline))
            s.commit()
            json.dump({"rows": len(baseline), **{t: sum(k.startswith(t + ":") for k in baseline) for t in service.OUTSIDE}}, out)
        elif cmd == "retention" and not args:
            json.dump(retention.overview(s, utcnow()), out, indent=1)
        elif cmd == "publish-hold" and not args:
            res, rc = _publish_hold(s)
            json.dump(res, out, indent=1)
        elif cmd == "check-911" and len(args) <= 1:
            systems = [_ps(s, args[0])] if args else s.execute(select(PhoneSystem).order_by(PhoneSystem.domain_name)).scalars().all()
            res = {}
            for ps in systems:
                name = ps.domain_name
                if ps.published_version is None:
                    res[name] = {"read": False, "why": "nothing is published", "differs": []}
                    continue
                try:
                    res[name] = service.check_911(s, ps, connect)
                except Exception as e:  # noqa: BLE001 - one engine that does not answer must not hide the others
                    s.rollback()
                    res[name] = {"read": False, "why": f"failed: {type(e).__name__}", "differs": []}
                    rc = 1
                rc = 1 if res[name]["differs"] else rc
            json.dump(res, out, indent=1)
        elif cmd == "drift":
            ps = _ps(s, args[0])
            json.dump(service.check_drift(s, ps, connect), out, indent=1, default=str)
        elif cmd == "set-911":
            tenant, site, key, street, city, state, zip_, note = args
            tid, sid = uuid.UUID(tenant), uuid.UUID(site)
            if s.execute(select(Site).where(Site.id == sid, Site.tenant_id == tid)).scalar_one_or_none() is None:
                raise SystemExit("that site is not the organization's")
            if len(state) != 2 or not zip_.isdigit() or len(zip_) != 5 or not street.strip() or not city.strip() or not note.strip():
                raise SystemExit("the address is <street> <city> <two-letter state> <five-digit zip>, and the note says who confirmed it")
            loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == sid, EmergencyLocation.key == key)).scalar_one_or_none()
            if loc is None:
                loc = EmergencyLocation(tenant_id=tid, site_id=sid, key=key)
                s.add(loc)
            loc.address = {"street": street.strip(), "city": city.strip(), "state": state.upper(), "zip": zip_}
            loc.status, loc.note, loc.validated_by_label, loc.validated_at = "validated", note.strip(), OPERATOR, utcnow()
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="emergency_location.validated", tenant_id=tid,
                         target_type="emergency_location", target_id=loc.id, site=str(sid), key=key, note=note.strip())
            s.commit()
            json.dump({"id": str(loc.id), "site_id": site, "key": key, "address": loc.address, "status": loc.status}, out)
        elif cmd == "confirm-911":
            tenant, number, site, key, note = args
            tid, sid = uuid.UUID(tenant), uuid.UUID(site)
            held = s.get(HeldNumber, number)
            if held is None or held.tenant_id != tid or held.carrier in PROVIDER_CARRIERS:
                raise SystemExit("that number is not the organization's, or its carrier's API confirms it (docs/TELNYX.md)")
            loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == sid, EmergencyLocation.tenant_id == tid, EmergencyLocation.key == key,
                                                            EmergencyLocation.status == "validated")).scalar_one_or_none()
            if loc is None or not note.strip():
                raise SystemExit("the site has no validated 911 address of that name (set-911 makes one), or the note is empty: it says who confirmed it and when")
            row = s.get(EmergencyNumber, number) or EmergencyNumber(number=number)
            ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tid)).scalar_one_or_none()
            if ps is not None and ps.adoption is not None:
                raise SystemExit("this phone system was taken over in place: its 911 records are kept by hand, and PhotonVox does not follow them")
            if row.request_id is not None:
                raise SystemExit("a request to the carrier about this number is open: record its answer on Platform")
            row.tenant_id, row.carrier, row.location_id, row.confirmed_location_id = tid, held.carrier, loc.id, loc.id
            row.status, row.confirmed_at = "confirmed", utcnow()
            s.add(row)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="emergency_number.confirmed", tenant_id=tid,
                         target_type="emergency_number", target_id=number, site=str(sid), key=key, note=note.strip()[:500])
            s.commit()
            json.dump({"number": number, "status": row.status, "address": loc.address}, out)
        elif cmd == "demo" and args[:1] == ["seed"] and len(args) == 2:
            ps = _demo_seed(s, args[1])
            note = "the demo, as written (docs/DEMO.md)"
            v = service.queue(s, ps, ps.draft, None, OPERATOR, note)
            s.flush()
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.publish_requested",
                         tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, note=note, demo=True)
            s.commit()
            state = service.publish_version(s, v.id, connect)
            v = s.get(PhoneSystemVersion, v.id)
            checks = (v.check or {}).get("results", [])
            json.dump({"organization": demo.ORG, "instance": args[1], "domain": ps.domain_name, "version": v.number, "state": state, "error": v.error,
                       "checks": len(checks), "checks_failed": [f"{c['kind']} {c['number']}" for c in checks if not c["ok"]]}, out)
        elif cmd == "demo" and args == ["remove"]:
            res = _demo_remove(s, connect, make)
            s.commit()
            json.dump(res, out)
        elif cmd == "set-gateway" and len(args) in (2, 3) and args[1] == "off" and args[2:] in ([], ["reset-ring"]):
            res, rc = _gateway_off(s, args[0], args[2:] == ["reset-ring"], connect, make)
            json.dump(res, out)
        elif cmd == "set-gateway" and len(args) == 3:
            json.dump(_set_gateway(s, args[0], args[1], args[2], stdin.readline().strip(), make), out)
        elif cmd == "gateway-push" and len(args) == 1:
            ps = _ps(s, args[0])
            if not service.serves_apps(s.get(PbxInstance, ps.instance_id)) or ps.adoption is not None:
                raise SystemExit("this phone system has no gateway registry (its engine has no gateway, or it was taken over in place)")
            gateway.bump(s, ps.id)
            s.commit()
            r = gateway.push(s, ps.id, make)
            rc = 0 if r.ok else 1
            json.dump({"organization": args[0], "domain": r.domain, "revision": r.revision, "pushed": r.ok, "error": r.error}, out)
        elif cmd == "gateway-sweep" and not args:
            json.dump(gateway.sweep(s, make), out, indent=1)
        elif cmd == "gateway-status" and len(args) == 1:
            i = _instance(s, args[0])
            if not service.serves_apps(i):
                raise SystemExit("this instance has no gateway")
            res = {"instance": i.name, "admin_url": i.gateway.get("admin_url"), "device_url": i.gateway.get("device_url")}
            try:
                st = gateway.client_for(i, make).status()
                i.gateway_status = {"read_at": registry.iso_ms(utcnow()), "status": st}
                s.commit()
                res.update(status=st, instance_matches=st.get("instance_id") == str(i.id))
            except GatewayError as e:
                res.update(status=None, error=str(e))
                rc = 1
            res["phone_systems"] = gateway.on_gateway(s, i)
            json.dump(res, out, indent=1)
        elif cmd == "pairing-code" and len(args) == 2:
            json.dump(_pairing_code(s, out, args[0], args[1]), out)
        elif cmd == "set-sip-access" and args:
            i = s.execute(select(PbxInstance).where(PbxInstance.name == args[0])).scalar_one()
            access = dict(i.sip_access or {})
            for kv in args[1:]:
                key, _, value = kv.partition("=")
                if key == "port" and value.isdigit() and 0 < int(value) < 65536:
                    access["port"] = int(value)
                elif key == "transport" and value in ("udp", "tcp", "tls"):
                    access["transport"] = value
                elif key == "outbound_proxy" and (value == "" or SIP_HOST.fullmatch(value)):
                    access["outbound_proxy"] = value or None
                else:
                    raise SystemExit(f"not a setting: {kv!r} (port=<n>, transport=udp|tcp|tls, outbound_proxy=<host[:port]>)")
            if args[1:]:
                i.sip_access = access
                audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="instance.sip_access", target_type="pbx_instance",
                             target_id=i.id, sip_access=access)
                s.commit()
            json.dump({"instance": args[0], "sip_access": access}, out)
        elif cmd == "unpublish" and len(args) == 2:
            ps = _ps(s, args[0])
            i, tenant = s.get(PbxInstance, ps.instance_id), s.get(Tenant, ps.tenant_id)
            if ps.adoption is not None or (tenant is not None and tenant.demo) or args[1] != ps.domain_name:
                raise SystemExit("only a phone system PhotonVox built (not taken over, not the demo), with its domain typed again")
            _not_busy(s, ps)
            on_gateway = None
            if service.serves_apps(i):          # as `demo remove`: the domain off the gateway first (its devices told to sign out)
                try:
                    on_gateway = gateway.delete_phone_system(s, ps, i, gateway.client_for(i, make)) or "deleted"
                except GatewayError as e:
                    on_gateway = str(e)
            removed = service.remove(s, ps, i, connect)
            ps.published_version, ps.status, ps.drift, ps.put_back = None, "new", {}, None
            # Its lines are gone: links end, devices are signed out, waiting codes are canceled (a republish brings none back).
            hooks.unpublished(s, ps)
            audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone_system.unpublished", tenant_id=ps.tenant_id,
                         target_type="phone_system", target_id=ps.id, domain=ps.domain_name, engine_rows_removed=removed, gateway=on_gateway)
            s.commit()
            json.dump({"unpublished": str(ps.id), "domain": ps.domain_name, "instance": i.name, "engine_rows_removed": removed,
                       "gateway": on_gateway}, out)
        elif cmd == "reset-phone-system" and len(args) == 2:
            res = _reset_phone_system(s, args[0], args[1], connect, make)
            s.commit()
            json.dump(res, out)
        elif cmd == "carrier-set" and args[:1] == ["telnyx"]:
            options = _options(args[1:], {"--connection": "photonvox-live-a", "--profile": "photonvox-live-a", "--engine": None})
            key = _secret_line(stdin, "the Telnyx API v2 key: ")
            json.dump(carrier_operate.carrier_set(s, key, options["--connection"], options["--profile"], options["--engine"], telnyx_client), out)
        elif cmd == "carrier-show" and args in ([], ["telnyx"]):
            json.dump(carrier_service.status(s), out, indent=1)
        elif cmd == "carrier-clear" and args == ["telnyx", "--yes"]:
            json.dump(carrier_operate.carrier_clear(s), out)
        elif cmd == "carrier-register-911" and len(args) == 3 and args[0] == "telnyx":
            json.dump(carrier_operate.register_911(s, args[1], args[2], telnyx_client), out)
        elif cmd == "carrier-number-adopt" and len(args) == 2 and args[0] == "telnyx":
            json.dump(carrier_operate.adopt_number(s, args[1], telnyx_client), out)
        elif cmd == "set-own-gateway" and len(args) >= 2:
            flags = [a for a in args[2:] if a.startswith("--")]
            rest = [a for a in args[2:] if not a.startswith("--")]
            if set(flags) - {"--skip-engine-check", "--remove"} or len(rest) > 1 or ("--remove" in flags and (rest or "--skip-engine-check" in flags)):
                raise SystemExit("set-own-gateway <instance> <key> [<gateway id>] [--skip-engine-check], or <instance> <key> --remove")
            json.dump(carrier_operate.set_own_gateway(s, args[0], args[1], rest[0] if rest else None, "--skip-engine-check" in flags, "--remove" in flags,
                                                      connect), out)
        elif cmd == "set-routing" and len(args) in (2, 3) and args[1] in ("telnyx", "clear") and args[2:] in ([], ["--dry-run"]):
            ps = _ps(s, args[0])
            _not_busy(s, ps)
            if args[1] == "clear":
                if args[2:]:
                    raise SystemExit("clear takes no options")
                json.dump(carrier_operate.clear_routing(s, ps), out)
            else:
                json.dump(carrier_operate.set_routing(s, ps, args[1], bool(args[2:])), out, indent=1)
        elif cmd == "show-routing" and len(args) == 1:
            json.dump(carrier_operate.show_routing(s, _ps(s, args[0])), out, indent=1)
        elif cmd == "gdms":
            rc = _gdms(s, args, stdin, out, gdms_client, connect)
        elif cmd == "yealink":
            from app.yealink import operator as yealink_operator
            json.dump(yealink_operator.run(s, args, stdin), out, indent=1)
        elif cmd == "busy":
            out.write(str(len(s.execute(select(PhoneSystemVersion.id).where(PhoneSystemVersion.state.in_(service.BUSY))).all())))
        elif cmd == "recover":
            ps = _ps(s, args[0])
            json.dump({"recovered": service.recover_interrupted(s, 0, ps.id)}, out)
        elif cmd == "show":
            ps = _ps(s, args[0])
            versions = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id).order_by(PhoneSystemVersion.number)).scalars()
            json.dump({"status": ps.status, "domain": ps.domain_name, "published_version": ps.published_version, "adopted": ps.adoption is not None,
                       "versions": [{"number": v.number, "state": v.state, "error": v.error} for v in versions], "drift": ps.drift}, out, indent=1, default=str)
        else:
            out.write(__doc__ or "")
            return 2
    out.write("\n")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
