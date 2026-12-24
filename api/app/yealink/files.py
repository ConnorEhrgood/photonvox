"""A Yealink phone's settings files, written. Pure: no clock, no network, no database. CRITICAL module (100% branch coverage): what it writes decides
whose line a phone is on, that 911 is dialed like any other call, and which file holds a password.

A phone asks for `<mac>.boot`, then for the one file that names, `<mac>.cfg` (docs/YEALINK.md, section 4). There are three kinds of that file:
- `settings`: the phone's line and everything PhotonVox decides about it. The only one with a SIP password in it;
- `cleared`:  for a phone that was removed: no account, and it forgets PhotonVox's address, so it can go to somebody else;
- `handover`: for a phone the previous provider points at a site's move address: only where its own files are, and with what name and password.

**The boot file's `overwrite_mode`** (administrator guide V85.1, "Boot File Attributes"): 1 means that a setting left empty, or not named at all, goes back
to the factory's. That is what cleans out a previous provider's accounts, dial rules and buttons, and what makes `cleared` clear. 0 means that whatever isn't
named stays: only for `handover`, so the phone goes on working with the old provider until it has loaded ours. (Settings that begin with `static.` always stay
until they are named, so the ones that matter are named here.)
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from app.yealink import buttons as layout
from app.yealink import catalog
from app.yealink.buttons import VOICEMAIL_CODE, Button, Setting, shown

FIRST_LINE = "#!version:1.0.0.1"        # the phone doesn't read a file without it
MAX_VALUE = 511                         # the longest value of any setting used here (an address)
MAX_PASSWORD = 99                       # of an account
TRANSPORTS = {"udp": 0, "tcp": 1, "tls": 2}
CODECS = ("g722", "pcmu", "pcma")       # what the engine offers its desk phones (global_codec_prefs), in its order; every other one is switched off
OTHER_CODECS = ("g729", "g729ab", "g726_16", "g726_24", "g726_32", "g726_40", "g723_53", "g723_63", "opus", "ilbc_15_2kpbs", "ilbc_13_33kpbs")
REGISTER_EVERY_S = 300                  # a password that stopped working is refused at the next one, so this is also how long a removed phone can still be called
CHECK_FROM, CHECK_TO = "02:00", "04:00"  # each phone looks for new settings every night at a time of its own between these, and whenever it starts
DIAL_RULES = 10                         # how many of a previous provider's rules of each kind are emptied by name, beside what overwrite_mode does
# Time zones by the phone's own names for them. The phone then changes its clock by itself.
ZONES: Dict[str, Tuple[str, str]] = {
    **{z: ("-5", "United States-Eastern Time") for z in ("America/New_York", "America/Detroit", "America/Kentucky/Louisville", "America/Indiana/Indianapolis",
                                                         "America/Toronto", "US/Eastern")},
    **{z: ("-6", "United States-Central Time") for z in ("America/Chicago", "America/Menominee", "America/Indiana/Knox", "America/Winnipeg", "US/Central")},
    **{z: ("-7", "United States-Mountain Time") for z in ("America/Denver", "America/Boise", "America/Edmonton", "US/Mountain")},
    **{z: ("-8", "United States-Pacific Time") for z in ("America/Los_Angeles", "America/Vancouver", "US/Pacific")},
    **{z: ("-9", "United States-Alaska Time") for z in ("America/Anchorage", "America/Juneau", "US/Alaska")},
}
MAC = re.compile(r"^[0-9a-f]{12}$")
FILE = re.compile(r"^([0-9A-Fa-f]{12})\.(boot|cfg)$")
HOST = re.compile(r"^(?P<host>[A-Za-z0-9.-]{1,253})(?::(?P<port>\d{1,5}))?$")


class FileError(ValueError):
    """Something PhotonVox can't write into a phone's file. The message never holds a password."""


@dataclass(frozen=True)
class Home:
    """Where a phone's own files are, and what it shows there."""
    url: str
    username: str
    password: str


@dataclass(frozen=True)
class Line:
    """The extension the phone is on, and how it reaches the engine (the instance's `sip_access`, as GDMS's SIP server has it)."""
    extension: str
    name: str
    password: str
    server: str                         # the phone system's SIP domain
    port: int = 5060
    transport: str = "udp"
    proxy: str = ""                     # the engine's own name, `host[:port]`
    voicemail: bool = True


@dataclass(frozen=True)
class Phone:
    mac: str                            # 12 hex digits, any case
    home: Home
    admin_password: str
    model: str = ""                     # as it calls itself; "" when it never said
    timezone: str = "America/New_York"
    line: Optional[Line] = None         # None: nobody's phone yet
    buttons: Sequence[Button] = ()
    firmware_url: str = ""              # a newer firmware staff chose for its family; "": it keeps what it has


# ---- writing ----

def _clean(name: str, value: str) -> str:
    """One setting's value on one line: a line break in it would be a second setting. What people type is made one line before (buttons.py `shown`), so what is
    refused here is an address or a password that no phone could use."""
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in value):
        raise FileError(f"{name} holds a character a phone's file can't")
    if len(value) > MAX_VALUE:
        raise FileError(f"{name} is too long for a phone")
    return value.strip()


def render(settings: Iterable[Setting]) -> str:
    return "\n".join([FIRST_LINE] + [f"{k} = {_clean(k, v)}".rstrip() for k, v in settings]) + "\n"


def mac_name(mac: str) -> str:
    """The MAC as the phone writes it in a file's name: lower case, no separators."""
    m = mac.lower()
    if not MAC.fullmatch(m):
        raise FileError("not a MAC address")
    return m


def boot(mac: str, overwrite: bool = True) -> str:
    return "\n".join([FIRST_LINE, f'include:config "{mac_name(mac)}.cfg"', f"overwrite_mode = {int(overwrite)}"]) + "\n"


def asked_for(name: str) -> Optional[Tuple[str, str]]:
    """(the MAC in upper case, "boot" or "cfg") of a file's name, or None: the phones' other names (y000000000000.boot, a -local.cfg) have no file here."""
    m = FILE.fullmatch(name or "")
    return (m[1].upper(), m[2]) if m else None


# ---- the parts ----

def _where(home: Home) -> List[Setting]:
    """Where the phone looks for its settings. Its own network can't point it elsewhere: what a router says (DHCP) and what anything in the building
    announces (PnP) both come before the stored address, unless they are switched off."""
    return [
        ("static.auto_provision.server.url", home.url), ("static.auto_provision.server.username", home.username),
        ("static.auto_provision.server.password", home.password),
        ("static.auto_provision.dhcp_option.enable", "0"), ("static.auto_provision.pnp_enable", "0"),
        ("static.auto_provision.power_on", "1"),
    ]


def _nightly() -> List[Setting]:
    return [
        ("static.auto_provision.repeat.enable", "0"), ("static.auto_provision.weekly.enable", "1"), ("static.auto_provision.weekly_upgrade_interval", "0"),
        ("static.auto_provision.weekly.dayofweek", "0123456"), ("static.auto_provision.weekly.begin_time", CHECK_FROM),
        ("static.auto_provision.weekly.end_time", CHECK_TO), ("static.auto_provision.inactivity_time_expire", "0"),
        ("static.auto_provision.reboot_force.enable", "0"), ("static.auto_provision.custom.sync", "0"),
    ]


def _security(admin_password: str) -> List[Setting]:
    """The certificate of PhotonVox's file server and of the engine is checked, name included (the phone checks no name by default). The phone's web page
    takes HTTPS only and a password of its own. A factory reset always works from the phone itself: PhotonVox locks nobody out of their own phone."""
    return [
        ("static.security.trust_certificates", "1"), ("static.security.cn_validation", "1"), ("static.security.ca_cert", "2"),
        ("static.auto_provision.update_file_mode", "0"),
        ("static.security.user_password", f"admin:{admin_password}"), ("static.security.user_password", f"user:{admin_password}"),
        ("static.wui.http_enable", "0"), ("static.wui.https_enable", "1"),
        ("features.direct_ip_call_enable", "0"), ("sip.trust_ctrl", "1"), ("features.action_uri.enable", "0"), ("sip.notify_reboot_enable", "0"),
        ("features.reset_by_long_press_enable", "1"), ("features.factory_pwd_enable", "0"),
    ]


def _emergency() -> List[Setting]:
    """911 and 933 are ordinary calls to the phone: they go out on its line, and the engine's locked emergency route takes them from there with the site's
    address, exactly as for every other phone. So nothing on the phone may send them anywhere else (Yealink's own emergency routing is off) or rewrite them (a
    previous provider's dial rules are emptied by name as well), and they work on a phone somebody locked."""
    rules: List[Setting] = []
    for n in range(1, DIAL_RULES + 1):
        rules += [(f"dialplan.replace.prefix.{n}", ""), (f"dialplan.replace.replace.{n}", ""), (f"dialplan.dialnow.rule.{n}", ""),
                  (f"dialplan.block_out.number.{n}", "")]
    return [
        ("dialplan.emergency.enable", "0"), ("dialplan.digitmap.enable", "0"), ("account.1.dialplan.digitmap.enable", "0"), ("dialplan.area_code.code", ""),
        *rules, ("phone_setting.phone_lock.enable", "0"), ("phone_setting.emergency.number", "911,933"),
    ]


def _offset(hours: float) -> str:
    """An offset as Yealink writes one: -5, 0, +5:30."""
    minutes = round(abs(hours) * 60)
    text = f"{minutes // 60}" + (f":{minutes % 60:02d}" if minutes % 60 else "")
    return text if text == "0" else ("-" if hours < 0 else "+") + text


def _time(timezone: str, now: datetime) -> List[Setting]:
    """The site's time. A zone the phone knows by name changes its clock by itself; any other gets today's offset, which the next night's look renews."""
    zone, name = ZONES.get(timezone, ("", ""))
    if not name:
        try:
            utc = now.astimezone(ZoneInfo(timezone)).utcoffset()
        except (KeyError, ValueError, OSError):
            raise FileError("the site's time zone isn't one PhotonVox knows") from None
        zone = _offset(utc.total_seconds() / 3600)            # type: ignore[union-attr]
    return [
        ("local_time.time_zone", zone), ("local_time.summer_time", "2" if name else "0"), ("local_time.time_zone_name", name),
        ("local_time.ntp_server1", "pool.ntp.org"), ("local_time.ntp_server2", "time.cloudflare.com"), ("local_time.time_format", "0"), ("local_time.date_format", "4"),
        ("lang.gui", "English"), ("lang.wui", "English"),
    ]


def _account(line: Optional[Line]) -> List[Setting]:
    if line is None:
        return [("account.1.enable", "0"), ("account.1.label", ""), ("account.1.display_name", ""), ("account.1.auth_name", ""), ("account.1.user_name", ""),
                ("account.1.password", "")]
    if not line.password or len(line.password) > MAX_PASSWORD or line.password != line.password.strip():
        raise FileError("the extension's password can't be written into a phone")
    proxy = HOST.fullmatch(line.proxy) if line.proxy else None
    if line.proxy and proxy is None:
        raise FileError("the engine's address for phones isn't a name")
    transport, name = TRANSPORTS.get(line.transport.lower(), 0), shown(line.name)
    out = [
        ("account.1.enable", "1"), ("account.1.label", shown(f"{line.extension} {name}")),
        # This one goes into every call the phone places, 911 among them, between quotation marks: it has none of its own.
        ("account.1.display_name", name.replace('"', "'").replace("\\", "") or line.extension),
        ("account.1.auth_name", line.extension), ("account.1.user_name", line.extension), ("account.1.password", line.password),
        ("account.1.sip_server.1.address", line.server), ("account.1.sip_server.1.port", str(line.port)),
        ("account.1.sip_server.1.transport_type", str(transport)), ("account.1.sip_server.1.expires", str(REGISTER_EVERY_S)), ("account.1.sip_server.2.address", ""),
        ("account.1.outbound_proxy_enable", "1" if proxy else "0"), ("account.1.outbound_proxy.1.address", proxy["host"] if proxy else ""),
        ("account.1.outbound_proxy.1.port", (proxy["port"] or str(line.port)) if proxy else ""),
        # Encrypted audio only makes sense where the signaling that carries its key is encrypted too; then it is offered, never forced.
        ("account.1.srtp_encryption", "1" if transport == TRANSPORTS["tls"] else "0"),
        ("account.1.nat.udp_update_enable", "1"), ("account.1.nat.udp_update_time", "30"), ("account.1.nat.rport", "1"), ("account.1.dtmf.type", "1"),
    ]
    for n, codec in enumerate(CODECS, 1):
        out += [(f"account.1.codec.{codec}.enable", "1"), (f"account.1.codec.{codec}.priority", str(n))]
    out += [(f"account.1.codec.{codec}.enable", "0") for codec in OTHER_CODECS]
    box = VOICEMAIL_CODE if line.voicemail else ""
    return out + [("voice_mail.number.1", box), ("account.1.display_mwi.enable", "1" if box else "0"), ("account.1.subscribe_mwi", "0")]


def _calls() -> List[Setting]:
    """A page or an intercom call is answered by itself, on the speaker, with a tone first and never over a call. A button pressed during a call hands the
    call over without waiting for an answer."""
    return [("features.intercom.allow", "1"), ("features.intercom.mute", "0"), ("features.intercom.tone", "1"), ("features.intercom.barge", "0"),
            ("transfer.dsskey_deal_type", "2"), ("transfer.blind_tran_on_hook_enable", "1"), ("transfer.on_hook_trans_enable", "1")]


# ---- the three files ----

def settings(p: Phone, now: datetime) -> str:
    """The phone's own settings. FileError when something in them can't be written, ButtonError for a button that doesn't fit this model."""
    model = catalog.of(p.model)
    out = _where(p.home) + _nightly() + _security(p.admin_password) + _emergency() + _time(p.timezone, now) + _account(p.line) + _calls()
    for n in range(2, model.accounts + 1):
        out += [(f"account.{n}.enable", "0"), (f"account.{n}.user_name", ""), (f"account.{n}.password", "")]
    out += layout.lines(model, p.buttons)
    out.append(("static.firmware.url", p.firmware_url))
    return render(out)


def cleared() -> str:
    """A removed phone: no line, no buttons (overwrite_mode takes everything else back to the factory's), its web page back to the factory's password, and no
    address: from then on it belongs to whoever has it. Holds nothing secret."""
    return render([
        ("account.1.enable", "0"), ("account.1.auth_name", ""), ("account.1.user_name", ""), ("account.1.password", ""), ("account.1.label", ""),
        ("static.security.user_password", "admin:admin"), ("static.security.user_password", "user:user"),
        ("static.auto_provision.weekly.enable", "0"), ("static.auto_provision.dhcp_option.enable", "1"), ("static.auto_provision.pnp_enable", "1"),
        ("static.auto_provision.server.url", ""), ("static.auto_provision.server.username", ""), ("static.auto_provision.server.password", ""),
    ])


def handover(home: Home) -> str:
    """Only where the phone's own files are. It restarts once, and starts with those."""
    return render(_where(home) + [("static.auto_provision.update_file_mode", "0"), ("static.auto_provision.reboot_force.enable", "1")])
