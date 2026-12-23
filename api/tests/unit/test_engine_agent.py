"""The vox-agent client (app/engine/agent.py), the mailer and the secrets box. The agent itself is tested in agent/tests, against this client too."""
import json

import httpx
import pytest

from app import crypto, mail
from app.config import settings
from app.engine import agent
from app.engine.agent import HttpAgent

T = "0123abcd"


def test_the_http_agent_signs_each_call_and_speaks_the_agents_operations():
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.headers["X-PhotonVox-Signature"], req.content))
        reply = {"/v1/check": {"found": "reached 301"}, "/v1/status": {"agent": "0.1.0"}}.get(req.url.path, {})
        return httpx.Response(200, json=reply)

    a = HttpAgent("http://engine:8780/", "s" * 40, httpx.Client(transport=httpx.MockTransport(handler)))
    a.clear_cache(["dialplan.x.test"])
    a.clear_cache([])
    a.rescan(["external"], ["g1"])
    a.rescan([])
    a.reload_acl()
    assert a.check("inbound", "+17245550100", "x.test", "d0", T) == "reached 301" and a.status() == {"agent": "0.1.0"}
    a.put_sound("x.test", "photonvox-" + "a" * 32 + ".wav", b"RIFF")
    assert json.loads(seen[-1][3]) == {"domain_name": "x.test", "name": "photonvox-" + "a" * 32 + ".wav", "data": "UklGRg=="}
    a.backup("pre-add-x.test")
    a.domain_add("x.test")
    a.domain_remove("x.test")
    assert [p for _m, p, _s, _c in seen] == ["/v1/cache/delete", "/v1/rescan", "/v1/reloadacl", "/v1/check", "/v1/status", "/v1/sound", "/v1/backup",
                                             "/v1/domain/add", "/v1/domain/remove"]
    assert [json.loads(c) for _m, _p, _s, c in seen[-3:]] == [{"label": "pre-add-x.test"}, {"domain_name": "x.test"}, {"domain_name": "x.test"}]
    method, path, sig, body = seen[0]
    parts = dict(p.split("=", 1) for p in sig.split(","))
    assert sig == agent.sign("s" * 40, method, path, body, int(parts["t"]), parts["n"]) and json.loads(body) == {"keys": ["dialplan.x.test"]}
    assert len({s for _m, _p, s, _c in seen}) == len(seen) and agent.sign("k" * 40, "GET", "/v1/status", b"", 1) != agent.sign("k" * 40, "GET", "/v1/status", b"", 1)


def test_an_agent_that_refuses_is_an_error_with_its_reason():
    a = HttpAgent("http://engine:8780", "s" * 40, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "bad signature"}))))
    with pytest.raises(agent.AgentError, match="HTTP 401 bad signature"):
        a.reload_acl()
    a = HttpAgent("http://engine:8780", "s" * 40, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(502))))
    with pytest.raises(agent.AgentError, match="HTTP 502"):
        a.reload_acl()


def test_mail_is_not_sent_without_a_token_and_is_sent_with_one(monkeypatch):
    assert mail.send("a@b.c", "s", "b") is None
    sent = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"MessageID": "m-1"}

    monkeypatch.setattr(settings, "postmark_token", "tok")
    monkeypatch.setattr(mail.httpx, "post", lambda url, **kw: sent.update(url=url, **kw) or R())
    assert mail.send("a@b.c", "Subject", "Body") == "m-1"
    assert sent["headers"]["X-Postmark-Server-Token"] == "tok" and sent["json"]["To"] == "a@b.c" and sent["json"]["TextBody"] == "Body"


def test_secrets_are_sealed_with_the_key_and_need_one(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA=")
    token = crypto.seal("pw")
    assert token != "pw" and crypto.unseal(token) == "pw"
    monkeypatch.setattr(settings, "secrets_key", "")
    with pytest.raises(RuntimeError):
        crypto.seal("pw")


def test_connections_to_an_engine_are_never_kept_idle(monkeypatch):
    """The engine's roles allow 4 connections each: a connection closes as soon as it is released (no pool), so a long-running worker never
    holds them (2026-11-14: a worker's undisposed engines filled photonvox_rw's four)."""
    from sqlalchemy.pool import NullPool
    from app import crypto
    from app.engine import service
    from app.models import PbxInstance
    monkeypatch.setattr(crypto, "unseal", lambda s: "postgresql+psycopg://u:p@engine.invalid/fusionpbx")
    eng, agent = service.connect(PbxInstance(database_url_sealed="x", agent={"kind": "none"}))
    assert isinstance(eng.pool, NullPool) and agent.available is False


def test_an_unreachable_agent_or_engine_fails_in_seconds(monkeypatch):
    """Audit VOX-B-12: connects are bounded (the agent's read stays long for seeding a domain); the engine also waits on no lock for long."""
    import sqlalchemy
    from app import crypto
    from app.engine import service
    from app.engine.agent import HttpAgent
    from app.models import PbxInstance
    # The sealed URL below needs a key; a unit run has no SECRETS_KEY in its environment (the API suite's container does).
    monkeypatch.setattr(settings, "secrets_key", "dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA=")
    a = HttpAgent("http://10.2.1.21:8780", "s" * 40)
    limits = {}
    monkeypatch.setattr(a.client, "request", lambda method, url, **kw: limits.update({url.rsplit("8780", 1)[1]: kw.get("timeout", a.client.timeout)})
                        or httpx.Response(200, json={"found": None}))
    a.backup("x"), a.domain_add("d"), a.domain_remove("d"), a.status(), a.live("d"), a.clear_cache(["k"]), a.check("route", "1", "d", "u", "t")
    # what takes minutes is given minutes; everything else ends in a minute and a half (December audit VOX-A-5: 310 s each)
    assert {p for p, t in limits.items() if t.read == 310} == {"/v1/backup", "/v1/domain/add", "/v1/domain/remove"}
    assert {p for p, t in limits.items() if t.read == 90} == {"/v1/status", "/v1/live", "/v1/cache/delete", "/v1/check"}
    assert all(t.connect == 10 for t in limits.values())
    seen = {}
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda url, **kw: seen.update(kw) or "engine")
    monkeypatch.setattr(service, "_guard", lambda eng, key, slot, wait_s, hold_s: seen.update(slot=slot, hold_s=hold_s) or eng)
    i = PbxInstance(database_url_sealed=crypto.seal("postgresql+psycopg://u:p@engine/fusionpbx"), agent={"kind": "none"}, agent_secret_sealed="")
    assert service.connect(i)[0] == "engine"
    args = seen["connect_args"]
    assert args["connect_timeout"] == 10 and "lock_timeout=5s" in args["options"]
    # a link that drops ends a wait in half a minute, and no connection is held for longer than adding a domain takes
    assert (args["keepalives"], args["keepalives_idle"], args["tcp_user_timeout"], seen["slot"]) == (1, 10, 30000, None) and 620 < seen["hold_s"] <= 900


# ---- the monitor's client and connections (docs/STEP5-PLAN.md §3.2, WP3) ----

def test_status_is_part_of_what_every_agent_answers():
    """`status` joins the Agent protocol; the publishing client, the monitor's and NoAgent all have it, and NoAgent's says "no agent"."""
    from app.engine.service import NoAgent
    assert "status" in agent.Agent.__dict__ and {"status", "live"} <= set(agent.ReadAgent.__dict__)
    for cls in (HttpAgent, agent.MonitorAgent, NoAgent):
        assert callable(getattr(cls, "status")) and callable(getattr(cls, "live"))
    for read in (NoAgent().status, lambda: NoAgent().live("x.test"), NoAgent().reload_acl, lambda: NoAgent().clear_cache(["k"])):
        with pytest.raises(agent.NoAgentError, match="no vox-agent") as e:
            read()
        assert isinstance(e.value, RuntimeError) and type(e.value).__name__ == "NoAgentError"     # what instance_health.error stores
    NoAgent().clear_cache([])                                                                        # nothing to clear is fine


def test_a_client_that_is_given_keeps_its_own_limits():
    """The monitor's: ten seconds, whatever is asked."""
    seen = []
    a = HttpAgent("http://engine:8780", "s" * 40, httpx.Client(timeout=7, transport=httpx.MockTransport(
        lambda r: seen.append(r.extensions["timeout"]["read"]) or httpx.Response(200, json={}))))
    a.backup("x"), a.status()
    assert seen == [7, 7]


def test_an_agents_refusal_carries_its_code_and_reason():
    replies = iter([httpx.Response(500, json={"error": "ConnectionError"}), httpx.Response(502, text="<html>bad gateway</html>"),
                    httpx.Response(400, json=["not", "an", "object"]), httpx.Response(404, json={"error": 7})])
    a = HttpAgent("http://engine:8780", "s" * 40, httpx.Client(transport=httpx.MockTransport(lambda r: next(replies))))
    with pytest.raises(agent.AgentError, match="HTTP 500 ConnectionError") as e:
        a.status()
    assert (e.value.code, e.value.reason) == (500, "ConnectionError")              # the agent answered: its event socket failed
    for code in (502, 400, 404):
        with pytest.raises(agent.AgentError) as e:
            a.status()
        assert (e.value.code, e.value.reason) == (code, "") and str(e.value) == f"vox-agent /v1/status: HTTP {code}"


def _monitor(handler, **kw):
    return agent.MonitorAgent("http://engine:8780", "s" * 40, httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def test_the_monitors_client_reads_status_and_live_signed_and_nothing_else():
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.headers["X-PhotonVox-Signature"], req.content))
        return httpx.Response(200, json={"/v1/status": {"agent": "0.3.0", "calls": 2}, "/v1/live": {"registrations": []}}[req.url.path])

    m = _monitor(handler)
    assert m.status() == {"agent": "0.3.0", "calls": 2} and m.live("x.test") == {"registrations": []} and m.url == "http://engine:8780"
    method, path, sig, body = seen[1]
    parts = dict(p.split("=", 1) for p in sig.split(","))
    assert (method, path, json.loads(body)) == ("POST", "/v1/live", {"domain_name": "x.test"})
    assert sig == agent.sign("s" * 40, method, path, body, int(parts["t"]), parts["n"])
    for write in ("backup", "domain_add", "domain_remove", "clear_cache", "rescan", "reload_acl", "put_sound", "check", "door_calls", "call"):
        assert not hasattr(m, write), write                                         # the monitor cannot change an engine
    assert agent.MonitorAgent("http://engine:8780", "s" * 40).http.client.timeout == httpx.Timeout(10, connect=5)     # never 310 s


def test_the_monitors_client_passes_on_refusals_and_failures_and_wants_an_object():
    replies = iter([httpx.Response(401, json={"error": "bad signature"}), httpx.ConnectError("refused"), httpx.Response(200, json=[1])])

    def handler(req):
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r

    m = _monitor(handler)
    with pytest.raises(agent.AgentError, match="HTTP 401") as e:
        m.status()
    assert e.value.code == 401
    with pytest.raises(httpx.ConnectError):
        m.status()
    with pytest.raises(agent.AgentError, match="not a JSON object"):
        m.live("x.test")
    assert agent.MonitorAgent._overdue.get(m.url) is None                          # nothing left counted as running


def test_an_answer_that_is_not_json_is_an_agent_error_and_only_the_agents_own_500_says_the_engine_failed():
    """A 200 whose body is not JSON is an AgentError (code 200), as one that is not an object is. Only vox-agent's own 500 (`{"error":
    <kind>}`) is the engine's failure (`engine_failure`, which WP5 marks answered); a 500 that is not its own, a refusal and every
    kind of silence say nothing about the engine."""
    from app.engine.service import NoAgent
    replies = iter([httpx.Response(200, text="<html>ok</html>"), httpx.Response(200, content=b"\xff\xfe{"),
                    httpx.Response(500, text="<html>proxy</html>"), httpx.Response(500), httpx.Response(500, json={"error": "TimeoutError"}),
                    httpx.Response(401, json={"error": "bad signature"}), httpx.Response(404, json={"error": "no such operation"})])
    m = _monitor(lambda r: next(replies))
    for _ in range(2):
        with pytest.raises(agent.AgentError, match="the answer is not JSON") as e:
            m.status()
        assert (e.value.code, e.value.reason) == (200, "") and agent.engine_failure(e.value) is None
    failures = []
    for _ in range(5):
        with pytest.raises(agent.AgentError) as e:
            m.live("x.test")
        failures.append((e.value.code, agent.engine_failure(e.value)))
    assert failures == [(500, None), (500, None), (500, "TimeoutError"), (401, None), (404, None)]
    with pytest.raises(agent.NoAgentError) as e:
        NoAgent().status()
    assert agent.engine_failure(e.value) is None and agent.engine_failure(httpx.ConnectError("refused")) is None
    assert agent.engine_failure(agent.AgentTimeout("no answer within 10 s", 500, "TimeoutError")) is None
    assert agent.MonitorAgent._overdue.get(m.url) is None


def test_an_agent_that_never_answers_fails_the_monitoring_call_within_11_s():
    """STEP5-PLAN WP3: a transport that never returns (MockTransport ignores httpx's timeouts, as a peer sending a byte now and then defeats
    them) still fails the monitor's read within its 10 s, so one hung engine never stalls the collection of the others."""
    import time
    release = __import__("threading").Event()

    def never(req):
        release.wait(60)
        return httpx.Response(200, json={})

    m = _monitor(never)
    started = time.monotonic()
    try:
        with pytest.raises(agent.AgentTimeout, match=r"/v1/status: no answer within 10 s"):
            m.status()
        took = time.monotonic() - started
        assert 9.9 <= took < 11, took
        assert isinstance(agent.AgentTimeout("x"), agent.AgentError)
    finally:
        release.set()


def test_reads_stuck_past_their_deadline_are_bounded_per_agent():
    """A read given up on keeps its thread until httpx's timeouts end it; with MONITOR_WAITING_MAX of them still running for one agent, the
    next read fails at once instead of starting another thread. Another agent is not affected, and once they finish, reads work again.
    Reads within their deadline are not limited: several at once for one agent all answer."""
    import threading
    import time
    release, entered = threading.Event(), threading.Semaphore(0)

    def stuck(req):
        entered.release()
        release.wait(30)
        return httpx.Response(200, json={"agent": "0.3.0"})

    m = _monitor(stuck, timeout_s=0.2)
    try:
        for _ in range(agent.MONITOR_WAITING_MAX):
            with pytest.raises(agent.AgentTimeout, match="no answer within 0.2 s"):
                m.status()
        started = time.monotonic()
        with pytest.raises(agent.AgentTimeout, match="earlier reads are still running past their deadline"):
            m.live("x.test")
        assert time.monotonic() - started < 0.1 and entered.acquire(timeout=1) and entered.acquire(timeout=1)
        assert not entered.acquire(timeout=0.3)                                     # the refused read never reached the transport
        other = agent.MonitorAgent("http://other:8780", "s" * 40, httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"agent": "0.1.0"}))), timeout_s=0.2)
        assert other.status() == {"agent": "0.1.0"}
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while agent.MonitorAgent._overdue.get(m.url) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert agent.MonitorAgent._overdue.get(m.url) is None
    fresh = _monitor(lambda r: httpx.Response(200, json={"agent": "0.3.0"}))
    assert fresh.status() == {"agent": "0.3.0"}
    slow = _monitor(lambda r: time.sleep(0.2) or httpx.Response(200, json={"agent": "0.3.0"}), timeout_s=5)
    answers = []
    readers = [threading.Thread(target=lambda: answers.append(slow.status())) for _ in range(agent.MONITOR_WAITING_MAX + 3)]
    for t in readers:
        t.start()
    for t in readers:
        t.join(5)
    assert answers == [{"agent": "0.3.0"}] * (agent.MONITOR_WAITING_MAX + 3)          # several at once within their deadline: all answer


def _sealed(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA=")
    return crypto.seal


def _capture_engines(monkeypatch, tmp_path):
    """sqlalchemy.create_engine recorded, and given a real (SQLite) engine so the monitor's connection rules run on it."""
    import sqlalchemy
    from sqlalchemy.pool import NullPool
    real, seen = sqlalchemy.create_engine, []

    def fake(url, **kw):
        seen.append({"url": url, **kw})
        return real(f"sqlite:///{tmp_path}/engine-{len(seen)}.db", poolclass=NullPool)
    monkeypatch.setattr(sqlalchemy, "create_engine", fake)
    return seen


def test_the_monitor_connects_with_its_own_login_short_waits_read_only_and_disposes(monkeypatch, tmp_path):
    from sqlalchemy.engine import Engine
    from sqlalchemy.pool import NullPool
    from app.engine import service
    from app.models import PbxInstance
    seal = _sealed(monkeypatch)
    seen = _capture_engines(monkeypatch, tmp_path)
    disposed = []
    original = Engine.dispose
    monkeypatch.setattr(Engine, "dispose", lambda self, close=True: disposed.append(self) or original(self, close))
    i = PbxInstance(id=__import__("uuid").uuid4(), database_url_sealed=seal("postgresql+psycopg://photonvox_rw:p@engine/fusionpbx"),
                    agent={"kind": "http", "url": "http://10.2.1.21:8781"}, agent_secret_sealed=seal("s" * 40))
    with service.connect_monitor(i) as (eng, a):
        assert seen[-1]["url"] == "postgresql+psycopg://photonvox_rw:p@engine/fusionpbx"           # no monitoring login sealed: the normal one
        assert seen[-1]["poolclass"] is NullPool and disposed == []
        args = seen[-1]["connect_args"]
        assert args["connect_timeout"] == 5 and args["application_name"] == "photonvox-monitor"
        assert "default_transaction_read_only=on" in args["options"] and "lock_timeout=5s" in args["options"]
        # bounded on the server's side whatever the role sets, and on the client's when the link drops (review round 1)
        assert "statement_timeout=10s" in args["options"] and "client_connection_check_interval=2s" in args["options"]
        assert (args["keepalives"], args["keepalives_idle"], args["keepalives_interval"], args["keepalives_count"]) == (1, 5, 2, 2)
        assert args["tcp_user_timeout"] == 10000
        assert isinstance(a, agent.MonitorAgent) and a.url == "http://10.2.1.21:8781" and a.timeout_s == 10
        assert a.http.client.timeout.connect == 5 and a.http.client.timeout.read == 10
    assert disposed == [eng]
    i.monitor_database_url_sealed = seal("postgresql+psycopg://photonvox_ro:q@engine/fusionpbx")      # migration 0015's column
    i.agent = {"kind": "none"}
    with pytest.raises(ValueError, match="the block failed"):
        with service.connect_monitor(i) as (eng2, a2):
            assert seen[-1]["url"] == "postgresql+psycopg://photonvox_ro:q@engine/fusionpbx" and isinstance(a2, service.NoAgent)
            with pytest.raises(agent.NoAgentError):
                a2.status()
            raise ValueError("the block failed")
    assert disposed == [eng, eng2]                                                                     # disposed however the block ends
    i.monitor_database_url_sealed = ""                                                                 # empty: the normal login again
    with service.connect_monitor(i):
        assert seen[-1]["url"] == "postgresql+psycopg://photonvox_rw:p@engine/fusionpbx"


def test_the_monitor_holds_at_most_one_engine_connection_per_instance(tmp_path):
    """However many engines the process makes for one instance (a round of reads, the 911 look, a Check now), one database connection at a
    time: the next waits for the slot, then fails with EngineBusy; the slot comes back when the connection closes or cannot be opened."""
    import threading
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool
    from app.engine import service

    def engine(key, name="db"):
        return service.one_connection(create_engine(f"sqlite:///{tmp_path}/{name}.db", poolclass=NullPool), key, wait_s=0.2)

    a, b, other = engine("i-1"), engine("i-1"), engine("i-2")
    with a.connect() as c:
        c.execute(text("select 1"))
        with pytest.raises(service.EngineBusy, match="already holds a connection"):
            b.connect()
        with pytest.raises(service.EngineBusy):
            a.connect()                                              # the same engine twice, too
        with other.connect() as o:                                   # another instance has a slot of its own
            assert o.execute(text("select 2")).scalar() == 2
    with b.connect() as c:                                           # released: free again
        assert c.execute(text("select 3")).scalar() == 3
    waiting = []
    held = a.connect()
    t = threading.Thread(target=lambda: waiting.append(engine("i-1").connect().close()))
    t.start()
    held.close()                                                     # a wait shorter than the slot's: the waiting one gets it
    t.join(5)
    assert waiting == [None]
    broken = service.one_connection(create_engine(f"sqlite:///{tmp_path}/no/such/dir/x.db", poolclass=NullPool), "i-1", wait_s=0.2)
    with pytest.raises(Exception, match="unable to open"):
        broken.connect()
    with a.connect() as c:                                           # a connection that could not be opened gave its slot back
        c.invalidate()                                               # and an invalidated one gives it back as it closes
    with b.connect() as c:
        assert c.execute(text("select 4")).scalar() == 4
    a.dispose(), b.dispose(), other.dispose()


def test_a_connection_stranded_by_a_failed_connect_event_gives_the_slot_back(monkeypatch, tmp_path):
    """Review round 1: the connection opens, then a connect event fails (the dialect's first-connect initialize, when a backend is
    terminated or the link drops during its first queries). SQLAlchemy closes it without the pool's `close` event; the slot still comes
    back, so the next round for the instance connects instead of reading EngineBusy until the process restarts."""
    import sqlalchemy
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool
    from app.engine import service
    from app.models import PbxInstance

    def failing_once(eng, error):
        original = eng.dialect.initialize

        def initialize(conn):
            original(conn)
            raise error
        eng.dialect.initialize = initialize
        return eng

    for error in (RuntimeError("initialize failed"),
                  sqlalchemy.exc.OperationalError("select current_schema()", {}, Exception("server closed the connection unexpectedly"))):
        key = f"i-{id(error)}"
        broken = service.one_connection(failing_once(create_engine(f"sqlite:///{tmp_path}/db.db", poolclass=NullPool), error), key, wait_s=0.2)
        with pytest.raises(type(error)):
            broken.connect()
        assert service._slot(key)._value == 1
        healthy = service.one_connection(create_engine(f"sqlite:///{tmp_path}/db.db", poolclass=NullPool), key, wait_s=0.2)
        with healthy.connect() as c:
            assert c.execute(text("select 1")).scalar() == 1
        broken.dispose(), healthy.dispose()

    seen = _capture_engines(monkeypatch, tmp_path)
    seal = _sealed(monkeypatch)
    real_fake = sqlalchemy.create_engine
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda url, **kw: failing_once(real_fake(url, **kw), RuntimeError("once"))
                        if not seen else real_fake(url, **kw))
    i = PbxInstance(id=__import__("uuid").uuid4(), database_url_sealed=seal("postgresql+psycopg://photonvox_ro:p@engine/fusionpbx"),
                    agent={"kind": "none"}, agent_secret_sealed="")
    with pytest.raises(RuntimeError, match="once"):
        with service.connect_monitor(i) as (eng, _a), eng.connect():
            pass
    import time
    for _ in range(3):                                               # every later round connects at once (it read EngineBusy after 5 s)
        started = time.monotonic()
        with service.connect_monitor(i) as (eng, _a), eng.connect() as c:
            assert c.execute(text("select 2")).scalar() == 2
        assert time.monotonic() - started < 1


class _SilentPostgres:
    """A database server that takes any login and then never answers a query (review round 1's probe): an engine whose backend hangs, or
    a link that keeps acknowledging and delivers nothing. Neither its statement timeout nor TCP's keepalives can end that wait."""

    def __init__(self):
        import socket
        import struct
        import threading
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port, self.clients, self.struct = self.sock.getsockname()[1], [], struct
        threading.Thread(target=self.serve, daemon=True).start()

    def msg(self, kind, payload=b""):
        return kind + self.struct.pack("!I", len(payload) + 4) + payload

    def serve(self):
        import threading
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.clients.append(c)
            threading.Thread(target=self.session, args=(c,), daemon=True).start()

    def session(self, c):
        try:
            while True:
                n = self.struct.unpack("!I", c.recv(4))[0]
                if self.struct.unpack("!I", c.recv(n - 4)[:4])[0] not in (80877103, 80877104):   # SSL/GSS encryption asked: no
                    break
                c.sendall(b"N")
            out = self.msg(b"R", self.struct.pack("!I", 0))                                     # any login is fine
            for k, v in (("server_version", "18.7"), ("client_encoding", "UTF8"), ("standard_conforming_strings", "on"),
                         ("integer_datetimes", "on"), ("DateStyle", "ISO, MDY"), ("server_encoding", "UTF8")):
                out += self.msg(b"S", k.encode() + b"\0" + v.encode() + b"\0")
            c.sendall(out + self.msg(b"K", self.struct.pack("!II", 4242, 99)) + self.msg(b"Z", b"I"))
            while c.recv(65536):                                                                 # queries: read, never answered
                pass
        except OSError:
            pass

    def close(self):
        self.sock.close()
        for c in self.clients:
            c.close()


def test_a_silent_engine_database_is_cut_after_its_hold_and_the_slot_comes_back(monkeypatch):
    """Review round 1: the monitor is one loop over every engine, so a database that stops answering must not hold it longer than
    MONITOR_DB_HOLD_S (made short here). Its connection is cut, the read fails, the slot comes back, and the next round fails as quickly
    (not EngineBusy after 5 s). The login proof is held to the same."""
    import time
    import sqlalchemy
    from sqlalchemy import text
    from app.engine import service
    from app.models import PbxInstance
    seal = _sealed(monkeypatch)
    monkeypatch.setattr(service, "MONITOR_DB_HOLD_S", 0.5)
    db = _SilentPostgres()
    url = f"postgresql+psycopg://photonvox_ro:pw@127.0.0.1:{db.port}/fusionpbx"
    i = PbxInstance(id=__import__("uuid").uuid4(), database_url_sealed=seal(url), agent={"kind": "none"}, agent_secret_sealed="")
    try:
        for _ in range(3):
            started = time.monotonic()
            with pytest.raises(sqlalchemy.exc.OperationalError):
                with service.connect_monitor(i) as (eng, _a), eng.connect() as c:
                    c.execute(text("select count(*) from v_xml_cdr"))
            assert 0.4 <= time.monotonic() - started < 2.5
            assert service._slot(str(i.id))._value == 1
        started = time.monotonic()
        with pytest.raises(sqlalchemy.exc.OperationalError):
            service.probe_monitor_login(url)
        assert time.monotonic() - started < 2.5
    finally:
        db.close()
