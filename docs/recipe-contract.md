# Starter Recipe Contract

This is the contract every starter recipe change (`AST-001` to `AST-036`) follows. It keeps dozens of recipe changes independent: each one touches only its own slug, so they merge without conflicts and every shared gate stays owned by maintainers. `matrix-rain` is the reference implementation.

## Scope

A recipe change adds or modifies only these paths, checked by `python scripts/check-recipe-scope.py --base origin/main --slug <slug>`:

| Path | Content |
| --- | --- |
| `wallpapers/<slug>/**` | `manifest-source.json`, `scene.json`, `presets/*.json`, `recipe.json`, `assets.lock.json`, `rights.json`, `attribution.md`, `licenses/*.txt`, the engine-rendered `preview.png`, `preview-portrait.png` and `fallback.png`, and `engine-receipt.json` |
| `reviews/<slug>/<version>.json` | The pending human review record |

The build outputs `packages/<slug>-<version>.asciiwall`, `receipts/<slug>-<version>.json` and `previews/<slug>-<version>-*.png` come from `scripts/build-library.py build`. They are release assets and never enter Git.

Collections, `reviews/collection-selection.json`, schemas, scripts, documentation and other recipes change only in maintainer changes. Collection placement and featuring are curation decisions taken after a recipe merges.

## Required Content

- **Original, engine-generated art:** a declarative draft-v1 scene of built-in nodes, or a pinned extension node with its declared engine feature. No downloaded programs, fonts, footage or third-party artwork. The CC0 1.0 dedication by AsciiWall contributors is the default.
- **Presets:** one `quality` preset that is `scene.json` with the manifest's default settings. A `low-power` preset at `presets/low-power.json` at no more than 10 FPS that costs fewer cell updates than quality. A `reduced-motion` preset at `presets/reduced-motion.json` that is motionless (generator speeds 0, no reaction node) and runs at 1 FPS. `alternate` presets such as `calm` and `intense` must differ from every other preset (`D-PRESET`).
- **Optional feeds:** every reaction node's feed is declared in `capabilities.optional` of the manifest and of each preset that uses it, and nothing is declared without a consumer. Required capabilities are rejected.
- **Previews:** `recipe.json` declares the wide (200 x 56 cells) and portrait (68 x 120 cells) bake of `scene.json` and the `fallback.png` bake with network and optional feeds off. The reduced-motion presentation is the static fallback frame. Previews are rendered only by the pinned engine.
- **Rights:** `rights.json` records every asset with its digest, origin, author, license and evidence, and `attribution.md` is the human-readable ledger. `licenses/` holds the full license texts.
- **Measurements:** `resource_observations` holds measurements of every preset taken on a named reference machine from `schemas/recipe-budgets.json`, or `unmeasured` with a reason. Numbers are never invented.
- **Review:** a `pending` record bound to the current receipt. Only a named human reviewer changes its status ([review policy](review-policy.md)).

## Workflow

Run these from the library checkout, with an `Astraive/asciiwall` checkout at the commit pinned in `schemas/engine-schema-lock.json`:

```sh
python scripts/refresh-receipt.py wallpapers/<slug> --engine-checkout <engine> --update-previews
python scripts/measure-recipe.py wallpapers/<slug> --engine-checkout <engine> --machine <reference machine>
python scripts/refresh-receipt.py wallpapers/<slug> --engine-checkout <engine>
python scripts/check-reviews.py --init <slug> --case "<recipe-specific behavior from the ticket>"
python scripts/build-library.py build wallpapers/<slug> --engine-bin <reviewed asciiwall.exe> --out <scratch dir>
python scripts/check-recipe-scope.py --base origin/main --slug <slug>
python scripts/check-repository.py
```

The first run renders the previews and writes the receipt. Measuring changes `recipe.json`, so the receipt is refreshed again before the review record binds to it. Pixels never change on the second refresh. Packing must produce two identical, engine-valid archives. `check-repository.py` runs the recipe, rights, budget, duplicate and review gates.

## Gates a Recipe Must Pass

| Gate | Script | Codes |
| --- | --- | --- |
| Intake, scene graph, receipt | `scripts/check-recipe.py` | `R-...` and graph errors |
| Rights ledger | `scripts/check-attribution.py` | `RL-...` |
| Budgets | `scripts/check-budgets.py` | `B-...` |
| Identity and clones | `scripts/check-duplicates.py` | `D-...` |
| Review record | `scripts/check-reviews.py` | `RV-...` |
| Change scope | `scripts/check-recipe-scope.py` | out-of-scope paths |

A recipe that passes every gate is a reviewed-ready draft, not a curated or featured wallpaper. Featuring needs an approved human review and a maintainer's collection change.
