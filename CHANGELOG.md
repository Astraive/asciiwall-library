# Changelog

All notable changes to `Astraive/asciiwall-library` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and future curated catalog/release tags will follow independent library versioning documented in [docs/release-process.md](docs/release-process.md).

## [Unreleased]

### Added

- Established independent repository foundations (`README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `GOVERNANCE.md`, `CHANGELOG.md`) preserving the root MIT `LICENSE` and `.gitignore`.
- Added `.editorconfig` and `.gitattributes` enforcing UTF-8, LF line endings for source/docs/scripts, and binary attributes for future media/package extensions.
- Added `.github/CODEOWNERS`, `.github/release.yml`, weekly GitHub Actions `.github/dependabot.yml`, default & art PR templates, structured issue forms (`wallpaper-submission`, `bug-report`, `feature-request`, `research-spike`, `qa-evidence`), and least-privileged SHA-pinned workflows (`repository-checks.yml`, `security-analysis.yml`).
- Added opt-in local `.githooks/` (`pre-commit`, `commit-msg`, `install.ps1`, `README.md`) and standalone stdlib validation scripts (`scripts/check-repository.py`, `scripts/check-conventions.py`, `scripts/check-powershell.ps1`) with a fail-closed gate if art/package inputs appear before pinned engine prerequisites.
- Authored independent library documentation under `docs/` (`development-plan.md`, `roadmap.md`, `package-authoring.md`, `quality-requirements.md`, `licensing-and-review.md`, `release-process.md`).

- Added the first draft recipe, `wallpapers/event-horizon/` (`AST-039`): an original, procedurally generated CC0 black-hole scene for the first-party `event-horizon` scene 1.1 extension (`scene-event-horizon-v1`), with calm/intense/low-power/reduced-motion presets, engine-rendered wide/portrait previews and fallback, attribution ledger and CC0 legal text.
- Added `scripts/check-recipe.py` and narrowed the fail-closed art gate in `scripts/check-repository.py` to admit only draft recipes whose files match an `engine-receipt.json` from a pinned `Astraive/asciiwall` commit; collections, catalogs, packages and archives remain fail-closed.
- Moved `wallpapers/event-horizon/` to version `2.0.0` (`AST-040`): scene 1.2 `event-horizon-v2` (`scene-event-horizon-v2`), the ray-traced Event Horizon v2 generator from SCN-013, with v2 presets and previews regenerated from the pinned engine commit; `scripts/check-recipe.py` now also checks scene 1.2 and the `event-horizon-v2` bounds, enums and disk-width rule while keeping the v1 checks.

### Not Yet Implemented or Published

- **No curated wallpaper packages (`.asciiwall`), fonts, static `catalog.json` releases, or `catalog.sig` signatures exist yet.** The `event-horizon` draft recipe is unpacked authoring input, not a published package or catalog entry.
- Pinned upstream engine binaries (`package pack`, `package validate`, `bake`) and `schemas/engine-schema-lock.json` remain blocked on `Astraive/asciiwall` implementation milestones.
- Catalog signing key custody and nonproduction key rotation rehearsals (`LREL-003`) are planned and unconfigured.
