"""A Yealink phone's files (app/yealink/files.py; docs/YEALINK.md section 4), and what they say for each model Citizens Fiber's customers have and the newer
ones. The whole file of four models is kept in tests/golden/yealink (REGOLD=1 writes them again: look at the difference before you commit it)."""
import os
import pathlib
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.yealink import catalog, files
from app.yealink.buttons import Button

GOLDEN = pathlib.Path(__file__).resolve().parents[1] / "golden" / "yealink"
NOW = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
HOME = files.Home("https://phones.example/provision/yealink/v1/TOKEN/", "phoneuser", "phonepass")
LINE = files.Line("101", "Ada Front", "s3cret-SIP-password", "cedar.example.net", 5060, "udp", "sip-a.example.net:5060")
PHONE = files.Phone("001565ABCDEF", HOME, "adminpass", model="T46S", line=LINE)


def read(text):
    """The file as the phone reads it: the last value of a name counts."""
    first, *rest = text.splitlines()
    assert first == "#!version:1.0.0.1" and text.endswith("\n")
    out = {}
    for row in rest:
        name, eq, value = row.partition(" =")
        assert eq and name == name.strip() and " " not in name, row
        out[name] = value.strip()
    return out


def settings(now=NOW, **over):
    return read(files.settings(replace(PHONE, **over), now))


@pytest.mark.parametrize("model", ["T42S", "T46S", "T48S", "CP960", "T46U", "T54W"])
def test_a_models_whole_file_is_the_one_that_was_looked_at(model):
    buttons = (Button("watch", "102", "Ben Office"), Button("dial", "7245550100", "Supplier")) if catalog.of(model).keys else ()
    text = files.settings(replace(PHONE, model=model, buttons=buttons), NOW)
    path = GOLDEN / f"{model}.cfg"
    if os.environ.get("REGOLD"):
        path.write_text(text)
    assert text == path.read_text()


@pytest.mark.parametrize("model", sorted(catalog.MODELS))
def test_every_model_gets_its_line_911_and_nothing_of_a_previous_provider(model):
    s, m = settings(model=model), catalog.of(model)
    assert (s["account.1.enable"], s["account.1.user_name"], s["account.1.auth_name"], s["account.1.password"]) == ("1", "101", "101", "s3cret-SIP-password")
    assert (s["account.1.label"], s["account.1.display_name"]) == ("101 Ada Front", "Ada Front")
    assert [s[f"account.{n}.enable"] for n in range(2, m.accounts + 1)] == ["0"] * (m.accounts - 1) and f"account.{m.accounts + 1}.enable" not in s
    assert sum(k.startswith("linekey.") and k.endswith(".type") for k in s) == m.keys
    # 911 is an ordinary call on this line, whatever was on the phone before.
    assert s["dialplan.emergency.enable"] == s["dialplan.digitmap.enable"] == s["account.1.dialplan.digitmap.enable"] == s["phone_setting.phone_lock.enable"] == "0"
    assert all(s[f"dialplan.{k}.{n}"] == "" for k in ("replace.prefix", "replace.replace", "dialnow.rule", "block_out.number") for n in range(1, 11))
    assert s["dialplan.area_code.code"] == "" and s["phone_setting.emergency.number"] == "911,933"


def test_how_the_phone_reaches_the_engine():
    s = settings()
    assert (s["account.1.sip_server.1.address"], s["account.1.sip_server.1.port"], s["account.1.sip_server.1.transport_type"]) == ("cedar.example.net", "5060", "0")
    assert (s["account.1.outbound_proxy_enable"], s["account.1.outbound_proxy.1.address"], s["account.1.outbound_proxy.1.port"]) == ("1", "sip-a.example.net", "5060")
    assert s["account.1.srtp_encryption"] == "0" and s["account.1.sip_server.1.expires"] == "300"
    s = settings(line=replace(LINE, transport="TLS", port=5061, proxy="sip-a.example.net"))
    assert (s["account.1.sip_server.1.transport_type"], s["account.1.outbound_proxy.1.port"], s["account.1.srtp_encryption"]) == ("2", "5061", "1")
    assert s["static.security.trust_certificates"] == s["static.security.cn_validation"] == "1"
    s = settings(line=replace(LINE, proxy=""))
    assert (s["account.1.outbound_proxy_enable"], s["account.1.outbound_proxy.1.address"], s["account.1.outbound_proxy.1.port"]) == ("0", "", "")


def test_the_codecs_are_the_engines_in_its_order():
    s = settings()
    on = sorted((s[f"account.1.codec.{c}.priority"], c) for c in ("g722", "pcmu", "pcma"))
    assert on == [("1", "g722"), ("2", "pcmu"), ("3", "pcma")]
    assert sorted(k.split(".")[3] for k, v in s.items() if k.startswith("account.1.codec.") and k.endswith(".enable") and v == "1") == ["g722", "pcma", "pcmu"]


def test_voicemail_and_none():
    assert settings()["voice_mail.number.1"] == "*97"
    s = settings(line=replace(LINE, voicemail=False))
    assert (s["voice_mail.number.1"], s["account.1.display_mwi.enable"]) == ("", "0")


def test_a_phone_for_nobody_has_no_line_and_keeps_its_address():
    s = settings(line=None)
    assert (s["account.1.enable"], s["account.1.user_name"], s["account.1.password"]) == ("0", "", "") and s["static.auto_provision.server.url"] == HOME.url


def test_where_it_looks_for_settings_and_when():
    s = settings()
    assert (s["static.auto_provision.server.url"], s["static.auto_provision.server.username"], s["static.auto_provision.server.password"]) == (HOME.url, "phoneuser", "phonepass")
    assert s["static.auto_provision.dhcp_option.enable"] == s["static.auto_provision.pnp_enable"] == "0" and s["static.auto_provision.power_on"] == "1"
    assert (s["static.auto_provision.weekly.enable"], s["static.auto_provision.weekly.dayofweek"], s["static.auto_provision.weekly.begin_time"]) == ("1", "0123456", "02:00")


def test_the_phone_is_its_owners():
    """No lock: a factory reset works from the phone itself, without a password."""
    s = settings()
    assert (s["features.reset_by_long_press_enable"], s["features.factory_pwd_enable"]) == ("1", "0")
    text = files.settings(PHONE, NOW)
    assert "static.security.user_password = admin:adminpass\n" in text and "static.security.user_password = user:adminpass\n" in text


@pytest.mark.parametrize("zone, want", [
    ("America/New_York", ("-5", "2", "United States-Eastern Time")), ("America/Chicago", ("-6", "2", "United States-Central Time")),
    ("America/Los_Angeles", ("-8", "2", "United States-Pacific Time")), ("America/Phoenix", ("-7", "0", "")), ("Pacific/Honolulu", ("-10", "0", "")),
    ("Europe/Berlin", ("+1", "0", "")), ("Asia/Kolkata", ("+5:30", "0", "")), ("UTC", ("0", "0", "")), ("America/St_Johns", ("-3:30", "0", "")),
])
def test_the_sites_time(zone, want):
    s = settings(timezone=zone)
    assert (s["local_time.time_zone"], s["local_time.summer_time"], s["local_time.time_zone_name"]) == want


def test_a_zone_the_phone_has_no_name_for_follows_the_season_at_the_next_look():
    assert settings(timezone="Europe/Berlin", now=datetime(2026, 7, 1, tzinfo=timezone.utc))["local_time.time_zone"] == "+2"


def test_a_time_zone_nobody_knows_is_refused():
    with pytest.raises(files.FileError, match="time zone"):
        settings(timezone="Mars/Olympus")


def test_firmware_only_when_one_was_chosen():
    assert settings()["static.firmware.url"] == "" and settings(firmware_url="https://files.example/T46S.rom")["static.firmware.url"] == "https://files.example/T46S.rom"


@pytest.mark.parametrize("over", [
    {"line": replace(LINE, name="Ada\naccount.1.password = x")}, {"line": replace(LINE, name="Ada x")}, {"line": replace(LINE, password="")},
    {"line": replace(LINE, password=" padded ")}, {"line": replace(LINE, password="x" * 100)}, {"line": replace(LINE, password="a\rb")}, {"line": replace(LINE, proxy="a b")},
    {"line": replace(LINE, server="x" * 600)}, {"buttons": (Button("dial", "100", "a\nb"),)},
])
def test_nothing_can_write_a_second_line_into_the_file(over):
    with pytest.raises(files.FileError) as e:
        settings(**over)
    assert "s3cret" not in str(e.value) and "a\rb" not in str(e.value)


def test_a_long_name_is_cut_to_what_the_phone_holds():
    s = settings(line=replace(LINE, name="N" * 100))
    assert len(s["account.1.label"]) == 99 and len(s["account.1.display_name"]) == 99


# ---- the other files ----

def test_the_boot_file_names_one_file_and_says_what_happens_to_the_rest():
    assert files.boot("001565ABCDEF") == '#!version:1.0.0.1\ninclude:config "001565abcdef.cfg"\noverwrite_mode = 1\n'
    assert files.boot("001565abcdef", overwrite=False).endswith("overwrite_mode = 0\n")
    with pytest.raises(files.FileError):
        files.boot("../../etc")


@pytest.mark.parametrize("name, want", [("001565abcdef.cfg", ("001565ABCDEF", "cfg")), ("001565ABCDEF.boot", ("001565ABCDEF", "boot")), ("y000000000000.boot", None),
                                        ("001565abcdef-local.cfg", None), ("001565abcdef.cfg/x", None), ("", None), ("001565abcdef.CFG", None), ("001565abcdef.cfg\n", None)])
def test_the_names_a_phone_may_ask_for(name, want):
    assert files.asked_for(name) == want


def test_a_cleared_phone_holds_nothing_of_ours_and_belongs_to_whoever_has_it():
    s = read(files.cleared())
    assert s["account.1.enable"] == "0" and all(v == "" for k, v in s.items() if k.startswith("account.1.") and k != "account.1.enable")
    assert s["static.auto_provision.server.url"] == s["static.auto_provision.server.password"] == ""
    assert s["static.auto_provision.dhcp_option.enable"] == s["static.auto_provision.pnp_enable"] == "1"
    assert "admin:admin\n" in files.cleared()


def test_the_handover_says_where_the_phones_files_are_and_no_line():
    s = read(files.handover(HOME))
    assert s["static.auto_provision.server.url"] == HOME.url and s["static.auto_provision.server.password"] == "phonepass" and s["static.auto_provision.reboot_force.enable"] == "1"
    assert all(k.startswith("static.auto_provision.") for k in s)
