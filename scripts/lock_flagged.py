#!/usr/bin/env python3
"""Is this pull request a lockfile-only move of flagged crates? YAADGAAR 1004.

THE RULE'S SOURCE. ADR-1729 (Max, 2026-12-12) accepts ADR-1613: in a yadgarhq
repository, a pull request may go in on green required checks with no separate
adversarial review when ALL of these hold, and only once a script checks them
mechanically. This is that script. Until a caller runs it, each such pull
request still gets the adversarial review.

    1. The diff touches `Cargo.lock` only.
    2. Every crate whose version changes is flagged by `cargo deny check` on the
       BASE sha as yanked or under an advisory.
    3. Each new version is semver-compatible with the old one (same major, or
       same minor for 0.x) and newer.
    4. No other crate's version, checksum, source or dependency list changes.

A deny.toml ignore, or a flagged crate with no fixed version in range, is not
this shape and still needs Max's ruling (ADR-1729).

FAIL CLOSED. Exit 0 means eligible and nothing else does. Any doubt is a
violation, listed on stderr with exit 1: a line of cargo-deny output that is not
JSON, no cargo-deny summary row (the run did not finish), a lock that does not
parse, a crate added or removed, two versions of one crate that cannot be paired
one to one, a 0.0.x move, a prerelease or build suffix, a downgrade, a source
that is not crates.io. Bad arguments exit 2.

INPUTS ARE FILES, SO THE CALLER OWNS GIT AND CARGO. The script runs neither; a
caller (the orchestrator, or a later sweeper kind) gathers the four inputs and
this judges them. From a clone of the consumer:

    git diff --name-status --no-renames BASE HEAD      > diff
    git show BASE:Cargo.lock                           > base.lock
    git show HEAD:Cargo.lock                           > head.lock
    git checkout BASE && cargo deny --all-features --format json \\
        check advisories 2> deny.jsonl                 # exit 1 is expected
    python3 scripts/lock_flagged.py --diff diff --base-lock base.lock \\
        --head-lock head.lock --deny deny.jsonl

`--all-features` as the published `cargo-deny` hook runs it
(.pre-commit-hooks.yaml). A diagnostic counts as a flag when its code is
`yanked` or it carries an `advisory`, at severity `error` or `warning`, and it
flags the exact (name, version) in `graphs[].Krate`: a flag on another version
of the crate does not count. No lockstep exemption: serde pins serde_core
exactly, so they move together, and each must be flagged in its own right (both
were, on 2026-12-11).
"""

import argparse
import json
import re
import sys
import tomllib
from collections import Counter

LOCK = "Cargo.lock"
CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
FLAG_SEVERITIES = ("error", "warning")


class Doubt(Exception):
    """An input this script cannot judge: not eligible."""


def check_diff(text):
    """Criterion 1: exactly `M<TAB>Cargo.lock`, at the root."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return [f"the diff names no file; it must modify {LOCK} only"]
    return [f"the diff line `{line}` is not a modification of the root {LOCK} alone"
            for line in lines if line != f"M\t{LOCK}"]


def parse_lock(text, label):
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise Doubt(f"{label} {LOCK} does not parse: {err}") from err
    packages = doc.pop("package", [])
    if not isinstance(packages, list):
        raise Doubt(f"{label} {LOCK}: `package` is not an array of tables")
    table = {}
    for pkg in packages:
        name, version = pkg.get("name"), pkg.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            raise Doubt(f"{label} {LOCK}: a package has no string name and version")
        key = (name, version, pkg.get("source"))
        if key in table:
            raise Doubt(f"{label} {LOCK}: {name} {version} is listed twice")
        table[key] = pkg
    return doc, table


def parse_deny(text):
    """The (name, version) pairs cargo-deny flags as yanked or advised."""
    flagged, summary = {}, False
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as err:
            raise Doubt(f"cargo-deny output line {n} is not JSON: {line[:80]!r}") from err
        kind = row.get("type") if isinstance(row, dict) else None
        if kind == "summary":
            summary = True
            continue
        if kind != "diagnostic":
            raise Doubt(f"cargo-deny output line {n} has unknown type {kind!r}")
        fields = row.get("fields")
        if not isinstance(fields, dict):
            raise Doubt(f"cargo-deny output line {n} has no fields")
        if fields.get("code") != "yanked" and not fields.get("advisory"):
            continue
        if fields.get("severity") not in FLAG_SEVERITIES:
            continue
        graphs = fields.get("graphs")
        if not isinstance(graphs, list) or not graphs:
            raise Doubt(f"cargo-deny output line {n}: a flag names no crate")
        why = (fields.get("advisory") or {}).get("id") or fields.get("code")
        for graph in graphs:
            krate = graph.get("Krate") if isinstance(graph, dict) else None
            if not isinstance(krate, dict) or not all(
                    isinstance(krate.get(k), str) for k in ("name", "version")):
                raise Doubt(f"cargo-deny output line {n}: a flag names no crate")
            flagged.setdefault((krate["name"], krate["version"]), []).append(str(why))
    if not summary:
        raise Doubt("cargo-deny output has no summary row; the run did not finish")
    return flagged


def semver(version):
    m = SEMVER.fullmatch(version)
    return tuple(int(x) for x in m.groups()) if m else None


def compat(parts):
    """Cargo's caret range key; None for 0.0.x, where every patch is its own range."""
    major, minor, _ = parts
    if major:
        return (major,)
    if minor:
        return (0, minor)
    return None


def pair(name, old, new):
    """Pair the removed and added versions of one crate one to one."""
    if len(old) == len(new) == 1:
        return [(old[0], new[0])], []
    keys = {}
    for side, pkgs in (("old", old), ("new", new)):
        for pkg in pkgs:
            parts = semver(pkg["version"])
            key = compat(parts) if parts else None
            if key is None:
                return [], [f"{name}: versions {sorted(p['version'] for p in old + new)} "
                            "cannot be paired one to one"]
            keys.setdefault(key, {"old": [], "new": []})[side].append(pkg)
    if any(len(v["old"]) != 1 or len(v["new"]) != 1 for v in keys.values()):
        return [], [f"{name}: versions {sorted(p['version'] for p in old + new)} "
                    "cannot be paired one to one"]
    return [(v["old"][0], v["new"][0]) for v in keys.values()], []


def check_move(name, old, new, flagged):
    """Criteria 2 and 3 for one moved version."""
    out, ov, nv = [], old["version"], new["version"]
    if old.get("source") != CRATES_IO or new.get("source") != CRATES_IO:
        out.append(f"{name} {ov} -> {nv}: source {old.get('source')!r} -> "
                   f"{new.get('source')!r} is not crates.io on both sides")
    if (name, ov) not in flagged:
        out.append(f"{name} {ov} -> {nv}: {name} {ov} is not flagged by cargo-deny on the base")
    op, np = semver(ov), semver(nv)
    if op is None or np is None:
        out.append(f"{name} {ov} -> {nv}: not a plain MAJOR.MINOR.PATCH version")
        return out
    if compat(op) is None or compat(op) != compat(np):
        out.append(f"{name} {ov} -> {nv}: not semver-compatible")
    elif np <= op:
        out.append(f"{name} {ov} -> {nv}: the new version is not newer")
    return out


def repoint(dep, renames):
    """`name old` or `name old (source)` -> the moved version; anything else as is."""
    parts = dep.split(" ", 2)
    if len(parts) >= 2 and (parts[0], parts[1]) in renames:
        parts[1] = renames[(parts[0], parts[1])]
    return " ".join(parts)


def judge(diff, base_text, head_text, deny_text):
    """(moves, violations). Eligible only when violations is empty and moves is not."""
    violations = check_diff(diff)
    flagged = parse_deny(deny_text)
    base_rest, base = parse_lock(base_text, "base")
    head_rest, head = parse_lock(head_text, "head")
    for key in sorted(set(base_rest) | set(head_rest)):
        if base_rest.get(key) != head_rest.get(key):
            violations.append(f"{LOCK} top-level `{key}` changes")

    removed = [base[k] for k in base if k not in head]
    added = [head[k] for k in head if k not in base]
    names = sorted({p["name"] for p in removed} | {p["name"] for p in added})
    moves, renames = [], {}
    for name in names:
        old = [p for p in removed if p["name"] == name]
        new = [p for p in added if p["name"] == name]
        if not old or not new:
            for p in old:
                violations.append(f"{name} {p['version']}: package removed")
            for p in new:
                violations.append(f"{name} {p['version']}: package added")
            continue
        pairs, bad = pair(name, old, new)
        violations += bad
        for o, n in pairs:
            violations += check_move(name, o, n, flagged)
            moves.append((name, o["version"], n["version"],
                          flagged.get((name, o["version"]), [])))
            renames[(name, o["version"])] = n["version"]

    for key in sorted(set(base) & set(head), key=str):
        b, h = base[key], head[key]
        label = f"{key[0]} {key[1]}"
        for field in sorted((set(b) | set(h)) - {"dependencies"}):
            if b.get(field) != h.get(field):
                violations.append(f"{label}: {field} changes without a version move")
        deps_b = Counter(repoint(d, renames) for d in b.get("dependencies", []))
        if deps_b != Counter(h.get("dependencies", [])):
            violations.append(f"{label}: dependency list changes without a version move")

    if not moves and not violations:
        violations.append(f"no crate moves in {LOCK}")
    return moves, violations


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--diff", required=True, help="git diff --name-status --no-renames BASE HEAD")
    ap.add_argument("--base-lock", required=True, help="Cargo.lock at BASE")
    ap.add_argument("--head-lock", required=True, help="Cargo.lock at HEAD")
    ap.add_argument("--deny", required=True, help="cargo deny --format json check advisories, on BASE")
    args = ap.parse_args(argv)
    try:
        texts = []
        for path in (args.diff, args.base_lock, args.head_lock, args.deny):
            with open(path, encoding="utf-8") as fh:
                texts.append(fh.read())
        moves, violations = judge(*texts)
    except Doubt as err:
        moves, violations = [], [str(err)]
    except Exception as err:  # noqa: BLE001 - fail closed on anything unforeseen
        moves, violations = [], [f"unexpected {type(err).__name__}: {err}"]
    if violations:
        print("not eligible (ADR-1729 lockfile-only flagged-crate rule):", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1
    print(f"eligible (ADR-1729): {LOCK} only; {len(moves)} flagged crate version(s) move in range:")
    for name, old, new, why in moves:
        print(f"  {name} {old} -> {new} ({', '.join(sorted(set(why)))})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
