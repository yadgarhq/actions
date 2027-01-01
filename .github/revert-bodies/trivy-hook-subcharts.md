<!--
  A PRE-WRITTEN REVERT BODY, required by ADR-0583.

  WHY IT EXISTS. Consumers run `scripts/trivy_gate.py` through `ci-pr.yaml`'s
  `vulnerabilities` job at `@main`, so this change reaches every consumer the
  moment it merges. The `main` ruleset forbids a direct push, so a rollback is
  a pull request, and GitHub's generated revert body carries none of the five
  template sections and is refused by `ci / template`.

  HOW TO USE IT. Open the revert pull request, then paste this file as the body
  in place of the generated line. Replace every `#PR` with the number of the
  pull request being reverted. Fill in the bracketed slot under `## Why` with
  the signature you actually saw. Delete this comment. Change nothing else.

  SCOPE. This reverts the whole of yadgarhq/actions#PR: the widening of
  `hook_manifests` in `trivy_gate.py` to vendored subcharts, its tests and this
  file. The hook pass for the chart's own `templates/` stays.
-->

## What

Reverts yadgarhq/actions#PR. `trivy_gate.py` scans only the chart's own
`helm.sh/hook` objects again. Hook objects of vendored subcharts
(`chart/charts/...`) are not scanned.

## Why

The `vulnerabilities` job went red in a consumer after the merge.

Expected signature: an `upstream finding(s) with no covering entry` line naming a
`chart/charts/<sub>/templates/...` path that only a hook object renders.

Observed instead: [FILL IN - paste the failing job URL and the error line].

## Changelog

- revert(ci): stop scanning helm.sh/hook objects of vendored subcharts in trivy_gate

## Verification

From the consumer, the `vulnerabilities` job that was red goes green on the
same head SHA. In `yadgarhq/actions`, `python3 -m pytest scripts/tests/ -q`
passes after this revert only with the test file reverted in the same commit;
the revert of yadgarhq/actions#PR does that.

## Risk

Brings back the hole yadgarhq/actions#PR closed: hook objects of vendored
upstream subcharts are never misconfiguration-scanned.
Undo: re-apply yadgarhq/actions#PR.

**The D80 question.** If the operator ran a different ingress, a different
cloud, or a different set of operators, would this still be correct, and would
it still be secure? Correct, yes. Less secure, yes: the gate scans less. It
touches no cluster trust boundary.
