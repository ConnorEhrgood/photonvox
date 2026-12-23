"""Two builds of one commit contain the same packages (December audit VOX-A-10): every image is named by digest, and every Python package the API image and the
test image install by version and hash. scripts/relock.sh makes the locks; docs/OPERATIONS.md §2."""
import re
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[2]
ROOT = API.parent
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
norm = lambda name: re.sub(r"[-_.]+", "-", name).lower()  # noqa: E731


def required(name):
    """{package: version} of a requirements file, the files it includes too."""
    out = {}
    for line in (API / name).read_text().splitlines():
        if line.startswith("-r "):
            out.update(required(line[3:].strip()))
        elif line.strip() and not line.startswith("#"):
            m = re.fullmatch(r"([A-Za-z0-9_.-]+)(?:\[[\w,]+\])?==(\S+)", line.strip())
            assert m, f"{name}: {line!r} is not an exact version"
            out[norm(m[1])] = m[2]
    return out


def locked(name):
    """{package: (version, how many hashes)} of a lock."""
    text = (API / name).read_text()
    return {norm(m[1]): (m[2], len(re.findall(r"--hash=sha256:[0-9a-f]{64}\b", m[3])))
            for m in re.finditer(r"^([A-Za-z0-9_.-]+)==([^ ;\n]+)[^\n]*\\\n((?:[ ]+[^\n]*\n?)*)", text, re.M)}


@pytest.mark.parametrize("source,lock", [("requirements.txt", "requirements.lock"), ("requirements-dev.txt", "requirements-dev.lock")])
def test_a_lock_has_every_requirement_at_its_version_and_a_hash_for_every_package(source, lock):
    want, have = required(source), locked(lock)
    assert len(have) == len(re.findall(r"^[A-Za-z0-9]", (API / lock).read_text(), re.M)) > len(want)        # this test read every line of it
    assert {k: v for k, v in want.items() if have.get(k, ("",))[0] != v} == {}, "run scripts/relock.sh"
    assert [k for k, (_v, hashes) in have.items() if not hashes] == []


def test_the_tests_run_on_the_packages_the_api_ships_with():
    api, dev = locked("requirements.lock"), locked("requirements-dev.lock")
    assert {k for k in api if dev.get(k) != api[k]} == set() and {"pytest", "pytest-cov", "pytest-timeout"} <= set(dev) - set(api)


@pytest.mark.parametrize("dockerfile,lock", [("Dockerfile", "requirements.lock"), ("Dockerfile.test", "requirements-dev.lock")])
def test_the_images_install_from_the_lock_only(dockerfile, lock):
    installs = re.findall(r"^RUN pip .*$", (API / dockerfile).read_text(), re.M)
    assert len(installs) == 1 and "--require-hashes --no-deps" in installs[0] and installs[0].endswith(f"-r {lock}")


def test_every_image_is_named_by_digest():
    files = [p for p in ROOT.rglob("Dockerfile*") if "node_modules" not in p.parts] + list(ROOT.glob("docker-compose*.yml"))
    if not (ROOT / "web").is_dir():
        pytest.skip("only api/ is here (the test image)")
    named = {}
    for p in files:
        stages = set()
        for m in re.finditer(r"^FROM (?:--platform=\S+ )?(\S+)(?: AS (\S+))?|^\s+image: ([^\s#]+)", p.read_text(), re.M):
            image = m[1] or m[3]
            if image not in stages and not image.startswith(("photonvox-", "scratch")):
                named[f"{p.relative_to(ROOT)}: {image}"] = bool(DIGEST.search(image))
            stages.add(m[2])
    assert len(named) >= 9 and [k for k, ok in named.items() if not ok] == []
