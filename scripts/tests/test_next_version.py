"""What the `version` job derives, and — as much — what it REFUSES loudly.

WHY THIS FILE EXISTS AT ALL. The derivation used to live in a `python3 - <<'PY'`
heredoc inside `ci-pr.yaml`, and `hooks/run_block_size.py` says what that costs:
"a heredoc is undiffable, untestable and invisible to every linter". Counted at
the JOB — the basis `next_version.py`'s docstring uses and names — eight outcomes
of that job ended in no tag and seven of the eight left it GREEN, which is this
organisation's most-repeated defect class (ADR-0689, ADR-0691, ledgers 701, 715,
720). Four of the eight fail now. A refusal nobody can test is a refusal nobody
can trust, so the branches moved into `scripts/next_version.py` and the verdict
of every one of them is pinned here.

THE THREE LAYERS, and each answers a question the one above it cannot.

  `derive` — the branch table, called directly. Fast, and it can construct
  shapes that do not exist in any repository yet.

  A REAL GIT REPOSITORY, built per test and run through the script as a
  subprocess. This is what proves the git plumbing agrees with the branch
  table — `derive` believing a range is empty is not evidence `git log` says so.

  THE WORKFLOW ITSELF, parsed. A tested script that the workflow does not call
  is a tested script nothing runs, and the `cred` step's refusal is SHELL rather
  than Python, so the shipped shell is extracted and executed here.

Run: python3 -m pytest scripts/tests/ -q
"""

import os
import pathlib
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import next_version  # noqa: E402
import pr_body  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "next_version.py"
CI_PR = ROOT / ".github" / "workflows" / "ci-pr.yaml"

BOT = "dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>"
HUMAN = "Max Agahi <64974579+m-agahi@users.noreply.github.com>"


def message(changelog="- fix: a thing that was wrong", what="a thing"):
    """A squash commit message of the shape this estate actually merges."""
    return (
        f"## What\n\n{what}\n\n## Why\n\na reason\n\n## Changelog\n\n{changelog}\n\n"
        "## Verification\n\nran it\n\n## Risk\n\nnone\n"
    )


def call(last="v0.2.17", tags=("v0.2.17",), messages=(), bots=None, files=()):
    """`derive` with the arguments a caller would have read out of git.

    `bots` is one boolean per commit: whether `pr_body.is_bot` confirmed it
    through the commits API (yaadgaar 456). A person by default.
    """
    if bots is None:
        bots = [False] * len(messages)
    return next_version.derive(last, list(tags), list(messages), list(bots), list(files))


# ---------------------------------------------------------------------------
# The two branches that must stay GREEN, and why each one is not the others.
# ---------------------------------------------------------------------------


def test_no_baseline_at_all_stays_green():
    """`argocd`, `deploy`, `docs` and `estate` carry zero tags. (`config` does
    not belong on this list — it carries ten, `v0.1.0` through `v0.2.0` — and
    is on the release model like any other tagged repository.)

    All four are deliberate — two are GitOps manifest repositories Argo syncs
    from `main`, and a release model they never opted into must not redden every
    merge. This is the branch that keeps them quiet.
    """
    v = call(last="", tags=(), messages=[message()], bots=[False])
    assert v.rc == 0
    assert v.nxt == ""
    assert "no baseline" in "\n".join(v.lines).lower()


def test_head_already_released_stays_green():
    """An empty range is idempotent, and a re-run must not invent a refusal.

    THE ORDER OF THE CHECKS IS THE WHOLE POINT. `v` runs BEFORE the `is HEAD
    already released` step, so a refusal raised on an empty range pre-empts that
    step's green and reddens every RE-RUN of a main-push run on an already-tagged
    commit. The empty range is answered here, ahead of both the non-semver and the
    no-entries refusals.

    THE LOST SIDE OF A TAG RACE IS A DIFFERENT GUARD, and this arm must not be
    credited with it. Measured: with merges A then B, the run for A describes to
    the PRE-A tag and carries one commit rather than zero, so it derives a version
    and is absorbed by the `tag it` step's 422 `Reference already exists` arm.
    """
    v = call(messages=[], bots=[], files=[])
    assert v.rc == 0
    assert v.nxt == ""
    assert "already" in "\n".join(v.lines).lower()


def test_an_empty_range_is_not_a_bot_range():
    """`all(b for b in [])` is True, and that must not synthesise.

    A vacuous truth would let an empty range satisfy "every commit is
    bot-authored" and cut a second tag on a commit that already carries one.
    """
    v = call(messages=[], bots=[], files=["Cargo.lock"])
    assert v.nxt == ""
    assert v.rc == 0


# ---------------------------------------------------------------------------
# A non-semver baseline: RED, and the message decides which repair to attempt.
# ---------------------------------------------------------------------------


def test_non_semver_baseline_reddens():
    """`yadgarhq/yadgar` has cut ZERO automatic tags EVER, silently.

    `SEMVER` rejects its `v0.1.0a7` baseline on every merge, permanently, green:
    14 of its last 15 merges cut nothing, `src/` changes included. Going red
    forces the one-time human fix instead of hiding it forever.
    """
    v = call(last="v0.1.0a7", tags=("v0.1.0a7", "v0.1.0a6"), messages=[message()])
    assert v.rc == 1
    assert v.nxt == ""
    assert "v0.1.0a7" in "\n".join(v.lines)


def test_non_semver_baseline_with_no_plain_tag_asks_for_a_first_one():
    """`yadgar`'s repair is to MINT a plain tag: it has none to move to."""
    v = call(last="v0.1.0a7", tags=("v0.1.0a7", "v0.1.0a1"), messages=[message()])
    text = "\n".join(v.lines)
    assert "no plain" in text.lower()
    assert "by hand" not in text.lower()
    assert "GH013" in text


def test_non_semver_baseline_beside_plain_tags_names_the_stray():
    """`yadgarhq/actions`' shape, and a DIFFERENT repair from `yadgar`'s.

    `actions` carries 50 plain `vX.Y.Z` tags plus a bare `v1`, today 53 commits
    behind `main`, so `describe` returns `v1.22.0` and nothing reddens. Measured
    rather than assumed — and measured to be safe BY ACCIDENT. `git describe
    --tags --abbrev=0` breaks a distance tie in favour of the NEWER ANNOTATED
    tag: a fresh annotated `vANNOT` at `main` beat `v1.22.0`, while a lightweight
    `vLIGHT` at `main` lost to it. `v1` is an annotated tag object, so moving it
    to a release commit makes it win and reds the repository that publishes this
    workflow to all 19 consumers.

    The operator action there is to move or delete a stray, NOT to mint a first
    tag. A refusal that cannot tell the two apart sends them down the wrong path.
    """
    v = call(last="v1", tags=("v1", "v1.22.0", "v1.21.1"), messages=[message()])
    assert v.rc == 1
    text = "\n".join(v.lines)
    assert "v1.22.0" in text
    assert "stray" in text.lower()


# ---------------------------------------------------------------------------
# Change 1: a bot merge that would otherwise strand a dependency fix.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "files",
    [
        ["Cargo.toml", "Cargo.lock"],
        # `gateway` `06a2e5e4` touched Cargo.lock ALONE, so the pair must not be
        # required — a grouped bump that moves no direct dependency edits only
        # the lockfile.
        ["Cargo.lock"],
        # `actions` `e473cb64` and `3e1a37d6` touched ONLY this, nested. Both
        # are in a tag-bearing repository and both cut nothing.
        ["containers/rust-build/Containerfile"],
    ],
)
def test_a_bot_only_dependency_merge_synthesises_a_patch(files):
    """The eight measured instances, and the two still stranded right now.

    TWO METHODS, TWO NUMBERS, and both are named because they answer different
    questions. Enumerating bot-authored commits on `main` across the FOURTEEN
    tag-bearing repositories and checking each against its own tag window finds
    EIGHT that cut no tag of their own; `gateway` carries two adjacent ones,
    `9c2f531c` and `06a2e5e4`, each synthesising independently. Six of the eight
    shipped anyway, because a LATER human merge cut a tag covering their range —
    so whether a dependency fix ships depends on unrelated future activity, which
    is indistinguishable from working until nothing follows.

    The other method, `compare/<newest tag>...main`, measures what is stranded NOW
    and finds TWO: `lifecycle` one commit ahead of `v0.2.17` and `telemetry` one
    ahead of `v0.1.17`, both a dependabot Cargo bump, both untagged.

    Twelve bot commits sit in tag-bearing repositories in all. The other four are
    outside this population: `yadgar`'s two refuse on the non-semver baseline
    first, `store 64270982` predates that repository's first tag, and `actions
    3e1a37d6` has human commits in its range.
    """
    v = call(
        last="v0.2.17",
        tags=("v0.2.17",),
        messages=["build(deps): bump sha2 from 0.10.9 to 0.11.0 (#24)"],
        bots=[True],
        files=files,
    )
    assert v.rc == 0
    assert v.nxt == "0.2.18", "pre-1.0: a patch-classified entry bumps patch"
    assert any("fix(deps)" in e for e in v.entries)


def test_the_synthesised_entry_reaches_the_tag_message():
    """An annotated tag's message is the permanent record and cannot be moved.

    A synthesised entry that produced a version but no record of WHY would leave
    a tag nobody can account for.
    """
    v = call(
        messages=["build(deps): bump sha2 from 0.10.9 to 0.11.0 (#24)"],
        bots=[True],
        files=["Cargo.lock"],
    )
    assert len(v.entries) == 1
    assert v.entries[0].startswith("- fix(deps):")


def test_synthesis_survives_bump_for():
    """`matches` holds MATCH OBJECTS and `entries` holds strings.

    Appending the synthesised bullet as a string to `matches` would crash
    `bump_for` on `.group`. The version above is only derivable if both kinds
    went to the right list, so this asserts the classification directly.
    """
    v = call(
        last="v1.22.0",
        tags=("v1.22.0",),
        messages=["chore(deps): bump library/rust (#74)"],
        bots=[True],
        files=["containers/rust-build/Containerfile"],
    )
    assert v.nxt == "1.22.1", "at major >= 1 a patch entry bumps patch, unshifted"


def test_a_bot_merge_touching_no_artifact_manifest_stays_green():
    """The line is: does the bot's diff change WHAT SHIPS?

    Cargo.toml, Cargo.lock and a Containerfile do. A bumped action SHA under
    `.github/workflows/` does not — it changes how the repository is built, not
    the artifact — and synthesising `fix(deps):` for one would be a GUESS that a
    release is warranted, against this job's stated rule that writing no tag is
    always the cheaper mistake. The `github-actions` ecosystem is configured in
    every repository, so reddening this instead would be a weekly red with no
    repair available to anyone.
    """
    v = call(
        messages=["chore(deps): bump the actions group (#81)"],
        bots=[True],
        files=[".github/workflows/ci.yaml"],
    )
    assert v.rc == 0
    assert v.nxt == ""
    assert "ships" in "\n".join(v.lines).lower()


def test_a_human_merge_with_no_changelog_still_refuses():
    """The refusal Change 1 must not weaken, paired with every synthesis case.

    Ahead of this, the `gate` step has already reddened a human-authored HEAD
    carrying no readable Changelog — it exits 1 and the job never reaches the
    derivation. This is the second line: were that gate ever exempted, widened,
    or outrun, the derivation refuses on its own rather than shipping nothing
    quietly.
    """
    v = call(
        messages=["a commit message with no Changelog at all"],
        bots=[False],
        files=["Cargo.toml", "Cargo.lock"],
    )
    assert v.rc == 1
    assert v.nxt == ""


def test_one_human_commit_in_a_bot_range_blocks_synthesis():
    """`every commit in the range` is the condition, not `HEAD`.

    A human commit with no parseable bullets sitting behind a bot commit is the
    shape the synthesis must not cover — it would put a `fix(deps):` claim on a
    change nobody classified.
    """
    v = call(
        messages=["build(deps): bump sha2 (#24)", "an unclassified human commit"],
        bots=[True, False],
        files=["Cargo.lock"],
    )
    assert v.rc == 1


def test_a_real_changelog_is_never_overwritten_by_synthesis():
    """Synthesis fires only where entries would OTHERWISE be empty."""
    v = call(
        messages=[message("- feat: a new thing")],
        bots=[True],
        files=["Cargo.toml"],
    )
    assert v.rc == 0
    assert v.nxt == "0.2.18", "pre-1.0: a minor-classified entry bumps patch"
    assert not any("fix(deps)" in e for e in v.entries)


# ---------------------------------------------------------------------------
# The remaining refusals, and the arithmetic that must keep working.
# ---------------------------------------------------------------------------


def test_an_ambiguous_wrap_reddens():
    """Refusing to guess was already right; staying green about it was not.

    The two readings of a wrapped message imply different releases here, and
    nobody can withdraw a tag. Across 288 real wrapped sections the readings
    disagreed about the bump zero times, so this reddens nothing that exists —
    it makes the refusal visible on the day one does.
    """
    long = "x" * 71
    v = call(messages=[f"## Changelog\n\n- fix: a thing\n{long}\n- feat!: absorbed\n"])
    assert v.rc == 1
    assert v.nxt == ""
    assert "ambiguous" in "\n".join(v.lines).lower()


def test_a_long_squash_subject_does_not_defeat_wrap_reassembly():
    """LEDGER 941. `%B` is the squash SUBJECT plus the body, and GitHub hard-wraps
    the pull request BODY at `pr_body.WRAP` columns on its way into history but
    does NOT wrap the subject — the pull request title plus ` (#NNN)`.
    `pr_body.looks_wrapped` judges a message AS A WHOLE, so reading the subject
    as part of it means one over-long title (measured against `origin/main`,
    2026-10-02: 23 of the last 40 subjects in `yadgarhq/actions` itself are over
    `pr_body.WRAP`, the widest 157) disables
    continuation reassembly for the ENTIRE message — truncating every wrapped
    Changelog bullet at the annotated tag this derives, which never moves once
    published. `read` must judge wrappedness over the commit's BODY alone.
    """
    subject = (
        "fix: a title on its own long enough to blow the seventy two column "
        "wrap (#941)"
    )
    assert len(subject) > pr_body.WRAP
    assert len(subject.split()) > 1
    bullet = "- fix: " + "x" * 55
    tail = "y" * 20
    assert len(bullet) + 1 + len(tail) > pr_body.WRAP  # a real greedy-wrap break
    full = f"{subject}\n\n## Changelog\n\n{bullet}\n{tail}\n"
    v = call(messages=[full])
    assert v.rc == 0, "\n".join(v.lines)
    assert any(tail in e for e in v.entries), v.entries


@pytest.mark.parametrize(
    "last,changelog,expected",
    [
        ("v0.2.17", "- fix: a thing", "0.2.18"),
        ("v0.2.17", "- feat: a thing", "0.2.18"),
        ("v0.2.17", "- feat!: a thing", "0.3.0"),
        ("v1.22.0", "- fix: a thing", "1.22.1"),
        ("v1.22.0", "- feat: a thing", "1.23.0"),
        ("v1.22.0", "- feat!: a thing", "2.0.0"),
    ],
)
def test_the_ladder_is_unchanged(last, changelog, expected):
    """Pre-1.0 shifts the WHOLE ladder down a step, and this change must not move it."""
    v = call(last=last, tags=(last,), messages=[message(changelog)])
    assert v.rc == 0
    assert v.nxt == expected


# ---------------------------------------------------------------------------
# A REAL REPOSITORY. `derive` agreeing with itself is not evidence git agrees.
# ---------------------------------------------------------------------------


def _git_env():
    """The environment a fixture repository is built in, with the caller's out.

    HERMETIC BECAUSE IT HAD TO BE, and the failure is worth recording. This file
    is run by the `pytest-scripts` pre-commit hook DURING a `git commit`, and
    `git commit` exports `GIT_DIR` and `GIT_INDEX_FILE` to everything it spawns.
    A nested `git` in a temporary directory then obeys the OUTER repository
    instead of its own: the four real-repository tests below died on
    `git commit ... -m root` returning 1, and the fixture's commits were being
    written into the repository being committed to.

    `pre-commit run --all-files` exports neither, so the suite was green in CI
    and on demand, and red only on the one path that matters.

    `test_service_immutable.py` reached the same conclusion first and carries the
    same helper; this is that fix, applied to the file that was missed.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(cwd, *args):
    subprocess.run(
        # `core.hooksPath` is neutralised for the reason the helper above is
        # hermetic: a developer with pre-commit installed through
        # `init.templateDir` gets its hook copied into every `git init`, and the
        # fixture's first commit then fails with "No .pre-commit-config.yaml
        # file was found".
        ["git", "-c", "core.hooksPath=/dev/null",
         "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd, check=True, capture_output=True, text=True, env=_git_env(),
    )


def build(tmp_path, commits, tag=None):
    """A git repository whose history is `(message, author, file)` triples."""
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "root")
    if tag:
        git(tmp_path, "tag", "-a", tag, "-m", tag)
    for text, author, name in commits:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{text}\n", encoding="utf-8")
        git(tmp_path, "add", "--", name)
        git(tmp_path, "commit", "-q", f"--author={author}", "-m", text)
    return tmp_path


def run(tmp_path):
    """The script as the workflow runs it: a subprocess, reading its exit code."""
    # `_git_env` rather than the ambient environment: the script under test runs
    # git itself, so an inherited `GIT_DIR` would point it at the outer
    # repository just as it does the fixture builder above.
    env = _git_env()
    env.update(
        GITHUB_OUTPUT=str(tmp_path / "out.txt"),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary.md"),
        RUNNER_TEMP=str(tmp_path),
        GATE_DIR=str(ROOT / "scripts"),
    )
    (tmp_path / "out.txt").touch()
    (tmp_path / "summary.md").touch()
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=tmp_path, env=env,
        capture_output=True, text=True,
    )
    return done, (tmp_path / "out.txt").read_text(encoding="utf-8")


def test_the_fixture_harness_ignores_the_ambient_git_repository(tmp_path, monkeypatch):
    """The harness runs inside a `git commit`, and must not inherit its repository.

    Every test below this one builds a repository and reads it back. If the
    ambient `GIT_DIR` wins, all of them address a DIFFERENT repository, and the
    damage is not confined to a red suite: `build`'s commits land in whichever
    repository the hook was invoked from. This pins the isolation rather than
    the symptom — the ambient repository's history is read before and after, and
    must not have moved.
    """
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-q", "-b", "main")
    git(outer, "commit", "-q", "--allow-empty", "-m", "outer")

    def outer_commits():
        done = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"], cwd=outer,
            check=True, capture_output=True, text=True, env=_git_env(),
        )
        return done.stdout.strip()

    before = outer_commits()
    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(outer / ".git" / "index"))

    fixture = tmp_path / "fixture"
    fixture.mkdir()
    build(fixture, [(message(), HUMAN, "src/main.rs")], tag="v0.2.17")
    done, out = run(fixture)

    assert done.returncode == 0, done.stderr
    assert "next=0.2.18" in out
    assert outer_commits() == before


def dependabot_confirmed(monkeypatch, seen=None):
    """The commits API's answer for a squash-merged dependabot PR, for any sha.

    Shape read off `GET /repos/yadgarhq/yadgar/commits/f1a149e` on 2026-10-28:
    verified, author id 49699333 (`Bot`), committer `web-flow` (19864447).
    """
    def fetch(repo, sha, token):
        if seen is not None:
            seen.append((repo, sha, token))
        return {
            "sha": sha,
            "commit": {"verification": {"verified": True}},
            "author": {"id": 49699333, "type": "Bot"},
            "committer": {"id": 19864447, "type": "User"},
        }

    monkeypatch.setattr(pr_body, "fetch_commit", fetch)


def run_in_process(tmp_path, monkeypatch):
    """`main()` against the fixture, in-process so the commits API can be stubbed.

    A subprocess cannot take a stub without an injection point that any caller
    of the real script could also use, and in a security gate that is a bypass.
    """
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)
    (tmp_path / "out.txt").touch()
    (tmp_path / "summary.md").touch()
    for name, value in dict(GITHUB_OUTPUT=str(tmp_path / "out.txt"),
                            GITHUB_STEP_SUMMARY=str(tmp_path / "summary.md"),
                            RUNNER_TEMP=str(tmp_path),
                            GITHUB_REPOSITORY="yadgarhq/lifecycle",
                            GH_TOKEN="t").items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    rc = next_version.main()
    return rc, (tmp_path / "out.txt").read_text(encoding="utf-8")


def test_a_bot_name_string_is_not_a_confirmed_bot():
    """`derive` takes booleans. A leftover author string must not read as True."""
    v = call(messages=["build(deps): bump sha2 (#24)"], bots=[BOT], files=["Cargo.lock"])
    assert (v.rc, v.nxt) == (1, "")


def test_state_asks_the_api_about_each_bot_claim_by_its_own_sha(tmp_path, monkeypatch):
    build(tmp_path, [(message(), HUMAN, "src/main.rs"),
                     ("build(deps): bump sha2 (#24)", BOT, "Cargo.lock")], tag="v0.2.17")
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    seen = []
    dependabot_confirmed(monkeypatch, seen)
    last, _, messages, bots, _ = next_version.state("yadgarhq/lifecycle", "t")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True,
                          capture_output=True, text=True, env=_git_env()).stdout.strip()
    assert last == "v0.2.17"
    # Newest first, as `git log` lists them; only the bot claim is looked up.
    assert bots == [True, False]
    assert messages[0].startswith("build(deps)")
    assert seen == [("yadgarhq/lifecycle", head, "t")]


def test_state_reads_an_unconfirmed_bot_claim_as_a_person(tmp_path, monkeypatch):
    build(tmp_path, [("build(deps): bump sha2 (#24)", BOT, "Cargo.lock")], tag="v0.2.17")
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pr_body, "fetch_commit", lambda repo, sha, token: None)
    _, _, _, bots, _ = next_version.state("yadgarhq/lifecycle", "t")
    assert bots == [False]


def test_a_real_bot_only_cargo_merge_tags_end_to_end(tmp_path, monkeypatch):
    """`lifecycle`'s stranded commit, replayed against real git."""
    build(tmp_path, [("build(deps): bump sha2 (#24)", BOT, "Cargo.lock")], tag="v0.2.17")
    dependabot_confirmed(monkeypatch)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0.2.18" in out

    # THE TAG MESSAGE IS THE ONE ARTIFACT THAT CANNOT BE CORRECTED LATER. The
    # `release-tags` ruleset blocks `update` and `deletion` on `refs/tags/v*`
    # with no bypass actors, so a message naming an empty baseline — which is
    # what reading git a second time after the range was consumed would
    # produce — is permanent. Asserting the file merely EXISTS would not catch
    # that, so its contents are read.
    written = (tmp_path / "tag_message.txt").read_text(encoding="utf-8")
    assert written.startswith("v0.2.18\n")
    assert "since v0.2.17." in written
    assert "fix(deps)" in written


def test_a_real_bot_merge_the_api_cannot_confirm_fails_closed(tmp_path):
    """The same commit as the script runs it, with no token: the claim cannot be
    checked, the range is a person's, and a person's range with no Changelog is
    a red run and no tag. Never a synthesised release on a name alone."""
    build(tmp_path, [("build(deps): bump sha2 (#24)", BOT, "Cargo.lock")], tag="v0.2.17")
    done, out = run(tmp_path)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "next=0.2.18" not in out
    assert not (tmp_path / "tag_message.txt").exists()


def test_a_real_non_semver_baseline_exits_nonzero(tmp_path):
    """`yadgar`'s shape, and the exit code is what the job conclusion reads."""
    build(tmp_path, [(message(), HUMAN, "src/main.rs")], tag="v0.1.0a7")
    done, out = run(tmp_path)
    assert done.returncode == 1
    assert "next=\n" in out or out.strip().endswith("next=")
    assert "::error::" in done.stdout + done.stderr


def test_a_real_repository_with_no_tags_stays_green(tmp_path):
    """Nothing to count from, and five repositories depend on this staying quiet."""
    build(tmp_path, [(message(), HUMAN, "README.md")])
    done, out = run(tmp_path)
    assert done.returncode == 0, done.stderr
    assert "next=" in out
    assert "next=0" not in out


def test_a_real_tagged_head_stays_green(tmp_path):
    """The idempotent re-run, proved against git's own empty range."""
    build(tmp_path, [(message(), HUMAN, "src/main.rs")], tag="v0.2.17")
    git(tmp_path, "tag", "-a", "v0.2.18", "-m", "v0.2.18")
    done, out = run(tmp_path)
    assert done.returncode == 0, done.stderr
    assert "next=" in out
    assert "next=0.2.19" not in out


# ---------------------------------------------------------------------------
# THE WORKFLOW. A tested script the workflow does not call runs nowhere.
# ---------------------------------------------------------------------------


def steps():
    loaded = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))
    return {s.get("id") or s.get("name"): s for s in loaded["jobs"]["version"]["steps"]}


def test_the_derivation_is_the_checked_in_script():
    """No heredoc. `hooks/run_block_size.py` asks for exactly this, and a
    refusal that only exists in a heredoc is a refusal no test can reach."""
    run_block = steps()["v"]["run"]
    assert "next_version.py" in run_block
    assert "<<'PY'" not in run_block


def test_the_derivation_step_runs_under_errexit():
    """What carries the script's exit code to the job conclusion."""
    assert "set -euo pipefail" in steps()["v"]["run"]


def cred(client_id, app_key, nxt):
    """The `cred` step's SHIPPED shell, executed rather than read."""
    step = steps()["cred"]
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        capture_output=True, text=True,
        env={
            # The ambient PATH rather than a fixed one: `bash` is not under
            # /usr/bin on every machine a contributor runs this on, and the block
            # under test uses only shell builtins anyway.
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "CLIENT_ID": client_id, "APP_KEY": app_key,
            "NEXT": nxt, "GITHUB_OUTPUT": "/dev/null", "GITHUB_STEP_SUMMARY": "/dev/null",
        },
    )


def test_a_derived_version_with_no_release_app_reddens():
    """Ledger 580 flagged this as a silent success that is merely unreachable.

    Both organisation secrets are `visibility=all` today and all 19 callers pass
    them, so this cannot fire — which is the argument FOR reddening it rather
    than against. A version was derived and then dropped is not a success.
    """
    assert cred("", "", "0.2.18").returncode == 1


def test_an_id_without_a_key_reddens():
    """Both or neither. Half a credential fails inside the minting action later."""
    assert cred("Iv1.abc", "", "0.2.18").returncode == 1
    assert cred("", "-----BEGIN-----", "0.2.18").returncode == 1


def test_no_derived_version_keeps_the_release_app_check_quiet():
    """The documented off-switch, preserved rather than contradicted.

    `ci-pr.yaml` says this step is "how this ships into every repository before
    the App behind it exists". Reddening it unconditionally would also redden the
    five repositories that carry no tags and derive no version on every merge, so
    the refusal is gated on a version having been derived.
    """
    assert cred("", "", "").returncode == 0


def test_a_configured_release_app_passes():
    assert cred("Iv1.abc", "-----BEGIN-----", "0.2.18").returncode == 0


def test_the_release_app_check_reads_the_derived_version():
    """Through the environment, so the refusal is reachable by this test at all.

    A step-level `if:` would make the reddening unexercisable — the test could
    assert the condition's TEXT and never run the branch.
    """
    assert steps()["cred"]["env"]["NEXT"] == "${{ steps.v.outputs.next }}"


def test_head_already_released_stays_a_green_skip_in_the_workflow():
    """Legitimately idempotent, and the one no-tag branch left deliberately quiet."""
    block = steps()["g"]["run"]
    assert "exit 1" not in block
    assert "::error::" not in block


def test_a_commented_template_example_does_not_move_the_release():
    """Ledger 1518: chart v0.24.0 was a spurious minor from a commented `feat!`."""
    body = (
        "<!--\n  e.g.\n  - feat!: an example\n-->\n"
        "- fix: the real change"
    )
    verdict = call(last="v1.2.3", tags=("v1.2.3",), messages=[message(body)])
    assert verdict.nxt == "1.2.4"
    assert verdict.entries == ["- fix: the real change"]


# ---------------------------------------------------------------------------
# THE FIRST TAG (yaadgaar 1105). A repository with no `v*` tag at all used to
# wait for a person to cut `v0.1.0`, and the `release-tags` ruleset lets only
# the release App create `refs/tags/v*`, so that person's push was refused.
# An opted-in repository now gets `v0.1.0` from the App on a merge that
# carries a Changelog; every other untagged repository stays exactly as quiet.
# ---------------------------------------------------------------------------


def test_an_opted_in_repository_with_no_tag_cuts_v0_1_0():
    v = next_version.derive("", [], [message("- feat: the first thing")], [False], [],
                            first_release=True)
    assert (v.rc, v.nxt) == (0, "0.1.0")
    assert "first release" in "\n".join(v.lines).lower()


def test_the_first_version_does_not_depend_on_the_bump():
    """`v0.1.0` whatever the entries imply: there is nothing to bump FROM."""
    for changelog in ("- fix: a", "- feat: a", "- feat!: a"):
        v = next_version.derive("", [], [message(changelog)], [False], [], first_release=True)
        assert v.nxt == "0.1.0", changelog


def test_an_opted_in_repository_with_no_changelog_waits_green():
    """A bot merge that carries no Changelog cuts nothing, and says so."""
    v = next_version.derive("", [], ["build(deps): bump sha2 (#24)"], [True], [],
                            first_release=True)
    assert (v.rc, v.nxt) == (0, "")


def test_tags_that_exist_but_are_unreachable_never_bootstrap():
    """`v0.1.0` may already exist off this branch: never mint over that."""
    v = next_version.derive("", ["v0.1.0"], [message()], [False], [], first_release=True)
    assert v.nxt == ""


def test_a_repository_that_did_not_opt_in_is_unchanged():
    v = next_version.derive("", [], [message("- feat: x")], [False], [])
    assert (v.rc, v.nxt) == (0, "")
    assert "no baseline" in "\n".join(v.lines).lower()


def test_only_the_service_and_rust_lib_class_topics_opt_in():
    assert next_version.opted_in(["yadgar-deployable", "yadgar-class-service"])
    assert next_version.opted_in(["yadgar-class-rust-lib"])
    assert not next_version.opted_in(["yadgar-class-base", "estate-class-infra"])
    assert not next_version.opted_in([])
    assert not next_version.opted_in(None)


def topics(monkeypatch, names, seen=None):
    def fetch(repo, token):
        if seen is not None:
            seen.append((repo, token))
        return names
    monkeypatch.setattr(next_version, "fetch_topics", fetch)


def test_a_real_opted_in_repository_tags_v0_1_0_end_to_end(tmp_path, monkeypatch):
    build(tmp_path, [(message("- feat: the first thing"), HUMAN, "src/main.rs")])
    seen = []
    topics(monkeypatch, ["yadgar-class-service"], seen)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0.1.0" in out
    assert seen == [("yadgarhq/lifecycle", "t")]
    # PERMANENT under the ruleset, so its contents are read, not its existence.
    written = (tmp_path / "tag_message.txt").read_text(encoding="utf-8")
    assert written.startswith("v0.1.0\n")
    assert "first release" in written
    assert "since ." not in written
    assert "feat: the first thing" in written


def test_an_untagged_rust_lib_repository_tags_v0_1_0_end_to_end(tmp_path, monkeypatch):
    build(tmp_path, [(message("- feat: the first thing"), HUMAN, "src/lib.rs")])
    topics(monkeypatch, ["yadgar-class-rust-lib"])
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0.1.0" in out
    written = (tmp_path / "tag_message.txt").read_text(encoding="utf-8")
    assert written.startswith("v0.1.0\n")


def test_an_untagged_repository_with_neither_topic_gets_no_tag(tmp_path, monkeypatch):
    build(tmp_path, [(message("- feat: the first thing"), HUMAN, "src/lib.rs")])
    topics(monkeypatch, ["yadgar-deployable", "yadgar-class-base"])
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0" not in out
    assert not (tmp_path / "tag_message.txt").exists()


def test_a_tagged_rust_lib_repository_is_unaffected(tmp_path, monkeypatch):
    build(tmp_path, [(message(), HUMAN, "src/lib.rs")], tag="v0.2.17")

    def boom(repo, token):
        raise AssertionError("a tagged repository asked for its topics")

    monkeypatch.setattr(next_version, "fetch_topics", boom)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0.2.18" in out


def test_a_real_repository_whose_topics_cannot_be_read_stays_untagged(tmp_path, monkeypatch, capsys):
    build(tmp_path, [(message("- feat: x"), HUMAN, "src/main.rs")])
    topics(monkeypatch, None)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0" not in out
    assert "::warning::" in capsys.readouterr().out
    assert not (tmp_path / "tag_message.txt").exists()


def test_a_tagged_repository_never_asks_for_its_topics(tmp_path, monkeypatch):
    build(tmp_path, [(message(), HUMAN, "src/main.rs")], tag="v0.2.17")

    def boom(repo, token):
        raise AssertionError("a tagged repository asked for its topics")

    monkeypatch.setattr(next_version, "fetch_topics", boom)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 0
    assert "next=0.2.18" in out


def test_a_tag_listing_that_fails_never_reads_as_zero_tags(tmp_path, monkeypatch):
    """`sh` drops the exit code. A failed listing read as "no tags" would cut
    `v0.1.0` in a repository that already has releases."""
    build(tmp_path, [(message("- feat: x"), HUMAN, "src/main.rs")], tag="v0.2.17")
    topics(monkeypatch, ["yadgar-class-service"])
    real = next_version.subprocess.run

    def failing(args, **kw):
        if list(args[:3]) == ["git", "tag", "--list"]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: broken")
        if list(args[:2]) == ["git", "describe"]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: broken")
        return real(args, **kw)

    monkeypatch.setattr(next_version.subprocess, "run", failing)
    rc, out = run_in_process(tmp_path, monkeypatch)
    assert rc == 1
    assert "next=0.1.0" not in out
    assert not (tmp_path / "tag_message.txt").exists()


def test_the_derivation_step_carries_the_token_the_topic_read_needs():
    assert steps()["v"]["env"]["GH_TOKEN"] == "${{ github.token }}"


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.payload


def test_fetch_topics_sends_the_token_unredirected_to_the_topics_url(monkeypatch):
    seen = []

    def urlopen(req, timeout):
        seen.append(req)
        return _Response(b'{"names": ["yadgar-class-service"]}')

    monkeypatch.setattr(next_version.urllib.request, "urlopen", urlopen)
    assert next_version.fetch_topics("yadgarhq/tag-db", "t") == ["yadgar-class-service"]
    (req,) = seen
    assert req.full_url == "https://api.github.com/repos/yadgarhq/tag-db/topics"
    # Never copied onto a redirect hop.
    assert req.unredirected_hdrs.get("Authorization") == "Bearer t"
    assert "Authorization" not in req.headers


@pytest.mark.parametrize("repo,token", [
    ("yadgarhq/tag-db", ""), ("", "t"), ("evil.com/x/../y", "t"), ("a/b?x=1", "t"),
])
def test_fetch_topics_refuses_to_build_a_url_it_cannot_trust(monkeypatch, repo, token):
    def urlopen(req, timeout):
        raise AssertionError("asked the API")

    monkeypatch.setattr(next_version.urllib.request, "urlopen", urlopen)
    assert next_version.fetch_topics(repo, token) is None


@pytest.mark.parametrize("payload", [
    b"not json", b"[]", b'{"names": "yadgar-class-service"}', b'{"names": [1]}', b"{}",
])
def test_fetch_topics_reads_any_odd_answer_as_none(monkeypatch, payload):
    monkeypatch.setattr(next_version.urllib.request, "urlopen",
                        lambda req, timeout: _Response(payload))
    assert next_version.fetch_topics("yadgarhq/tag-db", "t") is None


def test_fetch_topics_reads_a_network_error_as_none(monkeypatch):
    def urlopen(req, timeout):
        raise OSError("down")

    monkeypatch.setattr(next_version.urllib.request, "urlopen", urlopen)
    assert next_version.fetch_topics("yadgarhq/tag-db", "t") is None
