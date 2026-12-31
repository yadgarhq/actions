<!--
  A PRE-WRITTEN REVERT BODY, required by ADR-0583.

  WHY IT EXISTS. Consumers call `repin.yaml` at `@main`, so its six `python3`
  calls reach every consumer the moment this change merges. The other five
  workflows (`fan-out`, `rust-bump`, `estate-runner-image`, `base-images`,
  `ci-self`) run on this repository's own checkout. The `main` ruleset forbids a
  direct push, so a rollback is a pull request, and GitHub's generated revert
  body ("Reverts yadgarhq/actions#N") carries none of the template sections and
  is refused by `ci / template`.

  HOW TO USE IT. Open the revert pull request (`git revert` of
  yadgarhq/actions#PR), then paste this file as the body in place of the
  generated line. Replace every `#PR` with the number of the pull request being
  reverted. Fill in the bracketed slot under `## Why` with the signature you
  actually saw. Delete this comment. Change nothing else.

  SCOPE. This reverts the whole of yadgarhq/actions#PR: the 6 `python3` calls in
  `repin.yaml`, 7 in `fan-out.yaml`, 5 in `rust-bump.yaml`, 3 in
  `estate-runner-image.yaml`, 2 in `base-images.yaml` and 2 in `ci-self.yaml`
  lose `-E -s` (or `-I` for the `-c` and `-m` calls), and the tests go back
  with it.

  TESTS THE REVERT EDITS. A plain `git revert` already carries these. If the
  workflows moved and you revert BY HAND, edit
  `scripts/tests/test_ci_pr_python_flags.py` as well: move the six files back
  from `MIN_SITES` to `NOT_YET` (with this revert's number as the reason),
  delete their rows in `test_dropping_the_flags_in_another_workflow_is_caught`
  and delete `test_dropping_the_i_flag_in_another_workflow_is_caught`. Run
  `grep -rn -- '-E -s' scripts/tests` before you open the pull request, because
  a later test can pin the flags too.
-->

## What

Reverts yadgarhq/actions#PR. The `python3` calls in `repin.yaml`, `fan-out.yaml`,
`rust-bump.yaml`, `estate-runner-image.yaml`, `base-images.yaml` and
`ci-self.yaml` run without `-E -s` (or `-I`) again.

## Why

A repin, fan-out, rust-bump, image or ci-self job failed after the merge.

Expected signature, one of:

- `ModuleNotFoundError` or `ImportError` in one of those jobs. A script
  depended on `PYTHONPATH` or on a package in the user site-packages.
- A script behaved differently because a `PYTHON*` variable it relied on (for
  example `PYTHONUTF8` or `PYTHONIOENCODING`) no longer applied.

Observed instead: [FILL IN - paste the failing job URL and the error line].

## Changelog

- revert(ci): run the repin, fan-out, rust-bump, image and ci-self scripts without `python3 -E -s` again

## Verification

`ci / passed` on this revert runs the restored suite. The
`python3 -m pytest scripts/tests/ -q` suite passes after a plain `git revert`.
After a hand revert it passes only if the test edits in the comment above are
made in the same commit.

## Risk

Brings back the gap that yaadgaar 662 and 663 closed: a `PYTHONPATH`,
`PYTHONSTARTUP` or `PYTHONHOME` in the step env, or a module in the runner's
user site-packages, can run code inside these scripts. Undo: re-apply
yadgarhq/actions#PR.
