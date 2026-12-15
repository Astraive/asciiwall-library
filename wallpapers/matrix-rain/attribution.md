# Matrix Rain attribution

Matrix Rain is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/calm.json` | Original parameter set (sparser, slower rain) | AsciiWall contributors | CC0-1.0 | None |
| `presets/intense.json` | Original parameter set (denser, faster rain) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, shorter trails) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless, no reaction node) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`), 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`click-ripple`, `matrix-rain`, `trails`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the default rain, rendered by the pinned engine at a later step than `preview.png`. The engine suppresses animated generators under reduced-motion policy, and `presets/reduced-motion.json` is itself motionless (stream speed 0, no reaction node). At speed 0 the generator holds every stream at its seeded starting offset above the grid, so playing that preset directly shows an almost empty grid; hosts show the static fallback frame instead.

## Optional feeds

The default, calm, intense and low-power scenes have one reaction node (`click-ripple`) that consumes only the optional capabilities `pointer-position` and `pointer-buttons`; the reduced-motion preset has no reaction node and consumes nothing. With the feed denied, unavailable or turned off by the global observation policy, the node is an exact pass-through, so the wallpaper renders as its base scene. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
