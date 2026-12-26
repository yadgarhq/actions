#!/usr/bin/env python3
"""The parent's own tests, run on the pin `parent_bump.py` is about to write.

Yaadgaar #1195, decision 26b (Max, 2026-12-26). `parent_bump.py` writes a
module pin into `yadgarhq/chart` main through the Contents API (ADR-0722,
ADR-0757): no pull request, so no PR CI. On the push that follows, chart's
`precommit` job is skipped (`ci-pr.yaml` skips it on every push), so the
always-run `pytest scripts/tests/` hook never sees a pin commit. memory 0.1.6
and memory-db 0.4.5 moved the parent render from 118 to 120 objects that way,
main stayed green, and the count literals in chart's
`scripts/tests/test_parent_chart.py` went stale unseen (chart#141 moved them
by hand).

`pre_pin_parent.py` does not close this. It runs in the MODULE's pull request,
and by Max's 2026-11-03 ruling (option (a)) it deselects the
`LITERAL_COUNT_TESTS` whenever the object identities move, because chart moves
those literals after the pin. Nothing ran them after the pin. This gate runs
them before it, at release time.

WHAT THIS DOES, in `ci-release.yaml`'s `parent` job, before the `bump` step:

  * `rewrite`: in a checkout of chart `main` at `.pre-pin-parent/`, rewrite
    this module's pin with `parent_pin.pin` -- the same function
    `parent_bump.py` writes with, so the tested `Chart.yaml` is the written
    one. Writes `rewritten=true|false` to `$GITHUB_OUTPUT`. The job then
    resolves the dependencies in a literal `helm dependency update chart`
    step (ADR-0725's static gate reads `run:` text).
  * `test`: lint and template the parent (`pre_pin_parent.render_parent`),
    then run chart's WHOLE `scripts/tests` suite, isolated the same way
    (`pre_pin_parent.run_selection`, nothing deselected). At release time the
    module version is published, so the `PUBLISHED_PIN_TESTS` (`helm package
    -u` re-pulls every pin) test the pin being written, and the literal-count
    tests test the render it makes. Any failure, or a run that proves
    nothing, exits 1 and the `bump` step does not run.

TWO CASES STEP ASIDE, each narrated, `rewritten=false`:

  * main already pins this version. That is the recovery path: a stopped pin
    is repaired by a chart pull request that moves the pin AND the literals
    together; the re-run of this failed job then has nothing to test, and
    `parent_bump.py`'s `recover()` cuts the tag.
  * `parent_pin.pin` refuses (a downgrade, a module the parent does not
    declare). `parent_bump.py` refuses the same pin with its own message;
    this gate does not stand in front of it.

WHAT THIS DOES NOT DO, said rather than implied:

  * It does not tell a failure this pin causes from one chart main already
    has. The message names the tested chart commit and says so; a red main
    is repaired in chart first.
  * It tests main as checked out. Another module's pin can land between this
    test and the write; `parent_bump.py` re-reads main and keeps both pins,
    and that combination is not tested here.

Usage: pin_parent_tests.py rewrite|test, with MODULE and VERSION in the
environment (PARENT_SHA optional, for the message).

Tests: `python3 -m pytest scripts/tests/ -q`.
"""

from __future__ import annotations

import os
import sys

import pre_pin_parent
from api_versions import DeclarationError, api_version_flags
from chart_values_override import values_override_flags
from parent_pin import Refusal, pin, pins

PARENT = pre_pin_parent.PARENT


def facts() -> tuple[str, str]:
    module = os.environ.get("MODULE", "").strip()
    version = os.environ.get("VERSION", "").strip()
    if version.startswith("v"):
        version = version[1:]
    if not module or not version:
        print("::error::MODULE and VERSION must both be set; nothing is guessed.")
        raise SystemExit(2)
    return module, version


def output(key: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{key}={value}\n")


def rewrite() -> int:
    module, version = facts()
    chart_yaml = PARENT / "Chart.yaml"
    if not chart_yaml.is_file():
        print(f"::error::{chart_yaml} is missing; the yadgarhq/chart checkout did not land where this job expects it.")
        return 1
    text = chart_yaml.read_text()
    try:
        current = pins(text).get(module)
        if current == version:
            print(
                f"pin-parent-tests: yadgarhq/chart main already pins {module!r} at {version}, "
                f"so there is no new pin to test; parent_bump.py finishes the job."
            )
            output("rewritten", "false")
            return 0
        rewritten, _ = pin(text, module, version)
    except Refusal as error:
        print(
            f"pin-parent-tests: parent_bump.py refuses this pin itself, so there is "
            f"nothing to test: {error}"
        )
        output("rewritten", "false")
        return 0
    chart_yaml.write_text(rewritten)
    print(f"pin-parent-tests: {module!r} pinned at {version} (was {current}) in the local yadgarhq/chart checkout.")
    output("rewritten", "true")
    return 0


def stopped(module: str, version: str, sha: str) -> str:
    return (
        f"the pin of {module!r} at {version} is NOT written to yadgarhq/chart main "
        f"(tested at {sha})."
    )


def literals(failing: list[str]) -> str:
    """PURE: the literal each failing test pins, for the ones `LITERAL_COUNT_TESTS` names."""
    named = [
        f"\n  {test}: {pre_pin_parent.LITERAL_COUNT_TESTS[listed]}"
        for test in failing
        for listed in pre_pin_parent.LITERAL_COUNT_TESTS
        if pre_pin_parent.listed_match(listed, test)
    ]
    if not named:
        return ""
    return "\nStale literals in yadgarhq/chart (the test, and the literal it pins):" + "".join(named)


def test() -> int:
    module, version = facts()
    sha = pre_pin_parent.parent_sha()
    try:
        template_flags = api_version_flags(PARENT)
    except DeclarationError as error:
        print(f"::error::{stopped(module, version, sha)} {error}")
        return 1
    red = pre_pin_parent.render_parent(values_override_flags(PARENT), template_flags)
    if red is not None:
        verb, label, result = red
        where = f" with {label}" if label else ""
        print(
            f"::error::{stopped(module, version, sha)} `helm {verb}` of the parent{where} "
            f"fails with this pin:\n\n{result.stdout}{result.stderr}"
        )
        return result.returncode or 1

    if not (PARENT.parent / "scripts" / "tests").is_dir():
        print(f"::error::{stopped(module, version, sha)} {PARENT.parent / 'scripts' / 'tests'} is missing.")
        return 1
    try:
        result, failing = pre_pin_parent.run_selection(pre_pin_parent.Budget(), [])
    except pre_pin_parent.Unusable as error:
        print(f"::error::{stopped(module, version, sha)} {error}")
        return 1
    if failing:
        named = "".join(f"\n  {test}" for test in failing)
        print(
            f"::error::{stopped(module, version, sha)} yadgarhq/chart's own tests fail with "
            f"this pin. Failing tests:{named}{literals(failing)}\n\n"
            f"Repair: open a yadgarhq/chart pull request that pins {module!r} at {version} AND "
            f"moves these tests in the same pull request. When it merges, re-run this failed "
            f"job: main then already pins {version}, this gate steps aside, and parent_bump.py "
            f"cuts the tag. If the same tests already fail on yadgarhq/chart main at {sha}, "
            f"main is red on its own; repair it there first.\n\n{result.stdout}{result.stderr}"
        )
        return 1
    print(
        f"pin-parent-tests: yadgarhq/chart main at {sha} renders, lints and passes its whole "
        f"scripts/tests suite with {module!r} pinned at {version}."
    )
    return 0


def main(argv: list[str]) -> int:
    commands = {"rewrite": rewrite, "test": test}
    if len(argv) != 1 or argv[0] not in commands:
        print("usage: pin_parent_tests.py rewrite|test", file=sys.stderr)
        return 2
    return commands[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
