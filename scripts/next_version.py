#!/usr/bin/env python3
"""The release a merge implies, and a LOUD refusal where it implies none.

WHY THIS IS A FILE. It was a `python3 - <<'PY'` heredoc in `ci-pr.yaml`'s
`version` job, and `hooks/run_block_size.py` already says what that costs: "a
heredoc is undiffable, untestable and invisible to every linter". That mattered
here more than anywhere else in the repository.

COUNTED AT THE JOB, AND THE BASIS IS STATED BECAUSE IT DECIDES THE NUMBER. Eight
outcomes of the `version` job end in no tag: the four branches of this file — no
baseline, a non-semver baseline, no parseable entries, an ambiguous wrap — plus
the Changelog gate, a HEAD that already carries a tag, an unconfigured release
App, and the lost side of a two-merge tag race. SEVEN OF THE EIGHT left the job
GREEN; only the gate reddened. A gate reporting success while doing nothing is
this organisation's most-repeated defect class (ADR-0689, ADR-0691, ledgers 701,
715, 720).

FOUR OF THE EIGHT NOW FAIL — the non-semver baseline, no parseable entries, the
ambiguous wrap, and a version derived that cannot be tagged. Counting the leaves
of this file instead gives a different number for the same change, so this file
counts job-level outcomes throughout. A refusal nobody can test is a refusal
nobody should trust.

THE PREDICATE THAT DECIDES GREEN FROM RED, and it needs no per-repository
configuration (the first-release opt-in below is a separate question, and it
never reddens anything): a repository that already carries at least one `v*` tag has OPTED
INTO the release model, so a no-tag outcome there is a FAILURE. A repository with
no baseline at all is not on the model, and silence is the correct answer. Four
repositories — `argocd`, `deploy`, `docs`, `estate` — carry zero tags
deliberately, and two of them are GitOps manifest repositories Argo syncs from
`main`, where a release tag has never been part of the mechanism. (`config`
is NOT among them — it carries ten, `v0.1.0` through `v0.2.0`, and is on the
release model like any other tagged repository.)

WHAT STAYS GREEN, and neither is an oversight:

  NO BASELINE. Nothing to count from. A repository that did not opt in stays
  quiet. One that did — it carries a `yadgar-class-service` or `yadgar-class-rust-lib` topic — gets
  `v0.1.0` from the release App on the first push to `main` after ANY commit in
  its history carries a Changelog bullet this can read (yaadgaar 1105). The
  range is the whole history, so that push may itself be a bot merge or a
  docs-only one. See `FIRST`.

  AN EMPTY RANGE. HEAD already carries the baseline tag, so the release has
  happened. This is checked BEFORE every refusal below, and the order is
  load-bearing: this step runs ahead of the `is HEAD already released` step, so a
  refusal raised on an empty range would pre-empt that step's green and redden
  every RE-RUN of a main-push run on an already-tagged commit.

  THE LOST SIDE OF A TAG RACE DOES NOT LAND ON THAT ARM, and crediting it there
  would name the wrong guard. Measured in a scratch repository: with merges A then
  B, the run for B tags at B, and the run for A then describes to the PRE-A tag and
  carries ONE commit in its range rather than zero. So it derives a version,
  reaches the `tag it` step, and is absorbed by the pre-existing 422 `Reference
  already exists` arm there — which is the mechanism `ci-pr.yaml` documents as
  benign.

  A BOT MERGE THAT CHANGES NOTHING SHIPPED. See `SHIPS` below.

WHAT REFUSES, each with the measurement that earned it:

  A NON-SEMVER BASELINE. `yadgarhq/yadgar` has cut zero automatic tags EVER,
  because `SEMVER` rejects its `v0.1.0a7` baseline on every merge, permanently,
  green: 14 of its last 15 merges cut nothing, `src/` changes included. The
  refusal NAMES which repair to attempt, because there are two and they are not
  interchangeable — see `refuse_baseline`.

  NO PARSEABLE ENTRIES. Safe to redden only because the synthesis below removes
  the legitimate bot case first.

  AN AMBIGUOUS WRAP. Refusing to guess was already right; staying green about it
  was not. The `::warning::` that used to stand in for a verdict is gone,
  superseded by an exit code rather than dropped.

WHAT THIS CANNOT DO, said here rather than left to be assumed. `version` is not
in the `passed` job's `needs:`, and there is no required check on a push to
`main`, so a refusal here BLOCKS NOTHING. It converts silence into a red run and
a failure notification. That is the whole of the improvement, and overstating it
would be the same mistake as the silence.

THE BASELINE HALF IS ENFORCED BEFORE THE MERGE NOW, by `--pr` mode (`ready`)
in the `release_ready` job, which IS under `passed` (yaadgaar 324, ADR-1076). It
reddens a tagged repository whose baseline this file could not count from, and
it gives a notice, not a red, where a repository carries no tag at all.

Tests: `python3 -m pytest scripts/tests/ -q`.
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import namedtuple

from pr_body import BULLET, REPOSITORY, body_lines, bump_for, commit_entries, is_bot

# A BASELINE THIS REFUSES TO COUNT FROM, rather than one it mangles. `int("0a6")`
# raised, which merely reddened a report once and would now stand between a merge
# and its release. Anything that is not a plain `vMAJOR.MINOR.PATCH` yields no
# version at all.
SEMVER = re.compile(r"^v([0-9]+)\.([0-9]+)\.([0-9]+)$")

# WHAT SHIPS, and the set is the whole of Change 1's narrowness. A bot cannot be
# taught the template, so the Changelog gate exempts it — correct, or every
# Dependabot pull request would be blocked — and the derivation then found no
# entries and cut nothing. The question this set answers is not "was a dependency
# updated" but "does the bot's diff change WHAT SHIPS": `Cargo.toml` and
# `Cargo.lock` do, and a `Containerfile` does because the base image is part of
# the artifact. A bumped action SHA under `.github/workflows/` does NOT, and the
# reason is DELIVERY rather than significance. A workflow reaches whoever runs it
# through the BRANCH they pin, and every consumer pins `@main`, so a tag
# carries nothing for it. Saying instead that such a bump "changes how the
# repository is built, not what it produces" is backwards in THIS repository,
# where `ci-pr.yaml` is the product. Synthesising a
# release for one would be a guess against this job's own rule that writing no
# tag is always the cheaper mistake. Matched on the BASENAME, because `actions`'
# own two bot merges touch `containers/rust-build/Containerfile` and nothing else.
SHIPS = frozenset({"Cargo.toml", "Cargo.lock", "Containerfile", "Dockerfile"})

# ONE ENTRY, NOT ONE PER COMMIT. A grouped bump is a single dependency change
# however many crates moved, and the count reaches the annotated tag's permanent
# message. `fix` rather than `build`, deliberately: both classify as patch, and
# `fix` is what the bullet MEANS to a reader of the release.
SYNTHETIC = (
    "- fix(deps): bot-authored dependency updates, which carry no Changelog "
    "of their own"
)

# THE FIRST TAG (yaadgaar 1105). The `release-tags` ruleset lets only the
# release App create `refs/tags/v*`, so "the first tag is cut by hand" became
# "the first tag is refused": a person's push of `v0.1.0` fails GH013. A
# repository with NO `v*` tag at all gets `FIRST` from the App instead — but
# only when it carries a topic in `OPT_IN`. The topic, not a file, decides: a topic is set
# by an administrator of the repository, while a file would be written by the
# very pull request under review. Measured 2026-12-23 across the organisation:
# of the repositories with no `v*` tag (`argocd`, `argocd-verify`, `docs`,
# `estate`, `.github`, `tag`, `tag-db`, the empty `backup-tools`), only `tag`
# and `tag-db` carry it, so nothing else starts releasing. The rust-lib class
# joined on 2026-12-26 (yaadgaar 1185): `store` and `telemetry` got their first
# tags by hand before the ruleset closed that path, and a new rust-lib crate
# (`sweep`) has no other way to a first tag. Checked then: `sweep` was the only
# untagged repository carrying `yadgar-class-rust-lib`.
OPT_IN = ("yadgar-class-service", "yadgar-class-rust-lib")
# The topics as a reader sees them in a notice.
OPT_IN_TEXT = " or ".join(f"`{t}`" for t in OPT_IN)
FIRST = "0.1.0"

Verdict = namedtuple("Verdict", "rc nxt note entries lines")


class TagsUnreadable(Exception):
    """`git tag --list` failed, so "no tags" cannot be told from "unread"."""


def opted_in(topics):
    """Whether a repository's topics opt it into a first release."""
    return isinstance(topics, list) and any(t in topics for t in OPT_IN)


def event_topics(path):
    """The repository's topics out of the webhook payload at `path`, or None.

    PR mode holds no token, so it cannot ask the topics API (yaadgaar 1118). The
    `pull_request` payload the runner already wrote carries `repository.topics`,
    set by an administrator of the repository and not by the pull request under
    review. None is "unknown" on ANY failure, never "no topics": the caller then
    states the rule rather than a verdict, and nothing here can redden a run.
    """
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            names = json.load(fh)["repository"]["topics"]
    except Exception:  # unreadable, not JSON, or not the shape: unknown
        return None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return None
    return names


# WHAT A PERSON CAN DO ABOUT A TAG. The `release-tags` ruleset lets only the
# release App create `refs/tags/v*`, so a tag pushed by a person is refused
# (GH013). Every refusal that used to say "cut the tag by hand" names this.
TAG_BY_ADMIN = (
    "The `release-tags` ruleset lets only the release App create `v*` tags, so a",
    "person's push is refused (GH013): an administrator of the repository has to",
    "cut the intended tag, with a bypass on that ruleset.",
)


def fetch_topics(repo, token):
    """`GET /repos/{repo}/topics` as a list of names, or None on ANY failure.

    None never opts in, so every error here fails closed to the old, quiet
    behaviour. The job token's implicit `metadata: read` is enough. The
    repository goes into a URL that carries the token, so it may not steer it.
    """
    if not (token and REPOSITORY.match(repo or "")):
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/topics",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "yadgarhq-actions/next_version",
        },
    )
    # Unredirected, so urllib never copies the token onto a redirect hop.
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            names = json.loads(resp.read().decode("utf-8")).get("names")
    except Exception:  # every failure gives the same answer: not opted in
        return None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return None
    return names


def sh(*args):
    return subprocess.run(args, capture_output=True, text=True).stdout.strip()


def read(messages):
    """Both readings of every Changelog bullet in a range, and their text.

    IT ABSORBS MORE FREELY THAN THE GATE DOES, said here rather than left to be
    found. `changelog_entries` absorbs only inside an OPEN entry and only within
    the `## Changelog` section; this has neither notion, because the derivation
    never had one — it reads every line of every commit. So a bullet list under
    `## Why` written with no blank line above it can drop from the lenient count
    too. The direction is safe: a disagreement writes no tag, and across 160 real
    tag windows in eighteen repositories the two readings never disagreed once.

    BOTH READINGS OVER THE WHOLE RANGE, and the range is why the HEAD gate is not
    enough on its own. That gate reads HEAD only, so it refuses an ambiguous
    message on the push that lands it — and the NEXT push, with a clean HEAD,
    still has the ambiguous commit sitting in `last..HEAD`.
    """
    entries, matches, lenient = [], [], []
    for message in messages:
        found, strict, loose = commit_entries(body_lines(message))
        entries += found
        matches += strict
        lenient += loose
    return entries, matches, lenient


def ships(files):
    """Whether the diff touches something that is part of what is released."""
    return any(os.path.basename(name) in SHIPS for name in files)


def bot_only(bots):
    """Whether EVERY commit in the range is a confirmed bot commit.

    `bots` holds one verdict per commit from `pr_body.is_bot`, which asks the
    commits API (yaadgaar 456). Only the boolean `True` counts, so an author
    STRING passed here by mistake reads as a person, never as a bot.

    `all(... for a in [])` is True, so the emptiness is tested explicitly. A
    vacuous truth here would let an empty range satisfy the synthesis condition
    and cut a second tag on a commit that already carries one.
    """
    return bool(bots) and all(bot is True for bot in bots)


def refuse_baseline(last, tags):
    """The non-semver refusal, and it names WHICH of two repairs to attempt.

    TWO SHAPES, TWO DIFFERENT ACTIONS. `yadgarhq/yadgar` carries seven tags and
    every one is an alpha, so nothing plain exists to count from and the repair is
    to MINT the first plain tag by hand. `yadgarhq/actions` carries fifty plain
    tags plus a bare `v1`, so a refusal there means a STRAY tag has come nearer to
    HEAD than the plain ones, and the repair is to move or delete it. A refusal
    that cannot tell them apart sends the operator down the wrong path.

    WHY NOT JUST FILTER THE `describe` GLOB. Because `--match 'v[0-9]*.[0-9]*.
    [0-9]*'` MATCHES `v0.1.0a7` — the trailing `*` eats the `a7` — so it is a
    no-op for the one repository it would supposedly help. And where it did work
    it would return an empty baseline, take the no-baseline branch, and report
    GREEN: precision that hides the defect it appears to fix.

    WHY `actions` IS SAFE TODAY AND ONLY BY ACCIDENT. `v1` points 53 commits
    behind `main`, so `describe` returns `v1.22.0` at distance 0. Measured:
    `git describe --tags --abbrev=0` breaks a DISTANCE TIE in favour of the newer
    ANNOTATED tag — a fresh annotated tag at `main` beat `v1.22.0`, while a
    lightweight one lost to it — and `v1` is an annotated tag object. Moving it to
    a release commit would red the repository that publishes this workflow.
    """
    return [
        f"`{last}` is the nearest `v*` tag to HEAD and it is not a plain",
        "`vMAJOR.MINOR.PATCH` tag, so there is no baseline this can count from",
        "and nothing was tagged.",
        "",
    ] + repair(last, tags)


def repair(last, tags):
    """Which of the two repairs `refuse_baseline` names, without its preamble.

    Shared with `ready`, which says the same thing BEFORE a merge, where
    "nothing was tagged" would be false.
    """
    plain = [tag for tag in tags if SEMVER.match(tag)]
    lines = []
    if plain:
        newest = max(plain, key=lambda t: tuple(int(g) for g in SEMVER.match(t).groups()))
        lines += [
            f"This repository DOES carry plain tags — the newest is `{newest}` —",
            f"so `{last}` is a **stray**: move it or delete it rather than cutting",
            "a new one. A stray tag nearer to HEAD than the plain ones wins",
            "`git describe`, which is what silenced this repository's releases.",
        ]
    else:
        lines += [
            "There is **no plain** `vMAJOR.MINOR.PATCH` tag in this repository at",
            "all, so there is nothing to move: the first plain tag has to be cut and",
            "every tag after it is derived from the Changelog again.",
        ] + list(TAG_BY_ADMIN)
    return lines


def refuse_entries(last, bots, files):
    """No parseable entries: green where nothing ships, red otherwise.

    WITH A GREEN GATE THIS IMPLIES A BOT. The `gate` step ahead of this reddens a
    human-authored HEAD carrying no readable Changelog, and a conformant HEAD
    always yields at least one bullet — so the only author who reaches here is one
    the template exempts. That makes the red below a FAIL-CLOSED guard rather than
    a condition anybody hits today: it fires if the gate's reader and this one
    ever disagree about what a body contains, instead of shipping nothing quietly.
    """
    if bot_only(bots) and not ships(files):
        return 0, [
            f"No parseable Changelog entries since `{last}`, and every commit in",
            "the range is bot-authored and touches nothing that **ships** — no",
            f"{', '.join(sorted(SHIPS))}. Nothing to release, and that is the",
            "right answer rather than a missing one.",
        ]
    return 1, [
        f"No parseable Changelog entries since `{last}`, so no version could be",
        "derived and **nothing was tagged** — on a repository that carries tags",
        "and has therefore opted into the release model. Check why the message",
        "that landed carries no Changelog.",
    ] + list(TAG_BY_ADMIN)


def compute(last, base, entries, matches):
    """The version itself, and the ladder is unchanged by this file."""
    bump = bump_for(matches)
    major, minor, patch = (int(g) for g in base.groups())

    # PRE-1.0 IS NOT THE SAME RULE, and getting it wrong publishes a "compatible"
    # version that is not. Under 0.x a breaking change bumps MINOR and a feature
    # bumps PATCH.
    if major == 0:
        nxt = f"0.{minor + 1}.0" if bump == "major" else f"0.{minor}.{patch + 1}"
        note = "pre-1.0: a `%s` change bumps %s" % (
            bump, "minor" if bump == "major" else "patch")
    else:
        nxt = {"major": f"{major + 1}.0.0",
               "minor": f"{major}.{minor + 1}.0",
               "patch": f"{major}.{minor}.{patch + 1}"}[bump]
        note = f"{bump} bump"

    lines = [f"`{last}` → **`v{nxt}`**  ({note})", "",
             f"{len(entries)} entries since `{last}`:", ""]
    lines += [f"- {e.lstrip('-* ')}" for e in entries[:25]]
    if len(entries) > 25:
        lines += ["", f"...and {len(entries) - 25} more."]
    return nxt, note, lines


def derive(last, tags, messages, bots, files, first_release=False):
    """The whole branch table, as a verdict a test can read.

    `first_release` is whether the repository carries a topic in `OPT_IN`. It matters only
    where there is no `v*` tag at all, and `main` asks for it only then.

    `bots` is one boolean per message: whether `pr_body.is_bot` confirmed that
    commit as a trusted bot's through the commits API.

    Every path that cannot be CERTAIN yields an empty version and the tagging
    steps skip. There is no default and no best guess — a tag cannot be withdrawn
    or moved, so writing none is always the cheaper mistake.
    """
    entries, matches, lenient = read(messages)

    # THE SYNTHESIS, and all three conditions are required. A merged dependency
    # fix used to reach a release only if some LATER human merge happened to cut a
    # tag covering its range, which is indistinguishable from working until the
    # day nothing follows. Two are sitting un-released right now.
    if not entries and bot_only(bots) and ships(files):
        entries.append(SYNTHETIC)
        # THE STRINGS AND THE MATCH OBJECTS GO TO DIFFERENT LISTS. `entries`
        # carries text to the tag message; `matches` and `lenient` carry parsed
        # bullets to `bump_for`, which reads `.group`. Both readings get it, so
        # the synthesis can never make a range ambiguous.
        matches.append(BULLET.match(SYNTHETIC))
        lenient.append(BULLET.match(SYNTHETIC))

    out = ["## Next version", ""]
    if not last and not tags and first_release:
        # THE BUMP IS NOT READ, so the ambiguous-wrap refusal below does not
        # apply: there is nothing to bump FROM, and every reading of the
        # entries yields the same `FIRST`. The range is the whole history,
        # which is exactly what the first release contains.
        if not entries:
            return Verdict(0, "", "", entries, out + [
                "No `v*` tag yet, and this repository carries a",
                f"{OPT_IN_TEXT} topic, so its **first release** is `v{FIRST}`.",
                "No Changelog entry this can read has landed yet, so nothing",
                "was tagged; the first push after one lands cuts it."])
        note = "first release"
        lines = [f"No `v*` tag yet, and this repository carries a {OPT_IN_TEXT}",
                 f"topic: **`v{FIRST}`**  (first release)", "",
                 f"{len(entries)} entries in the history:", ""]
        lines += [f"- {e.lstrip('-* ')}" for e in entries[:25]]
        if len(entries) > 25:
            lines += ["", f"...and {len(entries) - 25} more."]
        return Verdict(0, FIRST, note, entries, out + lines)

    if not last:
        return Verdict(0, "", "", entries, out + [
            "No `v*` tag reachable from HEAD, so there is **no baseline** to",
            "compute from, and nothing was tagged. A first release applies only",
            f"to a repository with no `v*` tag at all that carries a {OPT_IN_TEXT}",
            "topic, read through the API."])

    if not messages:
        return Verdict(0, "", "", entries, out + [
            f"HEAD is **already** released as `{last}`, so there is nothing to",
            "cut. A re-run of this job on an already-tagged commit lands here.",
            "The lost side of a two-merge tag race does NOT: its range holds a",
            "commit, so it derives a version and is absorbed by the `tag it`",
            "step's `Reference already exists` arm instead."])

    base = SEMVER.match(last)
    if not base:
        return Verdict(1, "", "", entries, out + refuse_baseline(last, tags))

    if not entries:
        rc, lines = refuse_entries(last, bots, files)
        return Verdict(rc, "", "", entries, out + lines)

    if bump_for(matches) != bump_for(lenient):
        # NO TAG AND NO GUESS. A `- feat!:` the wrap pushed to column 0 is a
        # second entry to one reading and prose to the other, and the two imply
        # different releases. It does not self-heal the way the HEAD gate does —
        # the commit stays in the range — so the way out is a tag an
        # administrator cuts (`TAG_BY_ADMIN`): the ruleset refuses a person.
        return Verdict(1, "", "", entries, out + [
            f"The Changelog since `{last}` is **ambiguous** under GitHub's",
            "72-column wrap, so no version was derived and nothing was tagged.",
            f"Read strictly: {len(matches)} entries implying a",
            f"**{bump_for(matches)}** bump. Read as the wrap explains it:",
            f"{len(lenient)} entries implying a **{bump_for(lenient)}**.",
            ] + list(TAG_BY_ADMIN))

    nxt, note, lines = compute(last, base, entries, matches)
    return Verdict(0, nxt, note, entries, out + lines)


def ready(last, tags, body, topics=None):
    """PR-time release readiness (yaadgaar 324, ADR-1076): a verdict and a level.

    ONLY THE BASELINE DECIDES THE EXIT CODE. ADR-1076 rules it: a repository
    with zero `v*` tags gets a notice, and otherwise a baseline this file could
    not count from is red. The version the body implies is a REPORT. `ci /
    template` already reddens a body that does not parse, and a second reader
    able to redden the same text would be a second gate over it in every
    consumer. So a bot body, an empty body and a body with no Changelog all stay
    green, and the merge-time derivation still decides them.

    THE BODY IS NOT A SQUASH MESSAGE. `body_lines` drops line one, the squash
    subject; a pull request body has none, and its line one is the template's
    opening `<!--`. Dropping it lets the comment's example bullets — one is a
    `feat!:` — through `strip_comments`. So this reads `body.splitlines()`.

    NO `git log` AND NO API. On `pull_request` HEAD is the merge ref, so a
    `last..HEAD` range would hold the branch's own commit messages, which never
    reach `main` under a squash merge. The body is the message that will.

    `topics` is the repository's topic list as the event payload carries it
    (yaadgaar 1118), or None when unknown. It matters only with zero tags, and
    it goes through `opted_in`, the predicate the merge-time `version` job asks.
    """
    out = ["## Release readiness", ""]
    if not tags and isinstance(topics, list):
        if not opted_in(topics):
            return Verdict(0, "", "", [], out + [
                "This repository carries **no** `v*` tag and none of the",
                f"{OPT_IN_TEXT} topics, so it is not on the release model and",
                "this merge will not release."]), "notice"
        entries, _, _ = commit_entries(body.splitlines())
        if not entries:
            return Verdict(0, "", "", [], out + [
                "This repository carries **no** `v*` tag and it carries a",
                f"{OPT_IN_TEXT} topic, so its first release is `v{FIRST}`.",
                "This body carries no Changelog bullet this can read, so the",
                "merge-time `version` job decides: any commit in the history",
                "with a readable bullet lets it cut `v{}`.".format(FIRST)]), "ok"
        return Verdict(0, FIRST, "first release", entries, out + [
            "This repository carries **no** `v*` tag and it carries a",
            f"{OPT_IN_TEXT} topic. As written, this body",
            f"would release **`v{FIRST}`**. The merge-time derivation reads the whole history,",
            "and a first release is `v{}` whatever the bump.".format(FIRST)]), "ok"
    if not tags:
        # TOPICS UNKNOWN (no event payload, or one without them): the notice
        # states the rule rather than the outcome (yaadgaar 1105).
        return Verdict(0, "", "", [], out + [
            "This repository carries **no** `v*` tag. If it carries a",
            f"{OPT_IN_TEXT} topic, the merge-time `version` job cuts `v{FIRST}`",
            "from a merge whose Changelog it can read. Otherwise it is not on",
            "the release model and this merge will not release."]), "notice"
    if not last:
        return Verdict(1, "", "", [], out + [
            f"This repository carries {len(tags)} `v*` tags but none of them is",
            "reachable from HEAD, so there is no baseline to count from and this",
            "merge **will not release**. Check that the release tags sit on this",
            "branch's history."]), "error"
    base = SEMVER.match(last)
    if not base:
        return Verdict(1, "", "", [], out + [
            f"`{last}` is the nearest `v*` tag to HEAD and it is not a plain",
            "`vMAJOR.MINOR.PATCH` tag, so there is no baseline to count from and",
            "this merge **will not release**.",
            ""] + repair(last, tags)), "error"
    entries, matches, _ = commit_entries(body.splitlines())
    if not entries:
        return Verdict(0, "", "", [], out + [
            f"The baseline `{last}` is a plain semver tag. This body carries no",
            "Changelog bullet this can read, so the merge-time derivation decides",
            "whether it releases: a bot merge that ships synthesises a patch, and",
            "`ci / template` reports a body that does not follow the template."]), "ok"
    nxt, note, lines = compute(last, base, entries, matches)
    return Verdict(0, nxt, note, entries, out + [
        f"The baseline `{last}` is a plain semver tag. As written, this body",
        f"would release **`v{nxt}`**. The merge-time derivation reads the whole",
        "range since the baseline, so other merges can raise it.", ""] + lines), "ok"


def pr_main():
    """`--pr`: what `release_ready` runs. Reads tags from the checkout, the body
    from `BODY`, the topics from the event payload, and nothing else."""
    # THE TAG LISTING IS READ WITH ITS EXIT CODE, because `sh` drops it. A git
    # that fails would list nothing, `ready` would read zero tags, and the gate
    # would answer with a green notice: fail-open. `describe` may fail by
    # design (no tag reachable), and an empty baseline beside a non-empty
    # listing is already red, so only the listing needs the check.
    listing = subprocess.run(["git", "tag", "--list", "v*"],
                             capture_output=True, text=True)
    if listing.returncode != 0:
        print("::error::`git tag --list` failed, so the tags cannot be read and "
              f"the baseline cannot be checked: {listing.stderr.strip()}")
        return 1
    last = sh("git", "describe", "--tags", "--abbrev=0", "--match", "v*")
    tags = [t for t in listing.stdout.splitlines() if t.strip()]
    topics = event_topics(os.environ.get("GITHUB_EVENT_PATH"))
    verdict, level = ready(last, tags, os.environ.get("BODY") or "", topics)
    text = "\n".join(verdict.lines)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
        fh.write(text + "\n")
    print(text)
    if level in ("notice", "error"):
        # Plain text: an annotation renders no markdown.
        print(f"::{level}::" + " ".join(verdict.lines[2:]).replace("**", ""))
    return verdict.rc


def state(repo, token):
    """What git says, paired so a message can never be read against another's author.

    Each commit's bot verdict comes from `pr_body.is_bot`, asked with that
    commit's OWN sha (yaadgaar 456): the author name is only a claim, and the
    commits API is the proof. No repository or token reads every commit as a
    person's.
    """
    # THE LISTING IS READ WITH ITS EXIT CODE, as in `pr_main`. It decides the
    # first tag now, so a failed listing read as "no tags" would cut `v0.1.0`
    # in a repository that already has releases.
    listing = subprocess.run(["git", "tag", "--list", "v*"],
                             capture_output=True, text=True)
    if listing.returncode != 0:
        raise TagsUnreadable(listing.stderr.strip())
    last = sh("git", "describe", "--tags", "--abbrev=0", "--match", "v*")
    tags = [t for t in listing.stdout.splitlines() if t.strip()]
    rng = f"{last}..HEAD" if last else "HEAD"
    # ONE CALL RATHER THAN TWO. Splitting the authors out into their own `git log`
    # pairs them by INDEX, and any commit git chose to omit from one list and not
    # the other would silently shift every author by one. The sha rides in the
    # same record for the same reason.
    log = sh("git", "log", rng, "--format=%H%x1f%an <%ae>%x1f%B%x00")
    messages, bots = [], []
    for record in log.split("\0"):
        if not record.strip():
            continue
        sha, _, rest = record.partition("\x1f")
        author, _, message = rest.partition("\x1f")
        bots.append(is_bot(author.strip(), sha.strip(), repo, token))
        messages.append(message)
    files = []
    if last:
        files = [f for f in sh("git", "diff", "--name-only", rng).splitlines() if f.strip()]
    return last, tags, messages, bots, files


def main(argv=None):
    argv = argv or []
    if argv == ["--pr"]:
        return pr_main()
    if argv:
        print(f"::error::next_version.py takes no arguments or `--pr`, not {argv}")
        return 2
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    token = os.environ.get("GH_TOKEN") or ""
    try:
        last, tags, messages, bots, files = state(repo, token)
    except TagsUnreadable as error:
        print("::error::`git tag --list` failed, so the tags cannot be read and "
              f"no version can be derived: {error}")
        return 1
    # ASKED ONLY WHERE IT CAN MATTER: no `v*` tag at all. Every tagged
    # repository makes no extra API call.
    first = False
    if not last and not tags:
        names = fetch_topics(repo, token)
        if names is None:
            print("::warning::the repository's topics could not be read, so a "
                  "first release was not considered and nothing was tagged.")
        first = opted_in(names)
    verdict = derive(last, tags, messages, bots, files, first_release=first)
    text = "\n".join(verdict.lines)

    if verdict.nxt:
        # THE TAG MESSAGE IS WRITTEN HERE because this is the only place that
        # knows what the number was derived FROM, and the ruleset makes an
        # annotated tag's message the permanent record of it. Every entry, not the
        # summary's first 25 — a truncated record of a release cannot be
        # un-truncated later.
        since = f"since {last}" if last else "in the history"
        message = [f"v{verdict.nxt}", "",
                   f"{verdict.note.replace('`', '')}, from {len(verdict.entries)} "
                   f"Changelog entries {since}.", ""]
        message += [f"- {e.lstrip('-* ')}" for e in verdict.entries]
        with open(f"{os.environ['RUNNER_TEMP']}/tag_message.txt", "w") as fh:
            fh.write("\n".join(message) + "\n")

    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        fh.write(f"next={verdict.nxt}\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
        fh.write(text + "\n")
    print(text)
    if verdict.rc:
        # THE ANNOTATION IS THE POINT. Every one of these refusals used to write a
        # step summary on a job whose conclusion was success, and a step summary
        # nobody opens is how a dropped release becomes invisible.
        print("::error::" + " ".join(verdict.lines[2:]))
    return verdict.rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
