"""yaadgaar 565. `aquasecurity/trivy-action`'s own `setup-trivy` step checks out
trivy `main` and runs its `install.sh`, which exits 6 on a cache miss. Every
trivy-action step therefore sets `skip-setup-trivy: true`, and a verified
install step of our own (sha256 from `versions.yaml`, checked before anything
is unpacked as root) sits before it in the same job.

This suite fails when a trivy-action step lacks `skip-setup-trivy: true`, when
no verified install step precedes it in its job, or when the scan finds no
trivy-action step at all (a rename would otherwise pass over zero).

yaadgaar 569 adds: each install step's `TRIVY_VERSION` and `TRIVY_SHA256`
trace to an output `tool_versions.py` really emits, and its download retries.

Run: python3 -m pytest scripts/tests/ -q
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
ACTION = "aquasecurity/trivy-action@"

# (workflow, number of trivy-action steps) today.
EXPECTED = {
    "ci-pr.yaml": 1,
    "ci-release.yaml": 1,
    "base-images.yaml": 1,
    "estate-runner-image.yaml": 2,
    "cnpg-postgresql-image.yaml": 2,
}


def trivy_steps():
    """(workflow, job, index, steps of the job) for every trivy-action step."""
    found = []
    for path in sorted(WORKFLOWS.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text())
        for job_id, job in (doc.get("jobs") or {}).items():
            steps = job.get("steps") or []
            for index, step in enumerate(steps):
                if str(step.get("uses", "")).startswith(ACTION):
                    found.append((path.name, job_id, index, steps))
    return found


FOUND = trivy_steps()
IDS = [f"{name}:{job}:{index}" for name, job, index, _ in FOUND]


def is_verified_install(step):
    env = step.get("env") or {}
    run = str(step.get("run", ""))
    return "TRIVY_VERSION" in env and "TRIVY_SHA256" in env and "sha256sum -c" in run


def test_every_known_trivy_action_step_is_scanned():
    counts = {}
    for name, _job, _index, _steps in FOUND:
        counts[name] = counts.get(name, 0) + 1
    assert counts == EXPECTED


@pytest.mark.parametrize("name,job,index,steps", FOUND, ids=IDS)
def test_the_step_skips_the_actions_own_setup_trivy(name, job, index, steps):
    value = (steps[index].get("with") or {}).get("skip-setup-trivy")
    assert str(value).lower() == "true", f"{name}:{job}: skip-setup-trivy is {value!r}, not true"


@pytest.mark.parametrize("name,job,index,steps", FOUND, ids=IDS)
def test_a_verified_install_precedes_the_step(name, job, index, steps):
    assert any(is_verified_install(step) for step in steps[:index]), (
        f"{name}:{job}: no step before the trivy-action step installs trivy with a sha256 check"
    )


# ---------------------------------------------------------------------------
# yaadgaar 569: the install step's inputs are real, and its download retries
# ---------------------------------------------------------------------------

TOOL_VERSIONS = subprocess.run(
    [sys.executable, str(REPO / "scripts" / "tool_versions.py"), str(REPO / "versions.yaml")],
    capture_output=True,
    text=True,
    check=True,
).stdout
EMITTED = {line.split("=", 1)[0] for line in TOOL_VERSIONS.splitlines() if "=" in line}

_NEEDS = re.compile(r"^\$\{\{\s*needs\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)\s*\}\}$")
_STEPS = re.compile(r"^\$\{\{\s*steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)\s*\}\}$")


def install_steps():
    """(workflow, job id, jobs, index, steps) for every verified install step."""
    found = []
    for path in sorted(WORKFLOWS.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text())
        jobs = doc.get("jobs") or {}
        for job_id, job in jobs.items():
            steps = job.get("steps") or []
            for index, step in enumerate(steps):
                if is_verified_install(step):
                    found.append((path.name, job_id, jobs, index, steps))
    return found


INSTALLS = install_steps()
INSTALL_IDS = [f"{name}:{job}:{index}" for name, job, _jobs, index, _ in INSTALLS]


def resolves_to_tool_versions(expr, job_id, jobs, steps, before):
    """True when `expr` is a `tool_versions.py` output that the run really emits.

    `steps.<id>.outputs.<key>` must name a step before `before` in `steps` that
    runs `tool_versions.py`. `needs.<job>.outputs.<key>` must name a job this one
    needs, whose `outputs.<key>` is itself such a step output in that job.
    """
    expr = str(expr).strip()
    m = _STEPS.match(expr)
    if m:
        sid, key = m.groups()
        producers = [s for s in steps[:before] if s.get("id") == sid]
        return (
            len(producers) == 1
            and "scripts/tool_versions.py" in str(producers[0].get("run", ""))
            and key in EMITTED
        )
    m = _NEEDS.match(expr)
    if m:
        dep, key = m.groups()
        needs = jobs[job_id].get("needs") or []
        needs = [needs] if isinstance(needs, str) else needs
        if dep not in needs or dep not in jobs:
            return False
        out = (jobs[dep].get("outputs") or {}).get(key)
        if out is None:
            return False
        dep_steps = jobs[dep].get("steps") or []
        return resolves_to_tool_versions(out, dep, jobs, dep_steps, len(dep_steps))
    return False


def test_every_known_install_step_is_scanned():
    """One install per trivy-action job; a rename would otherwise pass over zero."""
    assert len(INSTALLS) == len({(n, j) for n, j, _i, _s in FOUND}) == 5


@pytest.mark.parametrize("name,job,jobs,index,steps", INSTALLS, ids=INSTALL_IDS)
@pytest.mark.parametrize("var", ["TRIVY_VERSION", "TRIVY_SHA256"])
def test_the_install_reads_an_output_that_exists(name, job, jobs, index, steps, var):
    """An install input must trace to a `versions.yaml` value, not to an empty string.

    Deleting `trivy_sha256` from a `detect` job's `outputs` renders the input
    empty; only the runtime hex guard would catch that, on the runner.
    """
    expr = (steps[index].get("env") or {}).get(var)
    assert resolves_to_tool_versions(expr, job, jobs, steps, index), (
        f"{name}:{job}: {var}={expr!r} does not resolve to a tool_versions.py output"
    )


@pytest.mark.parametrize("name,job,jobs,index,steps", INSTALLS, ids=INSTALL_IDS)
def test_the_install_download_retries(name, job, jobs, index, steps):
    """A transient fetch failure retries. Safe, because the sha256 check runs after it."""
    run = str(steps[index].get("run", ""))
    curls = [line for line in run.splitlines() if re.match(r"\s*curl\s", line)]
    assert curls, f"{name}:{job}: the install step has no curl"
    for line in curls:
        assert re.search(r"\s--retry\s+3(\s|$)", line), f"{name}:{job}: {line.strip()}"
        assert re.search(r"\s--retry-all-errors(\s|$)", line), f"{name}:{job}: {line.strip()}"
    assert run.index("curl") < run.index("sha256sum -c")


# ---------------------------------------------------------------------------
# yaadgaar 600: the sha256 check is pinned exactly, not by substring
# ---------------------------------------------------------------------------
#
# `is_verified_install` only finds the step by the substring `sha256sum -c`, and
# the order test only checks that `curl` comes first. The mutant
# `sha256sum -c - || true` passes both: the check runs, its failure is eaten, and
# the tarball is unpacked as root unverified. So the step's script is pinned line
# by line. The check below is also run over mutants of the real step text, so a
# loosened check is shown to be refused rather than assumed.

SHA_LINE = 'echo "${SHA256}  ${file}" | sha256sum -c -'
SHA_ASSIGN = 'SHA256="$TRIVY_SHA256"'
FILE_ASSIGN = 'file="$RUNNER_TEMP/trivy.tar.gz"'
UNPACK = 'sudo tar -xzf "$file" -C /usr/local/bin trivy'
STRICT = "set -euo pipefail"


def sha_check_defects(step):
    """Why this install step's checksum check is not exactly the pinned one; [] when it is."""
    run = str(step.get("run", ""))
    lines = [ln.strip() for ln in run.splitlines()]
    code = [ln for ln in lines if ln and not ln.startswith("#")]
    defects = []
    if step.get("shell") not in (None, "bash"):
        defects.append(f"shell is {step.get('shell')!r}, not the default bash")
    if not code or code[0] != STRICT:
        defects.append(f"first command is not `{STRICT}`")
    if "set +" in run:
        defects.append("the script relaxes a shell option with `set +`")
    if re.search(r"\|\|\s*(true|:|exit\s+0)\b|\|\|\s*\{?\s*:", run):
        defects.append("the script swallows a failure with `|| true`")
    for ln in code:
        if "sha256sum" in ln and ln != SHA_LINE:
            defects.append(f"a sha256sum line is not the exact pinned one: {ln!r}")
    if code.count(SHA_LINE) != 1:
        defects.append(f"the exact line `{SHA_LINE}` occurs {code.count(SHA_LINE)} times, not once")
    for needed in (SHA_ASSIGN, FILE_ASSIGN, UNPACK):
        if code.count(needed) != 1:
            defects.append(f"the exact line `{needed}` occurs {code.count(needed)} times, not once")
    if not defects:
        curl = next((i for i, ln in enumerate(code) if ln.startswith("curl ")), None)
        if curl is None or not (curl < code.index(SHA_LINE) < code.index(UNPACK)):
            defects.append("order is not curl, then the exact sha256sum check, then the unpack")
    return defects


@pytest.mark.parametrize("name,job,jobs,index,steps", INSTALLS, ids=INSTALL_IDS)
def test_the_install_pins_sha256sum_exactly(name, job, jobs, index, steps):
    assert sha_check_defects(steps[index]) == []


def _mutants(run):
    """One loosened variant of an install script per entry; each must be refused."""
    out = {
        "or-true": run.replace(SHA_LINE, SHA_LINE + " || true"),
        "or-colon": run.replace(SHA_LINE, SHA_LINE + " || :"),
        "status": run.replace("sha256sum -c -", "sha256sum -c --status -"),
        "ignore-missing": run.replace("sha256sum -c -", "sha256sum -c --ignore-missing -"),
        "no-c": run.replace("sha256sum -c -", "sha256sum -"),
        "piped-away": run.replace(SHA_LINE, SHA_LINE + " | cat"),
        "removed": run.replace(SHA_LINE + "\n", ""),
        "after-unpack": run.replace(SHA_LINE + "\n", "").rstrip("\n") + "\n" + SHA_LINE + "\n",
        "no-strict": run.replace(STRICT + "\n", ""),
        "no-pipefail": run.replace(STRICT, "set -eu"),
        "set-plus-e": run.replace(SHA_LINE, "set +e\n" + SHA_LINE),
        "commented-out": run.replace(SHA_LINE, "# " + SHA_LINE),
        "double-space-dropped": run.replace('"${SHA256}  ${file}"', '"${SHA256} ${file}"'),
        "wrong-file": run.replace('"${SHA256}  ${file}"', '"${SHA256}  /dev/null"'),
        "sha-from-elsewhere": run.replace(SHA_ASSIGN, 'SHA256="$(cat "$file.sha256")"'),
    }
    return out


MUTANT_KEYS = sorted(_mutants("x"))


@pytest.mark.parametrize("key", MUTANT_KEYS)
@pytest.mark.parametrize("name,job,jobs,index,steps", INSTALLS[:1], ids=INSTALL_IDS[:1])
def test_a_loosened_sha256sum_check_is_refused(name, job, jobs, index, steps, key):
    step = dict(steps[index])
    original = str(step["run"])
    step["run"] = _mutants(original)[key]
    assert step["run"] != original, f"mutant {key} did not change the script"
    assert sha_check_defects(step), f"mutant {key} was accepted"


def test_a_shell_override_is_refused():
    step = dict(INSTALLS[0][4][INSTALLS[0][3]])
    step["shell"] = "sh {0}"
    assert sha_check_defects(step)
