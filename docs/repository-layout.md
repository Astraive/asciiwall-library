# Repository Layout and Ownership

This table is the contract for every path in `Astraive/asciiwall-library` (`LIB-001`). Each path has exactly one role:

- **Author input:** written by contributors, reviewed by humans, verified by scripts. Declarative data only.
- **Generated artifact:** produced by the pinned engine or trusted release tooling, never hand-edited. Large artifacts never enter ordinary Git history.
- **Policy:** governance, licensing and review rules owned by maintainers.
- **Upstream engine contract:** owned by `Astraive/asciiwall`. The library pins and verifies reviewed bytes and never forks or re-implements them.
- **Tooling:** stdlib-only scripts that orchestrate checks. They never implement a shadow runtime or conversion algorithm.
- **Test fixture:** controlled positive and negative inputs. They are never release assets.
- **Review record:** evidence and sign-off tied to exact revisions and hashes.

## Path and Ownership Table

| Path | Role | Owner | Validated by | Status |
| --- | --- | --- | --- | --- |
| `wallpapers/<slug>/manifest-source.json` | Author input: build-input descriptor. May omit computed `sha256`/`size`. It is **not** a published `manifest.json` | Contributor, reviewed by maintainers | `scripts/check-recipe.py` | Present (draft recipes) |
| `wallpapers/<slug>/scene.json`, `presets/*.json` | Author input: declarative scene graph and parameter presets | Contributor | `scripts/check-recipe.py`, engine `validate_recipe` at the receipt commit | Present |
| `wallpapers/<slug>/assets.lock.json` | Author input: digest-pinned fetched inputs on approved immutable release origins | Contributor | `scripts/resolve-assets.py` (via `scripts/check-recipe.py`) | Present (procedural recipes lock nothing) |
| `wallpapers/<slug>/rights.json` | Author input: machine-readable per-asset rights ledger | Contributor, reviewed by maintainers | `scripts/check-attribution.py` | Present |
| `wallpapers/<slug>/recipe.json` | Author input: presets, preview bake parameters and resource observations | Contributor | `scripts/check-recipe.py` | Present |
| `wallpapers/<slug>/attribution.md`, `licenses/*.txt` | Author input: per-asset rights ledger and full license texts | Contributor | `scripts/check-recipe.py`, [license policy](license-policy.md) | Present |
| `wallpapers/<slug>/preview.png`, `preview-portrait.png`, `fallback.png` | Generated artifact: static renders from the pinned engine (losslessly re-deflated only) | Pinned engine | Receipt scanline hashes in `scripts/check-recipe.py` | Present |
| `wallpapers/<slug>/engine-receipt.json` | Generated artifact: engine commit, validation report and every file digest | Pinned engine run | `scripts/check-recipe.py` | Present |
| `collections/*.json` | Author input: curated static collections (`CAT-004`) | Maintainers | `scripts/check-collections.py` (via `scripts/check-repository.py`) | Present (`low-power`, `minimal`, `reactive`) |
| `catalog/catalog.json`, `catalog/catalog.sig`, `catalog-receipt.json` | Generated artifact: signed static catalog, produced as release assets by `scripts/build-catalog.py` on trusted release only | Release tooling (`CAT-003`, `LREL-001`) | `scripts/validate-catalog.py`, `scripts/build-catalog.py verify`; never committed | Release asset only (only [catalog/README.md](../catalog/README.md) in Git) |
| `packages/`, `*.asciiwall`, `*.ascii-clip`, `receipts/` | Generated artifact: built packages and ArtifactReceipts from `scripts/build-library.py build`, kept in release assets, never Git | Release tooling (`LIB-003`) | Always rejected in Git | Release asset only |
| `schemas/engine-schema-lock.json` | Upstream engine contract pin: engine commit, version, schema digests, executable digests, interface status | Maintainers via reviewed maintenance change | `scripts/verify-engine.py`, `scripts/check-repository.py` | Present (`LIB-002`) |
| `crates/ascii-package/schemas/*.json` (in `Astraive/asciiwall`) | Upstream engine contract: manifest and scene JSON Schemas | `Astraive/asciiwall` | Digests in the lock | Pinned, not copied |
| `asciiwall` CLI `package pack`, `package validate`, `bake` (in `Astraive/asciiwall`) | Upstream engine contract: packer, validator and preview baker | `Astraive/asciiwall` | Executable digest (reproducible with `scripts/build-engine.py`) and interface status in the lock | Pinned; `package pack` and `package validate` `conformant`, `bake` not used by library builds |
| `licenses/repository-metadata-license.txt` | Policy: license for repository metadata. It never relicenses assets | Maintainers | [license policy](license-policy.md) | Present |
| `README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `GOVERNANCE.md`, `LICENSE`, `docs/` | Policy and documentation | Maintainers | `scripts/check-repository.py` | Present |
| `scripts/` | Tooling: stdlib checkers and verifiers | Maintainers | `tests/` unit suite | Present |
| `tests/catalog-fixtures/` | Test fixture: engine-pin fixtures and the catalog schema, semantic and signature corpora | Maintainers | `tests/test_verify_engine.py`, `tests/test_catalog_validation.py`, `tests/test_catalog_signature.py`, `scripts/app-conformance.py` | Present (`engine-pin/`, `schema/`, `semantic/`, `signature/`) |
| `schemas/catalog.schema.json`, `schemas/approved-origins.json` | Policy: closed draft catalog 1.0 schema and reviewed static artifact origins | Maintainers | `scripts/validate-catalog.py` | Present (draft until `LQA-L1`) |
| `tests/app-conformance/` | Test fixture: Rust harness replaying the catalog corpora through `ascii_library::verify_catalog` | Maintainers | `scripts/app-conformance.py` (maintainer-side, needs the pinned engine checkout) | Present |
| `tests/catalog-fixtures/search/`, `tests/catalog-fixtures/distribution/`, `tests/workflow-fixtures/` | Test fixture: frozen offline search catalog and collections, remote-catalog distribution targets, workflow-policy regressions | Maintainers | `tests/test_collections_search.py`, `tests/test_distribution.py`, `tests/test_repository_gate.py` | Present |
| `tests/catalog-fixtures/offline-bundle/`, `schemas/offline-bundle.schema.json` | Policy and test fixture: offline collection bundle index 1.0 schema and the malformed-bundle conformance corpus (`LREL-005`, [offline bundle](offline-bundle.md)) | Maintainers | `scripts/build-offline-bundle.py`, `tests/test_offline_bundle.py` | Present |
| `tests/catalog-fixtures/rights-disputes/`, `schemas/rights-dispute.schema.json`, `docs/moderation-records/` | Policy, record and test fixture: rights dispute record schema, live case records and the tabletop and invalid corpora (`LLEG-004`, [takedown process](takedown-process.md)) | Maintainers (`rights-reviewer` for decisions) | `scripts/check-rights-disputes.py` (via `scripts/check-repository.py`), `tests/test_rights_disputes.py` | Present (no live case) |
| `tests/license-fixtures/` | Test fixture: license policy decision cases | Maintainers | `scripts/check-license-policy.py` | Present (`policy/`) |
| `reviews/<slug>/<version>.json` | Review record: human curation, accessibility and permission review of one recipe version, bound to its engine receipt (`LCOM-002`, [review policy](review-policy.md)) | Named reviewer; created `pending` by the recipe change | `scripts/check-reviews.py` against `schemas/review-record.schema.json` | Present (`pending`) |
| `reviews/collection-selection.json` | Review record: featured and excluded versions per collection with diversity rationale and reviewed variant exceptions (`LQA-003`) | Maintainers | `scripts/check-duplicates.py` | Present (nothing featured) |
| `schemas/recipe-budgets.json` | Policy: reviewed source, preview, graph, preset and measured budgets beneath the engine ceilings, and the named reference machines (`LQA-002`) | Maintainers | `scripts/check-budgets.py`; measured by `scripts/measure-recipe.py` | Present |
| `reviews/maintenance/cycle-YYYY-MM-DD.json`, `schemas/maintenance-policy.json` | Review record and policy: one maintenance cycle (pin comparison, rechecks, deterministic rebuild, metadata renewal, catalog sequence decision, named accountable roles) and the cadence, roles and dated records it enforces (`LREL-006`, [maintenance runbook](maintenance-runbook.md)) | Maintainers (`pin-steward`, `curator`, `rights-reviewer`, `security-contact`, `release-manager` roles) | `scripts/maintenance-cycle.py check` (via `scripts/check-repository.py`), `tests/test_maintenance_cycle.py` | Present |
| `schemas/future-recipe-readiness.json`, `schemas/future-recipe-readiness.schema.json` | Policy and closed schema: readiness of the eight later-capability recipes against the reviewed engine pin, each capability available (API, version, tests) or unavailable (proof of absence, upstream contract); none advertised (`AST-038`, [future recipe capabilities](future-recipe-capabilities.md)) | Maintainers | `scripts/check-future-features.py` | Present (all eight blocked) |
| `docs/day-night-field-clock-contract.md`, `tests/catalog-fixtures/future-features/day-night-field-clock.json`, `tests/day-night-clock/` | Policy and test fixture: the clock contract the blocked `day-night-field` recipe requires upstream (time-zone selection, DST gap and fold, midnight, clock and zone changes, denied clock, export substitute) and its fixed-instant fixtures, plus a Rust harness that replays them through the pinned `ascii_runtime::schedule` evaluator (`AST-036`) | Maintainers | `scripts/check-day-night-clock.py` (via `scripts/check-repository.py`; `--tzdata` and `--engine-checkout` maintainer-side), `tests/test_day_night_clock.py` | Present (recipe still blocked) |
| `reviews/gates/<milestone>/signoff.json` | Review record: milestone gate evidence and named reviewer | Named reviewer | `scripts/check-gate-signoff.py` | Present (`L0`, blocked until reviewed) |
| `.github/workflows/repository-checks.yml`, `security-analysis.yml` | Tooling: **validation** workflows. They run on untrusted pull requests with `contents: read`, no secrets and no `pull_request_target` | Maintainers | `scripts/check-repository.py` workflow policy | Present |
| `.github/workflows/release*.yml` | Tooling: **release** workflow. Runs only from protected reviewed refs and holds the signing custody | Maintainers (`LREL-001`) | Not created until signing custody exists | Intentionally absent |
| `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE/`, `.github/pull_request_template.md` | Policy: intake templates | Maintainers | `scripts/check-repository.py` YAML/Markdown checks | Present |

## Starter Recipe Changes

A starter recipe change touches only `wallpapers/<slug>/` and `reviews/<slug>/`; its built `receipts/<slug>-<version>.json` and package stay release assets. See the [starter recipe contract](recipe-contract.md), checked by `scripts/check-recipe-scope.py`.

## Boundaries the Layout Enforces

- **No engine fork:** engine algorithms, validators, schemas and runtime stay in `Astraive/asciiwall`. The library consumes reviewed releases through `schemas/engine-schema-lock.json` and never vendors engine source or schema copies.
- **Declarative recipes only:** a fresh tree can host an original procedural recipe with no application source and no executable wallpaper data. `scripts/check-recipe.py` rejects scripts, binaries, shaders, plugins, nested archives, font files, creator-local paths and mixed-case slugs with stable reasons (see the [authoring guide](authoring-guide.md#rejection-reasons)).
- **Build input versus published manifest:** only `manifest-source.json` may omit computed inventory hashes. The pinned packer alone emits the strict `manifest.json`, so a source descriptor is never distributed as a finished package.
- **No large binaries or release claims in Git:** foundation evidence is scripts, fixtures, receipts and documentation. Packages, catalogs and signatures appear only from the trusted release pipeline.
