"""What `proto_repin.py` asserts (yaadgaar 706, ADR-0561, ADR-1422).

ADR-0561 rules that every consumer pins the LATEST proto tag, and that a
release proposes its own adoption. Until this module, nothing moved a
consumer's `PROTO_VERSION`: `repin.py` moves Cargo git tags only, and
`fan_out.py` moves the actions hook block only. `proto_repin.py` is the proto
lane of the `repin` workflow: it proposes one pull request that sets
`PROTO_VERSION` to the greatest plain proto tag and re-exports `proto/`.

Each property has a red twin, and each test names the mutation it catches.

Run: python3 -m pytest scripts/tests/ -q
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fan_out  # noqa: E402
import pr_body  # noqa: E402
import proto_repin as pp  # noqa: E402
import repin_publish as rp  # noqa: E402
import sweep  # noqa: E402
from repin import Refusal  # noqa: E402

BOT_ID = fan_out.BOT_ID
BASE = "b" * 40
TEMPLATE = (Path(__file__).resolve().parent / "fixtures" / "pull_request_template.md").read_text()


# ---------------------------------------------------------------------------
# the target: the greatest plain tag, ordered by integers
# ---------------------------------------------------------------------------


def test_the_target_is_the_semver_greatest_tag_not_the_lexical_one():
    """Mutation: `max(tags)` (a text sort) answers v9.0.0 and reddens this."""
    assert pp.target("v1.29.1", ["v9.0.0", "v22.1.0", "v22.0.1", "v1.29.1"], {}) == ("v22.1.0", [])


def test_a_current_pin_has_no_target():
    """Mutation: `>=` in place of `>` proposes a no-op bump."""
    assert pp.target("v22.1.0", ["v22.1.0", "v9.0.0"], {}) == (None, [])


def test_a_pin_ahead_of_every_tag_has_no_target_and_is_no_downgrade():
    assert pp.target("v23.0.0", ["v22.1.0"], {}) == (None, [])


def test_unorderable_tags_are_dropped_not_guessed():
    assert pp.target("v1.0.0", ["v1", "v2.0.0-rc1", "main", "v1.1.0"], {}) == ("v1.1.0", [])


@pytest.mark.parametrize("pin", ["1.2.3", "v1.2", "main", "", "v1.2.3\nv1.2.4"])
def test_a_pin_that_cannot_be_ordered_is_a_refusal(pin):
    """Mutation: dropping the pin check compares None with a tuple, or moves
    a pin nobody can read."""
    with pytest.raises(Refusal):
        pp.target(pin, ["v1.2.3"], {})


def test_no_plain_tag_at_all_is_a_refusal_not_current():
    """An empty listing read as `current` would hide a broken tag read."""
    with pytest.raises(Refusal):
        pp.target("v1.0.0", ["v1", "latest"], {})


# ---------------------------------------------------------------------------
# ordering: `# after:` caps the target (ADR-1422: server first, then callers)
# ---------------------------------------------------------------------------

SEEDER_PATHS = """\
# The seeder is a CLIENT of ProjectService and IamService.
# after: project iam
yadgar/project/v1
yadgar/iam/v1
"""


def test_after_names_the_repositories_a_consumer_must_not_pin_ahead_of():
    assert pp.after(SEEDER_PATHS, "seeder") == ["iam", "project"]


def test_no_after_line_names_nothing():
    assert pp.after("# a plain comment naming project\nyadgar/project/v1\n", "seeder") == []


def test_prose_that_mentions_after_is_not_a_directive():
    """Mutation: a bare `after:` search anywhere in a line reads prose."""
    text = "# this moves after: project, in prose\nyadgar/x/v1\n"
    assert pp.after(text, "seeder") == []


def test_several_after_lines_and_commas_are_one_sorted_set():
    text = "# after: project, iam\n#after: iam\n# after:   task\n"
    assert pp.after(text, "seeder") == ["iam", "project", "task"]


@pytest.mark.parametrize("text", [
    "# after:\n",
    "# after: ../etc\n",
    "# after: a/b\n",
    "# after: seeder\n",
])
def test_an_empty_foreign_or_self_after_is_a_refusal(text):
    """Self would hold the pin forever; a path would reach another URL."""
    with pytest.raises(Refusal):
        pp.after(text, "seeder")


def test_the_target_is_capped_at_the_lowest_after_pin():
    """Mutation: `max` in place of `min` over the after pins, or no cap at
    all, lets the seeder pin ahead of iam (the ADR-1422 order)."""
    got = pp.target("v1.29.1", ["v22.1.0", "v19.3.0", "v2.0.0"],
                    {"project": "v2.0.0", "iam": "v19.3.0"})
    assert got == ("v2.0.0", ["project"])


def test_a_cap_at_or_below_the_pin_holds_the_bump():
    got = pp.target("v2.0.0", ["v22.1.0"], {"project": "v2.0.0", "iam": "v19.3.0"})
    assert got == (None, ["project"])


def test_after_pins_at_the_greatest_tag_do_not_hold():
    got = pp.target("v1.0.0", ["v22.1.0"], {"project": "v22.1.0", "iam": "v22.1.0"})
    assert got == ("v22.1.0", [])


def test_an_after_pin_that_cannot_be_ordered_is_a_refusal():
    with pytest.raises(Refusal):
        pp.target("v1.0.0", ["v22.1.0"], {"project": "main"})


# ---------------------------------------------------------------------------
# the lane: its own prefix, its own files, never the sweeper's
# ---------------------------------------------------------------------------


def test_the_branch_is_decided_by_the_tag_alone():
    assert pp.branch("v22.1.0") == "proto-pin/v22.1.0"


@pytest.mark.parametrize("tag", ["22.1.0", "v22.1", "v22.1.0/../x", "main"])
def test_a_branch_from_a_non_plain_tag_is_a_refusal(tag):
    with pytest.raises(Refusal):
        pp.branch(tag)


def test_the_lane_is_not_the_cargo_repin_lane():
    """Mutation: `repin/` as the prefix. `supersede` would then close the
    Cargo repin pull request, and sweep's B4 would judge only one of them."""
    assert pp.LANE.prefix == "proto-pin/"
    assert not pp.LANE.branch.fullmatch("repin/store-v0.2.13")
    assert not rp.REPIN.branch.fullmatch(pp.branch("v22.1.0"))


def test_the_sweeper_never_takes_a_proto_pin_pull_request():
    """ADR-1422: the same PR carries the consumer's implementation of a new
    RPC, so a person merges it. Mutation: adding the lane to `sweep.BOTS`."""
    pr = {"number": 7, "user": {"id": BOT_ID, "type": "Bot", "login": "yadgarhq-bot[bot]"},
          "head": {"ref": pp.branch("v22.1.0")}}
    assert sweep.bot_kind(pr) is None
    assert sweep.bot_candidate(pr) is False


def test_the_lane_commits_proto_version_and_proto_only():
    pp.LANE.check_files({"PROTO_VERSION": b"v2\n", "proto/yadgar/x/v1/x.proto": b"", "proto/old.proto": None})


@pytest.mark.parametrize("files", [
    {"proto/yadgar/x.proto": b""},
    {"PROTO_VERSION": b"v2\n", "Cargo.toml": b""},
    {"PROTO_VERSION": b"v2\n", "protobuf/x.proto": b""},
    {"PROTO_VERSION": b"v2\n", "proto/../Cargo.toml": b""},
    {"PROTO_VERSION": b"v2\n", "proto/./x.proto": b""},
    {"PROTO_VERSION": b"v2\n", "/proto/x.proto": b""},
    {"PROTO_VERSION": None},
])
def test_any_other_file_or_a_missing_pin_is_a_refusal(files):
    """Mutation: a `startswith("proto")` check admits `protobuf/`; dropping
    the `..` check lets a re-export write outside `proto/`."""
    with pytest.raises(Refusal):
        pp.LANE.check_files(files)


# ---------------------------------------------------------------------------
# the files: the re-export, and every file it dropped as a deletion
# ---------------------------------------------------------------------------


def test_collect_reads_the_pin_and_the_export_and_deletes_what_vanished(tmp_path):
    """Mutation: dropping the deletion arm leaves a removed proto file in the
    tree, so `ci / proto` reddens on drift the bot itself made."""
    (tmp_path / "PROTO_VERSION").write_text("v22.1.0\n")
    (tmp_path / "proto" / "yadgar" / "a").mkdir(parents=True)
    (tmp_path / "proto" / "yadgar" / "a" / "a.proto").write_bytes(b"syntax = 1;\n")
    got = pp.collect(tmp_path, ["proto/yadgar/a/a.proto", "proto/yadgar/gone/g.proto"])
    assert got == {"PROTO_VERSION": b"v22.1.0\n",
                   "proto/yadgar/a/a.proto": b"syntax = 1;\n",
                   "proto/yadgar/gone/g.proto": None}


def test_collect_refuses_a_symlink_in_the_export(tmp_path):
    (tmp_path / "PROTO_VERSION").write_text("v1.0.0\n")
    (tmp_path / "proto").mkdir()
    (tmp_path / "proto" / "l.proto").symlink_to("/etc/hostname")
    with pytest.raises(Refusal):
        pp.collect(tmp_path, [])


def test_collect_refuses_an_empty_export(tmp_path):
    """A `buf export` that wrote nothing would delete every vendored file."""
    (tmp_path / "PROTO_VERSION").write_text("v1.0.0\n")
    (tmp_path / "proto").mkdir()
    with pytest.raises(Refusal):
        pp.collect(tmp_path, ["proto/a.proto"])


def test_make_tree_sends_a_null_sha_for_a_deletion(monkeypatch):
    """Mutation: posting a blob for a `None` entry (or dropping it) keeps the
    file in the tree."""
    calls = []

    def fake_json(self, *args, payload=None):
        calls.append((args, payload))
        if args[-1].endswith("/git/blobs"):
            return {"sha": "blob-" + str(len(calls))}
        return {"sha": "tree-x"}

    monkeypatch.setattr(pp.Gh, "_json", fake_json)
    client = pp.Gh("yadgarhq", "seeder")
    assert client.make_tree("base", {"PROTO_VERSION": b"v2\n", "proto/gone.proto": None}) == "tree-x"
    blobs = [c for c in calls if c[0][-1].endswith("/git/blobs")]
    assert len(blobs) == 1
    tree = calls[-1][1]
    assert tree["base_tree"] == "base"
    assert {"path": "proto/gone.proto", "mode": "100644", "type": "blob", "sha": None} in tree["tree"]
    assert [e["path"] for e in tree["tree"] if e["sha"] is not None] == ["PROTO_VERSION"]


def test_the_client_is_bound_to_the_proto_lane():
    """Mutation: the default (Cargo) lane refuses every `proto-pin/` ref."""
    assert pp.Gh("yadgarhq", "seeder").lane is pp.LANE


# ---------------------------------------------------------------------------
# the state: a person working on the pull request is left alone
# ---------------------------------------------------------------------------


class Fake:
    def __init__(self, prs=(), head=None, authors=(BOT_ID,)):
        self.prs, self.head, self.authors = list(prs), head, list(authors)

    def repo(self):
        return {"default_branch": "main", "node_id": "R"}

    def branch_sha(self, branch):
        return BASE if branch == "main" else self.head

    def pulls(self, head=None):
        return [p for p in self.prs if head is None or p["head"] == head]

    def branch_authors(self, base, head):
        return self.authors

    def closed_by(self, number):
        return None


def pr(state="open", merged=False):
    return {"number": 5, "state": state, "merged": merged, "head": pp.branch("v22.1.0")}


def outputs(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return out


def test_no_pull_request_proceeds(monkeypatch, tmp_path):
    out = outputs(monkeypatch, tmp_path)
    pp.do_state(Fake(), pp.branch("v22.1.0"), "t")
    assert out.read_text() == "proceed=true\n"


def test_an_open_bot_only_pull_request_proceeds_to_refresh(monkeypatch, tmp_path):
    out = outputs(monkeypatch, tmp_path)
    pp.do_state(Fake([pr()], head="c" * 40), pp.branch("v22.1.0"), "t")
    assert out.read_text() == "proceed=true\n"


def test_an_open_pull_request_a_person_pushed_to_is_left_alone(monkeypatch, tmp_path):
    """ADR-1422: the implementation of a new RPC lands on this pull request.
    Mutation: dropping the check makes `publish` refuse every day, a red run
    for work in progress."""
    out = outputs(monkeypatch, tmp_path)
    pp.do_state(Fake([pr()], head="c" * 40, authors=(BOT_ID, 12345)), pp.branch("v22.1.0"), "t")
    assert out.read_text() == "proceed=false\n"
    assert "left alone" in (tmp_path / "summary").read_text()


def test_a_declined_bump_is_suppressed(monkeypatch, tmp_path):
    out = outputs(monkeypatch, tmp_path)
    pp.do_state(Fake([pr(state="closed")]), pp.branch("v22.1.0"), "t")
    assert out.read_text() == "proceed=false\n"


def test_state_refuses_a_branch_outside_the_lane(monkeypatch, tmp_path):
    outputs(monkeypatch, tmp_path)
    with pytest.raises(Refusal):
        pp.do_state(Fake(), "repin/store-v0.2.13", "t")


# ---------------------------------------------------------------------------
# the plan on disk, and apply
# ---------------------------------------------------------------------------


def write_plan_inputs(tmp_path, pin="v1.29.1", tags=("v22.1.0", "v2.0.0"), paths=SEEDER_PATHS,
                      after_pins=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "PROTO_VERSION").write_text(pin + "\n")
    (repo / "PROTO_PATHS").write_text(paths)
    (repo / ".github").mkdir()
    (repo / ".github" / "pull_request_template.md").write_text(TEMPLATE)
    (tmp_path / "tags").write_text("\n".join(tags) + "\n")
    after_dir = tmp_path / "after"
    after_dir.mkdir()
    for name, value in (after_pins or {"project": "v22.1.0", "iam": "v22.1.0"}).items():
        (after_dir / name).write_text(value + "\n")
    return repo


def run_plan(monkeypatch, tmp_path, **kw):
    repo = write_plan_inputs(tmp_path, **kw)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("GITHUB_REPOSITORY", "yadgarhq/seeder")
    out = outputs(monkeypatch, tmp_path)
    pp.do_plan(str(tmp_path / "tags"), str(tmp_path / "after"),
               str(tmp_path / "plan.json"), str(tmp_path / "body.md"))
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


def test_plan_writes_the_branch_title_and_a_body_that_passes_the_gate(monkeypatch, tmp_path):
    got = run_plan(monkeypatch, tmp_path)
    assert got == {"stale": "true", "branch": "proto-pin/v22.1.0",
                   "title": "chore(deps): bump proto from v1.29.1 to v22.1.0"}
    assert json.loads((tmp_path / "plan.json").read_text()) == {"pin": "v1.29.1", "tag": "v22.1.0"}
    body = (tmp_path / "body.md").read_text()
    problems, bump, count = pr_body.review(body, wrapped=False)
    assert problems == []
    assert count == 1
    assert bump == "patch"
    entries = [line for line in pr_body.sections(body)["Changelog"] if line.strip()]
    assert entries == ["- chore(deps): bump proto from v1.29.1 to v22.1.0"]


def test_plan_holds_behind_an_after_repository(monkeypatch, tmp_path):
    got = run_plan(monkeypatch, tmp_path, pin="v2.0.0",
                   after_pins={"project": "v2.0.0", "iam": "v22.1.0"})
    assert got == {"stale": "false"}
    assert "project" in (tmp_path / "summary").read_text()


def test_plan_refuses_a_missing_after_pin(monkeypatch, tmp_path):
    """A named repository whose pin was not read must not read as `no cap`."""
    with pytest.raises(Refusal):
        run_plan(monkeypatch, tmp_path, after_pins={"project": "v22.1.0"})


def test_apply_writes_the_pin_and_nothing_else(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "PROTO_VERSION").write_text("v1.29.1\n")
    (tmp_path / "plan.json").write_text(json.dumps({"pin": "v1.29.1", "tag": "v22.1.0"}))
    pp.do_apply(str(tmp_path / "plan.json"))
    assert (tmp_path / "PROTO_VERSION").read_text() == "v22.1.0\n"


def test_apply_refuses_a_pin_that_moved_since_the_plan(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "PROTO_VERSION").write_text("v2.0.0\n")
    (tmp_path / "plan.json").write_text(json.dumps({"pin": "v1.29.1", "tag": "v22.1.0"}))
    with pytest.raises(Refusal):
        pp.do_apply(str(tmp_path / "plan.json"))
