"""YAADGAAR 571 (ADR-1143 decision 7). The REQUIRED list the gate reads matches the plan.

`hooks/data/required-knobs.json` is the one machine-readable copy of the ADR-0705
classification in yadgarhq/docs `plans/adr-0705-knob-classification.md`. The gate
`chart-required-defaults` reads it to narrow arm (a). The plan lives in another
repository, so this suite holds the JSON equal to a VENDORED COPY of the plan's
per-chart tables (`fixtures/knob_classification/per-chart-tables.txt`, a verbatim
slice whose header names the docs commit and the plan's sha256). A plan change
re-vendors the slice and regenerates the JSON in the same pull request:

    python3 scripts/required_knobs.py --plan <docs>/plans/adr-0705-knob-classification.md \
        --commit <docs sha> > hooks/data/required-knobs.json

Tests: python3 -m pytest scripts/tests/test_required_knobs.py -q
"""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "hooks" / "data" / "required-knobs.json"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "knob_classification" / "per-chart-tables.txt"

sys.path.insert(0, str(REPO / "scripts"))
import required_knobs  # noqa: E402

sys.path.pop(0)


def header(text: str) -> dict:
    found = {}
    for line in text.splitlines():
        if not line.strip():
            break
        name, _, value = line.partition(": ")
        found[name] = value
    return found


# ------------------------------------------------------------------ the sync test


def test_the_shipped_list_is_generated_from_the_vendored_plan_rows():
    text = FIXTURE.read_text(encoding="utf-8")
    meta = header(text)
    expected = required_knobs.knobs(text)
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
    assert shipped["charts"] == expected, "regenerate hooks/data/required-knobs.json from the plan"
    assert shipped["source"] == {
        "repository": meta["source-repository"],
        "path": meta["source-path"],
        "commit": meta["source-commit"],
        "sha256": meta["source-sha256"],
    }


def test_every_plan_row_is_accounted_for():
    # 1935 rows in twenty-nine per-chart tables (tag P7 added `tag`, `tag-db`
    # and the gateway `tag.*` rows, then the 13 cache and Valkey rows of `tag`; memory P7 added the 62 rows
    # of `memory-db`, and memory M24 two more; background P3 and P12 added three `retention.*`
    # rows and the seven-row `heat` table; audit P5 added the 54-row `audit` and 69-row
    # `audit-db` tables, gateway `sourceAddress.trustedProxyCidrs` and two iam
    # `authEvents.*` rows; agent-prompt, block P6 added the `agent-prompt`, `agent-prompt-db`,
    # `block` and `block-db` tables and 21 gateway rows, 9 more `chart` rows; yaadgaar 1324 added 14 gateway, 2 `memory-db` and 8 `chart` rows; yaadgaar 1273 added 53 `heat` rows and yaadgaar 1325 removed the gateway `projectValidation.mode` row; yaadgaar 1273 and 1048 step 7 added the 68-row `heat-db` table and three `chart` rows; recall P6 added the 70-row `recall`, 56-row `rank` and 56-row `embed` tables and nine gateway `recall.*` rows; adr S3 (yaadgaar 1408) added the 70-row `adr-db` table; yaadgaar 1431 added the 47-row `adr` table; yaadgaar 1432 added the two `memory-db` `retention.*` rows; yaadgaar 1436 added seven gateway `adr.*` rows and yaadgaar 1434 the eight-row `memory` table; yaadgaar 1149 grew the `memory` table by 70 rows; wiki P7 (yaadgaar 779) added the 65-row `wiki-db` and 72-row `wiki` tables and four gateway `wiki.*` rows; wiki W11 (yaadgaar 1016) added three `wiki-db` rows; yaadgaar 1170 step 3 removed the `memory-db` `projectValidation.mode` row; yaadgaar 1569 step 4 and 1436 added 50 `chart` rows; queue P5 (yaadgaar 854) and yaadgaar 572 added the 73-row `queue-db`, 47-row `queue`, 59-row `write` and 68-row `module-template-db` tables). A row the parser cannot read
    # is an error, never a dropped row.
    rows = required_knobs.rows(FIXTURE.read_text(encoding="utf-8"))
    assert len(rows) == 2231
    by_section = {}
    for section, _, _ in rows:
        by_section[section] = by_section.get(section, 0) + 1
    assert by_section == {
        "gateway": 148, "iam": 69, "iam-db": 63, "task": 46, "task-db": 65,
        "project": 46, "project-db": 64, "tag": 60, "tag-db": 64, "memory-db": 67, "memory": 80,
        "heat": 60, "heat-db": 68, "audit": 54, "audit-db": 69,
        "agent-prompt": 47, "agent-prompt-db": 68, "block": 47, "block-db": 70, "adr-db": 70, "adr": 47, "recall": 70, "rank": 56, "embed": 59, "wiki-db": 68, "wiki": 72, "queue-db": 73, "queue": 47, "write": 59, "module-template-db": 68,
        "platform": 163, "chart": 99, "seeder": 25,
    }
    required = sum(1 for _, _, klass in rows if klass.startswith("R-"))
    assert required == 601  # 427 before ADR-1894 (memory-db and chart `projectValidation.mode` became OK), 425 after, +13 for the `adr` table, +2 for the `memory-db` `retention.*` rows, +3 for the gateway `adr.*` rows, +3 for the `memory` `embed.*` rows, +19 for the rest of the `memory` table (yaadgaar 1149); the three `embed` `model.*` rows are OK (yaadgaar 1426); +1 for `memory` `sealKey.secretName` (R-a, yaadgaar 1467, ADR-1904), and `secretScan.deadlineMs` is OK; +3 for the gateway `wiki.*` rows, +18 for the `wiki-db` table and +21 for the `wiki` table (yaadgaar 779); +2 for the `wiki-db` `retention.*` rows (yaadgaar 1016), and `tombstoneSweep.pagesPerPass` is OK; +27 for the new `chart` rows (yaadgaar 1569 step 4 and 1436); +18 `queue-db`, +13 `queue`, +15 `write` and +18 `module-template-db` (yaadgaar 854, 572)


def test_the_parent_section_is_keyed_by_its_chart_name():
    # The plan's `### chart` table is the parent, whose Chart.yaml says `name: yadgar`.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert set(charts) == {
        "gateway", "iam", "iam-db", "task", "task-db", "project", "project-db", "tag", "tag-db", "memory-db",
        "heat", "heat-db", "audit", "audit-db", "agent-prompt", "agent-prompt-db", "block", "block-db", "adr-db", "adr", "recall", "rank", "embed", "platform", "yadgar", "seeder", "memory", "wiki", "wiki-db",
        "queue-db", "queue", "write", "skeleton-db",
    }
    assert "global.hostname" in charts["yadgar"]["required"]


def test_a_hard_row_keeps_its_recommended_class():
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert "image.repository" in charts["gateway"]["required"]  # R-c (HARD)
    assert "trustUnauthenticatedHeaders" in charts["gateway"]["default_ok"]  # OK (HARD)
    assert "nats.user" in charts["gateway"]["default_ok"]  # OK
    assert "projectValidation.orgGrants" in charts["gateway"]["required"]  # R-a


def test_the_tag_knobs_follow_the_project_knobs():
    # tag P7: `tag.*` on the gateway and the two tag charts copy the project rows.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert "tag.host" in charts["gateway"]["required"]  # R-c, as project.host
    assert "tag.tls.caSecret" in charts["gateway"]["required"]  # R-a, as project.tls.caSecret
    assert "tag.tls.enabled" in charts["gateway"]["required"]  # R-a, ADR-0845
    assert "tag.requestTimeoutSeconds" in charts["gateway"]["default_ok"]  # OK, as project
    assert "tagDb.host" in charts["tag"]["required"]
    assert "database.host" in charts["tag-db"]["required"]


def test_the_tag_cache_knobs_are_classified():
    # tag P7 for S10: the read cache and its Valkey hop (docs 43a3fcf).
    tag = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["tag"]
    assert "valkey.addr" in tag["required"]  # R-c, as gateway rateLimit.addr
    assert "valkey.tls.enabled" in tag["required"]  # R-a, ADR-0845
    assert "valkey.tls.caSecret" in tag["required"]  # R-a, as gateway
    for key in (
        "cache.enabled", "cache.ttlSeconds", "cache.maxEntryBytes", "cache.timeoutMs",
        "valkey.passwordSecret", "valkey.passwordSecretKey", "valkey.tls.caSecretKey",
        "valkey.tls.clientCertSecret", "valkey.tls.clientCertSecretKey", "valkey.tls.clientKeySecretKey",
    ):
        assert key in tag["default_ok"], key


def test_the_memory_db_extension_knobs_are_default_ok():
    # memory M24 (ADR-1821): the preload and the extensions the chart creates are
    # DEFAULT-OK, so arm (a) never gates them.
    memory_db = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["memory-db"]
    for key in ("database.instance.sharedPreloadLibraries", "database.instance.extensions"):
        assert key in memory_db["default_ok"], key
        assert key not in memory_db["required"], key


def test_the_memory_db_knobs_follow_the_tag_db_knobs():
    # memory P7: the memory-db chart (v0.1.0) copies tag-db, with CloudNativePG for mariadb-operator.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    memory_db, tag_db = charts["memory-db"], charts["tag-db"]
    for key in ("database.host", "database.name", "database.sslMode", "database.instance.tls.required",
                "database.instance.storage.size", "database.instance.storage.className", "tls.enabled"):
        assert key in memory_db["required"], key
    for key in ("database.cnpgOperator.apiVersion", "database.engineMaxConnections", "database.instance.image",
                "database.instance.replicas", "database.create"):
        assert key in memory_db["default_ok"], key
    # CloudNativePG has no TLS switch and mints its own owner Secret: no row for either key.
    for key in ("database.instance.tls.enabled", "database.instance.rootPasswordSecret",
                "database.mariadbOperator.apiVersion"):
        assert key not in memory_db["required"] + memory_db["default_ok"], key
    shared = set(tag_db["required"]) & set(memory_db["required"])
    assert shared >= {"database.host", "database.sslMode", "networkPolicy.clients"}


def test_the_background_retention_and_heat_knobs_are_classified():
    # background P3 and P12 (ADR-1841, ADR-1721, ADR-1842): the retention windows and heat's
    # decay factor are one REQUIRED class with no default; memory.host is R-c as every dialled host.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert "retention.claimDays" in charts["task-db"]["required"]
    assert "retention.tombstoneDays" in charts["task-db"]["required"]
    assert "retention.claimDays" in charts["project-db"]["required"]
    assert "retention.tombstoneDays" not in charts["project-db"]["required"] + charts["project-db"]["default_ok"]
    heat = charts["heat"]
    assert "decay.factor" in heat["required"]
    assert "memory.host" in heat["required"]
    assert {"batch.size", "lease.ttlSeconds", "memory.port", "memory.requestTimeoutSeconds", "schedule.hourUtc"} <= set(heat["default_ok"])


def test_the_audit_knobs_are_classified():
    # audit P5 (#838): audit-db retention.days is OA2 (a), DEFAULT-OK with a template
    # `required` guard and a shipped 90; the broker and dialled hosts are R-c; the
    # trusted proxy ranges are R-a as their pair trustedProxyHops; iam's relay knobs are OK.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert "retention.days" in charts["audit-db"]["default_ok"]
    assert {"database.createAppAccount", "database.appUser", "database.appPasswordSecret",
            "database.appPasswordJob.image"} <= set(charts["audit-db"]["default_ok"])
    assert {"auditDb.host", "auditDb.tls.caSecret", "auditDb.tls.enabled", "nats.url", "nats.tls.enabled",
            "nats.tls.caSecret"} <= set(charts["audit"]["required"])
    assert "nats.tls.caSecretKey" in charts["audit"]["default_ok"]
    assert "sourceAddress.trustedProxyCidrs" in charts["gateway"]["required"]
    assert {"authEvents.relayPollSeconds", "authEvents.relayRequestTimeoutSeconds"} <= set(charts["iam"]["default_ok"])
    # gateway audit.* (AU10 #851) has rows since docs ef35c84: the dialled host and its trust are R-a/R-c.
    assert {"audit.host", "audit.tls.caSecret", "audit.tls.enabled"} <= set(charts["gateway"]["required"])
    assert {"audit.port", "audit.requestTimeoutSeconds", "audit.tls.caSecretKey", "audit.tls.domain"} <= set(
        charts["gateway"]["default_ok"]
    )

def test_a_grouped_row_expands_to_each_key():
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    for name in ("roots", "projects", "teams", "allowMassArchive", "allowMassRevoke"):
        assert f"registry.{name}" in charts["seeder"]["required"]


# ------------------------------------------------------------------ the parser refuses


TABLE = "## Per-chart tables\n\n### gateway\n\n| key | class | reason | today |\n| --- | --- | --- | --- |\n{row}\n"


@pytest.mark.parametrize(
    "row, why",
    [
        ("| `a.b` | MAYBE | r | t |", "class"),
        ("| `a.*` | R-a | r | t |", "dotted key"),
        ("| `a[0]` | OK | r | t |", "dotted key"),
        ("| `a.b` | R-a | r | t |\n| `a.b` | OK | r | t |", "twice"),
    ],
)
def test_a_row_the_parser_cannot_read_is_an_error(row, why):
    with pytest.raises(ValueError, match=why):
        required_knobs.knobs(TABLE.format(row=row))


def test_an_unknown_section_is_an_error():
    with pytest.raises(ValueError, match="section"):
        required_knobs.knobs("## Per-chart tables\n\n### nope\n\n| `a` | OK | r | t |\n")


def test_no_tables_is_an_error():
    with pytest.raises(ValueError, match="no rows"):
        required_knobs.knobs("# nothing here\n")


def test_rows_after_the_per_chart_tables_are_not_read():
    text = TABLE.format(row="| `a.b` | R-a | r | t |") + "\n## Knobs that would CHANGE\n\n| `a.b` | OK | r | t |\n"
    assert required_knobs.knobs(text) == {"gateway": {"required": ["a.b"], "default_ok": []}}


def test_the_agent_prompt_and_block_knobs_are_classified():
    # agent-prompt and block P6 (docs ef35c84): four new chart tables, one section each.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    for name in ("agent-prompt", "agent-prompt-db", "block", "block-db"):
        assert charts[name]["required"], name
        assert charts[name]["default_ok"], name
    assert "agentPromptDb.host" in charts["agent-prompt"]["required"]
    assert "agentPromptDb.port" in charts["agent-prompt"]["default_ok"]
    assert "database.host" in charts["agent-prompt-db"]["required"]
    assert "database.host" in charts["block-db"]["required"]


def test_the_unlisted_gateway_and_chart_leaves_of_1324_are_classified():
    # yaadgaar 1324: each of these leaves had no row, so the gate counted it REQUIRED.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    gateway = charts["gateway"]
    for key in (
        "cors.enabled", "cors.allowHttpOrigins", "memory.port", "memory.requestTimeoutSeconds", "memory.tls.caSecretKey", "memory.tls.domain",
        "wiki.requestTimeoutSeconds", "wiki.tls.caSecretKey", "wiki.tls.domain", "queue.noticeBreakerFailures",
        "queue.noticeBreakerSeconds", "queue.noticeTimeoutMilliseconds", "queue.tls.caSecretKey", "queue.tls.domain",
    ):
        assert key in gateway["default_ok"], key
    assert "projectValidation.orgGrants" in charts["memory-db"]["required"]
    # yaadgaar 1170 step 3: memory-db#69 removed the key from the memory-db chart, so it has no row.
    memory_db = charts["memory-db"]
    assert "projectValidation.mode" not in memory_db["required"] + memory_db["default_ok"]
    parent = charts["yadgar"]
    assert "memory-db.projectValidation.orgGrants" in parent["required"]
    # yaadgaar 1170 step 2: chart#178 removed the key from the parent values, so it has no row.
    assert "memory-db.projectValidation.mode" not in parent["required"] + parent["default_ok"]
    for key in (
        "tag.autoscaling.enabled", "tag-db.autoscaling.enabled", "tag-db.database.create",
        "memory.autoscaling.enabled", "memory-db.autoscaling.enabled", "memory-db.database.create",
    ):
        assert key in parent["default_ok"], key


def test_the_removed_gateway_key_and_every_heat_leaf_of_1325_and_1273_are_classified():
    # yaadgaar 1325: gateway 0.24.0 removed `projectValidation.mode` and refuses a render that sets it,
    # so no row classifies it. yaadgaar 1273: every leaf of the heat chart v0.1.12 has a row.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    gateway = charts["gateway"]
    assert "projectValidation.mode" not in gateway["required"] + gateway["default_ok"]
    assert "projectValidation.orgGrants" in gateway["required"]
    assert "projectValidation.registryPollSeconds" in gateway["default_ok"]
    assert "projectValidation.mode" not in charts["memory-db"]["required"] + charts["memory-db"]["default_ok"]  # yaadgaar 1170 step 3
    heat = charts["heat"]
    assert heat["required"] == sorted([
        "decay.factor", "heatDb.enabled", "heatDb.host", "heatDb.tls.caSecret", "heatDb.tls.enabled",
        "image.repository", "memory.host", "memory.tls.caSecret", "memory.tls.enabled",
        "networkPolicy.clients", "networkPolicy.enabled", "networkPolicy.scrapeFrom",
        "networkPolicy.scrapeFrom.namespace", "tls.clientAuth", "tls.clientCaSecret",
        "tls.clientCaSecretKey", "tls.enabled",
    ])
    assert len(heat["required"]) + len(heat["default_ok"]) == 60
    for key in (
        "heatDb.port", "heatDb.requestTimeoutSeconds", "memory.tls.clientCertSecret", "heatDb.tls.clientCertSecret",
        "server.limits.maxConnectionAgeSeconds", "image.digest", "terminationGracePeriodSeconds",
        "clientCertificate.create", "clientCertificate.issuerRef.name", "topologySpread.whenUnsatisfiable",
    ):
        assert key in heat["default_ok"], key


def test_the_iam_credential_lifetime_is_default_ok_as_adr_0972_rules_it():
    # yaadgaar 1331, ADR-1878: ADR-0972 rules the chart default 7776000, so iam `credential.lifetimeSeconds`
    # is OK (HARD), not R-a (HARD), and the gate no longer counts its default as a violation.
    iam = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["iam"]
    assert "credential.lifetimeSeconds" in iam["default_ok"]
    assert "credential.lifetimeSeconds" not in iam["required"]


def test_every_heat_db_leaf_and_the_parent_heat_leaves_are_classified():
    # yaadgaar 1273 and 1048 step 7: the heat-db chart copies agent-prompt-db leaf for leaf, so its 68 rows
    # copy that table's classes. The parent states three heat leaves: `heat.decay.factor` follows the
    # module chart (R-b, ADR-1842), and the two heat-db toggles follow the other -db rows.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    heat_db, twin = charts["heat-db"], charts["agent-prompt-db"]
    assert len(heat_db["required"]) + len(heat_db["default_ok"]) == 68
    assert heat_db["required"] == twin["required"]
    assert heat_db["default_ok"] == twin["default_ok"]
    assert len(heat_db["required"]) == 18
    for key in ("tls.enabled", "tls.clientAuth", "tls.clientCaSecret", "database.sslMode", "networkPolicy.clients"):
        assert key in heat_db["required"], key
    for key in ("database.createAppAccount", "database.appUser", "tls.certSecret", "image.digest", "server.limits.maxHeaderListBytes"):
        assert key in heat_db["default_ok"], key
    parent = charts["yadgar"]
    assert "heat.decay.factor" in parent["required"]
    assert "decay.factor" in charts["heat"]["required"]
    for key in ("heat-db.autoscaling.enabled", "heat-db.database.create"):
        assert key in parent["default_ok"], key


def test_every_recall_rank_and_embed_leaf_and_the_gateway_recall_keys_are_classified():
    # recall P6 (yaadgaar 756, 821): three new chart tables and nine gateway `recall.*` rows.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    counts = {"recall": (20, 50), "rank": (14, 42), "embed": (14, 45)}
    for name, (required, default_ok) in counts.items():
        chart = charts[name]
        assert (len(chart["required"]), len(chart["default_ok"])) == (required, default_ok), name
        assert "image.repository" in chart["required"], name
        assert "image.tag" in chart["default_ok"], name
    recall_keys = [k for k in charts["gateway"]["required"] + charts["gateway"]["default_ok"] if k.startswith("recall.")]
    assert len(recall_keys) == 9


def test_every_adr_db_leaf_is_classified_and_the_s3_knobs_are_required():
    # adr S3 (yaadgaar 1408, 743): the `adr-db` chart is listed whole, and the two S3 knobs
    # (required, no default) are R-b and R-a. `projectValidation.mode` has no row: Max ruled
    # it removed (yaadgaar 1170), so the gate counts it REQUIRED as an unlisted leaf.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    chart = charts["adr-db"]
    assert len(chart["required"]) + len(chart["default_ok"]) == 70
    for key in ("numberSeed", "projectValidation.orgGrants", "image.repository", "database.sslMode"):
        assert key in chart["required"], key
    assert "projectValidation.mode" not in chart["required"] + chart["default_ok"]
    for key in ("database.createAppAccount", "database.appUser", "database.appPasswordSecret", "database.appPasswordJob.image", "image.tag"):
        assert key in chart["default_ok"], key


def test_every_adr_leaf_is_classified_as_the_block_chart_it_copies():
    # yaadgaar 1431 (adr S6): the `adr` chart is listed whole, 47 leaves, as `block` with
    # `adrDb.*` for `blockDb.*`. An unlisted leaf of a listed chart counts as REQUIRED.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    adr, block = charts["adr"], charts["block"]
    assert len(adr["required"]) + len(adr["default_ok"]) == 47
    swap = lambda keys: sorted(k.replace("blockDb", "adrDb") for k in keys)
    assert adr["required"] == swap(block["required"])
    assert adr["default_ok"] == swap(block["default_ok"])
    for key in ("adrDb.host", "adrDb.tls.caSecret", "adrDb.tls.enabled", "tls.enabled", "tls.clientAuth"):
        assert key in adr["required"], key
    for key in ("adrDb.port", "adrDb.requestTimeoutSeconds", "adrDb.tls.caSecretKey", "adrDb.tls.domain",
                "server.limits.maxConnectionAgeSeconds"):
        assert key in adr["default_ok"], key


def test_memory_db_retention_windows_are_required_with_no_default():
    # yaadgaar 1432 item 1 (ADR-1851, ADR-1721, ADR-1841): both keys class R-b, as the
    # `task-db`, `project-db` and `block-db` rows, so the schema ends up `required`.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    for chart in ("memory-db", "task-db", "block-db"):
        for key in ("retention.claimDays", "retention.tombstoneDays"):
            assert key in charts[chart]["required"], (chart, key)
            assert key not in charts[chart]["default_ok"], (chart, key)


def test_the_adr_and_embed_hops_take_the_class_of_the_audit_hop():
    # yaadgaar 1436 item 3 and 1434 item 3 (ADR-1851 step 1): the optional `adr` upstream of
    # the gateway and the optional `embed` hop of `memory` are classed as the gateway `audit.*`
    # rows. memory P7 (yaadgaar 1149) completed the `memory` table to 78 rows; ADR-1904 (yaadgaar 1467) listed two more leaves.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    gateway, memory = charts["gateway"], charts["memory"]
    for key in ("host", "tls.enabled", "tls.caSecret"):
        assert f"audit.{key}" in gateway["required"], key
        assert f"adr.{key}" in gateway["required"], key
        assert f"embed.{key}" in memory["required"], key
    for key in ("port", "requestTimeoutSeconds", "tls.caSecretKey", "tls.domain"):
        assert f"adr.{key}" in gateway["default_ok"], key
        assert f"embed.{key}" in memory["default_ok"], key
    assert memory["default_ok"].count("embedding.intervalSeconds") == 1
    assert len(memory["required"]) + len(memory["default_ok"]) == 80


def test_the_memory_table_classes_each_hop_as_its_sibling():
    # yaadgaar 1149 (memory P7) and 1188: the memoryDb, tag, queue and embed hops carry the same
    # classes leaf for leaf (the queue and embed hops are the ADR-1851 step-1 optional hop),
    # and `networkPolicy.enabled` stays REQUIRED although memory#10 made its default `true`. The two
    # leaves with no sibling row are listed by ADR-1904 (see the next test).
    memory = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["memory"]
    listed = memory["required"] + memory["default_ok"]
    for leaf in ("port", "requestTimeoutSeconds", "tls.caSecret", "tls.caSecretKey", "tls.domain",
                 "tls.clientCertSecret", "tls.clientCertSecretKey", "tls.clientKeySecretKey", "tls.enabled", "host"):
        classes = {hop: ("required" if f"{hop}.{leaf}" in memory["required"] else "default_ok" if f"{hop}.{leaf}" in memory["default_ok"] else None)
                   for hop in ("memoryDb", "tag", "queue", "embed")}
        assert None not in classes.values(), (leaf, classes)
        assert len(set(classes.values())) == 1, (leaf, classes)
    assert "networkPolicy.enabled" in memory["required"]
    for key in ("sealKey.secretName", "secretScan.deadlineMs"):
        assert key in listed, key


def test_the_embed_model_overrides_are_default_ok():
    # yaadgaar 1426 item 2 (embed#24, ADR-1890): `model.queryPrompt`, `model.documentPrompt` and
    # `model.maxSeqLength` are optional overrides with no chart default (ADR-0569). Each is OK:
    # the vector cache key and `checkpoint_sha256` both follow a set value.
    embed = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["embed"]
    for key in ("model.queryPrompt", "model.documentPrompt", "model.maxSeqLength"):
        assert key in embed["default_ok"], key
        assert key not in embed["required"], key


def test_the_memory_seal_key_and_secret_scan_leaves_are_classed():
    # yaadgaar 1467 (ADR-1904): `secretScan.deadlineMs` is DEFAULT-OK (a scan that passes the
    # deadline refuses the write, so a wrong value weakens nothing). `sealKey.secretName` is
    # R-a with no default, as the queue plan's class.
    memory = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))["memory"]
    assert "secretScan.deadlineMs" in memory["default_ok"]
    assert "secretScan.deadlineMs" not in memory["required"]
    assert "sealKey.secretName" in memory["required"]
    assert "sealKey.secretName" not in memory["default_ok"]


def test_every_wiki_and_wiki_db_leaf_is_classified_as_the_chart_it_copies():
    # yaadgaar 779 (wiki P7; ADR-1904, ADR-1804): `wiki` is the `memory` table with `wikiDb.*` for
    # `memoryDb.*`, no `embed.*` or `embedding.*` rows, and the three W12 forget-loop knobs;
    # `wiki-db` is the `memory-db` table without the removed `projectValidation.mode`, plus W11's
    # page cap `tombstoneSweep.pagesPerPass` (OK; yaadgaar 1016). The gateway's `wiki.*` leaves take the class
    # of their `adr.*` siblings. An unlisted leaf of a listed chart counts as REQUIRED.
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    wiki, memory = charts["wiki"], charts["memory"]
    skip = lambda key: key.startswith(("embed.", "embedding."))
    swap = lambda keys: sorted(k.replace("memoryDb", "wikiDb") for k in keys if not skip(k))
    assert wiki["required"] == sorted(swap(memory["required"]) + ["graph.enqueue"])
    assert wiki["default_ok"] == sorted(swap(memory["default_ok"]) + ["forgetLoop.batchSize", "forgetLoop.intervalSeconds"])
    assert len(wiki["required"]) + len(wiki["default_ok"]) == 72
    for key in ("sealKey.secretName", "queue.host", "queue.tls.enabled", "queue.tls.caSecret", "wikiDb.tls.enabled"):
        assert key in wiki["required"], key
    for key in ("secretScan.deadlineMs", "queue.port", "queue.requestTimeoutSeconds", "tag.requestTimeoutSeconds"):
        assert key in wiki["default_ok"], key
    wiki_db, memory_db = charts["wiki-db"], charts["memory-db"]
    gone = {"projectValidation.mode"}
    assert wiki_db["required"] == sorted(k for k in memory_db["required"] if k not in gone)
    assert wiki_db["default_ok"] == sorted([k for k in memory_db["default_ok"] if k not in gone] + ["tombstoneSweep.pagesPerPass"])
    assert "projectValidation.orgGrants" in wiki_db["required"]
    for key in ("retention.claimDays", "retention.tombstoneDays"):
        assert key in wiki_db["required"], key
    assert len(wiki_db["required"]) + len(wiki_db["default_ok"]) == 68
    gateway = charts["gateway"]
    for key in ("host", "port", "requestTimeoutSeconds", "tls.enabled", "tls.caSecret", "tls.caSecretKey", "tls.domain"):
        kind = "required" if f"adr.{key}" in gateway["required"] else "default_ok"
        assert f"wiki.{key}" in gateway[kind], key


def test_the_parent_queue_adr_recall_and_ssl_leaves_take_the_module_class():
    # yaadgaar 1569 step 4 and 1436: the parent chart lists every leaf of its values.yaml. Each new
    # leaf takes the class of the module chart's own row where one exists (ADR-1804).
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    parent = charts["yadgar"]
    assert len(parent["required"]) + len(parent["default_ok"]) == 99
    for module in ("iam-db", "project-db", "task-db"):
        for leaf in ("database.sslMode", "database.sslCaSecret", "database.sslCaSecretKey"):
            kind = "required" if leaf in charts[module]["required"] else "default_ok"
            assert f"{module}.{leaf}" in parent[kind], f"{module}.{leaf}"
    for key in (
        "queue.tls.enabled", "queue-db.tls.clientAuth", "write.tls.enabled", "write.queue.tls.enabled",
        "write.autoscaling.prometheusServerAddress", "memory.queue.host", "adr-db.numberSeed", "recall.providerOrder",
    ):
        assert key in parent["required"], key
    for key in (
        "platform.preflight.probes.cnpg", "queue.autoscaling.enabled", "write.autoscaling.keda.enabled",
        "queue.queueDb.tls.clientCertSecret", "recall.providers.memory.wantsEmbedding", "memory.queue.port",
    ):
        assert key in parent["default_ok"], key


def test_the_queue_write_and_module_template_db_charts_are_listed_as_their_siblings():
    # queue P5 (yaadgaar 854) and yaadgaar 572: four new tables. `module-template-db` is keyed by its
    # Chart.yaml name, `skeleton-db`, and copies `agent-prompt-db`; `queue-db` adds the five QU2 bounds
    # (DEFAULT-OK); `queue` is `block` with `queueDb.*` for `blockDb.*`. Each parent `queue.*`,
    # `queue-db.*` and `write.*` leaf has the class of the module's own row (ADR-1804).
    charts = required_knobs.knobs(FIXTURE.read_text(encoding="utf-8"))
    assert "module-template-db" not in charts
    assert charts["skeleton-db"] == charts["agent-prompt-db"]
    bounds = ["intake.maxJobs", "intake.perProjectMaxBytes", "intake.perProjectMaxJobs",
              "notices.originWindowSeconds", "notices.perProjectCap"]
    assert charts["queue-db"]["required"] == charts["agent-prompt-db"]["required"]
    assert charts["queue-db"]["default_ok"] == sorted(charts["agent-prompt-db"]["default_ok"] + bounds)
    swap = lambda keys: sorted(k.replace("blockDb", "queueDb") for k in keys)
    assert charts["queue"] == {kind: swap(charts["block"][kind]) for kind in ("required", "default_ok")}
    write = charts["write"]
    assert (len(write["required"]), len(write["default_ok"])) == (15, 44)
    for key in ("queue.host", "queue.tls.caSecret", "queue.tls.enabled", "sinks.memory.host", "sinks.wiki.host",
                "autoscaling.prometheusServerAddress", "networkPolicy.enabled"):
        assert key in write["required"], key
    for key in ("drain.batch", "drain.maxAttempts", "drain.leaseSeconds", "sinks.wiki.enabled",
                "autoscaling.keda.enabled", "queue.tls.clientCertSecret", "database.sslCaSecretKey"):
        assert key in (write if not key.startswith("database.") else charts["queue-db"])["default_ok"], key
    parent, checked = charts["yadgar"], 0
    for kind in ("required", "default_ok"):
        for key in parent[kind]:
            module, _, leaf = key.partition(".")
            if module in ("queue", "queue-db", "write"):
                assert leaf in charts[module][kind], key
                checked += 1
    assert checked == 16
