import uuid

import pytest

from app.config import Settings

GOOD = dict(environment="production", oidc_issuer="https://id.photonind.com", oidc_audience="photonvox", directory_url="https://api.account.photonind.com",
            directory_client_id="pdc_vox", directory_client_secret="s" * 40, directory_notice_secret="n" * 40,
            system_database_url="postgresql+psycopg://vox_system:x@db/photonvox", cors_origins="https://vox.photonind.com",
            secrets_key="k" * 44, oidc_web_client_id="399486252400836611")


def test_a_good_production_configuration_is_safe():
    assert Settings(**GOOD).production_safe() is None


def test_development_is_never_refused():
    assert Settings(environment="development").production_safe() is None


@pytest.mark.parametrize("over,word", [
    ({"oidc_issuer": ""}, "OIDC_ISSUER"),
    ({"oidc_audience": ""}, "OIDC_ISSUER"),
    ({"directory_url": "http://directory"}, "DIRECTORY_URL"),
    ({"directory_client_id": ""}, "DIRECTORY_CLIENT_ID"),
    ({"directory_client_secret": ""}, "DIRECTORY_CLIENT_ID"),
    ({"directory_notice_secret": ""}, "DIRECTORY_NOTICE_SECRET"),
    ({"directory_notice_secret": "short"}, "DIRECTORY_NOTICE_SECRET"),
    ({"system_database_url": ""}, "SYSTEM_DATABASE_URL"),
    ({"secrets_key": ""}, "SECRETS_KEY"),
    ({"oidc_web_client_id": ""}, "OIDC_WEB_CLIENT_ID"),          # audit VOX-A-9 / XP-2
    ({"cors_origins": ""}, "CORS_ORIGINS must list"),
    ({"cors_origins": "http://localhost:5183"}, "https://"),
    ({"mail_sink": "file:/tmp/mail"}, "MAIL_SINK"),                       # STEP5-PLAN §3.7: files instead of email, development only
    ({"monitor_alerts": "on"}, "MONITOR_ALERTS=on needs POSTMARK_TOKEN"),
    ({"yealink_phones": "on"}, "YEALINK_FILES_URL"),                      # docs/YEALINK.md: the files hold passwords, so never without TLS
    ({"yealink_phones": "on", "yealink_files_url": "http://phones.example"}, "YEALINK_FILES_URL"),
])
def test_each_unsafe_production_setting_is_named(over, word):
    assert word in Settings(**{**GOOD, **over}).production_safe()


def test_lists_are_split_and_trimmed():
    s = Settings(cors_origins=" https://a , https://b ,", summary_origins="https://c, ", directory_notice_secret="one, two")
    assert s.cors_list == ["https://a", "https://b"] and s.summary_origin_list == ["https://c"] and s.notice_secrets == ["one", "two"]


def test_the_app_client_ids_are_split_and_trimmed():
    assert Settings(oidc_app_client_ids=" a, ,b ").app_client_ids == ["a", "b"]
    assert Settings().app_client_ids == [] and Settings(oidc_app_client_ids=" , ").app_client_ids == []


def test_the_publish_hold_names_organizations_and_a_bad_entry_stops_the_start():
    a, b = "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40", "6A9E2F14-3B7C-4D18-A5E0-9C4B2D7F1E36"
    s = Settings(**GOOD, publish_hold=f" {a},{b}  {a} ,")
    assert s.held_organizations == {uuid.UUID(a), uuid.UUID(b)} and s.publish_hold_problem() is None and s.production_safe() is None
    assert Settings(**GOOD).held_organizations == frozenset() and Settings(**GOOD).publish_hold_problem() is None
    bad = Settings(**GOOD, publish_hold=f"{a}, hickory")          # it would hold nobody of that name and say nothing
    assert "'hickory' is not one" in bad.production_safe() and bad.held_organizations == {uuid.UUID(a)}
    assert "holds nobody" in Settings(**GOOD, publish_hold=" , ").production_safe() and Settings(**GOOD, publish_hold=" ").production_safe() is None


def test_the_product_key_is_vox():
    assert Settings().directory_product == "vox"


def test_alerts_on_need_a_postmark_token_everywhere_and_off_or_staff_need_nothing():
    assert Settings(**GOOD, monitor_alerts="on", postmark_token="pm").production_safe() is None
    assert Settings(**GOOD, monitor_alerts="staff").production_safe() is None
    assert "POSTMARK_TOKEN" in Settings(monitor_alerts="on").alerts_problem()
    assert Settings(monitor_alerts="on", mail_sink="file:/tmp/mail").alerts_problem() is None     # development: the files are the email
    assert Settings().monitor_alerts == "off" and Settings().alerts_problem() is None


def test_the_monitor_and_the_worker_refuse_to_start_with_alerts_on_and_no_token(monkeypatch):
    from app import worker
    from app.config import settings
    from app.monitor import collector
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    monkeypatch.setattr(settings, "postmark_token", "")
    monkeypatch.setattr(settings, "mail_sink", "")
    for check in (collector.check_config, worker.check_config):
        with pytest.raises(RuntimeError, match="Unsafe alert configuration: MONITOR_ALERTS=on needs POSTMARK_TOKEN"):
            check()
    monkeypatch.setattr(settings, "postmark_token", "pm")
    collector.check_config()
    worker.check_config()


# ---- the PhotonVox app's pairing link: API_URL and GATEWAY_PINS (docs/A3-ANDROID.md "The pairing link") ------------------------------------------

PIN_A = "47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="           # the SHA-256 of the empty string: 32 bytes, 44 characters, a valid pin
PIN_B = "n4bQgYhMfWWaL+qgxVrQFaO/TxsrC4Is0V1sFbDwCgg="


def test_a_gateway_origin_is_compared_in_one_form():
    from app.config import ws_origin
    assert ws_origin("wss://10.10.0.60:8443/v1/device") == "wss://10.10.0.60:8443"
    assert ws_origin("WSS://GW.Example:443/v1/device") == "wss://gw.example" and ws_origin("wss://gw.example/x") == "wss://gw.example"
    assert ws_origin("wss://[2001:db8::1]:8443/v1/device") == "wss://[2001:db8::1]:8443"
    for bad in ("ws://gw.example", "https://gw.example", "gw.example", "", "wss://", "wss://gw.example:99999/x"):
        assert ws_origin(bad) is None


def test_a_pin_is_44_base64_characters_of_32_bytes():
    from app.config import spki_pin_ok
    assert spki_pin_ok(PIN_A) and spki_pin_ok(PIN_B)
    for bad in ("", "short", PIN_A[:-1], PIN_A + "A", "!" * 44, "A" * 44, PIN_A.replace("+", "-")):
        assert not spki_pin_ok(bad), bad


def test_gateway_pins_are_listed_by_gateway_and_a_bad_entry_is_named():
    s = Settings(gateway_pins=f"wss://10.10.0.60:8443={PIN_A} ; wss://GW.example:443={PIN_A},{PIN_B},{PIN_A}\nwss://gw.example={PIN_B}")
    assert s.gateway_pin_map == {"wss://10.10.0.60:8443": [PIN_A], "wss://gw.example": [PIN_A, PIN_B]} and s.gateway_pins_problem() is None
    assert Settings().gateway_pin_map == {} and Settings().gateway_pins_problem() is None
    for bad in (f"gw.example={PIN_A}", f"ws://gw.example={PIN_A}", "wss://gw.example", "wss://gw.example=", f"wss://gw.example={PIN_A},nope"):
        s = Settings(gateway_pins=f"wss://ok.example={PIN_B} {bad}")
        assert "GATEWAY_PINS" in s.gateway_pins_problem() and s.gateway_pin_map == {"wss://ok.example": [PIN_B]}      # the good entry still works


def test_api_url_is_an_origin_and_production_wants_https():
    for ok in ("", "https://api.vox.photonind.com", "http://192.168.1.20:8113", "https://api.vox.photonind.com/"):
        assert Settings(api_url=ok).api_url_problem() is None
    for ok in ("HTTPS://x.example", "https://[::1]:8113", "http://10.0.0.5:65535"):
        assert Settings(api_url=ok).api_url_problem() is None
    for bad in ("api.vox.photonind.com", "ftp://x", "https://x/api", "https://x?y=1", "https://u:p@x", "https://", "https://:8113",
                "https://host:abc", "https://host:99999", "https://host:-1", "https://[::1"):
        assert "API_URL" in Settings(api_url=bad).api_url_problem()
    assert Settings(**GOOD, api_url="https://api.vox.photonind.com", gateway_pins=f"wss://gw.example={PIN_A}").production_safe() is None
    assert "https://" in Settings(**GOOD, api_url="http://192.168.1.20:8113").production_safe()
    assert "API_URL" in Settings(**GOOD, api_url="https://x/api").production_safe()
    assert "API_URL" in Settings(**GOOD, api_url="https://[::1").production_safe()       # a message, not a traceback
    assert "GATEWAY_PINS" in Settings(**GOOD, gateway_pins="wss://gw.example=bad").production_safe()


@pytest.mark.parametrize("name,value,problem", [
    ("retention_delete", "911-calls, everything", "RETENTION_DELETE lists kinds of records (911-calls, 911-confirmations, 911-mail, alert-mail): 'everything' is not one"),
    ("retention_911_months", 11, "RETENTION_911_MONTHS and RETENTION_911_CONFIRMATION_MONTHS must be 12 or more"),
    ("retention_911_confirmation_months", 0, "RETENTION_911_MONTHS and RETENTION_911_CONFIRMATION_MONTHS must be 12 or more"),
    ("retention_alert_mail_days", 9, "RETENTION_ALERT_MAIL_DAYS must be 30 or more"),
])
def test_a_slip_in_how_long_records_are_kept_stops_the_start(name, value, problem):
    """It would delete records for good (December audit VOX-A-11)."""
    assert Settings(**GOOD).production_safe() is None and Settings(**GOOD).retention_deletes == frozenset()
    s = Settings(**GOOD, **{name: value})
    assert s.retention_problem() == problem == s.production_safe()


def test_retention_deletes_names_the_kinds():
    assert Settings(**GOOD, retention_delete=" 911-mail,alert-mail  911-calls").retention_deletes == {"911-calls", "911-mail", "alert-mail"}


@pytest.mark.parametrize("url, fine", [("https://phones.example", True), ("https://phones.example:8443/", True), ("http://10.0.0.5:8113", True), ("", False), ("phones.example", False),
                                       ("https://phones.example/files", False), ("https://u:p@phones.example", False), ("https://[::1", False), ("https://phones.example:x", False)])
def test_where_yealink_phones_fetch_their_settings_from(url, fine):
    s = Settings(yealink_phones="on", yealink_files_url=url)
    assert (s.yealink_problem() is None) is fine
    assert Settings(yealink_files_url=url).yealink_problem() is None                  # not looked at while they are off


def test_yealink_phones_are_off_unless_switched_on():
    assert Settings().yealink_phones == "off" and Settings(**GOOD, yealink_phones="on", yealink_files_url="https://phones.example/").production_safe() is None
    assert Settings(yealink_files_url="https://phones.example/").yealink_files_origin == "https://phones.example"


def test_the_phone_buttons_page_is_for_nobody_until_it_names_organizations():
    a, b = str(uuid.uuid4()), uuid.uuid4()
    assert not Settings(**GOOD).phone_buttons_for(b) and Settings(**GOOD).phone_buttons_problem() is None
    s = Settings(**GOOD, phone_buttons=f" {a.upper()}, {uuid.uuid4()} ")
    assert s.phone_buttons_for(uuid.UUID(a)) and not s.phone_buttons_for(b) and s.phone_buttons_problem() is None and s.production_safe() is None
    assert Settings(**GOOD, phone_buttons="All").phone_buttons_for(b) and Settings(**GOOD, phone_buttons="all").production_safe() is None
    assert "'hickory' is neither" in Settings(**GOOD, phone_buttons=f"{a} hickory").production_safe()


def test_what_the_engine_can_do_for_buttons_is_named_word_by_word():
    assert Settings().button_engine == frozenset() and Settings(phone_buttons_engine="Pickup, intercom").button_engine == {"pickup", "intercom"}
    assert "'eavesdrop' is neither" in Settings(**GOOD, phone_buttons_engine="pickup eavesdrop").production_safe()
