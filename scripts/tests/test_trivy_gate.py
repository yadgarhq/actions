"""What `trivy_gate.py` asserts about a scan, pinned so it cannot quietly stop
asserting it (ledger 1150, D-A1).

EVERY RED CASE HERE IS ONE THE PLAN ITSELF NAMED before this file existed: the
glob that must not behave like `fnmatch`, the date that loads as a
`datetime.date` rather than a string, the entry with no `paths`, the entry
that outlives its own review, the entry that matches nothing in the scan, and
the one glob mistake a reviewer actually made while writing
`yadgarhq/chart#33` (`chart/charts/**`, which also covers every module chart).
A gate whose behaviour lives only in a pull request description is a gate
nobody re-runs.

Run: python3 -m pytest scripts/tests/ -q
"""

from __future__ import annotations

import datetime
import io
import pathlib
import subprocess
import sys
import tarfile

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import trivy_gate  # noqa: E402

TODAY = datetime.date(2026, 10, 8)


# ------------------------------------------------------------------- globs


def test_single_star_does_not_cross_a_slash():
    """THE fnmatch MISTAKE THIS FUNCTION EXISTS TO AVOID. `fnmatch.fnmatch`
    draws no distinction at all between `*` and `**` -- both already cross
    `/` -- so a naive port would make `chart/charts/*` cover
    `chart/charts/platform/charts/nats/...`, the one thing an upstream-scoped
    single-segment glob must not do."""
    import fnmatch

    assert fnmatch.fnmatch("chart/charts/platform/charts/nats/x.yaml", "chart/charts/*")
    assert not trivy_gate.glob_match("chart/charts/platform/charts/nats/x.yaml", "chart/charts/*")
    assert trivy_gate.glob_match("chart/charts/nats/x.yaml", "chart/charts/*/x.yaml")


def test_doublestar_crosses_any_number_of_slashes_including_zero():
    assert trivy_gate.glob_match(
        "chart/charts/platform/charts/nats/templates/stateful-set.yaml",
        "chart/charts/platform/charts/**",
    )
    assert trivy_gate.glob_match("chart/charts/platform/charts", "chart/charts/**")
    assert trivy_gate.glob_match(
        "chart/charts/platform/charts/nats/templates/stateful-set.yaml",
        "chart/charts/platform/charts/nats/templates/stateful-set.yaml",
    )


# ------------------------------------------------------- the derived boundary


def write_lock(path: pathlib.Path, deps: list[tuple[str, str, str]]) -> None:
    """`deps` is `(name, repository, version)`. This is always THE
    REPOSITORY'S OWN `chart/Chart.lock` in these tests -- a loose file,
    never packaged -- matching how `yadgarhq/chart` and `yadgarhq/platform`
    actually carry theirs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"dependencies": [{"name": n, "repository": r, "version": v} for n, r, v in deps]}
    path.write_text(yaml.safe_dump(doc))


def write_dep_archive(charts_dir: pathlib.Path, name: str, version: str, deps: list[tuple[str, str, str]]) -> None:
    """A vendored dependency's `Chart.lock`, packaged exactly the way `helm
    dependency update` actually leaves it: `<name>-<version>.tgz` holding
    `<name>/Chart.lock` and nothing extracted to disk (measured against
    `yadgarhq/chart`'s own parent on 2026-10-08: `chart/charts/` holds nine
    `.tgz` files, zero subdirectories). An `is_upstream` that assumed a real
    `chart/charts/<name>/Chart.lock` directory -- the first shape this gate
    shipped with -- passed every synthetic fixture and was wrong against
    every real repository; this helper is what makes that mistake fail here
    too."""
    charts_dir.mkdir(parents=True, exist_ok=True)
    doc = {"dependencies": [{"name": n, "repository": r, "version": v} for n, r, v in deps]}
    lock_bytes = yaml.safe_dump(doc).encode("utf-8")
    archive = charts_dir / f"{name}-{version}.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(name=f"{name}/Chart.lock")
        info.size = len(lock_bytes)
        tar.addfile(info, io.BytesIO(lock_bytes))


YADGAR = "oci://ghcr.io/yadgarhq/charts"


def test_platform_repo_nats_is_upstream_in_one_step(tmp_path):
    """`yadgarhq/platform` scanning itself: `nats` is platform's OWN direct
    dependency, from NATS' own upstream, not this estate."""
    root = tmp_path / "chart"
    write_lock(root / "Chart.lock", [("nats", "https://nats-io.github.io/k8s/helm/charts", "2.14.6")])
    assert trivy_gate.is_upstream("chart/charts/nats/templates/stateful-set.yaml", root)


def test_parent_repo_nats_is_upstream_two_steps_down(tmp_path):
    """`yadgarhq/chart` scanning itself: `platform` is OURS, so the walk
    recurses into platform's OWN `Chart.lock` -- read out of the `.tgz`
    `helm dependency update` actually left, never a `charts/platform/`
    directory -- where `nats` is not."""
    root = tmp_path / "chart"
    write_lock(root / "Chart.lock", [("platform", YADGAR, "0.1.34")])
    write_dep_archive(
        root / "charts",
        "platform",
        "0.1.34",
        [("nats", "https://nats-io.github.io/k8s/helm/charts", "2.14.6")],
    )
    assert trivy_gate.is_upstream(
        "chart/charts/platform/charts/nats/templates/stateful-set.yaml", root
    )


def test_an_estate_modules_own_template_is_not_upstream(tmp_path):
    """`iam` is published by this estate and vendors nothing of its own: its
    templates bottom out estate-owned, never ignorable."""
    root = tmp_path / "chart"
    write_lock(root / "Chart.lock", [("iam", YADGAR, "0.9.1")])
    assert not trivy_gate.is_upstream("chart/charts/iam/templates/deployment.yaml", root)


def test_a_path_outside_chart_charts_is_not_upstream(tmp_path):
    assert not trivy_gate.is_upstream("example/kind/application.yaml", tmp_path / "chart")


def test_an_undeclared_dependency_name_is_not_upstream(tmp_path):
    """A name trivy never actually reports -- not in any `Chart.lock` at this
    level -- defaults to estate-owned rather than upstream. Unreachable for a
    real `Target` trivy produced, since trivy only names paths it found on
    disk; reachable for a mangled `.trivyignore.yaml` path, which is exactly
    where a conservative default belongs."""
    root = tmp_path / "chart"
    write_lock(root / "Chart.lock", [("platform", YADGAR, "0.1.34")])
    assert not trivy_gate.is_upstream("chart/charts/ghost/templates/x.yaml", root)


# --------------------------------------------------------------- expired_at


def test_expired_at_loads_as_a_date_not_a_string(tmp_path):
    """THE RED CASE NAMED BY THE REVIEW: exactly `yadgarhq/chart#33`'s file
    shape -- an unquoted date -- loads through `yaml.safe_load` as
    `datetime.date`, never `str`. A reader that assumed a string (`.split`,
    `.startswith`, `fromisoformat` on something already a `date`) would raise
    on every real file in this estate rather than on a crafted one."""
    path = tmp_path / ".trivyignore.yaml"
    path.write_text(
        "misconfigurations:\n"
        "  - id: KSV-0014\n"
        "    paths:\n"
        "      - \"chart/charts/platform/charts/nats/templates/stateful-set.yaml\"\n"
        "    statement: test\n"
        "    expired_at: 2027-01-08\n"
    )
    raw = yaml.safe_load(path.read_text())
    assert isinstance(raw["misconfigurations"][0]["expired_at"], datetime.date)
    assert not isinstance(raw["misconfigurations"][0]["expired_at"], str)
    entries = trivy_gate.load_entries(path)
    assert entries[0].expired_at == datetime.date(2027, 1, 8)


def test_expired_at_as_a_quoted_string_also_loads(tmp_path):
    """Legal YAML, unused by any real file here -- not a second path that
    silently never runs."""
    path = tmp_path / ".trivyignore.yaml"
    path.write_text(
        "misconfigurations:\n"
        "  - id: KSV-0014\n"
        "    paths: [\"chart/charts/platform/charts/nats/templates/stateful-set.yaml\"]\n"
        "    statement: test\n"
        "    expired_at: \"2027-01-08\"\n"
    )
    entries = trivy_gate.load_entries(path)
    assert entries[0].expired_at == datetime.date(2027, 1, 8)


def test_an_absent_ignorefile_is_an_empty_list(tmp_path):
    assert trivy_gate.load_entries(tmp_path / "nope.yaml") == []


def test_unparseable_ignorefile_refuses_rather_than_running_empty(tmp_path):
    path = tmp_path / ".trivyignore.yaml"
    path.write_text("misconfigurations: \"not a list\"\n")
    with pytest.raises(trivy_gate.Refused):
        trivy_gate.load_entries(path)


# --------------------------------------------------------------- the verdict

NATS_LOCKS = [("platform", YADGAR, "0.1.34")]


def chart_root(tmp_path) -> pathlib.Path:
    """The parent chart's own `Chart.lock` plus `platform`'s, exactly as
    `helm dependency update chart` leaves them on a real checkout: the
    parent's is a loose file, `platform`'s is read out of its `.tgz`."""
    root = tmp_path / "chart"
    write_lock(root / "Chart.lock", NATS_LOCKS)
    write_dep_archive(
        root / "charts",
        "platform",
        "0.1.34",
        [("nats", "https://nats-io.github.io/k8s/helm/charts", "2.14.6")],
    )
    return root


NATS_TARGET = "chart/charts/platform/charts/nats/templates/stateful-set.yaml"


def entry(id_="KSV-0014", paths=None, expired_at=TODAY + datetime.timedelta(days=90)):
    return trivy_gate.Entry(
        id=id_,
        paths=paths if paths is not None else [NATS_TARGET],
        statement="test",
        expired_at=expired_at,
        index=1,
    )


def test_a_valid_entry_covers_its_matching_upstream_finding(tmp_path):
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    v = trivy_gate.evaluate(findings, [entry()], TODAY, chart_root(tmp_path))
    assert v.ok
    assert v.unignored_findings == []
    assert v.stale_entries == []


def test_an_estate_finding_fails_even_if_some_entry_would_otherwise_match(tmp_path):
    """OUTSIDE THE BOUNDARY ALWAYS FAILS. Constructed so an entry exists that
    matches on id+glob -- the entry alone is not what refuses it."""
    root = chart_root(tmp_path)
    estate_target = "chart/charts/platform/templates/certificates.yaml"
    findings = [trivy_gate.Finding(target=estate_target, id="KSV-0014")]
    broad = entry(paths=["chart/charts/platform/**"])
    v = trivy_gate.evaluate(findings, [broad], TODAY, root)
    assert not v.ok
    assert [f.target for f in v.estate_findings] == [estate_target]


def test_an_unignored_upstream_finding_fails(tmp_path):
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    v = trivy_gate.evaluate(findings, [], TODAY, chart_root(tmp_path))
    assert not v.ok
    assert v.unignored_findings == findings


def test_an_entry_with_no_paths_is_stale(tmp_path):
    v = trivy_gate.evaluate([], [entry(paths=[])], TODAY, chart_root(tmp_path))
    assert not v.ok
    assert len(v.stale_entries) == 1
    assert "no `paths`" in v.stale_entries[0][1]


def test_an_entry_matching_no_finding_is_stale(tmp_path):
    v = trivy_gate.evaluate([], [entry()], TODAY, chart_root(tmp_path))
    assert not v.ok
    assert "matches no finding" in v.stale_entries[0][1]


def test_an_expired_entry_no_longer_applies_and_is_itself_stale(tmp_path):
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    expired = entry(expired_at=TODAY - datetime.timedelta(days=1))
    v = trivy_gate.evaluate(findings, [expired], TODAY, chart_root(tmp_path))
    assert not v.ok
    # The finding is unignored (the expired entry no longer covers it) AND the
    # entry is separately reported stale -- two failures, not one swallowing
    # the other.
    assert v.unignored_findings == findings
    assert any("expired" in reason for _, reason in v.stale_entries)


def test_an_entry_expiring_exactly_today_no_longer_applies(tmp_path):
    """`<= today`, not `< today`: a review due today is due, not tomorrow."""
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    v = trivy_gate.evaluate(findings, [entry(expired_at=TODAY)], TODAY, chart_root(tmp_path))
    assert any("expired" in reason for _, reason in v.stale_entries)
    assert v.unignored_findings == findings


def test_the_too_broad_parent_glob_is_stale_not_valid(tmp_path):
    """THE MISTAKE A REVIEWER ACTUALLY MADE drafting `yadgarhq/chart#33`:
    `chart/charts/**` also covers every module chart's own templates
    (`chart/charts/iam/...`), so it is refused as reaching outside the
    upstream boundary -- regardless of whether it happens to also match a
    real upstream finding."""
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    too_broad = entry(paths=["chart/charts/**"])
    v = trivy_gate.evaluate(findings, [too_broad], TODAY, root)
    assert not v.ok
    assert any("upstream boundary" in reason for _, reason in v.stale_entries)
    # And the finding it would otherwise have covered is unignored, not
    # silently let through by the same bad entry.
    assert v.unignored_findings == findings


def test_mutation_the_stale_match_check_is_load_bearing(tmp_path):
    """MUTATION-CHECKED: an entry whose `id` matches but whose glob does not
    must be stale ("matches no finding"), never silently treated as valid.
    Breaking the glob check in `evaluate` (matching on `id` alone) would turn
    this green."""
    root = chart_root(tmp_path)
    wrong_path = entry(paths=["chart/charts/platform/charts/nats/templates/other.yaml"])
    v = trivy_gate.evaluate([], [wrong_path], TODAY, root)
    assert any("matches no finding" in reason for _, reason in v.stale_entries)


OTHER_TARGET = "chart/charts/platform/charts/nats/templates/service.yaml"


def test_a_multi_path_entry_with_one_dead_path_names_that_path_as_stale(tmp_path):
    """#161: staleness is per PATH. Only `NATS_TARGET` still produces the
    finding; `OTHER_TARGET` is a dead path that would silently pre-approve a
    future finding there."""
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    e = entry(paths=[NATS_TARGET, OTHER_TARGET])
    v = trivy_gate.evaluate(findings, [e], TODAY, root)
    assert len(v.stale_entries) == 1
    assert OTHER_TARGET in v.stale_entries[0][1]
    assert NATS_TARGET not in v.stale_entries[0][1]
    assert not v.ok


def test_a_multi_path_entry_with_every_path_live_is_not_stale(tmp_path):
    """#161 companion: both paths match a finding -- pristine, still green."""
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014"), trivy_gate.Finding(target=OTHER_TARGET, id="KSV-0014")]
    v = trivy_gate.evaluate(findings, [entry(paths=[NATS_TARGET, OTHER_TARGET])], TODAY, root)
    assert v.stale_entries == []
    assert v.ok


def test_a_multi_path_entry_with_two_dead_paths_reports_each(tmp_path):
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    dead2 = "chart/charts/platform/charts/nats/templates/third.yaml"
    v = trivy_gate.evaluate(findings, [entry(paths=[NATS_TARGET, OTHER_TARGET, dead2])], TODAY, root)
    assert len(v.stale_entries) == 2
    assert {OTHER_TARGET in r for _, r in v.stale_entries} == {True, False}
    assert any(dead2 in r for _, r in v.stale_entries)


def test_a_glob_path_is_live_if_it_matches_one_finding(tmp_path):
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-0014")]
    glob = "chart/charts/platform/charts/nats/templates/*.yaml"
    v = trivy_gate.evaluate(findings, [entry(paths=[glob])], TODAY, root)
    assert v.stale_entries == []


def test_a_wrong_id_finding_does_not_keep_a_path_live(tmp_path):
    """The old `matches no finding` reason stays when EVERY path is dead."""
    root = chart_root(tmp_path)
    findings = [trivy_gate.Finding(target=NATS_TARGET, id="KSV-9999")]
    v = trivy_gate.evaluate(findings, [entry(paths=[NATS_TARGET])], TODAY, root)
    assert any("matches no finding" in reason for _, reason in v.stale_entries)


# --------------------------------------------------------- trivy invocation


def fake_trivy(version="0.74.0", config_stdout='{"Results": []}', config_stderr="", seen=None):
    """A `subprocess.run` stand-in that answers BOTH calls `run_trivy` makes:
    `trivy version --format json` (dispatched by `args[1] == "version"`) and
    the real `trivy config ...` scan. `seen`, if given, records the `config`
    call's argv for the caller to inspect afterward.
    """

    def fake_run(args, capture_output, text):
        if args[0] == "helm":
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if seen is not None:
            seen["args"] = args
        if args[1] == "version":
            return subprocess.CompletedProcess(args, 0, stdout=f'{{"Version": "{version}"}}', stderr="")
        return subprocess.CompletedProcess(args, 0, stdout=config_stdout, stderr=config_stderr)

    return fake_run


def test_run_trivy_refuses_on_the_skipping_chart_warn_even_with_a_helm_result(tmp_path, monkeypatch):
    """ADR-0645: the text match stays. Case A -- `chart/` is broken (WARN) while a
    healthy chart elsewhere (`extra/ok`) still yields a helm result."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: x\n")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy(
            config_stdout='{"Results": [{"Type": "helm", "Target": "extra/ok/templates/a.yaml"}]}',
            config_stderr='WARN\t[helm scanner] Skipping chart file_path="chart" err="..."\n',
        ),
    )
    with pytest.raises(trivy_gate.Refused, match="Skipping chart"):
        trivy_gate.run_trivy(tmp_path / "chart")


def test_run_trivy_refuses_a_skipped_chart_elsewhere_with_no_root_chart(tmp_path, monkeypatch):
    """Case B -- no root `chart/` at all (the actions repo), a broken fixture chart
    elsewhere logs the WARN while another chart renders. Old gate refused."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy(
            config_stdout='{"Results": [{"Type": "helm", "Target": "other/ok/templates/a.yaml"}]}',
            config_stderr='WARN\t[helm scanner] Skipping chart file_path="fixtures/config/chart"\n',
        ),
    )
    with pytest.raises(trivy_gate.Refused, match="Skipping chart"):
        trivy_gate.run_trivy(tmp_path / "chart")


def test_run_trivy_refuses_when_only_a_chart_outside_chart_dir_rendered(tmp_path, monkeypatch):
    """No WARN at all, `chart/Chart.yaml` exists, the only helm result is at
    `extra/ok/`: a healthy chart elsewhere must not mask a dead `chart/`."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: x\n")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy(config_stdout='{"Results": [{"Type": "helm", "Target": "extra/ok/templates/a.yaml"}]}'),
    )
    with pytest.raises(trivy_gate.Refused, match="zero"):
        trivy_gate.run_trivy(tmp_path / "chart")


def test_run_trivy_refuses_zero_helm_results_when_chart_has_no_ci_values(tmp_path, monkeypatch):
    """#372: `chart/Chart.yaml` exists, `chart/ci/` does not (yadgarhq/config's
    shape), no `--helm-values` -- still refused on zero helm results."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: x\n")
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy())
    with pytest.raises(trivy_gate.Refused, match="zero"):
        trivy_gate.run_trivy(tmp_path / "chart")


def test_run_trivy_accepts_a_chart_without_ci_values_that_rendered(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: x\n")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy(config_stdout='{"Results": [{"Type": "helm", "Target": "chart/templates/a.yaml"}]}'),
    )
    assert trivy_gate.run_trivy(tmp_path / "chart")["Results"]


def test_run_trivy_with_no_chart_needs_no_helm_result(tmp_path, monkeypatch):
    """Companion: a repo with no `chart/Chart.yaml` is not asked for helm results."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy())
    assert trivy_gate.run_trivy(tmp_path / "chart") == {"Results": []}


def test_run_trivy_refuses_on_zero_helm_results_with_helm_values(tmp_path, monkeypatch):
    """Even with no WARN at all, a scan that passed `--helm-values` and still
    reports zero `helm`-typed results refuses (chart/Chart.yaml present)."""
    monkeypatch.chdir(tmp_path)
    chart_dir = tmp_path / "chart"
    (chart_dir / "ci").mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text("name: x\n")
    (chart_dir / "ci" / "values.yaml").write_text("{}\n")
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy())
    with pytest.raises(trivy_gate.Refused, match="zero"):
        trivy_gate.run_trivy(chart_dir)


def test_the_embedded_checks_error_is_documented_next_to_the_flag():
    """#155: the expected stderr ERROR is commented beside `--skip-check-update`."""
    src = pathlib.Path(trivy_gate.__file__).read_text()
    idx = src.index('"--skip-check-update"')
    assert "Falling back to embedded checks" in src[max(0, idx - 700) : idx]


def test_run_trivy_never_passes_quiet_and_always_blanks_trivys_own_files(tmp_path, monkeypatch):
    """FORBIDDEN BY CONSTRUCTION. `--quiet` hides the one WARN this gate
    depends on. `--config`/`--ignorefile` are ALWAYS `/dev/null`: trivy
    auto-loads a `trivy.yaml` and a plain `.trivyignore` from the working
    directory with no flag asking for either (measured: a `trivy.yaml` with
    `scan: skip-dirs:` silently dropped a whole directory from a real scan;
    a plain `.trivyignore` silently dropped a finding by ID, no path
    required at all) -- this gate's own review record is
    `.trivyignore.yaml`, applied by `evaluate()`, never trivy's own two
    auto-loaded files."""
    monkeypatch.chdir(tmp_path)
    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    seen = {}
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy(seen=seen))
    trivy_gate.run_trivy(chart_dir)
    args = seen["args"]
    assert "--quiet" not in args
    assert "--exit-code" in args and "0" in args
    assert args[args.index("--config") + 1] == "/dev/null"
    assert args[args.index("--ignorefile") + 1] == "/dev/null"
    assert "--skip-check-update" in args
    assert "--skip-version-check" in args


def test_run_trivy_refuses_the_wrong_version(tmp_path, monkeypatch):
    """THE REASON FOR THIS CHECK, measured rather than theoretical:
    `aquasecurity/trivy-action` with no `version:` input installs its own
    default (0.70.0) and prepends its bin directory onto `$GITHUB_PATH` for
    every later step -- so an install of the pinned version run AFTER that
    action silently loses. 0.70.0 also has no `Skipping chart` WARN at all
    (it writes a differently-worded `ERROR` instead), so running against the
    wrong version would not just be an untested variable, it would make the
    render-check above blind."""
    monkeypatch.chdir(tmp_path)
    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy(version="0.70.0"))
    with pytest.raises(trivy_gate.Refused, match="0.70.0"):
        trivy_gate.run_trivy(chart_dir)


def test_require_trivy_version_accepts_only_the_exact_pin():
    trivy_gate.require_trivy_version("0.74.0")
    with pytest.raises(trivy_gate.Refused, match="0.75.0"):
        trivy_gate.require_trivy_version("0.75.0")


# ------------------------------------------------- the legacy .trivyignore


def test_load_legacy_ids_skips_comments_and_blank_lines(tmp_path):
    path = tmp_path / ".trivyignore"
    path.write_text("# a reviewed exception\n\nDS-0002\n  KSV-9999  \n# another\n")
    assert trivy_gate.load_legacy_ids(path) == {"DS-0002", "KSV-9999"}


def test_load_legacy_ids_strips_a_trailing_inline_comment(tmp_path):
    path = tmp_path / ".trivyignore"
    path.write_text("DS-0002 # Containerfile build stage, no USER needed\n")
    assert trivy_gate.load_legacy_ids(path) == {"DS-0002"}


def test_load_legacy_ids_is_empty_when_absent(tmp_path):
    assert trivy_gate.load_legacy_ids(tmp_path / "nope") == set()


def test_apply_legacy_ignore_drops_a_non_chart_finding_by_id():
    findings = [trivy_gate.Finding(target="containers/rust-build/Containerfile", id="DS-0002")]
    assert trivy_gate.apply_legacy_ignore(findings, {"DS-0002"}) == []


def test_apply_legacy_ignore_never_drops_a_chart_finding():
    """THE RED CASE THE REVIEW NAMED: a legacy ID on a `chart/` finding still
    fails. The plain format carries no path, so letting it reach a chart
    finding would make a Containerfile-shaped review silently cover a
    same-numbered check anywhere a chart renders, estate-authored templates
    included -- the exact hole `--ignorefile /dev/null` exists to close."""
    chart_finding = trivy_gate.Finding(target="chart/charts/platform/charts/nats/templates/x.yaml", id="DS-0002")
    assert trivy_gate.apply_legacy_ignore([chart_finding], {"DS-0002"}) == [chart_finding]


def test_apply_legacy_ignore_leaves_an_uncovered_finding_alone():
    findings = [trivy_gate.Finding(target="Containerfile", id="DS-0099")]
    assert trivy_gate.apply_legacy_ignore(findings, {"DS-0002"}) == findings


def test_load_legacy_ids_refuses_an_exp_suffix_and_points_to_the_yaml_file(tmp_path):
    """#155: trivy's plain `ID exp:DATE` would become the bogus ID
    `"DS-0002 exp:..."` and silently stop working; refuse instead."""
    path = tmp_path / ".trivyignore"
    path.write_text("DS-0002 exp:2999-01-01\n")
    with pytest.raises(trivy_gate.Refused, match=r"\.trivyignore\.yaml"):
        trivy_gate.load_legacy_ids(path)


def test_load_legacy_ids_refuses_an_expired_exp_suffix_too(tmp_path):
    path = tmp_path / ".trivyignore"
    path.write_text("KSV-1\nDS-0002 exp:2000-01-01\n")
    with pytest.raises(trivy_gate.Refused, match="exp:"):
        trivy_gate.load_legacy_ids(path)


def test_load_legacy_ids_ignores_exp_inside_a_comment(tmp_path):
    """Companion: bare-ID behaviour is unchanged; `exp:` in a comment is not an entry."""
    path = tmp_path / ".trivyignore"
    path.write_text("DS-0002  # was exp:2026-01-01, now permanent\n")
    assert trivy_gate.load_legacy_ids(path) == {"DS-0002"}


def test_run_trivy_refuses_zero_helm_results_with_helm_values_even_without_chart_yaml(tmp_path, monkeypatch):
    """ADR-0645: the old `--helm-values` check is kept unchanged -- it did not
    need `chart/Chart.yaml` to exist."""
    monkeypatch.chdir(tmp_path)
    chart_dir = tmp_path / "chart"
    (chart_dir / "ci").mkdir(parents=True)
    (chart_dir / "ci" / "values.yaml").write_text("{}\n")
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy())
    with pytest.raises(trivy_gate.Refused, match="zero"):
        trivy_gate.run_trivy(chart_dir)


# ------------------------------- one pass per CI values file (yaadgaar #179)


def _helm_result(target, *ids, message="m"):
    return {
        "Type": "helm",
        "Target": target,
        "Misconfigurations": [{"ID": i, "Message": message, "CauseMetadata": {}} for i in ids],
    }


def fake_trivy_passes(by_values, version="0.74.0", calls=None):
    """A `subprocess.run` stand-in for a multi-pass scan. `by_values` maps the
    BASENAME of the `--helm-values` file in the argv (or `None` for a pass with
    no `--helm-values` at all) to `(results, stderr)`. `calls`, if given,
    collects every `config` argv in order."""
    import json as _json

    def fake_run(args, capture_output, text):
        if args[0] == "helm":
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[1] == "version":
            return subprocess.CompletedProcess(args, 0, stdout=f'{{"Version": "{version}"}}', stderr="")
        if calls is not None:
            calls.append(list(args))
        key = pathlib.Path(args[args.index("--helm-values") + 1]).name if "--helm-values" in args else None
        results, stderr = by_values[key]
        return subprocess.CompletedProcess(args, 0, stdout=_json.dumps({"Results": results}), stderr=stderr)

    return fake_run


def estate_chart(tmp_path, primary=True):
    chart_dir = tmp_path / "chart"
    (chart_dir / "ci").mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text("name: x\n")
    if primary:
        (chart_dir / "ci" / "values.yaml").write_text("operators:\n  create: true\n")
    (chart_dir / "ci" / "estate-values.yaml").write_text("operators:\n  create: false\n")
    return chart_dir


def test_every_ci_values_file_gets_its_own_pass(tmp_path, monkeypatch):
    """THE RED CASE #179 NAMED: `ci/values.yaml` and `ci/estate-values.yaml`
    render disjoint objects; findings from BOTH renders reach the verdict."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    write_lock(chart_dir / "Chart.lock", [("nats", "https://nats-io.github.io/k8s/helm/charts", "1.2.3")])
    calls = []
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/charts/nats/templates/s.yaml", "KSV-0014")], ""),
                "estate-values.yaml": ([_helm_result("chart/templates/valkey.yaml", "KSV-0118")], ""),
            },
            calls=calls,
        ),
    )
    report = trivy_gate.run_trivy(chart_dir)
    assert len(calls) == 2
    found = {(f.target, f.id) for f in trivy_gate.findings_from_report(report)}
    assert found == {
        ("chart/charts/nats/templates/s.yaml", "KSV-0014"),
        ("chart/templates/valkey.yaml", "KSV-0118"),
    }
    verdict = trivy_gate.evaluate(trivy_gate.findings_from_report(report), [], TODAY, chart_dir)
    assert [f.target for f in verdict.estate_findings] == ["chart/templates/valkey.yaml"]


def test_each_pass_names_only_its_own_values_file(tmp_path, monkeypatch):
    """The ct convention: an extra file renders ALONE, never layered over
    `ci/values.yaml` -- platform's mixed-release guard (ADR-0787) refuses
    operators plus estate in one render. Every pass carries the api versions."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    (chart_dir / "ci" / "api-versions.txt").write_text("cert-manager.io/v1\n")
    calls = []
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes({"values.yaml": ok, "estate-values.yaml": ok}, calls=calls),
    )
    trivy_gate.run_trivy(chart_dir)
    values = [[a[i + 1] for i, x in enumerate(a) if x == "--helm-values"] for a in calls]
    assert values == [[str(chart_dir / "ci" / "values.yaml")], [str(chart_dir / "ci" / "estate-values.yaml")]]
    for a in calls:
        assert a[a.index("--helm-api-versions") + 1] == "cert-manager.io/v1"
        assert a[a.index("--config") + 1] == "/dev/null"
        assert a[a.index("--ignorefile") + 1] == "/dev/null"
        assert "--quiet" not in a


def test_an_extra_pass_runs_even_with_no_primary_values_file(tmp_path, monkeypatch):
    """No `ci/values.yaml`: the primary pass runs bare, as today, and the
    extra file still gets its own pass."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path, primary=False)
    calls = []
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess, "run", fake_trivy_passes({None: ok, "estate-values.yaml": ok}, calls=calls)
    )
    trivy_gate.run_trivy(chart_dir)
    assert ["--helm-values" in a for a in calls] == [False, True]


def test_a_skipping_chart_warn_on_only_the_extra_pass_refuses_naming_it(tmp_path, monkeypatch):
    """ADR-0645: the WARN refusal runs PER PASS. A healthy primary pass must
    not mask an extra file that did not render."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": (
                    [_helm_result("chart/templates/a.yaml")],
                    'WARN\t[helm scanner] Skipping chart file_path="chart"\n',
                ),
            }
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)Skipping chart.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_an_extra_pass_with_zero_helm_results_refuses_naming_it(tmp_path, monkeypatch):
    """The `--helm-values` zero check runs PER PASS: a pass that renders
    nothing is a broken file, not a clean one."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": ([], ""),
            }
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)zero.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_an_extra_pass_with_helm_results_only_outside_chart_refuses(tmp_path, monkeypatch):
    """The `chart/`-scoped count runs PER PASS too: a helm result elsewhere in
    the tree does not stand in for the extra file's own render."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": ([_helm_result("extra/ok/templates/a.yaml")], ""),
            }
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)zero.*under `chart/`.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_each_pass_prints_its_own_values_file_and_helm_count(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": (
                    [_helm_result("chart/templates/b.yaml"), _helm_result("chart/templates/c.yaml")],
                    "",
                ),
            }
        ),
    )
    trivy_gate.run_trivy(chart_dir)
    out = capsys.readouterr().out
    assert "values.yaml: 1 helm-typed result(s)" in out
    assert "estate-values.yaml: 2 helm-typed result(s)" in out


# Real trivy 0.74.0 messages, measured on the nats StatefulSet (platform and
# the parent chart, 2026-11-01). KSV-0118's container message is NOT unique per
# object: trivy reports it twice for two different blocks of one StatefulSet.
NATS_RORF = "Container 'nats' of StatefulSet 'nats' should set 'securityContext.readOnlyRootFilesystem' to true"
RELOADER_RORF = "Container 'reloader' of StatefulSet 'nats' should set 'securityContext.readOnlyRootFilesystem' to true"
NATS_DEFAULT_SC = "container nats in default namespace is using the default security context"
STS = "chart/charts/nats/templates/stateful-set.yaml"


def _merged(tmp_path, monkeypatch, primary, estate):
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes({"values.yaml": ([primary], ""), "estate-values.yaml": ([estate], "")}),
    )
    return chart_dir, trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))


def test_a_finding_both_passes_report_counts_once(tmp_path, monkeypatch):
    """Duplicates are removed ACROSS passes: a template that renders the same
    object under both values files is one finding."""
    shared = _helm_result("chart/templates/shared.yaml", "KSV-0014", message=NATS_RORF)
    chart_dir, findings = _merged(tmp_path, monkeypatch, shared, shared)
    assert len(findings) == 1
    verdict = trivy_gate.evaluate(findings, [], TODAY, chart_dir)
    assert "1 finding(s) in this repository's OWN templates" in trivy_gate.render_report(verdict)


def test_two_same_message_findings_in_one_pass_both_survive(tmp_path, monkeypatch):
    """NEVER inside one pass: trivy's `Message` is not unique per object, so a
    one-pass run lists exactly what it listed before extra passes existed."""
    monkeypatch.chdir(tmp_path)
    chart_dir = tmp_path / "chart"
    (chart_dir / "ci").mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text("name: x\n")
    (chart_dir / "ci" / "values.yaml").write_text("{}\n")
    twice = _helm_result(STS, "KSV-0118", "KSV-0118", message=NATS_DEFAULT_SC)
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy_passes({"values.yaml": ([twice], "")}))
    findings = trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))
    assert [(f.target, f.id) for f in findings] == [(STS, "KSV-0118"), (STS, "KSV-0118")]


def test_the_merge_keeps_the_largest_per_pass_count_from_either_pass(tmp_path, monkeypatch):
    """Per key, the merged count is the largest count any single pass
    reported -- whichever pass that is."""
    two = _helm_result(STS, "KSV-0118", "KSV-0118", message=NATS_DEFAULT_SC)
    one = _helm_result(STS, "KSV-0118", message=NATS_DEFAULT_SC)
    three = _helm_result(STS, "KSV-0118", "KSV-0118", "KSV-0118", message=NATS_DEFAULT_SC)
    _, findings = _merged(tmp_path / "a", monkeypatch, two, one)
    assert len(findings) == 2
    _, findings = _merged(tmp_path / "b", monkeypatch, one, three)
    assert len(findings) == 3


def test_the_merge_keeps_the_largest_count_over_three_passes():
    """1, then 3, then 2: the merged count is 3, never 1 + 3 or 3 + 2."""
    def run(n):
        return [_helm_result(STS, *["KSV-0118"] * n, message=NATS_DEFAULT_SC)]

    merged = trivy_gate.merge_pass_results([run(1), run(3), run(2)])
    assert len(trivy_gate.findings_from_report({"Results": merged})) == 3


def test_findings_from_report_keeps_two_objects_with_the_same_check_in_one_file():
    report = {
        "Results": [
            {
                "Target": STS,
                "Misconfigurations": [
                    {"ID": "KSV-0014", "Message": NATS_RORF},
                    {"ID": "KSV-0014", "Message": RELOADER_RORF},
                ],
            }
        ]
    }
    assert [f.resource for f in trivy_gate.findings_from_report(report)] == [NATS_RORF, RELOADER_RORF]


def test_the_merge_prefers_cause_metadata_resource_when_trivy_sets_it(tmp_path, monkeypatch):
    """`CauseMetadata.Resource`, when trivy sets it, is the key -- two passes
    whose messages differ for the same resource still merge to one."""
    a = {"Type": "dockerfile", "Target": "Containerfile",
         "Misconfigurations": [{"ID": "DS-0002", "Message": "one", "CauseMetadata": {"Resource": "r"}}]}
    b = {"Type": "dockerfile", "Target": "Containerfile",
         "Misconfigurations": [{"ID": "DS-0002", "Message": "two", "CauseMetadata": {"Resource": "r"}}]}
    merged = trivy_gate.merge_pass_results([[a, _helm_result("chart/templates/x.yaml")], [b]])
    assert [f.resource for f in trivy_gate.findings_from_report({"Results": merged})] == ["r"]


def test_an_extra_pass_skipping_chart_refusal_points_at_the_values_file(tmp_path, monkeypatch):
    """On an extra pass the primary pass already rendered with the same
    dependencies, so the refusal names the values file as the likely cause."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": ([], 'WARN\t[helm scanner] Skipping chart file_path="chart"\n'),
            }
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"likely cause is \S*estate-values\.yaml itself"):
        trivy_gate.run_trivy(chart_dir)


def test_a_primary_pass_skipping_chart_refusal_does_not_blame_a_values_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes({"values.yaml": ([], 'WARN\t[helm scanner] Skipping chart file_path="chart"\n')}),
    )
    with pytest.raises(trivy_gate.Refused) as exc:
        trivy_gate.run_trivy(chart_dir)
    assert "likely cause" not in str(exc.value)


def test_an_ignore_entry_live_only_in_the_extra_pass_is_not_stale(tmp_path, monkeypatch):
    """Staleness is judged over the MERGED findings: an entry whose only
    match comes from the estate pass is live, not stale."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    write_lock(chart_dir / "Chart.lock", [("nats", "https://nats-io.github.io/k8s/helm/charts", "1.2.3")])
    target = "chart/charts/nats/templates/stateful-set.yaml"
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": ([_helm_result(target, "KSV-0014")], ""),
            }
        ),
    )
    findings = trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))
    verdict = trivy_gate.evaluate(findings, [entry(paths=[target])], TODAY, chart_dir)
    assert verdict.ok, trivy_gate.render_report(verdict)


def test_an_extra_pass_with_zero_helm_results_refuses_even_without_chart_yaml(tmp_path, monkeypatch):
    """The `--helm-values` zero check on its own, per pass: with no
    `chart/Chart.yaml` the `chart/`-scoped count does not run, so only this
    check can catch an extra file that rendered nothing."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    (chart_dir / "Chart.yaml").unlink()
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_passes(
            {
                "values.yaml": ([_helm_result("chart/templates/a.yaml")], ""),
                "estate-values.yaml": ([], ""),
            }
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)--helm-values scan reported zero.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


# ------------------------- helm.sh/hook templates (yaadgaar #526)
#
# Measured, trivy 0.74.0: the helm scanner reports NO result for an object
# annotated `helm.sh/hook`, under any values file. The hook pass renders with
# `helm template` and scans this chart's own hook objects as kubernetes files.

HOOK_JOB = """---
# Source: platform/templates/preflight.yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: preflight
  annotations:
    helm.sh/hook: pre-install,pre-upgrade
spec: {}
"""
PLAIN_CM = """---
# Source: platform/templates/config.yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: plain
"""
UPSTREAM_HOOK = """---
# Source: platform/charts/gateway-helm/templates/certgen.yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: certgen
  annotations:
    "helm.sh/hook": pre-install
spec: {}
"""


def test_hook_manifests_keeps_every_hook_object_of_the_chart_and_its_subcharts():
    """yaadgaar #530: a vendored subchart's hook object (`# Source:
    <chart>/charts/<sub>/templates/...`) is scanned at its `chart/charts/...`
    path, beside this chart's own; plain objects stay out."""
    got = trivy_gate.hook_manifests(HOOK_JOB + PLAIN_CM + UPSTREAM_HOOK)
    assert sorted(got) == [
        "chart/charts/gateway-helm/templates/certgen.yaml",
        "chart/templates/preflight.yaml",
    ]
    assert "kind: Job" in got["chart/templates/preflight.yaml"][0]
    assert "ConfigMap" not in "".join(got["chart/templates/preflight.yaml"])


def test_hook_manifests_maps_a_nested_subchart_hook_to_its_chart_path():
    nested = UPSTREAM_HOOK.replace("platform/charts/gateway-helm/", "platform/charts/a/charts/b/")
    assert list(trivy_gate.hook_manifests(nested)) == ["chart/charts/a/charts/b/templates/certgen.yaml"]


def test_hook_manifests_groups_every_hook_object_of_one_template():
    rbac = (
        "---\n# Source: platform/templates/rbac.yaml\nkind: ServiceAccount\nmetadata:\n  name: a\n"
        "  annotations:\n    helm.sh/hook: pre-install\n"
        "---\n# Source: platform/templates/rbac.yaml\nkind: Role\nmetadata:\n  name: a\n"
        "  annotations:\n    helm.sh/hook: pre-install\n"
    )
    assert [len(v) for v in trivy_gate.hook_manifests(rbac).values()] == [2]


def test_hook_manifests_refuses_a_hook_object_with_no_source_line():
    with pytest.raises(trivy_gate.Refused, match="Source"):
        trivy_gate.hook_manifests("---\nkind: Job\nmetadata:\n  annotations:\n    helm.sh/hook: pre-install\n")


def _k8s_result(target, *ids, message="m"):
    return {
        "Type": "kubernetes",
        "Target": target,
        "Misconfigurations": [{"ID": i, "Message": message, "CauseMetadata": {}} for i in ids],
    }


def fake_trivy_with_hooks(by_values, helm_by_values, hook_findings=None, helm_rc=0, drop=0, calls=None):
    """`fake_trivy_passes` plus `helm template` (keyed by the `-f` basename,
    `None` for no `-f`) and the hook scan, which answers one kubernetes result
    per file actually written under its scan directory -- minus `drop` of
    them -- carrying `hook_findings[target]` IDs."""
    import json as _json

    hook_findings = hook_findings or {}

    def fake_run(args, capture_output, text):
        if calls is not None:
            calls.append(list(args))
        if args[0] == "helm":
            key = pathlib.Path(args[args.index("-f") + 1]).name if "-f" in args else None
            return subprocess.CompletedProcess(args, helm_rc, stdout=helm_by_values.get(key, ""), stderr="boom")
        if args[1] == "version":
            return subprocess.CompletedProcess(args, 0, stdout='{"Version": "0.74.0"}', stderr="")
        if "--misconfig-scanners" in args:
            root = pathlib.Path(args[-1])
            files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.yaml"))
            results = [_k8s_result(t, *hook_findings.get(t, ())) for t in files[drop:]]
            return subprocess.CompletedProcess(args, 0, stdout=_json.dumps({"Results": results}), stderr="")
        key = pathlib.Path(args[args.index("--helm-values") + 1]).name if "--helm-values" in args else None
        results, stderr = by_values[key]
        return subprocess.CompletedProcess(args, 0, stdout=_json.dumps({"Results": results}), stderr=stderr)

    return fake_run


def test_a_hook_templates_finding_reaches_the_verdict(tmp_path, monkeypatch):
    """THE RED CASE #526 NAMED: a finding on a hook object -- which trivy's
    helm scanner never reports -- joins the merged report at its `chart/`
    path and fails the gate as estate-authored."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks(
            {"values.yaml": ok, "estate-values.yaml": ok},
            {"estate-values.yaml": HOOK_JOB + PLAIN_CM + UPSTREAM_HOOK},
            hook_findings={"chart/templates/preflight.yaml": ["KSV-0014"]},
        ),
    )
    findings = trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))
    assert ("chart/templates/preflight.yaml", "KSV-0014") in {(f.target, f.id) for f in findings}
    verdict = trivy_gate.evaluate(findings, [], TODAY, chart_dir)
    assert [f.target for f in verdict.estate_findings] == ["chart/templates/preflight.yaml"]


def test_a_vendored_subcharts_hook_finding_reaches_the_verdict_as_upstream(tmp_path, monkeypatch):
    """THE RED CASE #530 NAMED: a flagged hook object of a vendored upstream
    subchart is scanned, classified upstream, and fails the gate until a
    `.trivyignore.yaml` entry covers its exact file."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    write_lock(chart_dir / "Chart.lock", [("gateway-helm", "https://example.test/charts", "1.2.3")])
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    target = "chart/charts/gateway-helm/templates/certgen.yaml"
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks(
            {"values.yaml": ok, "estate-values.yaml": ok},
            {"estate-values.yaml": HOOK_JOB + UPSTREAM_HOOK},
            hook_findings={target: ["KSV-0114"]},
        ),
    )
    findings = trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))
    assert (target, "KSV-0114") in {(f.target, f.id) for f in findings}
    verdict = trivy_gate.evaluate(findings, [], TODAY, chart_dir)
    assert [f.target for f in verdict.unignored_findings] == [target]
    assert verdict.estate_findings == []


def test_the_hook_render_uses_each_passs_own_values_and_api_versions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    (chart_dir / "ci" / "api-versions.txt").write_text("cert-manager.io/v1\n")
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    calls = []
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks({"values.yaml": ok, "estate-values.yaml": ok}, {}, calls=calls),
    )
    trivy_gate.run_trivy(chart_dir)
    helm = [a for a in calls if a[0] == "helm"]
    assert [a[a.index("-f") + 1] for a in helm] == [
        str(chart_dir / "ci" / "values.yaml"),
        str(chart_dir / "ci" / "estate-values.yaml"),
    ]
    for a in helm:
        assert a[:3] == ["helm", "template", str(chart_dir)]
        assert a[a.index("--api-versions") + 1] == "cert-manager.io/v1"


def test_the_hook_scan_is_unfiltered_and_kubernetes_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path, primary=False)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    calls = []
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks({None: ok, "estate-values.yaml": ok}, {None: HOOK_JOB}, calls=calls),
    )
    trivy_gate.run_trivy(chart_dir)
    (scan,) = [a for a in calls if "--misconfig-scanners" in a]
    assert scan[scan.index("--misconfig-scanners") + 1] == "kubernetes"
    assert scan[scan.index("--config") + 1] == "/dev/null"
    assert scan[scan.index("--ignorefile") + 1] == "/dev/null"
    assert scan[scan.index("--severity") + 1] == "HIGH,CRITICAL"
    assert "--quiet" not in scan and "--helm-values" not in scan


def test_a_failed_hook_render_refuses_naming_the_pass(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks({"values.yaml": ok, "estate-values.yaml": ok}, {}, helm_rc=1),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)helm template.*values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_a_hook_scan_that_reports_fewer_files_than_written_refuses(tmp_path, monkeypatch):
    """ADR-0578 for the hook pass: every hook file written must come back as
    a kubernetes result, or the scan proves nothing about the missing one."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks({"values.yaml": ok, "estate-values.yaml": ok}, {"estate-values.yaml": HOOK_JOB}, drop=1),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)hook.*0 of 1.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_a_hook_object_both_passes_render_counts_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks(
            {"values.yaml": ok, "estate-values.yaml": ok},
            {"values.yaml": HOOK_JOB, "estate-values.yaml": HOOK_JOB},
            hook_findings={"chart/templates/preflight.yaml": ["KSV-0014"]},
        ),
    )
    findings = trivy_gate.findings_from_report(trivy_gate.run_trivy(chart_dir))
    assert [(f.target, f.id) for f in findings].count(("chart/templates/preflight.yaml", "KSV-0014")) == 1


def test_hook_results_never_stand_in_for_a_dead_helm_render(tmp_path, monkeypatch):
    """ADR-0645: the per-pass helm-count refusals see only the helm scan. A
    hook pass that rendered must not mask a pass whose chart did not."""
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks(
            {"values.yaml": ([_helm_result("chart/templates/a.yaml")], ""), "estate-values.yaml": ([], "")},
            {"values.yaml": HOOK_JOB, "estate-values.yaml": HOOK_JOB},
        ),
    )
    with pytest.raises(trivy_gate.Refused, match=r"(?s)zero.*estate-values\.yaml"):
        trivy_gate.run_trivy(chart_dir)


def test_no_chart_yaml_never_runs_helm(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(trivy_gate.subprocess, "run", fake_trivy_with_hooks({None: ([], "")}, {}, calls=calls))
    trivy_gate.run_trivy(tmp_path / "chart")
    assert not [a for a in calls if a[0] == "helm"]


def test_the_hook_pass_prints_its_own_count(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    chart_dir = estate_chart(tmp_path)
    ok = ([_helm_result("chart/templates/a.yaml")], "")
    monkeypatch.setattr(
        trivy_gate.subprocess,
        "run",
        fake_trivy_with_hooks({"values.yaml": ok, "estate-values.yaml": ok}, {"estate-values.yaml": HOOK_JOB}),
    )
    trivy_gate.run_trivy(chart_dir)
    assert "estate-values.yaml, helm.sh/hook objects: 1 file(s)" in capsys.readouterr().out


def test_require_trivy_version_points_at_the_install_step_not_the_action_input():
    """yaadgaar 569: since yaadgaar 565 the action's `version:` input does nothing.

    The refusal must send the reader to `versions.yaml` and the `install trivy`
    step, which are what decide the binary on PATH now.
    """
    with pytest.raises(trivy_gate.Refused) as exc:
        trivy_gate.require_trivy_version("0.75.0")
    message = str(exc.value)
    assert "versions.yaml" in message
    assert "install trivy" in message
    assert "pin `version:`" not in message
