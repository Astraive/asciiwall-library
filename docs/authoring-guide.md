# Authoring Guide: Contributor and Reviewer Intake

This guide is the intake contract for portable wallpaper recipes (`LCOM-001`). It covers the two supported authoring paths, the evidence a curated submission must carry, how the automated checks and human reviewers handle it, and the stable reasons for rejection. Layout and format details live in the [package authoring guide](package-authoring.md). Rights rules live in the [license policy](license-policy.md).

## Two Independent Paths

1. **Local-only authoring (always supported, no submission needed).** You can author, pack, validate, import and use private `.asciiwall` packages on your own machine with the AsciiWall engine and never contact this repository. Nothing here is required for private use, and declining to submit loses no engine capability.
2. **Curated submission (optional).** To propose a recipe for the community collection, open a pull request here. Curated intake adds automated pinned-engine checks, a rights review and human curation on top of what the engine already validates.

## Local Author, Build and Validate Flow

All commands are real and run today. Paths are illustrative, and no step needs network access beyond cloning.

1. **Pin the engine.** Check out `Astraive/asciiwall` at the commit in [schemas/engine-schema-lock.json](../schemas/engine-schema-lock.json), then verify the pin from this repository:

   ```sh
   python scripts/verify-engine.py --engine-checkout ../asciiwall
   ```

   This reads the manifest and scene schemas from git objects at the pinned commit and fails closed if any byte differs. Add `--engine-bin <path-to-asciiwall> --probe-interfaces` to verify a built CLI against its reviewed digest before running it.
2. **Author the recipe** under `wallpapers/<slug>/` with the closed draft layout. Use a lowercase kebab-case slug, declarative `scene.json` and presets (including `low-power` and `reduced-motion`), `manifest-source.json`, an empty `assets.lock.json`, `attribution.md` and full license texts in `licenses/`.
3. **Validate with the pinned engine.** From the engine checkout at the pinned commit:

   ```sh
   cargo run -p ascii-package --example validate_recipe -- ../asciiwall-library/wallpapers/<slug>
   ```

4. **Render static previews** with the pinned engine (wide `preview.png`, optional `preview-portrait.png`, and a `fallback.png` from the reduced-motion preset). Commit only the engine's own PNGs, optionally re-deflated losslessly. Never edit or re-render them by hand.
5. **Record `engine-receipt.json`** with the engine commit, the validator report, each preview's command and hashes, and the SHA-256 and size of every other file (see [quality requirements](quality-requirements.md#draft-recipe-intake-ast-039)).
6. **Run the library checks:**

   ```sh
   python scripts/check-recipe.py
   python scripts/check-repository.py
   python -m unittest discover -s tests -p "test_*.py"
   ```

7. **Open the pull request** with the [art template](../.github/PULL_REQUEST_TEMPLATE/art.md) (`?template=art.md`) and fill in every section.

For private packages, the engine's own `asciiwall package pack`, `asciiwall package validate` and `asciiwall package import` commands work on your machine without this repository. The library will use those interfaces for curated builds only after the lock marks them `conformant` (`LIB-003`). Until then, curated submissions stay draft recipes.

## Required Submission Evidence

A curated submission is reviewable only when it supplies all of the following. The art pull request template and the wallpaper submission issue form ask for each item:

| Evidence | Where it lives | Checked by |
| --- | --- | --- |
| Declarative source: a v1 built-in scene graph, or permitted media with rights evidence | `scene.json`, `presets/` | `scripts/check-recipe.py`, engine `validate_recipe` |
| Strict package metadata: id, version, name, summary, authors, SPDX license, engine minimum version and required features, settings, capabilities, tags | `manifest-source.json` | `scripts/check-recipe.py` |
| Reproducible locked inputs: no fetched input without a digest-pinned lock | `assets.lock.json` | `scripts/check-recipe.py` (empty until `LIB-004`) |
| Static previews rendered by the pinned engine: wide, plus portrait for featured review | `preview.png`, `preview-portrait.png` | Receipt scanline hashes |
| Per-asset rights: origin or author declaration, license, full text, modifications | `attribution.md`, `licenses/` | `scripts/check-recipe.py`, [license policy](license-policy.md) |
| Intended capabilities and minimum features: required capabilities empty, optional ones listed with their denied-feed behavior | `manifest-source.json` | `scripts/check-recipe.py`, human review |
| Practical low-power and non-interactive alternatives | `presets/low-power.json`, `presets/reduced-motion.json`, `fallback.png` | `scripts/check-recipe.py`, human review |
| Engine receipt binding bytes to a pinned engine run | `engine-receipt.json` | `scripts/check-recipe.py` |

## What Review Does and Does Not Mean

Automated validation and human curation complement each other. Neither replaces the other:

- **Automated checks** prove structure, portability, byte identity against the engine receipt and policy class. They never prove visual quality, legal ownership or safety.
- **Human reviewers** check legibility, motion restraint, layouts, low-power and reduced-motion behavior, denied-feed behavior and plausible provenance ([curation checklist](licensing-and-review.md#human-curation-review-checklist-lcom-002)). Reviewers record the exact package identity (id, version, SHA-256 once packed, or the receipt's file digests for draft recipes), the pinned engine commit and the environment they actually used. An environment they did not test is recorded as unsupported, never as a pass.
- **Curated approval means the recipe suits the curated collection.** It is **not** proof of legal ownership and **not** a guarantee of perfect security. Removing a recipe from future catalogs never deletes anyone's installed local copy.

## Rejection Reasons

The automated intake rejects these with a stable code in the error text. Each reason states the only remediation. None has a workaround: renaming, encoding, compressing, splitting or relocating the input is rejected the same way.

| Code | Rejected input | Remediation |
| --- | --- | --- |
| `R-SLUG` | Mixed-case or non-kebab-case recipe slug | Rename the directory to lowercase kebab-case |
| `R-LAYOUT` | Any file outside the closed draft layout | Remove it |
| `R-PATH` | Non-portable path (uppercase, backslash, dot segment, over 240 characters) | Rename it |
| `R-EXECUTABLE` | Hidden build or install script, binary, plugin, shader, WebAssembly, or nested archive, detected by extension or content signature | Remove it. Wallpapers cannot carry code, and contributors cannot add code execution through recipe data |
| `R-FONT` | Font file, non-built-in `font.face`, or a package font declaration | Use built-in engine fonts. Embedded fonts wait for the reviewed redistribution path (`LLEG-003`) |
| `R-PRIVATE-PATH` | Creator-local or absolute path (`C:\`, `/home/`, `~/`, `file:/`, UNC, environment-variable paths) in metadata, scenes or attribution | Use recipe-relative inventoried paths |
| `R-REMOTE` | Remote URL, loader or plugin reference in scene or preset data | Remove it. Fetched inputs need the digest-pinned resolver (`LIB-004`) |
| `R-CODE-KEY` | Metadata keys that declare scripts, commands, install steps, dependencies, hooks, plugins or shaders | Remove the key |
| `R-PERMISSION` | Settings outside the registered portable visual prefixes, including privacy, network, autostart and output keys | Remove them. Packages can never grant permissions |
| `R-CAPABILITY` | Required platform capabilities in a draft recipe | Make the capability optional with a working fallback |
| `R-RIGHTS` | Declared license outside the compatible policy | Follow the [license policy](license-policy.md) |

Outcomes that are not plain rejections stay distinct:

- **Uncertain rights** go to `clarify` (`L-UNCERTAIN`), not acceptance, and the recipe stays unpublishable until clarified.
- **An undeclared local dependency** (font, image, path) is `R-FONT`, `R-PRIVATE-PATH` or `R-LAYOUT`. Inventory it with rights, or remove it.
- **Observer denial** (no pointer or window feeds) is a normal mode, not an error. A recipe whose look depends on a required capability is `R-CAPABILITY`.
- **Excessive default motion or flashing** is a human-review change request. The low-power and reduced-motion presets must be calm.
- **A merely incompatible hash** (a receipt mismatch after an honest edit or an engine update) means: regenerate the receipt at a clean pinned commit. **A compromised hash** (bytes that match no reviewed engine run, or a tampered engine pin) is a security report. Send it privately, not as an ordinary review comment.

## Where to Route Reports

| Topic | Route |
| --- | --- |
| Bugs in scripts, templates or docs here | [Bug report form](../.github/ISSUE_TEMPLATE/bug-report.yml) |
| Recipe proposal or attribution correction | [Wallpaper submission form](../.github/ISSUE_TEMPLATE/wallpaper-submission.yml) or the art pull request template |
| Security vulnerability, tampered engine pin, compromised artifact | Private reporting only ([SECURITY.md](../SECURITY.md)) |
| Copyright, font, consent or takedown dispute | [Rights disputes and takedown process](licensing-and-review.md#rights-disputes-and-takedown-process) |
| Engine, CLI, renderer or desktop host behavior | [`Astraive/asciiwall` issues](https://github.com/Astraive/asciiwall/issues) |

Package metadata can never route around these: contributors cannot add code execution, permission grants or new report channels through recipe data.
