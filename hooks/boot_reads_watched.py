#!/usr/bin/env python3
"""ADR-0523: a file read at boot is WATCHED, or it is declared UNWATCHED with a reason.

LEDGER 726. ADR-0523 makes a process exit when the security material it read at
boot is replaced underneath it. Every service builds that set in one expression,
`rotate::watch_set`, and every service's `tests/assembly.rs` asserts the set
against a LITERAL path list. That test kills one mutant and is blind to its
opposite:

  * DELETE a member from `watch_set` and the literal list no longer matches. RED.
  * ADD a file to the boot path and watch nothing. The literal list still
    matches `watch_set`, because `watch_set` did not change. GREEN.

Nothing in the estate compares the files a service READS at boot against the
files it WATCHES. The assembly test asserts the watch set against itself.

THE CLASS IS ALREADY REALISED. `yadgarhq/iam` reads `encryption.key` and
`blind-index.key` at boot -- `src/main.rs` `Keys::from_env`, through
`src/crypto.rs` `read_key` -- and neither is a member of `iam::rotate::watch_set`,
whose five materials are the listener, the upstream, the broker credential, the
enrolment CA and the mounted configuration document. Every rotation test in that
repository is green.

WHAT THIS GATE IS, AND WHY IT IS NOT "THE SAME FAILURE WITH AN EXTRA STEP".
The obvious detector -- a second list, in a test, naming the files boot reads --
fails exactly where the first one does: an author who forgets the watch-set
member forgets the list entry too, and the suite stays green. The direction of
the default is the whole difference.

  * With a second list, FORGETTING IS GREEN.
  * Here, FORGETTING IS RED. An unmarked filesystem read is a violation. The
    author cannot reach a passing state without saying, at the read site, which
    material carries this file into the watch set -- or that it is not carried,
    and why.

The marker is not a list. It lives on the line that does the reading, it is
written in the same edit that adds the read, and its ABSENCE is the failure.

WHERE EACH SIDE OF THE COMPARISON COMES FROM (ADR-0599). A check whose two
sides are derived from one source can never fail, and this estate has now
measured that class five times. The sides here:

  * Side A is the CALL EXPRESSION in the repository's own `src/`, found by
    scanning source text. It is what the author actually wrote, not a list of
    what they meant.
  * Side B is `src/rotate.rs` -- the set of `impl Material for T` blocks and the
    `watch_set` signature. A `WATCHED` marker must NAME one of them.

Neither is computed from the other. A read marked `ADR-0523-WATCHED: Foo` where
`src/rotate.rs` has no `Foo` is refused, so the marker cannot be satisfied by
inventing a name at the read site.

THE RESIDUAL HOLE, STATED PLAINLY. A marker naming a REAL material for the
WRONG path passes: `ADR-0523-WATCHED: ServerTls` on a read of an unrelated key
is not detected. That is lying rather than forgetting, and this gate closes
forgetting. Closing lying needs the mechanism this gate is the cheap stand-in
for: hoist the file-reading half of boot into a library function, route every
read through a shim that records the path in a ledger, and assert in
`tests/assembly.rs` that the ledger and `watch_set` agree. That comparison has
no author-written middle term at all. It does not exist today because no test in
any of these repositories can reach `fn main`, and building it is a boot
refactor in six repositories rather than a hook.

THE EXCLUSION IS PART OF THE DESIGN, NOT A CONCESSION. A gate with no declared
exclusion is a gate that gets deleted the first time it fires on a file somebody
deliberately does not watch -- and `iam`'s two crypto keys are exactly that file,
with the ruling on them reserved. `ADR-0523-UNWATCHED: <reason>` records the
decision where the next reader of that line will find it, and
`git grep ADR-0523-UNWATCHED` answers "which boot reads are unwatched, and why"
in one command. That is the property `ADR-0569-EXCEPTION` is built for, applied
here.

TWO FLOORS AND A FAIL-CLOSED, because there are three ways this can go blind and
they are independent.

  * No Rust source root, or no `.rs` file under one. A gate that searched
    nothing proves nothing (`no_compiled_in_defaults.sh`'s rule, unchanged).
  * No read site judged. Every repository in this estate reads at least its
    database password or its listener key at boot; a run that judged zero found
    none of them, which means the classifier below no longer recognises the
    shape the code is written in -- UNLESS those reads moved into a library
    (LEDGER 925 B-U5: `yadgar-lifecycle`'s `serve-tls` reads the listener's
    files inside the crate). Then, and only then, the watch-set file says so
    with `ADR-0523-LIBRARY-WATCHED: <path>`, a marker refused unless the path is
    a measured library material, the watch set names it, `Cargo.toml` compiles
    the crate's feature in, and no local type shadows it. See
    `LIBRARY_WATCHED`. It never excuses a read in `src/`.
  * AN UNCLASSIFIED FILESYSTEM TOKEN REFUSES THE RUN. Every `fs::NAME`,
    `File::NAME` and `OpenOptions` in scanned source must be a known read, a
    known write, or a known type mention. A repository that starts reading
    through a call this file does not know would otherwise pass silently, having
    inspected everything except the thing that changed. Refusing is how the gate
    stays honest as the code moves; the fix is one entry in a table below.

`language: script` AND STDLIB ONLY, for the reason `certificate_usages.py`,
`complexity.py`, `observe_coverage.py` and `run_block_size.py` all record:
`language: python` makes pre-commit pip-install this repository, which is not a
package, and the failure surfaces in the CONSUMING repository where nothing
explains it. Under `language: script` the working directory is the consumer's
root, which is what lets the walk below see the consumer's tree.

That forces a hand-written scan of Rust rather than a parser. Two traps make the
naive version wrong, and both are in the real corpus:

  * BRACES INSIDE STRING LITERALS. `tracing::info!("{}", x)` and every format
    string in these repositories carry `{`, so counting braces over raw text to
    find the end of a `#[cfg(test)]` module drifts within a few hundred lines and
    then skips, or fails to skip, an arbitrary span. Strings and comments are
    blanked to spaces FIRST, newlines preserved, so line numbers survive and the
    depth count is over code alone.
  * TEST CODE READS FILES CONSTANTLY. `src/crypto/tests.rs`,
    `src/service/tests.rs` and inline `#[cfg(test)] mod tests` blocks write and
    read fixtures on every run. Scanning them would make the gate's output
    entirely noise, which is how a gate gets an exemption list and stops meaning
    anything.

`scripts/tests/test_boot_reads_watched.py` asserts the blanking pass against
both traps, and asserts the REFUSALS rather than only the pass -- a gate fed
conforming trees alone proves it returns 0, which `true` also does.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

# A repository adopting this gate must have a watch set for a marker to name.
# LEDGER 813: `yadgar-lifecycle` split a 1536-line `src/rotate.rs` into
# `src/rotate/{mod,inputs,schedule,schedule_error}.rs` to clear this estate's
# 500-line file ceiling (ledger 719). A consumer's own `src/rotate.rs` crosses
# that ceiling the same way eventually, so Side B accepts either shape --
# `rotate_files()` below is where that is decided; ROTATE/ROTATE_DIR are used
# only for messages and the flat-file fast path.
ROTATE = Path("src") / "rotate.rs"
ROTATE_DIR = Path("src") / "rotate"
ROTATE_DESC = f"{ROTATE} (or {ROTATE_DIR}/)"


def rotate_files() -> list[Path]:
    """Every file declaring the watch set, THE UNION of both shapes this gate
    accepts, since Rust 2018 makes them coexist by design rather than by
    accident.

    Flat: `src/rotate.rs`. Split: `src/rotate/*.rs` (ledger 813) -- `mod.rs`
    plus whatever siblings the file holds, since `impl Material for T` and
    `fn watch_set` may land in any of them (lifecycle's own split puts them in
    different files).

    `src/rotate.rs` DECLARING `mod schedule;` WITH NO `src/rotate/mod.rs` AT
    ALL is valid, idiomatic Rust 2018+ -- `schedule` then lives at
    `src/rotate/schedule.rs`, a sibling directory of the very file that
    declares it. An earlier revision of this function treated the flat file
    and the directory as mutually exclusive, picking the flat file whenever
    both existed. That refuses exactly the tree a PARTIAL split produces: a
    repository that pulled one `impl Material` out of a growing `rotate.rs`
    into `rotate/schedule.rs`, without renaming `rotate.rs` to `rotate/mod.rs`,
    has its watch set declared across BOTH, and the old either-or logic would
    judge a marker naming the extracted material against the flat file alone
    and refuse it as unknown. Reading the union costs nothing when only one
    shape exists and is the only correct answer when both do: growing the
    accepted name set can only let a WATCHED marker validate more Side B
    names, never let an unmarked read through unjudged.

    Neither existing returns an empty list, which the call sites below treat
    as "no watch set declared".

    TEST-NAMED FILES EXCLUDED THE SAME WAY `source_files()` EXCLUDES THEM FROM
    SIDE A -- a REVIEW FINDING. `ROTATE_DIR.rglob("*.rs")` read `src/rotate/
    tests.rs` and `src/rotate/tests/*.rs` the same as any real sibling, so a
    `FakeMaterial` planted in test-only fixture code -- never compiled into
    the service -- validated a WATCHED marker naming it. Side B must apply
    the identical exclusion Side A already does, or a marker can be satisfied
    by a name that names nothing real.
    """
    found: list[Path] = []
    if ROTATE.is_file():
        found.append(ROTATE)
    if ROTATE_DIR.is_dir():
        for path in sorted(ROTATE_DIR.rglob("*.rs")):
            if not path.is_file():
                continue
            if "tests" in path.parts or path.name == "tests.rs":
                continue
            found.append(path)
    return found

# `fs::NAME` calls that read file CONTENT. Each needs a marker.
READ_FS = {"read", "read_to_string", "read_dir"}

# `fs::NAME` calls that do not read content, and the type names in the same
# namespace. Listed rather than inferred: an unknown name refuses the run.
WRITE_FS = {
    "write",
    "create_dir",
    "create_dir_all",
    "remove_file",
    "remove_dir",
    "remove_dir_all",
    "rename",
    "copy",
    "set_permissions",
    "hard_link",
    "soft_link",
}
META_FS = {
    "metadata",
    "symlink_metadata",
    "canonicalize",
    "read_link",
    "exists",
    "try_exists",
}
TYPE_FS = {
    "File",
    "OpenOptions",
    "Metadata",
    "Permissions",
    "DirEntry",
    "ReadDir",
    "FileType",
    "DirBuilder",
}

# `File::NAME`. `open` and `options` reach a read; `create` and `create_new` do
# not. UNLIKE `fs::`, AN UNKNOWN NAME HERE IS IGNORED RATHER THAN REFUSED, and
# the asymmetry is measured rather than a preference: `yadgar-lifecycle` exports
# its own `rotate::File` -- the watch-set descriptor -- whose constructors are
# `File::read` and `File::certificate`, and every service's `src/rotate.rs` calls
# them. Refusing an unknown `File::NAME` reddens all six repositories on a name
# collision with nothing wrong. The hole that opens is narrow and shallow:
# `std::fs::File`'s associated-function set is the standard library's, so it
# cannot grow because somebody edited a repository here.
READ_FILE = {"open", "options"}

# `use std::fs::read;` would let `read(path)` do the work with no `fs::` at the
# call site, and a bare `read(` is far too common a name to match on. Importing
# the FUNCTION is refused so the call always names its module -- which is also
# how every one of these repositories already writes it.
FS_IMPORT = re.compile(
    r"\buse\s+(?:::\s*)?(?:[A-Za-z_][A-Za-z0-9_]*::)*(?:fs|fs_err)::(\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*)"
)

# `OpenOptions::new()` builds a handle that MAY read, and the mode is decided by
# a builder call this scan does not follow. Counted as a read: the conservative
# direction is the one that asks for a marker.
OPEN_OPTIONS = re.compile(r"\bOpenOptions::new\s*\(")

# YAADGAAR 263. `fs_err` is `std::fs` with better errors and the same function
# names, so it is a filesystem module exactly like `fs`. A module spelled any
# other way -- `use std::fs as sfs;`, `use std::fs::{self as f};`, `use
# tokio::fs as tfs;` -- is resolved per file by `use_aliases()` and joins the
# alternation, so `sfs::read_to_string(..)` is judged like `fs::read_to_string`.
FS_MODULES = ("fs", "fs_err")
IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
USE_STATEMENT = re.compile(r"\buse\s+([^;]*);")


def _use_paths(tree: str) -> list[tuple[tuple[str, ...], str | None]]:
    """Flatten one `use` tree to (full path, alias) pairs. `self` keeps the prefix."""
    pos = 0

    def skip() -> None:
        nonlocal pos
        while pos < len(tree) and tree[pos].isspace():
            pos += 1

    def ident() -> str | None:
        nonlocal pos
        skip()
        m = re.compile(IDENT).match(tree, pos)
        if not m:
            return None
        pos = m.end()
        return m.group(0)

    def parse(prefix: tuple[str, ...]) -> list[tuple[tuple[str, ...], str | None]]:
        nonlocal pos
        out: list[tuple[tuple[str, ...], str | None]] = []
        path = prefix
        while True:
            skip()
            if pos < len(tree) and tree[pos] == "{":
                pos += 1
                while True:
                    out.extend(parse(path))
                    skip()
                    if pos < len(tree) and tree[pos] == ",":
                        pos += 1
                        skip()
                        if pos < len(tree) and tree[pos] == "}":
                            pos += 1
                            return out
                        continue
                    if pos < len(tree) and tree[pos] == "}":
                        pos += 1
                    return out
            if pos < len(tree) and tree[pos] == "*":
                pos += 1
                return out
            name = ident()
            if name is None:
                return out
            if name != "self":
                path = path + (name,)
            skip()
            if tree.startswith("::", pos):
                pos += 2
                continue
            alias = None
            if re.compile(r"as\b").match(tree, pos):
                pos += 2
                alias = ident()
            out.append((path, alias))
            return out

    # A leading `::` (`use ::std::fs as X`) only anchors the path at the crate
    # graph root; it names no segment and is skipped (YAADGAAR 243).
    skip()
    if tree.startswith("::", pos):
        pos += 2
    return parse(())


def use_aliases(code: str) -> tuple[set[str], set[str]]:
    """(filesystem module aliases, `File` type aliases) declared by `use` in this file.

    Run on the BLANKED text, so a `use` in a comment or string is not an alias,
    and over statements joined to their `;`, so a rustfmt-wrapped group is seen.
    A path counts only when it ends in the filesystem module (`std::fs`,
    `tokio::fs`, `fs_err`) or its `File` -- `use crate::net::Socket as F` does not
    make `F::open` a read.
    """
    modules: set[str] = set()
    files: set[str] = set()
    for statement in USE_STATEMENT.finditer(code):
        for path, alias in _use_paths(statement.group(1)):
            if not alias or alias == "_":
                continue
            if path[-1] in FS_MODULES:
                modules.add(alias)
            elif len(path) >= 2 and path[-1] == "File" and path[-2] in FS_MODULES:
                files.add(alias)
    return modules, files

WATCHED = re.compile(r"ADR-0523-WATCHED:\s*([A-Za-z_][A-Za-z0-9_]*)")
UNWATCHED = re.compile(r"ADR-0523-UNWATCHED:\s*(\S.*)")

# How far above a read a marker may sit. A read is often the tail of a `let`
# whose line above is code, so the marker goes on the read's own line or in the
# comment block over the statement. Ten lines covers a doc comment; a marker is
# consumed by the NEAREST read below it, so one marker can never cover two.
LOOKBACK = 10

# A reason short enough to be a placeholder is not a reason. `iam`'s is a
# paragraph; this floor only refuses `ADR-0523-UNWATCHED: todo`.
MIN_REASON = 24

IMPL_MATERIAL = re.compile(r"\bimpl(?:\s*<[^>]*>)?\s+Material\s+for\s+([A-Za-z_][A-Za-z0-9_]*)")
WATCH_SET_FN = re.compile(r"\bfn\s+watch_set\b")

# LEDGER 925 B-U5. A boot read can live in a LIBRARY: `yadgar-lifecycle`'s
# `serve-tls` feature reads the listener's certificate, key and client CA inside
# `ServerTls`, and the crate's own `impl Material for ServerTls` puts exactly
# those files in the watch set. A repository whose only boot reads were the
# listener's then has no `fs::` read left in `src/`, and the zero-read floor in
# `main()` refuses it. This marker is the one way through that floor:
#
#   // ADR-0523-LIBRARY-WATCHED: yadgar_lifecycle::serve_tls::ServerTls
#
# It is a SIDE B statement, so it is read only out of `rotate_files()`, outside
# `#[cfg(test)]` spans. It is refused unless ALL of these hold, whatever the
# read count:
#
#   * the path is a key of LIBRARY_MATERIALS -- measured, not inferred;
#   * its last segment is a name the `watch_set` signature or an
#     `impl Material` in the watch-set files declares (`watch_set_names()`);
#   * `Cargo.toml` `[dependencies]` -- never dev, build or target tables --
#     holds the crate under its own name, not `optional`, not a `package =`
#     rename, with the feature listed;
#   * no non-test source file implements `Material` for the same name. Rust's
#     orphan rule forbids implementing lifecycle's trait for lifecycle's type
#     outside lifecycle, so a local impl means a LOCAL type of that name, whose
#     reads the crate's impl does not carry;
#   * POSITIVE EVIDENCE that the name IS the library's: some non-test source
#     file imports it from the declared module (`use yadgar_lifecycle::
#     serve_tls::ServerTls` or `use yadgar_lifecycle::serve_tls::{.., ServerTls,
#     ..}`), and no non-test source file aliases anything `as ServerTls`, which
#     would let `use crate::tls::MyTls as ServerTls` borrow the name.
#
# It never excuses a read in `src/`: every `fs::` read is still judged against
# its own marker, and the declaration only answers the zero-read floor.
#
# TWO RESIDUAL HOLES, stated plainly.
#
#   * This gate trusts that the library's `files()` names every file the
#     library reads. That is the library's own property, owned by its own suite
#     (`yadgar-lifecycle`'s `tests/serve_tls_watch.rs`), not by this scan. Reads
#     inside a library with no LIBRARY_MATERIALS entry are outside this scan
#     with or without a declaration. `yadgar-store`'s `DB_PASSWORD_FILE` is
#     covered (`CredentialSource::watched_files`), and so is sqlx's
#     `DB_SSL_CA_FILE` read, through `PoolConfig::watched_files` (yaadgaar 274).
#     The Valkey TLS files that `yadgar_cache::tls` reads from caller-supplied
#     paths are covered through `tls::watched_files` (yaadgaar 274).
#   * In a DECLARING repository the zero-read floor no longer catches a blind
#     classifier. A shape this scan does not see -- a read through a helper
#     crate other than `fs_err` -- passes with the marker and is refused
#     without it. It already passes silently on main in any repository with at
#     least one visible read, so the declaration widens no hole that a
#     repository with reads does not already have. (`use std::fs as sfs`,
#     `use std::fs::File as F` and `fs_err::` are resolved by `use_aliases()`
#     since yaadgaar 263 and are no longer part of this hole.)
LIBRARY_WATCHED = re.compile(
    r"ADR-0523-LIBRARY-WATCHED:\s*([A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)+)"
)

class Library(NamedTuple):
    """One measured library material.

    `crate` is the crate as named in Cargo.toml. `feature` is the cargo feature
    that compiles the READS, or None when the crate has no feature to enable.

    A MATERIAL library (`accessor` None) carries its files through its own
    `impl Material`, so its evidence on Side B is its name in the `watch_set`
    signature or an `impl Material` there.

    A PATHS library (`accessor` set) has no `impl Material`: it returns the
    paths it read from a method (or, for a module key, a free function), and
    the consumer adds each to its watch set with `Inputs::also`. Its evidence on
    Side B is that fold, in production code of the watch-set files: a call to
    `accessor` (`.watched_files()`, `Type::watched_files` or
    `module::watched_files`) and an `.also(` call. `files` names the variables
    whose files the accessor returns, for the record and the report.
    """

    crate: str
    feature: str | None
    accessor: str | None = None
    files: tuple[str, ...] = ()


# Library path -> Library. Add an entry only after reading the crate's source.
#
# `yadgar_lifecycle::serve_tls::ServerTls`: `src/serve_tls.rs`
# `impl crate::rotate::Material for ServerTls` returns the certificate, the key
# and -- exactly when a verifying mode reads it -- the client CA; verified at
# tags v0.2.19 and v0.2.20 (src/serve_tls.rs:471 at v0.2.20). `serve-tls`
# compiles only the reads: the impl is `#[cfg(feature = "rotate")]`, and
# `rotate` is a DEFAULT feature of the crate. This gate does not check it
# because it need not: a consumer whose `watch_set` folds `ServerTls` in as a
# `Material` cannot compile without that impl. The impl landed in the same
# commit as the `serve-tls` feature (lifecycle#27), and cargo refuses the
# feature on any tag before it.
#
# `yadgar_cache::ValkeyConfig` (yaadgaar 1122): verified at yadgarhq/cache tag
# v0.0.5 (commit a49cbb5). `ValkeyConfig::from_lookup` (src/config.rs) -- and
# `Cache::from_env` / `Cache::from_lookup` (src/cache.rs), which call it when
# the cache is enabled -- read four files and nothing else: the password named
# by YADGAR_VALKEY_PASSWORD_FILE (src/config.rs `read_password`) and, when
# VALKEY_TLS_ENABLED is "1", the CA, client certificate and client key named by
# VALKEY_TLS_CA_FILE, VALKEY_TLS_CLIENT_CERT_FILE and
# VALKEY_TLS_CLIENT_KEY_FILE (src/tls.rs `Material::read_with`). Those are the
# only `std::fs` calls in the crate. `ValkeyConfig::watched_files()` returns
# exactly those paths, in that order: CA, certificate, key, password. The crate
# has no `impl Material` and no cargo feature, so the entry is PATHS-kind with
# no feature. The crate root re-exports the type, and consumers import it from
# there (`use yadgar_cache::{.., ValkeyConfig}` in tag's `src/cache.rs`), so
# the key is the root path, not `yadgar_cache::config::ValkeyConfig`.
#
# THE PATHS KIND HAS ONE MORE RESIDUAL HOLE. The fold may go through a local
# wrapper (tag's `crate::cache::Config::watched_files` delegates to the
# library's), and this scan does not follow the call into the wrapper. It
# checks that the watch-set files call a method of that name and add paths
# with `.also(`; that the wrapper delegates is held by the consumer's own
# assembly test (tag's `tests/assembly.rs`).
LIBRARY_MATERIALS = {
    "yadgar_lifecycle::serve_tls::ServerTls": Library("yadgar-lifecycle", "serve-tls"),
    "yadgar_cache::ValkeyConfig": Library(
        "yadgar-cache",
        None,
        accessor="watched_files",
        files=(
            "VALKEY_TLS_CA_FILE",
            "VALKEY_TLS_CLIENT_CERT_FILE",
            "VALKEY_TLS_CLIENT_KEY_FILE",
            "YADGAR_VALKEY_PASSWORD_FILE",
        ),
    ),
    # `yadgar_store::credentials::CredentialSource` / `yadgar_store::pool::PoolConfig`
    # (yaadgaar 274): verified at yadgarhq/store tag v0.9.7 (commit e4d03c3).
    # `CredentialSource::resolve` (src/credentials.rs) reads the SecretFile path
    # and nothing else; the pool's only boot read is sqlx loading `ssl_ca`
    # (src/pool.rs `connect_options`). `watched_files()` returns exactly those.
    # No `impl Material`, no cargo feature: PATHS kind. The crate root re-exports
    # neither type, so the keys are the module paths consumers import.
    "yadgar_store::credentials::CredentialSource": Library(
        "yadgar-store",
        None,
        accessor="watched_files",
        files=("DB_PASSWORD_FILE",),
    ),
    "yadgar_store::pool::PoolConfig": Library(
        "yadgar-store",
        None,
        accessor="watched_files",
        files=("DB_SSL_CA_FILE",),
    ),
    # `yadgar_cache::tls` (yaadgaar 274): verified at yadgarhq/cache tag
    # v0.1.7 (commit 9165411). `tls::check` and `tls::certificates`
    # (src/tls.rs) read the CA and, when the caller passes a client pair, the
    # client certificate and key, all through `Material::read_with`, from paths
    # the CALLER supplies (gateway parses its own `VALKEY_TLS_*`, gateway#304).
    # `tls::watched_files(ca, pair)` returns exactly those paths in read order;
    # the crate's own test ties it to `read_with`. No `impl Material`, no cargo
    # feature: PATHS kind. The accessor is a free function of the module, so the
    # key is the MODULE path: the import evidence is `use yadgar_cache::tls;` and
    # the fold calls `tls::watched_files(..)`. RESIDUAL: a `use` that reaches into
    # the module (`use yadgar_cache::tls::check;`) also counts as the import, and
    # this scan does not refuse a local `mod tls`, so the consumer's assembly test
    # holds that its `tls` is the library's.
    "yadgar_cache::tls": Library(
        "yadgar-cache",
        None,
        accessor="watched_files",
        files=(
            "VALKEY_TLS_CA_FILE",
            "VALKEY_TLS_CLIENT_CERT_FILE",
            "VALKEY_TLS_CLIENT_KEY_FILE",
        ),
    ),
}

ALSO_CALL = re.compile(r"\.\s*also\s*\(")

MANIFEST = Path("Cargo.toml")

# Any spelling of `impl Material for T`: generics, a path-qualified trait
# (`impl crate::rotate::Material for ServerTls`, which is how lifecycle itself
# writes it), a path-qualified or borrowed self type.
LOCAL_IMPL_MATERIAL = re.compile(
    r"\bimpl(?:\s*<[^>]*>)?\s+(?:[A-Za-z_][A-Za-z0-9_]*\s*::\s*)*Material\s+for\s+"
    r"(?:&\s*(?:'[A-Za-z_][A-Za-z0-9_]*\s+)?(?:mut\s+)?)?"
    r"(?:[A-Za-z_][A-Za-z0-9_]*\s*::\s*)*([A-Za-z_][A-Za-z0-9_]*)"
)

# LEDGER 1240, THIRD PASS. "A `test` atom anywhere not under `not(`" is the
# WRONG predicate -- a REVIEW FINDING. `cfg(any(not(x), test))` is PRODUCTION
# whenever `x` is unset (the disjunction is satisfied by `not(x)` alone, with
# `test` false), and the second pass's stack-of-booleans tokenizer excluded
# it as test code anyway: a newly-introduced false ACCEPTANCE, the exact
# class ledger 1240 exists to close, and ADR-0645-blocking on its own terms
# (a gate change may not accept an input the shipped gate correctly refused).
#
# THE RIGHT PREDICATE asks a different question: does this `cfg(...)` item
# compile ONLY when `test` is true -- i.e. is the predicate FALSE whenever
# `test` is false, for every possible value of every OTHER atom? That is a
# tree evaluation, not a flat nesting check:
#   * `test`                -> implies test (trivially)
#   * any other bare atom,
#     `key = "value"`       -> does NOT imply test (it can be true with test
#                              false -- nothing here knows its real value)
#   * `all(c1, c2, ...)`    -> implies test if ANY child does (that one
#                              conjunct alone forces `all(...)` false
#                              whenever `test` is false)
#   * `any(c1, c2, ...)`    -> implies test only if EVERY child does (one
#                              child that can be true without `test` makes
#                              the whole disjunction satisfiable without it)
#   * `not(...)`            -> NEVER implies test, regardless of what is
#                              inside -- conservative on purpose, the same
#                              direction `not(not(test))` already took: this
#                              gate would rather over-judge a genuinely
#                              test-only predicate as production (a loud
#                              false refusal) than ever again silently
#                              exclude one that is not (ADR-0645's whole
#                              point).
#
# `_cfg_predicate_tokens` turns the predicate into a flat token list and
# returns where it ends; `_tokens_imply_test` evaluates that list with an
# EXPLICIT stack rather than Python call recursion, so a `not(not(not(...)))`
# nested tens of thousands deep -- a real adversarial shape, not a
# hypothetical one -- cannot exhaust the interpreter's own call stack the way
# a straightforward recursive-descent function would.
#
# THE SAME TOKEN-LIST DESIGN ALSO CLOSES A SEPARATE FALSE ACCEPTANCE, A
# REVIEW FINDING: `cfg(not (test))`, `cfg(not\t(test))` and
# `cfg(not /*c*/ (test))` (the comment already blanked to spaces by
# `blank_noncode`) were all wrongly read as test code, because the second
# pass recomputed "was the identifier before this `(` the word `not`" by
# re-slicing raw text at the `(` itself -- and whitespace or a blanked
# comment in between had already cleared that slice to empty. Tokens are
# emitted independently of what separates them, so `ident("not")` followed
# by `"("` is the same token pair whether `not` and `(` sit side by side or
# a comment's worth of blanked spaces apart.
#
# LINEARITY, A THIRD REVIEW FINDING: the SECOND pass's `test_spans` called
# the tokenizer once per `CFG_OPEN` match with no bound on how far past that
# match it could scan, so a single line built from `"#[cfg(" * 8333` (every
# copy unclosed) made EVERY one of 8333 calls re-scan toward the end of the
# 50 KB line -- quadratic, timed at 28.3s against main's 1.6s for the
# equivalent non-pathological shape. `_cfg_predicate_tokens` now returns the
# offset where it stopped scanning, and the caller in `test_spans` skips any
# further `CFG_OPEN` match that starts before that offset -- each character
# of the line is then tokenized by at most one call, total work linear in
# line length regardless of how many unclosed `#[cfg(` substrings it holds.
# The stack-based evaluator was already immune to the SEPARATE quadratic the
# second pass's `any(depth_is_not)` had (checking the WHOLE stack once per
# `test` identifier, cost proportional to nesting depth): evaluation here
# visits each parsed node once and combines only its OWN children, so total
# work is linear in token count no matter how deep the nesting runs.
CFG_OPEN = re.compile(r"#\[cfg\(")


def _cfg_predicate_tokens(text: str, start: int) -> tuple[list[tuple[str, str | None]], int]:
    """Tokenize the `cfg(...)` predicate beginning at `text[start]` -- the
    first character after `cfg`'s own opening `(`, which `CFG_OPEN` already
    matched -- into `(kind, value)` pairs, `kind` one of `"ident"`, `"("`,
    `")"`, `","`. Returns `(tokens, end)`, `end` the index just past the
    predicate's own matching `)` (or `len(text)` if it never closes).

    Every other character -- whitespace, `=`, a blanked-out comment, a
    quoted string's content and its own quotes -- contributes no token at
    all, which is what lets an identifier and the `(` that follows it stay
    adjacent in the TOKEN stream even when a comment or whitespace sits
    between them in the SOURCE text.

    Stops the instant the predicate's own closing paren is reached (an
    UNMATCHED `)` at stack depth zero), so a malformed or very long tail
    past the real `cfg(...)` never lengthens the scan -- the property
    `test_spans` relies on to skip a `CFG_OPEN` match already covered by a
    previous call.
    """
    tokens: list[tuple[str, str | None]] = []
    i, n = start, len(text)
    depth = 0
    ident_start = None
    while i < n:
        c = text[i]
        if ident_start is None and c in "\"'":
            quote = c
            i += 1
            while i < n and text[i] != quote:
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c.isalnum() or c == "_":
            if ident_start is None:
                ident_start = i
            i += 1
            continue
        if ident_start is not None:
            tokens.append(("ident", text[ident_start:i]))
            ident_start = None
        if c == "(":
            tokens.append(("(", None))
            depth += 1
        elif c == ")":
            if depth == 0:
                return tokens, i + 1
            tokens.append((")", None))
            depth -= 1
        elif c == ",":
            tokens.append((",", None))
        i += 1
    if ident_start is not None:
        tokens.append(("ident", text[ident_start:n]))
    return tokens, n


def _tokens_imply_test(tokens: list[tuple[str, str | None]]) -> bool:
    """Whether the predicate `tokens` describes is false whenever `test` is
    false -- see the module comment above `CFG_OPEN` for the rule per node.

    AN EXPLICIT STACK, NOT PYTHON CALL RECURSION: each entry is
    `[name, children]` for one open `all(`/`any(`/`not(`/unknown call;
    closing a `)` pops it, folds `children` into that call's own boolean by
    the rule for `name`, and pushes the result onto the PARENT frame (or
    settles `result` if the stack is now empty). A `not(not(not(...)))`
    tens of thousands deep grows this list, never the interpreter's call
    stack, so it cannot raise `RecursionError` the way a recursive-descent
    function evaluating the same tree would.

    A malformed token stream (an unknown call, a bare `)`  with nothing
    open, a predicate that never closes) answers `False` -- production,
    the conservative direction -- rather than raising.
    """
    stack: list[list] = []
    result = False
    i, n = 0, len(tokens)
    while i < n:
        kind, value = tokens[i]
        if kind == "ident":
            name = value
            i += 1
            if i < n and tokens[i][0] == "(":
                stack.append([name, []])
                i += 1
            else:
                leaf = name == "test"
                if stack:
                    stack[-1][1].append(leaf)
                else:
                    result = leaf
        elif kind == ")":
            if stack:
                name, children = stack.pop()
                if name == "not":
                    value_ = False
                elif name == "all":
                    value_ = any(children) if children else False
                elif name == "any":
                    value_ = bool(children) and all(children)
                else:
                    value_ = False  # an unknown call: conservative, not test
                if stack:
                    stack[-1][1].append(value_)
                else:
                    result = value_
            i += 1
        else:
            i += 1  # "(" already consumed above when following an ident; "," is a separator
    return result

# MATCHED AT A POSITION, NEVER AGAINST A SLICE. `re.match(p, text[i:])` copies
# the tail of the file on every character it inspects, which is quadratic and
# turns a 60 KB `main.rs` into a hang rather than a slow run -- measured on
# `yadgarhq/gateway`, where the first draft of this file did not finish.
RAW_STRING = re.compile(r'r(#*)"')
CHAR_LITERAL = re.compile(r"'(?:\\.|[^\\'])'")


def blank_noncode(text: str) -> str:
    """Replace string, char and comment CONTENT with spaces, keeping every newline.

    Line numbers and every brace that is really a brace survive. Handles `//`,
    `/* */` (nested, as Rust nests them), `"..."` with escapes, `r"..."`,
    `r#"..."#` at any hash count, and `'a'` without mistaking the lifetime `'a`
    for an unterminated char literal.
    """
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j == -1 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            depth, j = 1, i + 2
            out.append("  ")
            while j < n and depth:
                if text.startswith("/*", j):
                    depth += 1
                    out.append("  ")
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    out.append("  ")
                    j += 2
                else:
                    out.append("\n" if text[j] == "\n" else " ")
                    j += 1
            i = j
        elif c == "r" and (m := RAW_STRING.match(text, i)):
            close = '"' + m.group(1)
            j = text.find(close, m.end())
            j = n if j == -1 else j + len(close)
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        elif c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        elif c == "'":
            # `'a'` and `'\n'` are literals; `'a` alone is a lifetime and the
            # next quote may be a hundred lines away.
            m = CHAR_LITERAL.match(text, i)
            if m:
                out.append(" " * (m.end() - i))
                i = m.end()
            else:
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _line_implies_test(line: str) -> bool:
    """Whether `line` carries a `#[cfg(...)]` item whose predicate implies
    `test` -- see the module comment above `CFG_OPEN` and `_tokens_imply_test`.

    LINEAR IN LINE LENGTH, A REVIEW FINDING: an earlier revision called the
    tokenizer once per `CFG_OPEN` match with no bound on how far past that
    match it could scan, so a line built from many UNCLOSED `#[cfg(`
    substrings made every match re-scan toward the end of the line --
    quadratic. `pos` tracks how far the most recent call actually scanned
    (`_cfg_predicate_tokens` returns it); a later match that starts before
    `pos` is already covered and is skipped without a second call, so every
    character of the line is tokenized by at most one call regardless of how
    many `#[cfg(` substrings it holds.
    """
    pos = 0
    for m in CFG_OPEN.finditer(line):
        if m.start() < pos:
            continue
        tokens, end = _cfg_predicate_tokens(line, m.end())
        pos = end
        if _tokens_imply_test(tokens):
            return True
    return False


def test_spans(code: str) -> list[tuple[int, int]]:
    """Line ranges (1-based, inclusive) of every `#[cfg(...)]` item whose
    predicate IMPLIES `test` -- see the module comment above `CFG_OPEN`.
    `#[cfg(test)]`, `#[cfg(all(test, ...))]` and `#[cfg(all(not(foo), test))]`
    all qualify (the conjunction can only be true when `test` is); `#[cfg(
    not(test))]`, `#[cfg(any(test, foo))]` and `#[cfg(any(not(x), test))]`
    never do, because each can be true in a PRODUCTION build (LEDGER 1240).

    The attribute's item is found by taking the first `{` after it and following
    the depth back to zero, over BLANKED code so a format string cannot move it.
    An item with no brace -- `#[cfg(test)] use ...;` -- ends at its semicolon.
    """
    spans = []
    lines = code.splitlines()
    starts = [i for i, line in enumerate(lines) if _line_implies_test(line)]
    for start in starts:
        depth, j, opened = 0, start, False
        while j < len(lines):
            for ch in lines[j]:
                if ch == "{":
                    depth += 1
                    opened = True
                elif ch == "}":
                    depth -= 1
            if opened and depth <= 0:
                break
            if not opened and ";" in lines[j] and j > start:
                break
            j += 1
        spans.append((start + 1, min(j, len(lines) - 1) + 1))
    return spans


def in_span(line: int, spans: list[tuple[int, int]]) -> bool:
    return any(lo <= line <= hi for lo, hi in spans)


def source_files() -> tuple[list[Path], list[str]]:
    """Every non-test `.rs` file under a source root, plus the roots searched."""
    roots = [d for d in (Path("src"), *sorted(Path(".").glob("crates/*/src"))) if d.is_dir()]
    files = []
    for root in roots:
        for path in sorted(root.rglob("*.rs")):
            parts = set(path.parts)
            if "tests" in parts or path.name == "tests.rs":
                continue
            files.append(path)
    return files, [str(r) for r in roots]


def classify(code: str, spans: list[tuple[int, int]]) -> tuple[list[int], list[tuple[int, str]]]:
    """Read-site line numbers, and every token the tables above do not cover."""
    reads, unknown = [], []
    modules, files = use_aliases(code)
    fs_call = re.compile(
        r"\b(" + "|".join(sorted({*FS_MODULES, *modules})) + r")::(" + IDENT + ")"
    )
    file_call = re.compile(
        r"\b(?:" + "|".join(sorted({"File", *files})) + r")::(" + IDENT + ")"
    )
    for lineno, line in enumerate(code.splitlines(), start=1):
        if in_span(lineno, spans):
            continue
        for match in fs_call.finditer(line):
            name = match.group(2)
            if name in READ_FS:
                reads.append(lineno)
            elif name in WRITE_FS or name in META_FS or name in TYPE_FS:
                continue
            else:
                unknown.append((lineno, f"{match.group(1)}::{name}"))
        for match in file_call.finditer(line):
            if match.group(1) in READ_FILE:
                reads.append(lineno)
        if OPEN_OPTIONS.search(line):
            reads.append(lineno)
        if imported := FS_IMPORT.search(line):
            names = {n.split()[0] for n in imported.group(1).strip("{}").split(",") if n.strip()}
            for name in sorted(names & READ_FS):
                unknown.append(
                    (lineno, f"use ...fs::{name} (import the module, not the function)")
                )
    return sorted(set(reads)), unknown


def markers(raw: str, spans: list[tuple[int, int]]) -> list[tuple[int, str, str]]:
    """Every marker in the file, as (line, kind, payload). Read from RAW text.

    Markers live in comments, which the blanking pass erases -- so this side of
    the scan reads the original and the call side reads the blanked view.
    """
    found = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        if in_span(lineno, spans):
            continue
        if m := WATCHED.search(line):
            found.append((lineno, "watched", m.group(1)))
        elif m := UNWATCHED.search(line):
            found.append((lineno, "unwatched", m.group(1).strip()))
    return found


def watch_set_names() -> set[str]:
    """Every name a `WATCHED` marker may legitimately claim.

    The `impl Material for T` blocks in `rotate_files()`, plus the identifiers
    in the `watch_set` signature -- which is where `Path` and `Configuration`
    live, whose `Material` impls belong to `yadgar-lifecycle` rather than to
    the service. THIS IS SIDE B, and it is read out of different file(s) from
    the one the marker sits in.

    `#[cfg(test)]` SPANS ARE BLANKED HERE THE SAME WAY `classify()` ALREADY
    BLANKS THEM FOR SIDE A -- a REVIEW FINDING. A filename exclusion in
    `rotate_files()` catches a fake material in a file named for tests; it
    does not catch one inline, inside a real sibling's own `#[cfg(test)] mod
    tests { ... }` block. Blanking those spans before scanning for `impl
    Material`/`fn watch_set` closes that gap the same way it is already
    closed on the read side.
    """
    names: set[str] = set()
    for path in rotate_files():
        code = blank_noncode(path.read_text(encoding="utf-8"))
        spans = test_spans(code)
        text = "\n".join(
            "" if in_span(lineno, spans) else line
            for lineno, line in enumerate(code.splitlines(), start=1)
        )
        names |= set(IMPL_MATERIAL.findall(text))
        match = WATCH_SET_FN.search(text)
        if match:
            tail = text[match.start() :]
            end = tail.find("{")
            names |= set(
                re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", tail[: end if end > 0 else 0])
            )
    return names


def library_declarations() -> list[tuple[Path, int, str]]:
    """Every `ADR-0523-LIBRARY-WATCHED` marker in `rotate_files()`, outside
    `#[cfg(test)]` spans, as (file, line, path). Read from RAW text, like
    `markers()`, since a marker is a comment the blanking pass erases."""
    found = []
    for path in rotate_files():
        raw = path.read_text(encoding="utf-8")
        spans = test_spans(blank_noncode(raw))
        for lineno, line in enumerate(raw.splitlines(), start=1):
            if in_span(lineno, spans):
                continue
            if m := LIBRARY_WATCHED.search(line):
                found.append((path, lineno, m.group(1)))
    return found


def manifest_problem(crate: str, feature: str | None) -> str | None:
    """Why `Cargo.toml` does not compile `feature` of `crate` into the binary,
    or None. `tomllib` is imported here, not at module level: a repository
    that never declares a library material never needs it."""
    import tomllib

    if not MANIFEST.is_file():
        return f"there is no {MANIFEST} beside src/ to show that the crate is compiled in"
    try:
        manifest = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        return f"{MANIFEST} does not parse ({error})"
    dependency = manifest.get("dependencies", {}).get(crate)
    if dependency is None:
        return (
            f"{MANIFEST} [dependencies] does not depend on `{crate}`. Only the "
            "production dependency table counts: dev, build and target tables do "
            "not reach boot."
        )
    if not isinstance(dependency, dict):
        dependency = {}
    if dependency.get("package", crate) != crate:
        return (
            f"{MANIFEST} names `{crate}` as a rename of package "
            f"`{dependency['package']}`, so the declared path is not that crate."
        )
    if dependency.get("optional") is True:
        return (
            f"{MANIFEST} marks `{crate}` optional, so a build can leave it out and "
            "the reads it declares would then happen nowhere this gate can see."
        )
    if feature is not None and feature not in dependency.get("features", []):
        return f"{MANIFEST} does not enable feature `{feature}` of `{crate}`."
    return None


def production_code(path: Path) -> str:
    """`path` with strings and comments blanked and every `#[cfg(test)]` span's
    lines emptied -- line count kept, so an offset still maps to its line.
    One text, not a line at a time: an item header may wrap, and a per-line
    match misses `impl\\n    Material for T` (a REVIEW FINDING)."""
    code = blank_noncode(path.read_text(encoding="utf-8"))
    spans = test_spans(code)
    return "\n".join(
        "" if in_span(lineno, spans) else line
        for lineno, line in enumerate(code.splitlines(), start=1)
    )


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def local_material_impls(files: list[Path]) -> dict[str, tuple[Path, int]]:
    """Every name some non-test source file implements `Material` for, with
    where. `#[cfg(test)]` spans blanked, the same way Side A and Side B are."""
    found: dict[str, tuple[Path, int]] = {}
    for path in files:
        text = production_code(path)
        for m in LOCAL_IMPL_MATERIAL.finditer(text):
            found.setdefault(m.group(1), (path, line_of(text, m.start())))
    return found


def import_problem(declared: str, files: list[Path]) -> str | None:
    """Why the source does not show that `declared`'s last segment IS the
    library's type, or None. Positive evidence: a production `use` whose
    flattened path (`_use_paths`, so a brace group is expanded and a nested group
    is followed) is the declared path, or reaches into it (`use yadgar_cache::
    tls::check;`). `use yadgar_cache::{other::tls}` flattens to `yadgar_cache::
    other::tls` and is NOT evidence (yaadgaar 1544). A rename of the declared
    path (`use yadgar_cache::tls as t;`) is no evidence either: the fold calls
    the name. Refused outright: any production `as <Name>` alias, which could
    hand the name to a local type."""
    module, name = declared.rsplit("::", 1)
    key = tuple(declared.split("::"))
    alias_re = re.compile(r"\bas\s+" + re.escape(name) + r"\b")
    imported = False
    for path in files:
        text = production_code(path)
        if m := alias_re.search(text):
            return (
                f"{path}:{line_of(text, m.start())} aliases something `as {name}`, so "
                f"`{name}` in this tree need not be the library's type."
            )
        for statement in USE_STATEMENT.finditer(text):
            for used, alias in _use_paths(statement.group(1)):
                if used[: len(key)] != key:
                    continue
                if used == key and alias not in (None, name):
                    continue
                imported = True
    if not imported:
        return (
            f"no production source file imports `{name}` from `{module}` (`use "
            f"{module}::{name}` or `use {module}::{{.., {name}, ..}}`), so nothing "
            f"shows that the `{name}` the watch set names is the library's."
        )
    return None


# YAADGAAR 1544. Four PATHS keys share the accessor name `watched_files`, so a
# call of that name proves nothing about WHICH library's paths it folds. The fold
# is bound to the declared key (ADR-1804: recogniser chosen; a TIGHTENING,
# ADR-1898 -- it only ever refuses more):
#
#   * MODULE key (last segment lower-case, `yadgar_cache::tls`): the fold calls
#     `tls::watched_files`, alone or spelled from the crate
#     (`yadgar_cache::tls::watched_files`, `::yadgar_cache::tls::..`). A longer
#     qualifier (`other::tls::..`, `crate::tls::..`) names another module.
#   * TYPE key (`yadgar_store::pool::PoolConfig`): the fold calls
#     `PoolConfig::watched_files` (alone or qualified by the key's own module),
#     or `.watched_files()` on a receiver the watch-set files declare as
#     `PoolConfig` (a parameter or field `x: &PoolConfig`, or `let x =
#     PoolConfig::..`), or on a receiver declared as a LOCAL WRAPPER: a type `W`
#     with an `impl W` in production source that also calls
#     `PoolConfig::watched_files` (tag's `crate::cache::Config` delegates to
#     `ValkeyConfig::watched_files` in src/cache.rs). The wrapper is followed
#     one hop and no further.
#
# YAADGAAR 1545 closes four bypasses of that scan (ADR-1804: regex level, a
# TIGHTENING per ADR-1898 -- every rule below only refuses more):
#
#   * A wrapper `W` counts only when the delegating call is inside `fn
#     watched_files` of an `impl W` block, not anywhere in the same file.
#   * A BARE call (`tls::watched_files`, `PoolConfig::watched_files`) counts only
#     in a file that declares no local `mod`/`struct`/`enum`/`trait`/`type` of
#     that name and imports nothing else under it (`use other::tls;`). The call
#     spelled from the key's own path is never in doubt.
#   * A receiver is typed by its own function (parameters, `let`), or, behind a
#     `.`, by a `struct` field declaration. EVERY type found must be the key, the
#     key spelled with its own path, or a delegating wrapper.
#
# RESIDUAL, regex-level, pinned by tests: a same-function rebind with no type
# (`let pool = make();`), a glob import (`use crate::prelude::*;`) and two local
# types of one name in different modules are not told apart. Three forms are
# refused though sound, because accepting them cannot be shown safe here:
# `self.watched_files()` inside `impl PoolConfig`, `Arc<PoolConfig>`, and
# `pool::PoolConfig::watched_files` after `use yadgar_store::pool;`.
# The consumer's assembly test holds what this scan cannot.
_TYPE_PREFIX = r"(?:&\s*(?:'[A-Za-z_][A-Za-z0-9_]*\s+)?(?:mut\s+)?)?(?:Option\s*<\s*&?\s*)?"
_PATH = rf"((?:::\s*)?(?:{IDENT}\s*::\s*)*{IDENT})"


def _key_call(key: str, accessor: str, qualified: bool = False) -> re.Pattern[str]:
    """The call form that names `key`'s accessor directly (no receiver type).
    `qualified`: only the form spelled from the key's own path."""
    parts = key.split("::")
    name = parts[-1]
    qualifier = r"\s*::\s*".join(re.escape(p) for p in parts[:-1])
    if name[:1].islower():
        # Module key: the module is the last segment, the crate its first.
        qualifier = re.escape(parts[0])
    inner = rf"(?:::\s*)?{qualifier}\s*::\s*"
    if not qualified:
        inner = rf"(?:{inner})?"
    return re.compile(
        rf"(?<![A-Za-z0-9_:])(?:{inner}){re.escape(name)}\s*::\s*{re.escape(accessor)}\b"
    )


def _shadows(text: str, key: str) -> bool:
    """True when `text` gives the key's last segment another meaning: a local
    item of that name, or a `use` that binds the name to another path. A bare
    call in such a file need not be the library's."""
    name = key.rsplit("::", 1)[1]
    if re.search(rf"\b(?:mod|struct|enum|union|trait|type)\s+{re.escape(name)}\b", text):
        return True
    wanted = tuple(key.split("::"))
    for statement in USE_STATEMENT.finditer(text):
        for used, alias in _use_paths(statement.group(1)):
            if (alias or used[-1]) == name and used != wanted:
                return True
    return False


def _match_close(text: str, open_at: int) -> int:
    """Offset just past the `}` matching the `{` at `open_at`, or len(text)."""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def _body_open(text: str, start: int) -> int | None:
    """Offset of the `{` that opens the item whose header starts at `start`, or
    None if a `;` at bracket depth 0 ends it first."""
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth <= 0 and c == "{":
            return i
        elif depth <= 0 and c == ";":
            return None
    return None


def _items(text: str, header: re.Pattern[str]) -> list[tuple[int, int]]:
    """(start, end) of every item whose header matches: header through its `}`."""
    out = []
    for m in header.finditer(text):
        at = _body_open(text, m.end())
        if at is not None:
            out.append((m.start(), _match_close(text, at)))
    return out


def _receiver_types(code: str, receiver: str, fields_only: bool = False) -> set[str]:
    """Type paths `receiver` is declared with in `code`: `receiver: [&][mut]
    [Option<]path::Type` or (not `fields_only`) `let [mut] receiver =
    path::Type::..`. The path is kept, whitespace removed."""
    types = set()
    r = re.escape(receiver)
    for m in re.finditer(rf"(?<![A-Za-z0-9_]){r}\s*:\s*{_TYPE_PREFIX}{_PATH}(?![A-Za-z0-9_:])", code):
        types.add(re.sub(r"\s+", "", m.group(1)))
    if not fields_only:
        for m in re.finditer(rf"\blet\s+(?:mut\s+)?{r}\s*=\s*{_PATH}\s*::", code):
            types.add(re.sub(r"\s+", "", m.group(1)))
    return types


_FN_HEADER = re.compile(rf"\bfn\s+{IDENT}")
_STRUCT_HEADER = re.compile(rf"\bstruct\s+{IDENT}")


def _calls(file_text: str, declared: str, accessor: str, fragment: str | None = None) -> bool:
    """A call of `declared`'s accessor in `fragment` (default: the whole file):
    the bare form only when the FILE does not shadow the name."""
    pattern = _key_call(declared, accessor, qualified=_shadows(file_text, declared))
    return bool(pattern.search(file_text if fragment is None else fragment))


def _is_wrapper(name: str, declared: str, accessor: str, files: list[Path]) -> bool:
    """A local type `name` whose `impl` has an `fn <accessor>` delegating to the
    declared key's accessor."""
    impl = re.compile(rf"\bimpl(?:\s*<[^>]*>)?\s+{re.escape(name)}\b")
    accessor_fn = re.compile(rf"\bfn\s+{re.escape(accessor)}\b")
    for path in files:
        text = production_code(path)
        for start, end in _items(text, impl):
            block = text[start:end]
            for fs, fe in _items(block, accessor_fn):
                if _calls(text, declared, accessor, block[fs:fe]):
                    return True
    return False


def _receiver_folds(
    texts: list[str], declared: str, accessor: str, files: list[Path]
) -> bool:
    """Some `recv.<accessor>()` whose receiver's every declared type is the key
    or a delegating wrapper."""
    name = declared.rsplit("::", 1)[1]

    def fits(type_path: str) -> bool:
        t = type_path.lstrip(":")
        if t in (name, declared):
            return True
        return _is_wrapper(t.rsplit("::", 1)[-1], declared, accessor, files)

    call = re.compile(rf"({IDENT})\s*\.\s*{re.escape(accessor)}\b")
    for text in texts:
        fns = _items(text, _FN_HEADER)
        for m in call.finditer(text):
            if text[: m.start()].rstrip().endswith("."):
                fields = "\n".join(
                    t[s:e] for t in texts for s, e in _items(t, _STRUCT_HEADER)
                )
                types = _receiver_types(fields, m.group(1), fields_only=True)
            else:
                inside = [(s, e) for s, e in fns if s <= m.start() < e]
                if not inside:
                    continue
                start, end = max(inside)  # innermost: the latest-starting one
                types = _receiver_types(text[start:end], m.group(1))
            if types and all(fits(t) for t in types):
                return True
    return False


def fold_problems(declared: str, accessor: str, files: list[Path]) -> list[str]:
    """Why the watch-set files do not fold the DECLARED PATHS library's files in,
    or []. Production code only: strings and comments blanked, `#[cfg(test)]`
    spans emptied, the same view Side A and Side B already use."""
    texts = [production_code(path) for path in rotate_files()]
    code = "\n".join(texts)
    name = declared.rsplit("::", 1)[1]
    folded = any(_calls(text, declared, accessor) for text in texts)
    if not folded and not name[:1].islower():
        usable = [text for text in texts if not _shadows(text, declared)]
        folded = _receiver_folds(usable, declared, accessor, files)
    problems = []
    if not folded:
        shape = f"`{name}::{accessor}`" if not name[:1].islower() else f"`{name}::{accessor}(..)`"
        problems.append(
            f"no production code in {ROTATE_DESC} calls `{accessor}()` for `{name}` "
            f"(ADR-0523: {shape}, or `.{accessor}()` on a value typed `{name}` or on a "
            "local wrapper that delegates to it), so the library's paths never reach "
            "the watch set. Another library's `watched_files` does not count."
        )
    if not ALSO_CALL.search(code):
        problems.append(
            f"no production code in {ROTATE_DESC} adds a path with `.also(`, so the "
            f"paths `{accessor}()` returns are never folded into the watch set."
        )
    return problems


def library_problems(
    declarations: list[tuple[Path, int, str]], names: set[str], files: list[Path]
) -> list[str]:
    """Every reason a library declaration does not hold. See LIBRARY_WATCHED."""
    problems = []
    local = local_material_impls(files) if declarations else {}
    for path, lineno, declared in declarations:
        where = f"{path}:{lineno}: ADR-0523-LIBRARY-WATCHED `{declared}`"
        if declared not in LIBRARY_MATERIALS:
            problems.append(
                f"{where} is not a library material this gate knows. Known: "
                f"{', '.join(sorted(LIBRARY_MATERIALS))}. Add one to LIBRARY_MATERIALS in "
                "hooks/boot_reads_watched.py only after reading that crate's source: "
                "its `impl Material`, or the method that returns the paths it read."
            )
            continue
        library = LIBRARY_MATERIALS[declared]
        material = declared.rsplit("::", 1)[1]
        if library.accessor is not None:
            problems.extend(f"{where}: {why}" for why in fold_problems(declared, library.accessor, files))
        elif material not in names:
            problems.append(
                f"{where}: `{material}` is not in the watch_set signature or an "
                f"`impl Material` in {ROTATE_DESC}, so the watch set never folds the "
                "library's files in."
            )
        if material in local:
            impl_path, impl_line = local[material]
            problems.append(
                f"{where}: {impl_path}:{impl_line} implements `Material` for "
                f"`{material}` locally. Only a local type can carry a local impl, so "
                "the watch set holds that type, not the library's."
            )
        if why := import_problem(declared, files):
            problems.append(f"{where}: {why}")
        if why := manifest_problem(library.crate, library.feature):
            problems.append(f"{where}: {why}")
    return problems


def report(problems: list[str]) -> int:
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    print("", file=sys.stderr)
    print(
        "ADR-0523: every file a service reads at boot is watched, or is declared",
        file=sys.stderr,
    )
    print("  unwatched with the reason recorded at the read.", file=sys.stderr)
    print("", file=sys.stderr)
    print("  Mark the read with ONE of:", file=sys.stderr)
    print(
        f"    // ADR-0523-WATCHED: <Material>    -- named in {ROTATE_DESC}",
        file=sys.stderr,
    )
    print(
        "    // ADR-0523-UNWATCHED: <why not>   -- a sentence, not a token",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    files, roots = source_files()
    if not roots:
        print(
            "ADR-0523 gate: NO RUST SOURCE ROOT FOUND. Looked for src/ and\n"
            f"  crates/*/src beneath {Path.cwd()}, and none exist. This is a\n"
            "  failure and not a pass: a gate that searches nothing proves nothing.",
            file=sys.stderr,
        )
        return 1
    if not files:
        print(
            f"ADR-0523 gate: MATCHED 0 NON-TEST RUST FILES under {' '.join(roots)}.\n"
            "  The source roots exist but hold no file this gate would judge, so\n"
            "  this run checked nothing.",
            file=sys.stderr,
        )
        return 1
    sources = rotate_files()
    if not sources:
        # NOT NECESSARILY ABSENT. `src/rotate/` can EXIST and still leave
        # `rotate_files()` empty -- every `.rs` it holds excluded as test
        # code (a review finding; see `rotate_files()`'s own docstring). The
        # message says what is actually true of the tree: no accepted `.rs`
        # file, not that neither path exists.
        print(
            f"ADR-0523 gate: NO `.rs` FILE UNDER {ROTATE} OR {ROTATE_DIR}/. A\n"
            "  repository adopting this gate declares its watch set there, and a\n"
            "  WATCHED marker names a material out of it. With no watch set\n"
            "  there is nothing for a marker to name and this gate cannot judge\n"
            "  anything.",
            file=sys.stderr,
        )
        return 1

    names = watch_set_names()
    if not names:
        print(
            f"ADR-0523 gate: {ROTATE_DESC} DECLARES NO MATERIAL AND NO\n"
            "  watch_set. Side B of this comparison is empty, so every WATCHED\n"
            "  marker would be refused and every UNWATCHED one accepted -- a\n"
            "  verdict that says nothing about the watch set.",
            file=sys.stderr,
        )
        return 1

    problems: list[str] = []
    judged = 0

    for path in files:
        raw = path.read_text(encoding="utf-8")
        code = blank_noncode(raw)
        spans = test_spans(code)
        reads, unknown = classify(code, spans)
        for lineno, token in unknown:
            problems.append(
                f"{path}:{lineno}: UNCLASSIFIED FILESYSTEM ACCESS `{token}`. This gate "
                "refuses rather than ignoring it: a read this scan does not recognise "
                "would pass unjudged, and a gate that inspected everything except the "
                "thing that changed is worse than no gate. Either write the call as "
                "`fs::<known>` or add the name to the tables in "
                "hooks/boot_reads_watched.py."
            )
        available = markers(raw, spans)
        for read in reads:
            judged += 1
            candidates = [m for m in available if read - LOOKBACK <= m[0] <= read]
            if not candidates:
                problems.append(
                    f"{path}:{read}: reads a file with no ADR-0523 marker. Say which "
                    "material carries it into rotate::watch_set, or that it is not "
                    "carried and why."
                )
                continue
            marker = max(candidates, key=lambda m: m[0])
            available.remove(marker)
            _, kind, payload = marker
            if kind == "watched" and payload not in names:
                problems.append(
                    f"{path}:{read}: ADR-0523-WATCHED names `{payload}`, which "
                    f"{ROTATE_DESC} does not declare. A marker may only name a material "
                    "the watch set actually folds in."
                )
            if kind == "unwatched" and len(payload) < MIN_REASON:
                problems.append(
                    f"{path}:{read}: ADR-0523-UNWATCHED gives a {len(payload)}-character "
                    f"reason. A declared exclusion is read by whoever meets this line "
                    f"next; write at least {MIN_REASON} characters saying why."
                )

    # VALIDATED WHATEVER THE READ COUNT. A declaration that only mattered at
    # zero reads would sit unchecked in every repository that still has one.
    declarations = library_declarations()
    problems.extend(library_problems(declarations, names, files))

    print(
        f"ADR-0523 gate: {len(files)} non-test file(s) under {' '.join(roots)}, "
        f"{judged} filesystem read(s) judged against {len(names)} name(s) in {ROTATE_DESC}."
    )
    for path, lineno, declared in declarations:
        print(f"ADR-0523 gate: {path}:{lineno} declares library material `{declared}`.")

    # THE PROBLEMS COME BEFORE THE FLOOR, and the order is not cosmetic. An
    # unclassified access is the reason a run judges nothing, so reporting the
    # floor first prints "the classifier no longer recognises this code" and
    # swallows the line that says which call it did not recognise.
    if problems:
        print("", file=sys.stderr)
        print("ADR-0523 VIOLATION", file=sys.stderr)
        return report(problems)

    # THE FLOOR, AND ITS ONE WAY THROUGH. Zero reads in src/ is honest only when
    # boot reads in a library the watch set declares -- and every declaration
    # reaching this line has already been validated above.
    if judged == 0 and not declarations:
        print(
            f"ADR-0523 gate: JUDGED 0 READS across {len(files)} file(s) under "
            f"{' '.join(roots)}.\n"
            "  Every service in this estate reads at least a credential or a\n"
            "  listener key at boot, so a run that found none means the classifier\n"
            "  no longer recognises the shape this code is written in -- or that\n"
            "  every boot read now lives in a library. In that case say so at the\n"
            f"  watch set, in {ROTATE_DESC}:\n"
            "    // ADR-0523-LIBRARY-WATCHED: <crate::module::Material>\n"
            f"  Known: {', '.join(sorted(LIBRARY_MATERIALS))}.",
            file=sys.stderr,
        )
        return 1
    if judged == 0:
        listed = ", ".join(sorted({declared for _, _, declared in declarations}))
        print(
            "ADR-0523 gate: no read in src/; the zero-read floor is answered by "
            f"declared library material(s) {listed}. Reads inside other libraries "
            "are outside this scan."
        )
        return 0
    print("ADR-0523 gate: every read is watched or declared unwatched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
