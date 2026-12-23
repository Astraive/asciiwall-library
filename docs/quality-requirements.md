# Quality Requirements and CI Validation Gates

This document defines what CI checks run **today** on the repository foundation, why package/catalog/preview gates fail closed when prerequisites are missing, and what automated + manual evidence is required across milestones `L0`–`L4`.

## 1. Current Runnable Repository CI (Foundation Baseline)

On a fresh clone with **zero secrets** and **zero dependency on external `../.issues/` or sibling `../asciiwall/`**, CI runs two workflows with `permissions: contents: read` (plus `security-events: write` only for CodeQL):

| Check Context | Workflow / Script | What It Actually Verifies Today |
| --- | --- | --- |
| `Repository quality` | `.github/workflows/repository-checks.yml` (`scripts/check-repository.py`, `scripts/check-recipe.py`, `scripts/verify-engine.py`, `scripts/check-license-policy.py`, `scripts/check-gate-signoff.py`, the `tests/` unit suite, `ruby -ryaml`, `scripts/check-powershell.ps1`, `scripts/check-conventions.py`) | Standalone stdlib check of UTF-8 without BOM, LF line endings, balanced Markdown code fences, valid local links and heading anchors, kebab-case `docs/*.md` filenames, strict duplicate-key-free JSON parsing, YAML syntax across `.github/**/*.{yml,yaml}`, SHA-pinned workflow hygiene (no `pull_request_target`, least privilege, `timeout-minutes`, no inline PR expression injection), PowerShell AST parsing (`Parser::ParseFile` without executing scripts), PR title/body/commit `Co-authored-by` checks (re-triggered on `pull_request` `edited`), and **fail-closed rejection** of premature art/package/catalog inputs. |
| `Python security analysis` | `.github/workflows/security-analysis.yml` (CodeQL `python`, `+security-extended`) | Static security scanning across tracked Python repository tooling. |

**Automatic dependency PRs:** Weekly `.github/dependabot.yml` covers `github-actions` only. Dependabot cannot add `[TICKET-ID]` to PR titles automatically; no bot exemption exists, so maintainers triage and rename dependency PR titles to `type(scope): subject [TICKET-ID]` (for example `ci(deps): bump actions/checkout [LREL-006]`) before merge.

## 2. Fail-Closed Policy for Premature Art, Package, or Catalog Inputs

Automated package building (`LIB-003`), preview baking (`LQA-002`), asset lock verification (`LIB-004`), rights ledger validation (`LLEG-002`), duplicate detection (`LQA-003`), and catalog validation (`CAT-001`–`CAT-005`) require pinned AsciiWall engine binaries (`package pack`, `package validate`, `bake`) and reviewed `schemas/engine-schema-lock.json` contracts from `Astraive/asciiwall`.

- **No empty release workflow:** this repository intentionally omits release/publish workflows until those binaries and signing key custody exist.
- **No skipped-green passes:** `scripts/check-repository.py` rejects files under `wallpapers/`, `catalog/` and `packages/`, and files with the extensions `.asciiwall` / `.ascii-clip`. There are three exceptions: receipt-verified draft recipes (below), collection descriptors that `scripts/check-collections.py` resolves to those recipes, and the two ownership notes `collections/README.md` and `catalog/README.md`. Packages, ArtifactReceipts, catalogs and signatures are release outputs of `scripts/build-library.py`, `scripts/build-catalog.py` and the trusted release workflow. They are never committed, so file presence in Git is never acceptance.

### Draft Recipe Intake (`AST-039`)

A `wallpapers/<slug>/` directory is admitted only as a **draft recipe** (authoring input, never a package, catalog entry or release) and only when `scripts/check-recipe.py` (stdlib, read-only, executes nothing) passes for it. Any failure fails the whole gate; `collections/`, `catalog/`, `packages/` and any `.asciiwall` / `.ascii-clip` file stay fail-closed. The check requires:

- the closed draft layout (`manifest-source.json`, `scene.json`, `assets.lock.json`, `attribution.md`, `rights.json`, `recipe.json`, `engine-receipt.json`, `preview.png`, `fallback.png`, optional `preview-portrait.png`, `presets/*.json` including `low-power` and `reduced-motion`, `licenses/*.txt`) with portable lowercase paths;
- a complete `rights.json` ledger ([licensing and review](licensing-and-review.md#per-asset-provenance-ledger-and-privacy-lleg-002)) and a `recipe.json` whose presets, preview parameters and resource observations meet the [authoring contract](package-authoring.md#recipe-metadata-recipejson-ast-037);
- strict JSON; a `manifest-source.json` that omits computed `sha256`/`size`, declares every scene, preview and license file as a same-license asset and requires no platform capability;
- known scene node kinds at the scene version and engine feature they need (for example `event-horizon` needs scene `1.1` and `scene-event-horizon-v1`, `event-horizon-v2` needs scene `1.2` and `scene-event-horizon-v2`), with in-range parameters and cross-field rules;
- bounded, complete PNG previews; an `assets.lock.json` that passes the `LIB-004` lock checks without network access (procedural recipes lock nothing); an `attribution.md` naming every file;
- an `engine-receipt.json` pinning the 40-hex `Astraive/asciiwall` commit whose own validator (`cargo run -p ascii-package --example validate_recipe`) passed and whose engine rendered every preview, plus the SHA-256 and size of every other recipe file, which must match the committed bytes exactly;
- for still-image recipes (`source.kind: image`, `AST-021`–`AST-023`), `assets/<slug>.png` and its `media-source.json` generator record in place of `scene.json` (the record's output digest must name the committed bytes, and `generate-still-media.py check` must regenerate them), presets every one of which the pinned-engine still harness maps exactly, and a receipt whose harness digest is the committed `scripts/engine-harness/still_preview.rs` and whose pinned packer packed and validated the recipe and each preset.

Intake safety failures carry stable `R-...` codes with their remediation (hidden scripts, binaries, shaders, nested archives, font files, creator-local paths, remote loaders, code-bearing keys, permission settings, required capabilities and licenses outside the [license policy](license-policy.md)); see the [authoring guide](authoring-guide.md#rejection-reasons).

This binds committed bytes to a recorded engine run; it does not re-run the engine, pack, sign or curate. Draft recipes remain unpublished until `LIB-002`/`LIB-003`/`PKG-010` packing, `LLEG-002` rights validation, `CAT-*` catalogs and `LQA-002` reference-hardware measurements exist.

### Engine Pin Verification (`LIB-002`)

`schemas/engine-schema-lock.json` is the only engine authority. `scripts/check-repository.py` validates its closed structure on every run. `python scripts/verify-engine.py --engine-checkout <asciiwall>` reads the pinned manifest and scene schemas from git objects at the pinned commit (ignoring the working tree, replace refs and `GIT_*` redirection) and checks size, SHA-256 and git blob id. `--engine-bin <exe> --probe-interfaces` hashes a built CLI against the reviewed per-target digest before starting it. Branch, tag, URL, path and commit overrides on the command line or in `ASCIIWALL_ENGINE_*` variables are rejected (`E-PIN-OVERRIDE`). `--require-interface` fails unless the lock marks that interface `conformant`. The `LIB-003` conformance run marked `package pack` and `package validate` conformant. `bake` is `conformant` for the `ascii-clip` writer only (`LQA-004`, built-in `builtin-mono` face since `dc4f5932`); `bake --format video` has no WebM encoder and FFmpeg is not available to library builds, so the `video` and `rendered-video` source kinds stay blocked. `python scripts/build-engine.py --engine-checkout <asciiwall> --check` reproduces the reviewed executable byte for byte. A pin changes only through a reviewed maintenance change that records passing compatibility results.

### Unit Suite and Gate Records

`python -m unittest discover -s tests -p "test_*.py"` runs the stdlib suite for the recipe gate, intake codes, engine pin, license policy and gate records in CI and in the opt-in pre-commit hook. `scripts/check-gate-signoff.py` keeps `reviews/gates/<milestone>/signoff.json` honest. A gate can be `approved` only with a named reviewer, an exact candidate revision, complete evidence for every hard blocker and file digests that still match.

## 3. Hard Format and Resource Budgets (L1–L3 Gates)

Per [Format specification](https://github.com/Astraive/asciiwall/blob/main/docs/package/format-specification.md) and `LQA-002`, library gates enforce budgets at or below upstream ceilings:

| Resource | Hard v1 Ceiling | Enforcement Rule |
| --- | ---: | --- |
| Compressed `.asciiwall` archive | `1,073,741,824` bytes (`1 GiB`) | Checked by streamed count, not header claims alone |
| Total expanded file bytes | `2,147,483,648` bytes (`2 GiB`) | Reject bombs and cancel/clean staging on breach |
| Total ZIP entries | `4,096` entries | Includes manifest, assets, and optional dirs |
| Single ordinary asset | `1,073,741,824` bytes (`1 GiB`) | Large media stays in release assets, never Git history |
| `manifest.json` | `1,048,576` bytes (`1 MiB`) | Reject duplicate JSON keys and unknown fields |
| `scene.json` | `4,194,304` bytes (`4 MiB`) | `<= 128` nodes, `<= 256` edges, acyclic DAG |
| Embedded font asset | `16,777,216` bytes (`16 MiB`) | Redistribution license & `package-font` binding required |
| Static preview (`preview.png` / `fallback.png`) | `8,388,608` bytes (`8 MiB`) | Bounded render dimensions verified against declaration |
| JSON nesting depth | `32` levels | Enforced pre-semantic parse |
| Decoded raster asset | `64,000,000` pixels / `256 MiB` buffer | Inspect dimensions before full allocation |
| Static `catalog.json` | `16 MiB` (`16,777,216` bytes), `<= 10,000` entries | Bounded prior to JSON parsing (`CAT-002`) |

## 4. Privilege Separation and Subprocess Isolation (`LQA-001`)

- Untrusted contributor PR workflows run **without** signing keys, release tokens, or write credentials, and must **never** use `pull_request_target` with untrusted PR checkouts. `scripts/check-repository.py` refuses `pull_request_target`, `workflow_run`, `secrets.*` other than `GITHUB_TOKEN`, `secrets: inherit` and deployment environments in pull-request workflows, PR-head checkouts by ref, checkouts that persist credentials, write permissions outside the environment-gated release job, unpinned actions and event fields inlined into `run:`. The regression fixtures in `tests/workflow-fixtures/` pin each rule, including the trusted release shape ([workflow policy](ci-and-release.md#workflow-policy)).
- Pinned `asciiwall package pack`, `package validate`, and `bake` subprocesses run inside bounded CPU, memory, and wall-clock limits with playback networking disabled. `scripts/bounded-run.py` is the only way library tools start another program. It uses no shell and enforces a wall-clock timeout and a combined output cap. On Windows it starts the child suspended inside a Job Object with process and job memory limits, an active-process cap and kill-on-close. On POSIX it applies `RLIMIT_AS` and `RLIMIT_CPU` and runs the child in its own session. When a limit trips, the whole process tree is killed, and callers write only to temporary paths that they delete on failure (`tests/test_bounded_run.py`).
- A failed thumbnail or decoder timeout is a hard build failure. Untrusted media is never decoded inside the CI controller process: `build-library.py` runs `inspect-media.py --batch` as an isolated bounded worker, and `tests/catalog-fixtures/ci-adversarial/` pins malformed, oversize, timeout, memory, output-flood and forged-reply cases ([CI and trusted release](ci-and-release.md#3-adversarial-fixtures)).
- Trusted publishing runs only from protected, reviewed commits and re-verifies exact artifact SHA-256 digests and provenance independently before signing. `.github/workflows/release.yml` is dispatch-only; its single writing job is gated by the `library-release` environment, and `scripts/release-gate.py` refuses to run without that environment's required reviewers ([CI and trusted release](ci-and-release.md#4-trusted-release)).

## 5. Planned Quality Evidence Matrix (`LQA-002`–`LQA-004`)

1. **Deterministic Builds & Static Previews (`LQA-002`):** Rebuild equivalent packages twice from identical pinned inputs/seeds; confirm identical `.asciiwall` archive bytes where promised; bake portrait and wide static previews (`network` and optional feeds off).
2. **Named Reference Hardware Resource Notes (`LQA-002`):** Record OS build, CPU, GPU/driver, pinned engine/source revision, FPS, cell dimensions, memory/CPU/GPU usage, low-power (`10 FPS`) behavior, and unchanged idle zero-redraw verification (`still-night`). **Never invent performance badges or copy unmeasured budgets as observed numbers.**
3. **Duplicate & Near-Clone Curation (`LQA-003`):** Enforce unique `(id, version)` pairs, deduplicate identical SHA-256 triples, fail on same `(id, version)` differing SHA-256 conflicts, and flag palette-only / near-duplicate variants for human curation so the featured starter set remains small, diverse, and low-power.
4. **Cross-Platform Conformance (`LQA-004`):** Freeze `1.0` compatibility only after real authorized examples of all 5 source kinds (`scene`, `image`, `video`, `ascii-clip`, `rendered-video`), malformed archive/bomb rejection, Windows/macOS/Linux portable path tests, offline clean-machine imports, and `ed25519` signature vectors agree with upstream `PKG-012` conformance.
