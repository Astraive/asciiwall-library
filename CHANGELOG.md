# Changelog

All notable changes to `Astraive/asciiwall-library` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and future curated catalog/release tags will follow independent library versioning documented in [docs/release-process.md](docs/release-process.md).

## [Unreleased]

### Added

- Added the AST-038 readiness matrix for the eight later-capability recipes (`schemas/future-recipe-readiness.json` with its closed schema, `scripts/check-future-features.py`, `docs/future-recipe-capabilities.md`, `tests/catalog-fixtures/future-features/`): every needed engine capability at the reviewed pin is available with exact API, version and tests, or unavailable with proof of absence; all eight recipes are blocked and none is advertised.
- Established independent repository foundations (`README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `GOVERNANCE.md`, `CHANGELOG.md`) preserving the root MIT `LICENSE` and `.gitignore`.
- Added `.editorconfig` and `.gitattributes` enforcing UTF-8, LF line endings for source/docs/scripts, and binary attributes for future media/package extensions.
- Added `.github/CODEOWNERS`, `.github/release.yml`, weekly GitHub Actions `.github/dependabot.yml`, default & art PR templates, structured issue forms (`wallpaper-submission`, `bug-report`, `feature-request`, `research-spike`, `qa-evidence`), and least-privileged SHA-pinned workflows (`repository-checks.yml`, `security-analysis.yml`).
- Added opt-in local `.githooks/` (`pre-commit`, `commit-msg`, `install.ps1`, `README.md`) and standalone stdlib validation scripts (`scripts/check-repository.py`, `scripts/check-conventions.py`, `scripts/check-powershell.ps1`) with a fail-closed gate if art/package inputs appear before pinned engine prerequisites.
- Authored independent library documentation under `docs/` (`development-plan.md`, `roadmap.md`, `package-authoring.md`, `quality-requirements.md`, `licensing-and-review.md`, `release-process.md`).

- Added the first draft recipe, `wallpapers/event-horizon/` (`AST-039`): an original, procedurally generated CC0 black-hole scene for the first-party `event-horizon` scene 1.1 extension (`scene-event-horizon-v1`), with calm/intense/low-power/reduced-motion presets, engine-rendered wide/portrait previews and fallback, attribution ledger and CC0 legal text.
- Added `scripts/check-recipe.py` and narrowed the fail-closed art gate in `scripts/check-repository.py` to admit only draft recipes whose files match an `engine-receipt.json` from a pinned `Astraive/asciiwall` commit; collections, catalogs, packages and archives remain fail-closed.
- Moved `wallpapers/event-horizon/` to version `2.0.0` (`AST-040`): scene 1.2 `event-horizon-v2` (`scene-event-horizon-v2`), the ray-traced Event Horizon v2 generator from SCN-013, with v2 presets and previews regenerated from the pinned engine commit; `scripts/check-recipe.py` now also checks scene 1.2 and the `event-horizon-v2` bounds, enums and disk-width rule while keeping the v1 checks.

- Added the L0 foundation contracts (`LIB-001`, `LIB-002`, `LLEG-001`, `LCOM-001`): `docs/repository-layout.md` path/ownership table with `collections/` and `catalog/` ownership notes; `schemas/engine-schema-lock.json` pinning `Astraive/asciiwall` with schema and executable digests, verified by `scripts/verify-engine.py` (git-object reads, override rejection, interface conformance gate, deterministic receipts); `docs/license-policy.md`, `licenses/repository-metadata-license.txt` and `scripts/check-license-policy.py` with decision fixtures; `docs/authoring-guide.md` and stable `R-...` intake rejection codes in `scripts/check-recipe.py`; `scripts/check-gate-signoff.py` with the blocked `reviews/gates/L0/signoff.json`; a stdlib `tests/` unit suite run by CI and the pre-commit hook.

- Documented TypeScript and CSS scene authoring for contributors (`SDK-013`): `docs/package-authoring.md` section 8 describes the `src/` recipe layout, the reproducible rebuild gate and why intake cannot accept scene 1.4 recipes until the engine pin moves, and links the engine's creator guide and reviewer checklist.

- Added rights dispute and hash-based takedown records (`LLEG-004`): `docs/takedown-process.md`, `schemas/rights-dispute.schema.json`, `docs/moderation-records/`, `scripts/check-rights-disputes.py` (hash-chained audit trail, private-proof scan, append-only history check, tabletop replay), the `--rights-disputes` catalog effect in `check-moderation.py next-catalog` and `build-catalog.py build`, fixtures and `reviews/moderation/rights-tabletop-2026-12-15.json`, the public `rights-dispute.yml` issue form (checked against the schema) and the append-only `--base` check on pull requests.

- Added the optional offline collection bundle (`LREL-005`): `docs/offline-bundle.md`, `schemas/offline-bundle.schema.json` (separately versioned `bundle_version` 1.0; the remote catalog schema stays HTTPS-only), `scripts/build-offline-bundle.py` (reproducible build from release receipts and the catalog, verifier, and a staged all-or-nothing handoff to `asciiwall --offline package import`), the malformed-bundle corpus `tests/catalog-fixtures/offline-bundle/cases.json` and `tests/test_offline_bundle.py`. Ordinary multi-file `.asciiwall` import stays the supported v1 path.

- Added the original still-image draft recipes `mountain-study`, `botanical-study` and `city-outline` (`AST-021`–`AST-023`) on the `image/png` source path: CC0 sources generated in-repo by `scripts/generate-still-media.py` from seeded records (`media-source.json`, regenerated by `check-repository.py`), quality/low-power/reduced-motion settings presets, wide/portrait cover previews and a contain fallback rendered by the pinned engine crates through the library still harness (`scripts/engine-harness/still_preview.rs`, `scripts/still-harness.py`), byte-identical pinned packs, rights ledgers, reference-machine measurements and pending review records. `check-recipe.py`, `refresh-receipt.py` and `measure-recipe.py` gained the image-recipe path.

### Not Yet Implemented or Published

- **No curated wallpaper packages (`.asciiwall`), fonts, static `catalog.json` releases, or `catalog.sig` signatures exist yet.** The `event-horizon` draft recipe is unpacked authoring input, not a published package or catalog entry.
- The pinned engine's `package pack`, `package validate` and `bake` are `implemented` but not `conformant` in `schemas/engine-schema-lock.json`, so library builds may not use them until the `LIB-003` conformance run.
- Catalog signing key custody and nonproduction key rotation rehearsals (`LREL-003`) are planned and unconfigured.
