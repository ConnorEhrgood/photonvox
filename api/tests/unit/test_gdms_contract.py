"""The GDMS requests PhotonVox sends and the answers it reads, pinned to contract/gdms/samples (from Grandstream's reference, and the shapes the
real API answered read-only on 2026-12-12): every request's fields are the sample's, every sample answer is read as PhotonVox expects, and the
fake GDMS answers with at least the sample's fields."""
import json
import pathlib

import pytest

from app.gdms import signing
from app.gdms.client import Credentials, GdmsClient, Multipart
from tests.fake_gdms import FakeGdms

SAMPLES = pathlib.Path(__file__).resolve().parents[3] / "contract" / "gdms" / "samples"
if not SAMPLES.exists():           # inside the test container the repository's contract/ sits beside api/
    SAMPLES = pathlib.Path("/contract/gdms/samples")


def sample(name):
    return {k: v for k, v in json.loads((SAMPLES / name).read_text()).items() if not k.startswith("_")}


def meta(name):
    return json.loads((SAMPLES / name).read_text())


class Recorder:
    """A transport answering each call with its sample answer, keeping what was sent."""

    def __init__(self, answers):
        self.answers, self.sent = answers, {}

    def __call__(self, method, url, query, body, timeout):
        if url.endswith("/oauth/token"):
            return 200, sample("token.response.json")
        path = url.split("/oapi/", 1)[1].split("/", 1)[1]
        if isinstance(body, Multipart):                  # a form: its text fields and its files, as the client built them
            self.sent[path] = (method, {"_form": body.fields, "_files": body.files, "_type": body.content_type}, dict(query))
            return 200, self.answers.get(path, {"data": "", "msg": "", "retCode": 0})
        self.sent[path] = (method, json.loads(body) if body else None, dict(query))
        return 200, self.answers.get(path, {"data": "", "msg": "", "retCode": 0})


def client(answers=None):
    rec = Recorder(answers or {})
    creds = Credentials(host="www.gdms.cloud", client_id="100000", client_secret="s", username="u", password_hash="h", org_id=196883)
    return GdmsClient(creds, transport=rec, clock=lambda: 1_765_500_000.0, sleep=lambda s: None), rec


def test_every_sample_is_valid_json_and_says_where_it_came_from():
    names = sorted(p.name for p in SAMPLES.glob("*.json"))
    assert len(names) >= 25
    for n in names:
        assert meta(n)["_source"].startswith(("reference", "verified")), n


CALLS = {
    "org/list": (lambda c: c.org_list(), "org-list.request.json"),
    "site/list": (lambda c: c.site_list(), "site-list.request.json"),
    "site/add": (lambda c: c.site_add("Main office", 1126, "PhotonVox"), "site-add.request.json"),
    "sip/server/list": (lambda c: c.sip_server_list(), "sip-server-list.request.json"),
    "sip/server/add": (lambda c: c.sip_server_add("k3x9q2.sip.photoninfra.xyz", "k3x9q2.sip.photoninfra.xyz", None, 0), "sip-server-add.request.json"),
    "sip/account/add/single": (lambda c: c.sip_account_add(67275, "101", "(the extension's SIP password)", "Ada Front"), "sip-account-add-single.request.json"),
    "sip/account/edit": (lambda c: c.sip_account_edit(1000, 496, "101", "(the extension's SIP password)", "Ada Front"), "sip-account-edit.request.json"),
    "device/list": (lambda c: c.device_list(), "device-list.request.json"),
    "device/delete": (lambda c: c.device_delete("000B82ED16CF"), "device-delete.request.json"),
    "device/account/configuration": (lambda c: c.assign_line("000B82ED16CF", 888, 1), "account-configuration.request.json"),
    "subscribe/save": (lambda c: c.subscribe(), "subscribe-save.request.json"),
    "device/account/status": (lambda c: c.account_status("EC74D7000001"), "account-status.request.json"),
    "task/add": (lambda c: c.factory_reset("000B82ED16CF"), "task-add-reset.request.json"),
    "task/list": (lambda c: c.task_status(20700000), "task-list.request.json"),
    "callback/set_url": (lambda c: c.set_callback("https://api.vox.photonind.com/integrations/gdms/v1/notify/(token)"), "callback-set.request.json"),
}


@pytest.mark.parametrize("path", sorted(CALLS))
def test_each_request_is_the_samples_method_path_and_fields(path):
    call, name = CALLS[path]
    c, rec = client({"site/add": sample("site-add.response.json"), "sip/server/add": sample("sip-server-add.response.json"),
                     "sip/account/add/single": sample("sip-account-add-single.response.json"), "task/add": sample("task-add.response.json"),
                     "task/list": sample("task-list.response.json")})
    call(c)
    method, body, query = rec.sent[path]
    want = meta(name)
    assert (method, path) == (want["_method"], want["_path"])
    assert body == sample(name), path
    assert set(query) == {"access_token", "timestamp", "signature"}


def test_taking_an_account_off_a_line_sends_the_null_id_the_real_gdms_accepted_and_never_the_empty_list():
    c, rec = client()
    c.unassign_line("000B82ED16CF")
    method, body, _query = rec.sent["device/account/configuration"]
    want = meta("account-unassign.request.json")
    assert (method, want["_path"]) == (want["_method"], "device/account/configuration")
    assert body == sample("account-unassign.request.json") and body["sipAccountDeviceList"] == [{"sipAccountId": None, "accountIndex": 1}]
    c.unassign_line("000B82ED16CF", 2)
    assert rec.sent["device/account/configuration"][1]["sipAccountDeviceList"] == [{"sipAccountId": None, "accountIndex": 2}]


def test_the_xml_push_sends_the_samples_form_and_file_and_signs_them_as_the_reference_says():
    c, rec = client({"device/config/xml": sample("device-config-xml.response.json")})
    want = meta("device-config-xml.request.json")
    assert want["_source"].startswith("verified 2026-12-21")
    xml = want["_file"]["content"].encode()
    c.config_xml("EC74D7C1B728", xml)
    method, body, query = rec.sent["device/config/xml"]
    assert (method, "device/config/xml") == (want["_method"], want["_path"])
    assert body["_form"] == want["_form"] and body["_files"] == {want["_file"]["field"]: xml}
    assert body["_type"].startswith("multipart/form-data; boundary=") and set(query) == {"access_token", "timestamp", "signature"}
    q = {k: v for k, v in query.items() if k != "signature"}
    assert query["signature"] == signing.sign_form(q, body["_form"], body["_files"], "100000", "s")
    c.config_xml("EC74D7C1B728", xml, apply=False)
    assert rec.sent["device/config/xml"][1]["_form"]["applyConfig"] == "false"


def test_the_xml_push_leaves_orgid_out_for_a_connection_with_no_organization_recorded():
    rec = Recorder({})
    creds = Credentials(host="www.gdms.cloud", client_id="100000", client_secret="s", username="u", password_hash="h")
    GdmsClient(creds, transport=rec, clock=lambda: 1_765_500_000.0, sleep=lambda s: None).config_xml("EC74D7C1B728", b"<x/>")
    assert "orgId" not in rec.sent["device/config/xml"][1]["_form"]


def test_the_add_sample_carries_the_voicemail_code_the_client_sends_by_default():
    from app.gdms.client import VOICEMAIL_ACCESS_NUMBER
    assert sample("sip-account-add-single.request.json")["voiceMailAccessNumber"] == VOICEMAIL_ACCESS_NUMBER == "*97"
    c, rec = client({"sip/account/add/single": sample("sip-account-add-single.response.json")})
    c.sip_account_add(67275, "101", "pw", "Ada Front")
    assert rec.sent["sip/account/add/single"][1]["voiceMailAccessNumber"] == "*97"


def test_device_add_sends_a_list_of_the_samples_fields():
    c, rec = client({"device/add": sample("device-add.response.json")})
    c.device_add("000B82ED16CF", "20EYZK0JA0ED16CF", 2234, "101 Ada Front")
    assert rec.sent["device/add"][1] == meta("device-add.request.json")["_list"]


def test_the_sample_answers_are_read_as_photonvox_expects():
    answers = {"org/list": sample("org-list.response.json"), "site/list": sample("site-list.response.json"),
               "device/list": sample("device-list.response.json"), "sip/server/list": sample("sip-server-list.response.json"),
               "sip/account/list": sample("sip-account-list.response.json"), "device/delete": sample("device-delete.response.json"),
               "device/add": sample("device-add.refused.json")}
    c, _ = client(answers)
    assert c.org_list()[0]["id"] == 196883 and c.site_list()[0]["siteName"] == "Default"
    assert c.device_list()[0]["sn"] == "20EYZK0JA0ED16CF" and c.sip_server_list()[0]["sipServer"].endswith(".sip.photoninfra.xyz")
    assert c.sip_account_list()[0]["sipUserId"] == "101" and c.device_delete("000B829A8F2C") == 30000
    from app.gdms.errors import GdmsError
    with pytest.raises(GdmsError) as e:
        c.device_add("000B82E208D8", "20NFDCRJ72E228D81", 2234, "x")
    assert e.value.code == 30010
    c, _ = client({"site/list": sample("no-default-org.error.json")})
    with pytest.raises(GdmsError) as e:
        c.site_list()
    assert e.value.code == 14007


def test_the_reset_is_asked_for_and_followed_as_the_samples_show():
    c, rec = client({"task/add": sample("task-add.response.json"), "task/list": sample("task-list.response.json")})
    assert c.factory_reset("000B82ED16CF") == 10324 and rec.sent["task/add"][1]["taskType"] == 2 and rec.sent["task/add"][1]["execType"] == 1
    assert c.task_status(20700000) == 3 and c.task_status(1) is None          # the only status seen is 3; a task the list does not hold is not known
    c, _ = client({"task/add": {"data": {}, "msg": "", "retCode": 0}})
    assert c.factory_reset("000B82ED16CF") is None                          # no id in the answer: the task cannot be followed
    c, _ = client({"task/add": {"data": "", "msg": "", "retCode": 0}})
    assert c.factory_reset("000B82ED16CF") is None


def test_the_fake_answers_with_at_least_the_samples_fields():
    g = FakeGdms()
    creds = Credentials(host="www.gdms.cloud", client_id=g.client_id, client_secret=g.client_secret, username=g.username,
                        password_hash=g.password_hash, org_id=g.org_id)
    c = GdmsClient(creds, transport=g, clock=g.clock, sleep=lambda s: None)
    site = c.site_add("S", None)
    server = c.sip_server_add("d.sip.photoninfra.xyz", "d.sip.photoninfra.xyz", None, 0)
    c.sip_account_add(server, "101", "pw", "Ada")
    c.device_add("000B82ED16CF", "20EYZK0JA0ED16CF", site, "x")
    c.device_add("000B82A1B2C3", "20EYZK0JA0A1B2C3", site, "y")
    tid = c.factory_reset("000B82A1B2C3")
    assert set(sample("task-add.response.json")["data"]) - {"firmwareDownloadUrl", "startTimestamp", "endTimestamp"} <= set(g.op_task_add(
        {"taskType": 2, "taskName": "x", "macList": ["000B82A1B2C3"], "execType": 1, "orgId": g.org_id}, {})) and tid is not None
    rows = g.op_task_list({"pageNum": 1, "pageSize": 50}, {})["result"]
    assert set(sample("task-list.response.json")["data"]["result"][0]) == set(rows[0])
    for got, name in ((c.org_list()[0], "org-list.response.json"), (c.site_list()[0], "site-list.response.json"),
                      (c.device_list()[0], "device-list.response.json"), (c.sip_server_list()[0], "sip-server-list.response.json"),
                      (c.sip_account_list()[0], "sip-account-list.response.json")):
        assert set(sample(name)["data"]["result"][0]) <= set(got), name
    _, token = g._token({"client_id": g.client_id, "client_secret": g.client_secret, "grant_type": "password", "username": g.username,
                         "password": g.password_hash})
    assert set(sample("token.response.json")) == set(token)
    assert set(sample("push.notice.json")["messages"][0]) == set(g.notice("000B82ED16CF", 1)["messages"][0])


def test_line_one_is_read_from_the_answer_gdms_gave_for_an_adopted_phone():
    from app.phones.adopt import line_one
    line = line_one(sample("account-status.response.json")["data"])
    assert (line["sipUserId"], line["sipServer"], line["accountStatus"]) == ("103", "huepc.pbx-pa.photoninfra.xyz", "Up")
    assert line_one({}) is None
