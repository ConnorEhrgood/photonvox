"""engine/live/switch-files.sh (docs/ENGINE-UPGRADE.md; December audit, VOX-B-1): FreeSWITCH's program files swapped and put back. The
machine is a folder; FreeSWITCH "runs" when the file at its place is one that starts. No host, no FreeSWITCH."""
from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "live/switch-files.sh"
MODULES = '<load module="mod_sofia"/>\n<!-- <load module="mod_verto"/> -->\n<load module="mod_opus"/>\n'
TOOLS = {
    "hostname": 'echo fusionpbx-a',
    "ldconfig": 'true', "sleep": 'true',
    "ldd": 'cat "$SWITCH_ROOT/ldd" 2> /dev/null; true',
    # FreeSWITCH runs the build in usr/bin/freeswitch: "broken" ones never bring a profile up, "half" ones only internal.
    # `cat` is the service as FusionPBX's install script writes it; the drop-in of a quick restart is noted as it is at each stop and start.
    "systemctl": 'case $1 in daemon-reload) exit 0 ;; cat) printf "[Service]\\nExecStartPre=/bin/mkdir -p /run/x\\nExecStartPre=/bin/sleep 10\\nTimeoutSec=45s\\n"; exit 0 ;; esac\n'
                 'cat "$SWITCH_ROOT/run/systemd/system/freeswitch.service.d/photon-switch.conf" > "$SWITCH_ROOT/dropin.$1" 2> /dev/null\n'
                 'echo "$1 $(cat "$SWITCH_ROOT/usr/bin/freeswitch" 2> /dev/null | sed -n "s/^# //p")" >> "$SWITCH_ROOT/log"\n'
                 '[ "$1" = stop ] && rm -f "$SWITCH_ROOT/up" || cp "$SWITCH_ROOT/usr/bin/freeswitch" "$SWITCH_ROOT/up"',
    "fs_cli": 'b=$(sed -n "s/^# //p" "$SWITCH_ROOT/up" 2> /dev/null) || exit 1; [ -n "$b" ] && [ "$b" != broken ] || exit 1\n'
              'case "$2" in\n'
              '  "sofia status") printf "  internal\\tprofile\\tx\\tRUNNING (0)\\n"; [ "$b" = half ] || printf "  htc\\tprofile\\tx\\tRUNNING (0)\\n" ;;\n'
              '  "sofia status gateway") echo "Profile::Gateway-Name Data State"; echo "htc::g sip:x NOREG" ;;\n'
              '  "show channels count") printf "\\n%s total.\\n" "$(cat "$SWITCH_ROOT/channels")" ;;\n'
              '  "show registrations count") printf "\\n8 total.\\n" ;;\n'
              '  version) echo "FreeSWITCH Version $b" ;;\n'
              '  "global_getvar xml_disable_dtd") printf true ;;\nesac',
}


def build(folder: Path, name: str, modules=("mod_sofia", "mod_opus")) -> None:
    (folder / "usr/bin").mkdir(parents=True)
    (folder / "usr/lib/freeswitch/mod").mkdir(parents=True)
    (folder / "usr/local/lib").mkdir(parents=True)
    exe = folder / "usr/bin/freeswitch"
    exe.write_text(f'#!/bin/bash\n# {name}\necho "FreeSWITCH version: {name}"\n')
    exe.chmod(0o755)
    (folder / "usr/bin/fs_cli").write_text(name)
    (folder / "usr/lib/libfreeswitch.so.1").write_text(name)
    (folder / "usr/local/lib/libsofia-sip-ua.so.0").write_text(name)
    for m in modules:
        (folder / f"usr/lib/freeswitch/mod/{m}.so").write_text(name)


class Machine:
    def __init__(self, tmp: Path):
        self.tmp, self.root = tmp, tmp / "engine"
        build(self.root, "1.11.1-release", ("mod_sofia", "mod_opus", "mod_gone"))
        (self.root / "etc/freeswitch/autoload_configs").mkdir(parents=True)
        (self.root / "etc/freeswitch/autoload_configs/modules.conf.xml").write_text(MODULES)
        (self.root / "channels").write_text("0")
        (self.root / "up").write_text((self.root / "usr/bin/freeswitch").read_text())
        (self.root / "usr/bin/other").write_text("not ours")
        (tmp / "bin").mkdir()
        for name, body in TOOLS.items():
            p = tmp / "bin" / name
            p.write_text("#!/bin/bash\n" + body + "\n")
            p.chmod(0o755)

    def run(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "SWITCH_ROOT": str(self.root), "SWITCH_WAIT": "2"}
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)

    def packed(self, name: str, **kw) -> str:
        d = self.tmp / f"new-{name}"
        build(d, name, **kw)
        f = self.tmp / f"{name}.tar.gz"
        subprocess.run(["tar", "-C", str(d), "-czf", str(f), "usr"], check=True)
        return str(f)

    def files(self) -> dict[str, str]:
        return {str(p.relative_to(self.root)): p.read_text() for p in (self.root / "usr").rglob("*") if p.is_file()}

    def log(self) -> list[str]:
        p = self.root / "log"
        return p.read_text().splitlines() if p.exists() else []


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


def test_pack_takes_the_program_files_and_nothing_else(machine):
    r = machine.run("pack", str(machine.tmp / "out"))
    assert r.returncode == 0, r.stderr
    names = subprocess.run(["tar", "-tzf", str(machine.tmp / "out/switch-1.11.1.tar.gz")], capture_output=True, text=True, check=True).stdout.split()
    assert "usr/bin/freeswitch" in names and "usr/lib/freeswitch/mod/mod_sofia.so" in names and "usr/local/lib/libsofia-sip-ua.so.0" in names
    assert "usr/bin/other" not in names and not machine.log()


def test_install_swaps_the_files_keeps_the_old_ones_and_back_undoes_it(machine):
    before = machine.files()
    (machine.root / "usr/bin").chmod(0o711)
    r = machine.run("install", machine.packed("1.11.5-release"), "--target", "fusionpbx-a")
    assert (machine.root / "usr/bin").stat().st_mode & 0o777 == 0o711                # the machine's own folders are not touched
    assert r.returncode == 0, r.stdout + r.stderr
    after = machine.files()
    assert after["usr/lib/freeswitch/mod/mod_sofia.so"] == "1.11.5-release" and after["usr/bin/other"] == "not ours"
    assert "usr/lib/freeswitch/mod/mod_gone.so" not in after                       # no module of the old build is left beside the new ones
    assert machine.log() == ["stop 1.11.1-release", "start 1.11.5-release"]
    assert "ok    SIP profiles running: htc internal" in r.stdout and "ok    gateways as before" in r.stdout and "ok    XML DTDs are off" in r.stdout
    keep = next((machine.root / "root/photon-changes").glob("switch-*"))
    assert f"back {keep} --target fusionpbx-a" in r.stdout and keep.stat().st_mode & 0o077 == 0
    r = machine.run("back", str(keep), "--target", "fusionpbx-a")
    assert r.returncode == 0, r.stdout + r.stderr
    assert machine.files() == before


@pytest.mark.parametrize("new", ["broken", "half"])
def test_a_build_that_does_not_bring_every_profile_up_is_taken_back(machine, new):
    before = machine.files()
    r = machine.run("install", machine.packed(new), "--target", "fusionpbx-a")
    assert r.returncode == 1 and "the old FreeSWITCH runs again" in r.stderr and "do not run: " in r.stderr
    assert machine.files() == before and machine.log()[-1] == "start 1.11.1-release"


def test_it_refuses_before_it_stops_anything(machine):
    good = machine.packed("1.11.5-release")
    before = machine.files()

    def refused(want: str, *args: str) -> None:
        r = machine.run(*args)
        assert r.returncode != 0 and want in r.stderr, (args, r.stdout, r.stderr)
        assert not machine.log() and machine.files() == before, args
    refused("--target <hostname> is needed", "install", good)
    refused("this is fusionpbx-a, not vox-staging", "install", good, "--target", "vox-staging")
    refused("no FreeSWITCH in", "install", machine.packed("x", modules=()), "--target", "fusionpbx-a")
    refused("modules this engine loads and the new files do not have: mod_opus", "install", machine.packed("y", modules=("mod_sofia",)), "--target", "fusionpbx-a")
    refused("is not a folder install kept", "back", str(machine.tmp), "--target", "fusionpbx-a")
    (machine.root / "ldd").write_text("\tlibsrtp2.so.1 => not found\n\tlibc.so.6 => /lib/x\n")
    refused("libraries this machine does not have: libsrtp2.so.1", "install", good, "--target", "fusionpbx-a")
    refused("libraries this machine does not have: libsrtp2.so.1", "check", good)
    (machine.root / "ldd").unlink()
    (machine.root / "channels").write_text("2")
    refused("2 channel(s) up", "install", good, "--target", "fusionpbx-a")
    r = machine.run("check", good)
    assert r.returncode == 0 and "channels up now: 2" in r.stdout and not machine.log()
    assert machine.run("install", good, "--target", "fusionpbx-a", "--calls-ok").returncode == 0


def drop(machine, *args, hangup: bool) -> None:
    """The command over a connection that is lost as soon as the present files are kept: nobody reads what it says after that, and a terminal's
    end hangs up on it as well."""
    env = {**os.environ, "PATH": f"{machine.tmp / 'bin'}:{os.environ['PATH']}", "SWITCH_ROOT": str(machine.root), "SWITCH_WAIT": "2"}
    p = subprocess.Popen(["bash", str(SCRIPT), *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    for line in p.stdout:
        if line.startswith("kept: "):
            break
    p.stdout.close()
    if hangup:
        os.killpg(p.pid, signal.SIGHUP)
    p.wait(60)


@pytest.mark.parametrize("hangup", [False, True])
def test_a_lost_connection_does_not_stop_it_half_way(machine, hangup):
    """Between the stop and the start there is no FreeSWITCH on the engine: a script that dies there leaves the church without phones, 911 included."""
    before = machine.files()
    drop(machine, "install", machine.packed("broken"), "--target", "fusionpbx-a", hangup=hangup)
    assert machine.files() == before and machine.log()[-1] == "start 1.11.1-release"
    [keep] = (machine.root / "root/photon-changes").glob("switch-*")
    assert "FAILED: the old FreeSWITCH runs again" in (keep / "log").read_text()              # and what it said is still there to read
    drop(machine, "install", machine.packed("1.11.5-release"), "--target", "fusionpbx-a", hangup=hangup)
    assert machine.files()["usr/bin/fs_cli"] == "1.11.5-release" and machine.log()[-1] == "start 1.11.5-release"


def test_a_call_that_starts_while_the_files_are_unpacked_is_not_cut(machine):
    """Unpacking, looking and keeping take a while. A 911 call that began meanwhile must not end with the swap."""
    good, before = machine.packed("1.11.5-release"), machine.files()
    (machine.tmp / "bin/ldd").write_text('#!/bin/bash\necho 1 > "$SWITCH_ROOT/channels"\n')      # `look` runs it, after the first count of calls
    r = machine.run("install", good, "--target", "fusionpbx-a")
    assert r.returncode == 1 and "1 channel(s) up" in r.stderr and "Nothing was done" in r.stderr and not machine.log() and machine.files() == before
    assert not list((machine.root / "root/photon-changes").glob("switch-*"))
    assert machine.run("install", good, "--target", "fusionpbx-a", "--calls-ok").returncode == 0


def test_back_works_when_the_new_build_does_not_run(machine):
    """The way back is for the morning the new build has crashed: it may not ask for a FreeSWITCH that runs."""
    before = machine.files()
    assert machine.run("install", machine.packed("1.11.5-release"), "--target", "fusionpbx-a").returncode == 0
    [keep] = (machine.root / "root/photon-changes").glob("switch-*")
    (machine.root / "up").unlink()
    r = machine.run("install", machine.packed("1.11.6-release"), "--target", "fusionpbx-a")
    assert r.returncode == 1 and "FreeSWITCH does not run here now" in r.stderr                 # another build on a dead engine: look first
    r = machine.run("back", str(keep), "--target", "fusionpbx-a")
    assert r.returncode == 0 and "ok    SIP profiles running: htc internal" in r.stdout, r.stdout + r.stderr
    assert machine.files() == before


@pytest.mark.parametrize("new", ["1.11.5-release", "broken"])
def test_the_restart_is_quick_and_only_this_one(machine, new):
    """The service sleeps 10 s before a start and gives FreeSWITCH 45 s to stop, which an engine that was up for days uses up: a minute without phones."""
    machine.run("install", machine.packed(new), "--target", "fusionpbx-a")
    for step in ("stop", "start"):
        lines = (machine.root / f"dropin.{step}").read_text().splitlines()
        assert lines == ["[Service]", "TimeoutStopSec=1s", "ExecStartPre=", "ExecStartPre=/bin/mkdir -p /run/x"], step
    assert not (machine.root / "run/systemd/system/freeswitch.service.d").exists()               # nothing of it is left for the next restart


def test_the_same_command_again_changes_nothing(machine):
    """Somebody whose connection broke runs it again. Without this, phones were out a second time (3.4 s on staging, 2026-12-23), and the second kept
    folder held the NEW files under the name "way back"."""
    good = machine.packed("1.11.5-release")
    assert machine.run("install", good, "--target", "fusionpbx-a").returncode == 0
    [keep], log = (machine.root / "root/photon-changes").glob("switch-*"), machine.log()
    r = machine.run("install", good, "--target", "fusionpbx-a")
    assert r.returncode == 0 and "nothing was done" in r.stdout and str(keep) in r.stdout, r.stdout + r.stderr
    assert machine.log() == log and list((machine.root / "root/photon-changes").glob("switch-*")) == [keep]
    (machine.root / "usr/lib/freeswitch/mod/mod_added.so").write_text("by hand")                 # not the same any more: the swap is done
    assert machine.run("install", good, "--target", "fusionpbx-a").returncode == 0 and len(machine.log()) == 4
    assert machine.run("back", str(keep), "--target", "fusionpbx-a").returncode == 0
    log = machine.log()
    assert "nothing was done" in machine.run("back", str(keep), "--target", "fusionpbx-a").stdout and machine.log() == log


def test_a_dead_engine_names_the_way_back(machine):
    assert machine.run("install", machine.packed("1.11.5-release"), "--target", "fusionpbx-a").returncode == 0
    [keep] = (machine.root / "root/photon-changes").glob("switch-*")
    (machine.root / "up").unlink()
    r = machine.run("install", machine.packed("1.11.6-release"), "--target", "fusionpbx-a")
    assert r.returncode == 1 and f"back {keep} --target fusionpbx-a" in r.stderr


def test_nothing_slow_stands_between_the_last_look_for_calls_and_the_stop(machine):
    """systemd's reload took half a second of staging's 0.5 s gap: a call that began in it was cut (2026-12-23). It now comes before the last look."""
    f = machine.tmp / "bin/systemctl"
    f.write_text(f.read_text().replace("daemon-reload) exit 0", 'daemon-reload) echo reload >> "$SWITCH_ROOT/order"; exit 0').replace('echo "$1 $(cat', '[ "$1" != stop ] || echo stop >> "$SWITCH_ROOT/order"; echo "$1 $(cat', 1))
    g = machine.tmp / "bin/fs_cli"
    g.write_text(g.read_text().replace('"show channels count") ', '"show channels count") echo look >> "$SWITCH_ROOT/order"; ', 1))
    assert machine.run("install", machine.packed("1.11.5-release"), "--target", "fusionpbx-a").returncode == 0
    order = (machine.root / "order").read_text().split()
    assert order[:order.index("stop") + 1][-2:] == ["look", "stop"], order
    # A call found by that last look: refused, and nothing of the quick restart is left behind.
    (machine.tmp / "bin/ldd").write_text('#!/bin/bash\necho 1 > "$SWITCH_ROOT/channels"\n')
    r = machine.run("install", machine.packed("1.11.6-release"), "--target", "fusionpbx-a")
    assert r.returncode == 1 and not (machine.root / "run/systemd/system/freeswitch.service.d").exists()
