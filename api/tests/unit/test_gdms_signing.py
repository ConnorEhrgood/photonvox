"""GDMS request signing (app/gdms/signing.py, CRITICAL) as the reference's "Signature Method" writes it, with its own sample inputs."""
import hashlib

import pytest

from app.gdms import signing

CID, SECRET = "100000", "bmHRcQsWjs47SRd7zKxggy392KfSz28e"          # the reference's sample client
TOKEN, TS = "3062ed5f-a029-42fb-b555-ae07deb24853", "1570615320000"
BODY = b'{"modelId":0,"name":"222","model":"DP750","siteType":0,"siteIds":[],"description":"","cfgId":"","template":"222 (DP750)"}'


def test_without_a_body_the_sorted_parameters_with_the_client_are_hashed():
    text = signing.canonical({"access_token": TOKEN, "timestamp": TS}, CID, SECRET, None)
    assert text == f"&access_token={TOKEN}&client_id={CID}&client_secret={SECRET}&timestamp={TS}&"
    assert signing.sign({"access_token": TOKEN, "timestamp": TS}, CID, SECRET, None) == hashlib.sha256(text.encode()).hexdigest()


def test_query_parameters_sort_in_with_the_common_ones():
    text = signing.canonical({"timestamp": TS, "search": "my", "access_token": TOKEN}, CID, SECRET, None)
    assert text == f"&access_token={TOKEN}&client_id={CID}&client_secret={SECRET}&search=my&timestamp={TS}&"


def test_a_body_adds_its_own_sha256_and_a_closing_ampersand():
    text = signing.canonical({"access_token": TOKEN, "timestamp": TS}, CID, SECRET, BODY)
    assert text.endswith(f"&timestamp={TS}&" + hashlib.sha256(BODY).hexdigest() + "&")
    assert signing.body_hash(BODY) == hashlib.sha256(BODY).hexdigest()


def test_an_empty_body_is_signed_as_no_body():
    assert signing.canonical({"timestamp": TS}, CID, SECRET, b"") == signing.canonical({"timestamp": TS}, CID, SECRET, None)


def test_the_signature_itself_is_never_part_of_what_is_signed():
    with pytest.raises(ValueError):
        signing.canonical({"signature": "x", "timestamp": TS}, CID, SECRET, None)


def test_verify_accepts_the_right_signature_and_refuses_any_change():
    q = {"access_token": TOKEN, "timestamp": TS}
    q["signature"] = signing.sign(q, CID, SECRET, BODY)
    assert signing.verify(q, CID, SECRET, BODY)
    assert not signing.verify(q, CID, SECRET, BODY + b" ")
    assert not signing.verify({**q, "timestamp": "1570615320001"}, CID, SECRET, BODY)
    assert not signing.verify(q, CID, "another secret", BODY)
    assert not signing.verify({"access_token": TOKEN, "timestamp": TS}, CID, SECRET, BODY)       # no signature at all


def test_the_password_is_sent_as_sha256_of_its_lowercase_md5():
    md5 = hashlib.md5(b"Secret!").hexdigest()
    assert signing.password_hash("Secret!") == hashlib.sha256(md5.encode()).hexdigest()
    assert signing.password_hash("Secret!") == signing.password_hash("Secret!").lower()


def test_the_secret_parameters_are_never_sent():
    assert set(signing.SENT) == {"access_token", "timestamp", "signature"}


# ---- a request with a form (the reference's "Signature Calculation 2": text fields as parameters, a file as its MD5) ----

XML = b'<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>EC74D7C1B728</mac></gs_provision>'


def test_a_form_is_signed_with_its_fields_as_parameters_and_a_files_md5_and_no_body_hash():
    q = {"access_token": TOKEN, "timestamp": TS}
    fields = {"mac": "EC:74:D7:C1:B7:28", "orgId": "196883", "applyConfig": "true"}
    want = ("&access_token=" + TOKEN + "&applyConfig=true&client_id=" + CID + "&client_secret=" + SECRET + "&mac=EC:74:D7:C1:B7:28&orgId=196883&timestamp=" + TS
            + "&xml=" + hashlib.md5(XML).hexdigest() + "&")
    assert signing.sign_form(q, fields, {"xml": XML}, CID, SECRET) == hashlib.sha256(want.encode()).hexdigest()
    assert signing.file_hash(XML) == hashlib.md5(XML).hexdigest() == signing.file_hash(XML).lower()
    # the file's own bytes matter, not its name or the body's framing
    assert signing.sign_form(q, fields, {"xml": XML + b" "}, CID, SECRET) != signing.sign_form(q, fields, {"xml": XML}, CID, SECRET)


def test_a_forms_names_may_not_repeat_the_querys():
    with pytest.raises(ValueError):
        signing.form_params({"timestamp": TS}, {"timestamp": "1"}, {})
    with pytest.raises(ValueError):
        signing.form_params({"timestamp": TS}, {}, {"timestamp": b"x"})
    assert signing.form_params({"timestamp": TS}, {"a": 1}, {"f": b"x"}) == {"timestamp": TS, "a": "1", "f": hashlib.md5(b"x").hexdigest()}


def test_verify_form_accepts_the_right_signature_and_refuses_any_change():
    q = {"access_token": TOKEN, "timestamp": TS}
    fields = {"mac": "EC:74:D7:C1:B7:28"}
    q["signature"] = signing.sign_form(q, fields, {"xml": XML}, CID, SECRET)
    assert signing.verify_form(q, fields, {"xml": XML}, CID, SECRET)
    assert not signing.verify_form(q, {"mac": "EC:74:D7:C1:B7:29"}, {"xml": XML}, CID, SECRET)
    assert not signing.verify_form(q, fields, {"xml": XML + b" "}, CID, SECRET)
    assert not signing.verify_form({"access_token": TOKEN, "timestamp": TS}, fields, {"xml": XML}, CID, SECRET)       # no signature
