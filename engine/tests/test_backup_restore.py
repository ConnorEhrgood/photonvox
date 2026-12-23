"""backup_engine.sh and restore_engine.sh (docs/ENGINE.md "Backup and restore"; December audit 2026-12-22: VOX-B-10, OPS-14, OPS-15, OPS-6),
on a machine that is a folder, with conftest.py's PostgreSQL. A backup is made, checked and restored for real; nothing reaches a host."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

LIVE = Path(__file__).resolve().parent.parent / "live"
FILES = {"etc/fusionpbx/config.conf": "database.0.password = restored-pw\n", "etc/freeswitch/vars.xml": "<X/>\n",
         "etc/vox-gateway/credentials/turn-secret": "t\n", "etc/vox-gateway.env": "A=1\n", "opt/vox-gateway/vox-gateway": "bin\n",
         "etc/coturn/tls/turn.crt": "crt\n", "etc/turnserver.conf": "realm=x\n", "var/lib/freeswitch/storage/voicemail/1.wav": "wav\n",
         "var/lib/freeswitch/recordings/a.wav": "wav\n", "usr/share/freeswitch/scripts/app.lua": "--\n", "etc/debian_version": "12.15\n",
         "var/cache/fusionpbx/dialplan.x": "stale\n"}


class Box:
    def __init__(self, tmp: Path, db):
        self.tmp, self.db, self.root = tmp, db, tmp / "engine"
        for name, text in FILES.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        (self.root / "var/lib/freeswitch/recordings/long.wav").write_bytes(os.urandom(5000))
        db("do $$ begin if not exists (select 1 from pg_roles where rolname = 'fusionpbx') then create role fusionpbx login superuser; end if; end $$")
        for d in ("var/tmp", "root", "var/log/freeswitch"):
            (self.root / d).mkdir(parents=True)
        self.bin = tmp / "bin"
        self.bin.mkdir()
        for name, body in {
            "runuser": 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"', "hostname": 'cat "$BOX/hostname"', "sleep": "exit 0",
            "systemctl": 'echo "systemctl $*" >> "$BOX/log"; [ "$1" = is-active ] && exit 0; exit 0',
            "fs_cli": 'case "$2" in "show channels count") printf "\\n%s total.\\n" "$(cat "$BOX/channels")";; esac', "freeswitch": "exit 0",
        }.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)
        (tmp / "hostname").write_text("fusionpbx-a\n")
        (tmp / "channels").write_text("0")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=test", "-keyout", str(tmp / "key.pem"),
                        "-out", str(tmp / "cert.pem")], check=True, capture_output=True)
        self.sha = hashlib.sha256((tmp / "cert.pem").read_bytes()).hexdigest()

    def run(self, script: str, *args: str, reader: str = "", **env: str) -> subprocess.CompletedProcess:
        """Runs the script as root on the machine; `reader`: a command that reads what it says (the exit is the script's)."""
        text = (LIVE / script).read_text().replace("tar -C /", f"tar -C {self.root}/").replace('[ -e "/$p" ]', f'[ -e "{self.root}/$p" ]')
        for d in ("/var/lib/freeswitch", "/var/tmp/photonvox", "/var/cache/fusionpbx", "/etc/fusionpbx/config.conf", "/etc/debian_version", "/etc/freeswitch/vars.xml",
                  "/root/photon-changes", "/var/www/fusionpbx"):
            text = text.replace(":/usr/sbin", f":{self.tmp}/sbin").replace(" " + d, f" {self.root}{d}").replace("=" + d, f"={self.root}{d}").replace(":=" + d, f":={self.root}{d}")
        p = self.tmp / script
        p.write_text(text)
        cmd = ["bash", "-c", f'bash "$0" "$@" 2>&1 | {reader}; exit ${{PIPESTATUS[0]}}'] if reader else ["bash"]
        return subprocess.run([*cmd, str(p), *args], capture_output=True, text=True, timeout=120,
                              env={**os.environ, **self.db.env, "PATH": f"{self.bin}:{os.environ['PATH']}", "BOX": str(self.tmp), **env})

    def backups(self) -> list[Path]:
        return sorted((self.root / "root/engine-backups").glob("engine-*"))

    def stopped(self) -> bool:
        return (self.tmp / "log").exists() and "stop freeswitch" in (self.tmp / "log").read_text()


@pytest.fixture
def box(tmp_path, db):
    return Box(tmp_path, db)


def make(box, *args, **env) -> subprocess.CompletedProcess:
    return box.run("backup_engine.sh", str(box.root / "root/engine-backups"), *args, **env)


def test_a_sealed_backup_in_pieces_restores_the_machine(box):
    r = make(box, str(box.tmp / "cert.pem"), CERT_SHA=box.sha, PIECE="20k")
    assert r.returncode == 0, r.stdout + r.stderr
    [b] = box.backups()
    names = {p.name for p in b.iterdir()}
    assert {"MANIFEST", "fusionpbx.dump.enc.000", "fusionpbx.dump.enc.001", "files.tar.gz.enc.000"} <= names and "fusionpbx.dump" not in names
    assert not list(b.parent.glob(".partial*")) and all(p.stat().st_mode & 0o077 == 0 for p in b.iterdir())
    manifest = (b / "MANIFEST").read_text()
    for new in ("etc/vox-gateway", "opt/vox-gateway", "etc/coturn", "etc/turnserver.conf"):                      # OPS-14
        assert new in manifest.split("files in the tar", 1)[1].splitlines()[0]
    # The engine goes on and breaks: a domain more, files changed. The restore brings the backup's state back.
    box.db("insert into v_domains values (gen_random_uuid(), 'later.vox.test', true)")
    (box.root / "etc/vox-gateway.env").write_text("broken")
    args = [str(b), "--key", str(box.tmp / "key.pem"), "--cert", str(box.tmp / "cert.pem")]
    r = box.run("restore_engine.sh", *args, "--target", "fusionpbx-a")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.db("select domain_name from v_domains order by 1") == [("adapter.vox.test",), ("spike.vox.test",)]
    assert (box.root / "etc/vox-gateway.env").read_text() == "A=1\n" and not (box.root / "var/cache/fusionpbx/dialplan.x").exists()
    assert box.db("select enabled from v_gateways") == [(False,)]
    assert "ALL GATEWAYS ARE OFF" in r.stdout and "911 DOES NOT WORK" in r.stdout and "restored-pw" not in r.stdout + r.stderr
    # VOX-B-10: what was there is kept, and it holds the domain the restore took away.
    [old] = (box.root / "root/photon-changes").glob("before-restore-*")
    assert (old / "etc.tar.gz").stat().st_size > 0 and old.stat().st_mode & 0o077 == 0
    listed = subprocess.run(["pg_restore", "-a", "-t", "v_domains", "-f", "-", str(old / "fusionpbx.dump")], capture_output=True, text=True, check=True).stdout
    assert "later.vox.test" in listed
    # A sealed backup from before 2026-12-22 (one file for each part) is taken too.
    for part in ("fusionpbx.dump", "files.tar.gz"):
        whole = b"".join(subprocess.run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER", "-in", str(p), "-inkey", str(box.tmp / "key.pem")],
                                        capture_output=True, check=True).stdout for p in sorted(b.glob(part + ".enc.*")))
        for p in b.glob(part + ".enc.*"):
            p.unlink()
        subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-stream", "-aes-256-cbc", "-outform", "DER", "-out", str(b / f"{part}.enc"), str(box.tmp / "cert.pem")],
                       input=whole, check=True)
        manifest = "\n".join(ln for ln in manifest.splitlines() if f" {part}.enc" not in ln)
        manifest += f"\npart              {part}.enc 1 {hashlib.sha256((b / f'{part}.enc').read_bytes()).hexdigest()}"
    (b / "MANIFEST").write_text(manifest + "\n")
    r = box.run("restore_engine.sh", *args, "--target", "fusionpbx-a")
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_restore_refuses_before_it_stops_or_erases_anything(box):
    assert make(box).returncode == 0
    [b] = box.backups()
    box.db("insert into v_domains values (gen_random_uuid(), 'customer.vox.test', true)")

    def refused(want: str, *args: str) -> None:
        r = box.run("restore_engine.sh", str(b), *args)
        assert r.returncode != 0 and want in r.stderr, (args, r.stdout, r.stderr)
        assert box.db("select count(*) from v_domains where domain_name = 'customer.vox.test'") == [(1,)] and not box.stopped(), args
        assert (box.root / "var/cache/fusionpbx/dialplan.x").exists()
    refused("--target <hostname> is needed. This machine is fusionpbx-a")
    refused("this is fusionpbx-a, not vox-scratch-drill", "--target", "vox-scratch-drill")
    (box.tmp / "channels").write_text("3")
    refused("3 channel(s) up", "--target", "fusionpbx-a")
    (box.tmp / "channels").write_text("0")
    (box.tmp / "hostname").write_text("vox-scratch-drill\n")
    refused("would let vox-scratch-drill use fusionpbx-a's trunks", "--target", "vox-scratch-drill", "--keep-gateways")
    dump = b / "fusionpbx.dump"
    good = dump.read_bytes()
    dump.write_bytes(good[:-1])
    refused("does not match MANIFEST", "--target", "vox-scratch-drill")
    dump.write_bytes(good)
    (box.bin / "pg_dump").write_text("#!/bin/bash\nexit 1\n")
    (box.bin / "pg_dump").chmod(0o755)
    refused("", "--target", "vox-scratch-drill")                          # what is here could not be saved: nothing is erased
    (box.bin / "pg_dump").unlink()
    (b / "MANIFEST").unlink()
    refused("has no MANIFEST", "--target", "vox-scratch-drill")


def test_a_restore_goes_on_without_its_connection_and_says_when_it_broke_off(box):
    """Half way through there is no database and no FreeSWITCH: a script that ends with its connection would leave it so without a word."""
    assert make(box).returncode == 0
    [b] = box.backups()
    r = box.run("restore_engine.sh", str(b), "--target", "fusionpbx-a", reader="head -n 3")      # nobody reads after "unsealed and checked"
    assert r.returncode == 0 and "restored in" not in r.stdout, r.stdout + r.stderr
    assert box.db("select enabled from v_gateways") == [(False,)] and not list((box.root / "var/tmp").glob("photonvox-restore.*"))
    [log] = (box.root / "var/tmp").glob("photonvox-restore-*.log")
    assert "ALL GATEWAYS ARE OFF" in log.read_text() and log.stat().st_mode & 0o077 == 0
    (box.bin / "pg_restore").write_text('#!/bin/bash\n[[ " $* " == *" -C "* ]] && exit 1\nPATH=${PATH#*:} exec pg_restore "$@"\n')
    (box.bin / "pg_restore").chmod(0o755)
    r = box.run("restore_engine.sh", str(b), "--target", "fusionpbx-a")
    old = sorted((box.root / "root/photon-changes").glob("before-restore-*"))[-1]
    assert r.returncode != 0 and "BROKE OFF" in r.stderr and "911 included" in r.stderr and str(old) in r.stderr


def test_a_backup_that_breaks_off_never_looks_like_one(box):
    r = make(box, str(box.tmp / "cert.pem"))                              # OPS-15: some other certificate
    assert r.returncode == 1 and "is not the suite's backup certificate" in r.stderr and not box.backups()
    (box.bin / "pg_dump").write_text("#!/bin/bash\necho half a dump\nexit 1\n")
    (box.bin / "pg_dump").chmod(0o755)
    r = make(box, str(box.tmp / "cert.pem"), CERT_SHA=box.sha)
    assert r.returncode != 0 and "FAILED: no backup was made" in r.stderr and not box.backups()
    [note] = (box.root / "root/engine-backups").glob(".partial-*")
    assert note.name.endswith("-FAILED") and "the database's dump" in note.read_text()
    (box.bin / "pg_dump").write_text("#!/bin/bash\nexit 0\n")             # says all is well and writes nothing
    r = make(box)
    assert r.returncode != 0 and "came out empty" in r.stderr and not box.backups()


def test_a_backup_ended_from_outside_says_so(box):
    real = shutil.which("pg_dump")
    (box.bin / "pg_dump").write_text(f'#!/bin/bash\ntouch "$BOX/dumping"; /bin/sleep 1; exec {real} "$@"\n')
    (box.bin / "pg_dump").chmod(0o755)

    def end() -> None:
        for _ in range(600):
            if (box.tmp / "dumping").exists():
                break
            time.sleep(0.02)
        subprocess.run(["pkill", "-TERM", "-f", f"^bash {box.tmp / 'backup_engine.sh'}"], check=True)
    t = threading.Thread(target=end)
    t.start()
    r = make(box)
    t.join()
    assert r.returncode != 0 and not box.backups(), r.stdout + r.stderr
    [note] = (box.root / "root/engine-backups").glob(".partial-*")
    assert note.name.endswith("-FAILED") and "the database's dump" in note.read_text()


def test_a_voicemail_left_during_the_backup_does_not_stop_it(box):
    """tar ends with 1 when a file changed while it was read. `set -e` stopped the subshell there, so a message left at 03:45 meant no backup."""
    (box.bin / "tar").write_text('#!/bin/bash\n/usr/bin/tar "$@"; rc=$?; [[ "$*" == *" -czf - "* ]] && exit "${TAR_RC:-1}"; exit $rc\n')
    (box.bin / "tar").chmod(0o755)
    r = make(box)
    assert r.returncode == 0 and len(box.backups()) == 1, r.stdout + r.stderr
    r = make(box, TAR_RC="2")                                             # anything worse than that is no backup
    assert r.returncode != 0 and "the files' archive" in next((box.root / "root/engine-backups").glob(".partial-*")).read_text() and len(box.backups()) == 1


def test_it_runs_from_cron(box):
    """vox-engine-backup.cron sets no PATH, so cron's own counts: /usr/bin:/bin. runuser is in /usr/sbin."""
    assert "PATH=" not in (LIVE / "vox-engine-backup.cron").read_text()
    sbin = box.tmp / "sbin"
    sbin.mkdir()
    (box.bin / "runuser").rename(sbin / "runuser")
    tools = Path(shutil.which("pg_dump")).resolve().parent                # on an engine pg_dump is in /usr/bin
    r = box.run("backup_engine.sh", str(box.root / "root/engine-backups"), PATH=f"{box.bin}:{tools}:/usr/bin:/bin")
    assert r.returncode == 0 and len(box.backups()) == 1, r.stdout + r.stderr


def test_the_pinned_certificate_is_the_suites():
    import re
    mine = re.search(r"CERT_SHA:-([0-9a-f]{64})", (LIVE / "backup_engine.sh").read_text()).group(1)
    suite = Path.home() / "projects/photon-suite/nas/seal.sh"
    if not suite.exists():
        pytest.skip("photon-suite is not beside this repository")
    assert mine == re.search(r"CERT_SHA:-([0-9a-f]{64})", suite.read_text()).group(1)
