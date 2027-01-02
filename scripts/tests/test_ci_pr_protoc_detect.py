"""YAADGAAR 1551. `detect` asks for protoc when the Rust tree builds generated types.

A repository with no PROTO_VERSION can still depend on a crate whose build.rs
runs prost-build or tonic-prost-build (sweep via yadgar-telemetry). That build
needs a system protoc. `Cargo.lock` is the fact that says so. The `proto`
output stays tied to PROTO_VERSION: it also gates the vendored-drift job.
"""

import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-pr.yaml"


def _jobs():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def _detect_run():
    steps = _jobs()["detect"]["steps"]
    return next(s for s in steps if s.get("id") == "d")["run"]


def _detect(tmp_path, files):
    for name, body in files.items():
        (tmp_path / name).write_text(body)
    out = tmp_path / "out"
    summary = tmp_path / "summary"
    out.write_text("")
    summary.write_text("")
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)}
    r = subprocess.run(["bash", "-c", _detect_run()], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)


LOCK = 'version = 4\n\n[[package]]\nname = "{}"\nversion = "0.14.1"\n'


def test_detect_exposes_a_protoc_output():
    assert "protoc" in _jobs()["detect"]["outputs"]


def test_both_install_steps_key_on_protoc_not_proto():
    n = 0
    for job in _jobs().values():
        for step in job.get("steps", []):
            if step.get("name") == "install protoc":
                n += 1
                assert step["if"] == "needs.detect.outputs.protoc == 'true'"
    assert n == 2


def test_prost_build_in_the_lock_asks_for_protoc_without_proto(tmp_path):
    got = _detect(tmp_path, {"Cargo.toml": "", "Cargo.lock": LOCK.format("prost-build")})
    assert got["protoc"] == "true"
    assert got["proto"] == "false"


def test_tonic_prost_build_in_the_lock_asks_for_protoc(tmp_path):
    got = _detect(tmp_path, {"Cargo.toml": "", "Cargo.lock": LOCK.format("tonic-prost-build")})
    assert got["protoc"] == "true"


def test_proto_version_still_asks_for_protoc(tmp_path):
    got = _detect(tmp_path, {"Cargo.toml": "", "PROTO_VERSION": "v1.0.0\n", "Cargo.lock": LOCK.format("serde")})
    assert got["protoc"] == "true"
    assert got["proto"] == "true"


def test_an_unrelated_lock_does_not_ask_for_protoc(tmp_path):
    got = _detect(tmp_path, {"Cargo.toml": "", "Cargo.lock": LOCK.format("prost-build-extra")})
    assert got["protoc"] == "false"


def test_no_lock_file_does_not_ask_for_protoc(tmp_path):
    got = _detect(tmp_path, {"Cargo.toml": ""})
    assert got["protoc"] == "false"
