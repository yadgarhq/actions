"""LEDGER 511, STAGE 5. The chart-baseline gate, and in particular its two-file predicate.

`hooks/chart_baseline.py` is `language: script` and therefore stdlib-only — a
`language: python` hook makes pre-commit pip-install this repository, which is
not a package, and the failure lands in the CONSUMING repository where nothing
explains it. So its YAML scan is hand-written, and a hand parser standing between
a deployment baseline and its subject is worth more evidence than "it looked
right".

THE CENTRAL TEST HERE IS THE EQUIVALENCE ONE, the shape
`test_certificate_usages.py` records for the same reason. It runs the hand scan
and `yaml.safe_load` over one corpus and asserts they agree on EVERY scalar leaf.
PyYAML is available to this suite (the `pytest-scripts` hook installs it) and not
to the hook, which is the asymmetry that makes the comparison possible. A
disagreement means the scan is not a safe stand-in for a YAML parser and the
gate's design fails, whatever its verdicts happen to be.

EVERY GREEN IS PAIRED WITH A RED ON THE SAME TREE, and every case asserts the
EXIT CODE rather than only the message. A suite of conforming inputs proves the
gate returns 0, and so does `true`; asserting the code is also what makes the
mutation proof meaningful — neutering the refusal must redden the whole suite
rather than half of it.

WHY THE PAIRS ARE TIGHT AT THE BOUNDARY. The rule is
`grace >= DRAIN_BUDGET + EXIT_MARGIN + preStop sleep`, so the interesting inputs
are 35/34 with a 5s sleep and 30/29 without one — and 32-with-a-5s-sleep, which a
flat `>= 30` would pass while leaving 27s for a 25s drain plus a 5s exit. A suite
that only tried 35 and 10 would not tell the two rules apart.

THE TRAPS IN THE CORPUS ARE THE REAL ONES, measured against `origin/main` of the
seven module repositories on 2026-09-13:

  * `- maxSkew: {{ .Values.topologySpread.maxSkew }}` is a key on a SEQUENCE ITEM,
    and the leading dash is the only thing between it and a mapping-key pattern.
    The gate's first revision skipped it and reported "sets no maxSkew" against
    all seven charts — a false refusal, the worst failure available here, because
    it reddens honest work and gets the gate removed.
  * A COMMENT BLOCK NAMING THE FORBIDDEN VALUE. Every module's deployment
    template explains at length why `DoNotSchedule` would hang a roll, so a scan
    that reads comments refuses a correct chart.
  * A COMMENT THAT LOOKS LIKE THE KEY. `# serviceAccountName: ...` must not
    satisfy the requirement that the pod spec set it.
  * `{{ . }}` UNDER A `with`, which is how all seven spell the grace period. Its
    value is legible only through the enclosing block.

LEDGER 897 ADDED A SECOND BLOCK OF PAIRS, one per false refusal the review found,
and every one of them was REPRODUCED against a scratch copy of `iam`'s real chart
before it was fixed. The shapes: a `with` guard over a MAPPING; the four distinct
causes that printed one wrong message; the `required "…"` and `| quote` wrappers the
estate writes 163 times and this gate refused; `{{- else }}`; the preStop-sleep
fail-open; and a Deployment at a filename other than `deployment.yaml`. Three more
turned up while reproducing those — `$.Values.x`, `{{ .relative }}` inside a `with`,
and a guard condition the gate could not read being DROPPED rather than refused.

TWO OF THOSE NINE ARE FAIL-OPENS, not false refusals, and they are the ones worth a
reader's attention: the grace floor silently fell from 35 to 30 when the preStop
sleep was not spelled `preStopSleepSeconds`, and a key under `{{- if and A B }}` was
judged as if it always rendered. A false refusal is loud. A fail-open is not.

The gate is run as a SUBPROCESS in every verdict test, because its subject is a
tree rather than a function — which is how pre-commit invokes it in a consumer.
"""

import subprocess
import sys
from pathlib import Path

import yaml

GATE = Path(__file__).resolve().parents[2] / "hooks" / "chart_baseline.py"

# THE TWO PUBLISHED HALVES (ledger 911, ADR-0685). `--part` has no default in the
# gate, so every run below names one; `run()` defaults to the deployment half because
# that is what all but a handful of these cases are about, and the policy cases pass
# `part=POLICY` explicitly rather than relying on a filter.
BASELINE = "chart-baseline"
POLICY = "chart-network-policy"


# ---------------------------------------------------------------- the fixtures

CHART_YAML = """\
apiVersion: v2
name: iam
version: 0.1.0
"""

# The grace period and the spread, spelled the way all seven module charts spell
# them: a `with` block binding `.`, an `if` guard on the spread, and the three
# spread scalars reaching `values.yaml` through `.Values.topologySpread.*`. The
# comment naming `DoNotSchedule` is one of the traps this corpus carries.
DEPLOYMENT = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ .Chart.Name }}
spec:
  replicas: {{ .Values.replicaCount }}
  template:
    spec:
      # A commented-out key must not satisfy anything:
      # serviceAccountName: someone-elses-account
      serviceAccountName: {{ .Chart.Name }}
      automountServiceAccountToken: false
      {{- with .Values.terminationGracePeriodSeconds }}
      # 35 = 5 + 25 + 5, and every term is somebody else's number.
      terminationGracePeriodSeconds: {{ . }}
      {{- end }}
      {{- if .Values.topologySpread.enabled }}
      # `DoNotSchedule` WOULD HANG EVERY ROLL, and that is the whole reason this
      # says otherwise. A scan that reads comments finds the forbidden value here.
      topologySpreadConstraints:
        - maxSkew: {{ .Values.topologySpread.maxSkew }}
          topologyKey: {{ .Values.topologySpread.topologyKey }}
          whenUnsatisfiable: {{ .Values.topologySpread.whenUnsatisfiable }}
          labelSelector:
            matchLabels:
              app: {{ .Chart.Name }}
      {{- end }}
      containers:
        - name: {{ .Chart.Name }}
          image: example
          lifecycle:
            {{- with .Values.preStopSleepSeconds }}
            preStop:
              sleep:
                seconds: {{ . }}
            {{- end }}
"""

SERVICE_ACCOUNT = """\
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ .Chart.Name }}
automountServiceAccountToken: false
"""

NETWORK_POLICY = """\
{{- if .Values.networkPolicy.enabled }}
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: {{ .Chart.Name }}
spec:
  podSelector:
    matchLabels:
      app: {{ .Chart.Name }}
  policyTypes: [Ingress]
{{- end }}
"""

VALUES = """\
replicaCount: 2

# The grace period, with its arithmetic in the template beside the field.
terminationGracePeriodSeconds: 35
preStopSleepSeconds: 5

topologySpread:
  enabled: true
  maxSkew: 1
  topologyKey: kubernetes.io/hostname
  whenUnsatisfiable: ScheduleAnyway

networkPolicy:
  # OFF by default, and correct: a module chart must stay installable on a bare
  # cluster, so switching this on is the reference deployment's business (D80).
  enabled: false
  clients: [gateway]
  scrapeFrom: {}
"""


def write_chart(root: Path, name: str = "chart", **replace) -> Path:
    """A conforming chart, with named files replaced or deleted (`None`)."""
    files = {
        "Chart.yaml": CHART_YAML,
        "values.yaml": VALUES,
        "templates/deployment.yaml": DEPLOYMENT,
        "templates/serviceaccount.yaml": SERVICE_ACCOUNT,
        "templates/networkpolicy.yaml": NETWORK_POLICY,
    }
    for key, value in replace.items():
        files[key.replace("__", "/").replace("_yaml", ".yaml")] = value
    chart = root / name
    for relative, text in files.items():
        if text is None:
            continue
        path = chart / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return chart


def run(root: Path, *arguments, part: str = BASELINE):
    return subprocess.run(
        [sys.executable, str(GATE), "--part", part, "--root", str(root), *arguments],
        capture_output=True,
        text=True,
    )


def findings_of(result) -> str:
    """Only the per-finding lines of a run.

    LEDGER 911 — THE SCOPE LINE QUOTES THE PHRASES THE FINDINGS USE, so a bare
    `"declares `kind: NetworkPolicy`" in result.stdout` now matches
    "examined whether a template declares `kind: NetworkPolicy`" and holds whatever the
    gate found. That made this file's own fail-open case vacuous: it passed against a
    deliberately naive split whose policy half returned "does not balance" and asserted
    nothing about the policy at all, caught only by re-running the mutation and reading
    the output. A legibility line is a new way for a message assertion to pass for the
    wrong reason, so message assertions read the findings and not the summary.

    A finding line is `<chart> [<field>] <message>`; the summary and scope lines start
    with the hook id and the `--report` table lines are indented.
    """
    return "\n".join(
        line
        for line in result.stdout.splitlines()
        if not line.startswith((BASELINE, POLICY)) and not line.startswith("  ")
    )


def swap(text: str, old: str, new: str) -> str:
    """Replace `old` once, refusing silently to replace nothing."""
    assert old in text, f"the fixture no longer contains {old!r}"
    return text.replace(old, new, 1)


# ----------------------------------------------------------- the green baseline


def test_a_conforming_chart_passes_and_reports_both_counts(tmp_path):
    write_chart(tmp_path)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "1 charts, 1 judged" in result.stdout
    assert "assertions evaluated" in result.stdout
    assert "0 findings" in result.stdout


def test_the_report_names_every_chart_and_its_fields(tmp_path):
    write_chart(tmp_path, name="one")
    write_chart(tmp_path, name="two", templates__serviceaccount_yaml=None)
    result = run(tmp_path, "--report")
    assert result.returncode == 1
    assert "one: PASS" in result.stdout
    assert "two: FAIL service-account" in result.stdout


def test_the_default_root_is_the_working_directory(tmp_path):
    write_chart(tmp_path)
    result = subprocess.run(
        [sys.executable, str(GATE), "--part", BASELINE],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout


def test_a_root_that_is_not_a_directory_is_refused(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("", encoding="utf-8")
    result = run(target)
    assert result.returncode == 1
    assert "is not a directory" in result.stdout


# ------------------------------------------------------------- the grace period


def test_the_floor_is_tight_at_thirty_five_with_a_five_second_sleep(tmp_path):
    write_chart(tmp_path, name="green")
    write_chart(
        tmp_path,
        name="red",
        values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 34"
        ),
    )
    result = run(tmp_path, "--report")
    assert result.returncode == 1
    assert "green: PASS" in result.stdout
    assert "red: FAIL grace-period" in result.stdout
    assert "below the floor of 35s" in result.stdout
    assert "5 preStop sleep" in result.stdout


def test_thirty_two_with_a_five_second_sleep_is_refused(tmp_path):
    """The case a flat `>= 30` passes: 32 - 5 leaves 27s for a 25s drain + 5s exit."""
    write_chart(
        tmp_path,
        values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 32"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "below the floor of 35s" in result.stdout


def test_thirty_passes_and_twenty_nine_fails_where_there_is_no_sleep(tmp_path):
    without_sleep = swap(DEPLOYMENT, "{{- with .Values.preStopSleepSeconds }}", "{{- with .Values.absent }}")
    without_sleep = swap(without_sleep, "seconds: {{ . }}", "seconds: 0")
    for grace, expected in ((30, 0), (29, 1)):
        root = tmp_path / f"tree{grace}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=without_sleep,
            values_yaml=swap(
                VALUES,
                "terminationGracePeriodSeconds: 35",
                f"terminationGracePeriodSeconds: {grace}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, result.stdout
        if expected:
            assert "below the floor of 30s" in result.stdout


def test_a_template_that_sets_no_grace_period_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT, "terminationGracePeriodSeconds: {{ . }}", "# nothing here"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `terminationGracePeriodSeconds`" in result.stdout


def test_a_values_file_that_switches_the_grace_period_off_is_refused(tmp_path):
    """Every template line present, and `{{- with }}` renders none of them."""
    write_chart(
        tmp_path,
        values_yaml=swap(VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 0"),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "renders `terminationGracePeriodSeconds` only when" in result.stdout


def test_a_grace_period_absent_from_values_is_refused(tmp_path):
    write_chart(
        tmp_path,
        values_yaml=swap(VALUES, "terminationGracePeriodSeconds: 35\n", ""),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "renders `terminationGracePeriodSeconds` only when" in result.stdout


def test_a_grace_period_that_is_not_a_number_is_refused(tmp_path):
    write_chart(
        tmp_path,
        values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: soon"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "not an integer number of seconds" in result.stdout


def test_a_sleep_that_is_not_a_number_is_refused(tmp_path):
    write_chart(
        tmp_path,
        values_yaml=swap(VALUES, "preStopSleepSeconds: 5", "preStopSleepSeconds: briefly"),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "the grace-period floor cannot be computed" in result.stdout


def test_a_literal_grace_period_in_the_template_is_judged_too(tmp_path):
    """A chart need not route the field through values; the rule is the same."""
    for grace, expected in ((35, 0), (34, 1)):
        literal = swap(
            DEPLOYMENT,
            "{{- with .Values.terminationGracePeriodSeconds }}",
            "{{- if true }}",
        )
        literal = swap(literal, "terminationGracePeriodSeconds: {{ . }}", f"terminationGracePeriodSeconds: {grace}")
        root = tmp_path / f"tree{grace}"
        root.mkdir()
        write_chart(root, templates__deployment_yaml=literal)
        result = run(root)
        assert result.returncode == expected, result.stdout


def test_an_expression_the_gate_cannot_model_is_refused_not_skipped(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT,
            "terminationGracePeriodSeconds: {{ . }}",
            'terminationGracePeriodSeconds: {{ include "grace" . }}',
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "an expression this gate does not model" in result.stdout


# ---------------------------------------------------------- the ServiceAccount


def test_a_chart_with_no_service_account_template_is_refused(tmp_path):
    write_chart(tmp_path, templates__serviceaccount_yaml=None)
    result = run(tmp_path)
    assert result.returncode == 1
    assert "declares `kind: ServiceAccount`" in result.stdout


def test_the_service_account_is_found_by_kind_not_by_filename(tmp_path):
    write_chart(
        tmp_path,
        templates__serviceaccount_yaml=None,
        templates__identity_yaml=SERVICE_ACCOUNT,
    )
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout


def test_a_pod_that_names_no_service_account_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT, "      serviceAccountName: {{ .Chart.Name }}\n", ""
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `serviceAccountName`" in result.stdout


def test_a_commented_out_key_does_not_satisfy_the_requirement(tmp_path):
    """The fixture carries `# serviceAccountName: someone-elses-account`."""
    stripped = swap(DEPLOYMENT, "      serviceAccountName: {{ .Chart.Name }}\n", "")
    assert "# serviceAccountName:" in stripped
    write_chart(tmp_path, templates__deployment_yaml=stripped)
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `serviceAccountName`" in result.stdout


def test_a_pod_that_mounts_an_api_token_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT,
            "automountServiceAccountToken: false",
            "automountServiceAccountToken: true",
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "not `false`" in result.stdout


def test_a_pod_that_sets_no_automount_key_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT, "      automountServiceAccountToken: false\n", ""
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `automountServiceAccountToken`" in result.stdout


def test_the_automount_key_is_judged_through_values_too(tmp_path):
    for setting, expected in (("false", 0), ("true", 1)):
        root = tmp_path / setting
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                "automountServiceAccountToken: false",
                "automountServiceAccountToken: {{ .Values.automount }}",
            ),
            values_yaml=VALUES + f"automount: {setting}\n",
        )
        result = run(root)
        assert result.returncode == expected, result.stdout


# Helm reads a bool only in its exact YAML 1.1 spellings (yaadgaar 614, HELM_TRUTH
# below): `oFF` is a string, `0` a float, `""` a string, `null` null. A gate that
# case-folds or accepts 0, "" or null as false passes a value the API server refuses
# by type, or one that drops the field and takes the default `true`.
AUTOMOUNT_FALSE_SPELLINGS = [
    "false", "False", "FALSE", "off", "Off", "OFF", "no", "No", "NO",
]
AUTOMOUNT_NOT_A_BOOLEAN_FALSE = [
    "oFF", "fAlse", "nO", "fALSE", "OfF", "n", "N", "0", "00", "0.0", '""', "''", "null",
    "Null", "~", '"false"', "'false'", "y", "tRUE", "true", "True", "on", "yes", "1",
]


def automount_root(tmp_path, name, spelling, through_values):
    root = tmp_path / name
    root.mkdir()
    if through_values:
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                "automountServiceAccountToken: false",
                "automountServiceAccountToken: {{ .Values.automount }}",
            ),
            values_yaml=VALUES + f"automount: {spelling}\n",
        )
    else:
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                "automountServiceAccountToken: false",
                f"automountServiceAccountToken: {spelling}",
            ),
        )
    return root


def test_automount_accepts_only_the_exact_yaml_false_spellings(tmp_path):
    for index, spelling in enumerate(AUTOMOUNT_FALSE_SPELLINGS):
        for through_values in (False, True):
            root = automount_root(tmp_path, f"{index}-{through_values}", spelling, through_values)
            result = run(root)
            assert result.returncode == 0, (spelling, through_values, result.stdout)


def test_automount_refuses_every_value_that_is_not_an_exact_yaml_false(tmp_path):
    """RED on the shipped gate: `oFF`, `0`, `""`, `null` and `~` passed `is False`."""
    for index, spelling in enumerate(AUTOMOUNT_NOT_A_BOOLEAN_FALSE):
        for through_values in (False, True):
            root = automount_root(tmp_path, f"{index}-{through_values}", spelling, through_values)
            result = run(root)
            assert result.returncode == 1, (spelling, through_values, result.stdout)
            assert "`automountServiceAccountToken`" in result.stdout, (spelling, result.stdout)


def test_as_boolean_reads_only_exact_yaml_spellings():
    gate = gate_module()
    for spelling in AUTOMOUNT_FALSE_SPELLINGS:
        assert gate.as_boolean(spelling) is False, spelling
    for spelling in ("true", "True", "TRUE", "on", "On", "ON", "yes", "Yes", "YES"):
        assert gate.as_boolean(spelling) is True, spelling
    for spelling in ("oFF", "fAlse", "tRUE", "0", "1", '""', "''", "null", "~", "", "nO", "oN", "n", "N", "y", "Y"):
        assert gate.as_boolean(spelling) is None, spelling
    assert gate.as_boolean(None) is None


def test_as_boolean_and_is_truthy_disagree_on_yaml_n_on_purpose():
    """yaadgaar 1469: the two bool readers answer `n` and `N` differently, by ruling.

    `as_boolean` refuses them (None), fail-closed under ADR-1898, so a refusing
    caller never accepts a spelling Helm may read as a string. `is_truthy` reads
    them as false. Unifying the sets is a behaviour change: edit this test in
    the same reviewed PR, never as a side effect."""
    gate = gate_module()
    for spelling in ("n", "N"):
        assert gate.as_boolean(spelling) is None, spelling
        assert gate.is_truthy(spelling) is False, spelling
        assert spelling in gate.YAML_FALSE_WORDS, spelling
        assert spelling not in gate.YAML_BOOLEAN_FALSE, spelling
    for spelling in ("y", "Y"):
        assert gate.as_boolean(spelling) is None, spelling
        assert spelling not in gate.YAML_BOOLEAN_TRUE, spelling
    assert gate.YAML_BOOLEAN_FALSE < gate.YAML_FALSE_WORDS
    assert gate.YAML_FALSE_WORDS - gate.YAML_BOOLEAN_FALSE == {"n", "N"}


def test_each_bool_set_comment_names_the_other_set():
    """yaadgaar 1469: a reader of one set is told the other exists and why they differ."""
    lines = GATE.read_text().splitlines()

    def comment_above(name):
        start = next(i for i, line in enumerate(lines) if line.startswith(f"{name} = "))
        block = []
        for line in reversed(lines[:start]):
            if not line.startswith("#"):
                break
            block.append(line)
        return " ".join(reversed(block))

    for name, other in (("YAML_BOOLEAN_TRUE", "YAML_FALSE_WORDS"), ("YAML_FALSE_WORDS", "YAML_BOOLEAN_FALSE")):
        text = comment_above(name)
        assert other in text, (name, text)
        assert "ADR-1898" in text, (name, text)
        assert "`n`" in text, (name, text)


# --------------------------------------------------------- the topology spread


def test_a_chart_with_no_spread_constraint_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT, "      topologySpreadConstraints:\n", ""
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `topologySpreadConstraints`" in result.stdout


def test_the_spread_being_switched_off_in_values_is_refused(tmp_path):
    write_chart(
        tmp_path, values_yaml=swap(VALUES, "  enabled: true", "  enabled: false")
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "renders `topologySpreadConstraints` only when" in result.stdout
    assert "no D80 argument for being off" in result.stdout


def test_do_not_schedule_is_the_finding(tmp_path):
    write_chart(
        tmp_path,
        values_yaml=swap(
            VALUES, "whenUnsatisfiable: ScheduleAnyway", "whenUnsatisfiable: DoNotSchedule"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "not `ScheduleAnyway`" in result.stdout
    assert "neither proceeds nor fails" in result.stdout


def test_prose_naming_the_forbidden_value_does_not_redden_a_correct_chart(tmp_path):
    """The fixture's comment says `DoNotSchedule` twice. The chart is correct."""
    assert "DoNotSchedule" in DEPLOYMENT
    write_chart(tmp_path)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout


def test_a_spread_with_no_strength_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT,
            "          whenUnsatisfiable: {{ .Values.topologySpread.whenUnsatisfiable }}\n",
            "",
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `whenUnsatisfiable`" in result.stdout


def test_the_skew_on_a_sequence_item_is_read_rather_than_skipped(tmp_path):
    """The gate's first revision reported this missing on all seven real charts."""
    assert "        - maxSkew:" in DEPLOYMENT
    write_chart(tmp_path, name="green")
    write_chart(
        tmp_path,
        name="red",
        values_yaml=swap(VALUES, "  maxSkew: 1", "  maxSkew: 0"),
    )
    result = run(tmp_path, "--report")
    assert result.returncode == 1
    assert "green: PASS" in result.stdout
    assert "red: FAIL topology-spread" in result.stdout
    assert "not a positive integer" in result.stdout


def test_a_spread_with_no_skew_key_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT,
            "        - maxSkew: {{ .Values.topologySpread.maxSkew }}\n",
            "        - labelSelector: {}\n",
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `maxSkew`" in result.stdout


def test_an_empty_topology_key_is_refused(tmp_path):
    write_chart(
        tmp_path,
        values_yaml=swap(VALUES, "  topologyKey: kubernetes.io/hostname", '  topologyKey: ""'),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "resolves to an empty value" in result.stdout


# ------------------------------- the NetworkPolicy, now `chart-network-policy`
#
# These three cases are RETARGETED rather than rewritten (ledger 911). The assertion
# they exercise did not change — it moved to the half ADR-0685 split it into — so they
# keep asserting the same red and the same green through `part=POLICY`. Deleting them
# because the other half no longer carries the check is how a split loses coverage.


def test_a_chart_with_no_network_policy_template_is_refused(tmp_path):
    write_chart(tmp_path, templates__networkpolicy_yaml=None)
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 1
    assert "declares `kind: NetworkPolicy`" in findings_of(result)


def test_a_policy_defaulting_to_disabled_passes(tmp_path):
    """D80: the template must exist; whether it is ON is the deployment's business."""
    assert "enabled: false" in VALUES
    write_chart(tmp_path)
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 0, result.stdout


def test_the_policy_is_found_by_kind_not_by_filename(tmp_path):
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml=None,
        templates__ingress_rules_yaml=NETWORK_POLICY,
    )
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 0, result.stdout


# --------------------------------------------- the kind: line, three ways wrong
#
# LEDGER 911: THE THREE POLICY CASES HERE RUN ON `part=POLICY`, and the two asserting
# exit 0 are why that matters. The deployment half no longer reads the policy's `kind:`
# line at all, so `kind: NetworkPolicy  # one ingress policy` and
# `kind: "NetworkPolicy"` would have gone green there for a reason that has nothing to
# do with the regex the case exists to pin — a passing test asserting nothing. The
# `kind: Deployment` case below stays on the deployment half: subjecthood is that
# half's question. This is the coverage a split loses quietly if the tests are moved by
# exit code rather than by subject.


def test_a_trailing_comment_on_the_kind_line_does_not_hide_it(tmp_path):
    """`kind: NetworkPolicy  # one ingress policy` used to be a false refusal."""
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml=swap(
            NETWORK_POLICY,
            "kind: NetworkPolicy\n",
            "kind: NetworkPolicy  # one ingress policy\n",
        ),
    )
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 0, result.stdout


def test_a_quoted_kind_value_does_not_hide_it(tmp_path):
    """`kind: "NetworkPolicy"` used to be a false refusal too."""
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml=swap(
            NETWORK_POLICY, "kind: NetworkPolicy\n", 'kind: "NetworkPolicy"\n'
        ),
    )
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 0, result.stdout


def test_a_trailing_comment_on_kind_deployment_does_not_hide_the_chart(tmp_path):
    """`kind: Deployment  # the workload` used to report `renders no Deployment`

    with NO finding — the chart went unjudged and, beside another good chart,
    the tree still exited 0. That silent half is closed below by the third
    floor; this pins that the regex itself recognises the kind.
    """
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(
            DEPLOYMENT, "kind: Deployment\n", "kind: Deployment  # the workload\n"
        ),
    )
    result = run(tmp_path, "--report")
    assert result.returncode == 0, result.stdout
    assert "chart: PASS" in result.stdout


def test_a_commented_out_kind_line_does_not_satisfy_the_requirement(tmp_path):
    """`# kind: NetworkPolicy` must not count as the template declaring it."""
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml=swap(
            NETWORK_POLICY, "kind: NetworkPolicy\n", "# kind: NetworkPolicy\n"
        ),
    )
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 1
    assert "declares `kind: NetworkPolicy`" in findings_of(result)


# ---------------------------- the three floors, EVALUATED IN EACH HALF
#
# LEDGER 911. Splitting a gate multiplies the ways it can go blind rather than moving
# them: whichever half is weaker can report success having examined nothing, which is
# ledger 715's class reintroduced on one side. So every one of the three floors is
# exercised in BOTH halves, by looping over the two parts rather than by trusting the
# shared code path — a floor read from `part.minimum_*` can be wired to the wrong
# part's number, and only running both catches that.


def test_a_tree_with_no_chart_is_refused_rather_than_passed(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    for part in (BASELINE, POLICY):
        result = run(tmp_path, part=part)
        assert result.returncode == 1, (part, result.stdout)
        assert "below the floor" in result.stdout, part
        assert "nothing for this gate to judge" in result.stdout, part
        assert result.stdout.startswith(f"{part}:"), part


def test_a_chart_that_renders_no_deployment_is_unjudged_and_trips_the_second_floor(
    tmp_path,
):
    """Charts found, none judged — what a broken `kind: Deployment` scan looks like."""
    write_chart(
        tmp_path,
        templates__deployment_yaml=None,
        templates__serviceaccount_yaml=SERVICE_ACCOUNT,
    )
    for part in (BASELINE, POLICY):
        result = run(tmp_path, "--report", part=part)
        assert result.returncode == 1, (part, result.stdout)
        assert "not judged — renders no Deployment" in result.stdout, part
        assert "assertions evaluated, below the floor" in result.stdout, part


def test_a_vendored_subchart_is_not_this_repository_s_chart(tmp_path):
    write_chart(tmp_path, name="chart")
    write_chart(
        tmp_path / "chart" / "charts",
        name="dependency",
        templates__networkpolicy_yaml=None,
    )
    result = run(tmp_path, "--report")
    assert result.returncode == 0, result.stdout
    assert "dependency" not in result.stdout
    assert "1 charts, 1 judged" in result.stdout


def test_one_chart_unjudged_beside_a_good_one_trips_the_third_floor(tmp_path):
    """Ledger 715's class: the good chart's assertions keep the total above the
    second floor, so only a check on `judged` vs. `charts` catches this — the sum
    of assertions alone cannot, since one broken/different chart hides beside a
    passing one instead of the whole tree going to zero at once.
    """
    write_chart(tmp_path, name="good")
    other = tmp_path / "unexamined"
    (other / "templates").mkdir(parents=True)
    (other / "Chart.yaml").write_text(CHART_YAML, encoding="utf-8")
    (other / "templates" / "job.yaml").write_text(
        "apiVersion: batch/v1\nkind: Job\nmetadata:\n  name: helper\n",
        encoding="utf-8",
    )
    for part in (BASELINE, POLICY):
        result = run(tmp_path, "--report", part=part)
        assert result.returncode == 1, (part, result.stdout)
        assert "good: PASS" in result.stdout, part
        assert "unexamined: not judged" in result.stdout, part
        assert "2 charts found, 1 judged" in result.stdout, part
        assert "never examined: unexamined" in result.stdout, part


# ---------------------------------------------------- parse failures are red


def test_an_unbalanced_template_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(DEPLOYMENT, "      {{- end }}\n", "", ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "do not balance" in result.stdout


def test_a_multi_document_values_file_is_refused(tmp_path):
    write_chart(tmp_path, values_yaml=VALUES + "---\nsecond: document\n")
    result = run(tmp_path)
    assert result.returncode == 1
    assert "more than one YAML document" in result.stdout


# LEDGER 897 ITEM 6, AND A DELIBERATE CONTRACT CHANGE. The test that stood here
# asserted that a Deployment spelled outside `templates/deployment.yaml` is REFUSED,
# which is what the shipped gate did. It is replaced rather than deleted, because the
# shape it covered is now covered by two tests instead of one, and both halves of the
# pair are asserted.
#
# WHY THE CONTRACT MOVED. `template.first()` read `templates/deployment.yaml` while
# `declared_kinds` scanned all of `templates/`, so a chart with its workload at
# another filename was judged against whatever sat at that path. Measured on a
# scratch copy of `iam`'s real chart with the workload moved to `workload.yaml` and a
# ConfigMap left at `deployment.yaml`: FIVE findings, of which FOUR were false — the
# real template sets every field they named. Selecting the file BY its
# `kind: Deployment` declaration is the property the ServiceAccount and NetworkPolicy
# checks already have, and it makes the gate STRICTER: the Deployment is judged
# wherever it is, rather than unjudged whenever it moves. The ambiguous shape — more
# than one declaring template — is the one that is now refused, with one accurate
# message instead of four false ones.


def test_a_deployment_spelled_outside_the_expected_path_is_judged_there(tmp_path):
    """The pod spec is found by its `kind:`, not by its filename."""
    for grace, expected in ((35, 0), (29, 1)):
        root = tmp_path / f"tree{grace}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=(
                "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: cm\ndata:\n  a: b\n"
            ),
            templates__workload_yaml=DEPLOYMENT,
            values_yaml=swap(
                VALUES,
                "terminationGracePeriodSeconds: 35",
                f"terminationGracePeriodSeconds: {grace}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, result.stdout
        if expected:
            # The finding names the file that actually holds the pod spec.
            assert "templates/workload.yaml" in result.stdout
            assert "below the floor of 35s" in result.stdout


def test_two_templates_declaring_a_deployment_are_refused(tmp_path):
    """One pod spec per chart. Two, and there is no rule for choosing."""
    write_chart(tmp_path, templates__canary_yaml=DEPLOYMENT)
    result = run(tmp_path)
    assert result.returncode == 1
    assert "2 templates declare `kind: Deployment`" in result.stdout
    assert "canary.yaml, deployment.yaml" in result.stdout


# yaadgaar 1257. `declared_kinds` read an INDENTED `kind: Deployment` as a declaration,
# so an autoscaling/v2 HPA whose block-style `scaleTargetRef:` names the Deployment it
# scales read as a second Deployment, and the gate refused with "2 templates declare".
# Every module chart ships an HPA (ADR-0483). Only a TOP-LEVEL `kind:` is the object's
# kind. The pair below keeps the refusal for two real Deployments.

HPA = """\
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: chart
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: chart
  minReplicas: 1
  maxReplicas: 3
"""


def test_an_hpa_scale_target_naming_a_deployment_is_not_a_second_deployment(tmp_path):
    write_chart(tmp_path, templates__hpa_yaml=HPA)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "templates declare `kind: Deployment`" not in result.stdout
    assert "1 charts, 1 judged" in result.stdout


def test_an_hpa_beside_two_real_deployments_still_counts_two(tmp_path):
    write_chart(
        tmp_path, templates__hpa_yaml=HPA, templates__canary_yaml=DEPLOYMENT
    )
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "2 templates declare `kind: Deployment`" in result.stdout
    assert "canary.yaml, deployment.yaml" in result.stdout
    assert "hpa.yaml" not in result.stdout


# An INDENTED `kind: Deployment` in a file with NO column-0 `kind:` at all (a body
# rendered through `nindent`, an indented `{{- if }}` block) cannot be attributed to an
# object. It must be REFUSED, never dropped to "renders no Deployment": a silent skip
# would lose the coverage the loose match gave before yaadgaar 1257.

INDENTED_ONLY = """\
{{- if .Values.enabled }}
  apiVersion: apps/v1
  kind: Deployment
  metadata:
    name: chart
{{- end }}
"""


def test_a_template_whose_only_deployment_kind_is_indented_is_refused(tmp_path):
    write_chart(tmp_path, templates__deployment_yaml=INDENTED_ONLY)
    for part in (BASELINE, POLICY):
        result = run(tmp_path, part=part)
        assert result.returncode == 1, result.stdout
        assert "renders no Deployment" not in result.stdout
        assert "at an indent this gate cannot attribute" in result.stdout
        assert "deployment.yaml" in result.stdout


def test_an_indented_deployment_kind_beside_a_top_level_kind_is_not_refused(tmp_path):
    """The HPA shape: the indented line sits under another object's column-0 kind."""
    write_chart(tmp_path, templates__hpa_yaml=HPA)
    assert "cannot attribute" not in run(tmp_path).stdout


# The attribution rule is per YAML DOCUMENT (`---` at column 0), not per file: a file
# whose first document has a column-0 `kind:` must not excuse an indented
# `kind: Deployment` in a later document that has none.

HPA_THEN_INDENTED_DEPLOYMENT = HPA + "---\n" + INDENTED_ONLY

TWO_DOCUMENTS_EACH_WITH_A_KIND = (
    "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: cm\n---\n" + HPA
)


def test_a_later_document_with_only_an_indented_deployment_kind_is_refused(tmp_path):
    write_chart(tmp_path, templates__hpa_yaml=HPA_THEN_INDENTED_DEPLOYMENT)
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "at an indent this gate cannot attribute" in result.stdout
    assert "hpa.yaml" in result.stdout


def test_two_documents_each_with_a_kind_are_not_refused_for_a_nested_deployment(
    tmp_path,
):
    write_chart(tmp_path, templates__hpa_yaml=TWO_DOCUMENTS_EACH_WITH_A_KIND)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "cannot attribute" not in result.stdout


# ------------------------------------------- ledger 897: the false refusals
#
# EVERY CASE BELOW IS A PAIR ON THE SAME TREE — the legitimate shape PASSES and a
# genuinely broken variant of that same shape still REFUSES. A fix that only makes
# things pass has removed a check rather than corrected one, and the gate's first
# revision is this file's own evidence for why that matters: it reported "sets no
# `maxSkew`" against all seven correct charts.
#
# THE SIX SHAPES THE LEDGER NAMED, plus three found while reproducing them, each
# measured against a scratch copy of `iam`'s real chart on 2026-09-14 before being
# fixed here.

# The mapping-guard shape, spelled the way Helm actually renders it: inside
# `{{- with .Values.topologySpread }}` the dot is REBOUND to the mapping, so
# `.Values` is unreachable from that scope and `{{ .maxSkew }}` is the only legal
# spelling of the inner references. A fixture keeping `{{ .Values.topologySpread.* }}`
# inside the `with` would not render under Helm at all.
WITH_MAPPING = (
    DEPLOYMENT.replace(
        "{{- if .Values.topologySpread.enabled }}", "{{- with .Values.topologySpread }}"
    )
    .replace("{{ .Values.topologySpread.maxSkew }}", "{{ .maxSkew }}")
    .replace("{{ .Values.topologySpread.topologyKey }}", "{{ .topologyKey }}")
    .replace(
        "{{ .Values.topologySpread.whenUnsatisfiable }}", "{{ .whenUnsatisfiable }}"
    )
)


def test_a_with_guard_over_a_mapping_is_seen_rather_than_read_as_off(tmp_path):
    """ITEM 1. `scan_values` recorded only SCALARS, so a mapping parent had no entry,
    `values.raw()` answered None and `is_truthy(None)` was False. The commonest Helm
    guard idiom therefore reported that `values.yaml` "leaves it off" about a key it
    plainly sets with four sub-keys.
    """
    write_chart(tmp_path, templates__deployment_yaml=WITH_MAPPING)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "0 findings" in result.stdout


def test_the_same_mapping_guard_still_refuses_a_hard_spread(tmp_path):
    """The red half: the guard is seen, and the value behind it is still judged."""
    write_chart(
        tmp_path,
        templates__deployment_yaml=WITH_MAPPING,
        values_yaml=swap(
            VALUES, "whenUnsatisfiable: ScheduleAnyway", "whenUnsatisfiable: DoNotSchedule"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "not `ScheduleAnyway`" in result.stdout


def test_a_mapping_guard_whose_mapping_is_absent_is_still_refused(tmp_path):
    """And the message says ABSENT rather than the unmodelled-construct wording."""
    write_chart(
        tmp_path,
        templates__deployment_yaml=WITH_MAPPING,
        values_yaml=VALUES.replace(
            """topologySpread:
  enabled: true
  maxSkew: 1
  topologyKey: kubernetes.io/hostname
  whenUnsatisfiable: ScheduleAnyway
""",
            "",
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "sets no `topologySpread` at all" in result.stdout


# ITEM 2. FIVE CAUSES PRINTED ONE MESSAGE, and it was accurate for one of them. The
# mechanism: `Values.raw()` collapses the NOT_MODELLED sentinel to the same None that
# absence returns, so the sentinel added for exactly this never reached a message.
# Measured before the fix — the anchor, the alias, the sequence, the UNQUOTED template
# expression and the deleted key all printed "values.yaml leaves it off".
#
# THE QUOTED template expression is NOT in this list, and the ledger's count of five
# is one too many on that point: `terminationGracePeriodSeconds: "{{ .Values.grace }}"`
# is a plain scalar to the scanner, resolves, and was already refused accurately with
# "which is not an integer number of seconds". It has its own case below.
GRACE_GUARD_CAUSES = [
    ("terminationGracePeriodSeconds: &grace 35", "a construct this gate does not model"),
    ("terminationGracePeriodSeconds: *grace", "a construct this gate does not model"),
    ("terminationGracePeriodSeconds:\n  - 35", "a construct this gate does not model"),
    (
        "terminationGracePeriodSeconds: {{ .Values.grace }}",
        "a construct this gate does not model",
    ),
    ("", "sets no `terminationGracePeriodSeconds` at all"),
    ("terminationGracePeriodSeconds: 0", "a value Go reads as false"),
    ("terminationGracePeriodSeconds: false", "a value Go reads as false"),
    # YAML 1.1 zero spellings (yaadgaar 611): Helm reads each as float64 0.
    ("terminationGracePeriodSeconds: 0_0", "a value Go reads as false"),
    ("terminationGracePeriodSeconds: 0x0", "a value Go reads as false"),
]


def test_each_guard_cause_prints_its_own_message_and_all_of_them_are_red(tmp_path):
    """ITEM 2. A gate must distinguish "the path is absent" from "the path is not a
    scalar I model". Every case here is still exit 1 — the exit code was never the
    defect — and each now says which of the four states it found.
    """
    for index, (replacement, expected) in enumerate(GRACE_GUARD_CAUSES):
        root = tmp_path / f"cause{index}"
        root.mkdir()
        # `*grace` needs an anchor to alias, and it must sit on another key.
        values = VALUES
        if replacement == "terminationGracePeriodSeconds: *grace":
            values = swap(values, "replicaCount: 2", "graceSource: &grace 35\nreplicaCount: 2")
        if replacement == "":
            values = swap(values, "terminationGracePeriodSeconds: 35\n", "")
        else:
            values = swap(values, "terminationGracePeriodSeconds: 35", replacement)
        write_chart(root, values_yaml=values)
        result = run(root)
        assert result.returncode == 1, result.stdout
        assert expected in result.stdout, (replacement, result.stdout)
        if "does not model" in expected:
            # The gate must not claim the key is unset when it cannot read it.
            assert "NOT a claim that" in result.stdout


def test_a_quoted_template_expression_in_values_was_already_accurate(tmp_path):
    """The fifth cause the ledger grouped with the other four. It is a plain scalar to
    the scanner, so it resolved and was refused with the true reason all along.
    """
    write_chart(
        tmp_path,
        values_yaml=swap(
            VALUES,
            "terminationGracePeriodSeconds: 35",
            'terminationGracePeriodSeconds: "{{ .Values.grace }}"',
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "not an integer number of seconds" in result.stdout


def test_the_cannot_be_resolved_branch_is_reachable_behind_a_truthy_guard(tmp_path):
    """`judge_grace`'s dedicated resolution branch was UNREACHABLE for every real
    chart: the key sits under a guard that failed first and returned. With a mapping
    guard that is truthy and an inner key that is a sequence, it is reached.
    """
    write_chart(
        tmp_path,
        templates__deployment_yaml=WITH_MAPPING,
        values_yaml=swap(VALUES, "  maxSkew: 1", "  maxSkew:\n    - 1"),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "`maxSkew` cannot be resolved" in result.stdout
    assert "a construct this gate does not model" in result.stdout


# ITEM 3, AND THE SCOPE LINE. Counted on `origin/main` of the seven module
# repositories on 2026-09-14, per `chart/templates/deployment.yaml`: `required "…"`
# 50 uses (iam 12, gateway 12, task 7, project 7, the three -db charts 4 each) and
# `| quote` 113. Both are endorsed idiom and both yielded "an expression this gate
# does not model". `| default` has ZERO uses and iam's own chart carries two comments
# arguing against it by name, so it is deliberately NOT modelled — and an unmodelled
# wrapper is REFUSED, which is red rather than green.
GRACE_WRAPPERS = [
    '{{ required "grace must be set; see the chart\'s values.yaml" .Values.terminationGracePeriodSeconds }}',
    "{{ . | quote }}",
    '{{ required "grace must be set" . | quote }}',
    "{{ $.Values.terminationGracePeriodSeconds }}",
    '{{ required "iamDb.tls.caSecret holds the bundle; see .Values.iamDb; must be set" .Values.terminationGracePeriodSeconds }}',
]


def test_the_endorsed_wrappers_resolve_and_the_bound_still_holds(tmp_path):
    """ITEM 3, plus shape 7 (`$.Values.x`, which reaches the root context from inside
    a `with` and is the only spelling available there). Each wrapper is asserted in
    BOTH directions on the same tree: 35 passes, 29 is refused by the floor.
    """
    for index, wrapper in enumerate(GRACE_WRAPPERS):
        for grace, expected in ((35, 0), (29, 1)):
            root = tmp_path / f"wrap{index}-{grace}"
            root.mkdir()
            write_chart(
                root,
                templates__deployment_yaml=swap(
                    DEPLOYMENT,
                    "terminationGracePeriodSeconds: {{ . }}",
                    f"terminationGracePeriodSeconds: {wrapper}",
                ),
                values_yaml=swap(
                    VALUES,
                    "terminationGracePeriodSeconds: 35",
                    f"terminationGracePeriodSeconds: {grace}",
                ),
            )
            result = run(root)
            assert result.returncode == expected, (wrapper, grace, result.stdout)
            if expected:
                assert "below the floor of 35s" in result.stdout


def test_a_relative_reference_inside_a_with_resolves(tmp_path):
    """SHAPE 8, found while reproducing item 1 and required by it. Inside
    `{{- with .Values.topologySpread }}`, `{{ .maxSkew }}` IS
    `.Values.topologySpread.maxSkew` — and it is the ONLY spelling Helm renders there.
    Refusing it made item 1's legitimate shape unprovable as well as unusable.
    """
    write_chart(
        tmp_path,
        templates__deployment_yaml=WITH_MAPPING,
        values_yaml=swap(VALUES, "  maxSkew: 1", "  maxSkew: 0"),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "`maxSkew` resolves to `0`" in result.stdout


def test_a_wrapper_this_gate_does_not_model_is_still_refused(tmp_path):
    """The scope line, asserted rather than left implicit. `| default` is not modelled
    because the estate does not write it, and the refusal direction is the safe one.
    """
    for wrapper in (
        "{{ .Values.terminationGracePeriodSeconds | default 30 }}",
        '{{ include "grace" . }}',
        "{{ add .Values.terminationGracePeriodSeconds 5 }}",
    ):
        root = tmp_path / wrapper[3:9].strip().replace(".", "")
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                "terminationGracePeriodSeconds: {{ . }}",
                f"terminationGracePeriodSeconds: {wrapper}",
            ),
        )
        result = run(root)
        assert result.returncode == 1, (wrapper, result.stdout)
        assert "an expression this gate does not model" in result.stdout


# ITEM 4. `{{- else }}` was neither a `BLOCK_OPENER` nor `end`, so it was ignored
# entirely — one push, one pop, balance holds, and `template.balanced` could not see
# the problem. The if-condition's guard therefore propagated into the else arm, and
# `template.first()` judged the branch that does NOT render. All seven module charts
# already carry an inline `{{ else }}` on their image line, so the construct is live.
def grace_if_else(if_branch, else_branch):
    """The grace period behind an `{{- if }}`/`{{- else }}` pair, guard off."""
    text = swap(
        DEPLOYMENT,
        "      terminationGracePeriodSeconds: {{ . }}\n      {{- end }}\n",
        f"      terminationGracePeriodSeconds: {if_branch}\n"
        f"      {{{{- else }}}}\n"
        f"      terminationGracePeriodSeconds: {else_branch}\n"
        f"      {{{{- end }}}}\n",
    )
    return swap(
        text,
        "{{- with .Values.terminationGracePeriodSeconds }}",
        "{{- if .Values.topologySpread.absent }}",
    )


def test_the_else_branch_is_judged_rather_than_read_as_rendering_nothing(tmp_path):
    """ITEM 4. The arm that renders is the arm that is judged."""
    for else_branch, expected in ((35, 0), (29, 1)):
        root = tmp_path / f"else{else_branch}"
        root.mkdir()
        write_chart(root, templates__deployment_yaml=grace_if_else(99, else_branch))
        result = run(root)
        assert result.returncode == expected, result.stdout
        if expected:
            assert "below the floor of 35s" in result.stdout
        else:
            # The unreachable if-branch must not be reported either way.
            assert "0 findings" in result.stdout


def test_an_unbalanced_else_is_still_caught(tmp_path):
    """`else` must be neither a push nor a pop: an if/else/end is one opener and one
    `end`. Pushing a frame here would unbalance every chart in the estate.
    """
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(grace_if_else(99, 35), "      {{- end }}\n", ""),
    )
    result = run(tmp_path)
    assert result.returncode == 1
    assert "do not balance" in result.stdout


def test_an_else_if_branch_is_refused_rather_than_guessed(tmp_path):
    """`{{- else if X }}` renders when the first condition is false AND X is true.
    That is a conjunction, not a path, so the gate refuses instead of modelling it.
    """
    text = swap(
        DEPLOYMENT,
        "      terminationGracePeriodSeconds: {{ . }}\n      {{- end }}\n",
        "      terminationGracePeriodSeconds: 99\n"
        "      {{- else if .Values.replicaCount }}\n"
        "      terminationGracePeriodSeconds: 35\n"
        "      {{- end }}\n",
    )
    text = swap(
        text,
        "{{- with .Values.terminationGracePeriodSeconds }}",
        "{{- if .Values.topologySpread.absent }}",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    result = run(tmp_path)
    assert result.returncode == 1
    assert "condition this gate does not model" in result.stdout


# ITEM 5, THE ONE FAIL-OPEN, and the most important case in this file. The floor's
# sleep term was added only when the literal dotted path `preStopSleepSeconds`
# appeared in `template.references` AND in `values.yaml`. A term DISCOVERED BY NAME
# silently became 0 whenever the name was anything else. Measured against `iam`'s real
# chart with the sleep inlined as a literal 5 and the grace period cut to 32: 25
# assertions, 0 findings, EXIT 0 — a pod given 27s for a 25s drain plus a 5s exit.
def hardcoded_sleep(seconds):
    """`iam`'s preStop handler with the sleep inlined and the values key deleted."""
    text = swap(DEPLOYMENT, "            {{- with .Values.preStopSleepSeconds }}\n", "")
    return swap(
        text,
        "                seconds: {{ . }}\n            {{- end }}\n",
        f"                seconds: {seconds}\n",
    )


def test_a_hardcoded_prestop_sleep_is_priced_into_the_floor(tmp_path):
    """ITEM 5. A derived bound whose terms are discovered BY NAME must refuse when it
    cannot find a term it expects, never quietly compute a weaker bound. The sleep is
    read from the handler's own structure instead, so its name no longer matters.
    """
    for sleep, grace, expected, floor in (
        (5, 32, 1, 35),  # the measured fail-open: 25 assertions, 0 findings, exit 0
        (5, 34, 1, 35),
        (5, 35, 0, 35),
        (10, 35, 1, 40),
        (10, 40, 0, 40),
    ):
        root = tmp_path / f"sleep{sleep}-grace{grace}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=hardcoded_sleep(sleep),
            values_yaml=swap(
                swap(VALUES, "preStopSleepSeconds: 5\n", ""),
                "terminationGracePeriodSeconds: 35",
                f"terminationGracePeriodSeconds: {grace}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, (sleep, grace, result.stdout)
        if expected:
            assert f"below the floor of {floor}s" in result.stdout
            assert f"+ {sleep} preStop sleep" in result.stdout


def test_a_differently_named_sleep_value_is_priced_into_the_floor(tmp_path):
    """The other half of the same fail-open: the right structure, the wrong name."""
    text = swap(DEPLOYMENT, "            {{- with .Values.preStopSleepSeconds }}\n", "")
    text = swap(
        text,
        "                seconds: {{ . }}\n            {{- end }}\n",
        "                seconds: {{ .Values.drainSleep }}\n",
    )
    for grace, expected in ((38, 0), (35, 1)):
        root = tmp_path / f"named{grace}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=text,
            values_yaml=swap(
                swap(VALUES, "preStopSleepSeconds: 5", "drainSleep: 8"),
                "terminationGracePeriodSeconds: 35",
                f"terminationGracePeriodSeconds: {grace}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, result.stdout
        if expected:
            assert "below the floor of 38s" in result.stdout


def test_a_prestop_handler_this_gate_cannot_price_is_refused(tmp_path):
    """An `exec` handler's duration is not knowable from the chart, so the floor is
    UNKNOWABLE rather than smaller. Assuming 0 is the fail-open above.
    """
    text = swap(DEPLOYMENT, "            {{- with .Values.preStopSleepSeconds }}\n", "")
    text = swap(
        text,
        "              sleep:\n                seconds: {{ . }}\n            {{- end }}\n",
        "              exec:\n                command: [sh, -c, sleep 5]\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    result = run(tmp_path)
    assert result.returncode == 1
    assert "no `sleep: seconds:` under it" in result.stdout
    assert "cannot be computed" in result.stdout


# SHAPE 9, found while fixing item 4 and the same defect in its fail-open direction.
# `guards` was built as `tuple(path for _, path in stack if path)`, so a frame whose
# condition did not match `VALUES_REFERENCE` contributed NOTHING and the key inside it
# was judged as though it always rendered. `{{- if and A B }}` (6 uses across the
# seven charts) and `{{- if $var }}` (8) both take that branch. None sits over a
# baseline key today, which is the only reason nothing was red.
def test_a_guard_condition_this_gate_cannot_model_is_refused_not_ignored(tmp_path):
    for condition in (
        "{{- if and .Values.topologySpread.enabled .Values.replicaCount }}",
        "{{- if $spread }}",
        "{{- if eq .Values.topologySpread.enabled true }}",
        "{{- range .Values.topologySpread.zones }}",
    ):
        root = tmp_path / condition[8:14].strip().replace("$", "").replace(".", "")
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT, "{{- if .Values.topologySpread.enabled }}", condition
            ),
        )
        result = run(root)
        assert result.returncode == 1, (condition, result.stdout)
        assert "condition this gate does not model" in result.stdout
        assert "REFUSED rather than ignored" in result.stdout


def test_a_negated_guard_is_modelled_in_both_directions(tmp_path):
    """`{{- if not X }}` renders when X is falsey, and `not` of an absent key renders
    too. Modelled rather than refused, because the seven charts write it seven times.
    """
    for condition, expected in (
        ("{{- if not .Values.autoscaling.absent }}", 0),
        ("{{- if not .Values.topologySpread.enabled }}", 1),
        ("{{- if true }}", 0),
        ("{{- if false }}", 1),
    ):
        root = tmp_path / str(abs(hash(condition)))
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT, "{{- if .Values.topologySpread.enabled }}", condition
            ),
        )
        result = run(root)
        assert result.returncode == expected, (condition, result.stdout)


# --------------------------- ledger 897: the SAME rule for every field
#
# THE ASYMMETRY THIS BLOCK EXISTS AGAINST, found by review after the first six fixes
# landed. The guard work had been wired into `terminationGracePeriodSeconds` and the
# `topologySpreadConstraints` presence check — the two shapes the ledger named — and
# the other five lookups still used `template.first()` and evaluated NO guard. Both
# ledger 897 defects survived there, one in each direction, and each was measured on
# a scratch copy of `iam`'s real chart:
#
#   * an `{{- if }}`/`{{- else }}` pair over `automountServiceAccountToken` reported
#     "resolves to `true`, not `false`" about a chart that renders `false`;
#   * `automountServiceAccountToken`, `serviceAccountName` and `whenUnsatisfiable`
#     behind a guard that is OFF each passed with EXIT 0 while rendering nothing.
#
# The third is the worst of the three: a `whenUnsatisfiable` that renders nothing
# takes the API default `DoNotSchedule`, which is precisely the hung rollout this
# gate exists to prevent, reported green.
#
# A fix applied field-by-field is how five of seven fields came to differ from the
# two that were fixed, so the test is written over the WHOLE field set rather than
# over the fields that were wrong. `Template.first()` is deleted, and `renders()` is
# the only way to reach an occurrence, so a new field cannot skip the guard check
# without going out of its way.
GUARDABLE_FIELDS = [
    ("serviceAccountName", "      serviceAccountName: {{ .Chart.Name }}"),
    ("automountServiceAccountToken", "      automountServiceAccountToken: false"),
    ("terminationGracePeriodSeconds", "      terminationGracePeriodSeconds: {{ . }}"),
    ("topologySpreadConstraints", "      topologySpreadConstraints:"),
    ("maxSkew", "        - maxSkew: {{ .Values.topologySpread.maxSkew }}"),
    ("topologyKey", "          topologyKey: {{ .Values.topologySpread.topologyKey }}"),
    (
        "whenUnsatisfiable",
        "          whenUnsatisfiable: {{ .Values.topologySpread.whenUnsatisfiable }}",
    ),
]


def test_every_baseline_field_is_refused_when_its_guard_renders_nothing(tmp_path):
    """The fail-open half, over all seven fields rather than the two that were fixed."""
    for field, line in GUARDABLE_FIELDS:
        indent = " " * (len(line) - len(line.lstrip(" ")))
        root = tmp_path / f"off-{field}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                line,
                f"{indent}{{{{- if .Values.topologySpread.absent }}}}\n"
                f"{line}\n"
                f"{indent}{{{{- end }}}}",
            ),
        )
        result = run(root)
        assert result.returncode == 1, (field, result.stdout)
        assert f"renders `{field}` only when" in result.stdout, (field, result.stdout)
        assert "sets no `topologySpread.absent` at all" in result.stdout


def test_every_baseline_field_still_passes_behind_a_guard_that_is_on(tmp_path):
    """The other half of the pair: the guard check must not refuse a rendering field."""
    for field, line in GUARDABLE_FIELDS:
        indent = " " * (len(line) - len(line.lstrip(" ")))
        root = tmp_path / f"on-{field}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                line,
                f"{indent}{{{{- if .Values.topologySpread.enabled }}}}\n"
                f"{line}\n"
                f"{indent}{{{{- end }}}}",
            ),
        )
        result = run(root)
        assert result.returncode == 0, (field, result.stdout)


def test_an_else_branch_is_judged_for_the_service_account_too(tmp_path):
    """ITEM 4 over a field it was not originally wired into. The shipped gate read the
    if-branch and reported `true`, not `false`, about a chart that renders `false`.
    """
    for if_branch, else_branch, expected in (
        ("true", "false", 0),
        ("false", "true", 1),
    ):
        root = tmp_path / f"sa-else-{if_branch}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=swap(
                DEPLOYMENT,
                "      automountServiceAccountToken: false",
                "      {{- if .Values.topologySpread.absent }}\n"
                f"      automountServiceAccountToken: {if_branch}\n"
                "      {{- else }}\n"
                f"      automountServiceAccountToken: {else_branch}\n"
                "      {{- end }}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, (if_branch, result.stdout)
        if expected:
            assert "not `false`" in result.stdout


# ------------------------------- ledger 911: the split, and what each half says
#
# ADR-0685 split this gate along the boundary of where its subjects live. Three of the
# four baseline fields are properties of the chart's own pod spec; the fourth asks for a
# `kind: NetworkPolicy` template, and `yadgarhq/gateway`'s policy legitimately lives in
# `yadgarhq/deploy` instead. One correct assertion was costing that repository the other
# three, because ADR-0584 forbids adopting a gate in a repository it hard-fails.
#
# NO EXEMPTION IS TESTED HERE BECAUSE THERE IS NONE. ADR-0685 rejects keying one on
# `kind: HTTPRoute` by name: it discriminates `gateway` from the other six today, but it
# encodes "ships an HTTPRoute" while the reason is "is edge-facing", so the next
# edge-facing module would inherit the exemption with nothing red. The split needs no
# exemption, and that is what these cases pin.


def test_a_part_must_be_named(tmp_path):
    """No default, so no invocation can mean one half without saying so."""
    write_chart(tmp_path)
    result = subprocess.run(
        [sys.executable, str(GATE), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, result.stderr
    assert "--part" in result.stderr


def test_the_gateway_shape_passes_the_baseline_half_and_fails_the_policy_half(tmp_path):
    """THE CASE THE SPLIT EXISTS FOR, as a pair on one tree.

    A chart with the three deployment fields correct and no policy template — the shape
    `yadgarhq/gateway` ships — is now judged by both halves and refused by exactly one.
    Before the split the single gate refused the whole chart, so `gateway` forfeited
    three correct assertions to one it cannot satisfy in-tree.
    """
    write_chart(tmp_path, templates__networkpolicy_yaml=None)
    passing = run(tmp_path, part=BASELINE)
    assert passing.returncode == 0, passing.stdout
    assert findings_of(passing) == "", passing.stdout
    refused = run(tmp_path, part=POLICY)
    assert refused.returncode == 1, refused.stdout
    assert "declares `kind: NetworkPolicy`" in findings_of(refused)


def test_the_two_halves_sum_to_the_assertions_the_one_gate_evaluated(tmp_path):
    """No assertion vanished in the split (ADR-0645's direction).

    The pre-split gate evaluated 30 per conforming chart. The halves evaluate 29 and 1,
    over the SAME chart set, so the sum is the invariant that says the fourth check
    moved rather than being dropped. Read off the output rather than hardcoded on one
    side: the sum is the claim, not either number.
    """
    write_chart(tmp_path)
    counts = {}
    for part in (BASELINE, POLICY):
        result = run(tmp_path, part=part)
        assert result.returncode == 0, (part, result.stdout)
        assert "1 charts, 1 judged" in result.stdout, part
        counts[part] = int(
            result.stdout.split(" assertions evaluated")[0].rsplit(" ", 1)[1]
        )
    assert counts[POLICY] == 1, counts
    assert counts[BASELINE] + counts[POLICY] == 30, counts


def test_each_half_names_what_it_did_not_examine_on_a_pass(tmp_path):
    """ADR-0685: partial coverage is legible in the SUCCESS line.

    A green line that did not say so would silently change meaning at this commit —
    `chart-baseline` meant four fields before the split and three after it.
    """
    write_chart(tmp_path)
    for part, examined, declined in (
        (BASELINE, "grace period", "`kind: NetworkPolicy`"),
        (POLICY, "`kind: NetworkPolicy`", "the grace period"),
    ):
        result = run(tmp_path, part=part)
        assert result.returncode == 0, (part, result.stdout)
        assert f"{part}: examined " in result.stdout, part
        head, _, tail = result.stdout.partition("It did NOT examine")
        assert examined in head, (part, result.stdout)
        assert declined in tail, (part, result.stdout)
        # It must not imply the other half ran: this process cannot see the consumer's
        # `.pre-commit-config.yaml`, and ADR-0577 makes adoption per repository.
        assert "cannot say whether this repository references it" in tail, part
        assert "covers part of a chart's baseline" in tail, part


def test_each_half_names_what_it_did_not_examine_on_a_refusal_too(tmp_path):
    """The scope line is not a green-path decoration: a red verdict is equally partial."""
    write_chart(tmp_path, templates__networkpolicy_yaml=None, values_yaml=swap(
        VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 29"
    ))
    for part in (BASELINE, POLICY):
        result = run(tmp_path, part=part)
        assert result.returncode == 1, (part, result.stdout)
        assert f"{part}: examined " in result.stdout, part
        assert "It did NOT examine" in result.stdout, part


def test_the_policy_half_reads_no_pod_spec_and_no_values_file(tmp_path):
    """THE FAIL-OPEN THIS SPLIT WOULD OTHERWISE HAVE SHIPPED.

    The pre-split `judge_chart` asserts `template.balanced` and RETURNS on failure, so a
    chart whose Go template does not balance never reaches the policy check. Had the
    policy half reused that path it would have reported `judged=True` having asserted
    NOTHING about the policy — a chart with no `kind: NetworkPolicy` passing because a
    DIFFERENT file is malformed. Both halves are run on the same tree: the deployment
    half refuses the unbalanced template, and the policy half still refuses the missing
    policy.
    """
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml=None,
        templates__deployment_yaml=swap(DEPLOYMENT, "      {{- end }}\n", "", ),
    )
    unbalanced = run(tmp_path, part=BASELINE)
    assert unbalanced.returncode == 1, unbalanced.stdout
    assert "do not balance" in unbalanced.stdout
    policy = run(tmp_path, part=POLICY)
    assert policy.returncode == 1, policy.stdout
    # The policy assertion is the ONLY finding: no structure finding stood in for it.
    assert findings_of(policy).count("\n") == 0, policy.stdout
    assert "declares `kind: NetworkPolicy`" in findings_of(policy), policy.stdout
    assert "balance" not in findings_of(policy), policy.stdout


def test_two_deployments_refuse_the_baseline_half_and_pass_the_policy_half(tmp_path):
    """A DELIBERATE BEHAVIOUR DELTA, named so a reviewer does not have to find it.

    Two `kind: Deployment` templates leave the deployment half with no rule for choosing
    a pod spec, so it refuses. A policy template is not a pod spec, so the policy half
    judges the chart and passes. No module chart has this shape, which is why the
    seven-tree sweep cannot show it.
    """
    write_chart(tmp_path, templates__second_yaml=DEPLOYMENT)
    refused = run(tmp_path, part=BASELINE)
    assert refused.returncode == 1, refused.stdout
    assert "templates declare `kind: Deployment`" in refused.stdout
    judged = run(tmp_path, part=POLICY)
    assert judged.returncode == 0, judged.stdout
    assert "1 charts, 1 judged, 1 assertions" in judged.stdout


# ---------------- ledger 911: the residual the ledger 897 car filed, both ways
#
# `prestop_sleep` discovered its `seconds` term by UNQUALIFIED KEY NAME across the whole
# deployment template. `SleepAction` is equally valid under `postStart`, and a
# `postStart` sleep runs at STARTUP rather than during the drain, so pricing it into the
# grace-period floor is a false refusal — the exact class ledger 897 closed. The filing
# believed a positional model was needed; it needed one `indent` field on
# `KeyOccurrence`, one line-ordered tuple on `Template`, and `block_of`.


def with_post_start(seconds):
    """The conforming chart's lifecycle block, with a `postStart` sleep added."""
    return swap(
        DEPLOYMENT,
        "          lifecycle:\n",
        "          lifecycle:\n"
        "            postStart:\n"
        "              sleep:\n"
        f"                seconds: {seconds}\n",
    )


def test_a_post_start_sleep_is_not_priced_into_the_grace_floor(tmp_path):
    """The false refusal, and the paired red that shows the floor still binds.

    Measured on `yadgarhq/iam`'s real chart at `origin/main` before the fix: a
    `postStart: sleep: seconds: 20` beside its own 5s `preStop` reported
    "`terminationGracePeriodSeconds: 35` is below the floor of 50s (25 DRAIN_BUDGET + 5
    exit margin + 20 preStop sleep)" — a number no `preStop` in that chart sets.
    """
    for post_start, grace, expected, floor in (
        (20, 35, 0, None),  # the false refusal: 35 covers the 5s preStop, not the 20
        (20, 29, 1, 35),  # the floor still binds on the preStop sleep alone
        (1, 29, 1, 35),  # and does not move when the postStart sleep shrinks
    ):
        root = tmp_path / f"post{post_start}-grace{grace}"
        root.mkdir()
        write_chart(
            root,
            templates__deployment_yaml=with_post_start(post_start),
            values_yaml=swap(
                VALUES,
                "terminationGracePeriodSeconds: 35",
                f"terminationGracePeriodSeconds: {grace}",
            ),
        )
        result = run(root)
        assert result.returncode == expected, (post_start, grace, result.stdout)
        if expected:
            assert f"below the floor of {floor}s" in result.stdout, result.stdout
            assert "+ 5 preStop sleep" in result.stdout, result.stdout


def test_a_post_start_sleep_does_not_satisfy_the_prestop_exec_refusal(tmp_path):
    """THE SAME LOOKUP'S FAIL-OPEN HALF, which the filing did not record.

    A `preStop` this gate cannot price — an `exec` handler — must be REFUSED, because
    assuming zero is the fail-open ADR-0601's bound exists to close. The unqualified
    lookup let a `postStart` sleep satisfy that check and be priced as the drain sleep
    instead. Measured on `iam`'s real chart with `preStop: exec:`, a 7s `postStart` sleep
    and the grace period at 40, the shipped v1.21.1 gate reports "OK — 1 charts, 1
    judged, 30 assertions evaluated, 0 findings", exit 0.
    """
    text = swap(with_post_start(7), "            {{- with .Values.preStopSleepSeconds }}\n", "")
    text = swap(
        text,
        "              sleep:\n                seconds: {{ . }}\n            {{- end }}\n",
        "              exec:\n                command: [sh, -c, sleep 5]\n",
    )
    write_chart(
        tmp_path,
        templates__deployment_yaml=text,
        values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 40"
        ),
    )
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "no `sleep: seconds:` under it" in result.stdout


def test_a_sleep_outside_any_prestop_block_is_not_a_prestop_sleep(tmp_path):
    """`block_of` is indentation-scoped, so a `seconds:` elsewhere in the pod spec is
    not the handler's.

    A `postStart` handler is the shape the estate could actually grow; this is the
    general property under it. The stray key sits at CONTAINER level rather than under
    any handler, and the pre-ledger-911 lookup took it: `max(5, 99)` gives a floor of
    129 and refuses a chart shipping the estate's own 35.
    """
    text = swap(
        DEPLOYMENT,
        "          image: example\n",
        "          image: example\n          seconds: 99\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "1 charts, 1 judged" in result.stdout


# -------------------- the equivalence test, which is why this file exists ----


def scanned(text: str) -> dict:
    """Every dotted path the hand scan resolves, as PyYAML would have loaded it."""
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    values = chart_baseline.scan_values(text)
    assert values.modelled, values.reason
    return {
        path: yaml.safe_load(raw)
        for path, raw in values.scalars.items()
        if raw is not chart_baseline.NOT_MODELLED
    }


def leaves(node, prefix: str = "") -> dict:
    """Every scalar leaf PyYAML finds, by dotted path. Sequences are not descended."""
    if isinstance(node, dict):
        found = {}
        for key, value in node.items():
            found.update(leaves(value, f"{prefix}.{key}" if prefix else str(key)))
        return found
    if isinstance(node, list):
        return {}
    return {prefix: node}


# Every shape the real files carry, plus the ones that would let a hand scan
# disagree quietly: an inline comment, a `#` inside a quoted scalar, a key name
# repeated at two depths, a blank line inside a block, a flow mapping, a
# sequence, and a comment at column zero in the middle of a nested block.
CORPUS = """\
replicaCount: 2
terminationGracePeriodSeconds: 35 # 5 + 25 + 5
preStopSleepSeconds: 5
image:
  repository: ghcr.io/yadgarhq/iam
  tag: ""
  pullPolicy: IfNotPresent
  enabled: true

topologySpread:
  enabled: true
  maxSkew: 1
# A comment at column zero inside a nested block.
  topologyKey: kubernetes.io/hostname
  whenUnsatisfiable: ScheduleAnyway

networkPolicy:
  enabled: false
  clients:
    - gateway
    - task
  scrapeFrom: {}
  note: "a # inside a quoted scalar is not a comment"

resources:
  limits:
    cpu: 500m
    memory: 256Mi
  requests:
    cpu: 100m
    memory: 128Mi

nested:
  deeper:
    enabled: false
    maxSkew: 3
"""


def test_the_hand_scan_agrees_with_pyyaml_on_every_scalar_leaf():
    """A disagreement means the stdlib scan is not a safe stand-in for a parser."""
    assert scanned(CORPUS) == leaves(yaml.safe_load(CORPUS))


def structure(text: str):
    """The mapping and null paths the hand scan records, for the guard differential."""
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    values = chart_baseline.scan_values(text)
    assert values.modelled, values.reason
    return set(values.mappings), set(values.nulls)


def branches(node, prefix: str = ""):
    """Every path PyYAML resolves to a NON-EMPTY mapping, and every one it calls None."""
    mappings, nulls = set(), set()
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, dict) and value:
                mappings.add(path)
            if value is None:
                nulls.add(path)
            deeper = branches(value, path)
            mappings |= deeper[0]
            nulls |= deeper[1]
    return mappings, nulls


def test_the_mapping_model_agrees_with_pyyaml_too():
    """LEDGER 897 ITEM 1 ADDED MODELLED STATE, so it gets the same evidence the scalar
    scan has. `Values.mappings` decides whether `{{- with .Values.X }}` renders, which
    is a verdict on the chart — a hand scan that guesses it wrong turns a green chart
    red, which is the failure this whole file is organised against.

    THE TRAP THIS CAUGHT, on the real files rather than on this corpus: a block
    sequence is written `clients:` and then `- gateway`, so `clients` is opened exactly
    like a mapping and never gains a child entry. Classifying it by "opened but not a
    parent" called it YAML null in `iam` and `project-db`, where it is a one-item list.
    Paths the scalar scan already recorded are excluded from both sets for that reason.
    """
    mappings, nulls = structure(CORPUS)
    assert (mappings, nulls) == branches(yaml.safe_load(CORPUS))


def test_a_non_empty_mapping_is_truthy_and_an_absent_one_is_not():
    """The four guard states, asserted directly rather than only through a verdict."""
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    values = chart_baseline.scan_values(CORPUS)
    assert values.truth("topologySpread") == chart_baseline.GUARD_ON
    assert values.truth("nested.deeper") == chart_baseline.GUARD_ON
    assert values.truth("networkPolicy.enabled") == chart_baseline.GUARD_OFF
    assert values.truth("networkPolicy.absent") == chart_baseline.GUARD_ABSENT
    # A sequence and a flow mapping are undecided, NOT off. This is the distinction
    # `raw()` collapsed and the whole of item 2 turns on.
    assert values.truth("networkPolicy.clients") == chart_baseline.GUARD_UNMODELLED
    assert values.truth("networkPolicy.scrapeFrom") == chart_baseline.GUARD_UNMODELLED


def test_the_scan_refuses_to_answer_rather_than_answering_wrongly():
    """A sequence and a flow mapping are marked unresolvable, never guessed."""
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    values = chart_baseline.scan_values(CORPUS)
    assert values.raw("networkPolicy.clients") is None
    assert values.raw("networkPolicy.scrapeFrom") is None
    assert values.raw("networkPolicy.enabled") == "false"
    assert values.raw("nested.deeper.maxSkew") == "3"
    assert values.raw("topologySpread.topologyKey") == "kubernetes.io/hostname"


# ---------------------------------------------------------- `| int64` (yaadgaar 550)
#
# HELM'S `| int64` IS `cast.ToInt64`, and it hides bad values rather than refusing
# them. MEASURED 2026-11-04 on helm v4.3.0 and v3.18.4 (identical), a values file
# rendered through `{{ $v | int64 }}`:
#
#     35 -> 35      35.7 -> 35      -35.7 -> -35    "35" -> 35     "35.0" -> 35
#     "35.5" -> 0   "035" -> 29     035 -> 29       "0x23" -> 35   "+35" -> 35
#     "3_5" -> 35   " 35" -> 0      "abc" -> 0      true -> 1      null -> 0
#     1e6 -> 1000000                9300000000000000000 -> -9223372036854775808
#     9007199254740993 -> 9007199254740992
#     '"35"' -> 0   "'35'" -> 0   0x23 -> 35   +35 -> 35   0o43 -> 35   1:30 -> 0
#     (.inf: helm refuses the whole values file)
#
# So the cast is modelled ONLY over a value that is already a plain whole number the
# cast keeps exactly; every other spelling is refused BEFORE the cast, the same
# whole-number check `{{ . }}` gets. That is stricter than Helm on purpose: a
# number the chart never wrote is not one this gate may judge.

CAST_KNOBS = [
    # (label, template old, template new, values old, good value, floor-breaking value, refusal)
    (
        "grace",
        "terminationGracePeriodSeconds: {{ . }}",
        "terminationGracePeriodSeconds: {{ . | int64 }}",
        "terminationGracePeriodSeconds: 35",
        "terminationGracePeriodSeconds: 35",
        "terminationGracePeriodSeconds: 29",
        "below the floor of 35s",
    ),
    (
        "preStop sleep",
        "                seconds: {{ . }}",
        "                seconds: {{ . | int64 }}",
        "preStopSleepSeconds: 5",
        "preStopSleepSeconds: 5",
        "preStopSleepSeconds: 10",
        "below the floor of 40s",
    ),
    (
        "maxSkew",
        "maxSkew: {{ .Values.topologySpread.maxSkew }}",
        "maxSkew: {{ .Values.topologySpread.maxSkew | int64 }}",
        "  maxSkew: 1",
        "  maxSkew: 1",
        "  maxSkew: -1",
        "`maxSkew` resolves to `-1`",
    ),
]


def cast_chart(root: Path, knob, value_line: str, template_new: str | None = None) -> None:
    _, template_old, cast_template, values_old, _, _, _ = knob
    write_chart(
        root,
        templates__deployment_yaml=swap(DEPLOYMENT, template_old, template_new or cast_template),
        values_yaml=swap(VALUES, values_old, value_line),
    )


def test_each_cast_knob_resolves_and_its_bound_still_holds(tmp_path):
    """GREEN AND RED on one tree per knob: the cast value passes, a value under the
    bound is still refused by the bound and not by "does not model"."""
    for knob in CAST_KNOBS:
        label, _, _, _, good, bad, refusal = knob
        for value_line, expected in ((good, 0), (bad, 1)):
            root = tmp_path / f"{label}-{expected}".replace(" ", "-")
            root.mkdir()
            cast_chart(root, knob, value_line)
            result = run(root)
            assert result.returncode == expected, (label, value_line, result.stdout)
            assert "does not model" not in result.stdout, (label, result.stdout)
            if expected:
                assert refusal in findings_of(result), (label, result.stdout)


CAST_WRAPPERS = [
    "{{ . | int64 }}",
    "{{ . | int64 | quote }}",
    '{{ required "grace must be set" . | int64 }}',
    '{{ required "grace must be set; see .Values.x" . | int64 | quote }}',
    "{{ $.Values.terminationGracePeriodSeconds | int64 }}",
    "{{.|int64}}",
]


def test_every_cast_spelling_the_estate_writes_resolves(tmp_path):
    """`| int64` alone, under `| quote`, behind `required "…"`, and rooted."""
    for index, wrapper in enumerate(CAST_WRAPPERS):
        for grace, expected in ((35, 0), (29, 1)):
            root = tmp_path / f"cast{index}-{grace}"
            root.mkdir()
            cast_chart(
                root,
                CAST_KNOBS[0],
                f"terminationGracePeriodSeconds: {grace}",
                template_new=f"terminationGracePeriodSeconds: {wrapper}",
            )
            result = run(root)
            assert result.returncode == expected, (wrapper, grace, result.stdout)
            if expected:
                assert "below the floor of 35s" in findings_of(result)


def test_a_quoted_whole_number_is_cast_rather_than_falsely_refused(tmp_path):
    """Helm casts the string "35" to 35 (measured above), so refusing it would be a
    false refusal; the quotes are stripped once before the whole-number check."""
    for index, value in enumerate(('"35"', "'35'")):
        for grace, expected in ((value, 0), (value.replace("35", "29"), 1)):
            root = tmp_path / f"quoted{index}-{expected}"
            root.mkdir()
            cast_chart(root, CAST_KNOBS[0], f"terminationGracePeriodSeconds: {grace}")
            result = run(root)
            assert result.returncode == expected, (grace, result.stdout)
            if expected:
                assert "below the floor of 35s" in findings_of(result)


# Each a value Helm's cast turns into a number the chart never wrote (measured above).
NOT_A_WHOLE_NUMBER = [
    "35.7", "-35.7", "35.0", '"35.5"', '"35.0"', '"035"', "035", '"0x23"', '"+35"',
    '"3_5"', '" 35"', '"abc"', "true", "1e6", "9300000000000000000", "9007199254740993",
    # A quoted scalar holding the OTHER quote character: Helm renders the string
    # `"35"` (quotes included) through `| int64` as 0, so one strip, matched pair only.
    "'\"35\"'", "\"'35'\"",
    # YAML 1.1 forms unquoted: hex, a sign, 1.2 octal, sexagesimal, infinity. (`~`,
    # null, is NOT here: a null preStop sleep renders no handler, so the floor is 30
    # and grace 35 passes, under `{{ . }}` and the cast alike; WEAKENING_CORPUS
    # carries it.)
    "0x23", "+35", "0o43", "1:30", ".inf",
]


def test_the_whole_number_check_runs_before_the_cast(tmp_path):
    """RED, one per form: every value the cast would bend is refused, by name."""
    for knob in CAST_KNOBS:
        label, _, _, values_old, _, _, _ = knob
        key = values_old.split(":")[0]
        for index, value in enumerate(NOT_A_WHOLE_NUMBER):
            root = tmp_path / f"{label}-{index}".replace(" ", "-")
            root.mkdir()
            cast_chart(root, knob, f"{key}: {value}")
            result = run(root)
            assert result.returncode == 1, (label, value, result.stdout)
            assert "not a whole number `| int64` keeps exactly" in findings_of(result), (label, value, result.stdout)


def test_int_and_other_cast_spellings_are_still_refused(tmp_path):
    """`| int` is not `| int64`; a cast after `| quote` casts the quotes (0); a call
    form and a double cast are not written by the estate. All stay unmodelled."""
    for index, wrapper in enumerate((
        "{{ . | int }}",
        "{{ . | quote | int64 }}",
        "{{ int64 . }}",
        "{{ . | int64 | int64 }}",
        "{{ . | toString | int64 }}",
    )):
        root = tmp_path / f"refused{index}"
        root.mkdir()
        cast_chart(root, CAST_KNOBS[0], "terminationGracePeriodSeconds: 35",
                   template_new=f"terminationGracePeriodSeconds: {wrapper}")
        result = run(root)
        assert result.returncode == 1, (wrapper, result.stdout)
        assert "an expression this gate does not model" in result.stdout, (wrapper, result.stdout)


# THE CORPUS FOR "NOTHING IS WEAKENED": every value the plain `{{ . }}` spelling is
# judged on, good and bad, plus every form above.
WEAKENING_CORPUS = NOT_A_WHOLE_NUMBER + [
    "35", "29", "40", "0", "-5", "5", "1", "2", "10", "-1", '"35"', "'35'", "1000000",
    "9007199254740992", '""', "null", "~", "{{ .Values.x }}", "[35]", "{a: 1}", "&a 35",
]


def test_nothing_the_plain_spelling_refuses_is_accepted_through_the_cast(tmp_path):
    """PROOF OF NO WEAKENING: for every knob and every value in the corpus, if the
    gate refuses the plain spelling the shipped charts write, it refuses the cast."""
    accepted = []
    for knob in CAST_KNOBS:
        label, template_old, cast_template, values_old, _, _, _ = knob
        key = values_old.split(":")[0]
        for index, value in enumerate(WEAKENING_CORPUS):
            verdicts = []
            for spelling in (template_old.split(": ", 1)[1], cast_template.split(": ", 1)[1]):
                root = tmp_path / f"{label}-{index}-{len(verdicts)}".replace(" ", "-")
                root.mkdir()
                cast_chart(root, knob, f"{key}: {value}",
                           template_new=template_old.split(": ", 1)[0] + ": " + spelling)
                verdicts.append(run(root))
            plain, cast = verdicts
            if value in EXPONENT_FORM:
                # THE ONE DELIBERATE ASYMMETRY (yaadgaar 602): the plain spelling
                # renders these as `1e+06`, the cast renders the integer. So the
                # plain spelling is refused BY NAME, and the cast is not weaker for
                # accepting what it renders whole.
                assert plain.returncode == 1, (label, value, plain.stdout)
                assert "exponent form" in findings_of(plain), (label, value, plain.stdout)
            else:
                assert not (plain.returncode != 0 and cast.returncode == 0), (label, value)
            if cast.returncode == 0:
                accepted.append((label, value))
    # Non-vacuous: the cast does accept the whole numbers the bounds allow.
    assert ("grace", "35") in accepted and ("maxSkew", "1") in accepted and ("preStop sleep", "5") in accepted
    # And the asymmetry is real: the cast renders these whole, and accepts them.
    assert ("grace", "1000000") in accepted and ("maxSkew", "9007199254740992") in accepted


# ------------------------------------------------- a leading zero (yaadgaar 602)
#
# YAML 1.1 READS AN UNQUOTED LEADING ZERO AS OCTAL, and Helm reads values files and
# its own rendered manifests as YAML 1.1. MEASURED 2026-11-04 on helm v4.3.0 and
# v3.18.4 (identical), a values file rendered through the plain `{{ . }}`:
#
#     035 -> 29     -035 -> -29    +035 -> 29     0035 -> 29     010 -> 8
#     00 -> 0       08 -> 8        09 -> 9        0o43 -> 35     "035" -> `035`
#
# and the TEXT `035` — what a quoted "035" or a literal in the template renders — is
# read back by Helm's YAML reader (`fromYaml`) as 29. The gate read every one of
# them as decimal, so `terminationGracePeriodSeconds: 035` passed the 35s floor and
# rendered 29. The decimal reading is now taken only where it is the value Helm
# renders: a whole number with no leading zero, the rule `WHOLE_NUMBER` gives the
# cast. `08`, `09` and `00` render the number they look like, and are refused all
# the same: fail-closed, and the rule a reader can state in one line.

LEADING_ZERO = ["035", '"035"', "'035'", "-035", "+035", "0035", "010", "08", "09", "01"]

# (label, values key, a value that passes, the knob's template spelling)
PLAIN_KNOBS = [
    ("grace", "terminationGracePeriodSeconds", "35"),
    ("preStop sleep", "preStopSleepSeconds", "5"),
    ("maxSkew", "  maxSkew", "1"),
]


def test_a_leading_zero_is_refused_on_every_integer_knob(tmp_path):
    """RED on the shipped gate: `035` on the grace knob passed and rendered 29.

    Every knob the gate reads as an integer, every leading-zero spelling, each
    refused BY NAME — not by a floor that happens to sit above the octal reading.
    """
    for label, key, good in PLAIN_KNOBS:
        for index, value in enumerate([good] + LEADING_ZERO):
            root = tmp_path / f"{label}-{index}".replace(" ", "-")
            root.mkdir()
            line = f"{key}: {value}"
            write_chart(root, values_yaml=swap(VALUES, f"{key}: {good}", line))
            result = run(root)
            if value == good:
                assert result.returncode == 0, (label, value, result.stdout)
                continue
            assert result.returncode == 1, (label, value, result.stdout)
            assert "leading zero" in findings_of(result), (label, value, result.stdout)


def test_a_leading_zero_literal_in_the_template_is_refused_too(tmp_path):
    """The literal path: the template text `035` is what Helm's YAML reader reads as
    29, so the rule is the same whether the number comes from values or not."""
    for grace, expected in (("35", 0), ("035", 1), ("00", 1), ("0", 1)):
        literal = swap(
            DEPLOYMENT,
            "{{- with .Values.terminationGracePeriodSeconds }}",
            "{{- if true }}",
        )
        literal = swap(
            literal,
            "terminationGracePeriodSeconds: {{ . }}",
            f"terminationGracePeriodSeconds: {grace}",
        )
        root = tmp_path / f"literal-{grace}"
        root.mkdir()
        write_chart(root, templates__deployment_yaml=literal)
        result = run(root)
        assert result.returncode == expected, (grace, result.stdout)
        if grace.startswith("0") and len(grace) > 1:
            assert "leading zero" in findings_of(result), (grace, result.stdout)


def test_a_zero_with_a_leading_zero_still_switches_a_guard_off(tmp_path):
    """NOT WEAKENED, NOT STRENGTHENED: a guard's truth is zero-or-not, and `00` is
    zero in YAML 1.1 octal as in decimal. `{{- with .Values.preStopSleepSeconds }}`
    over `00` renders no handler (Helm: 0, falsy), so the floor is 30 and 30 passes;
    over the grace period it renders no field, which stays refused."""
    root = tmp_path / "sleep"
    root.mkdir()
    write_chart(
        root,
        values_yaml=swap(
            swap(VALUES, "preStopSleepSeconds: 5", "preStopSleepSeconds: 00"),
            "terminationGracePeriodSeconds: 35",
            "terminationGracePeriodSeconds: 30",
        ),
    )
    result = run(root)
    assert result.returncode == 0, result.stdout

    root = tmp_path / "grace"
    root.mkdir()
    write_chart(
        root,
        values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 00"
        ),
    )
    result = run(root)
    assert result.returncode == 1, result.stdout
    assert "renders `terminationGracePeriodSeconds` only when" in result.stdout


def test_as_integer_takes_the_decimal_reading_only_where_helm_renders_it():
    """The unit view of the rule: no leading zero, a sign allowed, quotes stripped."""
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    for raw, expected in (
        ("35", 35), ("0", 0), ("-0", 0), ("+35", 35), ("-5", -5), ('"35"', 35),
        ("1000000", 1000000),
        ("035", None), ('"035"', None), ("00", None), ("08", None), ("-035", None),
        ("+035", None), ("0o43", None), ("35.0", None), ("soon", None), (None, None),
    ):
        assert chart_baseline.as_integer(raw) == expected, raw


# ------------------------------------------- a million or more (yaadgaar 602)
#
# A VALUES-FILE NUMBER REACHES THE TEMPLATE AS float64, and the plain `{{ . }}`
# prints a float64 of a million or more in exponent form. MEASURED 2026-11-04,
# helm v4.3.0 and v3.18.4 identical: 999999 -> `999999`, 1000000 -> `1e+06`,
# -1000000 -> `-1e+06`, 1234567 -> `1.234567e+06`; a quoted "1000000" (a string)
# -> `1000000`; through `| int64` -> 1000000. The gate read the decimal and judged
# a number the chart does not render as written. Whether an API server takes
# `1e+06` for an int64 field is not measured here (it needs a cluster), so the
# plain spelling is refused BY NAME and `| int64` is the spelling that renders it.

EXPONENT_FORM = ["1000000", "9007199254740992"]


def test_a_number_the_plain_spelling_renders_in_exponent_form_is_refused(tmp_path):
    """RED on the shipped gate: grace 1000000 passed and rendered `1e+06`."""
    for label, key, good in PLAIN_KNOBS:
        for index, (value, expected) in enumerate((
            ("999999", None), ("1000000", 1), ("-1000000", 1), ("1234567", 1),
            ("9007199254740992", 1),
        )):
            root = tmp_path / f"{label}-{index}".replace(" ", "-")
            root.mkdir()
            write_chart(root, values_yaml=swap(VALUES, f"{key}: {good}", f"{key}: {value}"))
            result = run(root)
            if expected is None:
                assert "exponent form" not in result.stdout, (label, value, result.stdout)
                continue
            assert result.returncode == 1, (label, value, result.stdout)
            assert "exponent form" in findings_of(result), (label, value, result.stdout)


def test_the_spellings_that_render_a_million_whole_still_pass(tmp_path):
    """NOT A FALSE REFUSAL: a quoted string, a template literal and the cast each
    render `1000000` as written, so each passes the grace floor."""
    cases = {
        "quoted": dict(values_yaml=swap(
            VALUES, "terminationGracePeriodSeconds: 35", 'terminationGracePeriodSeconds: "1000000"')),
        "literal": dict(templates__deployment_yaml=swap(
            swap(DEPLOYMENT, "{{- with .Values.terminationGracePeriodSeconds }}", "{{- if true }}"),
            "terminationGracePeriodSeconds: {{ . }}", "terminationGracePeriodSeconds: 1000000")),
        "cast": dict(
            values_yaml=swap(VALUES, "terminationGracePeriodSeconds: 35", "terminationGracePeriodSeconds: 1000000"),
            templates__deployment_yaml=swap(
                DEPLOYMENT, "terminationGracePeriodSeconds: {{ . }}", "terminationGracePeriodSeconds: {{ . | int64 }}")),
    }
    for name, replace in cases.items():
        root = tmp_path / name
        root.mkdir()
        write_chart(root, **replace)
        result = run(root)
        assert result.returncode == 0, (name, result.stdout)


# ------------------------------------------- a guard's truth (yaadgaar 611)
#
# A GUARD IS TRUE OR FALSE IN HELM'S READING, NOT IN THE TEXT'S. MEASURED 2026-11-04
# on helm v4.3.0 and v3.18.4, identical on every row: a values file `x: <value>`
# rendered through `{{ if .Values.x }}yes{{ else }}no{{ end }}` and through
# `{{ with .Values.x }}yes{{ else }}no{{ end }}`, which agreed on every row too.
# Four rows are left out because Helm refuses the values file outright
# (`.inf`, `-.inf`, `.nan`, and a bare `-`).
#
# Two defects hid here. A QUOTED `"0"`, `'0'` or `"00"` is a non-empty string, and
# Helm renders the if branch; the gate stripped the quotes, read the digits and
# judged the else branch — a FAIL-OPEN. And the YAML 1.1 zero spellings `0_0`,
# `0b0`, `0x0` (and `0o0`, `0.0`, `0e0`, `1e-400` ...) are float64 0 to Helm,
# which the gate read as truthy strings. The table also caught a third: the gate
# lower-cased a word before matching it, so `oFF`, `fAlse`, `nO` and `nUll` read
# as false, while YAML 1.1 matches its words in three exact spellings only and
# Helm renders all four as truthy strings. `n` and `N` are YAML 1.1 false, and the
# gate read them as truthy strings.

HELM_TRUTH = [
    ('"0"', True), ("'0'", True), ('"00"', True), ('""', False), ("''", False),
    ("0", False), ("00", False), ("0_0", False), ("0b0", False), ("0x0", False),
    ("0o0", False), ("0.0", False), ("-0", False), ("false", False), ('"false"', True),
    ("null", False), ("~", False), ("+0", False), ("-0.0", False), (".0", False),
    ("0.", False), ("0e0", False), ("0.0e0", False), ("-0_0", False), ("0x00", False),
    ("0b00", False), ("000", False), ("08", True), ("0_", False), ("0:0", True),
    ("0:00", True), ('"0.0"', True), ('" "', True), ("Off", False), ("OFF", False),
    ("oFF", True), ("No", False), ("NO", False), ("n", False), ("N", False),
    ("y", True), ("False", False), ("FALSE", False), ("fAlse", True), ("Null", False),
    ("NULL", False), ("nUll", True), ("True", True), ("on", True), ("0.e0", False),
    ("0e", True), ('"-0"', True), ("1", True), ("0x", True), ("0b", True),
    ("-0x0", False), ("+0x0", False), ("-0b0", False), ("00_0", False), (".0e0", False),
    ("-.0", False), ("0_0.0", False), ("0.0_0", False), ("Y", True), ("YES", True),
    ("Yes", True), ("yES", True), ("On", True), ("ON", True), ("oN", True),
    ("tRUE", True), ("nO", True), ("NUll", True), ("0X0", False), ("0B0", False),
    ("0O0", False), ("0_x0", False), ("0x_0", False), ("0_b0", False), ("1_000", True),
    ("+", True), (".", True), ("0x0g", True), ("0b2", True), ("0o8", True),
    ("09", True), ("0.0.0", True), ("1e-400", False), ("0e-400", False),
    ("0e99999", False), ("-0e0", False), ("+.0", False), ("+0.0e+0", False),
    ("0E0", False), (".e0", True), ("0__0", False), ("_0", True), ("-_0", False),
    ("0x0_", False), ("00x0", True), ("0.0e", True), ('" 0"', True), ('"0 "', True),
    ("'00'", True), ('"\\x30"', True), ("'false'", True), ('"null"', True),
    ('"~"', True), ("false # c", False), ("0 # c", False), ('"0" # c', True),
    ("0o", True), ("0x0.0", True), ("0x0p0", True), (".0_0", False), ("._0", True),
    (".0e0_0", False), (".0_1", True), ("-.0_0", False), (".00", False),
    (".0E0", False), (".0e", True), (".0.", True),
    ("-1", True), ("-0.5", True), ("-0x1", True), ("0x1", True), ("0.5", True),
    ("1e-5", True), ("-1e-400", False), ("0b1", True), ("0o1", True), (".5", True),
    ("-.5", True), ("01", True), ("no", False), ("off", False),
]

# ------------------------------- whitespace Python reads and YAML does not (yaadgaar 616)
#
# `str.strip()` and `str.splitlines()` know more whitespace than YAML does. MEASURED
# 2026-11-04 on helm v4.3.0 and v3.18.4, identical on every row, for every character
# `str.isspace()` accepts other than space, tab, LF and CR. They fall in three groups:
#
# - UNICODE SPACES (U+00A0, U+1680, U+2000-U+200A, U+202F, U+205F, U+3000). YAML keeps
#   them IN the scalar: `x: 0<NBSP>` is the string "0\u00a0", which is on. The gate's
#   `str.strip()` removed them and read 0, off — a FAIL-OPEN in an if/else pair.
# - LINE BREAKS (U+0085, U+2028, U+2029). Helm's YAML parser breaks a line on them,
#   exactly as `splitlines()` does: `a: 1<LS>x: 0` sets both keys. The brief that
#   filed this task said YAML does not; the measurement says it does, so the scan keeps
#   `splitlines()`, and a `split("\n")` would be the fail-open.
# - CONTROLS (U+000B, U+000C, U+001C-U+001F). Helm refuses the whole values file:
#   "control characters are not allowed". The gate read U+001F as part of a scalar.
#
# Every literal below is a `\u` escape, never the character: an editor or the
# trailing-whitespace hook can change a character it cannot see.

UNICODE_SPACES = "\u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B))) + "\u202f\u205f\u3000"
YAML_EXTRA_BREAKS = "\x85\u2028\u2029"
HELM_REFUSED_CONTROLS = "\x0b\x0c\x1c\x1d\x1e\x1f"

# The rows Helm reads AND the gate models: a Unicode space inside a quoted or a plain
# scalar (a string, on), one inside an inline comment (ignored), the three line breaks
# ending the line (the scalar before them), and the tab YAML does strip.
HELM_TRUTH += [row for c in UNICODE_SPACES for row in (
    (f'"{c}"', True), (f"a{c}b", True), (f"0 # a{c}b", False),
)] + [row for c in YAML_EXTRA_BREAKS for row in (
    (f"0{c}", False), (f"false{c}", False), (f"{c}", False), (f'"0"{c}', True),
    (f"0{c} # c", False),
)] + [
    ("0\t", False), ("\t0", False), ("false\t", False), ("0\t# c", False),
    ('"0"\t# c', True), ('"0"#c', True),
]

# The rows Helm reads and the gate REFUSES. A Unicode space at the edge of a plain
# scalar is a string to Helm (on, measured), and the gate does not model it: reading it
# as on would ACCEPT an if/else pair the shipped gate refused (yaadgaar 616 step 5, no
# weakening), so it is refused — fail-closed — with its path unmodelled. `'it''s'`
# ("it's") and `''''` ("'") are single-quote escapes the scan does not model.
HELM_SPACE_REFUSED = [row for c in UNICODE_SPACES for row in (
    f"0{c}", f"false{c}", f"{c}0", f"{c}", f"0{c} # c",
)] + ["'it''s'", "''''"]

# A single-quoted scalar whose `''` escape or `\\` keeps it open onto a line at
# indent 0 (yaadgaar 634). Helm reads each as ONE string, so there is no `toggle`:
# "it's toggle: 1", "'a toggle: 1" and "a\\' toggle: 1", measured 2026-11-04 on helm
# v4.3.0 and v3.18.4, identical. The shipped gate stopped at the first `'` of `''`
# (or skipped a `\\'`), read `toggle: 1'` as a key that is on, and judged the if
# branch: a FAIL-OPEN of the ADR-0601 grace floor.
SINGLE_QUOTED_OVER_TWO_LINES = [
    "cfg: 'it''s\ntoggle: 1'\n", "cfg: '''a\ntoggle: 1'\n", "cfg: 'a\\''\ntoggle: 1'\n",
]

# A flow `[` or `{` that does not close on its key's line (yaadgaar 638). Helm reads
# the next line as part of the collection, AT ANY INDENT, so there is no top-level
# `toggle`: cfg = ["a", {"toggle": 1}], {"a": 1, "toggle": 1} and ["a toggle: 1"],
# measured 2026-11-04 on helm v4.3.0 and v3.18.4, identical. The shipped gate marked
# `cfg` unmodelled, suppressed only the lines indented deeper than it, read `toggle:
# 1]` as a key that is on, and judged the if branch: a FAIL-OPEN of the ADR-0601
# grace floor.
FLOW_OVER_TWO_LINES = ["cfg: [a,\ntoggle: 1]\n", "cfg: {a: 1,\ntoggle: 1}\n", "cfg: ['a\ntoggle: 1']\n"]

# The same class, beyond the task's three shapes, each measured the same way: a
# nested collection, a key under a parent, a continuation that IS indented (the
# shipped gate exited 1 there, but for a reason unrelated to this one), the two
# quote-end rules inside a flow, and a flow behind an anchor or a tag.
FLOW_OVER_TWO_LINES_VARIANTS = [
    "cfg: [a, [b,\ntoggle: 1]]\n",
    "cfg: {a: [b,\ntoggle: 1]}\n",
    "p:\n  cfg: [a,\ntoggle: 1]\n",
    "cfg: [a,\n  toggle: 1]\n",
    'cfg: ["a\ntoggle: 1"]\n',
    "cfg: ['a\\', [b,\ntoggle: 1]]\n",
    "cfg: ['it''s', [b,\ntoggle: 1]]\n",
    'cfg: ["a\\\\", [b,\ntoggle: 1]]\n',
    'cfg: ["a\\"", [b,\ntoggle: 1]]\n',
    "cfg: &x [a,\ntoggle: 1]\n",
    "cfg: !!seq [a,\ntoggle: 1]\n",
]

# A SEQUENCE ITEM that leaves a flow or a quoted scalar open onto a line indented
# less than the item. The sequence branch suppressed only lines at the item's
# indent or deeper, so `toggle: 1]` at indent 0 was read as a top-level key. Helm
# reads it inside the item (measured, both helms): the same fail-open, closed here
# by the same check.
SEQUENCE_ITEM_OVER_TWO_LINES = [
    "l:\n  - [a,\ntoggle: 1]\n",
    "l:\n  - k: [a,\ntoggle: 1]\n",
    "l:\n  - - [a,\ntoggle: 1]\n",
    "l:\n  - 'a\ntoggle: 1'\n",
    'l:\n  - "a\ntoggle: 1"\n',
    "l:\n  - k: 'a\ntoggle: 1'\n",
]

# The same, where the open line sits INSIDE a suppressed region: a later item, a key
# under an item, a key under an anchored mapping, or a sibling after a block scalar.
# A check on the region's first line alone never saw these (measured, both helms).
SUPPRESSED_OVER_TWO_LINES = [
    "l:\n  - a\n  - [b,\ntoggle: 1]\n",
    "l:\n  - name: x\n    args: [a,\ntoggle: 1]\n",
    "l:\n  - name: x\n    v: 'a\ntoggle: 1'\n",
    "cfg: &a\n  x: [a,\ntoggle: 1]\n",
    "l:\n  - |\n    x\n  - [a,\ntoggle: 1]\n",
    "cfg: &a\n  x: |\n    a [\n  y: [b,\ntoggle: 1]\n",
]

# Helm reads `  toggle: 1]` inside `j`, so there is no `a.toggle` (measured). The
# chart tests guard on a top-level key, so this shape is in the unit view only.
NESTED_SUPPRESSED_OVER_TWO_LINES = "a:\n  l:\n    - k: v\n      j: [b,\n  toggle: 1]\n"

# A block scalar's content is measured from the column of the node that OWNS its
# header: the key `k` in `- k: |`, or the inner `-` in `- - |`. A line at that column
# is a sibling, not content. actions#196's first head measured from the outer `-`,
# skipped `    j: [a,` unread as block content, and passed the 35s if branch
# (measured, both helms render 29).
BLOCK_OWNER_OVER_TWO_LINES = [
    "list:\n  - k: |\n    j: [a,\ntoggle: 1]\n",
    "list:\n  - k: |\n    j: 'a\ntoggle: 1'\n",
    'list:\n  - k: |\n    j: "a\ntoggle: 1"\n',
    "list:\n  - k: >-\n    j: [a,\ntoggle: 1]\n",
    "list:\n  - k: |\n      text\n    j: [a,\ntoggle: 1]\n",
    "list:\n  - k: &x |\n    j: [a,\ntoggle: 1]\n",
    "list:\n  - k: | # c\n    j: [a,\ntoggle: 1]\n",
    "list:\n  -   k: |\n      j: [b,\ntoggle: 1]\n",
    "list:\n  - - k: |\n      j: [b,\ntoggle: 1]\n",
    "list:\n  - - |\n    - [a,\ntoggle: 1]\n",
    "p:\n  list:\n    - k: |\n      j: [b,\ntoggle: 1]\n",
    # A LATER item owns its header the same way (the suppressed-region branch), and
    # so does a quoted key, whose owner is its opening quote, not the `-`.
    "list:\n  - a\n  - k: |\n    j: [b,\ntoggle: 1]\n",
    'list:\n  - a\n  - "k": |\n    j: [b,\ntoggle: 1]\n',
    'list:\n  - "k": |\n    j: [a,\ntoggle: 1]\n',
    "list:\n  - 'k': |\n    j: [a,\ntoggle: 1]\n",
]

# Every shape above that the 35/29 toggle chart can carry.
OPEN_OVER_TWO_LINES = (
    FLOW_OVER_TWO_LINES + FLOW_OVER_TWO_LINES_VARIANTS + SEQUENCE_ITEM_OVER_TWO_LINES + SUPPRESSED_OVER_TWO_LINES
    + BLOCK_OWNER_OVER_TWO_LINES
)

# Each of these closes on its own line, so the `toggle: 1` after it IS a top-level
# key: Helm renders the if branch (measured, both helms). A bracket inside quotes
# does not count, a `#` after a blank starts a comment, and the quote ends are
# YAML's: `'a\\'` is "a\\", `"a\\\\"` is "a\\" and `"a\\"["` is 'a"['.
CLOSED_ON_ITS_LINE = [
    "cfg: [a, b]\n",
    "cfg: {a: 1, b: [c, {d: e}]}\n",
    "cfg: ['[', b]\n",
    'cfg: ["{", b]\n',
    "cfg: ['a\\', b]\n",
    "cfg: ['it''s[', b]\n",
    'cfg: ["a\\\\", b]\n',
    'cfg: ["a\\"[", b]\n',
    "cfg: [a, b] # [\n",
    "cfg: [a#b]\n",
    "cfg: [a: b]\n",
    "cfg: []\n",
    "cfg: &x [a]\n",
    "cfg: !!seq [a]\n",
    "l:\n  - [a, b]\n",
    "l:\n  - 'a'\n",
    "l:\n  - a [b\n",
    "l:\n  - it's\n",
    "l:\n  - k: [a]\n",
    "l:\n  - k: 'it''s'\n",
    'l:\n  - "a\\\\"\n',
    "l:\n  - a\n  - [b, c]\n",
    "l:\n  - name: x\n    args: [a, b]\n    v: 'it''s'\n",
    "cfg: &a\n  x: [a]\n",
    # A block scalar's content is text: an open bracket or a lone quote in it is not
    # a flow or a quote.
    "cfg: |\n  a [\n",
    "cfg: >-\n  a {\n  it's\n",
    "cfg: &a |\n  a [\n",
    "l:\n  - |\n    echo [\n",
    "l:\n  - k: |\n      a [\n",
    "cfg: |\n  [a\n",
    "cfg: &a |\n  'a\n",
    "l:\n  - |\n    'echo\n",
    "l:\n  - k: >\n      {a\n",
    # The sibling of a block scalar's owner is read, and it closes.
    "list:\n  - k: |\n    j: 1\n",
    # Content deeper than a quoted key is text, even an open bracket.
    'list:\n  - "k": |\n      [a,\n',
]

# Helm ACCEPTS these and they close on their line, but a quote that does not start
# a node inside a flow is not modelled, so the gate refuses the file: fail-closed.
FLOW_QUOTE_NOT_MODELLED = ["cfg: [it's, b]\ntoggle: 1\n", "cfg: [a:'b, c]\ntoggle: 1\n"]

# Whole values files Helm refuses, which the gate must refuse too. Text after a
# closing quote is a Helm error ("did not find expected key"), and so is a quote
# that never closes.
HELM_REFUSED_FILES = [row for c in UNICODE_SPACES for row in (
    f"a: 1\n{c}\nx: 0\n", f"x:{c}0\n", f'x: "0"{c}\n',
)] + [row for c in HELM_REFUSED_CONTROLS for row in (
    f"x: 0{c}\n", f"x: {c}0\n", f"a: 1{c}x: 0\n", f"# a{c}b\nx: 0\n", f'x: "{c}"\n',
)] + ['x: "0"x\n', 'x: ""x\n', "x: 'a'x\n", "x: ''x\n", 'x: "abc\n', "x: 'it''s'x\n"]

# Helm ACCEPTS these files; the gate does not model them and refuses the file.
# `<c>x: 0`: the key is "<c>x", so `x` keeps its default (measured). A quoted
# scalar that continues onto the next line is ONE string to Helm: `cfg: "a` then
# `toggle: 1"` is cfg = "a toggle: 1", and no `toggle` key at all (measured).
HELM_ACCEPTS_UNMODELLED_FILES = [f"{c}x: 0\n" for c in UNICODE_SPACES] + [
    'cfg: "a\ntoggle: 1"\n', "cfg: 'a\ntoggle: 1'\n", 'p:\n  cfg: "a\n  toggle: 1"\n',
] + SINGLE_QUOTED_OVER_TWO_LINES + ["p:\n  cfg: 'it''s\n  toggle: 1'\n"] + (
    OPEN_OVER_TWO_LINES
) + FLOW_QUOTE_NOT_MODELLED + [NESTED_SUPPRESSED_OVER_TWO_LINES]

# Helm refuses each of these files ("did not find expected ',' or ']'" and kin). The
# gate reads the key as unmodelled and must SUPPRESS the lines under it, or the
# continuation line is read as a top-level key.
INDICATOR_THEN_SPACE = ["[\u00a0", "{\u00a0", "|\u00a0", "&a\u00a0", "{a: 1,\u00a0", "[a,\u00a0", "{b: \u00a0"]


def gate_module():
    sys.path.insert(0, str(GATE.parent))
    try:
        import chart_baseline
    finally:
        sys.path.pop(0)
    return chart_baseline


def test_a_guard_reads_every_measured_value_the_way_helm_does():
    """The unit view: every row of the measured table, through the values scan."""
    gate = gate_module()
    wrong = []
    for raw, helm in HELM_TRUTH:
        state = gate.scan_values(f"x: {raw}\n").truth("x")
        expected = gate.GUARD_ON if helm else gate.GUARD_OFF
        if state != expected:
            wrong.append((raw, helm, state))
    assert not wrong, wrong
    # Non-vacuous: the table holds both readings of the same digits.
    assert ('"0"', True) in HELM_TRUTH and ("0", False) in HELM_TRUTH


def toggle_if_else(toggle, if_branch, else_branch):
    """The grace period behind `{{- if .Values.toggle }}`/`{{- else }}`."""
    deployment = swap(
        grace_if_else(if_branch, else_branch),
        "{{- if .Values.topologySpread.absent }}",
        "{{- if .Values.toggle }}",
    )
    values = swap(VALUES, "replicaCount: 2", f"toggle: {toggle}\nreplicaCount: 2")
    return dict(templates__deployment_yaml=deployment, values_yaml=values)


def test_a_quoted_zero_guard_judges_the_if_branch(tmp_path):
    """RED on the shipped gate (yaadgaar 611): Helm renders the if branch for a
    quoted "0", '0' and "00", and the gate judged the else branch. A bad if branch
    behind a good else branch passed — the fail-open."""
    for index, toggle in enumerate(('"0"', "'0'", '"00"', '"-0"', "oFF", "fAlse", "nO")):
        for if_branch, else_branch, expected in ((29, 35, 1), (35, 29, 0)):
            root = tmp_path / f"t{index}-{if_branch}"
            root.mkdir()
            write_chart(root, **toggle_if_else(toggle, if_branch, else_branch))
            result = run(root)
            assert result.returncode == expected, (toggle, if_branch, result.stdout)
            if expected:
                assert "below the floor of 35s" in findings_of(result), (toggle, result.stdout)


def test_a_yaml_zero_or_false_guard_judges_the_else_branch(tmp_path):
    """The other direction: Helm reads each of these as 0 or false, and renders the
    else branch. RED on the shipped gate for every spelling but `0` and `false`."""
    for index, toggle in enumerate(("0", "false", "0_0", "0b0", "0x0", "0o0", "0.0", "n", "N")):
        for if_branch, else_branch, expected in ((35, 29, 1), (29, 35, 0)):
            root = tmp_path / f"f{index}-{if_branch}"
            root.mkdir()
            write_chart(root, **toggle_if_else(toggle, if_branch, else_branch))
            result = run(root)
            assert result.returncode == expected, (toggle, if_branch, result.stdout)
            if expected:
                assert "below the floor of 35s" in findings_of(result), (toggle, result.stdout)


def test_a_with_over_a_yaml_zero_spelling_renders_nothing(tmp_path):
    """`{{- with .Values.preStopSleepSeconds }}` over `0_0` renders no handler in
    Helm, so the floor is 30 and 30 passes. The shipped gate bound `.` to the text
    `0_0`, could not read it as a number, and refused."""
    for index, spelling in enumerate(("0_0", "0b0", "0x0", "0o0", "0.0", "0e0")):
        root = tmp_path / f"w{index}"
        root.mkdir()
        write_chart(
            root,
            values_yaml=swap(
                swap(VALUES, "preStopSleepSeconds: 5", f"preStopSleepSeconds: {spelling}"),
                "terminationGracePeriodSeconds: 35",
                "terminationGracePeriodSeconds: 30",
            ),
        )
        result = run(root)
        assert result.returncode == 0, (spelling, result.stdout)


def test_every_python_whitespace_character_is_in_one_measured_group():
    """The groups above are the whole of `str.isspace()`, and the gate derives its
    Unicode-space predicate from it rather than from a list it could fall behind.
    A Python whose Unicode tables grow a space fails here, which is the cue to
    measure the new character before the gate reads it."""
    gate = gate_module()
    python = {chr(code) for code in range(0x110000) if chr(code).isspace()}
    groups = [" \t", "\n\r" + YAML_EXTRA_BREAKS, HELM_REFUSED_CONTROLS, UNICODE_SPACES]
    assert sorted(python) == sorted("".join(groups)), sorted(python)
    assert {c for c in python if gate.unicode_space(c)} == set(UNICODE_SPACES)
    assert set(gate.HELM_REFUSED_CONTROLS) == set(HELM_REFUSED_CONTROLS)
    assert set(gate.YAML_BLANKS) == set(" \t")


def test_a_unicode_space_at_a_scalar_edge_leaves_the_path_unmodelled():
    gate = gate_module()
    wrong = []
    for raw in HELM_SPACE_REFUSED:
        values = gate.scan_values(f"a: 1\nx: {raw}\n")
        if not values.modelled or values.truth("x") != gate.GUARD_UNMODELLED:
            wrong.append((raw, values.modelled, values.truth("x")))
        elif values.truth("a") != gate.GUARD_ON:
            wrong.append((raw, "the rest of the file was dropped"))
    assert not wrong, wrong


def test_a_values_file_helm_refuses_is_refused_whole():
    gate = gate_module()
    wrong = [
        text for text in HELM_REFUSED_FILES + HELM_ACCEPTS_UNMODELLED_FILES
        if gate.scan_values(text).modelled
    ]
    assert not wrong, wrong
    reason = gate.scan_values('cfg: "a\ntoggle: 1"\n').reason
    assert "a quoted scalar that continues onto the next line" in reason, reason
    reason = gate.scan_values("x: 0\x1f\n").reason
    assert "U+001F" in reason and "control character" in reason, reason


def test_the_three_yaml_line_breaks_split_a_line_as_helm_does():
    """`a: 1<LS>x: 0` is two keys to Helm (measured). A scan that split on `\\n`
    alone would read `a` as the string "1\\u2028x: 0" and never see `x`."""
    gate = gate_module()
    for c in YAML_EXTRA_BREAKS:
        values = gate.scan_values(f"a: 1{c}x: 0\n")
        assert values.modelled, repr(c)
        assert (values.raw("a"), values.raw("x")) == ("1", "0"), (repr(c), values.scalars)


def test_is_truthy_and_the_comment_strip_keep_a_unicode_space():
    """The two helpers the scan builds on strip only what YAML strips. The scan
    refuses an edge space before `is_truthy` sees it; this pins the helpers on
    their own, so neither can drift back to `str.strip()` unseen."""
    gate = gate_module()
    for c in UNICODE_SPACES:
        assert gate.is_truthy(f"0{c}") is True, repr(c)
        assert gate.is_truthy(f"{c}false") is True, repr(c)
        assert gate.strip_inline_comment(f" 0{c}") == f"0{c}", repr(c)
        assert gate.strip_inline_comment(f"{c}0 # c") == f"{c}0", repr(c)
    assert gate.is_truthy(" \t0\t ") is False
    assert gate.strip_inline_comment('"0"\t# c') == '"0"'
    assert gate.strip_inline_comment('"0"#c') == '"0"'
    assert gate.strip_inline_comment('"0"x') == '"0"x'


def test_a_unicode_space_guard_is_refused_in_either_branch(tmp_path):
    """RED on the shipped gate (yaadgaar 616): Helm reads `0<NBSP>` as the string
    "0\\u00a0" and renders the if branch; the gate stripped the space, read 0 and
    judged the else branch, so a 29s if branch behind a 35s else branch passed.
    The other direction is refused too: the shipped gate refused it, and accepting
    it now would be a weakening (step 5)."""
    for index, c in enumerate(UNICODE_SPACES):
        for shape, toggle in enumerate((f"0{c}", f"false{c}", f"{c}0")):
            for if_branch, else_branch in ((29, 35), (35, 29)):
                root = tmp_path / f"u{index}-{shape}-{if_branch}"
                root.mkdir()
                write_chart(root, **toggle_if_else(toggle, if_branch, else_branch))
                result = run(root)
                assert result.returncode == 1, (repr(toggle), if_branch, result.stdout)
                assert "does not model" in findings_of(result), (repr(toggle), result.stdout)


def no_toggle_but(lines: str, if_branch: int, else_branch: int):
    """The if/else grace pair over `.Values.toggle`, with NO top-level `toggle`
    unless the gate misreads `lines` as setting one."""
    replace = toggle_if_else("x", if_branch, else_branch)
    replace["values_yaml"] = swap(VALUES, "replicaCount: 2", f"{lines}replicaCount: 2")
    return replace


def test_an_indicator_then_a_unicode_space_suppresses_the_lines_under_it(tmp_path):
    """RED on actions#193's first head: the edge-space branch recorded `cfg` as
    unmodelled without suppressing the lines under it, so `  toggle: 1]` was read
    as a top-level `toggle` that is on, and the 35s if branch passed. Helm refuses
    every one of these files; the gate before #193 refused them too."""
    for index, opener in enumerate(INDICATOR_THEN_SPACE):
        root = tmp_path / f"i{index}"
        root.mkdir()
        write_chart(root, **no_toggle_but(f"cfg: {opener}\n  toggle: 1]\n", 35, 29))
        result = run(root)
        assert result.returncode == 1, (repr(opener), result.stdout)


def test_a_quoted_scalar_over_two_lines_refuses_the_file(tmp_path):
    """RED on cc3c23a and on #193's first head, a FAIL-OPEN: Helm reads `cfg: "a`
    + `toggle: 1"` as cfg = "a toggle: 1" and renders the 29s else branch; the
    gate read `toggle: 1"` as a key that is on and judged the 35s if branch."""
    shapes = ['cfg: "a\ntoggle: 1"\n', "cfg: 'a\ntoggle: 1'\n"] + SINGLE_QUOTED_OVER_TWO_LINES
    for index, lines in enumerate(shapes):
        root = tmp_path / f"q{index}"
        root.mkdir()
        write_chart(root, **no_toggle_but(lines, 35, 29))
        result = run(root)
        assert result.returncode == 1, (repr(lines), result.stdout)
        assert "continues onto the next line" in result.stdout, result.stdout


def test_a_flow_over_two_lines_refuses_the_file(tmp_path):
    """RED on 4e746aa, a FAIL-OPEN (yaadgaar 638): Helm reads `cfg: [a,` + `toggle:
    1]` as one collection and renders the 29s else branch; the gate read `toggle: 1]`
    as a key that is on and judged the 35s if branch. The indented variant exited 1
    on 4e746aa for an unrelated reason, so the reason is asserted too."""
    shapes = OPEN_OVER_TWO_LINES
    for index, lines in enumerate(shapes):
        root = tmp_path / f"f{index}"
        root.mkdir()
        write_chart(root, **no_toggle_but(lines, 35, 29))
        result = run(root)
        assert result.returncode == 1, (repr(lines), result.stdout)
        assert "continues onto the next line" in result.stdout, (repr(lines), result.stdout)


def test_a_flow_over_two_lines_names_its_reason():
    """The unit view: the whole file is refused, with a reason that names the shape."""
    gate = gate_module()
    for text in OPEN_OVER_TWO_LINES:
        values = gate.scan_values(text)
        assert not values.modelled, (text, values.scalars)
        assert "continues onto the next line" in values.reason, (text, values.reason)
    reason = gate.scan_values("cfg: [a,\ntoggle: 1]\n").reason
    assert "a flow collection that continues onto the next line" in reason, reason
    reason = gate.scan_values("cfg: {a: 1,\ntoggle: 1}\n").reason
    assert "a flow collection that continues onto the next line" in reason, reason
    reason = gate.scan_values("cfg: ['a\ntoggle: 1']\n").reason
    assert "a quoted scalar that continues onto the next line" in reason, reason
    for text in FLOW_QUOTE_NOT_MODELLED:
        reason = gate.scan_values(text).reason
        assert "a quote inside a flow collection" in reason, (text, reason)


def test_a_flow_closed_on_its_line_does_not_hide_the_next_key(tmp_path):
    """A CHARACTERIZATION test: it passes on 4e746aa. It pins that the fix refuses
    only an open line. Each line closes, so `toggle: 1` IS a key, and the gate must
    judge the if branch: a 29s if branch is refused and a 35s one passes."""
    gate = gate_module()
    for lines in CLOSED_ON_ITS_LINE:
        values = gate.scan_values(f"{lines}toggle: 1\n")
        assert values.modelled, (lines, values.reason)
        assert values.truth("toggle") == gate.GUARD_ON, (lines, values.scalars)
    for index, lines in enumerate(CLOSED_ON_ITS_LINE):
        for if_branch, else_branch, code in ((29, 35, 1), (35, 29, 0)):
            root = tmp_path / f"c{index}-{if_branch}"
            root.mkdir()
            write_chart(root, **no_toggle_but(f"{lines}toggle: 1\n", if_branch, else_branch))
            result = run(root)
            assert result.returncode == code, (repr(lines), if_branch, result.stdout)


def test_a_single_quoted_scalar_ends_where_yaml_ends_it():
    """YAML's single-quoted rules (yaadgaar 634): `''` is an escape and a backslash
    is literal. Helm reads `'a\\'` as `a\\` (measured), and the shipped gate refused
    the whole file, because it took `\\'` for an escaped quote. A `''` escape on one
    line stays unmodelled, and the lines after it are still read."""
    gate = gate_module()
    for text in ("x: 'a\\'\n", "x: 'a\\' # c'\n", "x: 'a\\'  #c\n"):
        values = gate.scan_values(text)
        assert values.modelled, (text, values.reason)
        assert values.raw("x") == "'a\\'", (text, values.scalars)
        assert values.truth("x") == gate.GUARD_ON, text
        assert scanned(text) == leaves(yaml.safe_load(text)), text
    for text in ("x: 'it''s' # c\ntoggle: 1\n", "x: 'a'''\ntoggle: 1\n", "x: 'it''s'#c\ntoggle: 1\n"):
        values = gate.scan_values(text)
        assert values.modelled, (text, values.reason)
        assert values.truth("x") == gate.GUARD_UNMODELLED, (text, values.scalars)
        assert values.truth("toggle") == gate.GUARD_ON, (text, values.scalars)


def test_a_closed_escape_does_not_hide_the_next_key(tmp_path):
    """`cfg: 'a'''` closes on its own line (Helm reads "a'"), so `toggle: 1` IS a
    key and Helm renders the if branch (measured). The gate must judge that branch:
    a 29s if branch is refused, a 35s one passes. A fix that refused the file or
    suppressed the lines after a closed escape fails here."""
    root = tmp_path / "closed"
    root.mkdir()
    write_chart(root, **no_toggle_but("cfg: 'a'''\ntoggle: 1\n", 29, 35))
    result = run(root)
    assert result.returncode == 1, result.stdout
    assert "below the floor of 35s" in findings_of(result), result.stdout
    root = tmp_path / "closed-ok"
    root.mkdir()
    write_chart(root, **no_toggle_but("cfg: 'a'''\ntoggle: 1\n", 35, 29))
    result = run(root)
    assert result.returncode == 0, result.stdout


def test_a_control_character_in_values_refuses_the_chart(tmp_path):
    for index, c in enumerate(HELM_REFUSED_CONTROLS):
        root = tmp_path / f"c{index}"
        root.mkdir()
        write_chart(root, values_yaml=swap(VALUES, "replicaCount: 2", f"replicaCount: 2{c}"))
        result = run(root)
        assert result.returncode == 1, (repr(c), result.stdout)
        assert f"U+{ord(c):04X}" in result.stdout, (repr(c), result.stdout)


def test_a_resolved_value_carrying_a_unicode_space_is_refused(tmp_path):
    """A template literal `35<NBSP>` renders the string "35\\u00a0", and a values
    `topologyKey` with a space inside renders a key no node carries. The shipped
    gate read 35 and a non-empty key, and passed both."""
    cases = {
        "literal": toggle_if_else("true", "35\u00a0", 29),
        "inner": dict(values_yaml=swap(
            VALUES, "kubernetes.io/hostname", "kubernetes.io/host\u3000name"
        )),
    }
    for name, replace in cases.items():
        root = tmp_path / name
        root.mkdir()
        write_chart(root, **replace)
        result = run(root)
        assert result.returncode == 1, (name, result.stdout)
        assert "U+" in findings_of(result), (name, result.stdout)


# A COLON IN A PLAIN SCALAR (yaadgaar 622). Measured 2026-11-06 on helm v4.3.0 and
# v3.18.4, identical: in a plain scalar, a colon followed by a space, a tab or the end
# of the line is a mapping indicator, and Helm refuses `a: 1 x: 0` ("mapping values
# are not allowed in this context"). A colon followed by NBSP or IDEO is not: YAML's
# blanks are the space and the tab only. Built with `chr()`, never a raw character.
NBSP = chr(0xA0)
IDEO = chr(0x3000)
TAB = chr(9)
NL = chr(10)

# Helm refuses each of these as the value of `a`.
COLON_INDICATOR_VALUES = [
    "1 x: 0",
    "1" + NBSP + "x: 0",
    "1 x:" + TAB + "0",
    "x:",
    "x: # c",
    ":",
    "1::",
    "1#x: 0",
    "x:" + TAB + "# c",
    "b:c: d",
]

# Helm reads each of these as a string; the scan keeps the raw value it read before.
COLON_LEGAL_VALUES = {
    "1 x:0": "1 x:0",
    "http://h:80/p": "http://h:80/p",
    "1 x:" + NBSP + "0": "1 x:" + NBSP + "0",
    "1 x:" + IDEO + "0": "1 x:" + IDEO + "0",
    '"x: 0"': '"x: 0"',
    "'x: 0'": "'x: 0'",
    "1 # c: d": "1",
    "1 :x": "1 :x",
    "x:# c": "x:# c",
    "0:0": "0:0",
}


def test_a_plain_scalar_holding_a_mapping_indicator_is_unmodelled():
    """RED on afc39f8 (yaadgaar 622): the scan read `a: 1 x: 0` as the string
    "1 x: 0", which is on, where Helm refuses the file. The path is NOT_MODELLED;
    the keys beside it are still read."""
    gate = gate_module()
    values = gate.scan_values("a: 1 x: 0" + NL + "b: 1" + NL)
    assert values.modelled, values.reason
    assert values.truth("a") == gate.GUARD_UNMODELLED
    assert values.scalars["a"] is gate.NOT_MODELLED
    assert values.raw("a") is None
    assert values.truth("b") == gate.GUARD_ON
    assert values.truth("x") == gate.GUARD_ABSENT
    wrong = []
    for value in COLON_INDICATOR_VALUES:
        scanned = gate.scan_values("a: " + value + NL)
        if not scanned.modelled or scanned.truth("a") != gate.GUARD_UNMODELLED:
            wrong.append((value, scanned.modelled, scanned.truth("a")))
    assert not wrong, wrong
    nested = gate.scan_values("p:" + NL + "  a: 1 x: 0" + NL)
    assert nested.modelled, nested.reason
    assert nested.truth("p.a") == gate.GUARD_UNMODELLED
    assert nested.truth("p") == gate.GUARD_ON


def test_a_colon_helm_reads_as_text_keeps_the_scalar():
    """The boundary: a colon followed by a non-blank, by NBSP or IDEO, inside
    quotes, or inside a comment is text to Helm, and the scan reads it as before."""
    gate = gate_module()
    wrong = []
    for value, raw in COLON_LEGAL_VALUES.items():
        scanned = gate.scan_values("a: " + value + NL)
        state = (scanned.modelled, scanned.raw("a"), scanned.truth("a"))
        if state != (True, raw, gate.GUARD_ON):
            wrong.append((value, state))
    assert not wrong, wrong


# TWO SHAPES HELM REFUSES, WHICH THE SCAN USED TO READ (yaadgaar 670, 676). Measured
# 2026-12-31 on helm v4.3.3 (the tasks measured v4.3.0 and v3.18.4 the same). The scan
# must REFUSE the file and name the line; it must never pick a reading and go on
# (ADR-1898).
#
# 670: a content line indented deeper than the plain or quoted scalar key above it.
# `a: 1` + `  x: 0` is "mapping values are not allowed", `a: "1"` + `  x: 0` is "did not
# find expected key", and a comment or a blank line between them changes nothing. Read
# before, `x` became a top-level key and `a` stayed `1`.
DEEPER_THAN_A_SCALAR_KEY = {
    "plain": "a: 1" + NL + "  x: 0" + NL,
    "plain, one space deeper": "a: 1" + NL + " x: 0" + NL,
    "plain, empty value of the deeper key": "a: 1" + NL + "  x:" + NL,
    "plain, a comment between": "a: 1" + NL + "  # c" + NL + "  x: 0" + NL,
    "plain, a blank line between": "a: 1" + NL + NL + "  x: 0" + NL,
    "plain, another key after": "a: 1" + NL + "  x: 0" + NL + "b: 2" + NL,
    "nested": "p:" + NL + "  a: 1" + NL + "    x: 0" + NL,
    "double quoted": 'a: "1"' + NL + "  x: 0" + NL,
    "single quoted": "a: '1'" + NL + "  x: 0" + NL,
    "a sequence item": "a: 0" + NL + "  # c" + NL + "  - x" + NL,
    "a sequence item, adjacent": "a: 0" + NL + "  - x" + NL,
}

# Helm reads each of these without error, and the scan reads them as before.
NOT_DEEPER_THAN_A_SCALAR_KEY = {
    "a sibling": "a: 1" + NL + "b: 2" + NL,
    "nesting under an empty value": "a:" + NL + "  x: 0" + NL,
    "a dedent": "p:" + NL + "  a: 1" + NL + "b: 2" + NL,
    "a comment only, deeper": "a: 1" + NL + "  # c: d" + NL + "b: 2" + NL,
    "a block scalar body": "a: |" + NL + "  x: 0" + NL + "b: 2" + NL,
    "a sibling after a quoted key": 'a: "1"' + NL + "b: 2" + NL,
}

# 676: a plain scalar that starts with `?` and a blank or the end of the line. Helm
# refuses it as "mapping keys are not allowed"; `?x`, `??` and `?#` are text.
QUESTION_INDICATOR_VALUES = ["? x", "?", "?" + TAB + "x", "? x # c", "? x: y", "? # c", "?" + TAB]
QUESTION_TEXT_VALUES = {
    "?x": "?x",
    "??": "??",
    "?# c": "?# c",
    "x ? y": "x ? y",
    "x?": "x?",
    '"? x"': '"? x"',
    "'? x'": "'? x'",
    "1 # ? x": "1",
}


def test_a_line_deeper_than_a_scalar_key_is_refused_and_named():
    """RED before yaadgaar 670: `a: 1` + `  x: 0` was read as a=1 plus a top-level x."""
    gate = gate_module()
    wrong = []
    for name, text in DEEPER_THAN_A_SCALAR_KEY.items():
        values = gate.scan_values(text)
        deeper = [row for row in text.splitlines() if row.strip().startswith(("x", "- x")) and row != row.lstrip()][0]
        if values.modelled or repr(deeper) not in values.reason:
            wrong.append((name, values.modelled, values.reason))
    assert not wrong, wrong


def test_a_refused_line_deeper_than_a_scalar_key_names_its_line_number():
    gate = gate_module()
    reason = gate.scan_values("a: 1" + NL + "b: 2" + NL + "  x: 0" + NL).reason
    assert "line 3" in reason and "'  x: 0'" in reason, reason


def test_a_line_that_is_not_deeper_than_a_scalar_key_is_still_read():
    gate = gate_module()
    wrong = []
    for name, text in NOT_DEEPER_THAN_A_SCALAR_KEY.items():
        values = gate.scan_values(text)
        if not values.modelled:
            wrong.append((name, values.reason))
    assert not wrong, wrong
    assert gate.scan_values("a: 1" + NL + "b: 2" + NL).raw("b") == "2"
    assert gate.scan_values("p:" + NL + "  a: 1" + NL + "b: 2" + NL).raw("p.a") == "1"


def test_a_plain_scalar_that_starts_with_a_question_mark_indicator_is_refused_and_named():
    """RED before yaadgaar 676: `a: ? x` was read as the string "? x", which is on."""
    gate = gate_module()
    wrong = []
    for value in QUESTION_INDICATOR_VALUES:
        line = "a: " + value
        values = gate.scan_values("b: 1" + NL + line + NL)
        if values.modelled or repr(line) not in values.reason or "line 2" not in values.reason:
            wrong.append((value, values.modelled, values.reason))
    nested = gate.scan_values("p:" + NL + "  a: ? x" + NL)
    if nested.modelled or "line 2" not in nested.reason:
        wrong.append(("nested", nested.modelled, nested.reason))
    assert not wrong, wrong


def test_a_question_mark_that_is_text_is_still_read():
    gate = gate_module()
    wrong = []
    for value, raw in QUESTION_TEXT_VALUES.items():
        values = gate.scan_values("a: " + value + NL)
        state = (values.modelled, values.raw("a"), values.truth("a"))
        if state != (True, raw, gate.GUARD_ON):
            wrong.append((value, state))
    assert not wrong, wrong


def test_the_gate_refuses_a_chart_whose_values_hold_either_shape(tmp_path):
    """The hook must turn the refusal into a finding and a non-zero exit, and not
    skip the chart: `values.modelled` is asserted, never read as a skip."""
    for index, (name, text) in enumerate(
        (("deeper", "a: 1" + NL + "  x: 0" + NL), ("question", "a: ? x" + NL))
    ):
        root = tmp_path / f"c{index}"
        root.mkdir()
        write_chart(root, values_yaml=VALUES + text)
        result = run(root)
        assert result.returncode == 1, (name, result.stdout)
        findings = findings_of(result)
        assert "cannot be read by this gate" in findings, (name, result.stdout)
        assert repr(text.splitlines()[-1]) in findings, (name, result.stdout)


# TWO BLOCK SEQUENCE SHAPES (yaadgaar 1456, 586). Measured 2026-12-31 on helm v4.3.3 and
# helm v3.18.4 (identical on every row below).
#
# 1456: a plain scalar value that starts with `-` and a blank or the end of the line is
# a block sequence entry where none is allowed. `a: - x`, `a: -`, `a: -<TAB>x`,
# `a: - # c` and `a: -  ` are all "block sequence entries are not allowed in this
# context". `-x`, `-1`, `--` and `-<NBSP>x` are text or a number. Read before, `a`
# became the string "- x" or "-". Refused, never read (ADR-1898).
DASH_INDICATOR_VALUES = ["- x", "-", "-" + TAB + "x", "- # c", "-  ", "- x: y", "- - x"]
DASH_TEXT_VALUES = {
    "-x": "-x",
    "-1": "-1",
    "--": "--",
    "-.5": "-.5",
    "x - y": "x - y",
    "x -": "x -",
    '"- x"': '"- x"',
    "'- x'": "'- x'",
    "1 # - x": "1",
    "- x": "- x",
}


def test_a_plain_scalar_that_starts_with_a_sequence_indicator_is_refused_and_named():
    """RED before yaadgaar 1456: `a: - x` was read as the string "- x"."""
    gate = gate_module()
    wrong = []
    for value in DASH_INDICATOR_VALUES:
        line = "a: " + value
        values = gate.scan_values("b: 1" + NL + line + NL)
        if values.modelled or repr(line) not in values.reason or "line 2" not in values.reason:
            wrong.append((value, values.modelled, values.reason))
    nested = gate.scan_values("p:" + NL + "  a: - x" + NL)
    if nested.modelled or "line 2" not in nested.reason:
        wrong.append(("nested", nested.modelled, nested.reason))
    assert not wrong, wrong


def test_a_dash_that_is_text_or_a_number_is_still_read():
    gate = gate_module()
    wrong = []
    for value, raw in DASH_TEXT_VALUES.items():
        values = gate.scan_values("a: " + value + NL + "b: 1" + NL)
        state = (values.modelled, values.raw("a"), values.raw("b"))
        if state != (True, raw, "1"):
            wrong.append((value, state))
    assert not wrong, wrong


# 586: a sequence written at its key's own indent is valid YAML and the key's value is
# that sequence. Read before, the dash popped the key (so it was a null) and suppressed
# every line at that indent or deeper, which dropped each sibling key after it,
# top-level ones included. Modelled: the key is a sequence the scan does not descend
# into (NOT_MODELLED, as for the indented form), and its siblings are read.
SAME_INDENT_SEQUENCES = {
    "top level, one item": ("a:" + NL + "- x" + NL + "b: 1" + NL, {"a", "b"}),
    "top level, two items": ("a:" + NL + "- x" + NL + "- y" + NL + "b: 1" + NL, {"a", "b"}),
    "a mapping item": ("a:" + NL + "- k: 1" + NL + "  j: 2" + NL + "b: 1" + NL, {"a", "b"}),
    "an empty item": ("a:" + NL + "-" + NL + "b: 1" + NL, {"a", "b"}),
    "a comment and a blank line between items": (
        "a:" + NL + "- x" + NL + "# c" + NL + NL + "- y" + NL + "b: 1" + NL,
        {"a", "b"},
    ),
    "a comment between the key and the dash": ("a:" + NL + "# c" + NL + "- x" + NL + "b: 1" + NL, {"a", "b"}),
    "nested, siblings at both levels": (
        "i:" + NL + "  t:" + NL + "  - s: 1" + NL + "  o: 1" + NL + "b: 1" + NL,
        {"i.t", "i.o", "b"},
    ),
    "a sequence last in its parent": ("p:" + NL + "  a:" + NL + "  - x" + NL + "b: 1" + NL, {"p.a", "b"}),
    "a continuation line of an item": ("a:" + NL + "- x" + NL + "  - y" + NL + "b: 1" + NL, {"a", "b"}),
    "two sequences in a row": ("a:" + NL + "- x" + NL + "b:" + NL + "- y" + NL + "c: 1" + NL, {"a", "b", "c"}),
}


def test_a_sequence_at_its_keys_own_indent_is_modelled_and_its_siblings_are_kept():
    """RED before yaadgaar 586: `a:` + `- x` + `b: 1` was a=null and no `b`."""
    gate = gate_module()
    wrong = []
    for name, (text, paths) in SAME_INDENT_SEQUENCES.items():
        values = gate.scan_values(text)
        if not values.modelled or set(values.scalars) != paths or values.nulls:
            wrong.append((name, values.modelled, sorted(values.scalars), sorted(values.nulls)))
    assert not wrong, wrong
    values = gate.scan_values(SAME_INDENT_SEQUENCES["nested, siblings at both levels"][0])
    assert (values.raw("i.o"), values.raw("b")) == ("1", "1")
    assert values.scalars["i.t"] is gate.NOT_MODELLED


def test_a_sequence_at_its_keys_own_indent_is_not_read_as_off():
    gate = gate_module()
    values = gate.scan_values("a:" + NL + "- x" + NL + "b: 1" + NL)
    assert values.truth("a") != gate.GUARD_OFF
    assert values.truth("b") == gate.GUARD_ON


def test_the_same_indent_sequence_agrees_with_pyyaml_on_every_scalar_leaf():
    gate = gate_module()
    wrong = []
    for name, (text, _paths) in SAME_INDENT_SEQUENCES.items():
        loaded = yaml.safe_load(text)
        values = gate.scan_values(text)
        for path, raw in values.scalars.items():
            if raw is gate.NOT_MODELLED:
                continue
            node = loaded
            for part in path.split("."):
                node = node[part]
            if str(node) != raw:
                wrong.append((name, path, raw, node))
        mappings, nulls = branches(loaded)
        if (set(values.mappings), set(values.nulls)) != (mappings, nulls):
            wrong.append((name, "structure", sorted(values.mappings), sorted(nulls)))
    assert not wrong, wrong


# A dash at an indent that does not continue its own key is invalid: helm 4.3.3 and
# 3.18.4 both say "did not find expected key" (line 2). Refused, never read.
MISPLACED_DASHES = {
    "after a mapping entry": "a:" + NL + "  b: 1" + NL + "- x" + NL + "c: 1" + NL,
    "after an empty nested key": "a:" + NL + "  b:" + NL + "- x" + NL + "c: 1" + NL,
    "left of an indented sequence": "a:" + NL + "  - x" + NL + "- y" + NL + "c: 1" + NL,
}


def test_a_sequence_item_that_does_not_continue_its_key_is_refused_and_named():
    gate = gate_module()
    wrong = []
    for name, text in MISPLACED_DASHES.items():
        values = gate.scan_values(text)
        dash = [row for row in text.splitlines() if row.startswith("-")][0]
        if values.modelled or repr(dash) not in values.reason:
            wrong.append((name, values.modelled, values.reason))
    assert not wrong, wrong


def test_the_gate_refuses_a_chart_whose_values_hold_a_dash_indicator(tmp_path):
    root = tmp_path / "c"
    root.mkdir()
    write_chart(root, values_yaml=VALUES + "a: - x" + NL)
    result = run(root)
    assert result.returncode == 1, result.stdout
    findings = findings_of(result)
    assert "cannot be read by this gate" in findings and repr("a: - x") in findings, result.stdout


# THREE SHAPES AROUND A DASH (yaadgaar 1457). Measured 2026-12-31 on helm v4.3.3 and
# helm v3.18.4 (tarball sha256 f8180838...966c1 verified against get.helm.sh), identical
# on every row except the one marked.
#
# 1: a `-` item at the indent of a key that holds a value. `a: 1` + `- x` is "did not
# find expected key" on both helms for a plain, quoted, flow, block-scalar, anchored,
# tagged, aliased, null and empty value, with a comment or blank line between, with a
# bare `-` or `-<TAB>x`. Read before, the dash popped nothing and `a` stayed `1`.
DASH_AFTER_A_VALUE = {
    "plain": "a: 1" + NL + "- x" + NL,
    "plain, a sibling after": "a: 1" + NL + "- x" + NL + "b: 2" + NL,
    "nested": "p:" + NL + "  a: 1" + NL + "  - x" + NL,
    "double quoted": 'a: "1"' + NL + "- x" + NL,
    "single quoted": "a: '1'" + NL + "- x" + NL,
    "flow sequence": "a: [x]" + NL + "- y" + NL,
    "flow mapping": "a: {x: 1}" + NL + "- y" + NL,
    "block scalar": "a: |" + NL + "  t" + NL + "- y" + NL,
    "anchor": "a: &x 1" + NL + "- y" + NL,
    "tag": "a: !!str 1" + NL + "- y" + NL,
    "null": "a: null" + NL + "- x" + NL,
    "empty quotes": 'a: ""' + NL + "- x" + NL,
    "a comment between": "a: 1" + NL + "# c" + NL + "- x" + NL,
    "a blank line between": "a: 1" + NL + NL + "- x" + NL,
    "a bare dash": "a: 1" + NL + "-" + NL,
    "a tab after the dash": "a: 1" + NL + "-" + TAB + "x" + NL,
    "after a sequence, a valued key": "a:" + NL + "- x" + NL + "b: 1" + NL + "- y" + NL,
}


def test_a_sequence_item_at_the_indent_of_a_valued_key_is_refused_and_named():
    """RED before yaadgaar 1457: `a: 1` + `- x` was read, with `a` still `1`."""
    gate = gate_module()
    wrong = []
    for name, text in DASH_AFTER_A_VALUE.items():
        values = gate.scan_values(text)
        dash = [row for row in text.splitlines() if row.lstrip().startswith("-")][-1]
        number = text.splitlines().index(dash) + 1
        if values.modelled or repr(dash) not in values.reason or f"line {number}" not in values.reason:
            wrong.append((name, values.modelled, values.reason))
    assert not wrong, wrong


def test_a_sequence_that_belongs_to_its_key_is_still_read_after_a_valued_key():
    gate = gate_module()
    wrong = []
    for name, text in (
        ("an empty key owns the dash", "a: 1" + NL + "b:" + NL + "- x" + NL),
        ("an item under a block scalar", "a: |" + NL + "  - t" + NL + "b: 1" + NL),
    ):
        values = gate.scan_values(text)
        if not values.modelled:
            wrong.append((name, values.reason))
    assert not wrong, wrong


# 2: a mapping key that starts with `-`. Helm reads `-x: 1`, `-1: 1`, `--: 1`, `-: 1`
# and `--x: 1` as keys, at the top, after `a:`, after a scalar and after a sequence
# (both helms). Only a dash followed by a blank or the end of the line is an item. ADR-1804
# choice: REFUSE them everywhere rather than model them. Read before, at the top of a
# file `-x: 1` suppressed every later line (so `b: 2` below it was not read), and nothing
# said so. A model would LOOSEN what #277 refused after `a:` (ADR-1898 allows only
# tightening) and no estate values file holds such a key. `---x` is on the same list:
# helm v3.18.4 reads it as a key, helm v4.3.3 refuses it ("invalid Yaml document
# separator"), and the scan used to skip it as a document marker.
DASH_KEYS = {
    "top level": "-x: 1" + NL + "b: 2" + NL,
    "top level, last": "b: 2" + NL + "-x: 1" + NL,
    "after an empty key": "a:" + NL + "-x: 1" + NL + "c: 1" + NL,
    "after a scalar": "a: 1" + NL + "-x: 2" + NL,
    "after a sequence": "a:" + NL + "- y" + NL + "-x: 2" + NL,
    "nested": "p:" + NL + "  -x: 1" + NL + "  y: 2" + NL,
    "a number": "-1: 1" + NL,
    "two dashes": "--: 1" + NL,
    "a lone dash": "-: 1" + NL,
    "two dashes and a name": "a:" + NL + "--x: 1" + NL,
    "a block value": "-x:" + NL + "  z: 1" + NL,
    "a document marker with a name": "---x: 1" + NL + "b: 2" + NL,
    "text, no colon": "a:" + NL + "  b: 1" + NL + "  -x" + NL,
}


def test_a_key_that_starts_with_a_dash_is_refused_and_named_never_read_as_an_item():
    """RED before yaadgaar 1457: `-x: 1` at the top hid every later line."""
    gate = gate_module()
    wrong = []
    for name, text in DASH_KEYS.items():
        values = gate.scan_values(text)
        row = [r for r in text.splitlines() if r.lstrip().startswith("-")][-1]
        number = text.splitlines().index(row) + 1
        if values.modelled or repr(row) not in values.reason or f"line {number}" not in values.reason:
            wrong.append((name, values.modelled, values.reason))
    assert not wrong, wrong


def test_a_dash_item_and_a_dashed_value_are_still_read_after_the_key_rule():
    gate = gate_module()
    for text in ("a:" + NL + "- x" + NL + "b: 1" + NL, "a:" + NL + "  - x: 1" + NL + "b: 1" + NL, "a: -x" + NL + "b: 1" + NL):
        assert gate.scan_values(text).modelled, text


def test_a_document_marker_followed_by_a_name_is_no_marker():
    """`...x: 1` is a key on both helms: the scan skipped the line as a marker."""
    gate = gate_module()
    values = gate.scan_values("...x: 1" + NL + "b: 2" + NL)
    assert values.modelled and values.raw("...x") == "1" and values.raw("b") == "2", values
    assert gate.scan_values("---" + NL + "a: 1" + NL).raw("a") == "1"
    assert gate.scan_values("--- # c" + NL + "a: 1" + NL).raw("a") == "1"


def test_the_gate_refuses_a_chart_whose_values_hold_a_dash_key_or_a_dash_after_a_value(tmp_path):
    for index, (name, text, row) in enumerate(
        (
            ("after a value", "a: 1" + NL + "- x" + NL, "- x"),
            ("a key", "-x: 1" + NL + "b: 2" + NL, "-x: 1"),
        )
    ):
        root = tmp_path / f"c{index}"
        root.mkdir()
        write_chart(root, values_yaml=VALUES + text)
        result = run(root)
        assert result.returncode == 1, (name, result.stdout)
        findings = findings_of(result)
        assert "cannot be read by this gate" in findings and repr(row) in findings, (name, result.stdout)


# ---------------------------------------------- THE TEMPLATE'S CONTROLS AND SPACES
#
# yaadgaar 623. MEASURED 2026-12-31 on helm v4.3.3 (`helm template` over a scratch chart,
# the probe text run through `include` + `fromYaml`, so the YAML half is the one a
# manifest gets). The 25 characters are every `isspace()` character but the four ASCII
# ones: the six controls, U+0085, U+2028, U+2029, and the 16 Unicode spaces.
#
# - In a RENDERED line, the six controls fail the render ("control characters are not
#   allowed"). U+0085, U+2028 and U+2029 END THE LINE for the YAML parser, so `k: 1<C>j: 2`
#   is two keys. A Unicode space stays in the scalar (`k: 1<NBSP>` is the string), is an
#   error in the middle of a plain scalar's mapping, and in front of a key makes a
#   different key (`<NBSP>k`).
# - In an UNRENDERED line (a `{{/* */}}` comment, a branch not taken) all 25 are inert:
#   Go's template does not break a line on any of them.
# - Inside an ACTION, outside a comment and a literal, all 25 are a parse error:
#   `{{- if<C>true }}`, `{{<C>if }}`, `{{-<C>if }}` and `{{ if true<C>}}` never render.
# - A quoted literal inside an action (`required "a<NBSP>b" ...`) is legal Go, and the
#   comment `{{/* a<NBSP>b */}}` is legal Go.
#
# THE GATE SPLIT A TEMPLATE WITH `splitlines()`, which breaks on nine of the 25. Go's
# template does not, so a comment holding `<C>terminationGracePeriodSeconds: 35` was
# read as a key on a line of its own: a field Helm never renders satisfied the gate.
# `scan_template` now refuses the file holding any of the nine (the controls and the
# three YAML line breaks), and a Unicode space inside an action that is not a comment
# or a literal. No chart in the estate carries any of the 25 in a template (measured
# over every `chart/templates` file under ~/git/yadgarhq on 2026-12-31).

TEMPLATE_BREAKS = HELM_REFUSED_CONTROLS + YAML_EXTRA_BREAKS

GRACE_BLOCK = """\
      {{- with .Values.terminationGracePeriodSeconds }}
      # 35 = 5 + 25 + 5, and every term is somebody else's number.
      terminationGracePeriodSeconds: {{ . }}
      {{- end }}
"""


def test_a_template_line_break_in_a_comment_cannot_supply_a_field(tmp_path):
    """RED on origin/main: `splitlines()` read the text after the character as a key
    of its own, so a comment Helm never renders gave the pod a grace period."""
    for index, c in enumerate(TEMPLATE_BREAKS):
        root = tmp_path / f"c{index}"
        root.mkdir()
        phantom = f"      {{{{/* a{c}terminationGracePeriodSeconds: 35 # */}}}}\n"
        write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, phantom))
        result = run(root)
        assert result.returncode == 1, (repr(c), result.stdout)
        assert f"U+{ord(c):04X}" in findings_of(result), (repr(c), result.stdout)


def test_a_template_line_break_in_a_rendered_line_refuses_the_chart(tmp_path):
    for index, c in enumerate(TEMPLATE_BREAKS):
        root = tmp_path / f"r{index}"
        root.mkdir()
        text = swap(
            DEPLOYMENT,
            "automountServiceAccountToken: false",
            f"automountServiceAccountToken: false{c}",
        )
        write_chart(root, templates__deployment_yaml=text)
        result = run(root)
        assert result.returncode == 1, (repr(c), result.stdout)
        assert f"U+{ord(c):04X}" in findings_of(result), (repr(c), result.stdout)


def test_a_unicode_space_inside_an_action_refuses_the_chart(tmp_path):
    """RED on origin/main: `\\s` in the action pattern accepted all 16, and Helm
    refuses to parse every one."""
    opener = "{{- with .Values.terminationGracePeriodSeconds }}"
    shapes = (
        ("after the word", lambda c: opener.replace("with ", f"with{c}")),
        ("after the braces", lambda c: opener.replace("{{- ", "{{-" + c)),
        ("before the close", lambda c: opener.replace(" }}", f"{c}}}}}")),
    )
    for index, c in enumerate(UNICODE_SPACES):
        for name, build in shapes:
            root = tmp_path / f"s{index}-{name.split()[0]}-{name.split()[-1]}"
            root.mkdir()
            write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, opener, build(c)))
            result = run(root)
            assert result.returncode == 1, (repr(c), name, result.stdout)
            assert f"U+{ord(c):04X}" in findings_of(result), (repr(c), name, result.stdout)


def test_a_unicode_space_in_a_comment_or_a_literal_is_not_refused(tmp_path):
    """The green beside the red above: Helm renders each of these, so refusing them
    would redden honest charts."""
    for index, c in enumerate(UNICODE_SPACES):
        root = tmp_path / f"g{index}"
        root.mkdir()
        text = swap(
            DEPLOYMENT,
            "      serviceAccountName: {{ .Chart.Name }}\n",
            f"      {{{{/* a{c}b */}}}}\n"
            f"      {{{{- /* a{c}b */ -}}}}\n"
            f"      # a{c}b\n"
            f'      serviceAccountName: {{{{ required "a{c}b" .Chart.Name }}}}\n',
        )
        write_chart(root, templates__deployment_yaml=text)
        result = run(root)
        assert result.returncode == 0, (repr(c), result.stdout)


def test_a_refused_values_file_gives_its_reason_in_the_guard_message(tmp_path):
    """Cosmetic, yaadgaar 623: the guard message said values.yaml "sets" a path to a
    construct the gate does not model, which is false when the whole file is refused."""
    root = tmp_path / "v"
    root.mkdir()
    write_chart(root, values_yaml=swap(VALUES, "replicaCount: 2", "replicaCount: 2\x0b"))
    result = run(root)
    assert result.returncode == 1, result.stdout
    guard = [line for line in findings_of(result).splitlines() if "renders `" in line]
    assert guard, result.stdout
    for line in guard:
        assert "U+000B" in line and "to a construct this gate does not model" not in line, line


# ------------------------------------------------ MULTI-LINE `{{/* */}}` COMMENTS
#
# yaadgaar 1462. MEASURED 2026-12-31 on helm v4.3.3 (`helm template` over a scratch chart).
# Go's template lexes a comment from `{{/*` to the FIRST `*/`, across lines, and renders
# nothing for it. The gate read a template one line at a time, so a key, a `kind:` or a
# block action on a line INSIDE a comment was read as rendered.
#
# - The only comment shapes helm accepts: `{{/*`, or `{{-` plus ONE of space/tab/CR/LF
#   then `/*`; closed by `*/}}`, or `*/` plus ONE of space/tab/CR/LF then `-}}`. Each of
#   `{{ /* */ }}`, `{{/* */ }}`, `{{ /* */}}`, `{{-/* */}}`, `{{-  /* */}}`, `{{/* */  -}}`,
#   `{{/* x */ y */}}`, `{{/*/}}` and an unclosed `{{/*` is a parse error.
# - The FIRST `*/` closes it: `{{/* {{/* x */}} y */}}` renders ` y */}}` as text.
# - `{{- /* */ -}}` trims ALL whitespace (space, tab, CR, LF) either side, newlines
#   included, so `a: 1 # x` + `{{- /*..*/ -}}` + `k: 35` renders `a: 1 # xk: 35`.
# - Inside a literal `{{/*`, `*/}}` and `}}` are text: `{{ "}}" | quote }}` renders.
# - A `/*` inside an action that is not a comment is a parse error.
#
# THE FIX WALKS THE TEMPLATE AS GO'S LEXER DOES (a literal hides a `{{/*`; a comment runs
# to the first `*/`) and STRIPS each comment, trim markers applied, before the line read.
# Per ADR-1898 it REFUSES what the strip drops when a verdict could rest on it: a line
# inside a comment, or glued by a `-}}` trim onto the line before it, that the readers
# took for a key a verdict reads (`READ_KEYS`) or a `kind:`; and a block action that does
# not pair up inside its comment. A spelling Helm refuses is refused too. A prose line
# that only LOOKS like a key (`optimisation:`, which the estate's block comments carry)
# is stripped without a refusal: refusing it reddened 11 of 13 estate charts (measured).

COMMENT_GRACE = (
    "      {{- /*\n"
    "      terminationGracePeriodSeconds: 35\n"
    "      */ -}}\n"
)


def refused_for_comment(result, label):
    assert result.returncode == 1, (label, result.stdout)
    assert "comment" in findings_of(result), (label, result.stdout)


def test_a_key_inside_a_multi_line_comment_cannot_supply_a_field(tmp_path):
    """RED on origin/main (the #1462 reproduction): exit 0, 0 findings."""
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, COMMENT_GRACE),
    )
    refused_for_comment(run(tmp_path), "grace")


def test_every_comment_spelling_with_a_key_inside_is_refused(tmp_path):
    spellings = (
        ("{{/*", "*/}}"),
        ("{{- /*", "*/}}"),
        ("{{/*", "*/ -}}"),
        ("{{-\t/*", "*/\t-}}"),
        ("{{-\n/*", "*/\n-}}"),
    )
    for index, (left, right) in enumerate(spellings):
        root = tmp_path / f"k{index}"
        root.mkdir()
        comment = f"      {left}\n      terminationGracePeriodSeconds: 35\n      {right}\n"
        write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, comment))
        refused_for_comment(run(root), (left, right))


def test_a_key_on_the_closing_line_of_a_comment_is_refused(tmp_path):
    comment = "      {{/*\n      terminationGracePeriodSeconds: 35 */}}\n"
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, comment))
    refused_for_comment(run(tmp_path), "closing line")


def test_a_sequence_item_key_inside_a_comment_is_refused(tmp_path):
    comment = "      {{/*\n      - maxSkew: 1\n      */}}\n"
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(DEPLOYMENT, "      containers:\n", comment + "      containers:\n"),
    )
    refused_for_comment(run(tmp_path), "sequence item")


def test_a_comment_trim_that_joins_a_key_line_to_the_line_before_is_refused(tmp_path):
    """Helm renders `# nothingterminationGracePeriodSeconds: 35`, a YAML comment, so the
    pod has no grace period. RED on origin/main: the key line was read on its own."""
    joined = (
        "      # nothing {{- /* a\n"
        "      b */ -}}\n"
        "      terminationGracePeriodSeconds: 35\n"
    )
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, joined))
    result = run(tmp_path)
    refused_for_comment(result, "joined key")
    assert "trim glues line" in findings_of(result), result.stdout


def test_a_comment_trim_that_joins_only_actions_is_not_refused(tmp_path):
    """The green beside the red above: `{{- end }}`, a comment and `{{- if }}` on three
    lines join into one line of actions, and no key line is glued to anything."""
    site = "      {{- end }}\n      {{- if .Values.topologySpread.enabled }}\n"
    text = swap(DEPLOYMENT, site, "      {{- end }}\n      {{- /* a\n      b */ -}}\n      {{- if .Values.topologySpread.enabled }}\n")
    write_chart(tmp_path, templates__deployment_yaml=text)
    assert run(tmp_path).returncode == 0


def test_a_block_action_that_does_not_pair_up_inside_a_comment_is_refused(tmp_path):
    """A lone `{{ end }}` inside a comment popped a real guard on origin/main; a lone
    opener unbalanced the template. Helm runs neither. Refused (ADR-1898)."""
    for index, inside in enumerate(
        ("{{- end }}", "{{ with .X }}", "{{ else }}", "{{ range .X }}", '{{ define "x" }}', '{{ block "x" . }}', "{{ if a }}{{ end }}{{ end }}")
    ):
        root = tmp_path / f"b{index}"
        root.mkdir()
        comment = f"      {{{{/* {inside} */}}}}\n"
        write_chart(
            root,
            templates__deployment_yaml=swap(DEPLOYMENT, "      containers:\n", comment + "      containers:\n"),
        )
        refused_for_comment(run(root), inside)


def test_a_block_action_inside_a_multi_line_comment_is_refused(tmp_path):
    comment = "      {{/*\n      {{- end }}\n      */}}\n"
    write_chart(
        tmp_path,
        templates__deployment_yaml=swap(DEPLOYMENT, "      containers:\n", comment + "      containers:\n"),
    )
    refused_for_comment(run(tmp_path), "multi-line end")


def test_prose_and_paired_actions_inside_a_comment_are_not_refused(tmp_path):
    """The estate's block comments: prose with a `word:` line, a quoted `{{ if }}` pair,
    an `include`. None changes a verdict, so none is refused."""
    comment = (
        "      {{/*\n"
        "      optimisation:\n"
        "      Note: a `{{- if .Values.x }}` and its `{{- end }}`, then {{ include \"x\" . }}\n"
        "      */}}\n"
    )
    for part in (BASELINE, POLICY):
        root = tmp_path / part
        root.mkdir()
        text = swap(DEPLOYMENT, "      containers:\n", comment + "      containers:\n")
        write_chart(root, templates__deployment_yaml=text)
        assert run(root, part=part).returncode == 0, part


def test_a_key_like_line_inside_a_comment_no_longer_ends_the_prestop_block(tmp_path):
    """The strip, apart from the refusals. A column-0 `note:` inside a comment ended the
    `preStop` block the sleep sits in, so the gate saw no sleep and refused. Helm renders
    no such key. GREEN now; the line changes no verdict, so it is stripped, not refused."""
    comment = "            {{/*\nnote: x\n*/}}\n"
    text = swap(DEPLOYMENT, "            preStop:\n", "            preStop:\n" + comment)
    write_chart(tmp_path, templates__deployment_yaml=text)
    assert run(tmp_path).returncode == 0


VALID_COMMENTS = (
    "{{/* c */}}",
    "{{- /* c */}}",
    "{{/* c */ -}}",
    "{{- /* c */ -}}",
    "{{-\t/* c */\t-}}",
    "{{/**/}}",
    "{{/* c\n      d */}}",
    "{{/* a } b { c */}}",
    "{{/* `quote\" and 'tick */}}",
)


def test_every_comment_spelling_helm_accepts_is_not_refused(tmp_path):
    for index, comment in enumerate(VALID_COMMENTS):
        root = tmp_path / f"v{index}"
        root.mkdir()
        site = "      {{- end }}\n      {{- if .Values.topologySpread.enabled }}\n"
        text = swap(DEPLOYMENT, site, f"      {{{{- end }}}}\n      {comment}\n      {{{{- if .Values.topologySpread.enabled }}}}\n")
        write_chart(root, templates__deployment_yaml=text)
        result = run(root)
        assert result.returncode == 0, (comment, result.stdout)


INVALID_COMMENTS = (
    "{{ /* c */ }}",
    "{{/* c */ }}",
    "{{ /* c */}}",
    "{{-/* c */}}",
    "{{-  /* c */}}",
    "{{/* c */  -}}",
    "{{/* x */ y */}}",
    "{{/*/}}",
    "{{/* unclosed }}",
    "{{ 1 /* c */ }}",
)


def test_a_comment_spelling_helm_refuses_is_refused(tmp_path):
    for index, comment in enumerate(INVALID_COMMENTS):
        root = tmp_path / f"i{index}"
        root.mkdir()
        text = swap(DEPLOYMENT, "      containers:\n", f"      {comment}\n      containers:\n")
        write_chart(root, templates__deployment_yaml=text)
        refused_for_comment(run(root), comment)


def test_an_unterminated_literal_in_an_action_is_refused(tmp_path):
    for index, action in enumerate(('{{ "x }}', "{{ `x }}", "{{ 'x }}", '{{ "x\ny" }}')):
        root = tmp_path / f"u{index}"
        root.mkdir()
        text = swap(DEPLOYMENT, "      containers:\n", f"      # {action}\n      containers:\n")
        write_chart(root, templates__deployment_yaml=text)
        result = run(root)
        assert result.returncode == 1, (action, result.stdout)
        assert "literal" in findings_of(result), (action, result.stdout)


def test_a_comment_opener_inside_a_literal_does_not_start_a_comment(tmp_path):
    """Helm renders `{{ "{{/*" | quote }}` as the text `"{{/*"`. A scan that treats the
    inner `{{/*` as a comment would blank every line to the next `*/`, and refuse a
    chart that has no such `*/` (an unclosed comment)."""
    for index, action in enumerate(
        (
            '{{ "{{/*" | quote }}',
            "{{ `{{/*` | quote }}",
            '{{ "}}" | quote }}',
            '{{ printf "%s}}" "x" | quote }}',
            '{{ "*/}}" | quote }}',
            '{{ "x\\"}}" | quote }}',
        )
    ):
        root = tmp_path / f"l{index}"
        root.mkdir()
        text = swap(
            DEPLOYMENT,
            "  name: {{ .Chart.Name }}\n",
            f"  name: {{{{ .Chart.Name }}}}\n  annotations:\n    note: {action}\n",
        )
        write_chart(root, templates__deployment_yaml=text)
        result = run(root)
        assert result.returncode == 0, (action, result.stdout)


# --- the two kind readers

KIND_COMMENT = "{{/*\nkind: NetworkPolicy\n*/}}\n"


def test_a_kind_line_inside_a_comment_cannot_supply_the_network_policy(tmp_path):
    """RED on origin/main: `declared_kinds` read the line, so the policy half passed a
    chart whose only NetworkPolicy is a comment."""
    write_chart(tmp_path, templates__networkpolicy_yaml=KIND_COMMENT)
    refused_for_comment(run(tmp_path, part=POLICY), "policy half")
    refused_for_comment(run(tmp_path), "baseline half")


def test_a_comment_trim_that_joins_a_kind_line_away_is_refused(tmp_path):
    """Helm renders `x: 1 kind: NetworkPolicy`, which is no top-level kind. RED on
    origin/main: the column-0 line was counted."""
    write_chart(tmp_path, templates__networkpolicy_yaml="x: 1 {{- /* a\nb */ -}}\nkind: NetworkPolicy\n")
    result = run(tmp_path, part=POLICY)
    refused_for_comment(result, "joined kind")
    assert "trim glues line" in findings_of(result), result.stdout


def test_a_second_deployment_kind_inside_a_comment_is_refused_not_dropped(tmp_path):
    """The raw reader counted it as a second Deployment and refused. Stripping must not
    turn that refusal into a pass without saying why (ADR-1898)."""
    write_chart(tmp_path, templates__extra_yaml="{{/*\nkind: Deployment\n*/}}\n")
    for part in (BASELINE, POLICY):
        refused_for_comment(run(tmp_path, part=part), part)


def test_an_indented_deployment_kind_inside_a_comment_is_refused_not_dropped(tmp_path):
    write_chart(tmp_path, templates__extra_yaml="{{/*\n  kind: Deployment\n*/}}\n")
    for part in (BASELINE, POLICY):
        refused_for_comment(run(tmp_path, part=part), part)


def test_a_comment_with_no_key_or_kind_line_in_a_kind_reader_file_is_not_refused(tmp_path):
    prose = "{{/*\nThis file holds the policy.\nIt is off by default.\n*/}}\n"
    write_chart(tmp_path, templates__networkpolicy_yaml=prose + NETWORK_POLICY)
    for part in (BASELINE, POLICY):
        assert run(tmp_path, part=part).returncode == 0, part


def test_a_comment_shape_helm_refuses_in_a_kind_reader_file_is_refused(tmp_path):
    write_chart(tmp_path, templates__networkpolicy_yaml="{{/* c */ }}\n" + NETWORK_POLICY)
    for part in (BASELINE, POLICY):
        refused_for_comment(run(tmp_path, part=part), part)


def test_the_nine_line_breaks_in_a_kind_reader_file_are_refused(tmp_path):
    """The two readers still called `splitlines()` on raw text: a phantom
    `kind: NetworkPolicy` after one of the nine, inside a comment, was counted."""
    for index, c in enumerate(TEMPLATE_BREAKS):
        root = tmp_path / f"n{index}"
        root.mkdir()
        write_chart(
            root, templates__networkpolicy_yaml=f"{{{{/* a{c}kind: NetworkPolicy */}}}}\n"
        )
        result = run(root, part=POLICY)
        assert result.returncode == 1, (repr(c), result.stdout)
        assert f"U+{ord(c):04X}" in findings_of(result), (repr(c), result.stdout)


def test_a_comment_in_a_values_free_chart_without_a_deployment_is_still_judged(tmp_path):
    """A chart with no Deployment and an unreadable template is refused, not skipped."""
    write_chart(
        tmp_path,
        templates__deployment_yaml=None,
        templates__networkpolicy_yaml="{{/* c */ }}\n" + NETWORK_POLICY,
    )
    result = run(tmp_path, part=POLICY)
    assert result.returncode == 1, result.stdout
    assert "comment" in findings_of(result)


def test_a_finding_after_a_multi_line_comment_cites_the_line_a_person_sees(tmp_path):
    """The strip joins and drops lines; `file:line` in a finding must still be the line
    of the original file."""
    comment = "      {{/*\n      one\n      two\n      */}}\n"
    text = swap(DEPLOYMENT, "      automountServiceAccountToken: false\n", comment + "      automountServiceAccountToken: true\n")
    write_chart(tmp_path, templates__deployment_yaml=text)
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    line = next(n for n, l in enumerate(text.splitlines(), 1) if "automountServiceAccountToken: true" in l)
    assert f"deployment.yaml:{line}" in findings_of(result), result.stdout


def test_a_left_trim_joins_the_value_onto_its_key_as_helm_does(tmp_path):
    """Helm renders `terminationGracePeriodSeconds: 35`: `{{-` removes the newline before
    it and ` 35` follows the comment. GREEN. Without the left trim the gate saw an empty
    value and refused an honest chart."""
    joined = "      terminationGracePeriodSeconds:\n      {{- /* c */}} 35\n"
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, joined))
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout


def test_a_kind_line_after_a_comment_on_its_own_line_is_counted_as_a_second_deployment(tmp_path):
    """RED on origin/main: `{{/* c */}}kind: Deployment` starts with `{{`, so the line
    reader never saw the Deployment Helm renders, and the second pod spec went unjudged."""
    write_chart(tmp_path, templates__extra_yaml="{{/* c */}}kind: Deployment\n")
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "2 templates declare `kind: Deployment`" in findings_of(result), result.stdout


def test_an_indented_deployment_kind_after_a_comment_is_unattributed(tmp_path):
    """RED on origin/main: the same line reader skipped the indented kind, so a template
    holding it and no top-level `kind:` fell to `renders no Deployment`."""
    write_chart(tmp_path, templates__extra_yaml="{{/* c */}}  kind: Deployment\n")
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "an indent this gate cannot attribute" in findings_of(result), result.stdout


def test_a_network_policy_kind_after_a_comment_is_counted(tmp_path):
    """The green beside the reds above: Helm renders the NetworkPolicy, so the policy half
    passes. On origin/main it refused a chart that has one."""
    write_chart(
        tmp_path,
        templates__networkpolicy_yaml="{{/* c */}}kind: NetworkPolicy\nmetadata:\n  name: x\n",
    )
    assert run(tmp_path, part=POLICY).returncode == 0


# --- ordinary-action trims that join lines (yaadgaar 1463)
#
# MEASURED 2026-12-31 on helm v4.3.3. A `-}}` or `{{-` on an ordinary action trims every
# space, tab, CR and LF on its side, newlines included, exactly as a comment's does:
#   `# c` + `{{- if .Values.t -}}` + `terminationGracePeriodSeconds: 35`
#       renders `# cterminationGracePeriodSeconds: 35`, a YAML comment;
#   `{{ .Values.x -}}` + `terminationGracePeriodSeconds: 35` renders `VALterminationGracePeriodSeconds: 35`;
#   `{{ if .Values.t -}}` + `  terminationGracePeriodSeconds: 35` loses the key's indent;
#   `terminationGracePeriodSeconds: 35` + `{{- .Values.x }}` renders `terminationGracePeriodSeconds: 35VAL`;
#   `topologySpreadConstraints:` + `{{- toYaml .Values.x | nindent 2 }}` renders the block
#       on the next line, so `nindent` after an empty-valued key is not a join.
# `{{- if }}`, `{{- end }}`, `{{- with }}` and `{{- range }}` on their own lines render
# nothing, so the lines either side of them stay lines. The estate carries many of these.


def refused_for_glue(result, label):
    assert result.returncode == 1, (label, result.stdout)
    assert "trim glues" in findings_of(result), (label, result.stdout)


def not_refused_for_glue(result, label):
    assert "trim glues" not in findings_of(result), (label, result.stdout)


def test_a_right_trim_that_glues_a_key_line_onto_the_line_before_is_refused(tmp_path):
    """RED on origin/main: exit 0. Helm renders `automountServiceAccountToken: falseterminationGracePeriodSeconds: 35`."""
    variants = (
        "{{- with .Values.terminationGracePeriodSeconds -}}",
        "{{ with .Values.terminationGracePeriodSeconds -}}",
        "{{- with .Values.terminationGracePeriodSeconds\t-}}",
        "{{- $g := .Values.terminationGracePeriodSeconds -}}",
        "{{ .Chart.Name -}}",
    )
    for index, opener in enumerate(variants):
        root = tmp_path / f"r{index}"
        root.mkdir()
        block = GRACE_BLOCK.replace("{{- with .Values.terminationGracePeriodSeconds }}", opener)
        block = "".join(line for line in block.splitlines(True) if "# 35 =" not in line)
        write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
        refused_for_glue(run(root), opener)


def test_a_right_trim_that_glues_a_kind_line_is_refused(tmp_path):
    text = "x: 1\n{{- if .Values.enabled -}}\nkind: NetworkPolicy\n{{- end }}\n"
    write_chart(tmp_path, templates__networkpolicy_yaml=text)
    for part in (BASELINE, POLICY):
        refused_for_glue(run(tmp_path, part=part), part)


def test_a_right_trim_that_glues_a_sequence_item_key_is_refused(tmp_path):
    text = swap(DEPLOYMENT, "        - maxSkew:", "        {{ if true -}}\n        - maxSkew:")
    write_chart(tmp_path, templates__deployment_yaml=text)
    refused_for_glue(run(tmp_path), "sequence item")


def test_a_right_trim_across_blank_lines_is_refused(tmp_path):
    block = GRACE_BLOCK.replace(
        "{{- with .Values.terminationGracePeriodSeconds }}",
        "{{- with .Values.terminationGracePeriodSeconds -}}\n\n  \n",
    )
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    refused_for_glue(run(tmp_path), "blank lines")


def test_a_left_trim_that_appends_output_to_a_key_line_is_refused(tmp_path):
    """RED on origin/main. Helm renders `terminationGracePeriodSeconds: 3500` for 00."""
    for index, action in enumerate(("{{- .Values.suffix }}", '{{- include "x" . }}', '{{- "00" }}', "{{- template \"x\" . }}")):
        root = tmp_path / f"l{index}"
        root.mkdir()
        block = GRACE_BLOCK.replace("      {{- end }}\n", f"      {action}\n      {{{{- end }}}}\n")
        write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
        refused_for_glue(run(root), action)


def test_a_right_trim_on_a_key_line_that_pulls_text_up_is_refused(tmp_path):
    block = GRACE_BLOCK.replace("{{ . }}\n", "{{ . -}}\n      # a note\n")
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    refused_for_glue(run(tmp_path), "value then text")


def test_a_chain_of_trimmed_control_actions_that_pulls_text_up_is_refused(tmp_path):
    """`{{- end }}` + `{{- if -}}` + a comment line: the comment text lands on the grace line."""
    text = swap(
        DEPLOYMENT,
        "      {{- if .Values.topologySpread.enabled }}\n",
        "      {{- if .Values.topologySpread.enabled -}}\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    refused_for_glue(run(tmp_path), "chain")


def test_a_non_nindent_output_after_an_empty_key_is_refused(tmp_path):
    text = swap(
        DEPLOYMENT,
        "      topologySpreadConstraints:\n",
        "      topologySpreadConstraints:\n      {{- .Values.x }}\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    refused_for_glue(run(tmp_path), "empty key, output")


def test_an_nindent_after_a_valued_key_is_refused(tmp_path):
    block = GRACE_BLOCK.replace("      {{- end }}\n", "      {{- toYaml .Values.x | nindent 8 }}\n      {{- end }}\n")
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    refused_for_glue(run(tmp_path), "valued key, nindent")


def test_trimmed_control_actions_on_their_own_lines_are_not_refused(tmp_path):
    """The green beside the reds: what the estate writes. `{{- if }}`, `{{- end }}`,
    `{{- with }}`, `{{- else }}` and an assignment on lines of their own join nothing."""
    text = swap(
        DEPLOYMENT,
        "      automountServiceAccountToken: false\n",
        "      automountServiceAccountToken: false\n      {{- $n := .Chart.Name }}\n      {{- if .Values.a }}\n      {{- else }}\n      {{- end }}\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    result = run(tmp_path)
    not_refused_for_glue(result, "controls")
    assert result.returncode == 0, result.stdout


def test_a_right_trim_that_lands_on_prose_or_an_action_is_not_refused(tmp_path):
    """A `-}}` that glues a line the verdicts never read is a prose join (the estate has
    them), and a trim that lands on another action joins only actions."""
    text = swap(
        DEPLOYMENT,
        "      containers:\n",
        "      {{- if .Values.a -}}\n      {{- end -}}\n      containers:\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    not_refused_for_glue(run(tmp_path), "prose")
    prose = swap(DEPLOYMENT, "      containers:\n", "      {{ if .Values.a -}}\n      optimisation: x\n      {{- end }}\n      containers:\n")
    root = tmp_path / "p"
    root.mkdir()
    write_chart(root, templates__deployment_yaml=prose)
    not_refused_for_glue(run(root), "prose line")


def test_nindent_after_an_empty_key_is_not_a_join(tmp_path):
    """The estate's `toYaml ... | nindent N` under an empty-valued key."""
    text = swap(
        DEPLOYMENT,
        "      topologySpreadConstraints:\n",
        "      topologySpreadConstraints:\n      {{- toYaml .Values.x | nindent 8 }}\n      #\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    not_refused_for_glue(run(tmp_path), "nindent")


# --- same-line trims that change a read key's value (yaadgaar 1464)
#
# MEASURED 2026-12-31 on helm v4.3.3, a trim that crosses no newline still removes the
# blanks on its side and so changes the line the readers see (`x: 35`):
#   `a: 35 {{- .Values.x }}`          renders `a: 3535`;
#   `b: {{ .Values.x -}} # c`         renders `b: 35# c`, no longer a YAML comment;
#   `c:   {{- .Values.x }}`           renders `c:35`, no longer a key with a value;
#   `d: {{ .Values.x }}  {{- .Values.x }}` renders `d: 3535`;
#   `e: {{ if true -}}   35 {{- end }}` renders `e: 35` (whitespace only);
#   `h: 35 # n {{- .Values.x }}`      renders `h: 35 # n35`.
# On a line a verdict reads (READ_KEYS key or `kind:`) every one is refused: the readers
# see the line before the trim, and ADR-1898 says a shape they do not model is refused.


def refused_for_same_line(result, label):
    assert result.returncode == 1, (label, result.stdout)
    assert "same-line trim" in findings_of(result), (label, result.stdout)


def not_refused_for_same_line(result, label):
    assert "same-line trim" not in findings_of(result), (label, result.stdout)


SAME_LINE_VALUES = (
    "35 {{- .Values.suffix }}",
    "{{ . }}  {{- .Values.suffix }}",
    "{{ . -}}  {{ .Values.suffix }}",
    "{{ . -}} # c",
    "{{ if true -}}   35 {{- end }}",
    "35 # n {{- .Values.suffix }}",
    "35 {{- if true }}{{- end }}",
)


def test_a_same_line_trim_on_a_read_key_is_refused(tmp_path):
    """RED on origin/main: exit 0 for each. Helm renders a different value."""
    for index, value in enumerate(SAME_LINE_VALUES):
        root = tmp_path / f"v{index}"
        root.mkdir()
        block = GRACE_BLOCK.replace("{{ . }}\n", value + "\n")
        write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
        refused_for_same_line(run(root), value)


def test_a_same_line_trim_that_eats_the_blank_after_the_colon_is_refused(tmp_path):
    block = GRACE_BLOCK.replace("terminationGracePeriodSeconds: {{ . }}", "terminationGracePeriodSeconds:   {{- . }}")
    write_chart(tmp_path, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    refused_for_same_line(run(tmp_path), "colon")


def test_a_same_line_trim_on_a_sequence_item_key_is_refused(tmp_path):
    text = swap(
        DEPLOYMENT,
        "        - maxSkew: {{ .Values.topologySpread.maxSkew }}",
        "        - maxSkew: {{ .Values.topologySpread.maxSkew }} {{- .Values.suffix }}",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    refused_for_same_line(run(tmp_path), "sequence item")


def test_a_same_line_trim_on_a_kind_line_is_refused(tmp_path):
    text = "kind: NetworkPolicy # one {{- .Values.suffix }}\nmetadata:\n  name: x\n"
    write_chart(tmp_path, templates__networkpolicy_yaml=text)
    for part in (BASELINE, POLICY):
        refused_for_same_line(run(tmp_path, part=part), part)


def test_a_same_line_trim_on_a_line_no_verdict_reads_is_not_refused(tmp_path):
    """The green beside the reds: prose keys carry trims in the estate, and a trim that
    has no blank to remove changes nothing."""
    text = swap(
        DEPLOYMENT,
        "      containers:\n",
        "      optimisation: x {{- .Values.suffix }}\n      containers:\n",
    )
    write_chart(tmp_path, templates__deployment_yaml=text)
    not_refused_for_same_line(run(tmp_path), "prose key")
    root = tmp_path / "adjacent"
    root.mkdir()
    block = GRACE_BLOCK.replace("{{ . }}\n", "{{ . }}{{- .Values.suffix }}\n")
    write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    not_refused_for_same_line(run(root), "nothing to trim")
    root = tmp_path / "after"
    root.mkdir()
    block = GRACE_BLOCK.replace("{{ . }}\n", "{{ . -}}# c\n")
    write_chart(root, templates__deployment_yaml=swap(DEPLOYMENT, GRACE_BLOCK, block))
    not_refused_for_same_line(run(root), "nothing after the trim")


def test_a_trim_that_crosses_no_newline_but_trims_no_blank_is_not_refused(tmp_path):
    """The estate's own shape stays green: no trim on the grace line at all."""
    write_chart(tmp_path)
    result = run(tmp_path)
    not_refused_for_same_line(result, "baseline")
    assert result.returncode == 0, result.stdout


# --- an action after the kind value on a `kind:` line (yaadgaar 1465)
#
# MEASURED 2026-12-31 on helm v4.3.3, with no trim at all:
#   `kind: Deployment {{ .Values.x }}` with x="" renders `kind: Deployment `, a Deployment;
#   `kind: Deployment{{ .Values.y }}` with y="" renders `kind: Deployment`, a Deployment;
#   `kind: {{ .Values.k }}` with k=Pod renders `kind: Pod`.
# `KIND_LINE` matches none of them, so `declared_kinds` read no declarer: a second
# Deployment beside the judged one was never counted, and a NetworkPolicy declared this
# way read as no policy. ADR-1898: a shape the reader does not model is refused.


def refused_for_kind_action(result, label):
    assert result.returncode == 1, (label, result.stdout)
    assert "an action after the kind value" in findings_of(result), (label, result.stdout)


def not_refused_for_kind_action(result, label):
    assert "an action after the kind value" not in findings_of(result), (label, result.stdout)


KIND_ACTION_LINES = (
    "kind: Deployment {{ .Values.x }}",
    "kind: Deployment{{ .Values.x }}",
    'kind: "Deployment" {{ .Values.x }}',
    "kind: {{ .Values.k }}",
    "kind: Deployment {{ .Values.x }} # c",
)


def test_an_action_after_the_kind_value_on_a_second_deployment_is_refused(tmp_path):
    """RED on origin/main: exit 0 for both halves. The second Deployment is never read."""
    for index, line in enumerate(KIND_ACTION_LINES):
        root = tmp_path / f"v{index}"
        root.mkdir()
        write_chart(root, templates__extra_yaml=f"apiVersion: apps/v1\n{line}\nmetadata:\n  name: x\n")
        for part in (BASELINE, POLICY):
            refused_for_kind_action(run(root, part=part), (line, part))


def test_an_action_after_the_kind_value_on_a_policy_is_refused_with_its_own_finding(tmp_path):
    """Before: refused as `declares no NetworkPolicy`, which names the wrong cause."""
    text = NETWORK_POLICY.replace("kind: NetworkPolicy", "kind: NetworkPolicy {{ .Values.x }}")
    write_chart(tmp_path, templates__networkpolicy_yaml=text)
    for part in (BASELINE, POLICY):
        refused_for_kind_action(run(tmp_path, part=part), part)


def test_an_action_after_the_kind_value_on_the_only_deployment_is_refused_with_its_own_finding(tmp_path):
    text = DEPLOYMENT.replace("kind: Deployment", "kind: Deployment {{ .Values.x }}", 1)
    write_chart(tmp_path, templates__deployment_yaml=text)
    refused_for_kind_action(run(tmp_path), "only deployment")


def test_a_kind_line_an_action_does_not_reach_is_not_refused(tmp_path):
    """The greens beside the reds: a nested `kind:` carries an action in the estate, a
    comment is not rendered, a `{{/* */}}` comment renders nothing, and a trailing
    YAML comment holding an action is a comment."""
    cases = {
        "indented": "spec:\n  scaleTargetRef:\n    kind: {{ .Values.k }}\n",
        "comment line": "# kind: Deployment {{ .Values.x }}\n",
        "template comment": "kind: ConfigMap {{/* note */}}\n",
        "yaml comment": "kind: ConfigMap # {{ .Values.x }}\n",
        "plain": "kind: ConfigMap\n",
        "other key": "kinds: {{ .Values.k }}\n",
        "no action": "kind: Config Map\n",
    }
    for index, (label, body) in enumerate(cases.items()):
        root = tmp_path / f"g{index}"
        root.mkdir()
        write_chart(root, templates__extra_yaml=f"apiVersion: v1\n{body}")
        for part in (BASELINE, POLICY):
            not_refused_for_kind_action(run(root, part=part), (label, part))
    base = tmp_path / "base"
    base.mkdir()
    write_chart(base)
    assert run(base).returncode == 0


# --- an action after the value on an INDENTED `kind:` line (yaadgaar 1472)
#
# `INDENTED_DEPLOYMENT_LINE` feeds `unattributed_deployments`: a document with no
# column-0 `kind:` and an indented `kind: Deployment` is refused, never skipped. An
# action after the value (`  kind: Deployment {{ .Values.x }}`) renders a Deployment
# for an empty `x` (measured on helm v4.3.3, yaadgaar 1465) but the regex did not match
# it, so that document dropped to "renders no Deployment" in silence. ADR-1898.

INDENTED_KIND_ACTION_LINES = (
    "  kind: Deployment {{ .Values.x }}",
    "  kind: Deployment{{ .Values.x }}",
    '  kind: "Deployment" {{ .Values.x }}',
    "  kind: {{ .Values.k }}",
    "  kind: Deployment {{ .Values.x }} # c",
)


def indented_kind_document(line):
    return f"{{{{- if .Values.enabled }}}}\n  apiVersion: apps/v1\n{line}\n  metadata:\n    name: chart\n{{{{- end }}}}\n"


def test_an_action_after_an_indented_kind_value_with_no_top_level_kind_is_refused(tmp_path):
    """RED on origin/main: the document is skipped as "renders no Deployment"."""
    for index, line in enumerate(INDENTED_KIND_ACTION_LINES):
        root = tmp_path / f"v{index}"
        root.mkdir()
        write_chart(root, templates__deployment_yaml=indented_kind_document(line))
        for part in (BASELINE, POLICY):
            result = run(root, part=part)
            assert result.returncode == 1, (line, part, result.stdout)
            assert "renders no Deployment" not in result.stdout, (line, part)
            assert "at an indent this gate cannot attribute" in findings_of(result), (line, part, result.stdout)


def test_an_indented_kind_action_in_a_later_document_with_no_top_level_kind_is_refused(tmp_path):
    write_chart(
        tmp_path,
        templates__hpa_yaml=HPA + "---\n" + indented_kind_document(INDENTED_KIND_ACTION_LINES[0]),
    )
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "at an indent this gate cannot attribute" in findings_of(result), result.stdout


def test_an_indented_kind_a_document_attributes_or_that_is_no_action_is_not_refused(tmp_path):
    """The greens: a nested `kind:` under a column-0 `kind:` (the HPA shape), a plain
    other kind, a YAML comment holding an action, a `{{/* */}}` comment, a comment line."""
    cases = {
        "under a top-level kind": "kind: ConfigMap\nspec:\n  kind: {{ .Values.k }}\n",
        "plain other kind": "  kind: ConfigMap\n",
        "yaml comment": "  kind: ConfigMap # {{ .Values.x }}\n",
        "template comment": "  kind: ConfigMap {{/* note */}}\n",
        "comment line": "  # kind: Deployment {{ .Values.x }}\n",
        "other key": "  kinds: {{ .Values.k }}\n",
        "no action": "  kind: Config Map\n",
    }
    for index, (label, body) in enumerate(cases.items()):
        root = tmp_path / f"g{index}"
        root.mkdir()
        write_chart(root, templates__extra_yaml=f"apiVersion: v1\n{body}")
        for part in (BASELINE, POLICY):
            result = run(root, part=part)
            assert "cannot attribute" not in result.stdout, (label, part, result.stdout)
