#!/usr/bin/env python3
"""The refresh path for the cnpg-postgresql base image. Yaadgaar 1158.

`containers/cnpg-postgresql/Containerfile` builds on CloudNativePG's own image,
pinned by INDEX digest in `ARG BASE`, and compiles pg_textsearch against
`postgresql-server-dev-17=${PG_DEV_VERSION}`. Two facts make that pin rot:

* nothing else notices a new CNPG `17-standard-trixie` (security rebuilds,
  new minors). Dependabot cannot read `FROM ${BASE}`, and the image workflow
  has no schedule by design;
* PGDG's main suite keeps only the newest minor. Once 17.13 ships, the pinned
  `postgresql-server-dev-17=17.12-...` is gone, and every rebuild fails until
  BASE and PG_DEV_VERSION move together.

PARITY. `PG_DEV_VERSION` must equal the `postgresql-17` package in the pinned
base. The package version is read by the workflow (`dpkg-query` inside the
pinned image) and handed to `parity`, which refuses any difference. The image
workflow runs it before the build on every pull request; the scheduled
refresh runs it on main. `check_pins` is the hermetic half: the base tag's
`MM.mm` is PG_DEV_VERSION's minor.

THE REFRESH (`cnpg-base-refresh.yaml`). `detect` compares the pinned digest
with the index ghcr serves for `17-standard-trixie`. When they differ, the
workflow reads `postgresql-17` from that new index, and `run` opens or
refreshes ONE signed App pull request on `cnpg-base/<MM.mm>-<12 hex>` that
changes exactly two lines of the Containerfile: BASE (tag `<MM.mm>-standard-trixie`
at the new digest) and PG_DEV_VERSION. The minor in the tag comes from the
package, and ghcr must serve `<MM.mm>-standard-trixie` as the SAME index;
until it does, the run says "image not ready" and writes nothing. The tag
matters: `cnpg-postgresql-image.yaml` publishes under the tag's `MM.mm`, and
CNPG reads the major from it.

THE PULL REQUEST IS OPENED WITH THE APP TOKEN, so `cnpg-postgresql-image.yaml`
runs on it and proves the new base: the dev package installs, `test.sh` boots
the image, the scan delta holds. A PERSON MERGES IT: no sweeper kind admits a
`cnpg-base/` branch. A closed one is not proposed again for that digest.

THE FILE IS READ AT THE TIP of main through the API, never from the workflow
checkout, because `repin_publish.publish` lays it over the tip's tree.

DRY UNLESS ARMED. `classes.json` `cnpg_base.live` arms the schedule and a
dispatch from main with `dry_run` false. A dry run mints a read-only token and
writes nothing.

Commands:

    cnpg_base.py parity --measured V [--containerfile P]   exit 1 on drift
    cnpg_base.py detect [--containerfile P]                -> changed, digest, pinned, upstream
    cnpg_base.py mode                                       EVENT, DRY_RUN, REF -> live
    cnpg_base.py run --owner O --digest D --measured V [--live]   GH_TOKEN (App, actions only)

Tests: python3 -m pytest scripts/tests/ -q
"""

import argparse
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request

import fan_out
import repin
import repin_publish
from repin import Refusal

CONTAINERFILE = "containers/cnpg-postgresql/Containerfile"
TEMPLATE = ".github/pull_request_template.md"
MAJOR = 17
IMAGE = "ghcr.io/cloudnative-pg/postgresql"
MOVING = f"{MAJOR}-standard-trixie"
TOKEN_URL = "https://ghcr.io/token?scope=repository:cloudnative-pg/postgresql:pull"
MANIFESTS = "https://ghcr.io/v2/cloudnative-pg/postgresql/manifests/"
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")
TIMEOUT = 30

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
BASE_KEY = "ARG BASE="
DEV_KEY = "ARG PG_DEV_VERSION="
BASE_LINE = re.compile(
    rf"ARG BASE=ghcr\.io/cloudnative-pg/postgresql:({MAJOR}\.[0-9]{{1,3}})-standard-trixie@(sha256:[0-9a-f]{{64}})")
# PGDG's package version for Debian 13: `<MM.mm>-<rev>.pgdg13+<build>`.
PACKAGE = re.compile(rf"({MAJOR}\.[0-9]{{1,3}})-[0-9]{{1,3}}\.pgdg13\+[0-9]{{1,3}}")
DEV_LINE = re.compile(rf"ARG PG_DEV_VERSION=({PACKAGE.pattern})")
BRANCH = re.compile(rf"cnpg-base/{MAJOR}\.[0-9]{{1,3}}-[0-9a-f]{{12}}")


def _check_files(files):
    if set(files) != {CONTAINERFILE}:
        raise Refusal(f"a cnpg-base commit changes {CONTAINERFILE} and nothing else; got {sorted(files)}")


LANE = repin_publish.Lane(BRANCH, "cnpg-base/", _check_files, "cnpg-base-refresh")


# --------------------------------------------------------------------------
# the two lines, read and moved
# --------------------------------------------------------------------------


def _only(lines, key):
    found = [i for i, line in enumerate(lines) if line.startswith(key)]
    if len(found) != 1:
        raise Refusal(f"{CONTAINERFILE}: {len(found)} `{key}` lines, not exactly one")
    return found[0]


def _key(minor):
    return tuple(int(x) for x in minor.split("."))


def package_minor(version):
    """`MM.mm` of a PGDG `postgresql-17` version; a Refusal for any other shape."""
    got = PACKAGE.fullmatch(version) if isinstance(version, str) else None
    if not got:
        raise Refusal(f"{version!r} is not a PGDG postgresql-{MAJOR} version (`{PACKAGE.pattern}`)")
    return got.group(1)


def read_pins(text):
    """`(minor, digest, pg_dev_version)` from the BASE and PG_DEV_VERSION lines."""
    lines = text.split("\n")
    base = BASE_LINE.fullmatch(lines[_only(lines, BASE_KEY)])
    if not base:
        raise Refusal(f"{CONTAINERFILE}: ARG BASE is not `{IMAGE}:{MAJOR}.N-standard-trixie@sha256:<64 hex>`")
    dev = DEV_LINE.fullmatch(lines[_only(lines, DEV_KEY)])
    if not dev:
        raise Refusal(f"{CONTAINERFILE}: ARG PG_DEV_VERSION is not a PGDG postgresql-{MAJOR} version")
    return base.group(1), base.group(2), dev.group(1)


def check_pins(text):
    """The hermetic half of parity: the base tag's minor is PG_DEV_VERSION's."""
    minor, _, dev = read_pins(text)
    if package_minor(dev) != minor:
        raise Refusal(f"{CONTAINERFILE}: the base tag's minor {minor} is not PG_DEV_VERSION {dev}'s minor")
    return minor


def parity(text, measured):
    """PG_DEV_VERSION equals `measured`, the `postgresql-17` package read from
    the pinned base."""
    check_pins(text)
    package_minor(measured)
    _, _, dev = read_pins(text)
    if measured != dev:
        raise Refusal(f"PG_DEV_VERSION is {dev}, but the pinned base carries postgresql-{MAJOR} "
                      f"{measured}. Move PG_DEV_VERSION with the base.")


def base_line(minor, digest):
    return f"{BASE_KEY}{IMAGE}:{minor}-standard-trixie@{digest}"


def bump(text, digest, measured):
    """`text` with BASE at `digest` (tagged with `measured`'s minor) and
    PG_DEV_VERSION at `measured`. Nothing else changes."""
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise Refusal(f"the base digest {digest!r} is not sha256 and 64 hex")
    old_minor, old_digest, _ = read_pins(text)
    minor = package_minor(measured)
    if digest == old_digest:
        raise Refusal(f"the base is already pinned at {digest}")
    if _key(minor) < _key(old_minor):
        raise Refusal(f"postgresql-{MAJOR} {measured} is older than the pinned {old_minor}")
    lines = text.split("\n")
    lines[_only(lines, BASE_KEY)] = base_line(minor, digest)
    lines[_only(lines, DEV_KEY)] = f"{DEV_KEY}{measured}"
    return "\n".join(lines)


def branch(minor, digest):
    name = f"cnpg-base/{minor}-{str(digest).removeprefix('sha256:')[:12]}"
    if not BRANCH.fullmatch(name):
        raise Refusal(f"no cnpg-base branch for {minor!r} at {digest!r}")
    return name


# --------------------------------------------------------------------------
# the registry
# --------------------------------------------------------------------------


class Net:
    """ghcr.io, anonymously, through urllib. Tests replace `open`."""

    def __init__(self, opener=urllib.request.urlopen):
        self.open = opener
        self._token = None

    def token(self):
        if self._token is None:
            with self.open(urllib.request.Request(TOKEN_URL), timeout=TIMEOUT) as answer:
                got = json.loads(answer.read(65536))
            if not isinstance(got, dict) or not isinstance(got.get("token"), str):
                raise Refusal("ghcr.io gave no anonymous pull token")
            self._token = got["token"]
        return self._token

    def index(self, reference):
        """The index digest ghcr serves for `cloudnative-pg/postgresql:<reference>`,
        or None when it serves nothing there. A single-arch manifest is a
        refusal: the pin is the index (the Containerfile says why)."""
        request = urllib.request.Request(
            MANIFESTS + reference, method="HEAD",
            headers={"Authorization": f"Bearer {self.token()}", "Accept": ", ".join(INDEX_TYPES)})
        try:
            with self.open(request, timeout=TIMEOUT) as answer:
                kind = (answer.headers.get("Content-Type") or "").split(";")[0].strip()
                digest = answer.headers.get("Docker-Content-Digest") or ""
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise Refusal(f"ghcr.io answered {exc.code} for postgresql:{reference}") from None
        if kind not in INDEX_TYPES:
            raise Refusal(f"postgresql:{reference} is {kind!r}, not a multi-arch image index")
        if not DIGEST.fullmatch(digest):
            raise Refusal(f"postgresql:{reference} came with no sha256 digest")
        return digest


def detect(text, net):
    """Whether `17-standard-trixie` serves another index than the pin."""
    minor, pinned, _ = read_pins(text)
    upstream = net.index(MOVING)
    if upstream is None:
        raise Refusal(f"ghcr.io serves no {IMAGE}:{MOVING}")
    return {"changed": "true" if upstream != pinned else "false", "digest": upstream,
            "pinned": f"{IMAGE}:{minor}-standard-trixie@{pinned}",
            "upstream": f"{IMAGE}:{MOVING}@{upstream}"}


# --------------------------------------------------------------------------
# one run
# --------------------------------------------------------------------------


def title(minor, digest):
    return f"chore(deps): bump the cnpg-postgresql base to {minor} at {digest[:19]} (yaadgaar 1158)"


def body(template, old_minor, old_digest, old_dev, minor, digest, measured):
    found = repin.headings(template)
    missing = [h for h in repin.REQUIRED if h not in [t for _, t in found]]
    if missing:
        raise Refusal(f"the pull request template is missing {', '.join(missing)}; "
                      "no body built from it can pass `ci / template`")
    filled = {
        "What": [f"Moves the cnpg-postgresql base from `{old_minor}-standard-trixie@{old_digest}` to "
                 f"`{minor}-standard-trixie@{digest}`, the index ghcr.io serves for `{MOVING}`, and "
                 f"`PG_DEV_VERSION` from `{old_dev}` to `{measured}`, the `postgresql-{MAJOR}` package "
                 "read from that index. Two lines of `containers/cnpg-postgresql/Containerfile`."],
        "Why": ["Yaadgaar 1158: the base is digest-pinned and nothing else refreshes it. PGDG keeps only "
                "the newest minor, so `PG_DEV_VERSION` must move with the base or the build breaks."],
        "Changelog": [f"- {title(minor, digest)}"],
        "Breaking?": ["no", "A base refresh changes no documented behaviour; consumers re-pin the "
                      "published image when they choose."],
        "Verification": ["`cnpg-postgresql image` on this pull request: parity, the build (the dev "
                         "package installs), `test.sh` (boot, BM25 and vector queries) and the scan "
                         "delta. Nothing was run before it was opened."],
        "Risk": ["A new PostgreSQL build reaches the operand image once this merges and the image "
                 "publishes. Clusters move only when their `imageName` is re-pinned. A person merges "
                 "this; no sweeper admits it. Undo by reverting the one commit. D80: this renders no "
                 "resource and touches no trust boundary."],
    }
    out = []
    for hashes, heading in found:
        out += [f"{hashes} {heading}", ""]
        out += filled.get(heading, ["Nothing specific to an automated base refresh."])
        out += [""]
    return "\n".join(out).rstrip() + "\n"


def run(client, net, digest, measured, live, org_template):
    """One run against actions main. Returns a row; raises Refusal for an error."""
    package_minor(measured)
    meta = client.repo()
    tip = client.branch_sha(meta["default_branch"])
    text = client.files_at(tip)[CONTAINERFILE]
    old_minor, old_digest, old_dev = read_pins(text)
    minor = package_minor(measured)
    row = {"action": "bump", "version": f"{minor}@{digest}", "why": "", "status": "", "url": ""}
    if digest == old_digest:
        return dict(row, action="current", status="nothing to do", why="main already pins this digest")
    tagged = net.index(f"{minor}-standard-trixie")
    if tagged != digest:
        return dict(row, status="image not ready",
                    why=f"{IMAGE}:{minor}-standard-trixie is {tagged}, not {digest}")
    moved = bump(text, digest, measured)
    br = branch(minor, digest)
    state = repin_publish.decide(client, br)
    if state == "merged":
        raise Refusal(f"the pull request on `{br}` merged, yet main pins another base. Fix it by hand.")
    if state == "suppressed":
        print(f"::warning::a person closed the pull request on `{br}`, so it is not proposed again.")
        return dict(row, status="declined")
    row["why"] = f"{MOVING} moved from {old_digest} to {digest}"
    if not live:
        open_pr = any(p["state"] == "open" for p in client.pulls(br))
        return dict(row, status="would refresh" if open_pr else "would open")
    template = client.template_at(tip) or org_template()
    got = repin_publish.publish(client, br, title(minor, digest),
                                body(template, old_minor, old_digest, old_dev, minor, digest, measured),
                                tip, {CONTAINERFILE: moved.encode()}, lane=LANE)
    return dict(row, status=got["status"], url=got["url"])


def is_live(event, dry_run, ref, armed_):
    if not armed_ or ref != "refs/heads/main":
        return False
    if event == "schedule":
        return True
    return event == "workflow_dispatch" and dry_run == "false"


def armed(classes):
    section = classes.get("cnpg_base")
    if not isinstance(section, dict) or not isinstance(section.get("live"), bool):
        raise Refusal("classes.json: `cnpg_base.live` must be true or false")
    return section["live"]


class Gh(repin_publish.Gh):
    """`repin_publish.Gh` on the cnpg-base lane, plus the reads this needs."""

    def __init__(self, owner):
        super().__init__(owner, fan_out.ACTIONS_REPO, lane=LANE)

    def files_at(self, sha):
        got = self.read_file(self.owner, self.name, CONTAINERFILE, sha)
        if got is None:
            raise Refusal(f"{CONTAINERFILE} is missing at {sha}")
        return {CONTAINERFILE: got[0]}

    def template_at(self, sha):
        got = self.read_file(self.owner, self.name, TEMPLATE, sha)
        return got[0] if got else None


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def main(argv):
    parser = argparse.ArgumentParser(prog="cnpg_base.py")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("parity")
    check.add_argument("--measured", required=True)
    check.add_argument("--containerfile", default=CONTAINERFILE)
    det = sub.add_parser("detect")
    det.add_argument("--containerfile", default=CONTAINERFILE)
    mode = sub.add_parser("mode")
    mode.add_argument("--classes", default="classes.json")
    go = sub.add_parser("run")
    go.add_argument("--owner", required=True)
    go.add_argument("--digest", required=True)
    go.add_argument("--measured", required=True)
    go.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "parity":
            parity(_read(args.containerfile), args.measured)
            print(f"PG_DEV_VERSION is the pinned base's postgresql-{MAJOR}: {args.measured}")
            return 0
        if args.command == "detect":
            got = detect(_read(args.containerfile), Net())
            for key, value in got.items():
                fan_out.output(key, value)
            print(f"{MOVING}: {got['digest']} (changed={got['changed']}; pinned {got['pinned']})")
            return 0
        if args.command == "mode":
            live = is_live(os.environ.get("EVENT", ""), os.environ.get("DRY_RUN", ""),
                           os.environ.get("REF", ""), armed(json.loads(_read(args.classes))))
            fan_out.output("live", "true" if live else "false")
            print(f"live={'true' if live else 'false'}")
            return 0
        row = run(Gh(args.owner), Net(), args.digest, args.measured, args.live, repin.org_template)
        repin_publish.summary("\n".join([
            f"## cnpg-postgresql base refresh ({'LIVE' if args.live else 'dry run'})", "",
            f"- action: `{row['action']}` at `{row['version']}`", f"- status: {row['status']}",
            f"- why: {fan_out.clean(row['why'])}"] + ([f"- pull request: {row['url']}"] if row["url"] else [])))
        print(f"{row['action']} {row['version']}: {row['status']} ({row['why']})")
        return 0
    except Refusal as refusal:
        print(f"::error::{fan_out.annotation(str(refusal))}")
        return 1
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"::error::{fan_out.annotation(f'upstream read failed: {exc}')}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
