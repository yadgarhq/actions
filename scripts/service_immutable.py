#!/usr/bin/env python3
"""A chart change that Argo CD cannot apply to a live Service is refused here.

LEDGER 735, and it has already cost an outage. Ledger 615 changed `iam`'s
Service to `clusterIP: None`. `spec.clusterIP` is IMMUTABLE, and
the modules ApplicationSet (`argocd/applicationsets/modules.yaml`, made inert by
ADR-0786 and deleted under ADR-0848, argocd#66) carried `syncOptions: [CreateNamespace=true]` and nothing else, and its
successor `argocd/applications/yadgar.yaml` carries the same option and nothing
else -- no `Replace`, no `ServerSideApply` -- so the sync failed and
kept failing. The Service had to be deleted by hand before Argo could recreate
it, and roughly ninety seconds of logins failed while it did not exist. Nothing
warned before the merge, so the next such change repeats it.

THE IMMUTABILITY IS CITED, NOT REMEMBERED, and the citation comes out of the
apiserver this estate actually deploys to. `kubectl explain service.spec.clusterIP`
against kind-yadgar, Kubernetes v1.36.1, on 2026-09-06:

    This field may not be changed through updates unless the type field is also
    being changed to ExternalName (which requires this field to be blank) or the
    type field is being changed from ExternalName

`spec.clusterIPs` carries the same sentence, and no chart here renders
`spec.type` at all -- so neither escape clause is reachable from a chart edit,
and EVERY diff on these two fields against a live Service is one the apiserver
refuses. That is a first-party reference read, not a probe: nothing was applied
to the cluster to establish it.

WHY BOTH DIRECTIONS AND A REMOVAL ALL COUNT. The refusal above is what happens
when the chart sets a different value. When the chart DELETES the field instead,
Argo's apply leaves the apiserver holding what it already had, so the live
Service silently keeps its old identity while the chart says otherwise. Failing
loudly and doing nothing are different outcomes with the same consequence: the
chart's intent does not reach the cluster. So any difference in these fields is
reported.

WHAT THIS COMPARES, AND IT IS EXACTLY TWO FIELDS. The class was enumerated
against every chart in the estate on 2026-09-06 rather than assumed, and the
enumeration is what justifies the narrowness:

  * `Service.spec.clusterIP` / `spec.clusterIPs` -- rendered by six charts, and
    the field ledger 615 moved. IN SCOPE.
  * `Service.spec.type` -- rendered by NO chart. A transition it could refuse
    cannot arise from a chart edit today, and the transitions that are refused
    depend on the live Service's shape rather than on the field alone. Left out
    deliberately. If a chart ever renders `spec.type`, measure which transitions
    the apiserver refuses and extend `ALWAYS` then; do not guess.
  * `Deployment.spec.selector`, `PodDisruptionBudget.spec.selector` and
    `ScaledObject.spec.scaleTargetRef` -- rendered by all six, and every one of
    them renders `{{ .Chart.Name }}`. So each moves only when the CHART is
    renamed, which renames the object too and makes the sync a create rather
    than an update. That is the whole reason they are out of scope: none of the
    three was established to be immutable here, and none needs to be, because
    the gate would have nothing to fire on either way.
  * `StatefulSet.spec.serviceName` and `.volumeClaimTemplates`,
    `PersistentVolumeClaim.spec.resources`, `Job.spec.template` -- NO chart in
    this estate renders any of these kinds. Nothing renders them, so there is
    nothing to gate. Stating that is the result, not a gap.

WHAT IS NOT COVERED, said plainly rather than left to be assumed:

  * `spec.ipFamilies` and `spec.ipFamilyPolicy`. This cluster is single-stack
    and no chart renders either field. A dual-stack operator should establish
    their behaviour and add them here.
  * `nodePort` values and `loadBalancerClass`. No Service in this estate is
    either kind, and no chart renders either field.

WHAT THIS COMPARES, AND IT IS NOT THE CLUSTER. CI cannot reach the cluster, so
this renders the chart at the pull request's HEAD and the chart at its BASE and
compares those two. That is a real limitation and not a detail:

  * It CATCHES the pull request that introduces the change -- which is the
    moment ledger 615 could have been stopped.
  * It DOES NOT catch a change already merged and not yet synced, which is how
    ledger 615 actually became an outage, nor drift that arrived by hand. A
    check that compared the chart against ITSELF would prove nothing at all,
    and this is the strongest thing available on the CI side of the wall.

So this is a flag for human review, not a proof of safety. What it buys is that
the diff is named, with the procedure attached, before the merge rather than
after the failed sync.

WHY NOT FIX IT ON THE ARGO SIDE INSTEAD, and the popular answer is the wrong
one. `Replace=true` alone does NOT apply this change. Argo CD's sync-options
documentation says `Replace=true` makes it "use `kubectl replace` or `kubectl
create` command to apply changes" -- and `kubectl replace` is an UPDATE, which is
the exact verb the apiserver sentence quoted above refuses. The option that
works is `Force=true`, documented as synchronising "using the `kubectl
delete/create` command": it applies the change by DELETING the Service and
recreating it. So the only Argo-side fix is the one that reintroduces ledger
615's outage on purpose, and estate-wide it would do so on every Service change
rather than on the few that need it. A loud refusal before the merge is the
better trade. The per-Service annotation
`argocd.argoproj.io/sync-options: Force=true,Replace=true` stays available to
whoever wants that specific delete-and-recreate, and this gate's own message
says so.

WHY A CI GATE AND NOT A PRE-COMMIT HOOK. Three inputs decide it. This needs
PyYAML, which a published `language: script` hook cannot install -- every hook
in `.pre-commit-hooks.yaml` is stdlib-only for that reason. It needs `helm`,
which the shared workflow installs and a developer's machine may not carry. And
it needs a BASE REF, which exists on a pull request and does not exist for
somebody committing on a branch with no pull request yet. A hook would have to
guess the base or skip, and a gate that skips is the defect this estate has
measured four times in a week.

WHY IT LIVES HERE. `yadgarhq/actions` is where CI is defined once (D62). Six
repositories render a Service -- gateway, iam, iam-db, project-db, task and
task-db -- and a check copied into six repositories is not a shared check, which
is the lesson ledger 648 recorded when the ADR-0569 gate turned out to be five
byte-identical copies.

ONE FAITHFULNESS CAVEAT, MEASURED. The `yadgar` Application's `valuesObject` in
`yadgarhq/argocd` injects values this render does not see -- values such as `autoscaling`,
`sourceAddress`, `tls` and the per-upstream dial blocks. None of them reaches a
Service template today: the `chart/templates/service.yaml` files read `.Chart.Name` and, in `gateway` alone,
`.Values.service.port`, and that `valuesObject` sets no `service.port`. So the
render is faithful for Services as of 2026-09-06. That is a measurement rather
than a guarantee, and a value that one day reaches a Service would break it.

Tests: `python3 -m pytest scripts/tests/ -q`.
"""

from __future__ import annotations

import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

import yaml

# ADR-0806. The shared reader of a chart's declared operator API versions, beside
# this file both here and on the runner: `ci-pr.yaml` stages the two together.
from api_versions import DeclarationError, api_version_flags

# C-A2. The shared reader of a chart's own `chart/ci/values.yaml` override, the
# same convention as the import above.
from chart_values_override import values_override_flags

CHART = Path("chart")

# helm precedes every rendered document with `# Source: <chart>/templates/x.yaml`.
# It is the only way to get from a rendered Service back to the file somebody has
# to edit, and PyYAML drops comments, so the line is read off the raw output
# before it is parsed.
SOURCE = re.compile(r"^#\s*Source:\s*(\S+)\s*$")

# THE FLOOR, in two parts, because a constant one is wrong here.
#
# The precedent is `MINIMUM_SITES = 2` in `no_build_cache.py`, and copying the
# shape without the reasoning would have been a defect: MEASURED across the
# estate, five chart repositories render exactly one Service, `gateway` renders
# one, and `yadgarhq/config` renders a chart with NO Service at all. So any
# constant floor above zero reddens `config` for ever, and a floor of zero is not
# a floor. A gate people have to exempt a repository from is a gate they learn to
# work around.
#
# PART ONE IS A DOCUMENT FLOOR, AND IT IS DERIVED RATHER THAN ABSOLUTE. It was
# absolute once: `helm template` producing NO DOCUMENT was refused outright, on
# the reasoning that a render which said nothing is not a chart without a
# Service. That reasoning is still right about the case it was written for, and
# on 2026-09-23 it met a chart it was wrong about. `yadgarhq/platform` (ADR-0752)
# renders NOTHING at its defaults ON PURPOSE -- every object it owns sits behind
# a `create` toggle defaulting false, so the chart "installs on a bare cluster
# rendering nothing and requiring no CRD". An absolute floor and that ruled
# design cannot both hold, and the design is the one that was ruled.
#
# SO THE DOCUMENT FLOOR IS DERIVED THE WAY PART TWO IS, from THIS repository's
# own render at the BASE, and the two parts now share one argument. A chart that
# rendered documents at the base and renders none here has lost them -- a
# template renamed, a condition flipped, a file deleted -- and Argo prunes every
# one of them, so that is the state the floor exists to catch and it is still
# refused. A chart whose BASE rendered nothing either is new on this branch or
# renders nothing by design, and in both cases the emptiness is a fact about the
# repository rather than a check declining to run. NOTHING IS LISTED ANYWHERE
# for this to work, which is the property D54 is about: an allowlist naming
# `platform` would be exactly the exemption this comment already refuses.
#
# WHAT THE DERIVED FLOOR GIVES UP, said here rather than discovered later: a
# chart that is NEW on this branch and renders nothing BY ACCIDENT passes the
# floor, because the accident and ADR-0752's design produce byte-identical
# output. That is the direct price of the shape above.
#
# AND THE BOUND ON IT WAS STATED WRONGLY HERE ONCE, which is worth recording
# because the wrong version is the reassuring one. This paragraph used to say the
# floor "rises to 1 for that repository the moment its base renders a single
# document, so the pull request AFTER the accident is refused". The floor rises
# only once the accident is FIXED. An accident left unfixed renders nothing at
# the HEAD, merges, and is then what the NEXT pull request reads as its BASE --
# so the base render is empty too, the floor derives to 0 again, and it stays 0
# for as long as the emptiness lasts. This gate never speaks about that
# repository again. The suite pins exactly that:
# `test_a_chart_that_rendered_nothing_and_still_renders_nothing_is_accepted` is
# green. The same mechanism runs for an empty render that reaches `main` without
# this gate having run at all -- an admin merge, a direct push -- which drops
# that repository's floor to 0 from the next run onwards. So the exposure is
# PERMANENT rather than one-shot, and a follow-up is not a remedy for it.
#
# SO THE ENTRY POINT IS GUARDED, AND THE ENTRY POINT ALONE. There are two ways to
# reach an empty render. Their output is identical, and so -- this is the part an
# earlier revision of this comment got wrong -- is the evidence available on each:
#
#   * THE BASE RENDERED ZERO. This repository has been empty and is empty still.
#     LEFT AS IT IS, AND THAT IS A CHOICE RATHER THAN A LIMITATION. This comment
#     used to justify it by saying nothing here distinguishes design from a
#     long-standing accident, and that tightening this arm would refuse
#     `yadgarhq/platform` from its second pull request onwards. BOTH HALVES WERE
#     FALSE, measured on 2026-09-23, and a future maintainer deciding whether to
#     tighten this should know what it would really cost.
#
#     The evidence IS available here. `declared_alternate_values` reads the HEAD
#     working tree and nothing else; not one line of it depends on `base_exists`,
#     so the same file is exactly as readable on this arm as on the one below.
#     And `platform` SATISFIES that predicate today -- see the paragraph below,
#     which is the fact that falsifies the old justification. Applying the
#     obligation here would turn exactly ONE thing red: the suite's
#     `test_a_chart_that_rendered_nothing_and_still_renders_nothing_is_accepted`,
#     whose fixture declares nothing on purpose.
#
#     THE REAL REASONS ARE TWO, and neither is about evidence. First, an
#     obligation belongs at the MOMENT OF ENTRY rather than standing over every
#     future pull request of a repository forever; a chart that answered once has
#     answered. Second, applying it here would impose it RETROACTIVELY on any
#     repository that already merged an empty render, which never had the chance
#     to declare anything at the moment this gate could have asked.
#   * THE BASE CHART IS ABSENT. The chart is new on this branch, which is the one
#     moment a repository can ENTER the empty state, and so the one moment at
#     which asking is not retroactive. So this arm asks: a repository whose chart
#     renders nothing at its defaults must DECLARE, in the tree, the values under
#     which it does render -- `example/values.yaml`, or helm's own
#     `chart/ci/*-values.yaml` convention. See `declared_alternate_values`.
#
# THAT OBLIGATION NAMES NO REPOSITORY, which is the property D54 is about and the
# reason it is not the exemption this comment already refuses. It is uniform and
# positive: every chart new on a branch whose default render is empty owes the
# same artefact. `yadgarhq/platform` satisfies it today unchanged -- its
# `example/values.yaml` header already documents itself as a test input its own
# suite renders -- and a chart whose render broke by accident on its first pull
# request almost never carries one.
#
# WHAT IT IS NOT, said plainly. It is not a proof that the chart renders
# anything: nothing is rendered a second time here, on purpose. Rendering
# `platform`'s own `example/values.yaml` offline FAILS -- `_require_api.tpl`
# calls `fail` when `.Capabilities.APIVersions.Has "cert-manager.io/v1"` is
# false, and helm never populates a CRD-backed group without a live cluster or
# `--api-versions`. So this is a structural check on the tree and nothing more,
# and a chart that is new, renders nothing by accident AND carries a QUALIFYING
# alternate values file still passes.
#
# THAT RESIDUAL IS DISCHARGED DELIBERATELY, NOT BY ACCIDENT, and both halves of
# the older wording -- "happens to carry" -- overstated it in opposite
# directions. Measured on a real `platform` clone on 2026-09-23:
# `printf 'zzz_never_read_by_this_chart: 1\n' > example/values.yaml` gives exit
# 0, so ONE junk line nobody's chart reads satisfies this. Whoever writes that
# line meant to. But merely CARRYING the file is not enough either: it must parse
# to a non-empty mapping that differs from `chart/values.yaml`, and two of the
# three `example/values.yaml` files in this estate parse to `{}` and would NOT
# discharge it. So the obligation is weak against someone who wants to defeat it
# and is not weak against someone who has simply copied the house convention.
MINIMUM_DOCUMENTS = 1

# PART TWO IS DERIVED FROM HISTORY TOO, the same trick the
# retired argocd version-pin check used (deleted under ADR-0848):
# history answers the question the working tree cannot. The floor for THIS
# repository is the number of Services the chart rendered at the BASE. A chart
# that rendered one Service and now renders none has had a template renamed, a
# condition flipped, or a Service deliberately deleted -- and all three need a
# human, because Argo prunes. A chart that rendered none and still renders none
# is `config`, and that is a fact about the repository rather than a check
# declining to run. Nothing has to be listed anywhere for this to work, which is
# the property D54 is about.
#
# THE FLOOR IS NEVER "FOUND A DIFFERENCE". A run that finds no difference is the
# normal, correct outcome of almost every pull request, so it can never be the
# thing that proves the gate looked.

# THE WHOLE OF WHAT IS COMPARED, and the docstring's enumeration is why it is
# these two and nothing else. Both carry the apiserver's own "may not be changed
# through updates" sentence, and the literal string `None` -- which is what makes
# a Service headless, and what ledger 615 introduced -- is one of their values
# rather than a special case.
ALWAYS = ("clusterIP", "clusterIPs")

# YAADGAAR 1216: THE MODULE TEMPLATE'S PLACEHOLDER SERVICE IS NOT A DEPLOYED ONE.
# `gh repo create --template yadgarhq/module-template` (or `module-template-db`)
# gives `main` an Initial commit that IS the template. Its Service renders
# `{{ .Chart.Name }}`, and the template's `Chart.yaml` names the chart `skeleton`
# (`skeleton-db` for the database template). The rename pull request is the only
# way to land the rename under the `main` ruleset, and it removes that Service.
# Before this, the missing-Service arm refused every such pull request.
#
# D83 GATES A SERVICE THAT HAS A DEPLOYED COUNTERPART. A Service that a branch
# ADDS is already skipped below for exactly that reason: the apiserver creates
# it. A placeholder is the same case seen from the other end. No module is
# deployed under the template's token, so no live Service carries either name,
# and Argo has nothing to prune.
#
# SO THE MISSING-SERVICE REFUSAL IS WAIVED ONLY WHEN EVERY SERVICE THE BASE
# RENDERED HAS ONE OF THESE NAMES. A base with even one other Service is a
# deployed chart, and every deletion in it is refused as before. The match is
# exact. The `clusterIP`/`clusterIPs` comparison still runs for any Service
# present in both renders, so a pull request to the template itself is still
# compared. The document floor above still applies too.
#
# THIS NAMES A TEMPLATE TOKEN, NOT A REPOSITORY, which is why it is not the
# allowlist D54 refuses. It exempts no repository by name; it exempts a Service
# name that a deployed module cannot carry. A module that someday deploys a
# Service named `skeleton` would defeat it, and nothing does today.
PLACEHOLDER_SERVICES = frozenset({"skeleton", "skeleton-db"})


def one_line(text: object) -> str:
    """`::error::` annotates the FIRST line of its payload and drops the rest."""
    return " ".join(str(text).split())


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )


def base_ref() -> tuple[str | None, str | None]:
    """The revision to compare against, or the reason there is none.

    REFUSES RATHER THAN SKIPS when it cannot find one, and names `fetch-depth: 0`
    in the refusal, as the retired argocd version-pin check did
    (deleted under ADR-0848). A gate whose base ref is
    missing has nothing to compare and must not report that as agreement.

    `SERVICE_IMMUTABLE_BASE` is checked first so the suite -- and anybody proving
    this gate red by hand -- can point it at a known revision.
    """
    override = os.environ.get("SERVICE_IMMUTABLE_BASE", "").strip()
    if override:
        if git("rev-parse", "--verify", f"{override}^{{commit}}").returncode == 0:
            return override, None
        return None, (
            f"`SERVICE_IMMUTABLE_BASE` names `{override}`, which this checkout "
            f"cannot resolve to a commit."
        )

    candidates = []
    target = os.environ.get("GITHUB_BASE_REF", "").strip()
    if target:
        candidates = [f"origin/{target}", target]
    else:
        head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if head.returncode == 0 and head.stdout.strip():
            candidates = [head.stdout.strip()]

    for candidate in candidates:
        if git("rev-parse", "--verify", f"{candidate}^{{commit}}").returncode == 0:
            return candidate, None

    tried = ", ".join(f"`{c}`" for c in candidates) or "nothing"
    return None, (
        f"No base revision resolves in this checkout (tried {tried}), so this "
        f"gate has nothing to compare the chart against and would report "
        f"agreement having read one side. Set `fetch-depth: 0` on the checkout "
        f"so the base branch is present, or pass `SERVICE_IMMUTABLE_BASE`."
    )


class ChartArchiveError(Exception):
    """git could not answer whether `CHART` exists at a revision at all.

    LEDGER 1032. This is a DIFFERENT fact from the chart legitimately not
    existing at that revision yet -- `chart_at` returning `False` -- and the
    two must not be floored to the same number. See `chart_at`.
    """


def chart_at(revision: str, destination: Path) -> bool:
    """Write `chart/` as of `revision` under `destination`. False when absent.

    Raises `ChartArchiveError` when git cannot answer the question at all --
    a bad revision, a missing object (a partial clone's blob filter, a
    corrupt pack) or any other git failure. BEFORE LEDGER 1032 that case was
    indistinguishable from `False`: `git archive`'s own exit code was the
    only signal read, and "pathspec did not match" (the chart is absent) and
    "cannot read object" (git failed) both leave it nonzero. `main` floors
    `False` to a document floor of 0 -- correct for genuine absence, and a
    silent pass-through-emptiness for a git failure, on the one gate whose
    whole job is to notice a chart that renders nothing.

    `git ls-tree` DECIDES EXISTENCE FIRST, because it answers from the tree
    object alone and never touches blob CONTENT -- so it still succeeds when
    a blob a later `git archive` needs is missing (measured: deleting a
    chart file's loose object leaves `ls-tree` reporting the tree unchanged
    and `git archive` exiting nonzero with "cannot read <sha>"). Its own
    nonzero exit (a revision git cannot resolve, despite `base_ref` having
    verified it as a commit moments earlier -- shallow or partial history)
    is the other shape of the same failure.

    `git archive` rather than a second worktree for extraction: it needs no
    clean index, no lock and no cleanup beyond the temporary directory, and
    it reads the same object store a worktree would.
    """
    probe = git("ls-tree", revision, "--", str(CHART))
    if probe.returncode != 0:
        raise ChartArchiveError(
            f"`git ls-tree {revision} -- {CHART}` failed ({probe.returncode}): "
            f"{one_line(probe.stderr)}"
        )
    if not probe.stdout.strip():
        return False
    archive = subprocess.run(
        ["git", "archive", "--format=tar", revision, str(CHART)],
        capture_output=True,
        check=False,
    )
    if archive.returncode != 0:
        raise ChartArchiveError(
            f"`git archive {revision} -- {CHART}` failed even though `git "
            f"ls-tree` found it there ({archive.returncode}): "
            f"{one_line(archive.stderr.decode(errors='replace'))}"
        )
    with tempfile.NamedTemporaryFile(suffix=".tar") as handle:
        handle.write(archive.stdout)
        handle.flush()
        with tarfile.open(handle.name) as tar:
            # `filter="data"` refuses absolute paths, `..` and device nodes. The
            # archive comes from this repository's own history, but the default
            # changes across Python versions and an explicit filter is one line.
            tar.extractall(destination, filter="data")
    return (destination / CHART).is_dir()


def resolve_dependencies(chart_directory: Path) -> str | None:
    """Resolve `chart_directory`'s helm dependencies in place. `None` on success.

    ADR-0725: a chart's dependencies are resolved before it is rendered, never
    vendored, so `charts/` is never committed. That is true of the checkout
    this script runs from -- `ci-pr.yaml`'s own workflow step resolves it
    before this script starts, the same way `precommit` and `portability` now
    do -- but it is NOT true of `root / CHART` above. `chart_at` just wrote
    that directory from a bare `git archive`, which is git history and
    therefore never carries a resolved `charts/` either, so a chart whose
    `Chart.yaml` at `revision` already declared a dependency hits the exact
    "missing in charts/ directory" refusal `helm template` gives for the
    working tree -- one hop later, on the side no workflow step can reach,
    because this directory does not exist until the script creates it.

    A NO-OP FOR EVERY CHART WITHOUT A `dependencies:` KEY, for the same reason
    the workflow-level copies of this line are: measured against
    `yadgarhq/config`'s leaf chart on helm 3.18.4, `helm dependency update`
    exits 0 and writes nothing. So this runs unconditionally rather than
    gated on inspecting `Chart.yaml` first -- the inspection would just be a
    second way to ask the question `helm dependency update` already answers
    for free.
    """
    result = subprocess.run(
        ["helm", "dependency", "update", str(chart_directory)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return one_line(result.stderr) or f"helm exited {result.returncode}"
    return None


def sources(output: str) -> dict[str, str]:
    """Service name -> the `# Source:` path helm rendered it from.

    BEST-EFFORT, AND DELIBERATELY SEPARATE FROM THE COMPARISON. The chunks are
    cut on `---`, which is not quite how YAML delimits documents -- a `---`
    inside a block scalar would split one document in two. So this never decides
    what is compared: `safe_load_all` over the whole output does that. This only
    supplies the file path in the message, and a chunk that will not parse
    contributes nothing rather than shifting the others.

    An earlier revision aligned two lists BY INDEX and named
    `chart/templates/serviceaccount.yaml` for a defect in
    `chart/templates/service.yaml` -- helm opens its output with a leading `---`,
    so the split yielded one more chunk than there were documents. Keying on the
    name cannot drift that way.
    """
    found: dict[str, str] = {}
    for chunk in re.split(r"^---\s*$", output, flags=re.MULTILINE):
        path = None
        for line in chunk.splitlines():
            match = SOURCE.match(line.strip())
            if match:
                path = match.group(1)
                break
        if not path:
            continue
        try:
            document = yaml.safe_load(chunk)
        except yaml.YAMLError:
            continue
        if not isinstance(document, dict) or document.get("kind") != "Service":
            continue
        name = (document.get("metadata") or {}).get("name")
        if isinstance(name, str):
            found[name] = path
    return found


def render_command(chart_directory: Path) -> list[str]:
    """The `helm template` argv for `chart_directory` (ADR-0806, C-A2).

    EACH SIDE READS ITS OWN DECLARATION. The declaration lives inside the chart
    (`ci/api-versions.txt`), so the base chart `chart_at` unpacks carries the one
    it had at `revision`, and this working tree's chart carries its own. A
    branch that adds a render check and its declaration together, or drops both,
    is then compared against a base rendered the way the base itself asked to
    be. With no declaration the argv is the one this gate always ran.

    THE SAME RULE APPLIES TO `ci/values.yaml` (C-A2): a chart whose key is
    required with no default needs a value before either side can render at
    all, and the base chart's own override -- the one it had at `revision` --
    is what must supply it, not this working tree's.

    Raises `DeclarationError` for a declaration that cannot be read.
    """
    return [
        "helm",
        "template",
        "immutability-check",
        str(chart_directory),
        *api_version_flags(chart_directory),
        *values_override_flags(chart_directory),
    ]


def services(
    chart_directory: Path,
) -> tuple[dict[str, tuple[dict, str | None]], int, str | None]:
    """Services by name -> (spec, source file), and how many documents rendered."""
    try:
        command = render_command(chart_directory)
    except DeclarationError as error:
        return {}, 0, str(error)
    render = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    if render.returncode != 0:
        return {}, 0, one_line(render.stderr) or f"helm exited {render.returncode}"

    try:
        documents = [d for d in yaml.safe_load_all(render.stdout) if d is not None]
    except yaml.YAMLError as error:
        return {}, 0, f"helm rendered something that is not YAML: {one_line(error)}"

    where = sources(render.stdout)
    found: dict[str, tuple[dict, str | None]] = {}
    for document in documents:
        if not isinstance(document, dict):
            continue
        if document.get("kind") != "Service":
            continue
        name = (document.get("metadata") or {}).get("name", "<unnamed>")
        # helm reports `<chart name>/templates/service.yaml`; on disk that is
        # `<chart directory>/templates/service.yaml`.
        rendered = where.get(name)
        on_disk = None
        if rendered and "/" in rendered:
            on_disk = str(chart_directory / rendered.split("/", 1)[1])
        found[name] = (document.get("spec") or {}, on_disk)
    return found, len(documents), None


def at_line(path: str | None, field: str) -> str:
    """`file:line` for the field somebody has to edit, or the file, or nothing."""
    if not path:
        return ""
    source = Path(path)
    if not source.is_file():
        return f"{path}: "
    pattern = re.compile(rf"^\s*{re.escape(field)}\s*:")
    for number, line in enumerate(source.read_text().splitlines(), start=1):
        if pattern.match(line):
            return f"{path}:{number}: "
    return f"{path}: "


def shown(value: object) -> str:
    """A field's rendered value, or the fact that the chart does not render it."""
    return "absent" if value is None else repr(value)


def procedure(
    name: str, field: str, before: object, after: object, path: str | None
) -> str:
    return (
        f"{at_line(path, field)}"
        f"`{name}`: `spec.{field}` changes from {shown(before)} to {shown(after)}. "
        f"`kubectl explain service.spec.{field}` says this field \"may not be "
        f'changed through updates unless the type field is also being changed to '
        f'ExternalName" -- and no chart here renders `spec.type`, so that escape '
        f"clause is not available. `argocd/applications/yadgar.yaml` syncs "
        f"with `CreateNamespace=true` alone -- no `Replace`, no "
        f"`ServerSideApply` -- so Argo CD either retries the rejection forever, "
        f"or, where the chart drops the field, leaves the live Service holding "
        f"its old value. Either way this diff does not reach the cluster, and "
        f"nothing reports it as an operator would notice. Ledger 615 is this "
        f"exact change and it cost about ninety seconds of failed logins. "
        f"TO SHIP IT: merge, then delete the Service by hand "
        f"(`kubectl -n yadgar delete svc {name}`) and let the next reconciliation "
        f"recreate it -- the Service does not exist while that happens, so do it "
        f"deliberately rather than discovering it. Per-Service "
        f"`argocd.argoproj.io/sync-options: Force=true,Replace=true` automates "
        f"the same delete-and-recreate; it is not enabled estate-wide because it "
        f"would make every Service change a silent brief outage. Nothing in the "
        f"pull request exempts this diff: the gate reads only the two charts."
    )


def values_data(path: Path) -> object:
    """A values file parsed, or `None` when it is absent or will not parse."""
    try:
        return yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError):
        return None


def declared_alternate_values() -> list[str]:
    """The alternate-values files this repository declares. See `MINIMUM_DOCUMENTS`.

    TWO NAMES, AND BOTH ARE CONVENTIONS THAT ALREADY EXIST rather than a third
    invented here. `example/values.yaml` is the file `yadgarhq/platform` ships
    for an adopter to copy beside their own Argo `Application`, and
    `chart/ci/*-values.yaml` is the chart-testing (`ct`) convention naming
    "the values this chart is meant to be exercised under" -- helm itself
    never reads that directory automatically, which is exactly why this
    function has to check for the file explicitly.

    USING EITHER NAME IS NOT ITSELF THE DECLARATION, and saying so would claim
    more than the code below checks. What counts is what the file PARSES to, and
    the estate says why the distinction matters: all three `example/values.yaml`
    files in it were read on 2026-09-23, and only `yadgarhq/platform`'s qualifies.
    `yadgarhq/chart`'s parses to `{}` -- its own header says "COPYING IT AS IT
    STANDS CHANGES NOTHING: this file is `{}`" -- and `yadgarhq/config`'s parses
    to `{}` with a `chart/values.yaml` that is `{}` too, so it fails the emptiness
    test and the difference test both. The house convention for this FILENAME is
    an empty file, and two of its three instances would not discharge this.

    A CANDIDATE COUNTS ONLY IF IT PARSES TO A NON-EMPTY MAPPING AND DIFFERS FROM
    `chart/values.yaml`, and both halves are load-bearing. An empty file parses
    to `None`, which DIFFERS from a populated default, so a bare difference test
    would be satisfied by `touch example/values.yaml` -- an obligation one
    keystroke discharges is not an obligation. And a byte-for-byte alternate of
    the defaults renders exactly the same nothing, so it is no alternate at all.

    THE COMPARISON IS ON PARSED DATA, NOT BYTES, so a copy that differs only in
    its comments does not count while a file that sets one key differently does.
    Comments are the half of a values file that changes nothing.
    """
    candidates = [Path("example/values.yaml")]
    candidates += sorted((CHART / "ci").glob("*-values.yaml"))
    default = values_data(CHART / "values.yaml")
    found = []
    for candidate in candidates:
        data = values_data(candidate)
        if not isinstance(data, dict) or not data or data == default:
            continue
        found.append(str(candidate))
    return found


def declares_nothing(revision: str, rendered: int) -> str:
    """The refusal for a chart that is new on this branch and renders nothing."""
    return (
        f"`{CHART}` does not exist at `{revision}`, so this chart is new on this "
        f"branch and its floor is 0 -- there is no base render to derive a higher "
        f"one from. `helm template` produced {rendered} document(s) here, and this "
        f"repository declares no alternate values file under which the chart "
        f"renders anything: neither `example/values.yaml` nor "
        f"`{CHART}/ci/*-values.yaml` exists, parses to a non-empty mapping and "
        f"differs from `{CHART}/values.yaml`. A chart whose DEFAULT render is "
        f"empty on purpose (ADR-0752) states in the tree the values that turn it "
        f"on; a render that broke by accident does not, and that difference is the "
        f"only evidence there is, because the two produce byte-identical output. "
        f"THIS IS THE ONLY RUN THAT ASKS. An empty render that merges is what "
        f"the next pull request reads as its BASE, so the floor derives to 0 again "
        f"and stays there for as long as the emptiness lasts -- this gate never "
        f"speaks about this repository again. TO SHIP IT: commit the values file "
        f"the chart is meant to render under, or fix the render. This names no "
        f"repository and is no allowlist: every chart new on a branch whose "
        f"default render is empty owes the same file."
    )


def main() -> int:
    if not CHART.is_dir():
        print(
            "No `chart/` directory in this repository, so it renders no Service "
            "and there is nothing here to compare. Nothing was inspected, and "
            "that is a fact about the repository rather than a check declining "
            "to run."
        )
        return 0

    revision, refusal = base_ref()
    if refusal:
        print(f"::error::{refusal}")
        return 1

    head, rendered, failure = services(CHART)
    if failure:
        print(
            f"::error::`helm template` failed on the chart in this working tree, "
            f"so no Service could be read and this gate cannot speak: {failure}"
        )
        return 1

    # THE BASE SIDE IS RENDERED BEFORE ANY FLOOR IS APPLIED, and the order IS the
    # floor's derivation: how many documents this repository is required to
    # render is a question only the base render answers. It used to be answered
    # by a constant above this line, which is why the refusal could fire before
    # the base had been looked at.
    #
    # `base_failure` is its own name rather than a second use of `failure`: that
    # one carries the HEAD render's verdict, and reusing it would make this
    # arm's correctness depend on the early return above staying where it is.
    base: dict[str, tuple[dict, str | None]] = {}
    base_rendered = 0
    base_failure: str | None = None
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        try:
            base_exists = chart_at(revision, root)
        except ChartArchiveError as error:
            # LEDGER 1032. `chart_at` raising means git could not say whether
            # the chart exists at `revision` AT ALL -- not that it is absent.
            # Floor the document count to 0 here and this gate would pass any
            # render, however empty, on a question it never got to ask.
            print(
                f"::error::could not read `{CHART}` as of `{revision}`, so "
                f"the derived document floor has nothing to derive from: "
                f"{error}. Re-fetch the base (`fetch-depth: 0`, no `filter:`) "
                f"or re-run."
            )
            return 1
        if base_exists:
            # ADR-0725. This archive just came from `git archive` -- history, so
            # a `dependencies:` key in `Chart.yaml` as of `revision` is exactly
            # as unresolved here as it is in a fresh checkout, and `services()`
            # below shells out to `helm template` the same way the working-tree
            # render does above. See `resolve_dependencies`'s own docstring for
            # why this cannot be a workflow-level step instead.
            dependency_failure = resolve_dependencies(root / CHART)
            if dependency_failure:
                print(
                    f"::error::could not resolve the chart's dependencies as of "
                    f"`{revision}`, so the comparison has only one side: "
                    f"{dependency_failure}"
                )
                return 1
            base, base_rendered, base_failure = services(root / CHART)

    if base_failure:
        print(
            f"::error::`helm template` failed on the chart as of `{revision}`, so "
            f"the comparison has only one side: {base_failure}"
        )
        return 1

    # THE DOCUMENT FLOOR, derived. See `MINIMUM_DOCUMENTS` above for the whole
    # argument. It is checked BEFORE the missing-Service comparison below on
    # purpose: a chart that lost every document usually lost a Service with them,
    # and "your chart renders nothing" is the refusal that names the defect,
    # where "`x` is gone" names one symptom of it.
    floor = MINIMUM_DOCUMENTS if base_rendered else 0
    if rendered < floor:
        print(
            f"::error::`helm template` succeeded on `{CHART}` and produced "
            f"{rendered} document(s), against a floor of {floor} derived from the "
            f"{base_rendered} document(s) the same chart produced at `{revision}`. "
            f"A chart that rendered something and now renders NOTHING is not a "
            f"chart without a Service, it is a render that said nothing -- and in "
            f"that state this gate reports agreement having read one empty side. "
            f"Argo CD prunes what a chart stops rendering, so every object this "
            f"chart used to carry is deleted with it. Check what "
            f"`helm template {CHART}` prints. The floor is derived from this "
            f"repository's own base render and is listed nowhere: a chart that "
            f"renders nothing at its defaults BY DESIGN has a floor of 0 and is "
            f"not refused here."
        )
        return 1

    if not base_exists:
        # THE DISCRIMINATOR, and it is on THIS arm alone. See `MINIMUM_DOCUMENTS`
        # for why the base-rendered-zero arm above is left as it is, and why the
        # one moment a repository can ENTER the empty state is the one moment
        # anything is still checkable. `base_exists` already separates the two
        # arms; until now it only changed the wording of the message.
        declared = declared_alternate_values() if rendered < MINIMUM_DOCUMENTS else []
        if rendered < MINIMUM_DOCUMENTS and not declared:
            print(f"::error::{declares_nothing(revision, rendered)}")
            return 1
        # THE EVIDENCE IS NAMED ON THE PASS TOO. A gate that lets an empty render
        # through on the strength of a file nobody can see from the log has asked
        # for nothing a reader can check.
        evidence = ""
        if declared:
            names = ", ".join(f"`{path}`" for path in declared)
            evidence = (
                f" This chart renders nothing at its defaults and declares "
                f"{names} as values it is meant to render under."
            )
        print(
            f"`{CHART}` does not exist at `{revision}`, so this chart is new on "
            f"this branch and there is no earlier Service to compare against. "
            f"`helm template` produced {rendered} document(s) here, {len(head)} of "
            f"them Service(s), against a floor of {floor} -- there is no base "
            f"render to derive a higher one from. Nothing was compared, and that "
            f"is a fact about the branch rather than a check declining to run."
            + evidence
        )
        return 0

    # THE DERIVED FLOOR. See `MINIMUM_DOCUMENTS` above for why it is not a
    # constant. A Service the chart used to render and no longer does is exactly
    # the state in which the comparison below has nothing to compare, and Argo
    # prunes what a chart stops rendering -- so this is a deletion, not a silence.
    missing = sorted(set(base) - set(head))
    # YAADGAAR 1216. See `PLACEHOLDER_SERVICES` for the whole argument.
    placeholder_base = bool(base) and set(base) <= PLACEHOLDER_SERVICES
    if missing and not placeholder_base:
        print(
            f"::error::this chart rendered {len(base)} Service(s) at `{revision}` "
            f"and {len(head)} here; "
            + ", ".join(f"`{name}`" for name in missing)
            + " is gone. Argo CD prunes what a chart stops rendering, so this "
            "DELETES the live Service and everything dialling it stops. If a "
            "template was renamed or a condition flipped, that is the defect. If "
            "the deletion is intended, it needs an owner's ruling: nothing in "
            "the pull request exempts it, because the gate reads only the two "
            "charts. It refuses rather "
            "than guessing, because a Service that vanishes from the render is "
            "also how it would report agreement having compared nothing. Only a "
            "base whose every Service is the module template's placeholder ("
            + ", ".join(f"`{n}`" for n in sorted(PLACEHOLDER_SERVICES))
            + ") is waived, because no live Service carries those names."
        )
        return 1

    problems: list[str] = []
    inspected = 0
    fields_compared = 0

    for name in sorted(head):
        if name not in base:
            # A Service this branch ADDS has no deployed counterpart to conflict
            # with -- the apiserver creates it. Not a diff to an immutable field.
            continue
        inspected += 1
        before, _ = base[name]
        after, path = head[name]
        for field in ALWAYS:
            fields_compared += 1
            if before.get(field) != after.get(field):
                problems.append(
                    procedure(name, field, before.get(field), after.get(field), path)
                )

    # THE COUNT IS PRINTED WHETHER OR NOT ANYTHING IS WRONG, so a reader can tell
    # "compared six fields across one Service and they agree" from "compared
    # nothing". The two look identical without it, and only one of them is a pass.
    #
    # THE DOCUMENT COUNT IS PRINTED BESIDE IT for the same reason, and it is the
    # half that stayed silent on a pass. A chart that renders nothing at its
    # defaults compares no field at all, so on that chart the first sentence is
    # "compared nothing" for ever -- and the only thing that distinguishes a
    # by-design empty render from a render that broke is the count of documents
    # read set against the floor derived for this repository. So both are stated.
    summary = (
        f"Compared {fields_compared} immutable field(s) across {inspected} "
        f"Service(s) present in both this tree and `{revision}` "
        f"({len(head)} rendered here, {len(base)} there). "
        f"`helm template` produced {rendered} document(s) here against a floor of "
        f"{floor} derived from the {base_rendered} it produced at `{revision}`."
    )

    if missing:
        # Reached only with `placeholder_base`; the refusal above returned
        # otherwise. The waiver is NAMED ON THE PASS, so a reader of the log
        # can see what was not refused and why.
        summary += (
            " "
            + ", ".join(f"`{name}`" for name in missing)
            + " is gone, and every Service at the base was the module "
            "template's placeholder, which no live Service carries -- so "
            "nothing is pruned (yaadgaar 1216)."
        )

    if not problems:
        print(f"{summary} No immutable field changes.")
        return 0

    print(f"::error::{summary}")
    for problem in problems:
        print(f"::error::{problem}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
