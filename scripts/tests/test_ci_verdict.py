"""What `ci_verdict.py` REFUSES, pinned so it cannot quietly stop refusing.

This suite guards the only required check on `main` in every repository in the
estate, so the thing it has to pin is not that a green run stays green — it is
that a run which checked LESS cannot report the same verdict as one that checked
everything.

THE FULL RESULT MATRIX IS EXERCISED, because the defect this replaces was
invisible in three quarters of it. `success`, `failure` and `cancelled` behaved
identically under the old shell loop and under this gate; only `skipped` differed,
and only for some jobs, and only on some events. A suite that tested the first
three would have passed against the bypass.

AND EVERY GREEN CASE IS PAIRED WITH A RED ONE ON THE SAME TREE, which is
`test_d80_portability.py`'s discipline and the half easier to forget. "The real
workflow with every job successful passes" also passes when the gate is dead, so
each such case is fed alongside a mutation of the SAME matrix that must redden.

`test_the_documented_bypass` IS THE ONE TO READ FIRST. It transcribes the shell
loop this gate replaced and runs both predicates over one job matrix, asserting
that the old one reports success and the new one refuses it. It prints the input
rather than only the verdict, so the failure is legible rather than a bare
`assert False`.

Run: python3 -m pytest scripts/tests/ -q
"""

import json
import pathlib
import subprocess
import sys
import urllib.error

import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "ci_verdict.py"
CI_PR = ROOT / ".github" / "workflows" / "ci-pr.yaml"
CI_RELEASE = ROOT / ".github" / "workflows" / "ci-release.yaml"

sys.path.insert(0, str(ROOT / "scripts"))

import ci_verdict  # noqa: E402

# The jobs `passed` gates today. Read from the workflow in
# `test_the_gate_covers_every_job_it_needs` rather than trusted here; this
# literal exists so the fixtures below are readable.
GATED = [
    "detect",
    "precommit",
    "workflows",
    "vulnerabilities",
    "template",
    "test",
    "proto",
    "portability",
    "service_immutable",
    "pre_pin_parent",
    "release_ready",
    "hook_tools_adopted",
    "rust_parity",
]


def needs(results, rust="false", proto="false"):
    """A `toJSON(needs)` payload: every gated job with a result, detect with outputs.

    THE DEFAULT IS A CONSISTENT RUN, so that every fixture below states only its
    own mutation. `test` and `proto` default to what `detect`'s outputs imply,
    which is the whole point of the pair — a fixture that had to remember to skip
    them by hand would be a fixture that could forget.
    """
    ctx = {}
    for job in GATED:
        default = "success"
        if job in ("test", "rust_parity") and rust != "true":
            default = "skipped"
        if job == "proto" and proto != "true":
            default = "skipped"
        ctx[job] = {"result": results.get(job, default), "outputs": {}}
    if ctx["detect"]["result"] == "success":
        ctx["detect"]["outputs"] = {"rust": rust, "proto": proto}
    return ctx


def run(ctx, event="pull_request", author="User", workflow=None, repo="yadgarhq/actions"):
    """The gate as CI runs it: a subprocess reading its input from the environment."""
    env = {
        "PATH": "/usr/bin:/bin",
        "WORKFLOW": str(workflow or CI_PR),
        "NEEDS": json.dumps(ctx),
        "EVENT": event,
        "AUTHOR_TYPE": author,
        "REPO": repo,
        "PYTHONPATH": str(ROOT / "scripts"),
    }
    return subprocess.run(
        [sys.executable, str(GATE)], env=env, capture_output=True, text=True
    )


def verdict(ctx, **kw):
    proc = run(ctx, **kw)
    assert proc.returncode in (0, 1), proc.stderr
    return proc.returncode == 0, proc


# ---------------------------------------------------------------------------
# The bypass, constructed
# ---------------------------------------------------------------------------


def legacy_predicate(ctx, event):
    """The predicate this gate replaced, transcribed from `ci-pr.yaml` verbatim.

    Both of its steps, because the first one is the reason the second one could
    argue that `skipped` was safe:

        step 1  push -> detect must be `skipped`; otherwise `success`
        step 2  every other job: `case "$r" in success|skipped) ;; *) exit 1`
    """
    required = "skipped" if event == "push" else "success"
    if ctx["detect"]["result"] != required:
        return False
    for job in GATED:
        if job == "detect":
            continue
        if ctx[job]["result"] not in ("success", "skipped"):
            return False
    return True


def test_the_documented_bypass(capsys):
    """A run in which NOTHING was checked, which the old predicate called success.

    Every gated job but `detect` reports `skipped` on a `pull_request` event.
    `detect` succeeded, so the old gate's first step is satisfied and its second
    step sees seven `skipped` results and waves all seven through. No hooks ran,
    no scanner ran, no test ran, the body was never read — and `ci / passed` is
    green on a repository whose ruleset requires exactly that context with
    `bypass_actors: []`.
    """
    ctx = needs({job: "skipped" for job in GATED if job != "detect"})

    with capsys.disabled():
        print("\n--- the input, not just the verdict ---")
        print("event: pull_request   author type: User")
        for job in GATED:
            print(f"  {job:<16} {ctx[job]['result']}")
        print(f"  detect outputs   {ctx['detect']['outputs']}")

    assert legacy_predicate(ctx, "pull_request") is True, (
        "the transcription is wrong: the predicate this replaces accepted this matrix"
    )

    ok, proc = verdict(ctx)
    with capsys.disabled():
        print("--- old predicate: PASS      new predicate: "
              f"{'PASS' if ok else 'FAIL'} ---")
        print(proc.stdout.rstrip())
        print(proc.stderr.rstrip())

    assert not ok
    # Named individually rather than counted, so a gate that reddened for one
    # unrelated reason cannot pass this test.
    for job in ("precommit", "workflows", "vulnerabilities", "portability", "template"):
        assert f"`{job}` reported 'skipped'" in proc.stderr


def test_one_skipped_job_is_enough_to_refuse():
    """The bypass does not need all seven; it needs one, and `precommit` is the one.

    `precommit` is where every hook in the estate runs — the formatters, the
    linters, `gitleaks`, and since ledger 686 `pytest scripts/tests/` itself. It
    has no condition beyond the event, so on a pull request there is no legitimate
    reason for it to skip at all.
    """
    ok, proc = verdict(needs({"precommit": "skipped"}))
    assert not ok
    assert "`precommit` reported 'skipped'" in proc.stderr


# ---------------------------------------------------------------------------
# The full matrix, per job
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("job", GATED)
@pytest.mark.parametrize("result", ["failure", "cancelled"])
def test_no_job_may_fail_or_be_cancelled(job, result):
    """`cancelled` is not `failure` and must not be treated as one either.

    A cancelled job ran partway and concluded nothing. The old loop already got
    this right — it is pinned here because the usual shape of this defect,
    `needs.X.result != 'failure'`, gets it wrong, and a future edit to this gate
    must not arrive at that shape by another road.
    """
    ok, _ = verdict(needs({job: result}))
    assert not ok


@pytest.mark.parametrize(
    "job", ["detect", "precommit", "workflows", "vulnerabilities", "portability"]
)
def test_a_job_with_no_reason_to_skip_may_not_skip(job):
    """These five have no condition but the event, so on a pull request they run."""
    ok, proc = verdict(needs({job: "skipped"}))
    assert not ok
    assert "had work to do and did not do it" in proc.stderr


def test_the_ordinary_pull_request_passes():
    """The paired green: a repository with no Cargo.toml and no PROTO_VERSION.

    This is `yadgarhq/actions` itself. `test` and `proto` skip because their
    conditions are false, which is the distinction the whole file exists to draw,
    and everything else succeeds.
    """
    ok, proc = verdict(needs({"test": "skipped", "proto": "skipped"}))
    assert ok, proc.stdout + proc.stderr
    assert "its condition was false" in proc.stdout


# ---------------------------------------------------------------------------
# The legitimate skips, each with its opposite
# ---------------------------------------------------------------------------


def test_test_skips_only_where_there_is_no_rust():
    """`test` may skip when detect found no `Cargo.toml`, and only then."""
    ok, _ = verdict(needs({"test": "skipped"}, rust="false"))
    assert ok

    ok, proc = verdict(needs({"test": "skipped"}, rust="true"))
    assert not ok, "a Rust repository skipped its tests and the gate allowed it"
    assert "`test` reported 'skipped'" in proc.stderr


def test_a_rust_repository_must_actually_run_its_tests():
    ok, proc = verdict(needs({}, rust="true"))
    assert ok, proc.stdout + proc.stderr


def test_test_may_not_run_where_there_is_no_rust():
    """The half an allow-list cannot check: a job that ran when it should not have.

    Nothing anywhere reported this before. It is not hypothetical — it is what a
    `detect` output read by the wrong job, or a condition edited to reference the
    wrong key, looks like from the outside.
    """
    ok, proc = verdict(needs({"test": "success"}, rust="false"))
    assert not ok
    assert "ran when the workflow says it should not have" in proc.stderr


def test_proto_skips_only_where_there_is_no_vendored_contract():
    ok, _ = verdict(needs({"proto": "skipped"}, proto="false"))
    assert ok

    ok, proc = verdict(needs({"proto": "skipped"}, proto="true"))
    assert not ok, "the vendored-drift check was switched off and the gate allowed it"
    assert "`proto` reported 'skipped'" in proc.stderr


def test_template_skips_for_a_bot_author_and_for_nobody_else():
    """The one exemption written into a condition rather than derived from the tree.

    `template` reads the pull request body, and a bot's body is generated rather
    than authored. The exemption is GitHub's `user.type`, which asks what the
    account IS rather than pattern-matching a name.
    """
    ok, _ = verdict(needs({"template": "skipped"}), author="Bot")
    assert ok

    ok, proc = verdict(needs({"template": "skipped"}), author="User")
    assert not ok, "a human pull request skipped the body gate and the gate allowed it"
    assert "`template` reported 'skipped'" in proc.stderr


def test_a_bot_pull_request_may_not_run_the_template_job():
    ok, proc = verdict(needs({}), author="Bot")
    assert not ok
    assert "`template`" in proc.stderr


# ---------------------------------------------------------------------------
# The other event
# ---------------------------------------------------------------------------


def test_on_a_push_to_main_every_gated_job_is_meant_to_skip():
    """Callers trigger on `pull_request` and `push`, and on push this gate reports.

    Every condition under `passed` is false on a push — `detect` carries
    `github.event_name != 'push'` and the rest key off it or off the event
    directly — so the required check reports on merged code without re-running
    what the pull request just ran.
    """
    ctx = needs({job: "skipped" for job in GATED})
    ok, proc = verdict(ctx, event="push")
    assert ok, proc.stdout + proc.stderr


def test_a_job_that_runs_on_a_push_is_refused():
    """The pairing: on a push, running is the anomaly and skipping is correct.

    This is the case the old first step was written for, generalised. A `detect`
    that executes on a push means the condition every other job keys off has been
    edited, and the gate says so instead of reporting on a run it did not model.
    """
    ctx = needs({job: "skipped" for job in GATED})
    ctx["detect"] = {"result": "success", "outputs": {"rust": "false", "proto": "false"}}
    ok, proc = verdict(ctx, event="push")
    assert not ok
    assert "ran when the workflow says it should not have" in proc.stderr


def test_the_old_first_step_is_preserved_by_the_general_rule():
    """A failed `detect` on a pull request reddens, with every downstream skipped.

    This is the matrix the replaced job's first step was added for: `detect`
    fails, so `precommit`, `test` and `proto` are all `skipped` — the result
    GitHub gives a job whose dependency did not succeed — and the loop waved all
    three through. The general rule catches it at `detect` itself, so the special
    case that used to be a separate step is no longer written down anywhere.
    """
    ctx = needs({"detect": "failure", "precommit": "skipped", "test": "skipped",
                 "proto": "skipped"})
    ok, proc = verdict(ctx)
    assert not ok
    assert "`detect` reported 'failure'" in proc.stderr


# ---------------------------------------------------------------------------
# Fail-closed
# ---------------------------------------------------------------------------


def synthetic(tmp_path, condition, name="probe"):
    """A one-job workflow plus the gate that needs it, for conditions not in `ci-pr.yaml`."""
    text = (
        "name: probe\non: [pull_request]\njobs:\n"
        f"  {name}:\n    if: {condition}\n    runs-on: ubuntu-latest\n"
        "    steps: [{run: 'true'}]\n"
        f"  passed:\n    needs: [{name}]\n    runs-on: ubuntu-latest\n"
        "    steps: [{run: 'true'}]\n"
    )
    path = tmp_path / "probe.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_an_unregistered_detect_output_is_refused(tmp_path):
    """THE INTERLOCK, on the next reference somebody adds rather than on the last.

    This test used to read `text_edit`, because `text_edit` was the reference
    nobody had registered — and registering it, together with the assertion that
    earns it, is what ledger 685 did. The property being pinned was never about
    that name: it is that a conjunct added to a job's `if:` cannot buy a skip
    just by existing. A NEW `detect` output — the shape the next affordability
    argument will take — still refuses, because `_FACTS` is a list of full
    reference names rather than a pattern over `needs.detect.outputs.*`.

    Written against a name that is deliberately plausible. `docs_only` is exactly
    the conjunct somebody reaches for next, and it must cost the same deliberate
    decision `text_edit` cost.
    """
    wf = synthetic(
        tmp_path,
        "github.event_name != 'push' && needs.detect.outputs.docs_only != 'true'",
    )
    proc = run({"probe": {"result": "skipped", "outputs": {}}}, workflow=wf)
    assert proc.returncode == 1
    assert "refused to report a verdict" in proc.stderr
    assert "docs_only" in proc.stderr
    assert "justified by nothing" in proc.stderr


def test_a_reference_may_be_registered_with_the_assertion_that_earns_it(tmp_path):
    """The paired green, in-process: registering the reference makes it evaluable.

    Deliberately not exercised through the subprocess, because there is no way to
    register a reference from the environment — and there must not be, or the
    refusal above would be a suggestion.
    """
    ci_verdict.register_deferred_reference(
        "needs.detect.outputs.text_edit", lambda expr: "true"
    )
    try:
        resolve = ci_verdict.make_resolver("pull_request", "User", "o/r", {})
        assert ci_verdict.evaluate(
            "needs.detect.outputs.text_edit != 'true'", resolve
        ) is False
    finally:
        ci_verdict._DEFERRED.clear()


def test_a_condition_reading_a_job_result_is_refused(tmp_path):
    """`ci-release.yaml`'s former defect, refused rather than reproduced.

    `chart` ran on `needs.image.result != 'failure'` until ledger 729, so a
    CANCELLED image job published a chart. If that shape ever appears under
    `ci / passed`, the gate refuses instead of resolving it — a result is a
    consequence, and a skip caused by an upstream failure would read as a job
    that had nothing to do.

    The synthetic workflow below is what is under test; the real
    `ci-release.yaml` is checked by the chart-gate matrix at the foot of this
    file, which is where a revert of that fix reddens.
    """
    wf = synthetic(tmp_path, "always() && needs.image.result != 'failure'")
    proc = run({"probe": {"result": "skipped", "outputs": {}}}, workflow=wf)
    assert proc.returncode == 1
    assert "a consequence, not a reason" in proc.stderr


def test_an_unknown_function_is_refused(tmp_path):
    """`success()` is a statement about upstream results wearing a different hat."""
    wf = synthetic(tmp_path, "success()")
    proc = run({"probe": {"result": "skipped", "outputs": {}}}, workflow=wf)
    assert proc.returncode == 1
    assert "does not know" in proc.stderr


def test_a_bare_reference_is_not_a_condition(tmp_path):
    wf = synthetic(tmp_path, "github.event_name")
    proc = run({"probe": {"result": "success", "outputs": {}}}, workflow=wf)
    assert proc.returncode == 1
    assert "compare it explicitly" in proc.stderr


def test_a_gate_that_needs_nothing_is_refused(tmp_path):
    """A required check depending on no job reports success unconditionally."""
    path = tmp_path / "empty.yaml"
    path.write_text(
        "name: p\non: [pull_request]\njobs:\n"
        "  passed:\n    runs-on: ubuntu-latest\n    steps: [{run: 'true'}]\n",
        encoding="utf-8",
    )
    proc = run({}, workflow=path)
    assert proc.returncode == 1
    assert "gates nothing" in proc.stderr


def test_a_missing_result_is_refused():
    """The `needs` context and the workflow must describe the same run.

    The loud direction: the workflow lists a job the caller's run did not
    report. Paired with the green below, so this is not passing because the
    gate is dead.
    """
    assert verdict(needs({}))[0] is True
    ctx = needs({})
    del ctx["portability"]
    proc = run(ctx)
    assert proc.returncode == 1
    assert "no result was reported for 'portability'" in proc.stderr


def test_a_reported_job_the_gate_does_not_read_is_refused(capsys):
    """The QUIET direction, and a bypass rather than an error.

    The gate iterates the conditions it read, so a job present in `needs` and
    absent from the workflow file is never looked at. Fed a matrix in which
    exactly that job reports `failure`, every row the gate DID read is `ok` —
    so without the set check it prints eight green rows and exits 0 on a run
    with a failed job in it.

    Reachable because the two sets are two reads of one file at two moments:
    the caller resolved `ci-pr.yaml` when the run started, the gate checks it
    out minutes later. A job renamed on `main` inside that window, or any
    consumer pinning a tag that lags `main`, is this input.
    """
    ctx = needs({})
    ctx["legacy_job"] = {"result": "failure", "outputs": {}}

    with capsys.disabled():
        print("\n--- the input, not just the verdict ---")
        print("event: pull_request   author type: User")
        for job, entry in ctx.items():
            tail = "  <- not in this file's `passed.needs:`" if job == "legacy_job" else ""
            print(f"  {job:<16} {entry['result']}{tail}")

    proc = run(ctx)
    with capsys.disabled():
        print(f"--- exit {proc.returncode} ---")
        print(proc.stderr.rstrip())

    assert proc.returncode == 1
    assert "'legacy_job'" in proc.stderr
    assert "would not have been checked at all" in proc.stderr
    # The eight jobs it CAN read are all consistent, which is what makes this
    # the quiet direction: nothing else in the matrix gives it a reason to fail.
    assert verdict(needs({}))[0] is True


def test_the_verdict_names_how_many_jobs_it_read():
    """A gate that inspected nothing must not be able to phrase it as success."""
    ok, proc = verdict(needs({}))
    assert ok
    assert f"All {len(GATED)} jobs under `passed`" in proc.stdout


def test_an_empty_event_is_refused():
    proc = run(needs({}), event="")
    assert proc.returncode == 1
    assert "EVENT is empty" in proc.stderr


def test_a_non_json_needs_context_is_refused():
    ok = subprocess.run(
        [sys.executable, str(GATE)],
        env={"PATH": "/usr/bin:/bin", "WORKFLOW": str(CI_PR), "NEEDS": "not json",
             "EVENT": "pull_request"},
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 1
    assert "not JSON" in ok.stderr


# ---------------------------------------------------------------------------
# Against the real workflow
# ---------------------------------------------------------------------------


def test_the_gate_covers_every_job_it_needs():
    """Adding a job to `passed`'s `needs:` puts it under the gate with no second edit.

    Read from the file rather than compared to a list, so this asserts the
    coupling instead of restating it. The literal `GATED` above only keeps the
    fixtures readable.
    """
    conditions = ci_verdict.load_conditions(CI_PR, "passed")
    assert [j for j, _ in conditions] == GATED or set(j for j, _ in conditions) == set(
        GATED
    ), "GATED is stale; the fixtures below no longer describe the workflow"


def test_every_condition_in_the_real_workflow_is_evaluable():
    """No job under `passed` may carry a condition this gate cannot read.

    This is the test that fails when somebody edits a job's `if:` and the gate has
    not been taught what they wrote — before the change reaches a consumer, rather
    than as a refused merge in eighteen repositories at once.
    """
    ctx = {
        "detect": {
            "result": "success",
            # `text_edit` false, so no check run is read: an ordinary pull
            # request evaluates every condition without touching the API.
            "outputs": {"rust": "true", "proto": "true", "text_edit": "false"},
        }
    }
    ci_verdict.register_deferred_reference(
        ci_verdict.TEXT_EDIT_REF,
        ci_verdict.make_text_edit_resolver(
            needs=ctx,
            repo="yadgarhq/actions",
            sha=SHA,
            run_id="1",
            check_name="ci / passed",
            token="",
            fetch=no_fetch,
        ),
    )
    # Yaadgaar 442's reference, `false` here, so it reads nothing either.
    ctx["detect"]["outputs"]["config_only"] = "false"
    ci_verdict.register_deferred_reference(
        ci_verdict.CONFIG_ONLY_REF,
        ci_verdict.make_config_only_resolver(
            needs=ctx, repo="yadgarhq/actions", base_ref="main", sha=SHA, token="", fetch=no_fetch
        ),
    )
    try:
        resolve = ci_verdict.make_resolver(
            "pull_request", "User", "yadgarhq/actions", ctx
        )
        for job, condition in ci_verdict.load_conditions(CI_PR, "passed"):
            assert isinstance(ci_verdict.evaluate(condition, resolve), bool), job
    finally:
        ci_verdict._DEFERRED.clear()


# ---------------------------------------------------------------------------
# `ci-release.yaml`'s chart gate (ledger 729)
# ---------------------------------------------------------------------------
#
# THE CONDITION IS EVALUATED, NOT MATCHED AS A STRING, and that is the whole
# difference between this block and the single assertion it replaces. A string
# assertion reds on a literal revert and passes on every OTHER predicate that
# admits a cancelled image, which is the property that actually needs pinning.
# `ci_verdict.evaluate` already reads this dialect — `always()` is in
# `_FUNCTIONS` and the parser's own docstring says parentheses exist "because
# `ci-release.yaml` would need them the moment its `chart` condition is written
# correctly" — so the matrix below runs the real file's real condition.
#
# It sidesteps a second, duller failure too: `prettier` formats YAML in this
# repository's hook chain, so the exact bytes of a folded `if: >-` block are not
# something a test should be asserting on.
#
# `ci-release.yaml` IS NOT GATED BY `ci_verdict.py`. It is tag-triggered and
# publishes rather than merges, so nothing evaluates these conditions in
# anger until a real tag. That is the reason to evaluate them here.


def release_resolver(image_detected, chart_detected, image_result, detect_result="success"):
    """The four references `ci-release.yaml`'s `chart` condition may read.

    LOCAL, AND REFUSES EVERYTHING ELSE. `make_resolver` refuses
    `needs.<job>.result` outright, and rightly — but that refusal is about what
    may justify a job checking LESS under the required merge check, which this
    workflow is not under. Here the success arm has no fact to stand on: "the
    digest exists" is not a property of the tree. The refusal is kept for every
    reference NOT named below, so a condition that grows a fourth one reds this
    matrix instead of being quietly evaluated against a default.
    """
    values = {
        "needs.detect.outputs.image": image_detected,
        "needs.detect.outputs.chart": chart_detected,
        "needs.image.result": image_result,
        # LEDGER 1756 S2b review: `detect` also reads `versions.yaml`, and a
        # failed `detect` must not start `chart` with an empty helm version.
        "needs.detect.result": detect_result,
    }

    def resolve(ref, expr):
        if ref not in values:
            raise ci_verdict.Refused(f"{ref} is not a reference this test supplies ({expr!r})")
        return values[ref]

    return resolve


def chart_condition():
    import yaml

    return yaml.safe_load(CI_RELEASE.read_text(encoding="utf-8"))["jobs"]["chart"]["if"]


# (what `detect` said about the image, what the image job reported, may publish)
#
# The four values GitHub renders for a job result, against the two things
# `detect` can say. `success`/`skipped` are the only results reachable for their
# respective rows — the image job's own `if:` is `needs.detect.outputs.image ==
# 'true'` — and the unreachable combinations are covered by the chart=false
# sweep below rather than invented here.
CHART_MATRIX = [
    ("true", "success", True),
    ("true", "cancelled", False),
    ("true", "failure", False),
    ("false", "skipped", True),
]


@pytest.mark.parametrize("detected,result,may_publish", CHART_MATRIX)
def test_the_release_chart_gate_publishes_only_what_it_can_pin(
    detected, result, may_publish
):
    """A chart is published when it can be pinned, or when there is nothing to pin.

    The cancelled row is the defect. `helm push` would publish the chart built
    from git's `values.yaml`, which by D65 carries a moving tag, because the
    digest-pin step is separately gated on `success` and does not run. Nothing
    errors and nothing reports it.
    """
    got = ci_verdict.evaluate(
        chart_condition(), release_resolver(detected, "true", result)
    )
    assert got is may_publish


@pytest.mark.parametrize("detected,result,_may_publish", CHART_MATRIX)
def test_the_release_chart_gate_never_runs_without_a_chart(detected, result, _may_publish):
    """The paired red for every green above, on the same tree.

    Same matrix with `detect` reporting no `chart/`, where the answer is always
    no. Without this, a condition that had lost its `chart` conjunct entirely
    would still satisfy the test above on all four rows.
    """
    assert (
        ci_verdict.evaluate(
            chart_condition(), release_resolver(detected, "false", result)
        )
        is False
    )


@pytest.mark.parametrize("detect_result", ["failure", "cancelled", "skipped"])
@pytest.mark.parametrize("detected,result", [("true", "success"), ("false", "skipped")])
def test_the_release_chart_gate_never_runs_after_a_failed_detect(detected, result, detect_result):
    """LEDGER 1756 S2b review. `chart` runs under `always()`, so a failed
    `detect` does not skip it. With `chart=true` already set and the versions
    read failed, it would install helm with an empty `version:`. The gate
    requires `detect` to have succeeded."""
    row = release_resolver(detected, "true", result, detect_result)
    assert ci_verdict.evaluate(chart_condition(), row) is False


def test_the_old_release_chart_gate_would_have_published_a_cancelled_image():
    """The bypass transcribed, so the fix is shown to change an outcome.

    `test_the_documented_bypass`'s discipline applied to `ci-release.yaml`: run
    the predicate that shipped and the one in the file over the same row, and
    assert they disagree. A fix nobody can demonstrate changing a verdict is a
    fix nobody can review.
    """
    row = release_resolver("true", "true", "cancelled")
    was = "always() && needs.detect.outputs.chart == 'true' && needs.image.result != 'failure'"
    assert ci_verdict.evaluate(was, row) is True
    assert ci_verdict.evaluate(chart_condition(), row) is False


def test_the_release_chart_gate_still_admits_a_chart_only_repository():
    """`always()` is a deliberate allowance and this is the case that needs it.

    `yadgarhq/config` has a `chart/` and no `Containerfile`, so its image job
    never runs, and it calls `ci-release.yaml@main`. Narrowing this gate to
    demand `success` unconditionally would stop releasing its chart. Stated as
    its own test because the cancelled fix and this allowance pull in opposite
    directions, and only one of them is written in the condition's shape.
    """
    assert (
        ci_verdict.evaluate(
            chart_condition(), release_resolver("false", "true", "skipped")
        )
        is True
    )


def test_the_release_chart_gate_falls_closed_on_an_unexpected_detect_output():
    """`== 'false'` rather than `!= 'true'`, which reads as equivalent.

    `detect` writes the literal `false`. Fed anything else — an empty output
    from a job that did not complete, a typo, a third value — the gate must
    still demand a successful image. Under `!= 'true'` every row here publishes
    an unpinned chart instead.
    """
    for odd in ("", "False", "no", "0"):
        assert (
            ci_verdict.evaluate(
                chart_condition(), release_resolver(odd, "true", "cancelled")
            )
            is False
        ), odd


def test_the_release_chart_gate_pins_the_digest_whenever_it_has_one():
    """The job condition and the step condition are one decision in two places.

    The job may run with no digest only when there is no image at all, so the
    step's `success` test is what turns that allowance into "publish unpinned".
    If the job gate ever widens again without this step widening too, the pair
    goes back to publishing a floating tag in silence.
    """
    import yaml

    chart = yaml.safe_load(CI_RELEASE.read_text(encoding="utf-8"))["jobs"]["chart"]
    pin = [s for s in chart["steps"] if "pin the image by digest" in s.get("name", "")]
    assert len(pin) == 1, "the digest-pin step was renamed or removed"
    assert pin[0]["if"] == "needs.image.result == 'success'"


# ---------------------------------------------------------------------------
# Ledger 685: what a text-only edit's skips have to be worth
# ---------------------------------------------------------------------------
#
# THE BYPASS THIS BLOCK EXISTS FOR, in one sentence: a job fails, the author
# edits the description, the head sha does not move, eight jobs skip, and the
# `ci / passed` those skips produce SUPERSEDES the red one — GitHub gates on the
# latest check run for a context, the ruleset on `main` requires exactly that
# context with `required_approving_review_count: 0` and `bypass_actors: []`, so
# nobody is required to look. `yadgarhq/actions` already carries five
# `ci / passed` check runs on the single commit
# `7c3afdeaa439e1f19e53027593f5e6af0e8f1e73`, so the supersede is measured
# rather than argued.
#
# EVERY GREEN CASE BELOW IS PAIRED WITH A RED ONE ON THE SAME MATRIX, which is
# this file's discipline: "a text-only edit passes" also passes when the
# assertion is dead, so each such case is fed alongside the mutation that must
# redden it.

SHA = "7c3afdeaa439e1f19e53027593f5e6af0e8f1e73"

# THIS RUN. Every fixture's own check run carries it, because the whole subtlety
# is that the run asking the question is itself an answer to it.
OWN_RUN = "34009000000"

# Yaadgaar 1459. The workflow file THIS run executes (the caller's, since
# `ci-pr.yaml` is reusable) and the one every honest sibling run executes too.
OWN_PATH = ".github/workflows/ci-self.yaml"


def check_run(run_id, conclusion="success", status="completed", at="2026-09-06T02:46:12Z"):
    """One entry shaped like the live endpoint's, fields this gate reads included.

    `details_url` is transcribed from a real response rather than invented —
    `https://github.com/yadgarhq/actions/actions/runs/34007636330/job/101417713159`
    — because the self-exclusion matches on the `/runs/<id>/` segment inside it
    and a made-up shape would pin nothing.
    """
    return {
        "id": int(run_id) % 1000000 + (0 if status == "completed" else 1),
        "name": "ci / passed",
        "status": status,
        "conclusion": conclusion,
        "completed_at": at if status == "completed" else None,
        "head_sha": SHA,
        "app": {"id": 15368, "slug": "github-actions"},
        "details_url": (
            f"https://github.com/yadgarhq/actions/actions/runs/{run_id}"
            f"/job/10141{run_id[-4:]}"
        ),
    }


def payload(*runs, total=None):
    return {"total_count": len(runs) if total is None else total, "check_runs": list(runs)}


def no_fetch(url):  # pragma: no cover - the point is that it is never called
    raise AssertionError(f"the gate read {url} on a run that is not a text-only edit")


# The jobs that skip on a text-only edit. Asserted against the workflow in
# `test_every_short_circuited_job_carries_the_conjunct` rather than trusted here.
SHORT_CIRCUITED = [
    "precommit",
    "workflows",
    "vulnerabilities",
    "test",
    "proto",
    "portability",
    "service_immutable",
    "pre_pin_parent",
    "release_ready",
    "hook_tools_adopted",
    "rust_parity",
]


def edited_needs(text_edit="true", **override):
    """The `toJSON(needs)` a text-only edit produces: every `SHORT_CIRCUITED` job
    skips, and two run.

    `detect` and `template` execute — `template` is the job that re-reads the
    edited body, which is the entire point of the short-circuit — and everything
    else reports `skipped`.
    """
    ctx = {}
    for job in GATED:
        default = "skipped" if job in SHORT_CIRCUITED else "success"
        ctx[job] = {"result": override.get(job, default), "outputs": {}}
    ctx["detect"]["outputs"] = {
        "rust": "false",
        "proto": "false",
        "text_edit": text_edit,
    }
    return ctx


def no_sleep(seconds):  # pragma: no cover - the point is that it is never called
    raise AssertionError(f"the gate waited {seconds}s on a run with nothing to wait for")


def gate(
    ctx,
    response,
    run_id=OWN_RUN,
    repo="yadgarhq/actions",
    sha=SHA,
    token="t",
    budget=0,
    sleep=no_sleep,
    clock=lambda: 0.0,
    run_paths=None,
):
    """The real workflow's real conditions, with the check-runs endpoint stubbed.

    `run_paths` maps a run id to the `path` `GET /actions/runs/{id}` returns for
    it, or to an exception to raise. A run it does not name is the caller's own
    workflow, which is what every honest run is.

    IN-PROCESS RATHER THAN THROUGH THE SUBPROCESS, and deliberately: there is no
    way to hand a stubbed API to the gate from the environment, and there must
    not be, or the assertion would be a suggestion. What the subprocess covers
    is that no reference resolves without registration; what this covers is what
    the registration then asserts.
    """
    urls = []
    run_paths = run_paths or {}

    def fetch(url):
        urls.append(url)
        m = re.fullmatch(r"https://api\.github\.com/repos/[^/]+/[^/]+/actions/runs/(\w*)", url)
        if m:
            got = run_paths.get(m.group(1), OWN_PATH)
            if isinstance(got, BaseException):
                raise got
            if isinstance(got, dict):
                return got
            return {"id": int(m.group(1)), "path": got}
        return response(url) if callable(response) else response

    conditions = ci_verdict.load_conditions(CI_PR, "passed")
    ci_verdict.register_deferred_reference(
        ci_verdict.TEXT_EDIT_REF,
        ci_verdict.make_text_edit_resolver(
            needs=ctx,
            repo=repo,
            sha=sha,
            run_id=run_id,
            check_name="ci / passed",
            token=token,
            fetch=fetch,
            sentinels=ci_verdict.text_edit_sentinels(conditions, "ci / passed"),
            budget=budget,
            sleep=sleep,
            clock=clock,
        ),
    )
    # Yaadgaar 442: these fixtures carry no `config_only`, so nothing is read.
    ci_verdict.register_deferred_reference(
        ci_verdict.CONFIG_ONLY_REF,
        ci_verdict.make_config_only_resolver(
            needs=ctx, repo=repo, base_ref="main", sha=sha, token=token, fetch=no_fetch
        ),
    )
    try:
        resolve = ci_verdict.make_resolver("pull_request", "User", repo, ctx)
        ok, rows = ci_verdict.verdict(conditions, ctx, resolve)
        return ok, rows, urls
    finally:
        ci_verdict._DEFERRED.clear()


def test_every_short_circuited_job_carries_the_conjunct():
    """`SHORT_CIRCUITED` is read off the workflow, not kept in step with it by hand.

    The fixtures above would otherwise describe a run the workflow no longer
    produces the day a job is added to or removed from the short-circuit — which
    is the failure mode `test_the_gate_covers_every_job_it_needs` exists for one
    level up.
    """
    conditions = dict(ci_verdict.load_conditions(CI_PR, "passed"))
    carries = [
        job
        for job, cond in conditions.items()
        if cond is not None and "text_edit" in str(cond)
    ]
    assert sorted(carries) == sorted(SHORT_CIRCUITED)
    # THE TWO THAT MUST NOT CARRY IT. `template` re-reads the edited body, which
    # is the only work a text-only edit has; `detect` computes the predicate.
    assert "template" not in carries
    assert "detect" not in carries


def test_a_text_only_edit_carries_a_standing_green_verdict_forward():
    """THE LEGITIMATE EDIT, which the assertion must not break.

    A typo fixed in a description on a commit whose checks passed still
    short-circuits and still reports success. If this reddened, the whole
    short-circuit would be worthless — every consumer would re-run its full
    matrix for every body edit, which is the cost ledger 685 exists to avoid.
    """
    ctx = edited_needs()
    ok, rows, urls = gate(ctx, by_name(lambda: full_run("34007298356", "success")))
    assert ok, [r for r in rows if not r[4]]
    skipped = {r[0] for r in rows if not r[1]}
    assert skipped == set(SHORT_CIRCUITED)
    # Yaadgaar 535: one named read and one full listing, which names the runs
    # that executed the checks. Read once, not once per job.
    listings = [u for u in urls if "/actions/runs/" not in u]
    assert len(listings) == 2, "the standing verdict is read once, not once per job"
    # Yaadgaar 1459: and each run's workflow path once, never per entry.
    runs_read = [u for u in urls if "/actions/runs/" in u]
    assert len(runs_read) == len(set(runs_read)) == 2
    assert len([u for u in urls if check_name_of(u) == "ci / passed"]) == 1


def test_a_text_only_edit_cannot_turn_a_red_run_green():
    """THE BYPASS, CONSTRUCTED AND THEN REFUSED — the pair to the test above.

    Identical job matrix, identical event, identical commit. The only difference
    is the verdict standing on that commit, and that is the whole security
    property: a description edit may carry a green verdict forward and may not
    manufacture one.
    """
    ctx = edited_needs()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(ctx, by_name(lambda: full_run("34007298356", "failure")))
    assert "text-only edit" in str(exc.value)
    assert "'failure'" in str(exc.value)
    assert "editing the description cannot make a red run green" in str(exc.value)


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", "action_required", "neutral", "stale", "skipped"])
def test_only_success_carries_forward(conclusion):
    """Every conclusion that is not `success` refuses, rather than only `failure`.

    A predicate of the shape `!= 'failure'` is the defect this estate has already
    paid for once — `ci-release.yaml`'s `chart` job published from a CANCELLED
    image until ledger 729. Pinned as a matrix so the narrower form cannot be
    written here without a test going red.
    """
    ctx = edited_needs()
    with pytest.raises(ci_verdict.Refused):
        gate(ctx, by_name(lambda: full_run("34007298356", conclusion)))


def test_absence_is_not_success():
    """No prior completed verdict at all — an edit that raced the first run.

    Refused rather than allowed, and the message says why in the words the
    specification used. An author who hits this pushes the branch again; a gate
    that guessed here would be green on a commit nothing had ever checked.
    """
    ctx = edited_needs()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(ctx, payload())
    assert "Absence is not success" in str(exc.value)


def test_the_most_recent_verdict_decides_rather_than_the_best_one():
    """An older green does not rescue a commit whose latest full run went red.

    This is TIGHTER than "a prior completed run concluded success", and the
    difference is reachable: `vulnerabilities` re-runs the same tree against a
    feed that moves, so a commit that passed on Monday can fail on Tuesday with
    no code change. Under the looser rule a body edit would then supersede
    Tuesday's red with Monday's green.
    """
    ctx = edited_needs()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            ctx,
            by_name(
                lambda: full_run("34007298356", "success", at="2026-09-06T02:46:12Z")
                + full_run("34007360583", "failure", at="2026-09-06T02:47:18Z")
            ),
        )
    assert "'failure'" in str(exc.value)


# ---------------------------------------------------------------------------
# The self-exclusion, and what it is load-bearing against
# ---------------------------------------------------------------------------


def naive_latest_not_red(response):
    """The assertion MINUS the self-exclusion, and nothing else — run, not described.

    Deliberately the closest possible neighbour to the real one: same endpoint,
    same `filter=all`, same "read the most recent" rule. The endpoint returns
    newest first, which is what the live probe showed, so this takes entry zero
    and accepts anything that did not conclude `failure`.

    The one line it is missing is the exclusion.
    """
    latest = response["check_runs"][0]
    return latest.get("conclusion") != "failure"


def test_without_the_self_exclusion_the_assertion_reads_its_own_answer():
    """THE SELF-EXCLUSION, DEMONSTRATED RATHER THAN ASSERTED.

    One response, two predicates. It holds this run's own `ci / passed` — created
    when this job started, same name, same commit, newest of the three — and it
    holds the red verdict that actually stands.

    The naive predicate passes, and it passes BECAUSE of the entry belonging to
    the run whose legitimacy is the question. That entry is the newest
    `ci / passed` on the commit — this job created it when it started — and a
    check run that is still running has a NULL conclusion, so "the most recent
    one did not fail" is satisfied by the fact that this run has not finished
    rather than by anything anybody checked. The assertion reads its own answer,
    and the bypass survives the fix that was meant to close it.

    `standing_verdict` refuses the same response, because it drops that entry
    twice over — by state (`status != 'completed'`) and by identity
    (`/runs/<this run id>/` inside `details_url`) — and then reads the newest of
    what is left, which is the red one.
    """
    response = payload(
        check_run(OWN_RUN, None, status="in_progress"),
        check_run("34007298356", "failure", at="2026-09-06T02:46:12Z"),
    )

    assert naive_latest_not_red(response) is True, (
        "the naive predicate should pass here — that is the bypass surviving"
    )

    latest = ci_verdict.standing_verdict(response, OWN_RUN, "ci / passed")
    assert latest["conclusion"] == "failure"
    assert OWN_RUN not in latest["details_url"]


def test_this_runs_own_check_run_is_not_a_standing_verdict():
    """The response holds nothing BUT this run's own entry, which is the live shape.

    THIS IS THE SELF-EXCLUSION'S CASE, NOT THE FILTER'S, and the distinction is
    a correction to what this docstring used to say. It claimed the endpoint's
    default returns one check run per NAME, so that `filter=all` is what makes
    prior entries visible. Re-measured on `yadgarhq/actions` on 2026-09-09, that
    is false: `7c3afde` returns `total_count: 5` under the default and under
    `filter=all` alike, because `filter=latest` dedups per check SUITE and each
    workflow run opens its own. `check_runs_url`'s docstring carries the numbers
    and the caveat.

    What produces the shape below is therefore a commit whose only `ci / passed`
    is the one this run created when it started — the first run on a fresh push,
    or an edit that raced it.

    So the gate must refuse here rather than resolve, and it does: nothing
    completed, therefore no standing verdict, therefore no skip is earned.
    """
    response = payload(check_run(OWN_RUN, None, status="in_progress"))
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.standing_verdict(response, OWN_RUN, "ci / passed")
    assert "Absence is not success" in str(exc.value)


def test_a_completed_check_run_of_this_same_run_is_still_excluded():
    """The identity test, exercised where the state test cannot help.

    A re-run of THIS run reuses the run id and completes its earlier attempt, so
    an entry can be both `completed` and this run's own. Excluded by
    `details_url` rather than by status, which is why both tests are there.
    """
    response = payload(check_run(OWN_RUN, "success", status="completed"))
    with pytest.raises(ci_verdict.Refused):
        ci_verdict.standing_verdict(response, OWN_RUN, "ci / passed")


def test_filter_all_is_in_the_query():
    """`filter=all`, pinned as a SUPERSET rather than as the load-bearing part.

    Measurement says the default already returns the prior verdicts here, so
    this pins belt-and-braces rather than the property the gate rests on. The
    property is the self-exclusion, and the tests above it are the ones that
    would go red if it were removed.
    """
    url = ci_verdict.check_runs_url("yadgarhq/actions", SHA, "ci / passed")
    assert "filter=all" in url
    assert f"/commits/{SHA}/check-runs" in url
    assert "check_name=ci%20%2F%20passed" in url


def test_a_truncated_response_is_refused():
    """More check runs exist than were returned, so the newest may not be here."""
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.standing_verdict(
            payload(check_run("34007298356", "success"), total=101),
            OWN_RUN,
            "ci / passed",
        )
    assert "may not be among them" in str(exc.value)


def test_an_ordinary_pull_request_reads_no_check_runs():
    """`text_edit` false: the API is not touched, so the permission is not exercised.

    An outage, a rate limit or a missing `checks: read` cannot redden a run that
    is checking everything anyway — only one that is checking almost nothing.
    """
    ctx = edited_needs(text_edit="false")
    for job in SHORT_CIRCUITED:
        ctx[job]["result"] = "success"
    ctx["test"]["result"] = "skipped"
    ctx["proto"]["result"] = "skipped"
    ctx["rust_parity"]["result"] = "skipped"  # payload() reports rust false
    ok, rows, urls = gate(ctx, payload(), token="")
    assert ok, [r for r in rows if not r[4]]
    assert urls == []


def test_a_missing_permission_reddens_the_gate(monkeypatch):
    """HTTP 403 — a caller that never granted `checks: read` — refuses, loudly.

    THE FAILURE MOST LIKELY TO HAPPEN IN PRACTICE, because a called workflow's
    token can only be narrowed by its caller: declaring `checks: read` in
    `ci-pr.yaml` does nothing for a consumer whose `uses:` line grants only
    `contents: read`. That consumer must not merge on a run it could not verify.
    """

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(ci_verdict.urllib.request, "urlopen", boom)
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.fetch_check_runs("https://api.github.com/x", "token")
    assert "HTTP 403" in str(exc.value)
    assert "checks: read" in str(exc.value)


def test_no_token_refuses_before_it_asks():
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.fetch_check_runs("https://api.github.com/x", "")
    assert "Absence is not success" in str(exc.value)


def test_the_685_bypass_against_the_predicate_it_replaced(capsys):
    """THE BEFORE AND THE AFTER, on ONE matrix — the pair to read first here.

    The same `toJSON(needs)` a text-only edit produces, run through both
    predicates, with a RED verdict standing on the commit:

        the shell loop `ci_verdict.py` replaced   success
        this gate                                 refuses

    The loop is not wrong about the results it reads. `precommit`, `workflows`,
    `vulnerabilities`, `test`, `proto`, `portability` and `service_immutable` all
    genuinely reported `skipped`, and `skipped` genuinely is a legitimate result
    for jobs whose condition was false. What it cannot ask is what the skips were
    bought with, and on this matrix they were bought with a description edit on a
    commit whose checks had failed.

    Printed rather than asserted blind, so the failure is legible.
    """
    ctx = edited_needs()
    assert legacy_predicate(ctx, "pull_request") is True

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(ctx, by_name(lambda: full_run("34007298356", "failure")))

    print("the matrix both predicates were given:")
    for job in GATED:
        print(f"  {job:<18} {ctx[job]['result']}")
    print("\nthe verdict standing on this commit: ci / passed = failure")
    print(f"\nthe loop this gate replaced: success\nthis gate: {exc.value}")
    assert "no green verdict to carry forward" in str(exc.value)


# ---------------------------------------------------------------------------
# What makes "text-only" a FACT rather than an inference
# ---------------------------------------------------------------------------
#
# THE MUTATION THIS BLOCK EXISTS FOR fails OPEN, which is why it is here rather
# than filed as a nicety. Delete the `[ "$BASE_CHANGED" = false ]` conjunct from
# the `detect` step below and every other test in this file stays green — the
# gate would then read `text_edit=true` on a BASE RETARGET, eight jobs would
# skip, and the standing verdict carried forward would belong to a pull request
# that proposed a different diff. GitHub fires `edited` for a changed title, a
# changed body AND a changed base branch, and only the last one alters what the
# pull request proposes without moving its head sha.
#
# THE STEP IS EXECUTED RATHER THAN GREPPED. A regex over the script would pass
# against a conjunct that had been rewritten into something weaker; running the
# real lines under `bash` cannot. The `env:` block is asserted separately,
# because the execution supplies `ACTION` and `BASE_CHANGED` directly and so
# cannot see where the workflow reads them from.


def detect_predicate_step():
    """The `detect` job's `text_edit` step, parsed out of the real workflow."""
    import yaml

    steps = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))["jobs"]["detect"]["steps"]
    matching = [s for s in steps if s.get("id") == "e"]
    assert len(matching) == 1, (
        "the `detect` job no longer has exactly one step with `id: e`, so this "
        "block is asserting against a workflow that no longer exists"
    )
    return matching[0]


def run_detect_predicate(tmp_path, action, base_changed):
    """Run the step's script verbatim and hand back the `text_edit` it wrote."""
    import os
    import shutil

    script = tmp_path / "detect_predicate.sh"
    script.write_text(detect_predicate_step()["run"], encoding="utf-8")
    output = tmp_path / "github_output"
    summary = tmp_path / "github_step_summary"
    output.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    proc = subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(script)],
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "ACTION": action,
            "BASE_CHANGED": base_changed,
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    written = dict(
        line.split("=", 1)
        for line in output.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    assert "text_edit" in written, output.read_text(encoding="utf-8")
    return written["text_edit"]


@pytest.mark.parametrize(
    ("action", "base_changed", "expected"),
    [
        # The edit the short-circuit exists for: a title or a body changed.
        ("edited", "false", "true"),
        # THE ONE THAT FAILS OPEN WITHOUT THE CONJUNCT. `edited` fired, and the
        # base branch is what changed, so the pull request now proposes a diff
        # against a base nothing on this sha was ever checked against.
        ("edited", "true", "false"),
        # Everything else is an ordinary run and checks everything.
        ("synchronize", "false", "false"),
        ("opened", "false", "false"),
        ("reopened", "false", "false"),
        ("", "false", "false"),
    ],
)
def test_the_predicate_requires_both_an_edit_and_an_unchanged_base(
    tmp_path, action, base_changed, expected
):
    """`ACTION = edited` AND `BASE_CHANGED = false`, both, run rather than read.

    Delete either conjunct from `ci-pr.yaml`'s `detect` step and one row here
    goes red naming the row that broke. The `edited`/`true` row is the one that
    matters: it is the only row whose expected value is `false` while the
    action alone would say `true`, so it is the row that the
    `BASE_CHANGED = false` conjunct — and nothing else in this suite — holds up.
    """
    assert run_detect_predicate(tmp_path, action, base_changed) == expected, (
        f"action={action!r} base_changed={base_changed!r} must produce "
        f"text_edit={expected!r}; the `detect` step's predicate must require "
        f"BOTH `$ACTION = edited` AND `$BASE_CHANGED = false`"
    )


def test_the_predicate_reads_the_event_rather_than_being_told():
    """WHERE the two values come from, which executing the script cannot show.

    `run_detect_predicate` supplies `ACTION` and `BASE_CHANGED` itself, so a
    workflow that computed `BASE_CHANGED` as `github.event.changes.base == null`
    — the guard inverted — would leave every row above green. Pinned by exact
    string rather than by substring: `github.sha` contains `sha` too.
    """
    env = detect_predicate_step().get("env") or {}
    assert env.get("ACTION") == "${{ github.event.action }}"
    assert env.get("BASE_CHANGED") == "${{ github.event.changes.base != null }}"


# ---------------------------------------------------------------------------
# The remaining halves of the assertion, each pinned on its own
# ---------------------------------------------------------------------------


def test_an_unfinished_check_run_belonging_to_ANOTHER_run_is_not_a_verdict():
    """`status == "completed"`, pinned where the self-exclusion cannot stand in.

    Every other test of an in-progress entry uses THIS run's own, which the
    identity test drops anyway — so the state test had no case of its own and
    deleting it changed no result. A concurrent full run that has not finished
    is the case that separates them: a foreign `details_url`, no conclusion yet,
    and nothing whatever proved about the commit.
    """
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.standing_verdict(
            payload(check_run("34007298356", None, status="in_progress")),
            OWN_RUN,
            "ci / passed",
        )
    assert "Absence is not success" in str(exc.value)


def test_the_newest_FINISHED_verdict_decides_rather_than_the_newest_entry():
    """The pair to the test above: an unfinished newer entry does not displace it.

    A push, then an edit while the new full run is still going, is exactly this
    shape. The verdict that stands is the completed one.
    """
    latest = ci_verdict.standing_verdict(
        payload(
            check_run("34009111111", None, status="in_progress"),
            check_run("34007298356", "success", at="2026-09-06T02:46:12Z"),
        ),
        OWN_RUN,
        "ci / passed",
    )
    assert latest["conclusion"] == "success"


def test_a_text_only_edit_racing_an_unfinished_run_refuses_with_no_wait_budget():
    """The same case through the resolver, with the MESSAGE asserted.

    A bare `pytest.raises` would pass either way here: with the state test gone
    the resolver reads a `None` conclusion, finds it is not `success` and
    refuses with different words. The words are what tells the two apart.

    `gate()` gives no wait budget by default. With one, this same response is
    waited on until the bound and then refused — yaadgaar 440's tests below.
    """
    ctx = edited_needs()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(ctx, payload(check_run("34007298356", None, status="in_progress")))
    assert "Absence is not success" in str(exc.value)


def test_an_unknown_run_id_refuses_rather_than_reading_the_prior_entry():
    """No run id means no self-exclusion, and no self-exclusion means no verdict.

    An empty `RUN_ID` makes the exclusion match nothing, so every entry —
    including this run's own — reads as a prior one. Refused up front instead,
    and this is the only test of that refusal: deleting it otherwise changes
    nothing any other test looks at.
    """
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.standing_verdict(
            payload(check_run("34007298356", "success")), "", "ci / passed"
        )
    assert "cannot be told apart" in str(exc.value)


def gate_step():
    """The `passed` job's step that runs the gate, found by the input it takes."""
    import yaml

    steps = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))["jobs"]["passed"]["steps"]
    matching = [s for s in steps if "NEEDS" in (s.get("env") or {})]
    assert len(matching) == 1, "the `passed` job no longer has one gate step"
    return matching[0]


def test_the_gate_is_given_the_commit_the_check_runs_actually_live_on():
    """`HEAD_SHA`, `RUN_ID` and `GH_TOKEN`, pinned by exact string.

    Each is a silent hole rather than a loud one. `github.sha` on a
    `pull_request` event is the ephemeral MERGE commit, which carries no check
    runs, so the gate would refuse every edit and the short-circuit would be
    dead weight nobody noticed. A missing `RUN_ID` or `GH_TOKEN` refuses too.
    All three fail CLOSED, which is why they are pinned here rather than
    demonstrated with a constructed bypass — but a gate nobody can satisfy gets
    deleted, and the deletion is the hole.

    Exact equality rather than substring: `github.sha` contains `sha`.
    """
    env = gate_step().get("env") or {}
    assert env.get("HEAD_SHA") == "${{ github.event.pull_request.head.sha }}"
    assert env.get("RUN_ID") == "${{ github.run_id }}"
    assert env.get("GH_TOKEN") == "${{ github.token }}"


def test_the_workflow_grants_the_permission_the_read_needs():
    """`checks: read`, declared. Without it the gate 403s and refuses every edit.

    Declaring it here does not GRANT it — a called workflow's token can only be
    narrowed by its caller — but dropping it caps every caller at nothing, and
    that is a change no test would otherwise report.
    """
    import yaml

    permissions = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))["permissions"]
    assert permissions.get("checks") == "read"
    assert permissions.get("contents") == "read"


# ---------------------------------------------------------------------------
# Yaadgaar 440: a text-only edit racing the full run on the SAME commit
# ---------------------------------------------------------------------------
#
# WHAT HAPPENED, transcribed rather than described. `fan_out.py` moves an open
# bot pull request with a file write (`synchronize`) and then a body update
# (`edited`) seconds apart, so two `pull_request` runs start on one head sha.
# On yadgarhq/yadgar#94 (head `c28c9e3`, 2026-10-26) the full run 40354995949
# and the text-only run 40354998584 started one second apart. The text-only
# run's `ci / passed` ran 16:01:14-16:01:25. The full run's `ci / passed` was
# not CREATED until 16:02:35, because `passed` starts only after every job it
# needs has finished. So at the moment the gate looked, no `ci / passed` of any
# other run existed on the commit, the gate refused ("Absence is not success"),
# and that red check run kept the commit rollup at FAILURE after the full run
# went green. The fixture is the live endpoint's response for that commit,
# trimmed to the fields this gate reads.

Y94 = json.loads(
    (ROOT / "scripts" / "tests" / "fixtures" / "ci_verdict" / "yadgar-94-c28c9e3.json").read_text(
        encoding="utf-8"
    )
)
Y94_SHA = "c28c9e37161e067f86d99c0470fef8932007696f"
Y94_FULL = "40354995949"
Y94_EDIT = "40354998584"


def epoch(stamp):
    import datetime

    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


# The text-only run's gate step, inside the 16:01:14-16:01:25 window of its job.
Y94_GATE_AT = epoch("2026-10-26T16:01:20Z")


def check_name_of(url):
    import urllib.parse

    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return (query.get("check_name") or [None])[0]


def y94_at(t, url):
    """The endpoint's answer for `url` as it stood at time `t`, replayed.

    A check run not yet started is absent. One started and not yet finished is
    `in_progress` with no conclusion. The text-only run's OWN `ci / passed` stays
    in progress throughout, because the run under test is still running while
    it waits; the 16:01:25 failure in the fixture is the shipped gate's outcome.
    """
    name = check_name_of(url)
    runs = []
    for r in Y94["check_runs"]:
        if epoch(r["started_at"]) > t:
            continue
        r = dict(r)
        own = f"/runs/{Y94_EDIT}/" in r["details_url"] and r["name"] == "ci / passed"
        if own or epoch(r["completed_at"]) > t:
            r.update(status="in_progress", conclusion=None, completed_at=None)
        if name is None or r["name"] == name:
            runs.append(r)
    return {"total_count": len(runs), "check_runs": runs}


class Clock:
    """A clock that moves only when the gate sleeps, so no test waits for real.

    CAPPED, so a regression that resets the deadline each poll fails here in
    milliseconds rather than hanging the suite: no test needs more than 100
    sleeps (1800 s at 30 s is 60).
    """

    MAX_SLEEPS = 100

    def __init__(self, start=0.0):
        self.now = start
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if len(self.sleeps) > self.MAX_SLEEPS:
            raise AssertionError(f"the gate slept {len(self.sleeps)} times; its bound is not holding")
        self.now += seconds


def job_run(run_id, job, status="completed", conclusion="success", sha=SHA):
    """A check run of another job, `ci / <job>`, in run `run_id`."""
    r = check_run(run_id, conclusion, status=status)
    r["name"] = f"ci / {job}"
    r["head_sha"] = sha
    return r


def full_run_in_progress(run_id, sha=SHA):
    """A full run whose gated jobs are still working: its `ci / passed` does not exist yet."""
    return [job_run(run_id, "detect", sha=sha)] + [
        job_run(run_id, job, status="in_progress", conclusion=None, sha=sha)
        for job in SHORT_CIRCUITED
    ]


def text_only_run(run_id, sha=SHA):
    """A text-only sibling: every short-circuited job skipped, its `passed` waiting."""
    runs = [job_run(run_id, "detect", sha=sha)]
    runs += [job_run(run_id, job, conclusion="skipped", sha=sha) for job in SHORT_CIRCUITED]
    passed = check_run(run_id, None, status="in_progress")
    passed["head_sha"] = sha
    return runs + [passed]


def by_name(runs):
    """A stubbed endpoint over `runs()` that honours `check_name` the way GitHub does."""

    def respond(url):
        name = check_name_of(url)
        picked = [r for r in runs() if name is None or r["name"] == name]
        return payload(*picked)

    return respond


def test_yadgar_94_reproduces_the_shipped_refusal():
    """THE DEFECT, from the real response: no `ci / passed` but this run's own.

    Characterization rather than RED: `standing_verdict` is unchanged by this
    fix, so this passes before and after. It pins that the race is real in the
    data and that the shipped rule, applied once at 16:01:20, refuses it — and
    that the SAME rule over the response as it stood at 16:02:50 accepts the
    full run's green. That second half is the documented workaround (re-run the
    red run), which is why waiting adds no new acceptance.
    """
    url = ci_verdict.check_runs_url("yadgarhq/yadgar", Y94_SHA, "ci / passed")
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.standing_verdict(y94_at(Y94_GATE_AT, url), Y94_EDIT, "ci / passed")
    assert "Absence is not success" in str(exc.value)
    later = ci_verdict.standing_verdict(
        y94_at(epoch("2026-10-26T16:02:50Z"), url), Y94_EDIT, "ci / passed"
    )
    assert later["conclusion"] == "success"
    assert f"/runs/{Y94_FULL}/" in later["details_url"]


def test_yadgar_94_waits_for_the_full_run_and_carries_its_verdict():
    """THE FIX, on the real timeline: wait for the sibling, then carry what it found."""
    clock = Clock(Y94_GATE_AT)
    ok, rows, urls = gate(
        edited_needs(),
        lambda url: y94_at(clock.now, url),
        run_id=Y94_EDIT,
        repo="yadgarhq/yadgar",
        sha=Y94_SHA,
        budget=1800,
        sleep=clock.sleep,
        clock=clock,
    )
    assert ok, [r for r in rows if not r[4]]
    assert clock.sleeps, "the gate must have waited: the full run had no verdict yet"
    assert clock.now >= epoch("2026-10-26T16:02:47Z")
    # Yaadgaar 1459: the workflow runs are read too, each once.
    assert all(
        f"/commits/{Y94_SHA}/check-runs" in u or "/actions/runs/" in u for u in urls
    )
    runs_read = [u for u in urls if "/actions/runs/" in u]
    assert len(runs_read) == len(set(runs_read))


def test_absence_with_no_sibling_refuses_without_waiting():
    """Fail-closed stays immediate: nothing on the commit but this run's own entry."""
    clock = Clock()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(lambda: [check_run(OWN_RUN, None, status="in_progress")]),
            budget=1800,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Absence is not success" in str(exc.value)
    assert clock.sleeps == []


def test_this_runs_own_jobs_are_not_a_sibling_to_wait_for():
    """This run's own entries are excluded by identity here too."""
    clock = Clock()
    own = [job_run(OWN_RUN, j, status="in_progress", conclusion=None) for j in SHORT_CIRCUITED]
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(lambda: own + [check_run(OWN_RUN, None, status="in_progress")]),
            budget=1800,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Absence is not success" in str(exc.value)
    assert clock.sleeps == []


def test_a_text_only_sibling_is_not_waited_for():
    """Two racing edits with no full run must not wait on each other.

    The sibling skipped every short-circuited job, so it checked nothing and has
    no verdict of its own to bring. Waiting on it would make two quick body
    edits hold each other until the bound.
    """
    clock = Clock()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(
                lambda: text_only_run("34009222222")
                + [check_run(OWN_RUN, None, status="in_progress")]
            ),
            budget=1800,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Absence is not success" in str(exc.value)
    assert clock.sleeps == []


def test_a_full_sibling_that_never_finishes_refuses_at_the_bound():
    """The wait is bounded, and the bound ends in a refusal, never a pass."""
    clock = Clock()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(lambda: full_run_in_progress("34009333333")),
            budget=290,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Absence is not success" in str(exc.value)
    assert "34009333333" in str(exc.value)
    # 290 is not a multiple of the poll interval, so the last sleep must be cut short.
    assert clock.sleeps and sum(clock.sleeps) == 290
    assert clock.now == 290


def test_a_full_sibling_that_finishes_red_is_refused():
    """Waiting carries the sibling's verdict, whatever it is. Red stays red."""
    clock = Clock()

    def runs():
        if clock.now < 60:
            return full_run_in_progress("34009444444")
        return full_run("34009444444", "failure")

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=1800, sleep=clock.sleep, clock=clock)
    assert "'failure'" in str(exc.value)
    assert clock.sleeps


def test_a_sibling_still_in_detect_is_waited_for():
    """A sibling whose short-circuited jobs have no check runs yet may be a full run.

    Until `detect` finishes, the two kinds of run look alike. Treated as pending,
    which costs seconds for a text-only sibling and is what closes the gap for a
    full one.
    """
    clock = Clock()

    def runs():
        if clock.now < 30:
            return [job_run("34009555555", "detect", status="in_progress", conclusion=None)]
        if clock.now < 90:
            return full_run_in_progress("34009555555")
        return full_run("34009555555", "success")

    ok, rows, _ = gate(edited_needs(), by_name(runs), budget=1800, sleep=clock.sleep, clock=clock)
    assert ok, [r for r in rows if not r[4]]
    assert clock.sleeps


def test_a_run_on_another_commit_is_not_waited_for():
    """A sibling whose `head_sha` is not this commit is no sibling."""
    clock = Clock()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(lambda: full_run_in_progress("34009666666", sha="0" * 40)),
            budget=1800,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Absence is not success" in str(exc.value)
    assert clock.sleeps == []


def test_a_verdict_from_another_commit_is_never_carried():
    """A green `ci / passed` whose `head_sha` is not this commit carries nothing."""
    foreign = full_run("34007298356", "success", sha="0" * 40)
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: foreign))
    assert "another commit" in str(exc.value)


def test_a_check_run_of_another_workflow_is_not_waited_for():
    """CodeQL and the caller's own jobs share the commit and are no `ci` verdict."""
    clock = Clock()
    other = job_run("34009777777", "x", status="in_progress", conclusion=None)
    other["name"] = "Analyze (rust)"
    with pytest.raises(ci_verdict.Refused):
        gate(edited_needs(), by_name(lambda: [other]), budget=1800, sleep=clock.sleep, clock=clock)
    assert clock.sleeps == []


def test_only_absence_waits():
    """A truncated response refuses at once; only absence earns a wait."""
    clock = Clock()
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            payload(*full_run_in_progress("34009888888"), total=500),
            budget=1800,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "may not be among them" in str(exc.value)
    assert clock.sleeps == []


def test_the_sibling_listing_is_paged_and_bounded():
    """The unfiltered listing pages to `total_count`, and refuses past its bound."""
    seen = []

    def fetch(url):
        seen.append(url)
        return {"total_count": 150, "check_runs": [{}] * (100 if url.endswith("page=1") else 50)}

    runs = ci_verdict.fetch_all_check_runs(fetch, "yadgarhq/actions", SHA)
    assert len(runs) == 150
    assert len(seen) == 2
    assert all(f"/commits/{SHA}/check-runs" in u and "check_name" not in u for u in seen)

    def short(url):
        seen.append(url)
        return {"total_count": 150, "check_runs": [{}] * (100 if url.endswith("page=1") else 0)}

    # An empty page ends the listing even when `total_count` says more exist.
    seen.clear()
    assert len(ci_verdict.fetch_all_check_runs(short, "yadgarhq/actions", SHA)) == 100
    assert len(seen) == 2

    def endless(url):
        return {"total_count": 10**6, "check_runs": [{}] * 100}

    with pytest.raises(ci_verdict.Refused):
        ci_verdict.fetch_all_check_runs(endless, "yadgarhq/actions", SHA)


def test_the_sentinels_are_read_off_the_workflow():
    """The jobs that tell a full sibling from a text-only one are the conjunct's jobs."""
    conditions = ci_verdict.load_conditions(CI_PR, "passed")
    assert sorted(ci_verdict.text_edit_sentinels(conditions, "ci / passed")) == sorted(
        f"ci / {j}" for j in SHORT_CIRCUITED
    )


def test_a_sentinel_is_a_job_carrying_the_conjunct_and_no_other():
    """A condition that reads another `needs.` output does not make a sentinel."""
    conditions = [
        ("detect", "github.event_name != 'push'"),
        ("proto", "needs.detect.outputs.proto == 'true'"),
        ("precommit", f"github.event_name != 'push' && {ci_verdict.TEXT_EDIT_REF} != 'true'"),
        ("template", None),
    ]
    assert ci_verdict.text_edit_sentinels(conditions, "ci / passed") == ("ci / precommit",)
    assert ci_verdict.text_edit_sentinels(conditions, "passed") == ()


def test_no_sentinel_job_renames_its_check_run():
    """A sentinel's check run is `ci / <job id>` only while the job has no `name:`.

    With a `name:` the check run would carry that name instead, the sentinel
    would never match, every text-only sibling would read as undetermined, and
    two racing edits would wait on each other until the bound.
    """
    import yaml

    jobs = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))["jobs"]
    assert [j for j in SHORT_CIRCUITED if "name" in jobs[j]] == []


def test_a_sentinel_not_completed_does_not_read_as_skipped():
    """`skipped` counts only on a COMPLETED check run.

    GitHub sets no conclusion before completion, so this entry is malformed on
    purpose: the guard must not rest on that convention alone.
    """
    clock = Clock()

    def runs():
        if clock.now < 30:
            return [job_run("34009131313", "detect")] + [
                job_run("34009131313", job, status="queued", conclusion="skipped")
                for job in SHORT_CIRCUITED
            ]
        return full_run("34009131313", "success")

    ok, rows, _ = gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert ok, [r for r in rows if not r[4]]
    assert clock.sleeps == [30]


def test_the_passed_job_outlives_the_wait_bound():
    """ADR-1033: `passed` carries a `timeout-minutes` above the default bound.

    The wait holds a runner slot, so the job needs its own ceiling, and a
    ceiling below the bound would cancel a wait that was still allowed.
    """
    import yaml

    job = yaml.safe_load(CI_PR.read_text(encoding="utf-8"))["jobs"]["passed"]
    minutes = job.get("timeout-minutes")
    assert isinstance(minutes, int)
    # The bound plus five minutes for checkout, setup and the gate itself.
    assert minutes * 60 >= ci_verdict.DEFAULT_WAIT_SECONDS + 300
    assert minutes <= 30


def test_a_full_sibling_between_its_last_job_and_its_passed_is_waited_for():
    """Every gated job finished, `ci / passed` not yet created: still a full run.

    On #94 that gap was two seconds (`test` done 16:02:33, `passed` created
    16:02:35). Its sentinels concluded `success`, not `skipped`, which is what
    tells it from a text-only run.
    """
    clock = Clock()

    def runs():
        if clock.now < 30:
            return [job_run("34009121212", "detect")] + [
                job_run("34009121212", job) for job in SHORT_CIRCUITED
            ]
        return full_run("34009121212", "success")

    ok, rows, _ = gate(edited_needs(), by_name(runs), budget=1800, sleep=clock.sleep, clock=clock)
    assert ok, [r for r in rows if not r[4]]
    assert clock.sleeps == [30]


def test_no_sentinels_refuses_without_waiting():
    """A gate that cannot tell a full run from a text-only one does not wait."""
    clock = Clock()
    resolve = ci_verdict.make_text_edit_resolver(
        needs=edited_needs(),
        repo="yadgarhq/actions",
        sha=SHA,
        run_id=OWN_RUN,
        check_name="ci / passed",
        token="t",
        fetch=by_name(lambda: full_run_in_progress("34009999999")),
        sentinels=(),
        budget=1800,
        sleep=clock.sleep,
        clock=clock,
    )
    with pytest.raises(ci_verdict.Refused):
        resolve("x")
    assert clock.sleeps == []


@pytest.mark.parametrize("value", ["-1", "ten", "1.5"])
def test_an_unreadable_wait_bound_refuses(value, monkeypatch):
    monkeypatch.setenv("CARRY_FORWARD_WAIT_SECONDS", value)
    with pytest.raises(ci_verdict.Refused):
        ci_verdict.wait_budget()


def test_main_arms_the_wait_with_the_workflows_sentinels(monkeypatch):
    """`main()` passes the bound and the sentinels; the resolver's defaults wait for nothing."""
    seen = {}
    real = ci_verdict.make_text_edit_resolver

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    monkeypatch.setattr(ci_verdict, "make_text_edit_resolver", spy)
    monkeypatch.delenv("CARRY_FORWARD_WAIT_SECONDS", raising=False)
    ctx = edited_needs(text_edit="false")
    for job in SHORT_CIRCUITED:
        ctx[job]["result"] = "success"
    ctx["test"]["result"] = "skipped"
    ctx["proto"]["result"] = "skipped"
    # REPO is unset here, and `hook_tools_adopted` runs in yadgarhq/actions only.
    ctx["hook_tools_adopted"]["result"] = "skipped"
    ctx["rust_parity"]["result"] = "skipped"
    monkeypatch.setenv("NEEDS", json.dumps(ctx))
    monkeypatch.setenv("EVENT", "pull_request")
    monkeypatch.setenv("WORKFLOW", str(CI_PR))
    try:
        assert ci_verdict.main() == 0
    finally:
        ci_verdict._DEFERRED.clear()
    assert seen["budget"] == ci_verdict.DEFAULT_WAIT_SECONDS
    assert sorted(seen["sentinels"]) == sorted(f"ci / {j}" for j in SHORT_CIRCUITED)


def test_the_wait_bound_defaults_to_the_measured_ceiling(monkeypatch):
    monkeypatch.delenv("CARRY_FORWARD_WAIT_SECONDS", raising=False)
    assert ci_verdict.wait_budget() == ci_verdict.DEFAULT_WAIT_SECONDS == 1500
    monkeypatch.setenv("CARRY_FORWARD_WAIT_SECONDS", "0")
    assert ci_verdict.wait_budget() == 0


def test_check_runs_token_is_not_forwarded_on_redirect(monkeypatch):
    """The bearer rides `unredirected_hdrs`, so urllib drops it on a redirect hop."""
    seen = []

    def urlopen(req, timeout=None):
        seen.append(req)
        raise OSError("stop")

    monkeypatch.setattr(ci_verdict.urllib.request, "urlopen", urlopen)
    with pytest.raises(Exception):
        ci_verdict.fetch_check_runs("https://api.github.com/x", "secret-token")
    req = seen[0]
    assert req.get_header("Authorization") == "Bearer secret-token"
    assert "Authorization" not in req.headers
    hop = ci_verdict.urllib.request.HTTPRedirectHandler().redirect_request(
        req, None, 302, "Found", {}, "https://elsewhere.example/x")
    assert hop is not None
    assert hop.get_header("Authorization") is None


# ---------------------------------------------------------------------------
# Yaadgaar 535: only a run that executed the checks supplies the verdict
# ---------------------------------------------------------------------------
#
# Seen on yadgarhq/platform#74 (head `c33996e`, 2026-11-02). The full run
# 41487317873 took about 12.5 minutes to its `ci / passed`. A body edit's
# text-only run 41487318626 waited the 600 s bound and refused. A second body
# edit's text-only run 41488858433 then read THAT refusal as the standing
# verdict and refused at once, without waiting for the full run, which later
# concluded success. A text-only run checked nothing, so its `ci / passed`
# carries nothing: the verdict that stands is the newest one from a run whose
# sentinels show it executed the checks.

FULL = "41487317873"
EDIT_1 = "41487318626"


def full_run(run_id, conclusion="success", at="2026-09-06T02:46:12Z", sha=SHA):
    """A finished full run: its sentinels executed, its `ci / passed` concluded.

    `test` and `proto` are `skipped`, as in any repository with no Rust and no
    vendored contract, so "any sentinel skipped" cannot pass for "text-only".
    """
    runs = [job_run(run_id, "detect", sha=sha)]
    for job in SHORT_CIRCUITED:
        runs.append(
            job_run(run_id, job, conclusion="skipped" if job in ("test", "proto") else "success", sha=sha)
        )
    passed = check_run(run_id, conclusion, at=at)
    passed["head_sha"] = sha
    return runs + [passed]


def text_only_done(run_id, conclusion, at="2026-09-06T02:50:00Z", sha=SHA):
    """A finished text-only run: every sentinel skipped, its `ci / passed` concluded."""
    runs = text_only_run(run_id, sha=sha)[:-1]
    passed = check_run(run_id, conclusion, at=at)
    passed["head_sha"] = sha
    return runs + [passed]


def test_535_a_text_only_failure_does_not_stand_while_a_full_run_is_checking():
    """(a) The platform#74 poisoning: the earlier edit's red is not the verdict.

    Only another text-only run's FAILURE is completed, and the full run is
    still checking. The gate waits for the full run and carries its green.
    """
    clock = Clock()

    def runs():
        mine = [check_run(OWN_RUN, None, status="in_progress")]
        edit = text_only_done(EDIT_1, "failure")
        if clock.now < 120:
            return mine + edit + full_run_in_progress(FULL)
        return mine + edit + full_run(FULL, "success", at="2026-09-06T03:00:00Z")

    ok, rows, _ = gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert ok, [r for r in rows if not r[4]]
    assert clock.now >= 120, "the gate must have waited for the full run"


def test_535_the_bound_reached_with_a_full_run_still_checking_refuses():
    """(b) At the bound the gate refuses. It never passes, and never cites the edit's red."""
    clock = Clock()

    def runs():
        return text_only_done(EDIT_1, "failure") + full_run_in_progress(FULL)

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert FULL in str(exc.value)
    assert f"Waited 600s" in str(exc.value)
    assert EDIT_1 not in str(exc.value)
    assert clock.now == 600


def test_535_a_full_run_failure_still_reddens_a_text_only_edit():
    """(c) A full run's red stands, whatever text-only verdict is newer.

    The laundering case: an earlier text-only run carried a green forward,
    then a newer full run went red. The text-only green is newer than the red
    and must not be read over it.
    """
    runs = (
        full_run("34007298356", "success", at="2026-09-06T02:46:12Z")
        + full_run("34007360583", "failure", at="2026-09-06T02:47:18Z")
        + text_only_done(EDIT_1, "success", at="2026-09-06T02:49:00Z")
    )
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs))
    assert "'failure'" in str(exc.value)
    assert "34007360583" in str(exc.value)


def test_535_a_text_only_green_alone_carries_nothing():
    """A text-only run's green with no full run behind it is no verdict."""
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: text_only_done(EDIT_1, "success")))
    assert "Absence is not success" in str(exc.value)


def test_535_a_verdict_with_no_executed_sentinel_carries_nothing():
    """POSITIVE PROOF, not the absence of a text-only mark.

    A completed green `ci / passed` whose run lists no sentinel check run at
    all cannot be shown to have run the checks, so it supplies no verdict.
    """
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: [check_run("34007298356", "success")]))
    assert "Absence is not success" in str(exc.value)


def test_535_a_newer_full_run_still_checking_is_waited_for_over_a_standing_green():
    """A pending full run may overturn the green that stands, so it is waited for."""
    clock = Clock()

    def runs():
        older = full_run("34007298356", "success", at="2026-09-06T02:46:12Z")
        if clock.now < 60:
            return older + full_run_in_progress("34009444444")
        return older + full_run("34009444444", "failure", at="2026-09-06T03:00:00Z")

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert "'failure'" in str(exc.value)
    assert clock.sleeps


def test_535_no_sentinels_refuses_even_over_a_green_verdict():
    """A gate that cannot tell a full run from a text-only one carries nothing."""
    resolve = ci_verdict.make_text_edit_resolver(
        needs=edited_needs(),
        repo="yadgarhq/actions",
        sha=SHA,
        run_id=OWN_RUN,
        check_name="ci / passed",
        token="t",
        fetch=by_name(lambda: full_run("34007298356", "success")),
        sentinels=(),
    )
    with pytest.raises(ci_verdict.Refused):
        resolve("x")


def test_535_the_wait_bound_exceeds_the_slowest_measured_full_run():
    """Ruled 2026-11-07 (option a): the bound is above `store`'s 1128 s full run.

    The 600 s bound refused a racing edit on every full run slower than ten
    minutes. 1500 s keeps a margin over the slowest measured run.
    """
    assert ci_verdict.DEFAULT_WAIT_SECONDS == 1500
    assert ci_verdict.DEFAULT_WAIT_SECONDS > 1128


def test_535_a_text_only_edit_waits_out_a_1128_second_full_run_and_passes():
    """The platform#74 race at the default bound: the full run lands at 1128 s, green."""
    clock = Clock()

    def runs():
        mine = [check_run(OWN_RUN, None, status="in_progress")]
        edit = text_only_done(EDIT_1, "failure")
        if clock.now < 1128:
            return mine + edit + full_run_in_progress(FULL)
        return mine + edit + full_run(FULL, "success", at="2026-09-06T03:00:00Z")

    ok, rows, _ = gate(
        edited_needs(),
        by_name(runs),
        budget=ci_verdict.DEFAULT_WAIT_SECONDS,
        sleep=clock.sleep,
        clock=clock,
    )
    assert ok, [r for r in rows if not r[4]]
    assert 1128 <= clock.now < ci_verdict.DEFAULT_WAIT_SECONDS


def test_535_a_1128_second_full_run_that_fails_still_reddens_the_edit():
    """Waiting longer never turns a red full run green."""
    clock = Clock()

    def runs():
        edit = text_only_done(EDIT_1, "failure")
        if clock.now < 1128:
            return edit + full_run_in_progress(FULL)
        return edit + full_run(FULL, "failure", at="2026-09-06T03:00:00Z")

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(runs),
            budget=ci_verdict.DEFAULT_WAIT_SECONDS,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "'failure'" in str(exc.value)


def test_535_a_full_run_past_the_default_bound_still_refuses_and_names_the_wait():
    """A run still checking at the bound is never a pass, and the refusal says why."""
    clock = Clock()

    def runs():
        return text_only_done(EDIT_1, "failure") + full_run_in_progress(FULL)

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(runs),
            budget=ci_verdict.DEFAULT_WAIT_SECONDS,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Waited 1500s" in str(exc.value)
    assert FULL in str(exc.value)
    assert "still checking" in str(exc.value)
    assert clock.now == 1500


def test_535_the_default_bound_refuses_over_a_standing_green_and_never_passes():
    """At the 1500 s default, an older green does not carry past a newer run still checking.

    Kills the mutant that returns the standing verdict at the bound instead of
    refusing: a timeout must never read as a pass.
    """
    clock = Clock()

    def runs():
        return full_run("34007298356", "success", at="2026-09-06T02:46:12Z") + full_run_in_progress(
            FULL
        )

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(
            edited_needs(),
            by_name(runs),
            budget=ci_verdict.DEFAULT_WAIT_SECONDS,
            sleep=clock.sleep,
            clock=clock,
        )
    assert "Waited 1500s" in str(exc.value)
    assert FULL in str(exc.value)
    assert clock.now == 1500


# Review of actions#184: a red is dropped only on POSITIVE text-only proof, the
# full listing is read before the named one, and a re-run is waited for.


def detect_failed_run(run_id, at="2026-09-06T02:50:00Z", passed=True, sha=SHA):
    """A run whose `detect` failed: every sentinel skipped, and its `passed` red.

    It looks like a text-only run in its sentinels, but it checked nothing
    because it broke, not because it was told to skip. Its red must stand.
    """
    runs = [job_run(run_id, "detect", conclusion="failure", sha=sha)]
    runs += [job_run(run_id, job, conclusion="skipped", sha=sha) for job in SHORT_CIRCUITED]
    if passed:
        p = check_run(run_id, "failure", at=at)
        p["head_sha"] = sha
        runs.append(p)
    return runs


def test_535_a_detect_failure_red_is_not_dropped():
    """A newer run whose `detect` failed decides, over an older full green.

    Every sentinel skipped is NOT text-only proof on its own: a text-only run
    also has `detect` concluded `success`. Without that, the red is unproven
    and stands, as it did before yaadgaar 535.
    """
    runs = full_run("34007298356", "success", at="2026-09-06T02:46:12Z") + detect_failed_run(
        "34009515151"
    )
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs))
    assert "'failure'" in str(exc.value)
    assert "34009515151" in str(exc.value)


def test_535_a_detect_failure_sibling_before_its_passed_is_waited_for():
    """The same run, before its `passed` exists, is pending, not text-only."""
    clock = Clock()

    def runs():
        older = full_run("34007298356", "success", at="2026-09-06T02:46:12Z")
        return older + detect_failed_run("34009515151", passed=clock.now >= 30)

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert "'failure'" in str(exc.value)
    assert clock.sleeps == [30]


def test_535_the_bound_refuses_over_a_standing_green_while_a_newer_full_run_checks():
    """At the bound the gate refuses even though an older green stands."""
    clock = Clock()

    def runs():
        return full_run("34007298356", "success", at="2026-09-06T02:46:12Z") + full_run_in_progress(
            "34009616161"
        )

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=90, sleep=clock.sleep, clock=clock)
    assert "34009616161" in str(exc.value)
    assert "Waited 90s" in str(exc.value)
    assert clock.now == 90


def test_toctou_named_before_full():
    """A sibling that finishes red between the two reads of one poll is not missed.

    The world moves after the poll's FIRST read. If the named listing were read
    first, it would show the sibling unfinished and the full listing would then
    show it finished and admitted, so neither read would hold it back and the
    older green would be returned. Reading the full listing first sees it
    pending, and the next poll reads its red.
    """
    clock = Clock()
    reads = []
    older = full_run("34007298356", "success", at="2026-09-06T02:46:12Z")

    def respond(url):
        reads.append(url)
        later = len(reads) > 1
        runs = older + (
            full_run("34009717171", "failure", at="2026-09-06T03:00:00Z")
            if later
            else full_run_in_progress("34009717171")
        )
        return by_name(lambda: runs)(url)

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), respond, budget=600, sleep=clock.sleep, clock=clock)
    assert "'failure'" in str(exc.value)


def test_535_a_rerun_attempt_of_an_admitted_run_is_waited_for():
    """A re-run keeps its run id. Its new attempt still checking is pending."""
    clock = Clock()

    def runs():
        first = full_run("34009818181", "success", at="2026-09-06T02:46:12Z")
        if clock.now < 60:
            again = job_run("34009818181", "precommit", status="in_progress", conclusion=None)
            return first + [again]
        return first + [check_run("34009818181", "failure", at="2026-09-06T03:00:00Z")]

    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), budget=600, sleep=clock.sleep, clock=clock)
    assert "'failure'" in str(exc.value)
    assert clock.sleeps


# ---------------------------------------------------------------------------
# yaadgaar 600: a `ci / *` check run of a FOREIGN producer is refused
# ---------------------------------------------------------------------------
#
# A check run is attributed to this repository's Actions only when ALL of:
# `app.id` is 15368 (`github-actions`), `app.slug` is `github-actions`, and
# `details_url` is `https://github.com/<this repo>/actions/runs/<n>/job/<n>`.
# Any entry named `ci / ...` that fails one is UNATTRIBUTABLE, and the gate
# refuses rather than ignoring it: ignoring a red one would let an attacker
# hide a verdict, and counting a green one would let them forge it. A refusal
# only reddens the run, so it is never a pass. Entries not named `ci / ...`
# belong to other checks and are not looked at.
#
# THE WORKFLOW PATH IS BOUND SEPARATELY, in the yaadgaar 1459 tests below: the
# check-run payload carries no workflow path, so the run is read through
# `GET /actions/runs/{id}`, which needs `actions: read`.

FOREIGN_APP = {"id": 1234567, "slug": "some-other-app"}


def _foreign_variants():
    """Each a full green run whose `ci / passed` was produced by someone else."""
    def with_passed(mutate):
        runs = full_run("34007298356", "success")
        mutate(runs[-1])
        return runs

    def other_app(r):
        r["app"] = dict(FOREIGN_APP)

    def spoofed_slug(r):
        r["app"] = {"id": 1234567, "slug": "github-actions"}

    def spoofed_id(r):
        r["app"] = {"id": 15368, "slug": "some-other-app"}

    def no_app(r):
        r.pop("app")

    def null_app(r):
        r["app"] = None

    def other_repo(r):
        r["details_url"] = "https://github.com/evil/actions/actions/runs/34007298356/job/1"

    def external_url(r):
        r["details_url"] = "https://ci.example.com/actions/runs/34007298356/job/1"

    def no_job(r):
        r["details_url"] = "https://github.com/yadgarhq/actions/actions/runs/34007298356"

    def no_url(r):
        r["details_url"] = None

    def suffix_repo(r):
        r["details_url"] = "https://github.com/yadgarhq/actions-evil/actions/runs/34007298356/job/1"

    def prefixed_host(r):
        r["details_url"] = "https://github.com.evil.io/yadgarhq/actions/actions/runs/34007298356/job/1"

    def trailing_junk(r):
        r["details_url"] = r["details_url"] + "/../../../../evil/x"

    return {
        "trailing-junk": with_passed(trailing_junk),
        "other-app": with_passed(other_app),
        "spoofed-slug": with_passed(spoofed_slug),
        "spoofed-id": with_passed(spoofed_id),
        "no-app": with_passed(no_app),
        "null-app": with_passed(null_app),
        "other-repo": with_passed(other_repo),
        "external-url": with_passed(external_url),
        "no-job-segment": with_passed(no_job),
        "no-url": with_passed(no_url),
        "suffixed-repo": with_passed(suffix_repo),
        "prefixed-host": with_passed(prefixed_host),
    }


FOREIGN = _foreign_variants()


@pytest.mark.parametrize("shape", sorted(FOREIGN))
def test_600_a_foreign_ci_passed_is_refused_not_carried(shape):
    """The only green on the commit is a forged one: the text-only edit refuses."""
    runs = FOREIGN[shape]
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs))
    assert "unattributable" in str(exc.value)


@pytest.mark.parametrize("shape", sorted(FOREIGN))
def test_600_a_foreign_run_beside_a_real_green_is_refused_not_ignored(shape):
    """A real green stands on the commit, and a forged entry sits beside it.

    Refusing (never passing) is the safe direction: the forged entry cannot
    turn the gate green, and it cannot be quietly ignored either.
    """
    runs = full_run("34007298356", "success", at="2026-09-06T02:40:00Z") + FOREIGN[shape]
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs))
    assert "unattributable" in str(exc.value)


def test_600_a_foreign_ci_sentinel_cannot_admit_a_run():
    """A foreign workflow posting `ci / precommit` success next to its own `ci / passed`."""
    forged = [job_run("34009111111", "precommit")]
    forged[0]["app"] = dict(FOREIGN_APP)
    runs = text_only_done(EDIT_1, "success") + forged
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs))
    assert "unattributable" in str(exc.value)


def test_600_a_foreign_in_progress_entry_refuses_without_waiting():
    """Not a pending sibling to wait for: a forged entry never makes the gate wait."""
    clock = Clock()
    forged = job_run("34009222222", "detect", status="in_progress", conclusion=None)
    forged["app"] = dict(FOREIGN_APP)
    runs = full_run("34007298356", "success") + [forged]
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(lambda: runs), budget=1800, sleep=clock.sleep, clock=clock)
    assert "unattributable" in str(exc.value)
    assert clock.sleeps == []


def test_600_other_checks_by_other_apps_are_not_ours_to_refuse():
    """CodeQL, Codecov and the like do not start with `ci / `. They are left alone."""
    other = check_run("34009333333", "failure")
    other["name"] = "codecov/patch"
    other["app"] = dict(FOREIGN_APP)
    other["details_url"] = "https://app.codecov.io/gh/yadgarhq/actions/pull/1"
    runs = [check_run(OWN_RUN, None, status="in_progress")] + full_run("34007298356", "success") + [other]
    ok, rows, _ = gate(edited_needs(), by_name(lambda: runs))
    assert ok, [r for r in rows if not r[4]]


def test_600_the_real_producer_still_passes():
    """The control for the cases above: the same shapes with the real producer pass."""
    runs = [check_run(OWN_RUN, None, status="in_progress")] + full_run("34007298356", "success")
    ok, rows, _ = gate(edited_needs(), by_name(lambda: runs))
    assert ok, [r for r in rows if not r[4]]


def test_600_a_rerun_attempt_url_is_attributable():
    runs = [check_run(OWN_RUN, None, status="in_progress")] + full_run("34007298356", "success")
    for r in runs:
        r["details_url"] = r["details_url"].replace("/runs/34007298356/", "/runs/34007298356/attempts/2/")
    ok, rows, _ = gate(edited_needs(), by_name(lambda: runs))
    assert ok, [r for r in rows if not r[4]]


def test_600_the_attribution_is_case_blind_on_the_repo_name_only():
    runs = [check_run(OWN_RUN, None, status="in_progress")] + full_run("34007298356", "success")
    ok, _rows, _ = gate(edited_needs(), by_name(lambda: runs), repo="YadgarHQ/Actions")
    assert ok


# ---------------------------------------------------------------------------
# yaadgaar 1459: a `ci / *` check run counts only if its workflow run's PATH is
# the caller's own (`GET /actions/runs/{id}`, needs `actions: read`)
# ---------------------------------------------------------------------------
#
# Attribution by app and URL (600) cannot tell the caller's workflow from any
# other workflow of the same repository: all of them are `github-actions` and
# all of them have an Actions job URL. The run's `path` can. Every failure to
# establish the path refuses (ADR-1898): an API error, a missing field, a path
# that is not the own one, a run id that is not digits.

SIBLING = "34007298356"
FORGE_PATH = ".github/workflows/forge.yaml"


def _own_and_sibling():
    return [check_run(OWN_RUN, None, status="in_progress")] + full_run(SIBLING, "success")


def test_1459_the_own_path_is_accepted():
    ok, rows, urls = gate(edited_needs(), by_name(_own_and_sibling))
    assert ok, [r for r in rows if not r[4]]
    runs_read = sorted(u for u in urls if "/actions/runs/" in u)
    assert runs_read == sorted(
        [
            f"https://api.github.com/repos/yadgarhq/actions/actions/runs/{OWN_RUN}",
            f"https://api.github.com/repos/yadgarhq/actions/actions/runs/{SIBLING}",
        ]
    )


def test_1459_a_foreign_path_is_refused():
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(_own_and_sibling), run_paths={SIBLING: FORGE_PATH})
    assert "workflow" in str(exc.value) and FORGE_PATH in str(exc.value)


def test_1459_a_foreign_run_beside_a_real_green_is_refused_not_ignored():
    forged = [job_run("34009555555", "precommit")]
    runs = lambda: _own_and_sibling() + forged  # noqa: E731
    with pytest.raises(ci_verdict.Refused) as exc:
        gate(edited_needs(), by_name(runs), run_paths={"34009555555": FORGE_PATH})
    assert FORGE_PATH in str(exc.value)


@pytest.mark.parametrize("status", [403, 404, 500])
def test_1459_an_api_error_on_a_run_is_refused(status):
    err = ci_verdict.Refused(f"reading this run returned HTTP {status}.")
    with pytest.raises(ci_verdict.Refused):
        gate(edited_needs(), by_name(_own_and_sibling), run_paths={SIBLING: err})


@pytest.mark.parametrize("status", [403, 404])
def test_1459_an_api_error_on_the_own_run_is_refused(status):
    err = ci_verdict.Refused(f"reading this run returned HTTP {status}.")
    with pytest.raises(ci_verdict.Refused):
        gate(edited_needs(), by_name(_own_and_sibling), run_paths={OWN_RUN: err})


@pytest.mark.parametrize("code", [403, 404])
def test_1459_the_real_fetch_refuses_an_http_error_and_names_actions_read(monkeypatch, code):
    import urllib.error

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)

    monkeypatch.setattr(ci_verdict.urllib.request, "urlopen", boom)
    with pytest.raises(ci_verdict.Refused) as exc:
        ci_verdict.fetch_check_runs(
            ci_verdict.run_url("yadgarhq/actions", SIBLING), "t", permission="actions"
        )
    assert f"HTTP {code}" in str(exc.value) and "actions: read" in str(exc.value)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"id": int(SIBLING)},
        {"id": int(SIBLING), "path": None},
        {"id": int(SIBLING), "path": ""},
        {"id": int(SIBLING), "path": 7},
        {"id": 1, "path": OWN_PATH},
        {"path": OWN_PATH},
        {"id": int(SIBLING), "path": [OWN_PATH]},
    ],
    ids=["empty", "no-path", "null-path", "empty-path", "int-path", "wrong-id", "no-id", "list-path"],
)
def test_1459_a_missing_or_malformed_field_is_refused(bad):
    with pytest.raises(ci_verdict.Refused):
        gate(edited_needs(), by_name(_own_and_sibling), run_paths={SIBLING: bad})


@pytest.mark.parametrize("bad", ["", "abc", "12/../34", "12 ", "-5", "1.5", "０１２"])
def test_1459_a_malformed_own_run_id_is_refused(bad):
    with pytest.raises(ci_verdict.Refused):
        gate(edited_needs(), by_name(_own_and_sibling), run_id=bad)


@pytest.mark.parametrize("bad", ["", "abc", "12/../34", "0"])
def test_1459_run_url_refuses_a_malformed_id(bad):
    with pytest.raises(ci_verdict.Refused):
        ci_verdict.run_url("yadgarhq/actions", bad)


def test_1459_the_path_is_compared_exactly():
    for near in (OWN_PATH + "@refs/heads/x", OWN_PATH.upper(), "./" + OWN_PATH, OWN_PATH + " "):
        with pytest.raises(ci_verdict.Refused):
            gate(edited_needs(), by_name(_own_and_sibling), run_paths={SIBLING: near})


def test_1459_an_ordinary_run_reads_no_run_path():
    """Nothing is read unless the edit is text-only, so `actions: read` is exercised there only."""
    _ok, _rows, urls = gate(edited_needs(text_edit="false"), no_fetch)
    assert urls == []


def test_1459_a_missing_path_on_both_sides_is_not_a_match():
    """`None == None` must not bind: the own run and the sibling both lack a path."""
    with pytest.raises(ci_verdict.Refused):
        gate(
            edited_needs(),
            by_name(_own_and_sibling),
            run_paths={
                OWN_RUN: {"id": int(OWN_RUN)},
                SIBLING: {"id": int(SIBLING)},
            },
        )


def test_1459_the_grant_a_403_names_follows_the_url():
    base = "https://api.github.com/repos/yadgarhq/actions"
    assert ci_verdict.permission_for(f"{base}/actions/runs/1") == "actions"
    assert ci_verdict.permission_for(f"{base}/commits/abc/check-runs?x=1") == "checks"
