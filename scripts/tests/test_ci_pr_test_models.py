"""RECALL P13 (yaadgaar 760, ADR-1659). The `test` job fetches pinned test models.

ADR-1659: "CI unit and contract tests for embed and rank use a tiny
random-weight model of the same architecture, fetched by pinned URL and SHA-256
and cached." `embed` and `rank` call this shared workflow with nothing but a
`ref`, so the fetch has to live in the `test` job here. A consumer declares its
models in `.github/test-models/manifest`, one file per line:

    <ENV_VAR> <file> <sha256> <https://huggingface.co/.../resolve/<40-hex>/...>
    <ENV_VAR> <file> <sha256> generate:<family>

These tests pin what the step must do:

- with no manifest it does nothing and exports nothing, because it runs in
  every Rust repository's `test` job;
- it runs after the checkout and before every `cargo test`, and exports
  through `$GITHUB_ENV`, so all three `cargo test` steps see the variables;
- it refuses a line before any download: an unpinned revision, a host other
  than huggingface.co, plain http, a digest that is not 64 hex digits, a path
  that leaves the model directory, or a variable name outside
  `*_TEST_MODEL_DIR[_SUFFIX]` (a manifest must not be able to set `PATH` or
  `LD_PRELOAD` through `$GITHUB_ENV`);
- every file passes `sha256sum -c` before anything is exported;
- the model directory is cached by the manifest's own digest, through
  `actions/cache` pinned to a commit.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-pr.yaml"
FETCH = "fetch and check the test models (recall P13, ADR-1659)"
CACHE = "restore the test models by digest (recall P13, ADR-1659)"
REV = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
HF = f"https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/{REV}"

GENERATOR = """\
import sys
from pathlib import Path
out = Path(sys.argv[2])
(out / "sub").mkdir(parents=True, exist_ok=True)
(out / "config.json").write_text("config-" + sys.argv[1])
(out / "sub" / "model.bin").write_text("weights-" + sys.argv[1])
"""


def sha(text):
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def steps():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["test"]["steps"]


def named(name):
    found = [s for s in steps() if s.get("name") == name]
    assert len(found) == 1, f"want exactly one step named {name!r}"
    return found[0]


def index(pred):
    return next(i for i, s in enumerate(steps()) if pred(s))


def run(tmp_path, manifest=None, generator=GENERATOR, restored=None):
    """Run the step's script in a fake checkout; return (proc, env, summary, temp).

    `curl` on PATH is a stub that records its call and fails, so a test sees
    whether the script tried to download, and no test touches the network.
    `restored` maps a path under `$RUNNER_TEMP/test-models` to its content, as
    a cache hit would leave it.
    """
    repo = tmp_path / "repo"
    (repo / ".github" / "test-models").mkdir(parents=True)
    if manifest is not None:
        (repo / ".github" / "test-models" / "manifest").write_text(manifest)
    if generator is not None:
        (repo / ".github" / "test-models" / "generate.py").write_text(generator)
    temp = tmp_path / "runner-temp"
    for rel, text in (restored or {}).items():
        f = temp / "test-models" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    temp.mkdir(exist_ok=True)
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "curl").write_text(f"#!/bin/sh\ntouch {tmp_path / 'curl-called'}\nexit 22\n")
    (stub / "curl").chmod(0o755)
    env_file, summary = tmp_path / "github-env", tmp_path / "summary"
    env_file.write_text("")
    summary.write_text("")
    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(temp),
        "GITHUB_ENV": str(env_file),
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    proc = subprocess.run(
        ["bash", "-e", "-c", named(FETCH)["run"]],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    return proc, env_file.read_text(), summary.read_text(), temp


def generated(var="EMBED_TEST_MODEL_DIR_BERT", family="bert", digest=None):
    return (
        "# a comment line and a blank line are skipped\n\n"
        f"{var} config.json {digest or sha('config-' + family)} generate:{family}\n"
        f"{var} sub/model.bin {sha('weights-' + family)} generate:{family}\n"
    )


# -- wiring -------------------------------------------------------------------


def test_the_fetch_runs_after_the_checkout_and_before_every_cargo_test():
    fetch = index(lambda s: s.get("name") == FETCH)
    checkout = index(lambda s: str(s.get("uses", "")).startswith("actions/checkout@"))
    cargo = [i for i, s in enumerate(steps()) if "cargo test" in s.get("run", "")]
    assert len(cargo) >= 3, cargo
    assert checkout < fetch < min(cargo)


def test_the_fetch_has_no_if_and_is_bounded():
    # It must run in every Rust repository; its own no-manifest branch is what
    # makes it a no-op, so the opt-in is the manifest, not a condition here.
    step = named(FETCH)
    assert "if" not in step
    assert step.get("timeout-minutes", 0) and step["timeout-minutes"] <= 10


def test_the_cache_is_pinned_and_keyed_on_the_manifest_digest():
    step = named(CACHE)
    assert re.fullmatch(r"actions/cache@[0-9a-f]{40}", step["uses"]), step["uses"]
    line = next(l for l in WORKFLOW.read_text().splitlines() if step["uses"] in l)
    assert re.search(r"# v\d+\.\d+\.\d+", line), line
    assert step["with"]["path"] == "${{ runner.temp }}/test-models"
    assert "hashFiles('.github/test-models/**')" in step["with"]["key"]
    assert "hashFiles('.github/test-models/manifest') != ''" in step["if"]
    assert index(lambda s: s.get("name") == CACHE) < index(
        lambda s: s.get("name") == FETCH
    )


def test_the_fetch_checks_digests_with_sha256sum_and_pins_https():
    script = named(FETCH)["run"]
    assert "sha256sum -c" in script
    assert "--proto '=https'" in script and "--proto-redir '=https'" in script
    assert "--max-time" in script and "--retry" in script


# -- behaviour ----------------------------------------------------------------


def test_no_manifest_is_a_no_op(tmp_path):
    proc, env, summary, _ = run(tmp_path, manifest=None)
    assert proc.returncode == 0, proc.stderr
    assert env == ""
    assert "no `.github/test-models/manifest`" in summary


def test_generated_files_are_checked_then_exported(tmp_path):
    manifest = generated() + generated("RANK_TEST_MODEL_DIR_MODERNBERT", "modernbert")
    proc, env, summary, temp = run(tmp_path, manifest)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    root = temp / "test-models"
    assert env.splitlines() == [
        f"EMBED_TEST_MODEL_DIR_BERT={root / 'EMBED_TEST_MODEL_DIR_BERT'}",
        f"RANK_TEST_MODEL_DIR_MODERNBERT={root / 'RANK_TEST_MODEL_DIR_MODERNBERT'}",
    ]
    assert (root / "EMBED_TEST_MODEL_DIR_BERT" / "sub" / "model.bin").read_text() == (
        "weights-bert"
    )
    assert "4 files" in summary


def test_a_cached_file_with_the_right_digest_is_kept(tmp_path):
    # No generator: the run passes only if the restored files are used as they
    # are, and they are still checked.
    var = "EMBED_TEST_MODEL_DIR_BERT"
    restored = {f"{var}/config.json": "config-bert", f"{var}/sub/model.bin": "weights-bert"}
    proc, env, _, _ = run(tmp_path, generated(), generator=None, restored=restored)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert env.startswith(f"{var}=")


def test_a_cached_file_with_a_wrong_digest_is_replaced(tmp_path):
    var = "EMBED_TEST_MODEL_DIR_BERT"
    restored = {f"{var}/config.json": "poisoned", f"{var}/sub/model.bin": "weights-bert"}
    proc, env, _, temp = run(tmp_path, generated(), restored=restored)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (temp / "test-models" / var / "config.json").read_text() == "config-bert"


def test_a_pinned_url_is_fetched_with_curl(tmp_path):
    line = f"EMBED_TEST_MODEL_DIR config.json {'a' * 64} {HF}/config.json\n"
    proc, env, _, _ = run(tmp_path, line)
    assert (tmp_path / "curl-called").exists()
    assert proc.returncode != 0  # the stub fails, so nothing is exported
    assert env == ""


def test_a_wrong_digest_fails_and_exports_nothing(tmp_path):
    proc, env, _, _ = run(tmp_path, generated(digest="0" * 64))
    assert proc.returncode != 0
    assert env == ""
    assert "FAILED" in proc.stdout + proc.stderr


def test_an_empty_manifest_fails(tmp_path):
    proc, env, _, _ = run(tmp_path, "# nothing\n")
    assert proc.returncode != 0
    assert env == ""


GOOD_SUM = "a" * 64


@pytest.mark.parametrize(
    "line, why",
    [
        (f"PATH config.json {GOOD_SUM} {HF}/config.json", "variable"),
        (f"LD_PRELOAD config.json {GOOD_SUM} {HF}/config.json", "variable"),
        (f"EMBED_TEST_MODEL_DIR_bert config.json {GOOD_SUM} {HF}/config.json", "variable"),
        (
            f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} "
            "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main/config.json",
            "source",
        ),
        (
            f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} "
            "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4/config.json",
            "source",
        ),
        (f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} {HF.replace('https', 'http')}/config.json", "source"),
        (f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} https://example.com/resolve/{REV}/x", "source"),
        (f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} generate:../x", "source"),
        (f"EMBED_TEST_MODEL_DIR config.json {'A' * 64} {HF}/config.json", "digest"),
        (f"EMBED_TEST_MODEL_DIR config.json {'a' * 63} {HF}/config.json", "digest"),
        (f"EMBED_TEST_MODEL_DIR ../config.json {GOOD_SUM} {HF}/config.json", "file"),
        (f"EMBED_TEST_MODEL_DIR /etc/passwd {GOOD_SUM} {HF}/config.json", "file"),
        (f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM} {HF}/config.json extra", "field"),
        (f"EMBED_TEST_MODEL_DIR config.json {GOOD_SUM}", "field"),
    ],
)
def test_a_bad_line_is_refused_before_any_download(tmp_path, line, why):
    # The bad line is line 1 of 2; line 2 is valid and would download. Neither
    # downloads: every line is checked before the first fetch.
    good = f"EMBED_TEST_MODEL_DIR_X config.json {GOOD_SUM} {HF}/config.json"
    proc, env, _, _ = run(tmp_path, line + "\n" + good + "\n")
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert env == ""
    assert not (tmp_path / "curl-called").exists(), out
    assert f"::error::.github/test-models/manifest line 1: bad {why}" in out, out
