"""Yealink's redirect service as PhotonVox talks to it (app/yealink/rps.py; docs/YEALINK.md section 2.2): the requests and answers of Yealink's reference
(contract/yealink), what is tried again, and that no secret reaches an error."""
import json
import pathlib

import pytest

from app.yealink import rps
from app.yealink.rps import Credentials, RpsClient, RpsError
from tests.fake_yealink import FakeYealink

SAMPLES = pathlib.Path(__file__).resolve().parents[3] / "contract" / "yealink" / "samples"
if not SAMPLES.exists():           # inside the test container the repository's contract/ sits beside api/
    SAMPLES = pathlib.Path("/contract/yealink/samples")
CALLS = json.loads((SAMPLES / "calls.json").read_text())
MAC, SN, URL = "001565BBB1A9", "1106312113402006", "https://phones.example/provision/yealink/v1/abc/"


@pytest.fixture()
def fake():
    return FakeYealink()


@pytest.fixture()
def client(fake):
    return RpsClient(Credentials("us-api.ymcs.yealink.com", fake.client_id, fake.client_secret), transport=fake, clock=fake.clock)


def add(client, serial=SN, password="pw-1"):
    client.add(MAC, serial, URL, "phone", password, "PhotonVox")


def sent(fake, method, path):
    return [d for m, p, d in fake.calls if (m, p) == (method, path)]


def test_a_phone_is_added_found_changed_and_deleted(client, fake):
    assert client.check() == 0
    add(client)
    assert fake.devices["001565bbb1a9"] == {"id": "0" * 32, "mac": "001565bbb1a9", "sn": SN, "uniqueServerUrl": URL, "authName": "phone", "password": "pw-1", "remark": "PhotonVox"}
    add(client, password="pw-2")                    # it is ours already: changed, not refused
    assert fake.devices["001565bbb1a9"]["password"] == "pw-2" and client.check() == 1
    client.delete(MAC)
    assert fake.devices == {}
    client.delete(MAC)                              # one it never held counts as gone
    assert len(sent(fake, "POST", "token")) == 1


def test_every_request_has_only_the_references_fields(client, fake):
    add(client)
    add(client)
    client.delete(MAC)
    for what, method, path in (("token", "POST", "token"), ("add", "POST", "rps/devices"), ("list", "POST", "rps/listDevices"), ("delete", "POST", "rps/delDevices"),
                               ("edit", "PATCH", "rps/devices/" + "0" * 32)):
        got = sent(fake, method, path)
        assert got, what
        assert set(got[0]) <= set(CALLS[what]["request"]) | set(CALLS[what].get("optional", [])), what


def test_the_references_own_answers_are_read(client):
    answers = [(200, CALLS["token"]["answer"]), (CALLS["add"]["status"], CALLS["add"]["answer"]), (CALLS["error"]["status"], CALLS["error"]["answer"]),
               (200, CALLS["delete"]["answer"]), (200, CALLS["list"]["answer"])]
    client.transport = lambda *a: answers.pop(0)
    add(client)
    with pytest.raises(RpsError) as e:
        add(client)
    assert e.value.code == "800004" and "Ask the provider it comes from" in e.value.sentence()
    with pytest.raises(RpsError) as e:              # one of the two could not be deleted, and the account still lists ours
        client.delete(MAC)
    assert e.value.code == "refused" and not e.value.transient and e.value.tag() == "yealink_refused" and e.value.sentence().startswith("Yealink's redirect service refused")


def test_a_phone_of_another_company_and_a_wrong_serial_are_said_plainly(client, fake):
    fake.elsewhere.add("001565bbb1a9")
    with pytest.raises(RpsError) as e:
        add(client)
    assert (e.value.code, e.value.transient) == ("800004", False)
    fake.elsewhere.clear()
    fake.serials["001565bbb1a9"] = "X"
    with pytest.raises(RpsError) as e:
        add(client)
    assert "serial number" in e.value.sentence() and SN not in str(e.value) and "pw-1" not in str(e.value)


def test_exists_but_not_ours_is_the_first_refusal(client, fake):
    fake.refuse = [(200, CALLS["token"]["answer"]), (400, {"code": "800003"}), (200, {"data": [{"id": "x", "mac": "00:15:65:00:00:01"}]})]
    with pytest.raises(RpsError) as e:
        add(client)
    assert e.value.code == "800003"


@pytest.mark.parametrize("answer", [(500, None), (502, {"code": "900502"}), (429, {"code": "900429"}), (400, {"code": "900408"})])
def test_what_may_pass_is_tried_again_later(client, fake, answer):
    client.check()
    fake.refuse = [answer]
    with pytest.raises(RpsError) as e:
        client.delete(MAC)
    assert e.value.transient and e.value.code is None and e.value.sentence() == rps.UNREACHABLE and e.value.gave_up()[0] == "yealink_unreachable"


def test_a_token_that_ended_is_renewed_and_a_refused_account_is_said(client, fake):
    client.check()
    fake.now += 86400 - 100                         # renewed before its end
    client.check()
    assert len(fake.tokens) == 2
    fake.tokens.clear()                             # ended early: the call is made again with a new one
    client.check()
    fake.client_secret = "changed"
    client._token = ""
    with pytest.raises(RpsError) as e:
        client.check()
    assert (e.value.code, e.value.transient) == ("900401", False) and "yl-secret" not in str(e.value) + e.value.sentence()
    fake.refuse = [(503, None)]
    with pytest.raises(RpsError) as e:
        client.check()
    assert e.value.transient
    fake.refuse = [(200, "not json")]
    with pytest.raises(RpsError):
        client.check()


def test_a_refusal_without_a_usable_code_is_named_by_its_status(client, fake):
    client.check()
    fake.refuse = [(400, {"code": "<script>"}), (400, "no")]
    for _ in range(2):
        with pytest.raises(RpsError) as e:
            client.check()
        assert e.value.code == "400"


def test_the_credentials_never_show_the_secret(fake):
    assert "yl-secret" not in repr(Credentials("us-api.ymcs.yealink.com", "id", fake.client_secret))
