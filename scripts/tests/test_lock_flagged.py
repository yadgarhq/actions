"""What `lock_flagged.py` asserts, pinned so it cannot quietly stop asserting it.

YAADGAAR 1004. ADR-1729 (accepting ADR-1613) lets a lockfile-only pull request
that moves only crates `cargo deny check` flags on the base go in on green CI
without a separate adversarial review, but only once a script checks the diff.
Each criterion below has an eligible case and a red twin on the same input
shape. The eligible fixture is real: yadgarhq/telemetry#81, base 76cf6b2, head
ac63acd, with the cargo-deny 0.20.2 JSON captured on that base (descriptions
trimmed).

The script runs as a SUBPROCESS, as a caller runs it, so the argv path and the
exit code are what is tested.

Run: python3 -m pytest scripts/tests/test_lock_flagged.py -q
"""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "lock_flagged.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "lock_flagged"
BASE_LOCK = (FIXTURES / "base.Cargo.lock").read_text()
HEAD_LOCK = (FIXTURES / "head.Cargo.lock").read_text()
DENY = (FIXTURES / "base.deny.jsonl").read_text()
LOCK_ONLY = "M\tCargo.lock\n"
REG = "registry+https://github.com/rust-lang/crates.io-index"


def run(tmp_path, *, diff=LOCK_ONLY, base=BASE_LOCK, head=HEAD_LOCK, deny=DENY):
    paths = {}
    for name, text in (("diff", diff), ("base", base), ("head", head), ("deny", deny)):
        p = tmp_path / name
        p.write_text(text)
        paths[name] = str(p)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--diff", paths["diff"], "--base-lock", paths["base"],
         "--head-lock", paths["head"], "--deny", paths["deny"]],
        capture_output=True, text=True,
    )


def red(result, *needles):
    assert result.returncode == 1, (result.returncode, result.stdout, result.stderr)
    for needle in needles:
        assert needle in result.stderr, (needle, result.stderr)


def swap_block(lock, name, old_version, new_version, old_sum=None, new_sum=None):
    """Move one package's version (and optionally checksum) in a lock text."""
    block = f'name = "{name}"\nversion = "{old_version}"\n'
    assert lock.count(block) == 1, (name, old_version)
    lock = lock.replace(block, f'name = "{name}"\nversion = "{new_version}"\n')
    if old_sum is not None:
        assert lock.count(old_sum) == 1
        lock = lock.replace(old_sum, new_sum)
    return lock


def deny_without(crate):
    rows = [line for line in DENY.splitlines()
            if crate not in [g["Krate"]["name"] for g in json.loads(line)["fields"].get("graphs", [])]]
    return "\n".join(rows) + "\n"


def lock(*packages, version=4, extra=""):
    """A synthetic lock: packages are (name, version, deps) or (name, version, deps, source, sum)."""
    out = [f"version = {version}\n"]
    for pkg in packages:
        name, ver, deps = pkg[:3]
        source = pkg[3] if len(pkg) > 3 else REG
        checksum = pkg[4] if len(pkg) > 4 else f"{name}-{ver}".encode().hex().ljust(64, "0")[:64]
        out.append(f'\n[[package]]\nname = "{name}"\nversion = "{ver}"\n')
        if source:
            out.append(f'source = "{source}"\nchecksum = "{checksum}"\n')
        if deps:
            out.append("dependencies = [\n" + "".join(f' "{d}",\n' for d in deps) + "]\n")
    return "".join(out) + extra


def deny_rows(*flagged, code="yanked", summary=True):
    rows = [json.dumps({"type": "diagnostic", "fields": {
        "code": code, "severity": "error", "message": "flagged",
        "graphs": [{"Krate": {"name": n, "version": v}}]}}) for n, v in flagged]
    if summary:
        rows.append(json.dumps({"type": "summary", "fields": {"advisories": {"errors": len(flagged)}}}))
    return "\n".join(rows) + "\n"


# --------------------------------------------------------------------------
# the real case: telemetry#81, the serde + serde_core lockstep included
# --------------------------------------------------------------------------


def test_the_real_lockfile_fix_is_eligible(tmp_path):
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr
    for crate in ("pin-project-lite 0.2.17 -> 0.2.19", "serde 1.0.229 -> 1.0.230",
                  "serde_core 1.0.229 -> 1.0.230", "serde_derive 1.0.229 -> 1.0.230",
                  "serde_json 1.0.154 -> 1.0.157"):
        assert crate in result.stdout, (crate, result.stdout)


def test_serde_core_moving_in_lockstep_but_not_flagged_is_red(tmp_path):
    """serde pins serde_core exactly, so they move together; the rule has no
    lockstep exemption, so serde_core must be flagged in its own right."""
    red(run(tmp_path, deny=deny_without("serde_core")), "serde_core", "not flagged")


# --------------------------------------------------------------------------
# criterion 1: the diff touches Cargo.lock only
# --------------------------------------------------------------------------


def test_cargo_toml_touched_is_red(tmp_path):
    red(run(tmp_path, diff="M\tCargo.toml\nM\tCargo.lock\n"), "Cargo.toml")


def test_a_nested_lock_is_red(tmp_path):
    red(run(tmp_path, diff="M\tcrates/x/Cargo.lock\n"), "crates/x/Cargo.lock")


def test_an_added_or_deleted_root_lock_is_red(tmp_path):
    red(run(tmp_path, diff="A\tCargo.lock\n"), "A\tCargo.lock")
    red(run(tmp_path, diff="D\tCargo.lock\n"), "D\tCargo.lock")


def test_an_empty_diff_is_red(tmp_path):
    red(run(tmp_path, diff=""), "Cargo.lock")


def test_a_rename_line_is_red(tmp_path):
    red(run(tmp_path, diff="R100\told.lock\tCargo.lock\n"), "R100")


# --------------------------------------------------------------------------
# criterion 2: every moved crate is flagged on the base, by name AND version
# --------------------------------------------------------------------------


def test_a_non_flagged_crate_moved_is_red(tmp_path):
    head = swap_block(HEAD_LOCK, "itoa", "1.0.18", "1.0.19")
    red(run(tmp_path, head=head), "itoa", "not flagged")


def test_a_flag_on_another_version_of_the_crate_does_not_count(tmp_path):
    deny = DENY.replace('"name": "pin-project-lite", "version": "0.2.17"',
                        '"name": "pin-project-lite", "version": "0.2.16"')
    assert deny != DENY
    red(run(tmp_path, deny=deny), "pin-project-lite", "not flagged")


def test_a_warning_advisory_counts_but_a_non_advisory_row_does_not(tmp_path):
    base = lock(("a", "1.0.0", []))
    head = lock(("a", "1.0.1", []))
    warn = deny_rows(("a", "1.0.0")).replace('"severity": "error"', '"severity": "warning"')
    assert run(tmp_path, base=base, head=head, deny=warn).returncode == 0
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"), code="banned")),
        "not flagged")


def test_malformed_deny_output_is_red(tmp_path):
    red(run(tmp_path, deny=DENY + "error: failed to fetch advisory database\n"), "deny")


def test_deny_output_without_its_summary_is_red(tmp_path):
    """No summary row means cargo-deny did not finish, so the flagged list is partial."""
    deny = "\n".join(line for line in DENY.splitlines() if '"summary"' not in line) + "\n"
    red(run(tmp_path, deny=deny), "summary")


def test_a_diagnostic_without_its_crate_is_red(tmp_path):
    bad = json.dumps({"type": "diagnostic", "fields": {"code": "yanked", "severity": "error"}})
    red(run(tmp_path, deny=bad + "\n" + DENY), "crate")


# --------------------------------------------------------------------------
# criterion 3: each new version is semver-compatible with the old one, and newer
# --------------------------------------------------------------------------


def test_a_major_bump_is_red(tmp_path):
    head = swap_block(HEAD_LOCK, "serde_json", "1.0.157", "2.0.0")
    red(run(tmp_path, head=head), "serde_json", "semver")


def test_a_zero_x_minor_bump_is_red(tmp_path):
    head = swap_block(HEAD_LOCK, "pin-project-lite", "0.2.19", "0.3.0")
    red(run(tmp_path, head=head), "pin-project-lite", "semver")


def test_any_zero_zero_move_is_red(tmp_path):
    base = lock(("a", "0.0.1", []))
    head = lock(("a", "0.0.2", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "0.0.1"))), "semver")


def test_a_downgrade_is_red(tmp_path):
    base = lock(("a", "1.0.5", []))
    head = lock(("a", "1.0.4", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.5"))), "not newer")


def test_a_prerelease_is_red(tmp_path):
    base = lock(("a", "1.0.5", []))
    head = lock(("a", "1.0.6-rc.1", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.5"))), "1.0.6-rc.1")


# --------------------------------------------------------------------------
# criterion 4: nothing else moves, not a checksum, a source or a dependency list
# --------------------------------------------------------------------------


def test_a_checksum_only_change_is_red(tmp_path):
    old = '"e1cf6437eb19a8f4a6cc0f7dca544973b0b78843adbfeb3683d1a94a0024a294"'
    assert HEAD_LOCK.count(old) == 1
    head = HEAD_LOCK.replace(old, '"' + "f" * 64 + '"')
    red(run(tmp_path, head=head), "checksum")


def test_a_checksum_only_change_on_a_flagged_crate_is_red(tmp_path):
    base = lock(("a", "1.0.0", [], REG, "1" * 64))
    head = lock(("a", "1.0.0", [], REG, "2" * 64))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "checksum")


def test_identical_locks_are_red(tmp_path):
    red(run(tmp_path, head=BASE_LOCK), "no crate")


def test_an_added_package_is_red(tmp_path):
    base = lock(("a", "1.0.0", []))
    head = lock(("a", "1.0.1", ["b"]), ("b", "1.0.0", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "b 1.0.0")


def test_a_removed_package_is_red(tmp_path):
    base = lock(("a", "1.0.0", ["b"]), ("b", "1.0.0", []))
    head = lock(("a", "1.0.1", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "b 1.0.0")


def test_a_source_change_is_red(tmp_path):
    git = "git+https://example.com/a?rev=1#" + "a" * 40
    base = lock(("a", "1.0.0", []))
    head = lock(("a", "1.0.1", [], git, ""))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "source")


def test_an_unmoved_crates_dependencies_changing_is_red(tmp_path):
    base = lock(("a", "1.0.0", []), ("c", "1.0.0", ["a"]), ("d", "1.0.0", []))
    head = lock(("a", "1.0.1", []), ("c", "1.0.0", ["a", "d"]), ("d", "1.0.0", []))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "c 1.0.0")


def test_the_lock_format_version_changing_is_red(tmp_path):
    base = lock(("a", "1.0.0", []))
    head = lock(("a", "1.0.1", []), version=3)
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "version")


def test_a_patch_table_appearing_is_red(tmp_path):
    base = lock(("a", "1.0.0", []))
    head = lock(("a", "1.0.1", []), extra='\n[[patch.unused]]\nname = "z"\nversion = "1.0.0"\n')
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "patch")


def test_two_versions_of_one_crate_moving_with_repointed_references_is_eligible(tmp_path):
    base = lock(("a", "1.0.0", []), ("a", "2.0.0", []), ("c", "1.0.0", ["a 1.0.0", "a 2.0.0"]))
    head = lock(("a", "1.0.1", []), ("a", "2.0.1", []), ("c", "1.0.0", ["a 1.0.1", "a 2.0.1"]))
    result = run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"), ("a", "2.0.0")))
    assert result.returncode == 0, result.stderr


def test_a_repointed_reference_to_a_crate_that_did_not_move_is_red(tmp_path):
    base = lock(("a", "1.0.0", []), ("b", "1.0.0", []), ("b", "2.0.0", []),
                ("c", "1.0.0", ["a", "b 1.0.0"]))
    head = lock(("a", "1.0.1", []), ("b", "1.0.0", []), ("b", "2.0.0", []),
                ("c", "1.0.0", ["a", "b 2.0.0"]))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "c 1.0.0")


def test_an_ambiguous_pairing_is_red(tmp_path):
    base = lock(("a", "1.0.0", []), ("c", "1.0.0", ["a"]))
    head = lock(("a", "1.0.1", []), ("a", "1.0.2", []), ("c", "1.0.0", ["a 1.0.1"]))
    red(run(tmp_path, base=base, head=head, deny=deny_rows(("a", "1.0.0"))), "a")


def test_an_unparseable_lock_is_red(tmp_path):
    red(run(tmp_path, head=HEAD_LOCK + "\n[[package\n"), "Cargo.lock")
