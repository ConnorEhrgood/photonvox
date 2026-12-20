"""vox-gateway's installer and unit (docs/A1-PLAN.md §5 P9, §12.5), run against the fake engine (conftest.py: ssh and scp land in tmp_path,
systemd and ss played by fake_engine.py) with the real gateway binary, built here from gateway/ with the pinned Go: the installer's checks
and the fake systemd's start both run its own `-check`. Nothing here reaches a host.

What the plan asks, and where:
  - the unit: its own user, LoadCredential= for each credential, the hardening of §12.5          test_the_unit_*
  - credentials under /etc/vox-gateway/credentials, 0600 in 0700, never echoed; coturn's
    turn-secret kept; the agent's gateway secret from P8's runner file                           test_a_first_install_*, test_no_secret_*
  - -check before the restart; the sha256 on both sides; .prev and --rollback; --when-idle         test_*_check_*, test_a_damaged_copy_*,
    (the unit's start limit cleared before each restart; the same build never replaces .prev)    test_rollback_*, test_a_rollback_*,
                                                                                                  test_the_same_build_*, test_when_idle_*
  - binds per §10.2                                                                               test_*_listens_*, test_the_staging_settings_*
  - an update keeps the settings and credentials and changes only the lines named (VOX-B-7)      test_an_update_*
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
GO = Path(os.environ.get("GO", Path.home() / ".local/go1.27.5/bin/go"))
UNIT = REPO / "gateway/vox-gateway.service"
STAGING_ENV = REPO / "engine/staging/vox-gateway.env"
DEST, ADMIN, PUBLIC = "root@10.10.0.60", "10.10.0.60:8782", "10.10.0.60:8443"
CREDS = ("secret", "turn-secret", "agent-secret", "tls.crt", "tls.key")


@pytest.fixture(scope="session")
def binaries(tmp_path_factory):
    """Two builds of cmd/vox-gateway that differ only in their version (so their SHA-256 differ), as gateway/scripts/build.sh builds."""
    if not GO.exists():
        pytest.skip(f"no Go at {GO} (docs/A1-PLAN.md D18): the installer's tests run the real gateway binary")
    out = tmp_path_factory.mktemp("gw")
    made = []
    for v in ("p9b-test-1", "p9b-test-2"):
        path = out / f"vox-gateway-{v}"
        subprocess.run([str(GO), "build", "-trimpath", "-ldflags",
                        f"-s -w -buildid= -X github.com/ConnorEhrgood/photonvox/gateway/internal/config.Version={v}", "-o", str(path),
                        "./cmd/vox-gateway"], cwd=REPO / "gateway", check=True, capture_output=True,
                       env={**os.environ, "CGO_ENABLED": "0", "GOTOOLCHAIN": "local", "GOFLAGS": "-buildvcs=false"})
        made.append(path)
    return made


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unit_lines() -> list[tuple[str, str]]:
    return [tuple(ln.split("=", 1)) for ln in UNIT.read_text().splitlines() if "=" in ln and not ln.startswith("#")]


def turn_secret(eng) -> str:
    """coturn's installer has run (engine/coturn/install.sh): it wrote turn-secret on the engine, and its runner file."""
    d = eng.root / "etc/vox-gateway/credentials"
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    s = secrets.token_hex(32)
    (d / "turn-secret").write_text(s + "\n")
    (d / "turn-secret").chmod(0o600)
    conf = eng.home / ".config/photonvox"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "turn-10.10.0.60.secret").write_text(s + "\n")
    return s


def install(eng, binary: Path, *args: str):
    return eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), *args, "--binary", str(binary))


def first(eng, binary: Path, *extra: str):
    turn_secret(eng)
    r = install(eng, binary, "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now", *extra)
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def heartbeat(eng, active: int, age_s: float = 0) -> Path:
    path = eng.root / "run/vox-gateway/status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": "x", "calls": {"active": active, "setup": 0, "since_start": {}}}))
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def settings(text: str) -> list[str]:
    return sorted(ln for ln in text.splitlines() if ln and not ln.startswith("#"))


def local_secrets(eng) -> dict:
    conf = eng.home / ".config/photonvox"
    return {f.name: f.read_text().strip() for f in conf.glob("*.secret")}


# ---------------------------------------------------------------------------------------------------------------- the unit

def test_the_unit_runs_as_its_own_user_with_its_credentials_and_nothing_else():
    lines = unit_lines()
    keys = {}
    for k, v in lines:
        keys.setdefault(k, []).append(v)
    one = {k: v[-1] for k, v in keys.items()}
    assert one["DynamicUser"] == "yes" and "User" not in one and "Group" not in one
    assert one["StateDirectory"] == "vox-gateway" and one["StateDirectoryMode"] == "0700" and one["RuntimeDirectory"] == "vox-gateway"
    assert one["ExecStart"] == "/opt/vox-gateway/vox-gateway" and one["EnvironmentFile"] == "/etc/vox-gateway.env"
    assert keys["LoadCredential"] == [f"{c}:/etc/vox-gateway/credentials/{c}" for c in CREDS]
    # A credential never rides in the environment (the gateway refuses to start if one does): only Go's heap target is set there.
    assert keys["Environment"] == ["GOMEMLIMIT=200MiB"] and not re.search(r"(?i)secret|password|VOX_GATEWAY_", " ".join(keys["Environment"]))


def test_the_unit_has_the_plans_hardening():
    one = dict(unit_lines())
    for k, v in {"NoNewPrivileges": "yes", "CapabilityBoundingSet": "", "AmbientCapabilities": "", "ProtectSystem": "strict",
                 "ProtectHome": "yes", "PrivateTmp": "yes", "PrivateDevices": "yes", "RestrictAddressFamilies": "AF_INET AF_INET6 AF_UNIX",
                 "RestrictSUIDSGID": "yes", "MemoryMax": "256M", "LimitNOFILE": "65536", "KillMode": "mixed", "Restart": "on-failure",
                 "UMask": "0077"}.items():
        assert one[k] == v, k
    assert "freeswitch.service" in one["After"].split()
    # TimeoutStopSec = DRAIN_MAX + 60 s (§10.9): the gateway drains, then has a minute to unregister before SIGKILL.
    drain = int(re.search(r"^VOX_GATEWAY_DRAIN_MAX=(\d+)s$", STAGING_ENV.read_text(), re.M).group(1))
    assert int(one["TimeoutStopSec"]) == drain + 60
    # Never a capability, and no port below 1024 in the settings it needs one for.
    env = dict(ln.split("=", 1) for ln in STAGING_ENV.read_text().splitlines() if ln and not ln.startswith("#"))
    assert all(int(env[k].rsplit(":", 1)[1]) > 1024 for k in ("VOX_GATEWAY_ADMIN_LISTEN", "VOX_GATEWAY_PUBLIC_LISTEN"))


def test_the_unit_is_valid_for_debian_12s_systemd(tmp_path):
    """systemd-analyze (systemd 252 on the runner, as on CT 610) reads it without a warning, and scores its exposure."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("no systemd-analyze here")
    unit = tmp_path / "vox-gateway.service"
    unit.write_text(re.sub(r"(?m)^ExecStart=.*$", "ExecStart=/bin/true", UNIT.read_text()))   # the binary is not installed here
    r = subprocess.run(["systemd-analyze", "verify", str(unit)], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout + r.stderr == "", r.stdout + r.stderr
    r = subprocess.run(["systemd-analyze", "security", "--offline=true", str(unit)], capture_output=True, text=True)
    level = float(re.search(r"Overall exposure level for vox-gateway.service: ([0-9.]+)", r.stdout).group(1))
    assert level <= 2.0, r.stdout


def test_the_staging_settings_pass_the_gateways_own_check_and_bind_per_the_plan(binaries, tmp_path):
    """engine/staging/vox-gateway.env holds only settings the gateway knows (§10.2's staging column), and its -check takes them."""
    text = STAGING_ENV.read_text()
    env = dict(ln.split("=", 1) for ln in text.splitlines() if ln and not ln.startswith("#"))
    known = set(re.findall(r'"(VOX_GATEWAY_[A-Z_]+)"', re.search(r"var known = \[\]string\{(.*?)\}", (REPO / "gateway/internal/config/config.go")
                                                                                         .read_text(), re.S).group(1)))
    assert set(env) <= known and not [k for k in env if re.search(r"(?i)secret|password|credential|key", k)]
    assert env["VOX_GATEWAY_ADMIN_LISTEN"] == ADMIN and env["VOX_GATEWAY_PUBLIC_LISTEN"] == PUBLIC and env["VOX_GATEWAY_PUBLIC_NAMES"] == PUBLIC
    assert env["VOX_GATEWAY_FS_WS"] == "ws://127.0.0.1:5191" and env["VOX_GATEWAY_ORIGINS"] == "http://localhost:5183"
    assert env["VOX_GATEWAY_AGENT_URL"] == "http://10.10.0.60:8780" and env["VOX_GATEWAY_PARK_CODE"] == "*5900"
    # The dev stack's staging instance, the one its seeds publish to (so a push names the instance this gateway serves).
    for seed in ("dev_entry_seed.py", "dev_a1_seed.py"):
        assert f'INSTANCE = uuid.UUID("{env["VOX_GATEWAY_INSTANCE_ID"]}")' in (REPO / "api/scripts" / seed).read_text(), seed
    creds = tmp_path / "creds"
    creds.mkdir()
    for c in ("secret", "turn-secret", "agent-secret"):
        (creds / c).write_text(secrets.token_hex(32) + "\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1", "-subj",
                    "/CN=t", "-keyout", str(creds / "tls.key"), "-out", str(creds / "tls.crt")], check=True, capture_output=True)
    r = subprocess.run([str(binaries[0]), "-check"], env={**env, "CREDENTIALS_DIRECTORY": str(creds), "STATE_DIRECTORY": "/var/lib/vox-gateway"},
                       capture_output=True, text=True)
    assert r.returncode == 0 and "the configuration is good" in r.stdout, r.stderr


def test_the_live_settings_are_refused_until_their_placeholders_are_filled_then_pass(binaries, tmp_path):
    """engine/live/vox-gateway-live.env (GATE A1a's proposal, P12) holds placeholders for what only Connor or production knows (live-a's
    instance id, the public name, which the STUN and TURN servers' URLs name too): the gateway's own -check, which gateway/install.sh runs
    on the runner first, refuses it as it is and half filled, so it can never be installed so. Filled in, it passes, and it names every
    setting staging's file does."""
    text = (REPO / "engine/live/vox-gateway-live.env").read_text()
    env = dict(ln.split("=", 1) for ln in text.splitlines() if ln and not ln.startswith("#"))
    staging = dict(ln.split("=", 1) for ln in STAGING_ENV.read_text().splitlines() if ln and not ln.startswith("#"))
    assert set(env) == set(staging) and not [k for k in env if re.search(r"(?i)secret|password|credential|key", k)]
    assert env["VOX_GATEWAY_ADMIN_LISTEN"] == "10.10.0.21:8782" and env["VOX_GATEWAY_PUBLIC_LISTEN"] == "10.10.0.21:8443"
    assert env["VOX_GATEWAY_FS_WS"] == "ws://127.0.0.1:5191" and env["VOX_GATEWAY_AGENT_URL"] == "http://10.10.0.21:8781"
    assert env["VOX_GATEWAY_ORIGINS"] == "https://vox.photonind.com"
    creds = tmp_path / "creds"
    creds.mkdir()
    for c in ("secret", "turn-secret", "agent-secret"):
        (creds / c).write_text(secrets.token_hex(32) + "\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1", "-subj",
                    "/CN=t", "-keyout", str(creds / "tls.key"), "-out", str(creds / "tls.crt")], check=True, capture_output=True)
    run = lambda e: subprocess.run([str(binaries[0]), "-check"], capture_output=True, text=True,   # noqa: E731
                                   env={**e, "CREDENTIALS_DIRECTORY": str(creds), "STATE_DIRECTORY": "/var/lib/vox-gateway"})
    r = run(env)
    assert r.returncode != 0 and "VOX_GATEWAY_INSTANCE_ID" in r.stderr and "VOX_GATEWAY_PUBLIC_NAMES" in r.stderr, r.stdout + r.stderr
    # Half filled (P12 review): the instance id and the public name's own line, but the name left in the STUN and TURN servers' URLs.
    half = {**env, "VOX_GATEWAY_INSTANCE_ID": "7a6b0000-0000-4000-8000-0000000000a1", "VOX_GATEWAY_PUBLIC_NAMES": "live-a.gw.photoninfra.xyz:8443"}
    r = run(half)
    assert r.returncode != 0 and "VOX_GATEWAY_STUN_URLS" in r.stderr and "VOX_GATEWAY_TURN_URLS" in r.stderr, r.stdout + r.stderr
    assert "VOX_GATEWAY_INSTANCE_ID" not in r.stderr and "VOX_GATEWAY_PUBLIC_NAMES" not in r.stderr, r.stderr
    filled = {k: v.replace("<live-a's pbx_instance id>", "7a6b0000-0000-4000-8000-0000000000a1").replace("<live-a.gw.photoninfra.xyz>",
                                                                                                         "live-a.gw.photoninfra.xyz")
              for k, v in env.items()}
    assert not [v for v in filled.values() if "<" in v]
    r = run(filled)
    assert r.returncode == 0 and "the configuration is good" in r.stdout, r.stderr


# ---------------------------------------------------------------------------------------------------------------- first install

def test_a_first_install_writes_settings_credentials_binary_and_unit_then_starts_it(gw_engine, binaries):
    eng = gw_engine
    turn = turn_secret(eng)
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    root = eng.root
    # The settings: the staging file's (its listeners and names are the ones given, which are the file's own here).
    assert settings((root / "etc/vox-gateway.env").read_text()) == settings(STAGING_ENV.read_text())
    # Credentials: each 0600 in a 0700 folder; the gateway's and the agent's from this machine's files; coturn's kept as it was.
    d = root / "etc/vox-gateway/credentials"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    for c in CREDS:
        assert stat.S_IMODE((d / c).stat().st_mode) == 0o600, c
    mine = local_secrets(eng)
    assert (d / "secret").read_text().strip() == mine["gateway-10.10.0.60.secret"] and len(mine["gateway-10.10.0.60.secret"]) == 64
    assert (d / "agent-secret").read_text().strip() == mine["agent-gateway-10.10.0.60.secret"]
    assert (d / "turn-secret").read_text().strip() == turn and mine["agent-gateway-10.10.0.60.secret"] != mine["gateway-10.10.0.60.secret"]
    for name in ("gateway-10.10.0.60.secret", "agent-gateway-10.10.0.60.secret"):
        assert stat.S_IMODE((eng.home / ".config/photonvox" / name).stat().st_mode) == 0o600
    # The certificate: for the public address, P-256; its SPKI pin printed and kept on this machine (not a secret).
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_pem_x509_certificate((d / "tls.crt").read_bytes())
    assert [str(a) for a in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)] \
        == ["10.10.0.60"] and cert.public_key().curve.name == "secp256r1"
    pin = base64.b64encode(hashlib.sha256(cert.public_key().public_bytes(serialization.Encoding.DER,
                                                                         serialization.PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
    assert f"certificate SPKI pin (public; kept in" in r.stdout and pin in r.stdout
    assert (eng.home / ".config/photonvox/gateway-10.10.0.60.pin").read_text().strip() == pin
    # The binary and the unit in place; nothing left aside.
    assert sha(root / "opt/vox-gateway/vox-gateway") == sha(binaries[0]) and not (root / "opt/vox-gateway/vox-gateway.prev").exists()
    assert not list((root / "opt/vox-gateway").glob("*.new"))
    assert (root / "etc/systemd/system/vox-gateway.service").read_text() == UNIT.read_text()
    assert not (root / "etc/systemd/system/vox-gateway.service.d").exists()
    # The SHA-256 compared, the new binary's -check before the restart, then active and listening on its two addresses only.
    assert f"binary copied: sha256 {sha(binaries[0])} on both sides (vox-gateway p9b-test-1)" in r.stdout
    assert "vox-gateway p9b-test-1: the configuration is good" in r.stdout
    sysd = eng.calls("systemctl")
    assert sysd.index("systemctl daemon-reload") < sysd.index("systemctl enable vox-gateway") < sysd.index("systemctl restart vox-gateway")
    s = eng.state()
    assert s["services"]["vox-gateway"] == "active" and s["gateway_starts"] == [
        {"sha256": sha(binaries[0]), "ok": True, "credentials": sorted(CREDS)}]
    assert "ok    vox-gateway is active (vox-gateway p9b-test-1)" in r.stdout
    assert f"ok    vox-gateway listens on {ADMIN} (admin API) and {PUBLIC} (devices) only" in r.stdout
    assert "agent/install.sh root@10.10.0.60" in r.stdout and "--gateway" in r.stdout


def service_account(path: Path, project: str = "photonvox-test") -> str:
    """A service account key file of the form Google's console gives (a throwaway RSA key; the content stays out of every assertion's message)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    path.write_text(json.dumps({"type": "service_account", "project_id": project, "private_key_id": "k1", "private_key": pem,
                                "client_email": f"push@{project}.iam.gserviceaccount.com", "token_uri": "https://oauth2.googleapis.com/token"}))
    return pem


def test_the_push_credential_given_is_written_kept_replaced_and_never_printed(gw_engine, binaries, tmp_path):
    """--fcm-service-account: written through ssh's input (the write path once stopped at `read`, which got no newline), 0600, loaded by a drop-in
    the unit's start sees; the same file kept, a different one replacing it with the old beside it, no option leaving it as it is."""
    eng = gw_engine
    d = eng.root / "etc/vox-gateway/credentials"
    key = tmp_path / "sa.json"
    pem = service_account(key)
    args = ("--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now", "--fcm-service-account", str(key))
    turn_secret(eng)
    r = install(eng, binaries[0], *args)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "credential fcm-service-account written" in r.stdout
    assert (d / "fcm-service-account").read_bytes() == key.read_bytes() and stat.S_IMODE((d / "fcm-service-account").stat().st_mode) == 0o600
    assert "credential fcm-service-account is there: loaded" in r.stdout
    dropin = eng.root / "etc/systemd/system/vox-gateway.service.d/fcm-service-account.conf"
    assert dropin.read_text().splitlines()[-1] == f"LoadCredential=fcm-service-account:/etc/vox-gateway/credentials/fcm-service-account".replace("/etc/", f"{eng.root}/etc/")
    assert eng.state()["gateway_starts"][-1]["ok"] and "fcm-service-account" in eng.state()["gateway_starts"][-1]["credentials"]
    assert pem.splitlines()[1] not in out and "private_key" not in out
    # The same file again: kept.
    r = install(eng, binaries[0], *args)
    assert r.returncode == 0 and "credential fcm-service-account kept (the same as the file given)" in r.stdout
    assert not list(d.glob("fcm-service-account.old-*")) and not list(d.glob("*.new"))
    # Another file: replaces it, the old one kept 0600.
    old = key.read_bytes()
    pem2 = service_account(key, "photonvox-test-2")
    r = install(eng, binaries[0], *args)
    assert r.returncode == 0 and "credential fcm-service-account replaced (the old one kept as fcm-service-account.old-" in r.stdout
    assert (d / "fcm-service-account").read_bytes() == key.read_bytes()
    kept = list(d.glob("fcm-service-account.old-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == old and stat.S_IMODE(kept[0].stat().st_mode) == 0o600
    assert pem2.splitlines()[1] not in r.stdout + r.stderr
    # No option: the credential stays (and stays loaded).
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 0 and (d / "fcm-service-account").read_bytes() == key.read_bytes() and dropin.exists()


def test_the_check_on_the_engine_runs_before_anything_is_swapped(gw_engine, binaries):
    """The order of what reaches the engine: the new binary copied and its sha256 read, the credentials, its -check over the new settings,
    and only then the swap and the restart."""
    first(gw_engine, binaries[0])
    log = [ln for ln in gw_engine.log_file.read_text().splitlines() if ln.split(" ", 1)[0] in ("ssh", "scp", "systemctl")]
    at = lambda pred: next(i for i, ln in enumerate(log) if pred(ln))     # noqa: E731
    copied = at(lambda ln: ln.startswith("scp ") and ln.endswith("/opt/vox-gateway/vox-gateway.new"))
    summed = at(lambda ln: "sha256sum" in ln and "vox-gateway.new" in ln)
    creds = at(lambda ln: "IFS= read -r gw" in ln)
    settings = at(lambda ln: "cat > " in ln and "vox-gateway.env.new" in ln)
    swapped = at(lambda ln: "mv vox-gateway.new vox-gateway" in ln)
    restarted = at(lambda ln: ln == "systemctl restart vox-gateway")
    assert copied < summed < creds < settings < swapped < restarted


def test_the_secret_the_engine_already_has_is_kept_and_a_difference_is_reported_unseen(gw_engine, binaries):
    eng = gw_engine
    d = eng.root / "etc/vox-gateway/credentials"
    turn_secret(eng)
    theirs = "e" * 64
    (d / "secret").write_text(theirs + "\n")
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (d / "secret").read_text().strip() == theirs
    assert "credential secret kept: it DIFFERS from gateway-<host>.secret on this machine" in r.stdout
    mine = local_secrets(eng)["gateway-10.10.0.60.secret"]
    assert theirs not in r.stdout + r.stderr and mine not in r.stdout + r.stderr


def test_a_missing_turn_secret_comes_from_this_machine_or_stops_the_install(gw_engine, binaries):
    eng = gw_engine
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 2 and "install coturn first" in r.stderr
    assert not eng.calls("scp") and not (eng.root / "etc/vox-gateway").exists() and not (eng.root / "opt/vox-gateway").exists()
    conf = eng.home / ".config/photonvox"
    (conf / "turn-10.10.0.60.secret").write_text("t" * 64 + "\n")
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (eng.root / "etc/vox-gateway/credentials/turn-secret").read_text().strip() == "t" * 64 and "credential turn-secret written" in r.stdout


def test_without_a_certificate_it_needs_test_cert(gw_engine, binaries):
    eng = gw_engine
    turn_secret(eng)
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--now")
    assert r.returncode == 2 and "--test-cert" in r.stderr and not eng.calls("scp")
    assert not (eng.root / "etc/vox-gateway/credentials/secret").exists()


def test_the_agent_secret_is_p8s_runner_file_and_never_the_agents_main_one(gw_engine, binaries):
    eng = gw_engine
    conf = eng.home / ".config/photonvox"
    conf.mkdir(parents=True)
    (conf / "agent-gateway-10.10.0.60.secret").write_text("g" * 64 + "\n")      # agent/install.sh --gateway ran first: it is used as it is
    first(eng, binaries[0])
    assert (eng.root / "etc/vox-gateway/credentials/agent-secret").read_text().strip() == "g" * 64
    # A runner where the two files hold the same secret: refused before anything is sent.
    (eng.tmp / "second").mkdir()
    eng2 = type(eng)(eng.tmp / "second")
    conf2 = eng2.home / ".config/photonvox"
    conf2.mkdir(parents=True)
    (conf2 / "agent-10.10.0.60.secret").write_text("m" * 64 + "\n")
    (conf2 / "agent-gateway-10.10.0.60.secret").write_text("m" * 64 + "\n")
    turn_secret(eng2)
    r = eng2.run("gateway/install.sh", DEST, str(eng2.tmp / "key"), "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now", "--binary",
                 str(binaries[0]))
    assert r.returncode == 2 and "equals the agent's main secret" in r.stderr and not eng2.calls("scp")


# ---------------------------------------------------------------------------------------------------------------- refusals before the engine

def test_bad_input_is_refused_before_the_engine_is_touched(gw_engine, binaries, tmp_path):
    eng = gw_engine
    key = str(eng.tmp / "key")
    for args in (["root@10.10.0.60;id", key], ["10.10.0.60", key], [DEST], [DEST, key, "extra"],
                 [DEST, key, "--admin", "8.8.8.8:8782"], [DEST, key, "--admin", "0.0.0.0:8782"], [DEST, key, "--admin", "10.10.0.60"],
                 [DEST, key, "--admin", "10.10.0.300:8782"], [DEST, key, "--public", "127.0.0.1:8443"], [DEST, key, "--public", "0.0.0.0:8443"],
                 [DEST, key, "--when-idle=10x"], [DEST, key, "--now", "--when-idle"], [DEST, key, "--restart"],
                 [DEST, key, "--rollback", "--admin", ADMIN], [DEST, key, "--rollback", "--test-cert"], [DEST, key, "--env", "/nonexistent"],
                 [DEST, key, "--binary", str(tmp_path / "missing")]):
        r = eng.run("gateway/install.sh", *args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    assert not eng.calls()


def test_settings_the_gateway_refuses_stop_the_install_with_the_reason_and_never_a_value(gw_engine, binaries, tmp_path):
    eng = gw_engine
    turn_secret(eng)
    bad = tmp_path / "bad.env"
    bad.write_text(STAGING_ENV.read_text() + "VOX_GATEWAY_SECRET=hunter2-not-a-setting-0123456789abcdef\nVOX_GATEWAY_ORIGINS=*\n")
    r = install(eng, binaries[0], "--env", str(bad), "--test-cert", "--now")
    assert r.returncode == 2 and "the gateway refuses these settings" in r.stderr
    assert "VOX_GATEWAY_SECRET is not a setting" in r.stderr and "VOX_GATEWAY_ORIGINS" in r.stderr
    assert "hunter2" not in r.stdout + r.stderr
    # Only the read of what the engine holds reached it.
    assert not eng.calls("scp") and not (eng.root / "opt/vox-gateway").exists() and not (eng.root / "etc/vox-gateway.env").exists()
    assert len(eng.calls("ssh")) == 1


def test_a_damaged_secret_file_on_this_machine_is_never_sent(gw_engine, binaries):
    eng = gw_engine
    turn_secret(eng)
    conf = eng.home / ".config/photonvox"
    for held in ("short\n", "", "a" * 40 + "\n" + "b" * 40 + "\n", "c" * 30 + " " + "d" * 30 + "\n"):
        (conf / "gateway-10.10.0.60.secret").write_text(held)
        r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
        assert r.returncode == 2 and "gateway-10.10.0.60.secret" in r.stderr, held
        assert (conf / "gateway-10.10.0.60.secret").read_text() == held
    assert not eng.calls("scp") and not (eng.root / "etc/vox-gateway/credentials/secret").exists()


# ---------------------------------------------------------------------------------------------------------------- on the engine

def test_a_damaged_copy_is_never_swapped_in(gw_engine, binaries):
    eng = gw_engine
    first(eng, binaries[0])
    eng.change(scp_damages=True)
    eng.clear_log()
    r = install(eng, binaries[1], "--now")
    assert r.returncode == 1 and "SHA-256" in r.stderr and "nothing was swapped" in r.stderr
    assert sha(eng.root / "opt/vox-gateway/vox-gateway") == sha(binaries[0]) and eng.calls("systemctl") == ["systemctl is-active vox-gateway"]


def test_a_new_binary_that_refuses_the_engines_credentials_is_never_swapped_in(gw_engine, binaries):
    eng = gw_engine
    first(eng, binaries[0])
    agent = eng.root / "etc/vox-gateway/credentials/agent-secret"
    agent.write_text("too-short\n")                      # a hand edit gone wrong: the running gateway still holds its copy
    eng.clear_log()
    r = install(eng, binaries[1], "--now")
    assert r.returncode == 1 and "vox-gateway.new -check refused" in r.stderr and "credential agent-secret must be one line" in r.stderr
    assert "too-short" not in r.stdout + r.stderr
    assert sha(eng.root / "opt/vox-gateway/vox-gateway") == sha(binaries[0]) and not (eng.root / "opt/vox-gateway/vox-gateway.env.new").exists()
    assert "systemctl restart vox-gateway" not in eng.calls("systemctl") and eng.state()["services"]["vox-gateway"] == "active"


def test_it_fails_when_the_gateway_listens_anywhere_else(gw_engine, binaries):
    eng = gw_engine
    turn_secret(eng)
    eng.change(gateway_extra_listen=["0.0.0.0:9999"])
    r = install(eng, binaries[0], "--admin", ADMIN, "--public", PUBLIC, "--test-cert", "--now")
    assert r.returncode == 1 and "FAIL  vox-gateway listens on" in r.stderr and "0.0.0.0:9999" in r.stderr


def test_a_previous_secret_is_loaded_only_while_it_is_there(gw_engine, binaries):
    eng = gw_engine
    first(eng, binaries[0])
    d = eng.root / "etc/vox-gateway/credentials"
    (d / "previous-secret").write_text("p" * 64 + "\n")
    r = install(eng, binaries[1], "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    dropin = eng.root / "etc/systemd/system/vox-gateway.service.d/previous-secret.conf"
    assert dropin.read_text() == f"[Service]\nLoadCredential=previous-secret:{d}/previous-secret\n"   # /etc/... on the engine
    assert eng.state()["gateway_starts"][-1]["credentials"] == sorted(CREDS + ("previous-secret",))
    (d / "previous-secret").unlink()
    r = install(eng, binaries[0], "--now")
    assert r.returncode == 0 and not dropin.exists() and eng.state()["gateway_starts"][-1]["credentials"] == sorted(CREDS)


# ---------------------------------------------------------------------------------------------------------------- updates and rollback

def test_an_update_keeps_the_settings_and_credentials_and_changes_only_the_lines_named(gw_engine, binaries, tmp_path):
    eng = gw_engine
    first(eng, binaries[0])
    env = eng.root / "etc/vox-gateway.env"
    env.write_text(env.read_text().replace("VOX_GATEWAY_LOG_LEVEL=info", "VOX_GATEWAY_LOG_LEVEL=debug"))   # a hand edit
    d = eng.root / "etc/vox-gateway/credentials"
    before = {c: (d / c).read_bytes() for c in CREDS}
    # The same binary and nothing named: everything kept as it is.
    r = install(eng, binaries[1], "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "updating: /etc/vox-gateway.env on 10.10.0.60 is kept as it is" in r.stdout and "VOX_GATEWAY_LOG_LEVEL=debug" in env.read_text()
    assert {c: (d / c).read_bytes() for c in CREDS} == before and "credential secret kept (the same as this machine's)" in r.stdout
    assert not list(env.parent.glob("vox-gateway.env.bak-a1-*"))
    # The binary before is .prev; the new one is current.
    assert sha(eng.root / "opt/vox-gateway/vox-gateway") == sha(binaries[1])
    assert sha(eng.root / "opt/vox-gateway/vox-gateway.prev") == sha(binaries[0])
    # One line named: that line alone changes, the old file is backed up.
    r = install(eng, binaries[1], "--admin", "10.10.0.60:8790", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VOX_GATEWAY_ADMIN_LISTEN set to 10.10.0.60:8790" in r.stdout
    lines = env.read_text().splitlines()
    assert "VOX_GATEWAY_ADMIN_LISTEN=10.10.0.60:8790" in lines and "VOX_GATEWAY_LOG_LEVEL=debug" in lines
    assert sum(ln.startswith("VOX_GATEWAY_ADMIN_LISTEN=") for ln in lines) == 1
    assert len(list(env.parent.glob("vox-gateway.env.bak-a1-*"))) == 1 and {c: (d / c).read_bytes() for c in CREDS} == before
    assert "ok    vox-gateway listens on 10.10.0.60:8790 (admin API) and 10.10.0.60:8443 (devices) only" in r.stdout
    # A new public listener the names do not cover: said so (devices sign the name they dial).
    r = install(eng, binaries[1], "--public", "10.10.0.60:9443", "--now")
    assert r.returncode == 0 and "VOX_GATEWAY_PUBLIC_NAMES does not name the new public listener" in r.stdout
    # --env on an update is refused, and nothing changes.
    other = tmp_path / "other.env"
    other.write_text(STAGING_ENV.read_text())
    text = env.read_text()
    eng.clear_log()
    r = install(eng, binaries[0], "--env", str(other), "--now")
    assert r.returncode == 2 and "--env is refused" in r.stderr and env.read_text() == text and not eng.calls("scp")


def test_rollback_swaps_the_previous_binary_back_after_its_own_check(gw_engine, binaries):
    eng = gw_engine
    first(eng, binaries[0])
    r = eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now")
    assert r.returncode == 1 and "no /opt/vox-gateway/vox-gateway.prev" in r.stderr
    assert install(eng, binaries[1], "--now").returncode == 0
    r = eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "the previous binary passes -check: vox-gateway p9b-test-1" in r.stdout
    opt = eng.root / "opt/vox-gateway"
    assert sha(opt / "vox-gateway") == sha(binaries[0]) and sha(opt / "vox-gateway.prev") == sha(binaries[1])
    assert eng.state()["gateway_starts"][-1] == {"sha256": sha(binaries[0]), "ok": True, "credentials": sorted(CREDS)}
    assert "ok    vox-gateway is active (vox-gateway p9b-test-1)" in r.stdout
    # Again: back to the newer one.
    assert eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now").returncode == 0
    assert sha(opt / "vox-gateway") == sha(binaries[1])


def test_a_rollback_after_a_build_that_fails_at_start_is_not_refused_by_the_start_limit(gw_engine, binaries):
    """A new build passes -check but fails when it starts (a listener address the host lacks, a sandbox option the container refuses).
    systemd retries it until the unit's start limit, which counts manual starts too (systemd.unit(5)): without `reset-failed` the
    rollback's restart would be refused as well, after the binaries were swapped, and a second --rollback would put the failing one back."""
    eng = gw_engine
    first(eng, binaries[0])
    eng.change(gateway_fails_at_start=[sha(binaries[1])])
    r = install(eng, binaries[1], "--now")
    assert r.returncode == 1 and "FAIL  vox-gateway is not active" in r.stderr, r.stdout + r.stderr
    assert f"/opt/vox-gateway/vox-gateway is vox-gateway p9b-test-2, sha256 {sha(binaries[1])}" in r.stderr
    assert f"/opt/vox-gateway/vox-gateway.prev is vox-gateway p9b-test-1, sha256 {sha(binaries[0])}" in r.stderr
    assert "--rollback puts vox-gateway.prev back" in r.stderr
    s = eng.state()
    assert s["gateway_start_limit_hit"] and s["services"]["vox-gateway"] == "failed" and len(s["gateway_starts"]) == 1 + 5
    # The rollback, at once (well inside the 300 s): the limit cleared first, then the build before starts.
    eng.clear_log()
    r = eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    opt = eng.root / "opt/vox-gateway"
    assert sha(opt / "vox-gateway") == sha(binaries[0]) and sha(opt / "vox-gateway.prev") == sha(binaries[1])
    s = eng.state()
    assert s["services"]["vox-gateway"] == "active" and s["gateway_starts"][-1] == {"sha256": sha(binaries[0]), "ok": True,
                                                                                    "credentials": sorted(CREDS)}
    sysd = eng.calls("systemctl")
    assert sysd.index("systemctl reset-failed vox-gateway") < sysd.index("systemctl restart vox-gateway")
    # A rollback whose own restart fails says what is where, and that running the toggle again would put back what it rolled back from.
    r = eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now")
    assert r.returncode == 1 and "FAIL  vox-gateway is not active" in r.stderr
    assert f"/opt/vox-gateway/vox-gateway is vox-gateway p9b-test-2, sha256 {sha(binaries[1])}" in r.stderr
    assert "the rollback's restart failed: do not run --rollback again" in r.stderr


def test_the_same_build_again_keeps_the_build_before_for_rollback(gw_engine, binaries):
    """A re-run with the build that runs (a renewed certificate, a listener moved, or L2 #16 installing what L1 installed) restarts the
    gateway but swaps nothing, so vox-gateway.prev is still the build before and --rollback still means something."""
    eng = gw_engine
    first(eng, binaries[0])
    r = install(eng, binaries[0], "--now")
    assert r.returncode == 0 and "not swapped, so vox-gateway.prev is kept as it was (none yet)" in r.stdout, r.stdout + r.stderr
    opt = eng.root / "opt/vox-gateway"
    assert not (opt / "vox-gateway.prev").exists()
    assert install(eng, binaries[1], "--now").returncode == 0
    starts = len(eng.state()["gateway_starts"])
    r = install(eng, binaries[1], "--admin", "10.10.0.60:8790", "--now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"the same build as the one running (sha256 {sha(binaries[1])}): not swapped" in r.stdout
    assert "vox-gateway.prev is kept as it was (the build before, for --rollback)" in r.stdout
    assert sha(opt / "vox-gateway") == sha(binaries[1]) and sha(opt / "vox-gateway.prev") == sha(binaries[0])
    assert not list(opt.glob("*.new"))
    assert [x["sha256"] for x in eng.state()["gateway_starts"][starts:]] == [sha(binaries[1])]       # restarted all the same
    assert "ok    vox-gateway listens on 10.10.0.60:8790 (admin API) and 10.10.0.60:8443 (devices) only" in r.stdout


def test_when_idle_waits_for_the_calls_to_end_and_gives_up_without_swapping(gw_engine, binaries):
    eng = gw_engine
    first(eng, binaries[0])
    # Busy, then idle after two sleeps: it waits, then swaps.
    heartbeat(eng, active=1)
    eng.change(idle_after_sleeps=eng.state().get("sleeps", 0) + 2)
    r = install(eng, binaries[1], "--when-idle=1m")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "waiting for the gateway to be idle (1 call(s) up)" in r.stdout and "the gateway is idle" in r.stdout
    assert sha(eng.root / "opt/vox-gateway/vox-gateway") == sha(binaries[1])
    # Busy throughout: it stops after the time given, with the running gateway untouched. A stale heartbeat counts as busy.
    for age, why in ((0, "1 call(s) up"), (120, "the heartbeat is older than 30 s")):
        heartbeat(eng, active=1, age_s=age)
        eng.change(idle_after_sleeps=None)
        eng.clear_log()
        r = install(eng, binaries[0], "--when-idle=30s")
        assert r.returncode == 1 and f"STOP: still busy after 30s ({why})" in r.stderr, r.stdout + r.stderr
        assert sha(eng.root / "opt/vox-gateway/vox-gateway") == sha(binaries[1]) and "systemctl restart vox-gateway" not in eng.calls("systemctl")
    # The default waits too (10 minutes); a stopped gateway is idle.
    eng.change(services={**eng.state()["services"], "vox-gateway": "inactive"})
    r = install(eng, binaries[0])
    assert r.returncode == 0 and "the gateway is idle" in r.stdout


# ---------------------------------------------------------------------------------------------------------------- secrets

def test_no_secret_is_printed_or_put_on_a_command_line(gw_engine, binaries):
    """The gateway's, the agent's and coturn's secrets (and the TLS key) never reach the terminal or any command line."""
    eng = gw_engine
    outs = [first(eng, binaries[0])]
    outs.append(install(eng, binaries[1], "--admin", "10.10.0.60:8790", "--now"))
    outs.append(eng.run("gateway/install.sh", DEST, str(eng.tmp / "key"), "--rollback", "--now"))
    printed = "\n".join(r.stdout + r.stderr for r in outs)
    commands = eng.log_file.read_text()
    d = eng.root / "etc/vox-gateway/credentials"
    for name in ("secret", "agent-secret", "turn-secret"):
        value = (d / name).read_text().strip()
        assert value not in printed and value not in commands, name
    key = (d / "tls.key").read_text()
    body = "".join(key.splitlines()[1:-1])
    assert body[:40] not in printed and "PRIVATE KEY" not in printed


def test_the_installer_is_listed_and_executable():
    for p in ("gateway/install.sh",):
        assert (REPO / p).stat().st_mode & 0o111, p
        assert subprocess.run(["bash", "-n", str(REPO / p)]).returncode == 0
