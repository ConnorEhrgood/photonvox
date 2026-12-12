"""Which kind of device each registration is (app/monitor/classify.py, app/monitor/useragent.py; STEP5-PLAN §3.3, decision 6): the User-Agent
table row by row, the class order, the instance's monitoring settings, and that nothing stored holds an address."""
import pytest

from app.monitor.classify import (CLASSES, FIXED, UA_MAX, Device, MonitorSettings, classify_registration, describe, firmware, ping_state,
                                  scrub)
from app.monitor.useragent import KINDS, TABLE, UserAgent, parse_user_agent

APP_DEVICE = "6f1c2d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f"

# (User-Agent, kind, vendor, model, firmware): one row per pattern in the table, and the forms each vendor sends
UA_ROWS = [
    (f"PhotonVox-Gateway/0.3.1 device={APP_DEVICE}", "app", "PhotonVox", "app", "0.3.1"),
    ("PhotonVox-Gateway/0.3.1", "app", "PhotonVox", "app", "0.3.1"),
    ("Grandstream Wave 1.0.5.3", "soft", "Grandstream", "Wave", "1.0.5.3"),
    ("Grandstream Wave Lite 1.0.1.14", "soft", "Grandstream", "Wave", "1.0.1.14"),
    ("Z 5.6.6 v2.10.20.4", "soft", "Zoiper", "Zoiper", "5.6.6"),
    ("Zoiper rv2.8.106", "soft", "Zoiper", "Zoiper", "2.8.106"),
    ("LinphoneAndroid/4.6.14 (Pixel 6) LinphoneSDK/5.1.64", "soft", "Linphone", "Linphone", "4.6.14"),
    ("Linphone Desktop/5.0.16 (Ubuntu 22.04)", "soft", "Linphone", "Linphone", "5.0.16"),
    ("Linphone", "soft", "Linphone", "Linphone", None),
    ("MicroSIP/3.21.3", "soft", "MicroSIP", "MicroSIP", "3.21.3"),
    ("Bria 6 release 6.5.3 stamp 112233", "soft", "CounterPath", "Bria", "6.5.3"),
    ("Bria iOS release 6.10.2 stamp 1234", "soft", "CounterPath", "Bria", "6.10.2"),
    ("X-Lite release 5.8.3 stamp 102651", "soft", "CounterPath", "X-Lite", "5.8.3"),
    ("Groundwire/7.4.4 (build 1234)", "soft", "Acrobits", "Groundwire", "7.4.4"),
    ("Acrobits Softphone/6.2.1", "soft", "Acrobits", "Softphone", None),
    ("Jitsi2.10.5550Windows 10", "unknown", None, None, None),          # no word break after "Jitsi": not matched
    ("Jitsi 2.10.5550", "soft", "Jitsi", "Jitsi", "2.10.5550"),
    ("3CXPhone for Windows 18.3.1", "soft", "3CX", "3CX", "18.3.1"),
    # review 2026-12-11 (round 2): softphones that read as unknown, so as fixed phones
    ("Telephone 1.6", "soft", "64 Characters", "Telephone", "1.6"),
    ("baresip v2.0.0 (x86_64/Linux)", "soft", "baresip", "baresip", "2.0.0"),
    ("Blink 5.1.7 (MacOSX)", "soft", "AG Projects", "Blink", "5.1.7"),
    ("PhonerLite 3.18", "soft", "PhonerLite", "PhonerLite", "3.18"),
    ("Phoner 3.21", "soft", "PhonerLite", "PhonerLite", "3.21"),
    ("Sipdroid/4.3/Pixel", "soft", "Sipdroid", "Sipdroid", "4.3"),
    ("CSipSimple_mako-23/r2457", "soft", "CSipSimple", "CSipSimple", None),
    ("Jami Daemon 13.4.0 (linux)", "soft", "Jami", "Jami", "13.4.0"),
    ("Twinkle/1.10.2", "soft", "Twinkle", "Twinkle", "1.10.2"),
    ("Grandstream GXP2170 1.0.11.23", "desk", "Grandstream", "GXP2170", "1.0.11.23"),
    ("Grandstream GRP2614 1.0.5.15", "desk", "Grandstream", "GRP2614", "1.0.5.15"),
    ("Grandstream WP820 1.0.7.81", "desk", "Grandstream", "WP820", "1.0.7.81"),
    ("Grandstream DP750 1.0.3.37", "desk", "Grandstream", "DP750", "1.0.3.37"),
    ("Grandstream HT802 1.0.43.11", "desk", "Grandstream", "HT802", "1.0.43.11"),
    ("Grandstream GDS3710 1.0.11.6", "desk", "Grandstream", "GDS3710", "1.0.11.6"),
    ("Yealink SIP-T46U 108.86.0.20", "desk", "Yealink", "T46U", "108.86.0.20"),
    ("Yealink SIP VP59 91.15.0.36", "desk", "Yealink", "VP59", "91.15.0.36"),
    ("Yealink W60B 77.85.0.25", "desk", "Yealink", "W60B", "77.85.0.25"),
    ("PolycomVVX-VVX_450-UA/6.4.3.5018", "desk", "Poly", "VVX 450", "6.4.3.5018"),
    ("PolycomSoundPointIP-SPIP_650-UA/4.0.15.1009", "desk", "Poly", "SPIP 650", "4.0.15.1009"),
    ("PolyEdge-Edge_E450-UA/8.1.0.2316", "desk", "Poly", "Edge E450", "8.1.0.2316"),
    ("Fanvil X4U 2.10.2.6887 0c383e2a0b1c", "desk", "Fanvil", "X4U", "2.10.2.6887"),
    ("Fanvil i10SV 2.12.1", "desk", "Fanvil", "i10SV", "2.12.1"),
    ("snom D785/10.1.54.13", "desk", "Snom", "D785", "10.1.54.13"),
    ("snomPA1/8.7.5.17", "desk", "Snom", "PA1", "8.7.5.17"),
    ("Cisco/SPA504G-7.6.2", "desk", "Cisco", "SPA504G", "7.6.2"),
    ("Linksys/SPA942-6.1.5(a)", "desk", "Cisco", "SPA942", "6.1.5(a)"),
    ("Cisco-CP-8841-3PCC/11.3.7", "desk", "Cisco", "CP-8841", "11.3.7"),
    ("PhotonVox-demo-sim", "unknown", None, None, None),                # the demo's simulated phones: counted as fixed phones
    ("AcmePhone 2000 v1", "unknown", None, None, None),
    ("", "unknown", None, None, None),
]


@pytest.mark.parametrize("ua,kind,vendor,model,firmware", UA_ROWS)
def test_each_user_agent_reads_as_its_kind_vendor_model_and_firmware(ua, kind, vendor, model, firmware):
    got = parse_user_agent(ua)
    assert (got.kind or "unknown", got.vendor, got.model, got.firmware) == (kind, vendor, model, firmware)


def test_every_pattern_in_the_table_has_a_row_and_kinds_are_known():
    for kind, _vendor, _model, pattern in TABLE:
        assert kind in KINDS
        assert any(pattern.match(ua) for ua, *_ in UA_ROWS), pattern.pattern
    assert parse_user_agent(None) == UserAgent(None)


def test_the_app_names_its_device_and_a_softphone_by_a_desk_vendor_is_a_softphone():
    assert parse_user_agent(f"PhotonVox-Gateway/0.3.1 device={APP_DEVICE.upper()}").device == APP_DEVICE
    assert parse_user_agent("PhotonVox-Gateway/0.3.1").device is None
    assert parse_user_agent("Grandstream Wave 1.0.5.3").kind == "soft"          # before Grandstream's desk phones


SETTINGS = MonitorSettings(pinging_profiles=frozenset({"internal"}))
DOORS = {"150"}


def reg(ext="101", agent="Grandstream GXP2170 1.0.11.23", profile="internal", **kw):
    return {"extension": ext, "agent": agent, "profile": profile, "expires_s": 300, "reachable": True, **kw}


@pytest.mark.parametrize("r,cls", [
    (reg(profile="apps"), "app"),                                                     # the app profile wins over a desk User-Agent
    (reg(agent=f"PhotonVox-Gateway/0.3.1 device={APP_DEVICE}"), "app"),
    (reg(ext="150", agent="Grandstream GDS3710 1.0.11.6"), "door"),                   # a door station in the document
    (reg(ext="150", agent="AcmeDoor 2"), "door"),                                     # its extension decides for a desk or unknown device
    (reg(ext="150", agent="Zoiper rv2.8.106"), "soft"),                               # but a softphone there is not the door station
    (reg(agent="Zoiper rv2.8.106"), "soft"),
    (reg(), "desk"),
    (reg(agent="PhotonVox-demo-sim"), "unknown"),
    ({"extension": "101"}, "unknown"),
])
def test_classes_in_order_app_soft_door_desk_unknown(r, cls):
    assert classify_registration(r, SETTINGS, DOORS) == cls
    assert cls in CLASSES and (cls in FIXED) == (cls in ("desk", "door", "unknown"))


def test_describe_keeps_what_the_pane_shows_and_never_an_address():
    d = describe(reg(agent="Yealink SIP-T46U 108.86.0.20 10.1.2.3 fe80::1c2a:3bff:fe4d:5e6f", ping="Unreachable"), SETTINGS, DOORS)
    assert (d.cls, d.vendor, d.model, d.firmware, d.profile, d.ping, d.reachable, d.expires_s) == (
        "desk", "Yealink", "T46U", "108.86.0.20", "internal", "unreachable", True, 300)
    assert d.ua == "Yealink SIP-T46U 108.86.0.20 … …"            # the firmware stays; the addresses go
    assert d.fixed and d.to_json() == {"class": "desk", "vendor": "Yealink", "model": "T46U", "firmware": "108.86.0.20", "profile": "internal",
                                       "ping": "unreachable", "expires_s": 300, "ua": "Yealink SIP-T46U 108.86.0.20 … …"}
    app = describe(reg(agent=f"PhotonVox-Gateway/0.3.1 device={APP_DEVICE}"), SETTINGS, DOORS)
    assert app.to_json()["device"] == APP_DEVICE and not app.fixed
    odd = describe({"extension": "101", "expires_s": True, "reachable": "yes", "agent": "x" * 200}, SETTINGS, DOORS)
    assert (odd.expires_s, odd.reachable, odd.ping, odd.profile, len(odd.ua)) == (None, None, None, "", 80)


@pytest.mark.parametrize("value,want", [("Reachable", "reachable"), (" UNREACHABLE ", "unreachable"), ("other", "other"),
                                        ("Trying", "other"), (None, None), (True, None)])
def test_the_three_way_ping_is_read_and_anything_else_is_other(value, want):
    assert ping_state({} if value is None else {"ping": value}) == want


@pytest.mark.parametrize("ua,keep,stored", [
    ("Asterisk 18.2.0 192.0.2.10:5060", None, "Asterisk 18.2.0 …:5060"),
    ("phone 2001:db8::7 mac 00:15:65:aa:bb:cc", None, "phone … mac …"),
    ("Grandstream GXP2170 1.0.11.23", "1.0.11.23", "Grandstream GXP2170 1.0.11.23"),
    ("build 12:30", None, "build 12:30"),
    (None, None, ""),
    # letters or "_" right before an address, or a "." right after it, do not protect it (review, 2026-12-11)
    ("Dev_192.168.1.20", None, "Dev_…"),
    ("Yealink SIP-T46U 108.86.0.20 ip192.168.1.5", "108.86.0.20", "Yealink SIP-T46U 108.86.0.20 ip…"),
    ("MyPhone v2 at 192.168.1.50.", None, "MyPhone v2 at …."),
    ("phone ip2001:db8::42", None, "phone ip…"),
    ("ver 1.2.3.4.5", None, "ver 1.2.3.4.5"),                                   # five numbers: a version, not an address
    ("Z 5.6.6 v2.10.20.4", "5.6.6", "Z 5.6.6 v…"),                              # shaped like one: blanked to be safe
    # MACs: colon, dash and bare (Fanvil sends its own); a UUID's last group is not one
    ("Fanvil X4U 2.10.2.6887 0c383e2a0b1c", "2.10.2.6887", "Fanvil X4U 2.10.2.6887 …"),
    ("Dev 00-15-65-AA-BB-CC", None, "Dev …"),
    ("PhotonVox-Gateway/0.3.1 device=6f1c2d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f", "0.3.1",
     "PhotonVox-Gateway/0.3.1 device=6f1c2d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f"),
    # what vox-agent's 80-character cut leaves of an address at the end
    ("x" * 70 + " 203.0.113.99", None, "x" * 70 + " …"),
    ("x" * 72 + " 2001:db8::1", None, "x" * 72 + " …"),
    ("x" * 76 + " 1.2", None, "x" * 76 + " …"),
    ("x" * 60 + " 203.0.113", None, "x" * 60 + " 203.0.113"),                   # shorter than the cut: a version, kept
])
def test_scrub_blanks_ipv4_ipv6_and_mac_but_keeps_versions(ua, keep, stored):
    assert scrub(ua, keep) == stored
    assert len(scrub(ua, keep)) <= UA_MAX


@pytest.mark.parametrize("vendor,found,kept", [
    ("Yealink", "108.86.0.20", "108.86.0.20"), ("Grandstream", "1.0.11.23", "1.0.11.23"), ("Snom", "10.1.54.13", "10.1.54.13"),
    ("Fanvil", "203.0.113.9", None),                                            # never shaped so: it may be an address
    (None, "203.0.113.9", None), ("Fanvil", "2.12.1", "2.12.1"), ("Poly", "6.4.3.5018", "6.4.3.5018"), ("Fanvil", None, None),
    ("Fanvil", "001a2b3c4d5f", None), ("Grandstream", "00-1a-2b-3c-4d-5e", None),   # a MAC read where a firmware was looked for
])
def test_an_ip_shaped_firmware_is_kept_only_for_vendors_whose_firmware_is(vendor, found, kept):
    assert firmware(vendor, found) == kept


def test_describe_drops_an_ip_shaped_firmware_from_a_vendor_whose_firmware_never_is():
    d = describe(reg(agent="Fanvil X4 203.0.113.9"), SETTINGS, DOORS)
    assert (d.vendor, d.model, d.firmware, d.ua) == ("Fanvil", "X4", None, "Fanvil X4 …")
    d = describe(reg(agent="Fanvil X4U 001a2b3c4d5f"), SETTINGS, DOORS)                # no firmware sent, only its MAC
    assert (d.vendor, d.model, d.firmware, d.ua) == ("Fanvil", "X4U", None, "Fanvil X4U …")


def test_settings_from_stored_json_with_defaults_and_bad_values():
    assert MonitorSettings.from_json(None) == MonitorSettings()
    d = MonitorSettings()
    assert (d.pinging_profiles, d.app_profiles, d.required_profiles, d.live_every_s, d.trunk_profiles) == (
        frozenset(), frozenset({"apps"}), frozenset({"internal"}), 15, ())
    s = MonitorSettings.from_json({"pinging_profiles": ["internal", "Bad Name", 7], "trunk_profiles": {"htc": "htc", "x y": "k", "ext": ""},
                                   "app_profiles": ["apps", "apps2"], "required_profiles": ["internal", "htc"], "live_every_s": 5})
    assert (s.pinging_profiles, s.trunk_profiles, s.app_profiles, s.required_profiles, s.live_every_s) == (
        frozenset({"internal"}), (("htc", "htc"),), frozenset({"apps", "apps2"}), frozenset({"internal", "htc"}), 10)
    bad = MonitorSettings.from_json({"pinging_profiles": "internal", "trunk_profiles": ["htc"], "app_profiles": "apps",
                                     "required_profiles": None, "live_every_s": True})
    assert bad == MonitorSettings()
    assert MonitorSettings.from_json({"live_every_s": 30}).live_every_s == 30
    assert MonitorSettings.from_json({"live_every_s": 90}).live_every_s == 30      # never as slow as STALE_AFTER_S: phones would flap
    assert MonitorSettings.from_json(s.to_json()) == s
    assert s.to_json()["trunk_profiles"] == {"htc": "htc"}


def test_a_device_defaults_to_nothing_known():
    d = Device("unknown")
    assert d.fixed and d.to_json() == {"class": "unknown", "vendor": None, "model": None, "firmware": None, "profile": "", "ping": None,
                                       "expires_s": None, "ua": ""}
