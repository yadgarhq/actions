"""YAADGAAR 1021 (memory P11). The engines `ci-pr.yaml`'s `test` job stands up.

The `test` job runs a real engine beside every Rust repository's suite. Until
this file nothing tested which engines those are, so a pull request could drop
a service, swap a digest pin for a tag, or rename a DSN variable, and the suite
here stayed green while every consumer's database tests lost their engine.

These tests pin the wiring as it reads today:

- MariaDB 11.8 is unchanged: the same digest, and `YADGAR_TEST_DSN` names it;
- PostgreSQL 17 runs beside it, from the `cnpg-postgresql` image (pgvector
  and pg_textsearch, ADR-1638), pinned by digest (D61), on 5432. That image
  has no docker-library entrypoint, so a `services:` entry cannot start it: a
  STEP starts it, with `shared_preload_libraries=pg_textsearch`, before any
  `cargo test`, and fails the job unless the DSN connects and both extensions
  create (yaadgaar 1021 item a);
- `YADGAR_TEST_PG_DSN` names that PostgreSQL. It is a SECOND variable, not a
  matrix over one variable, so one run exercises both engines (memory M16
  runs the ADR-1620 claim contract tests on both);
- the `test` job has no `strategy`, so no matrix can split the engines;
- every service and the PostgreSQL step run unconditionally: neither has an
  `if`.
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
PG_IMAGE = (
    "ghcr.io/yadgarhq/cnpg-postgresql:17.12-202612251511"
    "@sha256:4d4962a4017d73da265455ef63442c77d6125aaa2a854f21cb0705e30440d2de"
)
PG_STEP = "start PostgreSQL 17 with pgvector and pg_textsearch (yaadgaar 1021)"


def job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["test"]


def services():
    return job()["services"]


def test_mariadb_is_unchanged():
    svc = services()["mariadb"]
    assert svc["image"] == MARIADB_IMAGE
    assert svc["ports"] == ["3306:3306"]
    assert job()["env"]["YADGAR_TEST_DSN"] == MARIADB_DSN


def pg_step():
    steps = [st for st in job()["steps"] if st.get("name") == PG_STEP]
    assert len(steps) == 1, f"want exactly one step named {PG_STEP!r}"
    return steps[0]


def test_postgres_is_not_a_service_container():
    # The cnpg-postgresql image has no entrypoint that initdbs, and a service
    # container takes no command; the step holds 5432 instead.
    assert "postgres" not in services()
    for svc in services().values():
        assert "5432:5432" not in svc.get("ports", [])


def test_postgres_image_is_the_extension_image_pinned_by_digest():
    step = pg_step()
    assert step["env"]["PG_IMAGE"] == PG_IMAGE
    line = next(l for l in WORKFLOW.read_text().splitlines() if PG_IMAGE in l)
    assert re.search(r"# 17\.12 .*pg_textsearch 1\.6\.1.*pgvector 1\.0\.0", line), line


def test_postgres_step_preloads_pg_textsearch():
    run = pg_step()["run"]
    assert "-c shared_preload_libraries=pg_textsearch" in run
    assert "SHOW shared_preload_libraries" in run


def test_postgres_step_has_the_credential_and_database_the_dsn_names():
    run = pg_step()["run"]
    assert "--username=postgres" in run
    assert "printf ci" in run
    assert "createdb -h /tmp -U postgres ci" in run
    assert "-p 127.0.0.1:5432:5432" in run
    # The probe connects with the job's own DSN, over the host's loopback.
    assert '"$YADGAR_TEST_PG_DSN"' in run
    assert "--network host" in run


def test_postgres_step_fails_closed():
    step = pg_step()
    run = step["run"]
    assert isinstance(step.get("timeout-minutes"), int) and step["timeout-minutes"] <= 5
    assert run.lstrip().startswith("set -euo pipefail")
    assert re.search(r'-ge 60 \]; then', run), "the wait must be bounded"
    # One `exit 1` per fail path: init log, readiness, preload, the wrong
    # password connecting, and the pull retry giving up.
    assert run.count("exit 1") >= 5, run.count("exit 1")
    assert "ON_ERROR_STOP=1" in run
    assert "CREATE EXTENSION vector" in run
    assert "CREATE EXTENSION pg_textsearch" in run


def test_postgres_step_runs_unconditionally_before_any_cargo_test():
    steps = job()["steps"]
    step = pg_step()
    assert "if" not in step
    idx = steps.index(step)
    cargo = [i for i, st in enumerate(steps) if "cargo test" in st.get("run", "")]
    assert cargo and idx < min(cargo)


def test_the_postgres_dsn_is_a_second_variable():
    env = job()["env"]
    assert env["YADGAR_TEST_PG_DSN"] == PG_DSN
    assert env["YADGAR_TEST_DSN"] == MARIADB_DSN


def test_no_matrix_splits_the_engines():
    assert "strategy" not in job()


def test_every_service_runs_unconditionally():
    for name, svc in services().items():
        assert "if" not in svc, f"service {name} must not be conditional"
    assert set(services()) >= {"mariadb", "valkey"}


def test_postgres_step_requires_a_password_on_tcp():
    run = pg_step()["run"]
    assert "--auth-host=scram-sha-256" in run
    assert 'echo "host all all all scram-sha-256"' in run
    # And proves it: the DSN with a wrong password must NOT connect.
    assert "postgres:wrong@" in run
    assert re.search(r"if psql_host [^\n]*wrong_dsn[^\n]*; then", run), "the negative probe must fail the step when it connects"


def test_postgres_init_start_listens_on_no_tcp():
    # TCP answers only after `createdb ci`, so readiness means `ci` exists.
    run = pg_step()["run"]
    assert "-c listen_addresses='' -c unix_socket_directories=/tmp" in run


def test_postgres_step_pulls_with_a_bounded_retry_and_clears_a_stale_container():
    run = pg_step()["run"]
    pull = re.search(r'docker pull[^\n]*"\$PG_IMAGE"', run).start()
    assert re.search(r"for i in 1 2 3; do", run)
    assert '[ "$i" = 3 ] && exit 1' in run
    rm = run.index("docker rm -f yadgar-ci-postgres >/dev/null 2>&1 || true")
    start = run.index("docker run -d --name yadgar-ci-postgres")
    assert pull < start and rm < start


def test_postgres_is_initialised_utf8_as_cnpg_does():
    # The CNPG image sets no LANG, so a bare initdb picks SQL_ASCII, where
    # VARCHAR(n) counts bytes: memory-db's 255 two-byte characters fail. CNPG's
    # own bootstrap is UTF8 with the C locale, and production is CNPG.
    run = pg_step()["run"]
    assert "--encoding=UTF8 --locale=C" in run
    assert "SHOW server_encoding" in run
    assert re.search(r'if \[ "\$encoding" != UTF8 \]; then', run)
