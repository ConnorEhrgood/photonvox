"""app/gateway/client.py (docs/A1-PLAN.md §6.4, §8.4): the admin address rule (VOX-A-10, and never public), every request signed in
vox-agent's form, the answers read strictly, failures as one plain sentence, and a PUT's timeout that grows with its body. Also holds the
test fake (tests/api/fake_gateway.py) to the contract: it answers every semantic case as the contract's reference judge does."""
from __future__ import annotations

import json
import pathlib
import time

import httpx
import pytest

from app.gateway import registry
from app.gateway.client import Conflict, GatewayError, HttpGateway, Unreachable, admin_url_problem, put_timeout
from tests.api.fake_gateway import FakeGateway, FakeGateways, open_seal, verify, Replay
from tests.unit.test_gateway_contract import judge

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract" / "gateway" / "v1"
VECTORS = json.loads((ROOT / "vectors.json").read_text())
SECRET = "photonvox gateway TEST-ONLY secret for client tests, protects nothing"
INSTANCE = json.loads((ROOT / "samples" / "registry.1.json").read_text())["instance_id"]
URL = "http://10.10.0.60:8782"


@pytest.mark.parametrize("url,problem", [
    ("http://10.10.0.60:8782", None), ("https://10.2.1.5:8782/", None), ("http://127.0.0.1:8782", None), ("http://[fd00::5]:8782", None),
    ("http://100.64.1.2:8782", None),
    ("http://203.0.113.5:8782", "never public"), ("https://gw.example.com:8782", "never public"), ("http://10.10.0.60", "<port>"),
    ("ws://10.10.0.60:8782", "<port>"), ("http://10.10.0.60:8782/admin", "no path"), ("http://u:p@10.10.0.60:8782", "no path"),
    ("http://10.10.0.60:8782?x=1", "no path"), ("http://10.10.0.60:99999", "not a URL"), ("http://[::1:8782", "not a URL"),
])
def test_the_admin_address_is_inside_with_a_port_and_nothing_else(url, problem):
    got = admin_url_problem(url)
    assert (got is None) if problem is None else (problem in got)
    if problem:
        with pytest.raises(ValueError):
            HttpGateway(url, SECRET)


def gateway(handler, secret=SECRET) -> HttpGateway:
    return HttpGateway(URL + "/", secret, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_every_request_is_signed_as_vox_agent_signs_and_a_replay_is_refused():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"revision": 5} if request.method == "PUT" else {"domains": {}})
    g = gateway(handler)
    assert g.revisions() == {}
    r = seen[0]
    assert r.url == URL + "/v1/registry" and "content-type" not in r.headers
    replay = Replay()
    header = r.headers["X-PhotonVox-Signature"]
    assert verify(SECRET, header, "GET", "/v1/registry", b"", replay, time.time())
    assert not verify(SECRET, header, "GET", "/v1/registry", b"", replay, time.time())             # the nonce is spent
    g.put_registry("a1.vox.test", {"instance_id": INSTANCE, "revision": 5, "sealed": "A" * 38})
    put = seen[1]
    assert put.content == b'{"instance_id":"%s","revision":5,"sealed":"%s"}' % (INSTANCE.encode(), b"A" * 38)
    assert put.headers["Content-Type"] == "application/json"
    assert verify(SECRET, put.headers["X-PhotonVox-Signature"], "PUT", "/v1/registry/a1.vox.test", put.content, Replay(), time.time())


def test_a_puts_timeout_grows_with_its_body_and_other_requests_keep_three_seconds():
    assert put_timeout(0) == 3.0 and put_timeout(16 * 1024 * 1024) == 19.0
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200, json={"revision": 9} if request.method == "PUT" else {"domains": {}})
    g = HttpGateway(URL, SECRET, client=httpx.Client(transport=httpx.MockTransport(handler), timeout=httpx.Timeout(3, connect=2)))
    g.put_registry("a1.vox.test", {"instance_id": INSTANCE, "revision": 9, "sealed": "A" * (2 * 1024 * 1024)})
    g.revisions()
    assert timeouts[0]["read"] == pytest.approx(5.0, abs=0.01) and timeouts[0]["connect"] == 2
    assert timeouts[1]["read"] == 3 and timeouts[1]["connect"] == 2


def test_a_default_client_waits_two_seconds_to_connect_and_three_for_an_answer():
    t = HttpGateway(URL, SECRET).client.timeout
    assert (t.connect, t.read) == (2.0, 3.0)


def test_answers_are_read_strictly():
    answers = iter([
        httpx.Response(200, json={"revision": 7}),
        httpx.Response(200, json={"revision": "7"}),
        httpx.Response(200, json={"revision": True}),
        httpx.Response(200, json=[1]),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"domains": {"a1.vox.test": 3}}),
        httpx.Response(200, json={"domains": {"a1.vox.test": "3"}}),
        httpx.Response(200, json={"domains": []}),
        httpx.Response(200, json={"instance_id": INSTANCE, "version": "v"}),
        httpx.Response(200, json={"version": "v"}),
        httpx.Response(200, json={"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36": "2026-12-15T14:03:11.402Z"}),
        httpx.Response(200, json={"x": 1}),
        httpx.Response(200, json={"revision": 8}),
    ])
    g = gateway(lambda request: next(answers))
    env = {"instance_id": INSTANCE, "revision": 7, "sealed": "A" * 38}
    assert g.put_registry("a1.vox.test", env) == 7
    for _ in range(4):
        with pytest.raises(GatewayError):
            g.put_registry("a1.vox.test", env)
    assert g.revisions() == {"a1.vox.test": 3}
    for _ in range(2):
        with pytest.raises(GatewayError, match="not understood"):
            g.revisions()
    assert g.status()["instance_id"] == INSTANCE
    with pytest.raises(GatewayError, match="not understood"):
        g.status()
    assert g.seen() == {"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36": "2026-12-15T14:03:11.402Z"}
    with pytest.raises(GatewayError, match="not understood"):
        g.seen()
    assert g.delete_registry("a1.vox.test", INSTANCE, 8) == 8


def test_which_phones_it_cannot_wake_is_a_list_or_not_known_from_an_older_gateway():
    answers = iter([httpx.Response(200, json={"devices": ["d1"]}), httpx.Response(404, json={"error": "there is no such route"}),
                    httpx.Response(200, json={"devices": [7]}), httpx.Response(500, json={"error": "no"})])
    g = gateway(lambda request: next(answers))
    assert g.unwakeable() == ["d1"] and g.unwakeable() is None
    with pytest.raises(GatewayError, match="not understood"):
        g.unwakeable()
    with pytest.raises(GatewayError, match="HTTP 500"):
        g.unwakeable()


def test_refusals_are_one_plain_sentence_and_a_conflict_carries_the_gateways_revision():
    answers = iter([
        httpx.Response(409, json={"current": 12}),
        httpx.Response(409, content=b"<html>"),
        httpx.Response(409, json={"current": "12"}),
        httpx.Response(403, json={"error": "the instance_id is not this gateway's"}),
        httpx.Response(400, json={"error": "x" * 400}),
        httpx.Response(500, content=b""),
        httpx.Response(502, json=["no"]),
    ])
    g = gateway(lambda request: next(answers))
    with pytest.raises(Conflict) as c:
        g.delete_registry("a1.vox.test", INSTANCE, 3)
    assert c.value.current == 12 and c.value.status == 409 and "newer revision (12)" in str(c.value)
    for _ in range(2):
        with pytest.raises(GatewayError) as e:
            g.status()
        assert not isinstance(e.value, Conflict) and str(e.value) == "the gateway refused it (HTTP 409)"
    with pytest.raises(GatewayError, match=r"^the gateway refused it \(HTTP 403\): the instance_id is not this gateway's$"):
        g.status()
    with pytest.raises(GatewayError) as e:
        g.status()
    assert len(str(e.value)) == len("the gateway refused it (HTTP 400): ") + 200
    for status in (500, 502):
        with pytest.raises(GatewayError, match=rf"^the gateway refused it \(HTTP {status}\)$"):
            g.status()


def test_a_gateway_that_cannot_be_reached_or_does_not_answer_in_time():
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)
    with pytest.raises(Unreachable, match="could not be reached"):
        gateway(down).status()
    with pytest.raises(Unreachable, match="did not answer in time"):
        gateway(slow).seen()


def test_only_no_answer_is_unreachable_a_refusal_or_an_odd_answer_is_not():
    """sync.push_due stops trying a gateway for the pass only when it did not answer (app/gateway/sync.py): an answer of any kind is not that."""
    for answer in (httpx.Response(500, json={"error": "no"}), httpx.Response(200, content=b"not json"), httpx.Response(409, json={"current": 3})):
        with pytest.raises(GatewayError) as e:
            gateway(lambda request, a=answer: a).status()
        assert not isinstance(e.value, Unreachable)


# ---- the fake gateway the API tests use, held to the contract ----

SEMANTIC = sorted((ROOT / "semantic").glob("*.json"))


@pytest.mark.parametrize("path", SEMANTIC, ids=lambda p: p.stem)
def test_the_fake_gateway_answers_every_semantic_case_as_the_reference_judge(path):
    case = json.loads(path.read_text())
    fakes = FakeGateways()
    fake = fakes.add(URL, INSTANCE, SECRET)
    for domain, h in case.get("held", {}).items():
        devices = [{"id": d, "state": "active"} for d in h.get("devices", [])]
        fake.held[domain] = {"revision": h["revision"], "snapshot": None if h.get("deleted") else {"devices": devices}, "body": b""}
    req = case["request"]
    g = fakes(URL, SECRET)
    status, _field, answer = judge(case.get("held", {}), req)
    assert status == case["status"]
    try:
        if req["method"] == "DELETE":
            got = g.delete_registry(req["domain"], req["instance_id"], req["revision"])
        else:
            text = registry.plaintext(req["snapshot"])
            got = g.put_registry(req["domain"], registry.seal(SECRET, req["instance_id"], req["domain"], req["revision"], text))
        assert (200, {"revision": got}) == (status, answer)
    except Conflict as e:
        assert (409, {"current": e.current}) == (status, answer)
    except GatewayError as e:
        assert e.status == status and status in (400, 403)


def test_the_fake_gateway_opens_the_vectors_seal_and_refuses_a_bad_signature_or_seal():
    s = VECTORS["seal"]
    assert open_seal(VECTORS["secrets"]["current"], s["instance_id"], s["domain"], s["revision"], s["sealed"]).decode() == s["plaintext"]
    assert open_seal(VECTORS["secrets"]["other"], s["instance_id"], s["domain"], s["revision"], s["sealed"]) is None
    fake = FakeGateway(INSTANCE, SECRET)
    g = HttpGateway(URL, "another secret that is long enough for it", client=httpx.Client(transport=httpx.MockTransport(fake.handle)))
    with pytest.raises(GatewayError) as e:
        g.status()
    assert e.value.status == 401 and fake.unsigned == 1 and fake.requests == []
    good = HttpGateway(URL, SECRET, client=httpx.Client(transport=httpx.MockTransport(fake.handle)))
    with pytest.raises(GatewayError) as e:
        good.put_registry("a1.vox.test", registry.seal("a different secret, so the seal does not open", INSTANCE, "a1.vox.test", 5, b"{}"))
    assert e.value.status == 400 and fake.refused == ["the seal does not open"]
    unknown = FakeGateways()(URL, SECRET)
    with pytest.raises(GatewayError, match="could not be reached"):
        unknown.status()
