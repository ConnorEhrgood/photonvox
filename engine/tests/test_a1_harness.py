"""The A1 harness (engine/staging/a1/: device.mjs and page/device.ts; docs/A1-PLAN.md §12.7), in real headless Chromium on this machine.

  - it parses and type-checks (web's TypeScript, as web/ checks its own source)                          test_the_harness_*_checks
  - it never dials 911, 933, 988, 112 or an N11, in any form (after a feature code, non-ASCII digits),
    nor sends 911, 933 or 988 as digits, and refuses before a browser starts                            test_it_never_dials_*
  - measuring works: a call inside the page, Opus over DTLS-SRTP, the fake microphone's tone heard        test_selftest_*
  - against vox-gateway-testbed (P6: the real gateway with a fake FreeSWITCH, when
    gateway/cmd/vox-gateway-testbed exists; skipped with a message otherwise): it pairs through a fake
    vox-api that verifies the pair proof, keeps its key non-extractable in IndexedDB, connects with the
    real connect signature, calls, holds, resumes, sends digits, parks, picks up and hangs up, and the
    gateway refuses a replayed connect, another key's and a wrong host's with 4401; no-ring passes only
    for a device that stayed connected (an xfail while a park's slot never reaches the device: P6/P7)   test_against_the_testbed
The testbed allows no browser origin (every browser sends one, and its hub has none listed), so the test puts a relay between Chromium and
it: a CONNECT proxy that ends Chromium's TLS with a certificate of its own (taken by its SPKI pin, as the gateway's is on staging), drops
the WebSocket upgrade's Origin header, and opens TLS to the testbed. Nothing here reaches a host.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import ipaddress
import json
import re
import os
import shutil
import ssl
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.x509.oid import NameOID

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
A1 = REPO / "engine/staging/a1"
DEVICE = A1 / "device.mjs"
NODE = shutil.which("node")
GO = Path(os.environ.get("GO", Path.home() / ".local/go1.27.5/bin/go"))
CHROME = sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux64/chrome"))


def needs_browser():
    if NODE is None:
        pytest.skip("no node here")
    if not (REPO / "web/node_modules/playwright-core").exists() or not (REPO / "web/node_modules/vite").exists():
        pytest.skip("web/node_modules is missing (npm ci in web/): the harness uses web's playwright-core and vite")
    if not CHROME and not os.environ.get("A1_CHROME"):
        pytest.skip("no Chromium in ~/.cache/ms-playwright")


def device(tmp: Path, *args: str, stdin: str = "", timeout: int = 120) -> tuple[int, list[dict], str]:
    r = subprocess.run([NODE, str(DEVICE), *args], input=stdin, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "A1_DEVICES": str(tmp / "devices"), "HOME": str(tmp / "home"),     # nothing of the real ~/.config
                            **({"A1_CHROME": str(CHROME[-1])} if CHROME and not os.environ.get("A1_CHROME") else {})})
    lines = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("{")]
    return r.returncode, lines, r.stdout + r.stderr


# ---------------------------------------------------------------------------------------------------------------- static

def test_the_harness_parses_and_type_checks():
    if NODE is None:
        pytest.skip("no node here")
    assert subprocess.run([NODE, "--check", str(DEVICE)], capture_output=True).returncode == 0
    tsc = REPO / "web/node_modules/.bin/tsc"
    if not tsc.exists():
        pytest.skip("web/node_modules is missing (npm ci in web/)")
    r = subprocess.run([str(tsc), "-p", str(A1 / "tsconfig.json")], capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_harness_uses_webs_pinned_playwright_and_the_real_package():
    """web/package-lock.json pins playwright-core; the page imports @photonvox/calling (core and web), never a copy of it."""
    text = DEVICE.read_text()
    assert "createRequire(join(WEB, 'package.json'))" in text and "need('playwright-core')" in text
    page = (A1 / "page/device.ts").read_text()
    assert "from '@photonvox/calling'" in page and "from '@photonvox/calling/web'" in page
    assert "packages/calling/src/core/index.ts" in text and "packages/calling/src/web/index.ts" in text
    assert "--ignore-certificate-errors-spki-list" in text and "--ignore-certificate-errors'" not in text


# ---------------------------------------------------------------------------------------------------------------- never an emergency number

FORBIDDEN = ["911", "9911", "9-911", "1-911", "+1911", "*67911", "933", "9933", "988", "9988", "112", "211", "311", "411", "511", "611", "711",
             "811", "tel:911", "(911)", "９１１", "٩١١", "9\u200b11", "*67411", "*67711", "*67811", "*67211", "*67112", "*82411", "9*67411",
             "*31*67911", "２０１"]


@pytest.mark.parametrize("cmd", ["call", "transfer", "attend"])
def test_it_never_dials_an_emergency_or_service_number_and_refuses_before_a_browser_starts(tmp_path, cmd):
    if NODE is None:
        pytest.skip("no node here")
    for n in FORBIDDEN:
        rc, _, text = device(tmp_path, "cy", cmd, n)
        assert rc == 2 and "never dials" in text, (cmd, n, text)
        rc, _, text = device(tmp_path, "cy", "start", "then", cmd, n)
        assert rc == 2 and "never dials" in text, (cmd, n)
    rc, _, text = device(tmp_path, "cy", "pickup", "911")
    assert rc == 2 and "not a parking slot" in text
    for digits in ("911", "1911#", "*933", "29880"):            # digits in a call can dial too
        rc, _, text = device(tmp_path, "cy", "dtmf", digits)
        assert rc == 2 and "never dials" in text, digits
    assert not (tmp_path / "devices").exists() and not (tmp_path / "home/.config").exists()     # refused before anything was made
    # Ordinary numbers pass the guard (and stop only because this device was never paired).
    for n in ("201", "*9196", "2125550123", "9005550100", "4125550911", "5901"):
        rc, _, text = device(tmp_path, "cy", cmd, n)
        assert rc == 2 and "never dials" not in text and "is not paired" in text, (n, text)
    rc, _, text = device(tmp_path, "cy", "dtmf", "1#")
    assert rc == 2 and "never dials" not in text and "is not paired" in text


def test_bad_usage_is_refused(tmp_path):
    if NODE is None:
        pytest.skip("no node here")
    for args in (["Cy", "info"], ["cy"], ["cy", "nonsense"], ["cy", "call"], ["cy", "probe", "evil"], ["cy", "--media", "real", "info"],
                 ["cy", "--relay=quic", "info"], ["cy", "--pin", "short", "info"], ["cy", "dtmf", "12;3"], ["cy", "answer-next", "-1"],
                 ["cy", "pair", "then", "call", "201"], ["cy", "enroll", "a1", "u-cy"], ["cy", "enroll", "a1000000-0000-4000-8000-0000000000a1"],
                 ["cy", "enroll", "a1000000-0000-4000-8000-0000000000a1", "U CY"],
                 ["cy", "enroll", "a1000000-0000-4000-8000-0000000000a1", "u-cy", "then", "call", "201"]):
        rc, _, _ = device(tmp_path, *args)
        assert rc == 2, args


# ---------------------------------------------------------------------------------------------------------------- measuring

def test_selftest_hears_the_tone_through_opus_and_dtls(tmp_path):
    needs_browser()
    rc, lines, text = device(tmp_path, "selftest", "3")
    assert rc == 0, text
    r = lines[-1]
    assert r["ok"] and r["inbound"]["codec"] == "audio/opus" and r["dtls"] == "connected" and r["inbound"]["packets_lost"] == 0
    assert r["audio"]["share_audible"] >= 0.8 and r["audio"]["silent_gaps"] == 0
    assert {t["hz"] for t in r["audio"]["tones"]} & {440, 660}, r["audio"]
    assert r["path"]["local"] == "host" and "address" not in json.dumps(r) and "candidate" not in json.dumps(r)


# ---------------------------------------------------------------------------------------------------------------- against the testbed

def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def certificate(tmp: Path, name: str) -> tuple[Path, Path, str]:
    """A self-signed P-256 certificate for 127.0.0.1, and its SPKI pin."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    crt, k = tmp / f"{name}.crt", tmp / f"{name}.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    spki = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return crt, k, base64.b64encode(hashlib.sha256(spki).digest()).decode()


class OriginRelay:
    """Chromium's proxy for the testbed: CONNECT, TLS ended here (pinned), the upgrade's Origin dropped, TLS on to the testbed."""

    def __init__(self, tmp: Path) -> None:
        crt, key, self.pin = certificate(tmp, "relay")
        self.server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server_tls.load_cert_chain(crt, key)
        self.client_tls = ssl.create_default_context()
        self.client_tls.check_hostname = False
        self.client_tls.verify_mode = ssl.CERT_NONE           # the testbed's own self-signed certificate, on 127.0.0.1
        self.origins: list[bytes] = []
        self.refused: list[str] = []
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def serve() -> None:
            asyncio.set_event_loop(self.loop)
            self.server = self.loop.run_until_complete(asyncio.start_server(self.handle, "127.0.0.1", 0))
            self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
            ready.set()
            self.loop.run_forever()
        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        ready.wait(5)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            method, target = head.split(b" ")[:2]
            if method != b"CONNECT":
                writer.close()
                return
            host, port = target.decode().rsplit(":", 1)
            if host != "127.0.0.1":            # only ever the testbed: Chromium's own background requests go nowhere
                self.refused.append(host)
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                writer.close()
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await writer.start_tls(self.server_tls)
            request = await reader.readuntil(b"\r\n\r\n")
            lines = request.split(b"\r\n")
            self.origins += [ln for ln in lines if ln.lower().startswith(b"origin:")]
            request = b"\r\n".join(ln for ln in lines if not ln.lower().startswith(b"origin:"))
            up_r, up_w = await asyncio.open_connection(host, int(port), ssl=self.client_tls, server_hostname=host)
            up_w.write(request)

            async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
                try:
                    while data := await src.read(65536):
                        dst.write(data)
                        await dst.drain()
                finally:
                    dst.close()
            await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer), return_exceptions=True)
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            writer.close()

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)


class FakePairing:
    """vox-api's POST /devices/v1/pair for one code: the proof verified as app/devices.py does (P1363 over the pair string), then
    vox-gateway-testbed started with the device's key, and its URL answered as the gateway URL. Any other code: the uniform 404."""
    CODE = "ABCDEFGH"

    def __init__(self, testbed: str) -> None:
        self.testbed, self.proc, self.bodies, self.device_id = testbed, None, [], None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                status, answer = outer.pair(body) if self.path == "/devices/v1/pair" else (404, {"detail": "Not found"})
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def pair(self, body: dict) -> tuple[int, dict]:
        no = (404, {"detail": {"code": "invalid_code", "detail": "That code isn't valid. Ask your admin for a new one."}})
        code = body["code"].replace("-", "").replace(" ", "").upper()
        if code != self.CODE or self.proc is not None:
            return no
        assert body["key_alg"] == "ES256" and body["platform"] == "browser" and body["label"].startswith("A1 harness ")
        spki = b64u_decode(body["public_key"])
        assert len(spki) == 91
        sig = b64u_decode(body["proof"]["sig"])
        message = f"photonvox-pair.v1\n{code}\n{hashlib.sha256(spki).hexdigest()}\n{body['proof']['t']}".encode()
        serialization.load_der_public_key(spki).verify(
            utils.encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), message, ec.ECDSA(hashes.SHA256()))
        self.device_id = str(uuid.uuid4())
        self.proc = subprocess.Popen([self.testbed, "-device", f"{self.device_id}={body['public_key']}"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
        line = self.proc.stdout.readline()
        assert line.startswith("VOX_TESTBED "), line
        self.info = json.loads(line[len("VOX_TESTBED "):])
        return 201, {"device_id": self.device_id, "tenant_id": "00000000-0000-4000-8000-0000000000a3", "gateway_url": self.info["url"],
                     "line": {"user": "u-testbed", "extension": "201", "name": "Testbed"}}

    def close(self) -> None:
        self.http.shutdown()
        if self.proc is not None:
            self.proc.terminate()
            self.proc.wait(10)


@pytest.fixture(scope="module")
def testbed(tmp_path_factory) -> str:
    """vox-gateway-testbed (P6), built here as make test-calling builds it, or the binary $VOX_GATEWAY_TESTBED names."""
    if os.environ.get("VOX_GATEWAY_TESTBED"):
        return os.environ["VOX_GATEWAY_TESTBED"]
    if not (REPO / "gateway/cmd/vox-gateway-testbed").is_dir():
        pytest.skip("gateway/cmd/vox-gateway-testbed is not built yet (P6): the harness's run against the testbed is skipped")
    if not GO.exists():
        pytest.skip(f"no Go at {GO}")
    out = tmp_path_factory.mktemp("testbed") / "vox-gateway-testbed"
    subprocess.run([str(GO), "build", "-o", str(out), "./cmd/vox-gateway-testbed"], cwd=REPO / "gateway", check=True, capture_output=True,
                   env={**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0", "GOFLAGS": "-buildvcs=false"})
    return str(out)


def test_against_the_testbed(tmp_path, testbed):
    needs_browser()
    api, relay = FakePairing(testbed), OriginRelay(tmp_path)
    try:
        common = ["--api", api.url, "--media", "fake", "--pin", relay.pin, "--proxy", relay.url, "--timeout", "20"]
        # A wrong code: the uniform 404, and the code never printed.
        rc, lines, text = device(tmp_path, "tb", *common, "pair", stdin='{"code": "ZZZZ-ZZZZ"}')
        assert rc == 1 and lines[-1]["status"] == 404 and lines[-1]["refused"] == "invalid_code" and "ZZZZ" not in text
        # Paired with what `manage pairing-code` prints; the proof verified; the code never printed.
        rc, lines, text = device(tmp_path, "tb", *common, "pair", stdin=json.dumps({"id": "x", "user": "u-testbed", "code": "abcd-efgh",
                                                                                     "payload": "http://localhost:5183/pair#ABCDEFGH"}))
        assert rc == 0, text
        assert lines[-1]["ok"] and lines[-1]["device_id"] == api.device_id
        assert not [c for c in ("abcd-efgh", "ABCD-EFGH", "ABCDEFGH", "abcdefgh") if c in text]
        assert api.bodies[-1]["app_version"] == "0.1.0" and api.bodies[-1]["model"] == "headless Chromium (A1 harness)"
        # Paired already: refused without --again.
        rc, _, text = device(tmp_path, "tb", *common, "pair", stdin='{"code": "ABCD-EFGH"}')
        assert rc == 2 and "--again" in text
        # The key is in this profile's IndexedDB, never extractable; the profile folder is the device's own (0700).
        rc, lines, text = device(tmp_path, "tb", *common, "info")
        assert rc == 0 and lines[-1]["held"] is True and lines[-1]["extractable"] is False and lines[-1]["device_id"] == api.device_id
        assert oct((tmp_path / "devices").stat().st_mode & 0o777) == "0o700"
        meta = json.loads((tmp_path / "devices/tb/meta.json").read_text())
        assert meta["gateway_url"] == api.info["url"] and oct((tmp_path / "devices/tb/meta.json").stat().st_mode & 0o777) == "0o600"
        # One session: connect with the real signature, call the number fakefs answers, hold, resume, digits, hang up.
        rc, lines, text = device(tmp_path, "tb", *common, "start", "then", "call", api.info["answer"], "then", "hold", "then", "resume", "then",
                                 "dtmf", "1#", "then", "hangup", "then", "stop", "then", "status")
        assert rc == 0, text
        by = {ln["cmd"]: ln for ln in lines}
        assert by["start"]["state"] == "ready" and by["start"]["line"] == {"user": "u-testbed", "extension": "201", "state": "ready",
                                                                            "ring": "everywhere"}
        assert set(by["start"]["features"]) >= {"hold", "dtmf", "transfer", "park"}
        assert by["call"]["state"] == "active" and by["call"]["direction"] == "out" and by["hold"]["state"] == "held"
        assert by["resume"]["state"] == "active" and by["hangup"]["ended"][0]["reason"] == "hung_up" and by["stop"]["was"] == "ready"
        assert by["status"]["state"] == "ready" and by["status"]["calls"] == []          # a new session after the stop
        assert relay.origins == [b"Origin: http://localhost:5183"] * len(relay.origins) and relay.origins
        # Park, then pick the call up again from its slot (fakefs's valet lot, through its fake vox-agent). The gateway acks the park with
        # the slot only after polling `live`, and fakefs (as FreeSWITCH) BYEs the transferor first, so the device's call ends as parked
        # and the late ack is dropped: the slot is then fakefs's first, 5901 (an open item for P6/P7, docs/A1-PLAN.md §12.7 as built).
        rc, lines, text = device(tmp_path, "tb", *common, "call", api.info["answer"], "then", "park")
        assert rc == 0, text
        park_slot = lines[-1]["slot"]
        assert lines[-1]["reason"] == "parked" and park_slot in ("5901", None)
        slot = park_slot or "5901"
        rc, lines, text = device(tmp_path, "tb", *common, "pickup", slot, "then", "hangup")
        assert rc == 0 and lines[0]["state"] == "active", text
        # A blind transfer: the gateway's REFER, fakefs's NOTIFY, the transferor's call ended as transferred.
        rc, lines, text = device(tmp_path, "tb", *common, "call", api.info["answer"], "then", "transfer", "202")
        assert rc == 0 and lines[-1]["reason"] == "transferred", text
        # The gateway's refusals (L2 #12): a good connect is ready; a replayed one, another key's and a wrong host's get 4401.
        for kind, ok_code in (("good", 1000), ("replay", 4401), ("other-key", 4401), ("wrong-host", 4401)):
            rc, lines, text = device(tmp_path, "tb", *common, "probe", kind)
            assert rc == 0 and lines[-1]["close_code"] == ok_code and lines[-1]["got_ready"] is (kind == "good"), (kind, text)
        # Even here, never an emergency number.
        rc, _, text = device(tmp_path, "tb", *common, "call", "911")
        assert rc == 2 and "never dials" in text
        # no-ring, as prove-apps.sh drives it (serve): ok while the device stays connected and nothing rings; with the gateway gone, the
        # device is not rung either, and that must not pass (L2 #9 and #10's "browser not rung").
        serve = subprocess.Popen([NODE, str(DEVICE), "tb", *common, "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 env={**os.environ, "A1_DEVICES": str(tmp_path / "devices"), "HOME": str(tmp_path / "home"),
                                      **({"A1_CHROME": str(CHROME[-1])} if CHROME and not os.environ.get("A1_CHROME") else {})})

        def say(cmd: str) -> dict:
            serve.stdin.write(cmd + "\n")
            serve.stdin.flush()
            return json.loads(serve.stdout.readline())
        try:
            assert say("start")["state"] == "ready"
            r = say("no-ring 1")
            assert r["ok"] and r["rang"] is False and r["ready_throughout"] and r["after"] == {"session": "ready", "line": "ready"}, r
            api.proc.terminate()
            api.proc.wait(10)
            r = say("no-ring 2")
            assert r["ok"] is False and r["rang"] is False and r["ready_throughout"] is False, r
            serve.stdin.write("quit\n")
            serve.stdin.flush()
            assert serve.wait(60) == 0
        finally:
            serve.kill()
        # Forgotten: the key and the profile are gone.
        rc, lines, _ = device(tmp_path, "tb", *common, "forget")
        assert rc == 0 and lines[-1]["forgotten"] == api.device_id and not (tmp_path / "devices/tb").exists()
    finally:
        api.close()
        relay.close()
    if park_slot is None:
        pytest.xfail("open for P6/P7 (docs/A1-PLAN.md §12.7 as built): a park's slot never reaches the device; the gateway acks the park "
                     "after FreeSWITCH's BYE ended the call as parked, and the device drops the late ack (everything else above passed)")


class FakeEnroll:
    """vox-api's POST /tenants/{t}/me/devices (PhotonID's way in) for one token: the enroll proof verified as app/devices.py does (P1363
    over the enroll string), then 201 with where the device connects. Any other token: 401."""
    TOKEN = "eyJhbGciOiJSUzI1NiJ9.test-only-a1-enroll-token.c2lnbmF0dXJl"

    def __init__(self) -> None:
        self.bodies, self.headers, self.device_id = [], [], None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                outer.headers.append(self.headers.get("Authorization"))
                m = re.fullmatch(r"/tenants/([0-9a-f-]{36})/me/devices", self.path)
                if self.headers.get("Authorization") != f"Bearer {outer.TOKEN}":
                    status, answer = 401, {"detail": "Not signed in"}
                elif m is None:
                    status, answer = 404, {"detail": "Not found"}
                else:
                    status, answer = outer.enroll(m.group(1), body)
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def enroll(self, tenant: str, body: dict) -> tuple[int, dict]:
        spki = b64u_decode(body["public_key"])
        sig = b64u_decode(body["proof"]["sig"])
        message = f"photonvox-enroll.v1\n{tenant}\n{body['user_key']}\n{hashlib.sha256(spki).hexdigest()}\n{body['proof']['t']}".encode()
        serialization.load_der_public_key(spki).verify(
            utils.encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), message, ec.ECDSA(hashes.SHA256()))
        self.device_id = str(uuid.uuid4())
        return 201, {"device_id": self.device_id, "gateway_url": "wss://127.0.0.1:9/v1/device",
                     "line": {"user": body["user_key"], "extension": "203", "name": "Cy Lam"}}

    def close(self) -> None:
        self.http.shutdown()


def test_enroll_makes_a_photonid_device_with_the_token_on_standard_input_only(tmp_path):
    """L2 #7's self route signs out a device that belongs to a person, so its tries enroll with a token (a device paired by code belongs to
    none): the proof verifies, the token travels only on standard input and in the request's header, and is never printed."""
    needs_browser()
    api, tenant = FakeEnroll(), "a1000000-0000-4000-8000-0000000000a1"
    try:
        rc, lines, text = device(tmp_path, "cy", "--api", api.url, "enroll", tenant, "u-cy", stdin="not-the-token-at-all-0000\n")
        assert rc == 1 and lines[-1]["status"] == 401 and not (tmp_path / "devices/cy/meta.json").exists()
        rc, lines, text = device(tmp_path, "cy", "--api", api.url, "enroll", tenant, "u-cy", stdin=api.TOKEN + "\n")
        assert rc == 0, text
        assert lines[-1]["ok"] and lines[-1]["device_id"] == api.device_id and lines[-1]["line"]["user"] == "u-cy"
        assert api.TOKEN not in text and api.headers[-1] == f"Bearer {api.TOKEN}"
        body = api.bodies[-1]
        assert body["user_key"] == "u-cy" and body["platform"] == "browser" and body["key_alg"] == "ES256" and "code" not in body
        meta = json.loads((tmp_path / "devices/cy/meta.json").read_text())
        assert meta["tenant_id"] == tenant and meta["slot"] == f"{tenant}:u-cy" and meta["via"] == "photonid"
        rc, lines, _ = device(tmp_path, "cy", "--api", api.url, "info")
        assert rc == 0 and lines[-1]["held"] is True and lines[-1]["extractable"] is False and lines[-1]["device_id"] == api.device_id
        # Enrolled already: refused without --again; no token at all: refused before a browser starts.
        rc, _, text = device(tmp_path, "cy", "--api", api.url, "enroll", tenant, "u-cy", stdin=api.TOKEN + "\n")
        assert rc == 2 and "--again" in text
        rc, _, text = device(tmp_path, "dee", "--api", api.url, "enroll", tenant, "u-dee", stdin="\n")
        assert rc == 2 and "no PhotonID token" in text
    finally:
        api.close()
    text = PROVE.read_text()
    seven = text[text.index("if want 7; then"):text.index("if want 8; then")]
    assert """printf '%s\\n' "$A1_SELF_TOKEN" | D $n --again enroll "$ORG" u-cy""" in seven


# ---------------------------------------------------------------------------------------------------------------- prove-apps.sh

PROVE = REPO / "engine/staging/prove-apps.sh"


def fake_hosts(tmp: Path) -> tuple[dict, Path]:
    """A PATH where every tool that reaches a host or a browser only writes down that it was called."""
    bin_, log = tmp / "bin", tmp / "calls.log"
    bin_.mkdir()
    for tool in ("ssh", "scp", "node", "curl", "docker", "sipp"):
        (bin_ / tool).write_text(f"#!/bin/sh\necho {tool} \"$@\" >> {log}\nexit 1\n")
        (bin_ / tool).chmod(0o755)
    return {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp / "home")}, log


def test_prove_apps_lists_its_proofs_and_refuses_bad_usage_without_touching_a_host(tmp_path):
    env, log = fake_hosts(tmp_path)
    r = subprocess.run(["bash", str(PROVE), "--list"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and r.stdout.startswith("m1: ") and all(f"  {n} " in r.stdout for n in range(1, 17))
    for args in ([], ["m3"], ["m2", "17"], ["m2", "x"], ["--check-number"], ["m1"]):      # m1: no a1-phones.json in this HOME
        assert subprocess.run(["bash", str(PROVE), *args], capture_output=True, text=True, env=env).returncode == 2, args
    assert not log.exists()


NUMBERS = sorted({*(f"{p}{n:03d}" for p in ("", "1", "8", "9", "91", "81", "*67", "9*67", "*82", "*31") for n in range(1000)), "*67911",
                  "*9196", "2125550123", "9005550100", "01133123456789", "4125550911", "+1911", "+12125550700", "5901", "5911", "250",
                  "*5900", "(212) 555-0123", "1-212-555-0123", "tel:201", "９１１", "٩١١", "２０１", "9\u200b11", "20\t1", "201\u00a0"})


def test_prove_apps_never_dials_what_device_mjs_never_dials():
    """The script's `safe` and device.mjs's `forbidden` are one rule: after feature codes, and outside ASCII (both refuse it)."""
    if NODE is None:
        pytest.skip("no node here")
    js = subprocess.run([NODE, "--input-type=module", "-e", f"import {{ forbidden }} from {json.dumps(str(DEVICE))}\n"
                         "let s = ''; process.stdin.on('data', (d) => { s += d }); process.stdin.on('end', () => "
                         "{ for (const n of s.split('\\n').filter(Boolean)) console.log(forbidden(n) ? 1 : 0) })"],
                        input="\n".join(NUMBERS), capture_output=True, text=True, check=True).stdout.split()
    sh = subprocess.run(["bash", "-c", 'source <(sed -n "/^safe() {/,/^}/p" "$1"); shift; for n; do safe "$n" && echo 0 || echo 1; done', "x",
                         str(PROVE), *NUMBERS], capture_output=True, text=True, check=True).stdout.split()
    assert len(js) == len(sh) == len(NUMBERS)
    differ = [n for n, a, b in zip(NUMBERS, js, sh) if a != b]
    assert differ == []
    assert all(js[NUMBERS.index(n)] == "1" for n in ("911", "9911", "933", "988", "112", "211", "811", "*67911", "+1911", "5911", "*67411",
                                                       "*67711", "9*67411", "*82411", "*67112", "９１１", "２０１", "9\u200b11"))
    assert all(js[NUMBERS.index(n)] == "0" for n in ("201", "250", "*9196", "2125550123", "9005550100", "4125550911", "5901", "*5900",
                                                       "(212) 555-0123"))


def test_every_number_prove_apps_dials_passes_the_guard():
    text = PROVE.read_text()
    seed = (REPO / "api/scripts/dev_a1_seed.py").read_text()
    consts = dict(zip(("ADA_NUMBER", "GROUP_NUMBER", "ANNEX_NUMBER"), re.search(
        r'^ADA_NUMBER, GROUP_NUMBER, ANNEX_NUMBER = "(\+\d+)", "(\+\d+)", "(\+\d+)"$', seed, re.M).groups()))
    dialed = re.findall(r"(?:ask|tell) \w+ (?:call|transfer|attend|pickup) '?([^'\s)]+)", text)
    dialed += re.findall(r"desk_call \S+ \S+ (\S+) \d+", text) + re.findall(r"did_call \S+ (\S+) \d+", text)
    dialed += re.findall(r"--relay=\$tr call '([^']+)'", text) + re.findall(r"for n in ((?:\d+ ?)+); do\n\s+fresh_phones", text)[0].split()
    # Two are variables: the class test's loop ($n, its numbers read above) and the slot a park reported ($slot, which device.mjs's
    # pickup guards at run time).
    resolved = [consts.get(d.strip('"$').strip("{}"), d) for d in dialed if d not in ('$n', '"$slot"')]
    assert len(resolved) >= 20 and not [d for d in resolved if "$" in d]
    for d in resolved:
        assert subprocess.run(["bash", str(PROVE), "--check-number", d], capture_output=True).returncode == 0, d


def test_prove_apps_runs_staging_check_first_and_last():
    text = PROVE.read_text()
    first_call = min(text.index(s) for s in ("ask cy", "desk_call o", "did_call i"))
    trap = text.index("trap cleanup EXIT")
    before = text.index('if ! bash scripts/staging-check.sh > "$T/check.txt"')
    cleanup = text[text.index("cleanup() {"):text.index("trap cleanup EXIT")]
    assert trap < before < first_call and "bash scripts/staging-check.sh" in cleanup
    assert "STOP: staging-check.sh failed; no call was made" in text


def run_cleanup(tmp: Path, check_rc: int, script_exit: int) -> subprocess.CompletedProcess:
    """prove-apps.sh's exit trap, taken from the script as it is, with staging-check.sh replaced by one that exits <check_rc> after two
    FAIL lines (or none), and stubs for what reaches a host; the script exits <script_exit> with 7 passed and none failed."""
    repo = tmp / "repo"
    (repo / "scripts").mkdir(parents=True)
    lines = "ok    a\nFAIL  coturn denies every peer but the media address\nok    b\nFAIL  apps listens only on 127.0.0.1\n" if check_rc else "ok    a\nok    b\n"
    (repo / "scripts/staging-check.sh").write_text(f"printf '%s' '{lines}'\nexit {check_rc}\n")
    text = PROVE.read_text()
    cleanup = text[text.index("cleanup() {"):text.index("trap cleanup EXIT")]
    body = (f'cd {repo}\nunserve() {{ :; }}\nssh() {{ :; }}\nheader() {{ echo "== $*"; }}\nSIPP=true PHONES="201:1" pass=7 fail=0\n'
            f'declare -A IN\nT=$(mktemp -d)\n{cleanup}\ntrap cleanup EXIT\nexit {script_exit}\n')
    return subprocess.run(["bash", "-c", body], capture_output=True, text=True)


def test_prove_apps_fails_when_staging_check_fails_at_the_end(tmp_path):
    """A run that leaves staging out of policy is a failed run: every FAIL line shown, counted, and exit 1, whatever the proofs said."""
    r = run_cleanup(tmp_path, check_rc=1, script_exit=0)
    assert r.returncode == 1, r.stdout + r.stderr
    out = r.stdout.splitlines()
    assert "FAIL  coturn denies every peer but the media address" in out and "FAIL  apps listens only on 127.0.0.1" in out
    assert "FAIL  staging-check.sh failed after the run (exit 1): staging is out of policy" in out and out[-1] == "7 passed, 1 failed"
    # Passing, the proofs' own exit code stands, either way.
    for script_exit in (0, 1):
        r = run_cleanup(tmp_path / str(script_exit), check_rc=0, script_exit=script_exit)
        assert r.returncode == script_exit and r.stdout.splitlines()[-1] == "7 passed, 0 failed" and "FAIL" not in r.stdout


def test_prove_apps_times_a_sign_out_from_the_api_call():
    """L2 #7 measures from the API call: the device's `mark` comes right before the curl of either route, and the system's path has Python
    started and its session open ("ready") before the mark, revoking only on the go sent after it. The three times are each checked."""
    text = PROVE.read_text()
    seven = text[text.index("if want 7; then"):text.index("if want 8; then")]
    mark = [m.start() for m in re.finditer(r'ask "\$n" mark > /dev/null; SIGNOUT_T0=\$\(date \+%s%N\)', seven)]
    assert len(mark) == 2
    curl, ready, go = seven.index("curl -s"), seven.index('grep -qx ready "$T/revoke.out"'), seven.index('echo go >&"$go"')
    assert ready < mark[0] < go and mark[1] < curl
    py = seven[seven.index("python -c '"):seven.index("' $id\"")]
    assert py.index('print(\\"ready\\", flush=True)') < py.index("sys.stdin.readline()") < py.index("sync.revoke(")
    assert "wait-signed-out" in seven and '"True/the mark"' in seven
    for what in ("signed_out/4410 at the device", "its registration gone from the apps profile", "the desk phone's BYE for the call up"):
        assert what in seven
    assert "/me/devices/$id" in seven and "/tenants/$ORG/devices/$id" in seven and "A1_SELF_TOKEN" in seven
    assert "Authorization: Bearer %s" in seven and '-H @"$T/auth"' in seven          # the token in a 0600 file, never on a command line
    page = (A1 / "page/device.ts").read_text()
    assert "const began = markAt ?? performance.now()" in page
    assert "case 'mark': markAt = performance.now()" in page


def test_prove_apps_checks_not_rung_with_the_device_ready_and_the_gateways_480():
    text = PROVE.read_text()
    nine, ten = text[text.index("if want 9; then"):text.index("if want 10; then")], text[text.index("if want 10; then"):text.index("if want 11; then")]
    assert '$(field "$r" ready_throughout)" 0/1/False/True' in nine
    assert '$(field "$r" ready_throughout)/$(invites ph201)" False/True/1' in ten and 'refused480 "$adaid" "$since"' in ten
    assert "'\"event\":\"auto_answer_refused\"'" in text
    eight = text[text.index("if want 8; then"):text.index("if want 9; then")]
    assert "is connected again after the gateway's restart" in eight
    six = text[text.index("if want 6; then"):text.index("if want 7; then")]
    assert 'the gateway reported the slot to the device' in six and '"$([ -n "$gslot" ] && echo reported)" reported' in six
