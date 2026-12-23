#!/usr/bin/env bash
# Compares an engine's setup (scripts/inventory/setup.sh's report) with the one saved in the repository, or with another report:
#   scripts/inventory/compare.sh <new report> [<old report>]        old: engine/live/live-a.setup.txt when it is not given
# Prints what was added, taken away and changed, by name, and what could not be read; reaches no machine. Exit 0: the same. 1: different.
# 2: no answer, because a report is missing, cut short, made by another version of setup.sh, or has a line twice. "The same" is only ever said of
# two whole reports in which everything was read: a value that could not be read is a difference, also when it could not be read before.
set -euo pipefail
NEW=${1:?usage: compare.sh <new report> [<old report>]}; OLD=${2:-$(dirname "$0")/../../engine/live/live-a.setup.txt}
python3 -I - "$OLD" "$NEW" <<'PY'
import re, sys

def read(path):
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError as e:
        sys.exit(f"{path}: {e.strerror}. No answer" + (": nothing was saved yet, so read the new report and save it (docs/LIVE-A.md)" if "live-a.setup" in path else ""))
    lines = [l for l in text.replace("\r", "").split("\n") if l.strip()]
    if not lines or not lines[0].startswith("# PhotonVox setup.sh, format 1."):
        sys.exit(f"{path}: not a report of this setup.sh (its first line). No answer")
    body = [l for l in lines if not l.startswith("#")]
    end = re.fullmatch(r"end: (\d+) lines", body[-1]) if body else None
    if not end or int(end.group(1)) != len(body) - 1:
        sys.exit(f"{path}: cut short or edited ({len(body) - 1} lines, its end says {end.group(1) if end else 'nothing'}). No answer")
    out = {}
    for l in body[:-1]:
        key, sep, value = l.partition(": ")
        if not sep or key in out:
            sys.exit(f"{path}: {'the same name twice' if sep else 'a line that is no setting'}: {l[:80]}. No answer")
        out[key] = value
    return lines[0].split("Made ")[-1], out

def stable(d):
    """The firewall's rules are numbered by their place; one more at the top would make every later one read as changed. So each rule is a name
    of its own, and the order of those both sides have is compared by itself."""
    out, order = {}, {}
    for k, v in d.items():
        m = re.fullmatch(r"(firewall\.\w+)\.(\d+)", k)
        if m:
            chain = order.setdefault(m.group(1), [])
            name, n = f"{m.group(1)} rule [{v}]", 1
            while name in out:                  # the same rule twice
                n += 1
                name = f"{m.group(1)} rule [{v}] ({n})"
            out[name] = "present"
            chain.append(name)
        else:
            out[k] = v
    return out, order

try:
    (old_when, a), (new_when, b) = read(sys.argv[1]), read(sys.argv[2])
except SystemExit as e:
    print(e, file=sys.stderr); sys.exit(2)
(a, ao), (b, bo) = stable(a), stable(b)
print(f"saved: {old_when}\nnew:   {new_when}")
n = 0
def show(title, rows):
    global n
    if rows:
        n += len(rows); print(f"\n{title}"); [print("  " + r) for r in rows]
unread = "!not read"
show("NOT READ in the new report (nothing is known; look before you trust the rest)", [k for k in b if b[k] == unread])
show("NOT READ in the saved report, read now", [f"{k}: {b[k]}" for k in a if a[k] == unread and b.get(k, unread) != unread])
gone = {k for k in b if b[k] == unread} | {k for k in a if a[k] == unread}
under = lambda k: any(k.startswith(g + ".") for g in gone)          # a whole group that could not be read: its lines are not "taken away"
show("ADDED", [f"{k}: {b[k]}" for k in b if k not in a and k not in gone and not under(k)])
show("TAKEN AWAY", [f"{k}: {a[k]}" for k in a if k not in b and k not in gone and not under(k)])
show("CHANGED", [f"{k}: {a[k]}  ->  {b[k]}" for k in a if k in b and a[k] != b[k] and k not in gone])
show("ORDER of the firewall's rules changed", [c for c in ao if c in bo and [r for r in ao[c] if r in bo[c]] != [r for r in bo[c] if r in ao[c]]])
print(f"\n{n} difference{'s' if n != 1 else ''}" if n else f"\nthe same: {len(b)} settings")
sys.exit(1 if n else 0)
PY
