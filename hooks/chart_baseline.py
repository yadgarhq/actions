#!/usr/bin/env python3
"""Ledger 511 — every module chart carries the four baseline fields, with the rule rather than the number.

TWO PUBLISHED HOOKS LIVE IN THIS FILE, SPLIT BY ADR-0685 (ledger 911). `--part
chart-baseline` asserts the three fields that are properties of the chart's own pod
spec; `--part chart-network-policy` asserts the fourth, that a template declares
`kind: NetworkPolicy`. The field set did not change and neither did any assertion —
what changed is that a repository adopts each half separately. `Part` carries the
reasoning, the floors and the sentence each half prints about its own scope; read it
before changing either.

`docs/plans/chart-hardening.md` asked whether ledger 511 is one shared chart
decision or N local fixes, priced a shared chart library, and refused it: a new
repository, a publish pipeline, a `dependencies:` stanza and a version bump per
chart per change, against roughly twelve duplicated lines in six charts. Its
answer was "a shared pre-commit gate, NOT a shared chart library", and this file
is that gate. The library would also add a THIRD clock to a delivery path that
already lands a chart from the module repo at HEAD and an image by digest from
`argocd/versions/` — the plan's sharpest argument and the one a reader is most
likely to skip. (That was the delivery path when the plan was written. ADR-0786
replaced it with image digests pinned in the parent chart, and ADR-0848 retired
the `versions/` writes.)

WHY PUBLISHED RATHER THAN COPIED (ledger 648). The ADR-0569 gate lived as five
md5-identical `repo: local` copies, and those five copies only ever checked the
five repositories that already passed; publishing it let one sweep reach the
seven that never had it, and that sweep found real violations. A published hook
is one artefact. A copied one is drift waiting to happen.

THE FOUR FIELDS ARE THE PLAN'S, AND NOTHING ELSE IS HERE — across both halves. The plan adopted
`terminationGracePeriodSeconds`, `topologySpreadConstraints`, a dedicated
ServiceAccount and a NetworkPolicy; it DECLINED `livenessProbe`, `startupProbe`,
`preStop`, `strategy`, `minReadySeconds` and `affinity`, each with its own
argument. A gate that checked one of the six would enforce a decision the plan
refused, so the field set is closed and adding to it needs the plan to change
first.

THE GATE READS TWO FILES PER CHART, and that is forced rather than chosen. No
module template's NON-COMMENT line sets `35` or `ScheduleAnyway` as a literal:
every value arrives through `.Values.*`, so the template carries the KEY and
`values.yaml` carries the NUMBER, and an assertion against either alone is
fail-open. A template setting
`terminationGracePeriodSeconds: {{ . }}` under `{{- with .Values.terminationGracePeriodSeconds }}`
renders NOTHING when the value is absent, `0` or `false` — the template's own
comment says so — and a chart can keep every `topologySpreadConstraints` line and
flip `topologySpread.enabled: false` to render no constraint at all. So each
assertion is a pair, and every resolution has THREE outcomes rather than two:
resolved-and-good, resolved-and-bad, and UNRESOLVABLE, which is red. A gate whose
parse failure is spelled the same way as a pass is the second failure mode this
estate keeps shipping.

LEDGER 897 CLOSED NINE FALSE REFUSALS AND TWO FAIL-OPENS in this file, and the
detail of each sits beside the code that fixes it — `GUARD_ON` and the four guard
states, `Guard`, `unwrap_action`, `prestop_sleep`, and `declared_kinds`. What is
worth stating here is the SHAPE they shared, because it is one defect wearing nine
faces: this gate modelled a narrower Helm than the estate writes, and spelled
"I cannot read this" the same way it spelled "the chart is wrong".

`values.raw()` collapsed the `NOT_MODELLED` sentinel to the same `None` absence
returns, so a guard check could not tell a mapping, an anchor, an alias, a
sequence or a template expression from a deleted key, and printed "values.yaml
leaves it off" about keys `values.yaml` plainly sets. `{{- with .Values.X }}` over
a MAPPING — the commonest Helm guard idiom — was invisible for the same reason,
since `scan_values` recorded only scalars. `resolve` accepted `{{ .Values.x }}`
verbatim and refused the estate's own endorsed `required "…" .Values.x` (50 uses)
and `| quote` (113). `{{- else }}` was neither an opener nor an `end`, so the
if-condition's guard propagated into the arm that actually renders, invisibly to
`template.balanced`. And a guard whose condition this gate could not read was
DROPPED rather than refused, which reads every key inside it as unconditional.

A FALSE REFUSAL IS THE WORST FAILURE A GATE HAS, and not as a matter of taste:
it reddens honest work and gets the gate switched off, which bypasses the whole
gate rather than the one case (ADR-0679's `alternatives` rejects the opposite
view by name). This file's own first revision reported "sets no `maxSkew`" against
all seven correct charts. So every fix here is proved by a PAIR on one tree — the
legitimate shape passes, and a broken variant of that same shape still refuses —
and `scripts/tests/test_chart_baseline.py` carries both halves of each.

THE GRACE PERIOD IS ASSERTED AS A RULE, NEVER AS THE LITERAL 35 (ADR-0601,
ADR-0602). All seven module charts ship 35 today, and `chart-hardening.md` still
recommends 30 — the plan is stale on this point and the ADR is not. The rule is
`terminationGracePeriodSeconds >= DRAIN_BUDGET + EXIT_MARGIN + the preStop sleep`:
25 + 5 + 5 = 35, which is what those charts ship, derived rather than copied.
ADR-0602 names the only direction that breaks the bound — a chart going UNDER —
so a chart raising the grace period is never a finding, and a chart raising its
preStop sleep without raising the grace period is. A flat `>= 30` would pass a
chart with a 5s preStop and a 32s grace, leaving 27s for a 25s drain plus a 5s
exit: under the bound, and green. Pinning 35 would redden the first chart that
legitimately lengthens its sleep.

THE TWO NUMBERS ARE LITERALS HERE, deliberately (ADR-0573, and ADR-0601's
`alternatives` rejects the alternative by name). `DRAIN_BUDGET` is
`Duration::from_secs(25)` in `yadgarhq/lifecycle`'s `src/drain.rs`, and the 5
seconds are the slack that constant's docstring reserves to log and exit. This
gate does NOT read that repository: the estate has exactly one mechanism for
asserting a chart against a constant, `include_str!` in the owning repository's
own `tests/assembly.rs`, and it is repo-local by construction. A pre-commit hook
performing a network read to check a bound would be worse than the bound being
written twice.

`ScheduleAnyway` IS REQUIRED, AND `DoNotSchedule` IS THE FINDING. Measured on the
reference cluster: three kind nodes, the control plane tainted
`node-role.kubernetes.io/control-plane:NoSchedule`, so two schedulable nodes for
two replicas. `maxSurge: 1` puts three pods on those two nodes for the length of
a roll, a skew of 2 against `maxSkew: 1`; a required constraint leaves the surge
pod Pending and, with `maxUnavailable: 0`, the rollout neither proceeds nor
fails. It hangs, with no error — D68's failure mode wearing another field's name.
A hard spread constraint on a two-node cluster causes the outage it exists to
prevent, so the strength is part of the baseline and not a preference.

THE TWO `enabled` KEYS ARE NOT ONE RULE, and a reader will otherwise read them as
one. `topologySpread.enabled` MUST be true: a spread constraint needs no CRD,
installs on a bare cluster, and has nothing to fail, so D80's fail-closed arm
does not reach it. `networkPolicy.enabled` may be — and in all six charts that
have one, is — FALSE: a module chart must stay installable on a bare cluster, so
whether the policy is switched ON is the reference deployment's business and not
the chart's. This gate therefore demands that the TEMPLATE and the KEYS exist,
never that the policy is enabled. Demanding `true` would refuse the design D80
chose.

WHAT IS KEYED ON A FACT RATHER THAN A FILENAME — now including the pod spec. The
ServiceAccount and NetworkPolicy checks ask whether any file under `templates/`
DECLARES `kind: ServiceAccount` / `kind: NetworkPolicy`, not whether a file of a
particular name exists. A rename is then not an exemption, which is the property
`certificate_usages.py` bought by deleting its issuer allowlist. The DEPLOYMENT
was the exception and is no longer (ledger 897): it was read from
`templates/deployment.yaml` while the kind scan covered all of `templates/`, so a
chart whose workload sat elsewhere was judged against whatever held that path.
Two templates declaring `kind: Deployment` is the case that is refused now, with
one accurate message rather than four false ones.

`gateway` HAS NO NetworkPolicy IN ITS CHART, AND THAT IS WHY THIS GATE IS TWO
(ADR-0685, ledger 911). Its ingress source is the Envoy Gateway data plane in
`envoy-gateway-system`, selected by `gateway.envoyproxy.io/*` labels, and a module
chart validated against one ingress implementation is D80's first bullet — "a service
chart that reads, requires, or is validated against a resource owned by one ingress
implementation". So that policy ships in `yadgarhq/deploy` as
`infra/network-policies/gateway-ingress.yaml`, and `gateway`'s chart is CORRECT in not
carrying one. ADR-0584 forbids adopting a gate in a repository it hard-fails, so the
single four-field gate cost `gateway` the three assertions it does satisfy in order to
report the one it never will. Splitting the gate is what returns them, with no
exemption anywhere — see `Part`.

MEASURED 2026-09-14 against `origin/main` of the seven module repositories:
`chart-baseline` passes all SEVEN at 29 assertions each, `chart-network-policy` passes
six at 1 and refuses `gateway`. 29 + 1 = 30 is what the single gate evaluated per chart
before the split, on every one of the seven, which is the measurement that says the
fourth assertion MOVED rather than being dropped (ADR-0645). `project` declared no
ServiceAccount when this gate was published and now does (ledger 894). Dated
observations, not this file's standing claim about anybody's tree (ledger 847).

ADOPTION IS PER REPOSITORY AND IS NOT AUTOMATIC (ADR-0577, ADR-0607), and
ADR-0584 forbids adopting a gate in a repository it hard-fails. Two consequences
worth stating. A library repository with no chart — `dial`, `lifecycle` — does not
reference this hook: the gate REFUSES a tree carrying no `Chart.yaml` rather than
passing it, the way `boot_reads_watched.py` refuses a repository with no
`src/rotate.rs`, because a tree with nothing to judge must not report a green
tick. And `yadgarhq/actions` does not reference it either — this repository holds
no chart — so what gates this file on every commit is `pytest-scripts`, not the
hook itself.

THREE WAYS TO GO BLIND, EACH CHECKED IN EACH HALF, and no one check sees all of them.
Splitting a gate multiplies this risk rather than moving it: a half able to report
success having examined nothing reintroduces ledger 715's class on whichever side is
weaker, so all three are evaluated per part against that part's own numbers and the
suite fires each of the three in BOTH halves. (Ledger 715's
`MINIMUM_SITES=2`, and `certificate_usages.py`'s pair, extended by one). `MINIMUM_CHARTS`
catches the walk finding nothing at all — a `chart/` to `charts/` rename, a
restructured repository. The assertions floor catches every chart turning into
something this gate does not judge AT ONCE, which is what a broken
`kind: Deployment` detection used to look like before this file's own regex
carried that defect: the chart count stays 7 while the number of assertions
evaluated drops to 0. Neither catches a THIRD way: some charts judged, others not,
in the same tree — the total assertions stay well above the floor because the
judged charts carry it, and the tree reports "N charts, N-1 judged" with exit 0.
So a chart's `judged` flag is checked against the chart count directly: every
discovered chart must be judged, or the run is red. All three are floors rather
than the current counts, because adding a module is a legitimate change and must
not redden. All three counts are in the running half's own success line.

`language: script` AND STDLIB ONLY, the reason eight hooks in
`.pre-commit-hooks.yaml` already carry: `language: python` makes pre-commit
pip-install this repository, which is not a package, and the failure surfaces in
the CONSUMING repository where nothing explains it. So the YAML scan is
hand-written, and `scripts/tests/test_chart_baseline.py` asserts it against
PyYAML over a corpus carrying the traps the real files contain — the differential
test `certificate_usages.py` uses for the same reason. A hand scan that quietly
disagrees with YAML is a gate that judges something other than the chart.

WHAT THIS DOES NOT CHECK, stated so nobody mistakes it for covered. Whether the
keys sit on the right object: the templates are Go templates, not YAML, so this
scan requires the file to declare `kind: Deployment` and then matches keys at any
indentation within it. `helm lint --strict` and `helm template` — the `helm-lint`
hook beside this one — are what judge the rendered shape. It also does not check
that the NetworkPolicy admits the right callers; that is per-module by
construction and there is no shared shape to extract.

RUN IT AGAINST A TREE THIS REPOSITORY DOES NOT CONTAIN with `--root`, the way
`no_test_skips.py` is swept across the estate:

    git clone --depth 1 git@github.com:yadgarhq/<repo>.git <tree>
    python3 hooks/chart_baseline.py --root <tree> --part chart-baseline --report
    python3 hooks/chart_baseline.py --root <tree> --part chart-network-policy --report

Each half is its own run, because `--part` has no default.
"""

from __future__ import annotations

import argparse
import re
import sys
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

# `yadgarhq/lifecycle`'s `src/drain.rs`: `DRAIN_BUDGET` is
# `Duration::from_secs(25)` and its docstring reserves five seconds to log and
# exit. Literals, not a cross-repository read — see the module docstring.
DRAIN_BUDGET_SECONDS = 25
EXIT_MARGIN_SECONDS = 5

REQUIRED_WHEN_UNSATISFIABLE = "ScheduleAnyway"

# Floors, not current counts, and EACH HALF CARRIES ITS OWN (ledger 911). They are
# both 1 in both halves today and that is a coincidence of arithmetic rather than a
# shared constant: `chart-baseline` evaluates 29 assertions per conforming chart and
# `chart-network-policy` exactly 1, so a shared number would have to be the smaller of
# the two and would stop bounding the larger. A floor is what a half must clear to be
# allowed to report success, so it belongs to the half. See `Part` and the module
# docstring.
MINIMUM_CHARTS = 1
MINIMUM_ASSERTIONS = 1
MINIMUM_POLICY_CHARTS = 1
MINIMUM_POLICY_ASSERTIONS = 1

# Directories a chart never lives in. `charts/` is helm's vendored-subchart
# directory: a dependency's copy is not this repository's chart to judge.
PRUNED_DIRECTORIES = frozenset(
    {".git", "charts", "node_modules", "target", ".venv", "vendor"}
)

# A scalar this scanner will not claim to have read. Distinct from absence, so a
# lookup can tell "no such key" from "a key whose value I do not model".
NOT_MODELLED = object()

# The absence sentinel. `None` cannot serve: it is also what `raw()` returns for a
# key it declines to model, and collapsing the two is the ledger 897 defect below.
ABSENT = object()

# THE FOUR STATES A GUARD CAN BE IN (ledger 897), and the reason they are four.
# The shipped gate asked `is_truthy(values.raw(guard))` and got False for all of
# them, so an anchor (`&grace 35`), an alias (`*grace`), a sequence, an unquoted
# template expression in `values.yaml` and a genuinely deleted key ALL printed
# "values.yaml leaves it off" — accurate for exactly one of the five. The exit code
# was right every time; the message was false four times out of five, which is the
# failure mode this file's own docstring warns about in the opposite direction.
#
# THE MECHANISM, because the sentinel above was added for precisely this and never
# reached it: `Values.raw()` returns None for a NOT_MODELLED entry, which is the
# same None it returns for a key that is not there. Every caller compared against
# None, so the distinction the sentinel exists to carry was discarded one line
# after it was read. `judge_grace`'s dedicated "cannot be resolved" branch was
# therefore unreachable for every real chart — the guard fails first and returns.
#
# A gate must distinguish "the path is absent" from "the path is not a scalar I
# model". Both are red; only one of them is a statement about the chart.
GUARD_ON = "on"
GUARD_OFF = "off"
GUARD_ABSENT = "absent"
GUARD_UNMODELLED = "unmodelled"

# `as_boolean` (yaadgaar 614): the YAML 1.1 bool words in their exact three spellings,
# as Helm reads them, and nothing else. `y` and `n` are left out on purpose: the gate
# only ever tightened (ADR-1898), and it refused them before this set existed.
# The sibling set `YAML_FALSE_WORDS` below lists `n` and `N`, and the two differ on
# purpose (yaadgaar 1469, ruled by Max 2026-12-31): `as_boolean` REFUSES `y`, `Y`, `n`
# and `N` (fail-closed, ADR-1898), while `is_truthy` reads `n` and `N` as false.
# Do not unify the sets without a reviewed change; the pinning test fails if you do.
YAML_BOOLEAN_TRUE = frozenset({"true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"})
YAML_BOOLEAN_FALSE = frozenset(
    {"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"}
)
# A guard's truth (yaadgaar 611): YAML 1.1 words in their exact spellings only, the
# integer zero in each base, and the float form, as the resolver Helm uses reads
# them. `is_truthy` is the only reader.
# This set lists `n` and `N`; `YAML_BOOLEAN_FALSE` above does not, and `as_boolean`
# refuses `n` (fail-closed, ADR-1898). The difference is deliberate (yaadgaar 1469):
# `is_truthy` has no refusal path, so a guard spelled `n` reads as off here.
YAML_FALSE_WORDS = frozenset(
    {"n", "N", "no", "No", "NO", "false", "False", "FALSE", "off", "Off", "OFF"}
)
YAML_NULL_WORDS = frozenset({"~", "null", "Null", "NULL"})
# WHITESPACE AS HELM READS IT (yaadgaar 616). Measured 2026-11-04 on helm v4.3.0 and
# v3.18.4, identical, for every character `str.isspace()` accepts; the table is in
# `scripts/tests/test_chart_baseline.py`. YAML strips only its two blanks. It breaks a
# line on U+0085, U+2028 and U+2029, as `splitlines()` does. It refuses a whole file
# holding one of the controls. Every other `isspace()` character (`unicode_space`) is
# kept IN the scalar: `x: 0<NBSP>` is the string "0\u00a0", not 0.
YAML_BLANKS = " \t"
YAML_LINE_BREAKS = "\n\r\x85\u2028\u2029"
HELM_REFUSED_CONTROLS = "\x0b\x0c\x1c\x1d\x1e\x1f"
YAML_INTEGER_ZERO = re.compile(r"[-+]?0(?:[xXoObB]0+|0*)")
YAML_FLOAT = re.compile(r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?")
GO_FLOAT_UNDERSCORE = re.compile(r"(?<![0-9])_|_(?![0-9])")

KEY_LINE = re.compile(r"^(?P<indent>[ ]*)(?P<key>[A-Za-z0-9_.\-]+):(?P<rest>.*)$")
# `certificate_usages.py`'s `CERTIFICATE_KIND` carries the comment recording what
# anchoring this on `$` alone cost, three times, one level further down each time
# (ledger 720, actions#63). This gate shipped the same defect on its own first
# publication: `kind: NetworkPolicy  # one ingress policy` and
# `kind: "NetworkPolicy"` both went unrecognised (a false refusal), and worse,
# `kind: Deployment  # the workload` went unrecognised too — which is a chart this
# gate never judges, silently, since the assertions floor cannot see one chart in
# a many-chart tree going dark while the rest still pass. Tolerating leading
# space, an optional quote and a trailing comment closes all three.
#
# yaadgaar 1257 — THE LINE MUST START AT COLUMN 0. The object's kind is the document's
# top-level key. An indented `kind:` is a nested field: an HPA's block-style
# `scaleTargetRef:` holds `    kind: Deployment`, and reading it as a declaration
# counted the HPA as a second Deployment and refused the chart. Anchoring on column 0
# drops that false refusal and nothing else: two real top-level Deployments are still
# two. `declared_kinds` therefore matches the raw line, not the stripped one.
KIND_LINE = re.compile(
    r"^kind:\s*[\"']?(?P<kind>[A-Za-z][A-Za-z0-9]*)[\"']?\s*(?:#.*)?$"
)
# yaadgaar 1257 follow-up. The loose, indent-tolerant Deployment match, kept ONLY to
# refuse a file whose sole `kind: Deployment` is indented and has no column-0 `kind:`
# at all (see `unattributed_deployments`). It never counts a declarer.
INDENTED_DEPLOYMENT_LINE = re.compile(
    r"^\s+kind:\s*[\"']?Deployment[\"']?\s*(?:#.*)?$"
)
# yaadgaar 1472. An INDENTED `kind:` line with an action after the key that
# `INDENTED_DEPLOYMENT_LINE` does not match: `  kind: Deployment {{ .x }}` renders a
# Deployment for an empty `x`, `  kind: {{ .k }}` renders any kind. See
# `indented_kind_action`, which `unattributed_deployments` reads beside it.
INDENTED_KIND_LINE = re.compile(
    r"^\s+kind:\s*[\"']?[A-Za-z][A-Za-z0-9]*[\"']?\s*(?:#.*)?$"
)
# yaadgaar 1465. A column-0 `kind:` line `KIND_LINE` does not match because a `{{ }}` action
# sits after the key. MEASURED on helm v4.3.3 with no trim: `kind: Deployment {{ .x }}`
# renders `kind: Deployment ` for an empty `.x`, and `kind: {{ .k }}` renders any kind.
# `declared_kinds` read none of them, so a second Deployment, or a NetworkPolicy, went
# unseen. See `unreadable_kind_lines`, which refuses them.
KIND_KEY_LINE = re.compile(r"^kind:")
TEMPLATE_ACTION = re.compile(r"\{\{-?\s*(?P<word>[a-z]+)\b(?P<arg>[^}]*?)-?\}\}")
VALUES_REFERENCE = re.compile(r"^\.Values\.(?P<path>[A-Za-z0-9_.]+)$")
SEQUENCE_ITEM = re.compile(r"^(?P<indent>[ ]*)-[ ]")
TEMPLATE_ACTION_BODY = re.compile(r"^\{\{-?\s*(?P<body>.*?)\s*-?\}\}$", re.DOTALL)
# THE TEMPLATE'S CONTROLS AND SPACES (yaadgaar 623), measured on helm v4.3.3. Go's
# template breaks a line on none of the 25 non-ASCII-blank `isspace()` characters, and
# `splitlines()` breaks on nine: the six controls and U+0085, U+2028, U+2029. Text after
# one was read as a line of its own, so a key inside a comment Helm never renders
# satisfied the gate. Helm refuses a rendered line holding a control and reads the three
# YAML breaks as a line end, so a template holding any of the nine is refused whole.
# Inside an action that is not a comment or a literal, every one of the 25 is a parse
# error, and `\s` in `TEMPLATE_ACTION` accepted them.
TEMPLATE_UNREADABLE_BREAKS = HELM_REFUSED_CONTROLS + "\x85\u2028\u2029"
ACTION_SPAN = re.compile(r"\{\{.*?\}\}", re.DOTALL)
ACTION_COMMENT = re.compile(r"\{\{(?:- )?/\*")
ACTION_LITERAL = re.compile(r"\"(?:\\.|[^\"\\])*\"|`[^`]*`|'(?:\\.|[^'\\])*'", re.DOTALL)
# An operand rooted at the values tree, with or without the `$` that reaches the
# root context from inside a `with` block.
ROOTED_OPERAND = re.compile(r"^\$?\.Values\.(?P<path>[A-Za-z0-9_.]+)$")
# An operand relative to the `.` a `with` block bound: `{{ .maxSkew }}`.
RELATIVE_OPERAND = re.compile(r"^\.(?P<path>[A-Za-z0-9_][A-Za-z0-9_.]*)$")
# Go template roots that are NOT the values tree, so a relative-looking operand
# beginning with one of them is never re-rooted onto a `with` path.
BUILT_IN_ROOTS = frozenset(
    {"Values", "Chart", "Release", "Files", "Capabilities", "Template", "Subcharts"}
)
BLOCK_OPENERS = frozenset({"if", "with", "range", "define", "block"})

# THE WRAPPERS THIS ESTATE ACTUALLY WRITES, and nothing wider (ledger 897 item 3).
# Counted on `origin/main` of the seven module repositories on 2026-09-14, over each
# `chart/templates/deployment.yaml`:
#
#     required "…"   iam 12, gateway 12, task 7, project 7, iam-db/task-db/project-db 4 each  = 50
#     | quote        iam 15, gateway 34, task 8, project 8, iam-db/task-db/project-db 11 each = 113
#     | default      0 — and iam's chart carries two COMMENTS arguing against it by name
#                    ("`required` rather than a bare lookup or a `| default 250`"),
#                    so modelling it would widen the gate past the estate's own
#                    decision. An unmodelled wrapper is REFUSED, which is red rather
#                    than green, so leaving it out cannot hide a bad chart.
#     | nindent      14, all of them on `toYaml` blocks over `resources`/
#                    `rollingUpdate` — never on a baseline key, and not a scalar.
#
# The shipped resolver accepted `{{ .Values.x }}` or `{{ . }}` VERBATIM, so every one
# of those 163 endorsed uses yielded "an expression this gate does not model". None
# of them sits on a baseline key today, which is the only reason nothing was red.
QUOTE_PIPE = re.compile(r"\|\s*quote\s*$")
REQUIRED_CALL = re.compile(r"^required\s+(?=[\"'])")

# `| int64` (yaadgaar 550), the cast the estate writes on every numeric env value
# and wants on the grace period, the preStop sleep and `maxSkew`: a values-file
# number reaches the template as float64, and `{{ . }}` renders 1000000 as
# `1e+06`, so those three were bounded to 1..999999 instead of cast. Helm's
# `int64` is `cast.ToInt64`, which BENDS rather than refuses. Measured 2026-11-04,
# helm v4.3.0 and v3.18.4 identical: 35.7 -> 35, "35.5" -> 0, "035" and 035 -> 29,
# "0x23" -> 35, "3_5" -> 35, "abc" -> 0, true -> 1, 9300000000000000000 ->
# -9223372036854775808, 9007199254740993 -> 9007199254740992. So the cast is
# modelled as the identity over `WHOLE_NUMBER` within `EXACT_INTEGER`, and every
# other value is refused BEFORE the cast: the whole-number check `{{ . }}` gets,
# never weaker. ONE `| int64`, directly on the operand and before any `| quote`;
# `| int` (which bends the same way), a call form and a cast after `| quote`
# (which casts the quote characters, to 0) stay unmodelled and red.
INT64_PIPE = re.compile(r"\|\s*int64\s*$")
WHOLE_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)")
EXACT_INTEGER = 2**53
# Every "not an integer" finding carries this, because `035` is refused there and
# reads as an integer to anyone who has not met YAML 1.1 octal (yaadgaar 602).
# The plain `{{ . }}` prints a values-file float64 of this size and up in exponent
# form (`1e+06`), so `resolve` refuses an unquoted number there (yaadgaar 602).
EXPONENT_FROM = 10**6
NO_LEADING_ZERO = (
    "A number is read as decimal only with no leading zero: Helm reads `035` as "
    "YAML 1.1 octal and renders 29."
)


# ---------------------------------------------------------------- values.yaml


def end_of_quoted_scalar(text: str, start: int) -> int:
    """The index of the quote closing the string opened at `start`, or -1.

    THE CANONICAL FORM IN THIS FILE for a Go template string and a double-quoted
    value, where a backslash escapes the quote (ADR-0679: a predicate over a
    shared syntax is copied from its hardened site and cited, never re-derived).
    It was the loop inside `strip_inline_comment`, which is now one of its two
    callers; the other is `unwrap_action`, which must skip the message argument of
    `required "…" .Values.x` without being fooled by a `.` or a `}}` inside it.
    A second expression for this job is a finding on its own. A YAML SINGLE-quoted
    value is a DIFFERENT syntax, not a second expression of this one: there `''` is
    the escape and a backslash is literal, and `end_of_single_quoted_scalar` reads
    it (yaadgaar 634).
    """
    quote = text[start]
    end = text.find(quote, start + 1)
    while end != -1 and text[end - 1] == "\\":
        end = text.find(quote, end + 1)
    return end


def end_of_single_quoted_scalar(text: str) -> int:
    """The index of the quote closing the single-quoted scalar at `text[0]`, or -1.

    YAML's rules, not Go's (yaadgaar 634): inside single quotes `''` is an escaped
    quote and a backslash is literal. `end_of_quoted_scalar` reads the Go rule, which
    is right for a template string and wrong here: it stopped at the first `'` of
    `'it''s`, so a value that continues onto the next line was never seen as open,
    and it took the `\\'` of `'a\\'` for an escape, where Helm reads `a\\`.
    """
    index = 1
    while True:
        end = text.find("'", index)
        if end == -1 or text[end + 1 : end + 2] != "'":
            return end
        index = end + 2


def end_of_double_quoted_scalar(text: str) -> int:
    """The index of the quote closing the double-quoted scalar at `text[0]`, or -1.

    YAML's rule (yaadgaar 638): a backslash escapes the ONE character after it, so
    `"a\\\\"` is closed, by its last quote. `end_of_quoted_scalar` is the canonical
    form for a Go template string and for the double-quoted values this file already
    reads (ADR-0679), and it is not copied here: it takes the closing quote of
    `"a\\\\"` for an escaped one. That reading only over-refuses a one-line value,
    but inside a flow collection it would hide every bracket after the quote, and a
    hidden `[` is a collection read as closed.
    """
    index = 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == '"':
            return index
        index += 1
    return -1


FLOW_LEFT_OPEN = "a flow collection that continues onto the next line"
QUOTE_LEFT_OPEN = "a quoted scalar that continues onto the next line"
FLOW_QUOTE_UNMODELLED = "a quote inside a flow collection that does not start a value"
FLOW_UNMODELLED = "a flow collection this scanner does not model"


def plain_end(text: str, index: int, flow: bool) -> int:
    """Where the plain scalar starting at `text[index]` ends: at `: `, a `:` at the
    end of the line, ` #`, and inside a flow also at `,[]{}` and a `:` before one."""
    while index < len(text):
        char = text[index]
        after = text[index + 1 : index + 2]
        if char == ":" and (after == "" or after in YAML_BLANKS or (flow and after in ",[]{}")):
            return index
        if char in YAML_BLANKS and after == "#":
            return index
        if flow and char in ",[]{}":
            return index
        index += 1
    return index


def scan_line(text: str) -> tuple:
    """(why the node in `text` continues past its line or "", block scalar owner or None).

    `text` is a key's value, a whole sequence item from its `-`, or a whole line
    inside a region the scan suppresses. Helm reads a flow collection that does not
    close on its line ON INTO THE NEXT ONE, at any indent, so `cfg: [a,` + `toggle:
    1]` has no top-level `toggle` (measured, yaadgaar 638). The line scan cannot
    follow it there, so the caller refuses the whole file. The second answer is set
    when the line ends in a block scalar header, `|` or `>`, so the caller can skip
    its content, which is text. It is the offset in `text` of the node that OWNS the
    header, because YAML measures the content from that node's column: the key `k`
    in `- k: |`, the inner `-` in `- - |`, and 0 for a value or a bare `- |`. An
    anchor or a tag belongs to the node after it. A line at the owner's column is a
    sibling, not content, and must be checked (actions#196 review).

    The brackets are counted outside quotes, by YAML's quote ends. A quote opens a
    scalar only where a value starts: at the start, after `[`, `{`, `,`, after a `:`
    that is an indicator, or after an anchor or a tag. ANY OTHER QUOTE INSIDE A FLOW
    is refused rather than read, and so is any other construct this does not model
    inside one (an alias, a property, `?`, `-`): each is a place where a wrong guess
    would hide a bracket, and a hidden `[` is a collection read as closed. Outside a
    flow a plain scalar may hold brackets and quotes; YAML reads them as text.
    """
    depth = 0
    at_value = True
    index = 0
    # The offset of the node that owns a block scalar header on this line: the last
    # `- ` or the last top-level key before `:`. `node_from` is where the current
    # top-level node started, which becomes the owner when a `:` follows it.
    owner = 0
    node_from = 0
    while index < len(text):
        char = text[index]
        if char in YAML_BLANKS:
            index += 1
            continue
        if char == "#" and (index == 0 or text[index - 1] in YAML_BLANKS or text[index - 1] in "'\""):
            # A `#` after a blank starts a comment, and so does one directly after a
            # CLOSING quote: Helm reads `'a'#c` as `a` (measured, yaadgaar 634). A
            # quote before `#` here always closes a scalar, since an opening one is
            # consumed with its scalar below.
            break
        if not at_value:
            if char == ":" and depth == 0:
                if text[index + 1 : index + 2] not in ("", " ", "\t"):
                    return FLOW_UNMODELLED, None
                owner = node_from
                at_value = True
            elif depth == 0:
                return FLOW_UNMODELLED, None
            elif char == ",":
                at_value = True
            elif char in "]}":
                depth -= 1
            elif char == ":":
                if text[index + 1 : index + 2] not in ("", " ", "\t", ",", "]", "}", "[", "{"):
                    return FLOW_UNMODELLED, None
                at_value = True
            else:
                return FLOW_UNMODELLED, None
            index += 1
            continue
        if char in "'\"":
            if depth == 0:
                node_from = index
            ends = end_of_single_quoted_scalar if char == "'" else end_of_double_quoted_scalar
            end = ends(text[index:])
            if end == -1:
                return QUOTE_LEFT_OPEN, None
            index += end + 1
            at_value = False
            continue
        if char in "[{":
            if depth == 0:
                node_from = index
            depth += 1
            index += 1
            continue
        if depth == 0:
            if char == "-" and text[index + 1 : index + 2] in ("", " ", "\t"):
                # A sequence item, which opens a value of its own.
                owner = index
                index += 1
                continue
            if char in "&!":
                # An anchor or a tag: the value follows it after a blank.
                end = index
                while end < len(text) and text[end] not in YAML_BLANKS:
                    end += 1
                if any(c in ",[]{}'\"" for c in text[index:end]):
                    return FLOW_UNMODELLED, None
                index = end
                continue
            if char in "|>":
                # A block scalar header. Its content is the lines indented deeper
                # than its owner, and they are text, never a flow or a quote.
                return "", owner
            if char == "*":
                # An alias: nothing on this line opens.
                break
            if char in ",]}?%@`":
                return FLOW_UNMODELLED, None
            end = plain_end(text, index, flow=False)
            if end < len(text) and text[end] == ":":
                owner = index
                index = end + 1
                continue
            break
        if char in "]}":
            # `[]` and a trailing comma close with nothing in them.
            depth -= 1
            at_value = False
            index += 1
            continue
        if char in ",&!*?%@`|>" or (char == "-" and text[index + 1 : index + 2] in ("", " ", "\t")):
            return FLOW_UNMODELLED, None
        end = plain_end(text, index, flow=True)
        if end == index:
            # `[: a]`: an empty key, which this does not model.
            return FLOW_UNMODELLED, None
        if any(c in "'\"" for c in text[index:end]):
            return FLOW_QUOTE_UNMODELLED, None
        index = end
        at_value = False
    return (FLOW_LEFT_OPEN if depth > 0 else ""), None


def unicode_space(char: str) -> bool:
    """Whether `str.isspace()` calls `char` whitespace and YAML keeps it in a scalar.

    Derived from `str.isspace()` rather than listed, so no character can fall
    between the groups (yaadgaar 616). The other three groups are YAML's two
    blanks, the line breaks `splitlines()` and Helm's YAML parser both break on,
    and the controls Helm refuses a whole values file for.
    """
    return char.isspace() and char not in YAML_BLANKS + YAML_LINE_BREAKS + HELM_REFUSED_CONTROLS


def strip_inline_comment(raw: str) -> str:
    """Drop a YAML inline comment, respecting a quoted scalar that contains `#`.

    Only YAML's blanks are stripped. `str.strip()` also removed U+00A0, U+3000 and
    the other Unicode spaces, which YAML keeps in the scalar (yaadgaar 616). Text
    after a closing quote that is neither blank nor a comment is KEPT, so the
    caller sees a value that does not end at its quote and refuses it: Helm
    refuses `"0"x` and `"0"<NBSP>`, and `'it''s'` is an escape not modelled here.
    """
    text = raw.strip(YAML_BLANKS)
    if not text:
        return ""
    if text[0] in "\"'":
        end = end_of_quoted_scalar(text, 0)
        if end == -1:
            return text
        tail = text[end + 1:].lstrip(YAML_BLANKS)
        return text[: end + 1] if tail == "" or tail.startswith("#") else text
    if text.startswith("#"):
        return ""
    cut = min(
        (i for i in (text.find(" #"), text.find("\t#")) if i != -1),
        default=-1,
    )
    return text.strip(YAML_BLANKS) if cut == -1 else text[:cut].strip(YAML_BLANKS)


@dataclass(frozen=True)
class Values:
    """Dotted-path scalars read out of a `values.yaml` by hand.

    `modelled` is False when the document carries a construct this scanner does
    not model, which makes EVERY lookup unresolvable rather than wrong.

    `mappings` and `nulls` carry what `scalars` structurally cannot: a key whose
    value is a nested block rather than a leaf. They exist for the guard check and
    for nothing else, so `scalars` stays exactly the set of scalar leaves the
    PyYAML differential in `scripts/tests/test_chart_baseline.py` compares against.
    """

    scalars: dict
    modelled: bool
    reason: str = ""
    # Paths whose value is a NON-EMPTY block mapping. `{{- with .Values.X }}` over
    # one of these is the commonest Helm guard idiom and the shipped gate could not
    # see it at all: `scan_values` recorded only scalars, so `topologySpread` had no
    # entry, `raw()` answered None, and a mapping `values.yaml` sets with four
    # sub-keys was reported as "left off". A non-empty map is TRUE in Go's template
    # truth, which is what makes `with` bind and the block render.
    mappings: frozenset = frozenset()
    # Paths written with a colon and nothing under them at all: YAML null, which Go
    # reads as false. Distinct from a mapping, and distinct from absence.
    nulls: frozenset = frozenset()

    def raw(self, path: str):
        """The raw scalar at `path`, or None when it is absent or not modelled.

        KEPT LOSSY ON PURPOSE, for the callers that want a scalar or nothing. A
        caller that must tell the two apart — every guard check — calls `truth()`.
        """
        if not self.modelled:
            return None
        found = self.scalars.get(path, None)
        return None if found is NOT_MODELLED else found

    def truth(self, path: str) -> str:
        """Which of the four guard states `path` is in.

        A scalar entry answers first, so a sequence or a flow collection recorded as
        NOT_MODELLED reads as unmodelled rather than as the empty mapping it is not.
        """
        if not self.modelled:
            return GUARD_UNMODELLED
        found = self.scalars.get(path, ABSENT)
        if found is NOT_MODELLED:
            return GUARD_UNMODELLED
        if found is not ABSENT:
            return GUARD_ON if is_truthy(found) else GUARD_OFF
        if path in self.mappings:
            return GUARD_ON
        if path in self.nulls:
            return GUARD_OFF
        return GUARD_ABSENT

    def present(self, path: str) -> bool:
        return self.modelled and path in self.scalars


def scan_values(text: str) -> Values:
    """Read a plain block-mapping `values.yaml` into dotted-path scalars."""
    scalars: dict = {}
    stack: list = []
    suppress_from = None
    # The indent of the line whose block scalar header (`|`, `>`) opened the content
    # below it. Lines indented deeper than it are text and are not checked.
    block_from = None
    seen_content = False
    # Every path written with a colon and no value on the line, and every path some
    # deeper entry proved to be a parent. A key in both is a non-empty mapping; a key
    # only in `opened` is YAML null.
    opened: set = set()
    parents: set = set()
    # The indent of the key line above when it holds a plain or quoted scalar, else
    # None. Comments and blank lines do not move it (yaadgaar 670).
    scalar_indent = None
    # The (indent, path) of the key line above when its value is empty, or of the
    # sequence the last item belonged to: the only owner a `-` written at that same
    # indent can continue (yaadgaar 586). Comments and blank lines do not move it.
    sequence_owner = None
    # The indent of the key line above when it holds ANY non-empty value (scalar, flow,
    # block scalar, anchor, tag, alias). A `-` item at that indent is invalid YAML
    # (yaadgaar 1457). Unlike `scalar_indent` it survives the lines a block scalar or a
    # flow collection suppresses, because those belong to the value.
    valued_indent = None

    for char in HELM_REFUSED_CONTROLS:
        if char in text:
            return Values(
                {}, False, f"the control character U+{ord(char):04X}, which Helm refuses"
            )
    # `splitlines()` is RIGHT here: it breaks on U+0085, U+2028 and U+2029, and so
    # does Helm (measured). The controls it also breaks on are refused above.
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip(YAML_BLANKS):
            continue
        body = line.lstrip(" ")
        indent = len(line) - len(body)
        if body.startswith("#"):
            continue
        if body[:3] in ("---", "...") and body[3:4] in ("", " ", "\t"):
            if seen_content:
                return Values({}, False, "more than one YAML document")
            continue
        if body.startswith("%"):
            return Values({}, False, "a YAML directive")
        if suppress_from is not None:
            if indent >= suppress_from:
                # NOT READ, BUT STILL CHECKED (yaadgaar 638). A later item, or a key
                # under an item, that leaves a flow or a quote open is read by Helm on
                # into a line this region does not cover: `  - a` + `  - [b,` +
                # `toggle: 1]` has no top-level `toggle`.
                if block_from is not None and indent > block_from:
                    continue
                open_reason, owner = scan_line(body)
                if open_reason:
                    return Values({}, False, f"{open_reason}: {line!r}")
                block_from = None if owner is None else indent + owner
                continue
            suppress_from = None
        block_from = None
        seen_content = True

        # A LINE DEEPER THAN THE SCALAR KEY ABOVE IT (yaadgaar 670). Measured on helm
        # v4.3.3 (v4.3.0 and v3.18.4 per the task): `a: 1` + `  x: 0` is "mapping
        # values are not allowed", `a: "1"` + `  x: 0` is "did not find expected
        # key", and a comment or a blank line between them changes nothing. A deeper
        # `- x` is no error without the comment (a is the string "1 - x"), and the
        # line scan would read a as `1`. Refused, never read: ADR-1898.
        previous, scalar_indent = scalar_indent, None
        owner_above, sequence_owner = sequence_owner, None
        valued, valued_indent = valued_indent, None
        if (
            previous is not None
            and indent > previous
            and (body.startswith("-") or KEY_LINE.match(line))
        ):
            return Values(
                {},
                False,
                f"a line indented deeper than the scalar key above it, which Helm "
                f"reads as more of that scalar or refuses (line {number}): {line!r}",
            )

        if body.startswith("-"):
            if len(body) > 1 and body[1] not in YAML_BLANKS:
                # NOT AN ITEM (yaadgaar 1457). A dash is a sequence indicator only
                # before a blank or the end of the line. `-x: 1`, `-1: 1`, `--: 1`
                # and `-: 1` are mapping KEYS on helm v4.3.3 and v3.18.4 (measured
                # 2026-12-31), and this scan read them as items: at the top of a file
                # that suppressed every later line. Refused everywhere, never modelled
                # (ADR-1804, ADR-1898): a model would loosen what is refused today.
                return Values(
                    {},
                    False,
                    f"a line starting with `-` that is no sequence item, such as a key "
                    f"named `-x`, which this scanner does not model (line {number}): "
                    f"{line!r}",
                )
            if valued == indent:
                # `a: 1` + `- x`: "did not find expected key" on helm v4.3.3 and
                # v3.18.4 for every kind of value (yaadgaar 1457). Refused, never read.
                return Values(
                    {},
                    False,
                    f"a `-` sequence item at the indent of a key that holds a value, "
                    f"which Helm refuses (line {number}): {line!r}",
                )
            # A sequence item. Its parent is a sequence rather than a scalar, and
            # this scanner does not descend into one.
            open_reason, owner = scan_line(body)
            if open_reason:
                # `  - [a,` + `toggle: 1]`: Helm reads the less-indented line inside
                # the item, and the suppression below would not cover it (yaadgaar 638).
                return Values({}, False, f"{open_reason}: {line!r}")
            # `- k: |`: the content is measured from `k`, so `    j:` is a sibling.
            block_from = None if owner is None else indent + owner
            if owner_above is not None and owner_above[0] == indent and (
                len(body) == 1 or body[1] in YAML_BLANKS
            ):
                # A SEQUENCE AT ITS KEY'S OWN INDENT (yaadgaar 586). `a:` + `- x` is
                # valid YAML and `a` is the sequence. The dash must not pop `a`, which
                # read it as null, and the suppression covers only the lines deeper
                # than the dash, so a sibling key at this indent is read.
                scalars[owner_above[1]] = NOT_MODELLED
                parents.update(ancestors(owner_above[1]))
                sequence_owner = owner_above
                suppress_from = indent + 1
                continue
            if stack and stack[-1][0] >= indent:
                # A dash left of, or level with, the key above that does not own it:
                # `a:` + `  b: 1` + `- x`, `a:` + `  - x` + `- y`. Helm refuses
                # these ("did not find expected key", measured 2026-12-31 on helm
                # v4.3.3 and v3.18.4). Refused, never read: ADR-1898. A key
                # named `-x` never gets here: it is refused above (yaadgaar 1457).
                return Values(
                    {},
                    False,
                    f"a line starting with `-` that continues no key at its indent, "
                    f"which this scanner does not model (line {number}): {line!r}",
                )
            while stack and stack[-1][0] >= indent:
                stack.pop()
            if stack:
                path = dotted(stack)
                scalars[path] = NOT_MODELLED
                parents.update(ancestors(path))
            suppress_from = indent
            continue

        match = KEY_LINE.match(line)
        if match is None:
            return Values({}, False, f"a line this scanner does not model: {line!r}")
        rest = match.group("rest")
        if rest and not rest.startswith((" ", "\t")):
            return Values({}, False, f"a key with no space after the colon: {line!r}")

        while stack and stack[-1][0] >= indent:
            stack.pop()
        key = match.group("key")
        value = strip_inline_comment(rest)
        path = dotted(stack + [(indent, key)])
        if value[:1] == "'":
            # The true end by YAML's rules, then the tail rule `strip_inline_comment`
            # applies: blank, or a comment, or the file is refused.
            quoted = rest.strip(YAML_BLANKS)
            end = end_of_single_quoted_scalar(quoted)
            if end == -1:
                # Helm reads `cfg: 'it''s` + `toggle: 1'` as ONE string, "it's
                # toggle: 1", and no `toggle` key (measured, yaadgaar 634).
                return Values(
                    {}, False, f"a quoted scalar that continues onto the next line: {line!r}"
                )
            tail = quoted[end + 1 :].lstrip(YAML_BLANKS)
            if tail != "" and not tail.startswith("#"):
                # `'a'x` and `'it''s'x`: Helm refuses the whole file.
                return Values({}, False, f"text after a closing quote: {line!r}")
            value = quoted[: end + 1]

        if value == "":
            stack.append((indent, key))
            opened.add(path)
            sequence_owner = (indent, path)
            continue
        valued_indent = indent
        if value[0] == "-" and (len(value) == 1 or value[1] in YAML_BLANKS):
            # A BLOCK SEQUENCE ENTRY WHERE NONE IS ALLOWED (yaadgaar 1456). Helm
            # refuses `a: - x`, `a: -`, `a: -<TAB>x` and `a: - # c`: "block sequence
            # entries are not allowed in this context" (measured 2026-12-31 on helm
            # v4.3.3 and v3.18.4). `-x`, `-1` and `--` are text or a number.
            return Values(
                {},
                False,
                f"a plain scalar that starts with a `-` sequence indicator, which Helm "
                f"refuses (line {number}): {line!r}",
            )
        if value[0] == "?" and (len(value) == 1 or value[1] in YAML_BLANKS):
            # A `?` INDICATOR STARTING A PLAIN SCALAR (yaadgaar 676). Helm refuses
            # `a: ? x`, `a: ?` and `a: ?<TAB>x`: "mapping keys are not allowed in this
            # context". `?x`, `??` and `?#` are text. Refused, never read as on.
            return Values(
                {},
                False,
                f"a plain scalar that starts with a `?` indicator, which Helm refuses "
                f"(line {number}): {line!r}",
            )
        if value[0] == '"':
            end = end_of_quoted_scalar(value, 0)
            if end == -1:
                # Helm reads `cfg: "a` + `toggle: 1"` as ONE string, "a toggle: 1",
                # and the line-by-line scan would read `toggle` as a key (measured,
                # yaadgaar 616). Nothing after this line can be trusted.
                return Values(
                    {}, False, f"a quoted scalar that continues onto the next line: {line!r}"
                )
            if end != len(value) - 1:
                # `"0"x`, `""x` and `"0"<NBSP>`: Helm refuses the whole file.
                return Values({}, False, f"text after a closing quote: {line!r}")
        if (
            unicode_space(value[0])
            or unicode_space(value[-1])
            or (value[0] == "'" and "''" in value[1:-1])
        ):
            # A Unicode space at an edge: Helm reads the string "0\u00a0", which is on.
            # Refused rather than read as on, because reading it as on would accept an
            # if/else pair the gate refused before (yaadgaar 616). And a single-quoted
            # `''` escape, `'it''s'`, which this scan does not model. SUPPRESSED like
            # the indicator branch below: `cfg: [<NBSP>` opens a flow collection whose
            # next line must not be read as a key.
            # Both suppressing branches cover only the lines indented deeper than
            # the key, and Helm reads a flow that does not close here on into the
            # next line at ANY indent (yaadgaar 638): refuse the file instead.
            open_reason, owner = scan_line(rest.strip(YAML_BLANKS))
            if open_reason:
                return Values({}, False, f"{open_reason}: {line!r}")
            # A key's value: the key on this line owns any block scalar header.
            block_from = None if owner is None else indent
            scalars[path] = NOT_MODELLED
            parents.update(ancestors(path))
            suppress_from = indent + 1
            continue
        if value[0] in "{[|>&*!":
            # A flow collection, a block scalar, an anchor, an alias or a tag.
            open_reason, owner = scan_line(rest.strip(YAML_BLANKS))
            if open_reason:
                return Values({}, False, f"{open_reason}: {line!r}")
            # A key's value: the key on this line owns any block scalar header.
            block_from = None if owner is None else indent
            scalars[path] = NOT_MODELLED
            parents.update(ancestors(path))
            suppress_from = indent + 1
            continue
        if value[0] not in "\"'" and (
            ": " in value or ":\t" in value or value.endswith(":")
        ):
            # A MAPPING INDICATOR IN A PLAIN SCALAR (yaadgaar 622). Measured on helm
            # v4.3.0 and v3.18.4: a colon followed by a YAML blank or the end of the
            # line makes `a: 1 x: 0` a Helm error, "mapping values are not allowed".
            # A colon followed by NBSP or IDEO is text. Checked after the comment is
            # stripped (`a: 1 # c: d` is "1") and never on a quoted value
            # (`a: "x: 0"` is a string). Not suppressed: Helm refuses the file anyway.
            scalars[path] = NOT_MODELLED
            parents.update(ancestors(path))
            scalar_indent = indent
            continue
        scalars[path] = value
        parents.update(ancestors(path))
        scalar_indent = indent

    # A PATH `scalars` ALREADY HOLDS BELONGS TO NEITHER SET. A block sequence is
    # written `clients:` and then `- gateway`, so `clients` is opened like a mapping
    # and the sequence branch above records it as NOT_MODELLED; it has no child entry,
    # so `opened - parents` would call it YAML null, which it is not. `truth()` reads
    # `scalars` first and so never asked, but a set holding a wrong member is a trap
    # for the next caller. Measured against PyYAML over the seven real `values.yaml`:
    # this line is the difference between 2 charts disagreeing on `nulls` and 0.
    reached = set(scalars)
    return Values(
        scalars,
        True,
        "",
        frozenset((opened & parents) - reached),
        frozenset((opened - parents) - reached),
    )


def dotted(stack) -> str:
    return ".".join(key for _, key in stack)


def ancestors(path: str):
    """Every proper prefix of a dotted path: `a.b.c` yields `a` and `a.b`."""
    parts = path.split(".")
    return [".".join(parts[:index]) for index in range(1, len(parts))]


def digits(raw):
    """`raw` as an int if it is a run of digits, leading zeros read as decimal.

    `as_integer`'s first step only. A guard's truth is `is_truthy`, which never
    reads the digits of a quoted scalar (yaadgaar 611).
    """
    if raw is None:
        return None
    text = raw.strip().strip("'\"")
    if re.fullmatch(r"[+-]?[0-9]+", text) is None:
        return None
    return int(text)


def as_integer(raw):
    """`raw` as an int, or None. YAML's other integer spellings are not modelled.

    A LEADING ZERO IS REFUSED (yaadgaar 602), the rule `WHOLE_NUMBER` gives the
    cast. YAML 1.1 reads an unquoted `035` as octal: Helm renders a values-file
    `035` through `{{ . }}` as 29, and reads the TEXT `035` (a quoted "035", or a
    literal in the template) back as 29. Measured 2026-11-04, helm v4.3.0 and
    v3.18.4 identical. Read as decimal, `terminationGracePeriodSeconds: 035` passed
    the 35s floor and rendered 29. `08`, `09` and `00` render the number they look
    like and are refused all the same: fail-closed, one rule.
    """
    number = digits(raw)
    if number is None:
        return None
    if re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)", raw.strip().strip("'\"")) is None:
        return None
    return number


def as_boolean(raw):
    """`raw` as a bool, or None when it is not a bool Helm reads (yaadgaar 614).

    CASE-EXACT, as Helm's YAML reader is: `oFF`, `fAlse` and `nO` are strings. The
    integer 0, the empty scalar, `null` and `~` are not bools either, so none of them
    reads as false. None is the answer for every shape this cannot classify, and
    every caller must REFUSE on None, not skip it (ADR-1898).
    """
    if raw is None:
        return None
    text = raw.strip(YAML_BLANKS)
    if text in YAML_BOOLEAN_TRUE:
        return True
    if text in YAML_BOOLEAN_FALSE:
        return False
    return None


def is_yaml_zero(text: str) -> bool:
    """Whether a PLAIN scalar is a YAML 1.1 number Helm reads as float64 0.

    The resolver Helm uses: a scalar starting with a digit or a sign drops every
    `_`, then reads as a Go integer (`0x`, `0o`, `0b`, a leading-zero octal) or a
    float; one starting with `.` reads as a Go float, which takes a `_` only
    between two digits. Anything else is a string. `1e-400` underflows to 0.
    """
    if text[0] in "+-0123456789":
        plain = text.replace("_", "")
    elif text[0] == "." and GO_FLOAT_UNDERSCORE.search(text) is None:
        plain = text.replace("_", "")
    else:
        return False
    if YAML_INTEGER_ZERO.fullmatch(plain):
        return True
    return YAML_FLOAT.fullmatch(plain) is not None and float(plain) == 0.0


def is_truthy(raw) -> bool:
    """Go template truth for a values scalar, as Helm reads it (yaadgaar 611).

    A QUOTED scalar is a string, so it is truthy exactly when it is non-empty: a
    quoted "0", '0' or "00" renders the if branch, and its digits are never read.
    A plain scalar is null, a YAML 1.1 bool in its exact spellings, a number, or a
    string. The words are matched CASE-EXACT: `oFF` and `fAlse` are strings to
    Helm, so truthy. Measured on helm v4.3.0 and v3.18.4; the table is
    `HELM_TRUTH` in `scripts/tests/test_chart_baseline.py`. A shape not in that
    table reads as a non-empty string, which is on. NEITHER DEFAULT IS SAFE: a
    wrong "on" fails open under `not`, in an if/else pair and in a toggle, and a
    wrong "off" drops the preStop sleep from the floor. The safety comes from
    agreeing with Helm, so a new shape is measured and added to the table.

    Only YAML's blanks are stripped (yaadgaar 616): `0<NBSP>` is a string to Helm.
    """
    if raw is None:
        return False
    text = raw.strip(YAML_BLANKS)
    if text in ("", "''", '""'):
        return False
    if text[0] in "\"'":
        return True
    if text in YAML_NULL_WORDS or text in YAML_FALSE_WORDS:
        return False
    return not is_yaml_zero(text)


# -------------------------------------------------------- deployment template


@dataclass(frozen=True)
class Guard:
    """One enclosing `{{ if }}`/`{{ with }}`, and what this gate can say about it.

    `path` is the single `.Values` path the branch turns on. `negated` is True inside
    the `{{- else }}` arm, which renders when the condition is FALSE. `constant` is
    True or False for a condition with no values term at all (`{{- if true }}`).
    `modelled` is False for a condition this gate cannot evaluate.

    TWO LEDGER 897 DEFECTS LIVE IN THIS SHAPE, and both were invisible because the
    shipped gate reduced a frame to a bare path string.

    `{{- else }}` PROPAGATED THE IF-CONDITION'S GUARD TO THE ELSE ARM. `else` was
    neither a `BLOCK_OPENER` nor `end`, so it was ignored entirely: one push, one
    pop, balance holds, and `template.balanced` could not see the problem. A chart
    spelling `{{- if X }} …wrong… {{- else }} …correct… {{- end }}` was refused with
    the message for X being off, while the arm that actually renders is correct.
    All seven module charts already carry an inline `{{ if .Values.image.digest }}…
    {{ else }}…{{ end }}`, so the construct is live in the estate today.

    A CONDITION THE GATE COULD NOT READ WAS DROPPED RATHER THAN REFUSED, which is a
    FAIL-OPEN of item 5's class. `guards` was built as `tuple(path for _, path in
    stack if path)`, so a frame whose argument did not match `VALUES_REFERENCE`
    contributed nothing and the key inside it was judged as though it always
    rendered. `{{- if and A B }}`, `{{- if $clientCert }}` and `{{- range }}` all
    take that branch, and all three appear in the seven charts today (6, 8 and 0
    uses) — none over a baseline key, which is why nothing was red.
    """

    path: str = ""
    negated: bool = False
    modelled: bool = True
    constant: object = None


@dataclass(frozen=True)
class KeyOccurrence:
    """One `key:` line: where it is, what it carries, and what encloses it.

    `key` and `indent` were added by ledger 911 and are what make a key's POSITION
    legible. `indent` is the column the key sits at AFTER a leading sequence dash is
    rewritten to whitespace, so `- maxSkew: 1` reports the column `maxSkew` really
    occupies. Together with `Template.ordered` they are the whole of the positional
    model `prestop_sleep` needs — see `block_of`.
    """

    lineno: int
    raw_value: str
    guards: tuple
    dot: str
    key: str = ""
    indent: int = 0


@dataclass(frozen=True)
class Template:
    keys: dict
    balanced: bool
    # Every occurrence in LINE ORDER, which `keys` cannot give: it is grouped by key
    # name, and a question about what NESTS UNDER a key is a question about the lines
    # between that key and the next one at its own indentation or shallower. Ledger
    # 911; `block_of` is the only reader.
    ordered: tuple = ()
    # Why the whole template is refused unread (yaadgaar 623), or "".
    reason: str = ""

    # `first()` lived here and is DELETED: every caller went through it without
    # evaluating a guard, which is exactly how five of the seven baseline fields kept
    # both ledger 897 defects after the other two were fixed. `renders()` is the only
    # way in now, and it cannot be used without the guard check.


def read_condition(word: str, argument: str) -> Guard:
    """The guard a block opener imposes on every key inside it."""
    if word in ("define", "block", "range"):
        # A `define`/`block` body is a named template rather than this Deployment's
        # pod spec, and a `range` body renders zero-or-more times with `.` rebound
        # per item. Neither is a truth question, so neither is modelled.
        return Guard(modelled=False)
    text = argument.strip()
    negated = False
    if text.startswith("not "):
        negated = True
        text = text[4:].strip()
    if text in ("true", "false"):
        return Guard(negated=negated, constant=text == "true")
    reference = VALUES_REFERENCE.match(text)
    if reference is None:
        # `and`, `or`, `eq`, a `$variable`, a function call. A conjunction is not a
        # path, and this gate refuses rather than guessing which term is in force.
        return Guard(modelled=False)
    return Guard(path=reference.group("path"), negated=negated)


def guard_state(guard: Guard, values: Values) -> str:
    """Which of the four states a guard is in, honouring `not` and `{{- else }}`."""
    if not guard.modelled:
        return GUARD_UNMODELLED
    if guard.constant is not None:
        state = GUARD_ON if guard.constant else GUARD_OFF
    else:
        state = values.truth(guard.path)
    if not guard.negated:
        return state
    # Negation decides the two decided states and leaves the undecided one
    # undecided: `not` of "this gate cannot read the value" is still that. An ABSENT
    # key is falsey in Go, so its negation RENDERS.
    if state == GUARD_ON:
        return GUARD_OFF
    if state in (GUARD_OFF, GUARD_ABSENT):
        return GUARD_ON
    return GUARD_UNMODELLED


def template_refusal(text: str) -> str:
    """Why this gate cannot read `text` as a Go template, or "" (yaadgaar 623)."""
    for char in TEMPLATE_UNREADABLE_BREAKS:
        if char in text:
            return (
                f"the character U+{ord(char):04X}, which Helm refuses or reads as a "
                f"line break where Go's template does not"
            )
    for span in ACTION_SPAN.finditer(text):
        action = span.group(0)
        if ACTION_COMMENT.match(action):
            continue
        found = next((c for c in ACTION_LITERAL.sub("", action) if unicode_space(c)), None)
        if found is not None:
            return (
                f"the Unicode space U+{ord(found):04X} inside a `{{{{ }}}}` action, "
                f"which Helm refuses to parse"
            )
    return ""


# A GO TEMPLATE COMMENT SPANS LINES (yaadgaar 1462). MEASURED 2026-12-31 on helm v4.3.3;
# the table is in `scripts/tests/test_chart_baseline.py`. Helm lexes a comment from
# `{{/*` to the FIRST `*/` and renders nothing for it, so a key, a `kind:` or a block
# action on a line INSIDE one is not rendered. The accepted spellings are narrow: the
# opener is `{{/*` or `{{-` plus ONE of space/tab/CR/LF plus `/*`, the closer is `*/}}`
# or `*/` plus ONE of space/tab/CR/LF plus `-}}`. Every other spelling is a parse error.
# A `-` marker trims ALL whitespace on its side, newlines included, so the lines either
# side of it JOIN. A `{{/*` inside a quoted or raw literal in an action is text.
COMMENT_OPEN = re.compile(r"\{\{(?:-[ \t\r\n])?/\*")
COMMENT_CLOSE = re.compile(r"\*/(?:[ \t\r\n]-)?\}\}")
COMMENT_TRIM_BLANKS = " \t\r\n"
COMMENT_BLOCK_WORDS = BLOCK_OPENERS | {"else", "end"}


@dataclass(frozen=True)
class CommentFree:
    """A template with its `{{/* */}}` comments removed as Helm removes them.

    `origin[i]` is the line of the ORIGINAL text that line `i` of `text` starts on, so a
    finding still cites the line a person sees. `reason` is non-empty when the template
    cannot be read: `text` is then the original, and no verdict may use it.
    """

    text: str
    origin: tuple = ()
    reason: str = ""

    def lineno(self, index: int) -> int:
        if not self.origin:
            return index + 1
        return self.origin[min(index, len(self.origin) - 1)]


UNREADABLE_LITERAL = (
    "a quoted or raw literal inside a `{{ }}` action that never closes, so this gate "
    "cannot tell where the action ends"
)


def action_end(text: str, index: int):
    """`(index after the closing "}}", "")` for the action that opens before `index`,
    or `(-1, reason)`. Literals are skipped whole, so `{{ "}}" }}` ends at its own end.
    """
    size = len(text)
    while index < size:
        char = text[index]
        if text.startswith("}}", index):
            return index + 2, ""
        if text.startswith("/*", index):
            return -1, "a `/*` that is not a valid comment spelling, which Helm refuses to parse"
        if char in "\"'":
            index += 1
            while index < size and text[index] != char:
                if text[index] == "\n" or (text[index] == "\\" and text[index + 1 : index + 2] in ("\n", "")):
                    return -1, UNREADABLE_LITERAL
                index += 2 if text[index] == "\\" else 1
            if index >= size:
                return -1, UNREADABLE_LITERAL
        elif char == "`":
            index = text.find("`", index + 1)
            if index < 0:
                return -1, UNREADABLE_LITERAL
        index += 1
    return -1, "a `{{ }}` action that never closes"


# THE KEYS A VERDICT READS (yaadgaar 1462). A key or `kind:` line inside a comment that
# the per-line readers took for rendered, and that carries one of these names, could
# have satisfied a check. The comment is stripped before the read, so such a line is
# dropped, and ADR-1898 says a dropped shape is refused. A key line with any other
# name (prose such as `optimisation:` in a block comment, which the estate carries)
# changes no verdict, so it is stripped without a refusal.
READ_KEYS = frozenset(
    {
        "terminationGracePeriodSeconds",
        "serviceAccountName",
        "automountServiceAccountToken",
        "topologySpreadConstraints",
        "maxSkew",
        "topologyKey",
        "whenUnsatisfiable",
        "preStop",
        "sleep",
        "seconds",
    }
)


def consequential_line(line: str) -> bool:
    """Would the per-line readers take this raw line for a key or `kind:` a verdict reads?"""
    if line.lstrip().startswith("#"):
        return False
    trimmed = line.rstrip()
    if KIND_LINE.match(trimmed) or INDENTED_DEPLOYMENT_LINE.match(trimmed):
        return True
    key = KEY_LINE.match(SEQUENCE_ITEM.sub(r"\g<indent>  ", line))
    if key is None or key.group("key") not in READ_KEYS:
        return False
    rest = key.group("rest")
    return not rest or rest.startswith((" ", "\t"))


def unbalanced_block_word(body: str) -> str:
    """The first block action in a comment body that does not pair up inside it, or ""."""
    depth = 0
    for action in TEMPLATE_ACTION.finditer(body):
        word = action.group("word")
        if word in BLOCK_OPENERS:
            depth += 1
        elif word in ("else", "end"):
            if depth == 0:
                return word
            depth -= word == "end"
    return "if" if depth else ""


def comment_refusal(text: str, lines: list, opener, close: int, closer, balance: bool) -> str:
    """Why this comment is refused rather than only stripped (ADR-1898), or "".

    Stripping is what Helm does, so the line readers stop taking the comment's lines for
    rendered ones. The shapes they matched and no longer do are refused when a verdict
    could have rested on them: a read key or a `kind:` line inside the comment or glued
    by a `-}}` trim onto the line before it, and, where actions are read, a block action
    that does not pair up inside the comment.
    """
    if balance:
        word = unbalanced_block_word(text[opener.end() : close])
        if word:
            return (
                f"a `{{{{/* */}}}}` comment holding a `{{{{ {word} }}}}` action that "
                f"does not pair up inside it, which Helm does not run and a line reader "
                f"would"
            )
    first = text.count("\n", 0, opener.start())
    last = text.count("\n", 0, close)
    for number in range(first + 1, last + 1):
        if consequential_line(lines[number]):
            return (
                f"a `{{{{/* */}}}}` comment holding line {number + 1} "
                f"({lines[number].strip()!r}), which a line reader takes for a key or a "
                f"`kind:` a verdict reads and Helm does not render"
            )
    return ""


def glued_refusal(text: str, lines: list, closer, after: int) -> str:
    """Why a `-}}` trim that glues a line onto the one before it is refused, or ""."""
    number = text.count("\n", 0, after)
    if "\n" in text[closer.end() : after] and consequential_line(lines[number]):
        return (
            f"a `{{{{/* */}}}}` comment whose `-}}}}` trim glues line {number + 1} "
            f"({lines[number].strip()!r}) onto the line before it, so Helm renders it "
            f"inside that line"
        )
    return ""


# ORDINARY ACTIONS TRIM TOO (yaadgaar 1463). MEASURED 2026-12-31 on helm v4.3.3 (table in
# `scripts/tests/test_chart_baseline.py`). `{{-` and `-}}` on any action trim every space,
# tab, CR and LF on their side, newlines included, so the lines around the action join,
# the same as around a comment. A read key or `kind:` line that a `-}}` trim lands on is
# glued onto the text before it; a read key or `kind:` line that a trimmed action follows
# gets that action's output, or the text a chain of trimmed actions pulls up, glued onto
# its end. The line readers see neither, so ADR-1898 says refuse. What is NOT a join: an
# `if`, `else`, `end`, `with`, `range`, `define` or an assignment on a line of its own
# renders nothing, and `| nindent N` after an empty-valued key starts on a new line.
SILENT_WORDS = frozenset({"if", "else", "end", "with", "range", "define", "break", "continue"})
ASSIGNMENT = re.compile(r"^\$[A-Za-z0-9_]*\s*:?=")
NINDENT_TAIL = re.compile(r"\|\s*nindent\s+[0-9]+$")
TRIM_OPEN = re.compile(r"\{\{-[ \t\r\n]")
TRIM_CLOSE = re.compile(r"[ \t\r\n]-\}\}$")


def silent_action(body: str) -> bool:
    """Does this action body render nothing, so that it joins no text to a line?"""
    word = re.match(r"[a-z]+\b", body)
    return bool(word and word.group(0) in SILENT_WORDS) or bool(ASSIGNMENT.match(body))


def opens_a_block(line: str) -> bool:
    """Is this a key whose value is empty, so the next line is its value?"""
    key = KEY_LINE.match(SEQUENCE_ITEM.sub(r"\g<indent>  ", line))
    return key is not None and not key.group("rest").strip()


def appended_text(text: str, at: int, block_value: bool) -> str:
    """What the trims leave on the end of the line that `at` is joined to: "" when
    nothing, else what it is. Follows silent actions and comments through their own trims,
    and across a newline that the next action's `{{-` removes.
    """
    size = len(text)
    while True:
        while at < size and text[at] in " \t":
            at += 1
        if at >= size:
            return ""
        if text[at] in "\r\n":
            ahead = at
            while ahead < size and text[ahead] in COMMENT_TRIM_BLANKS:
                ahead += 1
            if ahead < size and TRIM_OPEN.match(text, ahead):
                at = ahead
                continue
            return ""
        if not text.startswith("{{", at):
            return "text"
        comment = COMMENT_OPEN.match(text, at)
        if comment:
            close = text.find("*/", comment.end())
            closer = COMMENT_CLOSE.match(text, close) if close >= 0 else None
            if closer is None:
                return "an action"
            end, trims = closer.end(), closer.group(0)[2:3] != "}"
        else:
            end, _ = action_end(text, at + 2)
            parsed = TEMPLATE_ACTION_BODY.match(text[at:end]) if end > 0 else None
            if parsed is None:
                return "an action"
            body = parsed.group("body")
            if not silent_action(body):
                if block_value and NINDENT_TAIL.search(body):
                    return ""
                return "the output of an action"
            trims = TRIM_CLOSE.search(text[at:end]) is not None
        at = end
        while trims and at < size and text[at] in COMMENT_TRIM_BLANKS:
            at += 1


def action_refusal(text: str, lines: list, start: int, end: int) -> str:
    """Why an ordinary action's trim is refused (ADR-1898), or "".

    A trim that crosses a newline joins two lines. Refused when the line it lands on is a
    read key or `kind:` (glued onto what came before), or when the line it leaves is one
    and text, or the output of an action, lands on its end.
    """
    reason = same_line_refusal(text, lines, start, end)
    if reason:
        return reason
    action = text[start:end]
    if TRIM_CLOSE.search(action):
        landing = end
        while landing < len(text) and text[landing] in COMMENT_TRIM_BLANKS:
            landing += 1
        if "\n" in text[end:landing] and landing < len(text):
            number = text.count("\n", 0, landing)
            if consequential_line(lines[number]):
                return (
                    f"a `{{{{ }}}}` action whose `-}}}}` trim glues line {number + 1} "
                    f"({lines[number].strip()!r}) onto the line before it, so Helm renders "
                    f"it inside that line"
                )
            reason = joined_refusal(text, lines, text.count("\n", 0, end - 1), landing)
            if reason:
                return reason
    if TRIM_OPEN.match(action):
        before = start
        while before > 0 and text[before - 1] in COMMENT_TRIM_BLANKS:
            before -= 1
        if "\n" in text[before:start] and before > 0:
            return joined_refusal(text, lines, text.count("\n", 0, before - 1), start)
    return ""


def same_line_refusal(text: str, lines: list, start: int, end: int) -> str:
    """Why a trim that crosses no newline is refused (ADR-1898), or "" (yaadgaar 1464).

    MEASURED 2026-12-31 on helm v4.3.3: `{{-` and `-}}` remove the blanks on their side
    whether or not a newline is among them. `key: 35 {{- .x }}` renders `key: 35X` and
    `key: {{ . -}} # c` renders `key: 35# c`, no longer a comment. The line readers see the
    line before the trim, so on a read key or `kind:` line the trim is refused when it has
    a blank to remove, wherever on the line the action sits and whatever it renders. A
    trim that removes nothing (`{{ . }}{{- .x }}`) changes no byte and is not refused.
    A trim that crosses a newline is the join check's, in `action_refusal`; a `{{-` that
    has a newline among its blanks sits first on its line, which no verdict reads.
    """
    action = text[start:end]
    spans = []
    if TRIM_OPEN.match(action):
        before = start
        while before > 0 and text[before - 1] in COMMENT_TRIM_BLANKS:
            before -= 1
        if before < start:
            spans.append((text.count("\n", 0, start), "`{{-`"))
    if TRIM_CLOSE.search(action):
        landing = end
        while landing < len(text) and text[landing] in COMMENT_TRIM_BLANKS:
            landing += 1
        if end < landing < len(text) and "\n" not in text[end:landing]:
            spans.append((text.count("\n", 0, end - 1), "`-}}`"))
    for number, marker in spans:
        if consequential_line(lines[number]):
            return (
                f"a `{{{{ }}}}` action whose {marker} same-line trim changes line {number + 1} "
                f"({lines[number].strip()!r}), which a line reader takes for a key or a "
                f"`kind:` a verdict reads, so Helm renders that line with other text"
            )
    return ""


def joined_refusal(text: str, lines: list, number: int, at: int) -> str:
    """Why text joined onto the end of line `number` (0-based) is refused, or ""."""
    if not consequential_line(lines[number]):
        return ""
    what = appended_text(text, at, opens_a_block(lines[number]))
    if not what:
        return ""
    return (
        f"a `{{{{ }}}}` trim glues {what} onto line {number + 1} "
        f"({lines[number].strip()!r}), which a line reader takes for a key or a `kind:` a "
        f"verdict reads, so Helm renders that line with other text after it"
    )


def strip_template_comments(text: str, balance: bool = False) -> CommentFree:
    """`text` with every `{{/* */}}` comment cut out and its trim markers applied, as Helm
    does (yaadgaar 1462). Walks the template as Go's lexer does: a `{{` opens an action, a
    literal inside it hides a `}}` or a `{{/*`, and a comment runs to the FIRST `*/`.
    """
    lines = text.split("\n")
    pieces: list = []
    position = 0
    while True:
        start = text.find("{{", position)
        if start < 0:
            pieces.append([position, len(text)])
            break
        pieces.append([position, start])
        opener = COMMENT_OPEN.match(text, start)
        if opener is None:
            end, reason = action_end(text, start + 2)
            if end < 0:
                return CommentFree(text, (), reason)
            reason = action_refusal(text, lines, start, end)
            if reason:
                return CommentFree(text, (), reason)
            pieces.append([start, end])
            position = end
            continue
        close = text.find("*/", opener.end())
        closer = COMMENT_CLOSE.match(text, close) if close >= 0 else None
        if closer is None:
            return CommentFree(
                text, (), "a `{{/*` comment with no valid close, which Helm refuses to parse"
            )
        reason = comment_refusal(text, lines, opener, close, closer, balance)
        position = closer.end()
        if opener.group(0)[2:3] == "-":
            trim_before(pieces, text)
        if closer.group(0)[2:3] != "}":
            while position < len(text) and text[position] in COMMENT_TRIM_BLANKS:
                position += 1
            reason = reason or glued_refusal(text, lines, closer, position)
        if reason:
            return CommentFree(text, (), reason)
    newlines = [i for i, char in enumerate(text) if char == "\n"]
    pieces = [piece for piece in pieces if piece[1] > piece[0]]
    origin = [bisect_left(newlines, pieces[0][0]) + 1 if pieces else 1]
    for first, last in pieces:
        for at in range(first, last):
            if text[at] == "\n":
                origin.append(bisect_left(newlines, at + 1) + 1)
    return CommentFree("".join(text[a:b] for a, b in pieces), tuple(origin))


def trim_before(pieces: list, text: str) -> None:
    """Drop the whitespace Helm's `{{-` removes from what came before it."""
    while pieces:
        start, end = pieces[-1]
        while end > start and text[end - 1] in COMMENT_TRIM_BLANKS:
            end -= 1
        pieces[-1][1] = end
        if end > start:
            return
        pieces.pop()


def read_template(text: str, balance: bool = False) -> CommentFree:
    """The one door every per-line template reader goes through (yaadgaar 623, 1462).

    `balance` is set by the reader that tracks `{{ if }}`/`{{ end }}`, `scan_template`.
    """
    refusal = template_refusal(text)
    if refusal:
        return CommentFree(text, (), refusal)
    return strip_template_comments(text, balance)


def scan_template(text: str) -> Template:
    """Read a Go-templated manifest: where each key sits, and under which guards.

    Template actions are tracked on EVERY line, comments included, because Go's
    text/template executes a `{{- if }}` inside a YAML comment exactly as it
    executes one outside it. Keys are read from non-comment lines only.

    `declares` and `references` used to be collected here and are GONE. `declares`
    lost its only consumer to item 6, which now selects the file BY its declaration
    and made the assertion over it unreachable; `references` was the name-matching
    the item 5 fail-open was built on, and `prestop_sleep` reads the handler's own
    structure instead. Neither is kept as an unread field.
    """
    parsed = read_template(text, balance=True)
    if parsed.reason:
        return Template({}, False, (), parsed.reason)
    keys: dict = {}
    ordered: list = []
    stack: list = []
    balanced = True

    for index, line in enumerate(parsed.text.splitlines()):
        lineno = parsed.lineno(index)
        for action in TEMPLATE_ACTION.finditer(line):
            word = action.group("word")
            if word in BLOCK_OPENERS:
                stack.append((word, read_condition(word, action.group("arg"))))
            elif word == "else":
                # NEITHER A PUSH NOR A POP — an if/else/end is one opener and one
                # `end`, so balance must stay exactly as it was. This REPLACES the
                # top frame; pushing one here would unbalance every chart in the
                # estate, all seven of which carry an inline `{{ else }}` today.
                if not stack:
                    balanced = False
                    continue
                opener, guard = stack[-1]
                if action.group("arg").strip():
                    # `{{- else if X }}` renders when the first condition is false
                    # AND X is true. That is a conjunction, which is not a path.
                    stack[-1] = (opener, Guard(modelled=False))
                else:
                    # The else arm of a `{{ with }}` does NOT rebind `.`, so the
                    # frame stops supplying a dot as well as flipping polarity.
                    stack[-1] = (
                        "if",
                        Guard(
                            path=guard.path,
                            negated=not guard.negated,
                            modelled=guard.modelled,
                            constant=guard.constant,
                        ),
                    )
            elif word == "end":
                if stack:
                    stack.pop()
                else:
                    balanced = False

        body = line.strip()
        if body.startswith("#"):
            continue

        # `- maxSkew: 1` is a key on a sequence item, and the dash is the only
        # thing standing between it and the mapping-key pattern. Rewriting the
        # dash to whitespace keeps the column the key really sits at, so a key
        # inside a list is judged rather than silently skipped — which is what
        # this gate did to every chart's `maxSkew` in its first revision.
        match = KEY_LINE.match(SEQUENCE_ITEM.sub(r"\g<indent>  ", line))
        if match is None:
            continue
        rest = match.group("rest")
        if rest and not rest.startswith((" ", "\t")):
            continue
        dot = ""
        for word, guard in reversed(stack):
            if word == "with":
                dot = guard.path
                break
        # EVERY frame, including the ones this gate cannot read. Dropping those was
        # the fail-open recorded on `Guard` above.
        guards = tuple(guard for _, guard in stack)
        occurrence = KeyOccurrence(
            lineno,
            # YAML's blanks only, so `resolve` sees a literal `35<NBSP>` (yaadgaar 616).
            rest.strip(YAML_BLANKS),
            guards,
            dot,
            match.group("key"),
            len(match.group("indent")),
        )
        keys.setdefault(match.group("key"), []).append(occurrence)
        ordered.append(occurrence)

    return Template(keys, balanced and not stack, tuple(ordered))


def unwrap_action(text: str):
    """`(operand, cast)` inside a `{{ … }}`, wrappers removed, or None when unmodelled.

    Only the wrappers the seven module charts actually write — see the counts beside
    `QUOTE_PIPE` above. `required "…" X` and a trailing `| quote` both render X
    itself, so the value a chart ships is legible through them; `cast` is True when
    one `| int64` sits under them (`INT64_PIPE`), and the caller applies
    `cast_int64`. Anything else returns None and the caller refuses.
    """
    action = TEMPLATE_ACTION_BODY.match(text)
    if action is None:
        return None
    body = action.group("body").strip()
    while True:
        stripped = QUOTE_PIPE.sub("", body).strip()
        if stripped == body:
            break
        body = stripped
    cast = INT64_PIPE.search(body) is not None
    if cast:
        body = INT64_PIPE.sub("", body).strip()
    if REQUIRED_CALL.match(body):
        argument = body[len(REQUIRED_CALL.match(body).group(0)):]
        # Skip the message. It is prose holding dots, semicolons and the word
        # `.Values`, so it must be SKIPPED as a quoted scalar rather than pattern-
        # matched — `end_of_quoted_scalar` is the file's one expression for that.
        end = end_of_quoted_scalar(argument, 0)
        if end == -1:
            return None
        body = argument[end + 1:].strip()
    if not body or "|" in body or "(" in body or " " in body:
        # A pipeline or a call this gate has not been taught. Refused, not guessed.
        return None
    return body, cast


def cast_int64(raw: str):
    """Helm's `| int64` over a values scalar: ('ok', digits) or ('unresolvable', why).

    The identity over a plain whole number the cast keeps exactly, quoted or not;
    every other spelling is refused, because the cast would render a number the
    chart never wrote (see `INT64_PIPE`).
    """
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    if WHOLE_NUMBER.fullmatch(text) is None or abs(int(text)) > EXACT_INTEGER:
        return (
            "unresolvable",
            f"`{raw}` is not a whole number `| int64` keeps exactly. Helm's cast "
            f"truncates a fraction, reads a word as 0, `true` as 1 and a leading "
            f"zero as octal, so the value is refused before the cast, as `{{{{ . }}}}` "
            f"refuses it",
        )
    return "ok", str(int(text))


def resolve(occurrence: KeyOccurrence, values: Values):
    """`resolve_scalar`, refusing a value that carries a Unicode space (yaadgaar 616).

    ONE CHOKE POINT FOR EVERY READER. `as_integer`, `as_boolean`, `cast_int64` and the
    spread checks each call `str.strip()`, which removes U+00A0 and its kin, so a
    literal `35<NBSP>` read as 35 while Helm renders the string "35\u00a0". Every one
    of them reads a resolved value, so the refusal sits here rather than in each.
    """
    state, text = resolve_scalar(occurrence, values)
    found = next((char for char in text if unicode_space(char)), None)
    if state == "ok" and found is not None:
        return (
            "unresolvable",
            f"`{text!r}` carries U+{ord(found):04X}, a Unicode space YAML keeps in the "
            f"scalar, so Helm renders a string, not the value this gate would read",
        )
    return state, text


def resolve_scalar(occurrence: KeyOccurrence, values: Values):
    """The value a key renders to: ('ok', text) or ('unresolvable', why).

    Three outcomes collapse to two names on purpose: a literal in the template
    and a scalar reached through `.Values` are both resolved, and everything else
    — an expression this scan does not model, a `.Values` path absent from
    `values.yaml`, a value that is not a plain scalar — is unresolvable and red.
    """
    text = strip_inline_comment(occurrence.raw_value)
    if text == "":
        return "unresolvable", "the key carries no value"
    if "{{" not in text:
        return "ok", text
    unwrapped = unwrap_action(text)
    if unwrapped is None:
        return "unresolvable", f"an expression this gate does not model: {text}"
    operand, cast = unwrapped

    if operand == ".":
        if not occurrence.dot:
            return "unresolvable", "`{{ . }}` outside a `with .Values...` block"
        path = occurrence.dot
    else:
        rooted = ROOTED_OPERAND.match(operand)
        relative = RELATIVE_OPERAND.match(operand)
        if rooted is not None:
            path = rooted.group("path")
        elif relative is not None and relative.group("path").split(".")[0] not in (
            BUILT_IN_ROOTS
        ):
            # A reference relative to the `.` a `with` bound: inside
            # `{{- with .Values.topologySpread }}`, `{{ .maxSkew }}` IS
            # `.Values.topologySpread.maxSkew`, and it is the only spelling Helm
            # renders there — `.Values` is unreachable from that scope. Refusing it
            # made item 1's legitimate shape unprovable as well as unusable.
            if not occurrence.dot:
                return (
                    "unresolvable",
                    f"`{operand}` is relative to a `with` block and there is none",
                )
            path = f"{occurrence.dot}.{relative.group('path')}"
        else:
            return "unresolvable", f"an expression this gate does not model: {text}"

    if not values.modelled:
        return "unresolvable", f"values.yaml carries {values.reason}"
    if values.truth(path) == GUARD_UNMODELLED:
        return (
            "unresolvable",
            f"values.yaml sets `{path}` to a construct this gate does not model — an "
            f"anchor, an alias, a sequence, a flow collection, a template "
            f"expression, a Unicode space at the value's edge, text after its "
            f"closing quote, or a plain value holding a colon followed by a space, a "
            f"tab or the end of the line. This is NOT a claim that `{path}` is unset",
        )
    raw = values.raw(path)
    if raw is None:
        return "unresolvable", f"values.yaml sets no plain scalar at `{path}`"
    if cast:
        return cast_int64(raw)
    text = raw.strip()
    if re.fullmatch(r"[+-]?[0-9]+", text) and abs(int(text)) >= EXPONENT_FROM:
        # An UNQUOTED values number is float64 in the template, and the plain
        # `{{ . }}` prints it in exponent form from a million up (yaadgaar 602):
        # 1000000 -> `1e+06`, 1234567 -> `1.234567e+06`, measured on helm v4.3.0
        # and v3.18.4. A quoted string and a literal in the template print as
        # written, and never reach this line with a number.
        return (
            "unresolvable",
            f"`{raw}` is a values-file number of a million or more, and Helm "
            f"renders it through `{{{{ . }}}}` in exponent form (1000000 as "
            f"`1e+06`), not as the integer the chart wrote. Write `| int64`, "
            f"which renders it whole",
        )
    return "ok", raw


# --------------------------------------------------------------- the verdicts


@dataclass(frozen=True)
class Finding:
    chart: str
    field: str
    message: str


@dataclass
class Verdict:
    chart: str
    judged: bool
    assertions: int = 0
    findings: list = None
    note: str = ""

    def __post_init__(self):
        if self.findings is None:
            self.findings = []


class Judge:
    """One chart's assertions. Every check increments the count it is judged by."""

    def __init__(self, verdict: Verdict, field: str):
        self.verdict = verdict
        self.field = field

    def assert_that(self, held: bool, message: str) -> bool:
        self.verdict.assertions += 1
        if not held:
            self.verdict.findings.append(
                Finding(self.verdict.chart, self.field, message)
            )
        return held


def guard_verdict(occurrences, values: Values):
    """Which occurrences of a key can render, and what blocks the others.

    Returns `(renderable, blocking)`. `renderable` holds the occurrences whose every
    enclosing guard is on; `blocking` is the `(occurrence, guard, state)` that
    decided against one of the rest, preferring an unmodelled guard because "this
    gate cannot tell" outranks "that branch is off".

    THIS IS WHAT MAKES `{{- else }}` LEGIBLE (ledger 897 item 4). An
    `{{- if X }}…{{- else }}…{{- end }}` pair is TWO occurrences of the same key with
    opposite polarity, so exactly one of them renders — and the shipped gate read
    only `template.first()`, judged the if-branch, found its guard false and reported
    that the field renders nothing while the else arm renders it correctly.
    """
    renderable = []
    blocking = None
    for occurrence in occurrences:
        blocked = None
        for guard in occurrence.guards:
            state = guard_state(guard, values)
            if state != GUARD_ON:
                blocked = (occurrence, guard, state)
                break
        if blocked is None:
            renderable.append(occurrence)
        elif blocking is None or blocked[2] == GUARD_UNMODELLED:
            blocking = blocked
    return renderable, blocking


def guard_message(blocking, field: str, where: str, tail: str = "", values=None) -> str:
    """Why a guard stops a field rendering. FOUR CAUSES, FOUR MESSAGES (ledger 897).

    The shipped gate printed "values.yaml leaves it off" for all four, which is a
    claim about the chart and was false for three of them. Every case is still red;
    what changes is that the gate now names the one it found.
    """
    if blocking is None:
        # Nothing blocked the field, so the caller's assertion holds and this string
        # is never printed. `assert_that` takes its message eagerly.
        return ""
    occurrence, guard, state = blocking
    named = f"`{guard.path}`" if guard.path else "its condition"
    prefix = f"{where}:{occurrence.lineno} renders `{field}` only when "
    if not guard.modelled:
        return (
            f"{where}:{occurrence.lineno} — `{field}` sits inside a "
            f"`{{{{ if }}}}`/`{{{{ with }}}}` condition this gate does not model, so "
            f"it cannot tell whether the field renders. A guard it cannot read is "
            f"REFUSED rather than ignored: treating it as always-true passes a chart "
            f"whose field renders nothing. Write the condition over a single "
            f"`.Values` path, or set the field unguarded.{tail}"
        )
    if state == GUARD_UNMODELLED and values is not None and not values.modelled:
        # The whole file is refused, so no path was read to a construct (yaadgaar 623).
        return (
            f"{prefix}{named} is on, and values.yaml cannot be read by this gate: "
            f"{values.reason}. The chart is refused because this gate cannot tell "
            f"whether the field renders.{tail}"
        )
    if state == GUARD_UNMODELLED:
        return (
            f"{prefix}{named} is on, and values.yaml sets {named} to a construct this "
            f"gate does not model — an anchor, an alias, a sequence, a flow "
            f"collection, a template expression, a Unicode space at the value's edge, "
            f"text after its closing quote, or a plain value holding a colon followed "
            f"by a space, a tab or the end of the line. The chart is refused because this "
            f"gate cannot tell whether the field renders. It is NOT a claim that "
            f"{named} is unset.{tail}"
        )
    if state == GUARD_ABSENT:
        return (
            f"{prefix}{named} is on, and values.yaml sets no {named} at all — so the "
            f"field renders nothing.{tail}"
        )
    return (
        f"{prefix}{named} is on, and values.yaml sets {named} to a value Go reads as "
        f"false — so the field renders nothing.{tail}"
    )


def renders(
    judge: Judge,
    template: Template,
    values: Values,
    key: str,
    where: str,
    absent: str,
    tail: str = "",
):
    """The occurrences of `key` that RENDER, or `[]` when the chart is refused.

    Two assertions in the order they can fail: the key exists at all, and some
    occurrence of it survives its enclosing guards.

    EVERY BASELINE FIELD GOES THROUGH HERE, and that uniformity is the fix rather
    than an incidental tidy-up. The ledger 897 guard work first landed on
    `terminationGracePeriodSeconds` and the `topologySpreadConstraints` presence
    check only, because those two were the shapes the review named; the other five
    lookups kept `template.first()` and evaluated no guard at all. Both defects
    survived there, one in each direction, and both were measured on a scratch copy
    of `iam`'s chart:

      * FALSE REFUSAL — an `{{- if }}`/`{{- else }}` pair over
        `automountServiceAccountToken` reported "resolves to `true`, not `false`"
        about a chart that renders `false`, because `first()` returns the branch
        that does not render.
      * FAIL-OPEN, and the worse half — `automountServiceAccountToken`,
        `serviceAccountName` and `whenUnsatisfiable` behind a guard that is OFF all
        passed with exit 0 while rendering NOTHING. A `whenUnsatisfiable` that
        renders nothing takes the API default `DoNotSchedule`, which is the hang
        this gate exists to prevent, reported green.

    A per-field hand-rolled preamble is what allowed five of seven fields to differ
    from the two that were fixed. One function is what stops the next one.
    """
    occurrences = template.keys.get(key, [])
    if not judge.assert_that(bool(occurrences), absent):
        return []
    renderable, blocking = guard_verdict(occurrences, values)
    # An unmodelled guard ANYWHERE over this key means the gate cannot say whether
    # the field renders, even if another occurrence of it plainly does.
    undecided = blocking is not None and blocking[2] == GUARD_UNMODELLED
    if not judge.assert_that(
        bool(renderable) and not undecided,
        guard_message(blocking, key, where, tail, values),
    ):
        return []
    return renderable


def find_charts(root: Path):
    """Every chart directory under `root`, outermost first, vendored ones pruned."""
    found = []
    for path in sorted(root.rglob("Chart.yaml")):
        parts = set(path.relative_to(root).parts[:-1])
        if parts & PRUNED_DIRECTORIES:
            continue
        found.append(path.parent)
    return found


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def unreadable_templates(templates: Path) -> list:
    """`(path, reason)` for each template file the per-line readers cannot read
    (yaadgaar 623, 1462): the nine line breaks, a Unicode space in an action, a comment
    or a literal this gate does not model. `declared_kinds` and `unattributed_deployments`
    read the text `read_template` gives, which is the original for such a file, so
    `judge_chart` refuses the chart before it uses either answer.
    """
    found: list = []
    if not templates.is_dir():
        return found
    for path in sorted(templates.rglob("*")):
        if not path.is_file() or path.suffix not in (".yaml", ".yml"):
            continue
        reason = read_template(read(path)).reason
        if reason:
            found.append((path, reason))
    return found


def declared_kinds(templates: Path) -> dict:
    """Which template FILE under `templates/` declares each `kind:`, by kind.

    The paths are load-bearing rather than diagnostic (ledger 897 item 6): they are
    how `judge_chart` finds the pod spec. De-duplicated, because a file is one
    declarer however many times it spells the line.
    """
    by_kind: dict = {}
    if not templates.is_dir():
        return by_kind
    for path in sorted(templates.rglob("*")):
        if not path.is_file() or path.suffix not in (".yaml", ".yml"):
            continue
        for line in read_template(read(path)).text.splitlines():
            if line.lstrip().startswith("#"):
                continue
            kind = KIND_LINE.match(line.rstrip())
            if kind is not None:
                found = by_kind.setdefault(kind.group("kind"), [])
                if path not in found:
                    found.append(path)
    return by_kind


def unreadable_kind_lines(templates: Path) -> list:
    """`(file, line)` for each column-0 `kind:` line an action follows, which `KIND_LINE`
    cannot read (yaadgaar 1465).

    Helm renders the line with the action's output after the key, so the kind it reads
    is not the one the line shows. ADR-1898: a shape the reader does not model is
    refused, never skipped. Comments, `{{/* */}}` comments and a trailing YAML comment
    are not actions, and an indented `kind:` is a nested field, not an object's kind.
    """
    found: list = []
    if not templates.is_dir():
        return found
    for path in sorted(templates.rglob("*")):
        if not path.is_file() or path.suffix not in (".yaml", ".yml"):
            continue
        for line in read_template(read(path)).text.splitlines():
            trimmed = line.rstrip()
            if (
                KIND_KEY_LINE.match(trimmed)
                and "{{" in trimmed
                and KIND_LINE.match(trimmed) is None
            ):
                found.append((path, trimmed))
    return found


def indented_kind_action(line: str) -> bool:
    """An indented `kind:` line an action follows, which no indented regex reads (1472)."""
    return (
        line.lstrip().startswith("kind:")
        and "{{" in line
        and INDENTED_KIND_LINE.match(line) is None
    )


def unattributed_deployments(templates: Path) -> list:
    """Template files with a YAML DOCUMENT holding an INDENTED `kind: Deployment`
    and NO column-0 `kind:` of its own.

    Counting declarers is column-0 only (yaadgaar 1257), so such a document would drop
    to "renders no Deployment" and be skipped in silence, which loses the coverage
    the old loose match gave. The gate cannot say which object the indented line
    belongs to, so `judge_chart` refuses. The rule is per document (`---` at column
    0), not per file: an earlier document's `kind:` must not excuse a later one. A
    document whose indented line sits under its OWN column-0 `kind:` (an HPA's
    scaleTargetRef) is not listed.
    """
    found: list = []
    if not templates.is_dir():
        return found
    for path in sorted(templates.rglob("*")):
        if not path.is_file() or path.suffix not in (".yaml", ".yml"):
            continue
        documents: list = [[]]
        for line in read_template(read(path)).text.splitlines():
            if line.lstrip().startswith("#"):
                continue
            if line.startswith("---"):
                documents.append([])
                continue
            documents[-1].append(line.rstrip())
        for lines in documents:
            if any(KIND_LINE.match(line) for line in lines):
                continue
            if any(
                INDENTED_DEPLOYMENT_LINE.match(line) or indented_kind_action(line)
                for line in lines
            ):
                found.append(path)
                break
    return found


def block_of(template: Template, opener: KeyOccurrence):
    """The key occurrences NESTED UNDER `opener`, by YAML indentation.

    The block a mapping key opens runs from the line after it to the first later key
    at its own indentation or shallower. That is the whole positional model, and
    stating its size matters: the ledger 897 car filed the defect below rather than
    fixing it because it believed scoping a key to a block needed a positional model
    this scan did not have. It needed one `indent` field, one line-ordered tuple and
    this loop.

    WHAT IT DOES NOT MODEL, so nobody reads more into it. A flow mapping —
    `lifecycle: {preStop: {sleep: {seconds: 5}}}` — puts no inner key on a line of its
    own, so `preStop` never enters `template.keys` and `prestop_sleep` sees a chart
    with no handler, exactly as it did before ledger 911. No module chart writes one,
    and widening the hand scan to flow collections is a change to the scanner the
    PyYAML differential covers rather than a change to this function.
    """
    inside = []
    for occurrence in template.ordered:
        if occurrence.lineno <= opener.lineno:
            continue
        if occurrence.indent <= opener.indent:
            break
        inside.append(occurrence)
    return inside


def prestop_sleep(template: Template, values: Values):
    """The preStop sleep the grace floor must cover: ('ok', seconds) or ('no', why).

    THE ONE FAIL-OPEN THIS GATE SHIPPED (ledger 897 item 5), and the worst defect in
    it. The floor's sleep term was added only when the literal dotted path
    `preStopSleepSeconds` appeared in `template.references` AND in `values.yaml`, so
    a term DISCOVERED BY NAME silently became 0 whenever the name was anything else:
    a hardcoded `sleep: seconds: 5`, or a differently-named value. Measured against
    `iam`'s real chart with the value inlined as a literal 5 and the grace period cut
    to 32 — 25 assertions, 0 findings, exit 0, and a pod that gets 27s for a 25s
    drain plus a 5s exit. The floor dropped from 35 to 30 with nothing said.

    A DERIVED BOUND WHOSE TERMS ARE DISCOVERED BY NAME MUST REFUSE WHEN IT CANNOT
    FIND A TERM IT EXPECTS, never quietly compute a weaker bound. So the sleep is
    read from the TEMPLATE's own preStop handler — the structure that renders it —
    rather than from a values key this gate hopes is spelled a particular way:

      * no `preStop` key at all      -> 0, and the floor is ADR-0601's 25 + 5 = 30.
      * a `preStop` whose block does not render -> 0, for the same reason.
      * a `sleep: seconds:` that resolves      -> that number, whatever it is named.
      * anything else — an `exec` handler, a `seconds:` this gate cannot resolve —
        -> REFUSED. An `exec` handler's duration is not knowable from the chart, and
        assuming 0 is exactly the fail-open above.

    THE SLEEP IS FOUND BY POSITION, NOT BY KEY NAME (ledger 911), and that residual is
    the same class as the fail-open above rather than a tidy-up. Reading the handler's
    structure fixed WHICH FILE the term came from and left the term itself discovered
    by an unqualified `seconds:` anywhere in the template. `SleepAction` is equally
    valid under `postStart`, and a `postStart` sleep is not time kubelet spends
    draining — it runs at startup — so pricing it into the grace-period floor is a
    FALSE REFUSAL of a legitimate chart. Measured on `yadgarhq/iam`'s real chart at
    `origin/main` with a `postStart: sleep: seconds: 20` added beside its own 5s
    `preStop`: "`terminationGracePeriodSeconds: 35` is below the floor of 50s (25
    DRAIN_BUDGET + 5 exit margin + 20 preStop sleep)" — a number no `preStop` in that
    chart sets, attributed to `preStop` by name. Latent at the time only because every
    module chart holds exactly one `seconds:` key and it is the right one.

    IT POINTED BOTH WAYS, which the filing did not record. The same unqualified lookup
    also let a `postStart` sleep SATISFY the `exec`-handler refusal three paragraphs
    up: a chart whose `preStop` is an `exec` — a duration not knowable from the chart —
    found `seconds:` under `postStart`, priced THAT as the drain sleep and passed.
    Measured on the same `iam` tree with `preStop: exec: command: [sh, -c, sleep 5]`, a
    `postStart` sleep of 7 and the grace period at 40: v1.21.1 reports "OK — 1 charts,
    1 judged, 30 assertions evaluated, 0 findings", exit 0. So the residual was a FALSE
    REFUSAL and a FAIL-OPEN wearing one lookup, and only the first half had been filed.

    So `seconds` is taken from `block_of` the `preStop` key rather than from
    `template.keys`. Every `preStop` occurrence contributes its own block, because an
    `{{- if }}`/`{{- else }}` pair is two of them and `guard_verdict` below decides
    which renders.
    """
    openers = template.keys.get("preStop", [])
    if not openers:
        return "ok", 0
    occurrences = [
        occurrence
        for opener in openers
        for occurrence in block_of(template, opener)
        if occurrence.key == "seconds"
    ]
    if not occurrences:
        return (
            "no",
            "the template sets a `preStop` handler with no `sleep: seconds:` under "
            "it. An `exec` handler's duration is not knowable from the chart, so the "
            "grace-period floor cannot be computed — and assuming no sleep is the "
            "fail-open ADR-0601's bound exists to close",
        )
    renderable, blocking = guard_verdict(occurrences, values)
    # AN UNMODELLED GUARD REFUSES WHETHER OR NOT ANOTHER preSTOP RENDERS (yaadgaar
    # 622 review), the rule `renders()` applies. Checked only when nothing rendered,
    # a 5s sleep behind `short: true` hid a 30s one behind `long: &a 1`, which Helm
    # renders: the floor fell from 60s to 35s with nothing said.
    if blocking is not None and blocking[2] == GUARD_UNMODELLED:
        return (
            "no",
            "this gate cannot tell whether the `preStop` sleep renders, because "
            "its guard is a construct it does not model, so the grace-period "
            "floor cannot be computed",
        )
    if not renderable:
        # The handler is guarded off, so no sleep renders and the floor is the bare
        # drain plus exit margin.
        return "ok", 0
    longest = 0
    for occurrence in renderable:
        state, text = resolve(occurrence, values)
        if state != "ok":
            return (
                "no",
                f"the `preStop` sleep at line {occurrence.lineno} cannot be "
                f"resolved ({text}), so the grace-period floor cannot be computed",
            )
        seconds = as_integer(text)
        if seconds is None:
            return (
                "no",
                f"the `preStop` sleep at line {occurrence.lineno} resolves to "
                f"`{text}`, which is not an integer number of seconds, so the "
                f"grace-period floor cannot be computed. {NO_LEADING_ZERO}",
            )
        longest = max(longest, seconds)
    return "ok", longest


def judge_grace(judge: Judge, template: Template, values: Values, where: str) -> None:
    """`terminationGracePeriodSeconds >= DRAIN_BUDGET + EXIT_MARGIN + preStop sleep`."""
    field = "terminationGracePeriodSeconds"
    renderable = renders(
        judge,
        template,
        values,
        field,
        where,
        f"{where} sets no `{field}`. ADR-0601 bounds the "
        f"pod's grace period against `DRAIN_BUDGET`; a chart that does not set it "
        f"inherits kubelet's default, and the bound then holds by accident.",
    )
    if not renderable:
        return

    state, sleep = prestop_sleep(template, values)
    if not judge.assert_that(
        state == "ok",
        f"{where} — `{field}` cannot be judged: {sleep}. ADR-0601's floor is "
        f"{DRAIN_BUDGET_SECONDS} DRAIN_BUDGET + {EXIT_MARGIN_SECONDS} exit margin "
        f"PLUS the preStop sleep, so a sleep this gate cannot price makes the bound "
        f"unknowable rather than smaller.",
    ):
        return
    floor = DRAIN_BUDGET_SECONDS + EXIT_MARGIN_SECONDS + sleep

    for occurrence in renderable:
        state, text = resolve(occurrence, values)
        if not judge.assert_that(
            state == "ok",
            f"{where}:{occurrence.lineno} — `{field}` cannot be resolved: {text}.",
        ):
            continue
        grace = as_integer(text)
        if not judge.assert_that(
            grace is not None,
            f"{where}:{occurrence.lineno} — `{field}` resolves "
            f"to `{text}`, which is not an integer number of seconds. "
            f"{NO_LEADING_ZERO}",
        ):
            continue
        judge.assert_that(
            grace >= floor,
            f"{where}:{occurrence.lineno} — `{field}: {grace}` "
            f"is below the floor of {floor}s "
            f"({DRAIN_BUDGET_SECONDS} DRAIN_BUDGET + {EXIT_MARGIN_SECONDS} exit "
            f"margin + {sleep} preStop sleep). ADR-0601: the grace period covers the "
            f"preStop sleep PLUS the drain after it, and going UNDER is the only "
            f"direction that breaks the bound. Raise the grace period or lower the "
            f"sleep; the 35 the estate ships is this arithmetic, not a magic number.",
        )


def judge_service_account(
    judge: Judge, template: Template, values: Values, kinds: dict, where: str
) -> None:
    """A ServiceAccount the workload owns, named by the pod, with no API token."""
    judge.assert_that(
        "ServiceAccount" in kinds,
        "no template under `chart/templates/` declares `kind: ServiceAccount`. "
        "Without one the pod runs as the namespace's `default` account, shared "
        "with every other unnamed workload, and a permission cannot be granted to "
        "this workload without granting it to all of them.",
    )
    renders(
        judge,
        template,
        values,
        "serviceAccountName",
        where,
        f"{where} sets no `serviceAccountName`, so the pod takes the namespace's "
        f"`default` account whatever the chart's own ServiceAccount says.",
    )
    for mounted in renders(
        judge,
        template,
        values,
        "automountServiceAccountToken",
        where,
        f"{where} sets no `automountServiceAccountToken`. The default is to mount "
        f"a Kubernetes API token into a pod that calls no API.",
    ):
        state, text = resolve(mounted, values)
        if judge.assert_that(
            state == "ok",
            f"{where}:{mounted.lineno} — `automountServiceAccountToken` cannot be "
            f"resolved: {text}.",
        ):
            judge.assert_that(
                as_boolean(text) is False,
                f"{where}:{mounted.lineno} — `automountServiceAccountToken` "
                f"resolves to `{text}`, not `false`. Set on the pod spec because "
                f"the pod spec wins, and because it is what a reader of this file "
                f"sees.",
            )


def judge_topology_spread(
    judge: Judge, template: Template, values: Values, where: str
) -> None:
    """A hostname spread at `maxSkew: 1`, and `ScheduleAnyway` rather than a hang."""
    if not renders(
        judge,
        template,
        values,
        "topologySpreadConstraints",
        where,
        f"{where} sets no `topologySpreadConstraints`. With `replicaCount: 2` and "
        f"nothing spreading them, both replicas may land on one node and a node "
        f"reboot takes the whole Service; today's even split is a scheduler "
        f"coincidence.",
        tail=(
            " Unlike `networkPolicy.enabled`, this has no D80 argument for being "
            "off: a spread constraint needs no CRD and installs on a bare cluster."
        ),
    ):
        return

    # THE THREE SPREAD SCALARS GO THROUGH `renders` TOO, and the middle one is why
    # it matters most here: a `whenUnsatisfiable` guarded off renders NOTHING, and
    # the constraint then takes the API default `DoNotSchedule` — the hang the
    # docstring above describes. Judging the key without its guard reported that
    # green.
    for skew in renders(
        judge,
        template,
        values,
        "maxSkew",
        where,
        f"{where} — the `topologySpreadConstraints` block sets no `maxSkew`.",
    ):
        state, text = resolve(skew, values)
        if judge.assert_that(
            state == "ok",
            f"{where}:{skew.lineno} — `maxSkew` cannot be resolved: {text}.",
        ):
            number = as_integer(text)
            judge.assert_that(
                number is not None and number >= 1,
                f"{where}:{skew.lineno} — `maxSkew` resolves to `{text}`, which is "
                f"not a positive integer. {NO_LEADING_ZERO}",
            )

    for key in renders(
        judge,
        template,
        values,
        "topologyKey",
        where,
        f"{where} — the `topologySpreadConstraints` block sets no `topologyKey`.",
    ):
        state, text = resolve(key, values)
        if judge.assert_that(
            state == "ok",
            f"{where}:{key.lineno} — `topologyKey` cannot be resolved: {text}.",
        ):
            judge.assert_that(
                text.strip().strip("'\"") != "",
                f"{where}:{key.lineno} — `topologyKey` resolves to an empty value.",
            )

    for strength in renders(
        judge,
        template,
        values,
        "whenUnsatisfiable",
        where,
        f"{where} — the `topologySpreadConstraints` block sets no "
        f"`whenUnsatisfiable`, so it takes the API default `DoNotSchedule`.",
    ):
        state, text = resolve(strength, values)
        if judge.assert_that(
            state == "ok",
            f"{where}:{strength.lineno} — `whenUnsatisfiable` cannot be resolved: "
            f"{text}.",
        ):
            judge.assert_that(
                text.strip().strip("'\"") == REQUIRED_WHEN_UNSATISFIABLE,
                f"{where}:{strength.lineno} — `whenUnsatisfiable` resolves to "
                f"`{text}`, not `{REQUIRED_WHEN_UNSATISFIABLE}`. On two "
                f"schedulable nodes, `maxSurge: 1` puts three pods on two nodes "
                f"for the length of a roll — a skew of 2 against `maxSkew: 1`. A "
                f"required constraint leaves the surge pod Pending and, with "
                f"`maxUnavailable: 0`, the rollout neither proceeds nor fails. It "
                f"hangs, with no error.",
            )


def judge_network_policy(judge: Judge, kinds: dict) -> None:
    """The chart ships a policy template. Whether it is ON is not this gate's business."""
    judge.assert_that(
        "NetworkPolicy" in kinds,
        "no template under `chart/templates/` declares `kind: NetworkPolicy`. "
        "Ledger 511 puts one ingress policy in each module's own chart, selecting "
        "that module's `app:` label. This gate asks only that the template exist: "
        "`enabled: false` is the correct default under D80, because a module chart "
        "must stay installable on a bare cluster, and switching the policy on is "
        "the reference deployment's business.",
    )


BASELINE_HOOK = "chart-baseline"
POLICY_HOOK = "chart-network-policy"


@dataclass(frozen=True)
class Part:
    """One published half of this gate: its floors, and the sentence it prints.

    LEDGER 511 PUT FOUR FIELDS IN ONE GATE AND ADR-0685 SPLIT IT ALONG THE BOUNDARY OF
    WHERE ITS SUBJECTS LIVE. Three of the four are properties of the chart's own pod
    spec. The fourth asks whether a template declares `kind: NetworkPolicy`, and for
    `yadgarhq/gateway` that policy legitimately does NOT live in the chart: its ingress
    source is the Envoy Gateway data plane, and putting a policy validated against one
    ingress implementation in a module chart is D80's first bullet, so the policy lives
    in `yadgarhq/deploy` as `infra/network-policies/gateway-ingress.yaml`. One correct
    assertion was therefore costing that repository the other three — ADR-0584 forbids
    adopting a gate in a repository it hard-fails, so `gateway` could adopt none of it.

    THE SPLIT NEEDS NO EXEMPTION, AND THAT IS THE POINT. An exemption keyed on an
    in-tree fact was considered and is rejected by ADR-0685 by name: `kind: HTTPRoute`
    discriminates `gateway` from the other six today, but it encodes "ships an
    HTTPRoute" while the reason is "is edge-facing", so the next edge-facing module
    inherits the exemption with nothing red. A fact that merely correlates with the
    reason is not the reason. Splitting the gate and adopting each half per repository
    leaves nothing to exempt.

    ONE FILE, TWO `entry:` LINES, and not two scripts. The floors, the chart walk and
    the success line are one mechanism, and `.pre-commit-hooks.yaml` already passes
    arguments to a script hook (`no_test_skips.py --run-pytest`). Two files would be two
    copies of the three floors — the five md5-identical copies ADR-0569's gate had, and
    the drift this file's own header argues against publishing to avoid.

    `--part` HAS NO DEFAULT. A default would make a bare invocation mean one half
    without saying so, which is the "inferred from which hooks a repository happens to
    reference" reading ADR-0685 forbids. Every invocation names its half.
    """

    hook: str
    minimum_charts: int
    minimum_assertions: int
    examined: str
    declined: str
    sibling: str

    def scope(self) -> str:
        """What this half examined, what it did NOT, and what it cannot know.

        ADR-0685: "a module can be partially covered, and partial coverage must be
        legible in the success line rather than inferred from which hooks a repository
        happens to reference." So the omission is stated POSITIVELY, on the pass as
        well as on the failure, and it names the hook that covers it.

        THE LAST CLAUSE IS THE LOAD-BEARING ONE. This process cannot see the consumer's
        `.pre-commit-config.yaml` — it is handed a tree and a part — so it must not
        imply the other half ran. Before the split a green `chart-baseline` meant four
        fields; after it, an unqualified green line would silently mean three, and a
        reader carrying the old meaning would be wrong with nothing to correct them.
        This sentence is what corrects them.
        """
        return (
            f"{self.hook}: examined {self.examined}. It did NOT examine "
            f"{self.declined} — the `{self.sibling}` hook is what does, and this run "
            f"cannot say whether this repository references it (ADR-0685 split the "
            f"gate; ADR-0577 makes adoption per repository). A {self.hook} verdict, "
            f"green or red, covers part of a chart's baseline and never the whole "
            f"of it."
        )


PARTS = {
    BASELINE_HOOK: Part(
        hook=BASELINE_HOOK,
        minimum_charts=MINIMUM_CHARTS,
        minimum_assertions=MINIMUM_ASSERTIONS,
        examined=(
            "the grace period against ADR-0601's floor, a dedicated ServiceAccount "
            "with no API token, and a hostname topology spread that cannot hang a roll"
        ),
        declined="whether a template declares `kind: NetworkPolicy`",
        sibling=POLICY_HOOK,
    ),
    POLICY_HOOK: Part(
        hook=POLICY_HOOK,
        minimum_charts=MINIMUM_POLICY_CHARTS,
        minimum_assertions=MINIMUM_POLICY_ASSERTIONS,
        examined="whether a template declares `kind: NetworkPolicy`",
        declined=(
            "the grace period, the ServiceAccount or the topology spread — this half "
            "reads `kind:` lines and neither the pod spec nor `values.yaml`"
        ),
        sibling=BASELINE_HOOK,
    ),
}


def judge_chart(chart: Path, root: Path, part: Part) -> Verdict:
    """One chart, judged by ONE HALF of the gate (ledger 911).

    SUBJECTHOOD IS THE SAME QUESTION FOR BOTH HALVES, and keeping it so is what makes
    the `judged == charts` floor mean the same thing in each: a chart that renders a
    Deployment is a module workload, and a module workload is what ledger 511's four
    fields are about. A chart rendering none — a library chart, a chart of CRDs — is
    not judged by either half, so the two halves always see the same chart set and
    neither can be silently narrower than the other.

    WHAT DIFFERS IS EVERYTHING AFTER THAT. `chart-network-policy` reads `kind:` lines
    and NOTHING else — see `judge_policy_template`.
    """
    relative = chart.relative_to(root).as_posix() or "."
    verdict = Verdict(chart=relative, judged=False)

    unreadable = unreadable_templates(chart / "templates")
    if unreadable:
        verdict.judged = True
        for path, reason in unreadable:
            verdict.findings.append(
                Finding(
                    relative,
                    "template",
                    f"{path.relative_to(root).as_posix()} carries {reason}, so this gate "
                    f"cannot tell which lines Helm renders. The chart is refused rather "
                    f"than passed.",
                )
            )
        verdict.assertions += 1
        return verdict

    unread = unreadable_kind_lines(chart / "templates")
    if unread:
        verdict.judged = True
        for path, line in unread:
            verdict.findings.append(
                Finding(
                    relative,
                    "kind-line",
                    f"{path.relative_to(root).as_posix()} has `{line}`, an action after the "
                    f"kind value, so Helm renders a kind this gate cannot read. The chart "
                    f"is refused rather than passed.",
                )
            )
        verdict.assertions += 1
        return verdict

    kinds = declared_kinds(chart / "templates")
    declarers = kinds.get("Deployment", [])
    unattributed = unattributed_deployments(chart / "templates")
    if unattributed:
        verdict.judged = True
        verdict.findings.append(
            Finding(
                relative,
                "deployment",
                f"{', '.join(sorted(path.name for path in unattributed))} declares "
                f"`kind: Deployment` at an indent this gate cannot attribute: the "
                f"file has no top-level `kind:` line. Only a top-level `kind:` counts "
                f"as an object's kind, so this chart is refused rather than skipped "
                f"as a chart with no Deployment.",
            )
        )
        verdict.assertions += 1
        return verdict
    if not declarers:
        verdict.note = "renders no Deployment"
        return verdict

    if part.hook == POLICY_HOOK:
        return judge_policy_template(verdict, kinds)
    return judge_deployment_fields(verdict, chart, root, kinds, declarers)


def judge_policy_template(verdict: Verdict, kinds: dict) -> Verdict:
    """`chart-network-policy`: the policy-template assertion, and nothing else.

    THIS PATH DELIBERATELY DOES NOT TOUCH THE DEPLOYMENT TEMPLATE OR `values.yaml`,
    and that is a fail-open this split would otherwise have shipped. The pre-split
    `judge_chart` asserts `template.balanced` first and RETURNS on failure, so a chart
    whose Go template does not balance never reaches the policy check. Had this half
    reused that path, an unbalanced deployment template would have produced
    `judged=True` with no assertion about the policy at all — a chart declaring no
    `kind: NetworkPolicy` passing this half because a DIFFERENT file is malformed. The
    policy assertion needs `declared_kinds` and nothing more, so it is given nothing
    more, and `balanced` / `values.modelled` / two-Deployment are now structurally
    irrelevant here rather than relevant-and-handled.

    TWO BEHAVIOUR DELTAS FOLLOW, both deliberate, neither visible in the seven-tree
    sweep because no module chart has either shape. A chart with two `kind: Deployment`
    templates is refused by `chart-baseline` — it has no rule for choosing a pod spec —
    and PASSES here, because a policy template is not a pod spec. A chart whose
    deployment template is unbalanced is likewise refused there and judged here.
    """
    verdict.judged = True
    judge_network_policy(Judge(verdict, "network-policy"), kinds)
    return verdict


def judge_deployment_fields(
    verdict: Verdict, chart: Path, root: Path, kinds: dict, declarers: list
) -> Verdict:
    """`chart-baseline`: the three deployment-shaped fields, over one pod spec."""
    relative = verdict.chart
    # THE POD SPEC IS FOUND BY THE FACT, NOT BY THE FILENAME (ledger 897 item 6).
    # The shipped gate read `templates/deployment.yaml` while `declared_kinds` scanned
    # all of `templates/`, so a chart whose Deployment lives at another filename was
    # judged against whatever that path happened to hold. Measured on a scratch copy
    # of `iam`'s real chart with the workload moved to `workload.yaml` and a ConfigMap
    # left at `deployment.yaml`: FIVE findings, of which FOUR were false — the real
    # template sets every field they said were missing. Keying on the declaration is
    # the same property the ServiceAccount and NetworkPolicy checks already have, and
    # it makes the strictness argument stronger rather than weaker: the Deployment is
    # now judged wherever it is, instead of being unjudged whenever it moves.
    if len(declarers) > 1:
        verdict.judged = True
        verdict.findings.append(
            Finding(
                relative,
                "deployment",
                f"{len(declarers)} templates declare `kind: Deployment`: "
                f"{', '.join(sorted(path.name for path in declarers))}. This gate "
                f"judges ONE pod spec per chart and has no rule for choosing among "
                f"them, so it refuses rather than judging an arbitrary one and "
                f"reporting a verdict over part of the chart.",
            )
        )
        verdict.assertions += 1
        return verdict

    deployment = declarers[0]
    verdict.judged = True
    template = scan_template(read(deployment))
    values = scan_values(read(chart / "values.yaml"))
    where = (deployment.relative_to(root)).as_posix()

    structure = Judge(verdict, "template")
    if not structure.assert_that(
        template.balanced,
        f"{where} carries {template.reason}, so this gate cannot tell which lines Helm "
        f"renders. The chart is refused rather than passed."
        if template.reason
        else f"{where} — the Go template's `{{{{ if }}}}`/`{{{{ with }}}}`/`{{{{ end }}}}` "
        f"actions do not balance, so this gate cannot tell which values guard which "
        f"field.",
    ):
        return verdict
    # A `declares no kind: Deployment` assertion used to sit here. It is DELETED
    # rather than kept, because item 6 made it tautological: the file being scanned is
    # now the one `declared_kinds` picked BY that declaration, using the same
    # `KIND_LINE` over the same text, so the check could no longer fail. A check whose
    # failure branch is unreachable reads as coverage and is worse than its absence —
    # this file's own docstring makes that argument about parse failures. It costs one
    # assertion on every chart, which is why the per-chart count moved 26 -> 25 at
    # ledger 897. Read that as the arithmetic of ONE deletion and not as the current
    # total: ledger 894 and 896 added assertions after it, and ledger 911 moved the
    # NetworkPolicy assertion to the other half, so this half evaluates 29 per chart
    # today. The count a run reports is in its own success line; no number here is it.
    structure.assert_that(
        values.modelled,
        f"{chart.relative_to(root).as_posix()}/values.yaml cannot be read by this "
        f"gate: {values.reason}. Every value lookup would be unresolvable, so the "
        f"chart is refused rather than passed.",
    )

    judge_grace(Judge(verdict, "grace-period"), template, values, where)
    judge_service_account(
        Judge(verdict, "service-account"), template, values, kinds, where
    )
    judge_topology_spread(
        Judge(verdict, "topology-spread"), template, values, where
    )
    # `judge_network_policy` USED TO BE CALLED HERE and is now the other half's only
    # assertion (ledger 911, ADR-0685). Nothing else moved: the per-chart count goes
    # 30 -> 29 here and 1 there, and the two halves run over the same chart set, so
    # the sum over a tree is what the one gate evaluated before the split.
    return verdict


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Ledger 511 — every module chart carries the four baseline fields: a "
            "grace period above ADR-0601's floor, a dedicated ServiceAccount with "
            "no API token, a hostname spread that cannot hang a roll, and an "
            "ingress NetworkPolicy template. ADR-0685 SPLIT those four across two "
            "published hooks, adopted per repository, so every run names the half "
            "it is: `--part chart-baseline` for the first three, "
            "`--part chart-network-policy` for the fourth."
        )
    )
    parser.add_argument(
        "--part",
        required=True,
        choices=sorted(PARTS),
        help=(
            "which published half to run. REQUIRED and with no default: a default "
            "would let a bare invocation mean one half without saying so, which is "
            "the inference ADR-0685 forbids."
        ),
    )
    parser.add_argument(
        "--root",
        default=".",
        help="the tree to judge (default: the working directory)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="print a per-chart, per-field table as well as the findings",
    )
    parser.add_argument(
        "filenames",
        nargs="*",
        help=(
            "ignored. The subject is every chart in the tree, so this hook runs "
            "with `pass_filenames: false`."
        ),
    )
    arguments = parser.parse_args(argv)
    part = PARTS[arguments.part]

    root = Path(arguments.root)
    if not root.is_dir():
        print(f"{part.hook}: --root {arguments.root} is not a directory")
        return 1

    charts = find_charts(root)
    verdicts = [judge_chart(chart, root, part) for chart in charts]
    judged = [verdict for verdict in verdicts if verdict.judged]
    assertions = sum(verdict.assertions for verdict in verdicts)
    findings = [finding for verdict in verdicts for finding in verdict.findings]

    if arguments.report:
        print(f"{part.hook}: per chart")
        for verdict in verdicts:
            if not verdict.judged:
                print(f"  {verdict.chart}: not judged — {verdict.note}")
                continue
            failed = sorted({finding.field for finding in verdict.findings})
            state = "PASS" if not failed else "FAIL " + ",".join(failed)
            print(f"  {verdict.chart}: {state} ({verdict.assertions} assertions)")

    for finding in sorted(findings, key=lambda f: (f.chart, f.field)):
        print(f"{finding.chart} [{finding.field}] {finding.message}")

    # THE FLOORS, AND EACH HALF CLEARS ITS OWN (ledger 911). A gate that examined
    # nothing must not report a pass: a renamed chart directory or a
    # `kind: Deployment` this scan stopped recognising would otherwise turn it green
    # by finding no input. Splitting a gate multiplies that risk rather than moving
    # it — a half able to report success having examined nothing reintroduces ledger
    # 715's class on whichever side is weaker — so all three are evaluated per part,
    # against that part's own numbers, and every number is in that part's own line.
    if len(charts) < part.minimum_charts:
        print(
            f"{part.hook}: found {len(charts)} charts under {root}, below the "
            f"floor of {part.minimum_charts}. A tree with no `Chart.yaml` has "
            f"nothing for this gate to judge, and a library repository does not "
            f"reference it — see ADR-0577 on adoption."
        )
        return 1
    if assertions < part.minimum_assertions:
        print(
            f"{part.hook}: {len(charts)} charts found but {assertions} "
            f"assertions evaluated, below the floor of {part.minimum_assertions}. "
            f"The charts were found and none was judged, which is what a broken "
            f"`kind: Deployment` scan looks like."
        )
        return 1
    # A THIRD WAY TO GO BLIND, neither floor above catches: SOME charts judged,
    # others not. The assertions floor only sees the total across every chart, so
    # one broken chart sitting beside N good ones keeps the total well above the
    # floor while that one chart is never examined — "N charts, N-1 judged", green.
    # Ledger 715's class, and independent of both `kind: Deployment` regex fixes:
    # a legitimately different workload kind in the same tree looks identical to
    # this gate. So every discovered chart is required to be judged; a chart this
    # gate cannot judge must be pruned from the walk (moved out of `--root`)
    # rather than left in it and outvoted by its neighbours.
    if len(judged) < len(charts):
        unjudged = sorted(verdict.chart for verdict in verdicts if not verdict.judged)
        print(
            f"{part.hook}: {len(charts)} charts found, {len(judged)} judged. "
            f"{len(unjudged)} chart(s) were never examined: {', '.join(unjudged)}. "
            f"A verdict over some of the charts is not a verdict. Prune an "
            f"unjudgeable chart from this walk, or widen this gate to judge it."
        )
        return 1
    if findings:
        print(
            f"{part.hook}: {len(findings)} findings across {len(judged)} of "
            f"{len(charts)} charts ({assertions} assertions evaluated)."
        )
        print(part.scope())
        return 1

    print(
        f"{part.hook}: OK — {len(charts)} charts, {len(judged)} judged, "
        f"{assertions} assertions evaluated, 0 findings."
    )
    print(part.scope())
    return 0


if __name__ == "__main__":
    sys.exit(main())
