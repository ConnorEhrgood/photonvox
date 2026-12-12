"""Photon's GDMS credentials (app/gdms/credentials.py, CRITICAL): what a key file may hold, what is ever printed of it, and the push token.
Storing and unsealing them is tested against the database in tests/api/test_phones.py."""
import pytest

from app.gdms import credentials, signing

FILE = """# Photon's GDMS (staging)
GDMS_HOST=www.gdms.cloud
export GDMS_CLIENT_ID="100000"
GDMS_CLIENT_SECRET='s3cr3t-value-for-tests'
GDMS_USERNAME=photonvox-api
GDMS_PASSWORD=pa ss=word
GDMS_ORG_ID=196883
OTHER=ignored
not a line
"""


def test_a_key_file_is_read_as_name_value_lines():
    env = credentials.parse_env(FILE)
    assert env == {"GDMS_HOST": "www.gdms.cloud", "GDMS_CLIENT_ID": "100000", "GDMS_CLIENT_SECRET": "s3cr3t-value-for-tests",
                   "GDMS_USERNAME": "photonvox-api", "GDMS_PASSWORD": "pa ss=word", "GDMS_ORG_ID": "196883"}


def test_only_names_and_lengths_are_ever_described():
    shown = "\n".join(credentials.describe(credentials.parse_env(FILE)))
    assert "s3cr3t" not in shown and "pa ss" not in shown and "photonvox-api" not in shown
    assert "GDMS_CLIENT_SECRET: present, 22 characters" in shown and "GDMS_ROOT_SITE_ID: absent" in shown


def test_the_file_must_be_its_owners_alone():
    assert credentials.file_mode_ok(0o100600) and credentials.file_mode_ok(0o400)
    assert not credentials.file_mode_ok(0o644) and not credentials.file_mode_ok(0o640)


def test_the_password_becomes_its_hash_and_goes_no_further():
    c = credentials.checked(credentials.parse_env(FILE))
    assert c["password_hash"] == signing.password_hash("pa ss=word") and "pa ss=word" not in repr(c.values())
    assert c["org_id"] == 196883 and c["root_site_id"] is None and c["api_version"] == "v1.0.0"
    creds = credentials.credentials_from_env(credentials.parse_env(FILE))
    assert creds.org_id == 196883 and "s3cr3t" not in repr(creds)


@pytest.mark.parametrize("change,message", [
    ({"GDMS_PASSWORD": ""}, "missing: GDMS_PASSWORD"), ({"GDMS_HOST": "evil.example"}, "GDMS_HOST must be one of"),
    ({"GDMS_ORG_ID": "42x"}, "GDMS_ORG_ID must be a number"), ({"GDMS_API_VERSION": "v9"}, "GDMS_API_VERSION")])
def test_an_unusable_file_is_refused_without_its_values(change, message):
    env = {**credentials.parse_env(FILE), **change}
    with pytest.raises(credentials.CredentialError) as e:
        credentials.checked(env)
    assert message in str(e.value) and "s3cr3t" not in str(e.value)


def test_a_root_site_and_the_newer_version_may_be_given():
    c = credentials.checked({**credentials.parse_env(FILE), "GDMS_ROOT_SITE_ID": "77", "GDMS_API_VERSION": "v1.1.0", "GDMS_HOST": "EU.gdms.cloud"})
    assert c["root_site_id"] == 77 and c["api_version"] == "v1.1.0" and c["host"] == "eu.gdms.cloud"


def test_the_push_token_is_checked_by_its_hash_only():
    class Row:
        notify_token_hash = credentials.token_hash("tok-123")
    assert credentials.notify_token_ok(Row(), "tok-123")
    assert not credentials.notify_token_ok(Row(), "tok-124") and not credentials.notify_token_ok(Row(), "")
    assert not credentials.notify_token_ok(None, "tok-123")
    Row.notify_token_hash = ""
    assert not credentials.notify_token_ok(Row(), "tok-123")
