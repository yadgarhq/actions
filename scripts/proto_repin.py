#!/usr/bin/env python3
"""The proto lane of the `repin` workflow (yaadgaar 706, ADR-0561, ADR-1422).

ADR-0561 rules that every repository pins the LATEST released proto tag, and
that a release proposes its own adoption. Nothing did that for proto: every
consumer pins it in a bare `PROTO_VERSION` text file that no ecosystem parses,
`repin.py` moves only Cargo git tags, and `fan_out.py` moves only the actions
hook block. Measured 2027-01-02: proto at v22.1.0, consumers from v1.29.1 up.

THIS IS THE `proto` JOB OF `repin.yaml`, which every proto consumer but one
already calls daily at `@main`. So the daily cron is ADR-0561's nightly
backstop, with no edit in any consumer. The event half (a proto release that
dispatches the consumers) needs a proto-side workflow and is not built here.

ONE PULL REQUEST, ON ITS OWN LANE. It sets `PROTO_VERSION` to the greatest
plain `vX.Y.Z` proto tag and carries the `buf export` of `PROTO_PATHS` at that
tag, the same export `ci-pr.yaml`'s `proto` job compares against. The branch
is `proto-pin/<tag>`, never `repin/`: `repin_publish.supersede` closes every
other open bot pull request on its own prefix, so a shared prefix would close
the Cargo re-pin. `sweep.BOTS` names no `proto-pin/` lane, so the sweeper never
merges one. That is deliberate (ADR-1422, accepted by ADR-1918): when the new
proto adds an RPC to a service this consumer implements, the bump does not
compile, the pull request goes red, and the implementation lands on that same
pull request. A person pushing to it is left alone by later runs.

ORDERING. A `# after: <repo> ...` comment line in `PROTO_PATHS` names the
repositories this consumer must not pin ahead of (the server before its
callers, ADR-1422). The target is capped at the lowest `PROTO_VERSION` those
repositories carry on their default branch. `ci-pr.yaml` and `make proto` both
drop comment lines, so the line changes no export. With no such line there is
no cap.

Commands (run in the consumer's checkout; GITHUB_REPOSITORY is o/r):

    proto_repin.py after   <PROTO_PATHS>                          -> names, one per line
    proto_repin.py plan    <tags-file> <after-dir> <plan.json> <body.md>
    proto_repin.py apply   <plan.json>
    proto_repin.py state   <branch> <title>                        -> proceed=true|false
    proto_repin.py publish <branch> <title> <body.md> <parent-sha>  (GH_TOKEN: the App)

Tests: python3 -m pytest scripts/tests/ -q
"""

import json
import os
import re
import subprocess
import sys

import fan_out
import repin
import repin_publish
from repin import Refusal

PIN_FILE = "PROTO_VERSION"
EXPORT = "proto"
BRANCH = re.compile(r"proto-pin/v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}")
AFTER = re.compile(r"^[ \t]*#[ \t]*after:(.*)$", re.M)
MAX_FILES = 2000  # vendored proto files one repository may carry, then a refusal


def _check_files(files):
    """`PROTO_VERSION` with content, and otherwise only paths under `proto/`."""
    if not isinstance(files.get(PIN_FILE), bytes):
        raise Refusal(f"a proto re-pin commits `{PIN_FILE}`; got {sorted(files)}")
    for path in files:
        if path == PIN_FILE:
            continue
        parts = path.split("/")
        if parts[0] != EXPORT or len(parts) < 2 or any(p in ("", ".", "..") for p in parts):
            raise Refusal(f"a proto re-pin commits `{PIN_FILE}` and `{EXPORT}/**` only; got `{path}`")


LANE = repin_publish.Lane(BRANCH, "proto-pin/", _check_files, "repin")


def semver(tag):
    """`repin.semver`, but only for a tag that is exactly `vX.Y.Z`."""
    if not isinstance(tag, str) or tag != tag.strip() or "\n" in tag:
        return None
    return repin.semver(tag)


def after(text, own):
    """The repositories a `# after:` line names, sorted, or []."""
    names = set()
    for match in AFTER.finditer(text):
        found = [n for n in re.split(r"[\s,]+", match.group(1)) if n]
        if not found:
            raise Refusal("`PROTO_PATHS` carries an `# after:` line that names no repository")
        for name in found:
            if not fan_out.NAME.fullmatch(name) or name in (".", ".."):
                raise Refusal(f"`# after:` names `{name}`, which is not a repository name")
            if name == own:
                raise Refusal(f"`# after:` names `{name}`, this repository itself")
            names.add(name)
    return sorted(names)


def target(pin, tags, after_pins):
    """`(tag, held_by)`: the tag to move to (None when nothing moves) and the
    `# after:` repositories whose pin caps it below the greatest tag."""
    have = semver(pin)
    if have is None:
        raise Refusal(f"`{PIN_FILE}` holds `{pin!r}`, which is not a plain vX.Y.Z tag")
    greatest = repin.greatest(tags)
    if greatest is None:
        raise Refusal("yadgarhq/proto lists no plain vX.Y.Z tag; the tag listing is wrong")
    want = greatest
    for name, value in after_pins.items():
        if semver(value) is None:
            raise Refusal(f"`{name}` pins proto at `{value!r}`, which is not a plain vX.Y.Z tag")
    held = sorted(n for n, v in after_pins.items() if semver(v) < semver(greatest))
    if held:
        want = min((after_pins[n] for n in held), key=semver)
        held = sorted(n for n in held if semver(after_pins[n]) == semver(want))
    if semver(want) <= have:
        return None, held
    return want, held


def branch(tag):
    name = f"proto-pin/{tag}"
    if semver(tag) is None or not BRANCH.fullmatch(name):
        raise Refusal(f"the proto tag {tag!r} is not a plain vX.Y.Z")
    return name


def title(pin, tag):
    return f"chore(deps): bump proto from {pin} to {tag}"


def body(template, pin, tag, repository, held):
    """From the template's own headings, as `repin.body` builds it. Nothing
    outside `## Changelog` looks like a bullet: `commit_entries` reads every
    line of a squash message."""
    found = repin.headings(template)
    missing = [h for h in repin.REQUIRED if h not in [t for _, t in found]]
    if missing:
        raise Refusal(f"the pull request template is missing {', '.join(missing)}; "
                      "no body built from it can pass `ci / template`")
    cap = (f" It is capped below the greatest tag by the `# after:` line in `PROTO_PATHS`: "
           f"{', '.join('`' + n + '`' for n in held)} pins `{tag}`." if held else "")
    filled = {
        "What": [f"Moves `{repository}`'s `{PIN_FILE}` from `{pin}` to `{tag}`, and re-exports "
                 f"`proto/` with `buf export` of `PROTO_PATHS` at `{tag}`, the export "
                 f"`ci / proto` compares against.{cap} No other file changes."],
        "Why": ["ADR-0561: every repository pins the latest proto tag, and a release proposes "
                "its own adoption. This pull request is opened by the `proto` job of the "
                "`repin` workflow in yadgarhq/actions (yaadgaar 706). The sweeper does not "
                "merge it: a person does (ADR-1422)."],
        "Changelog": [f"- chore(deps): bump proto from {pin} to {tag}"],
        # ADR-1258: the Changelog bullet is `chore(deps):`, never a `!` one.
        "Breaking?": ["no", "A proto re-pin vendors an already-published contract and changes "
                      "no documented behaviour of this repository by itself (ADR-1258)."],
        "Verification": ["`ci / passed` on this pull request is the verification. `ci / proto` "
                         "holds the export to the pin, and the build compiles against it. "
                         "Nothing was run before it was opened."],
        "Risk": ["A red build is the expected signal when the new proto adds an RPC to a "
                 "service this repository implements, as a server or a test double. ADR-1422: "
                 "implement it (or an UNIMPLEMENTED stub) on THIS pull request; later runs "
                 "leave a branch a person pushed to alone. Undo by reverting the one commit. "
                 "D80: this renders no resource and touches no trust boundary."],
    }
    out = []
    for hashes, heading in found:
        out += [f"{hashes} {heading}", ""]
        out += filled.get(heading, ["Nothing specific to an automated proto re-pin."])
        out += [""]
    return "\n".join(out).rstrip() + "\n"


def collect(root, tracked):
    """`PROTO_VERSION` and every file under `proto/` as bytes, and every
    tracked `proto/` path the export no longer carries as None (a deletion)."""
    root = str(root)
    with open(os.path.join(root, PIN_FILE), "rb") as handle:
        files = {PIN_FILE: handle.read()}
    base = os.path.join(root, EXPORT)
    found = {}
    for here, dirs, names in os.walk(base, followlinks=False):
        for entry in sorted(dirs + names):
            full = os.path.join(here, entry)
            if os.path.islink(full):
                raise Refusal(f"the export carries a symlink, `{os.path.relpath(full, root)}`")
        for name in names:
            full = os.path.join(here, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as handle:
                found[rel] = handle.read()
            if len(found) > MAX_FILES:
                raise Refusal(f"the export carries over {MAX_FILES} files; refused")
    if not found:
        raise Refusal("`buf export` wrote no file under `proto/`; nothing was written")
    files.update(found)
    for path in tracked:
        if path not in files:
            files[path] = None
    _check_files(files)
    return files


def tracked_export():
    done = subprocess.run(["git", "ls-files", "-z", "--", EXPORT], capture_output=True, check=True)
    return [p for p in done.stdout.decode().split("\0") if p]


class Gh(repin_publish.Gh):
    """`repin_publish.Gh` on the proto lane; a `None` file is a deletion."""

    def __init__(self, owner, repo):
        super().__init__(owner, repo, lane=LANE)

    def make_tree(self, tree, files):
        entries = []
        for path in sorted(files):
            if files[path] is None:
                entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
                continue
            blob = self._json("-X", "POST", f"{self.at}/git/blobs", payload={
                "content": repin_publish.base64.b64encode(files[path]).decode(),
                "encoding": "base64"})["sha"]
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob})
        return self._json("-X", "POST", f"{self.at}/git/trees",
                          payload={"base_tree": tree, "tree": entries})["sha"]


# --------------------------------------------------------------------------
# the command line
# --------------------------------------------------------------------------

summary = repin_publish.summary


def output(**values):
    repin_publish.output(**values)


def _own():
    return os.environ.get("GITHUB_REPOSITORY", "").partition("/")[2]


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def do_after(paths_file):
    for name in after(_read(paths_file), _own()):
        print(name)
    return 0


def do_plan(tags_file, after_dir, plan_path, body_path):
    pin = _read(PIN_FILE).strip()
    tags = _read(tags_file).split()
    names = after(_read("PROTO_PATHS"), _own())
    pins = {}
    for name in names:
        path = os.path.join(after_dir, name)
        if not os.path.isfile(path):
            raise Refusal(f"`# after:` names `{name}`, whose `{PIN_FILE}` was not read")
        pins[name] = _read(path).strip()
    tag, held = target(pin, tags, pins)
    if tag is None:
        why = (f" It is held by the `# after:` line: {', '.join(held)} pins no newer tag."
               if held else "")
        summary(f"### Proto re-pin\n\n`{PIN_FILE}` is `{pin}`; the greatest proto tag is "
                f"`{repin.greatest(tags)}`. Nothing to propose.{why}")
        output(stale="false")
        return 0
    with open(plan_path, "w", encoding="utf-8") as handle:
        json.dump({"pin": pin, "tag": tag}, handle)
    with open(body_path, "w", encoding="utf-8") as handle:
        handle.write(body(repin.resolve_template(), pin, tag, os.environ.get("GITHUB_REPOSITORY", ""),
                          held))
    summary(f"### Proto re-pin\n\n`{PIN_FILE}` `{pin}` -> `{tag}`.")
    output(stale="true", branch=branch(tag), title=title(pin, tag))
    return 0


def do_apply(plan_path):
    plan = json.loads(_read(plan_path))
    pin, tag = plan["pin"], plan["tag"]
    branch(tag)
    if _read(PIN_FILE).strip() != pin:
        raise Refusal(f"`{PIN_FILE}` moved since the plan read `{pin}`; nothing was written")
    with open(PIN_FILE, "w", encoding="utf-8") as handle:
        handle.write(tag + "\n")
    return 0


def do_state(client, br, heading):
    """`proceed=true` unless the bump is declined, merged, or a person pushed
    to its open pull request (ADR-1422: their implementation lands there)."""
    repin_publish._check_branch(br, LANE)
    state = repin_publish.decide(client, br)
    if state == "proceed" and any(p["state"] == "open" for p in client.pulls(br)):
        head = client.branch_sha(br)
        if head is not None:
            tip = client.branch_sha(client.repo()["default_branch"])
            if any(a != fan_out.BOT_ID for a in client.branch_authors(tip, head)):
                output(proceed="false")
                summary(f"### Proto re-pin\n\n`{br}` carries a commit a person pushed, so the "
                        "pull request is left alone. Merge it, or close it to decline.")
                return 0
    output(proceed="true" if state == "proceed" else "false")
    if state == "suppressed":
        print(f"::warning::{heading} is SUPPRESSED: a closed pull request on `{br}` declined "
              "it. Nothing proposes it again while this stays the greatest proto tag. Reopen "
              "that pull request, or move PROTO_VERSION by hand.")
    elif state == "merged":
        summary(f"_`{br}` already carries a merged pull request, so nothing was opened._")
    return 0


def do_publish(client, br, heading, body_path, parent):
    got = repin_publish.publish(client, br, heading, _read(body_path), parent,
                                collect(".", tracked_export()), lane=LANE)
    print(f"::notice::{got['status']} {got['url']}")
    closed = ", ".join(f"#{n}" for n in got["closed"]) or "none"
    summary(f"{got['status'].capitalize()} {got['url']} from `{br}`. "
            f"Superseded proto re-pin pull requests closed: {closed}.")
    for number, why in got["kept"]:
        print(f"::warning::superseded proto re-pin pull request #{number} was KEPT OPEN: {why}.")
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "after":
        return do_after(argv[2])
    if len(argv) == 6 and argv[1] == "plan":
        return do_plan(*argv[2:])
    if len(argv) == 3 and argv[1] == "apply":
        return do_apply(argv[2])
    owner, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    if not owner or not repo:
        print("::error::GITHUB_REPOSITORY is not `owner/repo`")
        return 2
    if len(argv) == 4 and argv[1] == "state":
        return do_state(Gh(owner, repo), argv[2], argv[3])
    if len(argv) == 6 and argv[1] == "publish":
        return do_publish(Gh(owner, repo), *argv[2:])
    print("::error::usage: proto_repin.py after|plan|apply|state|publish ... (see the docstring)")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Refusal as refusal:
        print(f"::error::{refusal}")
        summary(f"### Proto re-pin refused\n\n{refusal}")
        sys.exit(1)
