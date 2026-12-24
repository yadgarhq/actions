"""YAADGAAR 1021 (memory P11). The engines `ci-pr.yaml`'s `test` job stands up.

The `test` job runs a real engine beside every Rust repository's suite. Until
this file nothing tested which engines those are, so a pull request could drop
a service, swap a digest pin for a tag, or rename a DSN variable, and the suite
here stayed green while every consumer's database tests lost their engine.

These tests pin the wiring as it reads today:

- MariaDB 11.8 is unchanged: the same digest, and `YADGAR_TEST_DSN` names it;
- PostgreSQL 17 runs beside it, pinned by digest (D61), health-checked with
  `pg_isready`, on 5432;
- `YADGAR_TEST_PG_DSN` names that PostgreSQL. It is a SECOND variable, not a
  matrix over one variable, so one run exercises both engines (memory M16
  runs the ADR-1620 claim contract tests on both);
- the `test` job has no `strategy`, so no matrix can split the engines;
- every service runs unconditionally: a service has no `if`.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-pr.yaml"
MARIADB_IMAGE = (
    "mariadb@sha256:2439dcd7d14010ecd1ff7a4e1c5abe8e208c34fe35290744deeeaac3569043c3"
)
MARIADB_DSN = "mysql://root:ci@127.0.0.1:3306/ci"
PG_DSN = "postgres://postgres:ci@127.0.0.1:5432/ci"
DIGEST = re.compile(r"^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$")


def job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["test"]


def services():
    return job()["services"]


def test_mariadb_is_unchanged():
    svc = services()["mariadb"]
    assert svc["image"] == MARIADB_IMAGE
    assert svc["ports"] == ["3306:3306"]
    assert job()["env"]["YADGAR_TEST_DSN"] == MARIADB_DSN


def test_postgres_17_runs_beside_mariadb_pinned_by_digest():
    svc = services()["postgres"]
    assert svc["image"].startswith("postgres@sha256:")
    assert DIGEST.match(svc["image"]), svc["image"]
    text = WORKFLOW.read_text()
    line = next(l for l in text.splitlines() if svc["image"] in l)
    assert re.search(r"# 17\.\d+$", line), f"the pin's comment must name the 17.x it is: {line}"


def test_postgres_has_the_credential_and_database_the_dsn_names():
    svc = services()["postgres"]
    assert svc["env"] == {"POSTGRES_PASSWORD": "ci", "POSTGRES_DB": "ci"}
    assert svc["ports"] == ["5432:5432"]


def test_postgres_is_health_checked_with_pg_isready():
    opts = services()["postgres"]["options"]
    assert '--health-cmd="pg_isready -U postgres -d ci"' in opts
    assert "--health-retries=" in opts


def test_the_postgres_dsn_is_a_second_variable():
    env = job()["env"]
    assert env["YADGAR_TEST_PG_DSN"] == PG_DSN
    assert env["YADGAR_TEST_DSN"] == MARIADB_DSN


def test_no_matrix_splits_the_engines():
    assert "strategy" not in job()


def test_every_service_runs_unconditionally():
    for name, svc in services().items():
        assert "if" not in svc, f"service {name} must not be conditional"
    assert set(services()) >= {"mariadb", "postgres", "valkey"}
