"""`pin_parent_tests.py`: the release-time gate before `parent_bump.py` writes a pin.

Yaadgaar #1195, decision 26b (Max, 2026-12-26). `parent_bump.py` writes a
module pin into `yadgarhq/chart` main with no PR CI, and chart's `precommit`
job is skipped on push, so a pin that moves the parent's rendered object count
(memory 0.1.6 and memory-db 0.4.5: 118 to 120 objects) left the count literals
in chart's `scripts/tests/test_parent_chart.py` stale with main green. This
gate rewrites the pin in a local checkout of chart main, resolves the
dependencies, renders the parent and runs chart's WHOLE `scripts/tests`
suite. A failure stops the job before the `bump` step writes anything, and
names the failing tests and the literal each one pins.

The helm stub and the fixture parent are the ones `test_pre_pin_parent.py`
uses; the parent's pytest runs are real.

Run: python3 -m pytest scripts/tests/ -q
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
GATE = SCRIPTS / "pin_parent_tests.py"
REPO = SCRIPTS.parent
CI_RELEASE = REPO / ".github" / "workflows" / "ci-release.yaml"

sys.path.insert(0, str(SCRIPTS))
import pre_pin_parent  # noqa: E402
from test_pre_pin_parent import STUB_HELM, listed_tests, parent  # noqa: E402

LITERAL_TEST = "test_global_image_and_labels_still_render"
LITERAL_ID = f"scripts/tests/test_parent_chart.py::{LITERAL_TEST}"

# A stand-in for a count literal: green while the parent pins widget 1.2.3,
# red once the pin moves -- the shape of `len(documents) == ADOPTER_OBJECTS`
# going stale when a module release adds an object.
STALE_LITERAL = (
    "import pathlib\n\n"
    f"def {LITERAL_TEST}():\n"
    "    text = pathlib.Path('chart/Chart.yaml').read_text()\n"
    "    assert 'version: 1.2.3' in text, 'ADOPTER_OBJECTS is 118, the render holds 120'\n\n"
)


def checkout(tmp_path: Path, listed: str | None = None, tests: str | None = "def test_ok():\n    assert True\n") -> Path:
    """A workspace holding chart main at `.pre-pin-parent/`, pinning widget 1.2.3."""
    root = tmp_path / "workspace"
    root.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    helm = binaries / "helm"
    helm.write_text("#!" + sys.executable + "\n" + STUB_HELM)
    helm.chmod(0o755)
    parent(
        root / ".pre-pin-parent" / "chart",
        dependencies={"widget": "1.2.3", "other": "0.4.0"},
        tests=tests,
        listed=listed,
    )
    return root


def gate(root: Path, *argv: str, **environment) -> tuple[subprocess.CompletedProcess, list[list[str]], dict[str, str]]:
    log = root.parent / "helm.log"
    output = root.parent / "github_output"
    output.write_text("")
    env = {
        "PATH": str(root.parent / "bin") + ":/usr/bin:/bin",
        "STUB_LOG": str(log),
        "GITHUB_OUTPUT": str(output),
        "MODULE": "widget",
        "VERSION": "1.3.0",
        "PARENT_SHA": "c0ffee",
        **{key: str(value) for key, value in environment.items()},
    }
    result = subprocess.run(
        [sys.executable, "-E", "-s", str(GATE), *argv],
        cwd=str(root), capture_output=True, text=True, env=env,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines() if "=" in line)
    return result, calls, outputs


def chart_yaml(root: Path) -> str:
    return (root / ".pre-pin-parent" / "chart" / "Chart.yaml").read_text()


# --------------------------------------------- rewrite: the pin the write will make


def test_rewrite_moves_only_this_modules_pin_in_the_checkout(tmp_path):
    root = checkout(tmp_path)
    result, _, outputs = gate(root, "rewrite")
    assert result.returncode == 0, result.stdout + result.stderr
    text = chart_yaml(root)
    assert "name: widget\n    version: 1.3.0" in text
    assert "name: other\n    version: 0.4.0" in text
    assert outputs["rewritten"] == "true"


def test_rewrite_strips_a_leading_v_the_way_parent_bump_does(tmp_path):
    root = checkout(tmp_path)
    result, _, outputs = gate(root, "rewrite", VERSION="v1.3.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "name: widget\n    version: 1.3.0" in chart_yaml(root)
    assert outputs["rewritten"] == "true"


def test_a_pin_main_already_carries_is_not_tested_again(tmp_path):
    """THE RECOVERY PATH. A stopped pin is repaired by a chart PR that moves
    the pin and the literals together; a re-run of the failed job then finds
    main already pinning the version, and `parent_bump.py`'s `recover()` must
    be able to cut the tag. So the gate steps aside, and says so."""
    root = checkout(tmp_path)
    before = chart_yaml(root)
    result, _, outputs = gate(root, "rewrite", VERSION="1.2.3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert chart_yaml(root) == before
    assert outputs["rewritten"] == "false"
    assert "already pins" in result.stdout


def test_a_pin_parent_bump_refuses_is_left_to_parent_bump(tmp_path):
    """A downgrade or an undeclared module: `parent_bump.py` refuses it with
    its own message, so this gate tests nothing and does not hide that refusal."""
    root = checkout(tmp_path)
    before = chart_yaml(root)
    result, _, outputs = gate(root, "rewrite", MODULE="stranger")
    assert result.returncode == 0, result.stdout + result.stderr
    assert chart_yaml(root) == before
    assert outputs["rewritten"] == "false"
    assert "parent_bump.py" in result.stdout


def test_a_missing_parent_checkout_fails_closed(tmp_path):
    root = checkout(tmp_path)
    shutil.rmtree(root / ".pre-pin-parent")
    result, _, _ = gate(root, "rewrite")
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_a_missing_module_or_version_fails_closed(tmp_path):
    root = checkout(tmp_path)
    result, _, _ = gate(root, "rewrite", MODULE="")
    assert result.returncode != 0


# --------------------------------------------- test: the whole suite, on the pinned parent


def test_a_pin_that_changes_the_object_count_is_refused_before_the_write(tmp_path):
    """THE CASE #1195 EXISTS FOR. The literal-count test goes red with the new
    pin; the gate exits non-zero, says the pin is not written, and names the
    failing test and the literal it pins."""
    root = checkout(tmp_path, listed=STALE_LITERAL)
    assert gate(root, "rewrite")[0].returncode == 0
    result, calls, _ = gate(root, "test")
    assert result.returncode == 1, result.stdout
    assert "::error::" in result.stdout
    assert "NOT written" in result.stdout
    assert LITERAL_ID in result.stdout
    assert pre_pin_parent.LITERAL_COUNT_TESTS[LITERAL_ID] in result.stdout
    assert "'widget'" in result.stdout and "1.3.0" in result.stdout
    assert "c0ffee" in result.stdout
    assert [call[0] for call in calls] == ["lint", "template"]


def test_the_same_parent_at_the_old_pin_passes(tmp_path):
    """The green half of the pair: the gate is red because of the pin, not the fixture."""
    root = checkout(tmp_path, listed=STALE_LITERAL)
    result, _, _ = gate(root, "test")
    assert result.returncode == 0, result.stdout
    assert "::error::" not in result.stdout


def test_a_green_suite_lets_the_pin_through(tmp_path):
    root = checkout(tmp_path)
    assert gate(root, "rewrite")[0].returncode == 0
    result, calls, _ = gate(root, "test")
    assert result.returncode == 0, result.stdout
    assert "::error::" not in result.stdout
    assert "1.3.0" in result.stdout
    assert [call[0] for call in calls] == ["lint", "template"]


def test_nothing_is_deselected_at_release_time(tmp_path):
    """The PR-time gate deselects the literal-count tests (identities moved)
    and the published-pin tests (`helm package -u` re-pulls the published
    pin). At release time the module IS published, so both test the right
    thing: the whole suite runs."""
    root = checkout(tmp_path)
    log = tmp_path / "pytest.log"
    interpreter = tmp_path / "fake-python"
    interpreter.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> {log}\n"
        "case \"$*\" in *--collect-only*) echo 'scripts/tests/test_parent.py::test_ok';"
        " for t in " + " ".join(pre_pin_parent.DESELECTED) + "; do echo \"$t\"; done; exit 0;; esac\n"
        "exit 0\n"
    )
    interpreter.chmod(0o755)
    result, _, _ = gate(root, "test", PRE_PIN_PARENT_PYTHON=interpreter)
    assert result.returncode == 0, result.stdout
    runs = log.read_text().splitlines()
    assert len(runs) == 2
    assert not any("--deselect" in run for run in runs)
    assert "scripts/tests/" in runs[1]


def test_a_render_refusal_stops_the_pin_before_pytest(tmp_path):
    root = checkout(tmp_path)
    # Nothing is vendored at release time, so the stub reads its `BASELINE_` verdicts.
    result, calls, _ = gate(
        root, "test", STUB_BASELINE_LINT_EXIT=1, STUB_BASELINE_LINT_STDERR="Error: key x is required\n"
    )
    assert result.returncode == 1
    assert "::error::" in result.stdout and "NOT written" in result.stdout
    assert "key x is required" in result.stdout
    assert [call[0] for call in calls] == ["lint"]


def test_a_parent_with_no_suite_fails_closed(tmp_path):
    root = checkout(tmp_path, tests=None)
    result, _, _ = gate(root, "test")
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_an_uncollectable_suite_fails_closed(tmp_path):
    root = checkout(tmp_path, tests="def test_x(:\n")
    result, _, _ = gate(root, "test")
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_an_unknown_subcommand_is_refused(tmp_path):
    root = checkout(tmp_path)
    assert gate(root, "write")[0].returncode == 2
    assert gate(root)[0].returncode == 2


def test_the_listed_fixture_stays_collectable():
    """`listed_tests()` from the PR-time suite still builds a module pytest can read."""
    compile(listed_tests(), "test_parent_chart.py", "exec")


# --------------------------------------------- the workflow: the gate runs, and runs first


def jobs() -> dict:
    return yaml.safe_load(CI_RELEASE.read_text(encoding="utf-8"))["jobs"]


def parent_steps() -> list[dict]:
    return jobs()["parent"]["steps"]


def index(predicate) -> int:
    found = [i for i, step in enumerate(parent_steps()) if predicate(step)]
    assert len(found) == 1, found
    return found[0]


def is_chart_checkout(step) -> bool:
    return str(step.get("uses", "")).startswith("actions/checkout@") and step.get("with", {}).get("repository") == "yadgarhq/chart"


def runs(fragment):
    return lambda step: fragment in str(step.get("run", ""))


def test_the_gate_runs_in_order_and_before_the_write():
    """Checkout chart main, rewrite the pin, resolve, test -- then `bump`."""
    checkout_at = index(is_chart_checkout)
    rewrite = index(runs("pin_parent_tests.py rewrite"))
    resolve = index(runs("helm dependency update chart"))
    test = index(runs("pin_parent_tests.py test"))
    bump = index(lambda step: step.get("id") == "bump")
    assert checkout_at < rewrite < resolve < test < bump


def test_a_red_gate_skips_the_write():
    """`bump` carries no status function, so GitHub's implicit `success()`
    applies: a failed gate step skips the write."""
    bump = next(step for step in parent_steps() if step.get("id") == "bump")
    condition = str(bump.get("if", ""))
    for function in ("always()", "failure()", "cancelled()", "!cancelled()"):
        assert function not in condition
    gate_step = parent_steps()[index(runs("pin_parent_tests.py test"))]
    assert gate_step.get("continue-on-error") in (None, False)


def test_the_chart_checkout_is_main_and_holds_no_credential():
    step = parent_steps()[index(is_chart_checkout)]
    assert step["with"]["ref"] == "main"
    assert step["with"]["path"] == ".pre-pin-parent"
    assert step["with"]["persist-credentials"] is False
    assert "token" not in step["with"]


def test_no_gate_step_sees_the_write_token():
    bump = index(lambda step: step.get("id") == "bump")
    for step in parent_steps()[:bump]:
        assert "steps.app.outputs.token" not in json.dumps(step), step


def test_the_resolve_and_test_steps_run_only_for_a_rewritten_pin():
    for fragment in ("helm dependency update chart", "pin_parent_tests.py test"):
        step = parent_steps()[index(runs(fragment))]
        assert "rewritten == 'true'" in str(step.get("if", "")), step


def test_the_resolve_step_retries_and_resolves_rather_than_builds():
    step = parent_steps()[index(runs("helm dependency update chart"))]
    assert "for i in 1 2 3" in step["run"]
    assert "dependency build" not in step["run"]
    assert step["working-directory"] == ".pre-pin-parent"


def test_the_gate_is_given_the_release_facts():
    rewrite = parent_steps()[index(runs("pin_parent_tests.py rewrite"))]
    assert rewrite["env"]["MODULE"] == "${{ needs.detect.outputs.chartname }}"
    assert rewrite["env"]["VERSION"] == "${{ needs.detect.outputs.version }}"
    test = parent_steps()[index(runs("pin_parent_tests.py test"))]
    assert test["env"]["MODULE"] == "${{ needs.detect.outputs.chartname }}"
    assert test["env"]["VERSION"] == "${{ needs.detect.outputs.version }}"
    assert "PARENT_SHA" in test["run"]


def test_the_tools_come_from_versions_yaml_through_detect():
    outputs = jobs()["detect"]["outputs"]
    for tool in ("python", "pyyaml", "pytest", "shellcheck_py"):
        assert outputs[tool] == "${{ steps.versions.outputs." + tool + " }}"
    helm = [s for s in parent_steps() if str(s.get("uses", "")).startswith("azure/setup-helm@")]
    assert len(helm) == 1 and helm[0]["with"]["version"] == "v${{ needs.detect.outputs.helm }}"
    python = [s for s in parent_steps() if str(s.get("uses", "")).startswith("actions/setup-python@")]
    assert len(python) == 1 and python[0]["with"]["python-version"] == "${{ needs.detect.outputs.python }}"


def test_the_job_timeout_covers_the_test_budget():
    """The suite measured 4m48s on a laptop (680 tests); the budget is
    `PARENT_TESTS_TIMEOUT_SECONDS`, and resolving, rendering and the write
    need room after it."""
    timeout = jobs()["parent"]["timeout-minutes"]
    assert timeout * 60 >= pre_pin_parent.PARENT_TESTS_TIMEOUT_SECONDS + 5 * 60
    assert timeout <= 30
