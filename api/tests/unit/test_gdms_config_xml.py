"""The multipart push to `device/config/xml` (app/gdms/client.py config_xml): the request as it goes over the wire, its signature built exactly as the reference's
"Signature Calculation 2" says (a fixed token and time), retries, and the fake GDMS's reading of it."""
import hashlib
from email import policy
from email.parser import BytesParser

import pytest

import app.gdms.client as client_module
from app.gdms import errors
from app.gdms.client import Credentials, GdmsClient, Multipart, multipart
from app.gdms.errors import GdmsError
from tests.fake_gdms import FakeGdms

XML = b'<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>EC74D7C1B728</mac><config version="1"><P22313>[["101","User 1"]]</P22313><P22209>0</P22209></config></gs_provision>'
CID, SECRET, TOKEN = "100000", "bmHRcQsWjs47SRd7zKxggy392KfSz28e", "3062ed5f-a029-42fb-b555-ae07deb24853"
NOW = 1_570_615_320.0        # the reference's example time: timestamp 1570615320000


class Wire:
    """Answers the token call, then records the one request made."""

    def __init__(self, answer=None, status=200):
        self.seen, self.answer, self.status = [], answer if answer is not None else {"data": "", "msg": "", "retCode": 0}, status

    def __call__(self, method, url, query, body, timeout):
        if url.endswith("/oauth/token"):
            return 200, {"access_token": TOKEN, "refresh_token": "r", "expires_in": 86399}
        self.seen.append((method, url, dict(query), body))
        return self.status, self.answer


def make(wire, org=196883, retries=2):
    return GdmsClient(Credentials(host="www.gdms.cloud", client_id=CID, client_secret=SECRET, username="u", password_hash="h", org_id=org),
                      transport=wire, clock=lambda: NOW, sleep=lambda s: None, retries=retries)


def parts(body):
    msg = BytesParser(policy=policy.default).parsebytes(b"MIME-Version: 1.0\r\nContent-Type: " + body.content_type.encode() + b"\r\n\r\n" + bytes(body))
    return [(p.get_param("name", header="content-disposition"), p.get_filename(), p.get_content_type(),
             p.get_payload(decode=True) if p.get_filename() else p.get_content()) for p in msg.iter_parts()]


def test_the_request_is_a_multipart_form_with_the_four_fields_and_the_files_bytes_exactly():
    w = Wire()
    make(w).config_xml("ec-74-d7-c1-b7-28", XML)
    (method, url, query, body), = w.seen
    assert method == "POST" and url == "https://www.gdms.cloud/oapi/v1.0.0/device/config/xml" and isinstance(body, Multipart)
    assert body.content_type.startswith("multipart/form-data; boundary=") and body.content_type.split("=", 1)[1] in bytes(body).decode()
    assert sorted(parts(body), key=str) == sorted([("mac", None, "text/plain", "EC:74:D7:C1:B7:28"), ("applyConfig", None, "text/plain", "true"),
                                                   ("orgId", None, "text/plain", "196883"), ("xml", "config.xml", "application/xml", XML)], key=str)
    assert set(query) == {"access_token", "timestamp", "signature"} and query["access_token"] == TOKEN and query["timestamp"] == "1570615320000"


def test_the_signature_is_the_references_for_a_form_built_by_hand_here():
    w = Wire()
    make(w).config_xml("EC74D7C1B728", XML)
    query = w.seen[0][2]
    text = ("&access_token=" + TOKEN + "&applyConfig=true&client_id=" + CID + "&client_secret=" + SECRET + "&mac=EC:74:D7:C1:B7:28&orgId=196883"
            "&timestamp=1570615320000&xml=" + hashlib.md5(XML).hexdigest() + "&")
    assert query["signature"] == hashlib.sha256(text.encode()).hexdigest()
    assert CID not in str(query) and SECRET not in str(query)          # the secrets are hashed, never sent


def test_a_refusal_is_the_calls_own_error_and_a_transient_one_is_tried_again():
    with pytest.raises(GdmsError) as e:
        make(Wire({"data": "", "msg": "device mac not exists", "retCode": 30014})).config_xml("EC74D7C1B728", XML)
    assert e.value.code == 30014 and not e.value.transient
    w = Wire({"data": "", "msg": "x", "retCode": 50004})
    with pytest.raises(GdmsError) as e:
        make(w).config_xml("EC74D7C1B728", XML)
    assert e.value.transient and len(w.seen) == 3          # tried 3 times in all
    assert {parts(x[3])[3][3] for x in w.seen} == {XML}    # the same file each time


def test_the_new_error_codes_have_plain_sentences():
    for code in (30014, 30050, 80002, 50023):
        assert errors.plain(code) != errors.GENERIC
    assert not errors.transient(50023) and not errors.transient(80002)


def test_the_fake_reads_the_form_and_merges_the_settings(monkeypatch):
    g = FakeGdms()
    creds = Credentials(host="www.gdms.cloud", client_id=g.client_id, client_secret=g.client_secret, username=g.username, password_hash=g.password_hash, org_id=g.org_id)
    c = GdmsClient(creds, transport=g, clock=g.clock, sleep=lambda s: None)
    site = c.site_add("S", None)
    c.device_add("EC74D7C1B728", "20EYZK0JA0ED16CF", site, "x")
    c.config_xml("EC74D7C1B728", XML)
    assert g.settings("EC:74:D7:C1:B7:28") == {"P22313": '[["101","User 1"]]', "P22209": "0"}
    assert g.config_calls[0]["apply"] is True and g.config_calls[0]["xml"] == XML and g.config_calls[0]["mac"] == "EC74D7C1B728"
    c.config_xml("EC74D7C1B728", XML.replace(b"User 1", b"Ada"), apply=False)
    assert g.settings("EC74D7C1B728")["P22313"] == '[["101","User 1"]]' and g.config_calls[1]["apply"] is False and len(g.config_calls) == 2
    # refusals as the reference lists them
    for mac, xml, code in (("EC74D7C1B729", XML.replace(b"B728", b"B729"), 30014), ("EC74D7C1B728", b"", 32008), ("EC74D7C1B728", b"<nope", 80002),
                           ("EC74D7C1B728", b"<other/>", 80002), ("EC74D7C1B728", XML.replace(b"EC74D7C1B728", b"EC74D7C1B729"), 80002)):
        with pytest.raises(GdmsError) as e:
            c.config_xml(mac, xml)
        assert e.value.code == code, (mac, code)
    assert len(g.config_calls) == 2
    # no orgId in the form: GDMS's 14007, as for every call of an API user with no default organization
    no_org = GdmsClient(Credentials(host="h", client_id=g.client_id, client_secret=g.client_secret, username=g.username, password_hash=g.password_hash),
                        transport=g, clock=g.clock, sleep=lambda s: None)
    with pytest.raises(GdmsError) as e:
        no_org.config_xml("EC74D7C1B728", XML)
    assert e.value.code == 14007
    # a MAC that is not 12 hex digits
    monkeypatch.setattr(client_module, "multipart", lambda fields, files: multipart({**fields, "mac": "not a mac"}, files))
    with pytest.raises(GdmsError) as e:
        c.config_xml("EC74D7C1B728", XML)
    assert e.value.code == 50007


def test_the_fake_refuses_a_wrong_signature_and_an_unlisted_failure_switch_answers_as_set():
    g = FakeGdms()
    c = GdmsClient(Credentials(host="h", client_id=g.client_id, client_secret=g.client_secret, username=g.username, password_hash=g.password_hash, org_id=g.org_id),
                   transport=g, clock=g.clock, sleep=lambda s: None)
    c.device_add("EC74D7C1B728", "20EYZK0JA0ED16CF", c.site_add("S", None), "x")
    g.fail.append(("device/config/xml", 80002))
    with pytest.raises(GdmsError) as e:
        c.config_xml("EC74D7C1B728", XML)
    assert e.value.code == 80002 and g.config_calls == []
    c.config_xml("EC74D7C1B728", XML)                     # the switch fires once
    # the same form signed with another secret is 40003
    c.creds = Credentials(host="h", client_id=g.client_id, client_secret=g.client_secret, username=g.username, password_hash=g.password_hash, org_id=g.org_id)
    c.token()
    object.__setattr__(c.creds, "client_secret", "another")
    with pytest.raises(GdmsError) as e:
        c.config_xml("EC74D7C1B728", XML)
    assert e.value.code == 40003 and len(g.config_calls) == 1
