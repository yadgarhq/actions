"""What `cnpg_base.py` asserts (yaadgaar 1158).

The cnpg-postgresql image builds on `ghcr.io/cloudnative-pg/postgresql`
pinned by index digest in `ARG BASE`, and compiles pg_textsearch against
`postgresql-server-dev-17=${PG_DEV_VERSION}`. PGDG keeps only the newest
minor, so the two move together or the build breaks. This suite holds:

* PARITY: `PG_DEV_VERSION` equals the `postgresql-17` package the pinned base
  carries (`parity`, run by the image workflow and the scheduled refresh), and
  the real Containerfile is in the shape the refresh reads and moves;
* THE REFRESH: when CNPG's `17-standard-trixie` serves another index, ONE
  signed App pull request moves BASE (tag minor and digest) and
  PG_DEV_VERSION together, and nothing else; it waits until the minor tag
  serves that same index;
* THE WORKFLOW: scheduled, tokens scoped to this repository, App token (so the
  image workflow runs on the pull request), dry unless armed.

Each green case has a red twin. Fixtures are built from the REAL Containerfile,
so the first bot pull request (which changes it) does not red this suite.

Run: python3 -m pytest scripts/tests/ -q
"""

import io
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cnpg_base as cb  # noqa: E402
import fan_out  # noqa: E402
import repin  # noqa: E402
import sweep  # noqa: E402
import test_repin_publish as trp  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
REAL = (REPO / cb.CONTAINERFILE).read_text()
MINOR, PINNED, DEV = cb.read_pins(REAL)
MAJOR, MIN = (int(x) for x in MINOR.split("."))
NEXT = f"{MAJOR}.{MIN + 1}"
NEW = "sha256:" + "c" * 64
NEW_PKG = f"{NEXT}-1.pgdg13+1"
TEMPLATE = Path(__file__).resolve().parent / "fixtures" / "pull_request_template.md"
WORKFLOW = REPO / ".github" / "workflows" / "cnpg-base-refresh.yaml"
IMAGE_WORKFLOW = REPO / ".github" / "workflows" / "cnpg-postgresql-image.yaml"


def changed_lines(before, after):
    a, b = before.split("\n"), after.split("\n")
    assert len(a) == len(b)
    return [(x, y) for x, y in zip(a, b) if x != y]


# ---------------------------------------------------------------------------
# the real Containerfile, and parity
# ---------------------------------------------------------------------------


def test_the_real_containerfile_reads():
    assert re.fullmatch(r"[0-9]+\.[0-9]+", MINOR)
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", PINNED)
    assert DEV.startswith(f"{MINOR}-"), "the base tag's minor and PG_DEV_VERSION disagree"
    assert MAJOR == cb.MAJOR


def test_the_real_pins_agree_without_the_network():
    """The hermetic half of parity: the tag minor is PG_DEV_VERSION's minor."""
    cb.check_pins(REAL)


def test_parity_holds_for_the_measured_package_and_refuses_any_other():
    cb.parity(REAL, DEV)
    for bad in (NEW_PKG, f"{MINOR}-1.pgdg13+99", "", "17.12", f"{DEV}\n"):
        with pytest.raises(repin.Refusal):
            cb.parity(REAL, bad)


@pytest.mark.parametrize("version", ["17.13-1.pgdg13+1", "17.9-2.pgdg13+12"])
def test_a_package_version_names_its_minor(version):
    assert cb.package_minor(version) == version.split("-")[0]


@pytest.mark.parametrize("bad", ["16.4-1.pgdg13+1", "17.13", "17.13-1.pgdg12+1", "17.13-1.pgdg13+1 ",
                                 "17.13-1.pgdg13+1;rm", "x"])
def test_a_package_version_in_another_shape_is_refused(bad):
    with pytest.raises(repin.Refusal):
        cb.package_minor(bad)


def test_a_containerfile_with_two_or_no_base_lines_is_refused():
    base_line = next(line for line in REAL.split("\n") if line.startswith("ARG BASE="))
    with pytest.raises(repin.Refusal):
        cb.read_pins(REAL.replace(base_line, base_line + "\n" + base_line))
    with pytest.raises(repin.Refusal):
        cb.read_pins(REAL.replace(base_line, "ARG BASE=ghcr.io/cloudnative-pg/postgresql:17-standard-trixie"))


def test_a_base_tag_whose_minor_disagrees_with_pg_dev_version_is_refused():
    text = REAL.replace(f"ARG PG_DEV_VERSION={DEV}", f"ARG PG_DEV_VERSION={NEW_PKG}")
    with pytest.raises(repin.Refusal, match="minor"):
        cb.check_pins(text)


# ---------------------------------------------------------------------------
# the bump: two lines, exactly
# ---------------------------------------------------------------------------


def test_the_bump_moves_exactly_base_and_pg_dev_version():
    out = cb.bump(REAL, NEW, NEW_PKG)
    changed = changed_lines(REAL, out)
    assert len(changed) == 2
    assert changed[0][1] == f"ARG BASE=ghcr.io/cloudnative-pg/postgresql:{NEXT}-standard-trixie@{NEW}"
    assert changed[1][1] == f"ARG PG_DEV_VERSION={NEW_PKG}"
    assert cb.read_pins(out) == (NEXT, NEW, NEW_PKG)
    cb.check_pins(out)


def test_a_same_minor_rebuild_moves_the_digest_and_keeps_an_unchanged_package():
    out = cb.bump(REAL, NEW, DEV)
    changed = changed_lines(REAL, out)
    assert len(changed) == 1 and NEW in changed[0][1] and f":{MINOR}-standard-trixie@" in changed[0][1]


def test_a_same_minor_rebuild_with_a_new_package_revision_moves_both():
    out = cb.bump(REAL, NEW, f"{MINOR}-1.pgdg13+9")
    assert len(changed_lines(REAL, out)) == 2


def test_minors_order_as_numbers_not_strings():
    """17.9 -> 17.10 is an upgrade; a string compare would call it a downgrade."""
    text = REAL.replace(f"postgresql:{MINOR}-standard-trixie@", f"postgresql:{MAJOR}.9-standard-trixie@")
    text = text.replace(f"ARG PG_DEV_VERSION={DEV}", f"ARG PG_DEV_VERSION={MAJOR}.9-1.pgdg13+1")
    assert cb.read_pins(text)[0] == f"{MAJOR}.9"
    out = cb.bump(text, NEW, f"{MAJOR}.10-1.pgdg13+1")
    assert cb.read_pins(out) == (f"{MAJOR}.10", NEW, f"{MAJOR}.10-1.pgdg13+1")


def test_a_downgrade_or_another_major_is_refused():
    with pytest.raises(repin.Refusal):
        cb.bump(REAL, NEW, f"{MAJOR}.{MIN - 1}-1.pgdg13+1")
    with pytest.raises(repin.Refusal):
        cb.bump(REAL, NEW, f"{MAJOR + 1}.0-1.pgdg13+1")


@pytest.mark.parametrize("digest", ["sha256:short", "c" * 64, "", None,
                                    "sha256:" + "c" * 64 + "x", "sha256:" + "c" * 64 + "\nX"])
def test_a_digest_that_is_not_64_hex_is_refused(digest):
    with pytest.raises(repin.Refusal):
        cb.bump(REAL, digest, NEW_PKG)


def test_the_pinned_digest_is_not_a_bump():
    with pytest.raises(repin.Refusal):
        cb.bump(REAL, PINNED, DEV)


# ---------------------------------------------------------------------------
# the lane
# ---------------------------------------------------------------------------


def test_the_branch_names_the_minor_and_the_digest():
    assert cb.branch(NEXT, NEW) == f"cnpg-base/{NEXT}-{'c' * 12}"
    assert cb.BRANCH.fullmatch(cb.branch(NEXT, NEW))


@pytest.mark.parametrize("bad", ["cnpg-base/17", "cnpg-base/17.13", "cnpg-base/17.13-abc",
                                 "cnpg-base/17.13-" + "c" * 12 + "/x", "repin/x"])
def test_a_branch_in_another_shape_is_not_the_lane(bad):
    assert not cb.BRANCH.fullmatch(bad)


def test_the_lane_shares_no_prefix_and_no_branch_with_any_sweeper_kind():
    """A person merges these: the sweeper never admits a cnpg-base branch."""
    name = cb.branch(NEXT, NEW)
    for _, _, pattern in sweep.BOTS.values():
        assert not pattern.fullmatch(name)
    for other in ("repin/", "rust-bump/", "rust-release/", "dependabot/"):
        assert not cb.LANE.prefix.startswith(other)


def test_the_lane_commits_only_the_containerfile():
    cb.LANE.check_files({cb.CONTAINERFILE: b""})
    for bad in ({}, {"versions.yaml": b""}, {cb.CONTAINERFILE: b"", "README.md": b""}):
        with pytest.raises(repin.Refusal):
            cb.LANE.check_files(bad)


def test_the_gh_writes_only_cnpg_base_branches():
    class Recorder(cb.Gh):
        def __init__(self):
            super().__init__("o")

        def _api(self, *args, payload=None, missing_ok=False):
            return json.dumps({})

    Recorder().create_ref(cb.branch(NEXT, NEW), "f" * 40)
    for bad in ("main", "repin/x", f"rust-release/{NEXT}.0"):
        with pytest.raises(repin.Refusal):
            Recorder().create_ref(bad, "f" * 40)


# ---------------------------------------------------------------------------
# the registry
# ---------------------------------------------------------------------------


class Answer:
    def __init__(self, headers, body=b""):
        self.headers = headers
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body


def opener(index_type, digest=NEW, code=None):
    calls = []

    def open_(request, timeout=None):
        calls.append(request)
        if request.full_url == cb.TOKEN_URL:
            return Answer({}, json.dumps({"token": "t"}).encode())
        if code is not None:
            raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO())
        return Answer({"Content-Type": index_type, "Docker-Content-Digest": digest})
    return open_, calls


def test_the_registry_asks_ghcr_for_an_index_and_returns_its_digest():
    open_, calls = opener(cb.INDEX_TYPES[0])
    assert cb.Net(open_).index(cb.MOVING) == NEW
    head = calls[-1]
    assert head.get_method() == "HEAD"
    assert head.full_url == cb.MANIFESTS + cb.MOVING
    assert head.full_url.startswith("https://ghcr.io/v2/cloudnative-pg/postgresql/manifests/")
    assert all(t in head.get_header("Accept") for t in cb.INDEX_TYPES)
    assert head.get_header("Authorization") == "Bearer t"


def test_a_missing_tag_is_none_and_any_other_error_is_a_refusal():
    assert cb.Net(opener("x", code=404)[0]).index("t") is None
    with pytest.raises(repin.Refusal):
        cb.Net(opener("x", code=500)[0]).index("t")


@pytest.mark.parametrize("kind,digest", [
    ("application/vnd.oci.image.manifest.v1+json", NEW),
    (cb.INDEX_TYPES[0], "sha256:short"),
    (cb.INDEX_TYPES[0], ""),
    (cb.INDEX_TYPES[0], "sha256:" + "c" * 64 + "x"),
    (cb.INDEX_TYPES[0], "sha256:" + "c" * 64 + "\nX"),
])
def test_a_single_arch_manifest_or_a_bad_digest_is_refused(kind, digest):
    with pytest.raises(repin.Refusal):
        cb.Net(opener(kind, digest)[0]).index("t")


class Net:
    """ghcr in a dict: reference -> index digest."""

    def __init__(self, tags=None):
        self.tags = {cb.MOVING: NEW, f"{NEXT}-standard-trixie": NEW} if tags is None else tags

    def index(self, reference):
        return self.tags.get(reference)


# ---------------------------------------------------------------------------
# detect: does the moving tag serve another index than the pin
# ---------------------------------------------------------------------------


def test_detect_reports_a_moved_tag():
    got = cb.detect(REAL, Net())
    assert got == {"changed": "true", "digest": NEW,
                   "pinned": f"ghcr.io/cloudnative-pg/postgresql:{MINOR}-standard-trixie@{PINNED}",
                   "upstream": f"ghcr.io/cloudnative-pg/postgresql:{cb.MOVING}@{NEW}"}


def test_detect_reports_an_unmoved_tag():
    assert cb.detect(REAL, Net(tags={cb.MOVING: PINNED}))["changed"] == "false"


def test_detect_refuses_when_the_moving_tag_is_gone():
    with pytest.raises(repin.Refusal):
        cb.detect(REAL, Net(tags={}))


# ---------------------------------------------------------------------------
# one run
# ---------------------------------------------------------------------------


class Fake(trp.Fake):
    def __init__(self, text=None, **kw):
        super().__init__(**kw)
        self.text = REAL if text is None else text
        self.trees_made = []

    def files_at(self, sha):
        assert sha == self.refs["main"]  # the tip, never a checkout
        return {cb.CONTAINERFILE: self.text}

    def template_at(self, sha):
        return None

    def make_tree(self, base_tree, files):
        self.trees += 1
        self.trees_made.append(dict(files))
        return "t-" + repr(sorted(files.items()))


def org_template():
    return TEMPLATE.read_text()


def go(fake, net=None, digest=NEW, measured=NEW_PKG, live=True):
    return cb.run(fake, net or Net(), digest, measured, live, org_template)


def test_a_moved_base_opens_one_signed_pull_request_moving_both_lines():
    fake = Fake()
    row = go(fake)
    assert (row["action"], row["status"]) == ("bump", "opened")
    assert fake.kinds() == ["commit", "create_ref", "create_pr"]
    assert fake.trees_made == [{cb.CONTAINERFILE: cb.bump(REAL, NEW, NEW_PKG).encode()}]
    _, _, parent, message = fake.writes[0]
    assert parent == trp.BASE and message == cb.title(NEXT, NEW)
    assert fake.refs[cb.branch(NEXT, NEW)]


def test_the_body_carries_every_template_section_and_says_no_breaking():
    text = cb.body(org_template(), MINOR, PINNED, DEV, NEXT, NEW, NEW_PKG)
    for heading in repin.REQUIRED:
        assert f"## {heading}" in text
    assert NEW in text and NEW_PKG in text and "1158" in text
    after = text.split("## Breaking?", 1)[1].split("\n## ", 1)[0]
    assert after.strip().split("\n")[0] == "no"


def test_the_minor_tag_not_yet_on_that_index_writes_nothing():
    fake = Fake()
    row = go(fake, Net(tags={cb.MOVING: NEW, f"{NEXT}-standard-trixie": "sha256:" + "d" * 64}))
    assert row["status"] == "image not ready" and fake.writes == []
    row = go(fake, Net(tags={cb.MOVING: NEW}))
    assert row["status"] == "image not ready" and fake.writes == []


def test_a_pin_already_at_the_digest_writes_nothing():
    fake = Fake()
    row = go(fake, Net(tags={cb.MOVING: PINNED, f"{MINOR}-standard-trixie": PINNED}),
             digest=PINNED, measured=DEV)
    assert row["action"] == "current" and fake.writes == []


def test_a_dry_run_writes_nothing():
    fake = Fake()
    assert go(fake, live=False)["status"] == "would open"
    assert fake.writes == []


def test_a_declined_bump_is_not_proposed_again():
    fake = Fake(prs=[trp.pr(7, cb.branch(NEXT, NEW), state="closed")])
    assert go(fake)["status"] == "declined" and fake.writes == []


def test_a_merged_bump_with_the_containerfile_behind_is_an_error():
    fake = Fake(prs=[trp.pr(7, cb.branch(NEXT, NEW), state="closed", merged=True)])
    with pytest.raises(repin.Refusal, match="merged"):
        go(fake)


def test_a_measured_version_in_another_shape_writes_nothing():
    fake = Fake()
    with pytest.raises(repin.Refusal):
        go(fake, measured="17.13")
    assert fake.writes == []


# ---------------------------------------------------------------------------
# armed or dry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("event,dry,ref,armed,live", [
    ("schedule", "", "refs/heads/main", True, True),
    ("workflow_dispatch", "false", "refs/heads/main", True, True),
    ("workflow_dispatch", "true", "refs/heads/main", True, False),
    # only the literal "false" is live: an empty or odd value stays dry (fail closed)
    ("workflow_dispatch", "", "refs/heads/main", True, False),
    ("workflow_dispatch", "yes", "refs/heads/main", True, False),
    ("workflow_dispatch", "False", "refs/heads/main", True, False),
    ("schedule", "", "refs/heads/main", False, False),
    ("workflow_dispatch", "false", "refs/heads/main", False, False),
    ("workflow_dispatch", "false", "refs/heads/feature", True, False),
    ("push", "", "refs/heads/main", True, False),
    ("pull_request", "false", "refs/heads/main", True, False),
])
def test_live_or_dry(event, dry, ref, armed, live):
    assert cb.is_live(event, dry, ref, armed) is live


def test_armed_reads_a_json_boolean_only():
    assert cb.armed({"cnpg_base": {"live": True}}) is True
    assert cb.armed({"cnpg_base": {"live": False}}) is False
    for bad in ({}, {"cnpg_base": {}}, {"cnpg_base": {"live": "true"}}, {"cnpg_base": True}):
        with pytest.raises(repin.Refusal):
            cb.armed(bad)


def test_classes_json_ships_the_refresh_dry():
    """First-run safety: armed in a reviewed pull request after a dry dispatch."""
    data = json.loads((REPO / "classes.json").read_text())
    assert cb.armed(data) is False
    assert any("cnpg_base" in line for line in data["about"])


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def test_main_parity_reads_the_checkout_and_exits_red_on_drift(capsys):
    assert cb.main(["parity", "--measured", DEV, "--containerfile", str(REPO / cb.CONTAINERFILE)]) == 0
    assert cb.main(["parity", "--measured", NEW_PKG, "--containerfile", str(REPO / cb.CONTAINERFILE)]) == 1
    assert "::error::" in capsys.readouterr().out


def test_main_reports_a_broken_upstream_read_as_an_error(monkeypatch, capsys):
    import http.client

    class Broken(cb.Net):
        def index(self, reference):
            raise http.client.IncompleteRead(b"x")

    monkeypatch.setattr(cb, "Net", Broken)
    assert cb.main(["detect", "--containerfile", str(REPO / cb.CONTAINERFILE)]) == 1
    assert "upstream read failed" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# the workflows
# ---------------------------------------------------------------------------


def _doc(path):
    return yaml.safe_load(path.read_text())


def _on(doc):
    return doc.get("on", doc.get(True))


def test_the_refresh_is_scheduled_and_dispatchable_dry_by_default():
    doc = _doc(WORKFLOW)
    on = _on(doc)
    assert on["schedule"] and set(on) == {"schedule", "workflow_dispatch"}
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert doc["permissions"] == {}


def test_every_action_is_pinned_by_sha():
    for job in _doc(WORKFLOW)["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", step["uses"]), step["uses"]


def test_detect_holds_no_secret_and_no_write():
    job = _doc(WORKFLOW)["jobs"]["detect"]
    assert job["permissions"] == {"contents": "read"}
    assert "secrets." not in yaml.safe_dump(job)


def test_detect_measures_both_bases_and_runs_parity_on_the_pin():
    runs = "\n".join(s.get("run", "") for s in _doc(WORKFLOW)["jobs"]["detect"]["steps"])
    assert "scripts/cnpg_base.py detect" in runs
    assert "scripts/cnpg_base.py parity" in runs
    assert runs.count("dpkg-query") == 2


def test_the_propose_mints_name_exactly_this_repository_and_no_workflow_scope():
    job = _doc(WORKFLOW)["jobs"]["propose"]
    assert job["needs"] == "detect"
    mints = {s["id"]: s for s in job["steps"]
             if str(s.get("uses", "")).startswith("actions/create-github-app-token@")}
    assert set(mints) == {"app-read", "app-write"}
    for mint in mints.values():
        assert mint["with"]["repositories"] == fan_out.ACTIONS_REPO
        assert "permission-workflows" not in mint["with"]
    assert mints["app-read"]["with"]["permission-contents"] == "read"
    assert mints["app-write"]["if"] == "steps.mode.outputs.live == 'true'"
    assert mints["app-write"]["with"]["permission-contents"] == "write"
    runs = [s.get("run", "") for s in job["steps"]]
    assert any("scripts/cnpg_base.py mode" in r for r in runs)


def test_the_image_workflow_checks_parity_before_it_builds():
    steps = _doc(IMAGE_WORKFLOW)["jobs"]["build"]["steps"]
    parity = [i for i, s in enumerate(steps) if "scripts/cnpg_base.py parity" in s.get("run", "")]
    build = [i for i, s in enumerate(steps) if s.get("id") == "build"]
    assert len(parity) == 1 and len(build) == 1 and parity[0] < build[0]
    assert "dpkg-query" in steps[parity[0]]["run"]
