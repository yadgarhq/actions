"""The Rust targets `containers/rust-build/Containerfile` installs (D63).

WEB P4 (yaadgaar 973, plans/the-web-interface.md Part II). The web interface
builds a Rust crate to `wasm32-unknown-unknown`, so the build base carries
that target's standard library beside the musl one.

THE CHANGE IS ADDITIVE, AND THIS FILE IS WHAT HOLDS IT ADDITIVE. An installed
target is used only by a build that names it (`cargo build --target ...`).
Every existing consumer names musl, or the host, and so builds unchanged. That
stays true only while three facts hold, and each one is a test below:

- the musl target is still installed;
- nothing moves cargo's DEFAULT target (`CARGO_BUILD_TARGET`, a
  `.cargo/config` or `$CARGO_HOME/config.toml` `[build] target`,
  `rustup default`, `rustup set default-host`);
- the wasm triple is spelled exactly, as rustup knows it.

The bundler the framework spike names (W3, yaadgaar 981) is NOT here yet; it
lands in its own pull request once W3 records its name and version.

Run: python3 -m pytest scripts/tests/ -q
"""

from __future__ import annotations

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONTAINERFILE = ROOT / "containers" / "rust-build" / "Containerfile"

MUSL = "x86_64-unknown-linux-musl"
WASM = "wasm32-unknown-unknown"

# Each pattern, found in an instruction, moves the target a build gets when it
# names none. Any of them changes every consumer's build, so each is refused.
DEFAULT_MOVERS = (
    re.compile(r"\bCARGO_BUILD_TARGET\b"),
    re.compile(r"\brustup\s+default\b"),
    re.compile(r"\brustup\s+set\s+default-host\b"),
    re.compile(r"\.cargo/config"),
    # `$CARGO_HOME/config.toml` (/usr/local/cargo/config.toml) carries no
    # `.cargo/` in its path, so it needs its own patterns.
    re.compile(r"\bconfig\.toml\b"),
    re.compile(r"\bCARGO_HOME\b"),
    re.compile(r"\bcargo\s+config\b"),
    re.compile(r"--default-host\b"),
)


def instructions(text: str) -> list[str]:
    """The Containerfile's instructions, continuation lines joined and comment
    lines dropped. A comment inside a continued `RUN` is not part of it."""
    out: list[str] = []
    current = ""
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("#"):
            continue
        if line.endswith("\\"):
            current += line[:-1] + " "
            continue
        current += line
        if current.strip():
            out.append(current.strip())
        current = ""
    if current.strip():
        out.append(current.strip())
    return out


def installed_targets(text: str) -> list[str]:
    """Every triple a `rustup target add` in a `RUN` names, in order."""
    targets: list[str] = []
    for ins in instructions(text):
        if not ins.upper().startswith("RUN "):
            continue
        for segment in re.split(r"&&|;|\|\|", ins[4:]):
            words = segment.split()
            if words[:3] == ["rustup", "target", "add"]:
                targets.extend(w for w in words[3:] if not w.startswith("-"))
    return targets


def default_movers(text: str) -> list[str]:
    """Every instruction that moves cargo's default target."""
    return [ins for ins in instructions(text) if any(p.search(ins) for p in DEFAULT_MOVERS)]


def problems(text: str) -> list[str]:
    found: list[str] = []
    targets = installed_targets(text)
    for want in (MUSL, WASM):
        if want not in targets:
            found.append(f"`rustup target add` does not install {want}; it installs {targets}")
    for ins in default_movers(text):
        found.append(f"this instruction moves the default target for every consumer: {ins}")
    return found


# ------------------------------------------------------------ the real file


def test_the_build_base_installs_the_musl_and_the_wasm_target():
    assert problems(CONTAINERFILE.read_text()) == []


def test_the_build_base_installs_each_target_once():
    targets = installed_targets(CONTAINERFILE.read_text())
    assert sorted(targets) == sorted(set(targets)), targets


# ------------------------------------------------- the checker on mutants

GOOD = f"""FROM docker.io/library/rust:1.100-bookworm@sha256:{"0" * 64}
# rustup target add nothing-here (a comment is not an instruction)
RUN rustup target add {MUSL} {WASM} \\
    && cargo install cargo-chef --locked --version 0.1.71
WORKDIR /app
"""


def test_the_good_shape_passes():
    assert problems(GOOD) == []


@pytest.mark.parametrize(
    ("name", "mutant", "needle"),
    [
        ("wasm dropped", GOOD.replace(f" {WASM}", ""), WASM),
        ("musl dropped", GOOD.replace(f"{MUSL} ", ""), MUSL),
        ("wasm misspelt", GOOD.replace(WASM, "wasm32-unknown-unkown"), WASM),
        ("wasm only in a comment",
         GOOD.replace(f" {WASM}", "").replace("nothing-here", WASM), WASM),
        ("default target moved by ENV",
         GOOD + f"ENV CARGO_BUILD_TARGET={WASM}\n", "CARGO_BUILD_TARGET"),
        ("default target moved by a cargo config",
         GOOD + "RUN printf '[build]\\ntarget = \"x\"\\n' > /usr/local/cargo/.cargo/config.toml\n",
         ".cargo/config"),
        ("default target moved by $CARGO_HOME/config.toml",
         GOOD + "RUN printf '[build]\\ntarget = \"x\"\\n' > /usr/local/cargo/config.toml\n",
         "config.toml"),
        ("default target moved by a config.toml in a variable path",
         GOOD + "RUN printf '[build]\\ntarget = \"x\"\\n' >> \"$CARGO_HOME/config.toml\"\n",
         "config.toml"),
        ("cargo home redirected to a directory with a config",
         GOOD + "ENV CARGO_HOME=/opt/cargo-with-config\n", "CARGO_HOME"),
        ("default target moved by `cargo config`",
         GOOD + "RUN cargo config set build.target x\n", "cargo config"),
        ("default toolchain switched", GOOD + "RUN rustup default nightly\n", "rustup default"),
        ("default host switched",
         GOOD + f"RUN rustup set default-host {MUSL}\n", "default-host"),
    ],
)
def test_each_mutant_is_refused_by_name(name, mutant, needle):
    found = problems(mutant)
    assert found, name
    assert any(needle in p for p in found), (name, found)


def test_a_continued_run_is_read_as_one_instruction():
    text = f"RUN apt-get update \\\n    && rustup target add \\\n        {MUSL} \\\n        {WASM}\n"
    assert installed_targets(text) == [MUSL, WASM]
