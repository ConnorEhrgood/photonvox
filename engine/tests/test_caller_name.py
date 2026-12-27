"""engine/live/gate-caller-name.sh (attack test, 2026-12-23): what a caller sends as name and number can no longer add settings to a call. The installer on
FusionPBX's own three scripts (data/fusionpbx-caller-scripts.tar.gz: 5.5.12 as the live engine has them, and the ring group script as staging has it), and the
cleaning itself in Lua where the machine has one. FreeSWITCH's side of it is proved on staging: engine/staging/prove_caller_name.py."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "engine/live/gate-caller-name.sh"
FILES = ("page.lua", "app/follow_me/index.lua", "app/ring_groups/index.lua")
LUA = shutil.which("lua5.2") or shutil.which("lua5.3") or shutil.which("lua5.4") or shutil.which("lua")


class Engine:
    def __init__(self, tmp: Path):
        self.tmp, self.keep = tmp, tmp / "changes"
        self.places = (tmp / "switch", tmp / "fusionpbx/app/switch/resources/scripts")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        with tarfile.open(REPO / "engine/tests/data/fusionpbx-caller-scripts.tar.gz") as t:
            t.extractall(tmp / "data")
        for p in self.places:
            shutil.copytree(tmp / "data", p)
            (p / "app/ring_groups/index-2026-07-14.lua").unlink()
            for f in FILES:
                (p / f).chmod(0o640)
                os.utime(p / f, (1_790_000_000, 1_790_000_000))
        self.tool("fs_cli", f'case "$2" in global_getvar*) echo {self.places[0]} ;; *) echo -n function ;; esac')

    def tool(self, name: str, body: str) -> None:
        (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
        (self.bin / name).chmod(0o755)

    def run(self, *args: str):
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60, env={
            **os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "SWITCH_SCRIPTS": str(self.places[0]), "FUSIONPBX": str(self.tmp / "fusionpbx"), "PHOTON_CHANGES": str(self.keep)})
        return r.returncode, r.stdout + r.stderr

    def now(self):
        """Every file in both places: its bytes, mode and time."""
        return {str(f.relative_to(self.tmp)): (f.read_bytes(), f.stat().st_mode, f.stat().st_mtime) for p in self.places for f in sorted(p.rglob("*")) if f.is_file()}


@pytest.fixture
def engine(tmp_path):
    return Engine(tmp_path)


@pytest.fixture(params=["live", "staging"])
def either(request, engine):
    if request.param == "staging":
        for p in engine.places:
            shutil.copy2(engine.tmp / "data/app/ring_groups/index-2026-07-14.lua", p / FILES[2])
    return engine


def test_apply_puts_the_fix_in_both_places_and_back_takes_it_out_exactly(either):
    e = either
    was = e.now()
    code, out = e.run("check")
    assert code == 0 and "NOT FIXED" in out and out.count("ok    original") == 6 and "can load all three" in out, out
    code, out = e.run("apply")
    assert code == 0 and out.count("ok    fixed") == 6 and "FIXED in both places" in out, out
    fixed = e.now()
    assert set(fixed) == set(was) and all(fixed[k][0] != was[k][0] and fixed[k][1] == was[k][1] for k in was)       # the same files and modes, nothing left beside them
    assert e.run("check")[0] == 0 and e.run("apply") == (0, e.run("check")[1].split("FIXED")[0] + "already there: nothing to do\n") and e.now() == fixed
    code, out = e.run("back")
    assert code == 0 and "the originals are back" in out and e.now() == was, out
    assert e.run("back")[0] == 0 and e.now() == was
    assert e.run("apply")[0] == 0 and {k: v[:2] for k, v in e.now().items()} == {k: v[:2] for k, v in fixed.items()}


def test_the_patches_to_read_are_what_the_script_writes(engine):
    e = engine
    if not shutil.which("patch"):
        pytest.skip("no patch here")
    for f, name in zip(FILES, ("page", "follow_me", "ring_groups")):
        subprocess.run(["patch", "-s", str(e.tmp / "data" / f), str(REPO / f"engine/live/caller-name/{name}.patch")], check=True)
    assert e.run("apply")[0] == 0
    assert [(e.places[0] / f).read_bytes() for f in FILES] == [(e.tmp / "data" / f).read_bytes() for f in FILES]


def test_a_file_that_is_not_the_known_one_stops_everything(engine):
    e = engine
    with (e.places[1] / FILES[1]).open("a") as f:
        f.write("--somebody was here\n")
    was = e.now()
    for cmd in ("check", "apply", "back"):
        code, out = e.run(cmd)
        assert code == 1 and "FAIL  not known" in out and e.now() == was, out
    (e.places[1] / FILES[1]).unlink()
    assert e.run("apply")[0] == 1 and not e.keep.exists()


def test_only_part_of_it_there_is_not_applied_over_and_back_makes_it_whole(engine):
    e = engine
    was = e.now()
    assert e.run("apply")[0] == 0
    shutil.copy2(e.tmp / "data" / FILES[0], e.places[0] / FILES[0])                              # FusionPBX put its own back over one file
    (e.places[0] / FILES[0]).chmod(0o640)
    assert e.run("check")[0] == 1 and "only part" in e.run("check")[1] and e.run("apply")[0] == 1
    assert e.run("back")[0] == 0 and {k: v[0] for k, v in e.now().items()} == {k: v[0] for k, v in was.items()}


@pytest.mark.parametrize("at", [1, 4, 6])
def test_when_it_fails_in_the_middle_the_originals_are_put_back(engine, at):
    e = engine
    was = e.now()
    e.tool("mv", f'n=$(($(cat {e.tmp}/n 2>/dev/null || echo 0) + 1)); echo $n > {e.tmp}/n; [ $n = {at} ] && {{ echo "no space left" >&2; exit 1; }}; exec /bin/mv "$@"')
    code, out = e.run("apply")
    assert code != 0 and "the originals are put back" in out, out
    now = e.now()
    assert {k: v for k, v in now.items() if not k.endswith(".photon-new")} == was
    (e.bin / "mv").unlink()
    assert e.run("apply")[0] == 0 and not [k for k in e.now() if k.endswith(".photon-new")]


@pytest.mark.parametrize("answer", ["echo -n nil", "exit 1", 'case "$2" in *ring_groups*) echo -n nil ;; *) echo -n function ;; esac'])
def test_a_new_file_that_freeswitch_cannot_load_is_never_put_in_place(engine, answer):
    e = engine
    was = e.now()
    e.tool("fs_cli", answer)
    code, out = e.run("apply")
    assert code == 1 and "can't load the new" in out and "nothing was changed" in out and e.now() == was, out        # no file beside them either
    assert not list(e.keep.glob("*/complete"))


def test_check_says_when_freeswitch_runs_other_scripts_or_cannot_load_these(engine):
    e = engine
    e.tool("fs_cli", "echo /somewhere/else")
    assert e.run("check")[0] == 1 and "not in" in e.run("check")[1]
    e.tool("fs_cli", f'case "$2" in global_getvar*) echo {e.places[0]} ;; *) echo -n nil ;; esac')
    assert e.run("check")[0] == 1 and "can't load page.lua" in e.run("check")[1]


SAME = ["Jo Fox", "FOX, JO", "José Núñez & Söhne (Büro) #2", "+17245550142", "WIRELESS_CALLER", "Fox-Reed Co. 2", "日本 太郎", "*69", "", "x" * 80]
NAMES = {"O'Brien": "OBrien", "x',a='yes": "x,a yes", 'say "hi"': "say  hi ", "a=b": "a b", "a:_:b": "a _ b", "^^:a": "   a", "${x}": "  x ", "&#36;{x}": "&#36  x ", "a\\b": "a b",
         "a\r\nb": "a  b", "[a]{b}<c>|d": " a  b  c  d", "100% /x;y": "100   x y", "é" * 50: "é" * 39, "x" + "é" * 50: "x" + "é" * 39}         # (cut at 80 bytes, never inside a letter)
NUMBERS = {"+17245550142": "+17245550142", "anonymous": "anonymous", "*69#": "*69#", "jo.fox-2_x": "jo.fox-2_x", "5,a=yes": "5ayes", "a]null/x,[b=c": "anullxbc", "1 2": "12", "1" * 60: "1" * 40}


@pytest.mark.skipif(LUA is None, reason="no Lua here")
@pytest.mark.parametrize("file", FILES)
def test_what_the_cleaning_keeps_and_what_it_drops(engine, file):
    assert engine.run("apply")[0] == 0
    text = (engine.places[0] / file).read_text()
    [functions] = re.findall(r"\tlocal function clean_name\(s\)\n.*?\n\tend\n\tlocal function clean_number\(s\)\n.*?\n\tend\n", text, re.S)
    quoted = lambda t: "'" + "".join(f"\\{b:03d}" for b in t.encode()) + "'"                       # noqa: E731
    cases = [("clean_name", x, x) for x in SAME] + [("clean_name", *x) for x in NAMES.items()] + [("clean_number", *x) for x in NUMBERS.items()]
    program = functions + "assert(clean_name(nil) == nil and clean_number(nil) == nil)\n" + "".join(f"io.write({f}({quoted(a)}), '\\0')\n" for f, a, _ in cases)
    out = subprocess.run([LUA, "-"], input=program.encode(), capture_output=True, check=True).stdout.decode().split("\0")[:-1]
    assert out == [want for _, _, want in cases]
    for got in out:
        assert not set(got) & set("'\"\\={}[]<>|:;^$%`~\r\n/")


ALERTS = {"auto_answer": "auto_answer", "ring_answer": "ring_answer", "<http://10.2.1.5>;info=alert-autoanswer;delay=0": "<http://10.2.1.5>;info=alert-autoanswer;delay=0", "Ring Answer": "Ring Answer",
          "<http://x/',a='yes>": "<http://x/a=yes>", '<x>;b="\',a=yes}null/x"': "<x>;b=a=yesnull/x", "a:_:_:b": "a _:b", "a:_::_:b": "a  b", "a\r\n|b,c{d}[e]^^\\$": "abcde"}


@pytest.mark.skipif(LUA is None, reason="no Lua here")
def test_what_a_paging_phones_alert_header_keeps(engine):
    """FreeSWITCH puts the Alert-Info header of the phone that pages into the variable page.lua reads its ring tone from."""
    assert engine.run("apply")[0] == 0
    [line] = [x.strip() for x in (engine.places[0] / "page.lua").read_text().splitlines() if x.strip().startswith("if (alert_info) then alert_info =")]
    quoted = lambda t: "'" + "".join(f"\\{b:03d}" for b in t.encode()) + "'"                       # noqa: E731
    program = "".join(f"alert_info = {quoted(a)}\n{line}\nio.write(alert_info, '\\0')\n" for a in ALERTS) + f"alert_info = nil\n{line}\nassert(alert_info == nil)\n"
    out = subprocess.run([LUA, "-"], input=program.encode(), capture_output=True, check=True).stdout.decode().split("\0")[:-1]
    assert out == list(ALERTS.values())
    for got in out:
        assert not set(got) & set("'\"\\{}[]|,^$%`~\r\n") and ":_:" not in got


def test_no_script_reads_a_callers_text_past_the_cleaning(engine):
    """Every place where the three scripts read the caller's name or number, or the called user, from the call goes through the cleaning."""
    assert engine.run("apply")[0] == 0
    theirs = re.compile(r'session:getVariable\("(\w*caller_id_n\w+|sip_(?:to|from)_user|sip_h_\w+|alert_info)"\)')
    raw = [(f, n, x.strip()) for f in FILES for n, x in enumerate((engine.places[0] / f).read_text().splitlines(), 1) if theirs.search(x) and "clean_" not in x and not x.strip().startswith("--")]
    assert [(f, re.search(r'"(\w[\w-]*)"', x).group(1)) for f, _, x in raw] == [
        # page.lua cleans both together, after its own fallback, and the ring tone the phone's own header asks for in the next line; whom it compares with
        ("page.lua", "caller_id_name"), ("page.lua", "caller_id_number"), ("page.lua", "sip_from_user"), ("page.lua", "alert_info"), ("page.lua", "effective_caller_id_name"), ("page.lua", "effective_caller_id_number")]
    page = (engine.places[0] / "page.lua").read_text()
    assert re.search(r'alert_info = session:getVariable\("alert_info"\);\n\t+if \(alert_info\) then alert_info = alert_info:gsub', page)
    assert page.index("clean_name(caller_id_name)") < page.index("clean_number(caller_id_number)") < page.index("originate {")
