"""LEDGER 726. The ADR-0523 gate: a boot read is watched, or declared unwatched.

WHAT IS ASSERTED IS THE REFUSAL, not only the pass. A gate fed conforming trees
alone proves it returns 0, which `true` also does — the rule
`test_no_compiled_in_defaults.py` records above its own subject, and the reason
this file spends most of its length on inputs the gate must reject.

THREE OF THESE CASES ARE REGRESSIONS OF DEFECTS THE FIRST DRAFT SHIPPED, each
found by running the gate against the six real repositories rather than by
reading it:

  * `yadgar-lifecycle` exports its OWN `rotate::File`, whose constructors are
    `File::read` and `File::certificate`, and every service's `src/rotate.rs`
    calls them. A `File::NAME` classifier that refused unknown names reddened all
    six repositories over a name collision with nothing wrong.
  * `re.match(pattern, text[i:])` copies the tail of the file on every character.
    Against `yadgarhq/gateway` the scan did not finish inside two minutes.
  * Braces inside format strings move a `#[cfg(test)]` module's end. Every one of
    these repositories logs with `tracing::info!("{}", x)`.

The gate is run as a SUBPROCESS against a temporary tree, because its subject is
the working directory it is invoked in — which is how pre-commit invokes it in a
consumer. The blanking pass is exercised directly, because its failures are
silent: it does not raise, it moves a line.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

GATE = Path(__file__).resolve().parents[2] / "hooks" / "boot_reads_watched.py"

_spec = importlib.util.spec_from_file_location("boot_reads_watched", GATE)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

# A watch set with two materials to name, written the way the real ones are.
ROTATE = """\
use crate::serve::ServerTls;

impl Material for ServerTls {
    fn files(&self) -> Vec<File<'_>> {
        vec![
            File::certificate(Presented::Serving, self.cert_file()),
            File::read(self.key_file()),
        ]
    }
}

pub fn watch_set(listener: Option<&ServerTls>, config: &Configuration) -> Inputs {
    Inputs::of(SERVICE, &[&listener, config])
}
"""

REASON = "ruling reserved, ledger 730 — see the module documentation"


def write(tree: Path, relative: str, body: str) -> None:
    path = tree / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


def run(tree: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE)], cwd=tree, capture_output=True, text=True
    )


def tree_with(tmp_path: Path, body: str, rotate: str = ROTATE) -> Path:
    write(tmp_path, "src/rotate.rs", rotate)
    write(tmp_path, "src/serve.rs", body)
    return tmp_path


# --------------------------------------------------------------------------
# The pass, and the two markers that produce it.
# --------------------------------------------------------------------------


def test_a_watched_read_naming_a_real_material_passes(tmp_path):
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_declared_exclusion_passes_and_is_the_iam_case(tmp_path):
    """`iam` reads two crypto keys at boot that the watch set does not carry.

    A gate with no exclusion is disabled the first time it fires on a file
    somebody deliberately does not watch, so this arm is load-bearing rather
    than a convenience.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn read_key(p: &str) {\n"
            f"    let _ = std::fs::read(p); // ADR-0523-UNWATCHED: {REASON}\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr


def test_a_marker_may_sit_on_the_reads_own_line(tmp_path):
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    let _ = std::fs::read(p); // ADR-0523-WATCHED: ServerTls\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr


# --------------------------------------------------------------------------
# The refusals. This is the half that makes the gate a gate.
# --------------------------------------------------------------------------


def test_an_unmarked_read_is_refused_and_named(tmp_path):
    """THE WHOLE POINT: adding a boot read and forgetting the watch set is RED.

    A detector whose forgetting-case is green is the defect, not the fix.
    """
    run_result = run(tree_with(tmp_path, "fn load(p: &Path) {\n    std::fs::read(p);\n}\n"))
    assert run_result.returncode == 1
    assert "src/serve.rs:2" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_a_watched_marker_naming_nothing_in_rotate_is_refused(tmp_path):
    """SIDE B LIVES IN src/rotate.rs, so a marker cannot satisfy itself.

    Without this the two sides of the comparison are both the read site's own
    file, which is the certifying-fixture class (ADR-0599).
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: Invented\n"
            "    std::fs::read(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1
    assert "`Invented`" in run_result.stderr


def test_a_token_reason_is_refused(tmp_path):
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-UNWATCHED: todo\n"
            "    std::fs::read(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1
    assert "character reason" in run_result.stderr


def test_one_marker_cannot_cover_two_reads(tmp_path):
    """A cert and its key are two reads, and each needs its own decision."""
    run_result = run(
        tree_with(
            tmp_path,
            "fn identity(c: &Path, k: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(c);\n"
            "    let _ = std::fs::read(k);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1
    assert "src/serve.rs:4" in run_result.stderr
    assert "src/serve.rs:3" not in run_result.stderr


def test_a_marker_further_than_the_lookback_does_not_reach(tmp_path):
    body = (
        "// ADR-0523-WATCHED: ServerTls\n"
        + "".join(f"// filler {i}\n" for i in range(gate.LOOKBACK + 2))
        + "fn load(p: &Path) { std::fs::read(p); }\n"
    )
    run_result = run(tree_with(tmp_path, body))
    assert run_result.returncode == 1
    assert "no ADR-0523 marker" in run_result.stderr


def test_an_unclassified_fs_call_refuses_the_run(tmp_path):
    """FAIL CLOSED ON A SHAPE IT CANNOT READ.

    A repository that starts reading through a call this scan does not know
    would otherwise pass having inspected everything except the thing that
    changed.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "    let _ = std::fs::slurp_everything(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1
    assert "UNCLASSIFIED FILESYSTEM ACCESS" in run_result.stderr
    assert "fs::slurp_everything" in run_result.stderr


def test_importing_the_read_function_is_refused(tmp_path):
    """`use std::fs::read;` would let `read(p)` do the work with no `fs::`.

    A bare `read(` is far too common a name to match on, so the import is what
    gets refused.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "use std::fs::{read, write};\n"
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = read(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1
    assert "import the module, not the function" in run_result.stderr


# --------------------------------------------------------------------------
# The three floors. A gate that searched nothing proves nothing.
# --------------------------------------------------------------------------


def test_no_source_root_is_a_failure_not_a_pass(tmp_path):
    assert run(tmp_path).returncode == 1
    assert "NO RUST SOURCE ROOT" in run(tmp_path).stderr


def test_a_source_root_holding_no_rust_file_is_a_failure(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "README.md").write_text("no rust here\n")
    run_result = run(tmp_path)
    assert run_result.returncode == 1
    assert "MATCHED 0 NON-TEST RUST FILES" in run_result.stderr


def test_a_repository_without_a_watch_set_file_is_refused(tmp_path):
    write(tmp_path, "src/serve.rs", "fn main() {}\n")
    run_result = run(tmp_path)
    assert run_result.returncode == 1
    assert "NO `.rs` FILE UNDER" in run_result.stderr


def test_a_rotate_directory_holding_only_test_named_files_is_not_reported_as_absent(
    tmp_path,
):
    """A REVIEW FINDING. `src/rotate/` EXISTS here -- it just holds nothing
    `rotate_files()` accepts, because its only file is excluded as test code.
    `NEITHER ... EXISTS` would be a false claim about the tree; the refusal
    must say there is no ACCEPTED `.rs` file there, not that the directory is
    absent.
    """
    tmp = tmp_path / "repo"
    write(tmp, "src/rotate/tests.rs", "fn f() {}\n")
    write(tmp, "src/serve.rs", "fn main() {}\n")
    run_result = run(tmp)
    assert run_result.returncode == 1
    assert "NEITHER" not in run_result.stderr
    assert "NO `.rs` FILE UNDER" in run_result.stderr


def tree_with_split_rotate(tmp_path: Path, body: str) -> Path:
    """LEDGER 813, LEDGER 719: `yadgar-lifecycle` split a 1536-line
    `src/rotate.rs` into `src/rotate/{mod,inputs,schedule,schedule_error}.rs`
    to clear this estate's 500-line file ceiling. A consumer's own
    `src/rotate.rs` crosses that ceiling the same way eventually, so this
    fixture puts the `impl Material` in one sibling and `fn watch_set` in
    another -- matching lifecycle's real split, where `Configuration`'s impl
    lives in `schedule.rs` rather than `mod.rs`.
    """
    write(
        tmp_path,
        "src/rotate/mod.rs",
        "mod schedule;\n\n"
        "use crate::serve::ServerTls;\n\n"
        "impl Material for ServerTls {\n"
        "    fn files(&self) -> Vec<File<'_>> {\n"
        "        vec![\n"
        "            File::certificate(Presented::Serving, self.cert_file()),\n"
        "            File::read(self.key_file()),\n"
        "        ]\n"
        "    }\n"
        "}\n",
    )
    write(
        tmp_path,
        "src/rotate/schedule.rs",
        "pub fn watch_set(listener: Option<&ServerTls>, config: &Configuration) -> Inputs {\n"
        "    Inputs::of(SERVICE, &[&listener, config])\n"
        "}\n",
    )
    write(tmp_path, "src/serve.rs", body)
    return tmp_path


def test_a_split_rotate_directory_is_accepted(tmp_path):
    """THE WHOLE POINT OF 813: the directory form must not hard-fail.

    Before the fix, `ROTATE.is_file()` is False for a directory and the gate
    refuses with "DOES NOT EXIST" even though the watch set is fully declared.
    """
    run_result = run(
        tree_with_split_rotate(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_split_rotate_directory_still_refuses_an_unmarked_read(tmp_path):
    """The directory form is accepted, not exempted -- it still judges reads."""
    run_result = run(
        tree_with_split_rotate(tmp_path, "fn load(p: &Path) {\n    std::fs::read(p);\n}\n")
    )
    assert run_result.returncode == 1
    assert "no ADR-0523 marker" in run_result.stderr


def test_a_flat_rotate_file_and_a_sibling_directory_are_both_read(tmp_path):
    """REAL RUST 2018, NOT AN ODD TREE, AND NOT `tree_with_split_rotate`'s OWN
    FIXTURE. That helper writes `src/rotate/mod.rs`, and a `src/rotate.rs`
    ALONGSIDE a `src/rotate/mod.rs` is two files claiming the same module --
    E0761, a compile error -- so this builds its own tree instead.

    `src/rotate.rs` declaring `mod schedule;` with no `src/rotate/mod.rs` at
    all is valid, idiomatic Rust -- `schedule` then lives at
    `src/rotate/schedule.rs`, a PARTIAL split that leaves the flat file in
    place holding only the `mod` declaration. A marker naming a material
    declared only in that sibling must be accepted, not refused as unknown:
    an earlier revision treated the flat file and the directory as mutually
    exclusive and picked the flat file alone, which refuses exactly this
    tree. THE FLAT FILE MUST NOT ALSO CONTAIN `fn watch_set` OR `impl
    Material` of its own -- if it did, the either-or revision would read
    Side B from the flat file alone and pass by accident, proving nothing
    about the sibling ever being read.
    """
    tmp = tmp_path / "repo"
    write(tmp, "src/rotate.rs", "mod schedule;\n")
    write(
        tmp,
        "src/rotate/schedule.rs",
        "use crate::serve::ServerTls;\n\n"
        "impl Material for ServerTls {\n"
        "    fn files(&self) -> Vec<File<'_>> {\n"
        "        vec![\n"
        "            File::certificate(Presented::Serving, self.cert_file()),\n"
        "            File::read(self.key_file()),\n"
        "        ]\n"
        "    }\n"
        "}\n\n"
        "pub fn watch_set(listener: Option<&ServerTls>, config: &Configuration) -> Inputs {\n"
        "    Inputs::of(SERVICE, &[&listener, config])\n"
        "}\n",
    )
    write(
        tmp,
        "src/serve.rs",
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n"
        "}\n",
    )
    run_result = run(tmp)
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_fake_material_in_src_rotate_tests_rs_does_not_validate_a_marker(tmp_path):
    """A REVIEW FINDING. `rotate_files()`'s `rglob("*.rs")` read `src/rotate/
    tests.rs` the same as any sibling, so a `FakeMaterial` planted there --
    test fixture code, never compiled into the service -- validated a WATCHED
    marker naming it. `source_files()` already excludes `tests.rs` by name
    from SIDE A; Side B must exclude it the same way, or a marker can be
    satisfied by a name that names nothing real.
    """
    tmp = tmp_path / "repo"
    write(
        tmp,
        "src/rotate/mod.rs",
        "mod tests;\n\n"
        "impl Material for ServerTls {\n"
        "    fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "}\n",
    )
    write(
        tmp,
        "src/rotate/tests.rs",
        "impl Material for FakeMaterial {\n"
        "    fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "}\n",
    )
    write(
        tmp,
        "src/serve.rs",
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: FakeMaterial\n"
        "    let _ = std::fs::read(p);\n"
        "}\n",
    )
    run_result = run(tmp)
    assert run_result.returncode == 1, run_result.stdout
    assert "`FakeMaterial`" in run_result.stderr
    assert "does not declare" in run_result.stderr


def test_a_fake_material_in_a_rotate_tests_directory_does_not_validate_a_marker(tmp_path):
    """THE OTHER SHAPE `source_files()` excludes: a `tests/` DIRECTORY
    component, not only a `tests.rs` FILE -- `src/rotate/tests/fixtures.rs`.
    """
    tmp = tmp_path / "repo"
    write(
        tmp,
        "src/rotate/mod.rs",
        "mod tests;\n\n"
        "impl Material for ServerTls {\n"
        "    fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "}\n",
    )
    write(
        tmp,
        "src/rotate/tests/fixtures.rs",
        "impl Material for FakeMaterial {\n"
        "    fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "}\n",
    )
    write(
        tmp,
        "src/serve.rs",
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: FakeMaterial\n"
        "    let _ = std::fs::read(p);\n"
        "}\n",
    )
    run_result = run(tmp)
    assert run_result.returncode == 1, run_result.stdout
    assert "`FakeMaterial`" in run_result.stderr
    assert "does not declare" in run_result.stderr


def test_a_cfg_test_impl_inside_a_real_rotate_sibling_does_not_validate_a_marker(tmp_path):
    """THE NARROWER GAP: not every fake material lives in a file named for
    tests -- an INLINE `#[cfg(test)] mod tests { impl Material for Fake ... }`
    inside an otherwise-real sibling is invisible to a filename check alone.
    `watch_set_names()` must blank `#[cfg(test)]` spans the same way `classify()`
    already does for Side A.
    """
    tmp = tmp_path / "repo"
    write(
        tmp,
        "src/rotate/mod.rs",
        "use crate::serve::ServerTls;\n\n"
        "impl Material for ServerTls {\n"
        "    fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "}\n\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "    impl Material for FakeMaterial {\n"
        "        fn files(&self) -> Vec<File<'_>> { vec![] }\n"
        "    }\n"
        "}\n",
    )
    write(
        tmp,
        "src/serve.rs",
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: FakeMaterial\n"
        "    let _ = std::fs::read(p);\n"
        "}\n",
    )
    run_result = run(tmp)
    assert run_result.returncode == 1, run_result.stdout
    assert "`FakeMaterial`" in run_result.stderr
    assert "does not declare" in run_result.stderr


def test_a_rotate_file_declaring_no_material_is_refused(tmp_path):
    """Side B empty means every WATCHED marker fails and every other read passes.

    That verdict says nothing about the watch set, so it is refused rather than
    reported.
    """
    run_result = run(
        tree_with(tmp_path, "fn main() {}\n", rotate="// nothing here yet\n")
    )
    assert run_result.returncode == 1
    assert "DECLARES NO MATERIAL" in run_result.stderr


def test_judging_zero_reads_is_a_failure(tmp_path):
    """Every service here reads a credential or a listener key at boot.

    A run that judged none means the classifier no longer recognises the shape
    this code is written in — the blindness mode a file count cannot see.
    """
    run_result = run(tree_with(tmp_path, "pub fn nothing() -> u8 { 7 }\n"))
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr


# --------------------------------------------------------------------------
# LEDGER 925 B-U5: every boot read lives in a library, declared in src/rotate.rs.
#
# `yadgar-lifecycle`'s `serve-tls` feature moves the listener's certificate, key
# and client-CA reads into the crate, beside the crate's own
# `impl Material for ServerTls`. A repository whose only boot reads were those
# then judges zero reads, and the floor above refuses it. The declaration below
# is the one way through that floor, and every arm of it is a refusal first.
# --------------------------------------------------------------------------

LIBRARY_MARKER = "// ADR-0523-LIBRARY-WATCHED: yadgar_lifecycle::serve_tls::ServerTls\n"

# A watch set whose listener material is the crate's, the shape task,
# task-db, project, project-db and iam-db take after B-U5.
ROTATE_LIBRARY = (
    "pub use yadgar_lifecycle::rotate::{Configuration, Inputs, Material};\n"
    "use crate::serve::ServerTls;\n"
    "\n"
    + LIBRARY_MARKER
    + "pub fn watch_set(listener: Option<&ServerTls>, config: &Configuration) -> Inputs {\n"
    "    Inputs::of(SERVICE, &[&listener, config])\n"
    "}\n"
)

CARGO_SERVE_TLS = """\
[package]
name = "task"

[dependencies]
yadgar-lifecycle = { git = "https://github.com/yadgarhq/lifecycle.git", tag = "v0.2.20", features = [
  "serve-tls",
] }
"""

NO_READS = "pub use yadgar_lifecycle::serve_tls::ServerTls;\npub fn nothing() -> u8 { 7 }\n"

MARKED_READ = (
    "pub use yadgar_lifecycle::serve_tls::ServerTls;\n"
    "fn read_key(p: &str) {\n"
    f"    let _ = std::fs::read(p); // ADR-0523-UNWATCHED: {REASON}\n"
    "}\n"
)


def library_tree(
    tmp_path: Path,
    body: str = NO_READS,
    rotate: str = ROTATE_LIBRARY,
    cargo: str | None = CARGO_SERVE_TLS,
) -> Path:
    tree_with(tmp_path, body, rotate=rotate)
    if cargo is not None:
        write(tmp_path, "Cargo.toml", cargo)
    return tmp_path


def test_zero_reads_with_a_library_declaration_passes(tmp_path):
    """THE B-U5 SHAPE: no `fs::` read left in src/, the listener's in the crate."""
    run_result = run(library_tree(tmp_path))
    assert run_result.returncode == 0, run_result.stderr
    assert "0 filesystem read(s) judged" in run_result.stdout
    assert "yadgar_lifecycle::serve_tls::ServerTls" in run_result.stdout
    assert "the zero-read floor is answered by declared library material(s)" in run_result.stdout
    assert "Reads inside other libraries are outside this scan." in run_result.stdout


def test_zero_reads_without_a_declaration_names_the_way_through(tmp_path):
    """The floor still refuses, and now says what an honest zero looks like."""
    rotate = ROTATE_LIBRARY.replace(LIBRARY_MARKER, "")
    run_result = run(library_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr
    assert "ADR-0523-LIBRARY-WATCHED" in run_result.stderr


def test_a_declaration_does_not_excuse_an_unmarked_read(tmp_path):
    """REGRESSION GUARD: the declaration speaks for the library, never for src/."""
    run_result = run(library_tree(tmp_path, body="fn load(p: &Path) {\n    std::fs::read(p);\n}\n"))
    assert run_result.returncode == 1
    assert "src/serve.rs:2" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_a_declaration_beside_a_declared_unwatched_read_passes(tmp_path):
    """The iam shape: library listener, plus crypto keys declared unwatched."""
    run_result = run(library_tree(tmp_path, body=MARKED_READ))
    assert run_result.returncode == 0, run_result.stderr


def test_a_declaration_without_the_crate_is_refused(tmp_path):
    """A MARKED read keeps the zero floor out of it, so only the check can fire."""
    cargo = '[package]\nname = "task"\n\n[dependencies]\ntokio = "1"\n'
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=cargo))
    assert run_result.returncode == 1
    assert "src/rotate.rs:4" in run_result.stderr
    assert "does not depend on `yadgar-lifecycle`" in run_result.stderr


def test_a_declaration_without_the_feature_is_refused(tmp_path):
    cargo = CARGO_SERVE_TLS.replace('"serve-tls",\n', "")
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=cargo))
    assert run_result.returncode == 1
    assert "feature `serve-tls`" in run_result.stderr


def test_a_dev_dependency_does_not_satisfy_a_declaration(tmp_path):
    """Boot is the production binary; a test-only dependency carries nothing."""
    cargo = CARGO_SERVE_TLS.replace("[dependencies]", "[dev-dependencies]")
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=cargo))
    assert run_result.returncode == 1
    assert "does not depend on `yadgar-lifecycle`" in run_result.stderr


def test_an_optional_dependency_does_not_satisfy_a_declaration(tmp_path):
    cargo = CARGO_SERVE_TLS.replace('tag = "v0.2.20",', 'tag = "v0.2.20", optional = true,')
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=cargo))
    assert run_result.returncode == 1
    assert "optional" in run_result.stderr


def test_a_renamed_package_does_not_satisfy_a_declaration(tmp_path):
    cargo = CARGO_SERVE_TLS.replace('tag = "v0.2.20",', 'tag = "v0.2.20", package = "evil",')
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=cargo))
    assert run_result.returncode == 1
    assert "package" in run_result.stderr


def test_a_missing_manifest_refuses_a_declaration(tmp_path):
    run_result = run(library_tree(tmp_path, body=MARKED_READ, cargo=None))
    assert run_result.returncode == 1
    assert "there is no Cargo.toml beside src/" in run_result.stderr
    assert "Traceback" not in run_result.stderr


def test_an_unknown_library_material_is_refused(tmp_path):
    """The table is measured, not inferred: a path nobody verified is refused."""
    rotate = ROTATE_LIBRARY.replace("serve_tls::ServerTls\n", "serve_tls::Invented\n", 1)
    run_result = run(library_tree(tmp_path, body=MARKED_READ, rotate=rotate))
    assert run_result.returncode == 1
    assert "`yadgar_lifecycle::serve_tls::Invented`" in run_result.stderr
    assert "not a library material this gate knows" in run_result.stderr


def test_a_declared_material_absent_from_the_watch_set_is_refused(tmp_path):
    """SIDE B AGAIN: a library material the watch set never folds in is a lie."""
    rotate = ROTATE_LIBRARY.replace("listener: Option<&ServerTls>, ", "")
    run_result = run(library_tree(tmp_path, body=MARKED_READ, rotate=rotate))
    assert run_result.returncode == 1
    assert "`ServerTls`" in run_result.stderr
    assert "watch_set" in run_result.stderr


def test_a_local_material_impl_contradicts_a_library_declaration(tmp_path):
    """Rust forbids implementing lifecycle's trait for lifecycle's type outside
    lifecycle, so a local `impl Material for ServerTls` means a LOCAL type --
    whose reads the crate's impl does not carry. Path-qualified spelling too."""
    for spelling in ("impl Material for ServerTls", "impl crate::rotate::Material for ServerTls"):
        rotate = ROTATE_LIBRARY + f"{spelling} {{\n    fn files(&self) {{}}\n}}\n"
        run_result = run(library_tree(tmp_path, body=MARKED_READ, rotate=rotate))
        assert run_result.returncode == 1, spelling
        assert "implements `Material` for `ServerTls` locally" in run_result.stderr


def test_a_declaration_inside_cfg_test_does_not_count(tmp_path):
    rotate = ROTATE_LIBRARY.replace(LIBRARY_MARKER, "") + (
        "#[cfg(test)]\nmod tests {\n    " + LIBRARY_MARKER + "}\n"
    )
    run_result = run(library_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr


def test_a_declaration_outside_the_watch_set_files_does_not_count(tmp_path):
    """It is a Side B statement, so it lives where Side B is read."""
    rotate = ROTATE_LIBRARY.replace(LIBRARY_MARKER, "")
    run_result = run(library_tree(tmp_path, body=LIBRARY_MARKER + NO_READS, rotate=rotate))
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr


def test_a_wrapped_local_material_impl_still_contradicts_a_declaration(tmp_path):
    """REVIEW FINDING: a line-at-a-time scan let both wrapped headers through."""
    for spelling in ("impl\n    Material for ServerTls", "impl Material\n    for ServerTls"):
        rotate = ROTATE_LIBRARY + f"{spelling} {{}}\n"
        run_result = run(library_tree(tmp_path, rotate=rotate))
        assert run_result.returncode == 1, spelling
        assert "src/rotate.rs:8 implements `Material` for `ServerTls` locally" in run_result.stderr


def test_a_material_impl_inside_cfg_test_does_not_contradict_a_declaration(tmp_path):
    """Test-only fixtures never reach the binary, so they shadow nothing."""
    rotate = ROTATE_LIBRARY + (
        "#[cfg(test)]\nmod tests {\n    impl Material for ServerTls {}\n}\n"
    )
    run_result = run(library_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 0, run_result.stderr


def test_a_foreign_path_ending_in_the_material_name_is_refused(tmp_path):
    """The table key is matched EXACTLY, never by its last segment."""
    rotate = ROTATE_LIBRARY.replace("yadgar_lifecycle::serve_tls::ServerTls", "evil::x::ServerTls")
    run_result = run(library_tree(tmp_path, body=MARKED_READ, rotate=rotate))
    assert run_result.returncode == 1
    assert "`evil::x::ServerTls` is not a library material this gate knows" in run_result.stderr


def test_a_declaration_without_a_library_import_is_refused(tmp_path):
    """POSITIVE EVIDENCE: something must import the name out of the library."""
    body = "pub fn nothing() -> u8 { 7 }\n"
    run_result = run(library_tree(tmp_path, body=body))
    assert run_result.returncode == 1
    assert "no production source file imports `ServerTls`" in run_result.stderr


def test_a_library_import_only_in_a_comment_or_test_is_not_evidence(tmp_path):
    for body in (
        "// use yadgar_lifecycle::serve_tls::ServerTls;\npub fn nothing() {}\n",
        "#[cfg(test)]\nmod tests {\n    use yadgar_lifecycle::serve_tls::ServerTls;\n}\n",
    ):
        run_result = run(library_tree(tmp_path, body=body))
        assert run_result.returncode == 1, body
        assert "no production source file imports `ServerTls`" in run_result.stderr


def test_a_braced_library_import_is_evidence(tmp_path):
    """The project-db shape: `pub use yadgar_lifecycle::serve_tls::{ClientAuth, ServerTls};`."""
    body = "pub use yadgar_lifecycle::serve_tls::{\n    ClientAuth,\n    ServerTls,\n};\n"
    run_result = run(library_tree(tmp_path, body=body))
    assert run_result.returncode == 0, run_result.stderr


def test_an_alias_borrowing_the_material_name_is_refused(tmp_path):
    """`use crate::tls::MyTls as ServerTls` hands the name to a local type."""
    body = NO_READS + "use crate::tls::MyTls as ServerTls;\n"
    run_result = run(library_tree(tmp_path, body=body))
    assert run_result.returncode == 1
    assert "src/serve.rs:3 aliases something `as ServerTls`" in run_result.stderr



# --------------------------------------------------------------------------
# yaadgaar 1122: `yadgar_cache::ValkeyConfig`, a PATHS library material.
#
# `yadgar-cache` (v0.0.5) reads the Valkey hop's CA, client certificate, client
# key and password file inside `ValkeyConfig::from_lookup`, and hands their
# paths back from `ValkeyConfig::watched_files()`. It has no `impl Material`
# and no cargo feature, so the ServerTls arms (a name in `watch_set`, a feature
# in Cargo.toml) cannot be its evidence. Its Side B evidence is the fold: the
# watch-set files call `watched_files()` and add each path with `.also(`. The
# shape below is tag's `src/rotate.rs` `with_cache` at tag#10.
# --------------------------------------------------------------------------

CACHE_MARKER = "// ADR-0523-LIBRARY-WATCHED: yadgar_cache::ValkeyConfig\n"

WITH_CACHE = (
    CACHE_MARKER
    + "pub fn with_cache(inputs: Inputs, cache: &crate::cache::Config) -> Inputs {\n"
    "    cache\n"
    "        .watched_files()\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path))\n"
    "}\n"
)

ROTATE_CACHE = ROTATE_LIBRARY + "\n" + WITH_CACHE

# tag's own dependency line: no features, because the crate has none.
CARGO_CACHE = CARGO_SERVE_TLS + (
    'yadgar-cache = { git = "https://github.com/yadgarhq/cache.git", tag = "v0.0.5" }\n'
)

# tag's `src/cache.rs` wrapper (yaadgaar 1544): `crate::cache::Config` holds the
# library's `ValkeyConfig` and its `watched_files` delegates to the library's.
# The fold calls the WRAPPER's method, so the gate follows one hop: a local type
# with an `impl` in a production file that also calls `ValkeyConfig::watched_files`.
CACHE_WRAPPER = (
    "pub struct Config { valkey: Option<ValkeyConfig> }\n"
    "impl Config {\n"
    "    pub fn watched_files(&self) -> Vec<&Path> {\n"
    "        self.valkey.as_ref().map(ValkeyConfig::watched_files).unwrap_or_default()\n"
    "    }\n"
    "}\n"
)

# tag's `src/cache.rs` import: braced, from the crate root, across lines.
CACHE_IMPORT = (
    "use yadgar_cache::{\n"
    "    Bound, Cache, CacheSettings, ConfigError, Epoch, Key, KeyBuilder, Kind, Lookup, Namespace,\n"
    "    ValkeyConfig,\n"
    "};\n"
) + CACHE_WRAPPER


def cache_tree(
    tmp_path: Path,
    rotate: str = ROTATE_CACHE,
    cargo: str | None = CARGO_CACHE,
    cache: str = CACHE_IMPORT,
    body: str = NO_READS,
) -> Path:
    library_tree(tmp_path, body=body, rotate=rotate, cargo=cargo)
    write(tmp_path, "src/cache.rs", cache)
    return tmp_path


def test_the_cache_material_is_measured_into_the_table():
    """The four file-naming variables `ValkeyConfig::from_lookup` reads at
    v0.0.5, and the accessor that returns their paths. Read from the crate."""
    entry = gate.LIBRARY_MATERIALS["yadgar_cache::ValkeyConfig"]
    assert entry.crate == "yadgar-cache"
    assert entry.feature is None
    assert entry.accessor == "watched_files"
    assert set(entry.files) == {
        "VALKEY_TLS_CA_FILE",
        "VALKEY_TLS_CLIENT_CERT_FILE",
        "VALKEY_TLS_CLIENT_KEY_FILE",
        "YADGAR_VALKEY_PASSWORD_FILE",
    }


def test_the_tag_shape_with_a_cache_declaration_passes(tmp_path):
    run_result = run(cache_tree(tmp_path))
    assert run_result.returncode == 0, run_result.stderr
    assert "declares library material `yadgar_cache::ValkeyConfig`" in run_result.stdout
    assert "yadgar_lifecycle::serve_tls::ServerTls" in run_result.stdout


def test_the_cache_declaration_alone_answers_the_zero_read_floor(tmp_path):
    rotate = ROTATE_CACHE.replace(LIBRARY_MARKER, "")
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 0, run_result.stderr
    assert "declared library material(s) yadgar_cache::ValkeyConfig" in run_result.stdout


def test_a_cache_declaration_with_no_fold_in_the_watch_set_is_refused(tmp_path):
    """SIDE B: the watch-set files never call `watched_files()`."""
    rotate = ROTATE_LIBRARY + "\n" + CACHE_MARKER
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "`yadgar_cache::ValkeyConfig`" in run_result.stderr
    assert "watched_files()" in run_result.stderr


def test_a_cache_declaration_whose_paths_are_never_added_is_refused(tmp_path):
    """Calling the accessor is not folding it: no `.also(` adds a path."""
    rotate = ROTATE_CACHE.replace("inputs.also(path)", "inputs")
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert ".also(" in run_result.stderr


def test_a_cache_fold_inside_cfg_test_is_not_evidence(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + CACHE_MARKER + (
        "pub fn with_cache(inputs: Inputs) -> Inputs { inputs }\n"
        "#[cfg(test)]\nmod tests {\n"
        "    fn fold(i: Inputs, c: &Config) -> Inputs {\n"
        "        c.watched_files().into_iter().fold(i, |i, p| i.also(p))\n"
        "    }\n"
        "}\n"
    )
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "watched_files()" in run_result.stderr


def test_a_cache_fold_only_in_a_comment_is_not_evidence(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + CACHE_MARKER + (
        "/// cache.watched_files().into_iter().fold(i, |i, p| i.also(p))\n"
        "pub fn with_cache(inputs: Inputs) -> Inputs { inputs }\n"
    )
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "watched_files()" in run_result.stderr


def test_a_cache_declaration_without_the_crate_is_refused(tmp_path):
    run_result = run(cache_tree(tmp_path, cargo=CARGO_SERVE_TLS))
    assert run_result.returncode == 1
    assert "does not depend on `yadgar-cache`" in run_result.stderr


def test_a_cache_dev_dependency_is_refused(tmp_path):
    cargo = CARGO_SERVE_TLS + (
        '\n[dev-dependencies]\nyadgar-cache = { git = "x", tag = "v0.0.5" }\n'
    )
    run_result = run(cache_tree(tmp_path, cargo=cargo))
    assert run_result.returncode == 1
    assert "does not depend on `yadgar-cache`" in run_result.stderr


def test_an_optional_cache_dependency_is_refused(tmp_path):
    cargo = CARGO_CACHE.replace('tag = "v0.0.5" }', 'tag = "v0.0.5", optional = true }')
    run_result = run(cache_tree(tmp_path, cargo=cargo))
    assert run_result.returncode == 1
    assert "marks `yadgar-cache` optional" in run_result.stderr


def test_a_renamed_cache_package_is_refused(tmp_path):
    cargo = CARGO_CACHE.replace('tag = "v0.0.5" }', 'tag = "v0.0.5", package = "evil" }')
    run_result = run(cache_tree(tmp_path, cargo=cargo))
    assert run_result.returncode == 1
    assert "rename of package `evil`" in run_result.stderr


def test_a_cache_declaration_without_an_import_is_refused(tmp_path):
    run_result = run(cache_tree(tmp_path, cache="pub fn nothing() {}\n"))
    assert run_result.returncode == 1
    assert "no production source file imports `ValkeyConfig` from `yadgar_cache`" in (
        run_result.stderr
    )


def test_a_plain_cache_import_is_evidence(tmp_path):
    run_result = run(cache_tree(tmp_path, cache="use yadgar_cache::ValkeyConfig;\n" + CACHE_WRAPPER))
    assert run_result.returncode == 0, run_result.stderr


def test_an_alias_borrowing_the_cache_name_is_refused(tmp_path):
    cache = CACHE_IMPORT + "use crate::local::Mine as ValkeyConfig;\n"
    run_result = run(cache_tree(tmp_path, cache=cache))
    assert run_result.returncode == 1
    assert "aliases something `as ValkeyConfig`" in run_result.stderr


def test_a_cache_declaration_outside_the_watch_set_files_does_not_count(tmp_path):
    rotate = ROTATE_CACHE.replace(LIBRARY_MARKER, "").replace(CACHE_MARKER, "")
    run_result = run(cache_tree(tmp_path, rotate=rotate, body=CACHE_MARKER + NO_READS))
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr


def test_a_cache_declaration_does_not_excuse_an_unmarked_read(tmp_path):
    body = "fn load(p: &Path) {\n    std::fs::read(p);\n}\n"
    run_result = run(cache_tree(tmp_path, body=body))
    assert run_result.returncode == 1
    assert "src/serve.rs:2" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_a_cache_submodule_path_is_not_the_table_key(tmp_path):
    """The key is matched EXACTLY: the re-export path, not the defining module."""
    rotate = ROTATE_CACHE.replace(
        "yadgar_cache::ValkeyConfig", "yadgar_cache::config::ValkeyConfig"
    )
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "`yadgar_cache::config::ValkeyConfig` is not a library material" in (
        run_result.stderr
    )

# --------------------------------------------------------------------------
# yaadgaar 274 step 4: `yadgar_store::credentials::CredentialSource` and
# `yadgar_store::pool::PoolConfig`, PATHS library materials (store v0.9.7).
#
# `CredentialSource::resolve` reads the SecretFile path and nothing else; the
# pool's only boot read is sqlx loading `ssl_ca`. `watched_files()` on each
# returns exactly those. The crate root re-exports neither type, so the keys
# are the module paths the -db repositories import. The shape below is
# iam-db's `src/rotate.rs` `watch_set`.
# --------------------------------------------------------------------------

STORE_MARKERS = (
    "// ADR-0523-LIBRARY-WATCHED: yadgar_store::credentials::CredentialSource\n"
    "// ADR-0523-LIBRARY-WATCHED: yadgar_store::pool::PoolConfig\n"
)

WATCH_SET_STORE = (
    STORE_MARKERS
    + "pub fn watch_set(credential: &CredentialSource, pool: &PoolConfig) -> Inputs {\n"
    "    let inputs = Inputs::of(tls);\n"
    "    let inputs = credential\n"
    "        .watched_files()\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path));\n"
    "    pool.watched_files()\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path))\n"
    "}\n"
)

ROTATE_STORE = ROTATE_LIBRARY + "\n" + WATCH_SET_STORE

CARGO_STORE = CARGO_SERVE_TLS + (
    'yadgar-store = { git = "https://github.com/yadgarhq/store.git", tag = "v0.9.7" }\n'
)

STORE_IMPORT = (
    "use yadgar_store::credentials::CredentialSource;\n"
    "use yadgar_store::pool::PoolConfig;\n"
)


def store_tree(
    tmp_path: Path,
    rotate: str = ROTATE_STORE,
    cargo: str | None = CARGO_STORE,
    store: str = STORE_IMPORT,
) -> Path:
    library_tree(tmp_path, rotate=rotate, cargo=cargo)
    write(tmp_path, "src/rotate.rs", rotate + store)
    return tmp_path


def test_the_store_materials_are_measured_into_the_table():
    """What `CredentialSource::resolve` and the pool's `ssl_ca` read at v0.9.7."""
    credential = gate.LIBRARY_MATERIALS["yadgar_store::credentials::CredentialSource"]
    pool = gate.LIBRARY_MATERIALS["yadgar_store::pool::PoolConfig"]
    for entry in (credential, pool):
        assert entry.crate == "yadgar-store"
        assert entry.feature is None
        assert entry.accessor == "watched_files"
    assert credential.files == ("DB_PASSWORD_FILE",)
    assert pool.files == ("DB_SSL_CA_FILE",)


def test_a_db_fixture_declaring_the_store_markers_passes(tmp_path):
    run_result = run(store_tree(tmp_path))
    assert run_result.returncode == 0, run_result.stderr
    assert "yadgar_store::credentials::CredentialSource" in run_result.stdout
    assert "yadgar_store::pool::PoolConfig" in run_result.stdout


def test_a_store_marker_with_no_fold_in_the_watch_set_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS
    run_result = run(store_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "watched_files()" in run_result.stderr


def test_a_store_marker_without_the_crate_is_refused(tmp_path):
    run_result = run(store_tree(tmp_path, cargo=CARGO_SERVE_TLS))
    assert run_result.returncode == 1
    assert "does not depend on `yadgar-store`" in run_result.stderr


def test_a_store_marker_without_its_import_is_refused(tmp_path):
    run_result = run(store_tree(tmp_path, store="pub fn nothing() {}\n"))
    assert run_result.returncode == 1
    assert "imports `CredentialSource` from `yadgar_store::credentials`" in (
        run_result.stderr
    )


def test_a_store_crate_root_path_is_not_the_table_key(tmp_path):
    """The crate root re-exports neither type, so the root path is unknown."""
    rotate = ROTATE_STORE.replace(
        "yadgar_store::pool::PoolConfig", "yadgar_store::PoolConfig"
    )
    run_result = run(store_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "`yadgar_store::PoolConfig` is not a library material" in run_result.stderr


# --------------------------------------------------------------------------
# yaadgaar 274: `yadgar_cache::tls`, a PATHS library read set keyed by MODULE.
#
# `tls::check` and `tls::certificates` read the CA and, when a client pair is
# given, the client certificate and key, from paths the CALLER passes (gateway
# parses its own `VALKEY_TLS_*`). `tls::watched_files(ca, pair)` returns
# exactly those paths. The accessor is a free function of the module, not a
# method of a type, so the key is the module path and the import evidence is
# `use yadgar_cache::tls;`; the fold calls `tls::watched_files(..)`.
# --------------------------------------------------------------------------

CACHE_TLS_MARKER = "// ADR-0523-LIBRARY-WATCHED: yadgar_cache::tls\n"

WITH_CACHE_TLS = (
    CACHE_TLS_MARKER
    + "pub fn with_valkey_tls(inputs: Inputs, ca: &Path, pair: Option<(&Path, &Path)>) -> Inputs {\n"
    "    tls::watched_files(ca, pair)\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path))\n"
    "}\n"
)

ROTATE_CACHE_TLS = ROTATE_LIBRARY + "\n" + WITH_CACHE_TLS

CACHE_TLS_IMPORT = "use yadgar_cache::tls;\n"


def cache_tls_tree(
    tmp_path: Path,
    rotate: str = ROTATE_CACHE_TLS,
    cargo: str | None = CARGO_CACHE,
    limit: str = CACHE_TLS_IMPORT,
) -> Path:
    library_tree(tmp_path, rotate=rotate, cargo=cargo)
    write(tmp_path, "src/limit.rs", limit)
    return tmp_path


def test_the_cache_tls_read_set_is_measured_into_the_table():
    """What `tls::check` / `tls::certificates` read, and the accessor."""
    entry = gate.LIBRARY_MATERIALS["yadgar_cache::tls"]
    assert entry.crate == "yadgar-cache"
    assert entry.feature is None
    assert entry.accessor == "watched_files"
    assert entry.files == (
        "VALKEY_TLS_CA_FILE",
        "VALKEY_TLS_CLIENT_CERT_FILE",
        "VALKEY_TLS_CLIENT_KEY_FILE",
    )


def test_a_fixture_declaring_the_cache_tls_marker_passes(tmp_path):
    run_result = run(cache_tls_tree(tmp_path))
    assert run_result.returncode == 0, run_result.stderr
    assert "yadgar_cache::tls" in run_result.stdout


def test_a_cache_tls_marker_with_no_fold_in_the_watch_set_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + CACHE_TLS_MARKER
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "watched_files()" in run_result.stderr


def test_a_cache_tls_marker_calling_the_module_by_full_path_only_is_refused(tmp_path):
    """gateway's shape before the marker: `yadgar_cache::tls::check(..)` with no
    `use`. Nothing then shows that the `tls` the fold calls is the library's."""
    run_result = run(cache_tls_tree(tmp_path, limit="pub fn nothing() {}\n"))
    assert run_result.returncode == 1
    assert "imports `tls` from `yadgar_cache`" in run_result.stderr


def test_a_cache_tls_marker_with_a_tls_alias_is_refused(tmp_path):
    limit = CACHE_TLS_IMPORT + "use crate::local::mine as tls;\n"
    run_result = run(cache_tls_tree(tmp_path, limit=limit))
    assert run_result.returncode == 1
    assert "aliases something `as tls`" in run_result.stderr


def test_a_cache_tls_marker_without_the_crate_is_refused(tmp_path):
    run_result = run(cache_tls_tree(tmp_path, cargo=CARGO_SERVE_TLS))
    assert run_result.returncode == 1
    assert "does not depend on `yadgar-cache`" in run_result.stderr


def test_the_cache_tls_function_path_is_not_the_table_key(tmp_path):
    """The key is the module; `yadgar_cache::tls::watched_files` is unknown."""
    rotate = ROTATE_CACHE_TLS.replace(
        "yadgar_cache::tls\n", "yadgar_cache::tls::watched_files\n"
    )
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "`yadgar_cache::tls::watched_files` is not a library material" in (
        run_result.stderr
    )


# --------------------------------------------------------------------------
# Test code is not the subject, and the estate's own `File` is not std's.
# --------------------------------------------------------------------------


def test_reads_inside_a_cfg_test_module_are_not_judged(tmp_path):
    body = (
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n"
        "}\n"
        "\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "    #[test]\n"
        "    fn fixture() {\n"
        "        let _ = std::fs::read(\"fixture.pem\");\n"
        "        std::fs::write(\"out\", b\"x\").unwrap();\n"
        "    }\n"
        "}\n"
    )
    run_result = run(tree_with(tmp_path, body))
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_braced_format_string_does_not_move_the_test_module_end(tmp_path):
    """THE TRAP, and it is in every one of these repositories.

    Counting braces over raw text lets `tracing::info!("{}", x)` inside the test
    module drive the depth negative early. The module then "ends" before the
    fixture read, which is reported as a violation in test code — and, run the
    other way, hides a real read below a test module.
    """
    body = (
        "#[cfg(test)]\n"
        "mod tests {\n"
        "    #[test]\n"
        "    fn logs() {\n"
        '        tracing::info!("{} {} }}}}", 1, 2);\n'
        '        let _ = std::fs::read("fixture.pem");\n'
        "    }\n"
        "}\n"
        "\n"
        "pub fn after(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n"
        "}\n"
    )
    run_result = run(tree_with(tmp_path, body))
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_tests_rs_file_is_not_scanned(tmp_path):
    write(tmp_path, "src/rotate.rs", ROTATE)
    write(
        tmp_path,
        "src/serve.rs",
        "fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n"
        "}\n",
    )
    write(tmp_path, "src/crypto/tests.rs", 'fn f() { std::fs::read("k"); }\n')
    run_result = run(tmp_path)
    assert run_result.returncode == 0, run_result.stderr


def test_the_estates_own_File_type_is_not_a_filesystem_read(tmp_path):
    """`yadgar_lifecycle::rotate::File::read(path)` builds a watch-set entry.

    It opens nothing. Refusing unknown `File::NAME` reddened all six real
    repositories on this collision, which is why the `File::` table ignores what
    it does not know while the `fs::` table refuses.
    """
    rotate = ROTATE + (
        "\nimpl Material for UpstreamTls {\n"
        "    fn files(&self) -> Vec<File<'_>> {\n"
        "        vec![File::read(self.ca_file())]\n"
        "    }\n"
        "}\n"
    )
    body = (
        "pub fn entry(p: &Path) -> File<'_> { File::read(p) }\n"
        "pub fn load(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n"
        "}\n"
    )
    run_result = run(tree_with(tmp_path, body, rotate))
    # A REAL READ SITS BESIDE THE COLLISION ON PURPOSE. Asserting only that the
    # run judged nothing would also pass if the classifier had stopped seeing
    # `fs::read` altogether -- the blindness the second floor exists to catch,
    # admitted by a test named for something else.
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout
    assert "UNCLASSIFIED" not in run_result.stderr


def test_an_unmarked_read_inside_cfg_not_test_is_refused_not_swallowed(tmp_path):
    r"""LEDGER 1240. `#[cfg(not(test))]` is PRODUCTION code -- it compiles into
    the binary in every build EXCEPT a test build. The old `test_spans()`
    regex `#\[cfg\((?:[^)]*\b)?test\b` matches the literal substring `test`
    inside `not(test)` too, because `[^)]*` happily consumes `not(` (it has no
    `)`), so a `#[cfg(not(test))] fn` was blanked out of Side A the same way a
    real `#[cfg(test)]` module is. An unmarked boot read inside it was never
    judged -- a detector whose forgetting-case is green is the defect.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            "#[cfg(not(test))]\n"
            "fn load_prod(q: &Path) {\n"
            "    let _ = std::fs::read(q);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1, run_result.stdout
    assert "src/serve.rs:8" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_a_real_test_module_beside_cfg_not_test_is_still_excluded(tmp_path):
    """The fix must not overcorrect: a GENUINE `#[cfg(test)]` module is still
    test code and is still not judged, even sitting right next to a
    `#[cfg(not(test))]` one.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "#[cfg(not(test))]\n"
            "fn load_prod(q: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(q);\n"
            "}\n"
            "\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    #[test]\n"
            "    fn fixture() {\n"
            '        let _ = std::fs::read("fixture.pem");\n'
            "    }\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_a_material_impl_inside_cfg_not_test_is_not_hidden_from_side_b(tmp_path):
    """LEDGER 1240, THE OTHER DIRECTION: the same false match inside
    `watch_set_names()` blanks a REAL `impl Material` sitting under
    `#[cfg(not(test))]` in `src/rotate.rs`, which falsely refuses a correct
    WATCHED marker naming it -- Side B false refusal on legitimate code.

    `UpstreamTls` names a material found ONLY inside the blanked impl block,
    never in the `watch_set` signature itself -- `ServerTls` would pass even
    under the bug, because `watch_set`'s own parameter list already mentions
    it, which would make this a false green for a reason unrelated to the fix.
    """
    rotate = (
        "#[cfg(not(test))]\n"
        "impl Material for UpstreamTls {\n"
        "    fn files(&self) -> Vec<File<'_>> {\n"
        "        vec![File::read(self.key_file())]\n"
        "    }\n"
        "}\n"
        "\n"
        "pub fn watch_set(config: &Configuration) -> Inputs {\n"
        "    Inputs::of(SERVICE, &[config])\n"
        "}\n"
    )
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: UpstreamTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n",
            rotate=rotate,
        )
    )
    assert run_result.returncode == 0, run_result.stderr


def test_test_not_first_inside_all_is_still_test_code(tmp_path):
    """LEDGER 1240, SECOND PASS. `cfg(all(feature = "x", test))` puts `test`
    SECOND rather than first, which the first pass's regex
    (`(?:all\\(\\s*)?test\\b`, requiring `test` immediately after `all(`) did
    not match -- a false NEGATIVE the other direction: this read should have
    been excluded as test code and was not, which also means Side B
    (`watch_set_names()`) would wrongly blank a real `impl Material` behind
    the identical predicate.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            '#[cfg(all(feature = "x", test))]\n'
            "mod fixture_only {\n"
            "    fn load_fixture(q: &Path) {\n"
            "        let _ = std::fs::read(q);\n"
            "    }\n"
            "}\n",
        )
    )
    assert run_result.returncode == 0, run_result.stderr
    assert "1 filesystem read(s) judged" in run_result.stdout


def test_cfg_any_containing_test_is_production_code(tmp_path):
    """LEDGER 1240, THIRD PASS -- INVERTED FROM AN EARLIER REVISION OF THIS
    TEST, which asserted the opposite and was wrong. `cfg(any(test, foo))`
    compiles whenever `test` OR `foo` holds -- so it compiles into a
    PRODUCTION build whenever `foo` is set, regardless of `test`. Treating it
    as test code (excluding it from Side A, as the second pass's
    not-nested-under-`not(` rule did) is a false acceptance: an unmarked read
    behind it would never be judged. `any(...)` implies `test` only when
    EVERY alternative does, and `foo` does not.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            "#[cfg(any(test, foo))]\n"
            "mod fixture_only {\n"
            "    fn load_fixture(q: &Path) {\n"
            "        let _ = std::fs::read(q);\n"
            "    }\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1, run_result.stdout
    assert "src/serve.rs:9" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_test_inside_all_not_is_still_production_code(tmp_path):
    """`cfg(all(not(test), x))` negates `test` -- the whole predicate is TRUE
    only when NOT testing (and `x` holds), so this stays production code and
    an unmarked read inside it must still be refused, not swallowed.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            '#[cfg(all(not(test), x))]\n'
            "fn load_prod(q: &Path) {\n"
            "    let _ = std::fs::read(q);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1, run_result.stdout
    assert "src/serve.rs:8" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_cfg_any_with_a_negated_child_and_test_is_still_production_code(tmp_path):
    """B1, THE BLOCKER FROM ADVERSARIAL RE-REVIEW. `cfg(any(not(x), test))`
    compiles whenever `not(x)` holds -- i.e. whenever `x` is UNSET -- entirely
    independent of `test`. ADR-0645: the shipped gate on `origin/main`
    correctly refuses an unmarked read behind this predicate; a candidate
    that accepts it is a newly-introduced false acceptance, blocking under
    ADR-0645 regardless of any other improvement in the same change. The
    earlier `not`-nesting-only rule excluded this as test code because its
    literal `test` atom sits outside every `not(` frame; the implies-test
    rule does not, because `any(...)` only implies `test` when EVERY
    alternative does, and `not(x)` never does.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            "#[cfg(any(not(x), test))]\n"
            "fn load_prod(q: &Path) {\n"
            "    let _ = std::fs::read(q);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1, run_result.stdout
    assert "src/serve.rs:8" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_all_conjuncts_that_force_test_are_accepted_as_test_only(tmp_path):
    """ADR-0839 (amends ADR-0645): `all(not(foo), test)` and
    `all(any(a, b), test)` each carry `test` as a DIRECT conjunct of an
    `all(...)`, so the whole predicate can only be true when `test` is --
    under every possible assignment of `foo`/`a`/`b`. The shipped gate on
    `origin/main` refused both (a false refusal: neither can ever compile
    outside a test build), and ADR-0839 rules that correcting a PROVEN false
    refusal is not the newly-accepted-input ADR-0645 forbids. Both read as
    test code here and their reads are excluded from Side A.
    """
    for predicate in ('#[cfg(all(not(foo), test))]', "#[cfg(all(any(a, b), test))]"):
        run_result = run(
            tree_with(
                tmp_path,
                "fn load(p: &Path) {\n"
                "    // ADR-0523-WATCHED: ServerTls\n"
                "    let _ = std::fs::read(p);\n"
                "}\n"
                "\n"
                f"{predicate}\n"
                "mod fixture_only {\n"
                "    fn load_fixture(q: &Path) {\n"
                "        let _ = std::fs::read(q);\n"
                "    }\n"
                "}\n",
            )
        )
        assert run_result.returncode == 0, (predicate, run_result.stderr)
        assert "1 filesystem read(s) judged" in run_result.stdout, predicate


def test_not_followed_by_a_comment_then_the_paren_is_still_not(tmp_path):
    """B2, A REVIEW FINDING. `cfg(not /*c*/ (test))` -- `blank_noncode`
    already turns the comment into spaces by the time this gate sees it, so
    the predicate reads as `not          (test)`. An earlier revision
    recomputed "was the identifier right before this `(` the word `not`" by
    re-slicing raw text at the `(` itself, and the blanked comment had
    already cleared that slice to empty -- so this predicate was wrongly read
    as test code (false acceptance). Tokens are emitted independently of
    what separates them, so `ident("not")` followed by `"("` is the same
    token pair whether they are adjacent in the source or a comment apart.
    """
    run_result = run(
        tree_with(
            tmp_path,
            "fn load(p: &Path) {\n"
            "    // ADR-0523-WATCHED: ServerTls\n"
            "    let _ = std::fs::read(p);\n"
            "}\n"
            "\n"
            "#[cfg(not /*c*/ (test))]\n"
            "fn load_prod(q: &Path) {\n"
            "    let _ = std::fs::read(q);\n"
            "}\n",
        )
    )
    assert run_result.returncode == 1, run_result.stdout
    assert "src/serve.rs:8" in run_result.stderr
    assert "no ADR-0523 marker" in run_result.stderr


def test_File_open_is_still_a_read(tmp_path):
    run_result = run(
        tree_with(tmp_path, "fn f(p: &Path) { let _ = std::fs::File::open(p); }\n")
    )
    assert run_result.returncode == 1
    assert "no ADR-0523 marker" in run_result.stderr


# --------------------------------------------------------------------------
# yaadgaar 263 (ledger 1383): a read reached through an alias or through
# `fs_err` is still a read. Each shape is fed UNMARKED beside a pristine
# companion with the marker, so the refusal is the only difference.
# --------------------------------------------------------------------------


def _unmarked(tmp_path, body):
    return run(tree_with(tmp_path, body))


def _marked_read_passes(tmp_path, body):
    """The same body with a marker on the read line: judged, and passes."""
    result = run(tree_with(tmp_path, body))
    assert result.returncode == 0, result.stderr
    assert "1 filesystem read(s) judged" in result.stdout


def test_a_module_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "use std::fs as sfs;\nfn f(p: &Path) { let _ = sfs::read_to_string(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_module_alias_read_with_a_marker_passes(tmp_path):
    _marked_read_passes(
        tmp_path,
        "use std::fs as sfs;\nfn f(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = sfs::read_to_string(p);\n}\n",
    )


def test_a_leading_colons_module_alias_read_is_a_read(tmp_path):
    """YAADGAAR 243 (#161 review follow-up iii): `use ::std::fs as X` is the
    2018-edition absolute path; the leading `::` must not hide the alias."""
    result = _unmarked(
        tmp_path, "use ::std::fs as sfs;\nfn f(p: &Path) { let _ = sfs::read_to_string(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_leading_colons_file_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "use ::std::fs::File as F;\nfn f(p: &Path) { let _ = F::open(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_leading_colons_function_import_is_refused(tmp_path):
    result = run(
        tree_with(tmp_path, "use ::std::fs::read;\nfn f(p: &Path) { let _ = read(p); }\n")
    )
    assert result.returncode == 1
    assert "import the module, not the function" in result.stderr


def test_a_file_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "use std::fs::File as F;\nfn f(p: &Path) { let _ = F::open(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_file_alias_read_with_a_marker_passes(tmp_path):
    _marked_read_passes(
        tmp_path,
        "use std::fs::File as F;\nfn f(p: &Path) {\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = F::open(p);\n}\n",
    )


def test_a_braced_self_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "use std::fs::{self as f};\nfn g(p: &Path) { let _ = f::read(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_nested_group_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path,
        "use std::{io, fs::{self as f, File as G}};\n"
        "fn g(p: &Path) { let _ = f::read(p); let _ = G::open(p); }\n",
    )
    assert result.returncode == 1
    assert "serve.rs:2" in result.stderr


def test_a_multiline_use_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path,
        "use std::{\n    fs as sfs,\n    io,\n};\n"
        "fn g(p: &Path) { let _ = sfs::read(p); }\n",
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_a_tokio_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path,
        "use tokio::fs as tfs;\nasync fn g(p: &Path) { let _ = tfs::read(p).await; }\n",
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_fs_err_reads_are_reads(tmp_path):
    result = _unmarked(
        tmp_path, "fn g(p: &Path) { let _ = fs_err::read_to_string(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_fs_err_file_open_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "fn g(p: &Path) { let _ = fs_err::File::open(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_an_fs_err_file_alias_read_is_a_read(tmp_path):
    result = _unmarked(
        tmp_path, "use fs_err::File as F;\nfn g(p: &Path) { let _ = F::open(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_fs_err_aliased_as_fs_is_still_a_read(tmp_path):
    """Pins the case the plain `fs::` pattern already caught by accident."""
    result = _unmarked(
        tmp_path, "use fs_err as fs;\nfn g(p: &Path) { let _ = fs::read(p); }\n"
    )
    assert result.returncode == 1
    assert "no ADR-0523 marker" in result.stderr


def test_an_fs_err_function_import_is_refused(tmp_path):
    result = _unmarked(
        tmp_path, "use fs_err::read_to_string;\nfn g(p: &Path) { let _ = read_to_string(p); }\n"
    )
    assert result.returncode == 1
    assert "import the module, not the function" in result.stderr


def test_an_aliased_function_import_in_a_group_is_refused(tmp_path):
    result = _unmarked(
        tmp_path, "use std::fs::{read as r, write};\nfn g(p: &Path) { let _ = r(p); }\n"
    )
    assert result.returncode == 1
    assert "import the module, not the function" in result.stderr


def test_an_unknown_name_through_an_alias_is_unclassified(tmp_path):
    result = _unmarked(
        tmp_path, "use std::fs as sfs;\nfn g(p: &Path) { let _ = sfs::slurp(p); }\n"
    )
    assert result.returncode == 1
    assert "sfs::slurp" in result.stderr


def test_fully_qualified_read_is_still_a_read(tmp_path):
    """Companion: already caught by `fs::`; pinned so alias handling keeps it."""
    result = _unmarked(tmp_path, "fn g(p: &Path) { let _ = std::fs::read(p); }\n")
    assert result.returncode == 1


def test_an_alias_that_is_not_the_filesystem_is_not_a_read(tmp_path):
    """Companion: `use a::b as sfs` must not make `sfs::read` a filesystem read."""
    body = (
        "use crate::store as sfs;\nuse crate::net::Socket as F;\n"
        "fn g(p: &Path) {\n"
        "    let _ = sfs::read(p);\n    let _ = F::open(p);\n"
        "    // ADR-0523-WATCHED: ServerTls\n"
        "    let _ = std::fs::read(p);\n}\n"
    )
    result = _unmarked(tmp_path, body)
    assert result.returncode == 0, result.stderr
    assert "1 filesystem read(s) judged" in result.stdout


def test_a_file_alias_of_a_foreign_file_type_is_not_a_read(tmp_path):
    """Companion: only `fs::File` / `fs_err::File` make an alias a filesystem File."""
    body = (
        "use yadgar_lifecycle::rotate::File as F;\n"
        "fn g(p: &Path) -> File { F::open(p) }\n"
        "// ADR-0523-WATCHED: ServerTls\n"
        "fn h(p: &Path) { let _ = std::fs::read(p); }\n"
    )
    result = _unmarked(tmp_path, body)
    assert result.returncode == 0, result.stderr
    assert "1 filesystem read(s) judged" in result.stdout


def test_a_fs_alias_in_a_comment_or_test_module_is_not_an_alias(tmp_path):
    body = (
        "// use std::fs as sfs;\n"
        "fn g(p: &Path) { let _ = sfs::read(p); }\n"
        "// ADR-0523-WATCHED: ServerTls\n"
        "fn h(p: &Path) { let _ = std::fs::read(p); }\n"
    )
    result = _unmarked(tmp_path, body)
    assert result.returncode == 0, result.stderr
    assert "1 filesystem read(s) judged" in result.stdout


# --------------------------------------------------------------------------
# The blanking pass, exercised directly: its failures move a line rather than
# raising, so a behavioural test alone would not localise them.
# --------------------------------------------------------------------------


def test_blanking_preserves_every_line_number():
    source = 'fn f() {\n    let s = "a\\nb";\n    /* one\n       two */\n    let c = \'x\';\n}\n'
    assert gate.blank_noncode(source).count("\n") == source.count("\n")


def test_blanking_removes_braces_inside_strings():
    assert "{" not in gate.blank_noncode('let s = "{}{{}}";')


def test_blanking_keeps_braces_that_are_braces():
    assert gate.blank_noncode("fn f() { g(); }").count("{") == 1


def test_a_lifetime_is_not_an_unterminated_char_literal():
    """`&'a str` opens a quote that never closes; a naive scan eats the file."""
    source = "fn f<'a>(s: &'a str) -> &'a str { s }\nfn g(p: &Path) { std::fs::read(p); }\n"
    assert "fs::read" in gate.blank_noncode(source)


def test_a_raw_string_holding_a_quote_is_blanked_whole():
    assert '"' not in gate.blank_noncode('let s = r#"a " b"#;')


def test_a_nested_block_comment_closes_at_the_outer_pair():
    """Rust nests `/* */`, unlike C. Stopping at the first `*/` blanks code."""
    source = "/* a /* b */ c */\nfn f(p: &Path) { std::fs::read(p); }\n"
    assert "fs::read" in gate.blank_noncode(source)


def test_a_read_written_inside_a_comment_is_not_a_read(tmp_path):
    run_result = run(
        tree_with(tmp_path, "// once called std::fs::read(p) here\npub fn f() -> u8 { 1 }\n")
    )
    assert run_result.returncode == 1
    assert "JUDGED 0 READS" in run_result.stderr


# --------------------------------------------------------------------------
# yaadgaar 1544: the fold is bound to the DECLARED key, and nested `use` groups
# are not import evidence for the wrong path.
#
# Four keys share the accessor name `watched_files`, so "some `.watched_files()`
# call exists" (the gate before this change) let a tree declare one key and fold
# only another library's accessor. The rule (ADR-1804, a TIGHTENING per
# ADR-1898):
#   * MODULE key (`yadgar_cache::tls`): the fold calls `tls::watched_files`,
#     bare or spelled from the crate (`yadgar_cache::tls::watched_files`). A
#     deeper path (`other::tls::watched_files`, `crate::tls::..`) is refused.
#   * TYPE key (`..::PoolConfig`): the fold calls `PoolConfig::watched_files`, or
#     `.watched_files()` on a binding the watch-set files type as `PoolConfig`
#     (a parameter, field or `let`), or on a binding typed as a LOCAL WRAPPER:
#     a type with an `impl` in production source that also calls
#     `PoolConfig::watched_files` (tag's `crate::cache::Config`).
# --------------------------------------------------------------------------

FOLD_POOL = (
    "pub fn with_pool(inputs: Inputs, pool: &PoolConfig) -> Inputs {\n"
    "    pool.watched_files()\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path))\n"
    "}\n"
)

FOLD_CREDENTIAL = (
    "pub fn with_credential(inputs: Inputs, credential: &CredentialSource) -> Inputs {\n"
    "    credential.watched_files()\n"
    "        .into_iter()\n"
    "        .fold(inputs, |inputs, path| inputs.also(path))\n"
    "}\n"
)


def test_a_tls_declaration_folding_only_another_keys_accessor_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + CACHE_TLS_MARKER + FOLD_POOL
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "yadgar_cache::tls" in run_result.stderr
    assert "tls::watched_files" in run_result.stderr


def test_a_tls_declaration_folding_a_deeper_tls_module_is_refused(tmp_path):
    for call in ("other::tls::watched_files(ca, pair)", "crate::tls::watched_files(ca, pair)"):
        rotate = (
            ROTATE_LIBRARY + "\n" + CACHE_TLS_MARKER
            + f"pub fn f(i: Inputs) -> Inputs {{ {call}.into_iter().fold(i, |i, p| i.also(p)) }}\n"
        )
        run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
        assert run_result.returncode == 1, call
        assert "tls::watched_files" in run_result.stderr


def test_a_tls_declaration_folding_through_the_crate_path_passes(tmp_path):
    for call in ("yadgar_cache::tls::watched_files(ca, pair)", "::yadgar_cache::tls::watched_files(ca, pair)"):
        rotate = (
            ROTATE_LIBRARY + "\n" + CACHE_TLS_MARKER
            + f"pub fn f(i: Inputs) -> Inputs {{ {call}.into_iter().fold(i, |i, p| i.also(p)) }}\n"
        )
        run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
        assert run_result.returncode == 0, (call, run_result.stderr)


def test_a_tls_declaration_imported_under_another_name_is_refused(tmp_path):
    run_result = run(cache_tls_tree(tmp_path, limit="use yadgar_cache::tls as t;\n"))
    assert run_result.returncode == 1
    assert "imports `tls` from `yadgar_cache`" in run_result.stderr


def test_a_nested_group_import_of_the_wrong_module_is_not_tls_evidence(tmp_path):
    run_result = run(cache_tls_tree(tmp_path, limit="use yadgar_cache::{other::tls};\n"))
    assert run_result.returncode == 1
    assert "imports `tls` from `yadgar_cache`" in run_result.stderr


def test_a_braced_tls_import_still_is_evidence(tmp_path):
    for limit in ("use yadgar_cache::{tls, Other};\n", "use yadgar_cache::{Other, tls::{self}};\n"):
        run_result = run(cache_tls_tree(tmp_path, limit=limit))
        assert run_result.returncode == 0, (limit, run_result.stderr)


def test_a_nested_group_import_of_the_wrong_module_is_not_store_evidence(tmp_path):
    run_result = run(
        store_tree(
            tmp_path,
            store="use yadgar_store::credentials::CredentialSource;\n"
            "use yadgar_store::{other::pool::PoolConfig};\n",
        )
    )
    assert run_result.returncode == 1
    assert "imports `PoolConfig` from `yadgar_store::pool`" in run_result.stderr


def test_a_nested_group_import_of_the_wrong_module_is_not_cache_evidence(tmp_path):
    run_result = run(cache_tree(tmp_path, cache="use yadgar_cache::{other::ValkeyConfig};\n" + CACHE_WRAPPER))
    assert run_result.returncode == 1
    assert "imports `ValkeyConfig` from `yadgar_cache`" in run_result.stderr


def test_a_pool_declaration_folding_only_the_credential_accessor_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS.splitlines(True)[1] + FOLD_CREDENTIAL
    run_result = run(store_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "PoolConfig" in run_result.stderr
    assert "watched_files" in run_result.stderr


def test_a_credential_declaration_folding_only_the_pool_accessor_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS.splitlines(True)[0] + FOLD_POOL
    run_result = run(store_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "CredentialSource" in run_result.stderr


def test_a_cache_declaration_folding_only_the_pool_accessor_is_refused(tmp_path):
    rotate = ROTATE_LIBRARY + "\n" + CACHE_MARKER + FOLD_POOL
    run_result = run(cache_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "ValkeyConfig" in run_result.stderr


def test_a_cache_wrapper_that_does_not_delegate_is_refused(tmp_path):
    wrapper = CACHE_WRAPPER.replace("ValkeyConfig::watched_files", "Vec::new")
    run_result = run(cache_tree(tmp_path, cache=CACHE_IMPORT.replace(CACHE_WRAPPER, wrapper)))
    assert run_result.returncode == 1
    assert "ValkeyConfig" in run_result.stderr


def test_a_type_path_call_is_a_fold_for_its_key(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs, pools: Vec<&PoolConfig>) -> Inputs {\n"
        "    pools.into_iter().flat_map(PoolConfig::watched_files)\n"
        "        .fold(inputs, |inputs, path| inputs.also(path))\n"
        "}\n"
    )
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS.splitlines(True)[1] + fold
    run_result = run(store_tree(tmp_path, rotate=rotate, store="use yadgar_store::pool::PoolConfig;\n"))
    assert run_result.returncode == 0, run_result.stderr


def test_a_let_bound_value_of_the_declared_type_is_a_fold_receiver(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs) -> Inputs {\n"
        "    let pool = PoolConfig::from_env();\n"
        "    pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
    )
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS.splitlines(True)[1] + fold
    run_result = run(store_tree(tmp_path, rotate=rotate, store="use yadgar_store::pool::PoolConfig;\n"))
    assert run_result.returncode == 0, run_result.stderr


def test_a_field_receiver_typed_as_the_declared_type_is_a_fold_receiver(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs, state: &State) -> Inputs {\n"
        "    state.pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
        "pub struct State {\n    pool: PoolConfig,\n}\n"
    )
    rotate = ROTATE_LIBRARY + "\n" + STORE_MARKERS.splitlines(True)[1] + fold
    run_result = run(store_tree(tmp_path, rotate=rotate, store="use yadgar_store::pool::PoolConfig;\n"))
    assert run_result.returncode == 0, run_result.stderr


# --------------------------------------------------------------------------
# yaadgaar 1545: the residual bypasses of the 1544 fold check, closed (ADR-1804:
# regex level, a TIGHTENING per ADR-1898 -- every change below only refuses more).
#
#   1. A wrapper `W` counts only when the delegating call sits inside W's own
#      `fn watched_files` in an `impl W` block, not anywhere in the same file.
#   2. A bare `tls::watched_files(..)` or `PoolConfig::watched_files(..)` counts
#      only in a file that declares no local item of that name and imports no
#      other path under that name (`use other::tls;`, `mod tls`). The crate-
#      qualified call (`yadgar_cache::tls::watched_files`) is never in doubt.
#   3. A receiver's type is read from its own function (parameters and `let`
#      bindings) or, behind a `.`, from `struct` field declarations, and EVERY
#      type found must be the declared key or a delegating wrapper. A path on
#      the type (`other::PoolConfig`) must be the key's own.
#
# RESIDUAL (pinned below, regex-level): a same-function rebind with no type
# (`let pool = make();`), a glob import (`use crate::prelude::*;`), and two local
# types of one name in different modules are not told apart.
# --------------------------------------------------------------------------

POOL_MARKER = STORE_MARKERS.splitlines(True)[1]


def pool_tree(tmp_path: Path, fold: str, store: str = STORE_IMPORT, extra: dict | None = None) -> Path:
    rotate = ROTATE_LIBRARY + "\n" + POOL_MARKER + fold
    tree = store_tree(tmp_path, rotate=rotate, store=store)
    for relative, body in (extra or {}).items():
        write(tree, relative, body)
    return tree


def cache_wrapper_tree(tmp_path: Path, cache_tail: str, wrapper: str = CACHE_WRAPPER) -> Path:
    return cache_tree(
        tmp_path, cache=CACHE_IMPORT.replace(CACHE_WRAPPER, wrapper) + cache_tail
    )


NON_DELEGATING_WRAPPER = CACHE_WRAPPER.replace("ValkeyConfig::watched_files", "Vec::new")


# ---- 1. the wrapper's delegation must sit inside its own impl ----

def test_a_wrapper_beside_an_unrelated_library_call_in_its_file_is_refused(tmp_path):
    unrelated = (
        "pub fn unrelated(c: &ValkeyConfig) -> Vec<&Path> {\n"
        "    ValkeyConfig::watched_files(c)\n"
        "}\n"
    )
    run_result = run(cache_wrapper_tree(tmp_path, unrelated, NON_DELEGATING_WRAPPER))
    assert run_result.returncode == 1
    assert "ValkeyConfig" in run_result.stderr


def test_a_wrapper_delegating_in_another_method_is_refused(tmp_path):
    wrapper = (
        "pub struct Config { valkey: Option<ValkeyConfig> }\n"
        "impl Config {\n"
        "    pub fn watched_files(&self) -> Vec<&Path> {\n"
        "        Vec::new()\n"
        "    }\n"
        "    pub fn other(&self) -> Vec<&Path> {\n"
        "        self.valkey.as_ref().map(ValkeyConfig::watched_files).unwrap_or_default()\n"
        "    }\n"
        "}\n"
    )
    run_result = run(cache_wrapper_tree(tmp_path, "", wrapper))
    assert run_result.returncode == 1
    assert "ValkeyConfig" in run_result.stderr


def test_a_wrapper_delegating_from_a_second_impl_block_passes(tmp_path):
    wrapper = (
        "pub struct Config { valkey: Option<ValkeyConfig> }\n"
        "impl Config {\n"
        "    pub fn enabled(&self) -> bool { true }\n"
        "}\n"
        "impl<T> Config {\n"
        "    pub fn watched_files(&self) -> Vec<&Path> {\n"
        "        self.valkey.as_ref().map(ValkeyConfig::watched_files).unwrap_or_default()\n"
        "    }\n"
        "}\n"
    )
    run_result = run(cache_wrapper_tree(tmp_path, "", wrapper))
    assert run_result.returncode == 0, run_result.stderr


def test_a_wrapper_whose_delegating_call_is_in_a_comment_is_refused(tmp_path):
    wrapper = NON_DELEGATING_WRAPPER.replace(
        "Vec::new()", "Vec::new() // ValkeyConfig::watched_files\n"
    )
    run_result = run(cache_wrapper_tree(tmp_path, "", wrapper))
    assert run_result.returncode == 1


# ---- 2. a bare call needs a file that does not shadow the name ----

def test_a_local_tls_module_is_not_the_librarys(tmp_path):
    local = (
        "mod tls {\n"
        "    pub fn watched_files(_: &Path, _: Option<(&Path, &Path)>) -> Vec<&'static Path> { Vec::new() }\n"
        "}\n"
    )
    rotate = ROTATE_CACHE_TLS + local
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "tls::watched_files" in run_result.stderr


def test_a_local_tls_module_does_not_hide_the_crate_qualified_call(tmp_path):
    call = "yadgar_cache::tls::watched_files(ca, pair)"
    rotate = (
        ROTATE_LIBRARY + "\n" + CACHE_TLS_MARKER
        + f"pub fn f(i: Inputs) -> Inputs {{ {call}.into_iter().fold(i, |i, p| i.also(p)) }}\n"
        + "mod tls {}\n"
    )
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 0, run_result.stderr


def test_a_tls_imported_from_another_path_in_the_folding_file_is_refused(tmp_path):
    """`use other::tls;` beside the bare call; the library's `tls` is imported
    in ANOTHER file (so the tree-wide import evidence holds)."""
    rotate = ROTATE_CACHE_TLS + "use other::tls;\n"
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1
    assert "tls::watched_files" in run_result.stderr


def test_a_tls_imported_from_the_crate_local_tree_is_refused(tmp_path):
    rotate = ROTATE_CACHE_TLS + "use crate::tls;\n"
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 1


def test_a_tls_import_in_another_file_does_not_shadow_the_folding_file(tmp_path):
    """Only the folding file's own names matter."""
    cache_tls_tree(tmp_path)
    write(tmp_path, "src/elsewhere.rs", "use other::tls;\n")
    run_result = run(tmp_path)
    assert run_result.returncode == 0, run_result.stderr


def test_a_pool_imported_from_another_path_in_the_folding_file_is_refused(tmp_path):
    tree = pool_tree(
        tmp_path,
        FOLD_POOL,
        store="use other::PoolConfig;\n",
        extra={"src/limit.rs": STORE_IMPORT},
    )
    run_result = run(tree)
    assert run_result.returncode == 1
    assert "PoolConfig" in run_result.stderr


def test_a_local_pool_type_in_the_folding_file_is_refused(tmp_path):
    tree = pool_tree(
        tmp_path,
        FOLD_POOL + "struct PoolConfig;\n",
        extra={"src/limit.rs": STORE_IMPORT},
    )
    run_result = run(tree)
    assert run_result.returncode == 1


# ---- 3. a receiver is typed by its own function, and every type must fit ----

def test_a_receiver_typed_in_another_function_is_not_its_type(tmp_path):
    fold = (
        "pub fn with_credential(inputs: Inputs, pool: &CredentialSource) -> Inputs {\n"
        "    pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
        "pub fn unrelated(pool: &PoolConfig) -> usize { 0 }\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 1
    assert "PoolConfig" in run_result.stderr


def test_a_receiver_typed_two_ways_in_one_function_is_refused(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs, pool: &PoolConfig) -> Inputs {\n"
        "    let pool = CredentialSource::from_env();\n"
        "    pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 1


def test_a_receiver_with_a_foreign_path_on_its_type_is_refused(tmp_path):
    fold = FOLD_POOL.replace("&PoolConfig", "&other::PoolConfig")
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 1


def test_a_receiver_spelled_with_the_keys_own_path_passes(tmp_path):
    fold = FOLD_POOL.replace("&PoolConfig", "&yadgar_store::pool::PoolConfig")
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 0, run_result.stderr


def test_a_field_receiver_is_typed_by_a_struct_not_a_function(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs, state: &State) -> Inputs {\n"
        "    state.pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
        "pub struct State {\n    pool: CredentialSource,\n}\n"
        "pub fn unrelated(pool: &PoolConfig) -> usize { 0 }\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 1


def test_a_receiver_name_reused_with_another_type_in_an_unrelated_function_passes(tmp_path):
    """The scope is the function: another function's `pool: &CredentialSource`
    says nothing about this one's `pool: &PoolConfig`."""
    fold = FOLD_POOL + "pub fn unrelated(pool: &CredentialSource) -> usize { 0 }\n"
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 0, run_result.stderr


def test_a_field_receiver_ignores_a_parameter_of_the_same_name_elsewhere(tmp_path):
    fold = (
        "pub fn f(inputs: Inputs, state: &State) -> Inputs {\n"
        "    state.pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
        "pub struct State {\n    pool: PoolConfig,\n}\n"
        "pub fn unrelated(pool: &CredentialSource) -> usize { 0 }\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 0, run_result.stderr


def test_a_receiver_in_no_function_is_refused(tmp_path):
    fold = (
        "pub fn f(pool: &PoolConfig) {}\n"
        "const X: usize = POOL.watched_files().len();\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 1


# ---- the three false refusals #1545 names stay refused: accepting any of them
# cannot be shown safe at regex level (ADR-1898) ----

def test_the_named_false_refusals_stay_refused(tmp_path):
    for label, fold, store in (
        (
            "self in an impl of the key's name",
            "impl PoolConfig {\n    fn f(&self, inputs: Inputs) -> Inputs {\n"
            "        self.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n    }\n}\n",
            STORE_IMPORT,
        ),
        ("Arc", FOLD_POOL.replace("&PoolConfig", "Arc<PoolConfig>"), STORE_IMPORT),
        (
            "module-qualified type",
            "pub fn f(inputs: Inputs) -> Inputs {\n"
            "    pool::PoolConfig::watched_files(x).into_iter().fold(inputs, |i, p| i.also(p))\n}\n",
            STORE_IMPORT + "use yadgar_store::pool;\n",
        ),
    ):
        run_result = run(pool_tree(tmp_path, fold, store=store))
        assert run_result.returncode == 1, label


# ---- RESIDUAL, pinned: these pass today and are stated, not fixed ----

def test_residual_an_untyped_rebind_in_the_same_function_passes(tmp_path):
    """`let pool = make();` gives the name no type this scan can read, so the
    receiver keeps the parameter's. The consumer's assembly test holds it."""
    fold = (
        "pub fn f(inputs: Inputs, pool: &PoolConfig) -> Inputs {\n"
        "    let pool = make_something_else();\n"
        "    pool.watched_files().into_iter().fold(inputs, |i, p| i.also(p))\n"
        "}\n"
    )
    run_result = run(pool_tree(tmp_path, fold))
    assert run_result.returncode == 0, run_result.stderr


def test_residual_a_glob_import_can_shadow_the_module_unseen(tmp_path):
    rotate = ROTATE_CACHE_TLS + "use crate::prelude::*;\n"
    run_result = run(cache_tls_tree(tmp_path, rotate=rotate))
    assert run_result.returncode == 0, run_result.stderr


def test_a_receiver_type_with_a_leading_path_anchor_is_refused(tmp_path):
    """Review of #308: the old gate refused `::yadgar_store::..` (it never read
    that spelling); accepting it would WIDEN the gate, which ADR-1898 forbids."""
    for spelling in ("::yadgar_store::pool::PoolConfig", "&::yadgar_store::pool::PoolConfig"):
        fold = FOLD_POOL.replace("&PoolConfig", spelling)
        run_result = run(pool_tree(tmp_path, fold))
        assert run_result.returncode == 1, spelling


def test_a_malformed_use_statement_does_not_crash_the_gate(tmp_path):
    run_result = run(cache_tls_tree(tmp_path, rotate=ROTATE_CACHE_TLS + "use self.p.x;\n"))
    assert "Traceback" not in run_result.stderr
