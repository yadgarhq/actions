"""YAADGAAR 1570. `ci / precommit` runs the hooks at the `manual` stage.

Max, 2027-01-02: the full test suites run on the GitHub runners, not on every
local commit. A repository moves a full-suite hook off the commit path with
`stages: [manual]`. CI must still run it, so the precommit job runs
`pre-commit run --all-files --hook-stage manual`.

A hook with no `stages` runs in every stage, `manual` included, so this run
covers every hook the default stage ran, plus the manual-only ones. One hole is
left: a hook that declares `stages` WITHOUT `manual` would stop running in CI.
These tests close it for every hook this repository ships or runs:

- the precommit job has exactly one `pre-commit/action` step, and its
  `extra_args` are exactly `--all-files --hook-stage manual`;
- every hook in `.pre-commit-hooks.yaml` (the class hooks every consumer runs)
  that declares `stages` lists `manual`;
- every hook in this repository's own `.pre-commit-config.yaml` that declares
  `stages` lists `manual`.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-pr.yaml"
MANIFEST = ROOT / ".pre-commit-hooks.yaml"
CONFIG = ROOT / ".pre-commit-config.yaml"
EXPECTED_ARGS = "--all-files --hook-stage manual"


def precommit_action_steps():
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["precommit"]["steps"]
    return [s for s in steps if str(s.get("uses", "")).startswith("pre-commit/action@")]


def test_the_precommit_job_runs_pre_commit_once_at_the_manual_stage():
    steps = precommit_action_steps()
    assert len(steps) == 1, f"precommit must run pre-commit/action in exactly one step, found {len(steps)}"
    args = (steps[0].get("with") or {}).get("extra_args")
    assert args == EXPECTED_ARGS, (
        f"pre-commit/action extra_args is {args!r}, want {EXPECTED_ARGS!r}: without "
        "--hook-stage manual a hook with `stages: [manual]` never runs in CI"
    )


def test_the_pre_commit_action_step_cannot_be_turned_into_a_pass():
    step = precommit_action_steps()[0]
    assert "continue-on-error" not in step
    assert "if" not in step


def stage_less_manual(hooks):
    return sorted(h["id"] for h in hooks if "stages" in h and "manual" not in h["stages"])


def test_every_class_hook_runs_at_the_manual_stage():
    hooks = yaml.safe_load(MANIFEST.read_text())
    assert hooks, "the manifest lists no hooks"
    bad = stage_less_manual(hooks)
    assert not bad, f"class hooks that declare stages without manual would not run in CI: {bad}"


def test_every_hook_this_repository_runs_reaches_the_manual_stage():
    config = yaml.safe_load(CONFIG.read_text())
    hooks = [h for r in config["repos"] for h in r["hooks"]]
    bad = stage_less_manual(hooks)
    assert not bad, f"hooks that declare stages without manual would not run in CI: {bad}"
    assert "default_stages" not in config or "manual" in config["default_stages"]
