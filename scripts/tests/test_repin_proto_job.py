"""The `proto` job of `repin.yaml` (yaadgaar 706, ADR-0561, ADR-1422).

`proto_repin.py` holds the decisions; this suite holds the wiring that makes
them safe: a job apart from the Cargo re-pin, the same `buf export` as
`ci-pr.yaml`'s drift check, a write token scoped to the calling repository,
and steps that run only in order. Each test names the mutation it catches.

Run: python3 -m pytest scripts/tests/ -q
"""

import copy
import re
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def job(workflow="repin.yaml", name="proto"):
    return load(workflow)["jobs"][name]


def step(j, needle):
    found = [s for s in j["steps"] if needle in (s.get("run") or "")]
    assert len(found) == 1, needle
    return found[0]


def export_lines(run):
    """The `mapfile` .. `buf export` lines of a `run:` block, destination out."""
    lines = [line.strip() for line in run.splitlines()]
    start = next(i for i, line in enumerate(lines) if line.startswith("mapfile -t PATHS"))
    end = next(i for i, line in enumerate(lines) if line.startswith('"${ARGS[@]}" -o'))
    return [line for line in lines[start:end + 1] if not line.startswith("rm -rf")
            and not line.startswith("#") and line][:-1]


def violations(j, drift):
    bad = []
    if j.get("concurrency", {}).get("group") == load("repin.yaml")["jobs"]["repin"]["concurrency"]["group"]:
        bad.append("shares the Cargo re-pin's queue")
    if "needs" in j:
        bad.append("depends on another job")
    buf = [s for s in j["steps"] if str(s.get("uses", "")).startswith("bufbuild/buf-action@")]
    ref = [s for s in drift["steps"] if str(s.get("uses", "")).startswith("bufbuild/buf-action@")]
    if [s.get("uses") for s in buf] != [s.get("uses") for s in ref]:
        bad.append("buf-action is not the drift check's pin")
    mine = step(j, "buf export")["run"]
    theirs = step(drift, "buf export")["run"]
    if export_lines(mine) != export_lines(theirs):
        bad.append("the export is not the drift check's")
    if not re.search(r'-o proto\s*$', mine.strip()):
        bad.append("the export does not write proto/")
    for s in j["steps"]:
        if str(s.get("uses", "")).startswith("actions/create-github-app-token@"):
            if {"owner", "repositories"} & set(s.get("with", {})):
                bad.append("the write token reaches past this repository")
    gated = [s for s in j["steps"] if "proto_repin.py\" publish" in (s.get("run") or "")
             or "proto_repin.py\" apply" in (s.get("run") or "")
             or str(s.get("uses", "")).startswith("bufbuild/")]
    if len(gated) != 3 or any(s.get("if") != "steps.proposed.outputs.proceed == 'true'" for s in gated):
        bad.append("apply, buf or publish runs without the state step's proceed")
    return bad


def test_the_proto_job_is_wired_safely():
    assert violations(job(), job("ci-pr.yaml", "proto")) == []


def test_the_state_step_reads_the_proto_lane():
    """Mutation: calling `repin_publish.py state` refuses every proto-pin ref."""
    found = [s for s in job()["steps"] if s.get("id") == "proposed"]
    assert len(found) == 1
    assert 'proto_repin.py" state' in found[0]["run"]


def test_mutation_the_cargo_queue_reddens():
    j = copy.deepcopy(job())
    j["concurrency"]["group"] = load("repin.yaml")["jobs"]["repin"]["concurrency"]["group"]
    assert "shares the Cargo re-pin's queue" in violations(j, job("ci-pr.yaml", "proto"))


def test_mutation_a_needs_on_the_cargo_job_reddens():
    j = copy.deepcopy(job())
    j["needs"] = "repin"
    assert "depends on another job" in violations(j, job("ci-pr.yaml", "proto"))


def test_mutation_a_different_export_reddens():
    j = copy.deepcopy(job())
    s = step(j, "buf export")
    s["run"] = s["run"].replace("grep -v '^\\s*$'", "cat")
    assert "the export is not the drift check's" in violations(j, job("ci-pr.yaml", "proto"))


def test_mutation_a_different_buf_pin_reddens():
    j = copy.deepcopy(job())
    s = next(s for s in j["steps"] if str(s.get("uses", "")).startswith("bufbuild/"))
    s["uses"] = "bufbuild/buf-action@" + "0" * 40
    assert "buf-action is not the drift check's pin" in violations(j, job("ci-pr.yaml", "proto"))


def test_mutation_an_owner_wide_write_token_reddens():
    j = copy.deepcopy(job())
    s = next(s for s in j["steps"] if str(s.get("uses", "")).startswith("actions/create-github-app-token@"))
    s["with"]["owner"] = "yadgarhq"
    assert "the write token reaches past this repository" in violations(j, job("ci-pr.yaml", "proto"))


def test_mutation_an_ungated_publish_reddens():
    j = copy.deepcopy(job())
    s = step(j, 'proto_repin.py" publish')
    s["if"] = "steps.plan.outputs.stale == 'true'"
    assert "apply, buf or publish runs without the state step's proceed" in violations(
        j, job("ci-pr.yaml", "proto"))
