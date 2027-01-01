"""yaadgaar 1200, ADR-1617: the `template` class.

`yadgarhq/module-template` and `yadgarhq/module-template-db` never cut a
release, so they must not carry `yadgar-class-service` (that topic opts a
repository into its first `v0.1.0`). They carry `yadgar-class-template`
instead: fan-out and the sweeper move their hook rev, and
`next_version.OPT_IN` does not list the topic, so nothing releases them.

Run: python3 -m pytest scripts/tests/test_class_template.py -q
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fan_out  # noqa: E402
import next_version  # noqa: E402
import sweep  # noqa: E402
import test_fan_out as tfo  # noqa: E402

TOPIC = "yadgar-class-template"
TEMPLATES = ("module-template", "module-template-db")
RAW = json.loads((REPO / "classes.json").read_text())
CLASSES = fan_out.load_classes((REPO / "classes.json").read_text())


def template_estate():
    repos = tfo.estate()
    for name in TEMPLATES:
        repos[name] = tfo.consumer("gateway", topics=[TOPIC])
    return repos


def test_the_template_class_carries_exactly_the_service_hooks():
    assert "template" in CLASSES["classes"]
    assert CLASSES["classes"]["template"]["hooks"] == CLASSES["classes"]["service"]["hooks"]
    assert CLASSES["classes"]["template"]["order"].strip()


def test_the_template_topic_never_opts_a_repository_into_a_release():
    assert TOPIC not in next_version.OPT_IN
    assert not next_version.opted_in([TOPIC])
    assert not next_version.opted_in(["yadgar-deployable", TOPIC])


def test_a_template_repository_with_zero_tags_gets_no_first_tag():
    first = next_version.opted_in([TOPIC])
    v = next_version.derive("", [], ["a thing (#1)\n\n## Changelog\n- feat: a thing"],
                            [False], [], first_release=first)
    assert (v.rc, v.nxt) == (0, "")


def test_the_pr_time_gate_says_a_template_repository_will_not_release():
    body = "## Changelog\n- feat: a thing\n"
    verdict, _ = next_version.ready("", [], body, topics=[TOPIC])
    assert verdict.nxt == ""
    assert "will not release" in "\n".join(verdict.lines)


def test_fan_out_plans_and_opens_a_pull_request_for_each_template_repository():
    gh = tfo.Fake(template_estate())
    rows, code = fan_out.run(gh, "yadgarhq", "v1.35.0", CLASSES, live=True)
    assert code == 0
    got = tfo.by_repo(rows)
    for name in TEMPLATES:
        assert got[name]["class"] == "template"
        assert got[name]["status"] == "opened", got[name]
        r = gh.repos[name]
        text = r["commits"][r["branches"]["actions-adopt"]][".pre-commit-config.yaml"]
        assert fan_out.current_rev(text) == "v1.35.0"
        assert fan_out.drift(text, fan_out.expected_hooks(CLASSES, "template", name)) == []


def test_the_sweeper_accepts_a_template_repository_class():
    meta = {"name": "module-template", "private": False, "visibility": "public",
            "owner": {"login": "yadgarhq"}, "archived": False, "disabled": False,
            "fork": False, "topics": [TOPIC, "template"]}
    sweep.check_repo(meta, "yadgarhq", CLASSES)


def test_a_repository_with_no_template_topic_still_errors_on_an_unknown_class():
    classes = json.loads(json.dumps(CLASSES))
    del classes["classes"]["template"]
    gh = tfo.Fake(template_estate())
    rows, code = fan_out.run(gh, "yadgarhq", "v1.35.0", classes, live=False)
    assert code == 1
    assert tfo.by_repo(rows)["module-template"]["status"] == "error"


def test_no_other_class_changes_when_template_repositories_exist():
    base_rows, _ = fan_out.run(tfo.Fake(tfo.estate()), "yadgarhq", "v1.35.0", CLASSES, live=False)
    rows, _ = fan_out.run(tfo.Fake(template_estate()), "yadgarhq", "v1.35.0", CLASSES, live=False)
    old = [r for r in base_rows if r["repo"] in tfo.FIXTURES]
    assert len(old) == len(tfo.FIXTURES)
    assert [r for r in rows if r["repo"] in tfo.FIXTURES] == old


def test_every_pre_existing_class_is_untouched():
    assert set(RAW["classes"]) - {"template"} == {
        "base", "verify", "chart", "rust-helm", "rust-app", "rust-lib", "service"}
