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
])
def test_each_unsafe_production_setting_is_named(over, word):
    assert word in Settings(**{**GOOD, **over}).production_safe()


def test_lists_are_split_and_trimmed():
    s = Settings(cors_origins=" https://a , https://b ,", summary_origins="https://c, ", directory_notice_secret="one, two")
    assert s.cors_list == ["https://a", "https://b"] and s.summary_origin_list == ["https://c"] and s.notice_secrets == ["one", "two"]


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
