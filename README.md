# actions — the only definition of CI

Three reusable workflows and a set of shared pre-commit hooks. Every repository
in the organisation carries a caller of about eight lines and nothing else.

Decisions: [`yadgarhq/docs`](https://github.com/yadgarhq/docs) — D62 (this repo),
D59 (pre-commit everywhere), D61 (images and digests), D15 (additive-only).

## What runs when

| Event                | Runs                          |
| -------------------- | ----------------------------- |
| `pull_request`       | everything — this is the gate |
| `push` to `main`     | the version job **only**      |
| `push` of a `v*` tag | release                       |

**Validation on push to `main` was removed, not forgotten.** It re-ran exactly
what the pull request had just passed, on code already merged, with nobody
watching the result — and the ruleset makes direct pushes impossible, so there
was no drift for it to catch.

**Nothing replaces it, deliberately.** A repository tracking `@main` does not
revalidate when a shared workflow changes or a new advisory lands until its next
pull request. A schedule would cover that and was tried and removed: it is
machinery for a problem nobody has yet, on repositories that change often enough
that the next pull request is rarely far away.

**The version job is genuinely push-only.** It reads `main`'s history since the
last tag, which a pull request cannot see. It derives the next version from the
`## Changelog` bullets that squash-merging left in that history, and — where the
release App is configured — cuts the annotated `v*` tag for it, which is what
starts `ci-release`. See [Cutting the release tag](#cutting-the-release-tag).

## The workflows

| Workflow                | Runs on      | Does                                                                              |
| ----------------------- | ------------ | --------------------------------------------------------------------------------- |
| `ci-validation.yml`     | called       | pre-commit, detected linters, licences                                            |
| `ci-pr.yaml`            | pull request | calls `ci-validation`, then tests                                                 |
| `ci-release.yaml`       | tag          | image → digest → chart → sign → publish                                           |
| `seed-declaration.yaml` | called       | optional merge-time feedback on an organisation's own seed declaration (ADR-0705) |

`ci-pr` **calls** `ci-validation` rather than repeating it. A pull request needs
both linting and tests, so two independent workflows would be two definitions of
"is this repository clean", and the one that drifts is whichever gets edited
second.

## Containerfile, not Dockerfile

This project builds with podman, whose native name that is, and every builder
worth using understands both. One convention rather than two — a repository
writing `Dockerfile` gets no image, and the detection step says so rather than
skipping quietly.

`buildkit` in CI still defaults to `Dockerfile`, so the release workflow names
the file explicitly.

## The pull request template is enforced

The canonical template is the organisation default,
`.github/pull_request_template.md` in the public
[`yadgarhq/.github`](https://github.com/yadgarhq/.github) repository. GitHub
offers it to every repository that carries no template of its own, so no
repository keeps a copy. `fan_out.py` and `repin.py` resolve it the same way: a
repository's own `.github/pull_request_template.md` when it has one, else the
organisation default, and a refusal naming both when neither can be read.

**`ci-pr` fails when a section is missing or empty**, and HTML comments do not
count as an answer — an unfilled template is exactly a body consisting only of
its own guidance. A template nobody fills in is a template that does not exist,
and this is the only mechanism that would notice.

Sections: **What**, **Why**, **Verification**, **Risk**. `Why` asks for the
reason rather than the mechanism, and naming a decision or open item (`D42`,
`O19`) is what makes the record worth keeping. `Risk` accepts "None" — writing it
is the point, leaving it blank is not.

The body is read through an environment variable rather than interpolated into
the script. A pull request body is attacker-controlled text, and `${{ }}` inside
a `run:` block is a shell injection — the exact class `zizmor` audits for.

## Security scanning

| Where               | What                                                                                                                                                                                                                       |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| every PR            | `gitleaks` (the commits the PR adds, `base..head`; ledger 1532), `zizmor` (workflow audit), `trivy fs` (deps, secrets), `trivy config` on the rendered chart (misconfig, ledger 1150), `cargo-deny` (advisories, licences) |
| every release       | `trivy image` on the published digest, plus an SBOM                                                                                                                                                                        |
| base images, weekly | the same, scanned hardest — a CVE there is a CVE in sixty-one images                                                                                                                                                       |

**The image scan targets the digest that was just pushed**, not the source tree.
The filesystem scan on a PR catches dependency problems early; only the artifact
scan sees what the base image contributed, and the artifact is what an adopter
runs.

**`ignore-unfixed` is set deliberately.** An unfixable CVE in a base image is not
something a service build can act on, and a gate nobody can satisfy gets disabled
rather than fixed. The weekly base rebuild is what picks fixes up when they land.

**`zizmor` audits the workflows themselves**, because these run in every
repository with `packages: write` and an OIDC identity — the injection and
over-permission mistakes it finds are the ones that only surface when somebody
exploits them.

**The chart's misconfig scan runs the installed `trivy` binary directly,
unfiltered, never `trivy-action`'s misconfig scanner.** `trivy-action` has no
`--helm-values` / `--helm-api-versions` input and never resolves a chart's
dependencies first, so against a real chart it only ever produced a `[helm
scanner] Skipping chart` WARN and zero findings — silent, not clean (ledger
1150). `scripts/trivy_gate.py` renders the chart at the same CI values every
other shared gate uses, scans it with nothing suppressed, and applies
`.trivyignore.yaml` itself: an upstream finding (a vendored chart's own
templates) may be covered by a reviewed, expiring entry; a finding in this
repository's own templates may never be. trivy's helm scanner never reports
an object annotated `helm.sh/hook`, so the gate also renders the chart with
`helm template` and scans the chart's own hook objects as kubernetes manifests
at their `chart/templates/` path (yaadgaar #526).

## One definition of "clean": the hooks

CI installs what the hooks need and runs **all of them**. There is no `SKIP`
list and no per-tool job duplicating a hook.

An earlier design had both — hooks locally, dedicated jobs in CI, and a `SKIP`
list holding them apart. That is two definitions of the same thing kept in
agreement by hand, and both failure modes arrived within an hour: removing a job
would silently drop coverage while CI stayed green, and adding a hook broke CI
with `Executable not found`, which says nothing about the code.

It also makes D55's argument true one level up. **What a developer runs is
exactly what CI runs**, rather than something that resembles it.

Three jobs are _not_ hook-covered, and that is the line — pre-commit owns what
pre-commit can define:

| Job                       | Why not a hook                                                         |
| ------------------------- | ---------------------------------------------------------------------- |
| `workflows` (zizmor)      | audits the workflows themselves; needs the repository, not a file list |
| `vulnerabilities` (trivy) | needs a vulnerability database and network                             |
| `portability` (D80)       | renders the chart twice and diffs the two, which is not a file check   |

**`fetch-depth: 0` is required, not incidental.** gitleaks scans history and
`buf breaking` compares against a tag. At the default depth there is neither, and
the failure looks like a leaked secret or a broken contract rather than a shallow
clone — which is exactly how it presented the first time.

## D80 is a gate, not a habit

D80 is an **invariant**: nothing shipped may depend on the environment it runs
inside. yadgar must run on EKS, on AKS, on GKE, and behind NGINX, Traefik,
HAProxy, an ALB or an Application Gateway. It used to be held by review, which is
the weak form — an invariant enforced by attention decays exactly when attention
is scarce.

**The property the `portability` job enforces, in one sentence:** every resource
a module chart renders that needs a CRD can be switched off by a value.

**Not "the defaults emit no CRDs".** That was the first draft and it contradicts
D80. Gateway API is a _specification_ with several conformant implementations
rather than a product — D71 chose it for that reason and D80 names it as
permitted — so failing `gateway` for rendering an `HTTPRoute` would enforce a
rule nobody wrote. What an adopter needs is a chart that **installs on a bare
cluster**, not a chart stripped of opinion.

So the job renders the chart **twice**: once at its defaults, once with every
boolean values key named `enabled` or `create` set to `false`. The second render
must contain nothing outside the built-in Kubernetes API groups. That is a real test with a real
failure mode, rather than a substring search that passes vacuously the moment
somebody uses a name it was never told about — this project already has two of
those on record.

**An allowlist of built-in groups, never a denylist of CRD groups.** An unknown
API group is treated as CRD-bearing, so the unknown case fails safe.

The job also reports what the **defaults** ask an adopter to install, and whether
each name is a specification or a product:

| Rendered by a module chart today        | List          | Default |
| --------------------------------------- | ------------- | ------- |
| `keda.sh` `ScaledObject`                | product       | off     |
| `gateway.networking.k8s.io` `HTTPRoute` | specification | on      |

Both satisfy the rule. Only the second is on by default, because an adopter on
plain NGINX sets one value to `false` and points their own Ingress at the Service
the chart already publishes.

`deploy` is **exempt by name**, which is D80's own wording: reference deployments
may require operators; a module's own chart may not.

### What it deliberately does not check

**Whether a security control rests on an undeclared environment default.** That is
D80's highest-severity class — a component that keeps working and stops
protecting — and no grep finds it. The audit source address is the worked example:
making it trustworthy with an Envoy `ClientTrafficPolicy` would have compiled,
rendered, and passed every automated check here.

It is a question for a human, and it lives in the `## Risk` section of the pull
request template. The job prints its own coverage gap on every run, because a
gate that implies more than it checks is worse than no gate.

The cloud-provider and ingress-implementation checks are **denylists** and the
job's output says so. They are tripwires on the first introduction of a known
name, never a proof of portability.

### A chart declares the operator API versions its default render needs

ADR-0806. The estate's charts refuse, at render time, a kind the target cluster
does not have, and offline only `--api-versions` says it does. A chart whose
**defaults** turn on an operator-backed kind lists those API versions in
`chart/ci/api-versions.txt`, one per line, `#` for comments:

```text
# the operators the default render turns on
cert-manager.io/v1
keda.sh/v1alpha1
```

Every shared gate that renders the chart offline reads that one file through
`scripts/api_versions.py` and passes each entry as `--api-versions`: the
`helm-lint` hook, this `portability` job, and the `service_immutable` job (whose
base side reads the file as it was at the base). A chart with no file renders
exactly as before. A line that is not one `group/version` is refused by file and
line, and so is the `group/version/Kind` form, which the charts' `require-api`
checks never match.

**The all-off render is always bare.** It gets no `--api-versions`, whatever the
chart declares, because it stands for a cluster with no operator. A render check
that no toggle guards therefore still fails it, which is the point: that chart
cannot install on a bare cluster.

### The gate is a checked-in script, and that costs a second checkout

`scripts/d80_portability.py`, not a heredoc. It was 20499 bytes inside a `run:`
block, and **actionlint deadlocks above 8192**: it pipes every `run:` block to
shellcheck without draining the pipe, so the write never returns and the job
burns its whole timeout. No workflow here could be linted at all while the block
lived there, which is how the `actionlint` hook came to report Passed having run
nothing. `hooks/run_block_size.py` fails the commit before that can happen again.

Getting a checked-in script onto the runner needs a **second checkout** in every
repository but this one, because `ci-pr.yaml` is a reusable workflow and every
checkout in it is the _calling_ repository. Three details are load-bearing:

- **This repository stages the gate from its own checkout.** A change to a
  shared workflow must be tested by the version in the pull request, which is
  what `ci-self.yaml` exists for; taking the gate from `main` here would test
  the merged copy instead. The test is the repository NAME, not whether the file
  happens to be present, so no repository under review can supply its own gate.
- **Everyone else gets `yadgarhq/actions@main`**, which is what every consumer
  pins the workflow at, so the script and its caller move together. Asking for
  the ref the workflow was _called_ at is not possible:
  `github.job_workflow_ref` is an OIDC token claim and renders empty as an
  expression. actionlint said so, and a run confirmed it.
- The second checkout is **deleted before the gate runs**. The gate walks `.`
  for source-tree tripwires, and `actions/checkout` can only write inside the
  workspace — so leaving it would scan this repository as if it were the one
  under review.

## The proto pin is reported, never enforced

The `proto` job answers "does the vendored copy match `PROTO_VERSION`". It cannot
answer "is that pin still current", because the pin is its own baseline — so
nothing flagged `task` sitting on `v1.2.0` while `proto` was tagged `v1.6.0`.

A second step now compares the pin against the newest tag and reports the
difference **in contents, not version strings**, split three ways:

| Bucket         | Means                                                               |
| -------------- | ------------------------------------------------------------------- |
| contract drift | a file this module already vendors, whose text differs              |
| closure growth | a file `buf export` reaches only at the newer tag, via a new import |
| closure shrink | a file the newer closure no longer reaches                          |

Only the first is drift. `buf export` follows the import graph, so a newer tag can
reach a file the pin's closure never had — `gateway/PROTO_PATHS` documents exactly
that at `v1.6.0` — and a flat `diff -r` would call it drift and read alarming.

**It reports and never fails**, deliberately. Being behind is a choice until
somebody bumps it: a newer tag adding an RPC a module does not call is not a
defect in that module, and a hard failure would turn every repository red the
moment `proto` is tagged. The version job derives and WRITES; this one only
reports, and the difference is whose repository the answer is about. A version is
a statement about this repository, settled by its own merged history. A proto pin
being behind is a statement about `yadgarhq/proto`, which nothing here is
entitled to act on.

## Cutting the release tag

The `version` job cuts the tag that `ci-release` runs from. It is **inert until a
repository is wired up**, and stays inert on any answer it cannot be sure of.

It writes no tag when any of these holds:

| Condition                                              | Why                                       |
| ------------------------------------------------------ | ----------------------------------------- |
| no `RELEASE_APP_CLIENT_ID` / `RELEASE_APP_PRIVATE_KEY` | the App is not configured here            |
| no `v*` tag yet, and no opt-in topic (see below)       | no baseline, and not on the release model |
| the last tag is not `vMAJOR.MINOR.PATCH`               | `v0.1.0a6` gives no number to count from  |
| no parseable `## Changelog` bullets since that tag     | nothing to release                        |
| `HEAD` already carries a `v*` tag                      | already released                          |

**The first tag.** A repository with no `v*` tag at all that carries the
`yadgar-class-service` or `yadgar-class-rust-lib` topic gets `v0.1.0`, cut by the
release App, on the first push to `main` after any commit in its history carries a Changelog bullet the job
can read (yaadgaar 1105). That push can be a bot or docs-only merge. If the topics
cannot be read, the job warns and tags nothing. The ruleset lets only the App
create `refs/tags/v*`, so a first tag pushed by a person is refused.

At pull-request time the `release_ready` job reads the same topics from the
`pull_request` event payload, which needs no token, and reports that an opted-in
untagged repository would release `v0.1.0`. When the payload carries no topics it
states the rule instead. It never turns a run red.

**Every one of those refuses rather than guesses, and that asymmetry is the whole
design.** The `release-tags` ruleset blocks `deletion`, `update` and
`non_fast_forward` on `refs/tags/v*` with no bypass actors, so a tag cannot be
withdrawn or moved once written. 13 of the 14 repositories carry it; `docs` is
private on a plan where rulesets are unavailable, so it is the only one where a
mistake is recoverable. Writing none is always the cheaper mistake.

**Pre-1.0 is not the 1.x rule.** Under `0.x` a `!` bullet bumps MINOR and a
`feat` bumps PATCH. Automation applying the 1.x rule would publish a version
claiming compatibility it does not have.

### Switching it on

1. Create a GitHub App in the `yadgarhq` organisation with the single repository
   permission **Contents: Read and write**. No account permissions, no events, no
   webhook.
2. Install it on every repository that calls `ci-pr.yaml`.
3. Set two **organisation** secrets: `RELEASE_APP_CLIENT_ID` (the App's Client
   ID) and `RELEASE_APP_PRIVATE_KEY` (a generated private key, the whole PEM).
4. Add the passthrough to each caller's `ci` job — a reusable workflow cannot
   read a caller's secrets unless the caller hands them over:

   ```yaml
   jobs:
     ci:
       uses: yadgarhq/actions/.github/workflows/ci-pr.yaml@main
       permissions:
         contents: read
       secrets:
         RELEASE_APP_CLIENT_ID: ${{ secrets.RELEASE_APP_CLIENT_ID }}
         RELEASE_APP_PRIVATE_KEY: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
   ```

**Install the App before the secrets reach a repository.** Minting a token for a
repository the App is not installed on FAILS, and the empty-secret guard cannot
catch that — the secret is present, the installation is not. Either install
everywhere first, or scope the organisation secrets to the installed set.

**`contents: read` at the workflow level stays.** The App token is not
`GITHUB_TOKEN`, so that block does not constrain it. That is the point rather
than a loophole: a tag pushed with a `contents: write` `GITHUB_TOKEN` triggers no
further workflow, so `ci-release` would never fire.

## They detect what a repository is

Nothing is configured per repository. `Cargo.toml` means the cargo stages run,
`buf.yaml` means buf, `chart/` means a chart is published, `Containerfile` means an
image is. `.github/test-models/manifest` means the `test` job fetches the
pinned test models it names, checks each with `sha256sum -c`, caches them by
the manifest's digest and exports each `*_TEST_MODEL_DIR*` variable to
`cargo test` (recall P13, ADR-1659).

The repositories are not uniform — most are Rust services, but `proto` has no
cargo at all, `docs` is prose, `deploy` and `argocd` are manifests. A flag per
repository kind would be a second configuration surface that drifts from the
first. **What detection buys is that adding the eleventh Rust module requires no
thought about CI at all.**

**Detection narrates.** Every run writes what it found and what it skipped to the
job summary. Silent magic is unmaintainable; a repository whose CI mysteriously
does nothing is the failure this guards against.

## Using it

```yaml
# .github/workflows/ci.yml in any repository
name: ci
on:
  pull_request:
  push:
    tags: ["v*"]

jobs:
  pr:
    if: github.event_name == 'pull_request'
    uses: yadgarhq/actions/.github/workflows/ci-pr.yaml@main

  release:
    if: startsWith(github.ref, 'refs/tags/v')
    uses: yadgarhq/actions/.github/workflows/ci-release.yaml@main
    with:
      version: ${{ github.ref_name }}
```

Require the **`ci-pr`** check in the repository's ruleset. It is a single name
that reports for every repository regardless of which stages actually ran —
without it, a repository with no `Cargo.toml` would have a required check that
never reports and pull requests that block forever.

## Third-party actions are pinned by SHA

Every `uses:` of an action outside this organisation names a **commit SHA**, with
the human-readable version in a trailing comment. A tag is a pointer the upstream
owner can move, so `@v4` is a promise about intent rather than about bytes — and
these workflows run in every repository in the organisation with `packages:
write` and an OIDC identity. That is the wrong place to accept a moving target.

The same reasoning D61 applies to container images, applied to CI: **the pin must
name what runs, not what it was called.**

One consequence worth knowing: `dtolnay/rust-toolchain` normally selects its
toolchain from the ref name (`@stable`). Pinned by SHA that information is gone,
so the toolchain is passed explicitly. Silently losing it would have meant CI
running whatever toolchain the action defaults to.

Upgrades are deliberate: resolve the new release to a SHA, update the pin and the
comment together.

## Callers track `@main`

A fix to a shared workflow reaches every repository the moment it merges, with
nothing to remember afterwards.

A moving version tag was tried first and dropped. If the discipline is "move
`v1` after every green merge" then the tag is ceremony rather than safety —
`@main` with extra steps — and it carries its own failure: fix a bug, forget to
move the tag, and the fix ships to nobody. The `@v1` form is worth its cost only
when consumers genuinely need to stay behind, which none here do.

**What makes this safe is not a tag.** It is that this repository tests its own
workflows and protects `main`, so a broken change cannot merge. That is the
handbrake; a version tag was only ever a proxy for it, and a worse one.

Third-party actions inside these workflows stay pinned by SHA. That is a
different trust decision: those tags belong to somebody else and can move without
warning, while `main` here is ours and gated.

**pre-commit is the exception, and it has to be.** `rev:` is cached at first
install and never re-resolved — _"mutable references are never updated after
first install and are not supported"_ — so a moving ref there silently freezes
each machine at whatever it meant the day it first ran, with two developers on
different hook versions while both files read the same. Hooks pin an immutable
tag and bump with `pre-commit autoupdate`.

## Base images

Two, published from `containers/` (D63):

| Image                         | Contains                                              | Ships?                                       |
| ----------------------------- | ----------------------------------------------------- | -------------------------------------------- |
| `ghcr.io/yadgarhq/rust-build` | pinned toolchain, musl target, `cargo-chef`, `protoc` | no — build stage only, ~1.9 GB and discarded |
| `ghcr.io/yadgarhq/runtime`    | distroless static, non-root, CA certs                 | yes — **3.2 MB**                             |

```containerfile
FROM ghcr.io/yadgarhq/rust-build:latest AS build
COPY . .
RUN cargo build --release --target x86_64-unknown-linux-musl --bin <service>

FROM ghcr.io/yadgarhq/runtime:latest
COPY --from=build /app/target/x86_64-unknown-linux-musl/release/<service> /<service>
ENTRYPOINT ["/<service>"]
```

**`:latest`, and that is deliberate.** A toolchain bump must not mean editing
sixty-odd `Containerfile`s — the same reasoning that has workflow callers track
`@main`. A dated `:YYYY.MM.DD` tag is published alongside for anyone who needs to
reproduce an old build.

What floats is the build _input_. The output stays pinned: D61 has the parent
chart reference each service image by **digest**, so a release names exactly what
runs regardless of which base produced it.

**`runtime` exists to mirror upstream, and that is its whole job.** D61 promises
adopters that a digest a release names is never deleted, and that promise cannot
be kept while a link in the chain belongs to somebody else — this project has
already been on the receiving end of exactly that. It also removes a second
registry from every adopter's build: `gcr.io` is read once, here, and nothing
downstream touches it.

Rebuilt weekly. An image published once and never rebuilt accumulates every CVE
fixed since.

## Operand images

Images the estate runs as a third-party server, not as a yadgar service. They
live in `containers/` beside the base images but are not bases, and each has
its own workflow and scan policy.

| Image                              | Contains                                                                                  | Used by                                                                                                                |
| ---------------------------------- | ----------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `ghcr.io/yadgarhq/cnpg-postgresql` | CloudNativePG `17.x-standard-trixie` (pgvector in the base) plus pg_textsearch (ADR-1638) | memory-db and wiki-db CNPG clusters; the ci-pr `test` job's PostgreSQL (`YADGAR_TEST_PG_DSN`); later the fleet test DB |

`cnpg-postgresql` needs `shared_preload_libraries = 'pg_textsearch'`, and both
extensions need a superuser to create (neither control file says `trusted`).
`containers/cnpg-postgresql/test.sh <image>` boots it that way and runs one
BM25 and one vector query. CNPG reads the PostgreSQL major version from the
image tag, so a Cluster references it as `cnpg-postgresql:<MM.mm>-…@sha256:…`,
never by digest or `:latest` alone. It has no docker-library entrypoint (no
`POSTGRES_PASSWORD`, no auto-initdb), so a CI service container needs a start
shim before it can use it.

## Shared hooks

`package.json` is not decoration. pre-commit's `node` language asserts a
`package.json` exists in the hooks repository and fails with a bare
`AssertionError` if it does not — no message, no mention of the file. Deleting it
breaks every repository's prettier hook with an error that names nothing.

`.pre-commit-hooks.yaml` publishes the hooks each repository was otherwise
copying:

```yaml
- repo: https://github.com/yadgarhq/actions
  rev: v1.0.0 # immutable — see "Callers track @main" on why hooks differ
  hooks:
    - id: cargo-fmt
    - id: cargo-clippy
    - id: cargo-deny
    - id: gitleaks
```

## Merge-time feedback for an adopting organisation (ADR-0705)

`seed-declaration.yaml` and the `seed-no-ask-prompt` / `seed-front-matter` hooks
are the only things published here whose intended consumer is **outside** this
organisation. An organisation's own GitOps repository declares its org and team
prompts, wiki pages and memories (D34, D36); this pair tells it about a bad
declaration at commit or merge time.

They are **optional, and that is the decision rather than an oversight.**
ADR-0705 moved the real gates server-side — the seeder and the chart refuse
invalid front-matter, an invalid schema and any `prompts/ask/` definition
unconditionally — and rejected requiring an organisation to reference upstream CI
"because the reference is deletable and upstream cannot detect its absence, so the
D33 guarantee would end at the first organisation that removed it". Deleting this
pair costs an organisation the early warning and costs the installation nothing.

Two of rule 3's three refusals are implemented. The third, an invalid values
schema, is **not** — and not because the schema is missing. Measured against
`yadgarhq/config@main` on 2026-09-19: `chart/values.schema.json` exists and the
chart is anonymously pullable from `oci://ghcr.io/yadgarhq/charts/config`. That
schema is **closed and empty** (`additionalProperties: false` over
`properties: {}`), because the chart reads no Helm values at all — every knob
lives in `chart/config/<service>.yaml`. Checking against it would refuse every key
in an organisation's values file, under a rule the schema's own `$comment` calls
provisional. helm enforces it at sync either way, and it can never live in a
stdlib-only `language: script` hook. The seam names its unblocking condition inside
`seed-declaration.yaml`: a non-empty `properties`.

An adopting organisation pins a tag rather than `@main` — it is a stranger to this
repository's release cadence and should choose when it takes a new version.
`vX.Y.Z` below is a placeholder: use the first release tag that carries the file,
not a number copied from here.

```yaml
jobs:
  declaration:
    uses: yadgarhq/actions/.github/workflows/seed-declaration.yaml@vX.Y.Z
    with:
      content-root: .
```

## The parent chart's pin, published and wired to nothing (ADR-0722)

`scripts/parent_pin.py` rewrites ONE module's `version:` in a parent chart's
`dependencies:` block and derives the parent's own next version. ADR-0722 rules
that the release publishing a module chart also cuts a new parent version, so the
newest published parent always pins the newest released module set.

**No workflow calls it, deliberately.** `yadgarhq/chart` does not exist,
`ghcr.io/yadgarhq/charts/yadgar` has no tags, and whether creating that
repository needs the operator's ADR-0574 per-module confirmation is unanswered.
Publishing a mechanism and adopting it are separate acts (ADR-0607); wiring this
into `ci-release.yaml` now would add a path nothing exercises to a workflow
eighteen repositories consume at `@main`.

**The comparison is the reason it is a file rather than three `yq` lines.** It
refuses to write a version that is not strictly greater than the one pinned,
compared as integers, naming both numbers. ADR-0690: a lexical ordering of the
same tags produced nineteen downgrade pull requests titled "bump", and a lexical
maximum of `gateway`'s 74 published chart tags answers `0.9.9` where the
semver-greatest is `0.9.48`. A pin written that way is a downgrade that
publishes, resolves and reports nothing. The parent's own number is read off
`next_version.compute`, so the estate's pre-1.0 ladder has one home.

```
python3 scripts/parent_pin.py chart/Chart.yaml gateway 0.9.49 $(git tag --list 'v*')
```

## Why org rulesets are not used

They require GitHub Team. Verified 2026-08-30: `orgs/yadgarhq/rulesets` returns
403, _"Upgrade to GitHub Team to enable this feature"_, while repository rulesets
work on public repositories. Reusable workflows are free and carry the larger
half; **requiring** the check is a per-repository ruleset, scripted from here
rather than applied by hand. D38 originally claimed both and has been corrected.

## Status

Early. The workflows are written but **not yet exercised end to end**, and D62
requires this repository to carry tests of its own — a bug here reaches every
repository, and nothing else in the design would catch it.
