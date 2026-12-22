# AsciiWall Community Wallpaper Library (`Astraive/asciiwall-library`)

**Repository status: L0 foundation.** This repository establishes governance, contributor and reviewer intake contracts, an executable license policy, a reviewed engine pin with a fail-closed verifier, receipt-checked draft recipes, local read-only validation scripts with a unit suite, and library engineering documentation. **No generated wallpaper packages (`.asciiwall`), published media assets, embedded fonts, static catalogs (`catalog.json`), detached signatures (`catalog.sig`), or release artifacts exist yet.**

`Astraive/asciiwall-library` is the companion community wallpaper recipe and static catalog repository for [AsciiWall](https://github.com/Astraive/asciiwall). It does not fork the Rust conversion engine or ship an independent runtime backend.

## Architecture and Ownership Separation

Per [ADR 0004 - Offline core and static community library](https://github.com/Astraive/asciiwall/blob/main/docs/decisions/0004-offline-core-and-static-library.md) and [The asciiwall-library repository](https://github.com/Astraive/asciiwall/blob/main/docs/library/repository-structure.md):

- **`Astraive/asciiwall` owns** the Rust engine, image/video conversion algorithms, scene runtime, `.asciiwall` packer/validator/importer (`package pack`, `package validate`, `bake`), manifest/scene schemas, and native desktop application.
- **`Astraive/asciiwall-library` owns** community wallpaper recipes (`wallpapers/<slug>/`), per-asset rights and attribution ledgers, digest-pinned asset lockfiles, static collection descriptors, static catalog metadata (`catalog.json` + detached `catalog.sig`), and curation/release tooling.
- **Offline-first, backend-free distribution:** core AsciiWall import, conversion, playback, editing, and local search operate completely offline. Optional online catalog access is off by default and consumes static JSON plus detached signatures over explicit HTTPS origins — never user accounts, database servers, analytics endpoints, or remote runtime APIs.
- **Local-only authoring works independently:** creators can author and import private local `.asciiwall` packages directly in AsciiWall without submitting them to this curated repository.

## Licensing Boundary

- **Repository files (`LICENSE`):** scripts, policies, templates, schemas, and documentation authored in this repository are licensed under the [MIT License](LICENSE).
- **Submitted artwork, media, fonts, and previews:** future wallpaper recipes, source photographs or videos, fonts, audio, and static preview renders carry **their own explicit per-asset licenses and attribution ledgers** ([docs/licensing-and-review.md](docs/licensing-and-review.md)). The repository's MIT license does **not** automatically relicense third-party artwork or bundled media.

## Starter Collection Briefs vs. Actual Assets

The upstream specification defines **36 proposed original recipe briefs** in [Starter wallpaper catalog and recipe briefs](https://github.com/Astraive/asciiwall/blob/main/docs/library/starter-wallpaper-catalog.md):

- **20 v1 procedural scene candidates** (`matrix-rain` through `slow-tide`) expressed with proposed draft-v1 built-in scene nodes
- **8 rights-cleared media candidates** (`mountain-study` through `ink-loop`) requiring authorized source media
- **8 later-capability candidates** (`lorenz-attractor` through `day-night-field`) blocked on future upstream engine generators/signals

Those 36 rows are **design briefs only**, not published wallpapers, downloaded media, or measured performance results. See [docs/roadmap.md](docs/roadmap.md) for the complete disposition matrix and `L0`–`L4` milestones.

## Repository Layout

### Tracked Today (Foundation Baseline)

- `README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `GOVERNANCE.md`, `CHANGELOG.md`, `LICENSE` — policies, licensing boundaries, and governance
- `.editorconfig`, `.gitattributes`, `.gitignore` — cross-platform LF/UTF-8 formatting and defensive ignore rules
- `.github/` — issue forms, default & art PR templates, `CODEOWNERS`, release notes config, weekly Actions Dependabot, and least-privileged SHA-pinned CI workflows
- `.githooks/` — opt-in local `pre-commit` and `commit-msg` hooks plus `.githooks/install.ps1`
- `scripts/` — standalone stdlib checkers: `check-repository.py`, `check-recipe.py` (draft recipes and intake rejection codes), `verify-engine.py` (reviewed engine pin), `check-license-policy.py` (license decision table), `check-gate-signoff.py` (milestone gate records), `validate-catalog.py` and `catalog-signature.py` (static catalog structure, semantics and detached signatures), `app-conformance.py` (replays the catalog corpora through the pinned application verifier), `check-attribution.py` (per-asset rights ledgers), `resolve-assets.py` (digest-pinned asset resolution), `refresh-receipt.py` (regenerates draft receipts from a pinned engine run), `generate-still-media.py` and `still-harness.py` (reproducible original still-image sources and the pinned-engine still harness), `build-engine.py` (reproducible build of the pinned packer), `build-library.py` (pinned-engine package builds and ArtifactReceipts), `build-catalog.py` (receipt-derived catalogs and trusted reverification), `check-collections.py` and `search-catalog.py` (collections and offline search), `build-offline-kit.py` (v1 offline kits), `build-offline-bundle.py` (optional offline collection bundle index and importer handoff), `check-rights-disputes.py` (rights dispute records and hash-chained takedown audit trail), `conformance-run.py` (Windows source-kind and package/catalog conformance through the pinned engine CLI), `publish-library.py` (reviewed immutable publication, signing in the protected environment and the nonproduction release rehearsal), `release-candidate.py` (library 1.0 candidate bill of materials and evidence bundle), `check-future-features.py` (the readiness matrix for the eight later-capability recipes, all blocked at the pinned engine; [docs/future-recipe-capabilities.md](docs/future-recipe-capabilities.md)), `maintenance-cycle.py` (engine pin refresh, offline rechecks, double rebuild and cycle records), `bounded-run.py` (bounded subprocesses), `check-conventions.py`, `check-powershell.ps1`
- `schemas/engine-schema-lock.json` — the reviewed `Astraive/asciiwall` engine pin: source commit, version, schema digests, executable digests and packer interface status (`LIB-002`)
- `licenses/repository-metadata-license.txt` — the metadata license, which never relicenses assets (`LLEG-001`)
- `tests/` — stdlib unit suite plus `catalog-fixtures/engine-pin/` and `license-fixtures/policy/`
- `reviews/gates/L0/signoff.json` — the `LQA-L0` gate evidence record (blocked until a named reviewer signs)
- `collections/`, `catalog/` — ownership notes only; every other file there fails closed
- `wallpapers/<slug>/` — receipt-checked draft recipes (currently `event-horizon`)
- `docs/` — independent library planning, layout and ownership, authoring and intake, license policy, quality, licensing/moderation, and release documentation

### Planned Structure (Blocked Pending Pinned Engine and Reviewed Assets)

Once the pinned engine's `package pack`, `package validate` and `bake` pass library conformance and the `L1` prerequisites land (`LIB-003`, `LIB-004`, `LLEG-002`, `CAT-001`..`CAT-005`), the repository will host collection descriptors, build/catalog scripts, and static release outputs outside ordinary Git history. The full path and ownership contract is [docs/repository-layout.md](docs/repository-layout.md). New art/package inputs added before those validation gates exist **fail closed** in CI rather than passing unvalidated; the only exception is a draft recipe under `wallpapers/<slug>/` that matches an engine receipt (see [quality requirements](docs/quality-requirements.md#draft-recipe-intake-ast-039)), currently `wallpapers/event-horizon/`.

## Local Documentation (`docs/`)

| Document | Purpose |
| --- | --- |
| [docs/development-plan.md](docs/development-plan.md) | Ownership boundaries, `L0`–`L4` workstreams, cross-repo blockers, and external backlog layout |
| [docs/roadmap.md](docs/roadmap.md) | Milestones `L0`–`L4`, gates `LQA-L0`–`LQA-L4`, and the 36 recipe-brief dispositions |
| [docs/repository-layout.md](docs/repository-layout.md) | Path and ownership table: author input, generated artifacts, policies, upstream engine contracts |
| [docs/authoring-guide.md](docs/authoring-guide.md) | Contributor and reviewer intake: local-only path, local flow, required evidence, rejection codes, routing |
| [docs/license-policy.md](docs/license-policy.md) | Rights layers and the compatible-license decision table with fixtures |
| [docs/package-authoring.md](docs/package-authoring.md) | Recipe layout, build inputs vs. strict manifests, portable paths, and presets |
| [docs/quality-requirements.md](docs/quality-requirements.md) | Current CI checks, fail-closed missing-engine rules, hard budgets, and hardware evidence |
| [docs/licensing-and-review.md](docs/licensing-and-review.md) | Separate rights layers, asset ledgers, human curation, moderation, and takedowns |
| [docs/ci-and-release.md](docs/ci-and-release.md) | Secretless pull-request CI, bounded builds, source-kind matrix, adversarial fixtures and the environment-gated trusted release (`LQA-001`) |
| [docs/release-process.md](docs/release-process.md) | Immutable releases, static catalog schema, Ed25519 signature profile, and key custody |
| [docs/catalog-format.md](docs/catalog-format.md) | Closed draft catalog schema, bounded semantic validation, curated origin policy, application conformance, collections and offline search (`CAT-001`, `CAT-002`, `CAT-004`) |
| [docs/distribution-policy.md](docs/distribution-policy.md) | Static release hosting, consent display metadata, download rules and the v1 offline kit (`LREL-002`) |
| [docs/offline-bundle.md](docs/offline-bundle.md) | Optional offline collection bundle index 1.0, safe relative paths and the importer handoff (`LREL-005`) |
| [docs/takedown-process.md](docs/takedown-process.md) | Rights disputes, confidential evidence, hash-chained takedown records and catalog withholding (`LLEG-004`) |
| [docs/conformance-matrix.md](docs/conformance-matrix.md) | Source-kind, malformed-package, clean-import and signed-catalog conformance on Windows, and what keeps the format freeze open (`LQA-004`) |
| [docs/release-runbook.md](docs/release-runbook.md) | Reviewed immutable publishing, signing inside the protected environment, the nonproduction rehearsal and the maintainer decisions before the first production release (`LREL-001`) |
| [docs/releases/1-0-checklist.md](docs/releases/1-0-checklist.md) | Library 1.0 candidate audit: gate evidence, candidate packages and the open blockers with their owners (`LREL-004`) |
| [docs/releases/1-0-changelog.md](docs/releases/1-0-changelog.md) | Draft 1.0 candidate release notes; nothing is downloadable until a reviewed, signed release is published |
| [docs/maintenance-runbook.md](docs/maintenance-runbook.md) | Maintenance cycles: pin refresh, asset/rights/provenance rechecks, deterministic rebuilds, pixel-change decisions, metadata renewal and accountable roles (`LREL-006`) |
| [docs/signing-profile.md](docs/signing-profile.md) | Exact-byte detached `ed25519` catalog signatures, rollback and expiry semantics, and shared vectors (`CAT-005`) |

## Upstream Reference Specifications (`Astraive/asciiwall`)

Authoritative design specifications live in the main application repository on `main`:

- **Library specifications:** [repository-structure](https://github.com/Astraive/asciiwall/blob/main/docs/library/repository-structure.md), [starter-wallpaper-catalog](https://github.com/Astraive/asciiwall/blob/main/docs/library/starter-wallpaper-catalog.md), [catalog-and-index-schema](https://github.com/Astraive/asciiwall/blob/main/docs/library/catalog-and-index-schema.md), [licensing-and-attribution](https://github.com/Astraive/asciiwall/blob/main/docs/library/licensing-and-attribution.md), [contribution-and-review](https://github.com/Astraive/asciiwall/blob/main/docs/library/contribution-and-review.md), [release-pipeline-and-distribution](https://github.com/Astraive/asciiwall/blob/main/docs/library/release-pipeline-and-distribution.md)
- **Package format contracts:** [format-specification](https://github.com/Astraive/asciiwall/blob/main/docs/package/format-specification.md), [manifest-schema](https://github.com/Astraive/asciiwall/blob/main/docs/package/manifest-schema.md), [scene-schema](https://github.com/Astraive/asciiwall/blob/main/docs/package/scene-schema.md), [import-and-validation](https://github.com/Astraive/asciiwall/blob/main/docs/package/import-and-validation.md), [export-and-reproducibility](https://github.com/Astraive/asciiwall/blob/main/docs/package/export-and-reproducibility.md), [compatibility-and-migrations](https://github.com/Astraive/asciiwall/blob/main/docs/package/compatibility-and-migrations.md), [examples-and-test-vectors](https://github.com/Astraive/asciiwall/blob/main/docs/package/examples-and-test-vectors.md)
- **Security & contributor workflow:** [threat-model](https://github.com/Astraive/asciiwall/blob/main/docs/security/threat-model.md), [untrusted-media-and-packages](https://github.com/Astraive/asciiwall/blob/main/docs/security/untrusted-media-and-packages.md), [supply-chain-and-updates](https://github.com/Astraive/asciiwall/blob/main/docs/security/supply-chain-and-updates.md), [privacy-and-network-policy](https://github.com/Astraive/asciiwall/blob/main/docs/security/privacy-and-network-policy.md), [plugin-and-shader-policy](https://github.com/Astraive/asciiwall/blob/main/docs/security/plugin-and-shader-policy.md), [contributor-workflow](https://github.com/Astraive/asciiwall/blob/main/docs/delivery/contributor-workflow.md)

## Local Backlog Workspace vs. Fresh-Clone CI

Detailed planning tickets (`78` library items across `L0`–`L4`, including `1` roadmap `LIB-ROADMAP-001`, `7` epics, `65` tasks, and `5` gates `LQA-L0`–`LQA-L4`) live **externally** in a local workspace sibling directory `../.issues/` outside both Git repositories (`0` GitHub issues have been published). That external folder is never committed, pushed, or linked as a GitHub URL, and fresh-clone CI in `asciiwall-library` never depends on `../.issues/` or a sibling `../asciiwall/` checkout.

When both sibling checkouts and the external workspace exist locally on a maintainer machine, read-only cross-repo backlog validation runs from `../asciiwall`:

```sh
python ../asciiwall/scripts/validate-backlog.py --backlog-root ../.issues --source-root ../asciiwall
```

## Current Runnable Verification Commands

Run these standalone checks locally from the `asciiwall-library` root:

```sh
python scripts/check-repository.py
python -m unittest discover -s tests -p "test_*.py"
python scripts/verify-engine.py --engine-checkout ../asciiwall
python scripts/check-conventions.py --title "docs(library): document repository foundation [LIB-001]"
pwsh -NoProfile -File scripts/check-powershell.ps1
```

Opt in to local Git hooks (configures repository-local `core.hooksPath` only):

```powershell
pwsh -NoProfile -File .githooks/install.ps1
```
