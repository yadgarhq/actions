#!/usr/bin/env python3
"""A proto release, proposed to every consumer at once. Yaadgaar 1555.

ADR-0561: "Cutting a release of a shared contract fires a repository_dispatch
that opens an adoption pull request in every consumer, so the estate is never
behind for longer than a review." The nightly `proto` job of `repin.yaml`
(yaadgaar 706) is the backstop; this is the event.

THE CHAIN. `yadgarhq/proto` cuts a tag. Its release runs `ci-release.yaml`,
whose `proto-repin-nudge` job dispatches `proto-released.yaml` here. That
workflow runs this file twice:

    enumerate   every consumer: a live repository of the owner that holds
                `PROTO_VERSION`, `PROTO_PATHS` and a
                `.github/workflows/repin.yaml` caller.
    dispatch    `workflow_dispatch` of each consumer's `repin.yaml` caller at
                its default branch. Its `proto` job opens `proto-pin/<tag>`.

So this file decides nothing about the bump. The consumer's own `proto` job
computes the target, honours `# after:`, and opens or declines the pull
request (`proto_repin.py`). A dispatch is exactly one more run of the daily
cron, earlier; it runs the Cargo `repin` job too, as the cron does.

CONSUMERS BY `PROTO_VERSION`, NEVER A LIST (ADR-0982). Discovery runs on the
workflow's own `GITHUB_TOKEN`, which sees the owner's PUBLIC repositories
only. An owner-wide App token would see private ones too, but the one
owner-wide mint the estate allows is the fan-out's metadata lister (ADR-0987),
and metadata cannot read `PROTO_VERSION`. Today the two private repositories
(`docs`, `argocd-verify`) hold no `PROTO_VERSION`. A future private consumer is
missed here and still covered by its own daily cron.

`# after:` NEEDS NO ORDER HERE. The cap reads the named repositories' MERGED
pins. Seeder, dispatched with project and iam, finds their old pins and stays;
the next cron moves it once theirs merge.

STANDARD LIBRARY ONLY, as `fan_out.py`, whose `gh api` client this reuses.

Commands:

    proto_released.py mode                 EVENT, DRY_RUN, REF -> `live=true|false`
    proto_released.py check-tag -- TAG     strict vN.N.N, or empty
    proto_released.py enumerate --owner O --out consumers.json
    proto_released.py dispatch --owner O --consumers consumers.json [--tag T] [--live]

A `dispatch` with no `--live` is the dry run: it calls nothing and reports
what it would dispatch. The workflow mints no App token for it.

Tests: python3 -m pytest scripts/tests/ -q
"""

import argparse
import json
import os
import sys

import fan_out
from fan_out import NAME, TAG, Gh as FanOutGh, ineligible, q
from repin import Refusal

PROTO = "proto"
VERSION_FILE = "PROTO_VERSION"
# `repin.yaml`'s `proto` job acts only where both files exist, so a consumer
# here is defined the same way: a dispatch to a repository without it would
# run and do nothing.
PATHS_FILE = "PROTO_PATHS"
WORKFLOW = "repin.yaml"
CALLER = f".github/workflows/{WORKFLOW}"
MAX_CONSUMERS = 64  # repositories one run may dispatch


def is_live(event, dry_run, ref):
    """A dispatch from `main` that says `dry_run: false`, and nothing else."""
    return event == "workflow_dispatch" and dry_run == "false" and ref == "refs/heads/main"


def check_tag(tag):
    """The tag is informational (the consumer computes its own target), but it
    reaches the summary, so it is fullmatched. Empty means "not given"."""
    if tag and not TAG.fullmatch(tag):
        raise Refusal(f"tag {tag!r} is not a plain vN.N.N")


def discover(client, owner):
    """(consumers, rows). A consumer is a `meta` dict; each listed repository
    gets one row. More than MAX_CONSUMERS refuses the run."""
    found, rows = [], []
    for m in sorted(client.list_repos(owner), key=lambda m: str(m.get("name"))):
        row = {"repo": str(m.get("name")), "status": "", "note": ""}
        rows.append(row)
        why = ineligible(m, owner)
        if why:
            row.update(status=why[0], note=why[1])
            continue
        name, ref = m["name"], m["default_branch"]
        if name == PROTO:
            row["status"] = "producer"
            continue
        if client.read_file(owner, name, VERSION_FILE, ref) is None:
            row["status"] = "not-a-consumer"
            continue
        if client.read_file(owner, name, PATHS_FILE, ref) is None:
            row.update(status="not-a-consumer",
                       note=f"holds {VERSION_FILE} but no {PATHS_FILE}, so its proto job does nothing")
            continue
        if client.read_file(owner, name, CALLER, ref) is None:
            row.update(status="no-caller",
                       note=f"holds {VERSION_FILE} but no {CALLER} to dispatch")
            continue
        row["status"] = "consumer"
        found.append(m)
    if len(found) > MAX_CONSUMERS:
        raise Refusal(f"{len(found)} consumers, over the cap of {MAX_CONSUMERS}")
    return found, rows


def dispatch(client, owner, consumers, live):
    """(rows, exit code). Every consumer is tried; one failure reddens."""
    rows, code = [], 0
    for m in consumers:
        name, ref = m["name"], m["default_branch"]
        if not NAME.fullmatch(name):
            raise Refusal(f"{name!r} is outside GitHub's alphabet")
        row = {"repo": name, "status": "", "note": f"{WORKFLOW} at {ref}"}
        rows.append(row)
        if not live:
            row["status"] = "would-dispatch"
            continue
        try:
            client.dispatch(owner, name, WORKFLOW, ref)
            row["status"] = "dispatched"
        except Refusal as refusal:
            row.update(status="error", note=str(refusal)[:300])
            code = 1
    return rows, code


def clean(text):
    return str(text).replace("|", "\\|").replace("\n", " ")[:300]


def report(found_rows, dispatch_rows, tag, live):
    mode = "live" if live else "dry run: nothing dispatched"
    out = [f"## proto release {tag or '(tag not given)'}: consumer re-pin ({mode})", "",
           "| repository | status | note |", "|---|---|---|"]
    done = {r["repo"]: r for r in dispatch_rows}
    for r in found_rows:
        r = done.get(r["repo"], r)
        out.append(f"| `{clean(r['repo'])}` | {r['status']} | {clean(r['note'])} |")
    return "\n".join(out) + "\n"


class Gh(FanOutGh):
    def dispatch(self, owner, repo, workflow, ref):
        self._api("-X", "POST",
                  f"repos/{q(owner)}/{q(repo)}/actions/workflows/{q(workflow)}/dispatches",
                  payload={"ref": ref})


def output(line):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line)


def summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


def enumerate_cmd(client, owner, dest):
    found, rows = discover(client, owner)
    for r in rows:
        if r["status"] == "no-caller":
            print(f"::warning::{r['repo']} {r['note']}; ADR-0561 reaches it by no event")
    write_json(dest, {"consumers": found, "rows": rows})
    output("repos=" + ",".join(m["name"] for m in found))
    return 0


def write_json(dest, data):
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mode")
    t = sub.add_parser("check-tag")
    t.add_argument("tag")
    e = sub.add_parser("enumerate")
    e.add_argument("--owner", required=True)
    e.add_argument("--out", required=True)
    d = sub.add_parser("dispatch")
    d.add_argument("--owner", required=True)
    d.add_argument("--consumers", required=True)
    d.add_argument("--tag", default="")
    d.add_argument("--live", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "mode":
            live = is_live(os.environ.get("EVENT", ""), os.environ.get("DRY_RUN", ""),
                           os.environ.get("REF", ""))
            output(f"live={'true' if live else 'false'}")
            return 0
        if a.cmd == "check-tag":
            check_tag(a.tag)
            return 0
        if not NAME.fullmatch(a.owner):
            raise Refusal(f"owner {a.owner!r} is outside GitHub's alphabet")
        if a.cmd == "enumerate":
            return enumerate_cmd(Gh(), a.owner, a.out)
        check_tag(a.tag)
        with open(a.consumers, encoding="utf-8") as fh:
            saved = json.load(fh)
        rows, code = dispatch(Gh(), a.owner, saved["consumers"], a.live)
        text = report(saved["rows"], rows, a.tag, a.live)
        summary(text)
        print(text)
        return code
    except Refusal as refusal:
        print(f"::error::{refusal}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
