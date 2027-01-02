"""Yaadgaar 1555, ADR-0561: a proto release proposes its own adoption at once.

ADR-0561: "Cutting a release of a shared contract fires a repository_dispatch
that opens an adoption pull request in every consumer". Yaadgaar 706 built the
backstop half only: the daily `proto` job of `repin.yaml`. This file holds the
event half, which is two pieces:

* `ci-release.yaml`'s `proto-repin-nudge` job. It runs in `yadgarhq/proto`'s
  release only, mints an App token for `actions` alone with `actions: write`
  alone, and dispatches `proto-released.yaml` here. It never fails the release.
* `proto-released.yaml` plus `scripts/proto_released.py`. It finds every proto
  consumer by the presence of `PROTO_VERSION` (ADR-0982: never a hardcoded
  list) and dispatches each consumer's own `repin.yaml` caller, whose `proto`
  job then opens the `proto-pin/<tag>` pull request.

WHY TWO PIECES AND NOT ONE. `test_ci_release_no_argocd_write.py` requires a
literal `repositories:` on every mint in `ci-release.yaml`, and allows one
owner-wide mint only, the fan-out's metadata lister (ADR-0987). A gate may only
tighten (ADR-1898). So `ci-release.yaml` cannot find the consumers and mint for
them; it can only name `actions`.

Nothing here reaches GitHub: `Fake` is an in-memory client that records every
call. The shipped shell of both workflows is EXECUTED against a `gh` stub.

Run: python3 -m pytest scripts/tests/ -q
"""

import json
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "tests"))

import proto_released as pr  # noqa: E402
from repin import Refusal  # noqa: E402
from test_ci_release_skip_propagation import admits, NON_PARENT_CONSUMERS  # noqa: E402
from test_ci_release_no_argocd_write import nudge_job_violations  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
CI_RELEASE = WORKFLOWS / "ci-release.yaml"
RELEASED = WORKFLOWS / "proto-released.yaml"
NUDGE = "proto-repin-nudge"


# ---------------------------------------------------------------------------
# The fake GitHub
# ---------------------------------------------------------------------------


def meta(name, **kw):
    base = {"name": name, "owner": "yadgarhq", "archived": False, "fork": False,
            "disabled": False, "private": False, "topics": [], "default_branch": "main"}
    base.update(kw)
    return base


CALLER = "on:\n  schedule:\n    - cron: '17 5 * * *'\n  workflow_dispatch: {}\n"


class Fake:
    def __init__(self, repos, files, fail=()):
        self.repos = repos
        self.files = files  # {(repo, path): text}
        self.fail = set(fail)
        self.reads = []
        self.dispatches = []

    def list_repos(self, owner):
        return self.repos

    def read_file(self, owner, repo, path, ref):
        self.reads.append((repo, path, ref))
        text = self.files.get((repo, path))
        return None if text is None else (text, "sha")

    def dispatch(self, owner, repo, workflow, ref):
        if repo in self.fail:
            raise Refusal(f"gh api POST {repo}: HTTP 422")
        self.dispatches.append((owner, repo, workflow, ref))


def estate():
    """Two consumers (one with a non-main default branch), one PROTO_VERSION
    holder with no caller, one repository that is no consumer, one archived
    consumer and one fork."""
    repos = [meta("adr"), meta("seeder", default_branch="trunk"), meta("lonely"),
             meta("chart"), meta("old", archived=True), meta("copy", fork=True)]
    files = {}
    for name in ("adr", "seeder", "lonely", "old", "copy"):
        files[(name, "PROTO_VERSION")] = "v22.1.0\n"
    for name in ("adr", "seeder", "old", "copy"):
        files[(name, pr.CALLER)] = CALLER
    files[("seeder", "PROTO_PATHS")] = "# after: project iam\nyadgar/seeder\n"
    return Fake(repos, files)


# ---------------------------------------------------------------------------
# mode and tag
# ---------------------------------------------------------------------------


def test_live_only_on_a_dispatch_from_main_that_says_so():
    assert pr.is_live("workflow_dispatch", "false", "refs/heads/main") is True


@pytest.mark.parametrize("event,dry,ref", [
    ("workflow_dispatch", "true", "refs/heads/main"),   # mutation: dry run
    ("workflow_dispatch", "", "refs/heads/main"),       # mutation: input absent
    ("workflow_dispatch", "false", "refs/heads/feat"),  # mutation: not main
    ("push", "false", "refs/heads/main"),               # mutation: another event
    ("schedule", "false", "refs/heads/main"),
])
def test_every_other_combination_is_dry(event, dry, ref):
    assert pr.is_live(event, dry, ref) is False


@pytest.mark.parametrize("tag", ["", "v22.1.0", "v0.0.1"])
def test_a_plain_tag_or_none_passes(tag):
    pr.check_tag(tag)


@pytest.mark.parametrize("tag", ["22.1.0", "v22.1.0\n", " v22.1.0", "v22.1", "v1.2.3-rc1",
                                 "main", "v1.2.3;rm -rf /"])
def test_any_other_tag_is_refused(tag):
    with pytest.raises(Refusal):
        pr.check_tag(tag)


# ---------------------------------------------------------------------------
# discovery: PROTO_VERSION, never a list
# ---------------------------------------------------------------------------


def test_consumers_are_the_live_repositories_with_proto_version_and_a_caller():
    names, rows = pr.discover(estate(), "yadgarhq")
    assert [m["name"] for m in names] == ["adr", "seeder"]
    status = {r["repo"]: r["status"] for r in rows}
    assert status == {"adr": "consumer", "seeder": "consumer", "lonely": "no-caller",
                      "chart": "not-a-consumer", "old": "archived", "copy": "ineligible"}


def test_a_new_repository_with_proto_version_is_found_with_no_code_change():
    """ADR-0982: no hardcoded list. A name nothing here has ever seen is found."""
    fake = estate()
    fake.repos.append(meta("brand-new-module"))
    fake.files[("brand-new-module", "PROTO_VERSION")] = "v22.1.0\n"
    fake.files[("brand-new-module", pr.CALLER)] = CALLER
    names, _ = pr.discover(fake, "yadgarhq")
    assert "brand-new-module" in [m["name"] for m in names]


def test_a_repository_without_proto_version_is_no_consumer_even_with_a_caller():
    """MUTATION: treating every repin caller as a proto consumer."""
    fake = estate()
    fake.files[("chart", pr.CALLER)] = CALLER
    names, rows = pr.discover(fake, "yadgarhq")
    assert "chart" not in [m["name"] for m in names]


def test_proto_version_without_a_caller_is_reported_not_dispatched():
    """A consumer nobody can dispatch is ADR-0561's gap, so it is a warning row,
    never silently dropped."""
    names, rows = pr.discover(estate(), "yadgarhq")
    assert "lonely" not in [m["name"] for m in names]
    row = next(r for r in rows if r["repo"] == "lonely")
    assert "repin.yaml" in row["note"]


def test_files_are_read_at_each_repositorys_default_branch():
    fake = estate()
    pr.discover(fake, "yadgarhq")
    assert ("seeder", "PROTO_VERSION", "trunk") in fake.reads


def test_archived_forks_and_disabled_are_never_read():
    fake = estate()
    fake.repos.append(meta("off", disabled=True))
    fake.files[("off", "PROTO_VERSION")] = "v1.0.0\n"
    pr.discover(fake, "yadgarhq")
    assert {r for r, _p, _ref in fake.reads} & {"old", "copy", "off"} == set()


def test_proto_itself_is_never_a_consumer():
    fake = estate()
    fake.repos.append(meta("proto"))
    fake.files[("proto", "PROTO_VERSION")] = "v22.1.0\n"
    fake.files[("proto", pr.CALLER)] = CALLER
    names, _ = pr.discover(fake, "yadgarhq")
    assert "proto" not in [m["name"] for m in names]


@pytest.mark.parametrize("bad", [{"name": "a b"}, {"name": "../x"}, {"owner": "evil"}])
def test_a_listing_row_outside_the_owner_or_alphabet_is_an_error_and_never_read(bad):
    fake = estate()
    fake.repos.append(dict(meta("x"), **bad))
    fake.files[(bad.get("name", "x"), "PROTO_VERSION")] = "v1.0.0\n"
    names, rows = pr.discover(fake, "yadgarhq")
    assert next(r for r in rows if r["repo"] == bad.get("name", "x"))["status"] == "error"
    assert all(r[0] != bad.get("name", "x") for r in fake.reads)


def test_more_consumers_than_the_cap_refuses_the_run():
    fake = Fake([], {})
    for i in range(pr.MAX_CONSUMERS + 1):
        fake.repos.append(meta(f"m{i}"))
        fake.files[(f"m{i}", "PROTO_VERSION")] = "v1.0.0\n"
        fake.files[(f"m{i}", pr.CALLER)] = CALLER
    with pytest.raises(Refusal):
        pr.discover(fake, "yadgarhq")


def test_the_cap_itself_is_allowed():
    fake = Fake([], {})
    for i in range(pr.MAX_CONSUMERS):
        fake.repos.append(meta(f"m{i}"))
        fake.files[(f"m{i}", "PROTO_VERSION")] = "v1.0.0\n"
        fake.files[(f"m{i}", pr.CALLER)] = CALLER
    names, _ = pr.discover(fake, "yadgarhq")
    assert len(names) == pr.MAX_CONSUMERS


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------


def test_a_dry_run_dispatches_nothing_and_says_what_it_would_do():
    fake = estate()
    names, _ = pr.discover(fake, "yadgarhq")
    rows, code = pr.dispatch(fake, "yadgarhq", names, live=False)
    assert fake.dispatches == []
    assert code == 0
    assert {r["status"] for r in rows} == {"would-dispatch"}


def test_a_live_run_dispatches_each_consumers_caller_at_its_default_branch():
    fake = estate()
    names, _ = pr.discover(fake, "yadgarhq")
    rows, code = pr.dispatch(fake, "yadgarhq", names, live=True)
    assert code == 0
    assert fake.dispatches == [("yadgarhq", "adr", "repin.yaml", "main"),
                               ("yadgarhq", "seeder", "repin.yaml", "trunk")]
    assert {r["status"] for r in rows} == {"dispatched"}


def test_one_failed_dispatch_reddens_the_run_and_the_rest_still_go():
    fake = estate()
    fake.fail = {"adr"}
    names, _ = pr.discover(fake, "yadgarhq")
    rows, code = pr.dispatch(fake, "yadgarhq", names, live=True)
    assert code == 1
    assert fake.dispatches == [("yadgarhq", "seeder", "repin.yaml", "trunk")]
    assert next(r for r in rows if r["repo"] == "adr")["status"] == "error"


def test_the_after_order_needs_no_sequencing_here():
    """`# after:` caps a consumer at the named repositories' MERGED pins, read
    by the consumer's own `proto` job. Dispatched at the same moment as project
    and iam, seeder finds their old pins and stays put; the daily cron moves it
    once theirs merge. So the dispatch never reads PROTO_PATHS and sends every
    consumer, `# after:` or not."""
    fake = estate()
    names, _ = pr.discover(fake, "yadgarhq")
    pr.dispatch(fake, "yadgarhq", names, live=True)
    assert all(p != "PROTO_PATHS" for _r, p, _ref in fake.reads)
    assert ("yadgarhq", "seeder", "repin.yaml", "trunk") in fake.dispatches


def test_the_report_names_every_row():
    fake = estate()
    names, rows = pr.discover(fake, "yadgarhq")
    drows, _ = pr.dispatch(fake, "yadgarhq", names, live=False)
    text = pr.report(rows, drows, "v22.1.0", live=False)
    for name in ("adr", "seeder", "lonely"):
        assert f"`{name}`" in text
    assert "dry run" in text
    assert "v22.1.0" in text


# ---------------------------------------------------------------------------
# the CLI glue: what the workflow reads back
# ---------------------------------------------------------------------------


def test_enumerate_writes_the_names_for_the_mint_and_the_rows(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    dest = tmp_path / "consumers.json"
    assert pr.enumerate_cmd(estate(), "yadgarhq", dest) == 0
    assert "repos=adr,seeder\n" in out.read_text()
    saved = json.loads(dest.read_text())
    assert [m["name"] for m in saved["consumers"]] == ["adr", "seeder"]


def test_enumerate_with_no_consumer_writes_an_empty_list(tmp_path, monkeypatch):
    """An empty `repositories:` beside `owner:` mints for EVERY repository, so
    the mint's `if:` reads this empty value and skips."""
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert pr.enumerate_cmd(Fake([meta("chart")], {}), "yadgarhq", tmp_path / "c.json") == 0
    assert "repos=\n" in out.read_text()


# ---------------------------------------------------------------------------
# proto-released.yaml: shape
# ---------------------------------------------------------------------------


def released():
    return yaml.safe_load(RELEASED.read_text(encoding="utf-8"))


def released_steps():
    (job,) = released()["jobs"].values()
    return job, {s.get("id") or s.get("name"): s for s in job["steps"]}


def test_released_runs_on_dispatch_only_and_is_dry_by_default():
    doc = released()
    on = doc[True] if True in doc else doc["on"]
    assert set(on) == {"workflow_dispatch"}
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert doc["permissions"] == {}


def test_released_job_reads_contents_only_and_is_bounded():
    job, _ = released_steps()
    assert job["permissions"] == {"contents": "read"}
    assert job["timeout-minutes"] <= 15


def test_the_mint_is_scoped_to_the_consumers_with_actions_write_alone():
    _, steps = released_steps()
    mint = steps["app"]
    w = mint["with"]
    assert w["owner"] == "${{ github.repository_owner }}"
    assert w["repositories"] == "${{ steps.enumerate.outputs.repos }}"
    assert {k: v for k, v in w.items() if k.startswith("permission-")} == {
        "permission-actions": "write"}
    # No token at all on a dry run, and never with an empty list.
    assert mint["if"] == "steps.mode.outputs.live == 'true' && steps.enumerate.outputs.repos != ''"


def test_only_the_dispatch_step_reads_the_app_token():
    job, steps = released_steps()
    readers = [s.get("id") or s.get("name") for s in job["steps"]
               if "steps.app.outputs.token" in json.dumps(s)]
    assert readers == ["dispatch"]
    assert "steps.app.outputs.token" not in json.dumps(job.get("env", {}))


def test_discovery_uses_the_workflow_token_not_the_app():
    _, steps = released_steps()
    assert steps["enumerate"]["env"]["GH_TOKEN"] == "${{ github.token }}"


def test_no_step_interpolates_an_input_into_a_script():
    job, _ = released_steps()
    for step in job["steps"]:
        assert "${{" not in step.get("run", ""), step.get("id")


# ---------------------------------------------------------------------------
# ci-release.yaml: the nudge from proto's release
# ---------------------------------------------------------------------------


def nudge():
    return yaml.safe_load(CI_RELEASE.read_text(encoding="utf-8"))["jobs"][NUDGE]


def nudge_steps():
    return {s.get("id") or s.get("name"): s for s in nudge()["steps"]}


def real_jobs():
    return yaml.safe_load(CI_RELEASE.read_text(encoding="utf-8"))["jobs"]


PROTO_RELEASE = {"detect": "success", "image": "skipped", "chart": "skipped"}


def test_the_nudge_runs_in_protos_release():
    assert admits(real_jobs(), NUDGE, PROTO_RELEASE, repo="yadgarhq/proto") is True


@pytest.mark.parametrize("repo", sorted(set(NON_PARENT_CONSUMERS + ["yadgarhq/chart"])
                                        - {"yadgarhq/proto"}) + ["someone/proto"])
def test_the_nudge_skips_in_every_other_repository(repo):
    conclusions = {"detect": "success", "image": "success", "chart": "success"}
    assert admits(real_jobs(), NUDGE, conclusions, repo=repo) is False


def test_the_nudge_skips_when_detect_failed():
    assert admits(real_jobs(), NUDGE, dict(PROTO_RELEASE, detect="failure"),
                  repo="yadgarhq/proto") is False


def test_the_nudge_cannot_fail_the_release_and_holds_no_github_token():
    job = nudge()
    assert job["permissions"] == {}
    assert job["continue-on-error"] is True
    assert job["timeout-minutes"] <= 5


def test_the_nudge_has_the_argocd_nudges_token_shape():
    """Pinned SHA mint, and only the `nudge` step reads the minted token: the
    same shape check `argocd-pin-nudge` is held to."""
    assert nudge_job_violations(nudge()) == []


def test_mutation_another_step_reading_the_token_reddens_the_shape():
    job = nudge()
    job["steps"][2]["env"] = {"T": "${{ steps.app.outputs.token }}"}
    assert nudge_job_violations(job)


def test_the_nudge_mint_is_actions_alone_with_actions_write_alone():
    mint = nudge_steps()["app"]
    w = mint["with"]
    assert w["repositories"] == "actions"
    assert w["owner"] == "${{ github.repository_owner }}"
    assert {k: v for k, v in w.items() if k.startswith("permission-")} == {
        "permission-actions": "write"}
    assert mint["continue-on-error"] is True


def run_step(step, env, tmp_path, gh_exit=0):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    record = tmp_path / "gh.calls"
    stub = bindir / "gh"
    stub.write_text("#!/usr/bin/env bash\n"
                    f'printf "%s\\n" "$*" >> "{record}"\n'
                    f"exit {gh_exit}\n")
    stub.chmod(0o755)
    output = tmp_path / "output"
    summary = tmp_path / "summary"
    proc = subprocess.run(
        ["bash", "-e", "-c", step["run"]], capture_output=True, text=True,
        env={"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
             "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary), **env})
    calls = record.read_text() if record.exists() else ""
    return proc, calls, output.read_text() if output.exists() else ""


def test_no_release_app_warns_and_stays_green(tmp_path):
    """Merge order is actions first, then proto's caller passing the App: in
    between, a proto release runs this with two empty strings and stays green."""
    proc, _c, out = run_step(nudge_steps()["cred"], {"CLIENT_ID": "", "APP_KEY": ""}, tmp_path)
    assert proc.returncode == 0
    assert "::warning::" in proc.stdout
    assert "configured=false" in out


def test_a_configured_app_is_reported(tmp_path):
    proc, _c, out = run_step(nudge_steps()["cred"], {"CLIENT_ID": "a", "APP_KEY": "b"}, tmp_path)
    assert proc.returncode == 0 and "configured=true" in out


NUDGE_ENV = {"GH_TOKEN": "x", "OWNER": "yadgarhq", "VERSION": "22.1.1"}


def test_the_nudge_dispatches_proto_released_live_at_main_with_the_tag(tmp_path):
    step = nudge_steps()["nudge"]
    assert "${{" not in step["run"]
    assert step["env"]["GH_TOKEN"] == "${{ steps.app.outputs.token }}"
    assert step["env"]["VERSION"] == "${{ needs.detect.outputs.version }}"
    proc, calls, _ = run_step(step, NUDGE_ENV, tmp_path)
    assert proc.returncode == 0, proc.stderr
    argv = calls.strip()
    assert "-X POST repos/yadgarhq/actions/actions/workflows/proto-released.yaml/dispatches" in argv
    assert "-f ref=main" in argv
    assert "-f inputs[dry_run]=false" in argv
    assert "-f inputs[tag]=v22.1.1" in argv


def test_a_failed_dispatch_warns_and_stays_green(tmp_path):
    proc, _c, _o = run_step(nudge_steps()["nudge"], NUDGE_ENV, tmp_path, gh_exit=1)
    assert proc.returncode == 0
    assert "::warning::" in proc.stdout


def test_a_failed_mint_is_named_in_a_warning():
    warn = nudge_steps()["mint_failed"]
    assert warn["if"] == "steps.app.outcome == 'failure'"
    assert "::warning::" in warn["run"]
