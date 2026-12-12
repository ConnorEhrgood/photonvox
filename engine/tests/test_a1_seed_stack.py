"""scripts/dev-stack.sh seed-a1 (docs/A1-PLAN.md §12.7), on the runner's side, with a fake ssh: the seed's inputs (staging's adapter login,
the agent's and the gateway's secrets, the people's subjects, the mode) go on standard input ahead of api/scripts/dev_a1_seed.py, never on a
command line; the bootstrap that runs in the API container reads them in that order (run here, for real, with a stand-in for the seed); the
desk phones' passwords go straight into a 0600 file, never to the terminal, and a wrong answer writes nothing; without the gateway's secret
it stops before reaching LXC 800. And the seed names the gateway gateway/install.sh sets up on staging. Nothing here reaches a host.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SEED = (REPO / "api/scripts/dev_a1_seed.py").read_text()
SECRETS = {"staging-adapter.pass": "adapter-canary-password-0123456789", "agent-10.10.0.60.secret": "a" * 64,
           "gateway-10.10.0.60.secret": "g" * 64}
PASSWORDS = {"201": "sip-canary-201-abcdefgh", "202": "sip-canary-202-abcdefgh", "204": "sip-canary-204-abcdefgh"}

# The fake ssh: it records its arguments, keeps what came on standard input and answers as the seed would for the mode on line 5.
SSH = r'''#!/bin/bash
n=$(ls "$FAKE_DIR"/stdin-* 2>/dev/null | wc -l)
printf '%s\n' "$*" >> "$FAKE_DIR/argv.log"
printf '%s' "${@: -1}" > "$FAKE_DIR/cmd-$n"
cat > "$FAKE_DIR/stdin-$n"
mode=$(sed -n 5p "$FAKE_DIR/stdin-$n")
if [ "$mode" = phones ]; then cat "$FAKE_DIR/phones.json"; else echo '{"organization_id": "a1", "state": "ready", "pushed": {"ok": true}}'; fi
'''


def run(tmp: Path, phones: dict | None = None, subjects: dict | None = None, secrets: dict | None = None) -> subprocess.CompletedProcess:
    home, fake = tmp / "home", tmp / "fake"
    conf = home / ".config/photonvox"
    conf.mkdir(parents=True, exist_ok=True)
    fake.mkdir(exist_ok=True)
    for name, value in (SECRETS if secrets is None else secrets).items():
        (conf / name).write_text(value + "\n")
    if subjects is not None:
        (conf / "a1-subjects.json").write_text(json.dumps(subjects))
    (fake / "phones.json").write_text(json.dumps(PASSWORDS if phones is None else phones))
    (fake / "bin").mkdir(exist_ok=True)
    (fake / "bin/ssh").write_text(SSH)
    (fake / "bin/ssh").chmod(0o755)
    return subprocess.run(["bash", str(REPO / "scripts/dev-stack.sh"), "seed-a1"], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "HOME": str(home), "PATH": f"{fake / 'bin'}:{os.environ['PATH']}", "FAKE_DIR": str(fake)})


def test_seed_a1_sends_its_inputs_on_standard_input_and_writes_the_phones_file_unseen(tmp_path):
    r = run(tmp_path, subjects={"u-ada": "dev-sub-ada", "admin": "dev-sub-admin"})
    assert r.returncode == 0, r.stdout + r.stderr
    fake, conf = tmp_path / "fake", tmp_path / "home/.config/photonvox"
    # Two runs in the API container: the seed, then the phones.
    for i, mode in enumerate(("seed", "phones")):
        lines = (fake / f"stdin-{i}").read_text().split("\n", 5)
        assert lines[0] == f"postgresql+psycopg://photonvox_adapter:{SECRETS['staging-adapter.pass']}@10.10.0.60:5432/fusionpbx"
        assert lines[1:4] == [SECRETS["agent-10.10.0.60.secret"], SECRETS["gateway-10.10.0.60.secret"],
                              json.dumps({"u-ada": "dev-sub-ada", "admin": "dev-sub-admin"})]
        assert lines[4] == mode and lines[5] == SEED
    # Nothing secret on a command line or on the terminal.
    argv = (fake / "argv.log").read_text()
    for value in [*SECRETS.values(), *PASSWORDS.values()]:
        assert value not in argv and value not in r.stdout + r.stderr
    assert "lxc800" in argv and "exec -T api python -c" in argv
    # The passwords file: whole, 0600, as the API answered.
    f = conf / "a1-phones.json"
    assert json.loads(f.read_text()) == PASSWORDS and stat.S_IMODE(f.stat().st_mode) == 0o600 and not (conf / "a1-phones.json.new").exists()
    assert "a1-phones.json (0600)" in r.stdout


def test_the_bootstrap_in_the_container_reads_the_inputs_in_order(tmp_path):
    """The python -c that runs in the API container, run here with the inputs as sent and a stand-in for the seed's code."""
    assert run(tmp_path).returncode == 0
    fake = tmp_path / "fake"
    cmd = (fake / "cmd-1").read_text()
    code = re.search(r"python -c '(.*)'$", cmd, re.S).group(1)
    head = (fake / "stdin-1").read_text().split("\n")[:5]
    stand_in = 'import json; print(json.dumps({k: globals()[k] for k in ("URL", "SECRET", "GATEWAY_SECRET", "SUBJECTS", "MODE", "__name__")}))'
    out = subprocess.run(["python3", "-c", code], input="\n".join(head) + "\n" + stand_in + "\n", capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got == {"URL": head[0], "SECRET": head[1], "GATEWAY_SECRET": head[2], "SUBJECTS": "{}", "MODE": "phones", "__name__": "seed"}


def test_seed_a1_writes_nothing_on_a_wrong_answer_and_stops_without_the_gateways_secret(tmp_path):
    r = run(tmp_path, phones={"201": "x" * 20, "202": "y" * 20})               # 204 missing
    conf = tmp_path / "home/.config/photonvox"
    assert r.returncode == 1 and not (conf / "a1-phones.json").exists() and not (conf / "a1-phones.json.new").exists()
    assert "were not written" in r.stderr
    other = tmp_path / "other"
    other.mkdir()
    r = run(other, secrets={k: v for k, v in SECRETS.items() if not k.startswith("gateway-")})
    assert r.returncode == 1 and "install the gateway on staging first" in r.stderr and not (other / "fake/argv.log").exists()
    bad = tmp_path / "bad"
    bad.mkdir()
    r = run(bad, subjects=["not", "an", "object"])
    assert r.returncode == 1 and "a1-subjects.json must be" in r.stderr and not (bad / "fake/argv.log").exists()


def test_the_seed_names_the_gateway_install_sh_sets_up_on_staging():
    env = dict(ln.split("=", 1) for ln in (REPO / "engine/staging/vox-gateway.env").read_text().splitlines() if ln and not ln.startswith("#"))
    consts = dict(re.findall(r'^(INSTANCE|GATEWAY_ADMIN|GATEWAY_DEVICES) = (?:uuid\.UUID\()?"([^"]+)"', SEED, re.M))
    assert consts == {"INSTANCE": env["VOX_GATEWAY_INSTANCE_ID"], "GATEWAY_ADMIN": "http://" + env["VOX_GATEWAY_ADMIN_LISTEN"],
                      "GATEWAY_DEVICES": f"wss://{env['VOX_GATEWAY_PUBLIC_NAMES'].split(',')[0]}/v1/device"}
