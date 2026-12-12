"""sipp/scenarios/phone-answer.xml's answer delay (docs/A1-PLAN.md §12.7, L2 #4: ring together, the desk phone first or the app first), run
with SIPp on this machine against the callers in engine/tests/sipp/ on 127.0.0.1. SIPp 3.6.1 is Debian 12's sip-tester, the same build as
LXC 800's image (sipp/Dockerfile); the test skips where it is not installed. Nothing here reaches a host.

  - without a delay (and without -set) it answers at once, as before, and sends no 180
  - with a delay it rings (180) first, then answers
  - a CANCEL while it rings gets 200, the INVITE 487, and the call ends as done (exit 0)
"""
from __future__ import annotations

import shutil
import socket
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCENARIO = REPO / "sipp/scenarios/phone-answer.xml"
SIPP = shutil.which("sipp")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(tmp: Path, caller: str, *phone_args: str) -> tuple[int, int, list[str]]:
    """The phone (phone-answer.xml) and one caller, on 127.0.0.1: both exit codes, and what the phone saw and sent, in order."""
    phone, port = free_port(), free_port()
    log = tmp / f"{caller}-{len(phone_args)}.log"
    uas = subprocess.Popen([SIPP, "-sf", str(SCENARIO), "-i", "127.0.0.1", "-p", str(phone), "-m", "1", "-nostdin", "-timeout", "20s",
                            "-trace_msg", "-message_file", str(log), *phone_args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):                       # wait for the phone's socket
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                try:
                    s.bind(("127.0.0.1", phone))
                except OSError:
                    break
            subprocess.run(["sleep", "0.1"])
        uac = subprocess.run([SIPP, f"127.0.0.1:{phone}", "-sf", str(HERE / "sipp" / caller), "-i", "127.0.0.1", "-p", str(port), "-m", "1",
                              "-nostdin", "-timeout", "15s"], capture_output=True, timeout=30)
        rc = uas.wait(timeout=30)
    finally:
        uas.kill()
    seen = [ln.split(" sip:")[0] if not ln.startswith("SIP/2.0") else " ".join(ln.split()[:2])
            for ln in log.read_text().splitlines() if ln.startswith("SIP/2.0 ") or (ln.split(" ")[0].isupper() and " sip:" in ln)]
    return uac.returncode, rc, seen


@pytest.fixture(autouse=True)
def needs_sipp():
    if SIPP is None:
        pytest.skip("no sipp here (Debian's sip-tester 3.6.1, as LXC 800's image): phone-answer.xml's delay is checked where it is installed")


def test_without_a_delay_it_answers_at_once_as_before(tmp_path):
    for args in ((), ("-set", "answer_delay", "0")):
        uac, uas, seen = call(tmp_path, "uac-answer.xml", *args)
        assert (uac, uas) == (0, 0) and seen == ["INVITE", "SIP/2.0 100", "SIP/2.0 200", "ACK", "BYE", "SIP/2.0 200"], (args, seen)


def test_with_a_delay_it_rings_first_then_answers(tmp_path):
    uac, uas, seen = call(tmp_path, "uac-answer.xml", "-set", "answer_delay", "1500")
    assert (uac, uas) == (0, 0) and seen == ["INVITE", "SIP/2.0 100", "SIP/2.0 180", "SIP/2.0 200", "ACK", "BYE", "SIP/2.0 200"], seen


def test_a_cancel_while_it_rings_ends_the_call_cleanly(tmp_path):
    uac, uas, seen = call(tmp_path, "uac-cancel.xml", "-set", "answer_delay", "6000")
    assert (uac, uas) == (0, 0) and seen == ["INVITE", "SIP/2.0 100", "SIP/2.0 180", "CANCEL", "SIP/2.0 200", "SIP/2.0 487", "ACK"], seen


def test_lib_sh_gives_every_answering_phone_a_delay():
    """engine/staging/lib.sh's phones answer at once, and say so (no SIPp note about an unset variable)."""
    lib = (REPO / "engine/staging/lib.sh").read_text()
    assert "-sf /scenarios/phone-answer.xml -set answer_delay 0" in lib
